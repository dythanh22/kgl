# Nhận xét cấu trúc và thiết kế kgl (23/11/2026)

Phần bàn giao cho phiên làm việc tiếp theo nằm ở [mục 9](#ban-giao). Các mục 1–8 ghi lại nhận xét và đề xuất ban đầu.

**Phạm vi đọc:** README, `docs/*`, `examples/*.md`, toàn bộ `src/kgl` (≈4.500 dòng), `tests/`, script cầu nối SAM3 và `pyproject.toml`/CI.
**Mốc trước refactor:** `PYTHONPATH=src python -m unittest discover -s tests` → **61 test OK, 1 skipped** (myenv). Chưa chạy được test của `examples/sam3-service` vì myenv không có `pytest`.

**Ranh giới mục tiêu** (theo yêu cầu của bạn):

| Vị trí | Nên chứa |
|---|---|
| `src/kgl` | Kết nối, thực thi, truyền file, quản lý model/gateway, proxy API |
| `examples/` | Ứng dụng mẫu, giao diện chat, kịch bản thử theo từng model, cùng test riêng nằm cạnh từng app |
| `tests/` | Chỉ test hồi quy của chính kgl |

---

## 1. Điểm tốt nên giữ

1. **Phân lớp rõ, phụ thuộc một chiều.** `core → transport → remote → client → proxy/cli`, còn `vm/` được đóng gói riêng thành `serve.pyz`. Sơ đồ trong [ARCHITECTURE.md](file:///run/media/iast-2/disk2/projects/kgl/docs/ARCHITECTURE.md) khớp với mã.
2. **Chỉ dùng thư viện chuẩn, hỗ trợ Python ≥ 3.10.** CLI không cần torch. Wheel smoke chạy `python -S`.
3. **Snippet là file `.py` thật** (`remote/snippets/`), nạp bằng `importlib.resources`. Tham số được render bằng `repr()` trong một lần thay thế. Mỗi lần gọi có marker nonce riêng nên tránh được việc stdout của người dùng giả mạo kết quả.
4. **Ngữ nghĩa độ tin cậy được thiết kế cẩn thận.** Gồm:
   - `ConnectionLost.sent` phân biệt "chưa gửi" với "đã có thể tới kernel";
   - chỉ retry thao tác `idempotent`;
   - tính deadline cả khi chờ lock;
   - mở lại channel đã rảnh hơn 20 giây;
   - kernel phụ dùng làm đường điều khiển và có xác nhận hủy;
   - định danh instance gắn với PID và `start_ticks`.
5. **Lưu session an toàn.** Ghi nguyên tử, quyền 0600/0700, khóa file. Dùng `revision` làm optimistic lock giữa nhiều terminal. URL được redact khi hiển thị.
6. **Proxy bảo mật mặc định.** Bind ra ngoài loopback bắt buộc có key. Proxy kiểm tra Host/Origin, so sánh bằng `hmac.compare_digest`, bắt buộc JSON Content-Type và đúng một Content-Length.
7. **`protocol.py` + `BackendSpec` là chỗ duy nhất khai báo hợp đồng** dùng chung cho CLI, proxy và gateway.
8. **Kiểm thử nhiều tầng:** fake Jupyter để tạo lỗi đúng thời điểm, ipykernel thật, TLS, wheel smoke, CI trên 3.10 và 3.12, cùng `tests.kaggle_smoke` cho GPU thật.
9. **Tài liệu có kỷ luật bằng chứng.** Kết quả được ghi PASS/FAIL/"chưa xác minh" và nêu rõ phạm vi kết luận.

---

## 2. Cần xử lý ngay (P0)

### 2.1 Nguy cơ commit bí mật

`examples/sam3-service/.env` (chứa `SAM3_API_KEY`…) và `.env.cvat-local` **không bị gitignore**. Cả thư mục `examples/sam3-service/` đang untracked, nên chỉ một lệnh `git add examples/` là đẩy key lên. `.pytest_cache/` cũng chưa bị ignore.

→ Thêm vào [.gitignore](file:///run/media/iast-2/disk2/projects/kgl/.gitignore): `.env`, `.env.*`, `!.env.example`, `.pytest_cache/`. Nếu key này từng xuất hiện ở nơi khác thì nên xoay key.

### 2.2 Đợt tái cấu trúc chưa được commit, và lớp shim tương thích là nợ không cần thiết

- Cả các package `cli/ core/ transport/ client/ proxy/ remote/ vm/` đều **untracked**, còn `cli.py`, `remote.py`, `demo.html` ở HEAD đã bị xóa. Repo đang ở trạng thái nửa chừng.
- Có 10 module shim (`config.py`, `errors.py`, `files.py`, `jupyter.py`, `llama.py`, `runtime.py`, `state.py`, `ws.py`, `doctor.py`, `serving.py`, `remote_server.py`). Đa số hoạt động bằng cách **thay `sys.modules[__name__]`**, một mẹo khó đọc. `kgl.llama` lại trỏ sang `client.model_fetch`, gây nhầm tên.
- Bố cục cũ chưa phát hành (0.1.0 chỉ có trên git), nên chỉ có **test trong repo và script SAM3** dùng các đường import này. Toàn bộ test trong `tests/` đều import qua shim.

→ Chuyển test và example sang đường import mới rồi **xóa shim**. Thay vào đó, khai báo một bề mặt API công khai nhỏ cho example dùng, ví dụ trong `kgl/__init__.py`: `Settings`, `SessionStore`, `Runtime`, `upload_file`, `download_file`, `infer_chat`, `KglError`. Example chỉ được import từ bề mặt này.

### 2.3 Giao diện demo bị nhân đôi

[src/kgl/proxy/demo.html](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/proxy/demo.html) và [examples/chat-demo/demo.html](file:///run/media/iast-2/disk2/projects/kgl/examples/chat-demo/demo.html) **giống nhau từng byte** (453 dòng), nên chắc chắn sẽ lệch nhau theo thời gian. Theo ranh giới mới, UI thuộc `examples/`.

→ Chọn một trong hai:

- **(a) Khuyến nghị:** proxy nhận `--static DIR` (chỉ trên loopback, cùng origin) và hướng dẫn dùng `kgl serve proxy --static examples/chat-demo`. Xóa bản trong `src` và mục `"kgl.proxy" = ["demo.html"]` trong `pyproject.toml`.
- **(b)** Giữ `--demo` đóng gói sẵn để người cài bằng pip vẫn dùng được. Khi đó xóa bản trong `examples/` và chỉ link tới file trong `src`.

---

## 3. Nội dung đặt sai tầng: chuyển hoặc tổng quát hóa (P1)

| Thành phần | Vấn đề | Đề xuất |
|---|---|---|
| Backend `image-classification` ([image.py](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/vm/backends/image.py)), route `/predict`, `MAX_IMAGE_*` trong `protocol.py` | Logic ứng dụng (Pillow, JPEG/PNG, 350 KiB, 16 MP, danh sách label/score) nằm trong core. Proxy và gateway phải rẽ nhánh `spec.predict` | Tổng quát thành backend **`python`/handler**: file Python có `load(path, device)` và `handle(model, request_json) -> json`. Việc giải mã ảnh và định dạng nhãn chuyển vào [image_predictor.py](file:///run/media/iast-2/disk2/projects/kgl/examples/image_predictor.py). Core chỉ giữ giới hạn byte chung |
| Thiếu **chuyển tiếp HTTP chung** | [kgl_demo_proxy.py](file:///run/media/iast-2/disk2/projects/kgl/examples/sam3-service/scripts/kgl_demo_proxy.py) phải tự viết 192 dòng cầu nối. Nó upload và download file qua `/tmp` cho mỗi request và tự làm lại phần kiểm tra Host/Origin | Đây đúng là phạm vi "proxy API" của core. Thêm `kgl forward --remote-port 8013 [--listen 127.0.0.1:8014]` để chuyển tiếp request/response (trước mắt chưa cần stream), dùng lại `proxy/security.py`. Sau đó SAM3 chỉ cần README cùng một lệnh |
| Preset [qwen3.8-35b-a3b.json](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/presets/qwen3.8-35b-a3b.json) | Dữ liệu riêng của một model nằm trong package. Preset ghi `"verification": "unverified on Kaggle"` và `context: 32768`, trong khi TESTING.md và QWEN35B-KAGGLE.md ghi đã chạy trên 2×T4 với **ctx 4096** | Giữ cơ chế preset trong core, nhưng cho `--preset` nhận cả đường dẫn file. Chuyển preset Qwen cùng [QWEN35B-KAGGLE.md](file:///run/media/iast-2/disk2/projects/kgl/docs/QWEN35B-KAGGLE.md) sang `examples/qwen35b-llama/`. Cập nhật trạng thái xác minh và context mặc định theo số đo |
| `kgl auth` ([session.py](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/cli/commands/session.py#L42-L63)) | Kiểm tra credential Kaggle chính thức mà không tính năng nào dùng. Thông báo "used only for dataset/kernel CLI features" không đúng vì kgl không có tính năng đó. Lệnh còn trỏ tới mục `'Getting the proxy URL'` không tồn tại | Loại bỏ, hoặc đổi thành hướng dẫn lấy URL kèm link đúng |
| Bước `7 llama_fixed_answer` trong doctor | Kiểm tra câu trả lời của model, không phải kiểm tra đường truyền | Chuyển vào kịch bản thử của example llama |
| `docs/DESIGN-llama.md`, `QWEN35B-KAGGLE.md` | Tài liệu thiết kế/vận hành của một model cụ thể | Đặt cạnh example tương ứng. `docs/` chỉ giữ phần chung của backend llama |

---

## 4. Thiết kế mã nguồn cần cải thiện (P1–P2)

1. **CLI chứa logic nghiệp vụ.** [`cmd_serve`](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/cli/commands/serve.py#L18-L122) là chuỗi `if` khoảng 100 dòng, tự giải preset, tự fetch, kiểm tra `--tensor-split` bằng regex và tự dựng dict `llama`.
   → Chuyển phần dựng cấu hình llama sang `client/` (ví dụ `client/llama.py`). Mỗi subcommand gắn hàm riêng qua `set_defaults(fn=...)` như các lệnh khác.
2. **Tùy chọn backend nằm rải ở bốn chỗ:**
   - `BACKEND_ARGUMENTS` (argparse) trong `protocol.py`;
   - `BackendSpec.validate_options` với tham số đặt cứng tên từng tùy chọn;
   - `add_arguments` của adapter, trong đó `--predictor` bị khai báo hai lần;
   - `ServeManager.start` với 12 tham số, còn llama đi riêng bằng một dict.

   → Gom về một mô tả tùy chọn theo backend, gồm tên, kiểu, hàm kiểm tra và cờ trên VM. Truyền xuống dưới dạng `options: dict`. Như vậy, thêm backend mới (vLLM) không phải sửa CLI, ServeManager và gateway cùng lúc.
3. **`protocol.py` lẫn trách nhiệm.** Hợp đồng wire (header, health, `chat_args`) nằm chung với helper argparse (`add_backend_argument`) và hằng số ảnh. Helper argparse nên chuyển sang `cli/`.
4. **Gateway rẽ nhánh theo cờ.** [`do_POST`](file:///run/media/iast-2/disk2/projects/kgl/src/kgl/vm/gateway.py#L49-L125) rẽ theo `spec.passthrough` và `spec.predict` và gọi `getattr(backend, "failure")`. Nên để mỗi backend tự xử lý route của nó qua một hook như `backend.handle(handler, request, generation)`. `failure` đã có sẵn ở `BaseBackend`, nên không cần `getattr`.
5. **Giới hạn request không nhất quán.** Proxy mặc định 512 KiB. Gateway mặc định **1 MiB cho chat nhưng 512 KiB cho ảnh** (dòng 80), có vẻ bị đảo. Cần một nguồn duy nhất là `Settings.request_bytes`.
6. **Tên còn sót lại sau khi đổi bố cục:**
   - logger `kgl.serving` vẫn dùng trong `proxy/handler.py`, `client/infer.py`, `client/serve_manager.py`;
   - `cli/__init__.py` re-export `ServeManager` chỉ để test patch;
   - các hàm "private" `_runtime`, `_require_session` lại được dùng giữa nhiều module.
7. **`Session.serve` là dict không có kiểu.** Comment ghi `{"port","model","backend","dir"}`, trong khi thực tế còn có `instance`, `state`, `capabilities`, `defaults`. Nên chuyển thành dataclass `ServeRecord` để việc kiểm tra trong `SessionStore.load` gọn hơn.
8. **Nhóm lệnh model chưa nhất quán:** `serve install` và `serve plan` nằm dưới `serve`, nhưng `model fetch` nằm dưới `model`. Nên gom thành `kgl model install|plan|fetch`. `serve` chỉ quản lý vòng đời gateway.

---

## 5. Test

- [tests/test_agent_example.py](file:///run/media/iast-2/disk2/projects/kgl/tests/test_agent_example.py) kiểm tra `examples/agent_infer.py`, nên theo quy ước mới phải nằm cạnh example, ví dụ `examples/agent/`.
- Test của `sam3-service` cần `pytest`. README của app nên ghi lệnh chạy, ví dụ `uv run pytest`. Có thể thêm job CI tùy chọn cho test example mà không làm chậm suite chính.
- Sau khi xóa shim, chuyển import trong test sang package mới. Các `mock.patch("kgl.serving.X")` phải trỏ đúng module nơi đối tượng được dùng.
- Khi tổng quát backend ảnh hoặc thêm `forward`, cần test hồi quy bằng fake Jupyter cho: route sai, body quá lớn, Host/Origin sai và mất kết nối giữa request.

---

## 6. Tài liệu

- **Quá nhiều tài liệu kế hoạch/trạng thái chồng nhau:** `BRIEF`, `PLAN`, `PLAN_V2`, `DESIGN-llama`, `QWEN35B-KAGGLE`, và cả `TESTING` vừa là hướng dẫn vừa là nhật ký. Đề xuất:
  - `docs/` giữ `ARCHITECTURE`, `TESTING` (chỉ quy trình), `TROUBLESHOOTING`;
  - kết quả nghiệm thu theo ngày chuyển vào `docs/reports/` hoặc `CHANGELOG`;
  - `BRIEF` đánh dấu là lưu trữ.
- [TESTING.md](file:///run/media/iast-2/disk2/projects/kgl/docs/TESTING.md#L21-L42) có đường dẫn riêng của máy (`$HOME/kgl-test.XYuHCj/session`, `conda activate myenv`, `/home/iast-2/...`). Các thông tin này chỉ nên nằm trong `AGENTS.md`.
- [workloads.md](file:///run/media/iast-2/disk2/projects/kgl/examples/workloads.md#L50) ghi backend được quản lý là "Transformers, image classification và echo", thiếu llama.
- [ARCHITECTURE.md](file:///run/media/iast-2/disk2/projects/kgl/docs/ARCHITECTURE.md#L41) và [demos.md](file:///run/media/iast-2/disk2/projects/kgl/examples/demos.md#L7) còn mô tả shim và HTML đóng gói. Cần cập nhật sau khi quyết định ở mục 2.2 và 2.3.
- Ngôn ngữ chưa thống nhất: README và examples viết tiếng Anh, `docs/` viết tiếng Việt. Nên chọn một quy ước.

---

## 7. Cấu trúc đích đề xuất

```
src/kgl/
  core/        config, errors, state (+ ServeRecord)
  transport/   ws, jupyter, runtime
  remote/      snippets/, markers, renderer, templates
  client/      files, serve_manager, infer, model_fetch, llama (dựng cấu hình), doctor
  proxy/       handler (OpenAI API), forward (HTTP chung), security, static (tùy chọn)
  cli/         app, common, commands/{session,execute,files,serve,model,infer,doctor,forward}
  vm/          gateway, state, llama_tools, backends/{base,echo,transformers,python,llama}
  protocol.py  chỉ hợp đồng wire
  __init__.py  API công khai tối thiểu
examples/
  chat-demo/            demo.html + README
  image-classifier/     image_predictor.py (handler) + README (+ test)
  agent/                agent_infer.py + test_agent_infer.py
  qwen35b-llama/        preset JSON + QWEN35B-KAGGLE.md + kịch bản thử
  sam3-service/         app + tests (+ chỉ còn lệnh `kgl forward`)
tests/                  chỉ hồi quy kgl (fake Jupyter, ipykernel, TLS, wheel, kaggle_smoke)
```

## 8. Thứ tự thực hiện gợi ý

| Bước | Nội dung | Kiểm chứng |
|---|---|---|
| 1 | `.gitignore` cho `.env*` và `.pytest_cache`. Commit đợt tái cấu trúc hiện tại như một mốc | `git status` sạch bí mật, 61 test OK |
| 2 | Chuyển import trong test và example, xóa shim, khai báo API công khai | unittest và wheel smoke |
| 3 | Chọn một bản `demo.html` duy nhất (`--static` hoặc giữ đóng gói) | Test proxy và mở demo trên loopback |
| 4 | Chuyển `test_agent_example`, preset Qwen và tài liệu theo model sang `examples/` | unittest, `kgl serve start --preset <path>` |
| 5 | Tách logic llama khỏi `cmd_serve` và gom tùy chọn backend | Test CLI, so sánh `--help` trước và sau |
| 6 | Thêm `kgl forward`, rút gọn cầu nối SAM3 | Test với fake Jupyter, chạy SAM3 trên Kaggle |
| 7 | Tổng quát backend ảnh thành handler Python | Test gateway local, demo classifier trên Kaggle |
| 8 | Dọn `docs/` (báo cáo, đường dẫn máy, nội dung lỗi thời) | Rà link |

> [!NOTE]
> Bước 1–4 chủ yếu là di chuyển và dọn dẹp, rủi ro thấp. Bước 5–7 thay đổi giao diện CLI và gateway (`--backend image-classification`, `/predict`) nên cần ghi hướng chuyển đổi.

<a id="ban-giao"></a>

## 9. Bàn giao sau triển khai (23/11/2026)

**Cả tám bước đã được triển khai trong working tree và các phép nghiệm thu ở mục 9 đã chạy xong.** Suite kgl đạt 65/65. Chat phục hồi sau khi cắt stream, classifier xử lý tiếp sau ảnh lỗi, và demo SAM3 trả mask qua `kgl forward` trên GPU Kaggle. Chủ repo sẽ tự stage, commit và push. [Kết quả và phạm vi kiểm chứng](reports/2026-11-23-structure.md#nghiệm-thu-lại-trên-checkout-sau-refactor)

### Thay đổi đã thực hiện

| Bước | Kết quả trong checkout |
|---|---|
| 1 | Đã kiểm tra bằng `git check-ignore`: hai file môi trường của SAM3 và cache pytest được bỏ qua, `.env.example` được giữ làm mẫu. |
| 2 | Đã bỏ các shim, đổi import và đích mock trong test. API cho example được xuất từ `kgl`: `Settings`, `SessionStore`, `Runtime`, `upload_file`, `download_file`, `infer_chat`, `KglError`. |
| 3 | Chọn phương án `kgl serve proxy --static examples/chat-demo` trên loopback. HTML chỉ còn một bản của chat demo trong example. |
| 4 | Agent và test nằm ở `examples/agent/`. Preset, hướng dẫn vận hành và phép thử câu trả lời Qwen nằm ở `examples/qwen35b-llama/`. CLI nhận đường dẫn JSON. Preset Q4_K_M dùng context 4096 theo lần đo trước trên hai T4. |
| 5 | Đã tách phần chuẩn bị llama, gom tùy chọn backend dùng chung cho CLI và VM, dùng `ServeRecord` cho session và thống nhất giới hạn byte. CLI có `kgl model install\|plan\|fetch`; `kgl auth` hướng dẫn lấy URL. |
| 6 | `kgl forward` thay script cầu nối SAM3, chuyển HTTP và dữ liệu nhị phân qua Jupyter. Đã bổ sung test fake Jupyter cho chuyển tiếp, giới hạn kích thước, Host/Origin và mất kết nối. |
| 7 | Backend `python` nạp module có `load(path, device)` và `handle(model, request_json)`. Endpoint local là `POST /handle`. Giải mã ảnh và định dạng kết quả nằm trong `examples/image-classifier/`. |
| 8 | Đã cập nhật tài liệu CLI/API, chuyển báo cáo cũ vào `docs/reports/`, bổ sung hướng dẫn chuyển đổi trong README và rà liên kết nội bộ của tài liệu sử dụng. |

### Mốc kiểm chứng trước khi có quyền mở socket

- **Suite kgl:** 65 test được phát hiện bằng lệnh của CI có `-t .`. Có 20 đạt, 43 lỗi khi tạo socket, 1 thất bại khi khởi động Jupyter local và 1 bỏ qua. Hai test giải mã/kiểm tra ảnh của example đều đạt. Test agent dừng khi fixture mở HTTP server.
- **Wheel và gateway:** đã build, cài wheel offline, kiểm tra tài nguyên và chạy CLI. Phần tích hợp của wheel dừng khi Fake Jupyter mở socket. Đã chạy `serve.pyz --help` trong Python cô lập, đọc serve record cũ và kiểm tra preset đi từ CLI tới tham số VM bằng runtime giả.
- **Demo và forward:** đã kiểm tra nội dung HTML và truyền nhị phân trực tiếp/nhiều chunk với upstream giả. Chưa mở demo qua HTTP loopback hoặc xác nhận pipeline SAM3/classifier trên GPU sau refactor.
- **Lần thử sau khi mở lại Codex:** bằng `myenv` và session store trong `AGENTS.md`, `kgl exec --timeout 15 'print(2)'` trả mã 3. DNS của hostname Jupyter proxy trả lỗi `-3`; mở socket loopback trả `Operation not permitted`. Yêu cầu dừng trước xác thực. Tình trạng URL và kernel mới vẫn chưa xác định. Mốc 20/20 trên Kaggle ngày 19/11 thuộc phiên bản trước refactor. [Báo cáo chi tiết](reports/2026-11-23-structure.md)

### Quy trình chạy lại các phép nghiệm thu

1. Từ gốc repo, dùng Python và CLI trong `myenv`, đặt `KGL_HOME` theo [hướng dẫn của checkout](../AGENTS.md). Kiểm tra ngay trong tiến trình Codex mới rằng có thể mở socket loopback và phân giải DNS của Kaggle. Chạy `kgl exec --timeout 15 'print(2)'`. Nếu đã có mạng nhưng session cũ hết hạn hoặc kernel đã mất, chạy `kgl connect` trong terminal, dán URL mới ở lời nhắc ẩn, rồi thử lại đến khi nhận đúng `2`. Giữ URL, token và nội dung session ngoài log và repo.
2. Chạy lại các lệnh dưới đây bằng Python của `myenv`. Suite local và wheel có thể chạy ngay khi loopback hoạt động, độc lập với trạng thái của Kaggle.

   ```bash
   python -m unittest discover -s tests -t . -q
   python -m tests.wheel_smoke
   python -m unittest discover -s examples/agent -q
   python -m unittest discover -s examples/image-classifier -q
   ```

3. Chạy suite CPU của SAM3 từ `examples/sam3-service` bằng `python -m pytest -q` trong môi trường có dependency test của app. Lần kiểm tra trước, `myenv` thiếu pytest, FastAPI và pydantic-settings. [Hướng dẫn test SAM3](../examples/sam3-service/README.md)
4. Sau khi `print(2)` đạt và notebook có GPU, chạy `python -m tests.kaggle_smoke` từ gốc repo. Ghi lại device, số request thành công, kết quả ngắt stream và kết quả dừng instance thử. [Quy trình nghiệm thu](TESTING.md)
5. Nghiệm thu riêng hai đường gọi mới. Với classifier, chạy handler từ example, mở demo bằng `--static`, thử hai ảnh và kiểm tra worker phục vụ tiếp sau một ảnh lỗi. Với SAM3, chờ Uvicorn trên VM sẵn sàng, mở `KGL_REQUEST_BYTES=33554432 kgl forward --remote-port 8013 --listen 127.0.0.1:8014`, kiểm tra `/readyz` rồi gửi một ảnh và prompt qua demo. Ghi kết quả thực tế vào báo cáo theo ngày trước khi bàn giao cho chủ repo. [Classifier](../examples/image-classifier/README.md) · [SAM3 trên Kaggle](../examples/serving-sam3-on-kaggle.md)
