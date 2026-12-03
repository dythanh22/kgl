try:
    running = inspect_process()
except _CodedError as exc:
    _emit({"error_code": exc.code, "error": str(exc)})
else:
    if running:
        pid, _, saved = running
        if saved and saved.get("protocol") != 2:
            _emit({"error_code": "unsupported_protocol", "error": "legacy server detected; stop it with a compatible version"})
        elif __INSTANCE__ and saved.get("instance") != __INSTANCE__:
            _emit({"error_code": "instance_mismatch", "error": "refusing to stop a different server instance"})
        else:
            os.killpg(pid, signal.SIGTERM)
            for attempt in range(60):
                members = []
                for proc in Path("/proc").iterdir():
                    if not proc.name.isdecimal():
                        continue
                    try:
                        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
                    except OSError:
                        continue
                    if int(fields[2]) == pid and fields[0] != "Z":
                        members.append(proc.name)
                if not members:
                    break
                if attempt == 50:
                    os.killpg(pid, signal.SIGKILL)
                time.sleep(0.2)
            else:
                _emit({"error_code": "timeout", "error": "server did not stop"})
                running = False
            if running is not False:
                pidf.unlink(missing_ok=True)
                metadata.unlink(missing_ok=True)
                _emit({"stopped": True, "pid": pid})
    else:
        pidf.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
        _emit({"stopped": True, "pid": None})
