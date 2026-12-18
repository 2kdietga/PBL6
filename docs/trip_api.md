# Chuyến đi và đổi tài xế — hợp đồng Raspberry Pi

## Quy tắc

- **Ca** chứa kế hoạch: xe, một/hai tài xế, giờ bắt đầu và **dự kiến kết thúc**.
  Trường form/database `end_at` được giữ để tương thích, nhưng chỉ còn ý nghĩa
  dự kiến. API chuyến trả tên rõ nghĩa `expected_end_at`.
- **Trip** là chuyến thực tế của ca, tạo khi lần xác thực mở phiên đầu tiên thành
  công. Mỗi ca có một trip; nhiều session có thể nối tiếp trong cùng trip.
- **Session** là lượt lái của một tài xế. Đóng session/đổi người không đóng trip.
- `TRIP_COMPLETED` từ thiết bị đã xác thực đặt trip thành COMPLETED và ghi
  `completed_at`. Admin cũng có thể kết thúc ca trên web khi không còn session
  STARTED trong ca. Thời gian thực tế do server ghi, có thể sớm/muộn hơn dự kiến.
- Không có timer tự đóng ca/trip/session. Không mở trip của ca khác trên cùng
  xe khi trip trước còn ACTIVE. Lượt tiếp theo vẫn thuộc ca của trip đang mở,
  kể cả khi đã sang khung giờ dự kiến của một ca khác.
- Tài xế tiếp theo vẫn phải nhận diện khuôn mặt thành công, có hồ sơ/GPLX hợp lệ,
  phân công còn hiệu lực và thuộc một trong hai phân công của ca đang chạy.
  Vượt giờ dự kiến không bỏ qua các điều kiện quyền lái này.
- Khi chưa có trip, chọn ca phù hợp giờ hiện tại/cho phép sớm; nếu không có, ca
  chưa xử lý gần nhất đã quá giờ dự kiến vẫn có thể bắt đầu. Ca đã COMPLETED
  không được mở lại; admin cần lên ca mới cho chuyến khác.

## Xác thực và transport

Các sự kiện dùng **HTTPS**, không publish lên topic MQTT cấu hình/OTA.

```http
Authorization: Bearer <DEVICE_API_KEY>
X-Device-Code: PI1
```

`device_code` trong JSON là thông tin đối chiếu; API key xác định thiết bị thực.
Không dùng username/password đăng nhập web hoặc MQTT thay cho HTTP API key.

## 1. Nhận lượt đầu hoặc sau khi đổi người

Giữ endpoint hiện có:

```http
POST /api/v1/device/sessions/start/
Content-Type: multipart/form-data
```

Gửi ảnh JPEG ở trường `frame`, như hướng dẫn [session_api.md](session_api.md).
Không được chỉ gửi `SESSION_STARTED` bằng JSON để tự khai một tài xế đã xác thực.

Thành công: HTTP 201, `code=SESSION_STARTED`, dữ liệu ở `data` có thêm:

```json
{
  "session_id": 15,
  "shift_id": 42,
  "trip_id": "57d33114-1a68-4a22-8a64-21d21cdf940d",
  "status": "STARTED",
  "driver": {"id": 3, "full_name": "Tài xế A"},
  "trip": {
    "trip_id": "57d33114-1a68-4a22-8a64-21d21cdf940d",
    "shift_id": 42,
    "status": "ACTIVE",
    "started_at": "2026-12-18T01:00:00+00:00",
    "expected_end_at": "2026-12-18T05:00:00+00:00",
    "completed_at": null,
    "completion_reason": null,
    "last_session_id": 15,
    "waiting_for_driver": false
  }
}
```

Ví dụ lược bớt các trường session và envelope chung. `trip_id` là UUID do server
cấp; Pi lưu lại giá trị nhận được, không tự đặt `trip-001`.

## 2. Bấm đổi tài xế / kết thúc lượt

```http
POST /api/v1/device/events/
Content-Type: application/json
```

```json
{
  "event": "DRIVER_SWITCHED",
  "event_id": "9d38e1f9-75b7-46ed-881d-cd6dd0743b05",
  "device_code": "PI1",
  "trip_id": "57d33114-1a68-4a22-8a64-21d21cdf940d",
  "session_id": 15,
  "reason": "button_pressed"
}
```

Server đóng session 15, ghi lý do DRIVER_SWITCHED, giữ trip ACTIVE. Response
HTTP 200 `code=DRIVER_SWITCHED`; `data` có `event`, `trip`, `session`, `changed`.
Sau đó Pi dừng ghi vi phạm theo session cũ, chuyển sang màn hình chờ người tiếp
theo xác thực. Session mới sau xác thực có ID mới và **cùng trip_id**.

`SESSION_ENDED` gửi cùng cấu trúc, cũng chỉ đóng lượt lái và giữ trip. Endpoint
cũ `POST /api/v1/device/sessions/<id>/end/` không payload vẫn được hỗ trợ với
cùng ý nghĩa, không phải nút kết thúc chuyến.

## 3. Bấm xác nhận kết thúc chuyến

```json
{
  "event": "TRIP_COMPLETED",
  "event_id": "49ab5d6e-adc1-4909-82fc-0107e3fe041f",
  "device_code": "PI1",
  "trip_id": "57d33114-1a68-4a22-8a64-21d21cdf940d",
  "session_id": 16,
  "reason": "end_button_confirmed"
}
```

Server đóng session cuối nếu còn mở, sau đó hoàn tất trip trong cùng transaction.
Response HTTP 200 `code=TRIP_COMPLETED`; `data.trip.status=COMPLETED`,
`data.trip.completed_at` có thời điểm thực tế và `data.session.status=ENDED`.
Pi chỉ hiển thị hoàn tất sau phản hồi thành công; mất mạng thì giữ yêu cầu để
gửi lại. Không tự coi chuyến đã hoàn tất chỉ vì đã bấm nút hoặc hết giờ dự kiến.

Có thể hoàn tất khi đang chờ đổi người, dùng ID session cuối từ context. Nếu đã
có session 16, sự kiện kết thúc chuyến mang session 15 sẽ bị từ chối với HTTP 409
`STALE_TRIP_SESSION`; không đóng nhầm lượt của người mới. Đọc lại context và yêu
cầu người dùng xác nhận lại trước khi tạo sự kiện mới cho lượt hiện tại.

## 4. Context khi khởi động/reconnect

```http
GET /api/v1/device/context/
```

`data.active_trip` và `data.active_session` là hai trường độc lập:

| active_trip | active_session | Trạng thái Pi |
|---|---|---|
| null | null | Chưa có chuyến đang mở |
| ACTIVE | STARTED | Một tài xế đang nhận lượt |
| ACTIVE | null | Chuyến còn mở, chờ tài xế tiếp theo |

`active_trip.last_session_id` dùng để kết thúc chuyến khi đang chờ người tiếp
theo. Sau TRIP_COMPLETED, context trả cả hai trường null (trừ dữ liệu phiên cũ
chưa có trip; xem ghi chú chuyển đổi phía dưới).

## 5. Retry và tính toàn vẹn

- `trip_id` UUID và `session_id` số nguyên dương bắt buộc. `reason` tối đa 200
  ký tự; request JSON tối đa 8 KiB. `device_code` tùy chọn, nếu gửi phải khớp.
- Nên có `event_id` UUID: Pi tạo **một lần cho mỗi thao tác**, lưu xuống đĩa và
  dùng lại cùng payload khi retry. Không dùng một ID cho hai thao tác khác nhau.
- Cùng event_id/cùng nội dung trả lại kết quả đã ghi; khác nội dung trả
  `EVENT_ID_CONFLICT`. Response retry là snapshot của sự kiện trước; gọi context
  để lấy trạng thái mới nhất nếu đã có thao tác khác.
- Không có event_id vẫn chống đóng nhầm theo trip/session; không nên dựa vào
  cách này làm cơ chế hàng đợi bền vững của Pi.
- Sự kiện đổi người gửi trễ chỉ tác động session được chỉ định, không đóng
  session mới. Retry TRIP_COMPLETED của chuyến cũ không ảnh hưởng chuyến mới.
- Không cho event của thiết bị khác tác động chuyến; khóa bị thu hồi bị từ chối.
- Thiết bị/xe/tài xế bị đình chỉ vẫn có thể đóng lượt/hoàn tất chuyến đang có,
  nhưng không được nhận lượt mới khi không đủ điều kiện.

Lỗi cần xử lý: `401 DEVICE_UNAUTHORIZED`, `404 TRIP_NOT_FOUND` / `SESSION_NOT_FOUND`,
`409 STALE_TRIP_SESSION` / `EVENT_ID_CONFLICT` / `TRIP_ALREADY_COMPLETED`,
`403 DRIVER_NOT_IN_TRIP`, `409 TRIP_DEVICE_MISMATCH`.

## Client Python mẫu

`examples/raspberry_pi/face_client.py` có thêm:

```python
client.switch_driver(trip_id, session_id, event_id=saved_event_id)
client.complete_trip(trip_id, session_id, event_id=saved_event_id)
```

Code xử lý nút, xác nhận trên Pi, lưu hàng đợi sự kiện và chờ người xác thực cần
tích hợp vào runtime AI thật; runtime đó không nằm trong repository này.

## Admin và dữ liệu cũ

- Trong chi tiết ca, admin có nút **Kết thúc ca** và trường lý do bắt buộc.
  Nút bị khóa nếu bất kỳ tài xế nào trong ca còn session STARTED. Backend kiểm
  tra lại trong transaction với cùng khóa xe/phân công dùng khi Pi mở phiên;
  mở trang trước khi Pi nhận lượt không cho phép bỏ qua kiểm tra này.
- Khi đóng ca, chuyến ACTIVE của ca được hoàn tất cùng lúc. Các session đã
  kết thúc, thời gian và vi phạm của chúng không bị sửa. Pi đọc context sẽ thấy
  active_trip=null; không được nhận lượt mới trong ca đã đóng.
- Ca chưa có trip (kể cả dữ liệu cũ) có thể được admin đóng mà không tạo trip/
  session giả. `closed_at`, `closed_by` và `close_reason` lưu quyết định admin;
  ShiftAudit ghi người thực hiện, lý do và dữ liệu trước/sau. Không tạo sự kiện
  thiết bị giả mang danh Pi. Không có chức năng mở lại ca đã đóng.

- Form ca đổi nhãn Dự kiến kết thúc. Chi tiết ca có khởi hành, dự kiến và hoàn
  tất thực tế, trạng thái chuyến và lịch sử đổi người/kết thúc.
- Chuyến còn mở không được chốt đánh giá/điều chỉnh lịch, kể cả giữa hai phiên;
  admin có thể kết thúc ca trước nếu không còn phiên chạy.
  Báo cáo không coi chuyến quá dự kiến đang mở là ca đã kết thúc.
- Lịch có danh sách chuyến đang mở kể cả ngoài tuần đang xem. Danh sách phiên
  ưu tiên các chuyến còn ACTIVE; hiển thị rõ khi chờ người tiếp theo.
- Migration nối phiên STARTED cũ có shift vào trip ACTIVE theo đúng shift/xe/
  thiết bị nguồn đã lưu, kèm các phiên cũ cùng quan hệ đó. Không suy ra thiết bị
  hiện tại, không tự tạo thời điểm hoàn tất cho lịch sử đã đóng.
- Phiên cũ thiếu shift hoặc thiết bị nguồn vẫn giữ nguyên, không tự ghép vào chuyến. Lịch sử chỉ có
  phiên đã đóng giữ trip_id=null và không được tự gọi là chuyến đã hoàn tất.

Chạy `python manage.py migrate` trước khi dùng API mới. Không có dịch vụ hoặc
dependency ngoài mới. Dùng các test `driving.test_trip_api` và `driving` để kiểm tra.
