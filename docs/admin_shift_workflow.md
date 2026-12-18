# Quản lý phiên lái và vi phạm theo ca

> Ca hiện có chuyến thực tế (`trip_id`) nối các lượt lái. Giờ cuối trên lịch là
> dự kiến; tài xế xác nhận `TRIP_COMPLETED` trên Pi hoặc admin kết thúc ca khi
> không còn phiên đang chạy sẽ hoàn tất chuyến/ca.
> Xem [luồng chuyến và đổi tài xế](trip_api.md).

Giao diện admin dùng liên kết sẵn có `Violation.session → DrivingSession.shift`.
Không sửa dữ liệu hoặc tự ghép phiên vào ca theo ngày/giờ. Không cần migration.

## Trang Vi phạm

- Mặc định **Theo ca**, trạng thái **Chờ xác nhận**. Ca có nhiều vi phạm mức cao
  đang chờ được đưa lên trước, sau đó theo số chờ và thời điểm phát hiện mới nhất.
- Một dòng cho mỗi ca. Ca chung hai tài xế có cùng nhóm; từng vi phạm vẫn thuộc
  tài xế của phiên phát sinh. Phiên chưa gắn ca có dòng riêng theo session ID.
- Bấm **Xem vi phạm** để xem từng ghi nhận của ca, giữ nguyên bộ lọc.
- Chuyển **Từng vi phạm** để tìm trực tiếp sự kiện. Các bộ lọc gồm ngày phát hiện,
  xe, tài xế thực tế, loại vi phạm, mức độ và trạng thái. Tìm kiếm theo tên,
  biển số, mã loại hoặc số ca/vi phạm.
- Mặc định không giới hạn ngày để tránh giấu các việc cũ chưa xử lý. Khoảng ngày
  tính theo giờ Việt Nam, bao gồm hết ngày kết thúc.
- Thẻ số liệu và các tổng ở dòng nhóm tính trong phạm vi bộ lọc ngoài trạng thái;
  trạng thái quyết định nhóm nào được hiển thị. Tổng ghi nhận gồm cả bản từ chối/
  thu hồi; Đã xác nhận chỉ đếm APPROVED. Vi phạm mức cao đang chờ có số riêng.
- Phân trang theo nhóm ca khi xem Theo ca và theo sự kiện khi xem Từng vi phạm,
  mỗi trang 20 mục. Không chia một ca thành nhiều dòng vì số vi phạm lớn.

## Trang Phiên lái

Ca đã kết thúc giải phóng tài xế/xe theo **giờ thực tế** (`closed_at` của admin
hoặc `completed_at` của chuyến), không giữ chỗ đến hết giờ dự kiến. Vì vậy có
thể lên ca tiếp theo sau khi ca cũ kết thúc sớm. Ca chưa hoàn tất vẫn kiểm tra
trùng theo khung giờ dự kiến. Khi rút ngắn/kết thúc phân công, hệ thống cũng dùng
giờ thực tế cho các ca đã xong và không cho cắt trước thời điểm thực tế đó.

- Mặc định Theo ca, ca có phiên đang mở được ưu tiên, sau đó theo phiên mới nhất.
- Chỉ có các ca đã ghi nhận phiên thực tế. Lịch chưa có phiên nằm ở Lịch lái.
- Số phiên được đếm riêng, không bị nhân lên theo số vi phạm của phiên.
- Bấm số phiên để xem các phiên thuộc ca; bấm Xem ca để mở bối cảnh đầy đủ.
- Các thẻ Đang lái/Phiên chưa gắn ca mở bộ lọc tương ứng. Phạm vi ca/phiên hoặc
  bộ lọc chưa gắn ca có thông báo và đường dẫn để bỏ giới hạn.
- Khoảng ngày ở trang này lọc theo thời điểm **bắt đầu phiên**.
- Chi tiết phiên `/sessions/<id>/` cho admin xem tài xế, xe, thời gian, ca liên
  quan và đường dẫn đến hàng chờ vi phạm của chính phiên đó.

## Chi tiết ca và duyệt vi phạm

- Admin có mục **Kết thúc ca lái**: nhập lý do rồi xác nhận. Chỉ được bấm khi
  không có session STARTED của cả hai tài xế. Server kiểm tra lại lúc gửi,
  đồng thời hoàn tất trip nếu có và lưu người thực hiện/thời điểm/lý do.
  Không đóng hộ session đang chạy. Phiên, vi phạm và lịch sử được giữ nguyên.

- Chi tiết ca có số phiên thực tế, số vi phạm chờ (kèm mức cao), đã xác nhận và
  bảng phiên với tài xế thực tế. Ca có hơn 20 phiên có link đến danh sách đầy đủ.
- Bấm Vi phạm toàn ca hoặc vi phạm đang chờ để xử lý trong đúng phạm vi.
- Chi tiết vi phạm có liên kết đến ca/phiên, Quay lại danh sách giữ bộ lọc và
  Chờ xác nhận tiếp theo trong cùng phạm vi lọc. Duyệt xong có thể chuyển tiếp.
- Vi phạm vẫn được duyệt riêng, dùng kiểm tra phiên bản, bằng chứng và nhật ký
  xử lý hiện có. Không thêm thao tác duyệt hàng loạt.
- Quyền tài xế và giao diện danh sách của tài xế giữ như hiện tại. Trang chi
  tiết phiên mới chỉ dành cho admin; kỹ thuật không được vào phân hệ này.

## Kiểm chứng

```sh
python manage.py test driving violations frontend firmware_ota --settings=config.test_settings
```

Kiểm thử gồm ca hai tài xế, phiên chưa gắn ca trùng giờ với lịch, đếm không trùng,
lọc ngày và tài xế thực tế, phân trang theo nhóm/sự kiện, giữ bộ lọc khi duyệt,
từ chối URL quay lại bên ngoài, phân quyền và số truy vấn không tăng theo số nhóm.
