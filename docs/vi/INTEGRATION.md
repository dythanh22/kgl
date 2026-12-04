# Tích hợp từ wheel KGL

[English](../INTEGRATION.md) · Tiếng Việt

Cài wheel ứng viên trong môi trường Linux mới rồi chạy lệnh từ ngoài checkout.

```sh
python -m pip install --no-index /path/to/kgl-0.2.0rc1-py3-none-any.whl
kgl --version
kgl --help
kgl connect
kgl status --json
```

Nhập URL qua prompt ẩn hoặc truyền qua stdin bằng `kgl connect --proxy-url -`. Các tiến trình dùng chung một phiên cần cùng `KGL_HOME`.

| Tác vụ | Điểm vào và kết quả |
|---|---|
| Chạy lệnh và truyền tệp | CLI exec chuyển tiếp output của chương trình. Upload và download kiểm SHA-256. Caller Python gọi `Runtime.close()` khi xong. |
| Quản lý worker | Import `Settings`, `SessionStore`, `Runtime`, `StartRequest`, `start_worker`, `worker_health` và `stop_worker` từ `kgl`. Start lưu instance và gọi `on_start(session, result)` trước khi chờ ready. `StartResult.started` cho biết worker có được tạo mới hay không. `wait=False` trả trạng thái `starting`. |
| Dừng và ngắt kết nối | Truyền instance đã ghi nhận cho `stop_worker`. `stopped` và `absent` xác nhận kết quả. `unconfirmed` giữ bằng chứng để đối soát. CLI `serve stop` hỗ trợ bản ghi cũ thiếu instance. `kgl stop` xóa kết nối cục bộ. VM do chủ phiên quản lý riêng. |
| Chat | `serve proxy` cung cấp `/health` cho tiến trình proxy, `/ready` để kiểm worker, `/v1/models` và `/v1/chat/completions`. Gửi JSON hoặc đặt `stream=true` để nhận SSE. Gửi header Bearer nếu có cấu hình `KGL_PROXY_KEY`. Stream thành công kết thúc bằng `[DONE]`. |
| Dịch vụ HTTP riêng | Ứng dụng tự khởi động và dừng dịch vụ VM. `kgl forward` giữ mã trạng thái của upstream và nội dung nhị phân trong giới hạn `KGL_REQUEST_BYTES`. `--timeout` đặt thời hạn socket VM, mặc định 90 giây. Lời gọi runtime được thêm 10 giây. Upload, download và dọn tệp có thời hạn riêng. |
| Phiên GPU | Extra desktop cung cấp `KaggleSessions` và `inspect_sdk` qua `kgl.desktop`. Attach ghi nhận VM có sẵn. Với VM do SDK cấp, giữ operation và session ID đến khi xác nhận đã hủy. |

Kết nối lại cùng endpoint và kernel giữ bản ghi worker. Worker mới lưu cả thư mục quản lý để lệnh stop ở terminal khác vẫn tìm đúng instance. Với bản ghi cũ thiếu thư mục, dùng `KGL_WORKDIR` ban đầu để đối soát. `status --json` che giá trị mọi header tùy chỉnh.

Trước khi tạo worker, KGL lưu instance dự kiến ở trạng thái `pending`. Nếu mất phản hồi start, dùng cùng session và chạy lại `serve start` với cùng cấu hình. KGL đối chiếu instance trên VM và khôi phục bản ghi của lượt tạo. `status --json`, `serve status` và `/ready` báo `wrong_instance` khi worker trả danh tính khác.

HTTP 503 hoặc 504 với `error.code = request_not_sent` cho biết yêu cầu forward chưa được gửi, kể cả khi mất kết nối hoặc hết hạn trong lúc tải phần thân lớn lên VM. Khi forward trả JSON có `error.code = outcome_unknown`, hãy kiểm tra trạng thái ở dịch vụ trước khi gửi lại POST. Với `--hf-repo`, KGL tra metadata repo để xác minh tên và SHA-256 trước khi dùng GGUF đã gắn. Preset ghim tên và digest hỗ trợ kiểm input offline.

Nếu hủy cấp GPU khi mới có operation, launcher giữ mã theo dõi. Dùng `end-session` để kiểm tra lại và thu hồi VM khi có session ID.

Sau khi kết nối notebook, ví dụ sau khởi động echo và dừng worker nếu chính lượt gọi này tạo nó.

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

## Preset và manifest

Truyền đường dẫn JSON tuyệt đối hoặc tính từ thư mục hiện tại. Tên ngắn trỏ tới `NAME.json` trong thư mục hiện tại. Preset v1 cần `repo`, `revision`, `default_quant`, `files`, `checksums` và `checksum_file`. Hai bảng `files` và `checksums` dùng tên quant làm khóa. Manifest build llama nằm trên VM và chứa `argv` cùng `options`. Thiếu `schema` nghĩa là dùng phiên bản số nguyên 1. KGL từ chối phiên bản lạ trước khi khởi động worker. [Preset Qwen](../../examples/qwen35b-llama/qwen3.8-35b-a3b.json)

## Phục hồi

| Kết quả hoặc mã | Cách đối soát |
|---|---|
| `no_session`, `auth_failed`, `kernel_gone` | Kiểm notebook và kết nối bằng URL còn hiệu lực. Kiểm tài nguyên đang có trước khi start thêm worker. |
| `session_changed` | Thao tác remote có thể đã xong trước khi lưu local. Đọc lại store, so revision và instance rồi kiểm `serve status`. |
| `config_conflict`, `instance_mismatch`, `unsupported_protocol` | Giữ worker đang chạy và đối chiếu cấu hình, instance. Dùng client tương thích để dừng đúng instance nếu protocol lạ. |
| `checksum_mismatch`, `unsupported_schema` | Kiểm digest, preset và manifest trước khi thử lại. |
| `timeout`, `outcome_unknown`, stop trả `unconfirmed` | VM có thể đã nhận thao tác. Giữ instance và kiểm trạng thái, log trước khi gửi yêu cầu khác. |
| HTTP 503 `worker_busy`, HTTP 413 | Thử lại lượt bị từ chối vì bận theo `Retry-After`. Giảm payload quá lớn hoặc chỉnh giới hạn dịch vụ. Nếu stream đứt, kiểm readiness trước lượt mới. |
| `create_uncertain`, `cancel_unconfirmed` | Giữ bản ghi quyền quản lý và đối soát notebook trên Kaggle trước khi cấp thêm phiên. |

Qwen quản lý preset, GTK và Web Chat. Đặt `QWEN_STATIC_DIR` để cấp đường dẫn giao diện khi chạy ngoài checkout. SAM3 quản lý checkpoint, Uvicorn và thông tin xác thực của dịch vụ. [Vận hành Qwen](../../examples/qwen35b-llama/QWEN35B-KAGGLE.md) · [Vận hành SAM3](../../examples/serving-sam3-on-kaggle.md)
