#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
gui.py - Giao dien web (local) cho tool remake video Trung -> Viet.
Chay:  .\.venv\Scripts\python.exe gui.py
Roi mo trinh duyet tai dia chi hien ra (mac dinh http://127.0.0.1:7860).
"""

import asyncio
import io
import threading
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr

# pyrefly: ignore [missing-import]
import gradio as gr

from remake import (Options, process_one, get_channel_videos, _synth, WORK,
                    apply_unique_preset, resolve_scale, DEFAULT_VOICE, MALE_VOICE)

VOICES = [
    ("Nữ - Hoài My (vi-VN-HoaiMyNeural)", DEFAULT_VOICE),
    ("Nam - Nam Minh (vi-VN-NamMinhNeural)", MALE_VOICE),
]

# (nhan hien thi, canh ngan px). 0 = giu nguyen do net goc
QUALITIES = [
    ("Giữ nguyên", 0),
    ("720p (HD)", 720),
    ("1080p (Full HD)", 1080),
    ("1440p (2K)", 1440),
    ("2160p (4K)", 2160),
]


def _preview_voice(voice, rate_pct, pitch_hz):
    """Tao 1 mau giong ngan de nghe thu (ap ca toc do + cao do dang chon)."""
    WORK.mkdir(exist_ok=True)
    out = WORK / "_preview.mp3"
    text = "Xin chào, đây là giọng đọc thử nghiệm cho video của bạn."
    try:
        asyncio.run(_synth(text, voice, out, f"{int(rate_pct):+d}%", f"{int(pitch_hz):+d}Hz"))
        return str(out)
    except Exception:
        return None


def _run(url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
         keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
         grade, mirror, speed, normalize,
         trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
         seo_style="normal", brand="", promo=""):
    """Chay pipeline, gom log lai tra ve cho giao dien."""
    scale = resolve_scale(aspect, int(quality)) if (aspect and int(quality)) else ""
    opts = Options(
        model=model, voice=voice,
        rate=f"{int(rate_pct):+d}%", pitch=f"{int(pitch_hz):+d}Hz",
        auto_gender=auto_gender, sub=sub, sub_size=int(sub_size),
        keep_music=keep_music,
        music_vol=float(music_vol), crop=float(crop), delogo=delogo.strip(),
        scale=scale, fps=int(fps), grade=grade, mirror=mirror,
        speed=float(speed), normalize_audio=normalize,
        trim_silence=trim_silence, hook=hook.strip(), auto_hook=auto_hook,
        cta=cta.strip(), seo=seo, seo_file=seo_file, seo_ai=seo_ai,
        gemini_model=gemini_model.strip(),
        seo_style=seo_style, brand=brand.strip(), promo=promo.strip(),
    )
    if unique:
        apply_unique_preset(opts)
    # Tach nhieu link (moi dong 1 link)
    links = [ln.strip() for ln in url.splitlines() if ln.strip()]

    buf = io.StringIO()
    state = {"video": None, "files": [], "seo": ""}

    def _do(u, nm):
        out = process_one(u, nm, opts)
        if out:
            state["video"] = str(out)
            state["files"].append(str(out))
            txt = WORK / nm / "seo.txt"
            if txt.exists():
                state["seo"] = txt.read_text(encoding="utf-8")

    def worker():
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                if len(links) > 1:
                    for idx, u in enumerate(links, 1):
                        print(f"\n===== VIDEO {idx}/{len(links)} =====")
                        try:
                            _do(u, f"{name}_{idx}")
                        except Exception as e:
                            print(f"  Loi video {idx}: {e}")
                elif int(batch) > 0:
                    urls = get_channel_videos(links[0], int(batch))
                    for idx, u in enumerate(urls, 1):
                        print(f"\n===== VIDEO {idx}/{len(urls)} =====")
                        try:
                            _do(u, f"{name}_{idx}")
                        except Exception as e:
                            print(f"  Loi video {idx}: {e}")
                elif links:
                    _do(links[0], name)
                else:
                    print("Chua nhap link nao.")
        except Exception:
            buf.write("\n" + traceback.format_exc())

    # Chay trong luong nen, vua chay vua day log ra giao dien (tien trinh truc tiep)
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    while t.is_alive():
        # chi cap nhat nhat ky trong khi chay (video/seo ra o cuoi)
        yield gr.update(), gr.update(), gr.update(), buf.getvalue()
        time.sleep(0.7)
    t.join()
    # (video xem truoc, danh sach file tai, goi SEO, nhat ky)
    yield state["video"], state["files"], state["seo"], buf.getvalue()


with gr.Blocks(title="Remake Video Trung -> Viet") as demo:
    gr.Markdown("# 🎬 Remake Video Trung → Việt")

    with gr.Tabs():
        # =================== TAB 1: REMAKE THUONG ===================
        with gr.Tab("🎬 Remake thường"):
          with gr.Row():
            with gr.Column(scale=1):
                url = gr.Textbox(label="Link video / file / link kênh (DÁN NHIỀU LINK — mỗi dòng 1 link)",
                                 placeholder="https://www.bilibili.com/video/BV...\nhttps://www.douyin.com/video/...\n(mỗi dòng 1 link để chạy lần lượt)",
                                 lines=3)
                name = gr.Textbox(label="Tên file kết quả", value="video1")
                with gr.Row():
                    model = gr.Dropdown(["tiny", "base", "small", "medium"], value="medium", label="Độ chính xác (Whisper)")
                    voice = gr.Dropdown(choices=VOICES, value=DEFAULT_VOICE, label="Giọng đọc")
                with gr.Row():
                    rate_pct = gr.Slider(-50, 50, value=0, step=5, label="Tốc độ giọng đọc (%)")
                    pitch_hz = gr.Slider(-50, 50, value=0, step=5, label="Cao độ giọng (Hz: âm = trầm, dương = bổng)")
                with gr.Row():
                    preview_btn = gr.Button("🔊 Nghe thử giọng")
                    preview_audio = gr.Audio(label="Mẫu giọng", interactive=False)
                auto_gender = gr.Checkbox(value=False, label="Tự nhận giọng nam/nữ → lồng tiếng tương ứng (theo cao độ)")
                with gr.Row():
                    sub = gr.Checkbox(value=True, label="Burn phụ đề Việt")
                    sub_size = gr.Slider(8, 28, value=12, step=1, label="Cỡ chữ phụ đề (nhỏ ~ 10-12)")
                keep_music = gr.Checkbox(value=False, label="Giữ nhạc nền gốc (Demucs, lâu hơn)")
                music_vol = gr.Slider(0.0, 1.0, value=0.55, step=0.05, label="Âm lượng nhạc nền")
                with gr.Row():
                    crop = gr.Slider(0.0, 0.2, value=0.0, step=0.01, label="Cắt viền xóa watermark (0 = tắt)")
                    delogo = gr.Textbox(label="Xóa logo cố định x:y:w:h (nhiều ô cách bằng ;)", value="")
                batch = gr.Number(value=0, precision=0, label="Batch: số video mới nhất nếu link là KÊNH (0 = 1 video)")

                with gr.Accordion("📐 Khung hình & độ nét", open=True):
                    with gr.Row():
                        aspect = gr.Dropdown(["", "9:16", "16:9", "1:1"], value="9:16",
                                             label="Tỉ lệ khung (9:16 dọc cho Reels/TikTok, 16:9 ngang, 1:1 vuông)")
                        quality = gr.Dropdown(choices=QUALITIES, value=1080, label="Độ nét")
                    gr.Markdown("*Lưu ý: nâng lên 4K không tạo thêm chi tiết thật nếu video gốc nét thấp — chỉ tăng dung lượng.*")

                with gr.Accordion("⚙️ Tối ưu đăng nền tảng (chống trùng lặp + chuẩn hóa)", open=True):
                    unique = gr.Checkbox(value=True, label="Bật gói TỐI ƯU (khuyên dùng): crop+grade+speed 1.04+fps 30+loudnorm")
                    with gr.Row():
                        fps = gr.Number(value=0, precision=0, label="FPS (0 = giữ nguyên / theo gói)")
                        speed = gr.Slider(0.8, 1.5, value=1.0, step=0.01, label="Tốc độ VIDEO (1.0 = giữ / theo gói)")
                    with gr.Row():
                        grade = gr.Checkbox(value=False, label="Chỉnh màu + làm nét")
                        mirror = gr.Checkbox(value=False, label="Lật ngang (đổi fingerprint mạnh; coi chừng chữ bị ngược)")
                    normalize = gr.Checkbox(value=True, label="Chuẩn hóa âm lượng (loudnorm)")

                with gr.Accordion("🚀 Tăng tương tác / SEO", open=True):
                    trim_silence = gr.Checkbox(value=False, label="Cắt khoảng lặng đầu (vào thẳng nội dung)")
                    with gr.Row():
                        hook = gr.Textbox(label="Hook 3s đầu (chữ to giật tít, để trống nếu không)", value="")
                        auto_hook = gr.Checkbox(value=False, label="Tự sinh hook từ nội dung")
                    cta = gr.Textbox(label="CTA cuối video (vd: Theo dõi xem phần 2 — để trống nếu không)", value="")
                    with gr.Row():
                        seo = gr.Checkbox(value=True, label="Tạo gói SEO (hiện bên phải để copy)")
                        seo_file = gr.Checkbox(value=False, label="Lưu thành file (ngoài hiển thị)")
                    seo_ai = gr.Checkbox(value=True, label="Dùng AI Gemini (cần GEMINI_API_KEY; không có/lỗi key → không tạo)")
                    gemini_model = gr.Textbox(label="Model Gemini (để trống = gemini-2.5-flash)", value="")
                    gr.Markdown("*Chưa có GEMINI_API_KEY thì không tạo SEO. Lấy key tại aistudio.google.com.*")

                run_btn = gr.Button("▶ Chạy", variant="primary")
            with gr.Column(scale=1):
                out_video = gr.Video(label="Xem trước kết quả", interactive=False)
                out_files = gr.Files(label="⬇️ Tải video xuống (bấm vào để lưu về máy)")
                gr.Markdown("*File cũng được lưu sẵn trong thư mục `output\\` của tool.*")
                out_seo = gr.Textbox(label="📋 Gói SEO (copy khi đăng)", lines=8, max_lines=12)
                out_log = gr.Textbox(label="Nhật ký", lines=12, max_lines=12)

        # =================== TAB 2: AFFILIATE ===================
        with gr.Tab("🛒 Affiliate (bán hàng)"):
          gr.Markdown("Tối ưu cho video giới thiệu sản phẩm: caption chốt đơn (AI), gắn thương hiệu, chèn giá, che chữ Trung. *Đã bật sẵn gói tối ưu + hook tự động + CTA giỏ hàng.*")
          with gr.Row():
            with gr.Column(scale=1):
                a_url = gr.Textbox(label="Link video sản phẩm (mỗi dòng 1 link)",
                                   placeholder="https://www.douyin.com/video/...\n(dán nhiều link để chạy lần lượt)", lines=3)
                a_name = gr.Textbox(label="Tên file kết quả", value="sp1")
                a_voice = gr.Dropdown(choices=VOICES, value=DEFAULT_VOICE, label="Giọng đọc")
                with gr.Row():
                    a_preview_btn = gr.Button("🔊 Nghe thử giọng")
                    a_preview_audio = gr.Audio(label="Mẫu giọng", interactive=False)
                a_sub = gr.Checkbox(value=True, label="📝 Hiện phụ đề tiếng Việt (tắt nếu sợ che sản phẩm)")
                with gr.Row():
                    a_aspect = gr.Dropdown(["9:16", "16:9", "1:1"], value="9:16", label="Tỉ lệ khung")
                    a_quality = gr.Dropdown(choices=QUALITIES, value=1080, label="Độ phân giải")
                a_brand = gr.Textbox(label="🏷️ Tên shop / @handle (hiện góc trên trái suốt video)", placeholder="@ShopCuaBan")
                a_promo = gr.Textbox(label="💰 Giá / khuyến mãi (hiện nổi bật, để trống nếu không)", placeholder="Chỉ 99k")
                a_cta = gr.Textbox(label="🛒 CTA cuối video", value="Bấm giỏ hàng góc dưới bên trái 🛒")
                a_delogo = gr.Textbox(label="🚫 Che chữ/giá Trung (x:y:w:h, nhiều ô cách bằng ;)",
                                      placeholder="20:30:150:60;500:1100:200:80")
                a_keep_music = gr.Checkbox(value=False, label="Giữ nhạc nền gốc (chậm hơn)")
                a_batch = gr.Number(value=0, precision=0, label="Batch: số video nếu link là KÊNH (0 = theo số link dán)")
                a_run_btn = gr.Button("▶ Tạo video affiliate", variant="primary")
            with gr.Column(scale=1):
                a_video = gr.Video(label="Xem trước kết quả", interactive=False)
                a_files = gr.Files(label="⬇️ Tải video xuống")
                a_seo = gr.Textbox(label="📋 Caption bán hàng + hashtag (copy khi đăng)", lines=10, max_lines=14)
                a_log = gr.Textbox(label="Nhật ký", lines=10, max_lines=10)

    # ---- Wiring ----
    preview_btn.click(_preview_voice, inputs=[voice, rate_pct, pitch_hz], outputs=[preview_audio])
    a_preview_btn.click(_preview_voice, inputs=[a_voice, gr.State(0), gr.State(0)], outputs=[a_preview_audio])

    run_btn.click(
        _run,
        inputs=[url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
                grade, mirror, speed, normalize,
                trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model],
        outputs=[out_video, out_files, out_seo, out_log],
    )

    # Affiliate: nhieu thiet lap bat san qua gr.State, chi lo cac o quan trong
    a_run_btn.click(
        _run,
        inputs=[a_url, a_name, gr.State("medium"), a_voice, gr.State(0), gr.State(0),
                gr.State(False), a_sub, gr.State(12), a_keep_music, gr.State(0.55),
                gr.State(0.0), a_delogo, a_batch, gr.State(True), a_aspect,
                a_quality, gr.State(0), gr.State(False), gr.State(False), gr.State(1.0),
                gr.State(True), gr.State(True), gr.State(""), gr.State(True), a_cta,
                gr.State(True), gr.State(False), gr.State(True), gr.State(""),
                gr.State("affiliate"), a_brand, a_promo],
        outputs=[a_video, a_files, a_seo, a_log],
    )

if __name__ == "__main__":
    demo.launch(inbrowser=True)
