# Triển khai livecam và bằng chứng video

## Phạm vi đã triển khai

- Trang `/iot/<id>/`: nút xem/dừng, WebRTC WHEP, retry kết nối, lease từng tab.
- `LiveViewer`: lease 60 giây; frontend gia hạn khoảng 15 giây.
- `LiveStream`: demand/request_id và trạng thái Pi; worker publish mỗi 10 giây.
- HTTP auth MediaMTX giới hạn path/action, quyền admin, thiết bị và phiên xem.
- Video upload trực tiếp Cloudinary có chữ ký; server xác minh metadata qua Admin API.
- `VideoUpload` theo dõi pending/ready/failed; Evidence riêng tư và playback kiểm tra quyền.
- API ảnh cũ giữ nguyên; migration chỉ bổ sung bảng/cột.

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

Video được upload với `resource_type=video`, `type=authenticated`, MP4,
public_id do server cấp, overwrite=false. Secret không đi qua Pi/browser.
Complete dùng Admin API (có rate limit); retry theo backoff, không polling mỗi giây.
Server kiểm tra codec H.264, thời lượng, dung lượng, identity/type của asset.
Giới hạn 20 MiB/30 giây được kiểm tra **sau upload**; Pi cũng phải kiểm tra trước.
Không coi chữ ký upload là quota cứng của storage. Theo dõi quota/tần suất upload
và cấu hình giới hạn tài khoản/preset phù hợp trước khi mở rộng đội thiết bị.

Playback đi qua `/evidence/<id>/play/`, kiểm tra quyền thấy vi phạm, rồi redirect
tới URL download ký có hiệu lực 5 phút. URL đã cấp có thể chia sẻ trong thời hạn
đó; không phải DRM. Test phát/seek MP4 thật và chính sách authenticated asset của
tài khoản Cloudinary trước nghiệm thu. Asset ảnh cũ giữ nguyên cơ chế hiện tại.

Một event có một VideoUpload. Request trùng trả cùng asset/Evidence.
Không đổi metadata clip giữa các lần thử. Backend không kiểm chứng nội dung cảnh
quay có đúng sự kiện hay không; quyền thiết bị và timestamp chỉ bảo vệ liên kết dữ liệu.

Vận hành:

- Pending lâu: kiểm tra outbox Pi, kết nối Cloudinary, quota và log mã lỗi.
- Failed: kiểm tra file gốc và metadata; không retry vô hạn asset sai.
- Nếu cần thay clip failed: quản trị viên xác minh sự kiện, xóa asset failed
  với resource_type=video/type=authenticated và xóa VideoUpload failed tương ứng
  qua Django shell có kiểm soát, rồi Pi initiate lại với clip/metadata được duyệt.
  Không xóa Evidence/VideoUpload ready để xử lý lỗi retry.
- Định kỳ đối soát public_id trong VideoUpload với Cloudinary; asset upload xong
  nhưng chưa complete vẫn thuộc pending, không tự xóa như file mồ côi.
- Retention/dọn video tự động chưa được bật; chốt chính sách giữ bằng chứng trước
  khi thêm job xóa. Không dựa vào ổ đĩa tạm Render để giữ video.
- API ảnh vẫn từ chối sự kiện mới cũ hơn 24 giờ. Video bổ sung cho sự kiện đã có
  không áp lại giới hạn này; không thay đổi quy tắc nghiệp vụ cũ một cách ngầm định.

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
