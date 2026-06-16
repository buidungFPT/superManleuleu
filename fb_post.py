#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
fb_post.py - Dang video len Facebook Page bang Graph API (chinh thuc).

Ho tro:
  - Dang VIDEO thuong (len muc Video cua Page)
  - Dang REELS (video doc, len muc Reels)

Can:
  - PAGE_ID:  id cua Page (lay o About/Gioi thieu cua Page, hoac qua /me/accounts)
  - TOKEN:    Page Access Token (quyen pages_manage_posts)
Lay token: developers.facebook.com -> Graph API Explorer -> chon Page -> cap quyen.
"""

import os
import sys

# Console UTF-8 (in tieng Viet)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

API_VERSION = os.environ.get("FB_API_VERSION", "v21.0")


def _requests():
    # pyrefly: ignore [missing-import]
    import requests
    return requests


def check_token(page_id, token):
    """Kiem tra ket noi: tra (True, ten_page) hoac (False, loi)."""
    requests = _requests()
    try:
        r = requests.get(
            f"https://graph.facebook.com/{API_VERSION}/{page_id}",
            params={"fields": "name,fan_count", "access_token": token},
            timeout=30,
        )
        j = r.json()
        if r.status_code == 200 and j.get("name"):
            fans = j.get("fan_count")
            extra = f" ({fans} follow)" if fans is not None else ""
            return True, j["name"] + extra
        return False, j.get("error", {}).get("message", str(j))
    except Exception as e:
        return False, str(e)


def _post_feed_video(video_path, page_id, token, title, description):
    """Dang video thuong len Page. Tra (ok, url_hoac_loi)."""
    requests = _requests()
    url = f"https://graph-video.facebook.com/{API_VERSION}/{page_id}/videos"
    data = {"access_token": token, "description": description or ""}
    if title:
        data["title"] = title
    with open(video_path, "rb") as f:
        r = requests.post(url, data=data, files={"source": f}, timeout=1800)
    j = {}
    try:
        j = r.json()
    except Exception:
        pass
    vid = j.get("id")
    if r.status_code == 200 and vid:
        return True, f"https://www.facebook.com/watch/?v={vid}"
    return False, j.get("error", {}).get("message", r.text[:300])


def _post_reel(video_path, page_id, token, description):
    """Dang Reels (video doc) len Page theo 3 buoc: start -> upload -> finish."""
    requests = _requests()
    base = f"https://graph.facebook.com/{API_VERSION}/{page_id}/video_reels"

    # 1) START: xin video_id + upload_url
    r1 = requests.post(base, data={"access_token": token, "upload_phase": "start"},
                       timeout=60)
    j1 = r1.json()
    video_id = j1.get("video_id")
    upload_url = j1.get("upload_url")
    if not video_id or not upload_url:
        return False, "START loi: " + j1.get("error", {}).get("message", str(j1))

    # 2) UPLOAD: day file nhi phan len upload_url
    size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        r2 = requests.post(
            upload_url,
            headers={"Authorization": f"OAuth {token}",
                     "offset": "0", "file_size": str(size)},
            data=f.read(), timeout=1800,
        )
    try:
        j2 = r2.json()
    except Exception:
        j2 = {}
    if not (j2.get("success") or r2.status_code == 200):
        return False, "UPLOAD loi: " + j2.get("error", {}).get("message", r2.text[:300])

    # 3) FINISH: xuat ban
    r3 = requests.post(base, data={
        "access_token": token, "upload_phase": "finish",
        "video_id": video_id, "video_state": "PUBLISHED",
        "description": description or "",
    }, timeout=120)
    j3 = r3.json()
    if j3.get("success") or r3.status_code == 200:
        return True, f"https://www.facebook.com/reel/{video_id}"
    return False, "FINISH loi: " + j3.get("error", {}).get("message", str(j3))


def post_to_page(video_path, page_id, token, caption="", as_reel=False, title=""):
    """Dang 1 video len Page. as_reel=True -> dang Reels. Tra (ok, url_hoac_loi)."""
    if not os.path.exists(video_path):
        return False, f"Khong thay file: {video_path}"
    page_id = str(page_id).strip()
    token = str(token).strip()
    if not page_id or not token:
        return False, "Thieu Page ID hoac Access Token."
    try:
        if as_reel:
            return _post_reel(video_path, page_id, token, caption)
        return _post_feed_video(video_path, page_id, token, title, caption)
    except Exception as e:
        return False, str(e)
