# Bàn giao Raspberry Pi: livecam và bằng chứng video

Backend và client mẫu đã có. Runtime camera/AI, encoder, bộ đệm vòng và outbox
bền vững trên Pi cần được tích hợp riêng.

## 1. Kiến trúc

```text
Một camera owner trên Pi
  ├─ Frame phù hợp → AI
  └─ H.264 encoder → bộ đệm vòng
                    ├─ Có vi phạm → MP4 → Cloudinary → JSON sự kiện tới Django
                    └─ Có người xem → RTSPS/TCP → MediaMTX → WebRTC → web

MQTT: chỉ chứa lệnh live và trạng thái, không chứa video.
```

Bằng chứng chỉ là video. Pi upload trực tiếp với khóa Cloudinary được cấu hình
trên Pi. Không gửi ảnh vi phạm, không xin grant upload từ web. Việc cấp quyền
phát **live** vẫn dùng `/api/v1/device/live/grant/`; đây là luồng độc lập.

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
riêng từng thiết bị. FFmpeg/GStreamer cần RTSPS, H.264, MP4 và xác minh TLS/CA.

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
event ID, clip và metadata riêng. Ghi bằng chứng độc lập với admin mở live.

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

## 4. Live qua MQTT

Pi subscribe `savelife/R01/live/command`, publish `savelife/R01/live/reported`.
QoS 1, không retained. Worker gửi demand khoảng mỗi 10 giây.

```json
{
  "device_id": "R01",
  "request_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "action": "start",
  "expires_at": "2026-12-16T08:01:00+00:00"
}
```

- Kiểm tra topic/device ID, UUID, action, timestamp; bỏ command retained.
- Bỏ start hết hạn. Lease tối đa 60 giây từ lúc nhận; dùng monotonic deadline.
- Cùng request_id chỉ gia hạn publisher hiện tại; không mở thêm encoder.
- Chặn duplicate start cũ theo expires_at đã thấy; không hồi sinh lease hết hạn.
- Stop chỉ áp dụng với request_id hiện tại; phiên mới thay publisher cũ.
- Hết deadline phải dừng publisher kể cả mất MQTT/web. AI và recorder tiếp tục.

Sau start, worker Pi gọi `GET /api/v1/device/live/grant/` với
`Authorization: Bearer <DEVICE_API_KEY>`. Không gọi từ callback MQTT.

Response `LIVE_GRANTED`, phần data:

```json
{
  "request_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "expires_at": "2026-12-16T08:01:00+00:00",
  "publish_url": "rtsps://media.example.com:8322/devices/R01",
  "username": "device",
  "password": "<token phát live tạm thời>"
}
```

Chỉ phát nếu request_id còn đúng và demand còn hạn. Publisher dùng RTSPS/TCP,
encode credentials đúng khi ghép URI, xác minh TLS/CA và không log URI.
Lấy grant mới và kết nối lại trước khoảng 240 giây hoặc khi disconnect; quyền
media tối đa 5 phút. Lấy grant không tự gia hạn demand MQTT.
`409 LIVE_NOT_REQUESTED` nghĩa là không còn người xem, dừng publisher.

Reported:

```json
{"device_id":"R01","request_id":"55bd1ba8-2577-4b51-81ab-d90685ed8a34","state":"streaming","error":""}
```

State: `starting`, `streaming`, `stopped`, `error`. Chỉ báo streaming khi publisher
thực sự hoạt động; báo lại khi đổi trạng thái và nhận start trùng. Error tối đa
256 ký tự, không chứa thông tin xác thực. Heartbeat không chứng minh camera phát.

## 5. Nghiệm thu

1. Hai Pi chọn đúng camera, ACL/token không cho phát hoặc xem chéo.
2. Hai tab cùng xem, đóng một tab không dừng tab còn lại.
3. Crash browser/cắt MQTT/dừng worker: publisher tự dừng khi hết lease.
4. Xem trên 10 phút để kiểm tra làm mới quyền và phục hồi kết nối.
5. AI phát hiện: upload MP4, JSON sự kiện, video xuất hiện trên web; không gửi ảnh.
6. Cắt mạng khi upload và sau upload/trước ACK: retry chỉ có một Violation/Evidence.
7. Reboot Pi còn job pending: khôi phục nguyên file và metadata.
8. Đo FPS AI, CPU, RAM, nhiệt khi live + ghi clip + upload.
9. Test Wi-Fi/4G; nếu WebRTC bị chặn cần TURN phía media.

Triển khai server: [live_video_deployment.md](live_video_deployment.md).
