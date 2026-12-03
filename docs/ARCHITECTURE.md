# Architecture

English · [Tiếng Việt](vi/ARCHITECTURE.md)

```
Agent / app / browser / terminal
        │ HTTP (chat / handle)                kgl exec / infer / upload ...
        ▼                                              │
  kgl serve proxy (127.0.0.1)                   cli/app.py → cli/commands/
        │                                              │
        └────────────────────► client/ ◄──────────────┘
                               │
                       transport/runtime.py (session + reconnect + retry)
                               │
                       transport/jupyter.py (REST + kernel channel)
                               │
                       transport/ws.py      (RFC 6455, ws/wss)
                               │   Jupyter messaging over WebSocket
 ══════════════════════════════╪═══════════ Kaggle notebook proxy ═══
                               ▼
                    Kaggle VM: ipykernel
                         │  remote/snippets/*.py
                         ├─ upload/download/stat/probe (stdlib)
                         └─ subprocess: serve.pyz  (127.0.0.1:8000, not exposed)
                                         └─ transformers | python | echo | llama
                                                                                      └─ llama.cpp (loopback)
```

## Modules

| Module | Responsibility |
|---|---|
| [`cli/`](../src/kgl/cli) | Argument parsing, exit codes, and the session, exec, file, serve, model, infer, doctor, and forward commands |
| [`core/`](../src/kgl/core) | Environment settings, errors, and session files with mode 0600 |
| [`transport/`](../src/kgl/transport) | Jupyter REST, WebSocket channels, deadlines, and retries |
| [`remote/`](../src/kgl/remote) | Load Python snippets with importlib.resources, render arguments, and read nonce-scoped markers |
| [`client/`](../src/kgl/client) | File transfers, gateway lifecycle, inference, model preparation, and doctor |
| [`proxy/`](../src/kgl/proxy) | Local HTTP, Host/Origin/Bearer checks, and same-origin demo assets |
| [`protocol.py`](../src/kgl/protocol.py) | Shared request validation, internal headers, and health responses |
| [`vm/`](../src/kgl/vm) | Gateway, generation state, backends, and llama.cpp preparation on the VM |
| [`backends.py`](../src/kgl/backends.py) | Backend definitions and shared start options |

The public Python API is listed in [kgl.__all__](../src/kgl/__init__.py). Optional [kgl.desktop](../src/kgl/desktop/__init__.py) provides the Kaggle SDK adapter and launcher primitives. [Integration guide](INTEGRATION.md)

`start_worker(..., on_start=...)` saves `session.serve` using the session revision and calls `on_start(session, StartResult)` after the VM returns the instance, before waiting for readiness. If progress, the callback, readiness, or the final save fails, KGL attempts to stop the worker created by that call. When cleanup is unconfirmed, the exception carries `recovery_instance` and `cleanup_error`. `stop_worker(..., instance=...)` checks the instance and protocol before signaling. It returns `stopped`, `absent`, or `unconfirmed`. An unconfirmed stop keeps the session record available for reconciliation. CLI `kgl serve stop` supports old records without an instance ID.

## Inference path

1. `kgl serve start` reuses a matching running worker or verifies the gateway SHA-256 and uploads it if needed. When starting a worker, KGL creates its process group on the VM, records the instance as `starting` locally, and polls `/health` until ready. The llama.cpp child shares the gateway process group.
2. The local CLI or proxy encodes the request as base64 JSON and sends the inference snippet over Jupyter. The snippet calls the VM loopback route with request and instance IDs and relays JSON or SSE through stdout markers. `POST /handle` sends JSON to the custom Python handler.
3. The VM gateway listens on loopback. The local proxy also defaults to loopback.

## Retry and disconnects

- A channel idle for at least 20 seconds is reopened before sending. While waiting, KGL tracks pong responses and checks REST when a pong is missed. A failure known to precede delivery can be retried once within the deadline. A failed write may already have reached the kernel. Exec and inference report an unknown outcome in that case. Time spent waiting for the channel lock counts toward the deadline.
- SSE sends `[DONE]` after the VM reports completion. If upstream fails after streaming begins, the proxy sends an error event when the client can still receive it. The next request can reopen a closed channel.
- Proxy `/health` checks liveness. `/ready` checks the kernel, the remote worker and the saved session. Each worker instance has its own ID tied to process identity and startup parameters. A CUDA device indicates GPU readiness for Transformers.
- A timeout closes the channel. The next operation opens a fresh channel.
- Custom Python handlers run synchronously. A disconnect or timeout frees the worker after the handler returns.
- Reconnect with `kgl connect` if the kernel disappears and KGL reports `KernelGone`.
- Ctrl-C in `kgl exec` stops waiting. Add `--interrupt-kernel` to request interruption of the shared kernel. During inference, a configured secondary kernel can send cancellation to the worker and check whether the worker is free.

## Exit codes

`0` success · `1` general error · `2` usage error · `3` connection, session or transport timeout · `4` remote execution error. `exec --shell` returns the remote command’s status or 128 plus the signal number.

## Environment variables

| Variable | Purpose |
|---|---|
| `KGL_HOME` | Local session directory, default `~/.config/kgl` |
| `KGL_WORKDIR` | VM base directory for relative paths, default `/kaggle/working` |
| `KGL_PROXY_URL` | Jupyter URL for `kgl connect`. Scripts can supply it on stdin with `--proxy-url -`. |
| `KGL_PROXY_KEY` | Bearer key for the local HTTP proxy. Required when binding outside loopback. |
| `KGL_CA_FILE` | Custom CA file for HTTPS and WSS |
| `KGL_CHUNK_KB` | Chunk size before base64, default 256 KiB, range 1–512 KiB |
| `KGL_PING_INTERVAL` | Ping interval while waiting, default 20 seconds |
| `KGL_SESSION_LIMIT_HOURS` | Assumed session lifetime for estimates, default 12 hours |
| `KGL_CONTROL_KERNEL_ID` | Full ID of a secondary kernel on the same Jupyter server and VM. It can check health, cancel inference, or stop an instance while the primary kernel is busy. |
| `KGL_REQUEST_BYTES` | JSON size limit before base64, default 524288 bytes. Use the same setting for start and proxy. |
| `KGL_INTERRUPT_INFER_KERNEL` | Set to 1 to allow interrupting the primary kernel when inference cancellation needs a fallback and no secondary kernel is configured. KGL-created kernels already allow that fallback. |

## Limits

- A kernel and worker handle one active request at a time. The proxy returns HTTP 503 for overlapping inference.
- Transformers reports actual token counts in JSON and in SSE with `stream_options.include_usage`.
- The WebSocket client supports direct connections. HTTP proxies and permessage-deflate compression are unsupported.
- KGL estimates container uptime using `/proc`. Check Kaggle for official limits and quotas.
- KGL supports remote execution through the kernel. Checkpoint/resume, notebook document editing, and MCP are outside this interface.

## HTTP forwarding

`kgl forward` relays a local loopback HTTP request to a selected loopback port on the notebook. It checks Host, Origin, and sizes before forwarding. Small bodies travel directly. Larger bodies use checksummed file transfers. Forwarding preserves upstream status, application headers, and binary data. It strips cookies, browser-origin information, and connection-specific headers. The response is buffered before it is returned to the client.
