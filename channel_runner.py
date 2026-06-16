#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
channel_runner.py - Lam video tu 1 kenh LAN LUOT tu cu nhat, nho tien do.

Trang thai luu o: work/_channels/<hash>.json
  {
    "channel": "<link kenh>",
    "order":  ["url cu nhat", ..., "url moi nhat"],   # thu tu cu -> moi
    "done":   ["url da lam", ...]
  }
Moi lan goi next_batch -> tra N video CU NHAT chua lam. Lam xong goi mark_done.
"""

import hashlib
import json

from remake import WORK, get_channel_videos_ordered

STATE_DIR = WORK / "_channels"


def _state_path(channel_url):
    h = hashlib.md5(channel_url.strip().encode("utf-8")).hexdigest()[:10]
    return STATE_DIR / f"{h}.json"


def load_state(channel_url):
    p = _state_path(channel_url)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"channel": channel_url.strip(), "order": [], "done": []}


def save_state(channel_url, st):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _state_path(channel_url).write_text(
        json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def seed_order(key, urls):
    """Nap danh sach link TAY (cho douyin) theo thu tu da dan (cu nhat o tren).
    Them link moi vao cuoi, KHONG xoa tien do da lam."""
    st = load_state(key)
    existing = set(st.get("order", []))
    for u in urls:
        u = u.strip()
        if u and u not in existing:
            st.setdefault("order", []).append(u)
            existing.add(u)
    save_state(key, st)
    return st


def refresh_order(channel_url):
    """Lay lai danh sach video cua kenh (cu -> moi) va luu vao trang thai."""
    st = load_state(channel_url)
    st["order"] = get_channel_videos_ordered(channel_url, oldest_first=True)
    save_state(channel_url, st)
    return st


def progress(channel_url):
    """Tra (so_da_lam, tong_so)."""
    st = load_state(channel_url)
    return len(st.get("done", [])), len(st.get("order", []))


def next_batch(channel_url, n, refresh=False):
    """Tra (danh_sach_url_can_lam, trang_thai). Tu lay danh sach kenh neu chua co/refresh."""
    st = load_state(channel_url)
    if refresh or not st.get("order"):
        st = refresh_order(channel_url)
    done = set(st.get("done", []))
    pending = [u for u in st["order"] if u not in done]
    return pending[:max(0, int(n))], st


def mark_done(channel_url, url):
    """Danh dau 1 video da lam xong (luu ngay de khong lam lai du co loi sau do)."""
    st = load_state(channel_url)
    if url not in st.get("done", []):
        st.setdefault("done", []).append(url)
    save_state(channel_url, st)


def reset_progress(channel_url):
    """Xoa danh dau da lam (lam lai tu dau), giu danh sach order."""
    st = load_state(channel_url)
    st["done"] = []
    save_state(channel_url, st)
    return st
