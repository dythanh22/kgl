"""Manage the local Qwen chat proxy on Linux after ready.py succeeds."""
import argparse
from contextlib import ExitStack
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from kgl import KglError, SessionStore, Settings, read_preset
from ready import PRESET

STATIC = Path(__file__).resolve().parents[1] / "chat-demo"
PORT = 8001
URL = f"http://127.0.0.1:{PORT}"


def resolve_static(static: Path | str | None = None) -> Path:
    raw = static or os.environ.get("QWEN_STATIC_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    if STATIC.is_dir():
        return STATIC.resolve()
    raise RuntimeError("Web Chat directory not found. Pass --static DIR or set QWEN_STATIC_DIR.")


def _is_kgl_console_script(candidate: str, cwd: Path) -> bool:
    try:
        path = (cwd / candidate).resolve(strict=True)
        return path.is_file() and path.name == "kgl" and "kgl.cli" in path.read_text(encoding="utf-8", errors="ignore")[:512]
    except OSError:
        return False


def _parse_proxy_static_arg(args: list[str], cwd: Path, *, check_script: bool = True) -> Path | None:
    """Return the resolved --static path if argv invokes `kgl serve proxy`."""
    if len(args) >= 6 and args[1:5] == ["-m", "kgl", "serve", "proxy"]:
        tail = args[5:]
    elif len(args) >= 4 and Path(args[0]).name == "kgl" and args[1:3] == ["serve", "proxy"]:
        if check_script and not _is_kgl_console_script(args[0], cwd):
            return None
        tail = args[3:]
    elif len(args) >= 5 and Path(args[1]).name == "kgl" and args[2:4] == ["serve", "proxy"]:
        if check_script and not _is_kgl_console_script(args[1], cwd):
            return None
        tail = args[4:]
    else:
        return None
    static_val = None
    i = 0
    while i < len(tail):
        flag = tail[i]
        if flag == "--static" and i + 1 < len(tail):
            static_val = tail[i + 1]
            i += 2
        elif flag.startswith("--static="):
            static_val = flag.split("=", 1)[1]
            i += 1
        elif flag == "--listen" and i + 1 < len(tail):
            i += 2
        elif flag.startswith("--listen="):
            i += 1
        else:
            return None
    return (cwd / static_val).resolve() if static_val else None


class ProxyPortConflictError(RuntimeError):
    code = "port_conflict"


def open_pidfd(pid):
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(pid)
    # Some conda Python builds omit the wrapper even on modern Linux hosts.
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.pidfd_open(pid, 0)
    if fd < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return fd


def send_pidfd_signal(fd, sig):
    if hasattr(signal, "pidfd_send_signal"):
        signal.pidfd_send_signal(fd, sig)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "pidfd_send_signal"):
        raise RuntimeError("Stopping the proxy requires Linux pidfd_send_signal support")
    if libc.pidfd_send_signal(fd, sig, None, 0) < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def listener():
    lines = subprocess.check_output(["ss", "-Hltnp", f"sport = :{PORT}"], text=True).splitlines()
    if not lines:
        return None
    if len(lines) == 1 and lines[0].split()[3] == f"127.0.0.1:{PORT}":
        pids = re.findall(r"pid=(\d+)", lines[0])
        if len(pids) == 1:
            return int(pids[0])
    raise ProxyPortConflictError("Port 8001 is occupied by another or unidentified listener")


def check_owner(pid, home, from_home=None):
    proc = Path("/proc") / str(pid)
    args = (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
    cwd = (proc / "cwd").resolve(strict=True)
    expected_static = resolve_static()
    actual_static = _parse_proxy_static_arg(args, cwd)
    if (proc.stat().st_uid != os.getuid()
            or not (proc / "exe").samefile(sys.executable)
            or actual_static is None or actual_static != expected_static):
        raise ProxyPortConflictError(f"Port {PORT} belongs to another application (PID {pid})")
    env = dict(entry.split(b"=", 1) for entry in (proc / "environ").read_bytes().split(b"\0") if entry)
    owner_home = cwd / os.fsdecode(env.get(b"KGL_HOME") or Path.home() / ".config/kgl")
    owner_home = owner_home.resolve()
    if owner_home not in (home.resolve(), from_home):
        raise ProxyPortConflictError(f"Port 8001 belongs to another KGL_HOME (PID {pid})")
    if env.get(b"KGL_PROXY_KEY", b"") != os.environ.get("KGL_PROXY_KEY", "").encode():
        raise ProxyPortConflictError("Port 8001 proxy uses a different KGL_PROXY_KEY")
    return owner_home


def probe():
    request = Request(URL + "/ready")
    key = os.environ.get("KGL_PROXY_KEY")
    if key:
        request.add_header("Authorization", "Bearer " + key)
    try:
        response = build_opener(ProxyHandler({})).open(request, timeout=10)
    except HTTPError as exc:
        if exc.code != 503:
            raise
        response = exc
    with response:
        return response.status, json.load(response)


def matches(result, worker):
    status, data = result
    health = data.get("health", {})
    return (status == 200 and data.get("state") == "ready"
            and health.get("instance") == worker.instance and health.get("model") == worker.model
            and health.get("backend") == worker.backend
            and (not worker.alias or (health.get("alias"), health.get("quant")) == (worker.alias, worker.quant)))


def target_ready(worker, *, env=None):
    raw = subprocess.check_output([sys.executable, "-m", "kgl", "serve", "status"], text=True, env=env)
    if not matches((200, json.loads(raw)), worker):
        raise RuntimeError("Target worker is not ready. Run ready.py first.")


def manage(home, worker, from_home=None, *, replace_only=None, env=None):
    extra = {"env": env} if env is not None else {}
    pid = listener()
    if pid is not None:
        fd = open_pidfd(pid)
        try:
            owner = check_owner(pid, home, from_home)
            handoff = from_home is not None and owner == from_home
            result = probe()
            if not handoff and matches(result, worker):
                return "reused", pid
            if replace_only is not None and (pid, process_birth(pid)) != replace_only:
                raise ProxyPortConflictError("Another proxy owns port 8001")
            data = result[1]
            if data.get("state") == "busy":
                raise RuntimeError("Proxy worker busy. Retry after the active request.")
            if handoff and (result[0], data.get("state")) != (503, "connection_lost"):
                raise RuntimeError("Previous session proxy is still serving or has not lost its connection")
            if data.get("state") != "wrong_instance" and data.get("health", {}).get("instance") == worker.instance:
                raise RuntimeError("Expected worker is not ready. Retry after checking ready.py.")
            target_ready(worker, **extra)
            if handoff:
                status, data = probe()
                if (status, data.get("state")) != (503, "connection_lost"):
                    raise RuntimeError("Previous session proxy recovered during the handoff")
            if listener() != pid:
                raise RuntimeError("Port 8001 changed owner during readiness check")
            send_pidfd_signal(fd, signal.SIGTERM)
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            if not poll.poll(5000):
                raise RuntimeError("Previous proxy has not exited")
        finally:
            os.close(fd)
    else:
        target_ready(worker, **extra)

    with (home / "qwen-proxy.log").open("ab") as log:
        cmd = [sys.executable, "-m", "kgl", "serve", "proxy", "--static", str(resolve_static())]
        if PORT != 8001:
            cmd.extend(["--listen", f"127.0.0.1:{PORT}"])
        child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log, start_new_session=True, **extra)
    try:
        for _ in range(50):
            if child.poll() is not None:
                raise RuntimeError(f"Proxy startup failed. See {log.name}")
            if listener() == child.pid:
                if matches(probe(), worker):
                    return ("switched" if pid else "started"), child.pid
                raise RuntimeError("New proxy did not confirm the expected worker instance")
            time.sleep(0.1)
        raise RuntimeError("Proxy did not bind port 8001 in time")
    except BaseException:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)
        raise


def process_birth(pid):
    fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
    return fields[19]


def stop_owned(home, pid, birth):
    with (home / "qwen-proxy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = listener()
        if current is None or not pid:
            return
        if current != pid:
            raise RuntimeError("Proxy listener changed")
        fd = open_pidfd(pid)
        try:
            check_owner(pid, home)
            if process_birth(pid) != birth or listener() != pid:
                raise RuntimeError("Proxy identity changed")
            send_pidfd_signal(fd, signal.SIGTERM)
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            if not poll.poll(5000):
                raise RuntimeError("Proxy exit not confirmed")
        finally:
            os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-home", type=Path, help="previous KGL_HOME for a disconnected proxy on port 8001")
    parser.add_argument("--static", type=Path, help="explicit path to the Web Chat static directory")
    args = parser.parse_args()
    if args.static:
        os.environ["QWEN_STATIC_DIR"] = str(args.static.expanduser().resolve())
    home = Settings.from_env().home.resolve()
    from_home = args.from_home.expanduser().resolve() if args.from_home else None
    if from_home == home:
        parser.error("--from-home must differ from the current KGL_HOME")
    homes = {home, from_home} if from_home else {home}
    if not all(item.is_dir() for item in homes):
        raise RuntimeError("Check both session directories and run ready.py for the target")
    preset = read_preset(PRESET)
    with ExitStack() as locks:
        # Acquire both locks in the same order for handoffs in either direction.
        for item in sorted(homes):
            lock = locks.enter_context((item / "qwen-proxy.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        session = SessionStore(home).load()
        worker = session.serve if session else None
        if (not worker or not worker.instance or worker.backend != "llama"
                or worker.model not in preset["inputs"].values()
                or (worker.alias is not None and (
                    worker.alias != preset["alias"] or preset["inputs"].get(worker.quant) != worker.model))):
            raise RuntimeError("Run ready.py first to select the Qwen worker")
        action, pid = manage(home, worker, from_home)
        print(f"Qwen proxy {action}: PID {pid}, instance {worker.instance}\nChat {URL}/\nAPI {URL}/v1")


if __name__ == "__main__":
    try:
        main()
    except (KglError, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
