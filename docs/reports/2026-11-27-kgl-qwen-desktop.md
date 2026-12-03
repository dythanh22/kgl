# Báo cáo kỹ thuật tổng hợp: KGL, Qwen 35B trên Kaggle 2×T4, Web Chat và KGL Desktop (GTK 4)

**Ngày tổng hợp:** 27/11/2026 · **Trạng thái mã nguồn:** checkout trên `HEAD` `df8ac39` kèm nhánh nâng cấp giao diện GTK 4 trong working tree.

Tài liệu này mô tả đầy đủ kiến trúc, giao thức truyền tải, lược đồ trạng thái, hợp đồng API, khả năng giao diện và bằng chứng thực nghiệm của toàn bộ hệ sinh thái **KGL** để **người đọc kỹ thuật hoặc tác nhân AI không có mã nguồn** vẫn nắm trọn cơ chế vận hành, các bất biến an toàn và những điểm còn mở.

---

## 1. Tóm tắt điều hành

Từ máy cá nhân Linux, người dùng mở ứng dụng **KGL Desktop** (GTK 4), dán đường dẫn notebook Kaggle (hoặc chọn lại từ lịch sử) và bấm **Chạy Qwen**. Hệ thống tự động cấp máy ảo Kaggle `2 × Tesla T4` qua SDK chính thức, thiết lập đường hầm qua kết nối Jupyter (không mở cổng công khai nào trên VM), khôi phục bản biên dịch `llama.cpp` CUDA SM75 đã ghim, nạp mô hình **Qwen3.8-35B-A3B-Distill (`Q4_K_M`, context `32.768`)** chia đều trên hai GPU, rồi mở cổng cục bộ `http://127.0.0.1:8001` phục vụ đồng thời **giao diện Web Chat** và **OpenAI-compatible Chat Completions API** (`alias: qwen-local`).

- **Những gì đã vận hành ổn định và có bằng chứng kiểm chứng:**
  - Đường truyền lõi KGL, truyền tệp kiểm SHA-256, quản lý worker từ xa, bàn giao cổng `8001` giữa hai VM liên tiếp không mất lịch sử chat trình duyệt, bảo mật loopback/Bearer/Origin và từ chối yêu cầu đồng thời bằng `503 worker_busy` + `Retry-After`.
  - Hiệu năng trên `2 × Tesla T4`: ở context `32.768`, độ trễ tới token nội dung đầu (TTFT không cache) đạt trung vị **2,19–2,48 giây** với prompt ~2.009 token (**17,23 giây** với prompt dài 25.459 token), tốc độ sinh đạt **60,47–69,66 token/giây**, VRAM còn dư tối thiểu **4.375 MiB** mỗi GPU.
  - Vòng đời cấp và thu hồi phiên GPU tự động qua `kagglesdk==0.1.38`, cửa sổ điều khiển GTK 4 hiển thị chuẩn tiếng Việt/Anh qua Pango, hủy hợp tác qua `SIGUSR1` và phân tách chặt quyền sở hữu giữa phiên do launcher tạo với phiên gắn thủ công.
  - Kiểm thử tự động tại thời điểm tổng hợp: **99 ca kiểm thử Python** trong `tests/` (gồm Fake Jupyter, TLS, marker, khôi phục lỗi mạng và `GtkTests` trên Wayland) và **34/34 ca kiểm thử Node.js** cho logic Web Chat.
- **Điểm còn mở trước khi đóng cổng phát hành chất lượng nội dung:**
  - Trong đợt nghiệm thu hai VM với cấu hình `Thinking Off` và giới hạn `1.024` token ([Biên bản nghiệm thu M4](2026-11-25-qwen-m4.md)), mô hình đạt **12/16** ca mỗi lượt, thấp hơn ngưỡng mục tiêu **≥ 14/16** (trượt ở các ca bắt buộc đòi hỏi phân biệt người góp ý với người nhận việc và giữ nguyên câu điều kiện/thời hạn). Mặc định sinh của giao diện chat hiện đã nâng lên `2.048` token nhưng chưa chấm lại bộ 16 ca trên cấu hình mới.

---

## 2. Kiến trúc tổng thể và sơ đồ kết nối tiến trình

Hệ thống tách bạch rõ **máy trạm người dùng (Linux Host)** và **máy ảo GPU (Kaggle VM)**. Mọi giao tiếp đi qua kênh HTTPS REST và Jupyter Kernel WebSocket (`wss://`) có sẵn của notebook; không dùng SSH, ngrok hay mở cổng ra Internet trên máy ảo.

```text
┌──────────────────────────────────────── MÁY CÁ NHÂN LINUX (HOST) ────────────────────────────────────────┐
│                                                                                                          │
│  [1. Cửa sổ KGL Desktop] (/usr/bin/python3 + GTK 4.22 + Pango)                                           │
│       │  Không ghi trực tiếp file phiên. Gọi subprocess ngắn hạn:                                        │
│       │  stdout = JSON kết quả · stderr = dòng JSON tiến độ · stdin = URL bí mật · hủy = SIGUSR1         │
│       ▼                                                                                                  │
│  [2. Bộ điều phối & CLI] (Python myenv ≥ 3.10 + kagglesdk==0.1.38)                                       │
│       ├── Quản lý khóa flock, KGL_HOME/desktop/{config,backend,launcher,session}.json                    │
│       ├── Cấp / hỏi trạng thái / hủy phiên GPU qua Kaggle REST API                                       │
│       └── Khởi chạy hoặc bàn giao tiến trình nền Proxy cục bộ (kiểm PID + procfs starttime)              │
│                                                                                                          │
│  [3. Trình duyệt Web Chat] ──┐   HTTP cùng origin (127.0.0.1:8001)                                       │
│  [4. Script / Agent / SDK] ──┴─► [5. Local Proxy Daemon] (kgl serve proxy --static examples/chat-demo)   │
│                                       │  GET /, /health, /ready, /v1/models                              │
│                                       │  POST /v1/chat/completions (JSON / SSE), POST /handle            │
│                                       ▼                                                                  │
│                              [kgl.transport.Runtime] (quản lý deadline, ping/pong nonce, mở lại WS rảnh) │
└───────────────────────────────────────┼──────────────────────────────────────────────────────────────────┘
                                        │  HTTPS REST + RFC 6455 WebSocket (Jupyter Messaging Protocol)
 ═══════════════════════════════════════╪══════════════════════ Ranh giới Kaggle Notebook Proxy ════════════
                                        ▼
┌─────────────────────────────────────── MÁY ẢO GPU KAGGLE (2 × TESLA T4) ─────────────────────────────────┐
│                                                                                                          │
│  [Jupyter Server + ipykernel chính]  (+ tùy chọn kernel phụ control_kernel_id để đọc health / hủy)       │
│       │  Thực thi snippet Python chuẩn hóa, trả kết quả qua stdout kèm marker nonce ngẫu nhiên           │
│       ├── Truyền tệp nhị phân theo khối base64 (256 KiB), kiểm toàn vẹn SHA-256 + đổi tên nguyên tử      │
│       └── Quản lý nhóm tiến trình phục vụ độc lập (start_new_session=True):                              │
│                 ▼                                                                                        │
│        [Gateway nội bộ serve.pyz] (127.0.0.1:8000 — chỉ nghe loopback trong VM)                          │
│                 ├── Backend transformers | python (load/handle) | echo                                   │
│                 └── Backend llama ──► [llama-server (CUDA SM75, ghim f4f6f2e)]                           │
│                                            └── GGUF Q4_K_M chia tensor-split 1,1 trên GPU 0 & GPU 1      │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Hai quyết định kiến trúc quan trọng trên Linux:**
1. **Tách đôi môi trường Python ở tầng Desktop:** Cửa sổ giao diện chạy bằng `/usr/bin/python3` của hệ điều hành để dùng trực tiếp `PyGObject` + `GTK 4` + hệ thống dựng chữ `Pango/HarfBuzz` (hiển thị chuẩn dấu tiếng Việt `ă, ư, ế, ộ, ỵ` bằng font hệ thống `Noto Sans` mà không cần cài biên dịch gói GUI vào Conda). Toàn bộ nghiệp vụ Kaggle SDK, phiên, worker và proxy vẫn chạy bằng Python của môi trường làm việc (`myenv`), bảo toàn định danh `sys.executable` khi đối soát chủ sở hữu tiến trình proxy.
2. **Proxy cục bộ tách rời vòng đời cửa sổ:** Sau khi khởi chạy xong, tiến trình proxy trên `127.0.0.1:8001` chạy độc lập. Người dùng có thể đóng hẳn cửa sổ KGL Desktop để giải phóng tài nguyên GUI mà không làm đứt phiên chat hay API đang chạy.

---

## 3. Chi tiết năm thành phần hệ thống

### 3.1. Lõi KGL (`kgl` 0.1.0)

`src/kgl` chỉ dùng **thư viện chuẩn Python (≥ 3.10)** ở phía máy trạm, không phụ thuộc PyTorch, WebSockets bên thứ ba hay trình duyệt tự động. [Tổng quan KGL](../../README.md) · [Kiến trúc chi tiết](../../docs/ARCHITECTURE.md)

- **Bề mặt lệnh CLI (`kgl`):**
  - Quản lý phiên: `kgl connect` (nhận URL ẩn từ prompt hoặc `--proxy-url -`), `kgl status`, `kgl stop [--kill-kernel]`, `kgl auth`.
  - Thực thi từ xa: `kgl exec '<code python>'`, `kgl exec -f script.py`, `kgl exec --shell '<lệnh>'` (trả đúng mã thoát lệnh từ xa hoặc `128 + signal`), cờ `--timeout` và `--interrupt-kernel`.
  - Truyền tệp: `kgl upload <local> <remote>`, `kgl download <remote> <local>` (đường dẫn tương đối gốc tại `/kaggle/working`, chia chunk trước base64 mặc định `256 KiB`, kiểm SHA-256 hai đầu).
  - Quản lý mô hình & phục vụ: `kgl model install|plan|fetch`, `kgl serve start|status|logs|stop|proxy`, `kgl infer`, `kgl doctor`.
  - Chuyển tiếp HTTP tổng quát: `kgl forward --remote-port <cổng_VM> [--listen 127.0.0.1:8014]` chuyển tiếp cả dữ liệu nhị phân (ví dụ mask ảnh từ dịch vụ FastAPI/SAM3 trên VM) qua Jupyter; gói nhỏ đi trực tiếp trong message, gói lớn tự động chuyển qua cơ chế truyền tệp có kiểm SHA-256.
- **API Python công khai cho ứng dụng/script ngoài:** `from kgl import Settings, SessionStore, Runtime, upload_file, download_file, infer_chat, KglError`.
- **Cơ chế truyền tải và chống giả mạo kết quả (`remote/` & `transport/`):**
  - Mọi tác vụ chạy trong `ipykernel` được nạp từ các tệp mẫu `.py` (`importlib.resources`), chèn tham số qua `repr()` một lượt. Kết quả điều khiển được bọc bằng **marker kèm nonce ngẫu nhiên theo từng lần gọi**, giúp tách bạch tuyệt đối dữ liệu giao thức khỏi `stdout` bất kỳ do mã người dùng hoặc thư viện C++ in ra.
  - Kênh WebSocket rảnh quá `20 giây` tự động mở lại trước khi gửi yêu cầu mới. Trong lúc chờ suy luận dài, client gửi ping có nonce mỗi `20 giây` kết hợp kiểm tra REST khi mất pong.
  - Ngoại lệ `ConnectionLost.sent` phân biệt rõ **lỗi trước khi ghi lên socket** (được tự động thử lại một lần nếu còn hạn thời gian và thao tác là `idempotent`) với **lỗi sau khi đã ghi** (không tự chạy lại `exec`/`infer` để tránh thực thi lặp ngoài ý muốn, trả lỗi trạng thái chưa xác định cho tầng gọi).
  - Nếu cấu hình `KGL_CONTROL_KERNEL_ID` (kernel phụ trên cùng VM), KGL đọc `/health`, dừng đúng `instance` hoặc gửi hủy suy luận ngay cả khi kernel chính đang bận truyền stream.
- **Bốn loại worker trên VM (`serve.pyz`):**
  1. `llama`: giám sát tiến trình `llama-server` (llama.cpp) trong cùng process group, chuyển tiếp Chat Completions và kiểm tra tham số theo khả năng thực tế của mô hình.
  2. `transformers`: nạp mô hình Hugging Face PyTorch/Accelerate trên một hoặc nhiều GPU CUDA, đặt ngưỡng dự phòng VRAM.
  3. `python`: nạp module tùy biến có `load(path, device)` và `handle(model, request_json) -> dict`, phục vụ qua `POST /handle` (dùng cho bài toán phân loại ảnh hoặc tác vụ riêng).
  4. `echo`: backend giả lập phục vụ kiểm thử đường truyền không cần GPU.
- **Mã thoát chuẩn của CLI:** `0` thành công · `1` lỗi chung · `2` sai cú pháp/tham số · `3` lỗi kết nối, hết hạn phiên, timeout hoặc chưa `connect` · `4` mã thực thi từ xa báo lỗi.

| Biến môi trường chính | Mặc định | Ý nghĩa vận hành |
|---|---|---|
| `KGL_HOME` | `~/.config/kgl` | Thư mục lưu phiên cục bộ (`0700`); tách riêng thư mục cho phép nối nhiều notebook song song |
| `KGL_WORKDIR` | `/kaggle/working` | Thư mục làm việc mặc định trên máy ảo Kaggle |
| `KGL_PROXY_KEY` | *(rỗng)* | Khóa Bearer bảo vệ proxy HTTP cục bộ; **bắt buộc** nếu bind ra ngoài loopback |
| `KGL_REQUEST_BYTES` | `524288` (512 KiB) | Giới hạn kích thước JSON body trước mã hóa base64 (áp dụng đồng nhất ở proxy và gateway) |
| `KGL_CHUNK_KB` | `256` (1–512) | Kích thước mỗi mảnh tệp nhị phân trước khi mã hóa base64 |
| `KGL_PING_INTERVAL` | `20` (giây) | Chu kỳ gửi WebSocket ping có nonce khi chờ phản hồi dài |
| `KGL_CONTROL_KERNEL_ID` | *(rỗng)* | ID kernel phụ dùng làm kênh điều khiển/hủy độc lập khi kernel chính đang bận |
| `KGL_INTERRUPT_INFER_KERNEL` | `0` (`1` với kernel tự tạo) | Cho phép gửi tín hiệu interrupt vào kernel chính để hủy suy luận khi không có kernel phụ |

### 3.2. Mô hình Qwen 35B và quy trình chuẩn bị trên 2 × Tesla T4

Cấu hình vận hành hằng ngày được định nghĩa tường minh trong tệp preset [qwen3.8-35b-a3b.json](../../examples/qwen35b-llama/qwen3.8-35b-a3b.json) và thực thi qua [ready.py](../../examples/qwen35b-llama/ready.py) · [BUILD.md](../../examples/qwen35b-llama/BUILD.md):

- **Thông số mô hình ghim cứng:**
  - Nguồn trọng số: `empero-ai/Qwen3.8-35B-A3B-Distill-GGUF`, kiến trúc Mixture-of-Experts `qwen35moe` (tổng 35B tham số, kích hoạt ~3B tham số mỗi token).
  - Revision mô hình: `b1f9d1dcc3de8aa867669b0ab919384aeeb9b8d5`.
  - Bản lượng tử hóa mặc định: **`Q4_K_M`** (`Qwen3.8-35B-A3B-Q4_K_M.gguf`), mã băm SHA-256 ghim cứng: `196103269085bc54c9b8f49ed21e9f53e1b56b465e8b796c6d8e31e06f63cfa5` (preset cũng khai báo sẵn SHA-256 cho `IQ4_XS`, `IQ2_M`, `Q5_K_M`).
  - Alias phục vụ: `qwen-local` · Cửa sổ ngữ cảnh mặc định: **`32.768` token**.
  - Tham số sinh mặc định của preset: `temperature = 0.6`, `top_p = 0.95`, `top_k = 20`, `max_tokens = 4096` (trên API), `timeout = 1800` giây.
  - Cờ năng lực (`capabilities`): bật đầy đủ `reasoning`, `enable_thinking`, `top_k`, `presence_penalty`, `repeat_penalty`, `response_format` và `json_schema`.
- **Gói biên dịch `llama.cpp` đóng sẵn:**
  - Biên dịch mới `llama.cpp` CUDA trên 4 vCPU của Kaggle mất ~35 phút (`2.107,91 giây`). Do đó hệ thống ghim commit `f4f6f2e7db76e98c95cc9b7fc608ea669c806044`, biên dịch trước cho kiến trúc **CUDA SM75 (Tesla T4, compute capability 7.5)** thành gói dataset ~305 MiB kèm `manifest.json`.
- **Quy trình 4 bước của `ready.py` trên mỗi phiên VM:**
  1. **Kiểm tra phần cứng & tệp đầu vào (`input`):** xác nhận máy ảo có đúng `2 × Tesla T4` qua `nvidia-smi` và tệp GGUF tồn tại tại đường dẫn gắn vào. Kiểm tra SHA-256 của tệp GGUF (lần đầu trên VM mới mất ~147 giây rồi lưu dấu vết cache theo inode/mtime/size để các lần kiểm sau chỉ mất `0,01 giây`).
  2. **Khôi phục & xác minh bản build (`build`):** giải nén gói `llama.cpp` từ dataset vào thư mục tạm rồi đổi tên nguyên tử sang đích (nếu lần trước dở dang vẫn thử lại sạch), kiểm tra `cuda_arch == 75` và chạy `--version` đối chiếu đúng mã revision `f4f6f2e...`.
  3. **Khởi động hoặc tái sử dụng worker (`worker`):** nếu `session.json` đã ghi nhận một `instance` đang sống đúng cấu hình và cổng, hệ thống tái sử dụng ngay không nạp lại model. Nếu chưa có, khởi chạy gateway + `llama-server` với `--tensor-split 1,1` và `--ctx-size 32768`.
  4. **Đối soát phân bổ GPU (`health`):** truy vấn `/health` và đối chiếu bảng tiến trình `nvidia-smi --query-compute-apps` để chắc chắn tiến trình con của worker thực sự chiếm bộ nhớ trên **cả hai** thẻ GPU trước khi báo sẵn sàng.

### 3.3. Proxy HTTP cục bộ và Hợp đồng API tương thích OpenAI

Tiến trình proxy (`src/kgl/proxy/` và trình quản lý nền [proxy.py](../../examples/qwen35b-llama/proxy.py)) lắng nghe mặc định tại `127.0.0.1:8001`. [Hợp đồng API](../../examples/qwen35b-llama/API.md)

- **Các điểm cuối (Endpoints):**
  - `GET /` và tài nguyên tĩnh: phục vụ ứng dụng Web Chat cùng origin khi chạy với `--static examples/chat-demo`.
  - `GET /health`: kiểm tra tiến trình proxy cục bộ còn sống (nhanh, không gọi lên VM).
  - `GET /ready`: kiểm tra xuyên suốt từ máy trạm → REST Jupyter → WebSocket kernel → `/health` của gateway trên VM → khớp `instance` trong `session.json`. Trả `200` kèm thông tin thiết bị, context, `capabilities` và ước tính thời gian phiên còn lại, hoặc `503` kèm trường `state` chỉ rõ nguyên nhân (`connection_lost`, `wrong_instance`, `loading`...).
  - `GET /v1/models`: liệt kê mô hình đang chạy và bí danh `qwen-local`.
  - `POST /v1/chat/completions`: nhận yêu cầu chuẩn OpenAI Chat Completions, trả JSON một lần (`stream: false`) hoặc luồng `text/event-stream` (`stream: true`).
  - `POST /handle`: điểm cuối JSON tổng quát cho worker loại `python`.
- **Quy tắc kiểm tra hợp lệ nghiêm ngặt (`src/kgl/protocol.py`):**
  - Chỉ chấp nhận `Content-Type: application/json`, đúng một header `Content-Length` và tổng kích thước ≤ `512 KiB` (`413 Payload Too Large` nếu vượt).
  - Chỉ nhận các trường trong tập cho phép (`model`, `messages`, `n=1`, `stream`, `stream_options.include_usage`, `max_tokens` **hoặc** `max_completion_tokens` — không gửi đồng thời cả hai, `temperature` ∈ `[0, 2]`, `top_p` ∈ `(0, 1]`, `top_k ≥ 0`, `stop`, `seed`, `presence_penalty` ∈ `[-2, 2]`, `repeat_penalty` kiểu float32 dương, `chat_template_kwargs: {"enable_thinking": bool}`, `response_format`). Trường lạ hoặc vượt capability của worker bị từ chối ngay với `400 Bad Request`.
  - Với `response_format` dạng `json_schema`, bộ kiểm tra duyệt đệ quy đảm bảo mọi `$ref` chỉ dùng JSON pointer cục bộ (`#/...`), chặn tham chiếu ngoài.
- **Bảo mật & Điều tiết đồng thời:**
  - Mặc định chỉ bind `127.0.0.1`. Nếu cấu hình bind ra ngoài loopback mà thiếu `KGL_PROXY_KEY`, proxy từ chối khởi động. Khóa Bearer được so sánh hằng thời gian bằng `hmac.compare_digest`.
  - Chặn tấn công DNS rebinding và CSRF từ trang web lạ bằng kiểm tra `Host` và `Origin` trên mọi yêu cầu cục bộ.
  - **Đơn luồng có kiểm soát:** mỗi worker xử lý đúng 1 yêu cầu suy luận tại một thời điểm. Yêu cầu thứ hai đến khi đang bận nhận ngay `HTTP 503` (`{"error": {"code": "worker_busy", ...}}`) kèm header `Retry-After: 1` (trong ~2–3 ms) mà không làm gián đoạn luồng SSE đang chảy.
  - **Bàn giao cổng không đứt quãng khi đổi VM:** `proxy.py` ghi nhận `(PID, starttime trong /proc/<pid>/stat)`. Khi chuyển sang VM mới (kể cả khác thư mục `KGL_HOME` với cờ `--from-home`), script xác minh worker mới đã `ready` hoàn toàn rồi mới thay thế tiến trình proxy cũ trên cổng `8001`; nếu VM mới lỗi, proxy cũ vẫn được giữ nguyên.

**Ví dụ hợp đồng dữ liệu API (đã lược giản để kiểm tra tự động hoặc tích hợp AI):**

```json
// Request: POST http://127.0.0.1:8001/v1/chat/completions
{
  "model": "qwen-local",
  "messages": [
    {"role": "system", "content": "Chỉ trích xuất thông tin có trong văn bản nguồn."},
    {"role": "user", "content": "Lan gửi báo cáo trước thứ Sáu. Minh xác nhận phòng họp."}
  ],
  "chat_template_kwargs": {"enable_thinking": false},
  "max_tokens": 512,
  "stream": false,
  "response_format": {
    "type": "json_schema",
    "json_schema": {
      "name": "action_items",
      "strict": true,
      "schema": {
        "type": "object",
        "properties": {
          "items": {
            "type": "array",
            "items": {
              "type": "object",
              "properties": {
                "owner": {"type": "string"},
                "task": {"type": "string"},
                "due": {"type": ["string", "null"]}
              },
              "required": ["owner", "task", "due"],
              "additionalProperties": false
            }
          }
        },
        "required": ["items"],
        "additionalProperties": false
      }
    }
  }
}
```

- Khi `stream: false`: ứng dụng đọc chuỗi kết quả tại `choices[0].message.content` và kiểm tra `choices[0].finish_reason == "stop"` (nếu `"length"` nghĩa là chạm trần token trước khi sinh xong).
- Khi `stream: true`: proxy chỉ phát sự kiện kết thúc `data: [DONE]` sau khi gateway trên VM xác nhận lượt sinh đã hoàn tất; nếu đứt kết nối giữa chừng, proxy phát sự kiện lỗi SSE để client không nhận nhầm văn bản cụt là câu trả lời hoàn chỉnh.

### 3.4. Giao diện Web Chat (`examples/chat-demo`)

Ứng dụng trình duyệt viết thuần bằng **ES Modules chuẩn và CSS gốc**, không cần bước bundler/build, chạy cùng origin trên cổng `8001`. [Hướng dẫn chatbot](../../examples/chat-demo/README.md)

- **Bố cục làm việc 3 cột & hiển thị trạng thái trực quan:**
  - Cột trái: lịch sử hội thoại, tìm kiếm toàn văn (khớp tiêu đề, nội dung các nhánh và thẻ tiếng Việt), ghim hội thoại, lọc theo thẻ/ngày và cài đặt giao diện (`Graphite` tối, `Fog` sáng hoặc theo hệ thống).
  - Cột giữa: khung hội thoại hiển thị Markdown an toàn (bảng, danh sách kiểm, khối mã có nút sao chép, giữ nguyên HTML thô dạng văn bản thuần để chống XSS), khung nhập liệu tự giãn dòng tôn trọng bộ gõ tiếng Việt (IME) cùng linh vật Canvas 2D **Pixel Cat** phản ánh trạng thái kết nối / đọc nguồn / suy nghĩ / đang viết / lỗi mà không chèn thêm chữ vào prompt.
  - Cột phải (Session Rail có thể thu gọn): thông tin môi trường GPU/context từ `/ready`, biểu đồ phân rã ngân sách token & kích thước byte UTF-8, danh sách nguồn đính kèm, cấu hình sinh theo từng cuộc trò chuyện và công cụ sao lưu.
- **Quản lý nguồn tài liệu, ngân sách context và bàn giao hội thoại:**
  - Hỗ trợ kéo-thả tệp văn bản/mã nguồn UTF-8 (`.txt`, `.md`, `.csv`, `.json`, `.log`, `.py`...; tự từ chối tệp nhị phân/PDF hoặc UTF-8 lỗi), cho phép chọn khoảng dòng và **ghim nguồn (pinned sources)** xuyên suốt nhiều lượt.
  - Bộ lập ngân sách (`js/budget.js`) khử trùng lặp nguồn đã ghim đối với lịch sử và tính **chính xác số byte UTF-8 sau khi escape JSON** so với trần `512 KiB` của proxy cũng như trần `32.768` token của worker. Khi bỏ chọn một nguồn đính kèm, các khối nội dung tương ứng trong lịch sử cũng tự động được lược khỏi các yêu cầu gửi đi sau đó mà không xóa bản ghi hiển thị.
  - Mặc định với Qwen 35B: tắt `Thinking` và đặt trần trả lời **`2.048` token** (có thể nâng lên `4.096` cho báo cáo dài; khi bật `Thinking`, phần suy luận và câu trả lời dùng chung hạn mức này). Khi hội thoại đầy context, tính năng **Handover** tóm lược các quyết định/thời hạn đã chốt và nguồn đang ghim sang một cuộc trò chuyện mới có liên kết cha-con (`parentId`).
- **Cây rẽ nhánh, phục hồi lỗi và công cụ nghiệp vụ:**
  - Sửa bất kỳ tin nhắn người dùng nào sẽ **rẽ nhánh (fork)** giữ nguyên nhánh cũ để chuyển qua lại; nút **Regenerate** lưu nhiều biến thể trả lời (`variants`); câu trả lời chạm trần `length` có nút **Continue** nối tiếp kèm vạch đánh dấu rõ ràng.
  - Sau khi bấm **Stop** hoặc gặp `503 worker_busy`, bộ thăm dò đơn luồng (`poller`) tự hỏi `/ready` theo `Retry-After` (tối đa 30 giây) đến khi worker rảnh trở lại; thông báo lỗi mất phiên hướng dẫn mở lại **KGL Desktop** để kết nối lại VM.
  - Tích hợp sẵn thư viện lệnh tắt `/` (`/tomtat`, `/action`, `/soan`, `/email`, `/dich`, `/review`, `/sosanh`) với biến `{{date}}`, `{{selection}}` và `{{clipboard}}` (xin phép tường minh); chế độ **Tóm tắt** tách Quyết định / Đề xuất / Câu hỏi mở; chế độ **Viết lại** đối chiếu song song và cảnh báo nếu làm lệch tên riêng, con số hoặc thời hạn; chế độ **Action items** dùng `json_schema` trích xuất bảng `Task · Owner · Due · Source quote`, tự tô sáng câu trích dẫn khớp trong văn bản gốc, gắn cờ câu không khớp và xuất CSV/TSV đã vô hiệu hóa công thức bảng tính (`=`, `+`, `-`, `@`).
- **Lưu trữ cục bộ đa tab và sao lưu:**
  - Lưu trong `localStorage` gắn với `(browser profile, http://127.0.0.1:8001)` kèm bộ lưu nháp giảm chấn (`debounce`). Khi hai tab sửa cùng một cuộc trò chuyện, hệ thống phát hiện xung đột, giữ bản đã lưu an toàn và cho phép xuất JSON bản đang sửa trước khi tải lại. Hỗ trợ xuất/nhập bản sao lưu đầy đủ schema **v2** (tương thích ngược **v1**) và xuất từng cuộc trò chuyện ra `.md`.

### 3.5. KGL Desktop Launcher (GTK 4 + `Launcher` + `KaggleSessions`)

Thành phần điều khiển trên máy trạm Linux gồm giao diện [gtk_desktop.py](../../examples/qwen35b-llama/gtk_desktop.py), bộ từ điển song ngữ [i18n.py](../../examples/qwen35b-llama/i18n.py), điểm vào CLI/adapter [launch.py](../../examples/qwen35b-llama/launch.py), bộ điều phối trạng thái [launcher.py](../../src/kgl/desktop/launcher.py) và adapter SDK [kaggle.py](../../src/kgl/desktop/kaggle.py). [Thiết kế & nâng cấp v2](../../docs/PLAN-desktop-launcher.md)

- **Giao diện GTK 4 & Tích hợp môi trường GNOME/Wayland:**
  - Định danh ứng dụng chuẩn XDG `APP_ID = "io.github.dythanh22.KglDesktop"`. Lệnh `launch.py install-desktop` ghi mục chính `~/.local/share/applications/io.github.dythanh22.KglDesktop.desktop`, lối tắt ẩn `kgl-desktop.desktop` (`NoDisplay=true` để lệnh `gtk-launch kgl-desktop` từ terminal vẫn hoạt động mà không bị nhân đôi biểu tượng trong menu GNOME) và cài icon vector chip chữ **K** vào `~/.local/share/icons/hicolor/scalable/apps/io.github.dythanh22.KglDesktop.svg`.
  - Hỗ trợ chuyển đổi tức thì **Tiếng Việt ↔ English** (lưu bền vững vào `config.json`), hiển thị huy hiệu hạn mức GPU tuần bất đồng bộ (ví dụ `GPU tuần: còn 13h 00p / 30h`), chọn nhanh tối đa 8 notebook gần đây (nhận cả chuỗi `owner/slug` lẫn URL đầy đủ `https://www.kaggle.com/code/owner/slug/...`), thanh tiến trình **Stepper 6 bước** (`create → connect → input → build → worker → proxy`), nút mở Web Chat và nút sao chép nhanh Base URL `/v1`.
  - Thứ tự tự động tìm Python backend: cờ `--backend-python` → biến môi trường `KGL_BACKEND_PYTHON` → `$CONDA_PREFIX/bin/python` → tệp `KGL_HOME/desktop/backend.json` (ghi lúc cài shortcut). Nếu thiếu, cửa sổ báo lỗi rõ thay vì chạy nhầm bằng Python hệ thống.
- **Tương tác với Kaggle SDK (`kagglesdk==0.1.38`):**
  - Xác thực qua `~/.kaggle/kaggle.json` hoặc `KAGGLE_API_TOKEN`. Trước khi tạo phiên, `KaggleSessions.create()` gọi `GetKernel` đọc cấu hình notebook (bắt buộc notebook đã bật GPU trên Kaggle), rồi gọi `CreateKernelSession` giữ nguyên `machine_shape` (`NvidiaTeslaT4`), `enable_internet` và `docker_image` của notebook.
  - Theo dõi tiến trình cấp máy qua `GetOperation` mỗi 3 giây (hạn 300 giây) tới khi `done=True` để nhận `kernelSessionId` và `tokenizedJupyterUrl`.
  - Thu hồi máy ảo qua `CancelKernelSession(kernel_session_id=...)` rồi xác minh kép bằng `GetOperation` và việc cổng Jupyter thực sự đóng kết nối. *(Lưu ý thực nghiệm quan trọng: API `GetKernelSessionStatus` trả `404` đối với notebook nháp `current_version_number=0`, nên tuyệt đối không dùng làm nguồn đối soát phiên tương tác).*
- **Các bất biến an toàn về quyền sở hữu và khôi phục sự cố:**
  1. **Không bao giờ tắt nhầm VM của người dùng:** Phiên do launcher tự cấp có `source = "created"` → giao diện chỉ hiện nút **Kết thúc phiên GPU** (`end-session`, cấm gọi `detach` cục bộ để tránh bỏ rơi GPU đang tính phí). Ngược lại, phiên người dùng tự mở trình duyệt rồi dán URL có `source = "attached"` → giao diện chỉ hiện nút **Ngắt kết nối** (`detach`, chỉ xóa trạng thái máy trạm, không đụng tới VM trên Kaggle).
  2. **Không dừng nhầm worker hoặc proxy ngoại lai:** Lệnh `stop-worker` chỉ được phép dừng khi `worker == owned_worker`; proxy chỉ được dừng/thay thế khi khớp cả `proxy_pid` lẫn `proxy_birth`.
  3. **Chống thao tác trên phiên cũ (`--expected-run`):** Mỗi lần gắn hoặc cấp phiên sinh một mã `run` mới; cửa sổ GTK luôn gửi kèm `--expected-run <run>` để nếu trạng thái đã đổi từ terminal khác, thao tác bị chặn ngay.
  4. **Ghi ý định trước khi gọi mạng (`Write-Ahead Intent`):** Trước khi phát lệnh `CreateKernelSession`, backend ghi trước `phase="create"` xuống đĩa. Nếu rớt mạng ngay lúc chờ HTTP phản hồi, trạng thái lưu lại là `phase="unknown", error_code="create_uncertain"`, buộc người dùng kiểm tra thay vì bấm chạy lại làm cấp trùng phiên GPU thứ hai.
  5. **Tự động thu hồi khi lỗi giữa chừng & Hủy hợp tác qua `SIGUSR1`:** Nếu bước kiểm GGUF, khôi phục build hoặc nạp worker thất bại (hoặc người dùng bấm Hủy / đóng cửa sổ và chọn hủy), cửa sổ GTK gửi tín hiệu `SIGUSR1` cho backend. Backend không bị ngắt thô bạo giữa chừng như `SIGINT`, mà đặt `cancel_event` để chủ động gọi `CancelKernelSession` thu hồi VM vừa cấp. Nếu chưa xác nhận chắc chắn Kaggle đã dừng máy, backend giữ nguyên `session_id` với `phase="unknown", error_code="cancel_unconfirmed"` để người dùng bấm thu hồi lại.

---

## 4. Ba luồng thực thi và Lược đồ dữ liệu bền vững

### 4.1. Ba luồng thực thi chuẩn

1. **Luồng khởi chạy 1 chạm (`start`):**
   `KglGtkWindow` kiểm tra cú pháp `owner/slug` → gọi subprocess `launch.py start --notebook <slug> [--expected-run <id>]` → `Launcher.execute()` lấy khóa độc quyền `flock` trên `launcher.lock` → lưu notebook vào `config.json` → ghi ý định `create` → `KaggleSessions.create()` & `poll()` lấy `session_id` + `tokenizedJupyterUrl` → `Qwen.connect()` lưu `session.json` (quyền `0600`) → `prepare_qwen()` lần lượt chạy và phát sự kiện JSON qua `stderr` cho các pha `input`, `build`, `worker`, `health` → `proxy.manage()` khởi chạy hoặc tái sử dụng tiến trình nền trên cổng `8001` → ghi bản ghi hoàn tất `phase="ready"` ra `launcher.json` và in ra `stdout` → GTK bật nút **Mở Chat** và truy vấn lại hạn mức quota. *(Nếu dùng `attach`, URL bí mật đi qua `stdin`, bỏ qua bước `create` và bắt đầu từ `connect`).*
2. **Luồng một lượt suy luận / chat:**
   Trình duyệt (hoặc script API) gửi `POST /v1/chat/completions` tới `127.0.0.1:8001` → `proxy/handler.py` xác thực `Host`/`Origin`/`Bearer`, kiểm giới hạn `512 KiB` và chuẩn hóa tham số qua `protocol.chat_args()` → `client/infer.py` đóng gói payload base64, gọi `Runtime.execute()` qua WebSocket tới `ipykernel` → snippet `INFER` trên VM gọi `http://127.0.0.1:8000/internal/chat` kèm `X-Kgl-Instance` và `X-Kgl-Request-Id` → `vm/gateway.py` khóa khe sinh duy nhất và chuyển tiếp tới `llama-server` → từng mảnh token SSE được bọc marker nonce đi ngược qua stdout của kernel về proxy rồi trả thẳng cho trình duyệt tới khi kết thúc bằng `data: [DONE]`.
3. **Luồng dừng, đóng cửa sổ và đối soát:**
   - **Bấm Stop trên trình duyệt:** ngắt kết nối đọc HTTP SSE phía client, giữ nguyên đoạn chữ đã nhận và tự thăm dò `/ready` chờ worker nhả lượt.
   - **Đóng cửa sổ GTK khi đang rảnh:** diệt ngay mọi tiến trình đọc `quota` chạy nền (`stop_background_queries()`), tắt bộ đếm nhịp giao diện và thoát GTK; worker cùng proxy `8001` vẫn tiếp tục chạy phục vụ Web Chat.
   - **Bấm Dừng worker (`stop-worker`):** tắt tiến trình `serve.pyz` + `llama-server` để giải phóng toàn bộ VRAM trên hai T4 nhưng giữ nguyên máy ảo và kết nối Jupyter (`phase="worker-stopped"`).
   - **Bấm Kết thúc phiên GPU (`end-session`) / Ngắt kết nối (`detach`):** với phiên `created`, dừng proxy thuộc quyền sở hữu, gọi `CancelKernelSession` trên Kaggle, xóa `session.json` và đưa `launcher.json` về `idle` (hoặc `unknown / cancel_unconfirmed` nếu Kaggle chưa xác nhận dừng); với phiên `attached`, dừng proxy thuộc quyền sở hữu và xóa kết nối cục bộ.

### 4.2. Lược đồ các tệp trạng thái trong `KGL_HOME/desktop/`

Thư mục trạng thái mặc định nằm tại `~/.config/kgl/desktop/` (quyền `0700`), mọi thao tác ghi đều dùng tệp tạm cùng thư mục kèm `fsync` + `os.replace` nguyên tử. Khi gửi báo cáo lỗi ra ngoài, **tuyệt đối không đính kèm `session.json`**.

| Tệp | Quyền | Nội dung và lược đồ JSON minh họa (đã ẩn dữ liệu nhạy cảm) |
|---|---|---|
| `config.json` | `0600` | Lưu notebook gần nhất, danh sách tối đa 8 notebook và ngôn ngữ giao diện:<br>`{"notebook": "owner/test-kgl", "recent": ["owner/test-kgl"], "lang": "vi"}` |
| `backend.json` | `0600` | Lưu đường dẫn tuyệt đối tới Python backend khi chạy `install-desktop`:<br>`{"backend_python": "/path/to/envs/myenv/bin/python3.12"}` |
| `launcher.json` | `0600` | Trạng thái vòng đời của bộ điều phối (`Record`, `schema: 1`):<br>`{"schema": 1, "notebook": "owner/test-kgl", "run": "a1b2...", "source": "created", "phase": "ready", "operation": "operations/create-kernel-session/100001", "session_id": 100001, "kernel": "k-uuid", "revision": "rev-uuid", "worker": "inst-id", "owned_worker": "inst-id", "proxy_pid": 12345, "proxy_birth": "987654", "proxy_action": "started", "proxy_owned": true, "checked": 1764230000.0, "error_code": ""}` |
| `session.json` | `0600` | **Nhạy cảm** — chứa `base_url` có token Jupyter, `kernel_id`, `headers`, `revision` (khóa lạc quan giữa nhiều terminal), `llama_manifest` và bản ghi `serve` (`port`, `model`, `backend`, `instance`, `capabilities`, `defaults`, `alias`, `quant`). |

**Bảng phân loại mã lỗi (`error_code`) trong `launcher.json` và sự kiện tiến trình:**
- Nhóm SDK & Cấp phiên (`create`): `sdk_missing`, `sdk_version`, `auth_failed`, `notebook_not_found`, `metadata_failed`, `wrong_gpu`, `quota_exceeded`, `create_rejected`, `create_uncertain`, `create_failed`, `create_timeout`, `poll_failed`, `missing_url`, `cancel_unconfirmed`, `cancelled`.
- Nhóm Kết nối & Môi trường VM (`connect` / `input` / `build`): `failed_connect`, `interrupted_connect`, `connection_lost`, `missing_input`, `gpu_unavailable`, `input_probe`, `checksum`, `build_access`, `build_verify`.
- Nhóm Phục vụ & Proxy (`worker` / `proxy` / `refresh`): `port_conflict`, `proxy_down`.

---

## 5. Bằng chứng thực nghiệm, Hiệu năng và Đánh giá chất lượng

### 5.1. Hiệu năng suy luận và mức chiếm dụng VRAM trên `2 × Tesla T4` (15.360 MiB × 2)

Số liệu đo trực tiếp với `Qwen3.8-35B-A3B-Distill Q4_K_M`, `llama.cpp f4f6f2e` (SM75), `tensor_split = 1,1`, tắt `Thinking` ([Báo cáo M3.5](2026-11-24-qwen-m3-5.md) · [Báo cáo L9–L10](2026-11-25-qwen-l9-l10.md) · [Nghiệm thu M4](2026-11-25-qwen-m4.md)):

| Cửa sổ Context | Kịch bản đo | Token đầu vào | TTFT (tới nội dung đầu) | Tốc độ sinh | Đỉnh VRAM GPU 0 / GPU 1 | VRAM trống thấp nhất |
|---:|---|---:|---:|---:|---:|---:|
| `4.096` | Prompt dài ~78% ctx | 3.174 | 3,09 s | 68,01 tok/s | 10.595 / 10.045 MiB | 4.765 MiB |
| **`32.768` *(mặc định)*** | **3 memo nghiệp vụ (VM B, không cache)** | **2.009** | **trung vị 2,19 s** | **trung vị 69,55 tok/s** | **~10.985 / 10.435 MiB** | **≥ 4.375 MiB** |
| **`32.768` *(mặc định)*** | **Prompt dài ~78% ctx** | **25.459** | **17,23 s** | **60,47 tok/s** | **10.985 / 10.435 MiB** | **4.375 MiB** |
| `32.768` *(mặc định)* | Sát trần qua proxy (`109,8 KiB`) | 29.187 | 19,31 s | hoàn tất `stop` | — | — |
| `65.536` | Prompt dài ~78% ctx | 50.957 | 37,55 s | 53,77 tok/s | 11.433 / 10.883 MiB | 3.927 MiB |
| `131.072` | Prompt dài ~78% ctx | 102.041 | 93,43 s | 44,34 tok/s | 12.331 / 11.781 MiB | 3.029 MiB |
| `262.144` *(cực đại)* | Prompt dài ~78% ctx (`timeout 420s`) | 204.305 | 267,47 s | 32,23 tok/s | 14.123 / 13.573 MiB | 1.237 MiB |

- **Thời gian khởi động lạnh và dùng lại ấm (đo trên VM B tại M4):** Khôi phục gói build + băm SHA-256 lạnh tệp GGUF (`147,01 s`) + nạp mô hình lên hai GPU mất tổng cộng **`172,26 giây`** (đạt ngưỡng ≤ 250 s); bàn giao proxy mất `14,70 giây`. Ở các lần gọi lại trên cùng VM, kiểm SHA-256 từ cache chỉ mất **`0,01 giây`** và dùng lại ngay tiến trình worker đang chạy.

### 5.2. Kiểm chứng vòng đời GPU SDK, Launcher GTK 4 và Bộ kiểm thử tự động

- **Nghiệm thu SDK Kaggle thật (M0 ngày 27/11/2026):** Với `kagglesdk==0.1.38`, đã xác nhận trọn vòng trên notebook thật: `GetKernel` đọc đúng metadata → `CreateKernelSession` cấp đúng `2 × Tesla T4` kèm GGUF và dataset build → `tokenizedJupyterUrl` chạy thành công `print(2)` qua `JupyterClient` → `CancelKernelSession` thu hồi phiên an toàn (idempotent) và đóng cổng Jupyter. [Chi tiết M0 SDK](../../examples/qwen35b-llama/QWEN35B-KAGGLE.md)
- **Kiểm thử tự động tại thời điểm tổng hợp (27/11/2026):**
  - Toàn bộ kho kiểm thử Python (`PYTHONPATH=src /usr/bin/python3 -m unittest discover -s tests -t . -v`): **99 ca kiểm thử, 0 lỗi** (bao gồm `LauncherTests`, `QwenFlowTests`, `QwenProxyTests`, `QwenReadyTests`, `ServeTests`, `ForwardTests`, `RecoveryTests`, `TransportTests`, `SessionUpdateTests`, `TlsTests`).
  - Kiểm thử giao diện `GtkTests` trên phiên Wayland thật (`/usr/bin/python3`): **Đạt**, xác nhận Pango/Noto Sans ở cỡ 10pt và 15pt có `unknown_glyphs == 0` và không cắt dấu tiếng Việt, tải quota nền không chặn cửa sổ, đổi ngôn ngữ VI↔EN lưu bền qua lần mở lại, truyền URL qua `stdin` không lộ trên `argv`, hủy hợp tác `SIGUSR1` + trạng thái `cancel_unconfirmed`, và diệt sạch tiến trình con đọc quota ngay khi đóng cửa sổ.
  - Kiểm thử logic Web Chat (`node --test examples/chat-demo/tests/*.mjs`): **34/34 ca đạt** trên cả 5 tệp kiểm thử (schema Action Items, định vị trích dẫn nguồn, xuất CSV/TSV an toàn, lệnh `/`, ngân sách token & số byte UTF-8, rẽ nhánh hội thoại, khử trùng lặp nguồn, xung đột đa tab và sao lưu `v1`/`v2`).

### 5.3. Phân tích chất lượng nội dung mô hình (Điểm mở 12/16)

Trong [Biên bản nghiệm thu M4](2026-11-25-qwen-m4.md), bộ đánh giá 16 ca nghiệp vụ ([eval/README.md](../../examples/qwen35b-llama/eval/README.md)) được chạy trên cả hai VM với `Thinking Off` và `max_tokens = 1024`:
- **Độ ổn định kỹ thuật:** `16/16` lượt ở cả hai VM đều kết thúc sạch với `finish_reason = "stop"` và `data: [DONE]`.
- **Điểm chấm theo rubric nội dung:** cả hai lượt đạt **12/16** (ngưỡng phát hành yêu cầu **≥ 14/16** và không trượt ca bắt buộc). Các dạng sai lệch cụ thể cần lưu ý khi ứng dụng:
  1. *Nhầm vai trò trong trích xuất đầu việc (`E1`, `E2` — ca bắt buộc):* đưa người chỉ tham gia cuộc họp hoặc chỉ nêu ý kiến góp ý (như nhân vật “Quân”) vào danh sách người nhận việc.
  2. *Rút gọn hoặc gán nhầm điều kiện/thời hạn (`W3`, `S2`, ví dụ API):* lược mất điều kiện đi kèm khi thất lạc tài sản (`W3`), gán nhầm mốc “thứ Sáu” từ sự kiện nhận phản hồi sang hạn xác minh (`S2`), hoặc rút “trước thứ Sáu” thành “thứ Sáu” ở 1/4 lượt chạy mẫu.
  3. *Suy diễn ngoài văn bản nguồn hoặc tự tính toán trái yêu cầu (`S4`, `C1`):* thêm nhận định ngoài nguồn (`S4`), tự tính chênh lệch số học khi đề bài yêu cầu chỉ đối chiếu nguyên văn (`C1`), hoặc thêm nhãn dẫn nhập khi được yêu cầu chỉ in mã duy nhất ở prompt 29K token.
- **Khuyến nghị vận hành hiện tại:** Với tác vụ tự động hóa quyết định, cần dùng chế độ **Action items có trích dẫn nguồn** của Web Chat (hoặc kiểm đối chiếu chuỗi với văn bản gốc) và thực hiện một đợt chấm lại bộ 16 ca trên cấu hình mặc định mới (`max_tokens = 2048`, so sánh thêm với chế độ bật `Thinking` cho các ca suy luận điều kiện).

---

## 6. Giới hạn thiết kế đã biết

1. **Xử lý tuần tự từng yêu cầu trên mỗi worker:** `serve.pyz` và một `ipykernel` phục vụ 1 lượt sinh tại một thời điểm; phù hợp cho cá nhân làm việc chuyên sâu và tích hợp script tuần tự, không thiết kế cho nhiều người dùng gọi đồng thời (các yêu cầu trùng thời điểm nhận `503` + `Retry-After`).
2. **Giới hạn kích thước một HTTP request qua đường hầm (`512 KiB` mặc định):** Đủ rộng cho hội thoại văn bản 32K token và mã nguồn đính kèm, nhưng nếu cần gửi tệp lớn hoặc ảnh độ phân giải cao qua `kgl forward` (như dịch vụ SAM3), cần nâng tường minh `KGL_REQUEST_BYTES` đồng bộ lúc chạy.
3. **Độ trễ nhả GPU sau khi bấm Stop trên trình duyệt:** Nút **Stop** cắt luồng hiển thị ngay lập tức ở phía trình duyệt, nhưng trên máy ảo (khi chưa gắn `control_kernel_id` riêng), worker có thể mất thêm vài giây (quan sát 6–13 giây ở M4) để kết thúc lượt sinh hiện tại trước khi `/ready` báo rảnh cho lượt tiếp theo.
4. **Giới hạn đối soát phiên của Kaggle API trên notebook nháp:** Do `GetKernelSessionStatus` trả `404` với notebook chưa xuất bản version (`current_version_number=0`), trạng thái chạy thực tế dựa trên phản hồi `GetOperation` và kết nối trực tiếp tới cổng Jupyter của phiên.

---

## 7. Hồ sơ tra cứu mã nguồn và Hướng dẫn review độc lập (cho người và AI)

Mọi đường dẫn dưới đây tính từ gốc repository. Người hoặc AI chỉ đọc báo cáo này có thể dùng bảng sau để khoanh vùng chính xác tệp/hàm cần yêu cầu thêm nếu muốn kiểm toán sâu từng chi tiết mã lệnh. *(Lưu ý: cần đọc working tree ngày 27/11/2026 sau commit `df8ac39` để có đầy đủ các tệp GTK 4 mới).*

### 7.1. Bản đồ mã nguồn theo tầng trách nhiệm

| Tầng chức năng | Tệp hoặc thư mục từ gốc repo | Trách nhiệm chính & Điểm cần đối chiếu |
|---|---|---|
| Điểm vào CLI lõi | `pyproject.toml`, `src/kgl/cli/app.py`, `src/kgl/cli/commands/` | Khai báo script `kgl`, parser và các nhóm lệnh `session`, `execute`, `files`, `serve`, `model`, `infer`, `doctor`, `forward`. |
| Cấu hình & Lưu phiên | `src/kgl/core/config.py`, `src/kgl/core/state.py`, `src/kgl/core/errors.py` | `Settings.from_env()`, khóa lạc quan `revision` trong `SessionStore.save()`, quyền `0600`, ẩn token qua `redact_url()`, phân cấp `KglError` / `ConnectionLost.sent`. |
| Đường truyền Jupyter | `src/kgl/transport/runtime.py`, `src/kgl/transport/jupyter.py`, `src/kgl/transport/ws.py` | Quản lý thời hạn (`deadline`), mở lại kênh rảnh ≥ 20s, ping/pong có nonce, REST kernel và client WebSocket RFC 6455 tự viết. |
| Thực thi từ xa | `src/kgl/remote/renderer.py`, `src/kgl/remote/markers.py`, `src/kgl/remote/snippets/` | Render tham số `repr()`, tách dữ liệu điều khiển bằng marker nonce trên `stdout`, truyền chunk tệp, kiểm health, inference và dừng tiến trình. |
| Quản lý Worker & Hợp đồng | `src/kgl/client/serve_manager.py`, `src/kgl/client/infer.py`, `src/kgl/protocol.py`, `src/kgl/backends.py` | Tải `serve.pyz` lên VM, quản lý định danh `instance`, kiểm tra hợp lệ `chat_args()`, `LLAMA_FIELDS` và `response_format`. |
| Gateway trong VM | `src/kgl/vm/gateway.py`, `src/kgl/vm/state.py`, `src/kgl/vm/backends/llama.py` | Khóa đơn luồng trên loopback `:8000` của VM, quản lý nhóm tiến trình `llama-server`, chuyển tiếp tham số sinh và trả lỗi/stream. |
| Proxy HTTP cục bộ | `src/kgl/proxy/handler.py`, `src/kgl/proxy/forward.py`, `src/kgl/proxy/security.py`, `src/kgl/proxy/static.py` | Các route `/health`, `/ready`, `/v1/models`, `/v1/chat/completions`, `/handle`; kiểm `Host`/`Origin`/`Bearer`; phục vụ tệp tĩnh cùng origin; chuyển tiếp nhị phân `forward`. |
| Bộ điều phối Desktop | `src/kgl/desktop/launcher.py`, `src/kgl/desktop/kaggle.py` | Máy trạng thái `Launcher.execute()`, khóa `launcher.lock`, quyền sở hữu `source`/`owned_worker`/`proxy_owned`, tích hợp `kagglesdk==0.1.38`. |
| Ứng dụng Qwen & GTK 4 | `examples/qwen35b-llama/{launch.py, ready.py, restore_worker.py, proxy.py, gtk_desktop.py, i18n.py, kgl-desktop.svg}` | Ghép nối Qwen vào `Launcher`, kiểm SHA-256/GPU/build, quản lý tiến trình nền proxy, cửa sổ `KglGtkWindow`, `BackendRunner`, hủy `SIGUSR1` và cài đặt XDG `.desktop`. |
| Ứng dụng Web Chat | `examples/chat-demo/{demo.html, styles/, js/, tests/}` | `main.js`, `api.js`, `state.js`, `storage.js`, `budget.js`, `branches.js`, `markdown.js`, `mascot.js` và `js/tasks/{action_items,files,organize,prompts,sampling,work_templates}.js`. |
| Các ví dụ mở rộng khác | `examples/agent/`, `examples/image-classifier/`, `examples/sam3-service/` | Ví dụ gọi suy luận từ script Python, phân loại ảnh qua handler `POST /handle` và dịch vụ phân đoạn ảnh SAM3 qua `kgl forward`. |

### 7.2. Bảng câu hỏi kiểm toán nhanh khi cần đối chiếu sâu

| Câu hỏi kiểm toán | Gói tệp cần đọc đầu tiên | Dấu hiệu đúng/sai cần kiểm tra |
|---|---|---|
| Hai cửa sổ hoặc hai terminal thao tác cùng lúc có cấp trùng hoặc tắt nhầm GPU không? | `src/kgl/desktop/launcher.py`, `src/kgl/desktop/kaggle.py`, `tests/test_desktop.py` | Kiểm khóa không chặn `launcher.lock`, cờ `--expected-run`, ghi ý định trước `CreateKernelSession` (`create_uncertain`), phân biệt `source=="created"` với `"attached"` và nhánh giữ `session_id` khi `cancel_unconfirmed`. |
| Đóng cửa sổ GTK lúc đang chạy hoặc lúc rảnh có để sót tiến trình mồ côi không? | `examples/qwen35b-llama/gtk_desktop.py`, `examples/qwen35b-llama/launch.py`, `tests/test_desktop.py` | Tách biệt 3 loại tiến trình: tiến trình `quota` nền bị diệt ngay trong `stop_background_queries()`, tiến trình `start`/`attach` nhận `SIGUSR1` để tự thu hồi VM rồi mới thoát, còn `proxy` chỉ sống tiếp khi đã bàn giao ở pha `ready`. |
| Luồng SSE bị ngắt, timeout hoặc gửi chồng request có làm hỏng trạng thái worker không? | `src/kgl/proxy/handler.py`, `src/kgl/client/infer.py`, `src/kgl/transport/runtime.py`, `tests/test_files_and_serving.py` | Kiểm điều kiện chỉ phát `[DONE]` khi upstream báo hoàn tất, trả `503` + `Retry-After` không chạm vào stream đang chạy, và mở lại kênh WebSocket sạch ở yêu cầu kế tiếp. |
| Web Chat có gửi rò rỉ nguồn đã bỏ chọn hoặc vượt trần `512 KiB` / `32K` token không? | `examples/chat-demo/js/budget.js`, `js/tasks/files.js`, `js/branches.js`, `js/storage.js`, `examples/chat-demo/tests/` | Kiểm khử trùng lặp nguồn ghim trên các lượt cũ khi bỏ chọn, phép đếm byte UTF-8 sau JSON escape, bảo toàn nhánh khi fork/regenerate và xử lý xung đột lưu trữ giữa hai tab. |
| Chất lượng mô hình Qwen đã đủ tin cậy cho nghiệp vụ trích xuất tự động chưa? | `examples/qwen35b-llama/qwen3.8-35b-a3b.json`, `examples/qwen35b-llama/eval/{cases.json, README.md}`, `docs/reports/2026-11-25-qwen-m4.md` | Đối chiếu từng ca trượt (`E1`, `E2`, `W3`, `S2`, `S4`, `C1`) với cấu hình sinh (`Thinking`, `max_tokens`) và cơ chế kiểm trích dẫn nguồn (`locateQuote`). |

### 7.3. Prompt mẫu giao việc cho AI hoặc chuyên gia review độc lập

> Bạn đang đánh giá hệ thống KGL + Qwen 35B + Web Chat + KGL Desktop (GTK 4) theo bản báo cáo kỹ thuật ngày 27/11/2026. Dựa hoàn toàn trên kiến trúc, giao thức, máy trạng thái và số liệu trong báo cáo:
> 1. Hãy chọn một hoặc nhiều luồng (cấp/thu hồi phiên GPU, đường truyền suy luận SSE qua Jupyter, hoặc quản lý ngữ cảnh & nguồn đính kèm trên Web Chat) và truy vết đường đi dữ liệu, bên nắm quyền sở hữu trạng thái cùng điều kiện hoàn tất/khôi phục lỗi.
> 2. Với mỗi rủi ro hoặc điểm nghi vấn phát hiện được, hãy nêu rõ: mức độ tác động, chuỗi sự kiện kích hoạt, tệp/thành phần liên quan, bằng chứng đã có trong báo cáo (phân biệt rõ số đo trên GPU thật, kiểm thử bằng fixture cục bộ và phần chưa đo lại) cùng phép thử nhỏ nhất để chứng minh hoặc bác bỏ.
> 3. Nếu cần đọc mã nguồn để kết luận dứt điểm một giả thuyết, hãy chỉ định chính xác đường dẫn tệp và tên lớp/hàm cần cung cấp thêm. Không yêu cầu hoặc sử dụng dữ liệu nhạy cảm (`session.json`, URL Jupyter có token, `kaggle.json`, khóa `KGL_PROXY_KEY` hay lịch sử chat cá nhân).
