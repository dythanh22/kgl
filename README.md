# KGL

English · [Tiếng Việt](README.vi.md)

Run Python on a Kaggle notebook from your terminal and call a model on its GPU through a local HTTP API. KGL connects through the notebook’s Jupyter server. The base package uses the Python standard library on your machine. Model dependencies and weights belong on the notebook.

## Install and connect

Use Python 3.10+ on Linux. From the repository root, install the release candidate:

```sh
python -m pip install .
kgl --version
```

If you received the built wheel, install it directly with `python -m pip install /path/to/kgl-0.2.0rc1-py3-none-any.whl`. The CLI then works from any directory.

1. Start your Kaggle notebook and enable a GPU if your model needs one.
2. In **Run → Kaggle Jupyter Server → Manually Connect**, copy the **VS Code Compatible URL**.
3. Run the following locally. Paste the URL at the hidden prompt. Treat it as a credential.

```sh
kgl connect
kgl exec --timeout 15 'print(2)'
kgl status
```

The second command prints `2` from the notebook kernel. To use two notebooks independently, set a different `KGL_HOME` for each before connecting.

## Serve a language model

For a Transformers checkpoint, install PyTorch and Transformers on the notebook. Enable notebook Internet access for a Hub model or pass the absolute VM path of an attached checkpoint.

```sh
kgl serve start --backend transformers --require-gpu --model Qwen/Qwen2.5-0.5B-Instruct
kgl serve status
kgl infer "Explain GPU memory in one sentence."
kgl serve proxy
```

Leave the proxy running. From another terminal on the same machine:

```sh
curl --fail http://127.0.0.1:8001/ready
curl --fail-with-body http://127.0.0.1:8001/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hello!"}],"max_tokens":64}'
```

The reply is in `choices[0].message.content`. Add `"stream":true` and use `curl -N` for SSE. To discover the active model ID, call `GET /v1/models`. For a browser UI, run `kgl serve proxy --static /path/to/chat-demo` using the assets in the repository. [Browser chat](examples/chat-demo/README.md)

Stop the foreground proxy with Ctrl-C. Use `kgl serve stop` to stop the worker while keeping the connection, or `kgl stop` to stop the tracked worker and clear the local session. **End the notebook in Kaggle to release its GPU.**

## Run scripts, transfer files, or forward a service

| Task | Local command |
|---|---|
| Execute a local Python file on the kernel | `kgl exec -f script.py` |
| Run a shell command on the VM | `kgl exec --shell 'pwd'` |
| Upload input and retrieve output | `kgl upload input.json input.json` and `kgl download result.json ./result.json` |
| Reach an application listening on VM port 8013 | `kgl forward --remote-port 8013 --listen 127.0.0.1:8014` |
| Inspect worker startup | `kgl serve logs --lines 50` |

Relative remote file paths use `KGL_WORKDIR`, which defaults to `/kaggle/working`. KGL verifies transfers with SHA-256. A service accessed through forward has its own start and stop procedure.

## Integrate KGL into an application

For a Python client or launcher, use the public worker API for start, readiness and instance-specific stop. The start callback lets an application record ownership before a large model finishes loading. [Python example and integration contracts](docs/INTEGRATION.md) · [Transport and configuration](docs/ARCHITECTURE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Examples

Examples live in the Git repository. Install the wheel for the core library and CLI, and obtain the example files separately when running from a wheel installation.

| Example | What it demonstrates |
|---|---|
| [Qwen35B GGUF](examples/qwen35b-llama/QWEN35B-KAGGLE.md) | A llama.cpp worker on two Tesla T4 GPUs, a model preset, chat and an example Linux desktop launcher. The launcher belongs to this example. |
| [Python agent](examples/agent/agent_infer.py) | Read a streamed chat reply from the local proxy. |
| [Other model recipes](examples/workloads.md) | Run different checkpoints and backends. |
| [Image classification](examples/demos.md) | Supply a custom Python handler. |
| [SAM3 service](examples/serving-sam3-on-kaggle.md) | Forward HTTP to an application-managed Uvicorn service. |

[Release notes and migration](CHANGELOG.md) · [MIT license](LICENSE)
