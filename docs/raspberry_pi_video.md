# Bàn giao Raspberry Pi: livecam và bằng chứng video

Tài liệu này mô tả hợp đồng đã có ở backend SaveLife. Đưa cả tài liệu và
`examples/raspberry_pi/video_client.py` cho người phát triển Pi.
Runtimde camera/AI đầy đủ chưa nằm trong repository này: phía Pi cần tích hợp
camera, encoder, bộ đệm, publisher và outbox theo các yêu cầu dưới đây.

## 1. Kiến trúc và phân công

```text
Một camera owner trên Pi
  ├─ Frame kích thước phù hợp → AI hiện có
  └─ H.264 encoder → bộ đệm vòng (luôn chạy khi giám sát)
                    ├─ Có vi phạm → MP4 → outbox → Cloudinary
                    └─ Có người xem → RTSPS/TCP → MediaMTX → WebRTC → web

Django ↔ MQTT: yêu cầu live và trạng thái, không chứa frame/video
Pi → HTTPS Django: sự kiện/ảnh, quyền upload, hoàn tất video, quyền phát live
```

Web đã có: giao diện xem tại `/iot/<device_pk>/`, phiên xem 60 giây,
gia hạn, MQTT command, nhận reported, cấp quyền publish/read, xác minh video
Cloudinary, phát bằng chứng theo quyền xem vi phạm.

Pi cần làm: chia camera, ghi trước/sau sự kiện, đóng gói MP4, lưu hàng đợi
bền vững, upload/retry, phát RTSPS theo lease và báo lỗi thật từ runtime.
MediaMTX cần được triển khai riêng; đọc [hướng dẫn server](live_video_deployment.md).

## 2. Cấu hình Pi

- `WEB_SERVER_URL=https://<web-domain>` và `DEVICE_API_KEY` hiện có.
- `DEVICE_CODE` đúng với database, ví dụ `R01`.
- MQTT TLS, tài khoản/ACL riêng từng thiết bị như `mqtt_setup.md`.
- Đồng bộ giờ NTP; timestamp ISO 8601 có múi giờ, ưu tiên UTC.
- FFmpeg/GStreamer có RTSPS, H.264 và MP4. Xác minh TLS chứng chỉ máy chủ.
- Không đưa Cloudinary API secret lên Pi. Không ghi token/URL chứa mật khẩu vào log.
- Chốt model Pi, USB/CSI và phiên bản OS trước khi chọn encoder. Đo CPU,
  nhiệt độ, RAM, FPS AI khi vừa ghi vừa phát; không giả định mọi Pi có H.264 phần cứng.

Thông số khởi đầu: 1280×720, 15 FPS, H.264 1–2 Mbps, `yuv420p`, không âm thanh,
keyframe mỗi 1–2 giây, không B-frame để thuận lợi cho WebRTC. Đây là thông số
thử nghiệm, không phải benchmark đã nghiệm thu.

## 3. Tạo clip sự kiện

1. Một tiến trình sở hữu camera. AI và recorder nhận dữ liệu từ tiến trình này.
2. Bộ đệm giữ H.264 đã nén, đủ ít nhất 5 giây trước sự kiện cộng khoảng keyframe.
3. Khi AI phát hiện lúc T: tạo `event_id` UUID một lần, lưu metadata và JPEG.
4. Giữ đoạn T−5 đến T+10; file MP4 phải đóng hoàn chỉnh trước upload.
5. Clip bắt đầu từ keyframe, có header H.264; remux khi có thể. Timestamp gửi
   server là thời gian thực tế của clip, không mặc định luôn đúng T−5/T+10.
6. Gửi ảnh/sự kiện bằng API cũ; chỉ bắt đầu upload video sau khi sự kiện được ACK.
7. Upload chạy ở worker riêng. Queue live có giới hạn và được bỏ frame khi nghẽn;
   không để mạng chậm chặn AI hoặc ghi bằng chứng.

Pi vừa bật chưa đủ 5 giây thì clip ngắn hơn được chấp nhận nếu chứa T.
Nhiều sự kiện gần nhau dùng chung encoder/bộ đệm; mỗi event có một clip và
metadata riêng ở API phiên bản này. Không chỉ ghi khi admin mở live.

Giới hạn backend: MP4/H.264, tối đa 20 MiB, 30 giây; duration từ Cloudinary
được phép lệch metadata tối đa 2 giây do ranh giới keyframe/remux.
Giữ nguyên file và metadata khi retry. Không dựng lại clip khác cho cùng event.

## 4. API video

Mọi request gửi `Authorization: Bearer <DEVICE_API_KEY>` qua HTTPS.
Envelope trả về giống API thiết bị: `ok/code/message/data/...`.

### 4.1 Gửi sự kiện trước

`POST /api/v1/device/violations/` vẫn nhận multipart với JPEG như
[violation_api.md](violation_api.md), không thay đổi hợp đồng.
`201 VIOLATION_RECORDED` hoặc `200 EVENT_ALREADY_RECORDED` cho phép bước tiếp.

### 4.2 Xin upload

`POST /api/v1/device/violations/<event_id>/video/initiate/`

```json
{ "started_at": "2026-11-29T08:00:00Z", "ended_at": "2026-11-29T08:00:15Z" }
```

Content-Type `application/json`, body tối đa 4 KiB. Khoảng thời gian phải chứa
`detected_at`. Server xác minh sự kiện thuộc chính thiết bị gọi API.

`200 VIDEO_UPLOAD_GRANTED`, phần `data`:

```json
{
  "upload_url": "https://api.cloudinary.com/v1_1/<cloud>/video/upload",
  "fields": {
    "timestamp": 1795939200,
    "public_id": "savelife/violation-videos/1/<server-generated-id>",
    "type": "authenticated",
    "overwrite": "false",
    "allowed_formats": "mp4",
    "api_key": "<cloud-api-key>",
    "signature": "<signature>"
  },
  "max_bytes": 20971520,
  "max_duration_seconds": 30
}
```

Gửi multipart trực tiếp đến `upload_url`, nguyên `fields` và thêm `file` MP4.
Không gửi header Authorization của Django sang Cloudinary.
Khi grant cũ hết hiệu lực, gọi initiate lại với cùng metadata để lấy chữ ký mới.
`public_id` vẫn giữ nguyên và `overwrite=false`.
Nếu trả `VIDEO_READY`, đã hoàn tất; không upload lại.

### 4.3 Xác nhận hoàn tất

`POST /api/v1/device/violations/<event_id>/video/complete/`, **body rỗng**.
Server tự đọc Cloudinary Admin API để xác minh asset, không nhận URL từ Pi.
`200 VIDEO_READY`, `data={"evidence_id":123}` là xác nhận cuối cùng.
Gọi lại an toàn; không tạo thêm Evidence. Video được gắn bổ sung vào vi phạm,
không thay đổi trạng thái duyệt và không tạo vi phạm mới.

Nếu upload timeout hoặc mất response: thử complete trước. Nếu video đã tồn tại,
không cần tải lại. Nếu `VIDEO_NOT_UPLOADED`, thử upload với grant mới.

| Code/HTTP                               | Xử lý                                                                    |
| --------------------------------------- | ------------------------------------------------------------------------ |
| `401 DEVICE_UNAUTHORIZED`               | Dừng gửi, kiểm tra khóa; giữ file                                        |
| `404 EVENT_NOT_FOUND`                   | Sự kiện chưa được ghi nhận hoặc không thuộc Pi; kiểm tra bước gửi ảnh    |
| `404 UPLOAD_NOT_FOUND`                  | Gọi initiate trước                                                       |
| `409 CLIP_CONFLICT`                     | Metadata khác lần đầu; dùng lại metadata/file gốc                        |
| `409 VIDEO_NOT_UPLOADED`                | Asset chưa có; upload/retry sau tối thiểu 10 giây                        |
| `422 VIDEO_REJECTED`                    | Giữ file, đưa vào hàng lỗi để quản trị viên kiểm tra; không retry vô hạn |
| `503 STORAGE_UNAVAILABLE`, timeout, 429 | Retry exponential backoff + jitter, giữ nguyên event/file                |

Lỗi `INVALID_CLIP_TIME` là 400. Clip đã ghi nhận không bị giới hạn lại bởi tuổi
sự kiện 24 giờ; nhưng **sự kiện mới gửi qua API ảnh vẫn bị giới hạn 24 giờ**.
Pi offline lâu hơn phải giữ hàng lỗi để xử lý, không tự sửa thời điểm sự kiện.

Ví dụ dùng helper:

```python
from video_client import VideoClient, VideoAPIError

client = VideoClient(WEB_SERVER_URL, DEVICE_API_KEY)
try:
    evidence_id = client.upload(event_id, mp4_path, started_at, ended_at)
    # Ghi trạng thái DONE bền vững vào outbox trước khi dọn file theo retention.
except VideoAPIError as exc:
    # exc.retryable / exc.retry_after quyết định lịch thử lại.
    # Giữ file; lỗi vĩnh viễn chuyển QUARANTINED và báo vận hành.
    pass
```

Helper không thay thế outbox: dùng SQLite hoặc JSON atomic, lưu event, đường dẫn
clip, timestamps, attempts, next_retry_at, trạng thái. Khôi phục sau reboot.
Giới hạn dung lượng; ưu tiên dọn file DONE. Không âm thầm xóa clip chưa ACK.

## 5. Live qua MQTT

Pi subscribe `savelife/R01/live/command` QoS 1; publish
`savelife/R01/live/reported` QoS 1. Cả hai **không retained**.
Worker gửi lại demand mỗi khoảng 10 giây. Quyền ACL phải được thêm trước khi deploy worker.

Command:

```json
{
  "device_id": "R01",
  "request_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "action": "start",
  "expires_at": "2026-11-29T08:01:00+00:00"
}
```

- Kiểm tra topic/device_id, UUID, action và timestamp; bỏ command retained.
- Start đã hết hạn phải bỏ. Lease không được kéo dài quá 60 giây kể từ khi nhận.
- Cùng request_id: gia hạn hạn dừng, không mở thêm encoder/publisher.
- Dùng monotonic timer cho deadline sau khi tính thời gian còn lại từ UTC.
- Stop chỉ áp dụng cho request_id hiện tại; command cũ không được dừng phiên mới.
- Chặn duplicate start cũ bằng expires_at đã thấy; không hồi sinh lease hết hạn
  chỉ vì nhận lại bản tin QoS 1. Khi phiên mới có request_id mới, thay publisher cũ.
- Đến deadline phải dừng publisher kể cả mất MQTT/web. Recorder và AI tiếp tục.

Sau start, worker Pi (không phải callback MQTT) gọi:

`GET /api/v1/device/live/grant/`

Response `LIVE_GRANTED`:

```json
{
  "request_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "expires_at": "2026-11-29T08:01:00+00:00",
  "publish_url": "rtsps://media.example.com:8322/devices/R01",
  "username": "device",
  "password": "<short-lived-signed-token>"
}
```

Chỉ phát nếu request_id vẫn là phiên hiện tại và lease còn hiệu lực.
Publisher dùng RTSPS/TCP, user/password vừa cấp; encode credentials đúng khi
ghép URI và không log URI. Chỉ nhận luồng từ camera owner/encoder đã có.
Nếu dùng FFmpeg, cấu hình RTSP transport TCP và xác minh TLS/CA; kiểm tra bản
FFmpeg đang cài có hỗ trợ TLS verify cho output, không bỏ xác minh chứng chỉ.

Token dùng để kết nối có tuổi tối đa 5 phút. Phiên media cũng có thời hạn 5 phút;
lấy grant mới và nối lại publisher trước khoảng 240 giây hoặc khi bị disconnect.
Không gia hạn demand chỉ bằng việc lấy grant: lệnh MQTT mới vẫn phải đến.
`409 LIVE_NOT_REQUESTED` nghĩa là không còn người xem, dừng publisher.

Reported:

```json
{
  "device_id": "R01",
  "request_id": "55bd1ba8-2577-4b51-81ab-d90685ed8a34",
  "state": "streaming",
  "error": ""
}
```

`state`: `starting`, `streaming`, `stopped`, `error`. Chỉ báo streaming khi
publisher thật sự hoạt động. Báo lại khi đổi trạng thái và khi nhận start trùng;
error tối đa 256 ký tự, không chứa token hoặc thông tin xác thực.
Online/heartbeat không chứng minh camera đang phát.

## 6. Nghiệm thu bắt buộc trên phần cứng

1. Hai Pi R01/R02: web chọn đúng thiết bị; ACL/token không cho phát/xem chéo.
2. Hai tab cùng xem R01: đóng một tab không dừng tab còn lại.
3. Đóng tab/crash browser: Pi dừng live sau lease; AI/recorder vẫn chạy.
4. Cắt MQTT hoặc dừng worker: publisher hết hạn; không chờ stop vô thời hạn.
5. Live ít nhất 10 phút: kiểm tra reconnect quyền media và phục hồi player.
6. AI phát hiện: JPEG xuất hiện sớm, video xuất hiện sau; clip có trước/sau T.
7. Cắt mạng khi upload, sau upload, trước complete và sau complete: chỉ một video/event.
8. Reboot Pi với outbox pending: phục hồi; không mất clip chưa ACK.
9. Đo FPS AI/CPU/RAM/nhiệt khi live + ghi clip + upload; không chặn AI.
10. Test Wi-Fi và 4G thực tế; nếu WebRTC bị chặn cần cấu hình TURN phía media.
