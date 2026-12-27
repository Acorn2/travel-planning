"""Translate the bundled engine's account and transport outcomes for travel tasks."""
from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path

from source_adapters import AdapterError
from .source_common import SourceError, XHS_DATA_ROOT, XHS_DEFAULT_URL, xhs_mcp_url
from .xhs_core.account import pause_error
from .xhs_core.execution import cancellation, time_limit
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
SIGNAL_MESSAGES = {
    "access_frequency": "小红书页面提示访问或操作过于频繁，已暂停，请冷却后由本人核对再复查。",
    "access_restricted": "小红书页面提示访问受限，已暂停，请由本人核对后再复查。",
    "device_verification": "小红书要求完成设备验证，已暂停，请由本人核对后再复查。",
    "security_verification": "小红书要求完成安全验证，已暂停，请由本人核对后再复查。",
    "captcha_visible": "小红书弹出验证码拦截，已暂停，请由本人核对后再复查。",
}
_current = ContextVar("xhs_session", default=None)


def shared_account_home():
    raw = os.environ.get("TRAVEL_XHS_ACCOUNT_HOME", "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def classify(message, default="provider_error"):
    status = failure_kind(message, default)
    return KINDS.get(status, status)


def recovery(kind, stage=None, *, signal=None, operation=None, paused_at=None, shared_pause=False):
    raw_kind = kind
    kind = KINDS.get(kind, kind)
    action, message = ACTIONS.get(kind, ("inspect_failure", str(XhsError(kind))))
    if shared_pause:
        message = "共享账号目录已由其他工具暂停，请先在发起暂停的工具中由本人处理并复查。"
    elif signal in SIGNAL_MESSAGES:
        message = SIGNAL_MESSAGES[signal]
    result = {"next_action": action, "message": message, "paused": kind in KINDS.values(),
              **({"failure_stage": stage} if stage else {})}
    if signal and signal not in {kind, raw_kind}:
        result["signal"] = signal
    if operation and operation != "account":
        result["operation"] = operation
    if paused_at:
        result["paused_at"] = paused_at
    if shared_pause:
        result["shared_pause"] = True
    return result


def error_for(kind, stage=None, *, signal=None, operation=None, paused_at=None, shared_pause=False):
    info = recovery(kind, stage, signal=signal, operation=operation, paused_at=paused_at, shared_pause=shared_pause)
    error = AdapterError(KINDS.get(kind, kind), info["message"])
    error.recovery = info
    return error


def pause_state(home, shared=None):
    target_shared = shared_account_home() if shared is None else shared
    record = pause_error(home, target_shared)
    if record is None:
        return None
    kind = KINDS[record.status]
    return {"failure_kind": kind, **recovery(
        record.status, signal=record.signal, operation=record.operation,
        paused_at=record.at, shared_pause=record.external)}


class Session:
    """One client and one lazy account lease per CLI job, including nested queries."""
    def __init__(self, stack):
        self.stack = stack
        self.client = None
        self.home = None
        self.locked = False
        self.authenticated = False
        self.detail_started = False
        self.secrets = set()

    def transport(self, timeout):
        if self.client is None:
            endpoint = xhs_mcp_url()
            auth = os.environ.get("XHS_MCP_AUTH_TOKEN")
            auth_file = None
            if not auth and endpoint == XHS_DEFAULT_URL:
                candidate = (self.home or XHS_DATA_ROOT) / "state/service-auth.json"
                if candidate.exists() or candidate.is_symlink():
                    auth_file = candidate
            self.client = MCPClient(endpoint=endpoint, timeout=timeout, auth_file=auth_file)
            if auth:
                self.client.opener.addheaders.append(("Authorization", f"Bearer {auth}"))
        self.client.timeout = timeout
        return self.client

    def acquire(self, home, resume=False):
        if self.locked:
            return
        self.home = home
        if os.name != "posix":
            raise error_for("runtime_unavailable")
        from .xhs_core.account import account_access
        try:
            self.stack.enter_context(account_access(home, shared=shared_account_home(), recheck=resume))
        except XhsError as exc:
            error = error_for(exc.status, "login", signal=exc.signal, operation=exc.operation,
                              paused_at=exc.at, shared_pause=exc.external)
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
            raise error_for(error.status, signal=error.signal, operation=error.operation,
                            paused_at=error.at, shared_pause=error.external) from None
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
