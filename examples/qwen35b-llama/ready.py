"""Bring the documented Qwen worker to ready on the connected Kaggle VM."""
import argparse
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from kgl import (
    KglError,
    Runtime,
    SessionStore,
    Settings,
    StartRequest,
    read_preset,
    start_worker,
    worker_health,
)

HERE = Path(__file__).resolve().parent
PRESET = HERE / "qwen3.8-35b-a3b.json"
INSTALL_DIR = "/tmp/kgl/llama"


class QwenError(KglError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def main():
    preset = read_preset(PRESET)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ctx", type=int, default=preset["context"], help="worker context window in tokens (default: %(default)s)")
    parser.add_argument("--quant", choices=preset["inputs"], default=preset["default_quant"],
                        help="attached GGUF quant (default: %(default)s)")
    args = parser.parse_args()
    if args.ctx < 2:
        parser.error("--ctx must be at least 2")
    health, port = prepare_qwen(preset, args.quant, args.ctx)
    print(f"Qwen ready: instance={health['instance']} pid={health['pid']} port={port} ctx={args.ctx}")


def _write_output(stream, text):
    print(text, end="", file=sys.stderr if stream == "stderr" else sys.stdout, flush=True)


def _run_preparation(rt, source, command, *, timeout, quiet):
    marker = f"@@QWEN:{uuid4().hex}@@"
    prelude = f"""
import json as _json

def _report(**result):
    print("\\n" + {marker!r} + _json.dumps(result), flush=True)
"""
    _, results = rt.run_markers(
        f"exec({(prelude + source + command)!r}, {{}})", None if quiet else _write_output,
        marker=marker, total_timeout=timeout, check=True, capture_output=False,
    )
    return results[-1] if results else {}


def prepare_qwen(preset, quant, ctx, *, phase=lambda name: None, start=None, quiet=False,
                 settings=None, rt=None, session=None, store=None):
    model = preset["inputs"][quant]
    build = preset["build"]
    package = f"{INSTALL_DIR}/{build['revision']}"
    # Run preparation inside the notebook, including access to its private dataset.
    source = (HERE / "restore_worker.py").read_text()
    st = settings or Settings.from_env()
    workdir = st.workdir
    active_store = store or SessionStore(st.home)
    active_session = session if session is not None else active_store.load()
    if active_session is None:
        raise KglError("no active session. Run `kgl connect --proxy-url ...` first.", code="no_session")
    owns_rt = rt is None
    active_rt = Runtime(active_session, st) if owns_rt else rt
    try:
        phase("input")
        check = f"""
try:
    check_input(Path({model!r}), {quant!r})
except FileNotFoundError:
    _report(code="missing_input" if not Path({model!r}).is_file() else "gpu_unavailable")
except RuntimeError:
    _report(code="wrong_gpu")
else:
    _report(code="ok")
"""
        result = _run_preparation(active_rt, source, check, timeout=30, quiet=quiet).get("code")
        if result != "ok":
            messages = {"missing_input": f"Attach the {quant} GGUF from the preset.",
                        "wrong_gpu": "Select two Tesla T4 GPUs on the notebook.",
                        "gpu_unavailable": "Check nvidia-smi in the notebook."}
            raise QwenError(result if result in messages else "input_probe",
                            messages.get(result, "Could not verify the notebook input."))
        phase("build")
        restore_call = f"""
try:
    _report(port=restore(Path({package!r}), Path({workdir!r}), {build['dataset']!r}))
except (ValueError, RuntimeError):
    _report(code="build_verify")
except Exception:
    _report(code="build_access")
"""
        result = _run_preparation(active_rt, source, restore_call, timeout=180, quiet=quiet)
        if result.get("code") == "build_verify":
            raise QwenError("build_verify", "Saved llama.cpp build failed verification on this VM. See BUILD.md.")
        port = result.get("port")
        if type(port) is not int or not 1 <= port <= 65535:
            raise QwenError("build_access", "Could not restore the llama.cpp build dataset. Check dataset access and Internet.")
        phase("worker")
        req = StartRequest(
            backend="llama",
            port=port,
            model=model,
            preset=PRESET,
            llama_manifest=package + "/manifest.json",
            ctx=ctx,
            tensor_split="1,1",
            require_gpu=True,
            wait_timeout=360.0,
        )
        if start:
            start(req)
        else:
            start_worker(
                active_rt,
                active_store,
                active_session,
                req,
                progress=None if quiet else (lambda line: print(line, file=sys.stderr, flush=True)),
                output=None if quiet else _write_output,
            )
        phase("health")
        status = worker_health(active_rt, active_session)
        health = status.get("health", {})
        if (status["state"] != "ready" or health.get("model") != model
                or health.get("alias") != preset["alias"] or health.get("quant") != quant
                or health.get("backend") != "llama" or health.get("n_ctx") != ctx
                or set(health.get("devices", [])) != {"cuda:0", "cuda:1"}):
            raise KglError(f"Qwen readiness check failed: {status['state']}, "
                           f"context={health.get('n_ctx')}, devices={health.get('devices')}")
        return health, port
    finally:
        if owns_rt:
            active_rt.close()


if __name__ == "__main__":
    try:
        main()
    except QwenError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(4)
    except KglError as exc:
        sys.exit(str(exc))
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 3:
            print("Check the notebook session and reconnect with kgl connect.", file=sys.stderr)
        raise SystemExit(exc.returncode)
