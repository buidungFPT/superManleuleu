#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
remake.py - Tool remake video Trung Quoc (douyin/bilibili/...) sang tieng Viet.

Pipeline:
  1. Tai video                     (yt-dlp)
  2. Tach audio                    (ffmpeg)
  3. Nhan dang giong noi           (faster-whisper, tieng Trung -> text + timestamp)
  4. Dich Trung -> Viet            (Google Translate qua deep-translator, mien phi)
  5. Long tieng Viet (TTS)         (edge-tts)
  6. (Tuy chon) Tach & giu nhac nen goc  (Demucs)
  7. Tao phu de Viet (.srt)
  8. Ghep video + audio moi (+ phu de, + xoa watermark)  (ffmpeg)

Cach dung:
  python remake.py "<link>"
  python remake.py "<link>" --keep-music --crop 0.06 --voice vi-VN-NamMinhNeural
  python remake.py "<link kenh>" --batch 5            # xu ly 5 video moi nhat cua kenh
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

# Console Windows mac dinh cp1252 -> ep UTF-8 de in duoc tieng Trung/Viet
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ---- Cau hinh duong dan cong cu ----
ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
OUTPUT = ROOT / "output"


def _find_ffmpeg():
    from shutil import which
    ff, fp = which("ffmpeg"), which("ffprobe")
    if ff and fp:
        return ff, fp
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if base.exists():
        cands = list(base.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"))
        if cands:
            b = cands[0].parent
            return str(b / "ffmpeg.exe"), str(b / "ffprobe.exe")
    return "ffmpeg", "ffprobe"

FFMPEG, FFPROBE = _find_ffmpeg()

DEFAULT_VOICE = "vi-VN-HoaiMyNeural"   # giong nu
MALE_VOICE = "vi-VN-NamMinhNeural"     # giong nam


@dataclass
class Options:
    model: str = "medium"
    lang: str = "zh"
    voice: str = DEFAULT_VOICE
    rate: str = "+0%"             # toc do giong doc, vd "+10%", "-15%"
    pitch: str = "+0Hz"          # cao do giong doc, vd "+20Hz", "-30Hz"
    auto_gender: bool = False     # tu nhan giong nam/nu -> long tieng tuong ung
    voice_male: str = MALE_VOICE
    voice_female: str = DEFAULT_VOICE
    tts_engine: str = "edge"      # "edge" (Microsoft, free) hoac "fpt" (FPT.AI, giong Viet native, can FPT_API_KEY)
    fpt_voice: str = "banmai"     # giong FPT: banmai/thuminh/lannhi/leminh/myan/giahuy/ngoclam/linhsan/minhquang
    fpt_speed: int = 0            # toc do FPT: -3..3 (0 = binh thuong)
    sub: bool = True              # burn phu de
    sub_size: int = 12            # co chu phu de (nho ~ 10-12, lon ~ 18+)
    sub_box: bool = True          # phu de chu DEN tren nen TRANG (True) hay chu trang vien den (False)
    sub_cover: bool = True        # che phu de Trung goc bang LAM MO (blur) dai day + dat phu de Viet len (chong lo reup)
    subtitle_only: bool = False   # CHI them phu de Viet, GIU nguyen tieng/nhac goc (khong long tieng)
    raw_mode: bool = False        # GIU NGUYEN goc: khong STT/dich/long tieng/phu de/hook (chi chinh hinh + overlay)
    use_ocr: bool = True          # doc phu de Trung CHAY SAN tren hinh (OCR) thay vi nghe am thanh; rong -> tu chuyen sang nghe
    ocr_region: float = 0.80      # vung quet chu tu day len: 0.80 = quet 20% duoi (ne watermark cot doc ben le); ha thap -> quet rong hon (chu nam cao). Luon chi giu cum chu THAP NHAT
    keep_music: bool = False      # giu nhac nen goc (Demucs)
    music_vol: float = 0.55       # am luong nhac nen khi tron
    crop: float = 0.0             # ty le crop moi canh (0.06 = cat 6% vien) de xoa watermark vien
    delogo: str = ""              # "x:y:w:h" - xoa logo o vi tri co dinh
    # --- Toi uu dang len nen tang (chong trung lap fingerprint + chuan hoa) ---
    scale: str = ""               # "1080x1920" - chuan hoa khung 9:16 (fill, khong meo)
    fps: int = 0                  # doi fps (vd 30). 0 = giu nguyen
    grade: bool = False           # chinh mau nhe (eq) + lam net -> doi pixel
    mirror: bool = False          # lat ngang (doi fingerprint manh; coi chung chu/so bi nguoc)
    speed: float = 1.0            # doi toc do nhe (vd 1.04) -> doi so frame/thoi luong
    normalize_audio: bool = True  # chuan hoa do to chuan nen tang (loudnorm ~ -14 LUFS)
    strip_meta: bool = True       # xoa metadata goc
    crf: int = 23                 # muc nen x264: thap=net+nang, cao=nhe+giam net. 23 = can bang dep/nhe
    preset: str = "fast"          # toc do encode: slow=file nho hon, fast=nhanh hon. "fast" can bang
    gpu_encode: bool = True       # nen video bang GPU (NVENC) thay vi CPU (x264); GPU loi -> tu lui ve x264
    audio_kbps: int = 128         # bitrate audio (128k du tot, nhe hon 160k)
    clean_work: bool = True       # xoa SACH work/<name> sau khi xuat xong (SEO da luu rieng ra output/<name>.seo.txt)
    # --- Tang tuong tac / SEO ---
    trim_silence: bool = False    # cat khoang lang dau video -> vao thang noi dung
    hook: str = ""                # chu hook chen 3s dau (de trong = khong)
    auto_hook: bool = False       # tu sinh hook tu noi dung (neu hook de trong)
    hook_secs: float = 3.0
    hook_color: str = "orange"    # mau chu hook (vien den quanh chu)
    cta: str = ""                 # chu keu goi cuoi video (de trong = khong)
    cta_secs: float = 3.0
    seo: bool = False             # tao goi SEO (de hien tren giao dien)
    seo_file: bool = False        # ngoai hien thi, con luu thanh file output/<name>.txt
    seo_ai: bool = True           # dung Gemini neu co GEMINI_API_KEY, khong thi heuristic
    translate_ai: bool = True      # dich bang Gemini (sat nghia, tu nhien) neu co key; khong thi Google
    gemini_model: str = ""        # mac dinh lay tu env GEMINI_MODEL hoac gemini-2.5-flash
    seo_style: str = "normal"     # "normal" | "affiliate" (caption chot don ban hang)
    # --- Affiliate ---
    brand: str = ""               # ten shop/@handle, hien nho o goc xuyen suot video
    promo: str = ""               # chu gia/khuyen mai, vd "Chi 99k", "Giam 50%"
    # --- Banner kieu "review phim" (cho video NGANG 16:9) ---
    banner: bool = False          # chen 2 thanh mau tren/duoi (letterbox) + chu
    banner_title: str = ""        # chu thanh TREN (title giat tit). De trong = khong hien
    banner_label: str = ""        # chu thanh DUOI (nhan kenh co dinh). De trong = khong hien
    banner_color: str = "#F5C518" # mau 2 thanh (mac dinh vang)


def apply_unique_preset(opts: "Options"):
    """Bat goi toi uu chong trung lap + chuan hoa, chi cho gia tri chua chinh tay."""
    if opts.crop == 0.0:
        opts.crop = 0.05
    if not opts.scale:
        opts.scale = "1080x1920"
    if opts.fps == 0:
        opts.fps = 30
    opts.grade = True
    if abs(opts.speed - 1.0) <= 0.001:
        opts.speed = 1.04
    # mirror KHONG bat mac dinh (tranh lat chu/so); bat tay bang --mirror neu muon
    return opts


def resolve_scale(aspect, quality):
    """Tinh chuoi 'WxH' tu ty le khung + do net (canh ngan).
    aspect: '9:16' | '16:9' | '1:1' | '' (giu nguyen)
    quality: canh ngan tinh bang pixel: 720, 1080, 1440(2K), 2160(4K). 0 = auto."""
    if not aspect or not quality:
        return ""
    s = int(quality)
    def even(n):
        n = int(round(n))
        return n if n % 2 == 0 else n + 1
    if aspect == "9:16":
        w, h = s, s * 16 / 9
    elif aspect == "16:9":
        w, h = s * 16 / 9, s
    elif aspect == "1:1":
        w, h = s, s
    else:
        return ""
    return f"{even(w)}x{even(h)}"


def log(msg):
    print(f"[remake] {msg}", flush=True)


def run(cmd, cwd=None):
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if res.returncode != 0:
        sys.stderr.write(res.stdout or "")
        sys.stderr.write(res.stderr or "")
        raise RuntimeError(f"Lenh that bai ({res.returncode}): {' '.join(str(c) for c in cmd[:4])} ...")
    return res


def ffprobe_duration(path):
    res = run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
               "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0


def ffprobe_wh(path):
    res = run([FFPROBE, "-v", "error", "-select_streams", "v:0",
               "-show_entries", "stream=width,height",
               "-of", "csv=s=x:p=0", str(path)])
    try:
        w, h = res.stdout.strip().split("x")
        return int(w), int(h)
    except Exception:
        return 0, 0


# ---------------- Buoc 1: Tai video ----------------
def _normalize_url(url):
    """Chuan hoa link: trich link http tu doan chia se douyin, doi feed modal_id."""
    import re
    url = url.strip().lstrip("﻿").strip()
    # Nguoi dung hay dan ca cum "6.69 复制打开抖音...https://v.douyin.com/xxx/ U@Y..."
    # -> trich link http dau tien
    m = re.search(r"https?://[^\s]+", url)
    if m:
        cleaned = m.group(0).rstrip(".,;)]}")
        if cleaned != url:
            log(f"  Trich link tu doan chia se: {cleaned}")
        url = cleaned
    # Douyin feed: jingxuan?modal_id=<id> -> /video/<id>
    m = re.search(r"douyin\.com/.*[?&]modal_id=(\d+)", url)
    if m:
        new = f"https://www.douyin.com/video/{m.group(1)}"
        log(f"  Doi link douyin -> {new}")
        return new
    return url


def _cookie_attempts():
    """Lan luot cac cach lay cookie khi tai that bai (Douyin hay can cookie moi).
    Uu tien FILE cookies.txt (tin cay nhat tren Windows vi Chrome/Edge ma hoa
    App-Bound/DPAPI nen --cookies-from-browser thuong that bai)."""
    files = []
    env_file = os.environ.get("YTDLP_COOKIES", "").strip()
    if env_file:
        files.append(env_file)
    files.append(str(ROOT / "cookies.txt"))          # mac dinh: tha cookies.txt vao thu muc tool
    for f in files:
        if f and Path(f).exists():
            yield (f"file cookie ({Path(f).name})", ["--cookies", f])
    # Muon truc tiep tu trinh duyet — chi chay duoc tren may KHONG bi App-Bound encryption
    browser = os.environ.get("YTDLP_BROWSER", "").strip().lower()
    for b in ([browser] if browser else ["firefox", "chrome", "edge", "brave"]):
        if b:
            yield (f"cookie tu {b}", ["--cookies-from-browser", b])


# UA dien thoai: trang share iesdouyin tra ve du lieu video day du khi UA la mobile
_DY_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")


def _douyin_cookie_header():
    """Doc cookies.txt (Netscape) -> chuoi 'k=v; ...' cho cac cookie domain douyin (neu co)."""
    files = []
    env_file = os.environ.get("YTDLP_COOKIES", "").strip()
    if env_file:
        files.append(env_file)
    files.append(str(ROOT / "cookies.txt"))
    for f in files:
        pf = Path(f)
        if not pf.exists():
            continue
        cks = []
        for ln in pf.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.startswith("#") or not ln.strip():
                continue
            parts = ln.split("\t")
            if len(parts) >= 7 and "douyin" in parts[0]:
                cks.append(f"{parts[5]}={parts[6]}")
        if cks:
            return "; ".join(cks)
    return ""


def _douyin_id(url):
    """Lay aweme_id tu link douyin (ke ca link rut gon v.douyin.com -> theo redirect)."""
    import urllib.request
    m = re.search(r"/video/(\d+)", url) or re.search(r"[?&](?:modal_id|aweme_id)=(\d+)", url)
    if m:
        return m.group(1)
    try:  # link rut gon: theo redirect lay link day du
        req = urllib.request.Request(url, headers={"User-Agent": _DY_UA})
        r = urllib.request.urlopen(req, timeout=20)
        m = re.search(r"/video/(\d+)", r.geturl()) or re.search(r"(\d{15,})", r.geturl())
        if m:
            return m.group(1)
    except Exception:
        pass
    m = re.search(r"(\d{15,})", url)
    return m.group(1) if m else None


def _douyin_direct_url(url):
    """Vong qua API web bi chan: doc trang share iesdouyin -> link mp4 truc tiep (bo watermark).
    Tra (mp4_url, tieu_de) hoac (None, None)."""
    import json
    import urllib.request
    import gzip
    vid = _douyin_id(url)
    if not vid:
        return None, None
    headers = {"User-Agent": _DY_UA, "Accept-Encoding": "gzip"}
    ck = _douyin_cookie_header()
    if ck:
        headers["Cookie"] = ck
    try:
        req = urllib.request.Request(
            f"https://www.iesdouyin.com/share/video/{vid}/", headers=headers)
        r = urllib.request.urlopen(req, timeout=25)
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        html = raw.decode("utf-8", "replace")
    except Exception as e:
        log(f"  Douyin: khong doc duoc trang share ({str(e)[:50]}).")
        return None, None
    m = (re.search(r'_ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>', html, re.S)
         or re.search(r'_ROUTER_DATA\s*=\s*(\{.*\})', html, re.S))
    if not m:
        return None, None
    try:
        data = json.loads(m.group(1))
    except Exception:
        return None, None
    play, title = [], [None]

    def walk(o):
        if isinstance(o, dict):
            pa = o.get("play_addr")
            if isinstance(pa, dict):
                ul = pa.get("url_list") or pa.get("urlList") or []
                if ul:
                    play.append(ul[0])
            if title[0] is None and isinstance(o.get("desc"), str) and o["desc"].strip():
                title[0] = o["desc"].strip()
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    if not play:
        return None, None
    purl = play[0]
    if purl.startswith("//"):
        purl = "https:" + purl
    purl = purl.replace("/playwm/", "/play/")   # bo logo watermark Douyin
    # Trang share mac dinh tra 720p, nhung video goc thuong 1080p -> ep ratio=1080p de lay
    # ban net nhat; neu link 1080p hong thi lui ve link goc (720p).
    urls = []
    hi = re.sub(r"(?i)ratio=[^&]+", "ratio=1080p", purl) if "ratio=" in purl else purl
    for u in (hi, purl):
        if u and u not in urls:
            urls.append(u)
    return urls, title[0]


def _download_stream(url, dst):
    """Tai 1 file mp4 truc tiep (stream) ve dst. Tra True neu OK."""
    import urllib.request
    import shutil
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _DY_UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            if getattr(r, "status", 200) != 200:
                return False
            with open(dst, "wb") as f:
                shutil.copyfileobj(r, f, length=1024 * 256)
    except Exception as e:
        log(f"  Tai truc tiep loi: {str(e)[:60]}")
        return False
    return dst.exists() and dst.stat().st_size > 100000


def download(url, workdir):
    log("Buoc 1: Tai video...")
    url = _normalize_url(url)
    p = Path(url)
    if p.exists() and p.is_file():
        log(f"  Dung file local: {p}")
        return p
    # Xoa file nguon cu: neu khong, yt-dlp thay file da ton tai se BO QUA tai
    # -> chay lai tao ra video CU. (loi khi dung cung 1 ten cho link khac)
    for old in workdir.glob("source.*"):
        try:
            old.unlink()
        except Exception:
            pass
    out_tpl = str(workdir / "source.%(ext)s")
    base = [sys.executable, "-m", "yt_dlp", "-f", "bv*+ba/b", "--force-overwrites",
            "--merge-output-format", "mp4", "-o", out_tpl]

    def _got_video():
        vids = [v for v in workdir.glob("source.*")
                if v.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
        return vids[0] if vids else None

    def _try(extra):
        r = subprocess.run(base + extra + [url], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    # DOUYIN: API web cua yt-dlp dang hong (thieu chu ky a_bogus) -> UU TIEN tai tu
    # trang share iesdouyin (lay link CDN truc tiep, bo watermark). On dinh hon nhieu.
    if "douyin" in url.lower():
        try:
            direct_urls, _title = _douyin_direct_url(url)
        except Exception as e:
            direct_urls = None
            log(f"  Douyin resolver loi: {str(e)[:60]}")
        if direct_urls:
            log("  Douyin: lay link tu trang share (bo qua API web bi chan)...")
            dst = workdir / "source.mp4"
            for u in direct_urls:                      # uu tien 1080p, lui ve 720p neu hong
                if _download_stream(u, dst):
                    w, h = ffprobe_wh(dst)
                    log(f"  Tai xong: source.mp4 ({w}x{h}, ~{dst.stat().st_size // 1048576} MB).")
                    return dst
            log("  Tai truc tiep khong duoc -> thu yt-dlp.")

    # Lan 1: tai thang (khong cookie) — nhanh, du cho phan lon link
    code, out = _try([])
    if code == 0 and _got_video():
        return _got_video()

    # That bai: thu lan luot cac cach lay cookie (Douyin hay can cookie moi)
    if "cookie" in out.lower() or "douyin" in url.lower():
        log("  Tai thang khong duoc (co the thieu cookie) -> thu muon cookie...")
        for label, extra in _cookie_attempts():
            log(f"  Thu {label}...")
            code2, out2 = _try(extra)
            if code2 == 0 and _got_video():
                log(f"  OK — tai duoc bang {label}.")
                return _got_video()

    sys.stderr.write(out)
    raise RuntimeError(
        "Khong tai duoc video. Voi Douyin: API web cua yt-dlp dang bi chan; tool da thu\n"
        "  doc trang share nhung khong duoc (video co the rieng tu/da xoa, hoac mang chan).\n"
        "  Thu lai, hoac tai tay file mp4 roi keo vao tool (ho tro file local).")


def get_channel_videos(channel_url, limit):
    """Lay <limit> URL video moi nhat tu 1 kenh/playlist."""
    channel_url = channel_url.strip().lstrip("﻿").strip()
    log(f"Liet ke {limit} video moi nhat tu kenh...")
    res = run([sys.executable, "-m", "yt_dlp", "--flat-playlist",
               "-I", f"1:{limit}", "--print", "%(url)s", channel_url])
    urls = [ln.strip() for ln in res.stdout.splitlines() if ln.strip().startswith("http")]
    log(f"  Tim thay {len(urls)} video.")
    return urls


def get_channel_videos_ordered(channel_url, oldest_first=True):
    """Liet ke TOAN BO video cua kenh. oldest_first=True -> video CU NHAT truoc.
    (Kenh mac dinh tra moi nhat truoc, nen dao nguoc = cu nhat truoc.)"""
    channel_url = channel_url.strip().lstrip("﻿").strip()
    log("Liet ke toan bo video tu kenh (kenh lon co the lau)...")
    res = run([sys.executable, "-m", "yt_dlp", "--flat-playlist",
               "--print", "%(url)s", channel_url])
    urls = [ln.strip() for ln in res.stdout.splitlines() if ln.strip().startswith("http")]
    if oldest_first:
        urls = urls[::-1]
    log(f"  Tong cong {len(urls)} video.")
    return urls


# ---------------- Buoc 2: Tach audio ----------------
def extract_audio(video, workdir):
    log("Buoc 2: Tach audio...")
    wav = workdir / "audio16k.wav"
    run([FFMPEG, "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    return wav


# ---------------- Buoc 3: Nhan dang giong noi ----------------
def _enable_cuda_dlls():
    try:
        # pyrefly: ignore [missing-import]
        import nvidia
        bin_dirs = []
        for nv_root in map(Path, nvidia.__path__):
            for dll_dir in nv_root.glob("*/bin"):
                os.add_dll_directory(str(dll_dir))
                bin_dirs.append(str(dll_dir))
        if bin_dirs:
            os.environ["PATH"] = os.pathsep.join(bin_dirs) + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


def transcribe(wav, model_size, lang):
    log(f"Buoc 3: Nhan dang giong noi (model={model_size})...")
    _enable_cuda_dlls()
    # pyrefly: ignore [missing-import]
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel(model_size, device="cuda", compute_type="int8")
        device = "cuda"
    except Exception as e:
        log(f"  Khong dung duoc GPU ({e}). Chuyen sang CPU...")
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        device = "cpu"
    log(f"  Dang chay tren: {device}")

    # word_timestamps: lay moc theo TUNG TU -> phu de hien dung luc nhan vat noi.
    # VAD nhe tay + nguong no_speech thap -> BAT them cau ngan/nho tieng (do sot it hon).
    segments, _ = model.transcribe(
        str(wav), language=lang, beam_size=5, word_timestamps=True,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=300, threshold=0.35),
        no_speech_threshold=0.50,
        condition_on_previous_text=False,
    )
    out = []
    for s in segments:
        text = s.text.strip()
        if not text:
            continue
        start, end = float(s.start), float(s.end)
        words = [w for w in (getattr(s, "words", None) or []) if w.word.strip()]
        if words:
            # cat dung tu dau tien -> tu cuoi cung (bo khoang lang Whisper gop vao)
            start = float(words[0].start)
            end = float(words[-1].end)
        # An toan: Whisper doi khi gop ca khoang lang dai vao 1 doan -> phu de hien lau.
        # Chan do dai hien theo so ky tu (vd cau ngan khong hien toi 40s).
        max_dur = max(1.5, len(text) * 0.25)
        if end - start > max_dur:
            end = start + max_dur
        out.append({"start": start, "end": end, "text": text})
        print(f"    [{start:6.1f}-{end:6.1f}] {text}", flush=True)
    log(f"  Tong cong {len(out)} doan thoai.")
    return out


# ---------------- Nhan dien gioi tinh qua cao do (F0) ----------------
def _estimate_f0(x, sr, fmin=70, fmax=300, thresh=0.15):
    """Uoc luong cao do (F0) 1 khung bang thuat toan YIN (chong loi octave)."""
    # pyrefly: ignore [missing-import]
    import numpy as np
    x = x.astype(np.float64)
    x = x - x.mean()
    W = x.size
    if W < int(sr * 0.03) or np.max(np.abs(x)) < 1e-4:
        return 0.0
    tau_min = max(1, int(sr / fmax))
    tau_max = min(int(sr / fmin), W // 2)
    if tau_max <= tau_min:
        return 0.0
    # 1. Ham hieu (difference function)
    d = np.zeros(tau_max + 1)
    for tau in range(1, tau_max + 1):
        diff = x[: W - tau] - x[tau:W]
        d[tau] = np.dot(diff, diff)
    # 2. Chuan hoa trung binh tich luy (CMNDF)
    run = np.cumsum(d[1:])
    dp = np.ones(tau_max + 1)
    taus = np.arange(1, tau_max + 1)
    dp[1:] = d[1:] * taus / np.where(run == 0, 1e-9, run)
    # 3. Nguong tuyet doi: lay tau dau tien (lag nho) duoi nguong va la day cuc bo
    cand = 0
    for tau in range(tau_min, tau_max):
        if dp[tau] < thresh and dp[tau] <= dp[tau + 1]:
            cand = tau
            break
    if cand == 0:
        cand = int(np.argmin(dp[tau_min:tau_max + 1])) + tau_min
        if dp[cand] > 0.5:   # khong du tuan hoan -> khong phai giong noi
            return 0.0
    return sr / cand


def detect_genders(wav16k, segments, opts):
    """Gan opts.voice_male/female cho tung doan dua tren cao do trung vi."""
    log("  Nhan dien giong nam/nu theo cao do...")
    # pyrefly: ignore [missing-import]
    import numpy as np, soundfile as sf
    audio, sr = sf.read(str(wav16k), dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    frame = int(sr * 0.04)  # khung 40ms
    for s in segments:
        a, b = int(s["start"] * sr), int(s["end"] * sr)
        clip = audio[max(0, a):min(len(audio), b)]
        f0s = []
        for i in range(0, max(0, len(clip) - frame), frame):
            f = _estimate_f0(clip[i:i + frame], sr)
            if f > 0:
                f0s.append(f)
        if f0s:
            med = float(np.median(f0s))
            # nguong ~190Hz: duoi = nam, tren = nu (hop ca giong that lan TTS)
            s["gender"] = "male" if med < 190 else "female"
            s["voice"] = opts.voice_male if med < 190 else opts.voice_female
        else:
            s["gender"] = "?"
            s["voice"] = opts.voice
        print(f"    [{s['start']:6.1f}] {s.get('gender'):>6} -> {s['voice']}", flush=True)
    return segments


# ---------------- LLM dung chung (Groq uu tien -> Gemini) ----------------
def _groq_complete(prompt, key, model):
    """Goi Groq (OpenAI-compatible) -> tra text."""
    # pyrefly: ignore [missing-import]
    import requests
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "temperature": 0.2,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=120,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Groq {r.status_code}: {r.text[:160]}")
    return r.json()["choices"][0]["message"]["content"] or ""


def _gemini_complete(prompt, key, model):
    """Goi Gemini -> tra text."""
    # pyrefly: ignore [missing-import]
    from google import genai
    client = genai.Client(api_key=key)
    resp = client.models.generate_content(model=model, contents=prompt)
    return resp.text or ""


def llm_available():
    return bool(os.environ.get("GROQ_API_KEY", "").strip()
                or os.environ.get("GEMINI_API_KEY", "").strip())


def _strip_think(s):
    """Bo khoi suy nghi <think>...</think> (model Qwen3) neu co, tra text sach."""
    if not s:
        return s
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S)
    s = re.sub(r"^.*?</think>", "", s, flags=re.S)  # phong khi thieu the mo
    return s.strip()


def _llm_text(prompt):
    """Goi LLM: uu tien Groq (free, thoang), khong duoc thi Gemini. Tra text. Loi het -> raise."""
    import time
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    providers = []
    if groq_key:
        providers.append(("Groq", groq_key,
                          os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"), _groq_complete))
    if gem_key:
        providers.append(("Gemini", gem_key,
                          os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"), _gemini_complete))
    if not providers:
        raise RuntimeError("Khong co GROQ_API_KEY / GEMINI_API_KEY")
    last = None
    for name, key, model, fn in providers:
        for attempt in range(3):
            try:
                return _strip_think(fn(prompt, key, model))
            except Exception as e:
                last = e
                s = str(e)
                wait = 10 * (attempt + 1) if ("429" in s or "RESOURCE_EXHAUSTED" in s
                                              or "rate" in s.lower()) else 3 * (attempt + 1)
                time.sleep(min(wait, 20))
    raise last


def _ai_translate_batch(lines):
    """Dich 1 lo cau thoai Trung -> Viet bang LLM (sat nghia, tu nhien, ngan gon).
    Tra list CUNG SO phan tu, dung thu tu; cau nao LLM khong tra -> None (de caller Google rieng).
    Parse theo so [n] nen lech dong KHONG lam hong ca lo. Loi mang/API -> raise."""
    numbered = "\n".join(f"[{i+1}] {t}" for i, t in enumerate(lines))
    prompt = (
        "Bạn là dịch giả phụ đề phim Trung Quốc sang tiếng Việt, dịch theo mạch hội thoại.\n"
        "TRƯỚC KHI DỊCH (tự nghĩ, KHÔNG in ra): đọc CẢ đoạn, xác định có những nhân vật nào và "
        "QUAN HỆ giữa họ (vợ-chồng, mẹ-con, anh-em, sếp-nhân viên...). Lưu ý 1 người có thể VỪA là "
        "con (với mẹ) VỪA là chồng (với vợ) — phải xét trong TỪNG câu họ đang nói với AI.\n"
        "Yêu cầu dịch:\n"
        "- DỊCH SÁT NGHĨA câu gốc, ĐÚNG ngữ cảnh thoại phim. TUYỆT ĐỐI không bịa, không thêm ý, không diễn giải dài.\n"
        "- TỰ NHIÊN như người Việt nói; NGẮN GỌN gần bằng độ dài câu gốc (để lồng tiếng/phụ đề).\n"
        "- XƯNG HÔ theo ĐÚNG người NGHE trong câu đó (chồng nói vợ: anh-em; con nói mẹ: con-mẹ; "
        "ông/bà-cháu, sếp-nhân viên, bạn bè...). Mặc định lịch sự đúng vai. "
        "CHỈ dùng 'mày/tao' khi nhân vật THỰC SỰ thô lỗ/giận dữ/thù địch.\n"
        "- Mỗi câu giữ NGUYÊN số thứ tự ở đầu.\n"
        f"Chỉ in ra ĐÚNG {len(lines)} dòng, MỖI DÒNG: [số] bản dịch. KHÔNG giải thích, KHÔNG gộp/bỏ dòng.\n"
        "/no_think\n\nCÁC CÂU:\n" + numbered
    )
    raw = (_llm_text(prompt) or "").strip()
    out = [None] * len(lines)

    # Cach 1: parse theo so thu tu [n] tung dong (ben vung nhat voi lech dong)
    n_hit = 0
    for m in re.finditer(r"\[(\d+)\]\s*(.+?)(?=\n\s*\[\d+\]|\Z)", raw, re.S):
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(lines):
            txt = m.group(2).strip().strip('"').strip()
            if txt and out[idx] is None:
                out[idx] = txt
                n_hit += 1

    # Cach 2 (du phong): neu khong bat duoc gi theo [n], thu JSON mang dung thu tu
    if n_hit == 0:
        a, b = raw.find("["), raw.rfind("]")
        if a != -1 and b > a:
            try:
                arr = json.loads(raw[a:b + 1])
                for i, x in enumerate(arr):
                    if i < len(lines):
                        out[i] = str(x).strip()
                n_hit = sum(1 for v in out if v)
            except Exception:
                pass

    if n_hit == 0:
        raise RuntimeError("LLM khong tra ve dong nao doc duoc")
    return out


def _has_cjk(s):
    """Con ky tu chu Han -> coi nhu CHUA dich xong."""
    return any("一" <= ch <= "鿿" for ch in (s or ""))


def translate_segments_ai(segments, batch=25):
    """Dich toan bo segment bang AI (Groq/Gemini) theo lo (giu ngu canh).
    Lo loi -> fallback Google. Cuoi cung QUET LAI cac doan chua dich -> dich lai."""
    prov = "Groq" if os.environ.get("GROQ_API_KEY", "").strip() else "Gemini"
    log(f"Buoc 4: Dich Trung -> Viet bang AI ({prov})...")
    # pyrefly: ignore [missing-import]
    from deep_translator import GoogleTranslator
    gt = None
    n_lo = (len(segments) + batch - 1) // batch
    for start in range(0, len(segments), batch):
        chunk = segments[start:start + batch]
        lines = [s["text"] for s in chunk]
        try:
            vis = _ai_translate_batch(lines)
        except Exception as e:
            log(f"  Lo {start//batch+1}/{n_lo} dich AI loi ({str(e)[:50]}) -> Google cho lo nay.")
            vis = [None] * len(lines)
        # Cau nao AI bo sot (None) -> Google RIENG cau do, KHONG bo ca lo
        n_miss = sum(1 for v in vis if not v)
        if n_miss:
            log(f"  Lo {start//batch+1}/{n_lo}: AI sot {n_miss}/{len(lines)} cau -> Google bu rieng.")
            if gt is None:
                gt = GoogleTranslator(source="zh-CN", target="vi")
            for k, v in enumerate(vis):
                if not v:
                    try:
                        vis[k] = gt.translate(lines[k]) or lines[k]
                    except Exception:
                        vis[k] = lines[k]
        for s, vi in zip(chunk, vis):
            s["vi"] = vi
            print(f"    {s['text']}  =>  {vi}", flush=True)

    # --- QUET LAI: doan nao rong hoac con chu Trung -> dich lai (AI roi Google) ---
    missed = [i for i, s in enumerate(segments) if not s.get("vi") or _has_cjk(s["vi"])]
    if missed:
        log(f"  Co {len(missed)} doan chua dich xong -> dich lai...")
        for st in range(0, len(missed), 15):
            grp = missed[st:st + 15]
            lines = [segments[i]["text"] for i in grp]
            try:
                vis = _ai_translate_batch(lines)
            except Exception:
                vis = None
            if vis and len(vis) == len(grp):
                for i, vi in zip(grp, vis):
                    if vi:  # bo qua cau AI van bo sot -> de Google lo sau bat
                        segments[i]["vi"] = vi
        # con sot -> Google tung cau
        still = [i for i in missed if not segments[i].get("vi") or _has_cjk(segments[i]["vi"])]
        if still:
            if gt is None:
                gt = GoogleTranslator(source="zh-CN", target="vi")
            for i in still:
                try:
                    out = gt.translate(segments[i]["text"])
                    if out:
                        segments[i]["vi"] = out
                except Exception:
                    pass
        log(f"  Da dich lai, con {sum(1 for i in missed if _has_cjk(segments[i].get('vi','')))} doan khong dich duoc.")
    return segments


def translate_segments(segments):
    log("Buoc 4: Dich Trung -> Viet...")
    import time
    # pyrefly: ignore [missing-import]
    from deep_translator import GoogleTranslator
    tr = GoogleTranslator(source="zh-CN", target="vi")
    for i, s in enumerate(segments):
        s["vi"] = None
        # Thu lai vai lan: video dai goi hang tram lan, Google free hay chan tam thoi
        for attempt in range(3):
            try:
                out = tr.translate(s["text"])
                if out:
                    s["vi"] = out
                    break
            except Exception as e:
                if attempt == 0:
                    log(f"  Doan {i} dich loi ({str(e)[:50]}), thu lai...")
                time.sleep(2 * (attempt + 1))
        if not s["vi"]:
            s["vi"] = s["text"]  # giu nguyen neu that bai han
        print(f"    {s['text']}  =>  {s['vi']}", flush=True)
    return segments


# ---------------- Buoc 5: TTS + SRT ----------------
def _srt_time(t):
    h = int(t // 3600); t -= h * 3600
    m = int(t // 60);   t -= m * 60
    s = int(t);         ms = int(round((t - s) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(segments, path):
    lines = []
    for i, s in enumerate(segments, 1):
        lines += [str(i), f"{_srt_time(s['start'])} --> {_srt_time(s['end'])}", s["vi"], ""]
    path.write_text("\n".join(lines), encoding="utf-8")


async def _synth(text, voice, out_path, rate="+0%", pitch="+0Hz"):
    # pyrefly: ignore [missing-import]
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(out_path))


def fpt_available():
    return bool(os.environ.get("FPT_API_KEY", "").strip())


def _fpt_synth(text, out_path, voice="banmai", speed=0):
    """Goi FPT.AI TTS (API chinh thuc). Tra ve URL mp3 (tao bat dong bo) -> tai ve out_path.
    Loi -> raise (de caller fallback edge-tts)."""
    # pyrefly: ignore [missing-import]
    import requests
    import time as _t
    key = os.environ.get("FPT_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Chua co FPT_API_KEY")
    headers = {"api_key": key, "voice": voice, "speed": str(speed)}
    r = requests.post("https://api.fpt.ai/hmi/tts/v5",
                      data=text.encode("utf-8"), headers=headers, timeout=30)
    j = r.json()
    if str(j.get("error", 0)) not in ("0", "None"):
        raise RuntimeError(f"FPT loi: {j.get('message')}")
    url = j.get("async")
    if not url:
        raise RuntimeError(f"FPT khong tra URL ({j})")
    # File tao bat dong bo: doi vai giay roi tai (toi da ~10s)
    last = None
    for _ in range(20):
        _t.sleep(0.6)
        try:
            a = requests.get(url, timeout=30)
            if a.status_code == 200 and a.content and len(a.content) > 800:
                Path(out_path).write_bytes(a.content)
                return
            last = a.status_code
        except Exception as e:
            last = str(e)[:40]
    raise RuntimeError(f"FPT tai file that bai (last={last})")


def synth_one(text, out_path, opts, seg_voice, rate, pitch):
    """Sinh 1 clip giong doc theo engine da chon. FPT loi -> fallback edge-tts."""
    if getattr(opts, "tts_engine", "edge") == "fpt" and fpt_available():
        try:
            _fpt_synth(text, out_path, opts.fpt_voice, opts.fpt_speed)
            return
        except Exception as e:
            log(f"  FPT TTS loi ({str(e)[:60]}) -> dung edge-tts cho doan nay.")
    asyncio.run(_synth(text, seg_voice, out_path, rate, pitch))


def fit_clip(in_path, out_path, target_dur):
    """Ep clip TTS vua dung khoang thoi gian target_dur (giay)."""
    dur = ffprobe_duration(in_path)
    if dur <= 0.05:
        run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
             "-t", f"{max(target_dur,0.1):.3f}", "-ar", "24000", "-ac", "1", str(out_path)])
        return
    af = []
    if dur > target_dur and target_dur > 0.1:
        af.append(f"atempo={min(dur/target_dur, 1.8):.4f}")
    filt = ",".join(af) if af else "anull"
    run([FFMPEG, "-y", "-i", str(in_path), "-af", filt,
         "-ar", "24000", "-ac", "1", str(out_path)])
    new_dur = ffprobe_duration(out_path)
    if target_dur - new_dur > 0.05:
        padded = out_path.with_suffix(".pad.wav")
        run([FFMPEG, "-y", "-i", str(out_path), "-af",
             f"apad=pad_dur={target_dur - new_dur:.3f}",
             "-ar", "24000", "-ac", "1", str(padded)])
        os.replace(padded, out_path)


def build_dub_track(segments, opts, workdir):
    """Tao 1 track audio long tieng Viet, dong bo theo timestamp goc."""
    voice, rate, pitch = opts.voice, opts.rate, opts.pitch
    eng = "FPT.AI" if (getattr(opts, "tts_engine", "edge") == "fpt" and fpt_available()) else "edge-tts"
    log(f"Buoc 5: Tao giong long tieng Viet (TTS - {eng})...")
    clips_dir = workdir / "clips"
    clips_dir.mkdir(exist_ok=True)

    concat_items = []
    cursor = 0.0
    for i, s in enumerate(segments):
        gap = s["start"] - cursor
        if gap > 0.02:
            sil = clips_dir / f"sil_{i}.wav"
            run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                 "-t", f"{gap:.3f}", "-ar", "24000", "-ac", "1", str(sil)])
            concat_items.append(sil)

        raw = clips_dir / f"raw_{i}.mp3"
        seg_voice = s.get("voice") or voice   # giong rieng theo doan (neu auto-gender)
        # Thu lai vai lan: video dai goi TTS hang tram lan, doi khi loi mang
        import time as _t
        ok = False
        for attempt in range(3):
            try:
                synth_one(s["vi"], raw, opts, seg_voice, rate, pitch)
                ok = True
                break
            except Exception as e:
                if attempt == 0:
                    log(f"  TTS doan {i} loi ({str(e)[:50]}), thu lai...")
                _t.sleep(2 * (attempt + 1))
        if not ok:
            log(f"  TTS doan {i} that bai han -> de im lang.")
            raw = None

        fitted = clips_dir / f"clip_{i}.wav"
        slot = max(s["end"] - s["start"], 0.3)
        if raw and raw.exists() and ffprobe_duration(raw) > 0.05:
            fit_clip(raw, fitted, slot)
        else:
            run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                 "-t", f"{slot:.3f}", "-ar", "24000", "-ac", "1", str(fitted)])
        concat_items.append(fitted)
        cursor = s["start"] + ffprobe_duration(fitted)
        print(f"    TTS doan {i+1}/{len(segments)}", flush=True)

    listfile = workdir / "concat.txt"
    listfile.write_text("\n".join(f"file '{p.as_posix()}'" for p in concat_items),
                        encoding="utf-8")
    dub = workdir / "dub.wav"
    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile),
         "-ar", "24000", "-ac", "1", str(dub)])
    return dub


# ---------------- Buoc 6: Tach & giu nhac nen (Demucs) ----------------
def separate_music(video, workdir):
    """Tach nhac nen (bo giong noi) bang Demucs (API Python, khong can torchcodec)."""
    log("Buoc 6: Tach nhac nen goc (Demucs)... (co the lau)")
    src = workdir / "audio_full.wav"
    run([FFMPEG, "-y", "-i", str(video), "-vn", "-ac", "2", "-ar", "44100", str(src)])

    # pyrefly: ignore [missing-import]
    import torch, numpy as np, soundfile as sf
    # pyrefly: ignore [missing-import]
    from demucs.pretrained import get_model
    # pyrefly: ignore [missing-import]
    from demucs.apply import apply_model

    model = get_model("htdemucs")
    model.cpu().eval()

    wav, sr = sf.read(str(src), dtype="float32", always_2d=True)  # (n, ch)
    wav = wav.T  # (ch, n)
    if wav.shape[0] == 1:
        wav = np.repeat(wav, 2, axis=0)  # mono -> stereo cho dung model
    tensor = torch.from_numpy(wav)
    ref = tensor.mean(0)
    tensor = (tensor - ref.mean()) / (ref.std() + 1e-8)

    with torch.no_grad():
        sources = apply_model(model, tensor[None], device="cpu", progress=True)[0]
    sources = sources * (ref.std() + 1e-8) + ref.mean()

    # Cong tat ca stem TRU 'vocals' = nhac nen
    names = model.sources  # vd ['drums','bass','other','vocals']
    no_vocals = sum(sources[i] for i, n in enumerate(names) if n != "vocals")
    out = workdir / "no_vocals.wav"
    sf.write(str(out), no_vocals.T.cpu().numpy(), 44100)
    if not out.exists():
        raise RuntimeError("Demucs khong tao duoc nhac nen.")
    return out


def mix_audio(dub_wav, music_wav, music_vol, out_path):
    """Tron giong Viet + nhac nen goc."""
    log(f"  Tron giong Viet + nhac nen (vol={music_vol})...")
    run([FFMPEG, "-y", "-i", str(dub_wav), "-i", str(music_wav),
         "-filter_complex",
         f"[1:a]volume={music_vol}[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=0[a]",
         "-map", "[a]", "-ar", "44100", "-ac", "2", str(out_path)])
    return out_path


# ---------------- SEO: title + hashtag + mo ta ----------------
_VN_STOP = set("""va la cua cho mot cac nhung den tu voi trong khi nay do la rang thi
ma ban toi minh chung ta no co khong duoc se da dang rat nhu nen ra vao len xuong
ai gi nao sao vi boi tai nhe a o u e i y hay hoac neu thi la mot hai ba""".split())


def _heuristic_seo(text_vi):
    """Sinh title/hashtag/mo ta don gian tu noi dung (mien phi, khong can AI)."""
    import re
    from collections import Counter
    words = re.findall(r"[0-9A-Za-zÀ-ỹà-ỹ]+", text_vi.lower())
    freq = Counter(w for w in words if len(w) >= 4 and w not in _VN_STOP)
    keys = [w for w, _ in freq.most_common(6)]
    first = (text_vi.strip().split(".")[0] or text_vi.strip())[:70]
    tags = ["#xuhuong", "#reels", "#fyp", "#viral", "#phimhay"] + ["#" + k.replace(" ", "") for k in keys[:5]]
    return {
        "title": first.strip().capitalize() or "Video moi",
        "hook": first.strip()[:40] or "Xem den cuoi nhe!",
        "description": (text_vi.strip()[:160] + "...") if len(text_vi) > 160 else text_vi.strip(),
        "hashtags": " ".join(dict.fromkeys(tags)),
    }


def _ai_seo(text_vi, style="normal"):
    """Goi LLM (Groq/Gemini) de sinh title/hook/mo ta/hashtag hap dan (tieng Viet)."""
    if style == "affiliate":
        prompt = (
            "Bạn là chuyên gia bán hàng affiliate TikTok Shop tiếng Việt. Video sau giới thiệu "
            "một sản phẩm. Hãy viết content CHỐT ĐƠN. Trả về DUY NHẤT JSON: "
            "title (tiêu đề nêu lợi ích/ưu đãi, giật, <=80 ký tự), "
            "hook (câu mở đầu 3s gây tò mò về sản phẩm, <=40 ký tự), "
            "description (nêu lợi ích sản phẩm + tạo cảm giác cần mua ngay + kêu gọi bấm giỏ hàng, 1-2 câu), "
            "hashtags (8-12 hashtag, BẮT BUỘC gồm #tiktokshop #reviewsanpham #sanpham_hot và thêm theo sản phẩm). "
            "Không giải thích thêm.\n\nNỘI DUNG:\n" + text_vi[:4000]
        )
    else:
        prompt = (
            "Bạn là chuyên gia content TikTok/Reels tiếng Việt. Dựa vào nội dung video sau, "
            "hãy tạo gói SEO để video nhiều view. Trả về DUY NHẤT JSON với các khóa: "
            "title (tiêu đề giật tít <=80 ký tự), hook (1 câu mở đầu 3 giây đầu, <=40 ký tự, gây tò mò), "
            "description (mô tả 1-2 câu), hashtags (8-12 hashtag tiếng Việt, MỖI hashtag BẮT BUỘC bắt đầu bằng dấu #, cách nhau bởi dấu cách). "
            "Không giải thích thêm.\n\nNỘI DUNG:\n" + text_vi[:4000]
        )
    raw = (_llm_text(prompt) or "").strip()
    # cat phan JSON
    a, b = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[a:b + 1])
    tags = data.get("hashtags", "")
    if isinstance(tags, list):   # doi khi tra mang
        tags = " ".join(str(t) for t in tags)
    return {
        "title": str(data.get("title", "")).strip(),
        "hook": str(data.get("hook", "")).strip(),
        "description": str(data.get("description", "")).strip(),
        "hashtags": str(tags).strip(),
    }


def generate_seo(segments, name, opts):
    """Sinh goi SEO. Che do AI: khong co key HOAC key loi -> tra None (khong xuat).
    Chi dung ban heuristic khi nguoi dung CO Y tat 'Dung AI Gemini' (seo_ai=False)."""
    log("  Tao goi SEO (title + hashtag + mo ta)...")
    text_vi = " ".join(s.get("vi", "") for s in segments).strip()
    data = None
    if opts.seo_ai:
        if not llm_available():
            log("    Chua co GROQ_API_KEY / GEMINI_API_KEY -> KHONG xuat goi SEO.")
            return None
        prov = "Groq" if os.environ.get("GROQ_API_KEY", "").strip() else "Gemini"
        try:
            data = _ai_seo(text_vi, opts.seo_style)
            log(f"    Da dung AI {prov} (kieu={opts.seo_style}).")
        except Exception as e:
            log(f"    AI SEO loi ({e}) -> KHONG xuat goi SEO.")
            return None
    else:
        data = _heuristic_seo(text_vi)

    formatted = (
        f"TIÊU ĐỀ:\n{data['title']}\n\n"
        f"HOOK (3s đầu):\n{data['hook']}\n\n"
        f"MÔ TẢ:\n{data['description']}\n\n"
        f"HASHTAG:\n{data['hashtags']}\n"
    )
    data["formatted"] = formatted
    # Luu SEO ra CANH video trong output/ (ben vung sau khi don sach work/):
    # GUI doc file nay de hien goi SEO + tu dien caption khi dang FB.
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / f"{name}.seo.txt").write_text(formatted, encoding="utf-8")
    # Chi luu them ban .txt khi nguoi dung that su muon
    if opts.seo_file:
        out = OUTPUT / f"{name}.txt"
        out.write_text(formatted, encoding="utf-8")
        log(f"    Da luu file: {out}")
    return data


# ---------------- Buoc 8: Ghep ----------------
def build_video_filter(video, srt_name, opts):
    """Tao chuoi filter video. Thu tu quan trong: bien doi hinh TRUOC, phu de SAU
    (de chu khong bi lat/mo). Speed xu ly o pass rieng cuoi cung."""
    parts = []
    # 1. Crop vien (xoa watermark ria) + phong to lai
    if opts.crop and opts.crop > 0:
        w, h = ffprobe_wh(video)
        m = max(0.0, min(opts.crop, 0.3))
        parts.append(f"crop=in_w*{1-2*m:.4f}:in_h*{1-2*m:.4f}:in_w*{m:.4f}:in_h*{m:.4f}")
        if w and h:
            parts.append(f"scale={w}:{h}")
    # 2. Chuan hoa khung 9:16 (fill, khong meo: phong to roi cat dung kich thuoc)
    if opts.scale:
        try:
            sw, sh = opts.scale.lower().split("x")
            sw, sh = int(sw), int(sh)
            parts.append(f"scale={sw}:{sh}:force_original_aspect_ratio=increase")
            parts.append(f"crop={sw}:{sh}")
        except Exception:
            log("  --scale sai dinh dang (can WxH), bo qua.")
    # 3. Lat ngang (truoc phu de de chu khong bi nguoc)
    if opts.mirror:
        parts.append("hflip")
    # 4. Chinh mau nhe + lam net -> doi pixel fingerprint ma van dep
    if opts.grade:
        parts.append("eq=contrast=1.05:brightness=0.02:saturation=1.08:gamma=1.02")
        parts.append("unsharp=5:5:0.6:5:5:0.0")
    # 5. Xoa logo / che chu Trung (ho tro nhieu o, cach nhau bang ';')
    if opts.delogo:
        for box in opts.delogo.split(";"):
            box = box.strip()
            if not box:
                continue
            try:
                x, y, ww, hh = box.split(":")
                parts.append(f"delogo=x={int(x)}:y={int(y)}:w={int(ww)}:h={int(hh)}")
            except Exception:
                log(f"  o delogo '{box}' sai dinh dang (can x:y:w:h), bo qua.")
    # 6. Phu de Viet: chuan bi chuoi filter (dat SAU khi che chu Trung)
    sub_filter = ""
    if opts.sub and srt_name:
        fs = max(6, int(opts.sub_size))
        # Che chu Trung -> ha phu de Viet XUONG nam GON trong dai blur (sat day).
        mv = 6 if opts.sub_cover else 40
        if opts.sub_box:
            # Chu DEN tren nen TRANG (BorderStyle=3 = hop nen dac). Mau ASS = &HAABBGGRR
            style = (f"FontName=Arial,FontSize={fs},PrimaryColour=&H00000000,"
                     f"OutlineColour=&H00FFFFFF,BorderStyle=3,Outline=4,Shadow=0,MarginV={mv}")
        else:
            # Chu trang vien den (kieu cu)
            style = f"FontName=Arial,FontSize={fs},Outline=1,Shadow=0,MarginV={mv}"
        sub_filter = f"subtitles={srt_name}:force_style='{style}'"

    # 5b. Che phu de Trung goc: dai MONG (vua dong chu) o day, blur NHE + toi rat nhe,
    # roi burn phu de Viet (box trang) DE LEN che chu Trung. Khong che nhieu khung hinh.
    if opts.sub_cover:
        pre = ",".join(parts)
        prefix = (pre + ",") if pre else ""
        tail = ("," + sub_filter) if sub_filter else ""
        return (
            f"{prefix}split[covm][covs];"
            f"[covs]crop=iw:ih*0.08:0:ih*0.92,boxblur=22:3:6:2,eq=brightness=-0.08:contrast=0.92[covb];"
            f"[covm][covb]overlay=0:H-h{tail}"
        )

    # Khong che: phu de noi vao chuoi tuyen tinh nhu cu
    if sub_filter:
        parts.append(sub_filter)
    return ",".join(parts)


def _safe_draw(s):
    """Escape ky tu drawtext hieu nham (% kich hoat bien doi -> mat chu)."""
    return s.replace("\\", "\\\\").replace("%", "\\%")


def _wrap(text, width=18):
    """Chia chu thanh nhieu dong (moi dong <= width ky tu) de khong tran le."""
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 <= width:
            cur = (cur + " " + w).strip()
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def _banner_block(text, W):
    """Tinh (text_wrap, fontsize, chieu_cao_thanh) cho 1 thanh banner.
    Thanh CAO VUA DU chua het chu -> khong bao gio cat. Text rong -> thanh mong."""
    text = (text or "").upper().strip()
    if not text:
        return "", 0, int(W * 0.09)
    chosen_fs, wrapped, nlines = int(W * 0.034), text, 1
    for frac in (0.034, 0.030, 0.026, 0.023, 0.020):
        fs = max(12, int(W * frac))
        cpl = max(6, int(W * 0.90 / (fs * 0.54)))   # so ky tu/dong vua be ngang
        wrapped = _wrap(text, cpl)
        nlines = wrapped.count("\n") + 1
        chosen_fs = fs
        if nlines <= 2:                              # uu tien toi da 2 dong
            break
    line_h = chosen_fs * 1.45
    bar_h = int(nlines * line_h + chosen_fs * 1.0)   # + le tren duoi cho thoang
    return wrapped, chosen_fs, bar_h


def _find_font():
    """Tim 1 font he thong ho tro tieng Viet."""
    for f in ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "tahoma.ttf"):
        p = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / f
        if p.exists():
            return p
    return None


def _vcodec_args(opts, force_x264=False):
    """Args codec video: GPU NVENC (neu bat gpu_encode) hoac x264 (CPU)."""
    if not force_x264 and getattr(opts, "gpu_encode", False):
        # NVENC dung -cq thay -crf; preset p1(nhanh)..p7(net), p5 can bang.
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
                "-cq", str(opts.crf), "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", opts.preset, "-crf", str(opts.crf)]


def _run_encode(build_cmd, opts, cwd):
    """Chay lenh encode (build_cmd nhan list args codec). NVENC loi -> tu lui ve x264 (CPU)."""
    try:
        run(build_cmd(_vcodec_args(opts)), cwd=cwd)
    except Exception as e:
        if getattr(opts, "gpu_encode", False):
            log(f"  NVENC (GPU) loi ({str(e)[:50]}) -> chuyen ve x264 (CPU).")
            run(build_cmd(_vcodec_args(opts, force_x264=True)), cwd=cwd)
        else:
            raise


def post_process(in_path, out_path, opts, trim_start):
    """Pass cuoi: cat khoang lang dau + hook 3s + CTA cuoi + doi toc do.
    Tat ca trong 1 lan encode de giu dong bo va do net."""
    workdir = Path(in_path).parent
    base_dur = ffprobe_duration(in_path)
    dur2 = max(0.1, base_dur - trim_start)
    W, H = ffprobe_wh(in_path)
    W = W or 720
    H = H or 1280

    vparts, need = [], []
    if opts.hook or opts.cta or opts.brand or opts.promo or opts.banner:
        font = _find_font()
        if font:
            import shutil
            shutil.copy(str(font), str(workdir / "font.ttf"))
        # --- BANNER (video ngang): 2 thanh mau tren/duoi + title + nhan ---
        # Phai dat TRUOC cac drawtext khac de khung hinh da co thanh.
        if opts.banner:
            col = opts.banner_color or "#F5C518"
            # Moi thanh cao vua du chua chu (top cho title, bottom cho label)
            wt, fst, top_h = _banner_block(opts.banner_title, W)
            wl, fsl, bot_h = _banner_block(opts.banner_label, W)
            vparts.append(f"pad=iw:ih+{top_h + bot_h}:0:{top_h}:color={col}")
            bcommon = "fontfile=font.ttf:fontcolor=black:x=(w-text_w)/2"
            if wt:
                (workdir / "btitle.txt").write_text(_safe_draw(wt), encoding="utf-8")
                vparts.append(f"drawtext={bcommon}:textfile=btitle.txt:"
                              f"fontsize={fst}:y=({top_h}-text_h)/2")
                need.append("banner-title")
            if wl:
                (workdir / "blabel.txt").write_text(_safe_draw(wl), encoding="utf-8")
                vparts.append(f"drawtext={bcommon}:textfile=blabel.txt:"
                              f"fontsize={fsl}:y=h-{bot_h}+({bot_h}-text_h)/2")
                need.append("banner-label")
        # nen mo cho de doc, vien mong; chu trang
        common = ("fontfile=font.ttf:fontcolor=white:borderw=3:bordercolor=black:"
                  "box=1:boxcolor=black@0.45:boxborderw=18:x=(w-text_w)/2")
        if opts.hook:
            (workdir / "hook.txt").write_text(_safe_draw(_wrap(opts.hook, 18)), encoding="utf-8")
            fs = int(H * 0.05)   # ~64px tren video cao 1280; vua khung, it tran le
            # Hook: chu CAM, vien DEN day quanh chu, KHONG hop nen (kieu Reels viral)
            hook_style = (f"fontfile=font.ttf:fontcolor={opts.hook_color}:borderw=6:"
                          "bordercolor=black:shadowx=0:shadowy=0:x=(w-text_w)/2")
            vparts.append(f"drawtext={hook_style}:textfile=hook.txt:fontsize={fs}:y=h*0.10:"
                          f"enable='between(t,0,{opts.hook_secs:.2f})'")
            need.append("hook")
        if opts.cta:
            (workdir / "cta.txt").write_text(_safe_draw(_wrap(opts.cta, 20)), encoding="utf-8")
            fs = int(H * 0.045)
            # dat o giua man hinh de KHONG de len phu de o day
            vparts.append(f"drawtext={common}:textfile=cta.txt:fontsize={fs}:y=h*0.42:"
                          f"enable='between(t,{dur2-opts.cta_secs:.2f},{dur2:.2f})'")
            need.append("cta")
        if opts.promo:
            # chu gia/khuyen mai noi bat, hien suot video, o phan tren
            (workdir / "promo.txt").write_text(_safe_draw(_wrap(opts.promo, 18)), encoding="utf-8")
            fs = int(H * 0.05)
            vparts.append(f"drawtext=fontfile=font.ttf:textfile=promo.txt:fontsize={fs}:"
                          "fontcolor=yellow:borderw=4:bordercolor=black:"
                          "box=1:boxcolor=red@0.55:boxborderw=14:x=(w-text_w)/2:y=h*0.26")
            need.append("promo")
        if opts.brand:
            # ten shop nho o goc tren trai, hien suot video
            (workdir / "brand.txt").write_text(_safe_draw(opts.brand), encoding="utf-8")
            fs = int(H * 0.030)
            vparts.append(f"drawtext=fontfile=font.ttf:textfile=brand.txt:fontsize={fs}:"
                          "fontcolor=white@0.9:borderw=2:bordercolor=black:x=20:y=20")
            need.append("brand")
    need_speed = abs(opts.speed - 1.0) > 0.001
    if need_speed:
        vparts.append(f"setpts=PTS/{opts.speed:.4f}")

    log("  Hau ky: " + ", ".join(
        [x for x in (["cat lang dau" if trim_start > 0.01 else ""] + need +
                     (["speed"] if need_speed else [])) if x]))

    def build(vc):
        cmd = [FFMPEG, "-y"]
        if trim_start > 0.01:
            cmd += ["-ss", f"{trim_start:.3f}"]
        cmd += ["-i", str(in_path)]
        if vparts:
            cmd += ["-vf", ",".join(vparts)]
        if need_speed:
            cmd += ["-af", f"atempo={opts.speed:.4f}"]
        cmd += vc + ["-c:a", "aac", "-b:a", f"{opts.audio_kbps}k", str(out_path)]
        return cmd
    _run_encode(build, opts, str(workdir))


def mux(video, audio_wav, srt_path, out_path, opts, trim_start=0.0):
    log("Buoc 8: Ghep video + giong moi + toi uu nen tang...")
    workdir = Path(srt_path).parent if srt_path else Path(video).parent
    srt_name = Path(srt_path).name if srt_path else ""
    vf = build_video_filter(video, srt_name, opts)

    # Co can hau ky (cat lang/hook/cta/brand/promo/speed) khong?
    need_post = (trim_start > 0.01 or opts.hook or opts.cta or opts.brand or opts.promo
                 or opts.banner or abs(opts.speed - 1.0) > 0.001)
    target = (workdir / "base.mp4") if need_post else out_path

    # audio_wav=None -> giu nguyen am thanh goc cua video (che do chi phu de)
    keep_orig_audio = audio_wav is None
    vdur = ffprobe_duration(video)   # do dai chuan = do dai VIDEO goc
    af = []
    if opts.normalize_audio:
        af.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    # apad: don audio im lang cho DAI bang video -> cat dung do dai video,
    # tranh loi audio long tieng ngan hon video lam CAT NGAN phan duoi.
    af.append("apad")
    audio_src = "0:a:0" if keep_orig_audio else "1:a:0"

    def build(vc):
        cmd = [FFMPEG, "-y", "-i", str(video)]
        if not keep_orig_audio:
            cmd += ["-i", str(audio_wav)]
        if vf:
            cmd += ["-vf", vf] + vc
        else:
            cmd += ["-c:v", "copy"]
        if opts.fps and opts.fps > 0:
            cmd += ["-r", str(opts.fps)]
        cmd += ["-map", "0:v:0", "-map", audio_src]
        cmd += ["-af", ",".join(af)]
        cmd += ["-c:a", "aac", "-b:a", f"{opts.audio_kbps}k"]
        if opts.strip_meta:
            cmd += ["-map_metadata", "-1"]
        if vdur > 0.1:
            cmd += ["-t", f"{vdur:.3f}", str(target)]
        else:
            cmd += ["-shortest", str(target)]
        return cmd

    if vf:
        _run_encode(build, opts, str(workdir))   # GPU NVENC, loi -> lui x264
    else:
        run(build(None), cwd=str(workdir))        # -c:v copy, khong encode

    if need_post:
        post_process(target, out_path, opts, trim_start)


def _cleanup_work(workdir, keep=()):
    """Xoa SACH toan bo thu muc work/<name> sau khi xuat video thanh cong.
    SEO da duoc luu rieng ra output/<name>.seo.txt nen khong can giu gi trong work."""
    import shutil
    if not workdir.exists():
        return
    try:
        shutil.rmtree(workdir, ignore_errors=True)
    except Exception:
        pass
    log(f"  Da xoa sach work/{workdir.name}.")


# ---------------- Pipeline cho 1 video ----------------
# ============ 2 PHA: dich truoc -> (tuy chon) sua tay -> ghep video ============

def _segments_to_editable(segments):
    """segments -> van ban SUA TAY (moi dong 1 cau Viet, co so thu tu [n])."""
    return "\n".join(f"[{i}] {(s.get('vi') or '').strip()}"
                     for i, s in enumerate(segments, 1))


def _segments_to_reference(segments):
    """Cot chu Trung goc (CHI DOC) — cung so thu tu de doi chieu khi sua."""
    return "\n".join(f"[{i}] {(s.get('text') or '').strip()}"
                     for i, s in enumerate(segments, 1))


_EDIT_LINE = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")


# Ky tu de AN HAN 1 dong (phai go ro rang -> tranh an nham). De trong KHONG an.
_HIDE_TOKENS = {"-", "--", "---", "x", "X", "//", "(bo)", "(bỏ)", "(an)", "(ẩn)"}


def _apply_editable(segments, text):
    """Ghi ban dich da sua (tu textbox) tro lai segments theo so thu tu [n]. Tra ve
    danh sach segments DA LOC:
      - [n] co chu        -> dung chu do
      - [n] de TRONG       -> GIU ban dich goc (an toan: lo xoa nham van rollback ve goc)
      - [n] go dau '-'     -> AN HAN dong do (khong phu de, khong long tieng)
      - thieu han dong [n] -> giu ban dich goc"""
    edited = {}
    for ln in (text or "").splitlines():
        m = _EDIT_LINE.match(ln)
        if m:
            edited[int(m.group(1))] = m.group(2).strip()
    out, hidden = [], 0
    for i, s in enumerate(segments, 1):
        v = edited.get(i)
        if v in _HIDE_TOKENS:        # go '-' (hoac x, //) -> co y AN dong nay
            hidden += 1
            continue
        if v:                        # co chu moi -> dung chu da sua
            s["vi"] = v
        # v is None (khong co dong) hoac "" (de trong) -> giu ban dich goc
        out.append(s)
    if hidden:
        log(f"  An {hidden} dong (go dau '-') -> khong hien phu de/long tieng.")
    return out


def _phase_translate(url, name, opts: Options):
    """PHA 1: tai + OCR/STT + dich.
    Tra ("done", out_path) neu KHONG can sua (giu nguyen goc / khong thoai),
    hoac ("edit", {video, workdir, segments}) de co the sua ban dich roi moi ghep."""
    WORK.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    workdir = WORK / name
    workdir.mkdir(exist_ok=True)

    video = download(url, workdir)

    # CHE DO GIU NGUYEN GOC: khong STT/dich/long tieng/phu de/hook.
    # Giu thang am thanh + nhac goc (chac chan co tieng), chi toi uu hinh + overlay tay.
    if opts.raw_mode:
        log("Che do GIU NGUYEN GOC: bo qua STT/dich/long tieng/phu de. Giu am thanh goc.")
        opts.sub = False
        opts.sub_cover = False     # giu nguyen 100% -> khong lam mo day
        opts.auto_hook = False
        opts.trim_silence = False
        out_path = OUTPUT / f"{name}.mp4"
        mux(video, None, None, out_path, opts, 0.0)
        if opts.clean_work:
            _cleanup_work(workdir)
        log(f"XONG! Video tai: {out_path}")
        return ("done", out_path)

    # Lay phu de: uu tien OCR (doc chu Trung tren hinh) -> bat 100% cau, timing chuan.
    # Khong co chu (OCR rong) -> tu chuyen sang nghe am thanh (Whisper).
    wav = None
    segments = None
    if opts.use_ocr:
        try:
            import ocr_sub
            segments = ocr_sub.extract_subs_ocr(video, region_top=opts.ocr_region)
        except Exception as e:
            log(f"  OCR loi ({str(e)[:60]}) -> chuyen sang nghe am thanh.")
            segments = None
        if not segments or len(segments) < 2:
            log("  OCR khong thay chu phu de -> chuyen sang nghe am thanh (Whisper).")
            segments = None
    if segments is None:
        wav = extract_audio(video, workdir)
        segments = transcribe(wav, opts.model, opts.lang)
    if not segments:
        # Video chi co nhac / khong loi thoai (hay gap o video affiliate):
        # VAN xuat duoc -> giu nguyen am thanh goc, bo phu de & long tieng,
        # nhung van toi uu hinh (crop/scale/grade) + overlay (brand/promo/gia/banner/cta).
        log("Khong co thoai (chi nhac/hinh) -> giu am thanh goc, chi toi uu hinh + overlay.")
        opts.sub = False           # khong co gi de lam phu de
        opts.sub_cover = False     # khong co phu de Viet -> khong lam mo day
        opts.auto_hook = False     # khong co noi dung de tu sinh hook
        opts.trim_silence = False  # khong biet moc thoai -> khong cat
        out_path = OUTPUT / f"{name}.mp4"
        mux(video, None, None, out_path, opts, 0.0)
        if opts.clean_work:
            _cleanup_work(workdir)
        log(f"XONG! Video tai: {out_path}")
        return ("done", out_path)
    if opts.auto_gender and not opts.subtitle_only:
        if wav is None:
            wav = extract_audio(video, workdir)
        detect_genders(wav, segments, opts)
    # Dich: uu tien AI (Groq/Gemini) cho sat nghia; khong co key -> Google Translate
    if opts.translate_ai and llm_available():
        segments = translate_segments_ai(segments)
    else:
        segments = translate_segments(segments)

    srt_path = workdir / "sub.srt"
    write_srt(segments, srt_path)
    (workdir / "transcript.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")
    return ("edit", {"video": str(video), "workdir": str(workdir), "segments": segments})


def _phase_build(name, segments, video, workdir, opts: Options):
    """PHA 2: SEO + cat lang dau + ghep video (long tieng / chi phu de)."""
    video = Path(video)
    workdir = Path(workdir)
    srt_path = workdir / "sub.srt"
    write_srt(segments, srt_path)
    (workdir / "transcript.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")

    # SEO + auto hook (truoc khi render de co the chen hook)
    if opts.seo or (opts.auto_hook and not opts.hook) or (opts.banner and not opts.banner_title):
        seo_data = generate_seo(segments, name, opts)
        if seo_data and opts.auto_hook and not opts.hook:
            opts.hook = seo_data.get("hook", "")
        # Banner ngang: neu chua nhap title -> lay title giat tit tu SEO
        if seo_data and opts.banner and not opts.banner_title:
            opts.banner_title = seo_data.get("title", "")

    # Cat khoang lang dau: bo phan truoc cau thoai dau tien
    trim_start = 0.0
    if opts.trim_silence and segments:
        trim_start = max(0.0, segments[0]["start"] - 0.3)
    out_path = OUTPUT / f"{name}.mp4"

    # Che do CHI PHU DE: giu nguyen tieng + nhac goc, khong long tieng
    if opts.subtitle_only:
        log("  Che do chi phu de: giu nguyen am thanh goc.")
        mux(video, None, srt_path, out_path, opts, trim_start)
        if opts.clean_work:
            _cleanup_work(workdir)
        log(f"XONG! Video tai: {out_path}")
        return out_path

    dub = build_dub_track(segments, opts, workdir)

    final_audio = dub
    if opts.keep_music:
        vdur = ffprobe_duration(video)
        if vdur > 900:  # > 15 phut
            log(f"  CANH BAO: video dai ~{int(vdur/60)} phut, tach nhac nen (Demucs CPU) se RAT lau / co the tran RAM.")
        try:
            music = separate_music(video, workdir)
            final_audio = mix_audio(dub, music, opts.music_vol, workdir / "final_audio.wav")
        except Exception as e:
            log(f"  Tach nhac nen that bai ({e}) -> dung giong Viet khong nhac nen.")

    mux(video, final_audio, srt_path, out_path, opts, trim_start)
    if opts.clean_work:
        _cleanup_work(workdir)
    log(f"XONG! Video tai: {out_path}")
    return out_path


def process_one(url, name, opts: Options):
    """Chay full 1 phat: dich -> ghep luon (khong dung sua tay)."""
    status, data = _phase_translate(url, name, opts)
    if status == "done":
        return data
    return _phase_build(name, data["segments"], data["video"], data["workdir"], opts)


def translate_only(url, name, opts: Options):
    """PHA 1 cho che do 2 BUOC: dich xong -> luu state.json + tra ban dich de SUA TAY.
    GIU work/ (khong xoa) de buoc 2 ghep lai. Neu bat banner & chua nhap title -> tao
    san title giat tit (tu SEO) de nguoi dung SUA truoc khi ghep.
    Tra dict: {status:'done', out_path} | {status:'edit', name, n, editable, reference, banner_title}."""
    status, data = _phase_translate(url, name, opts)
    if status == "done":
        return {"status": "done", "out_path": str(data)}
    segments = data["segments"]
    workdir = Path(data["workdir"])

    # Goi y title thanh TREN tu SEO (chi khi bat banner & chua nhap title san)
    suggested_title = None
    if opts.banner and not opts.banner_title:
        try:
            seo_data = generate_seo(segments, name, opts)
            if seo_data:
                suggested_title = (seo_data.get("title") or "").strip() or None
                if suggested_title:
                    log(f"  Goi y title banner: {suggested_title}")
        except Exception as e:
            log(f"  Tao goi y title that bai ({str(e)[:50]}).")

    state = {
        "name": name,
        "video": data["video"],
        "workdir": str(workdir),
        "segments": segments,
        "opts": asdict(opts),
    }
    (workdir / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    editable = _segments_to_editable(segments)
    (OUTPUT / f"{name}.edit.txt").write_text(editable, encoding="utf-8")
    log(f"  Da dich xong {len(segments)} dong. Sua ban dich (va title) roi bam 'Tiep tuc ghep video'.")
    return {"status": "edit", "name": name, "n": len(segments),
            "editable": editable, "reference": _segments_to_reference(segments),
            "banner_title": suggested_title}


def resume_build(name, edited_text, banner_title=None):
    """PHA 2 cho che do 2 BUOC: doc ban dich da sua (+ title thanh tren da sua) -> ghep video."""
    workdir = WORK / name
    state_f = workdir / "state.json"
    if not state_f.exists():
        raise RuntimeError(
            f"Khong tim thay ban dich da luu cho '{name}'. "
            f"Hay bam 'Buoc 1: Dich truoc' truoc da.")
    state = json.loads(state_f.read_text(encoding="utf-8"))
    segments = _apply_editable(state["segments"], edited_text)
    if not segments:
        raise RuntimeError("Tat ca cac dong deu bi de trong -> khong con phu de nao de ghep.")
    opts = Options(**state["opts"])
    # Title thanh TREN da sua tay tu giao dien -> uu tien dung (de trong = de SEO tu lay)
    if banner_title is not None:
        opts.banner_title = banner_title.strip()
    return _phase_build(name, segments, state["video"], state["workdir"], opts)


def main():
    ap = argparse.ArgumentParser(description="Remake video Trung -> Viet")
    ap.add_argument("url", help="Link video hoac link kenh (douyin/bilibili/youtube...)")
    ap.add_argument("--model", default="medium", help="Whisper: tiny/base/small/medium")
    ap.add_argument("--lang", default="zh", help="Ngon ngu goc (mac dinh zh)")
    ap.add_argument("--voice", default=DEFAULT_VOICE,
                    help=f"Giong Viet (mac dinh {DEFAULT_VOICE}; nam: {MALE_VOICE})")
    ap.add_argument("--rate", default="+0%", help="Toc do giong doc, vd +10%%, -15%%")
    ap.add_argument("--pitch", default="+0Hz", help="Cao do giong doc, vd +20Hz, -30Hz")
    ap.add_argument("--auto-gender", action="store_true",
                    help="Tu nhan giong nam/nu va long tieng tuong ung")
    ap.add_argument("--sub-size", type=int, default=12, help="Co chu phu de (mac dinh 12)")
    ap.add_argument("--subtitle-only", action="store_true",
                    help="Chi them phu de Viet, giu nguyen tieng/nhac goc (khong long tieng)")
    ap.add_argument("--raw", action="store_true",
                    help="Giu nguyen goc: khong STT/dich/long tieng/phu de/hook, giu am thanh goc")
    ap.add_argument("--no-ocr", action="store_true",
                    help="Khong doc chu tren hinh (OCR); dich theo am thanh (Whisper). Dung khi video KHONG co phu de chay san")
    ap.add_argument("--ocr-region", type=float, default=0.80,
                    help="Vung quet chu OCR tu tren xuong (0.80 = quet 20%% duoi). Ha thap (0.40) neu chu nam cao")
    ap.add_argument("--crf", type=int, default=23,
                    help="Muc nen x264 (18-28): nho=net+nang, lon=nhe+giam net. 23 can bang")
    ap.add_argument("--preset", default="fast",
                    help="Preset x264 (ultrafast..slow): cham hon = file nho hon")
    ap.add_argument("--no-gpu-encode", action="store_true",
                    help="Nen video bang CPU (x264) thay vi GPU NVENC")
    ap.add_argument("--audio-kbps", type=int, default=128, help="Bitrate audio, vd 128")
    ap.add_argument("--keep-work", action="store_true",
                    help="Giu lai file tam trong work/ (mac dinh tu xoa sau khi xuat xong)")
    # --- Tang tuong tac / SEO ---
    ap.add_argument("--trim-silence", action="store_true", help="Cat khoang lang dau video")
    ap.add_argument("--hook", default="", help="Chu hook chen 3s dau")
    ap.add_argument("--auto-hook", action="store_true", help="Tu sinh hook tu noi dung")
    ap.add_argument("--cta", default="", help="Chu keu goi cuoi video")
    ap.add_argument("--seo", action="store_true", help="Xuat file title+hashtag+mo ta")
    ap.add_argument("--no-seo-ai", action="store_true",
                    help="Khong dung Gemini, chi dung ban mien phi")
    ap.add_argument("--no-translate-ai", action="store_true",
                    help="Khong dich bang Gemini, dung Google Translate (kem sat nghia hon)")
    ap.add_argument("--gemini-model", default="", help="Model Gemini (mac dinh gemini-2.5-flash)")
    ap.add_argument("--seo-style", default="normal", choices=["normal", "affiliate"],
                    help="Kieu SEO: normal hoac affiliate (caption chot don)")
    ap.add_argument("--brand", default="", help="Ten shop/@handle hien o goc video")
    ap.add_argument("--promo", default="", help="Chu gia/khuyen mai, vd 'Chi 99k'")
    ap.add_argument("--hook-secs", type=float, default=3.0,
                    help="Hook hien bao nhieu giay roi tat (vd 1.5 cho video doc kieu cover)")
    ap.add_argument("--banner", action="store_true",
                    help="Chen 2 thanh mau tren/duoi + chu (kieu review phim, cho video NGANG)")
    ap.add_argument("--banner-title", default="",
                    help="Chu thanh TREN (de trong + --banner -> tu lay title SEO)")
    ap.add_argument("--banner-label", default="", help="Chu thanh DUOI (nhan kenh co dinh)")
    ap.add_argument("--banner-color", default="#F5C518", help="Mau 2 thanh (mac dinh vang)")
    ap.add_argument("--aspect", default="", choices=["", "9:16", "16:9", "1:1"],
                    help="Ty le khung hinh")
    ap.add_argument("--quality", type=int, default=0,
                    help="Do net (canh ngan): 720, 1080, 1440 (2K), 2160 (4K)")
    ap.add_argument("--no-sub", action="store_true", help="Khong burn phu de")
    ap.add_argument("--keep-music", action="store_true", help="Giu nhac nen goc (Demucs)")
    ap.add_argument("--music-vol", type=float, default=0.55, help="Am luong nhac nen 0..1")
    ap.add_argument("--crop", type=float, default=0.0,
                    help="Cat vien de xoa watermark, vd 0.06 = 6%% moi canh")
    ap.add_argument("--delogo", default="", help="Xoa logo co dinh: x:y:w:h (pixel)")
    ap.add_argument("--batch", type=int, default=0,
                    help="Coi url la kenh, xu ly N video moi nhat")
    ap.add_argument("--name", default="output", help="Ten file ket qua")
    # --- Toi uu nen tang ---
    ap.add_argument("--unique", action="store_true",
                    help="Bat goi toi uu chong trung lap + chuan hoa (crop+grade+speed+fps+scale+loudnorm)")
    ap.add_argument("--scale", default="", help="Chuan hoa khung, vd 1080x1920")
    ap.add_argument("--fps", type=int, default=0, help="Doi fps, vd 30")
    ap.add_argument("--grade", action="store_true", help="Chinh mau nhe + lam net")
    ap.add_argument("--mirror", action="store_true", help="Lat ngang video")
    ap.add_argument("--speed", type=float, default=1.0, help="Doi toc do, vd 1.04")
    ap.add_argument("--no-normalize", action="store_true", help="Tat chuan hoa am luong")
    args = ap.parse_args()

    # Uu tien --scale; neu khong co thi tinh tu --aspect + --quality
    scale = args.scale or resolve_scale(args.aspect, args.quality)

    opts = Options(
        model=args.model, lang=args.lang, voice=args.voice,
        rate=args.rate, pitch=args.pitch,
        auto_gender=args.auto_gender, sub_size=args.sub_size,
        subtitle_only=args.subtitle_only, raw_mode=args.raw, use_ocr=not args.no_ocr,
        crf=args.crf, preset=args.preset, audio_kbps=args.audio_kbps,
        clean_work=not args.keep_work,
        trim_silence=args.trim_silence, hook=args.hook, auto_hook=args.auto_hook,
        cta=args.cta, seo=args.seo, seo_file=args.seo, seo_ai=not args.no_seo_ai,
        translate_ai=not args.no_translate_ai,
        gemini_model=args.gemini_model, seo_style=args.seo_style,
        brand=args.brand, promo=args.promo, hook_secs=args.hook_secs,
        banner=args.banner, banner_title=args.banner_title,
        banner_label=args.banner_label, banner_color=args.banner_color,
        sub=not args.no_sub, keep_music=args.keep_music, music_vol=args.music_vol,
        crop=args.crop, delogo=args.delogo,
        scale=scale, fps=args.fps, grade=args.grade, mirror=args.mirror,
        speed=args.speed, normalize_audio=not args.no_normalize,
        ocr_region=args.ocr_region, gpu_encode=not args.no_gpu_encode,
    )

    if args.unique:
        apply_unique_preset(opts)

    if args.batch and args.batch > 0:
        urls = get_channel_videos(args.url, args.batch)
        for idx, u in enumerate(urls, 1):
            log(f"===== VIDEO {idx}/{len(urls)} =====")
            try:
                process_one(u, f"{args.name}_{idx}", opts)
            except Exception as e:
                log(f"  Loi video {idx}: {e} -> bo qua")
    else:
        process_one(args.url, args.name, opts)


if __name__ == "__main__":
    main()
