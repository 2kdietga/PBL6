# Livecam WebSocket cho đồ án

Pi gửi JPEG binary qua WSS đến web; web chuyển ảnh cho admin đang xem. Mặc định
640 px chiều ngang, JPEG quality 65, 10 FPS; tối đa 15 FPS và 512 KiB/frame.
Không lưu video/ảnh vào database hay Cloudinary. Khi không có người xem, Pi chỉ
gửi heartbeat mỗi 20 giây. Không dùng ACK cho từng frame ở cả hai chặng.
Server chỉ giữ frame mới nhất và gửi tối đa 15 FPS; nếu đang gửi chậm thì các
frame đến sau ghi đè nhau, lần gửi tiếp theo lấy frame mới nhất. Trình duyệt
giải mã một ảnh mỗi lần và chỉ giữ ảnh chờ mới nhất, bỏ các ảnh chờ cũ.
WebSocket/TCP vẫn có bộ đệm truyền tải riêng; cơ chế này bỏ hàng đợi frame ở
tầng ứng dụng, không loại bỏ mọi độ trễ khi mạng nghẽn.

Khi cập nhật phiên bản không ACK, deploy lại web và thay module
`livecam_client.py` trên Pi, rồi khởi động lại chương trình Pi.

## Deploy commit mới trên Render

1. Commit và push thay đổi lên branch mà Render đang theo dõi.
2. Giữ **Build Command:** `bash build.sh`, **Start Command:** `bash start.sh`.
   Nếu dashboard đang ghi lệnh `gunicorn ...`, đổi thành `bash start.sh`.
3. Giữ các biến môi trường hiện có (`DATABASE_URL`, Django, MQTT, Cloudinary...).
   Livecam không yêu cầu biến mới trên Render, Redis, port hay service mới.
4. Chọn **Manual Deploy → Deploy latest commit** nếu Auto Deploy chưa bật.
   Build tự cài Channels/Uvicorn; web chạy Uvicorn ASGI thay Gunicorn WSGI.
   Worker MQTT và face worker vẫn được `run_services.py` quản lý.
5. Trong Logs, kiểm tra `Uvicorn running on http://0.0.0.0:...` và không có lỗi
   import. Đăng nhập admin → Thiết bị → chọn thiết bị → Trạng thái → Xem trực tiếp.
6. Chạy client trên Pi như bên dưới. Mở xem, dừng xem, mở lại; thử tắt mạng Pi
   rồi kết nối lại để kiểm tra tự phục hồi. Kiểm tra cả CSS và ảnh static sau deploy.

**Bắt buộc một instance, một Uvicorn worker.** Relay dùng RAM chung của process,
không hoạt động nếu chạy nhiều worker/instance. Không có migration database mới.
Deploy/restart sẽ ngắt camera tạm thời, hai đầu tự kết nối lại.

## Chạy thử Pi với USB camera

Chép `examples/raspberry_pi/livecam_client.py` sang Pi. Trong môi trường Python
của Pi cài:

```bash
python -m pip install 'websockets>=14,<17' python-dotenv opencv-python-headless
```

Nếu OpenCV đã được cài qua hệ điều hành/Pi image thì dùng bản đó, không cần cài
thêm một bản bằng pip. Tạo `.env` cùng thư mục chạy (không commit khóa thật):

```dotenv
WEB_SERVER_URL=https://TEN-SERVICE.onrender.com
DEVICE_CODE=R01
DEVICE_API_KEY=KHOA_API_CUA_THIET_BI
LIVECAM_FPS=10
```

`DEVICE_CODE` phải trùng mã trong web; dùng khóa API đã cấp ở màn hình thiết bị.
Khóa được gửi trong Authorization header, không nằm trong URL.

```bash
python livecam_client.py --camera 0
```

Chỉ chạy một client livecam cho mỗi thiết bị. Chế độ standalone mở camera để
đọc thử; không chạy đồng thời với AI nếu cả hai cùng chiếm camera.
Với CSI camera/Picamera2, chia sẻ frame từ chương trình AI như ví dụ tiếp theo.

## Tích hợp vào vòng lặp AI đang đọc camera

Không mở thêm `VideoCapture`. Chép module vào project Pi, dùng frame BGR hiện có:

```python
from dotenv import load_dotenv
from livecam_client import LiveCamClient

load_dotenv()
livecam = LiveCamClient.from_env()
livecam.start()
try:
    while True:
        ok, frame = camera.read()  # camera AI đã mở
        if not ok:
            break
        # ... xử lý AI ...
        livecam.publish(frame)  # ảnh BGR, có thể dùng ảnh đã vẽ kết quả AI
finally:
    livecam.close()
```

Nếu dùng Picamera2, chuyển frame về BGR theo cấu hình pixel format đang dùng.
`publish()` không gửi mạng trên luồng AI; chỉ nén JPEG khi có người xem.

## Chạy web local

```bash
python -m pip install -r requirements.txt
python -m uvicorn config.asgi:application --host 0.0.0.0 --port 8000
```

Dùng `WEB_SERVER_URL=http://IP-MAY-CHAY-WEB:8000` cho Pi, thêm IP đó vào
`DJANGO_ALLOWED_HOSTS`. `manage.py runserver` mặc định của dự án không phục vụ
WebSocket. Muốn chạy cả MQTT/face worker như Render, dùng `python run_services.py`.
Để kiểm tra với SQLite tách biệt: `python manage.py test device_control --settings=config.test_settings`.

## Giữ kết nối và hạn mức

Heartbeat Pi → Render mỗi 20 giây tạo inbound WebSocket message ngay cả khi
không xem, giúp tránh ngủ do 15 phút không có hoạt động. Pi phải đang chạy và có
mạng; nếu Pi tắt thì service vẫn có thể ngủ. Đây không phải cam kết uptime:
Render có thể restart và vẫn áp dụng hạn mức giờ/băng thông miễn phí.

Video chỉ truyền khi admin bật xem, dừng khi bấm Dừng xem, ẩn tab, đổi tab nội
dung hoặc rời trang. Nếu chưa thấy ảnh, kiểm tra client Pi, mã/khóa API, camera,
và lệnh ASGI trên Render. Khi Pi bị từ chối handshake (HTTP 403), kiểm tra khóa
không hợp lệ hoặc đang chạy trùng client cho cùng một thiết bị.

Tham khảo: https://render.com/docs/free và https://render.com/docs/websocket.
