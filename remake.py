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
    # Ban tai san trong du an (.local/bin) - dung khi may khong cai ffmpeg he thong
    exe = ".exe" if os.name == "nt" else ""
    local = ROOT / ".local" / "bin"
    lff, lfp = local / f"ffmpeg{exe}", local / f"ffprobe{exe}"
    if lff.exists() and lfp.exists():
        return str(lff), str(lfp)
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if base.exists():
        cands = list(base.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"))
        if cands:
            b = cands[0].parent
            return str(b / "ffmpeg.exe"), str(b / "ffprobe.exe")
    return "ffmpeg", "ffprobe"

FFMPEG, FFPROBE = _find_ffmpeg()

# yt-dlp/demucs/torchaudio goi "ffmpeg" qua PATH -> nhet thu muc chua ffmpeg vao PATH
_ff_dir = str(Path(FFMPEG).parent)
if os.path.sep in FFMPEG and _ff_dir not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _ff_dir + os.pathsep + os.environ.get("PATH", "")

DEFAULT_VOICE = "vi-VN-HoaiMyNeural"   # giong nu
MALE_VOICE = "vi-VN-NamMinhNeural"     # giong nam

SOURCE_LANGS = {
    "zh": {"name": "tiếng Trung", "google": "zh-CN"},
    "ko": {"name": "tiếng Hàn", "google": "ko"},
    "en": {"name": "tiếng Anh", "google": "en"},
    "ja": {"name": "tiếng Nhật", "google": "ja"},
}


def _source_info(lang):
    return SOURCE_LANGS.get(lang, SOURCE_LANGS["zh"])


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
    cover_y: float = 0.0          # (tu OCR) tam dai chu Trung theo ty le tu tren (0 = mac dinh che day; >0 = che dung cho chu nam cao)
    cover_h: float = 0.0          # (tu OCR) chieu cao dai chu Trung theo ty le
    subtitle_only: bool = False   # CHI them phu de Viet, GIU nguyen tieng/nhac goc (khong long tieng)
    raw_mode: bool = False        # GIU NGUYEN goc: khong STT/dich/long tieng/phu de/hook (chi chinh hinh + overlay)
    use_ocr: bool = True          # doc phu de Trung CHAY SAN tren hinh (OCR) thay vi nghe am thanh; rong -> tu chuyen sang nghe
    ocr_region: float = 0.60      # vung quet chu tu day len: 0.60 = quet tu 60% xuong (bat duoc phu de nam cao ~70%); da co loc chu rac nen quet rong van sach. Luon chi giu cum chu THAP NHAT
    ocr_floating: bool = False    # BAT chu 'troi noi' (tieu de/caption khong co dinh) tren ca man hinh -> dat phu de Viet DE LEN dung vi tri (che chu Trung). Cham hon (OCR ca khung)
    ocr_top_line: bool = False    # BAT title hien DAU video: quet CA KHUNG ~top_secs giay dau, tra MOI dong de nguoi dung tu chon ([Fn]) -> dich + che + dat chu Viet len. Title hay nam giua/duoi (vd 61%) nen phai quet ca khung
    top_secs: float = 2.0         # so giay DAU video de quet title troi noi (khi ocr_top_line bat)
    floating_ass: str = ""        # (noi bo) ten file ASS chu troi noi de burn; set tam khi render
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
    product_info: str = ""        # thong tin san pham, hien chu vang GIUA khung xuyen suot video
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
    """Windows: nap DLL CUDA tu package nvidia-* (Linux/Mac dung LD_LIBRARY_PATH san)."""
    if os.name != "nt":
        return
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
    tried = []
    for name, key, model, fn in providers:
        for attempt in range(3):
            try:
                return _strip_think(fn(prompt, key, model))
            except Exception as e:
                last = e
                s = str(e)
                rate = "429" in s or "RESOURCE_EXHAUSTED" in s or "rate" in s.lower()
                tried.append(f"{name}({'rate-limit' if rate else type(e).__name__})")
                wait = 10 * (attempt + 1) if rate else 3 * (attempt + 1)
                time.sleep(min(wait, 20))
    # Tat ca provider deu loi -> bao ro de caller fallback (Google). KHONG lam sap run.
    raise RuntimeError(f"LLM that bai sau khi thu {', '.join(tried)} :: {str(last)[:160]}")


def _ai_translate_batch(lines, source_lang="zh"):
    """Dich 1 lo cau thoai Trung -> Viet bang LLM (sat nghia, tu nhien, ngan gon).
    Tra list CUNG SO phan tu, dung thu tu; cau nao LLM khong tra -> None (de caller Google rieng).
    Parse theo so [n] nen lech dong KHONG lam hong ca lo. Loi mang/API -> raise."""
    numbered = "\n".join(f"[{i+1}] {t}" for i, t in enumerate(lines))
    source_name = _source_info(source_lang)["name"]
    prompt = (
        f"Bạn là dịch giả phụ đề từ {source_name} sang tiếng Việt, dịch theo mạch hội thoại.\n"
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


def _looks_untranslated(s, source_lang):
    text = s or ""
    if source_lang == "zh":
        return any("\u4e00" <= ch <= "\u9fff" for ch in text)
    if source_lang == "ja":
        return any(("\u3040" <= ch <= "\u30ff") or ("\u4e00" <= ch <= "\u9fff") for ch in text)
    if source_lang == "ko":
        return any("\uac00" <= ch <= "\ud7af" for ch in text)
    return False


def translate_segments_ai(segments, source_lang="zh", batch=25):
    """Dich toan bo segment bang AI (Groq/Gemini) theo lo (giu ngu canh).
    Lo loi -> fallback Google. Cuoi cung QUET LAI cac doan chua dich -> dich lai."""
    prov = "Groq" if os.environ.get("GROQ_API_KEY", "").strip() else "Gemini"
    info = _source_info(source_lang)
    log(f"Buoc 4: Dich {info['name']} -> Viet bang AI ({prov})...")
    # pyrefly: ignore [missing-import]
    from deep_translator import GoogleTranslator
    gt = None
    n_lo = (len(segments) + batch - 1) // batch
    for start in range(0, len(segments), batch):
        chunk = segments[start:start + batch]
        lines = [s["text"] for s in chunk]
        try:
            vis = _ai_translate_batch(lines, source_lang)
        except Exception as e:
            log(f"  Lo {start//batch+1}/{n_lo} dich AI loi ({str(e)[:50]}) -> Google cho lo nay.")
            vis = [None] * len(lines)
        # Cau nao AI bo sot (None) -> Google RIENG cau do, KHONG bo ca lo
        n_miss = sum(1 for v in vis if not v)
        if n_miss:
            log(f"  Lo {start//batch+1}/{n_lo}: AI sot {n_miss}/{len(lines)} cau -> Google bu rieng.")
            if gt is None:
                gt = GoogleTranslator(source=info["google"], target="vi")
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
    missed = [i for i, s in enumerate(segments)
              if not s.get("vi") or _looks_untranslated(s["vi"], source_lang)]
    if missed:
        log(f"  Co {len(missed)} doan chua dich xong -> dich lai...")
        for st in range(0, len(missed), 15):
            grp = missed[st:st + 15]
            lines = [segments[i]["text"] for i in grp]
            try:
                vis = _ai_translate_batch(lines, source_lang)
            except Exception:
                vis = None
            if vis and len(vis) == len(grp):
                for i, vi in zip(grp, vis):
                    if vi:  # bo qua cau AI van bo sot -> de Google lo sau bat
                        segments[i]["vi"] = vi
        # con sot -> Google tung cau
        still = [i for i in missed
                 if not segments[i].get("vi") or _looks_untranslated(segments[i]["vi"], source_lang)]
        if still:
            if gt is None:
                gt = GoogleTranslator(source=info["google"], target="vi")
            for i in still:
                try:
                    out = gt.translate(segments[i]["text"])
                    if out:
                        segments[i]["vi"] = out
                except Exception:
                    pass
        log(f"  Da dich lai, con {sum(1 for i in missed if _looks_untranslated(segments[i].get('vi',''), source_lang))} doan khong dich duoc.")
    return segments


def translate_segments(segments, source_lang="zh"):
    info = _source_info(source_lang)
    log(f"Buoc 4: Dich {info['name']} -> Viet...")
    import time
    # pyrefly: ignore [missing-import]
    from deep_translator import GoogleTranslator
    tr = GoogleTranslator(source=info["google"], target="vi")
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


_SRT_LEAD = 0.4   # cho phu de Viet hien SOM hon 0.4s (bu tre OCR ghi gio chu Trung)


def write_srt(segments, path):
    lines = []
    segs = sorted(segments, key=lambda s: s["start"])
    for i, s in enumerate(segs, 1):
        start = s["start"] - _SRT_LEAD                       # hien som hon -> khop luc chu Trung hien
        if i > 1:
            start = max(start, segs[i - 2]["end"])           # khong de len cau truoc
        start = max(0.0, start)
        end = s["end"] if s["end"] > start else start + 0.3
        lines += [str(i), f"{_srt_time(start)} --> {_srt_time(end)}", s["vi"], ""]
    path.write_text("\n".join(lines), encoding="utf-8")


_SRT_TS = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _srt_intervals(path, merge_gap=0.6, pad_pre=0.4, pad_post=0.3):
    """Doc khoang (start,end) giay tu file .srt -> khoang CHE blur.
    - Gop cac cau sat nhau (gap < merge_gap) thanh dai che LIEN TUC (thoai lien tuc -> che lien tuc).
    - pad_pre: che bat SOM hon (OCR ghi gio chu Trung thuong TRE -> chu Trung lo truoc khi che,
      nen bat che som de chong lo). pad_post: giu che them chut sau.
    Chi tat che khi IM LANG that su (gap > merge_gap)."""
    try:
        txt = Path(path).read_text(encoding="utf-8")
    except Exception:
        return []
    iv = []
    for m in _SRT_TS.finditer(txt):
        a = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 1000.0
        b = int(m[5]) * 3600 + int(m[6]) * 60 + int(m[7]) + int(m[8]) / 1000.0
        if b > a:
            iv.append((a, b))
    iv.sort()
    merged = []
    for a, b in iv:
        if merged and a - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    # Pad 2 dau roi gop lai neu chong nhau (chong chu Trung lo truoc khi che kip bat)
    padded = [(max(0.0, a - pad_pre), b + pad_post) for a, b in merged]
    out = []
    for a, b in padded:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _ass_time(t):
    """Thoi gian kieu ASS: h:mm:ss.cc (centisecond)."""
    h = int(t // 3600); t -= h * 3600
    m = int(t // 60);   t -= m * 60
    s = int(t);         cs = int(round((t - s) * 100))
    if cs >= 100:
        cs = 99
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_escape(s):
    """Escape text trong ASS (tranh { } va xuong dong lam vo cu phap)."""
    return (s or "").replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def write_floating_ass(captions, path, video_w, video_h):
    """Tao file ASS dat chu Viet DE LEN dung vi tri chu Trung 'troi noi'.
    Moi caption co nhieu 'seg' (bam vi tri tung khung). Moi seg = 2 dong:
    (0) o nen che chu goc theo mau nen + (1) chu Viet o giua o.
    Toa do theo PIXEL goc -> PlayRes = kich thuoc video goc (libass tu scale dong bo)."""
    head = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {video_w}\n"
        f"PlayResY: {video_h}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
        "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Float,Arial,40,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,"
        "2,0,5,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [head]
    for cap in captions:
        vi = _ass_escape(cap.get("vi") or cap.get("text") or "")
        for seg in cap.get("segs", []):
            st, en = _ass_time(seg["start"]), _ass_time(seg["end"])
            padx = seg["w"] * 0.10 + 6
            pady = seg["h"] * 0.14 + 4
            x, y = seg["x"] - padx, seg["y"] - pady
            w, h = seg["w"] + 2 * padx, seg["h"] + 2 * pady
            color = seg.get("color", "&H000000")
            # (0) o nen dac che chu Trung (ve hinh chu nhat \p1)
            rect = (f"{{\\an7\\pos({x:.0f},{y:.0f})\\1c{color}\\bord0\\shad0\\p1}}"
                    f"m 0 0 l {w:.0f} 0 {w:.0f} {h:.0f} 0 {h:.0f}{{\\p0}}")
            lines.append(f"Dialogue: 0,{st},{en},Float,,0,0,0,,{rect}")
            # (1) chu Viet trang vien den o giua o
            cx, cy = seg["x"] + seg["w"] / 2.0, seg["y"] + seg["h"] / 2.0
            fs_h = max(14, int(seg["h"] * 0.92))           # co theo chieu cao chu goc
            # Chu Viet THUONG DAI HON chu Trung -> thu co cho VUA BE NGANG KHUNG (tranh tran/cat mep)
            avail = video_w * 0.92
            fs_w = int(avail / max(1, len(vi)) / 0.58) if vi else fs_h   # ~0.58*fs = be ngang 1 ky tu
            fs = max(12, min(fs_h, fs_w))
            # Giu tam chu trong khung (uoc luong be ngang chu da chon) -> khong loi ra le
            half = len(vi) * fs * 0.58 / 2.0
            cxc = min(max(cx, half + video_w * 0.03), video_w - half - video_w * 0.03)
            txt = (f"{{\\an5\\pos({cxc:.0f},{cy:.0f})\\fs{fs}"
                   f"\\1c&H00FFFFFF&\\3c&H00000000&\\bord2\\shad0}}{vi}")
            lines.append(f"Dialogue: 1,{st},{en},Float,,0,0,0,,{txt}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _translate_floating(events, opts):
    """Dich chu troi noi (Trung -> Viet) -> gan ev['vi']. events = list caption {text, segs}."""
    if not events:
        return events
    tmp = [{"text": ev["text"], "start": 0.0, "end": 0.0} for ev in events]
    try:
        if opts.translate_ai and llm_available():
            tmp = translate_segments_ai(tmp, opts.lang)
        else:
            tmp = translate_segments(tmp, opts.lang)
    except Exception as e:
        log(f"  Dich chu troi noi loi ({str(e)[:50]}) -> giu chu Trung.")
    for ev, s in zip(events, tmp):
        ev["vi"] = (s.get("vi") or ev["text"]).strip()
    return events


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
    if dur > target_dur and target_dur > 0.05:
        ratio = dur / target_dur
        # Gioi han max speedup 3.0x de giong doc van ro nghia
        ratio = min(ratio, 3.0)
        # Chuoi nhieu bo loc atempo vi 1 bo loc atempo cua FFmpeg chi ho tro trong khoang [0.5, 2.0]
        while ratio > 1.8:
            af.append("atempo=1.8")
            ratio /= 1.8
        if ratio > 1.01:
            af.append(f"atempo={ratio:.4f}")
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
    """Tao 1 track audio long tieng Viet, dong bo chinh xac theo timestamp goc."""
    voice, rate, pitch = opts.voice, opts.rate, opts.pitch
    eng = "FPT.AI" if (getattr(opts, "tts_engine", "edge") == "fpt" and fpt_available()) else "edge-tts"
    log(f"Buoc 5: Tao giong long tieng Viet (TTS - {eng})...")
    clips_dir = workdir / "clips"
    clips_dir.mkdir(exist_ok=True)

    concat_items = []
    cursor = 0.0
    num_segs = len(segments)
    for i, s in enumerate(segments):
        start_t = float(s["start"])
        end_t = float(s["end"])

        # Max slot khong vuot qua thoi diem bat dau cua doan ke tiep (chong tich tu delay)
        if i + 1 < num_segs:
            next_start = float(segments[i + 1]["start"])
            avail = max(0.2, next_start - start_t)
            slot = max(0.3, min(end_t - start_t, avail))
        else:
            slot = max(0.3, end_t - start_t)

        # Neu cursor chua den start_t -> chen khoang lang (silence) de doan audio bat dau DUNG start_t
        if start_t > cursor + 0.01:
            gap = start_t - cursor
            sil = clips_dir / f"sil_{i}.wav"
            run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                 "-t", f"{gap:.3f}", "-ar", "24000", "-ac", "1", str(sil)])
            concat_items.append(sil)
            cursor = start_t
        elif cursor > start_t + 0.05:
            # Neu clip truoc loi qua start_t, thu nho slot cua clip nay de cursor bat kip lai
            if i + 1 < num_segs:
                slot = max(0.2, float(segments[i + 1]["start"]) - cursor)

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
        if raw and raw.exists() and ffprobe_duration(raw) > 0.05:
            fit_clip(raw, fitted, slot)
        else:
            run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                 "-t", f"{slot:.3f}", "-ar", "24000", "-ac", "1", str(fitted)])
        concat_items.append(fitted)
        cursor = cursor + ffprobe_duration(fitted)
        print(f"    TTS doan {i+1}/{num_segs}", flush=True)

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
def build_video_filter(video, srt_name, opts, srt_path=None):
    """Tao chuoi filter video. Thu tu quan trong: bien doi hinh TRUOC, phu de SAU
    (de chu khong bi lat/mo). Speed xu ly o pass rieng cuoi cung."""
    parts = []
    # 0. Chu TROI NOI: dat ASS o NGAY DAU (do phan giai GOC, PlayRes=khung goc) -> toa do
    #    OCR khop chinh xac; crop/scale phia sau bien doi overlay cung video.
    if getattr(opts, "floating_ass", ""):
        parts.append(f"ass={opts.floating_ass}")
    # 1. Crop vien (xoa watermark ria) + phong to lai
    if opts.crop and opts.crop > 0:
        w, h = ffprobe_wh(video)
        m = max(0.0, min(opts.crop, 0.3))
        parts.append(f"crop=in_w*{1-2*m:.4f}:in_h*{1-2*m:.4f}:in_w*{m:.4f}:in_h*{m:.4f}")
        if w and h:
            parts.append(f"scale={w}:{h}")
    # 2. Chuan hoa khung dich.
    #    - Khung nguon GAN giong khung dich: fill (phong to roi cat) -> day khit, khong meo.
    #    - Khung nguon LECH NHIEU (vd nguon DOC 9:16 -> xuat NGANG 16:9): KHONG zoom-cat (se
    #      vo hinh, chi con 1 dai giua). Thay vao do dat video VUA KHIT giua khung + lap 2 ben
    #      bang chinh video phong to + lam mo (kieu Reels), giu nguyen toan bo noi dung.
    if opts.scale:
        try:
            sw, sh = opts.scale.lower().split("x")
            sw, sh = int(sw), int(sh)
            w0, h0 = ffprobe_wh(video)
            tgt_ar = sw / sh
            src_ar = (w0 / h0) if (w0 and h0) else tgt_ar
            if abs(src_ar - tgt_ar) / tgt_ar > 0.12:
                # 1 phan tu = ca do thi split/overlay (composes voi chuoi tuyen tinh 2 dau)
                parts.append(
                    f"split[_bg][_fg];"
                    f"[_bg]scale={sw}:{sh}:force_original_aspect_ratio=increase,"
                    f"crop={sw}:{sh},boxblur=28:2[_bgb];"
                    f"[_fg]scale={sw}:{sh}:force_original_aspect_ratio=decrease[_fgb];"
                    f"[_bgb][_fgb]overlay=(W-w)/2:(H-h)/2"
                )
                log(f"  Khung nguon {w0}x{h0} lech nhieu voi {sw}x{sh} -> dat giua + nen mo 2 ben "
                    f"(khong zoom vo hinh).")
            else:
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
    # Vi tri dai che: mac dinh sat day (ct=0.90). Neu OCR thay chu Trung nam CAO
    # (cover_y > 0) -> che + dat phu de Viet DUNG CHO do (chong dinh kieu video ngang).
    # Band blur CHI cao bang chu (cover_h da gom ca 2 dong neu co) + le nho -> khong che man hinh.
    if opts.sub_cover and opts.cover_y and opts.cover_y > 0.12:
        # Vi tri phu de Trung XE DICH theo dong (do thuc te: dinh ~70-72%, day ~74-79%) nen
        # dai che phai du phu khoang dao dong -> phu kin, khong lo chu (nhat la phia DUOI).
        # Van chi che vung phu de (1/4 duoi), khong cham mat/than chu the.
        bh = max(0.08, min(0.13, (opts.cover_h or 0.04) * 1.5 + 0.04))
        # Bias XUONG: phu nhieu hon phia duoi (chu hay lo o canh duoi).
        ct = max(0.0, min(0.88, opts.cover_y - bh * 0.37))
    else:
        bh, ct = 0.08, 0.90
    band_mid = ct + bh / 2.0          # TAM dai blur (de canh GIUA phu de Viet vao day)

    # 6. Phu de Viet: chuan bi chuoi filter (dat SAU khi che chu Trung)
    sub_filter = ""
    if opts.sub and srt_name:
        fs = max(6, int(opts.sub_size))
        # Canh GIUA phu de Viet vao dai blur: MarginV (khoang cach day khung, he 288) =
        # vi tri TAM dai tu day - nua chieu cao chu (fs*0.6) -> chu nam chinh giua dai.
        if opts.sub_cover:
            mvv = max(2, int((1.0 - band_mid) * 288 - fs * 0.6))
        else:
            mvv = 40
        if opts.sub_box:
            # Chu DEN tren nen TRANG (BorderStyle=3 = hop nen dac). Mau ASS = &HAABBGGRR
            style = (f"FontName=Arial,FontSize={fs},PrimaryColour=&H00000000,"
                     f"OutlineColour=&H00FFFFFF,BorderStyle=3,Outline=4,Shadow=0,MarginV={mvv}")
        else:
            # Chu trang vien den (kieu cu)
            style = f"FontName=Arial,FontSize={fs},Outline=1,Shadow=0,MarginV={mvv}"
        sub_filter = f"subtitles={srt_name}:force_style='{style}'"

    # 5b. Che phu de Trung goc: dai blur (vua dong chu) o DUNG vi tri chu Trung,
    # roi burn phu de Viet (box trang) DE LEN che chu Trung.
    if opts.sub_cover:
        pre = ",".join(parts)
        prefix = (pre + ",") if pre else ""
        tail = ("," + sub_filter) if sub_filter else ""
        # CHI bat blur trong cac khoang CO phu de (theo .srt) -> khong con dai blur
        # luon hien o giua man hinh khi dang khong co thoai.
        enable = ""
        intervals = _srt_intervals(srt_path) if srt_path else []
        if intervals:
            expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in intervals)
            enable = f":enable='{expr}'"
        return (
            f"{prefix}split[covm][covs];"
            f"[covs]crop=iw:ih*{bh:.4f}:0:ih*{ct:.4f},boxblur=22:3:6:2,"
            f"eq=brightness=-0.08:contrast=0.92[covb];"
            f"[covm][covb]overlay=0:H*{ct:.4f}{enable}{tail}"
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
    """Tim 1 font he thong ho tro tieng Viet (Windows + Linux/Mac)."""
    # Windows
    for f in ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "tahoma.ttf"):
        p = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / f
        if p.exists():
            return p
    # Linux/Mac: cac font pho bien co du chu tieng Viet
    for p in (Path.home() / ".local/share/fonts/BeVietnamPro-SemiBold.ttf",
              Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
              Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
              Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
              Path("/Library/Fonts/Arial.ttf")):
        if p.exists():
            return p
    # Cuoi cung: hoi fontconfig (Linux/Mac)
    try:
        import shutil
        if shutil.which("fc-match"):
            out = subprocess.run(["fc-match", "-f", "%{file}", "sans:lang=vi"],
                                 capture_output=True, text=True, timeout=5)
            cand = Path(out.stdout.strip())
            if out.returncode == 0 and cand.exists():
                return cand
    except Exception:
        pass
    return None


_NVENC = None


def _has_nvenc():
    """Thu encode 1 khung bang h264_nvenc (cache lai). Chi liet ke trong -encoders la
    KHONG du: ban ffmpeg co the build kem NVENC nhung may khong co GPU/driver NVIDIA
    (loi 'Cannot load libcuda.so.1'). Thu that -> khoi hong 1 lan encode dai."""
    global _NVENC
    if _NVENC is None:
        try:
            res = subprocess.run(
                [FFMPEG, "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.1",
                 "-c:v", "h264_nvenc", "-f", "null", "-"],
                capture_output=True, text=True, timeout=60)
            _NVENC = res.returncode == 0
        except Exception:
            _NVENC = False
    return _NVENC


def _vcodec_args(opts, force_x264=False):
    """Args codec video: GPU NVENC (neu bat gpu_encode) hoac x264 (CPU)."""
    if not force_x264 and getattr(opts, "gpu_encode", False) and _has_nvenc():
        # NVENC dung -cq thay -crf; preset p1(nhanh)..p7(net), p5 can bang.
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
                "-cq", str(opts.crf), "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", opts.preset, "-crf", str(opts.crf)]


def _run_encode(build_cmd, opts, cwd):
    """Chay lenh encode (build_cmd nhan list args codec). NVENC loi -> tu lui ve x264 (CPU)."""
    try:
        run(build_cmd(_vcodec_args(opts)), cwd=cwd)
    except Exception as e:
        if getattr(opts, "gpu_encode", False) and _has_nvenc():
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
    if opts.hook or opts.cta or opts.brand or opts.promo or opts.product_info or opts.banner:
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
            # ten shop nho o goc tren trai; ha xuong ~11% + le 7% de khong bi UI top TikTok che
            (workdir / "brand.txt").write_text(_safe_draw(opts.brand), encoding="utf-8")
            fs = int(H * 0.030)
            vparts.append(f"drawtext=fontfile=font.ttf:textfile=brand.txt:fontsize={fs}:"
                          "fontcolor=white@0.9:borderw=2:bordercolor=black:x=w*0.07:y=h*0.11")
            need.append("brand")
        if opts.product_info:
            # thong tin san pham: chu vang nen mo, GIUA khung, hien suot video
            (workdir / "pinfo.txt").write_text(_safe_draw(_wrap(opts.product_info, 22)), encoding="utf-8")
            fs = int(H * 0.032)
            vparts.append(f"drawtext=fontfile=font.ttf:textfile=pinfo.txt:fontsize={fs}:"
                          "fontcolor=yellow:borderw=1:bordercolor=black:"
                          "box=1:boxcolor=black@0.5:boxborderw=14:x=(w-text_w)/2:y=(h-text_h)/2")
            need.append("pinfo")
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
    vf = build_video_filter(video, srt_name, opts, srt_path=srt_path)

    # Co can hau ky (cat lang/hook/cta/brand/promo/speed) khong?
    need_post = (trim_start > 0.01 or opts.hook or opts.cta or opts.brand or opts.promo
                 or opts.product_info or opts.banner or abs(opts.speed - 1.0) > 0.001)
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

_FLOAT_HEADER = "===== CHU TREN MAN HINH (tieu de tren cung / nhan noi) — [Fn] ====="


def _segments_to_editable(segments, floating=None):
    """segments -> van ban SUA TAY (moi dong 1 cau Viet, [n] = thoai, [Fn] = chu troi noi)."""
    lines = [f"[{i}] {(s.get('vi') or '').strip()}" for i, s in enumerate(segments, 1)]
    if floating:
        lines += ["", _FLOAT_HEADER]
        lines += [f"[F{i}] {(f.get('vi') or f.get('text') or '').strip()}"
                  for i, f in enumerate(floating, 1)]
    return "\n".join(lines)


def _segments_to_reference(segments, floating=None):
    """Cot chu Trung goc (CHI DOC) — cung so thu tu de doi chieu khi sua."""
    lines = [f"[{i}] {(s.get('text') or '').strip()}" for i, s in enumerate(segments, 1)]
    if floating:
        lines += ["", _FLOAT_HEADER]
        lines += [f"[F{i}] {(f.get('text') or '').strip()}"
                  for i, f in enumerate(floating, 1)]
    return "\n".join(lines)


_EDIT_LINE = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")
_FLOAT_EDIT_LINE = re.compile(r"^\s*\[F(\d+)\]\s?(.*)$")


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


def _apply_floating_edit(floating, text):
    """Ghi ban dich da sua cho CHU TROI NOI theo [Fn] (cung quy tac: trong=giu goc, '-'=an)."""
    if not floating:
        return floating
    edited = {}
    for ln in (text or "").splitlines():
        m = _FLOAT_EDIT_LINE.match(ln)
        if m:
            edited[int(m.group(1))] = m.group(2).strip()
    out, hidden = [], 0
    for i, f in enumerate(floating, 1):
        v = edited.get(i)
        if v in _HIDE_TOKENS:        # go '-' -> an chu troi noi nay
            hidden += 1
            continue
        if v:
            f["vi"] = v
        out.append(f)
    if hidden:
        log(f"  An {hidden} chu troi noi (go dau '-').")
    return out


def _prepare_segment_translations(segments, opts: Options, supplied_translation=None):
    """Gan ban dich co san theo [n], hoac dich may neu khong duoc cung cap."""
    if supplied_translation is None:
        if opts.translate_ai and llm_available():
            return translate_segments_ai(segments, opts.lang)
        return translate_segments(segments, opts.lang)

    edited = {}
    for line in supplied_translation.splitlines():
        match = _EDIT_LINE.match(line)
        if match:
            edited[int(match.group(1))] = match.group(2).strip()

    expected = set(range(1, len(segments) + 1))
    supplied = set(edited)
    missing = sorted(index for index in expected if not edited.get(index))
    extra = sorted(supplied - expected)
    if missing or extra:
        details = []
        if missing:
            details.append("thieu " + ", ".join(f"[{index}]" for index in missing[:10]))
        if extra:
            details.append("thua " + ", ".join(f"[{index}]" for index in extra[:10]))
        raise RuntimeError(
            f"Ban dich khong khop {len(segments)} dong timing: " + "; ".join(details))

    for index, segment in enumerate(segments, 1):
        value = edited[index]
        segment["vi"] = "" if value in _HIDE_TOKENS else value
    log(f"  Da nhan san {len(segments)} dong tieng Viet -> bo qua dich AI/Google.")
    return segments


def _prepare_floating_translations(floating, supplied_translation):
    """Gan chu Viet [Fn] cho cac chu troi noi ma khong goi dich may."""
    edited = {}
    for line in supplied_translation.splitlines():
        match = _FLOAT_EDIT_LINE.match(line)
        if match:
            edited[int(match.group(1))] = match.group(2).strip()
    missing = [index for index in range(1, len(floating) + 1) if not edited.get(index)]
    extra = sorted(set(edited) - set(range(1, len(floating) + 1)))
    if missing or extra:
        details = []
        if missing:
            details.append("thieu " + ", ".join(f"[F{index}]" for index in missing[:10]))
        if extra:
            details.append("thua " + ", ".join(f"[F{index}]" for index in extra[:10]))
        raise RuntimeError(
            f"Ban dich chu troi noi khong khop {len(floating)} dong: " + "; ".join(details))
    for index, item in enumerate(floating, 1):
        value = edited[index]
        item["vi"] = "" if value in _HIDE_TOKENS else value
    return floating


def _phase_translate(url, name, opts: Options, supplied_translation=None):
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
        # GIU NGUYEN GOC = bo overlay chu (hook/cta/promo/banner), NHUNG GIU ten shop (brand)
        # de gan thuong hieu goc tren. Van toi uu hinh (crop/scale/mirror/grade) + xoa logo.
        opts.hook = ""
        opts.cta = ""
        opts.promo = ""
        opts.banner = False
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
    _meta = {}
    if opts.use_ocr:
        try:
            import ocr_sub
            # Gop bat TITLE vao chung luot OCR dich (khong mo lai video) -> nhanh hon
            segments = ocr_sub.extract_subs_ocr(
                video, region_top=opts.ocr_region, meta=_meta, source_lang=opts.lang,
                grab_title=opts.ocr_top_line, title_secs=opts.top_secs)
            # Che dai blur DUNG CHO chu Trung (chong dinh kieu video ngang khi chu nam cao)
            if _meta.get("cover_y"):
                opts.cover_y = _meta["cover_y"]
                opts.cover_h = _meta.get("cover_h", 0.0)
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
    # Co ban dich [n] do nguoi dung dan san -> dung nguyen van, chi lay timing tu OCR/Whisper.
    # Khong co -> dich nhu pipeline cu (AI truoc, Google fallback).
    segments = _prepare_segment_translations(segments, opts, supplied_translation)

    srt_path = workdir / "sub.srt"
    write_srt(segments, srt_path)
    (workdir / "transcript.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")

    # BAT chu troi noi (tieu de/caption khong co dinh) tren ca man hinh -> dich
    floating = []
    if opts.ocr_floating:
        try:
            import ocr_sub
            floating = ocr_sub.extract_floating_captions(video)
        except Exception as e:
            log(f"  Bat chu troi noi loi ({str(e)[:60]}).")
            floating = []
    # BAT title hien DAU video. Uu tien lay tu lUOT OCR dich (da gop, khong mo lai video).
    # Chi khi dich bang AM THANH (khong chay OCR) moi can quet rieng ~top_secs giay dau.
    if opts.ocr_top_line:
        top = _meta.get("title")            # da gop trong luot OCR dich (2s dau) -> [] hoac list
        if top is None:                     # chi khi dich bang AM THANH (khong chay OCR)
            try:
                import ocr_sub
                hs = opts.top_secs if opts.top_secs and opts.top_secs > 0 else 2.0
                top = ocr_sub.extract_floating_captions(video, head_secs=hs)
            except Exception as e:
                log(f"  Bat title dau video loi ({str(e)[:60]}).")
                top = []
        floating = (floating or []) + (top or [])
    if floating:
        if supplied_translation is None:
            floating = _translate_floating(floating, opts)
        else:
            floating = _prepare_floating_translations(floating, supplied_translation)
    return ("edit", {"video": str(video), "workdir": str(workdir),
                     "segments": segments, "floating": floating})


def _phase_build(name, segments, video, workdir, opts: Options, floating=None):
    """PHA 2: SEO + cat lang dau + ghep video (long tieng / chi phu de).
    floating = list chu troi noi (neu co) -> burn ASS de len dung vi tri."""
    video = Path(video)
    workdir = Path(workdir)
    srt_path = workdir / "sub.srt"
    write_srt(segments, srt_path)
    (workdir / "transcript.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")

    # Chu troi noi -> file ASS dat dung vi tri (che chu Trung). Burn ngay tu pass dau (mux).
    opts.floating_ass = ""
    if floating:
        w, h = ffprobe_wh(video)
        if w and h:
            fa = workdir / "floating.ass"
            write_floating_ass(floating, fa, w, h)
            opts.floating_ass = fa.name
            log(f"  Dat {len(floating)} chu troi noi (Viet) de len dung vi tri.")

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
    return _phase_build(name, data["segments"], data["video"], data["workdir"], opts,
                        data.get("floating"))


def translate_only(url, name, opts: Options, supplied_translation=None):
    """PHA 1 cho che do 2 BUOC: dich xong -> luu state.json + tra ban dich de SUA TAY.
    GIU work/ (khong xoa) de buoc 2 ghep lai. Neu bat banner & chua nhap title -> tao
    san title giat tit (tu SEO) de nguoi dung SUA truoc khi ghep.
    Tra dict: {status:'done', out_path} | {status:'edit', name, n, editable, reference, banner_title}."""
    status, data = _phase_translate(url, name, opts, supplied_translation)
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
        "floating": data.get("floating", []),
        "opts": asdict(opts),
    }
    (workdir / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    floating = data.get("floating", [])
    editable = _segments_to_editable(segments, floating)
    (OUTPUT / f"{name}.edit.txt").write_text(editable, encoding="utf-8")
    action = "Da nap ban dich co san" if supplied_translation is not None else "Da dich xong"
    log(f"  {action} {len(segments)} dong"
        + (f" + {len(floating)} chu troi noi" if floating else "")
        + ". Sua ban dich (va title) roi bam 'Tiep tuc ghep video'.")
    return {"status": "edit", "name": name, "n": len(segments),
            "editable": editable,
            "reference": _segments_to_reference(segments, floating),
            "banner_title": suggested_title}


def resume_build(name, edited_text, banner_title=None, new_opts: "Options" = None):
    """PHA 2 cho che do 2 BUOC: doc ban dich da sua (+ title da sua) -> ghep video.
    new_opts != None: GHEP LAI voi option MOI tu giao dien (doi ti le/grade/giong... ma KHONG
    dich lai). Giu lai vi tri chu Trung do OCR (cover_y/h). KHONG xoa work -> ghep lai nhieu lan."""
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
    floating = _apply_floating_edit(state.get("floating") or [], edited_text)
    saved = Options(**state["opts"])
    if new_opts is not None:
        opts = new_opts
        opts.cover_y = saved.cover_y     # giu vi tri/chieu cao chu Trung do OCR (de che dung cho)
        opts.cover_h = saved.cover_h
        if banner_title is not None and banner_title.strip():
            opts.banner_title = banner_title.strip()
    else:
        opts = saved
        if banner_title is not None:
            opts.banner_title = banner_title.strip()
    # GIU lai work + state.json -> co the doi option roi GHEP LAI nhieu lan (khong dich lai)
    opts.clean_work = False
    return _phase_build(name, segments, state["video"], state["workdir"], opts, floating)


def main():
    ap = argparse.ArgumentParser(description="Remake video Trung -> Viet")
    ap.add_argument("url", help="Link video hoac link kenh (douyin/bilibili/youtube...)")
    ap.add_argument("--model", default="medium", help="Whisper: tiny/base/small/medium")
    ap.add_argument("--lang", default="zh", choices=list(SOURCE_LANGS),
                    help="Ngon ngu goc: zh/ko/en/ja (mac dinh zh)")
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
