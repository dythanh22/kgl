import hashlib

try:
    running = inspect_process()
except _CodedError as exc:
    _emit({"error_code": exc.code, "error": str(exc)})
else:
    args = __ARGS__
    if running:
        pid, argv, saved = running
        if saved.get("protocol") != 2:
            _emit({"error_code": "unsupported_protocol", "error": "legacy server detected; stop it before upgrading"})
        elif args and argv != args + ["--instance", saved["instance"]]:
            _emit({"error_code": "config_conflict", "error": "running server configuration conflicts with requested configuration"})
        else:
            _emit(dict(saved, already_running=True))
    else:
        gateway_sha = __GATEWAY_SHA__
        gw = d / "serve.pyz"
        staged = d / f"serve-{gateway_sha}.pyz"

        def matches_gateway(path):
            try:
                return hashlib.sha256(path.read_bytes()).hexdigest() == gateway_sha
            except FileNotFoundError:
                return False

        ready = matches_gateway(gw)
        if not ready and matches_gateway(staged):
            # The caller holds serve.lock. Only publish when no worker is running.
            staged.replace(gw)
            ready = True
        if not ready:
            _emit({"need_gateway": True})
        elif not __REQUEST_INSTANCE__:
            _emit({"need_instance": True})
        else:
            instance = __REQUEST_INSTANCE__
            cmd = [sys.executable, str(gw)] + args + ["--instance", instance]
            with (d / "serve.log").open("ab") as lf:
                p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True, cwd=d)
            pending = d / f".serve-{instance}.json"
            try:
                fields = Path(f"/proc/{p.pid}/stat").read_text().rsplit(")", 1)[1].split()
                saved = dict(pid=p.pid, start_ticks=fields[19], instance=instance, args=args, protocol=2)
                pending.write_text(json.dumps(saved))
                pending.replace(metadata)
            except BaseException:
                try:
                    if p.poll() is None:
                        os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                raise
            finally:
                pending.unlink(missing_ok=True)
            _emit(dict(saved, started=True))
