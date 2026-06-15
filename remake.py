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
import subprocess
import sys
from dataclasses import dataclass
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
    sub: bool = True              # burn phu de
    sub_size: int = 12            # co chu phu de (nho ~ 10-12, lon ~ 18+)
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
def download(url, workdir):
    log("Buoc 1: Tai video...")
    p = Path(url)
    if p.exists() and p.is_file():
        log(f"  Dung file local: {p}")
        return p
    out_tpl = str(workdir / "source.%(ext)s")
    run([sys.executable, "-m", "yt_dlp", "-f", "bv*+ba/b",
         "--merge-output-format", "mp4", "-o", out_tpl, url])
    vids = [v for v in workdir.glob("source.*")
            if v.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
    if not vids:
        raise RuntimeError("Khong tai duoc video.")
    return vids[0]


def get_channel_videos(channel_url, limit):
    """Lay <limit> URL video moi nhat tu 1 kenh/playlist."""
    log(f"Liet ke {limit} video moi nhat tu kenh...")
    res = run([sys.executable, "-m", "yt_dlp", "--flat-playlist",
               "-I", f"1:{limit}", "--print", "%(url)s", channel_url])
    urls = [ln.strip() for ln in res.stdout.splitlines() if ln.strip().startswith("http")]
    log(f"  Tim thay {len(urls)} video.")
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

    segments, _ = model.transcribe(str(wav), language=lang, vad_filter=True, beam_size=5)
    out = []
    for s in segments:
        text = s.text.strip()
        if text:
            out.append({"start": float(s.start), "end": float(s.end), "text": text})
            print(f"    [{s.start:6.1f}-{s.end:6.1f}] {text}", flush=True)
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


# ---------------- Buoc 4: Dich ----------------
def translate_segments(segments):
    log("Buoc 4: Dich Trung -> Viet...")
    # pyrefly: ignore [missing-import]
    from deep_translator import GoogleTranslator
    tr = GoogleTranslator(source="zh-CN", target="vi")
    for i, s in enumerate(segments):
        try:
            s["vi"] = tr.translate(s["text"]) or s["text"]
        except Exception as e:
            log(f"  Loi dich doan {i}: {e} -> giu nguyen")
            s["vi"] = s["text"]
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


def build_dub_track(segments, voice, workdir, rate="+0%", pitch="+0Hz"):
    """Tao 1 track audio long tieng Viet, dong bo theo timestamp goc."""
    log("Buoc 5: Tao giong long tieng Viet (TTS)...")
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
        try:
            asyncio.run(_synth(s["vi"], seg_voice, raw, rate, pitch))
        except Exception as e:
            log(f"  TTS loi doan {i}: {e}")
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
    # 5. Xoa logo co dinh
    if opts.delogo:
        try:
            x, y, ww, hh = opts.delogo.split(":")
            parts.append(f"delogo=x={int(x)}:y={int(y)}:w={int(ww)}:h={int(hh)}")
        except Exception:
            log("  --delogo sai dinh dang (can x:y:w:h), bo qua.")
    # 6. Phu de (cuoi cung)
    if opts.sub:
        fs = max(6, int(opts.sub_size))
        parts.append(f"subtitles={srt_name}:force_style='FontName=Arial,FontSize={fs},Outline=1,Shadow=0,MarginV=40'")
    return ",".join(parts)


def final_speed_pass(in_path, out_path, speed):
    """Doi toc do toan bo video+audio (sau khi da burn phu de) -> giu dong bo."""
    log(f"  Doi toc do x{speed} (chong trung lap)...")
    run([FFMPEG, "-y", "-i", str(in_path),
         "-vf", f"setpts=PTS/{speed:.4f}",
         "-af", f"atempo={speed:.4f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "aac", "-b:a", "160k", str(out_path)])


def mux(video, audio_wav, srt_path, out_path, opts):
    log("Buoc 8: Ghep video + giong moi + toi uu nen tang...")
    workdir = Path(srt_path).parent
    vf = build_video_filter(video, Path(srt_path).name, opts)

    # Neu can doi toc do -> render ra file tam roi chay pass speed cuoi
    need_speed = abs(opts.speed - 1.0) > 0.001
    target = (workdir / "premux.mp4") if need_speed else out_path

    cmd = [FFMPEG, "-y", "-i", str(video), "-i", str(audio_wav)]
    if vf:
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    else:
        cmd += ["-c:v", "copy"]
    if opts.fps and opts.fps > 0:
        cmd += ["-r", str(opts.fps)]
    af = []
    if opts.normalize_audio:
        af.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    if af:
        cmd += ["-af", ",".join(af)]
    cmd += ["-c:a", "aac", "-b:a", "160k"]
    if opts.strip_meta:
        cmd += ["-map_metadata", "-1"]
    cmd += ["-shortest", str(target)]
    run(cmd, cwd=str(workdir))

    if need_speed:
        final_speed_pass(target, out_path, opts.speed)


# ---------------- Pipeline cho 1 video ----------------
def process_one(url, name, opts: Options):
    WORK.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    workdir = WORK / name
    workdir.mkdir(exist_ok=True)

    video = download(url, workdir)
    wav = extract_audio(video, workdir)
    segments = transcribe(wav, opts.model, opts.lang)
    if not segments:
        log("Khong co thoai nao -> dung.")
        return None
    if opts.auto_gender:
        detect_genders(wav, segments, opts)
    segments = translate_segments(segments)

    srt_path = workdir / "sub.srt"
    write_srt(segments, srt_path)
    (workdir / "transcript.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")

    dub = build_dub_track(segments, opts.voice, workdir, opts.rate, opts.pitch)

    final_audio = dub
    if opts.keep_music:
        try:
            music = separate_music(video, workdir)
            final_audio = mix_audio(dub, music, opts.music_vol, workdir / "final_audio.wav")
        except Exception as e:
            log(f"  Tach nhac nen that bai ({e}) -> dung giong Viet khong nhac nen.")

    out_path = OUTPUT / f"{name}.mp4"
    mux(video, final_audio, srt_path, out_path, opts)
    log(f"XONG! Video tai: {out_path}")
    return out_path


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
        sub=not args.no_sub, keep_music=args.keep_music, music_vol=args.music_vol,
        crop=args.crop, delogo=args.delogo,
        scale=scale, fps=args.fps, grade=args.grade, mirror=args.mirror,
        speed=args.speed, normalize_audio=not args.no_normalize,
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
