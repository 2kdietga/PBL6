# Raspberry Pi gửi vi phạm với bằng chứng video

Luồng hiện tại chỉ nhận **video**. Pi tự upload MP4 lên Cloudinary bằng cấu hình
Cloudinary trên Pi, sau đó báo sự kiện về Django. Không gửi JPEG, không xin quyền
upload, không có bước `video/initiate/` hoặc `video/complete/`.

```text
AI phát hiện → Pi tạo MP4 → Pi upload Cloudinary → Pi POST JSON Django
                                                       ↓
                                      Kiểm tra video → lưu Violation + Evidence
                                                       ↓
                                             Admin xem và xác nhận
```

## 1. Upload trên Pi

- Tạo `event_id` UUID một lần, giữ nguyên khi retry.
- MP4/H.264, tối đa 20 MiB và 30 giây; clip phải chứa thời điểm phát hiện.
- Public ID được Pi tự tính, không cần hỏi server:
  `savelife/violation-videos/<DEVICE_CODE>/<event_id>`.
- SDK: `resource_type='video'`, `overwrite=False`, `allowed_formats=['mp4']`.
- `type='upload'` mặc định; hoặc `type='authenticated'` để dùng playback có quyền.
- Gửi đúng `delivery_type` tương ứng trong JSON bên dưới.
- Dùng cùng tài khoản Cloudinary với cấu hình backend.

Tham khảo [Cloudinary Python SDK](https://cloudinary.com/documentation/django_image_and_video_upload).
Các khóa Cloudinary nằm trong cấu hình Pi và Django, không gửi trong JSON sự kiện.

## 2. Báo sự kiện sau khi upload thành công

`POST /api/v1/device/violations/`

Headers:

```http
Authorization: Bearer <DEVICE_API_KEY>
Content-Type: application/json
```

Body tối đa 8 KiB, đúng sáu trường cấp ngoài:

```json
{
  "event_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "session_id": 120,
  "violation_code": "DROWSINESS",
  "detected_at": "2026-12-16T08:00:05Z",
  "confidence": 0.94,
  "video": {
    "public_id": "savelife/violation-videos/R01/55bd1ba8-2577-4b51-81ab-d90685ed8a34",
    "started_at": "2026-12-16T08:00:00Z",
    "ended_at": "2026-12-16T08:00:15Z",
    "delivery_type": "upload"
  }
}
```

- `session_id`: JSON integer, phiên được server cấp và thuộc đúng thiết bị/xe.
- `confidence`: JSON number hữu hạn trong [0,1].
- `violation_code`: mã loại vi phạm đã được tạo trong database.
- Django gán mức độ theo mã loại. Khi quản trị viên đổi loại lúc duyệt, Django cập nhật mức độ theo loại mới.
- Timestamp ISO 8601 có múi giờ. Clip chứa `detected_at`, dài tối đa 30 giây.
- Sự kiện mới không cũ quá 24 giờ, không nhanh hơn server quá 3 phút; cho phép
  lệch tối đa 3 phút trước/sau phiên lái. Phiên đã kết thúc vẫn nhận trong khoảng này.
- `delivery_type` có thể bỏ qua, mặc định `upload`.
- Không gửi URL video tùy ý, file ảnh, file video, driver_id, vehicle_id hoặc trạng thái duyệt.

Django đọc asset bằng Cloudinary Admin API, kiểm tra public ID, delivery type,
MP4/H.264, thời lượng, dung lượng và URL HTTPS. Thời lượng thực tế được lệch tối
đa 2 giây so với metadata clip. Chỉ khi hợp lệ mới tạo Violation, Evidence VIDEO
và VideoUpload ready trong cùng transaction. Video không đi qua Django.

| Mức độ | Mã loại |
|---|---|
| Nghiêm trọng (`HIGH`) | `DROWSINESS`, `HEAD_NOD`, `PHONE_INTERACTION`, `PHONE_NEAR_EAR` |
| Trung bình (`MEDIUM`) | `DISTRACTED_LOOK_AWAY`, `DISTRACTED_LOOK_DOWN`, `FACE_NOT_VISIBLE` và các mã khác đã đăng ký |
| Thấp (`LOW`) | `YAWNING`, `DRINKING_SUSPECTED` |

## 3. Response và retry

Giữ envelope thiết bị `ok/code/message/request_id/server_time/action/retry_after_seconds/data`.

| HTTP | Code | Xử lý |
|---|---|---|
| 201 | VIOLATION_RECORDED | Đã lưu vi phạm PENDING và video |
| 200 | EVENT_ALREADY_RECORDED | Đã nhận trước đó; không tạo bản ghi trùng |
| 400 | INVALID_PAYLOAD / INVALID_VIDEO_ID / INVALID_CLIP_TIME | Sửa metadata hoặc public ID |
| 401 | DEVICE_UNAUTHORIZED | Kiểm tra khóa thiết bị |
| 404 | SESSION_NOT_FOUND | Kiểm tra phiên lái và thiết bị/xe |
| 409 | VIDEO_NOT_UPLOADED | Chưa có asset; kiểm tra upload rồi retry sau ít nhất 10 giây |
| 409 | EVENT_CONFLICT | Không đổi clip, confidence, phiên hoặc thời điểm của event đã nhận |
| 413 | PAYLOAD_TOO_LARGE | JSON vượt 8 KiB |
| 415 | JSON_REQUIRED | Đổi multipart/ảnh sang JSON video |
| 422 | INVALID_EVENT_TIME / UNKNOWN_VIOLATION_CODE / VIDEO_REJECTED | Giữ job lỗi để kiểm tra |
| 503 | STORAGE_UNAVAILABLE / DATABASE_UNAVAILABLE | Giữ job và retry theo backoff |

`data` thành công:

```json
{"violation_id": 501, "status": "PENDING", "evidence_id": 502, "video_state": "ready"}
```

Outbox trên Pi giữ event, file gốc, timestamps, public ID, delivery type và trạng
thái upload/notification. Upload đã xong nhưng mất ACK từ Django: gọi lại cùng
JSON, không cần upload lại MP4. Nếu mất phản hồi Cloudinary, retry cùng public ID
và `overwrite=False`. Không đổi event_id và không dựng clip khác cho cùng event.
Chỉ dọn file theo retention sau khi nhận 200/201 và lưu trạng thái DONE bền vững.

Web giữ nguyên quyền xem vi phạm. Video `upload` được phát từ URL Cloudinary;
video `authenticated` đi qua `/evidence/<id>/play/` để kiểm tra quyền và cấp URL
có hạn 5 phút. Public video vẫn truy cập được bởi người có URL.

Các bản ghi ảnh lịch sử không bị xóa khỏi database, nhưng trang vi phạm và quy
trình xác nhận mới chỉ sử dụng video. Không có API tạo bằng chứng ảnh mới.
