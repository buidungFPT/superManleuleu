#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
gui.py - Giao dien web (local) cho tool remake video Trung -> Viet.
Chay:  .\.venv\Scripts\python.exe gui.py
Roi mo trinh duyet tai dia chi hien ra (mac dinh http://127.0.0.1:7860).
"""

import asyncio
import io
import os
import re
import threading
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path


def _load_user_keys():
    """Nap key tu User environment (HKCU\\Environment) vao tien trinh neu con thieu.
    Tranh loi 'Chua co GROQ/GEMINI key' khi GUI duoc khoi dong tu shell mo truoc khi set key."""
    if os.name != "nt":
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for name in ("GROQ_API_KEY", "GEMINI_API_KEY",
                         "FB_PAGE_TOKEN", "FB_PAGE_ID", "GROQ_MODEL", "GEMINI_MODEL"):
                if os.environ.get(name, "").strip():
                    continue
                try:
                    val, _ = winreg.QueryValueEx(k, name)
                    if val and str(val).strip():
                        os.environ[name] = str(val)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


_load_user_keys()

# pyrefly: ignore [missing-import]
import gradio as gr

from remake import (Options, process_one, translate_only, resume_build,
                    get_channel_videos, _synth, WORK, OUTPUT,
                    apply_unique_preset, resolve_scale, DEFAULT_VOICE, MALE_VOICE)
import fb_post
import channel_runner as CR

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

# Moc nhan dien buoc trong log -> % tien trinh (uoc luong). Buoc sau co % cao hon.
_STEP_MARKERS = [
    ("Buoc 1", 0.05, "Tải video"),
    ("Tai video", 0.05, "Tải video"),
    ("Buoc 3", 0.20, "Đọc phụ đề (OCR/Whisper)"),
    ("OCR", 0.22, "OCR đọc chữ trên video"),
    ("Whisper", 0.25, "Nhận dạng giọng nói"),
    ("Buoc 4", 0.42, "Dịch sang tiếng Việt"),
    ("Dich Trung", 0.42, "Dịch sang tiếng Việt"),
    ("Da dung AI", 0.55, "Dịch xong"),
    ("Buoc 5", 0.60, "Lồng tiếng (TTS)"),
    ("Tao goi SEO", 0.68, "Tạo gói SEO"),
    ("Che do chi phu de", 0.72, "Chế độ chỉ phụ đề"),
    ("Buoc 6", 0.75, "Tách nhạc nền"),
    ("Tach nhac", 0.75, "Tách nhạc nền"),
    ("Buoc 8", 0.85, "Ghép video + tối ưu"),
    ("Ghep video", 0.85, "Ghép video + tối ưu"),
    ("XONG", 1.0, "Hoàn tất"),
]


def _estimate_progress(text):
    """Tu log -> (san 0..1, tran 0..1, mo ta buoc). San = % buoc hien tai,
    tran = % buoc KE TIEP (de % bo dan len giua 2 buoc cho 'chay' muot)."""
    frac, desc = 0.02, "Bắt đầu..."
    for marker, f, d in _STEP_MARKERS:
        if f >= frac and marker in text:
            frac, desc = f, d
    # TTS: bat moc "TTS doan i/N" cho min hon
    last_tts = None
    for last_tts in re.finditer(r"TTS doan (\d+)/(\d+)", text):
        pass
    if last_tts:
        i, n = int(last_tts.group(1)), int(last_tts.group(2))
        if n > 0:
            frac = max(frac, 0.60 + 0.12 * (i / n))
            desc = f"Lồng tiếng {i}/{n}"
    # Tran = moc ke tiep cao hon san (de % bo len trong khi cho buoc xong)
    fracs = sorted(set(f for _, f, _ in _STEP_MARKERS))
    ceil = next((f for f in fracs if f > frac + 1e-6), 1.0)
    # Nhieu video: quy ve tien trinh TONG theo "VIDEO idx/total"
    last_v = None
    for last_v in re.finditer(r"VIDEO (\d+)/(\d+)", text):
        pass
    if last_v:
        idx, tot = int(last_v.group(1)), int(last_v.group(2))
        if tot > 0:
            frac = (idx - 1 + frac) / tot
            ceil = (idx - 1 + ceil) / tot
            desc = f"Video {idx}/{tot} — {desc}"
    frac = min(max(frac, 0.02), 0.99)
    ceil = min(max(ceil, frac + 0.01), 0.99)
    return frac, ceil, desc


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


def _make_opts(model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
               keep_music, music_vol, crop, delogo, unique, aspect, quality, fps,
               grade, mirror, speed, normalize,
               trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
               seo_style, brand, promo, subtitle_only,
               hook_secs, banner, banner_title, banner_label,
               raw_mode, crf, translate_ai, sub_box, sub_cover,
               use_ocr, ocr_region, gpu_encode, ocr_top_line=False, product_info="",
               source_lang="zh"):
    """Dung Options tu cac o tren giao dien (dung chung cho ca chay full va 2 buoc)."""
    scale = resolve_scale(aspect, int(quality)) if (aspect and int(quality)) else ""
    opts = Options(
        model=model, lang=source_lang, voice=voice,
        rate=f"{int(rate_pct):+d}%", pitch=f"{int(pitch_hz):+d}Hz",
        auto_gender=auto_gender, sub=sub, sub_size=int(sub_size), sub_box=sub_box,
        sub_cover=sub_cover,
        subtitle_only=subtitle_only, use_ocr=use_ocr, keep_music=keep_music,
        music_vol=float(music_vol), crop=float(crop), delogo=delogo.strip(),
        scale=scale, fps=int(fps), grade=grade, mirror=mirror,
        speed=float(speed), normalize_audio=normalize,
        trim_silence=trim_silence, hook=hook.strip(), auto_hook=auto_hook,
        cta=cta.strip(), seo=seo, seo_file=seo_file, seo_ai=seo_ai,
        gemini_model=gemini_model.strip(),
        seo_style=seo_style, brand=brand.strip(), promo=promo.strip(),
        hook_secs=float(hook_secs),
        banner=banner, banner_title=banner_title.strip(),
        banner_label=banner_label.strip(),
        raw_mode=raw_mode, crf=int(crf), translate_ai=translate_ai,
        ocr_region=float(ocr_region), gpu_encode=gpu_encode,
        ocr_top_line=ocr_top_line, product_info=product_info.strip(),
    )
    if unique:
        apply_unique_preset(opts)
    return opts


def _run(url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
         keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
         grade, mirror, speed, normalize,
         trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
         seo_style="normal", brand="", promo="", subtitle_only=False,
         hook_secs=3.0, banner=False, banner_title="", banner_label="",
         raw_mode=False, crf=23, translate_ai=True, sub_box=True, sub_cover=False,
         use_ocr=True, ocr_region=0.60, gpu_encode=True,
         ocr_top_line=False, product_info="", source_lang="zh", progress=gr.Progress()):
    """Chay pipeline, gom log lai tra ve cho giao dien."""
    opts = _make_opts(model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                      keep_music, music_vol, crop, delogo, unique, aspect, quality, fps,
                      grade, mirror, speed, normalize, trim_silence, hook, auto_hook, cta,
                      seo, seo_file, seo_ai, gemini_model, seo_style, brand, promo,
                      subtitle_only, hook_secs, banner, banner_title, banner_label,
                      raw_mode, crf, translate_ai, sub_box, sub_cover, use_ocr,
                      ocr_region, gpu_encode, ocr_top_line, product_info, source_lang)
    # Tach nhieu link (moi dong 1 link)
    links = [ln.strip() for ln in url.splitlines() if ln.strip()]

    buf = io.StringIO()
    state = {"video": None, "files": [], "seo": ""}

    def _do(u, nm):
        out = process_one(u, nm, opts)
        if out:
            state["video"] = str(out)
            state["files"].append(str(out))
            txt = OUTPUT / f"{nm}.seo.txt"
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
    progress(0.0, desc="Bắt đầu...")
    shown = 0.02
    while t.is_alive():
        # chi cap nhat nhat ky trong khi chay (video/seo ra o cuoi)
        cur = buf.getvalue()
        floor, ceil, desc = _estimate_progress(cur)
        # % luon nhich dan: keo 'shown' len it nhat bang san, roi bo tu tu ve tran
        shown = max(shown, floor)
        shown = min(shown + (ceil - shown) * 0.10 + 0.002, ceil - 0.003)
        shown = max(shown, floor)
        progress(shown, desc=desc)   # Gradio tu hien %, chi can mo ta buoc
        yield gr.update(), gr.update(), gr.update(), cur
        time.sleep(0.7)
    t.join()
    progress(1.0, desc="Hoàn tất ✅")
    # (video xem truoc, danh sach file tai, goi SEO, nhat ky)
    yield state["video"], state["files"], state["seo"], buf.getvalue()


def _progress_loop(t, buf, progress, n_out, start_desc, done_desc):
    """Vong cap nhat % + log trong khi luong nen chay. Yield n_out cot dau = gr.update(),
    cot cuoi = log. Tra ve khi luong xong."""
    t.start()
    progress(0.0, desc=start_desc)
    shown = 0.02
    while t.is_alive():
        cur = buf.getvalue()
        floor, ceil, desc = _estimate_progress(cur)
        shown = max(shown, floor)
        shown = min(shown + (ceil - shown) * 0.10 + 0.002, ceil - 0.003)
        shown = max(shown, floor)
        progress(shown, desc=desc)
        yield tuple([gr.update()] * (n_out - 1) + [cur])
        time.sleep(0.7)
    t.join()
    progress(1.0, desc=done_desc)


def _run_translate(url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                   keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
                   grade, mirror, speed, normalize,
                   trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
                   seo_style="normal", brand="", promo="", subtitle_only=False,
                   hook_secs=3.0, banner=False, banner_title="", banner_label="",
                   raw_mode=False, crf=23, translate_ai=True, sub_box=True, sub_cover=False,
                   use_ocr=True, ocr_region=0.60, gpu_encode=True,
                   ocr_top_line=False, source_lang="zh", progress=gr.Progress()):
    """BUOC 1 (2 buoc): chi dich -> tra ban dich de sua tay + cot chu Trung doi chieu +
    goi y title thanh tren (neu bat banner). Outputs: [tl_edit, tl_ref, tl_continue,
    tl_name, out_log, banner_title]."""
    opts = _make_opts(model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                      keep_music, music_vol, crop, delogo, unique, aspect, quality, fps,
                      grade, mirror, speed, normalize, trim_silence, hook, auto_hook, cta,
                      seo, seo_file, seo_ai, gemini_model, seo_style, brand, promo,
                      subtitle_only, hook_secs, banner, banner_title, banner_label,
                      raw_mode, crf, translate_ai, sub_box, sub_cover, use_ocr,
                      ocr_region, gpu_encode, ocr_top_line, source_lang=source_lang)
    links = [ln.strip() for ln in (url or "").splitlines() if ln.strip()]
    nm = (name or "").strip() or "video1"
    buf = io.StringIO()
    result = {"data": None}

    def worker():
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                if not links:
                    print("Chua nhap link nao.")
                    return
                if len(links) > 1:
                    print("Che do sua tay chi lam 1 video — dung link DAU TIEN.")
                result["data"] = translate_only(links[0], nm, opts)
        except Exception:
            buf.write("\n" + traceback.format_exc())

    t = threading.Thread(target=worker, daemon=True)
    for _, _, _, cur in _progress_loop(t, buf, progress, 4, "Bắt đầu dịch...", "Dịch xong ✅"):
        yield gr.update(), gr.update(), gr.update(), gr.update(), cur, gr.update()

    data = result["data"]
    log_txt = buf.getvalue()
    if not data:
        yield (gr.update(), gr.update(), gr.update(visible=False), "", log_txt, gr.update())
        return
    if data.get("status") == "done":
        # giu nguyen goc / khong thoai -> khong co gi de sua, video da xuat luon
        yield (gr.update(value="(Video này không có phụ đề để sửa — đã xuất xong bên phải.)"),
               gr.update(value=""), gr.update(visible=False), "",
               log_txt + f"\n\n✅ Đã xuất: {data.get('out_path')}", gr.update())
        return
    # Co title goi y -> do vao o "Chu thanh TREN" cho sua; khong co -> giu nguyen o
    title = data.get("banner_title")
    title_upd = gr.update(value=title) if title else gr.update()
    extra = " (đã gợi ý sẵn title thanh trên — sửa được)" if title else ""
    yield (gr.update(value=data["editable"]),
           gr.update(value=data["reference"]),
           gr.update(visible=True),
           data["name"],
           log_txt + f"\n\n✅ Đã dịch {data.get('n')} dòng{extra}. Sửa bản dịch (và title) "
                     f"rồi bấm 'Bước 2: Tiếp tục ghép video'.",
           title_upd)


def _run_resume(url, name, edited_text,
                model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                keep_music, music_vol, crop, delogo, unique, aspect, quality, fps,
                grade, mirror, speed, normalize,
                trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
                seo_style="normal", brand="", promo="", subtitle_only=False,
                hook_secs=3.0, banner=False, banner_title="", banner_label="",
                raw_mode=False, crf=23, translate_ai=True, sub_box=True, sub_cover=False,
                use_ocr=True, ocr_region=0.60, gpu_encode=True, ocr_top_line=False,
                source_lang="zh", progress=gr.Progress()):
    """BUOC 2 (2 buoc): doc ban dich da sua + OPTION MOI tu giao dien -> ghep video.
    Neu chua co state.json nhung co link + ban dich [n], chi OCR/Whisper lay timing roi ghep,
    KHONG dich lai. Bam lai nhieu lan voi ti le/option khac de tao lai. Outputs nhu _run."""
    opts = _make_opts(model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                      keep_music, music_vol, crop, delogo, unique, aspect, quality, fps,
                      grade, mirror, speed, normalize, trim_silence, hook, auto_hook, cta,
                      seo, seo_file, seo_ai, gemini_model, seo_style, brand, promo,
                      subtitle_only, hook_secs, banner, banner_title, banner_label,
                      raw_mode, crf, translate_ai, sub_box, sub_cover, use_ocr,
                      ocr_region, gpu_encode, ocr_top_line, source_lang=source_lang)
    # gr.State co the bi dinh gr.update() (dict) hoac bi mat khi reload -> coi nhu rong
    if isinstance(name, dict):
        name = ""
    nm = (name or "").strip() or "video1"
    links = [line.strip() for line in (url or "").splitlines() if line.strip()]
    has_supplied_translation = bool(re.search(r"^\s*\[\d+\]\s?\S", edited_text or "", re.MULTILINE))
    # Chi fallback sang state moi nhat khi khong du du lieu de tu chuan bi dung video dang nhap.
    if (not (WORK / nm / "state.json").exists()
            and not (links and has_supplied_translation)):
        cands = sorted(WORK.glob("*/state.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if cands:
            nm = cands[0].parent.name
    buf = io.StringIO()
    state = {"video": None, "files": [], "seo": ""}

    def worker():
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                if not (WORK / nm / "state.json").exists():
                    if not links:
                        print("Chua co du lieu da luu. Hay nhap link video de Buoc 2 lay timing.")
                        return
                    if not has_supplied_translation:
                        print("Ban dich phai co dang [1] noi dung, [2] noi dung... de ghep dung timing.")
                        return
                    if len(links) > 1:
                        print("Che do ghep tu ban dich co san chi dung link DAU TIEN.")
                    print("Chua co timing da luu -> tai video va doc timing (bo qua dich AI/Google)...")
                    prepared = translate_only(
                        links[0], nm, opts, supplied_translation=edited_text)
                    if prepared.get("status") == "done":
                        out_path = prepared.get("out_path")
                        if out_path:
                            state["video"] = out_path
                            state["files"].append(out_path)
                        return
                print(f"Ghep video tu ban dich: {nm}")
                out = resume_build(nm, edited_text, banner_title, new_opts=opts)
                if out:
                    state["video"] = str(out)
                    state["files"].append(str(out))
                    txt = OUTPUT / f"{nm}.seo.txt"
                    if txt.exists():
                        state["seo"] = txt.read_text(encoding="utf-8")
        except Exception:
            buf.write("\n" + traceback.format_exc())

    t = threading.Thread(target=worker, daemon=True)
    for upd in _progress_loop(t, buf, progress, 4, "Bắt đầu ghép...", "Hoàn tất ✅"):
        yield upd
    yield state["video"], state["files"], state["seo"], buf.getvalue()


# ---------------- Dang Facebook Page ----------------
def _list_videos():
    """Liet ke video trong output/ (moi nhat truoc) de chon dang."""
    OUTPUT.mkdir(exist_ok=True)
    vids = sorted(OUTPUT.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [str(p) for p in vids]


def _refresh_videos():
    return gr.update(choices=_list_videos())


def _load_caption(video_path):
    """Tu lay caption tu goi SEO (output/<ten>.seo.txt) cua video da chon."""
    if not video_path:
        return ""
    seo = OUTPUT / f"{Path(video_path).stem}.seo.txt"
    if seo.exists():
        return seo.read_text(encoding="utf-8")
    return ""


def _dir_size_mb(d):
    try:
        total = sum(f.stat().st_size for f in Path(d).rglob("*") if f.is_file())
        return round(total / (1024 * 1024), 2)
    except Exception:
        return 0.0


def _clear_disk(clear_output=True):
    """Xoa sach work/ (va output/ neu chon). Tra ve thong bao ket qua."""
    import shutil
    targets = [WORK]
    if clear_output:
        targets.append(OUTPUT)
    lines = []
    for d in targets:
        if not Path(d).exists():
            continue
        before = _dir_size_mb(d)
        n = 0
        for item in Path(d).iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink()
                n += 1
            except Exception:
                pass
        lines.append(f"- `{Path(d).name}/`: xóa {n} mục, giải phóng ~{before} MB")
    Path(WORK).mkdir(exist_ok=True)
    Path(OUTPUT).mkdir(exist_ok=True)
    return "### ✅ Đã dọn dẹp xong\n" + "\n".join(lines)


def _check_fb(page_id, token):
    page_id = (page_id or os.environ.get("FB_PAGE_ID", "")).strip()
    token = (token or os.environ.get("FB_PAGE_TOKEN", "")).strip()
    if not page_id or not token:
        return "⚠️ Chưa nhập Page ID hoặc Token."
    ok, msg = fb_post.check_token(page_id, token)
    return ("✅ Kết nối OK — Page: " + msg) if ok else ("❌ Lỗi: " + msg)


def _post_fb(video_path, page_id, token, caption, as_reel):
    if not video_path:
        return "⚠️ Chưa chọn video để đăng."
    page_id = (page_id or os.environ.get("FB_PAGE_ID", "")).strip()
    token = (token or os.environ.get("FB_PAGE_TOKEN", "")).strip()
    if not page_id or not token:
        return "⚠️ Thiếu Page ID hoặc Access Token (điền ở ô bên trên)."
    yield "⏳ Đang tải lên Facebook... (video nặng có thể lâu vài phút)"
    ok, msg = fb_post.post_to_page(video_path, page_id, token,
                                   caption.strip(), bool(as_reel))
    yield ("✅ Đã đăng! Xem: " + msg) if ok else ("❌ Đăng lỗi: " + msg)


# ---------------- Chay kenh lan luot tu video cu nhat ----------------
def _chan_key(raw, name_prefix):
    """Tra (key_trang_thai, danh_sach_link_tay_hoac_None, la_thu_cong).
    Nhieu dong = dan link tay (douyin); 1 dong = link kenh (bilibili/youtube/tiktok)."""
    links = [l.strip() for l in (raw or "").splitlines() if l.strip()]
    if len(links) > 1:
        return "manual:" + (name_prefix or "kenh").strip(), links, True
    return (links[0] if links else (raw or "").strip()), None, False


def _channel_progress(channel_url, name_prefix="kenh"):
    raw = (channel_url or "").strip()
    if not raw:
        return "Chưa nhập link kênh / danh sách link."
    key, manual_links, manual = _chan_key(raw, name_prefix)
    if manual:
        CR.seed_order(key, manual_links)   # cap nhat danh sach link da dan
    done, total = CR.progress(key)
    if total == 0:
        return ("Chưa có danh sách. Với KÊNH: tick 'Cập nhật danh sách' rồi chạy. "
                "Với douyin: dán nhiều link (mỗi dòng 1 link).")
    return f"Đã làm {done}/{total}. Còn lại {total - done}."


def _run_channel(channel_url, count, name_prefix, voice, mode, aspect, quality, refresh):
    """Lay N video CU NHAT chua lam -> remake lan luot -> nho tien do.
    Ho tro link KENH (auto liet ke) hoac DAN NHIEU LINK tay (cho douyin)."""
    raw = (channel_url or "").strip()
    if not raw:
        yield "Chưa nhập link kênh / danh sách link.", None, ""
        return
    key, manual_links, manual = _chan_key(raw, name_prefix)
    subtitle_only = (mode == "Chỉ phụ đề Việt")
    raw_mode = (mode == "Giữ nguyên gốc (nhạc gốc)")
    scale = resolve_scale(aspect, int(quality)) if (aspect and int(quality)) else ""
    opts = Options(voice=voice, subtitle_only=subtitle_only, raw_mode=raw_mode,
                   scale=scale, auto_hook=(not raw_mode), seo=(not raw_mode))
    apply_unique_preset(opts)

    buf = io.StringIO()

    def worker():
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                if manual:
                    CR.seed_order(key, manual_links)   # nap link tay (cu nhat o tren)
                    batch, st = CR.next_batch(key, int(count), refresh=False)
                else:
                    try:
                        batch, st = CR.next_batch(key, int(count), refresh=refresh)
                    except Exception:
                        print("❌ Không liệt kê được kênh này.\n"
                              "→ Douyin CHẶN duyệt cả kênh. Cách làm: mở trang user douyin, "
                              "copy link từng video (cũ nhất trước), DÁN NHIỀU LINK vào ô "
                              "(mỗi dòng 1 link) rồi chạy lại — tool vẫn làm lần lượt & nhớ tiến độ.\n"
                              "(Bilibili/YouTube/TikTok thì dán 1 link kênh là tự liệt kê được.)")
                        return
                if not batch:
                    print("Hết video chưa làm. (Muốn làm video mới hơn: dán thêm link / "
                          "tick 'Cập nhật danh sách'.)")
                    return
                done0 = len(st.get("done", []))
                total = len(st.get("order", []))
                for i, u in enumerate(batch, 1):
                    print(f"\n===== Video {i}/{len(batch)} "
                          f"(đã làm {done0 + i - 1}/{total}) =====")
                    print(f"  Link: {u}")
                    try:
                        nm = f"{name_prefix}_{done0 + i}"
                        out = process_one(u, nm, opts)
                        if out:
                            CR.mark_done(key, u)
                            print(f"  ✅ Xong: {out}")
                    except Exception as e:
                        print(f"  ❌ Lỗi video này, bỏ qua: {e}")
                print("\n=== ĐỢT NÀY XONG. Bấm chạy lần nữa để làm tiếp các video kế. ===")
        except Exception:
            buf.write("\n" + traceback.format_exc())

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    while t.is_alive():
        yield buf.getvalue(), gr.update(), gr.update()
        time.sleep(0.7)
    t.join()
    yield buf.getvalue(), _list_videos(), _channel_progress(raw, name_prefix)


with gr.Blocks(title="Remake Video đa ngôn ngữ -> Việt") as demo:
    with gr.Row():
        title_md = gr.HTML("<h1 style='margin:0.3em 0'>🎬 Remake Video Trung → Việt</h1>")
        source_lang = gr.Dropdown(
            choices=[("🇨🇳 Tiếng Trung", "zh"), ("🇰🇷 Tiếng Hàn", "ko"),
                     ("🇬🇧 Tiếng Anh", "en"), ("🇯🇵 Tiếng Nhật", "ja")],
            value="zh", show_label=False, container=False, scale=0, min_width=125,
            elem_id="source-lang-top")

    def _change_title(lang):
        names = {
            "zh": "Trung",
            "ko": "Hàn",
            "en": "Anh",
            "ja": "Nhật",
        }
        return gr.update(value=f"<h1 style='margin:0.3em 0'>🎬 Remake Video {names.get(lang, 'Trung')} → Việt</h1>")

    source_lang.change(_change_title, inputs=source_lang, outputs=title_md)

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
                sub_box = gr.Checkbox(value=True, label="⬜ Phụ đề chữ ĐEN nền TRẮNG (bỏ tick = chữ trắng viền đen)")
                sub_cover = gr.Checkbox(value=True, label="🌫️ Làm MỜ dải đáy che phụ đề Trung gốc + đặt phụ đề Việt lên (chống lộ reup, nhìn tự nhiên)")
                use_ocr = gr.Checkbox(value=True, label="📖 Dịch theo CHỮ trên video (OCR) — bắt đúng phụ đề Trung cháy sẵn. BỎ TICK nếu video KHÔNG có chữ → dịch theo âm thanh")
                ocr_region = gr.Slider(0.30, 0.85, value=0.50, step=0.02,
                    label="↕️ Vùng quét chữ OCR (kéo TRÁI = quét rộng/cao hơn; PHẢI = chỉ quét sát đáy)",
                    info="Mặc định 0.60 = quét từ 60% xuống (bắt được phụ đề nằm cao ~70% của video drama dọc). Đã có bộ lọc chữ rác (theo đường phụ đề + canh giữa) nên quét rộng vẫn sạch. Phụ đề sát đáy → có thể tăng lên 0.75–0.80 cho nhanh.")
                ocr_top_line = gr.Checkbox(value=False, label="🔝 Bắt TITLE chữ gốc đầu video — quét CẢ KHUNG ~2 giây đầu, hiện MỌI dòng bắt được ở mục [Fn] để bạn GIỮ title, gõ '-' ẩn dòng thừa. Dịch + che + đặt chữ Việt lên")
                subtitle_only = gr.Checkbox(value=True, label="🎯 CHỈ phụ đề Việt — giữ nguyên tiếng + nhạc gốc (không lồng tiếng)")
                raw_mode = gr.Checkbox(value=False, label="🔇 GIỮ NGUYÊN GỐC — KHÔNG lồng tiếng / phụ đề / hook, giữ nhạc gốc (nhanh nhất)")
                keep_music = gr.Checkbox(value=False, label="Giữ nhạc nền gốc (Demucs, lâu hơn) — chỉ khi CÓ lồng tiếng")
                music_vol = gr.Slider(0.0, 1.0, value=0.55, step=0.05, label="Âm lượng nhạc nền")
                with gr.Row():
                    crop = gr.Slider(0.0, 0.2, value=0.0, step=0.01, label="Cắt viền xóa watermark (0 = tắt)")
                    delogo = gr.Textbox(label="Xóa logo cố định x:y:w:h (nhiều ô cách bằng ;)", value="")
                batch = gr.Number(value=0, precision=0, label="Batch: số video mới nhất nếu link là KÊNH (0 = 1 video)")

                with gr.Accordion("📐 Khung hình & độ nét", open=True):
                    with gr.Row():
                        aspect = gr.Dropdown(["", "9:16", "16:9", "1:1"], value="16:9",
                                             label="Tỉ lệ khung (9:16 dọc cho Reels/TikTok, 16:9 ngang, 1:1 vuông)")
                        quality = gr.Dropdown(choices=QUALITIES, value=2160, label="Độ nét")
                    crf = gr.Dropdown(
                        choices=[("Cân bằng — nhẹ & nét (khuyên dùng)", 23),
                                 ("Nét tối đa — file to", 19),
                                 ("Nhẹ nhất — file nhỏ", 27)],
                        value=23, label="Dung lượng / chất lượng (nén video)")
                    gpu_encode = gr.Checkbox(value=True,
                        label="🎮 Nén video bằng GPU (NVENC) — nhanh hơn nhiều, nhẹ CPU (GPU lỗi tự lùi về CPU)")
                    gr.Markdown("*Lưu ý: nâng lên 4K không tạo thêm chi tiết thật nếu video gốc nét thấp — chỉ tăng dung lượng. Muốn file nhẹ: chọn 1080p + 'Cân bằng'.*")

                with gr.Accordion("⚙️ Tối ưu đăng nền tảng (chống trùng lặp + chuẩn hóa)", open=True):
                    unique = gr.Checkbox(value=True, label="Bật gói TỐI ƯU (khuyên dùng): crop+grade+speed 1.04+fps 30+loudnorm")
                    with gr.Row():
                        fps = gr.Number(value=0, precision=0, label="FPS (0 = giữ nguyên / theo gói)")
                        speed = gr.Slider(0.8, 1.5, value=1.0, step=0.01, label="Tốc độ VIDEO (1.0 = giữ / theo gói)")
                    with gr.Row():
                        grade = gr.Checkbox(value=True, label="Chỉnh màu + làm nét")
                        mirror = gr.Checkbox(value=False, label="Lật ngang (đổi fingerprint mạnh; coi chừng chữ bị ngược)")
                    normalize = gr.Checkbox(value=True, label="Chuẩn hóa âm lượng (loudnorm)")

                with gr.Accordion("🚀 Tăng tương tác / SEO", open=True):
                    trim_silence = gr.Checkbox(value=False, label="Cắt khoảng lặng đầu (vào thẳng nội dung)")
                    with gr.Row():
                        hook = gr.Textbox(label="Hook đầu video (chữ to giật tít, để trống nếu không)", value="")
                        auto_hook = gr.Checkbox(value=False, label="Tự sinh hook từ nội dung")
                    hook_secs = gr.Slider(0.5, 5.0, value=3.0, step=0.5,
                        label="Hook hiện mấy giây rồi tắt (📱 video DỌC chọn 1.5s = kiểu 'cover': lướt thấy chữ, bấm xem ẩn ngay)")
                    cta = gr.Textbox(label="CTA cuối video (vd: Theo dõi xem phần 2 — để trống nếu không)", value="")
                    with gr.Row():
                        seo = gr.Checkbox(value=True, label="Tạo gói SEO (hiện bên phải để copy)")
                        seo_file = gr.Checkbox(value=False, label="Lưu thành file (ngoài hiển thị)")
                    seo_ai = gr.Checkbox(value=True, label="Dùng AI tạo SEO (Groq/Gemini; không có/lỗi key → không tạo)")
                    translate_ai_cb = gr.Checkbox(value=True,
                        label="🌐 Dịch bằng AI (SÁT NGHĨA hơn Google — ưu tiên Groq, rồi Gemini)")
                    gemini_model = gr.Textbox(label="Model Gemini (để trống = gemini-2.5-flash)", value="")
                    gr.Markdown("*Chưa có GEMINI_API_KEY thì không tạo SEO. Lấy key tại aistudio.google.com.*")

                with gr.Accordion("🟨 Banner kiểu 'review phim' (cho video NGANG 16:9)", open=False):
                    gr.Markdown("*Chèn 2 thanh vàng trên/dưới như ảnh review phim. Cả 2 đều TÙY CHỌN — không tick thì không hiện.*")
                    banner = gr.Checkbox(value=True, label="Bật banner 2 thanh trên/dưới")
                    banner_title = gr.Textbox(label="Chữ thanh TRÊN — title giật tít (để trống + bật AI SEO → tự lấy title)", value="", visible=True)
                    banner_label = gr.Textbox(label="Chữ thanh DƯỚI — nhãn kênh cố định (sửa được)", value="Muôn Màu Muôn Vẻ", visible=True)

                with gr.Accordion("✏️ Sửa bản dịch trước khi ghép (2 bước)", open=True):
                    gr.Markdown(
                        "Muốn tự kiểm/sửa lời dịch cho chuẩn ngữ cảnh? Bấm **Bước 1** để chỉ dịch "
                        "(chưa ghép). Sửa bản dịch tiếng Việt bên dưới (giữ nguyên số `[n]` đầu dòng), "
                        "rồi bấm **Bước 2** để ghép video.\n\n*Chế độ này làm 1 video / lần — dùng link đầu tiên.*")
                    tl_btn = gr.Button("✋ Bước 1: Dịch trước (chưa ghép)", variant="secondary")
                    tl_name = gr.State("")
                    with gr.Row():
                        tl_ref = gr.Textbox(label="🌐 Chữ ngôn ngữ gốc (đối chiếu — chỉ đọc)",
                                            lines=16, interactive=False, elem_id="dich_ref")
                        tl_edit = gr.Textbox(label="✏️ Bản dịch tiếng Việt — SỬA TRỰC TIẾP rồi bấm Bước 2",
                                             lines=16, interactive=True, elem_id="dich_edit")
                    tl_continue = gr.Button("▶ Bước 2: Ghép video (đổi tỉ lệ/option rồi bấm LẠI để tạo lại — không dịch lại)",
                                            variant="primary", visible=True)

                run_btn = gr.Button("▶ Chạy (dịch + ghép thẳng vào video)", variant="primary")
            with gr.Column(scale=1):
                prog_area = gr.Textbox(label="⏳ Tiến trình", value="", interactive=False,
                                       lines=1, max_lines=1, container=True)
                out_video = gr.Video(label="Xem trước kết quả", interactive=False, height=420)
                out_files = gr.Files(label="⬇️ Tải video xuống (bấm vào để lưu về máy)")
                gr.Markdown("*File cũng được lưu sẵn trong thư mục `output\\` của tool.*")
                out_seo = gr.Textbox(label="📋 Gói SEO (copy khi đăng)", lines=8, max_lines=12)
                out_log = gr.Textbox(label="Nhật ký", lines=12, max_lines=12)

                # --- Don dep o dia (bam sau khi da tai video ve) ---
                gr.Markdown("---")
                clear_output_cb = gr.Checkbox(value=True,
                    label="Xóa luôn cả video trong output/ (bỏ tick nếu chỉ muốn dọn file tạm work/)")
                clear_btn = gr.Button("🧹 Dọn dẹp ổ đĩa")
                # Hop xac nhan (modal): an san, bam Don dep moi hien
                with gr.Group(visible=False) as confirm_box:
                    gr.Markdown("### ⚠️ Xác nhận xóa\nThao tác này **xóa vĩnh viễn** file đã chọn, không khôi phục được.\nBạn đã tải video về máy chưa?")
                    with gr.Row():
                        confirm_yes = gr.Button("✅ Xác nhận xóa", variant="stop")
                        confirm_no = gr.Button("Hủy")
                clear_status = gr.Markdown("")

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
                a_sub = gr.Checkbox(value=False, label="📝 Hiện phụ đề tiếng Việt (tắt nếu sợ che sản phẩm)")
                a_sub_only = gr.Checkbox(value=False, label="🎯 CHỈ phụ đề — giữ nguyên tiếng + nhạc gốc (không lồng tiếng)")
                a_raw = gr.Checkbox(value=True, label="🔇 GIỮ NGUYÊN GỐC — KHÔNG lồng tiếng / phụ đề / hook, giữ nhạc gốc (nhanh nhất). Vẫn lật ngược + gắn tên shop.")
                with gr.Row():
                    a_aspect = gr.Dropdown(["9:16", "16:9", "1:1"], value="9:16", label="Tỉ lệ khung")
                    a_quality = gr.Dropdown(choices=QUALITIES, value=2160, label="Độ phân giải")
                a_brand = gr.Textbox(label="🏷️ Tên shop / @handle (hiện góc trên trái suốt video)", value="LAH Official")
                a_promo = gr.Textbox(label="💰 Giá / khuyến mãi (hiện nổi bật, để trống nếu không)", placeholder="Chỉ 99k")
                a_product_info = gr.Textbox(label="ℹ️ Thông tin sản phẩm (chữ vàng GIỮA khung, hiện suốt video)", placeholder="Combo 3 quần short - Chỉ 99k - Freeship")
                a_cta = gr.Textbox(label="🛒 CTA cuối video", value="Bấm giỏ hàng góc dưới bên trái 🛒")
                a_delogo = gr.Textbox(label="🚫 Che chữ/giá Trung (x:y:w:h, nhiều ô cách bằng ;)",
                                      placeholder="20:30:150:60;500:1100:200:80")
                a_keep_music = gr.Checkbox(value=False, label="Giữ nhạc nền gốc (chậm hơn)")
                a_mirror = gr.Checkbox(value=True, label="🔄 Lật ngược video (khác bản gốc mạnh, chống trùng) — LƯU Ý: chữ/số trên bao bì sẽ bị ngược")
                a_batch = gr.Number(value=0, precision=0, label="Batch: số video nếu link là KÊNH (0 = theo số link dán)")
                a_run_btn = gr.Button("▶ Tạo video affiliate", variant="primary")
            with gr.Column(scale=1):
                a_prog = gr.Textbox(label="⏳ Tiến trình", value="", interactive=False,
                                    lines=1, max_lines=1, container=True)
                a_video = gr.Video(label="Xem trước kết quả", interactive=False, height=420)
                a_files = gr.Files(label="⬇️ Tải video xuống")
                a_seo = gr.Textbox(label="📋 Caption bán hàng + hashtag (copy khi đăng)", lines=10, max_lines=14)
                a_log = gr.Textbox(label="Nhật ký", lines=10, max_lines=10)

        # =================== TAB 3: DANG FACEBOOK PAGE ===================
        with gr.Tab("📤 Đăng FB Page"):
          gr.Markdown("Chọn video đã tạo → bấm đăng thẳng lên Facebook Page (khỏi tải về). "
                      "Caption tự lấy từ gói SEO. *Token lấy ở Graph API Explorer — xem hướng dẫn cuối trang.*")
          with gr.Row():
            with gr.Column(scale=1):
                with gr.Row():
                    p_video = gr.Dropdown(choices=_list_videos(), label="Chọn video trong output/ (mới nhất ở trên)")
                    p_refresh = gr.Button("🔄 Tải lại danh sách", scale=0)
                p_caption = gr.Textbox(label="📝 Caption (tự lấy từ SEO — sửa thoải mái)", lines=6)
                p_reel = gr.Checkbox(value=True, label="📱 Đăng dạng REELS (video dọc 9:16). Tắt = video thường")
                gr.Markdown("**Kết nối Page** (điền 1 lần; có thể set sẵn qua biến môi trường FB_PAGE_ID / FB_PAGE_TOKEN)")
                p_page_id = gr.Textbox(label="Page ID", value=os.environ.get("FB_PAGE_ID", ""),
                                       placeholder="vd: 1234567890")
                p_token = gr.Textbox(label="Page Access Token", type="password",
                                     value=os.environ.get("FB_PAGE_TOKEN", ""),
                                     placeholder="Dán token (ẩn) — không chia sẻ cho ai")
                with gr.Row():
                    p_check = gr.Button("🔌 Kiểm tra kết nối")
                    p_post = gr.Button("📤 Đăng lên Facebook", variant="primary")
                p_status = gr.Textbox(label="Trạng thái", lines=2, interactive=False)
            with gr.Column(scale=1):
                p_preview = gr.Video(label="Xem trước video sẽ đăng", interactive=False, height=420)
                gr.Markdown(
                    "### 🔑 Cách lấy Page ID & Token\n"
                    "1. Vào **developers.facebook.com** → tạo App (loại Business).\n"
                    "2. Mở **Graph API Explorer**, chọn App + chọn **Page của bạn**.\n"
                    "3. Cấp quyền: `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`.\n"
                    "4. Bấm **Generate Access Token** → copy dán vào ô Token.\n"
                    "5. **Page ID**: ở trang Page → Giới thiệu/About, hoặc gọi `me/accounts` trong Explorer.\n"
                    "6. Nên đổi sang **token dài hạn (~60 ngày)** để đỡ phải lấy lại.\n\n"
                    "*⚠️ Đừng đăng dồn dập nhiều video/giờ — FB dễ hạn chế Page.*"
                )

        # =================== TAB 4: KENH LAM LAN LUOT ===================
        with gr.Tab("📺 Kênh (làm lần lượt)"):
          gr.Markdown("Lấy video **CŨ NHẤT trước**, làm vài video mỗi lượt, **nhớ đã làm tới đâu**. "
                      "Bấm chạy lần nữa = làm tiếp video kế.\n\n"
                      "• **Bilibili / YouTube / TikTok**: dán **1 link kênh** → tự liệt kê.\n"
                      "• **Douyin** (chặn duyệt kênh): **dán nhiều link video** — mỗi dòng 1 link, **cũ nhất ở trên**.")
          with gr.Row():
            with gr.Column(scale=1):
                c_url = gr.Textbox(label="Link KÊNH (1 dòng) HOẶC danh sách link douyin (nhiều dòng, cũ nhất ở trên)",
                                   placeholder="Kênh: https://space.bilibili.com/...\n— hoặc —\nhttps://v.douyin.com/aaa/\nhttps://v.douyin.com/bbb/\nhttps://v.douyin.com/ccc/",
                                   lines=4)
                with gr.Row():
                    c_count = gr.Number(value=3, precision=0, label="Số video mỗi lượt (2-3 là vừa)")
                    c_name = gr.Textbox(label="Tiền tố tên file", value="kenh")
                c_mode = gr.Radio(["Lồng tiếng Việt", "Chỉ phụ đề Việt", "Giữ nguyên gốc (nhạc gốc)"],
                                  value="Lồng tiếng Việt", label="Kiểu xử lý")
                c_voice = gr.Dropdown(choices=VOICES, value=DEFAULT_VOICE, label="Giọng đọc")
                with gr.Row():
                    c_aspect = gr.Dropdown(["9:16", "16:9", "1:1"], value="9:16", label="Tỉ lệ khung")
                    c_quality = gr.Dropdown(choices=QUALITIES, value=1080, label="Độ nét")
                c_refresh = gr.Checkbox(value=False,
                    label="🔄 Cập nhật lại danh sách kênh (tick lần ĐẦU, hoặc khi kênh có video mới)")
                with gr.Row():
                    c_check = gr.Button("📊 Xem tiến độ")
                    c_run_btn = gr.Button("▶ Làm tiếp lượt này", variant="primary")
                c_status = gr.Textbox(label="Tiến độ", lines=2, interactive=False)
            with gr.Column(scale=1):
                c_files = gr.Files(label="⬇️ Video đã tạo (trong output/)")
                c_log = gr.Textbox(label="Nhật ký", lines=16, max_lines=16)
          gr.Markdown("*Mẹo: lần đầu TICK 'Cập nhật danh sách' để tải list kênh. Các lượt sau bỏ tick "
                      "cho nhanh. Tiến độ lưu tự động — tắt tool mở lại vẫn nhớ.*")

    # ---- Wiring ----
    # Tab kenh lam lan luot
    c_check.click(_channel_progress, inputs=[c_url, c_name], outputs=[c_status])
    c_run_btn.click(_run_channel,
                    inputs=[c_url, c_count, c_name, c_voice, c_mode, c_aspect, c_quality, c_refresh],
                    outputs=[c_log, c_files, c_status])

    # Tab dang FB
    p_refresh.click(_refresh_videos, outputs=[p_video])
    p_video.change(_load_caption, inputs=[p_video], outputs=[p_caption])
    p_video.change(lambda v: v, inputs=[p_video], outputs=[p_preview])
    p_check.click(_check_fb, inputs=[p_page_id, p_token], outputs=[p_status])
    p_post.click(_post_fb, inputs=[p_video, p_page_id, p_token, p_caption, p_reel],
                 outputs=[p_status])

    preview_btn.click(_preview_voice, inputs=[voice, rate_pct, pitch_hz], outputs=[preview_audio])
    a_preview_btn.click(_preview_voice, inputs=[a_voice, gr.State(0), gr.State(0)], outputs=[a_preview_audio])

    # Don dep o dia: bam Don dep -> hien hop xac nhan; Huy -> an; Xac nhan -> xoa
    clear_btn.click(lambda: (gr.update(visible=True), ""),
                    outputs=[confirm_box, clear_status])
    confirm_no.click(lambda: gr.update(visible=False), outputs=[confirm_box])
    confirm_yes.click(_clear_disk, inputs=[clear_output_cb], outputs=[clear_status]).then(
        lambda: gr.update(visible=False), outputs=[confirm_box])

    # Banner: chi hien 2 o chu khi tick "Bat banner"
    banner.change(lambda v: (gr.update(visible=v), gr.update(visible=v)),
                  inputs=[banner], outputs=[banner_title, banner_label])

    # Chon ti le 16:9 (video ngang) -> tu dong BAT banner + hien 2 o chu.
    # Ti le 9:16 / 1:1 (doc/vuong) -> TU TAT banner (banner chi danh cho video ngang).
    def _aspect_banner(asp):
        on = (asp == "16:9")
        return (gr.update(value=on), gr.update(visible=on), gr.update(visible=on))
    aspect.change(_aspect_banner, inputs=[aspect],
                  outputs=[banner, banner_title, banner_label])

    # Nhan goc cua 3 nut chay (de khoi phuc sau khi chay xong)
    _BTN_RUN = "▶ Chạy (dịch + ghép thẳng vào video)"
    _BTN_STEP1 = "✋ Bước 1: Dịch trước (chưa ghép)"
    _BTN_STEP2 = "▶ Bước 2: Tiếp tục ghép video"
    _run_chain_btns = [run_btn, tl_btn, tl_continue]

    # Khi BAT KY nut nao dang chay -> khoa CA 3 nut (nut dang chay hien spinner),
    # chay xong -> mo lai ca 3. Tranh bam chong cheo nhieu video cung luc (de OOM GPU).
    def _lock_run():    # nut Chay
        return (gr.update(value="⏳ Đang chạy...", interactive=False),
                gr.update(interactive=False), gr.update(interactive=False))

    def _lock_step1():  # nut Buoc 1
        return (gr.update(interactive=False),
                gr.update(value="⏳ Đang dịch...", interactive=False),
                gr.update(interactive=False))

    def _lock_step2():  # nut Buoc 2
        return (gr.update(interactive=False), gr.update(interactive=False),
                gr.update(value="⏳ Đang ghép...", interactive=False))

    def _unlock_all():  # mo lai ca 3 (giu nguyen an/hien cua Buoc 2)
        return (gr.update(value=_BTN_RUN, interactive=True),
                gr.update(value=_BTN_STEP1, interactive=True),
                gr.update(value=_BTN_STEP2, interactive=True))

    # Nut Chay: khoa 3 nut + cuon len dau -> chay -> mo lai 3 nut
    # (js= cuon trang tach RIENG: gan js vao click co .then gay bug Gradio
    #  "Parameter `interrupted` is not a valid keyword argument")
    run_btn.click(None, js="() => window.scrollTo({top: 0, behavior: 'smooth'})")
    run_btn.click(
        _lock_run, outputs=_run_chain_btns,
    ).then(
        _run,
        inputs=[url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
                grade, mirror, speed, normalize,
                trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
                gr.State("normal"), gr.State(""), gr.State(""), subtitle_only,
                hook_secs, banner, banner_title, banner_label, raw_mode, crf,
                translate_ai_cb, sub_box, sub_cover, use_ocr, ocr_region, gpu_encode,
                ocr_top_line, source_lang],
        outputs=[out_video, out_files, out_seo, out_log],
        show_progress_on=[prog_area],
    ).then(
        _unlock_all, outputs=_run_chain_btns,
    )

    # 2 BUOC: Buoc 1 chi dich -> hien ban dich de sua; Buoc 2 ghep video
    _step_inputs = [url, name, model, voice, rate_pct, pitch_hz, auto_gender, sub, sub_size,
                    keep_music, music_vol, crop, delogo, batch, unique, aspect, quality, fps,
                    grade, mirror, speed, normalize,
                    trim_silence, hook, auto_hook, cta, seo, seo_file, seo_ai, gemini_model,
                    gr.State("normal"), gr.State(""), gr.State(""), subtitle_only,
                    hook_secs, banner, banner_title, banner_label, raw_mode, crf,
                    translate_ai_cb, sub_box, sub_cover, use_ocr, ocr_region, gpu_encode,
                    ocr_top_line, source_lang]
    tl_btn.click(
        _lock_step1, outputs=_run_chain_btns,
    ).then(
        _run_translate,
        inputs=_step_inputs,
        outputs=[tl_edit, tl_ref, tl_continue, tl_name, out_log, banner_title],
        show_progress_on=[prog_area],
    ).then(
        _unlock_all, outputs=_run_chain_btns,
    )
    # Buoc 2 nhan ban dich da luu + OPTION MOI tu giao dien (bo url/name/batch khoi _step_inputs)
    # -> doi ti le/grade/giong... roi bam lai de TAO LAI video, KHONG dich lai.
    _resume_inputs = [url, name, tl_edit] + _step_inputs[2:13] + _step_inputs[14:]
    tl_continue.click(None, js="() => window.scrollTo({top: 0, behavior: 'smooth'})")
    tl_continue.click(
        _lock_step2, outputs=_run_chain_btns,
    ).then(
        _run_resume,
        inputs=_resume_inputs,
        outputs=[out_video, out_files, out_seo, out_log],
        show_progress_on=[prog_area],
    ).then(
        _unlock_all, outputs=_run_chain_btns,
    )

    # Affiliate: nhieu thiet lap bat san qua gr.State, chi lo cac o quan trong
    a_run_btn.click(
        _run,
        inputs=[a_url, a_name, gr.State("medium"), a_voice, gr.State(0), gr.State(0),
                gr.State(False), a_sub, gr.State(12), a_keep_music, gr.State(0.55),
                gr.State(0.0), a_delogo, a_batch, gr.State(True), a_aspect,
                a_quality, gr.State(0), gr.State(False), a_mirror, gr.State(1.0),
                gr.State(True), gr.State(True), gr.State(""), gr.State(True), a_cta,
                gr.State(True), gr.State(False), gr.State(True), gr.State(""),
                gr.State("affiliate"), a_brand, a_promo, a_sub_only,
                gr.State(3.0), gr.State(False), gr.State(""), gr.State(""),
                a_raw, gr.State(23), gr.State(True), gr.State(True),
                gr.State(False), gr.State(False),
                gr.State(0.60), gr.State(True), gr.State(False), a_product_info,
                gr.State("zh")],
        outputs=[a_video, a_files, a_seo, a_log],
        show_progress_on=[a_prog],
    )

    # Cuon dong bo 2 o "Chu Trung goc" <-> "Ban dich Viet" de doi chieu tung dong.
    _SYNC_SCROLL_JS = """
    () => {
      function attach() {
        const a = document.querySelector('#dich_ref textarea');
        const b = document.querySelector('#dich_edit textarea');
        if (!a || !b) { setTimeout(attach, 800); return; }
        if (a.dataset.synced) return;
        a.dataset.synced = b.dataset.synced = '1';
        let lock = false;
        const mk = (src, dst) => () => {
          if (lock) return; lock = true;
          dst.scrollTop = src.scrollTop;
          requestAnimationFrame(() => { lock = false; });
        };
        a.addEventListener('scroll', mk(a, b));
        b.addEventListener('scroll', mk(b, a));
      }
      attach();
    }
    """
    demo.load(js=_SYNC_SCROLL_JS)

if __name__ == "__main__":
    demo.launch(inbrowser=True)
