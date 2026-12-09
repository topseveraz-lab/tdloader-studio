---
title: TDLoader Studio
emoji: 🎬
colorFrom: indigo
colorTo: pink
sdk: docker
app_port: 7860
pinned: false
---

# TikTok & Douyin Media Studio (TDLoader Pro)

Công cụ tải **Video (không logo/watermark)**, **Bộ sưu tập ảnh (Photo Slides)**, và **Live Photo (Ảnh động 实况照片)** từ **TikTok** và **Douyin (抖音)** với giao diện Web trực quan, hiện đại và tốc độ cao.

---

## 🌟 Tính năng nổi bật

1. **Tải Video không logo (No Watermark HD)**:
   - Tự động phát hiện và tải video chất lượng gốc không dính logo từ TikTok và Douyin.
   - Trình phát video tích hợp sẵn để xem thử trước khi tải.

2. **Tải Bộ ảnh / Slide Album (图集)**:
   - Tải trọn bộ tất cả các ảnh trong album ảnh dạng slide của TikTok và Douyin.
   - Hỗ trợ tải từng ảnh riêng lẻ hoặc đóng gói toàn bộ vào 1 file **ZIP**.

3. **Hỗ trợ đặc biệt cho Live Photo (实况照片 / 动态照片)**:
   - Phát hiện chính xác các bài đăng dạng Live Photo trên Douyin.
   - Tải cả **Ảnh tĩnh HD (JPG)** và **Video chuyển động ngắn (MP4)** cho từng tấm ảnh.
   - Nút **"Phát Live"** ngay trên giao diện web để trải nghiệm chuyển động và âm thanh như trên điện thoại.

4. **Tải Nhạc nền / Âm thanh gốc (MP3)**:
   - Trích xuất file âm thanh gốc chất lượng cao cho bất kỳ video hoặc bài đăng nào.

5. **Lưu trữ tiện lợi**:
   - Tải trực tiếp về trình duyệt web.
   - Nút **"Lưu vào thư mục máy tính"**: Tự động tải và phân loại vào thư mục `downloads/` ngay trong máy tính.
   - Nút **"Mở thư mục tải về"**: Mở ngay thư mục lưu trữ trong Windows Explorer.

6. **Thông minh & Dễ dùng**:
   - Hỗ trợ dán bất kỳ dạng liên kết nào: link rút gọn (`vt.tiktok.com`, `v.douyin.com`), link web, hoặc nguyên đoạn văn bản sao chép từ ứng dụng Douyin/TikTok.
   - Nút **"Dán từ Clipboard"** tiện lợi.
   - Lưu trữ lịch sử tải về để xem lại khi cần.

---

## 🚀 Hướng dẫn khởi động nhanh

### Cách 1: Sử dụng file nhấp đúp (Khuyên dùng)
- Nhấp đúp chuột vào file **`run.bat`** (hoặc **`chay_cong_cu.bat`**).
- Trình duyệt web sẽ tự động mở địa chỉ: `http://127.0.0.1:8000`.

### Cách 2: Khởi động bằng dòng lệnh Terminal / PowerShell
Mở PowerShell tại thư mục này và chạy:
```bash
python app.py
```
Sau đó mở trình duyệt và truy cập `http://localhost:8000`.

---

## 📁 Cấu trúc thư mục

```
c:\Tools\tải video\
├── app.py                   # Máy chủ web backend (FastAPI)
├── extractor_manager.py     # Bộ xử lý bóc tách link TikTok & Douyin
├── run.bat                  # File khởi động nhanh 1-click
├── chay_cong_cu.bat         # File khởi động nhanh (tên tiếng Việt)
├── static/
│   ├── index.html           # Giao diện người dùng
│   ├── css/style.css        # Giao diện Glassmorphism & Cyberpunk hiện đại
│   └── js/app.js            # Xử lý tương tác, phát Live Photo & tải file
├── downloads/               # Thư mục lưu trữ media tự động
├── core_engine/             # Động cơ phân tích & giải mã chữ ký Douyin / TikTok
└── README.md                # Tài liệu hướng dẫn
```

---

## 💡 Lưu ý khi sử dụng
- Nếu dán liên kết từ Douyin mà ứng dụng sao chép kèm cả đoạn văn bản tiếng Trung (ví dụ: `7.20 复制打开抖音... https://v.douyin.com/xxx/`), bạn chỉ cần dán nguyên đoạn văn bản đó vào ô nhập, hệ thống sẽ tự động lọc ra đường link chính xác!
