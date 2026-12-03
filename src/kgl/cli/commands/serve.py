"""Start, stop, inspect, and proxy a model server."""

import json
import os

from ...backends import OPTIONS, backend_spec
from ...client.serve_manager import ServeManager
from ...client.worker import StartRequest, health as worker_health, start as start_worker_api, stop as stop_worker_api
from ...core.errors import KglError, ServeError
from ...proxy.handler import make_proxy_server
from ..common import EXIT_OK, with_runtime, eprint
from .models import provision_output


def _start_request_from_args(a) -> StartRequest:
    option_values = {name: getattr(a, name) for name, opt in OPTIONS.items() if opt.public}
    return StartRequest(
        model=a.model,
        backend=a.backend,
        dtype=a.dtype,
        port=a.port,
        wait=not a.no_wait,
        wait_timeout=a.wait_timeout,
        require_gpu=a.require_gpu,
        preset=a.preset,
        hf_repo=a.hf_repo,
        quant=a.quant,
        model_dir=a.model_dir,
        hf_token_file=a.hf_token_file,
        **option_values,
    )


@with_runtime
def start(a, rt, s, store):
    start_worker_api(rt, store, s, _start_request_from_args(a), progress=eprint, output=provision_output)
    print("model server ready" if not a.no_wait else "model server launching")
    return EXIT_OK


@with_runtime
def logs(a, rt, s, store):
    print("\n".join(ServeManager(rt).logs(a.lines)))
    return EXIT_OK


@with_runtime
def status(a, rt, s, store):
    print(json.dumps(worker_health(rt, s), indent=2))
    return EXIT_OK


@with_runtime
def stop(a, rt, s, store):
    if not s.serve:
        print(json.dumps(ServeManager(rt).stop()))
        return EXIT_OK
    if not s.serve.instance:
        # Legacy compatibility path for session records saved without an instance ID.
        mgr = ServeManager(rt, s.serve.port)
        print(json.dumps(mgr.stop()))
        s.serve = None
        store.save(s, expected=s)
        return EXIT_OK
    result = stop_worker_api(rt, store, s, instance=s.serve.instance)
    if result.status == "unconfirmed":
        raise ServeError(result.detail or "worker stop was not confirmed",
                         code=result.error_code or "outcome_unknown")
    print(json.dumps({"stopped": True, "pid": result.pid, "status": result.status}))
    return EXIT_OK


@with_runtime
def proxy(a, rt, s, store):
    if not s.serve:
        raise KglError("no model server recorded; run `kgl serve start` first")
    if not s.serve.instance:
        raise ServeError("server instance is missing; run kgl serve stop and kgl serve start")
    host, _, port = a.listen.rpartition(":")
    key = a.api_key or os.environ.get("KGL_PROXY_KEY")
    srv = make_proxy_server(rt, s.serve.port, s.serve.model, host or "127.0.0.1",
                            int(port), key, static=a.static)
    url = f"http://{host or '127.0.0.1'}:{port}"
    endpoint = "/handle" if backend_spec(s.serve.backend).custom else "/v1"
    eprint(f"Model endpoint: {url}{endpoint} "
           f"(model={s.serve.model}, auth={'on' if key else 'off'}); Ctrl-C to stop.\n"
           "Keep this terminal open and send requests from a second terminal.")
    if a.static:
        eprint(f"Open the demo at {url}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return EXIT_OK
