"""Worker lifecycle operations shared by the CLI and Python callers.

Public entry points are re-exported from ``kgl``: ``StartRequest``,
``StartResult``, ``StopResult``, ``start_worker``, ``worker_health``, and
``stop_worker``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import fcntl
import logging
from pathlib import Path
from typing import Callable, Literal

from ..backends import DEFAULT_BACKEND, DEFAULT_GGUF_BACKEND, OPTIONS, backend_spec
from ..core.errors import ConnectionLost, KglError, ServeError
from ..core.state import ServeRecord, Session, SessionStore
from ..transport.runtime import Runtime
from .llama import prepare_llama
from .model_fetch import MODEL_DIR
from .serve_manager import ServeManager

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StartRequest:
    """Validated business inputs for starting or reusing a VM model worker."""

    model: str | None = None
    backend: str | None = None
    dtype: str = "float16"
    port: int = 8000
    wait: bool = True
    wait_timeout: float = 900.0
    require_gpu: bool = False
    preset: str | Path | None = None
    hf_repo: str | None = None
    quant: str | None = None
    model_dir: str = MODEL_DIR
    hf_token_file: str | None = None
    handler: str | None = None
    device_map: str | None = None
    prefill_chunk_size: int | None = None
    llama_manifest: str | None = None
    ctx: int | None = None
    tensor_split: str | None = None


@dataclass(frozen=True)
class StartResult:
    """Outcome of a worker start or reuse operation."""

    instance: str
    started: bool
    state: str
    health: dict | None = None
    pid: int | None = None


@dataclass(frozen=True)
class StopResult:
    """Confirmed or unconfirmed outcome of stopping a specific worker instance."""

    status: Literal["stopped", "absent", "unconfirmed"]
    pid: int | None = None
    instance: str | None = None
    detail: str = ""
    error_code: str | None = None


def _cleanup_new_worker(mgr: ServeManager, instance: str) -> str | None:
    try:
        mgr.stop(instance)
        return None
    except (KglError, TimeoutError, OSError) as exc:
        log.warning("server cleanup was not confirmed for instance %s: %s", instance, exc)
        return str(exc)


def start(
    rt: Runtime,
    store: SessionStore,
    session: Session,
    request: StartRequest,
    *,
    on_start: Callable[[Session, StartResult], None] | None = None,
    progress: Callable[[str], None] | None = None,
    output: Callable[[str, str], None] | None = None,
) -> StartResult:
    """Start or reuse a VM worker, recording ownership and state in ``store``."""
    with (store.home / "worker-start.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = store.load()
            if not current or (current.kernel_id, current.connected_at, current.base_url) != (
                    session.kernel_id, session.connected_at, session.base_url):
                raise KglError("session changed while waiting to start", code="session_changed")
            session.serve, session.revision = current.serve, current.revision
            session.llama_manifest = current.llama_manifest
        return _start_locked(rt, store, session, request, on_start, progress, output)


def _start_locked(rt, store, session, request, on_start, progress, output):
    mgr = ServeManager(rt, request.port, record=session.serve)
    backend = request.backend or (DEFAULT_GGUF_BACKEND if request.preset or request.hf_repo else DEFAULT_BACKEND)
    spec = backend_spec(backend)
    options = {
        name: getattr(request, name)
        for name, opt in OPTIONS.items()
        if opt.public and getattr(request, name) is not None
    }
    model = request.model or spec.default_model
    try:
        spec.validate_options(options, request.require_gpu)
    except ValueError as exc:
        raise ServeError(str(exc)) from exc
    if spec.passthrough:
        model, resolved = prepare_llama(rt, request, session.llama_manifest, output)
        options.update(resolved)
    elif any(value is not None for value in (request.preset, request.hf_repo, request.quant, request.hf_token_file)):
        raise ServeError("GGUF options require the llama backend")

    started_info: dict[str, object] = {}

    def save_instance(instance, state):
        record = ServeRecord(port=request.port, dir=mgr.dir, model=spec.model_id(model), backend=backend,
                             instance=instance, state=state, **options.get("settings", {}))
        updated = replace(session, serve=record)
        store.save(updated, expected=session)
        session.serve, session.revision = record, updated.revision

    def record_start(result: dict) -> None:
        started_info["instance"] = result["instance"]
        recovered = (session.serve and session.serve.state == "pending"
                     and session.serve.instance == result["instance"])
        started_info["started"] = bool(result.get("started") or recovered)
        started_info["pid"] = result.get("pid")
        save_instance(result["instance"], "starting")
        if on_start:
            on_start(
                session,
                StartResult(
                    instance=result["instance"],
                    started=started_info["started"],
                    state="starting",
                    health=None,
                    pid=result.get("pid"),
                ),
            )

    raw = mgr.start(
        model,
        backend,
        request.dtype,
        wait=request.wait,
        wait_timeout=request.wait_timeout,
        progress=progress,
        require_gpu=request.require_gpu,
        options=options,
        on_start=record_start,
        before_create=lambda instance: save_instance(instance, "pending"),
    )
    instance = str(started_info.get("instance") or raw.get("instance") or (raw.get("health") or {}).get("instance") or "")
    was_started = bool(started_info.get("started", raw.get("started")))
    pid = started_info.get("pid") if started_info.get("pid") is not None else raw.get("pid")

    if not request.wait:
        return StartResult(
            instance=instance,
            started=was_started,
            state="starting",
            health=None,
            pid=pid if isinstance(pid, int) else None,
        )

    health_data = raw["health"]
    session.serve.state = "ready"
    for key in ("capabilities", "defaults", "alias", "quant"):
        if key in health_data:
            setattr(session.serve, key, health_data[key])
    try:
        store.save(session, expected=session)
    except BaseException as exc:
        if was_started and instance:
            cleanup_err = _cleanup_new_worker(mgr, instance)
            if cleanup_err is not None:
                try:
                    exc.recovery_instance = instance
                    exc.cleanup_error = cleanup_err
                except AttributeError:
                    pass
        raise

    return StartResult(
        instance=instance,
        started=was_started,
        state="ready",
        health=health_data,
        pid=pid if isinstance(pid, int) else health_data.get("pid"),
    )


def matches_worker(health, record, model):
    if health.get("model") != model:
        return False
    if record is None:
        return True
    if health.get("backend") != record.backend or (record.instance and health.get("instance") != record.instance):
        return False
    return not record.alias or (health.get("alias"), health.get("quant")) == (record.alias, record.quant)


def health(rt: Runtime, session: Session, *, timeout: float = 10.0, kernel_state: str | None = None) -> dict:
    """Inspect the recorded worker health, accounting for busy shared kernels."""
    if not session.serve:
        raise KglError("no model server recorded; run `kgl serve start` first")
    mgr = ServeManager(rt, session.serve.port, record=session.serve)
    if kernel_state is None:
        kernel_state = rt.client.get_kernel(session.kernel_id).get("execution_state")
    busy = kernel_state == "busy"
    if busy and (rt.settings.control_kernel_id or session.control_kernel_id) in (None, session.kernel_id):
        return {"state": "busy", "instance": session.serve.instance}
    result = mgr.health(timeout=timeout)
    if result.get("health") and not matches_worker(result["health"], session.serve, session.serve.model):
        result["state"] = "wrong_instance"
    return result


def stop(
    rt: Runtime,
    store: SessionStore,
    session: Session,
    *,
    instance: str,
    port: int | None = None,
) -> StopResult:
    """Stop a specific worker instance and clear ``session.serve`` once confirmed."""
    if not instance:
        raise ServeError("worker instance is required to stop a server", code="instance_mismatch")
    if session.serve and session.serve.instance and session.serve.instance != instance:
        raise ServeError("recorded server instance differs from requested instance", code="instance_mismatch")
    target_port = port if port is not None else (session.serve.port if session.serve else 8000)
    mgr = ServeManager(rt, target_port, record=session.serve)
    try:
        reply = mgr.stop(instance)
    except ConnectionLost as exc:
        return StopResult(status="unconfirmed", pid=None, instance=instance,
                          detail=str(exc), error_code=exc.code or "outcome_unknown")
    except TimeoutError as exc:
        return StopResult(status="unconfirmed", pid=None, instance=instance,
                          detail=str(exc), error_code="timeout")
    except ServeError as exc:
        if exc.code in ("timeout", "outcome_unknown"):
            return StopResult(status="unconfirmed", pid=None, instance=instance,
                              detail=str(exc), error_code=exc.code)
        raise

    if reply.get("stopped") is not True:
        return StopResult(status="unconfirmed", pid=reply.get("pid"), instance=instance,
                          detail="worker stop was not confirmed", error_code="outcome_unknown")

    pid = reply.get("pid")
    if session.serve is not None:
        session.serve = None
        store.save(session, expected=session)
    return StopResult(
        status="stopped" if pid is not None else "absent",
        pid=pid if isinstance(pid, int) else None,
        instance=instance,
    )
