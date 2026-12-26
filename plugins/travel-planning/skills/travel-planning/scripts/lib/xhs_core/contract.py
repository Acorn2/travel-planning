"""Versioned JSON boundary for research CLI callers and saved artifacts."""
from __future__ import annotations

SCHEMA_VERSION = 2
RETRYABLE_ERRORS = {"runtime_unavailable", "interrupted", "run_busy", "account_busy", "task_timeout", "request_timeout"}
COMMANDS = {"search", "detail", "rank", "images", "doctor", "status"}
OK_STATES = {"ok", "partial", "ready_for_reading", "not_installed", "installed", "ready"}


class InputError(ValueError):
    """Public diagnostics must contain only fixed, credential-free text."""

    def __init__(self, message, code="invalid_input"):
        super().__init__(message)
        self.code = code


def check_artifact(value, commands):
    if not isinstance(value, dict):
        raise InputError("研究产物格式无效")
    version = value.get("schema_version", 1)
    if type(version) is not int or version not in (1, SCHEMA_VERSION):
        raise InputError("研究产物版本不受支持", "unsupported_schema")
    if ("command" in value or version == SCHEMA_VERSION) and (
            not isinstance(value.get("command"), str) or value["command"] not in commands):
        raise InputError("研究产物类型与操作不匹配")
    return value


def envelope(command, result):
    status = result["status"]
    error = result.get("error_code", None if status in OK_STATES else status)
    retryable = result.get("retryable", error in RETRYABLE_ERRORS)
    available = bool(result.get("candidate_count") or result.get("published_count")
                     or any("file" in item for item in result.get("images", [])))
    if status in {"risk_control", "auth_required"}:
        action = "resume_account"
    elif retryable:
        action = "resume" if command in {"search", "detail"} else "retry"
    elif (error or result.get("pending_count") or result.get("source_status", "ok") != "ok"
          or result.get("filter_quality") in {"degraded", "unconfirmed", "not_checked", "unknown"}):
        action = "review"
    else:
        action = "consume" if available else "none"
    return {"schema_version": SCHEMA_VERSION, "command": command, **result, "error_code": error,
            "retryable": retryable, "data_available": available, "next_action": action,
            "artifacts": result.get("artifacts", [])}
