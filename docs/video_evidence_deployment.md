# Triển khai video bằng chứng

Pi ghi MP4/H.264, upload trực tiếp Cloudinary bằng cấu hình trên Pi rồi gửi
JSON tới `POST /api/v1/device/violations/`. Django kiểm tra asset qua Cloudinary
Admin API và tạo Violation, Evidence VIDEO, VideoUpload ready trong một transaction.

## Cấu hình

Pi và Django dùng cùng tài khoản Cloudinary: `CLOUDINARY_CLOUD_NAME`,
`CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`. Pi gọi Django bằng `DEVICE_API_KEY`.
Không gửi khóa Cloudinary trong JSON sự kiện hoặc đưa vào trang web.

- MP4/H.264, tối đa 20 MiB và 30 giây.
- Public ID: `savelife/violation-videos/<DEVICE_CODE>/<event_id>`.
- `resource_type=video`, `type=upload` hoặc `authenticated`, `overwrite=false`.
- Upload xong mới báo sự kiện; không có bước xin quyền upload từ Django.
- Timestamp clip chứa thời điểm phát hiện; duration thực lệch metadata tối đa 2 giây.
- Video `upload` phát từ URL Cloudinary; video `authenticated` kiểm tra quyền qua
  `/evidence/<id>/play/` rồi cấp URL có hạn 5 phút.

Hợp đồng: [violation_api.md](violation_api.md).
Runtime/client Pi: [raspberry_pi_video.md](raspberry_pi_video.md).

## Vận hành và kiểm tra

Giữ outbox Pi qua reboot. Mất ACK Django thì gửi lại cùng JSON/event ID, không
cần upload lại MP4. Mất response upload thì dùng lại public ID và overwrite=false.
Không xóa file chưa ACK. Đối soát outbox trước khi dọn video chưa được database
tham chiếu. Retention tự động chưa được bật.

```sh
python manage.py migrate
python manage.py test violations --settings=config.test_settings --noinput
```

Kiểm tra trên Pi thật: ghi clip, upload, notification, retry sau mất mạng, khôi
phục outbox sau reboot, quyền xem/phát/tua video. Không phụ thuộc lưu trữ tạm của
Render để giữ bằng chứng. MQTT phục vụ cấu hình AI/heartbeat, không truyền video.
