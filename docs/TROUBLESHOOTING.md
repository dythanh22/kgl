# Troubleshooting

English · [Tiếng Việt](vi/TROUBLESHOOTING.md)

| Symptom | Likely cause | What to do |
|---|---|---|
| Demo page returns 404 | The proxy needs a static directory | Stop the proxy with Ctrl-C and run `kgl serve proxy --static examples/chat-demo` from the repository root. |
| Image demo rejects an input | The image is damaged, unsupported or too large | Use a JPEG or PNG up to 350 KiB and 16 megapixels. |
| Image worker fails to load | Missing dependencies, incorrect checkpoint path or mismatched architecture | Read `kgl serve logs`, then verify the VM path and model architecture. [Custom checkpoints](../examples/demos.md#use-your-own-checkpoint) |
| `kgl serve proxy` keeps the terminal occupied | The proxy runs in the foreground | Leave it running and use another terminal to call the API. Ctrl-C stops the local proxy. [API example](../README.md#serve-a-language-model) |
| Start reports a legacy server | A worker is running with an older protocol | Verify the instance and use a compatible KGL version to stop it. Then start the worker and local proxy with the new CLI. |
| `/health` works but chat fails or stalls | `/health` checks local proxy liveness | Call `curl -i --max-time 10 http://127.0.0.1:8001/ready`. With the same `KGL_HOME`, run `kgl exec --timeout 30 'print(2)'`, then check `kgl serve status` and logs. |
| Stream ends early | The WebSocket or worker may have failed after emitting content | Keep the partial response and check readiness. If retrying, create a fresh response to avoid duplicating the prefix. |
| `connection error: ... cannot reach` | An incorrect URL, network failure or expired session | Check that the notebook is running, copy a fresh URL and try `kgl -v connect`. |
| HTTP 401 or 403 | The credential may have expired or the notebook restarted | Copy the VS Code Compatible URL from the running notebook and reconnect using the hidden prompt or stdin. |
| HTTP 404 for the Jupyter base URL | The URL may be incomplete or point to another resource | Copy the full VS Code Compatible URL and enter it at the `kgl connect` prompt. |
| `WebSocket upgrade refused (HTTP xxx)` | A proxy may block the upgrade or require headers | Record the HTTP status and check verbose output with `kgl -v`. |
| `kernel not found` or `KernelGone` | The notebook ended or restarted | Reconnect. Check the new VM before starting a worker. |
| `no GPU visible` | The notebook has no accelerator | Enable a GPU in notebook settings and restart the session. |
| `serve start` stays at `loading` | Model download is slow or internet access is disabled | Check `kgl serve logs`. Enable notebook internet or attach the model as input. |
| Model fails to load with out-of-memory | Weight and cache requirements exceed VRAM | Use a smaller model or select `--dtype float16` where supported. |
| Proxy returns HTTP 503 `kgl_connection_lost` | The WebSocket closed | Run `kgl status` and check readiness before sending a new request. Reconnect if the kernel is gone. |
| First `kgl infer` is slow | CUDA initialization or compilation | Measure the first request separately from warm requests. Doctor includes the first request. |
| More diagnostics are needed | | Run `kgl -v <command>`. Review output before sharing it. |

`kgl status` estimates the remaining session time from container uptime. Check your Kaggle account for the weekly quota.
