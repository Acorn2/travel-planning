"""Translate the bundled engine's account and transport outcomes for travel tasks."""
from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar

from source_adapters import AdapterError
from .source_common import SourceError, XHS_DATA_ROOT, xhs_mcp_url
from .xhs_core.execution import cancellation, time_limit
from .xhs_core.storage import read_private_json
from .xhs_core.xhs_client import MCPClient, STOP_STATES, XhsError, failure_kind

KINDS = {"auth_required": "login_required", "risk_control": "restriction_unknown"}
ACTIONS = {
    "login_required": ("login", "登录失效，请先停服务，再运行 setup.py login 由本人扫码。"),
    "restriction_unknown": ("inspect_restriction", "平台要求验证或限制访问，请本人核对后显式复查。"),
    "runtime_unavailable": ("check_service", "无法连接本地服务，请检查安装和启动状态。"),
    "account_busy": ("wait_for_batch", "同一账号目录已有任务，请等待其完成。"),
    "mcp_rate_limited": ("wait", "MCP 端点限制请求，本次任务已停止。"),
    "invalid_response": ("inspect_response", "页面或返回数据无法识别，请检查页面与解析版本。"),
    "timeout": ("inspect_timeout", "小红书页面等待超时。"),
    "filter_unavailable": ("inspect_filters", "小红书筛选控件不可用。"),
}
_current = ContextVar("xhs_session", default=None)


def classify(message, default="provider_error"):
    status = failure_kind(message, default)
    return KINDS.get(status, status)


def recovery(kind, stage=None):
    kind = KINDS.get(kind, kind)
    action, message = ACTIONS.get(kind, ("inspect_failure", str(XhsError(kind))))
    return {"next_action": action, "message": message, "paused": kind in KINDS.values(),
            **({"failure_stage": stage} if stage else {})}


def error_for(kind, stage=None):
    info = recovery(kind, stage)
    error = AdapterError(KINDS.get(kind, kind), info["message"])
    error.recovery = info
    return error


def pause_state(home):
    path = home / "state/research-pause.json"
    if not path.exists():
        return None
    record = read_private_json(path)
    if not isinstance(record, dict) or record.get("status") not in tuple(STOP_STATES):
        raise ValueError("小红书暂停记录无效")
    kind = KINDS[record["status"]]
    return {"failure_kind": kind, **recovery(kind)}


class Session:
    """One client and one lazy account lease per CLI job, including nested queries."""
    def __init__(self, stack):
        self.stack = stack
        self.client = None
        self.locked = False
        self.authenticated = False
        self.detail_started = False
        self.secrets = set()

    def transport(self, timeout):
        if self.client is None:
            self.client = MCPClient(endpoint=xhs_mcp_url(), timeout=timeout)
            auth = os.environ.get("XHS_MCP_AUTH_TOKEN")
            if auth:
                self.client.opener.addheaders.append(("Authorization", f"Bearer {auth}"))
        self.client.timeout = timeout
        return self.client

    def acquire(self, home, resume=False):
        if self.locked:
            return
        if os.name != "posix":
            raise error_for("runtime_unavailable")
        from .xhs_core.account import account_access
        try:
            self.stack.enter_context(account_access(home, recheck=resume))
        except XhsError as exc:
            error = error_for(exc.status, "login")
            error.recovery["blocked_locally"] = True
            raise error from None
        except (OSError, ValueError):
            raise SourceError("无法锁定或核对本地小红书账号状态") from None
        self.locked = True

    def fail(self, exc):
        # Travel batches can catch and archive an error before returning normally.
        # Let the engine see the original exception before that translation.
        if self.locked:
            self.stack.pop_all().__exit__(type(exc), exc, exc.__traceback__)
            self.locked = self.authenticated = False


def session_secrets():
    active = _current.get()
    return active.secrets if active else set()


@contextmanager
def session():
    active = _current.get()
    if active is not None:
        yield active
        return
    with ExitStack() as stack:
        active = Session(stack)
        token = _current.set(active)
        try:
            yield active
        except XhsError as error:
            active.fail(error)
            raise error_for(error.status) from None
        finally:
            _current.reset(token)


@contextmanager
def job():
    with session():
        if os.name != "posix":
            raise error_for("runtime_unavailable")
        with cancellation(), time_limit(900, XhsError("task_timeout")):
            yield


def probe_xhs(timeout, *, online=False):
    with session() as active:
        if online:
            active.acquire(XHS_DATA_ROOT)
        try:
            return active.transport(timeout).probe()
        except XhsError as error:
            raise error_for(error.status, "transport") from None
