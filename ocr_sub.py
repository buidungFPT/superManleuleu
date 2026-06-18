#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ocr_sub.py - Doc phu de tieng Trung CHAY SAN tren video bang OCR (RapidOCR/onnxruntime).

Thay vi nghe am thanh (Whisper), doc thang chu tren hinh -> bat 100% cau dang hien,
timing chuan (chu hien luc nao -> phu de Viet hien dung luc do).

extract_subs_ocr(video) -> list segments [{start, end, text}] (text la tieng Trung).
"""

import re

import remake as R

_ocr = None


def _get_ocr():
    global _ocr
    if _ocr is None:
        # pyrefly: ignore [missing-import]
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    return _ocr


def _norm(s):
    """Bo khoang trang + dau cau de so sanh 2 dong co giong nhau khong."""
    return re.sub(r"[\s，。、！？!?.,…·:：;；\"'’”]+", "", s or "")


def _similar(a, b):
    """2 dong OCR co coi la cung 1 phu de khong (chong nhieu OCR nhay)."""
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if short in long:
        return True
    common = sum(1 for ch in short if ch in long)
    return common / len(short) >= 0.7


def _box_h(box):
    return max(p[1] for p in box) - min(p[1] for p in box)


def _cjk_count(s):
    return sum(1 for ch in s if "一" <= ch <= "鿿")


def _is_chinese_line(txt):
    """Dong co phai phu de tieng Trung khong (loai do hoa: 'X★★★', 'AFA', ti so...).
    Phu de that gan nhu toan chu Han; do hoa thi nhieu ky hieu/Latin/so."""
    cjk = _cjk_count(txt)
    if cjk < 1:
        return False
    alnum = sum(1 for ch in txt if ch.isalnum())  # CJK + Latin + so
    return cjk >= 0.5 * max(1, alnum)


def _join_line(res, min_conf):
    """Gop o chu OCR thanh 1 dong. CHI lay cum chu THAP NHAT (phu de o day),
    bo chu/do hoa nam cao hon (man hinh dien thoai, logo, ti so...) va dong it chu Han."""
    if not res:
        return ""
    items = [(box, txt, conf) for (box, txt, conf) in res
             if conf >= min_conf and txt.strip() and _is_chinese_line(txt)]
    if not items:
        return ""

    def cy(box):
        return sum(p[1] for p in box) / 4.0

    def cx(box):
        return sum(p[0] for p in box) / 4.0

    # Phu de luon o DUOI CUNG -> chi giu cac o gan o thap nhat (trong ~1.8 chieu cao dong).
    # Loai bo chu do hoa nam cao hon trong vung quet.
    max_cy = max(cy(b) for b, _, _ in items)
    line_h = max(_box_h(b) for b, _, _ in items) or 20
    items = [it for it in items if cy(it[0]) >= max_cy - 1.8 * line_h]

    items.sort(key=lambda it: (round(cy(it[0]) / 20), cx(it[0])))
    return "".join(t.strip() for _, t, _ in items)


def extract_subs_ocr(video, workdir=None, region_top=0.78, sample_fps=2.0, min_conf=0.55):
    """Doc phu de chay san o vung DAY video. Tra segments [{start,end,text}]."""
    R.log("Buoc 3 (OCR): Doc chu Trung chay san tren video...")
    # pyrefly: ignore [missing-import]
    import cv2
    ocr = _get_ocr()
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / max(0.5, sample_fps)))
    dur = R.ffprobe_duration(video)
    sample_dt = step / fps

    # pyrefly: ignore [missing-import]
    import numpy as np
    raw = []
    idx = 0
    prev_mask = None
    prev_text = ""
    last_ocr_t = -999.0
    n_ocr = 0
    FORCE_EVERY = 1.5   # an toan: du mat na "giong", cu ~1.5s OCR lai 1 lan de KHONG bo sot
    while True:
        if not cap.grab():
            break
        if idx % step == 0:
            ret, frame = cap.retrieve()
            if ret is not None and frame is not None:
                t = idx / fps
                h = frame.shape[0]
                crop = frame[int(h * region_top):, :]
                # Mat na CHU SANG (chu phu de thuong trang/vang): chong nen chuyen dong
                # -> chi OCR LAI khi chu doi (bo qua khung trung). Nguong sang 160 bat ca chu vang.
                gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                mask = (cv2.resize(gray, (128, 36)) > 160).astype(np.int16)
                if prev_mask is None:
                    changed = True
                else:
                    changed = float(np.mean(np.abs(mask - prev_mask))) > 0.012
                prev_mask = mask
                # OCR khi: chu doi, HOAC da qua FORCE_EVERY giay (luoi an toan chong sot)
                if changed or (t - last_ocr_t) >= FORCE_EVERY:
                    c = crop
                    if c.shape[1] > 1280:          # thu nho cho OCR nhanh hon
                        sc = 1280.0 / c.shape[1]
                        c = cv2.resize(c, (1280, max(1, int(c.shape[0] * sc))))
                    try:
                        res, _ = ocr(c)
                    except Exception:
                        res = None
                    prev_text = _join_line(res, min_conf)
                    last_ocr_t = t
                    n_ocr += 1
                raw.append((t, prev_text))
        idx += 1
    cap.release()
    R.log(f"  (OCR {n_ocr} khung / {len(raw)} khung quet -> bo qua khung trung cho nhanh)")

    # Gom cac khung lien tiep cung 1 phu de -> 1 doan
    segs = []
    cur_text, cur_start, cur_end = None, None, None
    for t, line in raw:
        if line and cur_text is not None and _similar(cur_text, line):
            cur_end = t
            # giu ban dai hon (OCR doi khi thieu chu)
            if len(_norm(line)) > len(_norm(cur_text)):
                cur_text = line
        else:
            if cur_text:
                segs.append({"start": cur_start, "end": cur_end + sample_dt, "text": cur_text})
            if line:
                cur_text, cur_start, cur_end = line, t, t
            else:
                cur_text = None
    if cur_text:
        segs.append({"start": cur_start, "end": cur_end + sample_dt, "text": cur_text})

    # Loc: bo doan qua ngan (nhieu OCR) va doan keo dai gan het video (logo/watermark co dinh)
    out = []
    for s in segs:
        d = s["end"] - s["start"]
        if d < 0.25:
            continue
        if dur > 0 and d > 0.85 * dur:
            continue
        s["text"] = s["text"].strip()
        out.append(s)
        print(f"    [{s['start']:6.1f}-{s['end']:6.1f}] {s['text']}", flush=True)
    R.log(f"  OCR tim thay {len(out)} dong phu de.")
    return out
