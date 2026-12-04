# KGL

[English](README.md) · Tiếng Việt

Chạy Python trên notebook Kaggle từ terminal và gọi mô hình trên GPU qua API HTTP cục bộ. KGL kết nối qua máy chủ Jupyter của notebook. Gói cơ sở chỉ dùng thư viện chuẩn Python trên máy của bạn. Thư viện mô hình và trọng số nằm trên notebook.

## Cài đặt và kết nối

Dùng Python 3.10 trở lên trên Linux. Từ thư mục gốc của repo, cài bản ứng viên.

```sh
python -m pip install .
kgl --version
```

Nếu đã có file wheel, dùng `python -m pip install /path/to/kgl-0.2.0rc2-py3-none-any.whl`. Sau khi cài, bạn có thể gọi CLI từ bất kỳ thư mục nào.

1. Mở notebook Kaggle và bật GPU nếu mô hình cần.
2. Trong **Run → Kaggle Jupyter Server → Manually Connect**, sao chép **VS Code Compatible URL**.
3. Chạy các lệnh dưới trên máy của bạn. Dán URL vào prompt ẩn và giữ bí mật như mật khẩu.

```sh
kgl connect
kgl exec --timeout 15 'print(2)'
kgl status
```

Lệnh thứ hai in `2` từ kernel notebook. Để dùng hai notebook độc lập, đặt `KGL_HOME` riêng cho từng notebook trước khi kết nối.

## Phục vụ mô hình ngôn ngữ

Nếu dùng Transformers, cài PyTorch và Transformers trên notebook. Bật Internet trên notebook để tải mô hình từ Hub hoặc truyền đường dẫn tuyệt đối tới checkpoint đã gắn trên VM.

```sh
kgl serve start --backend transformers --require-gpu --model Qwen/Qwen2.5-0.5B-Instruct
kgl serve status
kgl infer "Explain GPU memory in one sentence."
kgl serve proxy
```

Giữ proxy chạy và mở terminal khác trên cùng máy.

```sh
curl --fail http://127.0.0.1:8001/ready
curl --fail-with-body http://127.0.0.1:8001/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hello!"}],"max_tokens":64}'
```

Đọc câu trả lời trong `choices[0].message.content`. Thêm `"stream":true` và dùng `curl -N` để nhận SSE. Gọi `GET /v1/models` để xem ID mô hình. Để mở giao diện trình duyệt, dùng thư mục giao diện trong repo với `kgl serve proxy --static /path/to/chat-demo`. [Giao diện chat](examples/chat-demo/README.md)

Nhấn Ctrl-C để dừng proxy foreground. Dùng `kgl serve stop` để dừng worker và giữ kết nối, hoặc `kgl stop` để dừng worker đã ghi nhận và xóa phiên local. **Kết thúc notebook trên Kaggle để giải phóng GPU.**

## Chạy script, truyền tệp và chuyển tiếp HTTP

| Tác vụ | Lệnh chạy trên máy của bạn |
|---|---|
| Chạy tệp Python trên kernel | `kgl exec -f script.py` |
| Chạy lệnh shell trên VM | `kgl exec --shell 'pwd'` |
| Tải đầu vào lên và lấy kết quả về | `kgl upload input.json input.json` và `kgl download result.json ./result.json` |
| Gọi dịch vụ nghe ở cổng 8013 trên VM | `kgl forward --remote-port 8013 --listen 127.0.0.1:8014` |
| Xem log khởi động worker | `kgl serve logs --lines 50` |

Các đường dẫn tương đối trên VM tính từ `KGL_WORKDIR`, mặc định là `/kaggle/working`. KGL kiểm SHA-256 khi truyền tệp. Ứng dụng tự khởi động và dừng dịch vụ VM mà nó truy cập qua forward.

## Tích hợp KGL vào ứng dụng

Ứng dụng Python hoặc launcher có thể dùng API công khai để start, kiểm readiness và dừng đúng instance. Callback start giúp ghi nhận quyền quản lý trước khi mô hình lớn nạp xong. [Ví dụ Python và hợp đồng tích hợp](docs/vi/INTEGRATION.md) · [Kiến trúc và cấu hình](docs/vi/ARCHITECTURE.md) · [Khắc phục sự cố](docs/vi/TROUBLESHOOTING.md)

## Ví dụ

Các ví dụ nằm trong repo Git. Nếu cài từ wheel, lấy riêng tệp của ví dụ muốn chạy.

| Ví dụ | Nội dung |
|---|---|
| [Qwen35B GGUF](examples/qwen35b-llama/QWEN35B-KAGGLE.md) | Worker llama.cpp trên hai Tesla T4, preset, chat và launcher Linux mẫu đi kèm ví dụ. |
| [Agent Python](examples/agent/agent_infer.py) | Đọc phản hồi chat dạng stream qua proxy cục bộ. |
| [Các mô hình khác](examples/workloads.md) | Chạy checkpoint và backend khác. |
| [Phân loại ảnh](examples/demos.md) | Cung cấp handler Python tùy chỉnh. |
| [Dịch vụ SAM3](examples/serving-sam3-on-kaggle.md) | Chuyển tiếp HTTP tới Uvicorn do ứng dụng quản lý. |

[Ghi chú phát hành và di trú](CHANGELOG.vi.md) · [Giấy phép MIT](LICENSE)
