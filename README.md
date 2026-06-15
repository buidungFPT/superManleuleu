# Tool Remake Video Trung → Việt

Tự động: tải video (douyin/bilibili/youtube...) → nhận dạng tiếng Trung → dịch sang Việt → **lồng tiếng Việt** → (tùy chọn) giữ nhạc nền gốc → xóa watermark → burn phụ đề Việt → xuất video mới. Hỗ trợ **batch theo cả kênh** và có **giao diện web**.

## Yêu cầu kỹ thuật
- **Python 3.12** và **ffmpeg** (bắt buộc).
- **GPU NVIDIA** (tùy chọn) — có thì Whisper chạy nhanh trên CUDA; không có vẫn chạy trên CPU (chậm hơn).
- **Internet** (bắt buộc) — bước tải video, dịch, lồng tiếng đều cần mạng.
- RAM ~8GB trở lên (nếu dùng giữ nhạc nền/Demucs), dung lượng trống ~3-5GB.

## Cài đặt & chạy lần đầu (máy mới)

> ⚠️ KHÔNG copy thư mục `.venv` từ máy khác sang — nó gắn với từng máy. Hãy dựng lại theo các bước dưới.

Cần mang sang máy mới: các file code (`remake.py`, `gui.py`, `requirements.txt`, `*.bat`, `README.md`). Không cần `.venv`, `work`, `output`.

### Windows
```powershell
# 1) Cài Python 3.12 + ffmpeg (bỏ qua nếu đã có)
winget install Python.Python.3.12
winget install Gyan.FFmpeg

# 2) Trong thư mục dự án: tạo môi trường ảo + cài thư viện
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3) Chạy
.\.venv\Scripts\python.exe gui.py     # giao diện web
```
Lần sau chỉ cần double-click `gui.bat` (web) hoặc `run.bat` (dòng lệnh).

### macOS / Linux
```bash
# Cài Python 3.12 + ffmpeg bằng trình quản lý gói (brew/apt), rồi:
python3.12 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python gui.py
```
> Lưu ý: vài chỗ trong code viết riêng cho Windows (tự tìm ffmpeg của WinGet, nạp DLL CUDA, file `.bat`). Trên Mac/Linux nếu ffmpeg đã nằm trong PATH thì chạy được; phần CUDA tự bỏ qua (chạy CPU). Cần bản tối ưu riêng cho Mac/Linux thì liên hệ.

## Chạy nhiều video qua đêm (CLI — an toàn nhất)

GUI có thể bị hủy job nếu đóng tab/mất kết nối. Để chạy hàng loạt không trông coi, dùng file `chay_qua_dem.bat`:

1. Mở `links.txt`, **dán link vào — mỗi dòng 1 link** (hỗ trợ cả link video lẻ lẫn file có sẵn trên máy). Dòng bắt đầu bằng `;` là ghi chú.
2. (Tùy chọn) Mở `chay_qua_dem.bat`, sửa dòng `set OPTS=...` để chọn tùy chọn áp cho mọi video (mặc định `--unique --auto-hook --trim-silence --seo`).
3. **Double-click `chay_qua_dem.bat`**.

File tự: tắt chế độ ngủ của máy → chạy lần lượt từng video → lưu vào `output\video_1.mp4, video_2.mp4...` → ghi nhật ký vào `log_qua_dem.txt`. Mỗi video xong là lưu ngay (lỡ có lỗi giữa chừng vẫn giữ được cái đã xong).

> Để dùng AI Gemini cho SEO khi chạy qua đêm: đặt biến môi trường **hệ thống** `GEMINI_API_KEY` (Settings → Environment Variables) để nó tồn tại sau khi đăng xuất.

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
| `--auto-gender` | tắt | Tự nhận giọng nam/nữ (theo cao độ) → lồng tiếng nam/nữ tương ứng. |
| `--sub-size` | `12` | Cỡ chữ phụ đề (nhỏ ~10-12, lớn ~18+). |
| `--trim-silence` | tắt | Cắt khoảng lặng đầu video → vào thẳng nội dung. |
| `--hook "..."` | (rỗng) | Chèn chữ hook to ở 3 giây đầu. |
| `--auto-hook` | tắt | Tự sinh câu hook từ nội dung (nếu không nhập `--hook`). |
| `--cta "..."` | (rỗng) | Chèn chữ kêu gọi ở cuối video (vd "Theo dõi xem phần 2"). |
| `--seo` | tắt | Xuất file `output\<name>.txt` gồm title + hook + mô tả + hashtag. |
| `--no-seo-ai` | (AI bật sẵn) | Không dùng Gemini, chỉ dùng bản miễn phí. |
| `--gemini-model` | `gemini-2.5-flash` | Model Gemini muốn dùng. |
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

**Tự nhận giọng nam/nữ chính xác không?** Tool ước lượng cao độ (thuật toán YIN) từng đoạn: trầm → nam, cao → nữ. Chính xác tốt khi giọng rõ ràng. Có **nhạc nền lớn / giọng chồng nhau** thì có thể đoán sai — khi đó nên bật cả `--keep-music` (tách giọng) hoặc tắt auto-gender và chọn 1 giọng cố định.

**Chi phí?** Miễn phí: Whisper (local), Google Translate, edge-tts, Demucs, ffmpeg. Riêng SEO bằng AI Gemini cần API key (có gói free tại aistudio.google.com); không có key thì tool tự dùng bản miễn phí.

## Tăng tương tác / SEO

- **Hook 3 giây đầu:** chèn chữ to giật tít ở đầu video để giữ chân người xem. Nhập tay (`--hook`) hoặc để tool tự sinh (`--auto-hook`).
- **CTA cuối:** chèn lời kêu gọi ở cuối (`--cta "Theo dõi xem phần 2"`).
- **Cắt khoảng lặng đầu** (`--trim-silence`): bỏ vài giây im đầu → vào thẳng nội dung (tăng giữ chân).
- **Gói SEO** (`--seo`): xuất file `.txt` gồm tiêu đề + hook + mô tả + hashtag để copy khi đăng.

### Bật AI Gemini cho title/hashtag hay hơn
Lấy API key miễn phí tại https://aistudio.google.com → đặt biến môi trường rồi chạy:
```powershell
$env:GEMINI_API_KEY = "AIza...your_key..."
.\.venv\Scripts\python.exe remake.py "<link>" --seo --auto-hook --name v1
```
Không đặt key → tool tự dùng bản miễn phí (rút keyword, chất lượng bản nháp).

## Lưu ý quan trọng
- **Chọn nguồn vẫn là việc của bạn** — tool không tự biết video nào hay/đáng làm.
- **Đăng TikTok/Reels & kiếm tiền**: reup nội dung gốc dễ bị bóp view / khó bật monetization. Phần auto-đăng **chưa làm** (rủi ro ban nick) — khuyến nghị đăng tay hoặc qua app lịch đăng.
- Demucs trên nhạc thật (có trống/bass/nhạc cụ) tách rất tốt; với âm thanh đơn giản kết quả nhạc nền có thể nhỏ.
- Douyin đôi khi cần cookie để tải (chống bot). Bilibili/YouTube ổn.
- File trong `work\` xóa được để dọn dung lượng; `output\` là thành phẩm.
