"""Offline acceptance of the installed KGL wheel and M1 gateway upgrade."""
from __future__ import annotations

import argparse
import ast
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from .fake_jupyter import FakeJupyter
from .test_llama import UPSTREAM

M1_BASELINE_REV = "82631b0"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _check_qwen_public_imports(root: Path, target: Path) -> None:
    """Verify via AST that Qwen caller files only import public kgl / kgl.desktop names."""
    qwen_dir = root / "examples/qwen35b-llama"
    check_code = (
        "import kgl, kgl.desktop, json\n"
        "print(json.dumps({'kgl': sorted(kgl.__all__), 'desktop': sorted(kgl.desktop.__all__)}))\n"
    )
    out = subprocess.check_output(
        [sys.executable, "-S", "-c", check_code],
        env={"PYTHONPATH": str(target), "PATH": os.environ.get("PATH", "")},
        text=True,
    )
    allowed = json.loads(out)
    public_api = {"Settings", "SessionStore", "Runtime", "upload_file", "download_file",
                  "infer_chat", "KglError", "ServeError", "StartRequest", "StartResult",
                  "StopResult", "start_worker", "worker_health", "stop_worker", "read_preset"}
    assert public_api <= set(allowed["kgl"]), public_api - set(allowed["kgl"])
    for py_file in sorted(qwen_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name in ("kgl", "kgl.desktop") or not alias.name.startswith("kgl"), (
                        f"{py_file.name} imports internal module {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module and (
                node.module == "kgl" or node.module.startswith("kgl.")
            ):
                assert node.module in ("kgl", "kgl.desktop"), (
                    f"{py_file.name} imports from internal module {node.module}"
                )
                key = "kgl" if node.module == "kgl" else "desktop"
                for alias in node.names:
                    assert alias.name in allowed[key], (
                        f"{py_file.name} imports unexported {alias.name} from {node.module}"
                    )


def _run_d4_preset_and_manifest_checks(work: Path, target: Path, env: dict[str, str]) -> None:
    """Test D4 preset/manifest rules outside checkout (empty cwd, decoy examples/ cwd, manifest schema)."""
    empty_cwd = work / "empty_cwd"
    decoy_cwd = work / "decoy_cwd"
    empty_cwd.mkdir()
    (decoy_cwd / "examples" / "fake").mkdir(parents=True)

    valid_preset = {
        "repo": "example/model",
        "revision": "main",
        "default_quant": "Q4_K_M",
        "files": {"Q4_K_M": "model.gguf"},
        "checksum_file": "SHA256SUMS",
        "checksums": {"Q4_K_M": "a" * 64},
    }
    (decoy_cwd / "examples" / "fake" / "decoy.json").write_text(json.dumps(valid_preset))
    (decoy_cwd / "local-v1.json").write_text(json.dumps(valid_preset))
    (decoy_cwd / "bad-schema.json").write_text(json.dumps({**valid_preset, "schema": 99}))

    decoy_script = f"""
from pathlib import Path
import kgl
assert Path(kgl.__file__).resolve().is_relative_to(Path({str(target.resolve())!r})), kgl.__file__

# 1. Valid relative preset path and old preset missing schema (defaults to v1)
p1 = kgl.read_preset("local-v1.json")
assert p1["default_quant"] == "Q4_K_M"
p2 = kgl.read_preset("local-v1")
assert p2["default_quant"] == "Q4_K_M"

# 2. Short name that exists ONLY in decoy examples/ must be rejected
try:
    kgl.read_preset("decoy")
except kgl.ServeError:
    pass
else:
    raise AssertionError("decoy examples/ fallback should be rejected")

# 3. Unknown schema must be rejected with unsupported_schema
try:
    kgl.read_preset("bad-schema.json")
except kgl.ServeError as exc:
    assert exc.code == "unsupported_schema", exc.code
else:
    raise AssertionError("unknown preset schema should be rejected")
"""
    subprocess.run([sys.executable, "-c", decoy_script], cwd=decoy_cwd, env=env, check=True)

    # 4. In empty cwd, short name must fail with ServeError (non-zero exit)
    empty_check = subprocess.run(
        [sys.executable, "-c",
         "import kgl\n"
         "try:\n"
         "    kgl.read_preset('local-v1')\n"
         "except kgl.ServeError:\n"
         "    raise SystemExit(42)\n"
         "raise SystemExit(0)\n"],
        cwd=empty_cwd,
        env=env,
        check=False,
    )
    assert empty_check.returncode == 42, f"expected ServeError exit 42 in empty cwd, got {empty_check.returncode}"


def _run_manifest_schema_prestart_check(work: Path, target: Path, env: dict[str, str]) -> None:
    """Verify unknown llama manifest schema is rejected BEFORE starting worker (both wait and no-wait)."""
    remote = Path(env["KGL_WORKDIR"])
    remote.mkdir(parents=True, exist_ok=True)
    gguf = remote / "dummy.gguf"
    gguf.write_bytes(b"GGUF")
    bad_manifest = remote / "bad-manifest.json"
    bad_manifest.write_text(json.dumps({"schema": 99, "argv": ["llama"], "options": {}}))
    port = _free_port()

    script = f"""
from pathlib import Path
from kgl import Runtime, ServeError, SessionStore, Settings, StartRequest, start_worker
import kgl

assert Path(kgl.__file__).resolve().is_relative_to(Path({str(target.resolve())!r}))
settings = Settings.from_env()
store = SessionStore(settings.home)
session = store.load()
rt = Runtime(session, settings)
try:
    for wait_flag in (True, False):
        req = StartRequest(
            backend="llama", port={port}, model={str(gguf)!r},
            llama_manifest={str(bad_manifest)!r}, wait=wait_flag, wait_timeout=15,
        )
        try:
            start_worker(rt, store, session, req)
        except ServeError as exc:
            assert exc.code == "unsupported_schema", exc.code
        else:
            raise AssertionError("unsupported manifest schema must be rejected before start")
        assert store.load().serve is None
        assert not (Path(settings.workdir) / ".kgl" / "serve.json").exists()
finally:
    rt.close()
"""
    subprocess.run([sys.executable, "-c", script], cwd=work / "empty_cwd", env=env, check=True, timeout=30)


def _run_real_qwen_from_wheel(root: Path, work: Path, target: Path, fake_url: str) -> None:
    """Run the REAL Qwen app (launch.py + ready.py + proxy.py) from an external dir using installed wheel."""
    app_dir = work / "standalone_qwen"
    app_dir.mkdir()
    src_qwen = root / "examples/qwen35b-llama"
    for name in ("launch.py", "ready.py", "proxy.py", "restore_worker.py", "i18n.py"):
        shutil.copy(src_qwen / name, app_dir / name)

    ui_dir = work / "standalone_ui"
    ui_dir.mkdir()
    (ui_dir / "demo.html").write_text("<!doctype html><title>qwen-wheel-chat</title>", encoding="utf-8")

    # Synthetic GGUF + fake llama.cpp build (manifest without `schema` -> v1) + fake 2xT4 nvidia-smi
    vm_dir = work / "qwen_vm"
    vm_dir.mkdir()
    preset = json.loads((src_qwen / "qwen3.8-35b-a3b.json").read_text())
    quant = preset["default_quant"]
    model = vm_dir / preset["files"][quant]
    model.write_bytes(b"GGUF")
    preset["checksums"][quant] = hashlib.sha256(model.read_bytes()).hexdigest()
    preset["inputs"][quant] = str(model)
    preset["context"] = 2048
    (app_dir / "qwen3.8-35b-a3b.json").write_text(json.dumps(preset))

    revision = preset["build"]["revision"]
    build_dir = vm_dir / revision
    build_dir.mkdir()
    binary = build_dir / "llama"
    binary.write_text(
        f"#!{sys.executable}\nimport sys\nif '--version' in sys.argv:\n"
        f"    print('{revision}')\n    sys.exit(0)\n" + UPSTREAM
    )
    binary.chmod(0o700)
    options = {k: "--" + k for k in ("model", "host", "port", "ctx", "gpu_layers",
                                     "split_mode", "parallel", "tensor_split")}
    # Intentionally omit `schema` to prove v1 manifest compatibility from wheel
    (build_dir / "manifest.json").write_text(json.dumps(dict(
        revision=revision, cuda_arch=75, argv=["llama"], options=options,
    )))
    smi = vm_dir / "nvidia-smi"
    smi.write_text(
        "#!/bin/sh\ncase \"$1\" in\n"
        "*gpu=name) printf 'Tesla T4\\nTesla T4\\n';;\n"
        "*uuid,index) printf 'A, 0\\nB, 1\\n';;\n"
        "*compute-apps*) printf '%s, A, 42\\n%s, B, 42\\n' \"$PPID\" \"$PPID\";;\nesac\n"
    )
    smi.chmod(0o700)

    proxy_port = _free_port()
    qwen_home = work / "qwen_home"
    qwen_env = dict(
        os.environ,
        PYTHONPATH=str(target),
        KGL_HOME=str(qwen_home),
        KGL_WORKDIR=str(vm_dir),
        QWEN_STATIC_DIR=str(ui_dir),
        PATH=str(vm_dir) + os.pathsep + str(target / "bin") + os.pathsep + os.environ.get("PATH", ""),
    )

    driver = f"""
import json, os, sys, urllib.request
from pathlib import Path
sys.path.insert(0, {str(app_dir)!r})

import kgl
assert Path(kgl.__file__).resolve().is_relative_to(Path({str(target.resolve())!r})), kgl.__file__

import launch, ready, proxy
from kgl import Settings
from kgl.desktop import Launcher

ready.INSTALL_DIR = {str(vm_dir)!r}
proxy.PORT = {proxy_port}
proxy.URL = "http://127.0.0.1:{proxy_port}"

home = Path({str(qwen_home)!r})
settings = Settings(home=home, workdir={str(vm_dir)!r})
app = launch.Qwen(settings)
launcher = Launcher(home, app)

# 1. Full attach -> prepare (input, build, worker, health) -> proxy -> ready
rec = launcher.execute("attach", "owner/qwen-wheel", {fake_url!r})
try:
    assert rec.phase == "ready", rec
    assert rec.owned_worker and rec.proxy_owned and rec.proxy_pid > 0

    # 2. Verify real proxy serves standalone UI, /ready, and /v1/chat/completions
    with urllib.request.urlopen(proxy.URL + "/", timeout=5) as page:
        assert b"qwen-wheel-chat" in page.read()
    with urllib.request.urlopen(proxy.URL + "/ready", timeout=5) as ready_resp:
        ready_data = json.loads(ready_resp.read())
        assert ready_resp.status == 200 and ready_data["health"]["instance"] == rec.owned_worker
    chat_req = urllib.request.Request(
        proxy.URL + "/v1/chat/completions",
        json.dumps({{"model": "qwen-local", "messages": [{{"role": "user", "content": "ping"}}], "stream": False}}).encode(),
        {{"Content-Type": "application/json"}},
    )
    with urllib.request.urlopen(chat_req, timeout=15) as reply:
        content = json.loads(reply.read())["choices"][0]["message"]["content"]
        assert isinstance(content, str) and len(content) > 0, content

    # 3. Reuse: same worker instance and same proxy PID
    reused = launcher.execute("start", "owner/qwen-wheel")
    assert reused.phase == "ready"
    assert reused.worker == rec.worker
    assert reused.proxy_pid == rec.proxy_pid
    assert reused.proxy_action == "reused"

    # 4. Stop worker and detach -> both worker and proxy stopped cleanly
    stopped = launcher.execute("stop-worker")
    assert stopped.phase == "worker-stopped" and not stopped.worker
    detached = launcher.execute("detach")
    assert detached.phase == "idle"
    assert launcher.sessions.load() is None
    try:
        os.waitpid(rec.proxy_pid, os.WNOHANG)
    except ChildProcessError:
        pass
    try:
        os.kill(rec.proxy_pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError(f"Qwen proxy PID {{rec.proxy_pid}} was not stopped on detach")
finally:
    cur = launcher.read()
    if cur.owned_worker:
        try:
            launcher.execute("stop-worker")
        except Exception:
            pass
    if cur.phase != "idle":
        try:
            launcher.execute("detach")
        except Exception:
            pass
"""
    orig_path = os.environ.get("PATH", "")
    os.environ["PATH"] = str(vm_dir) + os.pathsep + orig_path
    try:
        subprocess.run([sys.executable, "-c", driver], cwd=app_dir, env=qwen_env, check=True, timeout=60)
    finally:
        os.environ["PATH"] = orig_path


def _run_m1_to_m2_upgrade_check(root: Path, work: Path, target_m2: Path, fake_url: str) -> None:
    """Start gateway with M1 baseline wheel, then operate/reuse/stop it using the M2 wheel."""
    src_m1 = work / "source_m1"
    src_m1.mkdir()
    archive = subprocess.check_output(
        ["git", "archive", M1_BASELINE_REV, "src/kgl", "LICENSE", "README.md", "pyproject.toml"],
        cwd=root,
    )
    subprocess.run(["tar", "-x", "-C", str(src_m1)], input=archive, check=True)
    wheel_m1_dir = work / "wheel_m1"
    wheel_m1_dir.mkdir()
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index", str(src_m1)],
        cwd=wheel_m1_dir, check=True, stdout=subprocess.DEVNULL,
    )
    target_m1 = work / "install_m1"
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", "--target", str(target_m1),
         str(next(wheel_m1_dir.glob("*.whl")))],
        cwd=work, check=True, stdout=subprocess.DEVNULL,
    )

    upgrade_home = work / "upgrade_home"
    upgrade_remote = work / "upgrade_remote"
    upgrade_remote.mkdir()
    env_m1 = dict(os.environ, PYTHONPATH=str(target_m1), KGL_HOME=str(upgrade_home), KGL_WORKDIR=str(upgrade_remote))
    env_m2 = dict(os.environ, PYTHONPATH=str(target_m2), KGL_HOME=str(upgrade_home), KGL_WORKDIR=str(upgrade_remote))
    port = _free_port()

    def run_cli(target_dir: Path, env: dict[str, str], *args: str, data: str = "") -> str:
        return subprocess.run(
            [str(target_dir / "bin/kgl"), *args], input=data, text=True,
            stdout=subprocess.PIPE, cwd=work / "empty_cwd", env=env, timeout=45, check=True,
        ).stdout

    # 1. Start echo gateway using M1 wheel
    run_cli(target_m1, env_m1, "connect", "--proxy-url", "-", data=fake_url + "\n")
    try:
        run_cli(target_m1, env_m1, "serve", "start", "--backend", "echo", "--port", str(port))
        m1_status = json.loads(run_cli(target_m1, env_m1, "serve", "status"))
        m1_instance = m1_status["health"]["instance"]
        assert m1_status["state"] == "ready" and m1_instance

        # 2. Switch to M2 wheel against the SAME running M1 gateway & session store
        m2_status = json.loads(run_cli(target_m2, env_m2, "serve", "status"))
        assert m2_status["state"] == "ready"
        assert m2_status["health"]["instance"] == m1_instance

        m2_infer = json.loads(run_cli(target_m2, env_m2, "infer", "--json", "upgrade-ping"))
        assert m2_infer["text"] == "echo: upgrade-ping"

        # Reuse running M1 gateway from M2 wheel
        run_cli(target_m2, env_m2, "serve", "start", "--backend", "echo", "--port", str(port))
        m2_after_reuse = json.loads(run_cli(target_m2, env_m2, "serve", "status"))
        assert m2_after_reuse["health"]["instance"] == m1_instance

        # Stop running M1 gateway cleanly from M2 wheel
        stop_out = json.loads(run_cli(target_m2, env_m2, "serve", "stop"))
        assert stop_out["stopped"] is True and stop_out["status"] == "stopped"
    finally:
        run_cli(target_m2, env_m2, "stop")


def _run_sam3_fixture_flow(work: Path, target: Path, env: dict[str, str]) -> None:
    """Verify SAM3-style HTTP binary service via installed `kgl forward` from base wheel."""
    slow_hits = {"count": 0}

    class Sam3Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/readyz":
                body = b'{"status":"ready"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_POST(self):
            size = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(size)
            if self.path == "/v1/predict":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/slow":
                slow_hits["count"] += 1
                time.sleep(0.8)
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"ok")
                except BrokenPipeError:
                    pass
                return
            self.send_error(500)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Sam3Fixture)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    forward_port = _free_port()
    fw_env = {**env, "KGL_CHUNK_KB": "1", "KGL_REQUEST_BYTES": "65536"}
    fw_proc = subprocess.Popen(
        [
            str(target / "bin/kgl"), "forward",
            "--remote-port", str(upstream.server_port),
            "--listen", f"127.0.0.1:{forward_port}",
            "--timeout", "0.35",
        ],
        cwd=work / "empty_cwd",
        env=fw_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                conn = HTTPConnection("127.0.0.1", forward_port, timeout=2)
                conn.request("GET", "/readyz")
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                if resp.status == 200 and body == b'{"status":"ready"}':
                    break
            except Exception:
                time.sleep(0.1)
        else:
            raise AssertionError("kgl forward did not become ready")

        for payload in (b"small-binary", bytes(range(256)) * 16):
            conn = HTTPConnection("127.0.0.1", forward_port, timeout=15)
            conn.request("POST", "/v1/predict", payload, {"Content-Type": "application/octet-stream"})
            resp = conn.getresponse()
            got = resp.read()
            conn.close()
            assert resp.status == 200 and got == payload

        conn = HTTPConnection("127.0.0.1", forward_port, timeout=10)
        conn.request("POST", "/boom", b"x")
        assert conn.getresponse().status == 500
        conn.close()

        conn = HTTPConnection("127.0.0.1", forward_port, timeout=10)
        conn.request("POST", "/v1/predict", b"x" * 70000)
        assert conn.getresponse().status == 413
        conn.close()

        conn = HTTPConnection("127.0.0.1", forward_port, timeout=10)
        conn.request("POST", "/slow", b"x")
        assert conn.getresponse().status == 504
        conn.close()
        assert slow_hits["count"] == 1
    finally:
        fw_proc.terminate()
        fw_proc.wait(timeout=5)
        conn = HTTPConnection("127.0.0.1", upstream.server_port, timeout=2)
        conn.request("GET", "/readyz")
        assert conn.getresponse().status == 200
        conn.close()
        upstream.shutdown()
        upstream.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, help="test this existing wheel")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        def pip(*args):
            subprocess.run([sys.executable, "-m", "pip", *args], cwd=work, check=True)

        wheel = args.wheel
        if wheel is None:
            source = work / "source"
            shutil.copytree(root / "src/kgl", source / "src/kgl", symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("LICENSE", "README.md", "pyproject.toml"):
                shutil.copy(root / name, source)
            pip("wheel", "--no-deps", "--no-build-isolation", "--no-index", str(source))
            wheel = next(work.glob("*.whl"))
        wheel = wheel.resolve(strict=True)
        print(f"Testing {wheel.name} SHA-256 {hashlib.sha256(wheel.read_bytes()).hexdigest()}", flush=True)
        target = work / "install"
        pip("install", "--no-index", "--no-deps", "--target", str(target), str(wheel))
        assert not (target / "kgl/proxy/demo.html").exists()
        assert not (target / "kgl/presets").exists()
        assert (target / "kgl/remote/snippets/infer.py").is_file()
        assert (target / "kgl/remote/snippets/forward.py").is_file()
        assert (target / "kgl/vm/backends/python.py").is_file()
        assert (target / "kgl" / "vm" / "backends" / "llama.py").is_file()
        license_paths = list(target.glob("kgl-*.dist-info/**/LICENSE"))
        assert len(license_paths) == 1
        assert license_paths[0].read_bytes() == (root / "LICENSE").read_bytes()

        env = dict(os.environ, PYTHONPATH=str(target), KGL_HOME=str(work / "home"),
                   KGL_WORKDIR=str(work / "remote"))
        subprocess.run([sys.executable, "-S", "-c",
                        "import sys; import kgl.cli; kgl.cli.build_parser(); "
                        "assert {'torch', 'transformers', 'kgl.vm.gateway'}.isdisjoint(sys.modules)"],
                       cwd=work, env=env, check=True)

        _check_qwen_public_imports(root, target)
        _run_d4_preset_and_manifest_checks(work, target, env)

        def cli(*args, data=""):
            return subprocess.run([str(target / "bin/kgl"), *args], input=data, text=True,
                                  stdout=subprocess.PIPE, cwd=work, env=env, timeout=45, check=True).stdout

        version = subprocess.check_output(
            [sys.executable, "-S", "-c",
             "import kgl; from importlib.metadata import version; "
             "assert kgl.__version__ == version('kgl'); print(kgl.__version__)"],
            cwd=work, env=env, text=True,
        ).strip()
        assert cli("--version").strip() == f"kgl {version}"
        assert wheel.name.split("-")[1] == version
        cli("--help")
        fake = FakeJupyter()
        try:
            cli("connect", "--proxy-url", "-", data=fake.url + "\n")
            port = _free_port()
            try:
                cli("serve", "start", "--backend", "echo", "--port", str(port))
                assert json.loads(cli("infer", "--json", "ping"))["text"] == "echo: ping"
            finally:
                cli("stop")

            # D4 manifest pre-start rejection & SAM3 fixture via installed wheel
            cli("connect", "--proxy-url", "-", data=fake.url + "\n")
            try:
                _run_manifest_schema_prestart_check(work, target, env)
                _run_sam3_fixture_flow(work, target, env)
            finally:
                cli("stop")

            # Real Qwen app (launch.py + ready.py + proxy.py) from wheel outside checkout
            _run_real_qwen_from_wheel(root, work, target, fake.url)

            # Upgrade check: M1 baseline wheel gateway -> M2 wheel status/infer/reuse/stop
            _run_m1_to_m2_upgrade_check(root, work, target, fake.url)
        finally:
            fake.stop()
        print("wheel smoke OK (CLI + D4 + real Qwen + SAM3 fixture + M1->candidate upgrade)")


if __name__ == "__main__":
    main()
