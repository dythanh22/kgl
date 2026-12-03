"""Resolve model files and settings for a llama.cpp launch."""
from .model_fetch import fetch_model, read_preset, vm_operation
from ..core.errors import ServeError


def prepare_llama(rt, request, session_manifest, write):
    model = request.model
    manifest = request.llama_manifest or session_manifest
    if not manifest or not manifest.startswith("/"):
        raise ServeError("run kgl model install llama or pass --llama-manifest with an absolute VM path")
    vm_operation(rt, "verify_manifest", {"manifest": manifest}, request.wait_timeout, write)
    preset = read_preset(str(request.preset)) if request.preset else None
    settings = {key: preset.get(key, {}) for key in ("capabilities", "defaults")} if preset else {}
    quant = None
    if request.hf_repo or (preset and not request.model):
        if request.model:
            raise ServeError("use either --model or --hf-repo")
        model = fetch_model(rt, preset, request.hf_repo, request.quant, request.model_dir, request.hf_token_file,
                            request.wait_timeout, write)["path"]
        if preset:
            quant = request.quant or preset["default_quant"]
    elif not request.model or request.quant:
        raise ServeError("supply a GGUF path or choose a model with --preset or --hf-repo")
    elif preset:
        quant = next((name for name, path in preset.get("inputs", {}).items() if path == model), None)
        if quant:
            vm_operation(rt, "verify_model", {"model": model, "quant": quant,
                                               "expected_hash": preset["checksums"][quant]},
                         request.wait_timeout, write)
    if quant and preset.get("alias"):
        settings.update(alias=preset["alias"], quant=quant)
    context = request.ctx if request.ctx is not None else (preset or {}).get("context", 4096)
    return model, {
        "llama_manifest": manifest, "ctx": context,
        "settings": settings,
    }
