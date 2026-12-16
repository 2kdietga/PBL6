# Giao tiếp AI Raspberry Pi với SaveLife

## Luồng hiện tại

1. Pi lấy context và xác thực tài xế/mở phiên lái với Django.
2. AI trên Pi giám sát trong phiên, cảnh báo tại chỗ độc lập với mạng.
3. Có vi phạm: Pi tạo MP4, upload trực tiếp Cloudinary bằng cấu hình trên Pi.
4. Pi gửi metadata sự kiện và video bằng JSON tới Django.
5. Django xác minh asset Cloudinary, tạo Violation PENDING và Evidence VIDEO.
6. Admin xem video và xác nhận hoặc từ chối; tài xế xem/kháng cáo theo quyền.

## API và tài liệu chuẩn

| Chức năng | Endpoint / tài liệu |
|---|---|
| Context và nhận diện khuôn mặt | [raspberry_pi_api.md](raspberry_pi_api.md) |
| Mở/đóng phiên lái | [session_api.md](session_api.md) |
| Gửi vi phạm video bằng JSON | `POST /api/v1/device/violations/` — [violation_api.md](violation_api.md) |
| Camera, clip, client upload và live | [raspberry_pi_video.md](raspberry_pi_video.md) |
| Cấu hình, heartbeat và trạng thái thiết bị qua MQTT | [mqtt_setup.md](mqtt_setup.md) |

Request thiết bị dùng `Authorization: Bearer <DEVICE_API_KEY>`. Không gửi khóa
Cloudinary trong JSON sự kiện; các khóa đó chỉ dùng khi Pi upload tới Cloudinary.

Bằng chứng không còn nhận ảnh JPEG hoặc multipart. Không có API xin quyền upload
hay xác nhận riêng từng bước (`video/initiate/`, `video/complete/`). Pi upload
xong thì gửi một JSON chứa event và `video.public_id`, timestamps, delivery type.
Backend chỉ trả thành công sau khi xác minh và lưu đầy đủ vi phạm/video.

Ảnh JPEG vẫn được dùng cho **nhận diện khuôn mặt/mở phiên lái**, là chức năng
khác với bằng chứng vi phạm. Live tiếp tục đi qua MQTT + MediaMTX, không Cloudinary.

## Retry và tính nhất quán

- Một event ID UUID cho một sự kiện. Giữ nguyên ID, clip và metadata khi retry.
- Public ID: `savelife/violation-videos/<DEVICE_CODE>/<event_id>`, `overwrite=False`.
- Upload xong, mất ACK Django: gửi lại cùng JSON, không cần upload lại file.
- Mất response upload: upload lại cùng public ID để giữ video cũ.
- 200/201: lưu DONE vào outbox. Mất mạng/429/5xx: retry backoff, giữ file.
- 4xx không retry vô hạn; kiểm tra mã lỗi trong hợp đồng vi phạm.
- Offline không ngăn cảnh báo AI tại chỗ. Queue và uploader không được chặn AI.
- Backend kiểm tra phiên/thiết bị, thời điểm, loại vi phạm, asset và quyền xem;
  không tự xác nhận nội dung cảnh quay đúng hành vi do model báo.
