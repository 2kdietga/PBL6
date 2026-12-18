# OTA ứng dụng Raspberry Pi — server SaveLife

## Luồng đã triển khai

1. Nhân viên `TECHNICIAN` đăng nhập bằng tài khoản/mật khẩu như hiện tại.
   Sau đăng nhập chỉ có menu Phiên bản phần mềm và Đổi mật khẩu. Backend chặn
   truy cập các trang tài xế/quản trị, kể cả khi nhập URL trực tiếp.
2. Vào `/ota/upload/`, nhập version duy nhất, nội dung thay đổi và ZIP tối đa
   25 MiB (phù hợp gói dự kiến khoảng 20 MB). Server kiểm tra định dạng ZIP,
   tự tính SHA-256, lưu file và tạo bản phát hành `pending`.
3. Nội dung/file được khóa ngay khi gửi. Cần sửa thì gửi version mới.
4. Admin vào `/ota/`, mở bản phát hành và duyệt hoặc từ chối. Duyệt chưa gửi MQTT.
   Người tải lên không được tự duyệt nếu sau đó được đổi sang role admin.
5. Admin chọn Pi trên bản đã duyệt và bấm Triển khai. Database lưu yêu cầu
   độc lập cho thiết bị. Mỗi Pi chỉ có một yêu cầu chưa kết thúc.
6. Worker MQTT hiện có thông báo cho Pi. Pi lấy manifest, tải ZIP qua HTTPS,
   tự kiểm tra SHA-256/cài/khôi phục và báo tiến độ/kết quả qua HTTP.
7. Admin và kỹ thuật xem kết quả ở trang chi tiết bản phát hành; tải lại trang
   để xem thông tin mới nhất. Pi offline không làm mất yêu cầu.

Đây là OTA ứng dụng. Server không giải nén/chạy mã trong ZIP và không tự build
gói. Mã AI/updater thật trên Pi nằm ngoài workspace; cần tích hợp hợp đồng dưới đây.

## Cài đặt trên Render

Không cần dependency hay dịch vụ lưu trữ mới. `start.sh` đã chạy migrate trước
khi khởi động web/worker; migration mới thêm role TECHNICIAN và các bảng OTA.

File lưu riêng tại `BASE_DIR/.runtime/ota/releases/<uuid>.zip`, không có đường
dẫn media/static công khai. Có thể đổi bằng biến `OTA_ROOT` (đường dẫn tuyệt đối
được khuyến nghị). Web và worker phải dùng cùng database và cùng thư mục file;
bản này chạy chung một Render instance như cấu hình hiện tại. Không tách worker
sang service khác khi còn dùng local storage.

Theo lựa chọn cho bản đồ án, ZIP được lưu trực tiếp trên ổ cục bộ Render Free.
Giữ web thức không làm file tồn tại qua restart/redeploy. Nếu file mất, web
hiển thị rõ và API trả `OTA_FILE_MISSING`; không xác nhận cập nhật thành công.
Pi báo failed cho yêu cầu đó, kỹ thuật gửi lại gói bằng một version mới.

Tạo tài khoản kỹ thuật bằng Django admin: `/admin/accounts/user/` → thêm user,
đặt role **Nhân viên kỹ thuật**, giữ `is_staff=False`, `is_superuser=False`.
Không có đăng ký công khai tài khoản kỹ thuật; đăng ký hiện tại vẫn tạo USER.

Local nếu cần cập nhật schema:

```sh
python manage.py migrate
```

## Chính sách giữ ZIP

- Giữ hai bản đã duyệt gần nhất theo thời điểm duyệt: bản mới và một bản cũ.
- Bản cũ hơn được xóa ZIP, vẫn giữ metadata, người duyệt và lịch sử triển khai.
- Không xóa gói đang được yêu cầu chưa kết thúc hoặc phiên bản Pi báo đang chạy.
  Vì vậy tạm thời có thể hơn hai gói khi còn bản đang được sử dụng; dọn lại sau
  kết quả cập nhật kế tiếp. Đây là bảo vệ tải/cài đang diễn ra.
- File chờ duyệt giữ đến khi admin xử lý. Từ chối sẽ xóa ZIP sau commit.
- Có thể triển khai lại bản cũ còn file bằng nút Triển khai trên chính bản đó.
  Nếu cài lỗi, Pi tự khôi phục bản dự phòng cục bộ rồi báo `rolled_back`.

## MQTT và ACL

Thêm quyền ngoài các topic cấu hình AI hiện có:

| Client | Quyền | Topic |
|---|---|---|
| Worker | Publish | `savelife/+/ota/desired` |
| Pi R01 | Subscribe | `savelife/R01/ota/desired` |

Thông báo QoS 1, không retained, được gửi lại mỗi khoảng 30 giây cho các yêu
cầu chưa kết thúc, và gửi lại khi worker reconnect. MQTT chỉ là thông báo;
HTTP/database là nguồn xác định yêu cầu còn hiệu lực. Pi không cài lại chỉ vì
nhận trùng MQTT, và không tải theo thông báo cũ nếu pending API không còn yêu cầu.

```json
{
  "device_id": "R01",
  "deployment_id": "<uuid>",
  "version": "1.0.1"
}
```

PUBACK chỉ cập nhật thời điểm đã thông báo trên web, không đổi trạng thái
cài đặt thành công. Worker cũ vẫn hỗ trợ cấu hình AI như trước.

## Hợp đồng HTTP cho Pi

Tất cả endpoint dùng API key HTTP hiện có:

```http
Authorization: Bearer <DEVICE_API_KEY>
X-Device-Code: R01
```

`X-Device-Code` tùy chọn với khóa có fingerprint hiện tại. Luôn dùng HTTPS trên
Render. Không dùng thông tin đăng nhập broker thay API key HTTP.

### Kiểm tra yêu cầu còn chờ

`GET /api/v1/device/ota/pending/`

Gọi sau khi khởi động, sau mỗi reconnect, khi nhận MQTT và định kỳ khoảng
30–60 giây. Response theo envelope API thiết bị hiện tại, dữ liệu nằm trong `data`:

```json
{
  "deployment_id": "<uuid>",
  "version": "1.0.1",
  "sha256": "<64 ký tự hex>",
  "size_bytes": 20971520,
  "status": "pending",
  "download_path": "/api/v1/device/ota/deployments/<uuid>/download/",
  "status_path": "/api/v1/device/ota/deployments/<uuid>/status/"
}
```

Không có yêu cầu: `code=OTA_NONE`, `data=null`. Nếu file mất: HTTP 409,
`code=OTA_FILE_MISSING`; `data` vẫn chứa `deployment_id` và `status_path` để Pi
có thể báo `failed` kèm lỗi file mất. Không tự cài một version khác.

### Tải gói

`GET /api/v1/device/ota/deployments/<uuid>/download/`

Gửi cùng Bearer header. Chỉ thiết bị được chỉ định được tải; gói phải đã duyệt,
yêu cầu chưa kết thúc và file vẫn còn. Response là ZIP dạng attachment.
Pi kiểm tra dung lượng và SHA-256 trước khi cài. Không có HTTP Range/resume
trong bản đầu; mạng ngắt thì tải lại toàn bộ gói khoảng 20 MB.

### Báo tiến độ/kết quả

`POST /api/v1/device/ota/deployments/<uuid>/status/`

`Content-Type: application/json`, body tối đa 8 KiB. Ví dụ:

```json
{"status": "downloading"}
```

```json
{"status": "installing"}
```

Chỉ gửi thành công khi ứng dụng mới thực sự chạy và health check đạt:

```json
{"status": "succeeded", "running_version": "1.0.1", "healthy": true}
```

Nếu tự khôi phục bản dự phòng thành công:

```json
{"status": "rolled_back", "running_version": "1.0.0", "healthy": true, "error": "new application health check failed"}
```

Nếu không cập nhật được:

```json
{"status": "failed", "error": "sha256 mismatch"}
```

`running_version` tối đa 64 ký tự, `error` tối đa 2000 ký tự; không gửi khóa
bí mật trong lỗi. Pi lưu bền vững deployment_id và kết quả để gửi lại khi mất
mạng/HTTP response. Kết quả cuối gửi trùng cùng nội dung được chấp nhận; báo
cáo cũ hoặc khác kết quả sau khi đã kết thúc bị từ chối. Mất liên lạc khi đang
cài không tự động đổi thành failed; trạng thái có ngày giờ báo cáo cuối trên web.

Pi chịu trách nhiệm điều kiện cài an toàn, giải nén an toàn, restart ứng dụng,
health check và bản dự phòng; server chưa chặn OTA theo phiên lái.

## Kiểm chứng

```sh
python manage.py check --settings=config.test_settings
python manage.py test firmware_ota device_control frontend accounts --settings=config.test_settings
```

Test dùng database bộ nhớ và thư mục ZIP tạm, không gọi broker thật. Nghiệm thu
thật: thêm ACL, upload ZIP bằng tài khoản kỹ thuật, admin duyệt/triển khai, Pi
offline rồi reconnect, tải và đối chiếu hash, báo thành công/khôi phục, thử mất
file sau restart. Chưa triển khai lên Render hoặc cài gói lên Pi bằng các test.
