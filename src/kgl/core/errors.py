"""Exception hierarchy. CLI exit codes: see cli.EXIT_*."""
from __future__ import annotations


class KglError(Exception):
    """Base class for all expected errors (shown without traceback)."""

    default_code: str | None = None

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = self.default_code if code is None else code


class AuthError(KglError):
    """HTTP 401/403: proxy URL/token expired or not accepted."""

    default_code = "auth_failed"


class NoSession(KglError):
    """No saved session: `kgl connect` has not been run."""

    default_code = "no_session"


class ConnectionLost(KglError):
    """Network/WebSocket failure.

    `sent` is True when the failure happened after the request may have
    reached the kernel (so blindly retrying could run code twice).
    """

    def __init__(self, message: str, sent: bool = False, *, code: str | None = None) -> None:
        resolved_code = ("outcome_unknown" if sent else None) if code is None else code
        super().__init__(message, code=resolved_code)
        self.sent = sent


class KernelGone(KglError):
    """The kernel id we know about no longer exists on the server."""

    default_code = "kernel_gone"


class ProtocolError(KglError):
    """The remote operation did not return a valid result."""


class ExecutionError(KglError):
    """Remote code raised an exception."""

    def __init__(self, ename: str, evalue: str, traceback: list[str] | None = None,
                 *, code: str | None = None) -> None:
        super().__init__(f"{ename}: {evalue}", code=code)
        self.ename, self.evalue, self.traceback = ename, evalue, traceback or []


class ServeError(KglError):
    """Model server (on the VM) failed to start / answer."""


class SubmittedTimeout(TimeoutError):
    """The kernel request was sent before the deadline expired."""
