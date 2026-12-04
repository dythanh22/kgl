"""Port ownership and reuse decisions of the daily Qwen proxy."""
from pathlib import Path
import importlib.util
import os
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from kgl.core.state import ServeRecord

folder = Path(__file__).resolve().parents[1] / "examples/qwen35b-llama"
spec = importlib.util.spec_from_file_location("qwen_proxy", folder / "proxy.py")
proxy = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(folder), *sys.path]):
    spec.loader.exec_module(proxy)


class QwenProxyTests(unittest.TestCase):
    worker = ServeRecord(port=8000, backend="llama", instance="target", model="/example-q4.gguf",
                         alias="qwen-local", quant="Q4_K_M")

    def ready(self, instance="target"):
        return 200, {"state": "ready", "health": {
            "model": self.worker.model, "instance": instance, "backend": "llama",
            "alias": self.worker.alias, "quant": self.worker.quant,
        }}

    def test_pidfd_signal_on_current_process(self):
        fd = proxy.open_pidfd(os.getpid())
        try:
            proxy.send_pidfd_signal(fd, 0)
        finally:
            os.close(fd)

    def test_foreign_listener_remains_reachable(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            addr = sock.getsockname()
            with patch.object(proxy, "PORT", addr[1]), patch.object(proxy, "probe") as probe:
                with self.assertRaisesRegex(RuntimeError, "another application"):
                    proxy.manage(Path.cwd(), self.worker)
                probe.assert_not_called()
            with socket.create_connection(addr, 1):
                pass

    def test_busy_or_matching_instance_never_signalled(self):
        for result, busy in [((503, {"state": "busy"}), True),
                             (self.ready(), False)]:
            with self.subTest(busy=busy), patch.object(proxy, "listener", return_value=os.getpid()), \
                    patch.object(proxy, "check_owner"), patch.object(proxy, "probe", return_value=result), \
                    patch.object(proxy, "send_pidfd_signal") as send:
                if busy:
                    with self.assertRaisesRegex(RuntimeError, "busy"):
                        proxy.manage(Path.cwd(), self.worker)
                else:
                    self.assertEqual(proxy.manage(Path.cwd(), self.worker), ("reused", os.getpid()))
                send.assert_not_called()

    def test_stale_proxy_on_same_remote_port_checks_new_target(self):
        with patch.object(proxy, "listener", return_value=os.getpid()), \
                patch.object(proxy, "check_owner"), patch.object(proxy, "probe", return_value=(
                    503, {"state": "wrong_instance", "health": {"model": self.worker.model, "instance": "target"}})), \
                patch.object(proxy, "target_ready", side_effect=RuntimeError("not ready")) as target_ready, \
                patch.object(proxy, "send_pidfd_signal") as send:
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                proxy.manage(Path.cwd(), self.worker)
            target_ready.assert_called_once_with(self.worker)
            send.assert_not_called()

    def test_unavailable_target_preserves_old_proxy(self):
        with patch.object(proxy, "listener", return_value=os.getpid()), \
                patch.object(proxy, "check_owner"), patch.object(proxy, "probe", return_value=self.ready("old")), \
                patch.object(proxy, "target_ready", side_effect=RuntimeError("not ready")), \
                patch.object(proxy, "send_pidfd_signal") as send:
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                proxy.manage(Path.cwd(), self.worker)
            send.assert_not_called()

    def test_cross_store_protects_ready_busy_and_unavailable_target(self):
        home = Path("/new")
        previous = Path("/old")
        for report, error in ((self.ready("old"), "still serving"),
                              ((503, {"state": "busy"}), "busy"),
                              ((503, {"state": "connection_lost"}), "not ready")):
            with self.subTest(state=report[1]["state"]), \
                    patch.object(proxy, "listener", return_value=os.getpid()), \
                    patch.object(proxy, "check_owner", return_value=previous), \
                    patch.object(proxy, "probe", return_value=report), \
                    patch.object(proxy, "target_ready", side_effect=RuntimeError("not ready")), \
                    patch.object(proxy, "send_pidfd_signal") as send:
                with self.assertRaisesRegex(RuntimeError, error):
                    proxy.manage(home, self.worker, previous)
                send.assert_not_called()

    def test_cross_store_switch_and_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            previous = home / "previous"
            child = Mock(pid=789)
            child.poll.return_value = None
            with patch.object(proxy, "listener", side_effect=[os.getpid(), os.getpid(), child.pid, child.pid]), \
                    patch.object(proxy, "check_owner", side_effect=[previous, home]) as owner, \
                    patch.object(proxy, "probe", side_effect=[
                        (503, {"state": "connection_lost"}), (503, {"state": "connection_lost"}),
                        self.ready(), self.ready()]), \
                    patch.object(proxy, "target_ready") as ready, \
                    patch.object(proxy, "open_pidfd", return_value=42), \
                    patch.object(proxy.os, "close"), \
                    patch.object(proxy, "send_pidfd_signal") as send, \
                    patch.object(proxy.select, "poll") as poll, \
                    patch.object(proxy.subprocess, "Popen", return_value=child):
                poll.return_value.poll.return_value = [(42, proxy.select.POLLIN)]
                self.assertEqual(proxy.manage(home, self.worker, previous), ("switched", child.pid))
                self.assertEqual(proxy.manage(home, self.worker, previous), ("reused", child.pid))
                owner.assert_called_with(child.pid, home, previous)
                ready.assert_called_once_with(self.worker)
                send.assert_called_once_with(42, proxy.signal.SIGTERM)


    def test_cross_store_rechecks_previous_proxy_after_target_ready(self):
        previous = Path("/old")
        with patch.object(proxy, "listener", return_value=os.getpid()), \
                patch.object(proxy, "check_owner", return_value=previous), \
                patch.object(proxy, "probe", side_effect=[
                    (503, {"state": "connection_lost"}), self.ready("old")]), \
                patch.object(proxy, "target_ready"), \
                patch.object(proxy, "send_pidfd_signal") as send:
            with self.assertRaisesRegex(RuntimeError, "recovered"):
                proxy.manage(Path("/new"), self.worker, previous)
            send.assert_not_called()

    def test_proxy_cmdline_detection_supports_module_and_console_script_and_rejects_foreign(self):
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary)
            static = (cwd / "ui").resolve()
            static.mkdir()
            valid_script = cwd / "kgl"
            valid_script.write_text("#!/usr/bin/env python3\nfrom kgl.cli import main\nmain()\n")
            fake_script = cwd / "fake" / "kgl"
            fake_script.parent.mkdir()
            fake_script.write_text("#!/bin/sh\necho not kgl\n")

            self.assertEqual(
                proxy._parse_proxy_static_arg(["/usr/bin/python3", "-m", "kgl", "serve", "proxy", "--static", "ui"], cwd),
                static,
            )
            self.assertEqual(
                proxy._parse_proxy_static_arg([str(valid_script), "serve", "proxy", "--static", str(static)], cwd),
                static,
            )
            self.assertEqual(
                proxy._parse_proxy_static_arg(
                    [sys.executable, str(valid_script), "serve", "proxy", "--listen", "127.0.0.1:8001", "--static", "ui"],
                    cwd,
                ),
                static,
            )
            # Forged script named `kgl` without kgl.cli entry point must be rejected
            self.assertIsNone(
                proxy._parse_proxy_static_arg([str(fake_script), "serve", "proxy", "--static", str(static)], cwd)
            )
            self.assertIsNone(proxy._parse_proxy_static_arg(["/usr/bin/python3", "-m", "http.server", "8001"], cwd))

    def test_forged_argv_different_executable_same_uid_is_rejected_and_stays_alive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ui = root / "ui"
            ui.mkdir()
            # Start a real same-UID listener with a different executable (/usr/bin/python3 or socket)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.listen()
                addr = sock.getsockname()
                fake_proc = root / "proc" / str(os.getpid())
                fake_proc.mkdir(parents=True)
                (fake_proc / "cmdline").write_bytes(
                    b"\0".join([b"/bin/sh", b"-m", b"kgl", b"serve", b"proxy", b"--static", str(ui).encode()]) + b"\0"
                )
                (fake_proc / "cwd").symlink_to(root)
                (fake_proc / "exe").symlink_to("/bin/sh")
                (fake_proc / "environ").write_bytes(f"KGL_HOME={root}\0".encode())

                orig_path = proxy.Path

                def patched_path(arg):
                    if arg == "/proc":
                        return root / "proc"
                    return orig_path(arg)

                with patch.object(proxy, "PORT", addr[1]), \
                        patch.object(proxy, "Path", side_effect=patched_path), \
                        patch.dict("os.environ", {"QWEN_STATIC_DIR": str(ui)}), \
                        patch.object(proxy, "send_pidfd_signal") as send:
                    with self.assertRaisesRegex(proxy.ProxyPortConflictError, "another application"):
                        proxy.manage(root, self.worker)
                    send.assert_not_called()
                # Listener must still be alive and accepting connections
                with socket.create_connection(addr, 1):
                    pass

    def test_stop_owned_rejects_pid_reuse(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            with patch.object(proxy, "listener", return_value=os.getpid()), \
                    patch.object(proxy, "open_pidfd", return_value=42), \
                    patch.object(proxy.os, "close"), \
                    patch.object(proxy, "check_owner"), \
                    patch.object(proxy, "process_birth", return_value="999999"), \
                    patch.object(proxy, "send_pidfd_signal") as send:
                with self.assertRaisesRegex(RuntimeError, "identity changed"):
                    proxy.stop_owned(home, os.getpid(), "111111")
                send.assert_not_called()

    def test_stop_owned_verifies_birth_before_signalling(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(proxy, "listener", return_value=os.getpid()), \
                patch.object(proxy, "check_owner"), patch.object(proxy, "send_pidfd_signal") as send:
            with self.assertRaisesRegex(RuntimeError, "identity"):
                proxy.stop_owned(Path(tmp), os.getpid(), "different")
            send.assert_not_called()
            with patch.object(proxy.select, "poll") as poll:
                poll.return_value.poll.return_value = [(1, proxy.select.POLLIN)]
                proxy.stop_owned(Path(tmp), os.getpid(), proxy.process_birth(os.getpid()))
            send.assert_called_once()

    def test_launcher_only_replaces_its_recorded_proxy(self):
        with patch.object(proxy, "listener", return_value=os.getpid()), patch.object(proxy, "check_owner"), \
                patch.object(proxy, "probe", return_value=self.ready("old")), \
                patch.object(proxy, "send_pidfd_signal") as send:
            with self.assertRaisesRegex(RuntimeError, "owns port"):
                proxy.manage(Path.cwd(), self.worker, replace_only=(0, ""))
            send.assert_not_called()
