# Tool Remake Video Trung → Việt

Tự động: tải video (douyin/bilibili/youtube...) → nhận dạng tiếng Trung → dịch sang Việt → **lồng tiếng Việt** → (tùy chọn) giữ nhạc nền gốc → xóa watermark → burn phụ đề Việt → xuất video mới. Hỗ trợ **batch theo cả kênh** và có **giao diện web**.

## Yêu cầu (đã cài sẵn trên máy này)
- Python 3.12, ffmpeg
- GPU NVIDIA (tùy chọn) — GTX 1650, Whisper chạy CUDA.
- Các package trong `requirements.txt` (đã cài trong `.venv`).

## 2 cách dùng

### A. Giao diện web (dễ nhất)
```
gui.bat
```
Tự mở trình duyệt. Dán link → chọn tùy chọn → bấm **Chạy**.

### B. Dòng lệnh (CLI)
```powershell
# 1 video
.\.venv\Scripts\python.exe remake.py "https://www.bilibili.com/video/BVxxxx" --name video1

# Giữ nhạc nền + cắt viền xóa watermark + giọng nam
.\.venv\Scripts\python.exe remake.py "<link>" --keep-music --crop 0.06 --voice vi-VN-NamMinhNeural

# Batch: xử lý 5 video mới nhất của 1 KÊNH
.\.venv\Scripts\python.exe remake.py "<link_kênh>" --batch 5 --name kenhA

# File đã tải sẵn trên máy
.\.venv\Scripts\python.exe remake.py "D:\video.mp4" --name video2
```
Hoặc nhanh: `run.bat "<link>" tên_video`

Kết quả: `output\<name>.mp4`. Phụ đề + transcript JSON (sửa tay được): `work\<name>\`.

## Tham số CLI

| Tham số | Mặc định | Ý nghĩa |
|---------|----------|---------|
| `--model` | `medium` | Whisper: `tiny/base/small/medium`. Nhỏ = nhanh, lớn = chính xác. GTX 1650 hợp `small`/`medium`. |
| `--voice` | `vi-VN-HoaiMyNeural` (nữ) | Giọng Việt. Nam: `vi-VN-NamMinhNeural`. (edge-tts chỉ có 2 giọng VN) |
| `--rate` | `+0%` | Tốc độ giọng đọc, vd `+15%`, `-10%`. |
| `--pitch` | `+0Hz` | Cao độ giọng, vd `+20Hz` (bổng), `-30Hz` (trầm). |
| `--aspect` | (rỗng) | Tỉ lệ khung: `9:16` (dọc), `16:9` (ngang), `1:1` (vuông). |
| `--quality` | `0` | Độ nét (cạnh ngắn px): `720`, `1080`, `1440` (2K), `2160` (4K). |
| `--no-sub` | tắt | Không burn phụ đề. |
| `--keep-music` | tắt | Giữ nhạc nền gốc (tách giọng bằng Demucs). Chậm hơn. |
| `--music-vol` | `0.55` | Âm lượng nhạc nền khi trộn (0–1). |
| `--crop` | `0` | Cắt viền mỗi cạnh để xóa watermark, vd `0.06` = 6%. Đồng thời giúp "khác bản gốc" → đỡ bị bóp view. |
| `--delogo` | (rỗng) | Xóa logo cố định tại vị trí pixel `x:y:w:h`. |
| `--batch` | `0` | Coi link là KÊNH, xử lý N video mới nhất. |
| `--name` | `output` | Tên file kết quả. |
| `--unique` | tắt | **Gói tối ưu đăng nền tảng** (xem dưới). |
| `--scale` | (rỗng) | Chuẩn khung, vd `1080x1920` (fill, không méo). |
| `--fps` | `0` | Đổi fps, vd `30`. |
| `--grade` | tắt | Chỉnh màu nhẹ + làm nét (đổi pixel). |
| `--mirror` | tắt | Lật ngang (đổi fingerprint mạnh; chữ/số sẽ ngược). |
| `--speed` | `1.0` | Đổi tốc độ, vd `1.04`. |
| `--no-normalize` | (bật sẵn) | Tắt chuẩn hóa âm lượng loudnorm. |

## Tối ưu đăng nền tảng (chống vi phạm + chống bóp view)

Dùng cờ `--unique` (hoặc bật "gói TỐI ƯU" trong giao diện web). Nó tự áp:
`--crop 0.05` + `--scale 1080x1920` + `--fps 30` + `--grade` + `--speed 1.04` + `loudnorm`.

```powershell
.\.venv\Scripts\python.exe remake.py "<link>" --unique --keep-music --name v1
```

**Phải hiểu đúng — 2 cơ chế khác nhau:**
1. **Khớp dấu vân (Content-ID/fingerprint):** các phép biến đổi trên *làm giảm* khớp với bản gốc. Lồng tiếng Việt mới đã là khác biệt audio rất lớn rồi.
2. **Chính sách "nội dung không gốc / reused content":** cái này AI xét **giá trị bạn THÊM**, không xét bạn chỉnh pixel nhiều hay ít. Đây mới là thứ bóp view, và **mẹo kỹ thuật không qua được nó** — phải có biến đổi thật.

→ Tool lo phần (1) + chất lượng sản xuất. Phần (2) và lượng view do **cách bạn làm nội dung** quyết định (mục dưới).

## Làm sao thật sự ít bị bóp & nhiều view
- **Thêm giá trị thật:** giữ nhạc nền, lồng giọng tự nhiên, **cắt lại / ghép nhiều clip**, thêm câu mở đầu (hook) của riêng bạn, bình luận/insight.
- **3 giây đầu là sống còn:** mở bằng câu giật, câu hỏi, hoặc cảnh cao trào — đừng để intro dài.
- **Caption + hashtag gốc tiếng Việt**, đúng chủ đề; đừng để watermark/chữ Trung sót lại.
- **Đăng đều, chọn 1 ngách**, dùng nhạc/trend đang lên, có lời kêu gọi (CTA: theo dõi/bình luận).
- **Đừng reup hàng loạt y hệt** một nguồn — thuật toán nhận ra "kênh reup" và bóp toàn kênh.

## Câu hỏi thường gặp

**Giới hạn độ dài video?** Không có giới hạn cứng. Whisper xử lý theo đoạn nên không tràn VRAM. Điểm nghẽn là Demucs (giữ nhạc nền) khi video dài — "vùng ngọt" < ~10 phút. Douyin/reels vài chục giây thì thoải mái.

**Xóa watermark thế nào?** 2 cách: `--crop` (cắt viền — hiệu quả với watermark/ID ở rìa, dễ dùng) và `--delogo x:y:w:h` (làm mờ 1 ô cố định — hợp logo đứng yên). Watermark **nhảy vị trí** (douyin) thì 2 cách trên không xóa sạch được; cần công cụ AI inpaint nặng hơn (lama-cleaner) — chưa tích hợp.

**Chi phí?** Miễn phí: Whisper (local), Google Translate, edge-tts, Demucs, ffmpeg.

## Lưu ý quan trọng
- **Chọn nguồn vẫn là việc của bạn** — tool không tự biết video nào hay/đáng làm.
- **Đăng TikTok/Reels & kiếm tiền**: reup nội dung gốc dễ bị bóp view / khó bật monetization. Phần auto-đăng **chưa làm** (rủi ro ban nick) — khuyến nghị đăng tay hoặc qua app lịch đăng.
- Demucs trên nhạc thật (có trống/bass/nhạc cụ) tách rất tốt; với âm thanh đơn giản kết quả nhạc nền có thể nhỏ.
- Douyin đôi khi cần cookie để tải (chống bot). Bilibili/YouTube ổn.
- File trong `work\` xóa được để dọn dung lượng; `output\` là thành phẩm.
