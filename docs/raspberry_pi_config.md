# Raspberry Pi nhận cấu hình AI từ SaveLife

Khi admin bấm **Lưu cấu hình** hoặc **Khôi phục mặc định**, Django tạo một phiên bản mới cho thiết bị và gửi toàn bộ bộ thông số qua MQTT. Pi kiểm tra, cập nhật runtime AI và trả kết quả về server. **Khôi phục mặc định** dùng cùng luồng với một lần lưu thông thường.

## Kết nối và topic

Pi dùng MQTT qua TLS (cổng `8883`), với tài khoản MQTT và client ID riêng của thiết bị. Dùng đúng mã thiết bị đã đăng ký trên web. Ví dụ, nếu mã là `R01`:

| Việc Pi làm | Topic | Cách gửi |
| --- | --- | --- |
| Subscribe sau mỗi lần kết nối | `savelife/R01/config/desired` | Subscribe QoS 1. Server publish QoS 1, retained để Pi nhận bản mới nhất khi kết nối lại. |
| Báo kết quả áp dụng | `savelife/R01/config/reported` | Pi publish JSON với QoS 1, `retain=false`. |

Mỗi Pi chỉ subscribe và publish trên topic của chính nó. Thay `R01` bằng mã thiết bị thực tế trong cả topic và JSON.

## JSON server gửi

```json
{
  "device_id": "R01",
  "config_version": 4,
  "parameters": {
    "drowsiness_seconds": 2,
    "head_enter_deg": 13,
    "yaw_enter_deg": 35,
    "look_away_seconds": 2,
    "yawn_seconds": 2,
    "audio_repeat_seconds": 60
  }
}
```

Ví dụ trên chứa đầy đủ bộ mặc định. Khi admin tùy chỉnh, các giá trị có thể thay đổi trong phạm vi sau.

| Khóa | Ý nghĩa | Mặc định | Phạm vi, gồm cả hai đầu |
| --- | --- | ---: | ---: |
| `drowsiness_seconds` | Thời gian nhắm mắt liên tục để xác nhận buồn ngủ | 2 giây | 0,5–10 giây |
| `head_enter_deg` | Góc bắt đầu phát hiện cúi đầu (`HEAD_NOD`) | 13° | 11–15° |
| `yaw_enter_deg` | Góc bắt đầu phát hiện quay đầu trái/phải | 35° | 15–45° |
| `look_away_seconds` | Thời gian quay đầu liên tục để xác nhận mất tập trung | 2 giây | 0,5–15 giây |
| `yawn_seconds` | Thời gian ngáp để xác nhận vi phạm | 2 giây | 0,5–10 giây |
| `audio_repeat_seconds` | Khoảng thời gian giữa các lần lặp lại cảnh báo | 60 giây | 5–300 giây |

## Quy tắc xử lý trên Pi

1. Kiểm tra JSON có đúng ba trường cấp ngoài. `device_id` phải khớp mã Pi và topic. `config_version` là số nguyên từ `1` đến `2147483647`.
2. Kiểm tra `parameters` có đủ đúng sáu khóa trong bảng. Giá trị phải là số JSON hữu hạn trong phạm vi. Từ chối chuỗi số, boolean, `null`, `NaN`, vô cực và khóa lạ. Với hysteresis, từng góc bắt đầu phát hiện phải lớn hơn góc kết thúc tương ứng đã cố định trong AI trên Pi.
3. Bỏ qua phiên bản thấp hơn phiên bản đã áp dụng. Nếu gặp lại cùng phiên bản và cùng giá trị, chỉ gửi lại `applied` khi AI đang thực sự dùng bộ đó. Nếu cùng phiên bản nhưng giá trị khác, từ chối. MQTT QoS 1 có thể giao lại thông điệp.
4. Đưa cả bộ đã kiểm tra vào runtime tại ranh giới xử lý frame. Cập nhật các ngưỡng, bộ đếm và thời gian cảnh báo được cache trong tiến trình AI. Việc nhận JSON, ghi file hoặc nhận PUBACK từ broker chưa đủ để xác nhận áp dụng.
5. Sau khi runtime xác nhận dùng bộ mới, lưu phiên bản và các giá trị đã áp dụng vào file cục bộ, chẳng hạn `applied_config.json`. Ghi bằng file tạm rồi thay thế nguyên tử. Ghi log và gửi `applied`. Khi mất mạng hoặc khởi động lại, Pi có thể nạp lại bộ hợp lệ đã lưu.
6. Nếu kiểm tra hoặc áp dụng thất bại, giữ nguyên bộ đang chạy. Ghi log gồm mã thiết bị, phiên bản, kết quả và lý do. Gửi `rejected` kèm lý do nếu xác định được đúng thiết bị và phiên bản của yêu cầu. Với JSON hỏng hoặc sai danh tính, bỏ thông điệp và ghi log cục bộ.

EAR threshold, Adaptive Baseline, Median, EMA, confidence model, preprocessing, góc kết thúc hysteresis và các tham số AI nội bộ vẫn do Pi quản lý cố định. Agent chỉ chuyển sáu trường trong bảng cho runtime.

## JSON Pi trả về

Sau khi runtime xác nhận áp dụng, publish lên `savelife/R01/config/reported`:

```json
{
  "device_id": "R01",
  "config_version": 4,
  "result": "applied"
}
```

Nếu Pi từ chối, trả về phiên bản vừa bị từ chối. Ví dụ:

```json
{
  "device_id": "R01",
  "config_version": 5,
  "result": "rejected",
  "reason": "head_enter_deg phải lớn hơn góc kết thúc hysteresis trên Pi"
}
```

Server đối chiếu kết quả với mã thiết bị và phiên bản đang chờ. Báo cáo đến muộn cho phiên bản trước sẽ bị bỏ qua. Heartbeat tiếp tục báo `config_version` mà runtime đang dùng. Ví dụ nếu Pi từ chối v5 và giữ v4, heartbeat vẫn báo v4.

## Kiểm tra khi tích hợp

- Lưu một giá trị hợp lệ trên web. Xác nhận giá trị chạy thực tế đã đổi trên Pi và web hiện **Đã áp dụng**.
- Gửi lại cùng thông điệp. Pi báo lại kết quả cho cùng phiên bản mà không áp dụng thêm lần nữa.
- Kiểm tra cấu hình sai phạm vi, có khóa lạ hoặc vi phạm hysteresis. Pi giữ bộ trước và báo `rejected`.
- Ngắt mạng Pi, bấm **Khôi phục mặc định**, rồi kết nối lại. Pi nhận phiên bản retained mới, áp dụng đủ sáu giá trị mặc định và báo lại đúng phiên bản.
- Khi chuyển từ định dạng cũ, cập nhật agent Pi trước. Sau đó lưu bộ sáu thông số trên web để tạo bản retained mới thay thế thông điệp cũ.
