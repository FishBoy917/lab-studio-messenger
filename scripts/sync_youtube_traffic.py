#!/usr/bin/env python3
"""유튜브 6채널 트래픽을 YouTube Data API v3 로 받아 lab-messenger(📊 채널 트래픽 탭)에 쌓는다.

GitHub Actions(`.github/workflows/youtube-traffic-sync.yml`)가 30분마다 이 스크립트를 돌린다.
대표 화면은 최신 스냅샷 1건을 그리므로, 30분마다 새 행이 쌓이면 탭이 저절로 최신값이 된다.

  YOUTUBE_API_KEY=... LAB_MESSENGER_IOT_PUSH_TOKEN=... python3 scripts/sync_youtube_traffic.py
  python3 scripts/sync_youtube_traffic.py --dry-run     # DB에 넣지 않고 payload만 출력

동작
  1) 채널별 구독자·채널 총조회·영상 수(channels.list) — 구독=채널 전체
  2) 업로드 재생목록 최신 15편(videos.list, contentDetails 포함) — 제목·공개일·조회수·길이
  3) 길이 180초 이하 = 쇼츠, 그보다 길면 롱폼으로 나눠
     쇼츠는 공개 D+7 이내 최신 3편, 롱폼은 D+15 이내 최신 2편만 남긴다(라이브·예약 제외).
     기간 안에 한 편도 없으면 빈 카드가 되지 않도록 가장 최근 1편을 fallback 으로 남긴다.
  4) 제휴 2사(쿠팡·알리) 수치는 API로 못 받으므로 직전 스냅샷 값을 그대로 이어받는다(2026-12-25 IP — 인포크 폐기).
  5) eval_summary 3줄(상승·주의·진행)을 숫자로 자동 작성해 push_traffic_snapshot 으로 insert.
     증감은 '지금 추적 중인 영상'만으로 센다(같은 영상 증가분 + 새 영상 조회수).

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
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
YT = "https://www.googleapis.com/youtube/v3/"
SUPABASE_URL = os.getenv("LAB_MESSENGER_SUPABASE_URL", "https://odqxvjmllpmpbqgrdeyv.supabase.co")
SUPABASE_KEY = os.getenv("LAB_MESSENGER_SUPABASE_KEY", "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk")

# 화면 카드 순서 그대로 — key 는 app.js 가 쓰는 채널 식별자
CHANNELS = [
    {"key": "gakkeum", "name": "오늘의 한 장", "handle": "@오늘의_한장"},
    {"key": "vector", "name": "벡터 라이더 랩", "handle": "@VectorRider3"},
    {"key": "lighthouse", "name": "등대지기", "handle": "@등대지기-c4m"},
    {"key": "comma", "name": "쉼표의자리", "handle": "@쉼표의자리"},
    {"key": "nyunkkambbak", "name": "눈깜빡", "handle": "@눈깜빡"},
    {"key": "commafinds", "name": "쉼표 직구템", "handle": "@alzzajikgu"},
]
PLAYLIST_CANDIDATES = 15   # 채널당 후보(최근 업로드) 수 — 쇼츠 3 + 롱폼 2를 D+15 안에서 고르는 폭
SHORTS_MAX_SECONDS = 180   # 180초 이하 = 쇼츠(YouTube Data API 에 쇼츠 플래그가 없어 길이로 판별)
SHORTS_MAX, SHORTS_WINDOW_DAYS = 3, 7
LONG_MAX, LONG_WINDOW_DAYS = 2, 15

PARTNER_FALLBACK = {   # 직전 스냅샷을 못 읽었을 때만 쓰는 마지막 확인값(2026-12-13 21:00 실측)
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


def duration_seconds(iso: str) -> int:
    """ISO8601 길이(PT45S / PT1M3S / PT1H2M3S) → 초."""
    import re
    return sum(int(n) * {"D": 86400, "H": 3600, "M": 60, "S": 1}[u]
               for n, u in re.findall(r"(\d+)([DHMS])", iso or ""))


def latest_videos(uploads_playlist: str, limit: int = PLAYLIST_CANDIDATES) -> list[dict]:
    pl = yt("playlistItems", part="contentDetails", playlistId=uploads_playlist, maxResults=limit)
    ids = [it["contentDetails"]["videoId"] for it in (pl.get("items") or []) if it.get("contentDetails")]
    if not ids:
        return []
    data = yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids))
    out = []
    for v in data.get("items") or []:
        sn = v.get("snippet") or {}
        st = v.get("statistics") or {}
        if sn.get("liveBroadcastContent") in ("live", "upcoming"):
            continue   # 라이브·예약 방송은 추적 영상에서 뺀다
        published = sn.get("publishedAt", "")
        try:
            published_kst = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(KST).date().isoformat()
        except ValueError:
            published_kst = ""
        seconds = duration_seconds((v.get("contentDetails") or {}).get("duration", ""))
        out.append({
            "id": v["id"],
            "published_at": published_kst,
            "published_ts": published,
            "views": int(st.get("viewCount", 0) or 0),
            "duration_sec": seconds,
            "kind": "shorts" if seconds <= SHORTS_MAX_SECONDS else "long",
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


# ---------- 직전 스냅샷 값 정리 ----------
def clean_partner_notes(partners: dict) -> dict:
    """이월 표시('(12-13 21:00 값 이월)' 등)는 다음 스냅샷에도 계속 붙으므로 걷어 낸다."""
    out = json.loads(json.dumps(partners, ensure_ascii=False))
    out.pop("inpock", None)   # 2026-12-25 IP — 인포크 폐기: 옛 스냅샷에 남은 partners.inpock 는 더 싣지 않는다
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


def age_days(video: dict, today: date) -> int:
    try:
        return (today - date.fromisoformat(video.get("published_at", ""))).days
    except ValueError:
        return -1


def select_tracked(latest: list[dict], today: date | None = None) -> list[dict]:
    """쇼츠 D+7 이내 최신 3편 → 롱폼 D+15 이내 최신 2편. 둘 다 없으면 최근 1편(fallback).

    Supabase pg_cron 쪽 app_private.yt_pick_videos() 와 같은 규칙이다.
    """
    today = today or datetime.now(KST).date()
    def pick(kind: str, cap: int, window: int) -> list[dict]:
        pool = [v for v in latest if v.get("kind") == kind and 0 <= age_days(v, today) <= window]
        pool.sort(key=lambda v: v.get("published_ts", ""), reverse=True)
        return pool[:cap]
    tracked = pick("shorts", SHORTS_MAX, SHORTS_WINDOW_DAYS) + pick("long", LONG_MAX, LONG_WINDOW_DAYS)
    if not tracked and latest:
        fallback = dict(sorted(latest, key=lambda v: v.get("published_ts", ""), reverse=True)[0])
        fallback["fallback"] = True
        tracked = [fallback]
    return tracked


# ---------- 요약 ----------
def fmt(n: int) -> str:
    return f"{int(n):,}"


def gained_views(channel: dict, prev_channel: dict | None) -> int | None:
    """지금 추적 중인 영상이 직전 스냅샷 이후 얻은 조회수(같은 영상 증가분 + 새 영상 전체)."""
    if prev_channel is None:
        return None
    before = {v.get("id"): int(v.get("views", 0) or 0) for v in (prev_channel.get("videos") or [])}
    return sum(int(v.get("views", 0) or 0) - before.get(v.get("id"), 0) for v in channel["videos"])


def build_eval(channels: list[dict], prev: dict, partners: dict) -> dict:
    prev_channels = {c.get("key"): c for c in prev.get("channels", [])}
    moves = []
    for ch in channels:
        now = sum(v["views"] for v in ch["videos"])
        diff = gained_views(ch, prev_channels.get(ch["key"]))
        moves.append({"ch": ch, "now": now, "diff": diff})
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
        warn = "제휴 수익 0원 — 쿠팡 구매·알리 클릭 확인"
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
    partners = prev.get("partners") if isinstance(prev.get("partners"), dict) and prev.get("partners") else PARTNER_FALLBACK
    partners = clean_partner_notes(partners)

    channels = []
    for cfg in CHANNELS:
        info = channel_info(cfg["handle"])
        st = info.get("statistics") or {}
        uploads = (info.get("contentDetails") or {}).get("relatedPlaylists", {}).get("uploads", "")
        latest = latest_videos(uploads) if uploads else []
        tracked = select_tracked(latest)
        channels.append({
            "key": cfg["key"],
            "name": cfg["name"],
            "handle": cfg["handle"],
            "channel_id": info["id"],
            "subs_total": int(st.get("subscriberCount", 0) or 0),
            "views_total": int(st.get("viewCount", 0) or 0),
            "video_count": int(st.get("videoCount", 0) or 0),
            "videos": [{
                "id": v["id"], "title": v["title"], "published_at": v["published_at"], "views": v["views"],
                "published_ts": v["published_ts"], "duration_sec": v["duration_sec"], "kind": v["kind"],
                **({"fallback": True} if v.get("fallback") else {}),
            } for v in tracked],
        })

    now = datetime.now(KST)
    return {
        "captured_at": now.isoformat(timespec="seconds"),
        "day_kst": now.date().isoformat(),
        "source": "YouTube Data API v3 자동 · GitHub Actions(30분)",
        "note": ("YouTube Data API v3 공개 통계를 30분마다 자동 수집합니다. 조회수는 API 값(스튜디오와 수 분 차이 가능), "
                 "구독·영상 수는 채널 전체 기준입니다. 추적 영상은 쇼츠 최대 3편(공개 D+7 이내)·롱폼 최대 2편(D+15 이내)을 "
                 "최신순으로 보여 주고, 기간 안에 영상이 없으면 가장 최근 1편을 남깁니다(쇼츠 = 180초 이하). "
                 "제휴 2사(쿠팡·알리) 수치는 API로 받을 수 없어 직전 스냅샷 값을 이어받습니다."),
        "tracking": {"shorts": {"max": SHORTS_MAX, "days": SHORTS_WINDOW_DAYS, "max_seconds": SHORTS_MAX_SECONDS},
                      "long": {"max": LONG_MAX, "days": LONG_WINDOW_DAYS}},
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
