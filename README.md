# PhamHoangLochentaigay

Website viết và đọc truyện: FastAPI + PostgreSQL (Supabase) + Supabase Storage, triển khai Render.

## Tính năng
- Độc giả xem truyện đã đăng và đọc chương, không cần tài khoản.
- Chỉ tài khoản quản trị được thêm/sửa/xóa truyện và chương.
- Ảnh bìa lưu trên Supabase Storage, nội dung lưu trong PostgreSQL.
- Tìm truyện, giao diện sáng/tối, hỗ trợ điện thoại.

## 1. Tạo Supabase
1. Tạo project mới tại https://supabase.com/
2. Vào **Project Settings > Database > Connection string**.
3. Chọn **Session pooler**, sao chép URI. Điền mật khẩu database thật vào URI. Nếu có ký tự đặc biệt trong mật khẩu, cần URL-encode.
4. Vào **Project Settings > API** lấy Project URL và `service_role` key. Giữ kín `service_role` key.
5. Vào **Storage > New bucket**, tạo bucket tên `story-covers`, bật **Public bucket**.
6. Ứng dụng sẽ tự tạo bảng `stories` và `chapters` khi khởi động.

## 2. Đưa mã nguồn lên GitHub
1. Giải nén ZIP.
2. Tạo repository mới trên GitHub, ví dụ `PhamHoangLochentaigay`.
3. Upload toàn bộ file trong thư mục dự án lên repository (không upload file `.env` nếu có).

## 3. Deploy Render
1. Mở https://render.com/ và đăng nhập bằng GitHub.
2. Chọn **New > Web Service**, kết nối repository.
3. Build command: `pip install -r requirements.txt`
4. Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
5. Thêm Environment Variables:
   - `DATABASE_URL`: URI Session pooler của Supabase.
   - `SUPABASE_URL`: Project URL.
   - `SUPABASE_SERVICE_ROLE_KEY`: service_role key.
   - `SUPABASE_STORAGE_BUCKET`: `story-covers`
   - `ADMIN_USERNAME`: tên đăng nhập quản trị bạn tự chọn.
   - `ADMIN_PASSWORD`: mật khẩu mạnh, riêng biệt.
   - `SECRET_KEY`: chuỗi ngẫu nhiên dài tối thiểu 32 ký tự.
6. Chọn Deploy. Chờ build và deploy thành công.

## 4. Truy cập
- Website công khai: URL Render cấp, dạng `https://ten-dich-vu.onrender.com`
- Đăng nhập quản trị: thêm `/login` vào cuối URL.
- Không chia sẻ `ADMIN_PASSWORD`, `SECRET_KEY` hoặc `SUPABASE_SERVICE_ROLE_KEY`.

## 5. Tên miền riêng .net
Tên miền `phamhoanglochentaigay.net` phải được đăng ký nếu còn trống và thường mất phí hằng năm. Sau khi mua, thêm domain trong Render và cấu hình DNS theo hướng dẫn Render. Chưa thể đảm bảo tên miền còn khả dụng.

## Lưu ý quan trọng
- Gói hosting miễn phí có thể ngủ khi không có truy cập; lần mở đầu sau thời gian ngủ có thể chậm.
- Dữ liệu truyện nằm ở Supabase, không nằm trên ổ cứng máy tính.
- Sao lưu database định kỳ. Không đưa khóa bí mật lên GitHub.
- Bản đầu này dùng nội dung chương dạng văn bản thuần; xuống dòng được giữ nguyên.
