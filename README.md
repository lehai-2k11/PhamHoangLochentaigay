# Thư viện truyện

Website viết và đọc truyện: FastAPI + PostgreSQL (Supabase) + Supabase Storage, triển khai Render.

## Tính năng
- Độc giả nhập tên hiển thị một lần; phiên đọc được lưu trong cookie trình duyệt (1 năm).
- Hồ sơ độc giả: ảnh đại diện mặc định hoặc tự tải ảnh, giới thiệu, thể loại yêu thích.
- Lưu truyện, lưu chương, thích/bỏ thích truyện.
- Bình luận theo truyện/chương và trả lời bình luận; nội dung trả lời dài được thu gọn để bấm xem thêm.
- Khu vực quản trị có thông báo, lịch sử tên độc giả và truyện/chương đã mở.
- Chỉ chủ website được thêm/sửa/xóa truyện và chương.
- Ảnh bìa và ảnh đại diện lưu trong Supabase Storage; dữ liệu lưu PostgreSQL.

## Riêng tư và giới hạn nhận diện
Độc giả không cần tạo mật khẩu. Website lưu tên tự nhập và lịch sử truyện/chương đã mở để chủ website quản lý hoạt động. Tên tự nhập không xác minh danh tính thật; nhiều người có thể dùng cùng một tên. Lịch sử chỉ gắn với cookie của trình duyệt đó. Nếu độc giả xóa cookie, đổi trình duyệt hoặc thiết bị, website có thể xem họ như một độc giả mới. Không thu thập vị trí hay dấu vân tay thiết bị.

## Cập nhật cơ sở dữ liệu
Khi ứng dụng khởi động, `main.py` tự tạo các bảng mới nếu chưa tồn tại; các bảng `stories` và `chapters` cũ được giữ nguyên. Không xóa project Supabase cũ.

## Triển khai Render
Giữ nguyên các biến môi trường hiện có:
- `DATABASE_URL`: URI Session pooler của Supabase.
- `SUPABASE_URL`: Project URL.
- `SUPABASE_SERVICE_ROLE_KEY`: Secret/service role key (chỉ đặt ở Render, không đưa lên GitHub).
- `SUPABASE_STORAGE_BUCKET`: `story-covers`
- `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SECRET_KEY`.

Build command: `pip install -r requirements.txt`

Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`

## Lưu ý
- Bucket `story-covers` phải là Public để hiển thị ảnh bìa và avatar.
- Nếu bucket đang giới hạn kích thước tệp, hãy cho phép ảnh tối đa 5 MB.
- Render miễn phí có thể ngủ khi không có truy cập; lần mở đầu sau thời gian ngủ có thể chậm.
- Sao lưu database định kỳ. Không chia sẻ các khóa bí mật.
