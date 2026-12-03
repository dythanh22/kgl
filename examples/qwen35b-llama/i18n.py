"""Shared palette, step definitions, notebook URL normalizer, and VI/EN translations.

Uses only the Python standard library so the GTK frontend can run on system Python.
"""
import re
from urllib.parse import urlsplit

DEFAULT_PROXY_URL = "http://127.0.0.1:8001"
APP_ID = "io.github.dythanh22.KglDesktop"
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_-]*/[a-z0-9][a-z0-9_-]*")

PALETTE = {
    "bg": "#1d1d1f",
    "card": "#242427",
    "raise": "#2e2e33",
    "hover": "#38383f",
    "border": "#36363c",
    "text": "#ececee",
    "muted": "#a3a3aa",
    "faint": "#6f6f77",
    "accent": "#b9c7ff",
    "accent_hover": "#ced9ff",
    "ink": "#14172a",
    "ok": "#8fd6a2",
    "warn": "#f2c27a",
    "danger": "#ff8f80",
    "danger_bg": "#3a2322",
    "danger_hover": "#4d2b29",
}

STEP_KEYS = ("create", "connect", "input", "build", "worker", "proxy")
STEP_INDEX = {key: idx for idx, key in enumerate(STEP_KEYS)}
STEP_INDEX["health"] = STEP_INDEX["worker"]


def normalize_notebook(value: str) -> str:
    """Normalize 'owner/slug' or a https://www.kaggle.com/code/owner/slug URL."""
    raw = (value or "").strip()
    if raw.startswith(("kaggle.com/", "www.kaggle.com/")):
        raw = "https://" + raw
    if "://" in raw:
        sp = urlsplit(raw)
        if sp.scheme not in ("http", "https") or sp.hostname not in ("kaggle.com", "www.kaggle.com"):
            return ""
        parts = [p for p in sp.path.split("/") if p]
        if len(parts) >= 3 and parts[0] in ("code", "kernels"):
            candidate = f"{parts[1]}/{parts[2]}".lower()
            return candidate if SLUG_RE.fullmatch(candidate) else ""
        return ""
    candidate = raw.strip("/").lower()
    return candidate if SLUG_RE.fullmatch(candidate) else ""


def format_quota_info(quota: dict, lang: str = "vi") -> tuple[str, float, str]:
    rem = int(quota.get("remaining_s", 0))
    total = max(1.0, float(quota.get("total_s", 1)))
    ratio = max(0.0, min(1.0, rem / total))
    hours, mins = rem // 3600, (rem % 3600) // 60
    total_h = int(round(total / 3600))
    color = PALETTE["danger"] if ratio < 0.1 else (PALETTE["warn"] if ratio < 0.25 else PALETTE["ok"])
    chosen = "en" if lang == "en" else "vi"
    return I18N[chosen]["quota"].format(h=hours, m=mins, total=total_h), ratio, color


I18N = {
    "vi": {
        "lang_btn": "EN | English",
        "subtitle": "Qwen3.8-35B Q4_K_M  ·  2 × Tesla T4  ·  32K context",
        "notebook_label": "Notebook",
        "notebook_placeholder": "https://www.kaggle.com/code/owner/slug hoặc owner/slug",
        "recent_btn": "Gần đây",
        "endpoint_info": f"Chat: {DEFAULT_PROXY_URL}/   ·   OpenAI API: {DEFAULT_PROXY_URL}/v1   (qwen-local)",
        "copy_api": "Sao chép API",
        "copied_api": "Đã chép ✓",
        "pin_menu": "Ghim vào Menu Linux",
        "pinned_menu": "Đã ghim Menu ✓",
        "pin_error": "Không ghi được biểu tượng ứng dụng: {err}",
        "footer": "Notebook tự động lưu sau lần chạy đầu. Phiên GPU đang hoạt động sẽ tính hạn mức tuần trên Kaggle.",
        "quota": "GPU tuần: còn {h}h {m:02d}p / {total}h",
        "checking": "Đang kiểm tra…",
        "elapsed_fmt": "{label} · tổng {s}s",
        "cancelling": "Đang hủy, chờ thao tác hiện tại dừng an toàn…",
        "invalid_slug": "Nhập link notebook Kaggle hoặc owner/slug (ví dụ: owner/test-kgl).",
        "generic_error": "Kiểm tra thư mục phiên và kết nối.",
        "backend_missing": "Không tìm thấy môi trường Python backend có cài kgl (truyền --backend-python hoặc đặt KGL_BACKEND_PYTHON).",
        "manual_step": "1. Gắn URL thủ công",
        "steps": {
            "create": "1. Cấp máy GPU",
            "connect": "2. Kết nối Jupyter",
            "input": "3. Kiểm 2×T4 & GGUF",
            "build": "4. Build llama.cpp",
            "worker": "5. Nạp Qwen lên GPU",
            "proxy": "6. Mở Proxy 8001",
        },
        "buttons": {
            "start": "Chạy Qwen",
            "restart": "Chạy lại Qwen",
            "chat": "Mở Chat",
            "attach": "Gắn URL thủ công…",
            "refresh": "Làm mới",
            "stop-worker": "Dừng worker",
            "end-session": "Kết thúc phiên GPU",
            "detach": "Ngắt kết nối",
            "cancel": "Hủy khởi chạy",
            "ok": "Xác nhận",
            "close_dialog": "Hủy bỏ",
            "keep_waiting": "Tiếp tục chờ",
            "cancel_and_wait": "Hủy và chờ kết quả",
        },
        "dialogs": {
            "attach_title": "Gắn phiên Jupyter thủ công",
            "attach_prompt": "Dán VS Code Compatible URL từ Kaggle (ẩn ký tự, truyền qua stdin):",
            "attach_placeholder": "https://kkb-production.jupyter-proxy.kaggle.net/...",
            "end_title": "Kết thúc phiên GPU",
            "end_busy": "Worker đang xử lý yêu cầu. ",
            "end_prompt": "{warn}Kết thúc phiên GPU của {nb} trên Kaggle và dừng proxy local?",
            "detach_title": "Ngắt kết nối",
            "detach_busy": "Worker đang xử lý yêu cầu. Vẫn ngắt kết nối local và dừng proxy của launcher?",
            "detach_owned": ("Worker Qwen do launcher tạo vẫn chạy trên VM (chọn Dừng worker nếu muốn tắt trước). "
                             "Tiếp tục ngắt kết nối local?"),
            "detach_plain": "Ngắt kết nối local? GPU và worker còn chạy trên Kaggle.",
            "wait_title": "Đang xử lý",
            "wait_body": "Chờ thao tác hiện tại hoàn tất trước khi đóng cửa sổ.",
            "cancel_title": "Đang khởi chạy phiên",
            "cancel_body": "Hủy khởi chạy và chờ xác nhận kết quả dọn dẹp?",
        },
        "labels": {
            "idle": "Chưa có phiên chạy",
            "create": "Đang chờ Kaggle cấp máy GPU · có thể hủy",
            "connect": "Kết nối Jupyter",
            "attached": "Đã gắn phiên",
            "input": "Kiểm GGUF và hai T4",
            "build": "Xác minh hoặc khôi phục llama.cpp",
            "worker": "Kiểm checksum và nạp Qwen",
            "health": "Kiểm tra worker",
            "proxy": "Mở proxy local",
            "ready": "Sẵn sàng phục vụ",
            "busy": "Worker đang xử lý yêu cầu",
            "worker-stopped": "Worker đã dừng (GPU còn chạy)",
            "unknown": "Cần đối soát trạng thái",
            "detach": "Ngắt kết nối local",
            "stop-worker": "Đang dừng worker",
            "end-session": "Đang kết thúc phiên GPU",
        },
        "errors": {
            "missing_input": "Thiếu GGUF trong notebook",
            "wrong_gpu": "Cần bật GPU T4 × 2 trên notebook",
            "gpu_unavailable": "Không đọc được GPU trên notebook",
            "input_probe": "Không kiểm tra được input",
            "build_verify": "Bản build llama.cpp không khớp hoặc lỗi CUDA",
            "build_access": "Không khôi phục được dataset build",
            "checksum": "Checksum GGUF khác preset",
            "cancelled": "Đã hủy khởi chạy",
            "connection_lost": "Mất kết nối tới notebook",
            "session_ended": "Phiên GPU trên Kaggle đã kết thúc",
            "proxy_down": "Proxy local chưa chạy",
            "proxy_unreachable": "Không gọi được proxy local",
            "port_conflict": "Cổng 8001 đang thuộc tiến trình khác",
            "proxy_cleanup_failed": "Đã tắt GPU nhưng chưa dừng được proxy 8001",
            "worker_mismatch": "Worker không khớp bản ghi",
            "worker_unready": "Worker chưa sẵn sàng",
            "failed_connect": "Không kết nối được URL Jupyter",
            "auth_failed": "Lỗi xác thực Kaggle (~/.kaggle/kaggle.json)",
            "notebook_not_found": "Không tìm thấy notebook hoặc thiếu quyền",
            "quota_exceeded": "Hết hạn mức GPU hoặc chạm giới hạn phiên Kaggle",
            "sdk_missing": "Chưa cài kagglesdk==0.1.38 cho chế độ tự động",
            "sdk_version": "Phiên bản kagglesdk không khớp bản ghim 0.1.38",
            "metadata_failed": "Không đọc được cấu hình notebook từ Kaggle",
            "create_failed": "Kaggle không khởi tạo được phiên GPU",
            "create_rejected": "Kaggle từ chối yêu cầu tạo phiên",
            "create_uncertain": "Mất phản hồi khi xin GPU (kiểm tra trên Kaggle)",
            "create_timeout": "Quá thời gian chờ Kaggle cấp máy GPU",
            "poll_failed": "Mất liên lạc khi chờ Kaggle cấp máy",
            "missing_url": "Kaggle không trả về URL kết nối Jupyter",
            "cancel_unconfirmed": "Chưa xác nhận được GPU đã tắt (bấm Kết thúc phiên GPU lại)",
            "interrupted_create": "Gián đoạn lúc đang xin GPU (kiểm tra trên Kaggle)",
        },
    },
    "en": {
        "lang_btn": "VI | Tiếng Việt",
        "subtitle": "Qwen3.8-35B Q4_K_M  ·  2 × Tesla T4  ·  32K context",
        "notebook_label": "Notebook",
        "notebook_placeholder": "https://www.kaggle.com/code/owner/slug or owner/slug",
        "recent_btn": "Recent",
        "endpoint_info": f"Chat: {DEFAULT_PROXY_URL}/   ·   OpenAI API: {DEFAULT_PROXY_URL}/v1   (qwen-local)",
        "copy_api": "Copy API",
        "copied_api": "Copied ✓",
        "pin_menu": "Pin to Linux Menu",
        "pinned_menu": "Pinned to Menu ✓",
        "pin_error": "Could not write desktop entry: {err}",
        "footer": "Notebook is saved automatically after first launch. Active GPU sessions consume weekly Kaggle quota.",
        "quota": "Weekly GPU: {h}h {m:02d}m / {total}h left",
        "checking": "Checking…",
        "elapsed_fmt": "{label} · total {s}s",
        "cancelling": "Cancelling, waiting for the active step to stop safely…",
        "invalid_slug": "Enter a Kaggle notebook URL or owner/slug (e.g. owner/test-kgl).",
        "generic_error": "Check the session directory and connection.",
        "backend_missing": "Could not find a backend Python with kgl installed (pass --backend-python or set KGL_BACKEND_PYTHON).",
        "manual_step": "1. Manual URL attach",
        "steps": {
            "create": "1. Allocate GPU",
            "connect": "2. Connect Jupyter",
            "input": "3. Check 2×T4 & GGUF",
            "build": "4. Verify llama.cpp",
            "worker": "5. Load Qwen on GPU",
            "proxy": "6. Start Proxy 8001",
        },
        "buttons": {
            "start": "Start Qwen",
            "restart": "Restart Qwen",
            "chat": "Open Chat",
            "attach": "Attach URL…",
            "refresh": "Refresh",
            "stop-worker": "Stop Worker",
            "end-session": "End GPU Session",
            "detach": "Detach",
            "cancel": "Cancel Launch",
            "ok": "Confirm",
            "close_dialog": "Cancel",
            "keep_waiting": "Keep Waiting",
            "cancel_and_wait": "Cancel and Wait",
        },
        "dialogs": {
            "attach_title": "Attach Jupyter Session",
            "attach_prompt": "Paste VS Code Compatible URL from Kaggle (masked, sent via stdin):",
            "attach_placeholder": "https://kkb-production.jupyter-proxy.kaggle.net/...",
            "end_title": "End GPU Session",
            "end_busy": "Worker is currently serving a request. ",
            "end_prompt": "{warn}End Kaggle GPU session for {nb} and stop the local proxy?",
            "detach_title": "Detach Session",
            "detach_busy": "Worker is currently busy. Detach locally and stop the launcher proxy anyway?",
            "detach_owned": ("The launcher-started Qwen worker is still running on the VM (click Stop Worker first if needed). "
                             "Continue local detach?"),
            "detach_plain": "Detach local connection? The GPU session and worker keep running on Kaggle.",
            "wait_title": "Operation in Progress",
            "wait_body": "Please wait for the current operation to finish before closing.",
            "cancel_title": "Launch Running",
            "cancel_body": "Cancel launch and wait for safe cleanup?",
        },
        "labels": {
            "idle": "No active session",
            "create": "Waiting for Kaggle GPU allocation · cancel anytime",
            "connect": "Connecting to Jupyter",
            "attached": "Session attached",
            "input": "Checking GGUF and 2×T4",
            "build": "Verifying or restoring llama.cpp",
            "worker": "Verifying checksum and loading Qwen",
            "health": "Checking worker readiness",
            "proxy": "Starting local proxy",
            "ready": "Ready to serve",
            "busy": "Worker busy serving request",
            "worker-stopped": "Worker stopped (GPU still running)",
            "unknown": "Status reconciliation needed",
            "detach": "Detaching local connection",
            "stop-worker": "Stopping worker",
            "end-session": "Ending Kaggle GPU session",
        },
        "errors": {
            "missing_input": "Missing GGUF input in notebook",
            "wrong_gpu": "Enable GPU T4 × 2 on the notebook",
            "gpu_unavailable": "GPU unavailable inside notebook",
            "input_probe": "Could not verify notebook inputs",
            "build_verify": "Saved llama.cpp build or CUDA verification failed",
            "build_access": "Could not restore llama.cpp build dataset",
            "checksum": "GGUF checksum differs from preset",
            "cancelled": "Launch cancelled",
            "connection_lost": "Lost connection to notebook",
            "session_ended": "Kaggle GPU session has ended",
            "proxy_down": "Local proxy is not running",
            "proxy_unreachable": "Cannot reach local proxy",
            "port_conflict": "Port 8001 is occupied by another process",
            "proxy_cleanup_failed": "GPU stopped, but port 8001 proxy could not be closed",
            "worker_mismatch": "Worker instance does not match record",
            "worker_unready": "Worker is not ready",
            "failed_connect": "Could not connect with that Jupyter URL",
            "auth_failed": "Kaggle authentication failed (~/.kaggle/kaggle.json)",
            "notebook_not_found": "Notebook not found or inaccessible",
            "quota_exceeded": "Weekly GPU quota or active session limit reached",
            "sdk_missing": "kagglesdk==0.1.38 is required for automatic mode",
            "sdk_version": "Installed kagglesdk does not match pinned 0.1.38",
            "metadata_failed": "Could not read notebook metadata from Kaggle",
            "create_failed": "Kaggle failed to start the GPU session",
            "create_rejected": "Kaggle rejected the session creation request",
            "create_uncertain": "Lost response while requesting GPU (check Kaggle)",
            "create_timeout": "Timed out waiting for Kaggle GPU allocation",
            "poll_failed": "Lost contact while polling Kaggle VM",
            "missing_url": "Kaggle did not return a Jupyter URL",
            "cancel_unconfirmed": "GPU shutdown not yet confirmed (click End GPU Session again)",
            "interrupted_create": "Interrupted during GPU request (check Kaggle)",
        },
    },
}
