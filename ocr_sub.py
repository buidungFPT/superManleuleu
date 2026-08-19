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
_source_lang = "zh"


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
    """Dong co phai chu cua ngon ngu nguon khong."""
    if _source_lang == "ko":
        chars = sum(1 for ch in txt if "\uac00" <= ch <= "\ud7af")
    elif _source_lang == "ja":
        chars = sum(1 for ch in txt
                    if ("\u3040" <= ch <= "\u30ff") or ("\u4e00" <= ch <= "\u9fff"))
    elif _source_lang == "en":
        chars = sum(1 for ch in txt if ch.isalpha() and ch.isascii())
    else:
        chars = _cjk_count(txt)
    if chars < 1:
        return False
    alnum = sum(1 for ch in txt if ch.isalnum())  # CJK + Latin + so
    return chars >= 0.5 * max(1, alnum)


# Cau canh bao/watermark/quang cao hay chay co dinh -> chan san (du tan suat khong bat duoc)
_WATERMARK_PHRASES = (
    "不支持任何形式赌博", "纯属虚构", "剧情演绎", "无不良引导", "请勿模仿",
    "情节虚构", "切勿模仿", "理性投资", "珍爱生命", "如有雷同",
    # Canh bao ruou bia / quang cao chen vao (video co san pham) -> bo
    "警告警告", "禁止酒", "禁止酗酒", "理性饮酒", "适量饮酒", "未成年",
    "比比赞", "代餐面包",
)


def _is_watermark(txt):
    return any(p in txt for p in _WATERMARK_PHRASES)


def _pick_dialogue_cluster(items, line_h):
    """Tu list [(box, txt)] -> tra CUM CHU (list [(box,txt)]) co NHIEU KY TU NHAT = dong thoai.
    Gom cac o thanh dai ngang (cy gan nhau <=1.8 chieu cao dong), chon dai nhieu chu nhat.
    Thay vi lay cum THAP NHAT (de bat nham nhan/bao bi san pham nam DUOI phu de)."""
    def _cy(box):
        return sum(p[1] for p in box) / 4.0
    ordered = sorted(items, key=lambda it: _cy(it[0]))
    clusters = []
    for box, txt in ordered:
        if clusters and abs(_cy(box) - _cy(clusters[-1][-1][0])) <= 1.8 * line_h:
            clusters[-1].append((box, txt))
        else:
            clusters.append([(box, txt)])
    # nhieu ky tu nhat = dong thoai; hoa nhau -> uu tien cum THAP hon (gan day)
    return max(clusters, key=lambda c: (sum(len(_norm(t)) for _, t in c),
                                        max(_cy(b) for b, _ in c)))


def _join_line(res, min_conf, drop=()):
    """Gop o chu OCR thanh 1 dong. Lay DONG PHU DE CHINH (cum nhieu chu nhat = dong thoai),
    bo chu/do hoa nam cao hon (man hinh dien thoai, logo, ti so...), dong it chu Han,
    va cac dong watermark/canh bao co dinh (drop = text xuat hien o hau het khung)."""
    if not res:
        return ""
    items = [(box, txt) for (box, txt, conf) in res
             if conf >= min_conf and txt.strip() and _is_chinese_line(txt)
             and _norm(txt) not in drop and not _is_watermark(txt)]
    if not items:
        return ""

    def cy(box):
        return sum(p[1] for p in box) / 4.0

    def cx(box):
        return sum(p[0] for p in box) / 4.0

    # KHOA vao dong phu de chinh (cum nhieu chu nhat) thay vi cum thap nhat
    # -> khong bat nham nhan/bao bi san pham nam thap hon phu de.
    line_h = max(_box_h(b) for b, _ in items) or 20
    best = _pick_dialogue_cluster(items, line_h)
    best.sort(key=lambda it: (round(cy(it[0]) / 20), cx(it[0])))
    return "".join(t.strip() for _, t in best)


def _watermark_texts(ocr_frames, min_conf, frac=0.55):
    """Tim cac dong xuat hien o PHAN LON khung OCR -> watermark/canh bao co dinh.
    Phu de that chi hien vai giay (tan suat thap); watermark hien gan nhu moi khung."""
    from collections import Counter
    c = Counter()
    nf = 0
    for res in ocr_frames:
        if not res:
            continue
        nf += 1
        seen = set()
        for box, txt, conf in res:
            if conf >= min_conf and _is_chinese_line(txt):
                k = _norm(txt)
                if k and k not in seen:
                    seen.add(k)
                    c[k] += 1
    if nf < 4:
        return set()
    return {k for k, v in c.items() if v >= frac * nf}


def _box_xywh(box):
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    x0, y0 = min(xs), min(ys)
    return x0, y0, max(xs) - x0, max(ys) - y0


def _sample_color(frame, x, y, w, h):
    """Mau nen pho bien cua o chu (median) -> ASS &HBBGGRR. Dung lam o che chu goc."""
    # pyrefly: ignore [missing-import]
    import numpy as np
    H, W = frame.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x + w)), min(H, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return "&H000000"
    med = np.median(frame[y0:y1, x0:x1].reshape(-1, 3), axis=0).astype(int)  # BGR
    return f"&H{int(med[0]):02X}{int(med[1]):02X}{int(med[2]):02X}"


def _med(vals):
    v = sorted(vals)
    return v[len(v) // 2] if v else 0.0


def _pick_titles(events, H, W, region=0.55):
    """Tu danh sach event (floating-format {text, segs}), CHI giu dong TITLE that:
    nam trong VUNG QUET TREN (0 -> region) + canh giua + >=4 chu + chu TO. Giu toi da
    2 dong noi bat nhat (phong title 2 dong). Loai chu nen / nhan san pham / canh bao."""
    if not events or not (H or 0) or not (W or 0):
        return []
    kept = []
    for e in events:
        h = _med([s["h"] for s in e["segs"]])
        cy = _med([s["y"] + s["h"] / 2.0 for s in e["segs"]])
        cx = _med([s["x"] + s["w"] / 2.0 for s in e["segs"]])
        ok_y = cy < region * H                     # nam trong vung quet tren (title)
        ok_x = 0.16 * W < cx < 0.84 * W            # canh giua (khong lech ben = nhan/logo)
        ok_n = len(_norm(e["text"])) >= 4          # >=4 chu (bo '警告','劲大'... 2 chu)
        ok_h = h >= 0.030 * H                      # chu TO (title)
        if ok_y and ok_x and ok_n and ok_h:
            kept.append((e, h))
        else:                                       # CHAN DOAN: vi sao bi loai
            why = []
            if not ok_y: why.append(f"y={cy/H*100:.0f}%>{region*100:.0f}%")
            if not ok_x: why.append(f"x={cx/W*100:.0f}%(lech)")
            if not ok_n: why.append(f"{len(_norm(e['text']))}chu<4")
            if not ok_h: why.append(f"cao={h/H*100:.1f}%<3%")
            R.log(f"    bo '{e['text'][:18]}' ({', '.join(why)})")
    if not kept:
        return []
    hmax = max(h for _, h in kept)
    return [e for (e, h) in sorted(kept, key=lambda z: -z[1]) if h >= 0.7 * hmax][:2]


def _collect_title_events(title_frames, H, W, min_conf, title_secs, sample_dt, title_region=0.55):
    """Dung event title tu cac frame DA giai ma san (chung luot OCR dich) -> KHONG mo lai video.
    title_frames = list (t, frame, res_dai_tren, sc, skip). Tra floating-format da loc title."""
    events = []
    n_raw = 0          # tong so o OCR thay o dai tren (de biet OCR co chay/thay gi khong)
    for (t, frame, res, sc, skip) in title_frames:
        dets = []
        if res:
            n_raw += len(res)
            for box, txt, conf in res:
                if conf < min_conf or not _is_chinese_line(txt) or _is_watermark(txt):
                    continue
                if len(_norm(txt)) <= 1:
                    continue
                x, y, w, h = _box_xywh(box)
                dets.append((x / sc, y / sc + skip, w / sc, h / sc, txt.strip()))
        dets.sort(key=lambda r: r[0])               # gom o cung HANG NGANG -> 1 dong
        merged = []
        for x, y, w, h, txt in dets:
            if merged:
                px, py, pw, ph, ptxt = merged[-1]
                if abs((y + h / 2) - (py + ph / 2)) < max(h, ph) * 0.8:
                    nx0, ny0 = min(px, x), min(py, y)
                    nx1, ny1 = max(px + pw, x + w), max(py + ph, y + h)
                    merged[-1] = (nx0, ny0, nx1 - nx0, ny1 - ny0, ptxt + txt)
                    continue
            merged.append((x, y, w, h, txt))
        for x, y, w, h, txt in merged:
            cx, cy = x + w / 2.0, y + h / 2.0
            hit = None
            for ev in events:
                lx, ly, lw, lh = ev["last"]
                if (_similar(ev["text"], txt)
                        and abs((lx + lw / 2.0) - cx) < max(lw, w) * 1.3
                        and abs((ly + lh / 2.0) - cy) < max(lh, h) * 2.0):
                    hit = ev
                    break
            seg = {"start": t, "end": t + sample_dt, "x": x, "y": y, "w": w, "h": h,
                   "color": _sample_color(frame, x, y, w, h)}
            if hit is not None:
                hit["segs"].append(seg)
                hit["last"] = (x, y, w, h)
                if len(_norm(txt)) > len(_norm(hit["text"])):
                    hit["text"] = txt
            else:
                events.append({"text": txt, "last": (x, y, w, h), "segs": [seg]})
    # CHON TAY: tra TAT CA cum chu hop ly (>=2 chu, du to, khong watermark) trong CA KHUNG,
    # sap xep TREN -> DUOI. Nguoi dung xem o muc [Fn] roi GIU title, go '-' an phan thua.
    cand = []
    for e in events:
        h = _med([s["h"] for s in e["segs"]])
        cy = _med([s["y"] + s["h"] / 2.0 for s in e["segs"]])
        if len(_norm(e["text"])) >= 2 and h >= 0.020 * (H or 1):
            cand.append((cy, h, e))
    cand.sort(key=lambda z: z[0])
    titles = [e for _, _, e in cand][:8]             # cap 8 dong dau, tranh qua nhieu
    R.log(f"    Title-scan (ca khung, {len(title_frames)} frame dau, {n_raw} o): "
          f"{len(titles)} dong de ban CHON (giu title, '-' an phan thua):")
    for cy, h, e in cand[:8]:
        R.log(f"      '{e['text'][:24]}' @ y={cy/(H or 1)*100:.0f}% cao={h/(H or 1)*100:.1f}%")
    for e in titles:                                 # title hien suot intro -> che het cua so quet
        e["segs"].sort(key=lambda s: s["start"])
        e["segs"][-1]["end"] = max(e["segs"][-1]["end"], title_secs)
    return titles


def extract_floating_captions(video, sample_fps=2.0, min_conf=0.55,
                              top_skip=0.04, bottom_limit=0.60, min_h_frac=0.030,
                              gap=1.2, min_dur=0.4, head_secs=0.0):
    """Bat chu 'TROI NOI' (tieu de/caption KHONG co dinh) tren CA man hinh, TRU dong
    thoai duoi cung (da co _join_line lo). Tra list event:
      {start, end, text, x, y, w, h, color}  (x,y,w,h = PIXEL goc; color = '&HBBGGRR').
    head_secs > 0 -> CHI quet ~head_secs giay DAU video (de bat title hien dau, nhe)."""
    if head_secs > 0:
        R.log(f"Buoc 3b (OCR): Bat title troi noi trong ~{head_secs:.0f}s dau video...")
    else:
        R.log("Buoc 3b (OCR): Bat chu troi noi tren man hinh (quet ca khung)...")
    # pyrefly: ignore [missing-import]
    import cv2
    # pyrefly: ignore [missing-import]
    import numpy as np
    ocr = _get_ocr()
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / max(0.5, sample_fps)))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    crop_top = int(H * top_skip)

    sample_dt = step / fps
    gap = max(gap, 1.8)        # > FORCE_EVERY(1.5s) -> chu DUNG YEN khong bi tach doan
    active, done = [], []
    idx = 0
    prev_mask = None
    last_t = -999.0

    head = head_secs > 0
    min_segs = 1 if head else 2            # cua so ngan (bat title) -> chap nhan title chi hien 1 lan

    def finalize(cap_ev):
        segs = sorted(cap_ev["segs"], key=lambda s: s["start"])
        if len(segs) < min_segs:           # chi 1 khung -> nhieu, bo (tru che do head)
            return
        if not head and segs[-1]["start"] - segs[0]["start"] + sample_dt < min_dur:
            return
        # Noi thoi gian: moi doan keo den khung ke (lap khoang change-detect bo qua)
        for i in range(len(segs) - 1):
            nxt = segs[i + 1]["start"]
            segs[i]["end"] = nxt if (nxt - segs[i]["start"]) <= gap else segs[i]["start"] + sample_dt
        segs[-1]["end"] = segs[-1]["start"] + sample_dt
        # Che do head: title thuong hien SUOT doan intro -> keo che den het cua so quet
        if head:
            segs[-1]["end"] = max(segs[-1]["end"], head_secs)
        done.append({"text": cap_ev["text"], "segs": segs})

    while True:
        if head_secs > 0 and (idx / fps) > head_secs:   # chi quet vai giay dau -> dung som
            break
        if not cap.grab():
            break
        if idx % step == 0:
            ret, frame = cap.retrieve()
            if ret and frame is not None:
                t = idx / fps
                crop = frame[crop_top:, :]
                gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                mask = (cv2.resize(gray, (128, 72)) > 160).astype(np.int16)
                changed = (prev_mask is None
                           or float(np.mean(np.abs(mask - prev_mask))) > 0.010)
                prev_mask = mask
                # Cua so ngan (head): OCR MOI frame mau (it frame) de chac chan bat duoc title;
                # quet ca video: bo qua frame trung (change-detect) cho nhanh.
                if not head and not (changed or (t - last_t) >= 1.5):
                    idx += 1
                    continue
                last_t = t
                c, sc = crop, 1.0
                if c.shape[1] > 1280:
                    sc = 1280.0 / c.shape[1]
                    c = cv2.resize(c, (1280, max(1, int(c.shape[0] * sc))))
                try:
                    res, _ = ocr(c)
                except Exception:
                    res = None
                Hh = H or frame.shape[0]
                floating = []
                if res:
                    for box, txt, conf in res:
                        if conf < min_conf or not _is_chinese_line(txt) or _is_watermark(txt):
                            continue
                        if len(_norm(txt)) <= 1:               # 1 ky tu le -> manh vun
                            continue
                        x, y, w, h = _box_xywh(box)
                        x, y, w, h = x / sc, y / sc + crop_top, w / sc, h / sc
                        cy = y + h / 2.0
                        if cy > bottom_limit * Hh:             # vung thoai/watermark duoi -> bo
                            continue
                        if h < min_h_frac * Hh:               # chu qua nho (mo ta vun) -> bo
                            continue
                        if h > 2.0 * w and h > 0.05 * Hh:      # chu DOC (cot doc) -> bo
                            continue
                        floating.append((x, y, w, h, txt.strip()))
                # Khop tung khung voi caption dang mo (cung chu + GAN vi tri khung truoc)
                # -> o che BAM theo chuyen dong cua chu (moi khung 1 doan ngan).
                seen = set()
                for x, y, w, h, txt in floating:
                    cx, cy = x + w / 2.0, y + h / 2.0
                    hit = None
                    for i, ev in enumerate(active):
                        if i in seen:
                            continue
                        lx, ly, lw, lh = ev["last"]
                        if (_similar(ev["text"], txt)
                                and abs((lx + lw / 2.0) - cx) < max(lw, w) * 1.2
                                and abs((ly + lh / 2.0) - cy) < max(lh, h) * 2.2):
                            hit = i
                            break
                    seg = {"start": t, "end": t, "x": x, "y": y, "w": w, "h": h,
                           "color": _sample_color(frame, x, y, w, h)}
                    if hit is not None:
                        ev = active[hit]
                        seen.add(hit)
                        ev["last_t"] = t
                        ev["last"] = (x, y, w, h)
                        ev["segs"].append(seg)
                        if len(_norm(txt)) > len(_norm(ev["text"])):
                            ev["text"] = txt
                    else:
                        active.append({"text": txt, "last_t": t,
                                       "last": (x, y, w, h), "segs": [seg]})
                # Dong caption khong con thay qua 'gap' giay
                still = []
                for i, ev in enumerate(active):
                    if i in seen or (t - ev["last_t"]) <= gap:
                        still.append(ev)
                    else:
                        finalize(ev)
                active = still
        idx += 1
    for ev in active:
        finalize(ev)
    cap.release()

    dur = R.ffprobe_duration(video)
    out = []
    for cap_ev in done:
        span = cap_ev["segs"][-1]["end"] - cap_ev["segs"][0]["start"]
        if dur > 0 and span > 0.9 * dur:   # keo dai gan het video -> logo/handle co dinh
            continue
        out.append(cap_ev)

    # CHE DO HEAD (bat title): quet 2s dau vot CA chu nen (nhan san pham, canh bao...).
    # Title that = 1 dong TO, nam TREN cung, canh giua, nhieu chu -> chi giu ung vien noi bat nhat.
    if head:
        out = _pick_titles(out, H, W)
        R.log(f"  Loc title: giu {len(out)} dong title noi bat (bo chu nen/nhan/canh bao).")

    n_seg = sum(len(e["segs"]) for e in out)
    R.log(f"  Bat duoc {len(out)} chu troi noi ({n_seg} doan bam vi tri).")
    for e in out:
        s0 = e["segs"][0]
        print(f"    [{s0['start']:6.1f}-{e['segs'][-1]['end']:6.1f}] "
              f"@({int(s0['x'])},{int(s0['y'])}) x{len(e['segs'])} :: {e['text']}", flush=True)
    return out


def extract_top_line(video, top_limit=0.32, sample_fps=2.0, min_conf=0.55,
                     top_skip=0.015, min_h_frac=0.022, gap=2.0):
    """Bat dong TIEU DE chu Trung o DAI TREN cung (vi tri co dinh, thuong hien dau video).
    KHAC voi 'floating' (quet ca man hinh): chi quet ~32% tren -> nhe, khong bat rac.
    Tra list event {text, segs:[{start,end,x,y,w,h,color}]} (PIXEL goc) - cung dinh dang
    voi extract_floating_captions de dung chung duong ong (dich/sua/burn ASS)."""
    R.log("Buoc 3t (OCR): Bat dong tieu de chu Trung tren cung...")
    # pyrefly: ignore [missing-import]
    import cv2
    # pyrefly: ignore [missing-import]
    import numpy as np
    ocr = _get_ocr()
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / max(0.5, sample_fps)))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    sample_dt = step / fps
    crop_bot = int(H * top_limit) if H else 0     # chi giu DAI TREN (0 -> top_limit)
    skip = int(H * top_skip) if H else 0
    active, done = [], []
    idx = 0
    prev_mask = None
    last_t = -999.0

    def finalize(ev):
        segs = sorted(ev["segs"], key=lambda s: s["start"])
        if not segs:
            return
        for i in range(len(segs) - 1):
            nxt = segs[i + 1]["start"]
            segs[i]["end"] = nxt if (nxt - segs[i]["start"]) <= gap else segs[i]["start"] + sample_dt
        segs[-1]["end"] = segs[-1]["start"] + sample_dt
        done.append({"text": ev["text"], "segs": segs})

    while True:
        if not cap.grab():
            break
        if idx % step == 0:
            ret, frame = cap.retrieve()
            if ret and frame is not None:
                t = idx / fps
                Hh = H or frame.shape[0]
                crop = frame[skip:crop_bot, :] if crop_bot else frame
                gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                mask = (cv2.resize(gray, (128, 32)) > 160).astype(np.int16)
                changed = (prev_mask is None
                           or float(np.mean(np.abs(mask - prev_mask))) > 0.010)
                prev_mask = mask
                if not (changed or (t - last_t) >= 1.5):
                    idx += 1
                    continue
                last_t = t
                c, sc = crop, 1.0
                if c.shape[1] > 1280:
                    sc = 1280.0 / c.shape[1]
                    c = cv2.resize(c, (1280, max(1, int(c.shape[0] * sc))))
                try:
                    res, _ = ocr(c)
                except Exception:
                    res = None
                tops = []
                if res:
                    for box, txt, conf in res:
                        if conf < min_conf or not _is_chinese_line(txt) or _is_watermark(txt):
                            continue
                        if len(_norm(txt)) <= 1:               # 1 ky tu le -> vun
                            continue
                        x, y, w, h = _box_xywh(box)
                        x, y, w, h = x / sc, y / sc + skip, w / sc, h / sc
                        if y + h / 2.0 > top_limit * Hh:       # ra ngoai dai tren -> bo
                            continue
                        if h < min_h_frac * Hh:               # chu qua nho -> bo
                            continue
                        if h > 1.6 * w and h > 0.05 * Hh:      # chu DOC (cot doc) -> bo
                            continue
                        tops.append((x, y, w, h, txt.strip()))
                # Gom o gan nhau cung HANG NGANG -> 1 dong tieu de (vd 2 cum tach nhau)
                tops.sort(key=lambda r: r[0])
                merged = []
                for x, y, w, h, txt in tops:
                    if merged:
                        px, py, pw, ph, ptxt = merged[-1]
                        if abs((y + h / 2) - (py + ph / 2)) < max(h, ph) * 0.8:
                            nx0, ny0 = min(px, x), min(py, y)
                            nx1, ny1 = max(px + pw, x + w), max(py + ph, y + h)
                            merged[-1] = (nx0, ny0, nx1 - nx0, ny1 - ny0, ptxt + txt)
                            continue
                    merged.append((x, y, w, h, txt))
                # Khop voi event dang mo (cung chu + gan vi tri) -> bam vi tri tung khung
                seen = set()
                for x, y, w, h, txt in merged:
                    cx, cy = x + w / 2.0, y + h / 2.0
                    hit = None
                    for i, ev in enumerate(active):
                        if i in seen:
                            continue
                        lx, ly, lw, lh = ev["last"]
                        if (_similar(ev["text"], txt)
                                and abs((lx + lw / 2.0) - cx) < max(lw, w) * 1.3
                                and abs((ly + lh / 2.0) - cy) < max(lh, h) * 2.0):
                            hit = i
                            break
                    seg = {"start": t, "end": t, "x": x, "y": y, "w": w, "h": h,
                           "color": _sample_color(frame, x, y, w, h)}
                    if hit is not None:
                        ev = active[hit]
                        seen.add(hit)
                        ev["last_t"] = t
                        ev["last"] = (x, y, w, h)
                        ev["segs"].append(seg)
                        if len(_norm(txt)) > len(_norm(ev["text"])):
                            ev["text"] = txt
                    else:
                        active.append({"text": txt, "last_t": t,
                                       "last": (x, y, w, h), "segs": [seg]})
                still = []
                for i, ev in enumerate(active):
                    if i in seen or (t - ev["last_t"]) <= gap:
                        still.append(ev)
                    else:
                        finalize(ev)
                active = still
        idx += 1
    for ev in active:
        finalize(ev)
    cap.release()

    # Gop cac event cung chu (dut quang do OCR nhay) -> 1 dong tieu de lien tuc
    out = []
    for ev in sorted(done, key=lambda e: e["segs"][0]["start"]):
        if out and _similar(out[-1]["text"], ev["text"]):
            out[-1]["segs"].extend(ev["segs"])
            if len(_norm(ev["text"])) > len(_norm(out[-1]["text"])):
                out[-1]["text"] = ev["text"]
        else:
            out.append(ev)
    n_seg = sum(len(e["segs"]) for e in out)
    R.log(f"  Bat duoc {len(out)} dong tieu de tren ({n_seg} doan bam vi tri).")
    for e in out:
        s0 = e["segs"][0]
        print(f"    [{s0['start']:6.1f}-{e['segs'][-1]['end']:6.1f}] "
              f"@({int(s0['x'])},{int(s0['y'])}) x{len(e['segs'])} :: {e['text']}", flush=True)
    return out


def _bottom_band(res, min_conf, drop, crop_top, sc):
    """Vi tri (cy, h, cx) PIXEL-goc cua CUM CHU THAP NHAT (dong thoai) trong 1 khung, hoac None.
    cx = tam ngang (de loc chu LECH BEN = chu nen/nhan san pham, khong phai phu de)."""
    if not res:
        return None
    items = [(box, txt) for box, txt, conf in res
             if conf >= min_conf and txt.strip() and _is_chinese_line(txt)
             and _norm(txt) not in drop and not _is_watermark(txt)]
    if not items:
        return None
    line_h = max(_box_h(b) for b, _ in items) or 20
    # KHOA vao dong phu de chinh (cum nhieu chu nhat) thay vi cum thap nhat
    cluster = [b for b, _ in _pick_dialogue_cluster(items, line_h)]
    ys = [p[1] for b in cluster for p in b]
    xs = [p[0] for b in cluster for p in b]
    y0, y1 = min(ys) / sc + crop_top, max(ys) / sc + crop_top
    cx = ((min(xs) + max(xs)) / 2.0) / sc
    return ((y0 + y1) / 2.0, y1 - y0, cx)


def extract_subs_ocr(video, workdir=None, region_top=0.60, sample_fps=2.0, min_conf=0.55,
                     meta=None, grab_title=False, title_secs=2.0, title_region=1.0,
                     source_lang="zh"):
    """Doc phu de chay san o vung DAY video. Tra segments [{start,end,text}].
    meta (dict, tuy chon) duoc dien {cover_y, cover_h} = vi tri dai chu Trung (de che dung cho).
    grab_title=True -> NGAY trong luot quet nay, OCR them (0 -> title_region cua man hinh,
    1.0 = CA KHUNG) ~title_secs giay dau de bat TITLE (khong mo lai video) -> dien meta['title']
    (floating-format). Title hay nam giua/duoi (vd 61%) nen mac dinh quet CA KHUNG, nguoi dung tu chon."""
    global _source_lang
    _source_lang = source_lang
    R.log("Buoc 3 (OCR): Doc chu chay san tren video...")
    # pyrefly: ignore [missing-import]
    import cv2
    ocr = _get_ocr()
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / max(0.5, sample_fps)))
    dur = R.ffprobe_duration(video)
    sample_dt = step / fps
    vH = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    vW = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    _crop_top = int(vH * region_top)
    _sc = 1280.0 / vW if vW > 1280 else 1.0

    # pyrefly: ignore [missing-import]
    import numpy as np
    frames = []          # (t, res) cho moi khung quet (res dung chung cho khung trung)
    ocr_frames = []      # ket qua OCR cua cac khung THUC SU OCR (de tim watermark)
    title_frames = []    # (t, frame, res_dai_tren, sc, skip) cho ~title_secs giay dau (bat title)
    idx = 0
    prev_mask = None
    prev_res = None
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
                # BAT TITLE: ~title_secs giay dau, OCR them CA KHUNG (title co the nam giua/duoi,
                # khong han o tren) -> tra TAT CA cum chu de nguoi dung tu chon o muc [Fn].
                if grab_title and t <= title_secs:
                    tcrop = frame if title_region >= 0.99 else frame[:int(h * title_region), :]
                    tc, tsc = tcrop, 1.0
                    if tcrop.shape[1] > 1280:
                        tsc = 1280.0 / tcrop.shape[1]
                        tc = cv2.resize(tcrop, (1280, max(1, int(tcrop.shape[0] * tsc))))
                    try:
                        tres, _ = ocr(tc)
                    except Exception:
                        tres = None
                    title_frames.append((t, frame, tres, tsc, 0))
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
                    prev_res = res
                    ocr_frames.append(res)
                    last_ocr_t = t
                    n_ocr += 1
                frames.append((t, prev_res))
        idx += 1
    cap.release()

    # BAT TITLE (neu bat): dung event title tu cac frame dau DA giai ma -> meta['title']
    if grab_title and meta is not None:
        titles = _collect_title_events(title_frames, vH, vW, min_conf, title_secs, sample_dt,
                                       title_region)
        meta["title"] = titles
        R.log(f"  Title (2s dau): giu {len(titles)} dong noi bat.")
        for e in titles:
            s0 = e["segs"][0]
            print(f"    TITLE [{s0['start']:.1f}-{e['segs'][-1]['end']:.1f}] "
                  f"@({int(s0['x'])},{int(s0['y'])}) :: {e['text']}", flush=True)

    # Tim watermark/canh bao co dinh (text xuat hien o hau het khung) -> loai khoi moi dong
    drop = _watermark_texts(ocr_frames, min_conf)
    if drop:
        R.log(f"  Loai {len(drop)} dong watermark/canh bao co dinh (vd cot chu doc ben le).")
    # Moi khung: (text dong thoai, band=(cy,h,cx)). Band de tim "duong phu de" + loc chu rac.
    raw = []
    for t, res in frames:
        line = _join_line(res, min_conf, drop)
        band = _bottom_band(res, min_conf, drop, _crop_top, _sc) if line else None
        raw.append((t, line, band))

    # LOC CHU RAC: phu de THAT nam o 1 duong y CO DINH + canh giua; chu nen/nhan san pham
    # (vd nhan chai ruou) nam y lung tung / lech ben -> bo. Tim duong phu de = median y.
    ys = sorted(b[0] for _, line, b in raw if line and b)
    if vH > 0 and len(ys) >= 4:
        dom_y = ys[len(ys) // 2]                                  # duong phu de (median)
        hs_all = sorted(b[1] for _, line, b in raw if line and b)
        med_h = hs_all[len(hs_all) // 2] or (0.04 * vH)
        tol_y = max(0.06 * vH, 2.5 * med_h)                      # dung sai quanh duong phu de
        kept = 0
        for i, (t, line, b) in enumerate(raw):
            if not line or not b:
                continue
            off_line = abs(b[0] - dom_y) > tol_y                 # lech duong phu de
            off_center = b[2] < 0.20 * vW or b[2] > 0.80 * vW    # lech han sang ben (chu nen)
            if off_line or off_center:
                raw[i] = (t, "", None)                           # -> coi nhu khong co phu de
            else:
                kept += 1
        R.log(f"  Loc chu rac: giu {kept} khung dung 'duong phu de' (~{dom_y/vH*100:.0f}% man hinh), bo phan lech.")

    R.log(f"  (OCR {n_ocr} khung / {len(raw)} khung quet -> bo qua khung trung cho nhanh)")

    # Vi tri dai chu Trung (median qua cac khung CON LAI) -> che dung cho
    if meta is not None and vH > 0:
        cys = sorted(b[0] / vH for _, line, b in raw if line and b)
        hs = sorted(b[1] / vH for _, line, b in raw if line and b)
        if cys:
            meta["cover_y"] = cys[len(cys) // 2]
            meta["cover_h"] = hs[int(len(hs) * 0.85)]
            R.log(f"  Vi tri chu Trung ~{meta['cover_y']*100:.0f}% man hinh "
                  f"(cao ~{meta['cover_h']*100:.0f}%).")

    # Gom cac khung lien tiep cung 1 phu de -> 1 doan
    segs = []
    cur_text, cur_start, cur_end = None, None, None
    for t, line, _band in raw:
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
