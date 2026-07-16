# 🪟 Hướng dẫn cài & chạy dự án trên Windows

> **Dành cho người cài giúp:** Chủ máy muốn chạy tool "Remake Video Trung → Việt" (tải video Douyin → dịch/lồng tiếng → xuất video TikTok). Làm lần lượt các bước dưới. Mỗi bước có cách kiểm tra "đã xong chưa". Nếu kẹt ở đâu, xem mục **Xử lý lỗi** cuối file.

---

## 0. Tóm tắt (cần cài 4 thứ)

| # | Thứ cần cài | Vì sao |
|---|---|---|
| 1 | **Python 3.10 – 3.12** | Chạy code |
| 2 | **FFmpeg** (có NVENC) | Ghép/xuất video, encode GPU |
| 3 | **Thư viện Python** (`pip install`) | OCR, dịch, giọng nói... |
| 4 | **GROQ_API_KEY** | Dịch bằng AI + viết caption SEO |

Cài xong → double-click **`gui.bat`** → mở trình duyệt vào **http://127.0.0.1:7860**

---

## 1. Cài Python 3.10–3.12

1. Tải tại: https://www.python.org/downloads/  (chọn bản **3.12.x**, KHÔNG chọn 3.13 vì vài thư viện chưa hỗ trợ).
2. Chạy file cài. **QUAN TRỌNG:** ở màn hình đầu tiên **tick ô ☑ "Add python.exe to PATH"** rồi mới bấm *Install Now*.
3. **Kiểm tra:** mở **Command Prompt** (gõ `cmd` ở Start), gõ:
   ```
   python --version
   ```
   Phải hiện `Python 3.12.x`. Nếu báo *'python' is not recognized* → cài lại và nhớ tick "Add to PATH".

---

## 2. Cài FFmpeg (bắt buộc — hay thiếu nhất)

1. Tải bản build sẵn: https://www.gyan.dev/ffmpeg/builds/ → mục **release builds** → tải **`ffmpeg-release-full.7z`**
   (hoặc https://github.com/BtBN/FFmpeg-Builds/releases → bản `ffmpeg-master-latest-win64-gpl.zip`).
2. Giải nén ra, ví dụ: `C:\ffmpeg\` (bên trong có thư mục `bin` chứa `ffmpeg.exe`, `ffprobe.exe`).
3. **Thêm vào PATH:**
   - Bấm Start, gõ **"environment variables"** → mở *"Edit the system environment variables"* → nút **Environment Variables**.
   - Ở khung **System variables** (hoặc User variables), chọn dòng **Path** → **Edit** → **New** → dán `C:\ffmpeg\bin` → OK hết.
4. **Kiểm tra:** mở **cmd MỚI** (phải mở lại để nhận PATH), gõ:
   ```
   ffmpeg -version
   ```
   Phải hiện thông tin phiên bản. Nếu có card NVIDIA, kiểm tra encode GPU:
   ```
   ffmpeg -hide_banner -encoders | findstr nvenc
   ```
   Thấy `h264_nvenc` là ngon (xuất video nhanh bằng GPU).

---

## 3. Cài thư viện Python

Mở **cmd**, đi vào thư mục dự án (nơi chứa file `gui.py`). Ví dụ nếu dự án ở `D:\Tool\Video`:

```
D:
cd D:\Tool\Video
```

Rồi chạy lần lượt (tạo môi trường riêng để không đụng Python hệ thống):

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

- Bước `pip install` tải khá nặng (~2–3 GB vì có `torch`, OCR, tách nhạc). Mạng tốt ~10–20 phút. Cứ để chạy.
- Sau khi `activate` thành công, đầu dòng cmd sẽ có `(.venv)`.

**Kiểm tra:** vẫn trong cmd đó, gõ:
```
python -c "import gradio, yt_dlp, faster_whisper; print('OK')"
```
Hiện `OK` là được.

> 💡 Máy có card NVIDIA và muốn Whisper/Demucs chạy GPU nhanh hơn: sau bước trên cài thêm Torch bản CUDA:
> `pip install torch --index-url https://download.pytorch.org/whl/cu121`
> (Không bắt buộc — thiếu vẫn chạy được bằng CPU, chỉ chậm hơn.)

---

## 4. Đặt GROQ_API_KEY (để dịch bằng AI)

Chủ máy đã có key (dạng `gsk_...`). Nếu chưa có, lấy miễn phí tại: https://console.groq.com/keys

Đặt key vào **biến môi trường User** — mở cmd gõ (thay bằng key thật):

```
setx GROQ_API_KEY "gsk_dán_key_thật_vào_đây"
```

- `setx` lưu vĩnh viễn. **Phải đóng hết cmd cũ và mở cmd MỚI** thì key mới có hiệu lực.
- Tool tự đọc key này (kể cả khi mở bằng gui.bat), không cần sửa code.

**Kiểm tra:** mở cmd MỚI, gõ:
```
echo %GROQ_API_KEY%
```
Phải in ra key. Nếu in ra `%GROQ_API_KEY%` (nguyên chữ) là chưa set được.

> (Tuỳ chọn) Nếu muốn dùng Gemini thay Groq: `setx GEMINI_API_KEY "..."`. Chỉ cần 1 trong 2.

---

## 5. Cookies cho Douyin (để tải được video)

Douyin thường chặn nếu không có cookie đăng nhập.

1. Vào trình duyệt đã đăng nhập **douyin.com**.
2. Cài tiện ích xuất cookie (VD **"Get cookies.txt LOCALLY"** trên Chrome/Edge).
3. Xuất ra file **`cookies.txt`** (định dạng Netscape) và **để ngay trong thư mục dự án** (cùng chỗ với `gui.py`).

Tool tự tìm `cookies.txt` ở thư mục gốc. Không có file này thì nhiều link Douyin sẽ tải lỗi.

---

## 6. CHẠY DỰ ÁN ▶️

Cách 1 (dễ nhất): **double-click file `gui.bat`** trong thư mục dự án.

Cách 2 (bằng cmd — để thấy log lỗi nếu có):
```
cd <thư mục dự án>
.venv\Scripts\activate
python gui.py
```

- Cửa sổ sẽ hiện dòng: `Running on local URL: http://127.0.0.1:7860`
- Mở trình duyệt vào **http://127.0.0.1:7860** → giao diện tool hiện ra.
- **Muốn tắt tool:** đóng cửa sổ cmd (hoặc bấm `Ctrl + C` trong đó).

### Dùng nhanh
- **Tab "Remake"**: dán link Douyin → chọn giọng đọc → bấm chạy → tải/dịch/lồng tiếng/xuất.
- **Tab "🛒 Affiliate"**: dán link → điền **Tên shop** (VD `LAH Official`) + **ℹ️ Thông tin sản phẩm** (chữ vàng giữa khung) → bấm tạo. Đã bật sẵn *Giữ nguyên gốc* + *lật ngược video*.
- Video kết quả nằm ở thư mục **`output\`** trong dự án.

---

## 7. Xử lý lỗi thường gặp

| Triệu chứng | Nguyên nhân & cách sửa |
|---|---|
| `'python' is not recognized` | Chưa tick "Add to PATH" khi cài Python → cài lại. |
| `'ffmpeg' is not recognized` hoặc lỗi khi xuất video | Chưa thêm `C:\ffmpeg\bin` vào PATH, hoặc chưa mở cmd mới. Xem lại **Bước 2**. |
| `pip install` lỗi giữa chừng | Chạy lại đúng lệnh đó (nó tải tiếp). Mạng yếu thì thử lại. Đảm bảo đã `activate` (.venv). |
| Tool báo **"Chua co GROQ_API_KEY"** | Chưa set key hoặc chưa mở cmd/tool mới sau khi `setx`. Xem **Bước 4**, đóng hết mở lại. |
| Tải Douyin lỗi / "video unavailable" | Thiếu `cookies.txt` hoặc cookie hết hạn → xuất lại cookie mới. Xem **Bước 5**. |
| Xuất video KHÔNG dùng GPU (chậm) | FFmpeg không có NVENC → tải đúng bản "full/gpl" ở **Bước 2**. Không có card NVIDIA thì vẫn chạy bằng CPU. |
| Font phụ đề lỗi/ô vuông | Windows có sẵn Arial nên thường ổn. Nếu thiếu tiếng Việt, tool tự dùng font hệ thống. |
| Port 7860 bận | Đang có bản tool khác chạy → tắt cửa sổ cmd cũ, hoặc sửa cổng trong `gui.py`. |

---

## 8. Ghi chú kỹ thuật (cho người rành)

- Entry point: `gui.py` (giao diện Gradio). Lõi xử lý: `remake.py`. OCR đọc phụ đề Trung: `ocr_sub.py`.
- Key đọc từ **User environment** qua winreg (`gui.py::_load_user_keys`) → dùng `setx` là chuẩn.
- Font tự dò `C:\Windows\Fonts` trên Windows (`remake.py::_find_font`).
- Cookie: `cookies.txt` ở thư mục gốc, hoặc đặt biến `YTDLP_COOKIES` trỏ tới file khác.
- `.venv` cũ trên máy Windows (nếu còn) có thể dùng lại; nếu lỗi thì xoá thư mục `.venv` và làm lại **Bước 3**.
- Model dịch mặc định: Groq `openai/gpt-oss-120b` (đổi bằng biến `GROQ_MODEL` nếu muốn).

---

**Xong!** Cài đủ mục 1–5, chạy mục 6 là dùng được. Chúc thuận lợi 🎬
