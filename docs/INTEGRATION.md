# Integrating an installed KGL wheel

English · [Tiếng Việt](vi/INTEGRATION.md)

Install the candidate in a fresh Linux environment and run from outside the checkout.

```sh
python -m pip install --no-index /path/to/kgl-0.2.0rc2-py3-none-any.whl
kgl --version
kgl --help
kgl connect
kgl status --json
```

Use the hidden connect prompt or pass the URL through stdin with `kgl connect --proxy-url -`. Keep the same KGL_HOME across cooperating processes.

| Task | Entry point and result |
|---|---|
| Execute and transfer | CLI exec forwards program output. Upload/download verify SHA-256. Python callers own Runtime.close(). |
| Manage a worker | Import Settings, SessionStore, Runtime, StartRequest, start_worker, worker_health and stop_worker from kgl. Start persists the instance and calls on_start(session, result) before waiting for ready. StartResult.started identifies creation. wait=False returns starting. |
| Stop and detach | Pass the recorded instance to stop_worker. stopped and absent confirm the outcome. unconfirmed retains evidence for reconciliation. CLI serve stop supports legacy records without an instance. Local kgl stop forgets the notebook connection. The VM has a separate owner. |
| Chat | serve proxy exposes /health for the proxy process, /ready for worker identity, /v1/models and /v1/chat/completions. Send JSON or request SSE with stream=true. Supply a Bearer header when KGL_PROXY_KEY is configured. A successful stream ends with [DONE]. |
| Private HTTP service | The application starts and stops its VM service. kgl forward preserves upstream status and binary bodies, bounded by KGL_REQUEST_BYTES. --timeout controls the VM socket (default 90 s), with 10 s extra for the runtime call. Upload, download and cleanup have separate deadlines. |
| GPU sessions | kgl.desktop provides KaggleSessions and inspect_sdk through the desktop extra. Attach records an existing VM. Keep the operation/session ID for a VM created through the SDK until cancellation is confirmed. |

Reconnecting to the same endpoint and kernel retains the worker record. New workers record their management directory for stop across terminals. Use the original KGL_WORKDIR to reconcile older records without a directory. Status JSON masks all custom header values.

Before creating a worker, KGL saves its proposed instance as `pending`. If the start reply is lost, repeat `serve start` with the same session and options to reconcile the VM instance and recover ownership. `status --json`, `serve status` and `/ready` report `wrong_instance` for mismatched worker identity.

HTTP 503 or 504 with `error.code = request_not_sent` means the forward request was never submitted, including when the connection or deadline interrupted a large body upload. When forward returns JSON with `error.code = outcome_unknown`, check the upstream operation before retrying a POST. With `--hf-repo`, KGL resolves the filename and SHA-256 from repository metadata before using an attached GGUF. Presets with a pinned name and digest support offline input verification.

Cancelling an allocation with only an operation handle preserves the handle. Use `end-session` to reconcile the operation and cancel the VM once its session ID becomes available.

After connecting to a notebook, this Python sample starts echo and stops a worker created by this call.

```python
from kgl import Runtime, SessionStore, Settings, StartRequest, start_worker, stop_worker

settings = Settings.from_env()
store = SessionStore(settings.home)
session = store.load()
if session is None:
    raise SystemExit("Run kgl connect first")
rt = Runtime(session, settings)
try:
    worker = start_worker(rt, store, session, StartRequest(backend="echo"))
    print(worker.instance, worker.state)
    if worker.started:
        print(stop_worker(rt, store, session, instance=worker.instance))
finally:
    rt.close()
```

## Presets and manifests

Pass a local JSON path relative to cwd or absolute. A short name resolves to NAME.json in cwd. A v1 preset requires repo, revision, default_quant, files, checksums and checksum_file. The files and checksums maps use quant names as keys. The llama build manifest lives on the VM and provides argv and options. A missing schema selects integer version 1. Unknown schema versions are rejected before start. [Qwen preset](../examples/qwen35b-llama/qwen3.8-35b-a3b.json)

For a llama-server build and model template that support function calling, set `"tools": true` inside the preset’s `capabilities` object and start the worker with that preset. The chat endpoint accepts `tools` and `tool_choice`. Append the returned assistant message with its `tool_calls`, then send each function result as a `tool` message with the matching `tool_call_id` and text content. The calling application executes the functions.

## Recovery

| Result or code | Outcome and next action |
|---|---|
| no_session / auth_failed / kernel_gone | Verify the notebook and connect using a valid URL. Inspect existing resources before starting another worker. |
| session_changed | A remote operation may have completed before a local save. Reload the store, compare revision and instance, then inspect serve status. |
| config_conflict / instance_mismatch / unsupported_protocol | Preserve the running worker. Inspect its configuration and identity. For an unsupported protocol use a compatible client to stop the identified instance. |
| checksum_mismatch / unsupported_schema | Check the input digest, preset and manifest before retrying. |
| timeout / outcome_unknown / unconfirmed stop | Execution may have reached the VM. Keep the instance and check serve status and logs before another request. |
| HTTP 503 worker_busy / HTTP 413 | Retry a rejected busy request after Retry-After. Reduce an oversized payload or configure the corresponding service limit. An interrupted stream requires checking readiness before a new turn. |
| create_uncertain / cancel_unconfirmed | Keep the ownership record, reconcile the notebook in Kaggle and verify shutdown before another allocation. |

Qwen owns the preset, GTK and Web Chat assets. Supply the UI directory via QWEN_STATIC_DIR outside the checkout. SAM3 owns its checkpoint, Uvicorn process and credentials. [Qwen operations](../examples/qwen35b-llama/QWEN35B-KAGGLE.md) · [SAM3 operations](../examples/serving-sam3-on-kaggle.md)
