"""Offline launcher contracts. All sessions and ownership records are synthetic."""
from contextlib import nullcontext
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

from kgl.core.state import Session, ServeRecord
from kgl.desktop.kaggle import KaggleAdapterError, KaggleSessions
from kgl.desktop.launcher import Launcher, LaunchError, parse_notebook

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")
EXAMPLE = ROOT / "examples/qwen35b-llama"
SECRET = "https://example.invalid/?token=fixture-secret"


class LauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.app = Mock()
        self.launcher = Launcher(self.home, self.app)
        self.app.connect.side_effect = lambda url: self.launcher.sessions.save(Session(url, "kernel"))
        self.started = True
        self.app.prepare.side_effect = self.prepare
        self.app.proxy.return_value = ("started", 123, "567")
        self.events = []

    def prepare(self, session, phase, recorded, rec, record_proxy):
        for name in ("input", "build", "worker"):
            phase(name)
        session.serve = ServeRecord(8000, "model", "llama", instance="instance")
        self.launcher.sessions.save(session, expected=session)
        recorded(session, dict(instance="instance", started=self.started))
        phase("health")
        phase("proxy")
        record_proxy(*self.app.proxy(session, rec))

    def attach(self):
        return self.launcher.execute("attach", "account/book", SECRET, self.events.append)

    def test_restart_reuse_stop_and_detach(self):
        rec = self.attach()
        self.assertEqual(rec.phase, "ready")
        self.assertEqual(rec.owned_worker, "instance")
        self.assertEqual(self.launcher.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("fixture-secret", self.launcher.path.read_text() + str(self.events))
        self.launcher = Launcher(self.home, self.app)
        self.started = False
        self.app.proxy.return_value = ("reused", 123, "567")
        again = self.launcher.execute("start", rec.notebook)
        with self.assertRaisesRegex(LaunchError, "session changed"):
            self.launcher.execute("stop-worker", expected_run="previous-attachment")
        self.app.stop.assert_not_called()
        self.assertEqual(again.owned_worker, "instance")
        self.assertTrue(again.proxy_owned)
        self.assertEqual(self.launcher.execute("stop-worker").phase, "worker-stopped")
        self.app.stop.assert_called_once()
        self.assertEqual(self.launcher.execute("detach").phase, "idle")
        self.app.stop_proxy.assert_called_once()
        self.assertIsNone(self.launcher.sessions.load())

    def test_foreign_worker_and_changed_revision(self):
        self.started = False
        self.attach()
        with self.assertRaises(LaunchError):
            self.launcher.execute("stop-worker")
        self.app.stop.assert_not_called()
        self.launcher.sessions.save(Session(SECRET, "other"))
        with self.assertRaises(LaunchError):
            self.launcher.execute("detach")
        self.app.stop_proxy.assert_not_called()
        self.assertEqual(self.launcher.sessions.load().kernel_id, "other")

    def test_cancel_after_start_before_proxy(self):
        cancel = threading.Event()

        def emit(event):
            if event["phase"] == "worker":
                cancel.set()

        with self.assertRaisesRegex(LaunchError, "cancelled"):
            self.launcher.execute("attach", "a/b", SECRET, emit, cancel)
        self.assertEqual(self.launcher.read().error_code, "cancelled")
        self.assertEqual(self.launcher.read().owned_worker, "instance")
        self.app.proxy.assert_not_called()

    def test_crash_lock_and_schema(self):
        record = self.attach()
        self.launcher.save(replace(record, phase="worker"))
        with self.launcher.lock():
            with self.assertRaisesRegex(LaunchError, "running"):
                Launcher(self.home, self.app).execute("attach", "other/book", SECRET)
        self.assertEqual(self.launcher.status().phase, "unknown")
        self.launcher.path.write_text('{"schema":2}')
        with self.assertRaisesRegex(LaunchError, "Inspect launcher.json"):
            self.launcher.execute("start", "a/b")
        self.assertEqual(self.launcher.path.read_text(), '{"schema":2}')

    def test_killed_launcher_releases_lock_with_child_alive(self):
        code = """
import subprocess, sys, time
from kgl.desktop.launcher import Launcher, Record
with Launcher(sys.argv[1], None).lock():
    Launcher(sys.argv[1], None).save(Record(notebook="a/b", source="attached", phase="connect"))
    subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                     stdout=subprocess.DEVNULL, close_fds=True)
    print("locked", flush=True)
    time.sleep(30)
"""
        with subprocess.Popen([sys.executable, "-c", code, str(self.home)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as owner:
            try:
                self.assertEqual(owner.stdout.readline().strip(), "locked")
                with self.assertRaises(LaunchError), self.launcher.lock():
                    pass
            finally:
                owner.kill()
                owner.wait()
            # The child still has its stdin pipe open until Popen exits the context.
            with self.launcher.lock():
                pass
            self.assertEqual(self.launcher.status().error_code, "interrupted_connect")

    def test_unverified_gpu_operations_are_blocked(self):
        for action in ("start", "end-session"):
            with self.assertRaisesRegex(LaunchError, "M0"):
                self.launcher.execute(action, "owner/book")
        self.assertFalse(self.app.mock_calls)

    def test_create_504_sets_create_uncertain_and_blocks_duplicate_start(self):
        class Fake504(Exception):
            response = type("R", (), {"status_code": 504})()

        class FakeKernelsClient:
            def get_kernel(self, req):
                meta = type("M", (), {
                    "enable_gpu": True, "ref": "owner/book", "kernel_type": "notebook",
                    "language": "python", "enable_internet": True, "machine_shape": "NvidiaTeslaT4",
                    "docker_image": None,
                })()
                return type("Resp", (), {"metadata": meta})()

            def create_kernel_session(self, req):
                raise Fake504("504 Gateway Timeout")

        class FakeClient:
            def __enter__(self):
                self.kernels = type("K", (), {"kernels_api_client": FakeKernelsClient()})()
                return self

            def __exit__(self, *args):
                return False

        from kgl.desktop import KaggleSessions
        launcher = Launcher(self.home, self.app, kaggle=KaggleSessions(client_factory=FakeClient))
        with self.assertRaises(LaunchError):
            launcher.execute("start", "owner/book")
        rec = launcher.read()
        self.assertEqual((rec.phase, rec.error_code), ("unknown", "create_uncertain"))
        with self.assertRaises(LaunchError):
            launcher.execute("start", "other/book")

    def test_recover_legacy_qwen_schema_1_record(self):
        self.launcher.path.write_text(json.dumps({
            "schema": 1,
            "notebook": "owner/qwen",
            "run": "legacy-run",
            "source": "attached",
            "phase": "proxy",
            "kernel": "k1",
            "revision": "r1",
            "worker": "w1",
            "owned_worker": "w1",
            "proxy_pid": 99999,
            "proxy_birth": "1234",
            "proxy_owned": True,
        }))
        status = self.launcher.status()
        self.assertEqual(status.phase, "unknown")
        self.assertEqual(status.error_code, "interrupted_proxy")
        self.assertEqual(status.owned_worker, "w1")

    def test_cancel_without_operation_or_with_active_op_and_dead_url_stays_unconfirmed(self):
        from kgl.desktop import KaggleSessions, Record

        class FakeKernels:
            def cancel_kernel_session(self, req):
                return type("Resp", (), {"error_message": ""})()

        class FakeOps:
            def __init__(self, done):
                self.done = done
                self.calls = 0

            def get_operation(self, req):
                self.calls += 1
                return {"done": self.done, "error": {"code": 1} if self.done else None}

        # Case 1: session_id=42 only (missing both operation and URL) -> cancel_unconfirmed, record preserved
        ops1 = FakeOps(done=False)

        class FakeClient1:
            def __enter__(self):
                self.kernels = type("K", (), {"kernels_api_client": FakeKernels()})()
                self.common = type("C", (), {"operations_client": ops1})()
                return self

            def __exit__(self, *args):
                return False

        launcher1 = Launcher(self.home, self.app, kaggle=KaggleSessions(client_factory=FakeClient1))
        launcher1.save(Record(notebook="owner/book", run="r1", source="created",
                              phase="unknown", operation="", session_id=42))
        with self.assertRaises(LaunchError):
            launcher1.execute("end-session")
        rec1 = launcher1.read()
        self.assertEqual((rec1.phase, rec1.error_code, rec1.session_id), ("unknown", "cancel_unconfirmed", 42))

        # Case 2: session_id=42 + operation + unreachable URL while operation is still not done -> cancel_unconfirmed
        ops2 = FakeOps(done=False)

        class FakeClient2:
            def __enter__(self):
                self.kernels = type("K", (), {"kernels_api_client": FakeKernels()})()
                self.common = type("C", (), {"operations_client": ops2})()
                return self

            def __exit__(self, *args):
                return False

        kaggle2 = KaggleSessions(client_factory=FakeClient2)
        orig_cancel = kaggle2.cancel
        kaggle2.cancel = lambda sid, op="", url="": orig_cancel(sid, op, url, timeout=0.15)
        launcher2 = Launcher(self.home, self.app, kaggle=kaggle2)
        launcher2.sessions.save(Session("http://127.0.0.1:1/?token=dead", "k1"))
        s = launcher2.sessions.load()
        launcher2.save(Record(notebook="owner/book", run="r2", source="created",
                              phase="ready", operation="ops/42", session_id=42,
                              kernel=s.kernel_id, revision=s.revision))
        with self.assertRaises(LaunchError):
            launcher2.execute("end-session")
        rec2 = launcher2.read()
        self.assertEqual((rec2.phase, rec2.error_code, rec2.session_id), ("unknown", "cancel_unconfirmed", 42))
        self.assertGreaterEqual(ops2.calls, 1)

    def test_notebook_url_saved_config_and_auto_session_lifecycle(self):
        self.assertEqual(parse_notebook("https://www.kaggle.com/code/Owner_1/Test-KGL/edit?x=1"), "owner_1/test-kgl")
        self.assertEqual(parse_notebook("kaggle.com/kernels/owner/book/"), "owner/book")
        self.assertEqual(parse_notebook("https://example.com/code/owner/book"), "")
        self.assertEqual(parse_notebook("test-kgl"), "")

        # Contract fixture mirroring sanitized M0 live responses (kagglesdk==0.1.38, 2026-11-27).
        class FakeOp(dict):
            @classmethod
            def to_dict(cls, instance):
                return dict(instance)

        kclient = Mock()
        oclient = Mock()
        kclient.get_kernel.return_value = Mock(metadata=Mock(
            ref="owner/test-kgl", kernel_type="notebook", language="python",
            enable_gpu=True, enable_internet=True, machine_shape="NvidiaTeslaT4", docker_image="img",
        ))
        kclient.create_kernel_session.return_value = FakeOp(
            name="operations/create-kernel-session/100001",
            metadata={"kernelSessionId": 100001},
        )
        oclient.get_operation.side_effect = [
            FakeOp(name="operations/create-kernel-session/100001", done=False),
            FakeOp(name="operations/create-kernel-session/100001", done=True, response={
                "jupyterUrl": "https://kkb.invalid/base",
                "tokenizedJupyterUrl": SECRET,
            }),
            FakeOp(name="operations/create-kernel-session/100001", done=True, error={"code": 1}),
        ]
        kclient.cancel_kernel_session.return_value = Mock(error_message="")
        ctx = Mock()
        ctx.__enter__ = Mock(return_value=Mock(
            kernels=Mock(kernels_api_client=kclient), common=Mock(operations_client=oclient),
        ))
        ctx.__exit__ = Mock(return_value=False)
        sdk = KaggleSessions(client_factory=lambda: ctx)
        auto = Launcher(self.home, self.app, kaggle=sdk)

        with patch("kgl.desktop.kaggle.time.sleep"):
            rec = auto.execute("start", "https://www.kaggle.com/code/Owner/Test-KGL/")
        self.assertEqual((rec.phase, rec.source, rec.notebook, rec.session_id),
                         ("ready", "created", "owner/test-kgl", 100001))
        self.assertEqual(auto.saved_notebook(), "owner/test-kgl")
        auto.remember_notebook("owner/second-book")
        auto.remember_notebook("owner/test-kgl")
        self.assertEqual(auto.recent_notebooks(), ["owner/test-kgl", "owner/second-book"])
        self.assertEqual(auto.saved_language(), "vi")
        auto.remember_language("en")
        self.assertEqual(auto.saved_language(), "en")
        self.assertEqual(auto.saved_notebook(), "owner/test-kgl")
        auto.remember_language("vi")
        self.assertIsNone(auto.quota())
        auto.kaggle = Mock(quota=Mock(return_value={"remaining_s": 3600.0, "total_s": 108000.0}))
        self.assertEqual(auto.quota()["remaining_s"], 3600.0)
        auto.kaggle = sdk
        self.assertNotIn("fixture-secret", auto.path.read_text())
        # Created GPU session must use end-session, never local-only detach.
        with self.assertRaisesRegex(LaunchError, "end-session"):
            auto.execute("detach")
        with patch("kgl.desktop.kaggle.JupyterClient.list_kernels", side_effect=LaunchError("gone")):
            ended = auto.execute("end-session")
        self.assertEqual((ended.phase, ended.notebook, ended.session_id), ("idle", "owner/test-kgl", 0))
        self.assertEqual(auto.status().notebook, "owner/test-kgl")
        kclient.cancel_kernel_session.assert_called_once()

        # Startup failure after session creation automatically cancels the new GPU session; unconfirmed cancel keeps ID.
        kclient.create_kernel_session.return_value = FakeOp(
            name="operations/create-kernel-session/100002", metadata={"kernelSessionId": 100002},
            done=True, response={"tokenizedJupyterUrl": SECRET},
        )
        self.app.prepare.side_effect = RuntimeError("boom")
        oclient.get_operation.side_effect = [FakeOp(name="operations/create-kernel-session/100002", done=True, error={"code": 1})]
        with patch("kgl.desktop.kaggle.JupyterClient.list_kernels", side_effect=LaunchError("gone")), \
                self.assertRaises(LaunchError):
            auto.execute("start")  # Uses saved_notebook() without re-specifying --notebook
        self.assertEqual((auto.read().phase, auto.read().session_id), ("idle", 0))

        # Lost HTTP response during CreateKernelSession leaves unknown state so user does not double-allocate.
        kclient.create_kernel_session.side_effect = OSError("socket reset")
        with self.assertRaisesRegex(LaunchError, "Lost response"):
            auto.execute("start")
        self.assertEqual((auto.read().phase, auto.read().error_code), ("unknown", "create_uncertain"))

    def test_pending_allocation_past_five_minutes_and_cancel(self):
        ops = Mock()
        client = Mock(common=Mock(operations_client=ops))
        sdk = KaggleSessions(client_factory=lambda: nullcontext(client))
        op_name = "operations/create-kernel-session/42"
        pending = {"name": op_name, "done": False}
        ready = {"name": op_name, "done": True, "response": {"jupyterUrl": SECRET}}
        elapsed = 0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        ops.get_operation.side_effect = lambda req: ready if elapsed >= 420 else pending
        with patch("kgl.desktop.kaggle.time.monotonic", side_effect=lambda: elapsed), \
                patch("kgl.desktop.kaggle.time.sleep", side_effect=advance):
            progress = Mock()
            self.assertEqual(sdk.poll(op_name, interval=3, progress=progress), (42, SECRET))
            reports = [call.args for call in progress.call_args_list]
            self.assertEqual([(sid, elapsed) for sid, elapsed, _ in reports],
                             [(42, second) for second in range(0, 420, 30)])
        self.assertEqual(elapsed, 420)
        self.assertTrue(all(call.args[0].name == op_name for call in ops.get_operation.call_args_list))

        cancel = threading.Event()

        def pending_then_cancel(req):
            cancel.set()
            return pending

        ops.get_operation.side_effect = pending_then_cancel
        sdk.create = Mock(return_value=(op_name, 42, ""))
        sdk.cancel = Mock()
        auto = Launcher(self.home, self.app, kaggle=sdk)
        with self.assertRaisesRegex(LaunchError, "cancelled"):
            auto.execute("start", "owner/demo", cancel=cancel)
        sdk.create.assert_called_once_with("owner/demo")
        sdk.cancel.assert_called_once_with(42, op_name, "")
        self.assertEqual(auto.read().phase, "idle")
        self.app.connect.assert_not_called()

    def test_cancel_pending_operation_without_session_id(self):
        sdk = Mock()
        sdk.operation_stopped.return_value = False
        sdk.create.return_value = ("operations/pending", 0, "")
        sdk.poll.side_effect = KaggleAdapterError("cancelled", "cancelled")
        launcher = Launcher(self.home, self.app, sdk)
        with self.assertRaises(LaunchError):
            launcher.execute("start", "owner/book")
        self.assertEqual((launcher.read().phase, launcher.read().operation), ("unknown", "operations/pending"))
        with self.assertRaises(LaunchError):
            launcher.execute("detach")
        sdk.poll.side_effect = None
        sdk.poll.return_value = (42, "")
        self.assertEqual(launcher.execute("end-session").phase, "idle")
        sdk.cancel.assert_called_once_with(42, "operations/pending", "")

    def test_session_logs_read_only(self):
        stream = MagicMock()
        stream.iter_lines.return_value = [b"data: worker allocated", b""]
        api = Mock()
        api.get_kernel_session_logs_stream.return_value = stream
        client = Mock(kernels=Mock(kernels_api_client=api))
        sdk = KaggleSessions(client_factory=lambda: nullcontext(client))
        self.assertEqual(list(sdk.session_logs(42)), ["data: worker allocated", ""])
        stream.__exit__.assert_called_once()
        req = api.get_kernel_session_logs_stream.call_args.args[0]
        self.assertEqual(req.kernel_session_id, 42)
        api.cancel_kernel_session.assert_not_called()

    def test_failed_connect_missing_session_detach_and_worker_reconcile(self):
        self.app.connect.side_effect = RuntimeError("bad url")
        with self.assertRaisesRegex(LaunchError, "Jupyter URL"):
            self.launcher.execute("attach", "account/book", SECRET)
        rec = self.launcher.read()
        self.assertEqual((rec.phase, rec.notebook, rec.error_code), ("idle", "account/book", "failed_connect"))
        self.app.connect.side_effect = lambda url: self.launcher.sessions.save(Session(url, "kernel"))
        rec = self.attach()
        self.assertTrue(rec.proxy_owned)
        # Simulate crash between SessionStore.save(ready) and Launcher.save(rec) during worker phase.
        session = self.launcher.sessions.load()
        self.launcher.sessions.save(session, expected=session)
        self.launcher.save(replace(rec, phase="worker", proxy_owned=False, proxy_pid=0, proxy_birth=""))
        self.started = False
        self.app.proxy.return_value = ("started", 456, "789")
        recovered = self.launcher.execute("start", rec.notebook)
        self.assertEqual((recovered.phase, recovered.revision), ("ready", self.launcher.sessions.load().revision))
        # Simulate external kgl stop clearing session.json; detach must still clean up owned proxy and reset.
        self.launcher.sessions.clear()
        with self.assertRaisesRegex(LaunchError, "Session record changed"):
            self.launcher.execute("refresh")
        self.assertEqual(self.launcher.execute("detach").phase, "idle")
        self.app.stop_proxy.assert_called_once()


class QwenLauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def test_qwen_refresh_and_idempotent_make_launcher(self):
        from kgl.core.config import Settings
        from kgl.core.errors import ConnectionLost
        with patch.object(sys, "path", [str(EXAMPLE), *sys.path]):
            import launch
        before = os.environ.get("KGL_HOME")
        with patch.dict(os.environ, {"KGL_HOME": str(self.home)}):
            first = launch.make_launcher()
            second = launch.make_launcher()
            self.assertEqual(os.environ["KGL_HOME"], str(self.home))
        self.assertEqual(os.environ.get("KGL_HOME"), before)
        self.assertEqual(first.home, (self.home / "desktop").resolve())
        self.assertEqual(first.home, second.home)
        apps_dir = self.home / "applications"
        entry = launch.install_desktop_entry(apps_dir, python_exe=sys.executable,
                                             gtk_python=sys.executable, base_home=self.home)
        text = entry.read_text()
        self.assertEqual(entry.name, "io.github.dythanh22.KglDesktop.desktop")
        self.assertNotIn("NoDisplay", text)
        legacy = entry.with_name("kgl-desktop.desktop")
        self.assertEqual(legacy.read_text(), text + "NoDisplay=true\n")
        self.assertIn("StartupWMClass=io.github.dythanh22.KglDesktop", text)
        self.assertIn("gtk_desktop.py", text)
        self.assertIn("--backend-python", text)
        with self.assertRaisesRegex(LaunchError, "GTK Python executable unavailable"):
            launch.install_desktop_entry(apps_dir, gtk_python=str(self.home / "missing"), base_home=self.home)
        self.assertEqual(entry.read_text(), text)
        self.assertIn("kgl-desktop.svg", text)
        self.assertEqual(entry.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.home / "desktop/backend.json").stat().st_mode & 0o777, 0o600)
        launch.uninstall_desktop_entry(apps_dir)
        self.assertFalse(entry.exists())
        self.assertFalse(legacy.exists())
        qwen = launch.Qwen(Settings(home=self.home))
        launcher = Launcher(self.home, qwen)
        session = Session(SECRET, "kernel")
        launcher.sessions.save(session)
        rec = replace(launcher.read(), notebook="a/b", run="r1", source="attached",
                      phase="worker-stopped", kernel="kernel", revision=session.revision)
        launcher.save(rec)
        with patch("kgl.transport.jupyter.JupyterClient.get_kernel", return_value={"execution_state": "idle"}):
            self.assertEqual(launcher.execute("refresh").phase, "worker-stopped")
        with patch("kgl.transport.jupyter.JupyterClient.get_kernel", side_effect=ConnectionLost("gone")):
            out = launcher.execute("refresh")
            self.assertEqual((out.phase, out.error_code), ("unknown", "connection_lost"))
        session.serve = ServeRecord(8000, "model", "llama", instance="inst")
        launcher.sessions.save(session, expected=session)
        launcher.save(replace(rec, phase="ready", worker="inst", revision=session.revision))
        with patch.object(launch.proxy, "listener", return_value=None):
            out = launcher.execute("refresh")
            self.assertEqual((out.phase, out.error_code), ("unknown", "proxy_down"))
        with patch.object(launch.proxy, "listener", side_effect=RuntimeError("foreign")):
            out = launcher.execute("refresh")
            self.assertEqual((out.phase, out.error_code), ("unknown", "port_conflict"))
        with patch.object(launch.proxy, "listener", return_value=123), \
                patch.object(launch.proxy, "check_owner"), \
                patch.object(launch.proxy, "probe", return_value=(503, {"state": "connection_lost"})):
            out = launcher.execute("refresh")
            self.assertEqual((out.phase, out.error_code), ("unknown", "connection_lost"))

    def test_cli_status_after_interruption(self):
        import shlex
        from kgl.desktop import Record
        with patch.object(sys, "path", [str(EXAMPLE), *sys.path]):
            import launch
        launcher = launch.make_launcher(self.home)
        launcher.save(Record(run="r1", source="created", notebook="a/b", kernel="k",
                             revision="r", phase="proxy", last_completed="health"))
        cmd = [sys.executable, str(EXAMPLE / "launch.py")]
        env = dict(os.environ, KGL_HOME=str(self.home))
        status = json.loads(subprocess.check_output([*cmd, "status"], env=env))
        self.assertEqual(status["last_completed"], "health")
        self.assertEqual(status["error_code"], "interrupted_proxy")
        self.assertEqual(shlex.split(status["recovery_command"]),
                         ["env", f"KGL_HOME={self.home}", *cmd, "start", "--expected-run", "r1"])

    def test_cli_attach_fake_jupyter_missing_input(self):
        from .fake_jupyter import FakeJupyter
        server = FakeJupyter(token="fixture-secret")
        self.addCleanup(server.stop)
        cmd = [sys.executable, str(EXAMPLE / "launch.py")]
        pythonpath = os.pathsep.join(filter(None, [SRC, os.environ.get("PYTHONPATH")]))
        env = dict(os.environ, PYTHONPATH=pythonpath, KGL_HOME=str(self.home), KGL_WORKDIR=str(self.home))
        result = subprocess.run([*cmd, "attach", "--notebook", "a/b"], capture_output=True, text=True,
                                input=server.url + "?token=fixture-secret\n", env=env, cwd=self.home)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("fixture-secret", result.stderr + result.stdout)
        status = json.loads(subprocess.check_output([*cmd, "status"], env=env))
        self.assertEqual(status["error_code"], "missing_input", result.stderr)
        self.assertTrue(status["kernel"])
        ui_state = json.loads(subprocess.check_output([*cmd, "ui-state"], env=env))
        self.assertEqual((ui_state["record"]["notebook"], ui_state["recent"]), ("a/b", ["a/b"]))
        self.assertEqual(json.loads(subprocess.check_output([*cmd, "set-lang", "--lang", "en"], env=env))["lang"], "en")
        self.assertEqual(json.loads(subprocess.check_output([*cmd, "ui-state"], env=env))["lang"], "en")
        bad_run = subprocess.run([*cmd, "detach", "--expected-run", "stale"], env=env, capture_output=True, text=True)
        self.assertNotEqual(bad_run.returncode, 0)
        subprocess.run([*cmd, "detach", "--expected-run", status["run"]], env=env, capture_output=True, check=True)
        self.assertTrue(server.kernels)


class GtkTests(unittest.TestCase):
    def test_gtk_window_font_actions_cancel_and_recovery(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
            from gi.repository import Gdk, GLib, Gtk, Pango
        except (ImportError, ValueError):
            self.skipTest("GTK 4 unavailable")
        if Gdk.Display.get_default() is None:
            self.skipTest("desktop display unavailable")

        with patch.object(sys, "path", [str(EXAMPLE), *sys.path]):
            import gtk_desktop

        fake_backend = '''import json, os, pathlib, signal, sys, time
state_file = pathlib.Path(os.environ["FAKE_STATE"])
log_file = pathlib.Path(os.environ["FAKE_LOG"])
cancelled = False
def _on_usr1(*_):
    global cancelled
    cancelled = True
if hasattr(signal, "SIGUSR1"):
    signal.signal(signal.SIGUSR1, _on_usr1)

def load():
    if state_file.is_file():
        return json.loads(state_file.read_text())
    return {
        "record": {"notebook": "owner/book", "run": "r0", "source": "", "phase": "idle",
                   "session_id": 0, "kernel": "", "owned_worker": "", "checked": 0.0, "error_code": ""},
        "recent": ["owner/book"], "lang": "vi", "can_create": True,
        "quota": {"remaining_s": 46800.0, "total_s": 108000.0},
        "mode": "normal",
    }

def save(st):
    state_file.write_text(json.dumps(st))

args = sys.argv[1:]
log_file.open("a").write(json.dumps(args) + "\\n")
st = load()
act = args[0]
if act == "ui-state":
    print(json.dumps({k: st[k] for k in ("record", "recent", "lang", "can_create")}))
elif act == "quota":
    if st["mode"] == "slow-quota":
        pid_file = pathlib.Path(os.environ["FAKE_QUOTA_PID"])
        temp_pid = pid_file.with_name(f"quota-{os.getpid()}.tmp")
        temp_pid.write_text(str(os.getpid()))
        temp_pid.replace(pid_file)
        time.sleep(30)
    print(json.dumps({"quota": st["quota"]}))
elif act == "set-lang":
    st["lang"] = args[args.index("--lang") + 1]
    save(st)
    print(json.dumps({"lang": st["lang"]}))
elif act == "attach":
    secret = sys.stdin.readline().strip()
    assert "token=" in secret
    nb = args[args.index("--notebook") + 1]
    print(json.dumps({"phase": "connect", "outcome": "started", "error_code": ""}), file=sys.stderr, flush=True)
    print(json.dumps({"phase": "connect", "outcome": "done", "error_code": ""}), file=sys.stderr, flush=True)
    st["record"].update(notebook=nb, run="run-att", source="attached", phase="ready",
                        session_id=0, kernel="k1", owned_worker="w1", error_code="")
    save(st)
    print(json.dumps(st["record"]))
elif act == "detach":
    st["record"].update(run="", source="", phase="idle", session_id=0, kernel="", owned_worker="", error_code="")
    save(st)
    print(json.dumps(st["record"]))
elif act == "start":
    if "--expected-run" in args and args[args.index("--expected-run") + 1] != st["record"]["run"]:
        print("The desktop session changed.", file=sys.stderr)
        sys.exit(1)
    for step in ("create", "connect", "worker"):
        print(json.dumps({"phase": step, "outcome": "started", "error_code": ""}), file=sys.stderr, flush=True)
        for _ in range(30 if st["mode"].startswith("slow") else 1):
            if cancelled:
                if st["mode"] == "slow-unconfirmed":
                    st["record"].update(source="created", session_id=77, run="run-c",
                                        phase="unknown", error_code="cancel_unconfirmed")
                else:
                    st["record"].update(source="", session_id=0, run="", phase="idle", error_code="cancelled")
                save(st)
                print(json.dumps({"phase": step, "outcome": "failed", "error_code": st["record"]["error_code"]}),
                      file=sys.stderr, flush=True)
                print("Cancelled", file=sys.stderr)
                sys.exit(1)
            time.sleep(0.02)
        print(json.dumps({"phase": step, "outcome": "done", "error_code": ""}), file=sys.stderr, flush=True)
    st["record"].update(notebook="owner/book", run="run-gpu", source="created", phase="ready",
                        session_id=88, kernel="k2", owned_worker="w2", error_code="")
    save(st)
    print(json.dumps(st["record"]))
elif act == "end-session":
    st["record"].update(run="", source="", phase="idle", session_id=0, kernel="", owned_worker="", error_code="")
    save(st)
    print(json.dumps(st["record"]))
'''
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "fake_launch.py"
            script.write_text(fake_backend)
            state_file = root / "state.json"
            log_file = root / "calls.log"
            quota_pid_file = root / "quota.pid"
            env = {**os.environ, "FAKE_STATE": str(state_file), "FAKE_LOG": str(log_file),
                   "FAKE_QUOTA_PID": str(quota_pid_file), "KGL_HOME": str(root)}
            dialogs = []

            def on_dialog(kind, body):
                dialogs.append((kind, body))
                return SECRET if kind == "attach" else True

            runner = gtk_desktop.BackendRunner(sys.executable, script, env=env)
            win = gtk_desktop.KglGtkWindow(runner, dialog_handler=on_dialog)
            self.addCleanup(win.destroy)

            ctx = GLib.MainContext.default()

            def pump_until(predicate, timeout=5.0):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    while ctx.pending():
                        ctx.iteration(False)
                    if predicate():
                        return
                    time.sleep(0.01)
                self.fail("Timed out waiting for GTK condition")

            # v2-M1: Vietnamese diacritics & scaled Pango layout have zero unknown glyphs or clipping.
            pctx = win.status_lbl.get_pango_context()
            for size_pt in (10, 15):
                layout = Pango.Layout.new(pctx)
                layout.set_font_description(Pango.FontDescription.from_string(f"Sans {size_pt}"))
                layout.set_text("Chạy Qwen · Chưa có phiên chạy · Kết thúc phiên GPU · ă ư ế ộ ỵ", -1)
                self.assertEqual(layout.get_unknown_glyphs_count(), 0)
                ink, logical = layout.get_pixel_extents()
                self.assertGreaterEqual(logical.height, ink.height)

            # v2-M2: Async quota + instant VI/EN switch persisted across reopen + attach vs created buttons.
            pump_until(lambda: win.quota_box.get_visible())
            self.assertEqual(win.quota_lbl.get_text(), "GPU tuần: còn 13h 00p / 30h")
            win.lang_btn.emit("clicked")
            self.assertEqual(win.lang, "en")
            self.assertEqual(win.quota_lbl.get_text(), "Weekly GPU: 13h 00m / 30h left")
            pump_until(lambda: state_file.is_file() and json.loads(state_file.read_text())["lang"] == "en")
            reopened = gtk_desktop.KglGtkWindow(runner, dialog_handler=on_dialog)
            self.assertEqual(reopened.lang, "en")
            reopened.destroy()
            win.lang_btn.emit("clicked")
            self.assertEqual(win.lang, "vi")

            # Manual attach passes secret via stdin (never argv) and exposes Detach (not End GPU Session).
            win.buttons["attach"].emit("clicked")
            pump_until(lambda: not win.running)
            self.assertNotIn("fixture-secret", log_file.read_text())
            self.assertTrue(win.buttons["detach"].get_visible())
            self.assertFalse(win.buttons["end-session"].get_visible())
            win.buttons["detach"].emit("clicked")
            pump_until(lambda: not win.running and win.record["phase"] == "idle")

            # v2-M3: Cooperative SIGUSR1 cancel on window close-request, plus cancel_unconfirmed state.
            st = json.loads(state_file.read_text())
            st["mode"] = "slow-unconfirmed"
            state_file.write_text(json.dumps(st))
            win.buttons["start"].emit("clicked")
            pump_until(lambda: win.running and win.stepper.get_visible() and win.current in ("create", "connect", "worker"))
            self.assertTrue(win._on_close_request())  # Triggers cancel_and_wait -> SIGUSR1
            self.assertTrue(win.cancel_sent)
            pump_until(lambda: not win.running)
            self.assertEqual((win.record["phase"], win.record["error_code"]), ("unknown", "cancel_unconfirmed"))
            self.assertTrue(win.buttons["end-session"].get_visible())
            self.assertFalse(win.buttons["detach"].get_visible())
            win.buttons["end-session"].emit("clicked")
            pump_until(lambda: not win.running and win.record["phase"] == "idle")
            st = json.loads(state_file.read_text())
            st["mode"] = "slow-quota"
            state_file.write_text(json.dumps(st))
            runner.fetch_quota_async(lambda _: self.fail("Quota callback ran after close"))
            pump_until(quota_pid_file.is_file)
            quota_pid = int(quota_pid_file.read_text())
            win.present()
            pump_until(win.get_mapped)
            win.close()
            pump_until(lambda: not win.get_mapped())
            with self.assertRaises(ProcessLookupError):
                os.kill(quota_pid, 0)


class QwenFlowTests(unittest.TestCase):
    """Real KGL transport, checksumming and gateway with synthetic GPU/model."""
    def test_qwen_worker_reuse_stream_and_stop(self):
        import hashlib
        from urllib.request import Request, urlopen
        from kgl.core.config import Settings
        from kgl.proxy.handler import make_proxy_server
        from kgl.transport.runtime import Runtime
        from .fake_jupyter import FakeJupyter
        from .test_llama import UPSTREAM
        with patch.object(sys, "path", [str(EXAMPLE), *sys.path]):
            import launch
            import ready
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            preset = json.loads(ready.PRESET.read_text())
            quant = preset["default_quant"]
            model = root / preset["files"][quant]
            model.write_bytes(b"GGUF")
            preset["checksums"][quant] = hashlib.sha256(model.read_bytes()).hexdigest()
            preset["inputs"][quant] = str(model)
            preset["context"] = 2048
            source = root / "preset.json"
            source.write_text(json.dumps(preset))
            revision = preset["build"]["revision"]
            build = root / revision
            build.mkdir()
            binary = build / "llama"
            binary.write_text(f"#!{sys.executable}\nimport sys\nif '--version' in sys.argv:\n"
                              f"    print('{revision}')\n    sys.exit(0)\n" + UPSTREAM)
            binary.chmod(0o700)
            options = {k: "--" + k for k in ("model", "host", "port", "ctx", "gpu_layers",
                                               "split_mode", "parallel", "tensor_split")}
            (build / "manifest.json").write_text(json.dumps(dict(revision=revision, cuda_arch=75,
                                                                 argv=["llama"], options=options)))
            smi = root / "nvidia-smi"
            smi.write_text("#!/bin/sh\ncase \"$1\" in\n"
                           "*gpu=name) printf 'Tesla T4\\nTesla T4\\n';;\n"
                           "*uuid,index) printf 'A, 0\\nB, 1\\n';;\n"
                           "*compute-apps*) printf '%s, A, 42\\n%s, B, 42\\n' \"$PPID\" \"$PPID\";;\nesac\n")
            # Report the gateway PID (parent of the simulated nvidia-smi).
            smi.chmod(0o700)
            pythonpath = os.pathsep.join(filter(None, [SRC, os.environ.get("PYTHONPATH")]))
            env = dict(PYTHONPATH=pythonpath, KGL_HOME=str(root / "ambient-home"),
                       KGL_WORKDIR=str(root / "ambient-work"), PATH=tmp + os.pathsep + os.environ["PATH"])
            with patch.dict(os.environ, env), patch.object(launch, "PRESET", source), \
                    patch.object(ready, "PRESET", source), patch.object(ready, "INSTALL_DIR", tmp):
                server = FakeJupyter()
                settings = Settings(home=home, workdir=tmp)
                app = launch.Qwen(settings)
                launcher = Launcher(home, app)
                try:
                    # Port 8001 belongs to the user. Exercise HTTP on a free test port.
                    with patch.object(app, "proxy", return_value=("reused", 123, "567")):
                        (build / "manifest.json").write_text(json.dumps(dict(revision=revision, cuda_arch=70)))
                        with self.assertRaisesRegex(LaunchError, "verification"):
                            launcher.execute("attach", "demo/test", server.url)
                        self.assertEqual(launcher.read().error_code, "build_verify")
                        self.assertFalse((root / "ambient-home" / "session.json").exists())
                        (build / "manifest.json").unlink()
                        binary.unlink()
                        build.rmdir()
                        with self.assertRaisesRegex(LaunchError, "dataset"):
                            launcher.execute("start", "demo/test")
                        self.assertEqual(launcher.read().error_code, "build_access")
                        build.mkdir()
                        binary.write_text(f"#!{sys.executable}\nimport sys\nif '--version' in sys.argv:\n"
                                          f"    print('{revision}')\n    sys.exit(0)\n" + UPSTREAM)
                        binary.chmod(0o700)
                        (build / "manifest.json").write_text(json.dumps(dict(revision=revision, cuda_arch=75,
                                                                             argv=["llama"], options=options)))
                        digest = preset["checksums"][quant]
                        preset["checksums"][quant] = "0" * 64
                        source.write_text(json.dumps(preset))
                        with self.assertRaisesRegex(LaunchError, "checksum"):
                            launcher.execute("start", "demo/test")
                        self.assertEqual(launcher.read().error_code, "checksum")
                        self.assertFalse(launcher.read().owned_worker)
                        preset["checksums"][quant] = digest
                        source.write_text(json.dumps(preset))
                        record = launcher.execute("start", "demo/test")
                        again = launcher.execute("start", "demo/test")
                    self.assertTrue(record.owned_worker)
                    self.assertEqual(again.owned_worker, record.owned_worker)
                    session = launcher.sessions.load()
                    rt = Runtime(session, settings)
                    try:
                        with make_proxy_server(rt, session.serve.port, session.serve.model, listen_port=0) as srv:
                            thread = threading.Thread(target=srv.serve_forever)
                            thread.start()
                            try:
                                body = json.dumps({"model": "qwen-local", "stream": True,
                                                   "messages": [{"role": "user", "content": "test"}]})
                                req = Request(f"http://127.0.0.1:{srv.server_port}/v1/chat/completions",
                                              data=body.encode(), headers={"Content-Type": "application/json"})
                                with urlopen(req, timeout=20) as response:
                                    stream = response.read().decode()
                                self.assertIn("answer", stream)
                                self.assertIn("data: [DONE]", stream)
                            finally:
                                srv.shutdown()
                                thread.join()
                    finally:
                        rt.close()
                    self.assertEqual(launcher.execute("stop-worker").phase, "worker-stopped")
                    self.assertEqual(launcher.execute("detach").phase, "idle")
                finally:
                    try:
                        session = launcher.sessions.load()
                        if session and session.serve:
                            app.stop(session)
                    finally:
                        server.stop()
