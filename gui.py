#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
gui.py - Giao dien web (local) cho tool remake video Trung -> Viet.
Chay:  .\.venv\Scripts\python.exe gui.py
Roi mo trinh duyet tai dia chi hien ra (mac dinh http://127.0.0.1:7860).
"""

import io
import traceback
from contextlib import redirect_stdout, redirect_stderr

# pyrefly: ignore [missing-import]
import gradio as gr

from remake import (Options, process_one, get_channel_videos,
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


def _run(url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
         keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
         grade, mirror, speed, normalize):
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
    )
    if unique:
        apply_unique_preset(opts)
    buf = io.StringIO()
    last_video = None
    all_files = []
    try:
        with redirect_stdout(buf), redirect_stderr(buf):
            if int(batch) > 0:
                urls = get_channel_videos(url, int(batch))
                for idx, u in enumerate(urls, 1):
                    print(f"\n===== VIDEO {idx}/{len(urls)} =====")
                    try:
                        out = process_one(u, f"{name}_{idx}", opts)
                        if out:
                            last_video = str(out)
                            all_files.append(str(out))
                    except Exception as e:
                        print(f"  Loi video {idx}: {e}")
            else:
                out = process_one(url, name, opts)
                if out:
                    last_video = str(out)
                    all_files.append(str(out))
    except Exception:
        buf.write("\n" + traceback.format_exc())
    # (video xem truoc, danh sach file de tai, nhat ky)
    return last_video, all_files, buf.getvalue()


with gr.Blocks(title="Remake Video Trung -> Viet") as demo:
    gr.Markdown("# 🎬 Remake Video Trung → Việt\nDán link (douyin/bilibili/youtube) hoặc đường dẫn file. Bấm **Chạy**.")

    with gr.Row():
        with gr.Column(scale=1):
            url = gr.Textbox(label="Link video / file / link kênh", placeholder="https://www.bilibili.com/video/BVxxxx")
            name = gr.Textbox(label="Tên file kết quả", value="video1")
            with gr.Row():
                model = gr.Dropdown(["tiny", "base", "small", "medium"], value="medium", label="Độ chính xác (Whisper)")
                voice = gr.Dropdown(choices=VOICES, value=DEFAULT_VOICE, label="Giọng đọc")
            with gr.Row():
                rate_pct = gr.Slider(-50, 50, value=0, step=5, label="Tốc độ giọng đọc (%)")
                pitch_hz = gr.Slider(-50, 50, value=0, step=5, label="Cao độ giọng (Hz: âm = trầm, dương = bổng)")
            auto_gender = gr.Checkbox(value=False, label="Tự nhận giọng nam/nữ → lồng tiếng tương ứng (theo cao độ)")
            with gr.Row():
                sub = gr.Checkbox(value=True, label="Burn phụ đề Việt")
                sub_size = gr.Slider(8, 28, value=12, step=1, label="Cỡ chữ phụ đề (nhỏ ~ 10-12)")
            keep_music = gr.Checkbox(value=False, label="Giữ nhạc nền gốc (Demucs, lâu hơn)")
            music_vol = gr.Slider(0.0, 1.0, value=0.55, step=0.05, label="Âm lượng nhạc nền")
            with gr.Row():
                crop = gr.Slider(0.0, 0.2, value=0.0, step=0.01, label="Cắt viền xóa watermark (0 = tắt)")
                delogo = gr.Textbox(label="Xóa logo cố định x:y:w:h (pixel, để trống nếu không)", value="")
            batch = gr.Number(value=0, precision=0, label="Batch: số video mới nhất nếu link là KÊNH (0 = 1 video)")

            with gr.Accordion("📐 Khung hình & độ nét", open=True):
                with gr.Row():
                    aspect = gr.Dropdown(["", "9:16", "16:9", "1:1"], value="9:16",
                                         label="Tỉ lệ khung (9:16 dọc cho Reels/TikTok, 16:9 ngang, 1:1 vuông)")
                    quality = gr.Dropdown(choices=QUALITIES, value=1080, label="Độ nét")
                gr.Markdown("*Lưu ý: nâng lên 4K không tạo thêm chi tiết thật nếu video gốc nét thấp — chỉ tăng dung lượng. 8K vô ích cho video ngắn (nền tảng tối đa ~4K).*")

            with gr.Accordion("⚙️ Tối ưu đăng nền tảng (chống trùng lặp + chuẩn hóa)", open=True):
                unique = gr.Checkbox(value=True, label="Bật gói TỐI ƯU (khuyên dùng): crop+grade+speed 1.04+fps 30+loudnorm")
                with gr.Row():
                    fps = gr.Number(value=0, precision=0, label="FPS (0 = giữ nguyên / theo gói)")
                    speed = gr.Slider(0.8, 1.5, value=1.0, step=0.01, label="Tốc độ VIDEO (1.0 = giữ / theo gói)")
                with gr.Row():
                    grade = gr.Checkbox(value=False, label="Chỉnh màu + làm nét")
                    mirror = gr.Checkbox(value=False, label="Lật ngang (đổi fingerprint mạnh; coi chừng chữ bị ngược)")
                normalize = gr.Checkbox(value=True, label="Chuẩn hóa âm lượng (loudnorm)")

            run_btn = gr.Button("▶ Chạy", variant="primary")
        with gr.Column(scale=1):
            out_video = gr.Video(label="Xem trước kết quả", interactive=False)
            out_files = gr.Files(label="⬇️ Tải video xuống (bấm vào để lưu về máy)")
            gr.Markdown("*File cũng được lưu sẵn trong thư mục `output\\` của tool.*")
            out_log = gr.Textbox(label="Nhật ký", lines=16, max_lines=16)

    run_btn.click(
        _run,
        inputs=[url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
                grade, mirror, speed, normalize],
        outputs=[out_video, out_files, out_log],
    )

if __name__ == "__main__":
    demo.launch(inbrowser=True)
