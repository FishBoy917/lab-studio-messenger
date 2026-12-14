#!/usr/bin/env python3
"""유튜브 5채널 트래픽을 YouTube Data API v3 로 받아 lab-messenger(📊 채널 트래픽 탭)에 쌓는다.

GitHub Actions(`.github/workflows/youtube-traffic-sync.yml`)가 30분마다 이 스크립트를 돌린다.
대표 화면은 최신 스냅샷 1건을 그리므로, 30분마다 새 행이 쌓이면 탭이 저절로 최신값이 된다.

  YOUTUBE_API_KEY=... LAB_MESSENGER_IOT_PUSH_TOKEN=... python3 scripts/sync_youtube_traffic.py
  python3 scripts/sync_youtube_traffic.py --dry-run     # DB에 넣지 않고 payload만 출력

동작
  1) 채널별 구독자·채널 총조회·영상 수(channels.list) — 구독=채널 전체
  2) 업로드 재생목록 최신 8편(videos.list) — 제목·공개일·조회수
  3) 직전 스냅샷(get_latest_traffic_payload)에서 '추적 중인 영상'을 이어받아 조회수만 새로 받고,
     그 뒤에 공개된 새 영상은 최대 2편까지 덧붙인다(카드의 ▲/▼ 비교가 흔들리지 않게).
  4) 제휴 3사(인포크·쿠팡·알리) 수치는 API로 못 받으므로 직전 스냅샷 값을 그대로 이어받는다.
  5) eval_summary 3줄(상승·주의·진행)을 숫자로 자동 작성해 push_traffic_snapshot 으로 insert.

환경변수
  YOUTUBE_API_KEY                 (필수) YouTube Data API v3 키 — GitHub Secrets
  LAB_MESSENGER_IOT_PUSH_TOKEN    (필수) traffic_snapshots 푸시 토큰 — GitHub Secrets
  LAB_MESSENGER_SUPABASE_URL      (선택) 기본 https://odqxvjmllpmpbqgrdeyv.supabase.co
  LAB_MESSENGER_SUPABASE_KEY      (선택) 공개(publishable) 키 — 화면과 같은 키
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
YT = "https://www.googleapis.com/youtube/v3/"
SUPABASE_URL = os.getenv("LAB_MESSENGER_SUPABASE_URL", "https://odqxvjmllpmpbqgrdeyv.supabase.co")
SUPABASE_KEY = os.getenv("LAB_MESSENGER_SUPABASE_KEY", "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk")

# 화면 카드 순서 그대로 — key 는 app.js 가 쓰는 채널 식별자
CHANNELS = [
    {"key": "gakkeum", "name": "가끔,상추", "handle": "@가끔상추"},
    {"key": "vector", "name": "벡터 라이더 랩", "handle": "@VectorRider3"},
    {"key": "lighthouse", "name": "등대지기", "handle": "@등대지기-c4m"},
    {"key": "comma", "name": "쉼표의자리", "handle": "@쉼표의자리"},
    {"key": "nyunkkambbak", "name": "눈깜빡", "handle": "@눈깜빡"},
]
MAX_TRACKED_VIDEOS = 2   # 채널 카드에 남기는 영상 수(직전 추적분 우선, 새 영상은 그 뒤에)

PARTNER_FALLBACK = {   # 직전 스냅샷을 못 읽었을 때만 쓰는 마지막 확인값(2026-12-13 21:00 실측)
    "inpock": {"total": 102, "clicks": 0},
    "coupang": {"revenue_krw": 0, "clicks": 6},
    "aliexpress": {"external_clicks": 15, "est_usd": 16.14, "note": "본인 구매 제외 · 정산 전"},
}


# ---------- YouTube ----------
def yt(path: str, **params) -> dict:
    params["key"] = os.environ["YOUTUBE_API_KEY"]
    url = YT + path + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:400]
        raise SystemExit(f"YouYouTube API {path} 실패 HTTP {exc.code}: {detail}")


def channel_info(handle: str) -> dict:
    data = yt("channels", part="snippet,statistics,contentDetails", forHandle=handle)
    items = data.get("items") or []
    if not items:
        raise SystemExit(f"채널을 찾지 못했습니다: {handle}")
    return items[0]


def latest_videos(uploads_playlist: str, limit: int = 8) -> list[dict]:
    pl = yt("playlistItems", part="contentDetails", playlistId=uploads_playlist, maxResults=limit)
    ids = [it["contentDetails"]["videoId"] for it in (pl.get("items") or []) if it.get("contentDetails")]
    if not ids:
        return []
    data = yt("videos", part="snippet,statistics", id=",".join(ids))
    out = []
    for v in data.get("items") or []:
        sn = v.get("snippet") or {}
        st = v.get("statistics") or {}
        published = sn.get("publishedAt", "")
        try:
            published_kst = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(KST).date().isoformat()
        except ValueError:
            published_kst = ""
        out.append({
            "id": v["id"],
            "published_at": published_kst,
            "published_ts": published,
            "views": int(st.get("viewCount", 0) or 0),
            "raw_title": sn.get("title", ""),
            "title": clean_title(sn.get("title", "")),
        })
    out.sort(key=lambda v: v.get("published_ts", ""), reverse=True)
    return out


def clean_title(title: str) -> str:
    """끝에 붙은 해시태그 뭉치는 카드에서 잘라 낸다(제목 본문은 그대로)."""
    head = title.split(" #")[0].strip()
    return (head or title).strip()[:110]


# ---------- 직전 스냅샷 ----------
def rpc(name: str, body: dict) -> object:
    req = urllib.request.Request(f"{SUPABASE_URL}/rest/v1/rpc/{name}",
                                 data=json.dumps(body, ensure_ascii=False).encode(), method="POST")
    req.add_header("apikey", SUPABASE_KEY)
    req.add_header("Authorization", "Bearer " + SUPABASE_KEY)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{name} 실패 HTTP {exc.code}: {exc.read().decode()[:300]}")


def token_hash() -> str:
    token = os.environ.get("LAB_MESSENGER_IOT_PUSH_TOKEN", "")
    if not token:
        raise SystemExit("LAB_MESSENGER_IOT_PUSH_TOKEN 이 없습니다")
    return hashlib.sha256(token.encode()).hexdigest()


def prev_payload() -> dict:
    try:
        got = rpc("get_latest_traffic_payload", {"p_token_hash": token_hash()})
        return got if isinstance(got, dict) else {}
    except SystemExit as exc:
        print(f"[warn] 직전 스냅샷을 읽지 못했습니다 — {exc}", file=sys.stderr)
        return {}


# ---------- 제목 매칭(옛 스냅샷에는 영상 ID가 없다) ----------
def clean_partner_notes(partners: dict) -> dict:
    """이월 표시('(12-13 21:00 값 이월)' 등)는 다음 스냅샷에도 계속 붙으므로 걷어 낸다."""
    out = json.loads(json.dumps(partners, ensure_ascii=False))
    for info in out.values():
        if isinstance(info, dict) and isinstance(info.get("note"), str):
            note = info["note"]
            for token in ("이월", "값"):
                while f"({token}" in note or (token in note and "(" in note):
                    start = note.rfind("(")
                    end = note.find(")", start)
                    seg = note[start:end + 1] if end > start else ""
                    if not seg or (token not in seg):
                        break
                    note = (note[:start] + note[end + 1:]).strip()
            info["note"] = " ".join(note.split())
    return out


def title_key(text: str) -> str:
    keep = "".join(ch for ch in str(text or "") if ch.isalnum())
    return keep[:18]


def same_video(prev_video: dict, video: dict) -> bool:
    if prev_video.get("id") and video.get("id"):
        return prev_video["id"] == video["id"]
    a, b = title_key(prev_video.get("title")), title_key(video.get("raw_title") or video.get("title"))
    return bool(a) and bool(b) and (a.startswith(b[:14]) or b.startswith(a[:14]))


def pick_tracked(prev_videos: list[dict], latest: list[dict]) -> list[dict]:
    """직전 추적 영상은 이어받고, 그 뒤에 공개된 새 영상은 남는 자리에만 넣는다."""
    tracked = []
    for pv in (prev_videos or [])[:MAX_TRACKED_VIDEOS]:
        for v in latest:
            if same_video(pv, v) and v["id"] not in {t["id"] for t in tracked}:
                tracked.append(v)
                break
    if not tracked:
        return latest[:1]        # 처음 보는 채널은 최신 1편만
    newest = max(v.get("published_ts", "") for v in tracked)
    fresh = [v for v in latest if v["id"] not in {t["id"] for t in tracked} and v.get("published_ts", "") > newest]
    tracked = fresh[: MAX_TRACKED_VIDEOS - len(tracked)] + tracked   # 새 영상은 앞(최신)에 오게
    return tracked[:MAX_TRACKED_VIDEOS]


# ---------- 요약 ----------
def fmt(n: int) -> str:
    return f"{int(n):,}"


def build_eval(channels: list[dict], prev: dict, partners: dict) -> dict:
    prev_sum = {c.get("key"): sum(int(v.get("views", 0) or 0) for v in (c.get("videos") or [])) for c in prev.get("channels", [])}
    moves = []
    for ch in channels:
        now = sum(v["views"] for v in ch["videos"])
        before = prev_sum.get(ch["key"])
        moves.append({"ch": ch, "now": now, "diff": None if before is None else now - before})
    ranked = [m for m in moves if m["diff"] is not None]
    ranked.sort(key=lambda m: m["diff"], reverse=True)
    top = (ranked or sorted(moves, key=lambda m: m["now"], reverse=True) or [None])[0]

    up = ""
    if top and top["ch"]["videos"]:
        move = "신규" if top["diff"] is None else (f"▲+{fmt(top['diff'])}" if top["diff"] > 0 else ("— 0" if top["diff"] == 0 else f"▼{fmt(top['diff'])}"))
        up = f"{top['ch']['name']} {fmt(top['now'])}회({move})"

    today = datetime.now(KST).date().isoformat()
    fresh_low = [v for ch in channels for v in ch["videos"] if v["published_at"] == today and v["views"] < 30]
    revenue = int(partners.get("coupang", {}).get("revenue_krw", 0) or 0) + float(partners.get("aliexpress", {}).get("est_usd", 0) or 0) * 1000
    if fresh_low:
        warn = f"오늘 공개 {len(fresh_low)}편 초반 {fmt(min(v['views'] for v in fresh_low))}회 — 1시간 관찰"
    elif not revenue:
        warn = "제휴 수익 0원 — 인포크 클릭·쿠팡 구매 확인"
    else:
        warn = "제휴 수익 발생 — 정산 주기 확인"

    new_today = [v for ch in channels for v in ch["videos"] if v["published_at"] == today]
    if new_today:
        nxt = f"신규 {len(new_today)}편 추적 중 — 30분마다 자동 갱신"
    else:
        nxt = "30분마다 YouTube API 자동 갱신"
    return {"up": up, "warn": warn, "next": nxt}


# ---------- main ----------
def build_payload() -> dict:
    prev = prev_payload()
    prev_channels = {c.get("key"): c for c in (prev.get("channels") or [])}
    partners = prev.get("partners") if isinstance(prev.get("partners"), dict) and prev.get("partners") else PARTNER_FALLBACK
    partners = clean_partner_notes(partners)

    channels = []
    for cfg in CHANNELS:
        info = channel_info(cfg["handle"])
        st = info.get("statistics") or {}
        uploads = (info.get("contentDetails") or {}).get("relatedPlaylists", {}).get("uploads", "")
        latest = latest_videos(uploads) if uploads else []
        tracked = pick_tracked((prev_channels.get(cfg["key"]) or {}).get("videos") or [], latest)
        channels.append({
            "key": cfg["key"],
            "name": cfg["name"],
            "handle": cfg["handle"],
            "channel_id": info["id"],
            "subs_total": int(st.get("subscriberCount", 0) or 0),
            "views_total": int(st.get("viewCount", 0) or 0),
            "video_count": int(st.get("videoCount", 0) or 0),
            "videos": [{"id": v["id"], "title": v["title"], "published_at": v["published_at"], "views": v["views"]} for v in tracked],
        })

    now = datetime.now(KST)
    return {
        "captured_at": now.isoformat(timespec="seconds"),
        "day_kst": now.date().isoformat(),
        "source": "YouTube Data API v3 자동 · GitHub Actions(30분)",
        "note": ("YouTube Data API v3 공개 통계를 30분마다 자동 수집합니다. 조회수는 API 값(스튜디오와 수 분 차이 가능), "
                 "구독·영상 수는 채널 전체 기준입니다. 추적 영상은 직전 스냅샷에서 이어받고 새로 공개된 영상만 덧붙입니다. "
                 "제휴 3사(인포크·쿠팡·알리) 수치는 API로 받을 수 없어 직전 스냅샷 값을 이어받습니다."),
        "channels": channels,
        "partners": partners,
        "eval_summary": build_eval(channels, prev, partners),
    }


def main() -> int:
    payload = build_payload()
    dry = "--dry-run" in sys.argv
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if dry:
        print(text)
        return 0
    new_id = rpc("push_traffic_snapshot", {"p_token_hash": token_hash(), "p_payload": payload})
    print(f"pushed traffic_snapshots id={new_id}")
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        ev = payload["eval_summary"]
        lines = [f"### 📊 트래픽 자동 갱신 {payload['captured_at']}", ""]
        for ch in payload["channels"]:
            views = ", ".join(f"{v['title'][:24]} {fmt(v['views'])}" for v in ch["videos"]) or "추적 영상 없음"
            lines.append(f"- **{ch['name']}** 구독 {ch['subs_total']} · {views}")
        lines += ["", f"- ▲ {ev['up']}", f"- ⚠ {ev['warn']}", f"- ▶ {ev['next']}", ""]
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
