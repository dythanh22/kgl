"""M1 worker lifecycle tests across Python API and CLI."""
from __future__ import annotations

import ast
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import socket
import tempfile
import unittest
from unittest.mock import patch

from kgl import (
    KglError,
    Runtime,
    ServeError,
    SessionStore,
    Settings,
    StartRequest,
    StartResult,
    StopResult,
    start_worker,
    stop_worker,
    worker_health,
)
from kgl.cli.app import main as cli_main
from kgl.client.model_fetch import fetch_model
from kgl.client.serve_manager import ServeManager
from kgl.core.errors import AuthError, ConnectionLost, KernelGone, NoSession
from kgl.core.state import ServeRecord, Session
from kgl.desktop import Launcher
from .support import FakeEnvTest


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat_path = Path("/proc") / str(pid) / "stat"
    if stat_path.exists():
        try:
            state = stat_path.read_text().rsplit(")", 1)[1].split()[0]
            return state != "Z"
        except OSError:
            return False
    return True


class WorkerLifecycleTests(FakeEnvTest):
    def setUp(self):
        super().setUp()
        self.store = SessionStore(Path(self.home))
        self.store.save(self.session)
        self.port = _free_port()
        self._tracked_pids: set[int] = set()

    def _record_gateway_pid(self) -> int | None:
        meta_path = Path(self.workdir) / ".kgl" / "serve.json"
        if meta_path.is_file():
            pid = json.loads(meta_path.read_text()).get("pid")
            if isinstance(pid, int):
                self._tracked_pids.add(pid)
                return pid
        return None

    def tearDown(self):
        try:
            self._record_gateway_pid()
            # Stop any live gateway while FakeJupyter, Runtime, and workdir are still active.
            # Do not swallow cleanup errors: a leaked worker must fail the test.
            ServeManager(self.rt, self.port).stop()
            for pid in sorted(self._tracked_pids):
                self.assertFalse(_pid_alive(pid), f"gateway PID {pid} was leaked after teardown")
        finally:
            super().tearDown()

    def test_start_new_reuse_no_wait_and_on_start_before_ready(self):
        events = []

        def on_start(sess, res):
            events.append((sess.serve.state, sess.serve.instance, res.instance, res.started, res.state))

        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)
        first = start_worker(self.rt, self.store, self.session, req, on_start=on_start)
        self._record_gateway_pid()
        self.assertIsInstance(first, StartResult)
        self.assertTrue(first.started)
        self.assertEqual(first.state, "ready")
        self.assertEqual(first.health["backend"], "echo")
        self.assertEqual(events, [("starting", first.instance, first.instance, True, "starting")])
        saved = self.store.load()
        self.assertEqual((saved.serve.state, saved.serve.instance), ("ready", first.instance))

        # Reuse with identical config
        events.clear()
        reused = start_worker(self.rt, self.store, self.session, req, on_start=on_start)
        self.assertFalse(reused.started)
        self.assertEqual(reused.instance, first.instance)
        self.assertEqual(reused.state, "ready")
        self.assertEqual(events, [("starting", first.instance, first.instance, False, "starting")])

        # Reuse with wait=False
        no_wait = start_worker(
            self.rt, self.store, self.session,
            StartRequest(backend="echo", port=self.port, wait=False),
        )
        self.assertFalse(no_wait.started)
        self.assertEqual(no_wait.instance, first.instance)
        self.assertEqual(no_wait.state, "starting")
        self.assertIsNone(no_wait.health)

    def test_request_bytes_conflict_cli_exit_4_and_forward_env_isolation(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)
        first = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()

        # Different request_bytes must conflict with coded error and preserve running worker
        other_settings = replace(self.settings, request_bytes=self.settings.request_bytes * 2)
        other_rt = Runtime(self.session, other_settings)
        self.addCleanup(other_rt.close)
        with self.assertRaises(ServeError) as ctx:
            start_worker(other_rt, self.store, self.session, req)
        self.assertEqual(ctx.exception.code, "config_conflict")

        # Same conflict via CLI must preserve M0 remote exit code 4
        env = {
            "KGL_HOME": self.home,
            "KGL_WORKDIR": self.workdir,
            "KGL_CHUNK_KB": "1",
            "KGL_REQUEST_BYTES": str(self.settings.request_bytes * 2),
        }
        with patch.dict("os.environ", env):
            rc = cli_main(["serve", "start", "--backend", "echo", "--port", str(self.port), "--wait-timeout", "15"])
        self.assertEqual(rc, 4)

        # Original worker still reusable under original settings
        reused = start_worker(self.rt, self.store, self.session, req)
        self.assertFalse(reused.started)
        self.assertEqual(reused.instance, first.instance)

    def test_custom_python_backend_cli_and_python_parity(self):
        handler = Path(self.workdir) / "custom_handler.py"
        handler.write_text(
            "def load(model, dtype):\n"
            "    return {'device': 'cpu'}\n"
            "def handle(payload):\n"
            "    return {'echo': payload}\n"
        )

        req = StartRequest(backend="python", handler=str(handler), port=self.port, wait=True, wait_timeout=15)
        py_res = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        self.assertTrue(py_res.started)
        self.assertEqual(py_res.health["backend"], "python")

        # Same config via CLI reuses the same instance
        env = {"KGL_HOME": self.home, "KGL_WORKDIR": self.workdir, "KGL_CHUNK_KB": "1"}
        with patch.dict("os.environ", env):
            rc = cli_main([
                "serve", "start", "--backend", "python",
                "--handler", str(handler), "--port", str(self.port), "--wait-timeout", "15",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(self.store.load().serve.instance, py_res.instance)

    def test_start_failure_cleanup_for_value_error_progress_first_save_and_wait_ready(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)

        # 1. Plain ValueError inside on_start -> newly started worker is stopped
        with self.assertRaisesRegex(ValueError, "bad callback"):
            start_worker(
                self.rt, self.store, self.session, req,
                on_start=lambda s, r: (_ for _ in ()).throw(ValueError("bad callback")),
            )
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

        # 2. Error inside first progress callback -> newly started worker is stopped
        with self.assertRaisesRegex(RuntimeError, "progress failed"):
            start_worker(
                self.rt, self.store, self.session, req,
                progress=lambda line: (_ for _ in ()).throw(RuntimeError("progress failed")),
            )
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

        # 3. First store.save fails (session changed before on_start) -> newly started worker is stopped
        stale_session = replace(self.session, revision="stale-revision")
        with self.assertRaises(KglError) as first_save:
            start_worker(self.rt, self.store, stale_session, req)
        self.assertEqual(first_save.exception.code, "session_changed")
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

        # 4. wait_ready fails AND cleanup loses connection -> recovery_instance & cleanup_error attached
        with patch.object(ServeManager, "wait_ready", side_effect=ServeError("load failed")), \
                patch.object(ServeManager, "stop", side_effect=ConnectionLost("lost during cleanup", sent=True)):
            with self.assertRaises(ServeError) as wait_err:
                start_worker(self.rt, self.store, self.session, req)
        self.assertTrue(getattr(wait_err.exception, "recovery_instance", None))
        self.assertIn("lost during cleanup", getattr(wait_err.exception, "cleanup_error", ""))
        self._record_gateway_pid()
        # Clean up that live worker before next sub-case
        ServeManager(self.rt, self.port).stop()

        # 5. on_start raises KglError AND cleanup loses connection -> recovery_instance attached
        self.session = self.store.load()
        with patch.object(ServeManager, "stop", side_effect=ConnectionLost("cleanup eof", sent=True)):
            with self.assertRaises(KglError) as cb_err:
                start_worker(
                    self.rt, self.store, self.session, req,
                    on_start=lambda s, r: (_ for _ in ()).throw(KglError("cb boom")),
                )
        self.assertTrue(getattr(cb_err.exception, "recovery_instance", None))
        self.assertIn("cleanup eof", getattr(cb_err.exception, "cleanup_error", ""))
        self._record_gateway_pid()
        ServeManager(self.rt, self.port).stop()

        # 6. Reused worker is NEVER stopped when on_start or progress fails
        self.session = self.store.load()
        live = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        with self.assertRaisesRegex(ValueError, "reuse cb"):
            start_worker(
                self.rt, self.store, self.session, req,
                on_start=lambda s, r: (_ for _ in ()).throw(ValueError("reuse cb")),
            )
        with self.assertRaisesRegex(RuntimeError, "reuse progress"):
            start_worker(
                self.rt, self.store, self.session, req,
                progress=lambda line: (_ for _ in ()).throw(RuntimeError("reuse progress")),
            )
        self.assertEqual(ServeManager(self.rt, self.port).health()["health"]["instance"], live.instance)

    def test_save_after_ready_race_cleans_up_new_worker_and_preserves_reused(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)

        def hijack_session(sess, res):
            self.store.save(Session(self.session.base_url, "other-kernel"))

        with self.assertRaises(KglError) as race:
            start_worker(self.rt, self.store, self.session, req, on_start=hijack_session)
        self.assertEqual(race.exception.code, "session_changed")
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

        # Restore session, start cleanly, then race on REUSE -> worker must remain up
        self.store.save(self.session)
        live = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        with self.assertRaises(KglError) as reuse_race:
            start_worker(self.rt, self.store, self.session, req, on_start=hijack_session)
        self.assertEqual(reuse_race.exception.code, "session_changed")
        self.assertEqual(ServeManager(self.rt, self.port).health()["health"]["instance"], live.instance)

    def test_stop_stopped_absent_unconfirmed_cli_exit_3_and_legacy_stop(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)
        started = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()

        # Wrong instance rejected with instance_mismatch; worker and session preserved
        with self.assertRaises(ServeError) as bad:
            stop_worker(self.rt, self.store, self.session, instance="wrong-instance")
        self.assertEqual(bad.exception.code, "instance_mismatch")
        self.assertEqual(self.store.load().serve.instance, started.instance)

        # Lost response after send -> unconfirmed, session preserved
        with patch.object(ServeManager, "stop", side_effect=ConnectionLost("eof", sent=True)):
            unc = stop_worker(self.rt, self.store, self.session, instance=started.instance)
        self.assertIsInstance(unc, StopResult)
        self.assertEqual(unc.status, "unconfirmed")
        self.assertEqual(unc.error_code, "outcome_unknown")
        self.assertEqual(unc.instance, started.instance)
        self.assertEqual(self.store.load().serve.instance, started.instance)

        # CLI serve stop on lost connection returns EXIT_CONNECTION (3) and keeps session.serve
        env = {"KGL_HOME": self.home, "KGL_WORKDIR": self.workdir, "KGL_CHUNK_KB": "1"}
        with patch.dict("os.environ", env), \
                patch.object(ServeManager, "stop", side_effect=ConnectionLost("eof", sent=True)):
            rc = cli_main(["serve", "stop"])
        self.assertEqual(rc, 3)
        self.assertEqual(self.store.load().serve.instance, started.instance)

        # Confirmed stop -> status="stopped" with PID, session.serve cleared
        stopped = stop_worker(self.rt, self.store, self.session, instance=started.instance)
        self.assertEqual(stopped.status, "stopped")
        self.assertIsInstance(stopped.pid, int)
        self.assertIsNone(self.store.load().serve)

        # Stopping again when no process exists -> status="absent"
        absent = stop_worker(self.rt, self.store, self.session, instance=started.instance, port=self.port)
        self.assertEqual(absent.status, "absent")
        self.assertIsNone(absent.pid)

        # Legacy CLI stop when session.serve has instance=None still stops worker and clears record
        self.session = self.store.load()
        live = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        self.session.serve = ServeRecord(port=self.port, model="echo", backend="echo", instance=None)
        self.store.save(self.session, expected=self.session)
        with patch.dict("os.environ", env):
            rc = cli_main(["serve", "stop"])
        self.assertEqual(rc, 0)
        self.assertIsNone(self.store.load().serve)
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

    def test_reconnect_and_stop_from_another_workdir(self):
        started = start_worker(self.rt, self.store, self.session, StartRequest(backend="echo", port=self.port))
        env = {"KGL_HOME": self.home, "KGL_WORKDIR": str(Path(self.tmp) / "elsewhere")}
        with patch.dict(os.environ, env):
            self.assertEqual(cli_main(["connect", "--proxy-url", self.server.url,
                                       "--kernel-id", self.session.kernel_id]), 0)
            self.assertEqual(self.store.load().serve.instance, started.instance)
            legacy = self.store.load()
            legacy.serve.dir = None
            other = Runtime(legacy, Settings.from_env())
            try:
                result = stop_worker(other, self.store, legacy, instance=started.instance)
                self.assertEqual(result.status, "unconfirmed")
                self.assertEqual(self.store.load().serve.instance, started.instance)
            finally:
                other.close()
            self.assertEqual(cli_main(["serve", "stop"]), 0)
            with patch.object(ServeManager, "stop") as stop:
                self.assertNotEqual(cli_main(["serve", "stop"]), 0)
                stop.assert_not_called()
        self.assertEqual(ServeManager(self.rt, self.port).health()["state"], "down")

    def test_recover_lost_creation_reply_from_fresh_cli(self):
        req = StartRequest(backend="echo", port=self.port)
        call = self.rt.call

        def lose_reply(*args, **kwargs):
            result = call(*args, **kwargs)
            if result.get("started"):
                raise ConnectionLost("lost creation reply", sent=True)
            return result

        with patch.object(self.rt, "call", side_effect=lose_reply), self.assertRaises(ConnectionLost):
            start_worker(self.rt, self.store, self.session, req)
        metadata = Path(self.workdir) / ".kgl/serve.json"
        original = json.loads(metadata.read_text())
        self.assertEqual(self.store.load().serve.instance, original["instance"])
        env = dict(os.environ, KGL_HOME=self.home, KGL_WORKDIR=self.workdir)
        subprocess.run([sys.executable, "-m", "kgl", "serve", "start", "--backend", "echo",
                        "--port", str(self.port)], env=env, check=True, timeout=20)
        self.assertEqual(json.loads(metadata.read_text()), original)
        self.assertEqual(self.store.load().serve.state, "ready")

    def test_overlapping_starts_report_one_creator(self):
        program = """
import json, sys
from kgl import Runtime, SessionStore, Settings, StartRequest, start_worker

settings = Settings.from_env()
store = SessionStore(settings.home)
session = store.load()
print("loaded", flush=True)
input()
rt = Runtime(session, settings)
try:
    result = start_worker(rt, store, session, StartRequest(backend="echo", port=int(sys.argv[1])))
    print(json.dumps([result.instance, result.pid, result.started]))
finally:
    rt.close()
"""
        env = dict(os.environ, KGL_HOME=self.home, KGL_WORKDIR=self.workdir)
        processes = []
        try:
            for _ in range(2):
                proc = subprocess.Popen([sys.executable, "-c", program, str(self.port)], env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                processes.append(proc)
                self.assertEqual(proc.stdout.readline().strip(), "loaded")
            for proc in processes:
                proc.stdin.write("\n")
                proc.stdin.flush()
            results = [json.loads(proc.communicate(timeout=20)[0]) for proc in processes]
            self.assertEqual(results[0][:2], results[1][:2])
            self.assertEqual(sorted(result[2] for result in results), [False, True])
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()


    def test_health_ready_busy_and_wrong_instance(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)
        started = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        h = worker_health(self.rt, self.session)
        self.assertEqual(h["state"], "ready")
        self.assertEqual(h["health"]["instance"], started.instance)

        with patch.object(self.rt.client, "get_kernel", return_value={"execution_state": "busy"}):
            busy = worker_health(self.rt, self.session)
        self.assertEqual(busy, {"state": "busy", "instance": started.instance})

        self.session.serve.instance = "different-instance"
        wrong = worker_health(self.rt, self.session)
        self.assertEqual(wrong["state"], "wrong_instance")

    def test_unsupported_protocol_blocks_both_start_and_stop(self):
        req = StartRequest(backend="echo", port=self.port, wait=True, wait_timeout=15)
        started = start_worker(self.rt, self.store, self.session, req)
        self._record_gateway_pid()
        meta_path = Path(self.workdir) / ".kgl" / "serve.json"
        meta = json.loads(meta_path.read_text())
        meta["protocol"] = 1
        meta_path.write_text(json.dumps(meta))
        try:
            with self.assertRaises(ServeError) as start_err:
                start_worker(self.rt, self.store, self.session, req)
            self.assertEqual(start_err.exception.code, "unsupported_protocol")

            with self.assertRaises(ServeError) as stop_err:
                stop_worker(self.rt, self.store, self.session, instance=started.instance)
            self.assertEqual(stop_err.exception.code, "unsupported_protocol")

            # Worker, metadata, and session record must all remain intact
            self.assertEqual(self.store.load().serve.instance, started.instance)
            self.assertEqual(json.loads(meta_path.read_text())["protocol"], 1)
            self.assertEqual(ServeManager(self.rt, self.port).health()["health"]["instance"], started.instance)
        finally:
            meta["protocol"] = 2
            meta_path.write_text(json.dumps(meta))

    def test_checksum_mismatch_coded_for_both_verify_and_fetch(self):
        gguf = Path(self.workdir) / "model.gguf"
        gguf.write_bytes(b"GGUF-test-bytes")
        manifest = Path(self.workdir) / "manifest.json"
        manifest.write_text(json.dumps({"argv": ["llama-server"], "options": {}}))
        preset_data = {
            "repo": "example/model",
            "revision": "main",
            "default_quant": "Q4_K_M",
            "files": {"Q4_K_M": gguf.name},
            "checksum_file": "SHA256SUMS",
            "checksums": {"Q4_K_M": "0" * 64},
            "inputs": {"Q4_K_M": str(gguf)},
        }
        preset_path = Path(self.tmp) / "preset.json"
        preset_path.write_text(json.dumps(preset_data))

        # Path 1: verify_model via start_worker
        req = StartRequest(
            backend="llama",
            port=self.port,
            model=str(gguf),
            preset=preset_path,
            llama_manifest=str(manifest),
            wait_timeout=15,
        )
        with self.assertRaises(ServeError) as verify_err:
            start_worker(self.rt, self.store, self.session, req)
        self.assertEqual(verify_err.exception.code, "checksum_mismatch")

        # Path 1b: manifest with unknown schema rejected BEFORE creating any worker PID (both wait & no-wait)
        bad_manifest = Path(self.workdir) / "bad-manifest.json"
        bad_manifest.write_text(json.dumps({"schema": 99, "argv": ["llama-server"], "options": {}}))
        for wait_flag in (True, False):
            bad_req = StartRequest(
                backend="llama",
                port=self.port,
                model=str(gguf),
                llama_manifest=str(bad_manifest),
                wait=wait_flag,
                wait_timeout=15,
            )
            with self.assertRaises(ServeError) as schema_err:
                start_worker(self.rt, self.store, self.session, bad_req)
            self.assertEqual(schema_err.exception.code, "unsupported_schema")
            self.assertIsNone(self.store.load().serve)
            self.assertFalse((Path(self.workdir) / ".kgl" / "serve.json").exists())

        # Path 2: fetch_model on attached file with mismatched checksum
        input_dir = Path(self.tmp) / "fake_input"
        input_dir.mkdir()
        (input_dir / gguf.name).write_bytes(b"corrupted-gguf")
        from kgl.client.model_fetch import vm_operation
        with self.assertRaises(ServeError) as fetch_err:
            vm_operation(
                self.rt,
                "fetch",
                {
                    "repo": "example/model",
                    "quant": "Q4_K_M",
                    "directory": str(Path(self.tmp) / "cache"),
                    "revision": "main",
                    "filename": gguf.name,
                    "checksum_file": "SHA256SUMS",
                    "expected_hash": "0" * 64,
                    "input_root": str(input_dir),
                },
                15,
                lambda stream, text: None,
            )
        self.assertEqual(fetch_err.exception.code, "checksum_mismatch")

    def test_generic_launcher_workload_without_proxy_phase(self):
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir)
            events = []

            class SimpleApp:
                def connect(self, url):
                    SessionStore(home).save(Session(url, "k1"))

                def prepare(self, session, phase, recorded, rec, record_proxy):
                    phase("worker")
                    session.serve = ServeRecord(8000, "echo", "echo", instance="inst-1")
                    SessionStore(home).save(session, expected=session)
                    recorded(session, {"instance": "inst-1", "started": True})

            launcher = Launcher(home, SimpleApp())
            rec = launcher.execute("attach", "owner/book", "http://127.0.0.1:9999/?token=t", events.append)
            self.assertEqual(rec.phase, "ready")
            self.assertEqual(rec.owned_worker, "inst-1")
            self.assertFalse(rec.proxy_owned)
            self.assertNotIn("proxy", [e["phase"] for e in events])

    def test_error_default_codes_and_qwen_has_no_cli_imports(self):
        self.assertEqual(NoSession("x").code, "no_session")
        self.assertEqual(AuthError("x").code, "auth_failed")
        self.assertEqual(KernelGone("x").code, "kernel_gone")
        self.assertEqual(ConnectionLost("x", sent=True).code, "outcome_unknown")
        self.assertIsNone(ConnectionLost("x", sent=False).code)

        qwen_dir = Path(__file__).resolve().parents[1] / "examples/qwen35b-llama"
        for py_file in sorted(qwen_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name == "kgl.cli" or alias.name.startswith("kgl.cli."),
                            f"{py_file.name} imports {alias.name}",
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(
                        node.module == "kgl.cli" or node.module.startswith("kgl.cli."),
                        f"{py_file.name} imports {node.module}",
                    )


if __name__ == "__main__":
    unittest.main()
