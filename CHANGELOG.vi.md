# Ghi chú phát hành

[English](CHANGELOG.md) · Tiếng Việt

## 0.2.0rc3

- Proxy và gateway KGL hỗ trợ vòng gọi tool qua nhiều lượt cho worker llama bật capability `tools`. Đã kiểm thử gọi `save_book` và gửi kết quả trở lại trên Qwen4 chạy qua Kaggle.

## 0.2.0rc2

- Kết nối lại cùng kernel giữ danh tính worker. Các lệnh kiểm tra trạng thái phát hiện sai instance. Sau khi mất phản hồi khởi động, lần thử lại có thể tìm đúng tiến trình đang chạy.
- Forward phân biệt POST hết hạn trước và sau khi gửi. Ứng dụng có thể dựa vào mã lỗi để quyết định có cần đối soát trước khi gửi lại.
- KGL đối chiếu metadata của repo khi chọn GGUF. Đầu ra chẩn đoán ẩn giá trị header tùy chỉnh.
- Launcher desktop báo tiến độ chờ cấp GPU và giữ thông tin phục hồi khi bị gián đoạn.

## 0.2.0rc1

- Truyền đường dẫn preset hoặc đặt `NAME.json` trong thư mục hiện tại. Các bản trước có dò tên ngắn trong thư mục con của `examples/`. Preset và manifest llama cũ thiếu trường `schema` được đọc theo v1.
- Dùng API công khai để khởi động, kiểm tra và dừng đúng instance worker. CLI vẫn hỗ trợ dừng bằng bản ghi cũ thiếu instance.
- Forward có tùy chọn timeout cho socket upstream. Đối soát kết quả trước khi gửi lại một POST có thể đã tới dịch vụ.
- KGL dùng lại worker khớp cấu hình mà không tải lại gateway. Khi khởi động lại, KGL có thể dùng lại gateway đã xác minh. Luồng chuẩn bị Qwen dùng chung một Runtime và trả kết quả pha có cấu trúc.
- Wheel cơ sở dùng thư viện chuẩn và yêu cầu Python 3.10 trở lên. Trên Linux, extra desktop hỗ trợ quản lý phiên qua SDK tùy chọn với Python 3.11 trở lên.

Xem cách di trú và phục hồi trong [hợp đồng tích hợp](docs/vi/INTEGRATION.md).
