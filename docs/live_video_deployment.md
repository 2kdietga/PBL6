# Triển khai livecam và bằng chứng video

## Phạm vi đã triển khai

- Trang `/iot/<id>/`: nút xem/dừng, WebRTC WHEP, retry kết nối, lease từng tab.
- `LiveViewer`: lease 60 giây; frontend gia hạn khoảng 15 giây.
- `LiveStream`: demand/request_id và trạng thái Pi; worker publish mỗi 10 giây.
- HTTP auth MediaMTX giới hạn path/action, quyền admin, thiết bị và phiên xem.
- Pi tự upload video trực tiếp Cloudinary bằng khóa trên Pi, không xin quyền từ web.
- Một JSON sự kiện/video; server xác minh qua Admin API rồi lưu Violation + Evidence VIDEO + VideoUpload ready.
- Đã bỏ API ảnh vi phạm và hai endpoint video/initiate, video/complete. Dữ liệu lịch sử được giữ lại.

Chưa có runtime camera/AI Pi trong repo. Bàn giao
[raspberry_pi_video.md](raspberry_pi_video.md) và helper `examples/raspberry_pi/video_client.py`.
Các test dùng Cloudinary/MQTT giả lập, không chứng minh camera hoặc mạng thực hoạt động.

## 1. Django

```dotenv
MEDIA_WEBRTC_URL=https://media.example.com:8889
MEDIA_PUBLISH_URL=rtsps://media.example.com:8322
```

Giữ CLOUDINARY_* và MQTT_* hiện có. Không thêm secret vào Git.
Hai biến MEDIA để trống thì nút xem trả thông báo chưa cấu hình.

```sh
python manage.py migrate
python manage.py check
```

Restart web và MQTT worker sau khi cập nhật ACL. Nếu chạy Render theo
`run_services.py`, worker đã được quản lý cùng web; không khởi động worker thứ hai.
Không chạy migration vào database production từ một môi trường chưa xác nhận.

## 2. MediaMTX trên VPS

Copy `deploy/mediamtx.example.yml`, thay domain/IP/chứng chỉ thật.
Chọn và cố định một bản MediaMTX có hỗ trợ HTTP auth `expireAt`; đối chiếu
configuration file của đúng bản phát hành. Repo chưa pin binary/container vì chưa
có VPS để kiểm chứng. Không dùng cấu hình mẫu nguyên trạng với placeholder.

- DNS media trỏ VPS; chứng chỉ TLS hợp lệ cho domain.
- Mở TCP 8322 (RTSPS), TCP 8889 (HTTPS WHEP), UDP/TCP 8189 (media ICE).
- Cấu hình `webrtcAdditionalHosts` là địa chỉ public truy cập được.
- `authHTTPAddress` trỏ HTTPS Django `/media/auth/`.
- `webrtcAllowOrigins` chỉ chứa origin web thật; CORS cho Authorization,
  Content-Type, POST/DELETE/OPTIONS và expose Location phải hoạt động.
- Tắt API/metrics/pprof/playback/RTMP/HLS nếu không dùng.
- Không bật recording server: bằng chứng được ghi tại Pi.
- Chạy MediaMTX như systemd service với restart và user riêng, đọc được chứng chỉ.
- Nếu dùng reverse proxy 443 cho WHEP, giữ Location, CORS và Authorization,
  chuyển đúng đường dẫn `/devices/.../whep` kể cả DELETE phiên.

Pi phát RTSPS; browser đọc WHEP, không truy cập IP Pi.
Nếu mạng người xem chặn UDP/TCP media trực tiếp, triển khai TURN và tích hợp
ICE server cho browser; player hiện tại dùng ICE candidate trực tiếp, chưa có
luồng cấp credential TURN. Nghiệm thu mạng đích trước khi sử dụng ngoài demo.

HTTP auth trả `expireAt` tối đa 5 phút. Pi/browser kết nối lại khoảng 4 phút
để làm mới quyền; có thể gián đoạn ngắn. Thu hồi quyền có hiệu lực ngay cho
kết nối mới và tối đa 5 phút cho media đã kết nối. Pi vẫn phải dừng khi demand
60 giây hết hạn. Không dùng bản MediaMTX bỏ qua `expireAt`.

## 3. MQTT ACL bổ sung

| Client | Publish thêm | Subscribe thêm |
|---|---|---|
| Worker | `savelife/+/live/command` | `savelife/+/live/reported` |
| Pi R01 | `savelife/R01/live/reported` | `savelife/R01/live/command` |

QoS 1, không retained. ACL Pi không được chứa wildcard cho thiết bị khác.
Worker vẫn chỉ có một instance. `mqtt_check` kiểm tra cả subscription mới.

## 4. Cloudinary và video

Pi và Django dùng cùng tài khoản Cloudinary. Cấu hình CLOUDINARY_CLOUD_NAME,
CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET trực tiếp trên Pi. Không có bước xin
quyền upload từ Django; không đưa khóa vào trang web hoặc JSON sự kiện.

Pi upload MP4 với `resource_type=video`, `type=upload` (mặc định) hoặc
`type=authenticated`, `overwrite=false`. Public ID do Pi tự tính:
`savelife/violation-videos/<DEVICE_CODE>/<event_id>`. Sau upload, Pi gọi
`POST /api/v1/device/violations/` bằng JSON theo [violation_api.md](violation_api.md).
Django dùng Admin API để kiểm tra codec H.264, duration, dung lượng, ID, delivery
type và URL HTTPS. Chỉ tạo dữ liệu sau khi video hợp lệ. Giới hạn 20 MiB/30 giây
được kiểm tra sau upload; Pi cũng kiểm tra trước. Retry theo backoff do Admin API
có rate limit; không polling mỗi giây.

Video `upload` được phát từ URL Cloudinary. Video `authenticated` đi qua
`/evidence/<id>/play/`, kiểm tra quyền rồi cấp URL download hạn 5 phút. Test phát
và seek MP4 thật trên tài khoản Cloudinary trước nghiệm thu. Ảnh lịch sử vẫn giữ
trong database, nhưng giao diện vi phạm và duyệt mới chỉ dùng video.

Một event có một VideoUpload. Request trùng trả cùng asset/Evidence.
Không đổi metadata clip giữa các lần thử. Backend không kiểm chứng nội dung cảnh
quay có đúng sự kiện hay không; quyền thiết bị và timestamp chỉ bảo vệ liên kết dữ liệu.

Vận hành:

- Outbox chờ lâu: kiểm tra Cloudinary, quota, kết nối Django và mã lỗi notification.
- Asset sai: giữ clip/job để kiểm tra, không retry vô hạn hoặc đổi clip dưới cùng ID.
- Upload đã xong nhưng Django chưa ACK: retry cùng JSON; không cần gửi lại MP4.
- Đối soát public_id với Cloudinary và outbox Pi trước khi dọn asset chưa được
  database tham chiếu. Không tự xóa video có thể còn chờ notification.
- Retention/dọn video tự động chưa được bật; chốt chính sách giữ bằng chứng trước
  khi thêm job xóa. Không dựa vào ổ đĩa tạm Render để giữ video.
- API video từ chối sự kiện mới cũ hơn 24 giờ. Gửi lại sự kiện/video đã ghi nhận
  trả cùng bản ghi và giữ nguyên kết quả admin duyệt.

## 5. Kiểm tra local và nghiệm thu

```sh
python manage.py test device_control violations driving --settings=config.test_settings --noinput
python manage.py makemigrations --check --dry-run --settings=config.test_settings
node --check static/js/live-camera.js
```

Test bảo vệ: admin/owner, path/action, lease hết hạn, thu hồi khóa Pi, nhiều người
xem, command không retained, upload lặp, metadata bất biến, asset sai, storage
timeout và quyền phát video. Cần kiểm tra concurrency trên PostgreSQL và test
Cloudinary/MediaMTX/Pi thật theo checklist trong tài liệu Pi.

Kết quả local ngày 29/11/2026: toàn bộ 235 test Django đạt; sau khi thêm xử lý
phiên live mới để bỏ ACK cũ, 16 test tập trung live/video/client đạt. Migration
không còn thay đổi chưa tạo, JavaScript qua `node --check`, diff qua kiểm tra
whitespace. Chưa chạy migration lên database triển khai hoặc nghiệm thu media thật.

Tài liệu tham chiếu:
- [MediaMTX HTTP auth và expireAt](https://mediamtx.org/docs/features/authentication)
- [Cấu hình MediaMTX](https://mediamtx.org/docs/references/configuration-file)
- [Mạng WebRTC](https://mediamtx.org/docs/features/webrtc-specific-features)
- [Cloudinary upload](https://cloudinary.com/documentation/django_image_and_video_upload)
- [Cloudinary Admin API](https://cloudinary.com/documentation/admin_api)
- [Cloudinary access control](https://cloudinary.com/documentation/control_access_to_media)
