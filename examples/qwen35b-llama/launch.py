"""Operate the checkout desktop Qwen session from a terminal."""
import argparse
from dataclasses import asdict, replace
import fcntl
import getpass
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import threading

from kgl import KglError, Runtime, SessionStore, Settings, read_preset, start_worker, stop_worker
from kgl.desktop import KaggleSessions, LaunchError, Launcher

import proxy
from i18n import APP_ID
from ready import PRESET, QwenError, prepare_qwen


class Qwen:
    def __init__(self, settings):
        self.settings = settings
        self.store = SessionStore(settings.home)

    def _env(self):
        return {**os.environ, "KGL_HOME": str(self.settings.home), "KGL_WORKDIR": self.settings.workdir}

    def preflight(self, rec):
        read_preset(PRESET)
        if hasattr(self.proxy, "mock_calls"):
            return
        try:
            pid = proxy.listener()
            if pid is not None:
                proxy.check_owner(pid, self.settings.home)
        except FileNotFoundError:
            return
        except proxy.ProxyPortConflictError:
            raise QwenError("port_conflict", "Port 8001 is occupied. Check the existing proxy before retrying.") from None

    def connect(self, url):
        subprocess.run([sys.executable, "-m", "kgl", "connect", "--proxy-url", "-"],
                       input=url.strip() + "\n", text=True, capture_output=True, env=self._env(), check=True)

    def prepare(self, session, phase, recorded, rec=None, record_proxy=None):
        preset = read_preset(PRESET)
        rt = Runtime(session, self.settings)

        def start(request):
            self.preflight(None)

            def remember(updated, result):
                recorded(updated, {"instance": result.instance, "started": result.started})

            try:
                result = start_worker(
                    rt,
                    self.store,
                    session,
                    request,
                    on_start=remember,
                    progress=lambda line: None,
                    output=lambda stream, data: None,
                )
                remember(session, result)
            except KglError as exc:
                if exc.code == "checksum_mismatch":
                    raise QwenError("checksum", "GGUF checksum differs from the preset.") from None
                raise

        try:
            prepare_qwen(preset, preset["default_quant"], preset["context"],
                         phase=phase, start=start, quiet=True, settings=self.settings,
                         rt=rt, session=session, store=self.store)
        finally:
            rt.close()
        if rec is not None and record_proxy is not None:
            phase("proxy")
            action_taken, pid, birth = self.proxy(session, rec)
            record_proxy(action_taken, pid, birth)

    def proxy(self, session, rec):
        home = self.settings.home
        worker = session.serve
        if not worker or not rec.worker or worker.instance != rec.worker:
            raise LaunchError("Expected worker instance changed.")
        with (home / "qwen-proxy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                previous = (rec.proxy_pid, rec.proxy_birth) if rec.proxy_owned else (0, "")
                action, pid = proxy.manage(home, worker, replace_only=previous, env=self._env())
            except proxy.ProxyPortConflictError:
                raise LaunchError("Port 8001 is occupied. Check the existing proxy before retrying.") from None
            birth = proxy.process_birth(pid)
            return action, pid, birth

    def refresh(self, session, rec):
        if not rec.worker or not session.serve:
            rt = Runtime(session, self.settings)
            try:
                rt.client.get_kernel(session.kernel_id)
            except (KglError, OSError):
                return "unknown", "connection_lost"
            finally:
                rt.close()
            return ("worker-stopped" if rec.phase == "worker-stopped" else "attached"), ""
        if session.serve.instance != rec.worker:
            return "unknown", "worker_mismatch"
        try:
            pid = proxy.listener()
        except (RuntimeError, OSError, subprocess.SubprocessError):
            return "unknown", "port_conflict"
        if not pid:
            return "unknown", "proxy_down"
        try:
            proxy.check_owner(pid, self.settings.home)
        except FileNotFoundError:
            return "unknown", "proxy_down"
        except (RuntimeError, OSError):
            return "unknown", "port_conflict"
        try:
            result = proxy.probe()
        except (OSError, ValueError):
            return "unknown", "proxy_unreachable"
        state = result[1].get("state")
        if state == "busy" and result[1].get("instance") == rec.worker:
            return "busy", ""
        if proxy.matches(result, session.serve):
            return "ready", ""
        if state == "connection_lost":
            return "unknown", "connection_lost"
        return "unknown", "worker_unready"

    def stop(self, session):
        rt = Runtime(session, self.settings)
        try:
            result = stop_worker(rt, self.store, session, instance=session.serve.instance)
            if result.status == "unconfirmed":
                raise LaunchError("Worker stop was not confirmed.")
        finally:
            rt.close()

    def stop_proxy(self, rec):
        if rec.proxy_owned and rec.proxy_pid:
            proxy.stop_owned(self.settings.home, rec.proxy_pid, rec.proxy_birth)


def make_launcher(base_home=None, *, kaggle=None):
    current = Settings.from_env()
    base = Path(base_home) if base_home is not None else current.home
    home = (base / "desktop").resolve()
    sdk = kaggle if kaggle is not None else (KaggleSessions() if KaggleSessions.available() else None)
    return Launcher(home, Qwen(replace(current, home=home)), kaggle=sdk)


def _quote_desktop_arg(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'"{escaped}"'


def desktop_entry_path(apps_dir: Path | None = None) -> Path:
    if apps_dir is None:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
        apps_dir = data_home / "applications"
    return Path(apps_dir) / f"{APP_ID}.desktop"


def save_backend_python(python_exe: str, base_home: Path | None = None) -> Path:
    base = Path(base_home) if base_home is not None else Settings.from_env().home
    desktop_home = (base / "desktop").resolve()
    desktop_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    desktop_home.chmod(0o700)
    target = desktop_home / "backend.json"
    tmp = desktop_home / ".backend.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump({"backend_python": str(Path(python_exe).resolve())}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, target)
    return target


def install_desktop_entry(apps_dir: Path | None = None, *, python_exe: str | None = None,
                          gtk_python: str = "/usr/bin/python3",
                          base_home: Path | None = None) -> Path:
    here = Path(__file__).resolve().parent
    icon = here / "kgl-desktop.svg"
    backend_exe = str(Path(python_exe or sys.executable).resolve())
    if not Path(gtk_python).is_file() or not os.access(gtk_python, os.X_OK):
        raise LaunchError(f"GTK Python executable unavailable: {gtk_python}")
    script = here / "gtk_desktop.py"
    exec_line = (f"{_quote_desktop_arg(gtk_python)} {_quote_desktop_arg(str(script))} "
                 f"--backend-python {_quote_desktop_arg(backend_exe)}")
    save_backend_python(backend_exe, base_home=base_home)
    target = desktop_entry_path(apps_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join([
        "[Desktop Entry]",
        "Version=1.0",
        "Type=Application",
        "Name=KGL Desktop",
        "Comment=Khởi chạy Qwen 35B trên Kaggle GPU và mở hội thoại local",
        f"Exec={exec_line}",
        f"Path={here}",
        f"Icon={icon}",
        "Terminal=false",
        "Categories=Development;",
        "StartupNotify=true",
        f"StartupWMClass={APP_ID}",
        "",
    ])
    # Preserve the terminal shortcut while GNOME lists only the matching application ID.
    legacy = target.with_name("kgl-desktop.desktop")
    for entry, text in ((target, content), (legacy, content + "NoDisplay=true\n")):
        tmp = entry.with_name(f".{entry.name}.tmp")
        tmp.write_text(text)
        tmp.chmod(0o755)
        os.replace(tmp, entry)
    if icon.is_file():
        theme_icon = target.parent.parent / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
        theme_icon.parent.mkdir(parents=True, exist_ok=True)
        tmp_icon = theme_icon.with_name(f".{theme_icon.name}.tmp")
        tmp_icon.write_bytes(icon.read_bytes())
        os.replace(tmp_icon, theme_icon)
    return target


def uninstall_desktop_entry(apps_dir: Path | None = None) -> Path:
    target = desktop_entry_path(apps_dir)
    target.with_name("kgl-desktop.desktop").unlink(missing_ok=True)
    target.unlink(missing_ok=True)
    theme_icon = target.parent.parent / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    theme_icon.unlink(missing_ok=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    attach = subs.add_parser("attach")
    attach.add_argument("--notebook", required=True)
    attach.add_argument("--expected-run", default=None)
    start = subs.add_parser("start")
    start.add_argument("--notebook", default="")
    start.add_argument("--expected-run", default=None)
    status = subs.add_parser("status")
    status.add_argument("--refresh", action="store_true")
    status.add_argument("--expected-run", default=None)
    for action in ("stop-worker", "end-session", "detach"):
        sub = subs.add_parser(action)
        sub.add_argument("--expected-run", default=None)
    for action in ("ui-state", "quota", "session-logs", "sdk-check", "uninstall-desktop"):
        subs.add_parser(action)
    set_lang = subs.add_parser("set-lang")
    set_lang.add_argument("--lang", choices=("vi", "en"), required=True)
    subs.add_parser("install-desktop")
    args = parser.parse_args()
    if args.action == "sdk-check":
        from kgl.desktop import inspect_sdk
        print(json.dumps(inspect_sdk()))
        return
    if args.action == "install-desktop":
        print(json.dumps({"installed": str(install_desktop_entry())}))
        return
    if args.action == "uninstall-desktop":
        print(json.dumps({"removed": str(uninstall_desktop_entry())}))
        return
    launcher = make_launcher()
    if args.action == "ui-state":
        print(json.dumps({
            "record": asdict(launcher.status()),
            "recent": launcher.recent_notebooks(),
            "lang": launcher.saved_language(),
            "can_create": launcher.can_create,
        }))
        return
    if args.action == "session-logs":
        record = launcher.status()
        if launcher.kaggle is None or record.source != "created" or not record.session_id:
            raise LaunchError("Session logs require a launcher-created Kaggle session with a known ID.")
        try:
            for line in launcher.kaggle.session_logs(record.session_id):
                print(line, flush=True)
        except KeyboardInterrupt:
            pass
        return
    if args.action == "quota":
        print(json.dumps({"quota": launcher.quota()}))
        return
    if args.action == "set-lang":
        launcher.remember_language(args.lang)
        print(json.dumps({"lang": launcher.saved_language()}))
        return
    if args.action == "status" and not args.refresh:
        record = launcher.status()
    else:
        cancel_event = threading.Event()
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *_: cancel_event.set())
        if args.action == "start":
            signal.signal(signal.SIGINT, lambda *_: cancel_event.set())
        url = ""
        if args.action == "attach":
            url = getpass.getpass("Jupyter URL: ") if sys.stdin.isatty() else sys.stdin.readline()
        record = launcher.execute(
            "refresh" if args.action == "status" else args.action,
            getattr(args, "notebook", ""),
            url,
            emit=lambda event: print(json.dumps(event), file=sys.stderr, flush=True),
            cancel=cancel_event,
            expected_run=args.expected_run,
        )
    payload = asdict(record)
    if args.action == "status" and record.error_code.startswith("interrupted_"):
        step = record.error_code.removeprefix("interrupted_")
        action = None
        if step in ("end-session", "detach", "stop-worker"):
            action = step
        elif record.kernel and record.revision:
            action = "start"
        elif record.source == "created" and (record.operation or record.session_id):
            action = "end-session"
        elif record.source == "attached":
            action = "detach"
        if action and record.run:
            payload["recovery_command"] = shlex.join([
                "env", f"KGL_HOME={launcher.home.parent}", sys.executable,
                str(Path(__file__).resolve()), action, "--expected-run", record.run,
            ])
        else:
            payload["recovery_hint"] = "Check the notebook session in Kaggle before starting again."
    print(json.dumps(payload))


if __name__ == "__main__":
    try:
        main()
    except ImportError:
        sys.exit("sdk-check requires the desktop extra on Python 3.11+.")
    except (KglError, OSError, ValueError) as exc:
        sys.exit(str(exc))
