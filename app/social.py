"""Publish videos and read their stats: YouTube, Facebook Reels, Instagram Reels, TikTok.

Keys you paste go in data/secrets.json. Tokens from connect.bat go in data/tokens/<platform>.json.
Nothing here creates accounts or handles passwords.
"""
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .config import SECRETS_FILE, TOKENS_DIR

GRAPH = "https://graph.facebook.com/v25.0"
TT = "https://open.tiktokapis.com/v2"


def secrets() -> dict:
    try:
        return json.loads(SECRETS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def token(name) -> dict:
    try:
        return json.loads((TOKENS_DIR / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_token(name, data: dict):
    (TOKENS_DIR / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def http(method, url, data=None, headers=None, json_body=None, timeout=120):
    headers = dict(headers or {})
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json; charset=UTF-8"
    elif isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = data
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {e.read()[:300].decode('utf-8', 'ignore')}") from None
    return json.loads(raw) if raw else {}


AI_NOTE = "#AIgenerated (AI-made visuals and voice)"


# ---------------- YouTube ----------------
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
             "https://www.googleapis.com/auth/youtube.readonly",
             "https://www.googleapis.com/auth/yt-analytics.readonly"]


def _yt_creds():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    t = token("youtube")
    if not t:
        return None
    creds = Credentials.from_authorized_user_info(t, YT_SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        save_token("youtube", json.loads(creds.to_json()))
    return creds


def yt_publish(path: Path, title: str, caption: str) -> str:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    yt = build("youtube", "v3", credentials=_yt_creds(), cache_discovery=False)
    body = {"snippet": {"title": f"{title[:90]} #Shorts", "description": caption, "categoryId": "27"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True}}
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def yt_stats(ids):
    from googleapiclient.discovery import build
    creds = _yt_creds()
    out = {}
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    for item in yt.videos().list(part="statistics", id=",".join(ids)).execute().get("items", []):
        s = item["statistics"]
        out[item["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0))}
    try:  # average % watched (YouTube Analytics lags 1-2 days)
        ya = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
        rep = ya.reports().query(ids="channel==MINE", startDate="2020-01-01",
                                 endDate=time.strftime("%Y-%m-%d"), metrics="averageViewPercentage",
                                 dimensions="video", filters="video==" + ",".join(ids)).execute()
        for vid, pct in rep.get("rows", []):
            out.setdefault(vid, {})["avg_pct"] = float(pct)
    except Exception:
        pass
    return out


# ---------------- Facebook Page Reels ----------------
def fb_publish(path: Path, title: str, caption: str) -> str:
    s, t = secrets(), token("meta")
    page, tok = s["facebook_page_id"], t["page_token"]
    start = http("POST", f"{GRAPH}/{page}/video_reels", {"upload_phase": "start", "access_token": tok})
    vid = start["video_id"]
    data = path.read_bytes()
    http("POST", f"https://rupload.facebook.com/video-upload/v25.0/{vid}", data=data,
         headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(len(data))}, timeout=600)
    http("POST", f"{GRAPH}/{page}/video_reels",
         {"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
          "description": f"{caption}\n{AI_NOTE}", "access_token": tok})
    return vid


def fb_stats(ids):
    tok = token("meta").get("page_token")
    out = {}
    for vid in ids:
        try:
            r = http("GET", f"{GRAPH}/{vid}/video_insights?metric=blue_reels_play_count,"
                            f"post_video_likes_by_reaction_type&access_token={tok}")
            m = {d["name"]: d["values"][0]["value"] for d in r.get("data", [])}
            likes = m.get("post_video_likes_by_reaction_type") or {}
            out[vid] = {"views": int(m.get("blue_reels_play_count", 0)),
                        "likes": sum(likes.values()) if isinstance(likes, dict) else 0}
        except Exception:
            continue
    return out


# ---------------- Instagram Reels ----------------
def ig_publish(path: Path, title: str, caption: str) -> str:
    s, t = secrets(), token("meta")
    ig, tok = s["instagram_user_id"], t["page_token"]
    c = http("POST", f"{GRAPH}/{ig}/media", {"media_type": "REELS", "upload_type": "resumable",
                                             "caption": f"{caption}\n{AI_NOTE}", "access_token": tok})
    data = path.read_bytes()
    http("POST", c["uri"], data=data, headers={"Authorization": f"OAuth {tok}", "offset": "0",
                                               "file_size": str(len(data))}, timeout=600)
    for _ in range(60):  # wait for Meta to process the video
        st = http("GET", f"{GRAPH}/{c['id']}?fields=status_code&access_token={tok}").get("status_code")
        if st == "FINISHED":
            break
        if st == "ERROR":
            raise RuntimeError("Instagram processing failed")
        time.sleep(5)
    return http("POST", f"{GRAPH}/{ig}/media_publish", {"creation_id": c["id"], "access_token": tok})["id"]


def ig_stats(ids):
    tok = token("meta").get("page_token")
    out = {}
    for mid in ids:
        try:
            r = http("GET", f"{GRAPH}/{mid}/insights?metric=views,likes,ig_reels_avg_watch_time"
                            f"&access_token={tok}")
            m = {d["name"]: d["values"][0]["value"] for d in r.get("data", [])}
            out[mid] = {"views": int(m.get("views", 0)), "likes": int(m.get("likes", 0)),
                        "avg_watch_ms": m.get("ig_reels_avg_watch_time")}
        except Exception:
            continue
    return out


# ---------------- TikTok ----------------
def _tt_token():
    s, t = secrets(), token("tiktok")
    if t and time.time() > t.get("expires_at", 0) - 300:
        r = http("POST", f"{TT}/oauth/token/", {"client_key": s["tiktok_client_key"],
                                                "client_secret": s["tiktok_client_secret"],
                                                "grant_type": "refresh_token",
                                                "refresh_token": t["refresh_token"]})
        r["expires_at"] = time.time() + r.get("expires_in", 86400)
        save_token("tiktok", r)
        t = r
    return t["access_token"]


def tt_publish(path: Path, title: str, caption: str) -> str:
    tok = _tt_token()
    h = {"Authorization": f"Bearer {tok}"}
    info = http("POST", f"{TT}/post/publish/creator_info/query/", headers=h, json_body={})["data"]
    options = info.get("privacy_level_options", [])
    privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in options else "SELF_ONLY"
    size = path.stat().st_size
    init = http("POST", f"{TT}/post/publish/video/init/", headers=h, json_body={
        "post_info": {"title": caption[:2000], "privacy_level": privacy, "is_aigc": True,
                      "disable_duet": False, "disable_comment": False, "disable_stitch": False},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size,
                        "total_chunk_count": 1}})["data"]
    http("PUT", init["upload_url"], data=path.read_bytes(), timeout=600,
         headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{size - 1}/{size}"})
    return init["publish_id"]


def tt_stats(publish_ids):
    """TikTok gives a publish_id first; the public video id appears once processing ends."""
    tok = _tt_token()
    h = {"Authorization": f"Bearer {tok}"}
    out, vids = {}, {}
    for pid in publish_ids:
        try:
            d = http("POST", f"{TT}/post/publish/status/fetch/", headers=h, json_body={"publish_id": pid})["data"]
            ids = d.get("publicaly_available_post_id") or []
            if ids:
                vids[str(ids[0])] = pid
        except Exception:
            continue
    if vids:
        r = http("POST", f"{TT}/video/query/?fields=id,view_count,like_count", headers=h,
                 json_body={"filters": {"video_ids": list(vids)}})
        for v in r.get("data", {}).get("videos", []):
            out[vids[str(v["id"])]] = {"views": v.get("view_count", 0), "likes": v.get("like_count", 0)}
    return out


PLATFORMS = {
    "youtube": (lambda: bool(token("youtube")), yt_publish, yt_stats),
    "facebook": (lambda: bool(token("meta").get("page_token") and secrets().get("facebook_page_id")),
                 fb_publish, fb_stats),
    "instagram": (lambda: bool(token("meta").get("page_token") and secrets().get("instagram_user_id")),
                  ig_publish, ig_stats),
    "tiktok": (lambda: bool(token("tiktok")), tt_publish, tt_stats),
}


def connected(wanted):
    return [p for p in wanted if p in PLATFORMS and PLATFORMS[p][0]()]


def publish_all(path: Path, title: str, caption: str, wanted) -> dict:
    """Returns {platform: post_id or 'ERROR: ...'}. One platform failing never stops the others."""
    out = {}
    for p in connected(wanted):
        try:
            out[p] = PLATFORMS[p][1](path, title, caption)
        except Exception as e:
            out[p] = f"ERROR: {str(e)[:200]}"
    return out


def stats_all(posts_by_video: dict) -> dict:
    """posts_by_video: {video_id: {platform: post_id}} -> {video_id: {views, likes, avg_pct}}"""
    per_platform = {}
    for vid, posts in posts_by_video.items():
        for p, pid in posts.items():
            if pid and not str(pid).startswith("ERROR"):
                per_platform.setdefault(p, {})[pid] = vid
    totals = {}
    for p, idmap in per_platform.items():
        try:
            res = PLATFORMS[p][2](list(idmap))
        except Exception:
            continue
        for pid, st in res.items():
            t = totals.setdefault(idmap[pid], {"views": 0, "likes": 0, "pcts": []})
            t["views"] += st.get("views", 0) or 0
            t["likes"] += st.get("likes", 0) or 0
            if st.get("avg_pct") is not None:
                t["pcts"].append(st["avg_pct"])
    for t in totals.values():
        t["avg_pct"] = sum(t["pcts"]) / len(t["pcts"]) if t["pcts"] else None
        del t["pcts"]
    return totals
