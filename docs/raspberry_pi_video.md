# Bàn giao Raspberry Pi: video bằng chứng

Backend và client mẫu đã có. Runtime camera/AI, encoder, bộ đệm vòng và outbox
bền vững trên Pi cần được tích hợp riêng.

## 1. Kiến trúc

```text
Một camera owner trên Pi
  ├─ Frame phù hợp → AI
  └─ H.264 encoder → bộ đệm vòng
                    └─ Có vi phạm → MP4 → Cloudinary → JSON sự kiện tới Django

MQTT phục vụ cấu hình AI và trạng thái thiết bị, không truyền bằng chứng.
```

Bằng chứng chỉ là video. Pi upload trực tiếp với khóa Cloudinary được cấu hình
trên Pi. Không gửi ảnh vi phạm, không xin grant upload từ web.

## 2. Cấu hình Pi

```dotenv
WEB_SERVER_URL=https://<web-domain>
DEVICE_API_KEY=<khóa thiết bị từ web>
DEVICE_CODE=R01
CLOUDINARY_CLOUD_NAME=<cùng tài khoản với Django>
CLOUDINARY_API_KEY=<api-key>
CLOUDINARY_API_SECRET=<api-secret>
CLOUDINARY_VIDEO_DELIVERY_TYPE=upload
```

`CLOUDINARY_VIDEO_DELIVERY_TYPE` có thể là `upload` hoặc `authenticated`. Không
ghi khóa, token hoặc URL chứa mật khẩu vào log. Cài `requests` và `cloudinary`
cho client mẫu. Đồng bộ giờ NTP, dùng UTC cho timestamp. MQTT dùng TLS và ACL
riêng từng thiết bị. Bộ ghi cần hỗ trợ H.264 và MP4.

Thông số khởi đầu để thử nghiệm: 1280×720, 15 FPS, H.264 1–2 Mbps, `yuv420p`,
không âm thanh, keyframe mỗi 1–2 giây, không B-frame. Đo CPU/nhiệt/FPS trên Pi
thật; không mặc định mọi model Pi đều có encoder phần cứng phù hợp.

## 3. Tạo và gửi bằng chứng

1. Một tiến trình sở hữu camera, chia dữ liệu cho AI và encoder.
2. Bộ đệm giữ H.264 nén đủ ít nhất 5 giây trước sự kiện cộng khoảng keyframe.
3. Tại T, AI tạo `event_id` UUID một lần; giữ metadata sự kiện.
4. Tạo clip khoảng T−5 đến T+10, bắt đầu từ keyframe, có header H.264, MP4 đã
   đóng hoàn chỉnh. Pi mới bật có thể tạo clip ngắn hơn nếu vẫn chứa T.
5. Lưu job vào outbox bền vững rồi upload ở worker riêng. Mạng chậm không được
   chặn AI, recorder hoặc cảnh báo tại chỗ.
6. Pi tự tính public ID `savelife/violation-videos/<DEVICE_CODE>/<event_id>` và
   upload trực tiếp với `resource_type='video'`, delivery type đã chọn, `overwrite=False`.
7. Gửi JSON tới `POST /api/v1/device/violations/`. Hợp đồng và mã lỗi đầy đủ:
   [violation_api.md](violation_api.md).
8. Chỉ đánh dấu DONE khi nhận `VIOLATION_RECORDED` hoặc `EVENT_ALREADY_RECORDED`.

MP4/H.264 tối đa 20 MiB, 30 giây; timestamp clip là thời gian thực tế, không
mặc định luôn đúng T−5/T+10. Nhiều sự kiện dùng chung encoder/bộ đệm nhưng có
event ID, clip và metadata riêng. Ghi bằng chứng theo hoạt động giám sát của Pi.

Ví dụ helper `examples/raspberry_pi/video_client.py`:

```python
from video_client import VideoClient, VideoAPIError

client = VideoClient.from_env()
event = {
    "event_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",  # tạo một lần/job
    "session_id": 120,  # ID thật từ API mở phiên
    "violation_code": "DROWSINESS",
    "detected_at": "2026-12-16T08:00:05Z",
    "confidence": 0.94,
}
try:
    evidence_id = client.upload(event, "clip.mp4",
        "2026-12-16T08:00:00Z", "2026-12-16T08:00:15Z")
    # Ghi DONE bền vững trước khi dọn file theo retention.
except VideoAPIError as exc:
    # Giữ file/job. exc.retryable và exc.retry_after quyết định lịch retry.
    pass
```

Nếu đã upload và lưu trạng thái UPLOADED trong outbox, dùng
`client.report(event, started_at, ended_at)` để chỉ gửi lại notification cho
Django. Không cần gửi lại byte MP4. Nếu không biết upload đã xong hay chưa,
`upload()` dùng cùng public ID và `overwrite=False` để giữ asset đã có.

Runtime có thể tách rõ hai bước: `client.upload_clip(event_id, clip_path)` trả
public ID; lưu UPLOADED bền vững rồi gọi `client.report(event, started_at, ended_at)`.

Helper không thay thế outbox: dùng SQLite hoặc JSON atomic để giữ event, file,
metadata clip, delivery type, attempts, next_retry_at, trạng thái. Khôi phục
sau reboot; ưu tiên dọn file DONE, không tự xóa clip chưa ACK. Job lỗi 4xx không
retry vô hạn. Event mới vẫn bị giới hạn 24 giờ; giữ job quá hạn để đối soát.

## 4. Nghiệm thu bằng chứng

1. AI phát hiện: upload MP4, báo JSON sự kiện, video xuất hiện trên web.
2. Cắt mạng khi upload và trước ACK: retry chỉ có một Violation/Evidence.
3. Reboot Pi còn job pending: khôi phục nguyên file và metadata.
4. Đo FPS AI, CPU, RAM, nhiệt khi ghi clip và upload đồng thời.
5. Kiểm tra quyền xem, phát và tua video bằng chứng trên web.

Triển khai server: [video_evidence_deployment.md](video_evidence_deployment.md).
