# -*- coding: utf-8 -*-
"""mw_routine_handlers.py — 공통 루틴 러너(mw_routines.py)가 부르는 루틴별 작은 핸들러.

핸들러 계약
  f(ctx) -> {"status": "done"|"partial", "note": str, "link": str, "evidence": dict}
  ctx = {"db": DB, "slot_key": str, "slot": dict, "run_date": "YYYY-MM-DD", "now": datetime(KST)}
실패는 예외를 던진다 → 러너가 retry(5분×최대 3) → failed + 메신저 경고로 처리한다.

이관 대상(피클 scheduled-actions → 집 서버) 7종 / 12 슬롯
  ① night-ledger-0400               → handle_ledger       새벽 영상 정리·기록 (YouTube Data API 실측·판정)
  ② dash-0900 · dash-1400 · dash-2000 → handle_dashboard  관제실 대시보드 자료 갱신 (스냅샷·eval_summary)
  ③ partner-2045                     → handle_partner      제휴 상품 수 동기화 (인포크 → channel_counts)
  ④ traffic-1930                     → handle_traffic_ideas  트래픽 개선안 조사 (모아 일일 지시 등록)
    report-2055                      → handle_traffic_report 트래픽 보고서 준비 (오늘 숫자 집계·기록)
  ⑤ dawn-grok-0500                   → handle_grok         해외 AI·테크 트렌드 (RSS + Gemini/Groq 요약)
  ⑥ news-0915 · news-1300 · news-2015 → handle_news        등대지기·벡터 뉴스 이슈 체크 (RSS + 긴급 판독)
  ⑦ scout-1430                       → handle_scout        유튜브 노하우 자동 탐사 (YouTube 검색 + 요약)

서버에서 못 하는 부분(노션 연결·브라우저 로그인·YouTube Studio 비공개 전환)은
각 핸들러가 evidence.manual 에 '수동 확인 필요'로 남겨 화면에서 보이게 한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, UA, lit, log, proc_flags
from mw_gemini import call_gemini, call_grok, call_groq, gemini_key, grok_model
from mw_messages import insert_reply
from mw_channel_config import (CHANNEL_NAMES, CHANNEL_ORDER, FALLBACK_TOPICS, NEWS_TARGET_FILTER,
                               QUALITY_META_KEYWORDS, NEWS_OFFICIAL_ONLY_KEYWORDS, TOPIC_TRAFFIC, get_channel)

WORKSPACE = Path(os.environ.get("LAB_WORKSPACE_DIR") or r"D:\LabStudio\workspace")
ROUTINE_DIR = WORKSPACE / "routines"
SCOUT_DIR = WORKSPACE / "mark-scout"

YT = "https://www.googleapis.com/youtube/v3/"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")

CHANNELS = {k: {"name": v} for k, v in CHANNEL_NAMES.items()}


# ================================================================ 공통 도우미
def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


def _http_get(url: str, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": (UA + " Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _llm(persona: str, prompt: str, key: str | None = None, max_tokens: int | None = None) -> tuple[str, str]:
    """Gemini 모델 순차 → Groq 폴백. (본문, 모델 라벨). key=역할별 Gemini 키(마크 판독 등), max_tokens=출력 상한."""
    errors = []
    for model in GEMINI_MODELS:
        try:
            return call_gemini(model, persona, prompt, key=key, max_tokens=max_tokens), f"gemini:{model}"
        except Exception as error:  # noqa: BLE001
            errors.append(f"{model}: {str(error)[:80]}")
    try:
        label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
        text = call_groq(persona, prompt)
        if text and text.strip():
            return text.strip(), f"groq:{label}"
    except Exception as error:  # noqa: BLE001
        errors.append(f"groq: {str(error)[:80]}")
    raise RuntimeError("LLM 실패 — " + " | ".join(errors))


# ---------------------------------------------------------------- YouTube
def _yt_key(db) -> str:
    rows = db.q("select app_private.yt_api_key() as k")
    key = ""
    if isinstance(rows, list) and rows:
        key = str(rows[0].get("k") or "")
    if not key:
        raise RuntimeError("YouTube API 키(Supabase Vault youtube_traffic_sync)가 없습니다")
    return key


def _yt(path: str, params: dict, key: str) -> dict:
    query = dict(params)
    query["key"] = key
    url = YT + path + "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(f"YouTube API {path} 실패: {str(error)[:200]}")


def _channels(db) -> list[dict]:
    rows = db.q("select coalesce(json_agg(row_to_json(c) order by c.ord), '[]'::json) as rows "
                "from app_private.yt_channels() c")
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        data = json.loads(data)
    return data or []


def _yt_duration_seconds(value: str) -> int:
    match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", value or "")
    if not match:
        return 0
    hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _ts_kst(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(KST)
    except ValueError:
        return None


# ---------------------------------------------------------------- RSS
def _feed_date(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST)
    except ValueError:
        return None


def _rss_items(url: str, timeout: int = 20) -> list[dict]:
    """RSS/Atom → [{title, link, published(datetime KST|None), summary}] (실패 시 빈 목록)."""
    try:
        raw = _http_get(url, timeout=timeout)
        root = ET.fromstring(raw)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"RSS 실패 {url[:80]}: {str(error)[:120]}")
        return []
    items = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        title = link = pub = summary = src_url = ""
        for child in elem:
            ctag = child.tag.split("}")[-1]
            text = (child.text or "").strip()
            if ctag == "title" and text:
                title = text
            elif ctag == "link":
                if text:
                    link = text
                elif child.attrib.get("href"):
                    link = child.attrib["href"].strip()
            elif ctag == "source":
                src_url = (child.attrib.get("url") or "").strip()
                if not text and child.text:
                    text = child.text.strip()
                if text and not src_url:
                    src_url = text
            elif ctag in ("pubDate", "published", "updated", "date") and text:
                pub = text
            elif ctag in ("description", "summary") and text:
                summary = re.sub(r"<[^>]+>", " ", text)[:400]
        if title:
            items.append({"title": re.sub(r"\s+", " ", title)[:200], "link": link,
                          "published": _feed_date(pub), "summary": summary, "source_url": src_url})
    return items


# ================================================================ ① 새벽 영상 정리
def _yt_video_status(video_id: str, token: str) -> dict:
    url = "https://www.googleapis.com/youtube/v3/videos?part=status,statistics,snippet&id=" + urllib.parse.quote(video_id)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))

def _yt_set_private(video_id: str, token: str, status: dict) -> dict:
    """videos.update(part=status) — privacyStatus 만 private, 나머지 status 필드는 현재 값 보존."""
    keep = {k: status.get(k) for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids", "publishAt")
            if k in status}
    keep["privacyStatus"] = "private"
    body = {"id": video_id, "status": keep}
    url = "https://www.googleapis.com/youtube/v3/videos?part=status"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="PUT",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                          "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))

def handle_ledger(ctx: dict) -> dict:
    """night-ledger-0400 — 6채널 2026년 공개 영상을 YouTube Data API 로 재고 D+3·300회 퇴출을 판정한다.
    
    - 퇴출 영상 비공개 전환
    - video_ledger 테이블에 기록
    - 퇴출 건수 1건 이상일 때만 회의·보고서 생성
    """
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    key = _yt_key(db)
    channels = _channels(db)
    campaign_start = datetime(2026, 1, 1, tzinfo=KST)
    videos = []
    settings_issues = []

    for ch in channels:
        channel_id = ch["channel_id"]
        uploads = "UU" + channel_id[2:]
        playlist = _yt("playlistItems", {"part": "contentDetails", "maxResults": 50,
                                          "playlistId": uploads}, key)
        ids = [it.get("contentDetails", {}).get("videoId")
               for it in playlist.get("items", []) if it.get("contentDetails", {}).get("videoId")]
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            data = _yt("videos", {"part": "snippet,statistics,contentDetails,status",
                                  "id": ",".join(chunk)}, key)
            for v in data.get("items", []):
                snippet = v.get("snippet") or {}
                published = _ts_kst(snippet.get("publishedAt") or "")
                if not published or published < campaign_start:
                    continue  # 2025년 구작은 비교 대상 제외(기존 결정)
                statistics = v.get("statistics") or {}
                views = int(statistics.get("viewCount") or 0)
                comments = int(statistics.get("commentCount") or 0)
                status = v.get("status") or {}
                details = v.get("contentDetails") or {}
                age_hours = (now - published).total_seconds() / 3600.0
                if age_hours >= 72:
                    verdict = "evict" if views < 300 else "survive"
                else:
                    verdict = "watch"
                if status.get("privacyStatus") != "public":
                    settings_issues.append(f"{ch['name']} {v.get('id')} 비공개")
                if status.get("madeForKids"):
                    settings_issues.append(f"{ch['name']} {v.get('id')} 아동용 표시")
                if details.get("regionRestriction"):
                    settings_issues.append(f"{ch['name']} {v.get('id')} 지역 제한")
                videos.append({
                    "channel": ch["name"], "channel_key": ch["key"], "id": v.get("id"),
                    "title": (snippet.get("title") or "")[:100], "views": views,
                    "comments": comments, "published": published.strftime("%Y-%m-%d %H:%M"),
                    "published_iso": published.isoformat(),
                    "d3": (published + timedelta(hours=72)).strftime("%Y-%m-%d"),
                    "duration_sec": _yt_duration_seconds(details.get("duration") or ""),
                    "verdict": verdict,
                })

    evict = [v for v in videos if v["verdict"] == "evict"]
    survive = [v for v in videos if v["verdict"] == "survive"]
    watch = [v for v in videos if v["verdict"] == "watch"]
    missing_pinned = [v for v in videos if v["comments"] == 0]

    # 1. 퇴출 영상 비공개 전환
    evicted: list[dict] = []
    if evict:
        try:
            from mw_youtube_oauth import account_for_channel, get_access_token
        except Exception:  # noqa: BLE001
            get_access_token = None  # type: ignore
            account_for_channel = None  # type: ignore
        for v in evict[:5]:                      # ① 1회 최대 5편
            rec = {"id": v["id"], "channel": v["channel_key"], "title": v["title"][:100],
                   "views": int(v["views"]), "at": now.isoformat(timespec="seconds"), "ok": False, "error": ""}
            try:
                if get_access_token is None:
                    raise RuntimeError("mw_youtube_oauth 없음")
                token = get_access_token(account_for_channel(v["channel_key"]), v["channel_key"])
                fresh = _yt_video_status(v["id"], token)   # ② 실행 직전 재확인
                item = (fresh.get("items") or [{}])[0]
                st = item.get("status") or {}
                sn = item.get("snippet") or {}
                stat = item.get("statistics") or {}
                pub = _ts_kst(sn.get("publishedAt") or "")
                fviews = int(stat.get("viewCount") or 0)
                if st.get("privacyStatus") != "public":     # ③ 이미 private 면 skip(멱등)
                    rec["error"] = "skip_not_public:" + str(st.get("privacyStatus") or "")
                elif fviews >= 300:
                    rec["error"] = "skip_views_" + str(fviews)
                elif not pub or (now - pub).total_seconds() / 3600.0 < 72:
                    rec["error"] = "skip_age"
                else:
                    _yt_set_private(v["id"], token, st)
                    rec["ok"] = True
                    rec["views"] = fviews
            except Exception as error:  # noqa: BLE001
                rec["error"] = str(error)[:200]
            evicted.append(rec)
            try:
                reason = "d3_under300" if rec["ok"] else (rec["error"] or "failed")[:120]
                db.q("insert into public.video_ledger (video_id, channel, title, views, published_at, evicted_at, reason) values ("
                     + lit(v["id"]) + ", " + lit(v["channel_key"]) + ", " + lit(v["title"][:200]) + ", "
                     + str(int(v["views"])) + ", " + lit(v["published_iso"]) + "::timestamptz, "
                     + (lit(now.isoformat()) + "::timestamptz" if rec["ok"] else "null") + ", " + lit(reason) + ") "
                     "on conflict (video_id) do update set views = excluded.views, "
                     "evicted_at = coalesce(excluded.evicted_at, public.video_ledger.evicted_at), reason = excluded.reason")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"video_ledger 기록 실패 {v['id']}: {str(error)[:120]}")

    evicted_ok = [e for e in evicted if e.get("ok")]
    evicted_fail = [e for e in evicted if not e.get("ok") and not str(e.get("error") or "").startswith("skip_")]

    out_path = ROUTINE_DIR / f"ledger-{run_date}.json"
    _save_json(out_path, {"at": now.isoformat(timespec="seconds"), "videos": videos,
                          "evict": [v["id"] for v in evict]})

    parts = [f"2026년 공개 {len(videos)}편", f"퇴출 후보 {len(evict)}",
             f"생존 {len(survive)}", f"관찰중 {len(watch)}"]
    if missing_pinned:
        parts.append(f"고정댓글 없음 {len(missing_pinned)}편")
    note = " · ".join(parts)
    
    # 2. 퇴출 회의·보고서 생성 (1건 이상일 때만)
    evict_meeting = None
    if evict:
        note += f" · 비공개 전환 {len(evicted_ok)} · 실패 {len(evicted_fail)}"
        try:
            from mw_evict_meeting import run_evict_review
            evict_meeting = run_evict_review(db, now, run_date, videos=videos, evict=evict, evicted=evicted,
                                             total=len(videos), survive=len(survive), watch=len(watch))
            if evict_meeting.get("ok"):
                note += f" · 보고서 {evict_meeting.get('report_path', '')}"
        except Exception as error:  # noqa: BLE001
            log("WARN", f"퇴출 회의·보고서 실패: {str(error)[:160]}")
            evict_meeting = {"ok": False, "error": str(error)[:200]}
        # 2026-12-23: 퇴출 영상 → 진짜 뮤즈 평가 인계([MUSE_EVICT]) — 실패해도 정리 흐름은 정상 완료
        try:
            from mw_evict_meeting import enqueue_evict_eval
            _e = enqueue_evict_eval(db, now, run_date, evict=evict, evicted=evicted, review=evict_meeting or {})
            if _e.get("ok"):
                note += " · 뮤즈 평가 인계"
        except Exception as error:  # noqa: BLE001
            log("WARN", f"퇴출 평가 뮤즈 인계 실패: {str(error)[:160]}")
    
    # 3. 메신저 알림 (퇴출 1건 이상일 때만)
    if evict:
        names = ", ".join(f"{v['channel']} '{v['title'][:20]}'({v['id']}, {v['views']}회)" for v in evict[:5])
        try:
            insert_reply(db, "ruda",
                         f"🧹 [새벽 영상 정리] D+3(72시간) 경과·300회 미만 퇴출 후보 {len(evict)}편 → 비공개 전환 {len(evicted_ok)}·실패 {len(evicted_fail)} — {names}. "
                         f"회의·리포트: worker/routines/ledger-report-{run_date}.md", None)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"새벽 정리 알림 저장 실패: {str(error)[:120]}")
    
    note += " · 서버 자동 범위: 측정·판정·기록"

    return {
        "status": "done", "note": note, "link": "",
        "evidence": {
            "total": len(videos), "evict": evict[:20], "survive": len(survive), "watch": len(watch),
            "missing_pinned": [{"id": v["id"], "channel": v["channel"], "title": v["title"]}
                               for v in missing_pinned[:20]],
            "settings_issues": settings_issues[:20], "path": str(out_path),
            "evicted": evicted,
            "evict_meeting": evict_meeting,
            "report_md": (ROUTINE_DIR / ('ledger-report-' + str(run_date) + '.md')).read_text(encoding='utf-8')[:6000] if (ROUTINE_DIR / ('ledger-report-' + str(run_date) + '.md')).is_file() else '',
            "manual": ["노션 관리대장 조회수·상태 갱신"],
        },
    }


# ================================================================ ② 대시보드 갱신
def _snapshot_totals(payload: dict) -> tuple[int, int, dict]:
    channels = payload.get("channels") or []
    per = {}
    total = 0
    subs = 0
    for ch in channels:
        views = sum(int(v.get("views") or 0) for v in (ch.get("videos") or []))
        name = ch.get("name") or ch.get("key") or "?"
        per[name] = views
        total += views
        subs += int(ch.get("subs_total") or 0)
    return total, subs, per


def handle_dashboard(ctx: dict) -> dict:
    """dash-0900·1400·2000 — 최신 트래픽 스냅샷·IoT·제휴 수치 상태를 점검하고 eval_summary 3줄을 갱신한다."""
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]

    def latest_snapshot():
        rows = db.q("select id::text as id, captured_at::text as captured_at, payload::text as payload "
                    "from public.traffic_snapshots order by created_at desc limit 2")
        return rows if isinstance(rows, list) else []

    snaps = latest_snapshot()
    if not snaps:
        raise RuntimeError("traffic_snapshots 가 비어 있습니다")
    captured = _ts_kst(snaps[0].get("captured_at") or "") or now
    age_min = (now - captured).total_seconds() / 60.0
    triggered = False
    if age_min > 45:
        # 30분 자동 수집이 밀렸다 → 지금 한 번 수집을 건다(pg_cron 의 yt_start_batch 와 같은 함수)
        try:
            db.q("select app_private.yt_start_batch() as batch")
            triggered = True
        except Exception as error:  # noqa: BLE001
            log("WARN", f"트래픽 수집 요청 실패: {str(error)[:160]}")
        deadline = time.time() + 110
        while time.time() < deadline:
            try:
                db.q("select app_private.yt_collect() as step")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"트래픽 수집 마무리 실패: {str(error)[:120]}")
            time.sleep(10)
            snaps = latest_snapshot()
            captured = _ts_kst(snaps[0].get("captured_at") or "") or now
            if (now - captured).total_seconds() / 60.0 <= 45:
                break
        age_min = (now - captured).total_seconds() / 60.0
        if age_min > 70:
            raise RuntimeError(f"트래픽 스냅샷이 {age_min:.0f}분째 갱신되지 않았습니다")

    payload = json.loads(snaps[0].get("payload") or "{}")
    prev_payload = json.loads(snaps[1].get("payload") or "{}") if len(snaps) > 1 else {}
    total, subs, per = _snapshot_totals(payload)
    prev_total, _, prev_per = _snapshot_totals(prev_payload) if prev_payload else (None, 0, {})

    ranked = sorted(per.items(), key=lambda kv: -kv[1])
    line_up = f"{len(per)}채널 추적 {total:,}회 · 구독 {subs}명 — " + " · ".join(
        f"{name} {views:,}" for name, views in ranked)

    if prev_total is not None:
        delta = total - prev_total
        diffs = sorted(((name, per[name] - prev_per.get(name, 0)) for name in per),
                       key=lambda kv: -abs(kv[1]))
        top = ", ".join(f"{name} {d:+d}" for name, d in diffs[:2] if d != 0) or "변화 없음"
        prev_time = (_ts_kst(snaps[1].get("captured_at") or "") or now).strftime("%H:%M")
        line_warn = f"{prev_time} 대비 {delta:+d} — {top}"
    else:
        line_warn = "이전 스냅샷이 없어 증감 비교 없음"

    line_next = "09·14·20시 대시보드와 트래픽 [새로고침] 때 갱신 · 상품 수는 20:45 제휴 동기화 슬롯이 갱신"

    eval_lines = [{"kind": "up", "text": line_up},
                  {"kind": "warn", "text": line_warn},
                  {"kind": "next", "text": line_next}]
    eval_json = json.dumps({"lines": eval_lines}, ensure_ascii=False)
    db.q(f"update public.traffic_snapshots set payload = jsonb_set(payload, '{{eval_summary}}', "
         f"{lit(eval_json)}::jsonb) where id = {lit(snaps[0]['id'])}::uuid")

    iot = db.q("select updated_at::text as updated_at from public.iot_snapshots order by updated_at desc limit 1")
    iot_at = _ts_kst((iot[0].get("updated_at") if isinstance(iot, list) and iot else "") or "")
    iot_age = int((now - iot_at).total_seconds() / 60) if iot_at else None
    counts = db.q("select max(updated_at)::text as updated_at, sum(case when platform in ('coupang','aliexpress') "
                  "then count else 0 end) as products from public.channel_counts")
    cc_at = _ts_kst((counts[0].get("updated_at") if isinstance(counts, list) and counts else "") or "")
    cc_products = int((counts[0].get("products") if isinstance(counts, list) and counts else 0) or 0)

    note = (f"스냅샷 {captured.strftime('%H:%M')} 기준 {len(per)}채널 추적 {total:,}회 · 구독 {subs}명 · "
            f"IoT {'-' if iot_age is None else str(iot_age) + '분 전'} · "
            f"제휴 상품 {cc_products}개({cc_at.strftime('%m-%d %H:%M') if cc_at else '-'} 갱신)")
    if iot_age is not None and iot_age > 15:
        note += " · ⚠ IoT 스냅샷 지연"

    return {
        "status": "done", "note": note, "link": "",
        "evidence": {"snapshot_id": snaps[0]["id"], "captured_at": captured.isoformat(timespec="seconds"),
                     "tracked_total": total, "subs": subs, "channels": per,
                     "eval_lines": eval_lines, "triggered_collect": triggered,
                     "iot_age_min": iot_age, "channel_counts_products": cc_products,
                     "channel_counts_at": cc_at.isoformat(timespec="seconds") if cc_at else ""},
    }


# ================================================================ ③ 제휴 상품 수
def handle_partner(ctx: dict) -> dict:
    """partner-2045 — scripts/sync_partner_counts.py (인포크 페이지 → channel_counts) 를 실행한다."""
    db = ctx["db"]
    script = REPO_ROOT / "scripts" / "sync_partner_counts.py"
    if not script.exists():
        raise RuntimeError(f"스크립트 없음: {script}")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run([sys.executable, str(script)], cwd=str(REPO_ROOT), env=env,
                          capture_output=True, timeout=180, **proc_flags())
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RuntimeError(f"sync_partner_counts rc={proc.returncode}: {(err or out).strip()[:300]}")
    summary = {}
    pos = out.find("{")
    if pos >= 0:
        try:
            summary, _ = json.JSONDecoder().raw_decode(out[pos:])
        except ValueError:
            summary = {}
    total = summary.get("inpock_total")
    coupang = summary.get("coupang")
    aliexpress = summary.get("aliexpress")
    delta = summary.get("delta")
    note = (f"인포크 상품 {total}개 (쿠팡 {coupang} / 알리 {aliexpress}) · "
            f"직전 대비 {'-' if delta is None else f'{delta:+d}'}")
    if delta is not None and (delta <= -10 or delta >= 20):
        note += " · ⚠ 큰 변동 — 페이지 확인 필요"
        try:
            insert_reply(db, "ruda",
                         f"🛒 [제휴 상품 수] 인포크 상품이 직전 대비 {delta:+d}개({total}개)로 바뀌었습니다 — "
                         f"실제 변동인지 페이지 확인이 필요합니다.", None)
        except Exception:  # noqa: BLE001
            pass
    return {"status": "done", "note": note, "link": "",
            "evidence": {"summary": summary, "tail": out.strip()[-300:]}}


# ================================================================ ④-1 트래픽 개선안
def handle_traffic_ideas(ctx: dict) -> dict:
    """traffic-1930 — 오늘의 '모아 일일 트래픽 개선안' 지시를 public.tasks 에 등록하고 보고를 기다린다."""
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    rows = db.q("select id::text as id, status from public.tasks "
                f"where title like '[일일 트래픽 개선안] {run_date}%' order by created_at desc limit 1")
    created = False
    if isinstance(rows, list) and rows:
        task_id, status = rows[0]["id"], rows[0]["status"]
    else:
        snap = db.q("select captured_at::text as captured_at, payload::text as payload "
                    "from public.traffic_snapshots order by created_at desc limit 1")
        snap_line = ""
        if isinstance(snap, list) and snap:
            payload = json.loads(snap[0].get("payload") or "{}")
            total, subs, per = _snapshot_totals(payload)
            snap_line = (f"{snap[0].get('captured_at', '')[:16]} · 6채널 추적 {total:,}회 · 구독 {subs}명 — "
                         + " · ".join(f"{k} {v:,}" for k, v in sorted(per.items(), key=lambda kv: -kv[1])))
        title = (f"[일일 트래픽 개선안] {run_date} — 소형 채널 급상승 쇼츠의 첫 2초 훅·제목·고정댓글 처방")
        description = (
            "■ 배경\n"
            "매일 19:30 '일일 트래픽 개선안 조사·검수' (피클 scheduled-actions 📈-일일-트래픽-개선안-조사 → "
            "집 서버 스케줄 슬롯 traffic-1930 이관).\n\n"
            "■ 요청\n"
            "유튜브 6채널(쉼표의자리·쉼표 직구템·벡터 라이더 랩·등대지기·가끔,상추·눈깜빡) 트래픽 상승을 위해 "
            "오늘 숫자를 바탕으로 개선안을 정리하세요.\n"
            "1. 구독자 5천 이하 소형 채널에서 최근 급상승한 쇼츠 사례 1~2개를 골라 우리 채널에 적용할 처방을 도출.\n"
            "2. ① 첫 2초 훅 ② 제목 ③ 고정댓글 중 당장 다음 제작(01:00 쇼핑 · 03:00 비쇼핑)에 바로 적용할 1~2개만 "
            "결론 2~3줄로 정리.\n"
            "3. 출처 URL을 적고, 숫자는 확인된 것만(지어내지 말 것).\n\n"
            f"[오늘 스냅샷] {snap_line}\n"
        )
        ins = db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                   f"{lit(title)}, {lit(description)}, 'pending', '모아', "
                   "(select representative_user_id from app_private.settings where singleton=true)) "
                   "returning id::text as id")
        task_id = ins[0]["id"]
        status = "pending"
        created = True

    deadline = time.time() + 100
    while status in ("pending", "in_progress") and time.time() < deadline:
        time.sleep(5)
        got = db.q(f"select status from public.tasks where id = {lit(task_id)}::uuid")
        status = got[0]["status"] if isinstance(got, list) and got else status

    summary_line = ""
    if status == "completed":
        msg = db.q(f"select left(body, 500) as body from public.messages where task_id = {lit(task_id)}::uuid "
                   "and body like '%조사 보고%' order by created_at desc limit 1")
        if isinstance(msg, list) and msg:
            lines = [ln.strip() for ln in (msg[0].get("body") or "").splitlines() if ln.strip()]
            summary_line = next((ln for ln in lines[2:6] if ln and not ln.startswith("[")), "")
            summary_line = summary_line[:200]

    note = (f"모아 일일 트래픽 개선안 지시 #{task_id[:8]} {'신규 등록' if created else '기존 재사용'} — "
            f"상태 {status}" + (f" · {summary_line}" if summary_line else ""))
    return {"status": "done", "note": note, "link": "",
            "evidence": {"task_id": task_id, "task_status": status, "created": created,
                         "summary": summary_line}}


# ================================================================ ④-2 트래픽 보고서
def handle_traffic_report(ctx: dict) -> dict:
    """report-2055 — 오늘 traffic_snapshots 첫/마지막 비교 + channel_counts 로 트래픽 보고 자료를 남긴다."""
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    rows = db.q("select captured_at::text as captured_at, payload::text as payload "
                "from public.traffic_snapshots "
                f"where (captured_at at time zone 'Asia/Seoul')::date = {lit(run_date)}::date "
                "order by created_at asc")
    if not isinstance(rows, list) or not rows:
        raise RuntimeError(f"{run_date} traffic_snapshots 가 없습니다")

    def payload_of(row):
        try:
            return json.loads(row.get("payload") or "{}")
        except ValueError:
            return {}

    first_payload = payload_of(rows[0])
    last_payload = payload_of(rows[-1])
    first_total, _, _ = _snapshot_totals(first_payload)
    last_total, subs, per = _snapshot_totals(last_payload)

    counts = db.q("select platform, label, count, updated_at::text as updated_at "
                  "from public.channel_counts order by platform")
    counts = counts if isinstance(counts, list) else []
    products = {c["platform"]: int(c.get("count") or 0) for c in counts
                if c.get("platform") in ("coupang", "aliexpress")}
    sns = {c["platform"]: int(c.get("count") or 0) for c in counts
           if c.get("platform") in ("instagram", "threads", "youtube_community")}
    last_eval = (last_payload.get("eval_summary") or {})

    report = {
        "date": run_date, "generated_at": now.isoformat(timespec="seconds"),
        "snapshots": len(rows),
        "first_captured": rows[0].get("captured_at"), "last_captured": rows[-1].get("captured_at"),
        "first_total": first_total, "last_total": last_total, "delta": last_total - first_total,
        "subs": subs, "channels": per,
        "products": products, "products_total": sum(products.values()),
        "sns": sns, "eval_summary": last_eval,
        "manual": ["쿠팡 파트너스·알리 어필리에이트·인포크 관리자 수치(클릭·수익)는 서버 로그인 불가 — 수동 확인"],
    }
    out_path = ROUTINE_DIR / f"traffic-report-{run_date}.json"
    _save_json(out_path, report)

    note = (f"오늘 스냅샷 {len(rows)}회 · 6채널 추적 {last_total:,}회(첫 대비 {last_total - first_total:+d}) · "
            f"구독 {subs}명 · 상품 {sum(products.values())}개(쿠팡 {products.get('coupang', 0)} / "
            f"알리 {products.get('aliexpress', 0)}) · SNS {sum(sns.values())}건")
    return {"status": "done", "note": note, "link": "",
            "evidence": {"path": str(out_path), "delta": last_total - first_total,
                         "last_total": last_total, "subs": subs,
                         "channels": per, "products": products, "sns": sns,
                         "manual": report["manual"]}}


# ================================================================ ⑤ 그록 트렌드
GROK_FEEDS = [
    ("Hacker News", "https://hnrss.org/frontpage"),
    ("TechCrunch", "https://techcrunch.com/feed/"),
    ("The Verge", "https://www.theverge.com/rss/index.xml"),
    ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
]


def handle_grok(ctx: dict) -> dict:
    """dawn-grok-0500 — 해외 AI·테크 RSS 최근 48시간 새 항목을 골라 Gemini/Groq 로 한국어 요약한다."""
    now, run_date = ctx["now"], ctx["run_date"]
    seen_path = ROUTINE_DIR / "grok_seen.json"
    seen = _load_json(seen_path, {}) or {}
    cutoff = now - timedelta(hours=48)
    fresh = []
    for source, url in GROK_FEEDS:
        for item in _rss_items(url):
            title = item["title"]
            if not title or not item.get("link"):
                continue
            published = item.get("published")
            if published and published < cutoff:
                continue
            key = _hash(item["link"] or title)
            if key in seen:
                continue
            fresh.append({"key": key, "source": source, "title": title,
                          "link": item["link"], "published": published.isoformat() if published else ""})
    # 중복 링크 제거
    dedup = {}
    for item in fresh:
        dedup.setdefault(item["key"], item)
    fresh = list(dedup.values())[:15]

    if not fresh:
        return {"status": "done", "note": "최근 48시간 새 항목 없음(중복 제외)", "link": "",
                "evidence": {"new": 0}}

    listing = "\n".join(f"- [{it['source']}] {it['title']} ({it['link']})" for it in fresh)
    persona = ("너는 Lab Studio(1인 AI 회사)의 해외 AI·테크 트렌드 리서처다. 한국어로 짧고 실무적으로 답한다. "
               "없는 사실·수치·링크를 지어내지 않는다.")
    prompt = (
        "다음은 최근 48시간 해외 AI·테크 뉴스 RSS 제목이다.\n"
        f"{listing}\n\n"
        "아래 형식으로만 정리해:\n"
        "■ 한 줄 흐름: (지금 뜨는 해외 AI·테크 흐름 2~3줄)\n"
        "■ Lab Studio 적용 후보: (유튜브 6채널·쇼츠 자동화(FFmpeg·Gemini·Groq·파이썬)·커머스 제휴·무료 AI 툴 도입에 "
        "도움될 항목만 3~5개 — '제목 — 한 줄 적용 포인트'. 비용이 드는 건 [유료] 표시)\n"
        "전체 1200자 이내."
    )
    try:
        text = call_grok(persona, prompt)
        model = f"openrouter:{grok_model()}"
    except Exception as error:  # noqa: BLE001
        log("WARN", f"그록 트렌드 OpenRouter 실패 → 무료 체인 폴백: {str(error)[:140]}")
        text, model = _llm(persona, prompt)

    out_path = ROUTINE_DIR / f"grok-{run_date}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    body = [f"# 해외 AI·테크 트렌드 {run_date} ({model})", "", text, "", "## 수집 원문"]
    body += [f"- [{it['source']}] {it['title']} — {it['link']}" for it in fresh]
    out_path.write_text("\n".join(body), encoding="utf-8")

    stamp = run_date
    for item in fresh:
        seen[item["key"]] = stamp
    old_cut = (now - timedelta(days=30)).date().isoformat()
    seen = {k: v for k, v in seen.items() if str(v) >= old_cut}
    _save_json(seen_path, seen)

    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
    return {"status": "done",
            "note": f"해외 AI·테크 RSS 신규 {len(fresh)}건 정리 — {first_line}",
            "link": "",
            "evidence": {"model": model, "new": len(fresh), "path": str(out_path),
                         "items": fresh[:15]}}


# ================================================================ ⑥ 뉴스 이슈 체크
NEWS_QUERIES = [
    ("등대지기", "기초연금 when:2d"),
    ("등대지기", "국민연금 제도 변경 when:2d"),
    ("등대지기", "기초생활수급 지원금 when:2d"),
    ("등대지기", "정부 지원금 신청 마감 when:2d"),
    ("등대지기", "당뇨 관리 when:2d"),
    ("등대지기", "치매 예방 when:2d"),
    ("등대지기", "어르신 건강검진 when:2d"),
    ("등대지기", "주택연금 상속 when:2d"),
    ("등대지기", "노후 연금 준비 when:2d"),
    ("등대지기", "K-방산 누리호 when:2d"),
    ("등대지기", "한국 세계 최초 when:2d"),
    ("벡터", "배달 수수료 when:2d"),
    ("벡터", "배달 라이더 when:2d"),
    ("벡터", "배달의민족 쿠팡이츠 when:2d"),
    ("벡터", "이륜차 안전 정책 when:2d"),
    ("벡터", "천룡인 when:2d"),
    ("벡터", "아파트 갑질 when:2d"),
    ("벡터", "배달원 출입 when:2d"),
    ("벡터", "화물엘리베이터 when:2d"),
    ("벡터", "아파트 배달 제한 when:2d"),
    ("벡터", "배달 라이더 수입 when:2d"),
    ("벡터", "라이더 산재보험 when:2d"),
    ("벡터", "오토바이 교통법 when:2d"),
]
NEWS_KEYWORDS = (
    # 등대지기 — 전국 공통 복지·제도
    "기초연금", "국민연금", "기초생활", "수급", "지원금", "복지", "건강보험", "통신비", "감면",
    "에너지바우처", "난방비", "장기요양", "의료비", "긴급복지", "연말정산", "종합소득세", "전기요금", "가스요금",
    # 등대지기 — 건강·경제·감성·국뽕 (2026-12-22 복원)
    "당뇨", "치매", "혈압", "건강검진", "예방접종", "골다공증", "낙상", "근감소증", "노인 건강", "어르신 건강",
    "주택연금", "상속", "증여", "연금", "퇴직연금", "세금", "양도세", "물가", "금리", "예금", "적금", "보이스피싱",
    "방산", "누리호", "우주항공", "항공우주", "원전", "세계 최초", "세계 1위", "국산",
    # 벡터 라이더 랩 — 3트랙(수익·생존 / 뉴스·이슈 / 공감·썰)
    "배달", "배민", "쿠팡이츠", "라이더", "이륜차", "오토바이", "수수료", "배달료", "단가", "교통안전", "도로", "산재", "플랫폼",
    "천룡인", "아파트 갑질", "배달원", "화물엘리베이터", "출입 제한", "출입제한", "갑질", "입주민", "관리사무소",
)


# ================================================================ ⑥-b 뉴스 주제 필터·트래픽 (2026-12-20, 모듈 1)
NEWS_TOPICS_FILE = "news_topics.json"
NEWS_TOPIC_DAYS = 7
NEWS_BLACKLIST_MAX = 30
NEWS_TOPIC_SIMILARITY = 0.55
NEWS_TOPIC_TOKEN_OVERLAP = 0.5
NEWS_MAX_PER_RUN_DEFAULT = 1
YT_DAILY_UNIT_CAP = 9000
YT_SEARCH_UNITS = 100
YT_LIST_UNITS = 1
_PUBLISHER_TAIL_RE = re.compile(r"\s[-–—|:]\s*[^-–—|:]{2,30}$")
_BRACKET_RE = re.compile(r"[\[\(（].*?[\]\)）]")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_NEWS_CH_RE = re.compile(r"\[(등대지기|등대|벡터[^\]]*)\]")
_OFFICIAL_LINK_RE = re.compile(r"https?://[^\s\"'<>]*(?:go\.kr|or\.kr|gov\.kr|\.gov(?:\b|/))", re.I)


def _norm_news_title(title: str) -> str:
    """제목 정규화 — 말줄임(…·...) 뒤 정리, 언론사 꼬리 제거, 괄호·구두점 제거, 소문자."""
    text = str(title or "").strip()
    text = text.split("…")[0].split("...")[0]
    text = _PUBLISHER_TAIL_RE.sub("", text)
    text = _BRACKET_RE.sub(" ", text)
    text = re.sub(r"[^가-힣A-Za-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _news_tokens(title: str) -> set:
    norm = _norm_news_title(title)
    return {t for t in _TOKEN_RE.findall(norm) if len(t) >= 2 and t not in ("대한", "위한", "관련")}


def _news_topic_similar(a: str, b: str) -> bool:
    """두 제목이 같은 사건인가 — 정규화 제목 유사도 ≥0.55 또는 토큰 겹침 ≥0.5."""
    na, nb = _norm_news_title(a), _norm_news_title(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = _news_tokens(a), _news_tokens(b)
    if ta and tb:
        overlap = len(ta & tb) / max(1, min(len(ta), len(tb)))
        if overlap >= NEWS_TOPIC_TOKEN_OVERLAP:
            return True
    import difflib
    return difflib.SequenceMatcher(None, na, nb).ratio() >= NEWS_TOPIC_SIMILARITY


def _load_news_topics(now: datetime) -> dict:
    """news_topics.json — 최근 7일 topics + 최근 30개 blacklist (오래된 것 정리)."""
    data = _load_json(ROUTINE_DIR / NEWS_TOPICS_FILE, {}) or {}
    if not isinstance(data, dict):
        data = {}
    topics = data.get("topics") if isinstance(data.get("topics"), list) else []
    blacklist = data.get("blacklist") if isinstance(data.get("blacklist"), list) else []
    old_cut = (now.date() - timedelta(days=NEWS_TOPIC_DAYS)).isoformat()
    topics = [t for t in topics if isinstance(t, dict) and str(t.get("date") or "") >= old_cut]
    blacklist = [str(x) for x in blacklist if str(x).strip()][-NEWS_BLACKLIST_MAX:]
    return {"version": 1, "topics": topics, "blacklist": blacklist}


def _save_news_topics(state: dict) -> None:
    topics = [t for t in (state.get("topics") or []) if isinstance(t, dict)][-200:]
    blacklist = [str(x) for x in (state.get("blacklist") or []) if str(x).strip()][-NEWS_BLACKLIST_MAX:]
    state["topics"], state["blacklist"] = topics, blacklist
    try:
        ROUTINE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    _save_json(ROUTINE_DIR / NEWS_TOPICS_FILE, {"version": 1, "topics": topics, "blacklist": blacklist})


def _news_duplicate(topic_state: dict, title: str, channel: str) -> dict | None:
    """최근 7일 주제 또는 블랙리스트와 같은 사건이면 그 항목, 아니면 None."""
    for t in topic_state.get("topics") or []:
        ch = str(t.get("channel") or "")
        if ch and ch not in (channel, "common"):
            continue
        if _news_topic_similar(title, str(t.get("title") or "")):
            return t
    for b in topic_state.get("blacklist") or []:
        if _news_topic_similar(title, b):
            return {"title": b, "blacklist": True}
    return None


def _news_record_topic(topic_state: dict, title: str, channel: str, status: str, run_date: str) -> None:
    """주제 기록 — 같은 주제가 이미 있으면 strikes 증가, 2회 연속 blocked 면 discarded + blacklist 등록."""
    title = str(title or "").strip()[:200]
    for t in topic_state.setdefault("topics", []):
        if t.get("channel") == channel and _news_topic_similar(title, str(t.get("title") or "")):
            if status == "blocked":
                t["strikes"] = int(t.get("strikes") or 0) + 1
                if t["strikes"] >= 2:
                    t["status"] = "discarded"
                    topic_state.setdefault("blacklist", []).append(str(t.get("title") or title)[:120])
            else:
                t["status"] = status
                t["date"] = run_date
            return
    topic_state["topics"].append({
        "channel": channel, "title": title, "norm": _norm_news_title(title)[:200],
        "tokens": sorted(_news_tokens(title))[:20], "date": run_date, "status": status,
        "strikes": 1 if status == "blocked" else 0,
    })
    if status in ("passed", "queued"):
        topic_state.setdefault("blacklist", []).append(title[:120])


def _parse_news_line(line: str) -> dict | None:
    """판독 한 줄 '[그룹] 제목 — 이유' → {channel, topic, reason}. 그룹 변형(벡터 라이더 랩·등대) 허용.
    2026-12-22 G-7: 모델이 '[그룹]' 머리말을 빼먹은 줄은 앞 번호를 떼고 제목 키워드로 채널을 보정한다."""
    line = re.sub(r"^\s*(?:[①-⑩]|\d+[.)]|[-*•])\s*", "", str(line or ""))
    m = _NEWS_CH_RE.search(line)
    parts = line.split("—", 1)
    if len(parts) < 2:
        parts = re.split(r"\s+[-–]\s+", line, 1)
        if len(parts) < 2:
            return None
    if m:
        ch = "lighthouse" if m.group(1).startswith("등대") else "vector"
        topic = parts[0].replace(m.group(0), "").strip()
    else:
        # '[그룹]' 머리말 누락 보정 — 제목 키워드로 채널 추정(한쪽에만 걸릴 때만)
        topic = parts[0].strip()
        _vec = any(k in topic for k in ("배달", "배민", "쿠팡이츠", "라이더", "이륜차", "오토바이", "배달료", "수수료", "천룡인", "아파트 갑질", "화물엘리베이터", "배달원"))
        _light = any(k in topic for k in ("연금", "복지", "수당", "수급", "지원금", "건강검진", "건강보험", "의료", "당뇨", "치매", "난방", "전기요금", "가스요금", "통신비", "상속", "정부", "어르신", "노인", "장기요양"))
        if _vec and not _light:
            ch = "vector"
        elif _light and not _vec:
            ch = "lighthouse"
        else:
            return None
    reason = parts[1].strip()
    if not topic:
        return None
    return {"channel": ch, "topic": topic[:200], "reason": reason[:200]}


def _yt_quota(now: datetime, units: int = 0, kind: str = "") -> dict:
    """YouTube Data API 하루 할당량 누계(worker/state/yt_quota.json · 상한 9000유닛)."""
    path = STATE_DIR / "yt_quota.json"
    today = now.date().isoformat()
    data = _load_json(path, {}) or {}
    if not isinstance(data, dict) or data.get("date") != today:
        data = {"date": today, "search": 0, "list": 0, "units": 0}
    if units:
        data["units"] = int(data.get("units") or 0) + int(units)
        key = "search" if kind == "search" else "list"
        data[key] = int(data.get(key) or 0) + 1
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        _save_json(path, data)
    data["remaining"] = max(0, YT_DAILY_UNIT_CAP - int(data.get("units") or 0))
    return data


# 2026-12-21: 등대지기 뉴스 공식 출처 확보 — Google 뉴스 링크 → 원문 기사 URL(batchexecute Fbv4je) → 공식 링크(go.kr/or.kr) 추출
GNEWS_RPC = ('[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             '"X","X",1,[1,1,1],1,1,null,0,0,null,0]')
GNEWS_HOST_BAD = ("mozilla.or.kr", "weather.go.kr")


def _official_link_in(text: str) -> str:
    """텍스트에서 정부·공공 공식 링크(go.kr·or.kr·gov.kr) 하나 추출(모질라 등 제외)."""
    for m in _OFFICIAL_LINK_RE.finditer(str(text or "")):
        url = m.group(0)
        if not any(bad in url for bad in GNEWS_HOST_BAD):
            return url
    return ""


def _decode_gnews_url(link: str, timeout: int = 15) -> str:
    """Google 뉴스 RSS 링크(news.google.com/rss/articles/…) → 실제 언론사 원문 URL. 실패 시 ''."""
    link = str(link or "")
    m = re.search(r"/articles/([^?#]+)", link)
    if not m or "news.google.com" not in link:
        return link if link.startswith("http") and "news.google.com" not in link else ""
    token = m.group(1)
    try:
        page = _http_get("https://news.google.com/rss/articles/" + token + "?hl=ko&gl=KR&ceid=KR:ko", timeout=timeout).decode("utf-8", "replace")
        elem = ""
        for tag in re.findall(r'<[^>]*data-n-a-sg="[^"]+"[^>]*>', page):
            if "data-n-a-ts=" in tag:
                elem = tag
                break
        sg = re.search(r'data-n-a-sg="([^"]+)"', elem)
        ts = re.search(r'data-n-a-ts="([^"]+)"', elem)
        if not (sg and ts):
            return ""
        inner = '["garturlreq",' + GNEWS_RPC + ',"' + token + '",' + ts.group(1) + ',"' + sg.group(1) + '"]'
        body = ("f.req=" + urllib.parse.quote(json.dumps([[["Fbv4je", inner]]]))).encode("utf-8")
        req = urllib.request.Request("https://news.google.com/_/DotsSplashUi/data/batchexecute", data=body,
                                     headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.startswith('[["wrb.fr"'):
                frame = json.loads(line)[0]
                if frame and len(frame) > 2 and frame[2]:
                    url = json.loads(frame[2])[1]
                    if isinstance(url, str) and url.startswith("http"):
                        return url
    except Exception as error:  # noqa: BLE001
        log("WARN", f"Google 뉴스 링크 해제 실패: {str(error)[:100]}")
    return ""


def _resolve_lighthouse_source(cand: dict) -> dict:
    """등대지기 후보 공식 출처 — 후보 링크에서 찾고, 없으면 구글 뉴스 링크를 풀어 원문 기사에서 공식 링크 추출."""
    blob = " ".join(str(cand.get(k) or "") for k in ("source_url", "link", "official_link"))
    official = _official_link_in(blob)
    article_url = ""
    if not official:
        article_url = _decode_gnews_url(str(cand.get("link") or ""))
        if article_url:
            try:
                html_text = _http_get(article_url, timeout=15).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                html_text = ""
            official = _official_link_in(html_text) if html_text else ""
    return {"official_source": official, "article_url": article_url}


def _news_publisher(title: str) -> str:
    """'제목 - 언론사' 꼬리에서 언론사명 추출(없으면 '')."""
    parts = re.split(r"\s[-–—|]\s", str(title or "").strip())
    return parts[-1].strip()[:40] if len(parts) > 1 else ""


def _news_traffic(db, cand: dict, conf: dict, now: datetime, mentions: int = 0) -> dict:
    """후보 1건 트래픽 점검.
    lighthouse: 공식 출처 링크(go.kr·or.kr·gov) 확인이 합격 조건.
    vector: YouTube 검색(같은 날 캐시 → 있으면 재사용, 일일 9000유닛 상한) 평균 조회수 ≥ min_views 또는 관련 기사 mentions ≥ alt_news_mentions."""
    ch = conf.get("key") or cand.get("channel") or ""
    rule = TOPIC_TRAFFIC.get(ch) or {}
    out = {"channel": ch, "source_url": cand.get("source_url") or "", "link": cand.get("link") or ""}
    if ch == "lighthouse" or rule.get("official_required"):
        src = _resolve_lighthouse_source(cand)
        official = src.get("official_source") or ""
        article_url = src.get("article_url") or ""
        title = str(cand.get("topic") or "")
        official_only = any(w in title for w in NEWS_OFFICIAL_ONLY_KEYWORDS)
        publisher = str(cand.get("source_name") or "").strip()
        pub_date = str(cand.get("published") or "")[:10] or now.date().isoformat()
        out.update({"official_source": official, "article_url": article_url})
        if official:
            out.update({"passed": True, "reason": "official_source_ok"})
        elif official_only:
            out.update({"passed": False, "reason": "official_source_missing"})
        elif article_url and publisher:
            out.update({"passed": True, "reason": "infographic_source_ok", "needs_infographic": True,
                        "source_name": publisher, "source_date": pub_date})
        else:
            out.update({"passed": False, "reason": "official_source_missing"})
        return out
    q = " ".join(_norm_news_title(cand.get("topic") or "").split()[:4]) or str(cand.get("topic") or "")[:30]
    cache_path = STATE_DIR / "yt_search_cache.json"
    cache = _load_json(cache_path, {}) or {}
    today = now.date().isoformat()
    cache = {k: v for k, v in cache.items() if isinstance(v, dict) and str(v.get("date") or "") == today}
    hit = cache.get(q)
    if hit:
        stats = hit.get("stats") or {}
    else:
        quota = _yt_quota(now)
        if int(quota.get("remaining") or 0) < YT_SEARCH_UNITS + 5:
            out.update({"passed": True, "reason": "quota_skip", "quota": quota.get("remaining")})
            return out
        try:
            key = _yt_key(db)
            after = (now - timedelta(days=int(rule.get("days_within") or 3))).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            data = _yt("search", {"part": "snippet", "type": "video", "q": q, "order": "viewCount",
                                  "publishedAfter": after, "relevanceLanguage": "ko", "maxResults": 5}, key)
            _yt_quota(now, YT_SEARCH_UNITS, "search")
            ids = [((i.get("id") or {}).get("videoId")) for i in (data.get("items") or [])]
            ids = [x for x in ids if x][:5]
            views, comments = [], []
            if ids:
                vids = _yt("videos", {"part": "statistics", "id": ",".join(ids)}, key)
                _yt_quota(now, YT_LIST_UNITS, "list")
                for v in vids.get("items") or []:
                    st = v.get("statistics") or {}
                    views.append(int(st.get("viewCount") or 0))
                    comments.append(int(st.get("commentCount") or 0))
            stats = {"top_views": max(views) if views else 0,
                     "avg_views": int(sum(views) / len(views)) if views else 0,
                     "avg_comments": int(sum(comments) / len(comments)) if comments else 0,
                     "count": len(views)}
            cache[q] = {"date": today, "stats": stats}
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            _save_json(cache_path, cache)
        except Exception as error:  # noqa: BLE001 - 트래픽 확인 실패는 차단하지 않는다
            out.update({"passed": True, "reason": "traffic_unavailable:" + str(error)[:80]})
            return out
    min_views = int(rule.get("min_views") or 1000)
    alt_mentions = int(rule.get("alt_news_mentions") or 3)
    ok = int(stats.get("avg_views") or 0) >= min_views or int(mentions or 0) >= alt_mentions
    out.update({"passed": bool(ok), "query": q, "stats": stats, "mentions": int(mentions or 0),
                "reason": ("traffic_ok" if ok else f"traffic_low(avg_views {stats.get('avg_views')} < {min_views}, mentions {mentions} < {alt_mentions})")})
    return out


NEWS_GROUP_CHANNEL = {"등대지기": "lighthouse", "벡터": "vector"}
NEWS_MAX_PER_CHANNEL = 5   # 2026-12-22 대표 지시 — "10건도 많아요 5건 씩"
NEWS_CUTOFF_MAX_HOURS = 12  # 2026-12-22 대표 지시 — 직전 회차 성공 이후 새 기사만(첫 실행·장시간 공백 시 기본 창 12시간)
# 2026-12-22 대표 확정 — 회차별 고정 시간 창(KST, 당일). 밀려 실행돼도 창이 겹치지 않아 중복 수집 0%.
#   news-0900: 01:00:00~08:59:59 / news-1300: 09:00:00~12:59:59 / news-1800: 13:00:00~19:59:59 (창 값은 12-22 확정 그대로)
#   2026-12-24 N2 — 슬롯 이름·시각을 09:00·13:00·18:00 으로 정합. 전환기 호환을 위해 옛 키(news-0915·news-2015)도 같은 창으로 남긴다.
NEWS_SLOT_WINDOWS = {
    "news-0900": ((1, 0, 0), (8, 59, 59)),
    "news-1800": ((13, 0, 0), (19, 59, 59)),
    "news-0915": ((1, 0, 0), (8, 59, 59)),
    "news-1300": ((9, 0, 0), (12, 59, 59)),
    "news-2015": ((13, 0, 0), (19, 59, 59)),
}


def _news_slot_window(slot_key: str, run_date: str) -> tuple[datetime, datetime] | None:
    """slot_key 가 고정 창 슬롯이면 run_date 당일(KST)의 (start_dt, end_dt) — 아니면 None."""
    spec = NEWS_SLOT_WINDOWS.get(str(slot_key or "").strip())
    if not spec:
        return None
    try:
        day = datetime.strptime(str(run_date or "")[:10], "%Y-%m-%d")
    except ValueError:
        return None
    (sh, sm, ss), (eh, em, es) = spec
    start_dt = day.replace(hour=sh, minute=sm, second=ss, microsecond=0, tzinfo=KST)
    end_dt = day.replace(hour=eh, minute=em, second=es, microsecond=0, tzinfo=KST)
    return start_dt, end_dt


def _news_last_run() -> datetime | None:
    """news_last_run.json 의 last_run_at(직전 회차 성공 시각) — 없거나 깨졌으면 None."""
    data = _load_json(ROUTINE_DIR / "news_last_run.json", {})
    raw = str(data.get("last_run_at") or "").strip() if isinstance(data, dict) else ""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _pick_news_balanced(candidates) -> list:
    """채널별 균형 선별 — 등대지기 최대 5건 + 벡터 최대 5건(총 최대 10건).
    2026-12-22: NEWS_QUERIES 순서 때문에 등대지기가 앞자리를 독식해 벡터가 0건 되던 문제 해결."""
    picked, counts = [], {}
    for it in candidates:
        ch = NEWS_GROUP_CHANNEL.get(it.get("group") or "", "")
        if not ch or counts.get(ch, 0) >= NEWS_MAX_PER_CHANNEL:
            continue
        picked.append(it)
        counts[ch] = counts.get(ch, 0) + 1
    return picked


NEWS_MARK_MAX_TOKENS = 2800
NEWS_ARTICLE_TEXT_MAX = 1400
NEWS_ARTICLE_FETCH_MAX = 6


def _news_handoff_enabled() -> bool:
    """뉴스 → 뮤즈 핸드오프 기능 스위치(기본 0). 1이 아니면 [MUSE_NEWS] 인계를 만들지 않는다."""
    return os.environ.get("NEWS_HANDOFF_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def _news_article_text(url: str, timeout: int = 15) -> str:
    """원문 기사 URL → 제목·요약(og:description)·본문 앞 NEWS_ARTICLE_TEXT_MAX자 텍스트(실패 시 '')."""
    url = str(url or "").strip()
    if not url.startswith("http"):
        return ""
    try:
        import html as _htmlmod
        raw = _http_get(url, timeout=timeout).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""

    def _meta(prop: str) -> str:
        for pat in (r"<meta[^>]+(?:property|name)\s*=\s*[\"']" + prop + r"[\"'][^>]+content\s*=\s*[\"']([^\"']+)",
                    r"<meta[^>]+content\s*=\s*[\"']([^\"']+)[\"'][^>]+(?:property|name)\s*=\s*[\"']" + prop + r"[\"']"):
            m = re.search(pat, raw, re.I)
            if m:
                return _htmlmod.unescape(m.group(1)).strip()
        return ""

    title = _meta("og:title")
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
        title = _htmlmod.unescape(m.group(1)).strip() if m else ""
    desc = _meta("og:description") or _meta("description")
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    body = _htmlmod.unescape(re.sub(r"<[^>]+>", " ", body))
    body = re.sub(r"\s+", " ", body).strip()
    parts = [t for t in (title, desc) if t]
    if body:
        parts.append(body[:NEWS_ARTICLE_TEXT_MAX])
    return " / ".join(parts)[:NEWS_ARTICLE_TEXT_MAX + 400]


_MARK_FENCE_RE = re.compile(r"```[ \t]*(?:json)?[ \t]*\r?\n?(.*?)```", re.S | re.I)
_MARK_FENCE_LINE_RE = re.compile(r"`{3,}[ \t]*(?:json)?", re.I)


def _strip_mark_fence(text: str) -> str:
    """마크다운 코드펜스(```json … ``` / ``` … ```) 제거 → 안쪽 텍스트. 펜스가 없으면 원문 그대로."""
    t = str(text or "").strip()
    if not t:
        return ""
    m = _MARK_FENCE_RE.search(t)
    if m:
        return (m.group(1) or "").strip()
    if t.startswith("```") or t.endswith("```"):
        return t.strip("`").strip()
    return t


def _balanced_json_object(text: str) -> str:
    """첫 '{'부터 문자열 안의 중괄호를 건너뛰며 짝이 맞는 '}'까지 잘라낸다(중첩·문자열 이스케이프 처리)."""
    t = str(text or "")
    start = t.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return t[start:i + 1]
        start = t.find("{", start + 1)
    return ""


def _loads_mark_json(raw: str):
    """관대 JSON 파싱 — strict=False(문자열 안 제어문자 허용) · 끝 쉼표 제거 · 뒤 잡문은 raw_decode."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    for cand in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            return json.loads(cand, strict=False)
        except ValueError:
            pass
        try:
            obj, _ = json.JSONDecoder(strict=False).raw_decode(cand)
            return obj
        except ValueError:
            pass
    return None


def _parse_mark_picks(text: str) -> list[dict]:
    """마크 판독 JSON({"picks":[…]}) → picks 목록. JSON 추출 실패 시 [] (호출부가 한 줄 파서로 폴백).

    2026-12-24 — 마크 응답이 ```json 코드펜스로 감싸이거나 안쪽에 줄바꿈/끝 쉼표가 섞여 json.loads 가
    깨지면 판독 0건이 되던 문제 대응: 펜스 제거 → 문자열 인식 중괄호 균형 추출 → 관대 파싱.
    """
    t = _strip_mark_fence(text)
    if not t:
        return []
    s, e = t.find("{"), t.rfind("}")
    obj = None
    for cand in (_balanced_json_object(t), (t[s:e + 1] if 0 <= s < e else ""), t):
        obj = _loads_mark_json(cand) if cand else None
        if isinstance(obj, dict):
            break
    picks = obj.get("picks") if isinstance(obj, dict) else None
    if not isinstance(picks, list):
        return []
    out = []
    for item in picks:
        if not isinstance(item, dict):
            continue
        ch = str(item.get("channel") or "").strip().lower()
        if ch in ("등대지기", "등대", "lighthouse"):
            ch = "lighthouse"
        elif ch in ("벡터", "벡터 라이더 랩", "vector"):
            ch = "vector"
        else:
            continue
        topic = str(item.get("topic") or "").strip()
        if not topic:
            continue
        src = item.get("source") if isinstance(item.get("source"), dict) else {}
        try:
            urgency = int(item.get("urgency") or 1)
        except (TypeError, ValueError):
            urgency = 1
        out.append({
            "channel": ch, "topic": topic[:200], "reason": str(item.get("reason") or "").strip()[:200],
            "keywords": [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()][:5],
            "facts": [str(k).strip() for k in (item.get("facts") or []) if str(k).strip()][:5],
            "urgency": urgency,
            "source": {"name": str(src.get("name") or "").strip()[:60], "date": str(src.get("date") or "").strip()[:10],
                       "time": str(src.get("time") or "").strip()[:5], "url": str(src.get("url") or "").strip()[:400],
                       "official_url": str(src.get("official_url") or "").strip()[:400],
                       "official_image_url": str(src.get("official_image_url") or "").strip()[:400]},
            "source_name": str(src.get("name") or "").strip()[:60],
            "source_url": str(src.get("url") or "").strip()[:400],
            "official_link": str(src.get("official_url") or "").strip()[:400],
            "official_image_url": str(src.get("official_image_url") or "").strip()[:400],
        })
    return out[:10]


def handle_news(ctx: dict) -> dict:
    """news-0900·1300·1800 — Google News RSS 로 당일 새 이슈 수집 → [2026-12-24 N3 마크 판독]
    타겟·메타·7일 중복 필터 → 판독(블랙리스트 30개·최근 7일 주제 주입) → 트래픽 확인 → 제작회의 → 1건 대기열 등록.
    2026-12-22: 고정 창 슬롯(news-0915/1300/2015)은 회차별 당일 KST 고정 시간 창의 기사만 수집.
    slot_key 가 없는 테스트·수동 호출만 max(now - 12h, last_run_at) 폴백."""
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    seen_path = ROUTINE_DIR / "news_seen.json"
    last_run_path = ROUTINE_DIR / "news_last_run.json"
    seen = _load_json(seen_path, {}) or {}
    topic_state = _load_news_topics(now)
    slot_window = _news_slot_window(ctx.get("slot_key") or "", run_date)
    base_cut = now - timedelta(hours=NEWS_CUTOFF_MAX_HOURS)
    last_run_at = _news_last_run()
    cutoff = max(base_cut, last_run_at) if last_run_at else base_cut
    fresh = {}
    for group, query in NEWS_QUERIES:
        url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query)
               + "&hl=ko&gl=KR&ceid=KR:ko")
        for item in _rss_items(url):
            title = item["title"]
            if len(title) < 12 or not item.get("link"):
                continue
            published = item.get("published")
            if slot_window:
                start_dt, end_dt = slot_window
                # 고정 창 슬롯: 해당 run_date 의 [start_dt, end_dt] 안의 기사만 통과(발행 시각 미상은 확인 불가로 제외)
                if published is None or published < start_dt or published > end_dt:
                    continue
            elif published and published < cutoff:
                continue
            if not any(kw in title for kw in NEWS_KEYWORDS):
                continue
            key = _hash(item["link"] or title)
            if key in seen or key in fresh:
                continue
            fresh[key] = {"key": key, "group": group, "title": title, "link": item["link"],
                          "source_url": item.get("source_url") or "",
                          "source_name": _news_publisher(title),
                          "published": published.isoformat() if published else ""}
    items = _pick_news_balanced(fresh.values())

    stamp = run_date

    if not items:
        return {"status": "skipped", "note": "새 뉴스 이슈 없음(중복 제외)", "link": "",
                "evidence": {"new": 0}}

    # ① 프로그램 1차 필터 — 타겟 제외어 · 메타 주제 · 최근 7일 중복
    group_channel = NEWS_GROUP_CHANNEL
    filtered, dropped, dropped_keys = [], [], []
    for it in items:
        ch = group_channel.get(it["group"], "")
        if not ch:
            continue
        title_l = it["title"].lower()
        ex = next((w for w in (NEWS_TARGET_FILTER.get(ch, {}).get("exclude") or []) if w.lower() in title_l), "")
        if ex:
            dropped.append({"title": it["title"][:80], "channel": ch, "reason": "target_exclude:" + ex})
            dropped_keys.append(it["key"])
            continue
        meta = next((w for w in QUALITY_META_KEYWORDS if w.lower() in title_l), "")
        if meta:
            dropped.append({"title": it["title"][:80], "channel": ch, "reason": "meta_topic:" + meta})
            dropped_keys.append(it["key"])
            continue
        if _news_duplicate(topic_state, it["title"], ch):
            dropped.append({"title": it["title"][:80], "channel": ch, "reason": "duplicate_7d"})
            dropped_keys.append(it["key"])
            continue
        filtered.append(it)
    items = _pick_news_balanced(filtered)

    # news_seen — 실제 판독에 올라간(items) 건 + 필터 제외(dropped) 건만 기록한다.
    # 컷에 걸려 이번 회차에 못 본 나머지 fresh 는 seen 에 남기지 않는다(수집 창이 겹치면 다시 후보).
    for key in [it["key"] for it in items] + dropped_keys:
        seen[key] = stamp
    old_cut = (now - timedelta(days=30)).date().isoformat()
    seen = {k: v for k, v in seen.items() if str(v) >= old_cut}
    _save_json(seen_path, seen)

    if not items:
        _save_news_topics(topic_state)
        if fresh:   # 다음 회차 수집 하한 — 이번 회차 성공 시각 이후 새로 올라온 기사만 가져온다.
            _save_json(last_run_path, {"last_run_at": now.isoformat()})
        return {"status": "skipped", "note": f"새 뉴스 이슈 없음(필터 뒤 0건 · 제외 {len(dropped)}건)", "link": "",
                "evidence": {"new": 0, "dropped": dropped[:12]}}

    # ② 판독 — 마크 전용 키·JSON 추천안(키워드·확인된 사실·출처) + 원문 요약 보강 + 최근 7일·블랙리스트·제외어 주입
    for _it in items[:NEWS_ARTICLE_FETCH_MAX]:
        try:
            _art_url = _decode_gnews_url(str(_it.get("link") or ""))
        except Exception:  # noqa: BLE001
            _art_url = ""
        if _art_url:
            _it["article_url"] = _art_url
            _it["article_text"] = _news_article_text(_art_url)

    def _cand_line(_i: int, _it: dict) -> str:
        line = f"{_i + 1}. [{_it['group']}] {_it['title']}"
        if _it.get("article_url"):
            line += f"\n   원문 URL: {_it['article_url']}"
        if _it.get("article_text"):
            line += f"\n   원문 요약: {str(_it['article_text'])[:NEWS_ARTICLE_TEXT_MAX]}"
        return line

    listing = "\n".join(_cand_line(i, it) for i, it in enumerate(items))
    recent_titles = [str(t.get("title") or "") for t in (topic_state.get("topics") or [])][-15:]
    blacklist = [str(x) for x in (topic_state.get("blacklist") or [])][-30:]
    persona = ("너는 Lab Studio '마크' — 뉴스 데스크 판독가다. 두 유튜브 채널의 소재로 쓸 만큼 '긴급·핵심'인 이슈만 고르고 "
               "핵심 키워드·확인된 사실·출처를 정리해 JSON 으로만 답한다. 기사에 없는 수치·추측은 절대 쓰지 않는다.")
    prompt = (
        "채널: ① 등대지기(lighthouse)(40~70대 시니어 — ① 건강(당뇨·치매 등) ② 경제(연금·상속 등) ③ 감성(인생 이야기) ④ 국뽕(한국 성과·자긍심: K-방산·누리호 등) ⑤ 전국 공통 복지·제도) "
        "② 벡터 라이더 랩(vector)(배달 라이더 — A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈 / C. 공감·썰)\n"
        "· 타겟 제외(이런 제목은 고르지 말 것) — 등대지기: " + ", ".join(NEWS_TARGET_FILTER["lighthouse"]["exclude"])
        + " / 벡터: " + ", ".join(NEWS_TARGET_FILTER["vector"]["exclude"]) + "\n"
        "· 등대지기 제외: 특정 시·군·구·읍면동 한정 모집·공고·지원(지자체 공고문)·지역 지원금은 고르지 말 것. 전국 제도라도 특정 지자체에서만 먼저 시행하는 지역 시범사업은 중앙부처·공공기관 공식 보도자료가 동반된 경우에만 허용. "
        "단순한 내용(물 마셔라·날씨 등)·해법 없는 우울한 주제·젊은 층 주제·의료 진단·치료 지시·투자 추천도 고르지 말 것. 경제 주제는 시니어 눈높이의 쉬운 생활 단어로 풀어 쓸 수 있어야 한다.\n"
        "· 메타 주제(채널 성장·구독자·유튜버·수익화 운영 등)는 즉시 탈락(DROP).\n"
        + ("· 최근 7일 다룬 주제(같은 사건은 다시 고르지 말 것): " + " / ".join(recent_titles) + "\n" if recent_titles else "")
        + ("· 이미 다룬/폐기한 주제(최근 30개, 다시 고르지 말 것): " + " / ".join(blacklist) + "\n" if blacklist else "")
        + f"오늘 수집한 뉴스 제목·원문 요약:\n{listing}\n\n"
        "이 중 당일 새로 뜬 파급력 큰 것을 채널별로 골라 **JSON 객체 하나만** 출력해라(앞뒤 설명·코드펜스 밖 문장 금지). 형식:\n"
        '{"picks":[{"channel":"lighthouse|vector","topic":"주제 한 줄","keywords":["키워드","키워드","키워드"],"facts":["확인된 사실 1","확인된 사실 2","확인된 사실 3"],"reason":"추천 이유 한 줄","urgency":1,"source":{"name":"언론사·기관명","date":"YYYY-MM-DD","time":"HH:MM","url":"기사 원문 URL","official_url":"공식 기관·정부·협회 페이지 링크(확인 못 하면 빈 문자열)","official_image_url":"공식 이미지 직접 주소(확인될 때만, 없으면 빈 문자열)"}}]}\n'
        "· 채널당 최대 5건, 긴급한 순. 쓸 만한 것이 없으면 {\"picks\":[]} 만 출력.\n"
        "· facts 는 원문 요약에 있는 사실만. 기사에 없는 수치·날짜·금액·추측 금지.\n"
        "· 등대지기 복지·정책 소재면 facts 에 대상·신청 기간·마감·금액을 반드시 포함.\n"
        "· source.url 은 원문 기사 URL, source.official_url 은 공식 기관·정부·협회 페이지 링크, official_image_url 은 판독으로 확인될 때만.\n"
    )
    # 2026-12-23: 채널별 최신 활성 지침(topic)을 판독 프롬프트 끝에 덧붙임 — 없으면 프롬프트 원문 그대로
    try:
        from mw_channel_guidance import hint as _cg_hint
        _lh_hint = _cg_hint(db, "lighthouse", ("topic",))
        _vt_hint = _cg_hint(db, "vector", ("topic",))
        if _lh_hint:
            prompt += "\n· 등대지기 채널 지침: " + _lh_hint
        if _vt_hint:
            prompt += "\n· 벡터 채널 지침: " + _vt_hint
    except Exception as error:  # noqa: BLE001
        log("WARN", f"뉴스 판독 지침 주입 실패: {str(error)[:120]}")
    mark_text, model, mark_key = "", "", gemini_key("mark")
    try:
        mark_text, model = _llm(persona, prompt, key=mark_key, max_tokens=NEWS_MARK_MAX_TOKENS)
    except Exception as error:  # noqa: BLE001 - 판독 실패해도 수집 기록은 남긴다
        mark_text = ""
        if mark_key:   # 마크 전용 키가 한도(429)면 예비 AI(공용 Gemini 키 → Groq)로 판독
            try:
                mark_text, model = _llm(persona, prompt, max_tokens=NEWS_MARK_MAX_TOKENS)
            except Exception as error2:  # noqa: BLE001
                log("WARN", f"뉴스 긴급 판독 실패(예비 AI): {str(error2)[:160]}")
        else:
            log("WARN", f"뉴스 긴급 판독 실패: {str(error)[:160]}")
    parsed, urgent_lines = _parse_mark_picks(mark_text), []
    if not parsed and mark_text and "NONE" not in mark_text.upper():
        # JSON 추출 실패 → 기존 한 줄 형식 폴백 → 그래도 실패면 NONE
        for line in mark_text.splitlines():
            line = line.strip()
            if line and "NONE" not in line.upper() and "{" not in line and "}" not in line \
                    and not _MARK_FENCE_LINE_RE.fullmatch(line):
                urgent_lines.append(line[:200])
        urgent_lines = urgent_lines[:5]
        parsed = [p for p in (_parse_news_line(x) for x in urgent_lines) if p]
    if parsed:
        urgent_lines = [f"[{'등대지기' if p['channel'] == 'lighthouse' else '벡터 라이더 랩'}] {p['topic']} — {p.get('reason', '')}"
                        for p in parsed][:5]

    urgent_lines = urgent_lines[:5]
    parsed = [p for p in (_parse_news_line(x) for x in urgent_lines) if p]

    # ③ 트래픽 확인 + 1건 선정 — 판독 1순위 → 제작회의 blocked 면 차순위 1건(회차 최대 2건 시도, 선정 1건)
    from mw_a1_meeting import run_production_meeting
    try:
        from mw_settings import get_setting
        max_per_run = max(1, int(get_setting(db, "news.max_per_run", NEWS_MAX_PER_RUN_DEFAULT) or 1))
        enabled_map = get_setting(db, "news.channels", None)
    except Exception:  # noqa: BLE001
        max_per_run, enabled_map = NEWS_MAX_PER_RUN_DEFAULT, None
    if isinstance(enabled_map, dict):
        parsed = [p for p in parsed if enabled_map.get(p["channel"], True)]
    selected, meeting_results, offered = None, [], {}
    for cand in parsed:
        ch = cand["channel"]
        if int(offered.get(ch) or 0) >= 2:   # 채널별 최대 2건 시도 — 한 채널이 막혀도 반대 채널 후보를 시도한다
            continue
        offered[ch] = int(offered.get(ch) or 0) + 1
        conf = get_channel(ch)          # B1: 전체 채널 설정(타겟·image.queries 포함)
        mentions = sum(1 for it in fresh.values() if _news_topic_similar(it["title"], cand["topic"]))
        traffic = _news_traffic(db, cand, conf, now, mentions=mentions)
        cand["traffic"] = traffic
        if not traffic.get("passed", True):
            meeting_results.append({"channel": ch, "topic": cand["topic"][:120], "result": "skipped",
                                    "reasons": [traffic.get("reason") or "traffic_low"]})
            _news_record_topic(topic_state, cand["topic"], ch, "blocked", run_date)
            continue
        _msrc = cand.get("source") if isinstance(cand.get("source"), dict) else {}
        job = {"channel": ch, "channel_name": conf["name"], "topic": cand["topic"], "memo": cand["reason"],
               "link": traffic.get("official_source") or traffic.get("article_url") or cand.get("source_url") or cand.get("link") or "",
               "news_issue": True, "source": "news",
               "news_infographic": bool(traffic.get("needs_infographic")),
               "news_source_name": traffic.get("source_name") or cand.get("source_name") or _msrc.get("name") or "",
               "news_source_date": traffic.get("source_date") or _msrc.get("date") or "",
               "article_url": traffic.get("article_url") or cand.get("source_url") or _msrc.get("url") or "",
               "news_keywords": cand.get("keywords") or [], "news_facts": cand.get("facts") or []}
        try:
            res = run_production_meeting(db, job, conf, now.date())
        except Exception as error:  # noqa: BLE001
            log("WARN", f"뉴스 제작회의 실패: {str(error)[:120]}")
            continue
        meeting_results.append({"channel": ch, "topic": cand["topic"][:120], "result": res.get("result"),
                                "reasons": (res.get("reasons") or [])[:3]})
        if res.get("result") == "pass":
            _art_summary = ""
            for _it in fresh.values():
                if _it.get("article_text") and _news_topic_similar(_it["title"], cand["topic"]):
                    _art_summary = str(_it.get("article_text") or "")
                    break
            if not _art_summary:
                _art_summary = " / ".join(cand.get("facts") or [])[:1500]
            selected = {"channel": ch, "conf": conf, "topic": cand["topic"], "reason": cand["reason"],
                        "link": job["link"], "traffic": traffic, "keywords": cand.get("keywords") or [],
                        "facts": cand.get("facts") or [], "article_summary": _art_summary[:1500],
                        "source": {"name": _msrc.get("name") or job.get("news_source_name") or "",
                                   "date": _msrc.get("date") or job.get("news_source_date") or run_date,
                                   "time": _msrc.get("time") or "",
                                   "url": _msrc.get("url") or job.get("article_url") or "",
                                   "official_url": _msrc.get("official_url") or traffic.get("official_source") or "",
                                   "official_image_url": _msrc.get("official_image_url") or ""},
                        "meeting": res}
            break
        _news_record_topic(topic_state, cand["topic"], ch, "blocked", run_date)

    # ④ 폴백 주제 서버 자체 제작 폐지(v4 확정) — 판독 후보 0건이면 그 회차는 skipped 로 마감한다.
    used_fallback = ""
    passed = 0
    handoff_task_id = ""

    if selected and max_per_run >= 1:
        conf = selected["conf"]
        if not _news_handoff_enabled():
            used_fallback = "flag_off"   # 기능 스위치 OFF(기본) — [MUSE_NEWS] 없이 조용히 종료(알림 0)
        else:
            ch_name = conf["name"]
            title = f"[뮤즈 뉴스] {ch_name} — {selected['topic']}"
            dup = db.q(
                "select 1 from public.tasks where assignee='모아' and status in ('pending','in_progress') "
                "and description like '%[MUSE_NEWS]%' and title = " + lit(title) + " limit 1")
            if isinstance(dup, list) and dup:
                used_fallback = "handoff_dup"   # 같은 채널·주제 인계가 이미 대기 중
            else:
                handoff = {
                    "slot_key": str(ctx.get("slot_key") or ""),
                    "run_date": run_date,
                    "channel": selected["channel"],
                    "channel_name": ch_name,
                    "topic": selected["topic"],
                    "keywords": selected.get("keywords") or [],
                    "facts": selected.get("facts") or [],
                    "article_summary": str(selected.get("article_summary") or "")[:1500],
                    "source": selected.get("source") or {},
                    "reason": str(selected.get("reason") or "")[:200],
                    "deadline_at": "notion_row_sent_at+60",
                    "template_version": 4,
                    "meeting": selected.get("meeting") or {},
                }
                try:
                    rows = db.q(
                        "insert into public.tasks (title, description, status, assignee, created_by) values ("
                        + lit(title) + ", " + lit("[MUSE_NEWS]\n" + json.dumps(handoff, ensure_ascii=False)) + ", 'pending', '모아', "
                        "(select representative_user_id from app_private.settings where singleton=true)) returning id::text as id")
                    handoff_task_id = str((rows or [{}])[0].get("id") or "") if isinstance(rows, list) else ""
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"뮤즈 뉴스 인계 태스크 생성 실패: {str(error)[:160]}")
                    handoff_task_id = ""
                if handoff_task_id:
                    handoff["task_id"] = handoff_task_id
                    try:
                        db.q("update public.tasks set description = "
                             + lit("[MUSE_NEWS]\n" + json.dumps(handoff, ensure_ascii=False))
                             + " where id = " + lit(handoff_task_id) + "::uuid")
                    except Exception as error:  # noqa: BLE001
                        log("WARN", f"뮤즈 뉴스 인계 JSON 갱신 실패: {str(error)[:160]}")
                    passed += 1
                    _news_record_topic(topic_state, selected["topic"], selected["channel"], "queued", run_date)
                else:
                    used_fallback = "handoff_error"
    _save_news_topics(topic_state)

    blocked = sum(1 for r in meeting_results if r.get("result") == "blocked")
    try:
        if used_fallback == "flag_off":
            pass   # 스위치 OFF — 조용히 종료(알림 0 · 기록만)
        elif passed:
            insert_reply(db, "ruda",
                         f"📰 [뉴스 이슈] {selected['conf']['name']} — {selected['topic'][:60]} → 뮤즈 인계"
                         f" (제작회의 통과 · 60분 마감) · 차단 {blocked}건", None)
        else:
            tail = f" — 선정: {selected['topic'][:60]}" if selected else ""
            fb = f" · 인계 {used_fallback}" if used_fallback else ""
            insert_reply(db, "ruda",
                         f"📰 [뉴스 이슈] 등대지기·벡터 후보 — " + " / ".join(urgent_lines)[:300] +
                         f"  (뮤즈 인계 0건 · 차단 {blocked}건{tail}{fb})", None)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"뉴스 알림 저장 실패: {str(error)[:120]}")
    if fresh:   # 다음 회차 수집 하한 — 이번 회차 성공 시각 이후 새로 올라온 기사만 가져온다.
        _save_json(last_run_path, {"last_run_at": now.isoformat()})
    note = (f"신규 후보 {len(fresh)}건 · 필터 제외 {len(dropped)}건 · 판독 {len(urgent_lines)}건 — "
            + " / ".join(urgent_lines)[:300])
    if used_fallback == "flag_off":
        note = (note + " · flag_off — 뉴스 핸드오프 스위치 꺼짐(NEWS_HANDOFF_ENABLED=0) — 건너뜀")[:1500]
    elif not passed:
        note = (note + " · 뮤즈 인계 0건 — 건너뜀")[:1500]
    return {"status": "done" if passed else "skipped", "note": note, "link": "",
            "evidence": {"new": len(fresh), "dropped": dropped[:12], "urgent": urgent_lines,
                         "meeting": meeting_results, "selected": (selected or {}).get("topic", ""),
                         "fallback": used_fallback, "model": model, "items": items,
                         "handoff_task_id": handoff_task_id}}


# ================================================================ ⑦ 유튜브 노하우 탐사
# YouTube search.list 는 긴 질의어 + publishedAfter 조합이면 결과를 0개로 돌려준다(실측 2026-12-18).
# 짧은 핵심어 2개 군으로 검색한다.
SCOUT_GROUPS = {
    2: ("화요일 — 채널 운영·영상 제작", ["유튜브 쇼츠 알고리즘", "유튜브 편집 노하우"]),
    4: ("목요일 — 쿠팡·알리 소싱·SNS 제휴 전환", ["쿠팡 소싱", "스레드 쿠팡 파트너스"]),
    6: ("토요일 — AI 자동화·커머스 실전", ["FFmpeg 자동화", "쿠팡 셀러 정산"]),
}
SCOUT_FUNNEL_RE = re.compile(r"단톡방|무료\s*상담|1:1\s*코칭|VOD|고액\s*강의")


def handle_scout(ctx: dict) -> dict:
    """scout-1430 — 화·목·토 키워드군으로 YouTube 를 검색(14일)하고 상위 1~2편을 Gemini 로 요약한다."""
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    weekday = now.isoweekday()
    if weekday not in SCOUT_GROUPS:
        return {"status": "done", "note": "오늘은 탐사 요일 아님(화·목·토)", "link": "", "evidence": {}}
    label, queries = SCOUT_GROUPS[weekday]
    key = _yt_key(db)
    seen_path = ROUTINE_DIR / "scout_seen.json"
    seen = _load_json(seen_path, {}) or {}
    after = (now - timedelta(days=14)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    candidates = {}
    for query in queries:
        try:
            data = _yt("search", {"part": "snippet", "type": "video", "q": query, "order": "viewCount",
                                  "publishedAfter": after, "relevanceLanguage": "ko", "maxResults": 8}, key)
        except Exception as error:  # noqa: BLE001 - 검색 하나 실패해도 계속
            log("WARN", f"유튜브 탐사 검색 실패 '{query}': {str(error)[:120]}")
            continue
        for item in data.get("items", []):
            vid = (item.get("id") or {}).get("videoId")
            snippet = item.get("snippet") or {}
            title = snippet.get("title") or ""
            if not vid or vid in seen or vid in candidates:
                continue
            if SCOUT_FUNNEL_RE.search(title):
                continue
            candidates[vid] = {"id": vid, "title": title, "channel": snippet.get("channelTitle") or "",
                               "description": (snippet.get("description") or "")[:400],
                               "query": query}

    for vid in list(candidates)[:20]:
        seen[vid] = run_date

    stats = []
    if candidates:
        ids = list(candidates)[:20]
        data = _yt("videos", {"part": "statistics,contentDetails", "id": ",".join(ids)}, key)
        for v in data.get("items", []):
            c = candidates.get(v.get("id"))
            if not c:
                continue
            st = v.get("statistics") or {}
            c["views"] = int(st.get("viewCount") or 0)
            c["comments"] = int(st.get("commentCount") or 0)
            c["duration_sec"] = _yt_duration_seconds((v.get("contentDetails") or {}).get("duration") or "")
            stats.append(c)
    stats.sort(key=lambda x: -x.get("views", 0))

    old_cut = (now - timedelta(days=60)).date().isoformat()
    seen = {k: v for k, v in seen.items() if str(v) >= old_cut}
    _save_json(seen_path, seen)

    if not stats:
        return {"status": "done", "note": f"{label} — 최근 14일 신규 후보 없음(중복 제외)", "link": "",
                "evidence": {"group": label, "queries": queries, "new": 0}}

    top = stats[:2]
    listing = "\n\n".join(
        f"[영상 {i + 1}] {v['title']}\n채널: {v['channel']} · 조회수 {v.get('views', 0):,} · 길이 {v.get('duration_sec', 0)}초\n"
        f"https://youtu.be/{v['id']}\n설명: {v.get('description', '')[:300]}"
        for i, v in enumerate(top))
    persona = ("너는 유튜브 실전 노하우 분석가다. 0원 도구 우선 원칙을 지키고, 확인된 정보만 쓴다. "
               "고액 강의·단톡방 영업 퍼널은 평가하지 않는다.")
    prompt = (
        f"{listing}\n\n"
        "각 영상에 대해 ① 지금 우리 환경(무료 도구)에서 바로 적용할 노하우 ② 비용이 들더라도 향후 도입할 가치(비용 대비 효율) "
        "③ 우리 6채널·쇼츠 제작에 적용할 포인트 1줄 — 각 2~3줄로 정리. 전체 1200자 이내."
    )
    text, model = _llm(persona, prompt)

    out_path = SCOUT_DIR / f"scout-{run_date}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    body = [f"# 유튜브 노하우 탐사 {run_date} — {label} ({model})", "", text, "", "## 후보"]
    for v in stats[:10]:
        body.append(f"- [{v.get('views', 0):,}회] {v['title']} — https://youtu.be/{v['id']} ({v['channel']})")
    out_path.write_text("\n".join(body), encoding="utf-8")

    first = top[0]
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
    return {"status": "done",
            "note": (f"{label} — 신규 후보 {len(stats)}편 중 상위 {len(top)}편 분석: "
                     f"'{first['title'][:40]}' ({first.get('views', 0):,}회) — {first_line}"),
            "link": "",
            "evidence": {"group": label, "queries": queries, "model": model, "path": str(out_path),
                         "picked": [{"id": v["id"], "title": v["title"], "views": v.get("views", 0)}
                                    for v in top],
                         "candidates": len(stats)}}


# ================================================================ A1 영상 사전제작 (2026-12-18)
def handle_produce(ctx: dict) -> dict:
    """W1 슬롯(긴급 편성 `schedule_emergency` 또는 계획 슬롯) 1건 → [제작회의 게이트(2026-12-19)]
    → 대본 → TTS·FFmpeg → 마크(GEMINI_API_KEY) 1차 시청각 검수 → mp4_reviews pending(대표 승인 대기).
    제작회의 기준 미달이면 렌더 전 차단(status 'skipped' + evidence.gate)한다.
    러너가 반환 evidence(mp4_review_id·video_url·mark_overall) 를 schedule_runs 에 그대로 남긴다."""
    from mw_a1_producer import run_production
    return run_production(ctx["db"], ctx["slot"], ctx["slot_key"], ctx["run_date"])


# ================================================================ ⑧ 홍보팀 SNS·댓글 자동화 (#057d42d9 · 2026-12-19)
def handle_promo(ctx: dict) -> dict:
    """promo-1000 / promo-1600 — 홍보팀 SNS 초안 생성 + 채널별 자체 허브 링크 HTTP 점검 + sns_logs 기록.

    외부 SNS 자동 게시는 하지 않는다(초안까지만 · 게시는 루다/대표 확인 후).
    evidence 에 미답변 유튜브 댓글 카운트(mw_youtube.channel_unanswered_counts)도 함께 남긴다.
    2026-12-19 확정 공개 시간표 연동 — run_promo 가 슬롯으로 채널을 고른다
    (promo-1000 → comma 10:00 공개 / promo-1600 → commafinds 16:00 공개 · worker/mw_publish.py).
    """
    from mw_sns import run_promo
    res = run_promo(ctx["db"], ctx["slot_key"], ctx["run_date"])  # 채널은 슬롯으로 결정(mw_publish)
    try:
        from mw_youtube import channel_unanswered_counts
        res.setdefault("evidence", {})["unanswered_comments"] = channel_unanswered_counts(ctx["db"])
    except Exception as error:  # noqa: BLE001 - 댓글 집계 실패가 홍보 루틴을 막지 않는다
        log("WARN", f"홍보 루틴 — 미답변 댓글 집계 실패: {str(error)[:140]}")
    return res


# ================================================================ ⑩ 등대·벡터 상품 쇼츠 (23:00 트랙 · 2026-12-19 #58085·#58097)
def handle_shop23(ctx: dict) -> dict:
    """shop23-produce-1030 — 등대·벡터 상품 쇼츠 대기열([쇼핑쇼츠] tasks) 1건을 A1 파이프라인으로 제작.

    publish_track='shop23' → 대표님 승인(mp4_reviews pending → approved) 뒤
    mw_a1_followup → mw_upload.upload_review 가 매일 23:00 의 가장 이른 빈 슬롯(하루 1편)을 publishAt 으로 예약한다.
    """
    from mw_a1_producer import run_shop23_production
    return run_shop23_production(ctx["db"], ctx["slot"], ctx["slot_key"], ctx["run_date"])


# ================================================================ ⑨ 사전 소싱 루프
def _ensure_top5_shortage_task(db, now) -> dict:
    """채널별 합격 상품이 SOURCING_TOP_N(5)개 미만이면 모아 보충 태스크 1건(채널별) 등록 — 2026-12-21 채널 합계 기준."""
    from mw_cabinet import cabinet_mode
    if cabinet_mode():
        return {}
    from mw_channel_config import SOURCING_TOP_N
    from mw_sourcing_agent import categories_from_settings, top5_pool
    out = {}
    cats_map = categories_from_settings(db)
    today = now.date().isoformat()
    who = ", (select representative_user_id from app_private.settings where singleton))"
    marker = "[SOURCING_" + "TASK] "
    prefix = "[" + "소싱 보완] "
    top_n = int(SOURCING_TOP_N)
    for ch in ("comma", "commafinds"):
        cats = list(cats_map.get(ch) or [])
        if not cats:
            continue
        pool = top5_pool(db, ch, limit=200) or []
        total = len(pool)
        out[ch] = {"total": total, "need": max(0, top_n - total)}
        if total >= top_n:
            continue
        need = top_n - total
        title = (prefix + CHANNEL_NAMES.get(ch, ch) + " TOP" + str(top_n) + " 부족 — 합격 " + str(total) + "/" + str(top_n) + "건")[:180]
        exists = db.q("select 1 from public.tasks where status in ('pending','in_progress') and title = " + lit(title))
        if isinstance(exists, list) and exists:
            continue
        desc = ("채널 합격 상품 풀 보충: " + CHANNEL_NAMES.get(ch, ch) + " " + str(total) + "/" + str(top_n) + "\n"
                + "합격 기준: validate_product 통과(full)·active·카테고리 제한 없음(트렌드·조회수 우선)·실물 이미지 2장 이상·specs·selling_points·cautions·원가·배송비·배송 소요일·원산지·아이템스카우트 등급 보통 이상.\n"
                + marker + json.dumps({"channel": ch, "need": need, "categories": cats,
                                       "plan_b_allowed": True, "source": "top5-shortage", "date": today}, ensure_ascii=False))
        try:
            db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                 + lit(title) + ", " + lit(desc) + ", 'pending', '모아'" + who)
        except Exception as error:
            log("WARN", "TOP5 보충 태스크 등록 실패: " + str(error)[:120])
    return out


def handle_pre_source(ctx: dict) -> dict:
    """pre-source-2100 — 내일 01:00 쇼핑 4편(comma 2 + commafinds 2) 사전 소싱↔제작회의 핑퐁(최대 3R)."""
    from mw_cabinet import cabinet_mode
    if cabinet_mode():
        return {"status": "done", "note": "캐비넷 전환 완료 — 사전 소싱 비활성(변경 없음)", "link": "",
                "evidence": {"disabled": True, "cabinet_mode": True}}
    db, now = ctx["db"], ctx["now"]
    targets = {"comma": 2, "commafinds": 2}
    approved = {ch: [] for ch in targets}
    top5_counts = _ensure_top5_shortage_task(db, now)
    rejected, round_log = set(), [{"round": 0, "top5_counts": top5_counts}]
    rounds = 1
    for rounds in range(1, 4):
        for ch in targets:
            need = targets[ch] - len(approved[ch])
            if need <= 0:
                continue
            seen = rejected | {r["id"] for items in approved.values() for r in items}
            for row in _pre_source_candidates(db, ch, seen, need):
                result = _pre_source_meeting(db, now, ch, row)
                if result.get("result") == "pass":
                    approved[ch].append(row)
                else:
                    rejected.add(row["id"])
                round_log.append({"round": rounds, "channel": ch, "id": row["id"],
                                  "result": result.get("result"), "reasons": (result.get("reasons") or [])[:3]})
        if all(len(approved[c]) >= targets[c] for c in targets):
            break
    return _pre_source_finish(db, targets, approved, rejected, round_log, rounds)


def _pre_source_candidates(db, ch: str, rejected: set, need: int) -> list:
    """합격 후보 — 설정 카테고리별 TOP5(최신 updated_at DESC·slug) 안에서만, 당일 탈락(rejected) id 제외, 최신순 need건."""
    from mw_channel_config import SOURCING_TOP_N
    from mw_sourcing_agent import categories_from_settings
    cats = list((categories_from_settings(db).get(ch) or []))
    excl = ", ".join(lit(x) for x in sorted(rejected)) or "''"
    try:
        from mw_channel_config import SOURCING_CATEGORY_FREE
        _free = bool(SOURCING_CATEGORY_FREE)
    except Exception:
        _free = False
    cat_filter = "" if (_free or not cats) else (" and cp.category in (" + ", ".join(lit(c) for c in cats) + ")")
    rows = db.q(
        "select * from (select cp.*, row_number() over (partition by cp.category order by cp.updated_at desc nulls last, cp.slug) rn "
        "from public.commerce_products cp where cp.channel = " + lit(ch) +
        " and cp.active = true and cp.detail_status = 'full' and cp.id::text not in (" + excl + ")" +
        " and cp.cost is not null and cp.cost > 0"
        " and jsonb_array_length(coalesce(cp.images,'[]'::jsonb)) >= 2"
        " and coalesce(cp.shipping_fee, -1) >= 0 and coalesce(cp.shipping_days,'') <> ''"
        " and coalesce(cp.origin,'') <> ''" + cat_filter + ") x where rn <= " + str(int(SOURCING_TOP_N)) +
        " order by updated_at desc nulls last, slug limit " + str(int(need)))
    return rows if isinstance(rows, list) else []


def _pre_source_meeting(db, now, ch: str, row: dict) -> dict:
    """후보 1건 → run_production_meeting. 이미지 절대경로·product_info 구성."""
    from mw_a1_meeting import run_production_meeting
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    imgs = [os.path.join(root, str(x).replace("/", os.sep)) for x in (row.get("images") or []) if str(x).strip()]
    job = {"channel": ch, "channel_name": CHANNELS[ch]["name"], "topic": row.get("title") or "",
           "title": row.get("title") or "", "memo": str(row.get("subtitle") or ""),
           "link": str(row.get("affiliate_url") or ""),
           "images": [{"src": p, "kind": "product"} for p in imgs],
           "product_info": {"specs": row.get("specs"), "selling_points": row.get("selling_points"),
                            "cautions": row.get("cautions"), "shipping_fee": row.get("shipping_fee"),
                            "delivery_days": row.get("shipping_days"), "origin": row.get("origin"),
                            "cost": row.get("cost")}}
    try:
        return run_production_meeting(db, job, get_channel(ch), now.date())
    except Exception as error:  # noqa: BLE001
        return {"result": "blocked", "reasons": ["제작회의 오류: " + str(error)[:160]]}


def _pre_source_finish(db, targets: dict, approved: dict, rejected: set, round_log: list, rounds: int) -> dict:
    from mw_cabinet import cabinet_mode
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ins = "insert into public.tasks (title, description, status, assignee, created_by) values ("
    who = ", (select representative_user_id from app_private.settings where singleton))"
    queued = []
    for ch, items in approved.items():
        for row in items:
            # 2026-12-22: 빈칸·면책 표기 잔재 제거 — 사입 필수값이 비어 있으면 대기열 등록을 건너뛴다
            if not (str(row.get("title") or "").strip() and str(row.get("shipping_days") or "").strip()
                    and str(row.get("origin") or "").strip() and row.get("cost")):
                log("WARN", "사전 소싱 대기열 건너뜀 — 사입 필수값 누락: " + str(row.get("slug") or row.get("id")))
                continue
            imgs = [os.path.join(root, str(x).replace("/", os.sep)) for x in (row.get("images") or []) if str(x).strip()]
            fee = row.get("shipping_fee")
            j = lambda v: json.dumps(v, ensure_ascii=False)
            meta = [("상품", str(row.get("title") or "") + " (자체 허브 slug: " + str(row.get("slug") or "") + ")"),
                    ("제휴", str(row.get("affiliate_platform") or "") + " · " + str(row.get("affiliate_url") or "")),
                    ("상품 이미지", ", ".join(imgs)), ("상세 스펙", j(row.get("specs"))),
                    ("핵심 소구점", j(row.get("selling_points"))), ("주의사항·단점", j(row.get("cautions"))),
                    ("배송비", ("무료" if fee in (None, 0, "", "0") else str(fee) + "원") + " · 배송 소요일: " + str(row.get("shipping_days") or "")),
                    ("원산지", str(row.get("origin") or "")),
                    ("원가", (str(row.get("cost")) + "원") if row.get("cost") else ""),
                    ("가격", str(row.get("price")) + "원")]
            desc = "[쇼핑 2채널 사전 소싱 합격 — " + CHANNELS[ch]["name"] + "]\n" + "\n".join(k + ": " + v for k, v in meta)
            title = "[영상제작] " + CHANNELS[ch]["name"] + " — " + str(row.get("title") or "")[:80]
            db.q(ins + lit(title) + ", " + lit(desc) + ", 'pending', '루다'" + who)
            queued.append(row["id"])
    total = sum(len(v) for v in approved.values())
    parts = [CHANNELS[c]["name"] + " " + str(len(approved[c])) + "/" + str(targets[c]) for c in targets]
    sourcing_task_id = None
    if total < 4:
        parts.append("미달 " + str(4 - total) + "건")
    if total < 4 and not cabinet_mode():
        try:
            short_channels = [c for c in targets if len(approved[c]) < targets[c]]
            slugs = [r.get("slug") for c in targets for r in approved[c] if r.get("slug")]
            sourcing_task = db.q(ins + lit("[소싱 보완] 쇼핑 2채널 사전 소싱 미달 " + str(4 - total) + "건") + ", " + 
                lit("21:00 사전 소싱 합격 " + str(total) + "건: " + ", ".join(parts) + 
                " · commerce_products full 상품의 실물 이미지 2장 이상·specs·selling_points·cautions·원가·배송비·배송 소요일·원산지/인증을 보완해 주세요." + 
                "\n[SOURCING_TASK] " + json.dumps({
                    "channel": short_channels,
                    "need": 4 - total,
                    "slugs": slugs,
                    "plan_b_allowed": True,
                    "source": "pre-source-2100"
                }, ensure_ascii=False)) + ", 'pending', '모아'" + who + " returning id")
            sourcing_task_id = sourcing_task[0]["id"] if isinstance(sourcing_task, list) and sourcing_task else None
        except Exception as e:  # noqa: BLE001
            log("WARN", "사전 소싱 보완 태스크 실패: " + str(e)[:120])
        try:
            insert_reply(db, "ruda", "⚠️ [사전 소싱] 내일 01:00 쇼핑 준비 미달 — " + ", ".join(parts) + ". 모아에게 [소싱 보완] 지시를 등록했습니다.", None)
        except Exception as e:  # noqa: BLE001
            log("WARN", "사전 소싱 알림 실패: " + str(e)[:120])
    return {"status": "done", "note": "내일 01:00 쇼핑 준비: " + ", ".join(parts), "link": "",
            "evidence": {"approved": {c: [r["id"] for r in v] for c, v in approved.items()}, "queued_tasks": queued,
                         "rejected_today": sorted(rejected), "rounds": rounds, "log": round_log[-12:],
                         "sourcing_task_id": sourcing_task_id}}


def handle_mini_night(ctx: dict) -> dict:
    """mini-night-2230 — 22:30 심야 볼륨 40% 자동 전환(내부 자동 경로 · 사람의 수동 명령 잠금과 별개)."""
    from mw_mini_speaker import apply_night_volume
    ok, text = apply_night_volume()
    if not ok:
        raise RuntimeError(text)
    return {"status": "done", "note": text, "link": "",
            "evidence": {"night_volume": 40, "detail": text}}


# ================================================================ ⑫ 캐비넷 입고·만료 1회 점검 (2026-12-23 v2)
def handle_cabinet_check(ctx: dict) -> dict:
    """cabinet-check-0930 — 하루 1회 캐비넷 입고·만료 점검(만료 스윕 → 재고 집계 → 0건만 최대 1회 알림)."""
    from mw_cabinet import cabinet_mode, expire_stale, stock_counts
    db, now, run_date = ctx["db"], ctx["now"], str(ctx["run_date"])[:10]
    slot_key = str(ctx.get("slot_key") or "cabinet-check-0930")
    if not cabinet_mode():
        return {"status": "skipped", "note": "캐비넷 모드 꺼짐 — 입고·만료 점검 건너뜀", "link": "",
                "evidence": {"cabinet_mode": False}}
    # 이전 시도에서 이미 알림을 보냈는지(schedule_runs.evidence.alerted) — 재시도 중복 발송 방지
    prev = {}
    try:
        _rows = db.q("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                     "select coalesce(evidence, '{}'::jsonb) as evidence from public.schedule_runs "
                     f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1 limit 1) x")
        _data = _rows[0].get("rows") if isinstance(_rows, list) and _rows else []
        if isinstance(_data, str):
            _data = json.loads(_data)
        prev = ((_data or [{}])[0].get("evidence") or {}) if _data else {}
        if not isinstance(prev, dict):
            prev = {}
    except Exception as error:  # noqa: BLE001 — 이전 기록 조회 실패가 점검을 막지 않는다
        log("WARN", f"cabinet_check 이전 기록 조회 실패: {str(error)[:140]}")
        prev = {}
    already_alerted = prev.get("alerted") is True

    sweep = expire_stale(today=run_date)
    stock = stock_counts(today=run_date)
    chs = stock["channels"]
    names = {"comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
    shortage = [ch for ch in ("comma", "commafinds") if not (chs[ch]["usable"] > 0)]
    no_date = {ch: int(chs[ch].get("no_date") or 0) for ch in ("comma", "commafinds")}
    no_date_total = sum(no_date.values())
    checked_at = (now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)).isoformat(timespec="seconds")
    note = (f"국내 {names['comma']} {chs['comma']['usable']}건 · 직구 {names['commafinds']} "
            f"{chs['commafinds']['usable']}건 · 만료 정리 {sweep['expired_count']}건")
    if no_date_total:
        note += f" · 유효기간 빈 대기 {no_date_total}건"

    alerted = already_alerted             # 실제 insert_reply 저장에 성공한 경우에만 True
    alert_failed = False
    if shortage and not already_alerted:  # 국내 또는 직구 0건일 때만 · 최대 1회 — 정상이면 침묵
        alert = ("⚠️ [캐비넷 재고 부족] 오늘 점검 — " +
                 " · ".join(f"{names[ch]} {chs[ch]['usable']}건" for ch in ("comma", "commafinds")) +
                 f". 0건인 채널({', '.join(names[ch] for ch in shortage)})은 오늘 만들 상품이 없습니다. "
                 "뮤즈 입고(매일 08:00)를 확인해 주세요.")
        if no_date_total:
            alert += f" 유효기간이 비어 있는 대기 상품 {no_date_total}건도 확인이 필요합니다."
        try:
            insert_reply(db, "ruda", alert, None)
            alerted = True
        except Exception as error:  # noqa: BLE001 — 저장 실패는 재시도로 이어 간다(유실 방지)
            alert_failed = True
            log("WARN", f"캐비넷 재고 부족 알림 저장 실패: {str(error)[:140]}")

    payload = {"date": run_date, "checked_at": checked_at,
               "comma": chs["comma"]["usable"], "commafinds": chs["commafinds"]["usable"],
               "comma_ready": chs["comma"]["ready"], "commafinds_ready": chs["commafinds"]["ready"],
               "duplicate": chs["comma"]["duplicate"] + chs["commafinds"]["duplicate"],
               "no_date": no_date_total, "expired": sweep["expired_count"],
               "shortage": shortage, "alert": alerted, "note": note}
    try:
        db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
             "'cabinet.stock', " + lit(json.dumps(payload, ensure_ascii=False)) + "::jsonb, now(), 'cabinet_check') "
             "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")
    except Exception as error:  # noqa: BLE001 — 기록 실패가 점검을 막지 않는다
        log("WARN", f"cabinet.stock 저장 실패: {str(error)[:140]}")

    evidence = {"date": run_date, "checked_at": checked_at,
                "stock": {"comma": chs["comma"]["usable"], "commafinds": chs["commafinds"]["usable"]},
                "ready": {"comma": chs["comma"]["ready"], "commafinds": chs["commafinds"]["ready"]},
                "no_date": no_date, "no_date_total": no_date_total,
                "query_rows": {"expire": sweep.get("queried", 0),
                               "comma": chs["comma"].get("queried", 0),
                               "commafinds": chs["commafinds"].get("queried", 0)},
                "expired": sweep["expired"], "expired_count": sweep["expired_count"],
                "sweep_errors": sweep["errors"], "shortage": shortage, "alerted": alerted}
    partial_note = ""
    fail_cause = ""
    if sweep["errors"]:
        partial_note += f" · 만료 정리 실패 {len(sweep['errors'])}건(재시도)"
        fail_cause = "cabinet_expire_partial"
    if alert_failed:
        partial_note += " · 재고 부족 알림 저장 실패(재시도)"
        fail_cause = fail_cause or "cabinet_alert_failed"
    if fail_cause:
        evidence["failure_class"] = "transient"
        evidence["fail_cause"] = fail_cause
        return {"status": "partial", "note": note + partial_note, "link": "", "evidence": evidence}
    evidence["failure_class"] = ""
    evidence["fail_cause"] = ""
    return {"status": "done", "note": note, "link": "", "evidence": evidence}

# ================================================================ 등록표
HANDLERS = {
    "ledger": handle_ledger,
    "dashboard": handle_dashboard,
    "partner": handle_partner,
    "traffic_ideas": handle_traffic_ideas,
    "traffic_report": handle_traffic_report,
    "grok": handle_grok,
    "news": handle_news,
    "scout": handle_scout,
    "produce": handle_produce,
    "promo": handle_promo,
    "pre_source": handle_pre_source,
    "shop23": handle_shop23,
    "mini_night": handle_mini_night,
    "cabinet_check": handle_cabinet_check,
}
