# Changelog

English · [Tiếng Việt](CHANGELOG.vi.md)

## 0.2.0rc3

- The KGL proxy and gateway support multi-turn tool calling for llama workers with the `tools` capability enabled. Verified a `save_book` call and the follow-up tool result on Qwen4 running on Kaggle.

## 0.2.0rc2

- Reconnecting to the same kernel preserves worker identity. Worker status checks detect mismatched instances, and retrying a lost start response can recover the running process.
- Forward reports whether a timed-out POST was submitted. Callers can use the error code to decide when to reconcile before retrying.
- GGUF selection verifies repository metadata. Diagnostic status output hides custom header values.
- The optional desktop launcher reports pending GPU allocation and preserves recovery information after interruption.

## 0.2.0rc1

- Pass an explicit preset path or put NAME.json in the current directory. Short names previously searched examples subdirectories. Existing presets and llama manifests without a schema field are read as v1.
- Use the public worker lifecycle API for start, health and instance-specific stop. CLI callers retain the legacy stop path for records without an instance.
- Forward accepts an upstream socket timeout. A delivered POST with an uncertain outcome requires reconciliation.
- Reusing a matching worker skips gateway upload. Restart can reuse the verified gateway archive. Qwen preparation shares a Runtime and returns structured phase results.
- The base wheel requires Python 3.10+ and uses the standard library. Optional Linux desktop session management uses the desktop extra on Python 3.11+.

See the [integration contract](docs/INTEGRATION.md) for recovery and migration.
