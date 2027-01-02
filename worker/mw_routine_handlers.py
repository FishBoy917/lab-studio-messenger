# -*- coding: utf-8 -*-
"""mw_routine_handlers.py — 공통 루틴 러너(mw_routines.py)가 부르는 루틴별 작은 핸들러.

핸들러 계약
  f(ctx) -> {"status": "done"|"partial", "note": str, "link": str, "evidence": dict}
  ctx = {"db": DB, "slot_key": str, "slot": dict, "run_date": "YYYY-MM-DD", "now": datetime(KST)}
실패는 예외를 던진다 → 러너가 retry(5분×최대 3) → failed + 메신저 경고로 처리한다.

이관 대상(피클 scheduled-actions → 집 서버) 7종 / 12 슬롯
  ① night-ledger-0400               → handle_ledger       새벽 영상 정리·기록 (YouTube Data API 실측·판정)
  ② dash-0900 · dash-1400 · dash-2000 → handle_dashboard  관제실 대시보드 자료 갱신 (스냅샷·eval_summary)
  ③ partner-2045                     → handle_partner      (2026-12-25 IP) 인포크 폐기 — 슬롯 비활성 · 부르면 skipped 반환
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
import random
import re
import subprocess
import sys
import time
import urllib.error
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


def _gemini_with_finish(model: str, persona: str, prompt: str, key: str | None = None,
                        max_tokens: int | None = None) -> tuple[str, str]:
    """mw_gemini.call_gemini 와 같은 요청 + 응답 finishReason 반환 — 뉴스 판독 0건 사유 로그용."""
    import mw_gemini as _GM
    use_key = (key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    if not use_key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={use_key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.55, "maxOutputTokens": int(max_tokens or 1200)},
    }
    data = _GM.http_json(url, payload, {}, timeout=25, retries=2, retry_429=False, retry_delay=0.5)
    try:
        cand = data["candidates"][0]
        text = "".join(part.get("text", "") for part in cand["content"]["parts"])
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini 빈 응답")
    return text.strip(), str(cand.get("finishReason") or "")


_LLM_META: dict = {}   # 마지막 _llm 호출의 finishReason·모델·원문 길이 (판독 0건 사유 로그용)


def _llm(persona: str, prompt: str, key: str | None = None, max_tokens: int | None = None) -> tuple[str, str]:
    """Gemini 모델 순차 → Groq 폴백. (본문, 모델 라벨). key=역할별 Gemini 키(마크 판독 등), max_tokens=출력 상한."""
    errors = []
    _LLM_META.clear()
    for model in GEMINI_MODELS:
        try:
            text, finish = _gemini_with_finish(model, persona, prompt, key=key, max_tokens=max_tokens)
            _LLM_META.update({"finish": finish, "model": f"gemini:{model}", "chars": len(text)})
            return text, f"gemini:{model}"
        except Exception as error:  # noqa: BLE001
            errors.append(f"{model}: {str(error)[:80]}")
    try:
        label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
        text = call_groq(persona, prompt)
        if text and text.strip():
            _LLM_META.update({"finish": "", "model": f"groq:{label}", "chars": len(text.strip())})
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


# 2026-12-25 NR — Google 뉴스 RSS 429(요청 과다) 방지: 요청 간격 + 429 1회 재시도.
#   12-25 09:01 실측: 29개 쿼리를 간격 없이 16초에 보내 11개가 429 · 간격을 2.5초 이상 벌린 29개는 429 0(전부 성공).
RSS_MIN_GAP_S = 1.8       # 연속 RSS 요청 최소 간격(초)
RSS_JITTER_S = 0.8        # 간격에 더하는 무작위 흔들림(초)
RSS_429_SLEEP_S = 4.0     # HTTP 429 를 받았을 때 1회 재시도 전 대기(초)
_RSS_PACE_STATE = {"last": 0.0}


def _rss_pace() -> None:
    """연속 RSS 요청 사이를 RSS_MIN_GAP_S(+무작위 흔들림) 이상 벌린다 — 429 완화."""
    wait = RSS_MIN_GAP_S + random.uniform(0, RSS_JITTER_S) - (time.time() - _RSS_PACE_STATE["last"])
    if wait > 0:
        time.sleep(wait)
    _RSS_PACE_STATE["last"] = time.time()


def _rss_fetch(url: str, timeout: int = 20) -> bytes:
    """Google 뉴스 GET 요청 1건 — 간격을 벌리고, HTTP 429 면 한 번만 쉬었다 다시 받는다."""
    error = None
    for attempt in range(2):
        _rss_pace()
        try:
            return _http_get(url, timeout=timeout)
        except urllib.error.HTTPError as err:
            error = err
            if err.code == 429 and attempt == 0:
                time.sleep(RSS_429_SLEEP_S + random.uniform(0, 1.0))
                continue
            break
        except Exception as err:  # noqa: BLE001
            error = err
            break
    raise error


def _rss_post(req: urllib.request.Request, timeout: int = 15) -> bytes:
    """Google 뉴스 POST 요청 1건 — 간격을 벌리고, HTTP 429 면 한 번만 쉬었다 다시 받는다."""
    error = None
    for attempt in range(2):
        _rss_pace()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            error = err
            if err.code == 429 and attempt == 0:
                time.sleep(RSS_429_SLEEP_S + random.uniform(0, 1.0))
                continue
            break
        except Exception as err:  # noqa: BLE001
            error = err
            break
    raise error


def _rss_items(url: str, timeout: int = 20) -> list[dict]:
    """RSS/Atom → [{title, link, published(datetime KST|None), summary}] (실패 시 빈 목록).
    2026-12-25 NR — 요청 간격(_rss_pace) + 429 1회 재시도(_rss_fetch)."""
    try:
        raw = _rss_fetch(url, timeout=timeout)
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
    """night-ledger-0400 — 6채널 2026년 공개 영상을 YouTube Data API 로 재고 D+3·퇴출 기준 미만을 판정한다.
    
    - 퇴출 영상 비공개 전환 (설정 ledger.auto_private 가 False 면 전환하지 않고 후보만 기록)
    - video_ledger 테이블에 기록
    - 퇴출 건수 1건 이상일 때만 회의·보고서 생성
    - 2026-12-29 GL-5: 퇴출 기준 조회수·자동 비공개를 관제실 설정(lab_settings ledger.evict_min_views · ledger.auto_private)에서 읽는다 — 없으면 300·True
    """
    db, now, run_date = ctx["db"], ctx["now"], ctx["run_date"]
    # 2026-12-29 GL-5: 하드코딩 300·자동 비공개를 설정값으로 — 없음·이상값이면 기존 기본값(300·True)
    try:
        from mw_settings import get_setting
        _raw_min_views = get_setting(db, "ledger.evict_min_views", 300)
        _raw_auto_private = get_setting(db, "ledger.auto_private", True)
    except Exception as _set_err:  # noqa: BLE001 — 설정 조회 실패는 기본값으로 계속
        _raw_min_views, _raw_auto_private = 300, True
        log("WARN", f"퇴출 설정 조회 실패 — 기본값 사용: {str(_set_err)[:120]}")
    try:
        evict_min_views = int(_raw_min_views)
    except (TypeError, ValueError):
        evict_min_views = 300
    if evict_min_views <= 0:
        evict_min_views = 300
    if isinstance(_raw_auto_private, str):
        auto_private = _raw_auto_private.strip().lower() not in ("0", "false", "no", "off", "")
    elif _raw_auto_private is None:
        auto_private = True
    else:
        auto_private = bool(_raw_auto_private)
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
                dur_sec = _yt_duration_seconds(details.get("duration") or "")
                is_long = dur_sec > 180          # 2026-12-25 NY(B): 롱폼(L) — 3분 초과(유튜브 자동 롱폼 분류·sync_youtube_traffic 180초와 같은 기준)
                if is_long:
                    # 마크 필수 조건: 04:00 퇴출 룰(D+3 & 최소 조회수 미만)을 롱폼에 그대로 쓰면 3일 만에 비공개된다
                    #   → 롱폼은 D+14(336시간) & 최소 조회수(evict_min_views) 미만일 때만 퇴출 후보(그 전에는 watch)
                    if age_hours >= 336:
                        verdict = "evict" if views < evict_min_views else "survive"
                    else:
                        verdict = "watch"
                elif age_hours >= 72:
                    verdict = "evict" if views < evict_min_views else "survive"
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
                    "duration_sec": dur_sec,
                    "format": "longform" if is_long else "shorts",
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
                elif fviews >= evict_min_views:
                    rec["error"] = "skip_views_" + str(fviews)
                elif not pub or (now - pub).total_seconds() / 3600.0 < (336.0 if v.get("format") == "longform" else 72.0):
                    rec["error"] = "skip_age"
                elif not auto_private:                      # 2026-12-29 GL-5: 자동 비공개 설정 꺼짐 → 전환 없이 후보만 기록
                    rec["error"] = "skip_auto_private_off"
                else:
                    _yt_set_private(v["id"], token, st)
                    rec["ok"] = True
                    rec["views"] = fviews
            except Exception as error:  # noqa: BLE001
                rec["error"] = str(error)[:200]
            evicted.append(rec)
            try:
                reason = (("d14_under300_longform" if v.get("format") == "longform" else "d3_under300") if rec["ok"]
                          else (rec["error"] or "failed")[:120])
                db.q("insert into public.video_ledger (video_id, channel, title, views, published_at, evicted_at, reason, format) values ("
                     + lit(v["id"]) + ", " + lit(v["channel_key"]) + ", " + lit(v["title"][:200]) + ", "
                     + str(int(v["views"])) + ", " + lit(v["published_iso"]) + "::timestamptz, "
                     + (lit(now.isoformat()) + "::timestamptz" if rec["ok"] else "null") + ", " + lit(reason) + ", "
                     + lit(v.get("format") or "shorts") + ") "
                     "on conflict (video_id) do update set views = excluded.views, "
                     "evicted_at = coalesce(excluded.evicted_at, public.video_ledger.evicted_at), reason = excluded.reason, "
                     "format = excluded.format")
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
                         f"🧹 [새벽 영상 정리] D+3(72시간) 경과·{evict_min_views}회 미만 퇴출 후보 {len(evict)}편 → 비공개 전환 {len(evicted_ok)}·실패 {len(evicted_fail)}"
                         + ("" if auto_private else " (자동 비공개 꺼짐 — 후보만 기록)")
                         + f" — {names}. "
                         f"회의·리포트: worker/routines/ledger-report-{run_date}.md", None)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"새벽 정리 알림 저장 실패: {str(error)[:120]}")
    
    note += " · 서버 자동 범위: 측정·판정·기록"

    return {
        "status": "done", "note": note, "link": "",
        "evidence": {
            "total": len(videos), "evict": evict[:20], "survive": len(survive), "watch": len(watch),
            "min_views": evict_min_views, "auto_private": auto_private,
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

    line_next = "유튜브 조회·구독자 10분 자동 갱신 · 전단지 집계 10분 자동 갱신 · 알리 제휴 수익은 주문 자동 집계 · 상품 수는 자체 허브(활성 상품) 기준 자동 집계"

    eval_lines = [{"kind": "up", "text": line_up},
                  {"kind": "warn", "text": line_warn},
                  {"kind": "next", "text": line_next}]
    eval_json = json.dumps({"lines": eval_lines}, ensure_ascii=False)
    db.q(f"update public.traffic_snapshots set payload = jsonb_set(payload, '{{eval_summary}}', "
         f"{lit(eval_json)}::jsonb) where id = {lit(snaps[0]['id'])}::uuid")

    # 2026-12-26 TOP4 — ③ 알리 제휴 실적 자동 동기화(주문 조회 → 최신 스냅샷 partners.aliexpress 교체).
    # 실패해도 예외를 삼키고 기존 값 유지 — 대시보드·스냅샷 수집은 그대로 진행한다.
    try:
        from mw_partner_stats import sync_aliexpress
        ali_sync = sync_aliexpress(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"알리 제휴 동기화 건너뜀 — 기존 값 유지: {str(error)[:160]}")
        ali_sync = {"ok": False, "reason": type(error).__name__, "kept_previous": True}

    # 2026-12-29 FC-3 — ⑤ 전단지 제휴 성과 동기화(인사이트 D+1/3/7 · 허브 델타 · 스냅샷 partners.flyer · A/B 사본).
    # 실패해도 예외를 삼키고 기존 값 유지 — 대시보드·스냅샷 수집은 그대로 진행한다.
    try:
        from mw_flyer_stats import sync_flyer, brief_line as flyer_brief_line
        flyer_sync = sync_flyer(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"전단지 제휴 성과 동기화 건너뜀 — 기존 값 유지: {str(error)[:160]}")
        flyer_sync = {"ok": False, "reason": type(error).__name__}

    iot = db.q("select updated_at::text as updated_at from public.iot_snapshots order by updated_at desc limit 1")
    iot_at = _ts_kst((iot[0].get("updated_at") if isinstance(iot, list) and iot else "") or "")
    iot_age = int((now - iot_at).total_seconds() / 60) if iot_at else None
    counts = db.q("select max(updated_at)::text as updated_at, count(*) as products "
                  "from public.commerce_products where active")
    cc_at = _ts_kst((counts[0].get("updated_at") if isinstance(counts, list) and counts else "") or "")
    cc_products = int((counts[0].get("products") if isinstance(counts, list) and counts else 0) or 0)

    note = (f"스냅샷 {captured.strftime('%H:%M')} 기준 {len(per)}채널 추적 {total:,}회 · 구독 {subs}명 · "
            f"IoT {'-' if iot_age is None else str(iot_age) + '분 전'} · "
            f"제휴 상품 {cc_products}개({cc_at.strftime('%m-%d %H:%M') if cc_at else '-'} 갱신)")
    if iot_age is not None and iot_age > 15:
        note += " · ⚠ IoT 스냅샷 지연"
    if ali_sync.get("ok"):
        _ali = ali_sync.get("aliexpress") or {}
        note += f" · 알리 자동 ${float(_ali.get('est_usd') or 0):.2f}({int(_ali.get('orders') or 0)}건)"
    else:
        note += " · 알리 자동 갱신 실패(기존 값 유지)"
    _flyer_line = flyer_brief_line(flyer_sync.get("snapshot") or {}) if flyer_sync.get("ok") else ""
    if _flyer_line:
        note += " · " + _flyer_line

    return {
        "status": "done", "note": note, "link": "",
        "evidence": {"snapshot_id": snaps[0]["id"], "captured_at": captured.isoformat(timespec="seconds"),
                     "tracked_total": total, "subs": subs, "channels": per,
                     "eval_lines": eval_lines, "triggered_collect": triggered,
                     "iot_age_min": iot_age, "channel_counts_products": cc_products,
                     "channel_counts_at": cc_at.isoformat(timespec="seconds") if cc_at else "",
                     "ali_sync": {"ok": bool(ali_sync.get("ok")), "reason": ali_sync.get("reason", ""),
                                  "aliexpress": ali_sync.get("aliexpress") or {},
                                  "snapshot_id": ali_sync.get("snapshot_id", ""),
                                  "pages": ali_sync.get("pages", 0)},
                     "flyer_sync": {"ok": bool(flyer_sync.get("ok")), "reason": flyer_sync.get("reason", ""),
                                    "warnings": flyer_sync.get("warnings") or [],
                                    "snapshot": flyer_sync.get("snapshot") or {},
                                    "snapshot_write": flyer_sync.get("snapshot_write") or {},
                                    "threads": len(flyer_sync.get("threads") or []),
                                    "hub_events": len(flyer_sync.get("hub_events") or []),
                                    "ab": flyer_sync.get("ab") or {}}},
    }


# ================================================================ ③ 제휴 상품 수 (2026-12-25 IP — 인포크 폐기로 중지)
def handle_partner(ctx: dict) -> dict:
    """partner-2045 — 2026-12-25 IP: 인포크(life.market) 페이지 스크랩 폐기로 슬롯 비활성(schedule_plan.enabled=false).
    부르면 아무것도 하지 않고 skipped 를 돌려준다 — 등록 상품 수는 자체 허브(commerce_products 활성) 기준으로
    get_channel_counts() 가 자동 집계한다. SNS 누적 게시 수는 scripts/sync_partner_counts.py 의
    --instagram / --threads / --youtube-community 인자로 수동 갱신한다."""
    return {"status": "skipped", "note": "인포크 폐기(2026-12-25 IP) — partner-2045 비활성 · 등록 상품 수는 자체 허브 기준 자동 집계",
            "link": "", "evidence": {"skipped": "inpock_removed"}}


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
            "유튜브 6채널(쉼표의자리·쉼표 직구템·벡터 라이더 랩·등대지기·오늘의 한 장·눈깜빡) 트래픽 상승을 위해 "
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
    """report-2055 — 오늘 traffic_snapshots 첫/마지막 비교 + channel_counts(SNS)·commerce_products(상품) 로 트래픽 보고 자료를 남긴다."""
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
    sns = {c["platform"]: int(c.get("count") or 0) for c in counts
           if c.get("platform") in ("instagram", "threads", "youtube_community")}
    # 2026-12-25 IP — 등록 상품 수는 자체 허브(commerce_products 활성) 기준 자동 집계 (인포크 페이지 스크랩 폐기)
    hub_rows = db.q("select affiliate_platform as platform, count(*)::int as count "
                    "from public.commerce_products where active group by affiliate_platform")
    hub_rows = hub_rows if isinstance(hub_rows, list) else []
    products = {c["platform"]: int(c.get("count") or 0) for c in hub_rows
                if c.get("platform") in ("coupang", "aliexpress")}
    last_eval = (last_payload.get("eval_summary") or {})

    report = {
        "date": run_date, "generated_at": now.isoformat(timespec="seconds"),
        "snapshots": len(rows),
        "first_captured": rows[0].get("captured_at"), "last_captured": rows[-1].get("captured_at"),
        "first_total": first_total, "last_total": last_total, "delta": last_total - first_total,
        "subs": subs, "channels": per,
        "products": products, "products_total": sum(products.values()),
        "sns": sns, "eval_summary": last_eval,
        "manual": ["쿠팡 파트너스·알리 어필리에이트 관리자 수치(클릭·수익)는 서버 로그인 불가 — 수동 확인"],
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
    ("등대지기", "전기요금 가스요금 감면 when:2d"),
    ("등대지기", "통신비 감면 when:2d"),
    ("등대지기", "건강보험료 의료비 지원 when:2d"),
    ("등대지기", "주택연금 상속 when:2d"),
    ("등대지기", "상속세 증여세 when:2d"),
    ("등대지기", "노후 연금 준비 when:2d"),
    ("등대지기", "연말정산 종합소득세 when:2d"),
    ("등대지기", "에너지바우처 난방비 when:2d"),
    ("등대지기", "노인 일자리 when:2d"),
    ("등대지기", "복지주택 공공임대 when:2d"),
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
    # 2027-01-01 VK — 벡터 세무 축 추가(대표님 16:49 지시: 세금·원천징수·소득세·프리랜서)
    ("벡터", "배달 라이더 세금 when:2d"),
    ("벡터", "배달 라이더 원천징수 when:2d"),
    ("벡터", "배달 라이더 소득세 when:2d"),
    ("벡터", "프리랜서 원천징수 when:2d"),
    # 2027-01-02 ZC — 벡터 장비·용품 축 추가(대표님 2027-01-02 확정 · 마크·뮤즈 합의: 오토바이 장비 소재 최우선 · 뉴스 슬롯 대체 아님)
    ("벡터", "오토바이 헬멧 when:7d"),
    ("벡터", "오토바이 방한 when:7d"),
    ("벡터", "이륜차 블랙박스 when:7d"),
    ("벡터", "오토바이 거치대 when:7d"),
    # 2026-12-24 N3 — 오늘의 한 장(gakkeum): 등대·벡터 제외 일반 생활·경제·트렌드 뉴스
    # 2026-12-26 NB — 오늘의 한 장: 전국민 생활·제도·일반 시사·경제·건강 뉴스(산재 처리·식단·건강 포함)
    ("오늘의 한 장", "생활경제 when:2d"),
    ("오늘의 한 장", "생활 정보 when:2d"),
    ("오늘의 한 장", "물가 인상 when:2d"),
    ("오늘의 한 장", "대중교통 요금 when:2d"),
    ("오늘의 한 장", "소비자 트렌드 when:2d"),
    ("오늘의 한 장", "겨울 생활 소식 when:2d"),
    ("오늘의 한 장", "건강 식단 관리 when:2d"),
    ("오늘의 한 장", "산재 제도 when:2d"),
    ("오늘의 한 장", "노동 제도 시행 when:2d"),
    ("오늘의 한 장", "내년부터 달라지는 제도 when:2d"),
    # 2026-12-30 ND-5 — 대표님 관심 축(일반인 = 소득세·비과세·연말정산 같은 지갑 개편)
    ("오늘의 한 장", "소득세 비과세 when:2d"),
    ("오늘의 한 장", "연말정산 when:2d"),
]
NEWS_KEYWORDS = (
    # 등대지기 — 40~70대 시니어 복지·지원금·연금·생활 경제·세금/공과금 전용 (2026-12-26 NB)
    "기초연금", "국민연금", "기초생활", "수급", "지원금", "복지", "건강보험", "통신비", "감면",
    "에너지바우처", "난방비", "장기요양", "의료비", "긴급복지", "연말정산", "종합소득세", "전기요금", "가스요금",
    "주택연금", "상속", "증여", "연금", "퇴직연금", "세금", "양도세", "재산세", "자동차세", "공과금", "환급", "물가", "금리", "예금", "적금", "보이스피싱", "노인일자리", "노인 일자리", "시니어 일자리", "복지주택", "공공임대",
    # 벡터 라이더 랩 — 배달 플랫폼·라이더 직결 이슈만(일반 노동·제도 제외 · 2026-12-26 NB)
    "배달", "배민", "배달의민족", "쿠팡이츠", "요기요", "배달앱", "라이더", "이륜차", "오토바이", "수수료", "배달료", "단가", "배차", "약관", "정산", "플랫폼",
    "천룡인", "아파트 갑질", "배달원", "화물엘리베이터", "출입 제한", "출입제한", "갑질", "입주민", "관리사무소",
    # 2027-01-01 VK — 라이더·프리랜서 세무 축 추가(대표님 16:49 지시): 원천징수·소득세·프리랜서("세금"은 위 등대 줄에 이미 포함)
    "원천징수", "소득세", "프리랜서",
    # 2027-01-02 ZC — 벡터 장비·용품 축 추가(대표님 2027-01-02 확정 · 마크·뮤즈 합의): 헬멧·김서림·방한·블랙박스·거치대
    "헬멧", "김서림", "방한", "블랙박스", "거치대",
)
# 2026-12-24 N3 — 오늘의 한 장(gakkeum) 전용 키워드: 등대(복지·연금)·벡터(배달·라이더) 영역은 제외 목록에서 거른다
NEWS_KEYWORDS_GAKKEUM = (
    "생활", "물가", "요금", "인상", "인하", "할인", "편의점", "마트", "장보기", "택배", "교통", "버스", "지하철", "기차",
    "소비자", "트렌드", "신제품", "출시", "판매", "가격", "연말", "크리스마스", "겨울", "문화", "축제", "공연", "전시",
    "여행", "캠핑", "날씨", "한파", "폭설", "휴대폰", "인터넷", "주차", "포인트", "적립", "최저임금", "환율", "금리",
    "유가", "커피", "외식", "치킨", "빵", "과일", "채소", "장난감", "문구", "도서", "영화", "음악", "운동", "등산", "반려동물",
    # 2026-12-26 NB — 전국민 생활·제도·일반 시사·경제·건강 뉴스(산재 처리·식단·건강 포함 · 등대 전용 세금·환급·은퇴 단어는 넣지 않는다)
    "건강", "식단", "영양", "질병", "당뇨", "치매", "혈압", "비만", "병원", "의료", "약국", "예방",
    "산재", "노동", "근로", "직장", "연봉", "부동산", "전세", "월세", "대출",
    "정책", "제도", "법안", "시행", "개편", "공공요금", "보험",
    # 2026-12-30 ND-5 — 일반인 지갑 개편(소득세·비과세·연말정산) 단어. 등대 전용 '세금·환급·은퇴'는 넣지 않는다
    "소득세", "비과세", "연말정산", "과표", "공제",
)


# ================================================================ ⑥-b 뉴스 주제 필터·트래픽 (2026-12-20, 모듈 1)
NEWS_TOPICS_FILE = "news_topics.json"
NEWS_TOPIC_DAYS = 7
NEWS_BLACKLIST_MAX = 30
NEWS_TOPIC_SIMILARITY = 0.55
NEWS_TOPIC_TOKEN_OVERLAP = 0.5
NEWS_MAX_PER_RUN_DEFAULT = 1
NEWS_MAX_CHANNELS_PER_RUN_DEFAULT = 2   # 2026-12-30 ND-4: 회차당 최대 인계 채널 수(채널별 1건) — settings news.max_channels_per_run
NEWS_MP4_LOOKBACK_DAYS = 14           # 2026-12-30 ND-2: mp4_reviews 주제 중복 대조 기간(비공개 퇴출 영상 포함)
NEWS_TOPIC_ACTIVE_STATUSES = ("queued", "passed", "uploaded")   # 2026-12-30 ND-3: 인계·회의 직전 중복 대조 대상 상태
# 2027-01-02 C-1: 뉴스 슬롯 1:1 고정(detail.channel 허용 집합) · 월요일 중대 이슈 예외(urgency==1 + 공식 출처)
NEWS_SLOT_CHANNELS = ("gakkeum", "vector", "lighthouse")
NEWS_DEFERRED_MONDAY = "deferred_monday"
YT_DAILY_UNIT_CAP = 9000
YT_SEARCH_UNITS = 100
YT_LIST_UNITS = 1
_PUBLISHER_TAIL_RE = re.compile(r"\s[-–—|:]\s*[^-–—|:]{2,30}$")
_BRACKET_RE = re.compile(r"[\[\(（].*?[\]\)）]")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_NEWS_CH_RE = re.compile(r"\[(등대지기|등대|벡터[^\]]*|오늘의 한 장|한장)\]")
_OFFICIAL_LINK_RE = re.compile(r"https?://[^\s\"'<>]*(?:go\.kr|or\.kr|gov\.kr|\.gov(?:\b|/))", re.I)
_ELLIPSIS_TAIL_RE = re.compile(r"(?:…|\.\.\.)+\s*$")
_ELLIPSIS_ANY_RE = re.compile(r"…|\.\.\.")


def _norm_news_title(title: str) -> str:
    """제목 정규화 — 끝 말줄임만 제거, 중간 말줄임은 공백 처리, 언론사 꼬리·괄호·구두점 제거, 소문자.

    2026-12-30 ND-1: 구글뉴스 제목의 첫 '…' 뒤를 전부 잘라 먹던 split("…")[0] 때문에
    '복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법' 이
    '복지로 중단 기간에 에너지바우처 신청하려면' 만 남아 12-26 에너지바우처 기록과 겹침 0.2 로
    중복을 놓쳤다. 끝 말줄임(…·...)만 지우고 중간 말줄임은 공백으로 이어 붙인다.
    """
    text = str(title or "").strip()
    text = _ELLIPSIS_TAIL_RE.sub(" ", text)      # 끝 말줄임만 제거
    text = _ELLIPSIS_ANY_RE.sub(" ", text)       # 중간 말줄임은 공백 처리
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


def _news_cand_rank(it: dict, cand: dict) -> int:
    """판독 후보 1건 ↔ RSS 기사 1건 같은 사건 등급 — 3 원문 URL 일치 · 2 제목 유사도 · 1 확인 키워드 2개↑ · 0 아님.

    2026-12-25 NW-1: 제목 유사도만으로는 모델이 주제를 요약 문장으로 다시 쓴 경우(실측: '플랫폼 거래비용 가중과
    이중가격제 확산으로 본 배달시장 진단' ↔ '[연말기획 / 위기의 식탁②] 플랫폼 거래비용에 짓눌린 외식업계…')를
    같은 기사로 잇지 못했다. v1.1: 출처 폴백은 3·2 등급만 — 키워드만 겹친 다른 기사(1)로 출처명이 붙지 않게 등급을 나눈다.
    """
    su = str(cand.get("source_url") or "").strip()
    if su and su in (str(it.get("article_url") or "").strip(), str(it.get("link") or "").strip()):
        return 3
    if _news_topic_similar(str(it.get("title") or ""), str(cand.get("topic") or "")):
        return 2
    norm_title = _norm_news_title(str(it.get("title") or ""))
    kws = []
    for _k in (cand.get("keywords") or []):
        _nk = _norm_news_title(str(_k or "").strip())
        if len(_nk) >= 2 and _nk not in kws:
            kws.append(_nk)
    if kws:
        hit = sum(1 for _k in kws if _k in norm_title)
        if hit >= 2 or (len(kws) == 1 and hit == 1):
            return 1
    return 0


def _news_cand_match(it: dict, cand: dict) -> bool:
    """같은 사건인가 — 등급(원문 URL · 제목 유사도 · 확인 키워드)이 하나라도 있으면 True(mentions 집계용)."""
    return _news_cand_rank(it, cand) > 0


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
        if str(t.get("status") or "") == NEWS_DEFERRED_MONDAY:
            continue   # 2027-01-02 C-1: 월요일 후보 기록(deferred_monday)은 만료 — 중복 대조 제외(자동 제작 대상 아님)
        ch = str(t.get("channel") or "")
        if ch and ch not in (channel, "common") and "gakkeum" not in (channel, ch):
            continue
        if _news_topic_similar(title, str(t.get("title") or "")):
            return t
    for b in topic_state.get("blacklist") or []:
        if _news_topic_similar(title, b):
            return {"title": b, "blacklist": True}
    return None


def _load_recent_mp4_reviews(db, now: datetime, days: int = NEWS_MP4_LOOKBACK_DAYS) -> list[dict]:
    """최근 N일 mp4_reviews 를 주제 중복 대조용으로 읽는다 — 제목·topic·keywords (비공개 퇴출 영상 포함).

    2026-12-30 ND-2: news_topics.json 은 기록 당시 RSS 원제목이라 길고, 실제 올라간 영상 제목·topic 과는
    토큰 겹침이 낮게 나온다. 입수 필터와 회의 전 중복 검사가 실제 영상 기록과도 직접 대조한다.
    """
    try:
        since = (now - timedelta(days=int(days))).date().isoformat()
        rows = db.q(
            "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
            " select id::text as id, channel, run_date, title, upload_video_id, status, upload_status,"
            " meta->>'topic' as topic, meta->'muse_prepared'->'keywords' as keywords"
            " from public.mp4_reviews where run_date >= " + lit(since) +
            " order by created_at desc limit 300) x")
        data = rows[0].get("rows") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else []
        if isinstance(data, str):
            data = json.loads(data)
        return [r for r in (data or []) if isinstance(r, dict)]
    except Exception as error:  # noqa: BLE001 — 조회 실패가 뉴스 수집·판독을 막지 않는다
        log("WARN", f"mp4_reviews 주제 대조 조회 실패 — 기존 필터만 적용: {str(error)[:120]}")
        return []


def _news_mp4_duplicate(mp4_rows: list[dict], title: str, channel: str) -> dict | None:
    """최근 14일 mp4_reviews(제목·topic·keywords — 비공개 퇴출 영상 포함)와 같은 사건이면 그 행, 아니면 None.

    채널 대조 규칙은 _news_duplicate 와 같다(다른 채널 + common/gakkeum 예외). keywords 는 정규화한 제목에
    2개 이상 들어오면 같은 사건으로 본다(1개만 겹치면 제목·topic 유사도 판정에 맡긴다).
    """
    norm = _norm_news_title(title)
    if not norm or not mp4_rows:
        return None
    for r in mp4_rows:
        ch = str(r.get("channel") or "")
        if ch and ch not in (channel, "common") and "gakkeum" not in (channel, ch):
            continue
        for field in ("title", "topic"):
            val = str(r.get(field) or "").strip()
            if val and _news_topic_similar(title, val):
                return r
        kws = r.get("keywords") if isinstance(r.get("keywords"), list) else []
        hits = 0
        for kw in kws:
            nk = _norm_news_title(str(kw or ""))
            if len(nk) >= 2 and nk in norm:
                hits += 1
        if hits >= 2:
            return r
    return None


def _news_queued_duplicate(topic_state: dict, topic: str, channel: str) -> dict | None:
    """인계·회의 직전 중복 검사 — 최근 7일 안에 이미 'queued'·'passed'·'uploaded' 로 기록된 같은 사건이면 그 항목, 아니면 None.

    2026-12-28 GAP-3: 입수 단계 _news_duplicate 는 RSS 원제목으로만 비교하고, 인계 직전에는
    제목 완전 일치(title =)만 봤다. 그래서 모델이 요약한 주제('기초연금 하위 30% …' ↔
    '기초연금 소득 하위 30% …')가 같은 사건인데도 다시 인계됐다(TASK-328·329).
    인계 직전에도 _news_topic_similar 로 최근 7일 queued 주제와 대조한다.
    2026-12-30 ND-3: 'queued' 만 보던 것을 NEWS_TOPIC_ACTIVE_STATUSES(queued·passed·uploaded) 로 넓혔다.
    """
    for t in topic_state.get("topics") or []:
        if str(t.get("status") or "") not in NEWS_TOPIC_ACTIVE_STATUSES:
            continue
        ch = str(t.get("channel") or "")
        if ch and ch not in (channel, "common") and "gakkeum" not in (channel, ch):
            continue
        if _news_topic_similar(topic, str(t.get("title") or "")):
            return t
    return None


def _news_record_topic(topic_state: dict, title: str, channel: str, status: str, run_date: str) -> None:
    """주제 기록 — 같은 주제가 이미 있으면 strikes 증가, 2회 연속 blocked 면 discarded + blacklist 등록.

    2026-12-30 ND-3: 같은 주제를 다시 기록할 때 date 를 run_date 로 덮어쓰던 것을 첫 기록일 유지로 바꿨다
    (12-26 에너지바우처 기록이 12-30 으로 덮여 7일 만료·중복 대조의 기준일이 밀렸다).
    """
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
            return
    topic_state["topics"].append({
        "channel": channel, "title": title, "norm": _norm_news_title(title)[:200],
        "tokens": sorted(_news_tokens(title))[:20], "date": run_date, "status": status,
        "strikes": 1 if status == "blocked" else 0,
    })
    if status in ("passed", "queued"):
        topic_state.setdefault("blacklist", []).append(title[:120])


def _news_monday_urgent_ok(cand: dict) -> bool:
    """2027-01-02 C-1(뮤즈 4) — 월요일 예외 통과 조건: urgency==1(중대 이슈) + 공식 출처(official_url) 확인.
    판독 한 줄(urgency)만으로는 인플레이션 위험이 있어 공식 기관·정부·협회 링크(official_url)가 http(s) 주소일 때만 통과한다."""
    try:
        urgent = int(cand.get("urgency") or 0)
    except (TypeError, ValueError):
        urgent = 0
    src = cand.get("source") if isinstance(cand.get("source"), dict) else {}
    official = str(src.get("official_url") or cand.get("official_link") or "").strip()
    return urgent == 1 and official.lower().startswith(("http://", "https://"))


def _news_record_deferred_monday(topic_state: dict, title: str, channel: str, run_date: str) -> bool:
    """2027-01-02 C-1(뮤즈 4) — 월요일 중대 이슈 아님 후보를 deferred_monday 로 기록(후보 기록만).
    dedup 키 = (topic_hash, channel) — 같은 후보가 3슬롯에서 중복 기록되지 않는다.
    만료: 기록일 당일 후보로만 남고 다음 날(화요일) 자동 제작 대상이 아니다(queued·passed·uploaded 아님 · 중복 대조 제외)."""
    title = str(title or "").strip()[:200]
    if not title:
        return False
    key = _hash(_norm_news_title(title))
    for t in topic_state.setdefault("topics", []):
        if t.get("channel") == channel and (str(t.get("topic_hash") or "") == key
                                            or _news_topic_similar(title, str(t.get("title") or ""))):
            return False
    topic_state["topics"].append({
        "channel": channel, "title": title, "norm": _norm_news_title(title)[:200],
        "tokens": sorted(_news_tokens(title))[:20], "date": run_date, "status": NEWS_DEFERRED_MONDAY,
        "strikes": 0, "topic_hash": key, "expires_on": run_date,
    })
    return True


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
        _g = m.group(1)
        ch = "lighthouse" if _g.startswith("등대") else ("gakkeum" if (_g.startswith("오늘") or _g == "한장") else "vector")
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
        page = _rss_fetch("https://news.google.com/rss/articles/" + token + "?hl=ko&gl=KR&ceid=KR:ko", timeout=timeout).decode("utf-8", "replace")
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
        raw = _rss_post(req, timeout=timeout).decode("utf-8", "replace")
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
        article_url = _decode_gnews_url(str(cand.get("link") or cand.get("source_url") or ""))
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


NEWS_ALT_MENTIONS_DEFAULT = 1   # 2026-12-25 NR — 뉴스 RSS 같은 사건 기사 1건 이상(예전 3건 · 실측상 단독 보도 1~2건이 대부분)


def _news_traffic(db, cand: dict, conf: dict, now: datetime, mentions: int = 0) -> dict:
    """후보 1건 트래픽 점검 — 2026-12-25 NR 뉴스 RSS 단일 기준(YouTube 조회수 조회 폐지).
    lighthouse: 공식 출처 링크(go.kr·or.kr·gov)면 통과 · 공식 출처 필수 주제(official_only)는 공식 링크 없으면 차단 ·
      아니면 원문 기사 URL+언론사명이 있을 때 인포그래픽 출처로 통과(needs_infographic).
    vector·gakkeum: 뉴스 RSS 에서 같은 사건 기사가 몇 건 잡혔는지(mentions) ≥ alt_news_mentions(기본 1)면 통과."""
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
    alt_mentions = int(rule.get("alt_news_mentions") or NEWS_ALT_MENTIONS_DEFAULT)
    count = int(mentions or 0)
    ok = count >= alt_mentions
    out.update({"passed": bool(ok), "mentions": count,
                "reason": (f"news_mentions_ok(mentions {count} >= {alt_mentions})" if ok
                           else f"news_mentions_low(mentions {count} < {alt_mentions})")})
    return out


NEWS_GROUP_CHANNEL = {"등대지기": "lighthouse", "벡터": "vector", "오늘의 한 장": "gakkeum"}
NEWS_MAX_PER_CHANNEL = max(1, int(os.environ.get("NEWS_MAX_PER_CHANNEL", "12") or 12))  # 2026-12-27 B-1 — 5 → 12 (env 우선)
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
# 2026-12-26 정상 운영 — 18:30 미달 보충 슬롯(`newsbf-YYYYMMDD-<채널>-N`)은 하루 전체 창(01:00~19:59)을 본다.
NEWS_BACKFILL_PREFIX = "newsbf-"
NEWS_BACKFILL_WINDOW = ((1, 0, 0), (19, 59, 59))


def _news_slot_window(slot_key: str, run_date: str) -> tuple[datetime, datetime] | None:
    """slot_key 가 고정 창 슬롯이면 run_date 당일(KST)의 (start_dt, end_dt) — 아니면 None."""
    key = str(slot_key or "").strip()
    spec = NEWS_SLOT_WINDOWS.get(key)
    if not spec and key.startswith(NEWS_BACKFILL_PREFIX):
        spec = NEWS_BACKFILL_WINDOW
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


def _news_published_dt(it: dict):
    """후보의 published 를 KST datetime 으로 — 빈 값·파싱 실패는 None(정렬 맨 뒤)."""
    pub = it.get("published")
    dt = None
    if isinstance(pub, datetime):
        dt = pub
    elif pub:
        try:
            dt = datetime.fromisoformat(str(pub).strip().replace("Z", "+00:00"))
        except ValueError:
            dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _pick_news_balanced(candidates) -> list:
    """채널별 균형 선별 — 채널 라운드로빈 + 채널별 published 최신순(채널당 최대 NEWS_MAX_PER_CHANNEL건).
    2026-12-27 B-2: 채널 묶음 → published 내림차순(빈 값·파싱 실패는 맨 뒤 · 동률은 원래 입력 순서) →
    lighthouse → vector → gakkeum 고정 순서로 한 건씩 번갈아 각 채널 상한까지.
    반환 순서가 라운드로빈 → items[:NEWS_ARTICLE_FETCH_MAX] 원문 요약이 채널에 고르게 간다."""
    groups = {}
    for it in candidates:
        ch = NEWS_GROUP_CHANNEL.get(it.get("group") or "", "")
        if not ch:
            continue
        groups.setdefault(ch, []).append((_news_published_dt(it), it))
    queues = {}
    for ch, rows in groups.items():
        # 최신순 — published 없음(None)은 맨 뒤, 동률은 원래 입력 순서(안정 정렬) 유지 · 미래 시각도 최신순 앞
        rows.sort(key=lambda r: (r[0] is not None, r[0] or datetime.min.replace(tzinfo=KST)), reverse=True)
        queues[ch] = [r[1] for r in rows[:NEWS_MAX_PER_CHANNEL]]
    order = ["lighthouse", "vector", "gakkeum"] + [c for c in groups if c not in ("lighthouse", "vector", "gakkeum")]
    picked = []
    depth = 0
    while True:
        added = False
        for ch in order:
            q = queues.get(ch) or []
            if depth < len(q):
                picked.append(q[depth])
                added = True
        if not added:
            break
        depth += 1
    return picked


NEWS_MARK_MAX_TOKENS = 2800
NEWS_ARTICLE_TEXT_MAX = 1400
NEWS_ARTICLE_FETCH_MAX = max(1, int(os.environ.get("NEWS_ARTICLE_FETCH_MAX", "12") or 12))  # 2026-12-27 B-3 — 6 → 12 (env 우선)
NEWS_JUDGE_RETRIES = max(0, int(os.environ.get("NEWS_JUDGE_RETRIES", "2") or 2))
# 2027-01-01 JR-1 — 마크 판독이 {"picks":[]} 로 빈손이면 같은 프롬프트로 재판독(최대 2회).
#   12-30·12-31 13:00 판독 0건 원인은 API 오류가 아니라 모델의 확률적 빈손 응답(finishReason=STOP · 원문 12자).
#   같은 24~28건·같은 프롬프트 재호출 실측 15/15회 1~3건 picks → 1회 재판독으로 회차를 살린다.


def _news_handoff_enabled() -> bool:
    """뉴스 → 뮤즈 핸드오프 기능 스위치(기본 0). 1이 아니면 [MUSE_NEWS] 인계를 만들지 않는다."""
    return os.environ.get("NEWS_HANDOFF_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def _news_article_text(url: str, timeout: int = 10) -> str:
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
        elif ch in ("오늘의 한 장", "오늘의한장", "가끔,상추", "가끔상추", "gakkeum"):
            ch = "gakkeum"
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


def _news_target_drop(ch: str, title: str) -> tuple[str, str]:
    """1차 필터 — (제외어, 예외어). 제외어가 있고 예외어가 없을 때만 탈락.
    2026-12-26 NB v1.2 — hard 제외어(soft 가 아닌 모든 exclude: 지자체·연예·정치 등)를 먼저 검사해 하나라도 있으면 무조건 탈락.
    soft(등대=건강·운동 / 벡터=일반 노동·제도 단어)로 떨어진 기사만 제도·지원·플랫폼·라이더 단어(unless)가 함께 있으면 통과."""
    tl = str(title or "").lower()
    rule = NEWS_TARGET_FILTER.get(ch, {}) or {}
    soft = set(rule.get("soft") or [])
    hard = next((w for w in (rule.get("exclude") or []) if w not in soft and w.lower() in tl), "")
    if hard:
        return hard, ""
    ex = next((w for w in (rule.get("exclude") or []) if w in soft and w.lower() in tl), "")
    if not ex:
        return "", ""
    keep = next((w for w in (rule.get("unless") or []) if w.lower() in tl), "")
    return ex, keep


def _news_judge_call(persona: str, prompt: str, mark_key: str) -> tuple[str, str]:
    """마크 판독 호출 + 빈손이면 같은 프롬프트로 최대 NEWS_JUDGE_RETRIES 회 재판독. (본문, 모델 라벨).

    2027-01-01 JR-1 — 모델이 가끔 스스로 {"picks":[]}(finishReason=STOP)를 내면 그 회차가 통째로 skipped 되던 문제.
    첫 호출·예비 AI 폴백은 종전 그대로 두고, 빈손일 때만 같은 키·같은 프롬프트로 다시 묻는다(그래도 0건이면 skipped).
    """
    mark_text, model = "", ""
    used_key = mark_key      # 빈손을 낸 호출의 키 — 재판독은 그 키로 다시 묻는다(예비 AI 빈손이면 예비 AI 쪽으로 · 2027-01-01 JR-1 v1.1)
    try:
        mark_text, model = _llm(persona, prompt, key=mark_key, max_tokens=NEWS_MARK_MAX_TOKENS)
    except Exception as error:  # noqa: BLE001 - 판독 실패해도 수집 기록은 남긴다
        mark_text = ""
        if mark_key:   # 마크 전용 키가 한도(429)면 예비 AI(공용 Gemini 키 → Groq)로 판독
            try:
                mark_text, model = _llm(persona, prompt, max_tokens=NEWS_MARK_MAX_TOKENS)
                used_key = None
            except Exception as error2:  # noqa: BLE001
                log("WARN", f"뉴스 긴급 판독 실패(예비 AI): {str(error2)[:160]}")
        else:
            log("WARN", f"뉴스 긴급 판독 실패: {str(error)[:160]}")
    if mark_text:
        for retry in range(1, NEWS_JUDGE_RETRIES + 1):
            if _parse_mark_picks(mark_text):
                break
            try:
                mark_text, model = _llm(persona, prompt, key=used_key, max_tokens=NEWS_MARK_MAX_TOKENS)
            except Exception as error:  # noqa: BLE001 - 재판독 예외는 빈손으로 보고 종전 skipped 마감으로 넘긴다
                log("WARN", f"뉴스 재판독 {retry}/{NEWS_JUDGE_RETRIES} 실패: {str(error)[:120]}")
                continue
            log("INFO", f"뉴스 판독 0건 — 재판독 {retry}/{NEWS_JUDGE_RETRIES} — picks {len(_parse_mark_picks(mark_text))}건 ({model})")
    return mark_text, model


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
    # 2026-12-26 정상 운영 — 18:30 미달 보충(backfill): 하루 전체 창 · seen 무시 · 채널 1개만(only_channels)
    _slot_detail = (ctx.get("slot") or {}).get("detail") or {}
    only_channels = [str(c) for c in (_slot_detail.get("only_channels") or []) if str(c).strip()]
    backfill = bool(_slot_detail.get("backfill"))
    # 2027-01-02 C-1 — 뉴스 1:1 고정: 슬롯 detail.channel(오늘의 한 장·벡터·등대지기) 하나만 수집·판독·인계한다.
    slot_channel = str(_slot_detail.get("channel") or "").strip().lower()
    issue_only = bool(_slot_detail.get("issue_only"))
    if slot_channel and slot_channel not in NEWS_SLOT_CHANNELS:
        # 2027-01-02 C-1 v1.1(뮤즈 4): 오타·미등록 채널을 '이슈 없음' skipped 로 위장하지 않는다 — 오류(failed)로 남긴다.
        log("ERROR", f"뉴스 슬롯 channel 설정 오류: {slot_channel!r} — 허용 {list(NEWS_SLOT_CHANNELS)}")
        raise ValueError(f"뉴스 슬롯 detail.channel 설정 오류: {slot_channel!r} — 허용 {list(NEWS_SLOT_CHANNELS)}")
    is_monday = now.isoweekday() == 1
    base_cut = now - timedelta(hours=NEWS_CUTOFF_MAX_HOURS)
    last_run_at = _news_last_run()
    cutoff = max(base_cut, last_run_at) if last_run_at else base_cut
    fresh = {}
    for group, query in NEWS_QUERIES:
        if slot_channel and NEWS_GROUP_CHANNEL.get(group) != slot_channel:
            continue   # 2027-01-02 C-1 — 슬롯 채널 1:1 고정: 다른 채널 그룹 기사는 수집하지 않는다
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
            _kws = NEWS_KEYWORDS_GAKKEUM if group == "오늘의 한 장" else NEWS_KEYWORDS
            if not any(kw in title for kw in _kws):
                continue
            key = _hash(item["link"] or title)
            if (key in seen and not backfill) or key in fresh:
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

    # ① 프로그램 1차 필터 — 타겟 제외어 · 메타 주제 · 최근 7일 중복 · 최근 14일 실제 영상(mp4_reviews) 중복
    mp4_rows = _load_recent_mp4_reviews(db, now)   # 2026-12-30 ND-2: 비공개 퇴출 영상 포함
    group_channel = NEWS_GROUP_CHANNEL
    filtered, dropped, dropped_keys = [], [], []
    for it in items:
        ch = group_channel.get(it["group"], "")
        if not ch:
            continue
        title_l = it["title"].lower()
        ex, keep = _news_target_drop(ch, it["title"])   # 2026-12-26 NB v1.1 — 제외어 + 예외어(제도·지원·플랫폼·라이더)
        if ex and not keep:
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
        if _news_mp4_duplicate(mp4_rows, it["title"], ch):
            dropped.append({"title": it["title"][:80], "channel": ch, "reason": "duplicate_mp4_14d"})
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
    persona = ("너는 Lab Studio '마크' — 뉴스 데스크 판독가다. 세 유튜브 채널의 소재로 쓸 만큼 '긴급·핵심'인 이슈만 고르고 "
               "핵심 키워드·확인된 사실·출처를 정리해 JSON 으로만 답한다. 기사에 없는 수치·추측은 절대 쓰지 않는다.")
    prompt = (
        "채널: ① 등대지기(lighthouse)(40~70대 시니어 전용 — 크게 복지: 복지·지원금·연금·일자리·복지주택·생활 경제·세금/공과금 등 시니어 본인 실익. 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점. 단순 건강·운동·식단·다이어트 기사는 고르지 말 것) "
        "② 벡터 라이더 랩(vector)(배달 라이더 — A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈(배달 플랫폼 배민·배달의민족·쿠팡이츠·요기요·배달앱 등의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 + 라이더 안전·현장 수익 직결만) / C. 공감·썰. 일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 고르지 말 것. 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')) "
        "③ 오늘의 한 장(gakkeum)(전국민 — 생활·제도·일반 시사·경제·건강 뉴스. 등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)·벡터 전용(배달 플랫폼·라이더) 영역과 정치·갈등은 제외. 산재 처리·식단·건강 같은 일반 이슈는 이 채널로)\n"
        "· 채널별 관심 축(우선순위 — 대표님 2026-12-30 09:55): 등대지기(시니어) = 상속·증여·재산세, 연금·복지·지원금, 건강보험, 신청 기한(마감) / 오늘의 한 장(일반인) = 소득세·과표·비과세·연말정산·식대·대중교통 공제, 생활 세금·공과금·요금·환급 같은 지갑 개편 / 벡터(라이더) = 배달 플랫폼 수수료·배차·보험·안전, 라이더·프리랜서 세금(원천징수·소득세). 같은 '세금'이라도 시니어는 상속·증여·연금·재산세, 일반인은 소득세·비과세·연말정산, 라이더·프리랜서는 원천징수·소득세 쪽을 벡터로 고른다.\n"
        "· 벡터 장비·용품 소재 최우선(대표님 2027-01-02 확정 · 마크·뮤즈 합의): 벡터는 오토바이 장비·용품(헬멧 김서림·방한·블랙박스·거치대 등 라이더가 실제로 쓰는 장비) 소재가 오늘 후보에 있으면 다른 벡터 소재보다 먼저 고른다. 단 이는 같은 뉴스 슬롯 안의 소재 우선순위일 뿐이다 — 슬롯 시간표·구성을 바꾸거나 뉴스 슬롯을 다른 소재로 대체하지 않는다. 장비 소재도 기사·출처에 있는 사실만 facts 로 적고, 기사에 없는 수치·효과는 지어내지 않는다.\n"
        "· 타겟 제외(이런 제목은 고르지 말 것) — 등대지기: " + ", ".join(NEWS_TARGET_FILTER["lighthouse"]["exclude"])
        + " / 벡터: " + ", ".join(NEWS_TARGET_FILTER["vector"]["exclude"])
        + " / 오늘의 한 장: " + ", ".join(NEWS_TARGET_FILTER["gakkeum"]["exclude"]) + "\n"
        "· 등대지기 제외: 특정 시·군·구·읍면동 한정 모집·공고·지원(지자체 공고문)·지역 지원금은 고르지 말 것. 전국 제도라도 특정 지자체에서만 먼저 시행하는 지역 시범사업은 중앙부처·공공기관 공식 보도자료가 동반된 경우에만 허용. "
        "단순한 내용(물 마셔라·날씨 등)·해법 없는 우울한 주제·젊은 층 주제·의료 진단·치료 지시·투자 추천도 고르지 말 것. 경제 주제는 시니어 눈높이의 쉬운 생활 단어로 풀어 쓸 수 있어야 한다.\n"
        "· 메타 주제(채널 성장·구독자·유튜버·수익화 운영 등)는 즉시 탈락(DROP).\n"
        "· 오늘의 한 장은 전국민 일반 제도만 — 시니어 대상 복지·지원금·연금·일자리·복지주택·세금/공과금 소재는 등대지기로 보낸다(오늘의 한 장에서는 고르지 말 것). 단 직장인 소득세·과표·비과세·연말정산·식대/대중교통 공제 같은 일반인 생활 세금은 오늘의 한 장이 고른다. 등대·벡터의 1차 필터 제외어는 제목에 제도·지원·플랫폼·라이더 단어가 함께 있으면 통과(예외)하니 판독에서 최종 판단한다.\n"
        + ("· 최근 7일 다룬 주제(같은 사건만 다시 고르지 말 것 — 같은 분야라도 새 수치·새 제도·새 대상이면 고를 수 있다): " + " / ".join(recent_titles) + "\n" if recent_titles else "")
        + ("· 이미 다룬/폐기한 주제(최근 30개, 다시 고르지 말 것): " + " / ".join(blacklist) + "\n" if blacklist else "")
        + f"오늘 수집한 뉴스 제목·원문 요약:\n{listing}\n\n"
        "이 중 당일 새로 뜬 파급력 큰 것을 채널별로 골라 **JSON 객체 하나만** 출력해라(앞뒤 설명·코드펜스 밖 문장 금지). 형식:\n"
        '{"picks":[{"channel":"lighthouse|vector|gakkeum","topic":"주제 한 줄","keywords":["키워드","키워드","키워드"],"facts":["확인된 사실 1","확인된 사실 2","확인된 사실 3"],"reason":"추천 이유 한 줄","urgency":1,"source":{"name":"언론사·기관명","date":"YYYY-MM-DD","time":"HH:MM","url":"기사 원문 URL","official_url":"공식 기관·정부·협회 페이지 링크(확인 못 하면 빈 문자열)","official_image_url":"공식 이미지 직접 주소(확인될 때만, 없으면 빈 문자열)"}}]}\n'
        "· 채널당 최대 2건(하루 목표 2편), 긴급한 순. 쓸 만한 것이 없으면 {\"picks\":[]} 만 출력.\n"
        "· facts 는 원문 요약에 있는 사실만. 기사에 없는 수치·날짜·금액·추측 금지.\n"
        "· 등대지기 복지·정책 소재면 facts 에 소재에 맞는 항목만 넣는다 — 연금·지원금 소재는 내 연금·지원금이 어떻게 바뀌는지·대상·신청 기간·마감·금액을, 일자리·복지주택 소재는 대상·자격·신청 기간·마감·내가 뭘 챙겨야 하는지를 포함한다. 출처에 없는 자격·소득 기준·금액은 지어내지 않는다(1인칭 기준으로 전달할 수 있게).\n"
        "· 벡터 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외) 소재면 facts 에 변경 내용과 함께 내 콜·내 단가에 미치는 영향·현장 라이더가 우려할 점·대응해 확인할 점을 넣을 수 있어야 한다(사실 기반, 허위·비방 금지 · 출처 없는 집단 발언 귀속 금지).\n"
        "· source.url 은 원문 기사 URL, source.official_url 은 공식 기관·정부·협회 페이지 링크, official_image_url 은 판독으로 확인될 때만.\n"
    )
    # 2026-12-23: 채널별 최신 활성 지침(topic)을 판독 프롬프트 끝에 덧붙임 — 없으면 프롬프트 원문 그대로
    # 2026-12-25 NEWS-CH: 오늘의 한 장(gakkeum) 채널 지침도 주입(세 채널)
    try:
        from mw_channel_guidance import hint as _cg_hint
        _lh_hint = _cg_hint(db, "lighthouse", ("topic",))
        _vt_hint = _cg_hint(db, "vector", ("topic",))
        _gk_hint = _cg_hint(db, "gakkeum", ("topic",))
        if _lh_hint:
            prompt += "\n· 등대지기 채널 지침: " + _lh_hint
        if _vt_hint:
            prompt += "\n· 벡터 채널 지침: " + _vt_hint
        if _gk_hint:
            prompt += "\n· 오늘의 한 장 채널 지침: " + _gk_hint
    except Exception as error:  # noqa: BLE001
        log("WARN", f"뉴스 판독 지침 주입 실패: {str(error)[:120]}")
    if is_monday:
        prompt += ("\n· 오늘은 월요일 — 월요일 제작은 중대 이슈(전 국민 대상 제도 변경·재난·급변)만 고른다. "
                   "해당하면 urgency 1, 아니면 2 이상으로 적는다.\n")
    mark_key = gemini_key("mark")
    mark_text, model = _news_judge_call(persona, prompt, mark_key)   # 2027-01-01 JR-1: 빈손이면 같은 프롬프트로 재판독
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
        _ulab = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩", "gakkeum": "오늘의 한 장"}
        urgent_lines = [f"[{_ulab.get(p['channel'], p['channel'])}] {p['topic']} — {p.get('reason', '')}"
                        for p in parsed][:5]

    urgent_lines = urgent_lines[:5]
    # 2026-12-25 NW-1: JSON 판독(parsed)은 source·keywords·facts·urgency 를 그대로 쓴다.
    #   전에는 여기서 한 줄(urgent_lines)로 다시 파싱해 _parse_news_line 결과(channel·topic·reason 뿐)로
    #   덮어써 source.name·URL·keywords·facts 가 늘 빈 값이 됐다 — JSON 파싱이 안 됐을 때(줄 폴백)만 줄 파싱한다.
    if not parsed:
        parsed = [p for p in (_parse_news_line(x) for x in urgent_lines) if p]
    # 2026-12-30 B3: 판독 0건 사유 1줄 로그 — 빈 응답·잘린 JSON·{"picks":[]} 를 1초 만에 구분한다.
    if not parsed and not urgent_lines:
        log("INFO", "뉴스 판독 0건 사유 — finishReason=%s · 모델=%s · 원문 %d자 · 앞 160자: %s" % (
            _LLM_META.get("finish") or "-", model or "-", len(mark_text),
            " ".join(mark_text[:160].split())))

    # ③ 트래픽 확인 + 선정 — 판독 1순위 → 회의 전 중복이면 차순위 → 제작회의 blocked 면 차순위
    #   2026-12-30 ND-4: 첫 통과에서 멈추지 않고 회차당 max_channels 채널까지 인계한다(채널별 1건).
    from mw_a1_meeting import run_production_meeting
    try:
        from mw_settings import get_setting
        max_per_run = max(1, int(get_setting(db, "news.max_per_run", NEWS_MAX_PER_RUN_DEFAULT) or 1))
        max_channels = min(3, max(1, int(get_setting(db, "news.max_channels_per_run", NEWS_MAX_CHANNELS_PER_RUN_DEFAULT) or 2)))
        enabled_map = get_setting(db, "news.channels", None)
    except Exception:  # noqa: BLE001
        max_per_run, max_channels, enabled_map = NEWS_MAX_PER_RUN_DEFAULT, NEWS_MAX_CHANNELS_PER_RUN_DEFAULT, None
    if backfill or only_channels:
        max_channels = 1   # 18:30 미달 보충(newsbf-*)은 채널 1개씩 — 기존 동작 유지
    if slot_channel:
        max_channels = 1   # 2027-01-02 C-1 — 슬롯 채널 1:1 고정(채널별 1건 · 회차당 1건)
    if isinstance(enabled_map, dict):
        parsed = [p for p in parsed if enabled_map.get(p["channel"], True)]
    # 2026-12-26 정상 운영 — 일일 목표(2편) 가드: 오늘 이미 목표를 채운 채널(생성+진행 중)은 후보에서 뺀다.
    #   뉴스 09·13·18시 3회 + 18:30 보충을 합쳐도 채널당 2편을 넘지 않는다.
    #   exclude_slot_key — 지금 돌고 있는 이 슬롯(예: newsbf-…-1)이 진행 중 집계에 자기 자신으로 잡혀
    #   보충이 막히지 않게 자기 slot_key 는 진행 중에서 뺀다(mw_daily_target.inflight_counts).
    try:
        from mw_daily_target import shortfall_channels, NEWS_CHANNELS
        _short = set(shortfall_channels(db, run_date, NEWS_CHANNELS,
                                        exclude_slot_key=str(ctx.get("slot_key") or "")))
        parsed = [p for p in parsed if p.get("channel") in _short]
    except Exception as _dt_err:  # noqa: BLE001 — 집계 실패 시 가드 없이 기존 동작 유지
        log("WARN", f"뉴스 일일 목표 가드 실패 — 가드 없이 진행: {str(_dt_err)[:120]}")
    if only_channels:
        parsed = [p for p in parsed if p.get("channel") in only_channels]
    if slot_channel:
        parsed = [p for p in parsed if p.get("channel") == slot_channel]   # 2027-01-02 C-1 — 슬롯 채널 외 판독은 버린다
    deferred_monday: list[dict] = []
    if is_monday:
        # 2027-01-02 C-1 — 월요일 예외: urgency==1(중대 이슈) + 공식 출처 확인 후보만 통과 · 나머지는 후보만 기록(deferred_monday)
        _urgent_ok = []
        for cand in parsed:
            if _news_monday_urgent_ok(cand):
                _urgent_ok.append(cand)
            elif _news_record_deferred_monday(topic_state, cand.get("topic") or "", cand.get("channel") or "", run_date):
                deferred_monday.append({"channel": cand.get("channel"), "topic": str(cand.get("topic") or "")[:120],
                                        "urgency": cand.get("urgency")})
        parsed = _urgent_ok
        if not parsed:
            _save_news_topics(topic_state)
            try:
                from mw_news_topics_db import sync_topic_state as _sync_news_topics_db
                _sync_news_topics_db(db, topic_state)
            except Exception as _tdb_err:  # noqa: BLE001 — DB 기록 실패가 마감을 막지 않는다
                log("WARN", f"news_topics DB 동기화 실패: {str(_tdb_err)[:120]}")
            if fresh:
                _save_json(last_run_path, {"last_run_at": now.isoformat()})
            note = ("월요일 — 중대 이슈 없음 · 후보만 기록"
                    f" (판독 {len(urgent_lines)}건 · deferred_monday {len(deferred_monday)}건)")
            log("INFO", f"월요일 중대 이슈 없음 — {ctx.get('slot_key') or ''} skipped · {note}")
            return {"status": "skipped", "note": note[:1500], "link": "",
                    "evidence": {"new": len(fresh), "dropped": dropped[:12], "urgent": urgent_lines,
                                 "meeting": [], "selected": "", "selected_all": [], "fallback": "",
                                 "model": model, "items": items, "slot_channel": slot_channel,
                                 "issue_only": issue_only, "deferred_monday": deferred_monday[:10]}}
    selected, selected_list, meeting_results, offered = None, [], [], {}
    for cand in parsed:
        ch = cand["channel"]
        if len(selected_list) >= max_channels:   # 2026-12-30 ND-4: 회차당 최대 max_channels 채널까지 함께 인계
            break
        if any(_s["channel"] == ch for _s in selected_list):
            continue                            # 2026-12-30 ND-4: 채널별 1건 — 이미 뽑힌 채널의 다음 후보는 건너뛴다
        if int(offered.get(ch) or 0) >= 2:   # 채널별 최대 2건 시도 — 한 채널이 막혀도 반대 채널 후보를 시도한다
            continue
        offered[ch] = int(offered.get(ch) or 0) + 1
        # 2026-12-30 ND-3: 회의 전에 주제 중복을 먼저 본다 — 1순위가 최근 기록(queued·passed·uploaded)이나
        #   실제 올린 영상(mp4_reviews)과 같은 사건이면 회의(LLM)를 열지 않고 바로 차순위 후보로 넘어간다.
        _dup_topic = _news_queued_duplicate(topic_state, cand["topic"], ch)
        _dup_mp4 = _news_mp4_duplicate(mp4_rows, cand["topic"], ch) if _dup_topic is None else None
        if _dup_topic is not None or _dup_mp4 is not None:
            meeting_results.append({"channel": ch, "topic": cand["topic"][:120], "result": "skipped",
                                    "reasons": ["duplicate_mp4_14d" if _dup_mp4 is not None else "duplicate_topic_7d"]})
            continue
        conf = get_channel(ch)          # B1: 전체 채널 설정(타겟·image.queries 포함)
        # 2026-12-25 NW-1: 같은 사건 매칭을 _news_cand_match(제목 유사도 + 원문 URL 일치 + 키워드 2개↑)로 —
        #   모델이 topic 을 요약 문장으로 써 RSS 제목과 달라 mentions 0 → news_mentions_low 오탈락하던 것을 막는다.
        #   v1.1: 출처 폴백은 등급 3(원문 URL 일치)·2(제목 유사도) 중 가장 높은 기사로만 — 키워드만 겹친 다른 기사(1)로
        #   source_name 이 붙지 않게 한다. 같은 기사면 모델이 source.name 을 비워도 RSS 원문 출처명(고령자주택신문 등)으로.
        _hit = max(fresh.values(), key=lambda it: _news_cand_rank(it, cand), default=None)
        if _hit is not None and _news_cand_rank(_hit, cand) >= 2:
            if not str(cand.get("source_name") or "").strip():
                cand["source_name"] = str(_hit.get("source_name") or "").strip()
            if not str(cand.get("source_url") or "").strip():
                cand["source_url"] = str(_hit.get("article_url") or _hit.get("link") or "").strip()
        mentions = sum(1 for it in fresh.values() if _news_cand_match(it, cand))
        traffic = _news_traffic(db, cand, conf, now, mentions=mentions)
        cand["traffic"] = traffic
        if not traffic.get("passed", True):
            meeting_results.append({"channel": ch, "topic": cand["topic"][:120], "result": "skipped",
                                    "reasons": [traffic.get("reason") or "news_mentions_low"]})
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
                if _it.get("article_text") and _news_cand_match(_it, cand):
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
            selected_list.append(selected)
            continue   # 2026-12-30 ND-4: 첫 통과에서 멈추지 않고 max_channels 채널까지 계속 본다
        _news_record_topic(topic_state, cand["topic"], ch, "blocked", run_date)

    # ④ 폴백 주제 서버 자체 제작 폐지(v4 확정) — 판독 후보 0건이면 그 회차는 skipped 로 마감한다.
    used_fallback = ""
    passed = 0
    handoff_task_id = ""

    news_guidance = ""   # 2026-12-29 GL-3: 뮤즈 뉴스 인계 JSON 에 실린 대본 지침(evidence 기록용)
    handoff_task_ids: list[str] = []
    queued_list: list[dict] = []
    if selected_list and max_per_run >= 1:
        if not _news_handoff_enabled():
            used_fallback = "flag_off"   # 기능 스위치 OFF(기본) — [MUSE_NEWS] 없이 조용히 종료(알림 0)
        else:
            for selected in selected_list:   # 2026-12-30 ND-4: 채널별 최대 1건 · 회차당 max_channels 건까지 인계
                conf = selected["conf"]
                ch_name = conf["name"]
                title = f"[뮤즈 뉴스] {ch_name} — {selected['topic']}"
                dup = db.q(
                    "select 1 from public.tasks where assignee='모아' and status in ('pending','in_progress') "
                    "and description like '%[MUSE_NEWS]%' and title = " + lit(title) + " limit 1")
                # 2026-12-28 GAP-3: 제목 완전 일치만 보던 인계 직전 검사에 최근 7일 queued 주제 유사 대조 추가
                dup_similar = _news_queued_duplicate(topic_state, selected["topic"], selected["channel"])
                dup_mp4 = _news_mp4_duplicate(mp4_rows, selected["topic"], selected["channel"])
                if isinstance(dup, list) and dup:
                    used_fallback = "handoff_dup"   # 같은 채널·주제 인계가 이미 대기 중
                elif dup_similar is not None:
                    used_fallback = "handoff_dup_similar"   # 최근 7일 queued 주제와 같은 사건(제목 완전 일치 외)
                elif dup_mp4 is not None:
                    used_fallback = "handoff_dup_mp4"   # 2026-12-30 ND-2: 최근 14일 실제 영상과 같은 사건
                else:
                    # 2026-12-29 GL-3: 채널 지침(script)을 인계 JSON 에 실어 뮤즈 대본에 전달 — 없으면 "" (기존과 동일)
                    try:
                        from mw_channel_guidance import hint as _cg_script_hint
                        news_guidance = _cg_script_hint(db, selected["channel"], ("script",)) or ""
                    except Exception as _cg_err:  # noqa: BLE001 — 지침 조회 실패가 인계를 막지 않는다
                        news_guidance = ""
                        log("WARN", f"뉴스 대본 지침 조회 실패({selected['channel']}): {str(_cg_err)[:120]}")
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
                        "template_version": 5,
                        "meeting": selected.get("meeting") or {},
                        "guidance": news_guidance,
                    }
                    handoff_task_id = ""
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
                        handoff_task_ids.append(handoff_task_id)
                        queued_list.append(selected)
                        _news_record_topic(topic_state, selected["topic"], selected["channel"], "queued", run_date)
                    else:
                        used_fallback = "handoff_error"
    _save_news_topics(topic_state)
    # 2026-12-30 OPT-2: 뉴스 주제 원장을 DB(news_topics)에도 1 SQL 로 upsert — 중복 확인·진단을 SQL 1방으로
    try:
        from mw_news_topics_db import sync_topic_state as _sync_news_topics_db
        _sync_news_topics_db(db, topic_state)
    except Exception as _tdb_err:  # noqa: BLE001 — DB 기록 실패가 뉴스 수집·인계를 막지 않는다
        log("WARN", f"news_topics DB 동기화 실패: {str(_tdb_err)[:120]}")

    blocked = sum(1 for r in meeting_results if r.get("result") == "blocked")
    try:
        if used_fallback == "flag_off":
            pass   # 스위치 OFF — 조용히 종료(알림 0 · 기록만)
        elif passed:
            insert_reply(db, "ruda",
                         "📰 [뉴스 이슈] " + " / ".join(f"{q['conf']['name']} — {q['topic'][:60]}" for q in queued_list)[:300]
                         + f" → 뮤즈 인계 (제작회의 통과 · 60분 마감) · 차단 {blocked}건", None)
        elif not issue_only:   # 2027-01-02 C-1 — issue_only 슬롯은 통과 0건이면 무음(알림 없음)
            tail = f" — 선정: {selected_list[0]['topic'][:60]}" if selected_list else ""
            fb = f" · 인계 {used_fallback}" if used_fallback else ""
            insert_reply(db, "ruda",
                         f"📰 [뉴스 이슈] 등대지기·벡터·오늘의 한 장 후보 — " + " / ".join(urgent_lines)[:300] +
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
        note = (note + (" · 이슈 없음 — 무음 스킵" if issue_only else " · 뮤즈 인계 0건 — 건너뜀"))[:1500]
    if issue_only and not passed:
        log("INFO", f"뉴스 이슈 없음 — {ctx.get('slot_key') or ''} skipped (정상 스킵)")
    return {"status": "done" if passed else "skipped", "note": note, "link": "",
            "evidence": {"new": len(fresh), "dropped": dropped[:12], "urgent": urgent_lines,
                         "meeting": meeting_results,
                         "selected": (selected_list[0] or {}).get("topic", "") if selected_list else "",
                         "selected_all": [{"channel": _s["channel"], "topic": _s["topic"]} for _s in selected_list],
                         "fallback": used_fallback, "model": model, "items": items,
                         "handoff_task_id": handoff_task_ids[0] if handoff_task_ids else "",
                         "handoff_task_ids": handoff_task_ids,
                         "slot_channel": slot_channel, "issue_only": issue_only,
                         "deferred_monday": deferred_monday[:10],
                         "guidance_injected": bool(news_guidance)}}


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

    # 2026-12-26 SH — 매일 09:30 탈락 사유 코드 집계(최근 24시간) → 「0. 최근 반복 탈락 자동 경고」 자동 갱신
    #   (1순위 TASK-236 상시 소싱 지시서 본문 · 보조 캐비넷 고정 지침 행)
    selfheal = {"ok": False, "refreshed": False, "reason": "not_run", "counts": {}, "signature": ""}
    try:
        from mw_sourcing_selfheal import run_daily
        selfheal = run_daily(db=db, now=now) or selfheal
    except Exception as error:  # noqa: BLE001 - 자가개선 실패가 캐비넷 점검을 막지 않는다
        log("WARN", f"소싱 자가개선 루프 실패: {type(error).__name__}: {str(error)[:140]}")
        selfheal = {"ok": False, "refreshed": False, "reason": "error", "counts": {}, "signature": ""}

    evidence = {"date": run_date, "checked_at": checked_at,
                "stock": {"comma": chs["comma"]["usable"], "commafinds": chs["commafinds"]["usable"]},
                "ready": {"comma": chs["comma"]["ready"], "commafinds": chs["commafinds"]["ready"]},
                "no_date": no_date, "no_date_total": no_date_total,
                "query_rows": {"expire": sweep.get("queried", 0),
                               "comma": chs["comma"].get("queried", 0),
                               "commafinds": chs["commafinds"].get("queried", 0)},
                "expired": sweep["expired"], "expired_count": sweep["expired_count"],
                "sweep_errors": sweep["errors"], "shortage": shortage, "alerted": alerted,
                "selfheal": {"ok": bool(selfheal.get("ok")), "refreshed": bool(selfheal.get("refreshed")),
                             "reason": str(selfheal.get("reason") or "")[:80],
                             "signature": str(selfheal.get("signature") or "")[:120],
                             "counts": selfheal.get("counts") or {}}}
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
# ================================================================ ⑬ 눈깜빡 롱폼 자동 컴필레이션 (2026-12-25 NY-B)
def _nyun_views(db) -> dict:
    """눈깜빡 업로드 영상 조회수(YouTube Data API) — 롱폼 편입 자격(1,000회+) 판정용. video_id → 조회수."""
    key = _yt_key(db)
    ch = next((c for c in _channels(db) if str((c or {}).get("key") or "") == "nyunkkambbak"), None)
    if not ch:
        return {}
    uploads = "UU" + str(ch["channel_id"])[2:]
    # 2026-12-25 v1.2(뮤즈 TASK-206 필수 보완 4): nextPageToken 페이지네이션 — 업로드 50개 제한을 없앤다(최대 500편)
    ids, token = [], ""
    while True:
        params = {"part": "contentDetails", "maxResults": 50, "playlistId": uploads}
        if token:
            params["pageToken"] = token
        playlist = _yt("playlistItems", params, key)
        ids += [it.get("contentDetails", {}).get("videoId") for it in playlist.get("items", [])
                if it.get("contentDetails", {}).get("videoId")]
        token = str(playlist.get("nextPageToken") or "")
        if not token or len(ids) >= 500:
            break
    views = {}
    for i in range(0, len(ids), 50):
        data = _yt("videos", {"part": "statistics", "id": ",".join(ids[i:i + 50])}, key)
        for v in data.get("items", []):
            views[str(v.get("id"))] = int((v.get("statistics") or {}).get("viewCount") or 0)
    return views


def handle_compile(ctx: dict) -> dict:
    """longform-nyun-daily — 눈깜빡 대상 쇼츠 누적 길이가 ≥ 480초(8분)면 롱폼 컴필레이션 1편을 만들어
    mp4_reviews(pending · format='longform') 로 올린다(대표님 #mp4 승인 → 기존 업로드). 미달이면 skipped."""
    db, now, run_date = ctx["db"], ctx["now"], str(ctx["run_date"])[:10]
    detail = (ctx.get("slot") or {}).get("detail") or {}
    ch = str(detail.get("channel") or "nyunkkambbak")
    if ch != "nyunkkambbak":
        return {"status": "skipped", "note": f"롱폼 자동 컴필레이션은 눈깜빡 전용 — {ch} 건너뜀", "link": "",
                "evidence": {"channel": ch}}
    try:  # 개발 모드(제작 보류)에서는 무거운 렌더를 돌리지 않는다
        import mw_mode
        if mw_mode.routines_paused():
            return {"status": "skipped", "note": "개발 모드 — 롱폼 컴필레이션 보류", "link": "",
                    "evidence": {"paused": True}}
    except Exception:  # noqa: BLE001
        pass
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import longform_compiler
    try:
        views = _nyun_views(db)
    except Exception as error:  # noqa: BLE001 - YouTube 조회 실패 시 DB 값(없으면 0)으로만 판정
        views = {}
        log("WARN", f"눈깜빡 조회수 조회 실패 — 롱폼 판정은 DB 값만 사용: {type(error).__name__}: {str(error)[:120]}")
    return longform_compiler.maybe_compile(db, views=views, now=now,
                                           slot_key=str(ctx.get("slot_key") or "longform-nyun-daily"))


# ================================================================ ⑭ 네이버 블로그 원자료 자동 등록 (2026-12-26 BR)
def handle_blog_handoff(ctx: dict) -> dict:
    """blog-raw-0900 — 평일 09:00 노션 📝 블로그 원자료함에 원자료 1건(상태=원자료 대기 · 7:3) 자동 등록.
    후보 선정·중복 방지·노션 쓰기는 mw_blog_handoff.handoff 가 한다(이 핸들러는 슬롯 문맥만 넘긴다)."""
    from mw_blog_handoff import handoff
    return handoff(ctx["db"], now=ctx.get("now"), run_date=str(ctx.get("run_date") or "")[:10],
                   slot_key=str(ctx.get("slot_key") or "blog-raw-0900"))


def handle_shop_queue(ctx: dict) -> dict:
    """shop-serial-0100 — 쇼핑 2채널 01:00~05:00 순차 직렬 큐 시작(arm).
    첫 편 1회성 슬롯(shopq-YYYYMMDD-01)만 만들고, 다음 편은 mw_shop_queue.tick 이 '앞 편 완료' 뒤 하나씩 잇는다."""
    from mw_shop_queue import arm
    return arm(ctx["db"], ctx["now"], ctx.get("slot") or {})


_NEWSBF_CHANNELS = ("lighthouse", "vector", "gakkeum")


def handle_news_backfill(ctx: dict) -> dict:
    """news-backfill-1830 — 비쇼핑 4채널 당일 목표(2편) 미달분만 보충 편성 (2026-12-26 정상 운영).

    · 뉴스 3채널: 미달 편수만큼 1회성 뉴스 슬롯 `newsbf-<YYYYMMDD>-<channel>-<n>`(handler news · only_channels [ch] ·
      backfill) 을 등록 → 기존 뉴스 판독→제작회의→[MUSE_NEWS]→뮤즈→muse-news→제작 경로를 그대로 탄다(새 파이프라인 없음).
    · 눈깜빡: 미달 편수만큼 1회성 제작 슬롯 `blinkbf-<YYYYMMDD>-<n>`(handler produce · channel nyunkkambbak ·
      daily_target_guard) 을 등록.
    · 미달 계산에는 진행 중([MUSE_NEWS] 대기 · muse-news/직렬 큐 슬롯)도 포함(mw_daily_target) → 과다 보충 0.
    """
    db, now, run_date = ctx["db"], ctx["now"], str(ctx["run_date"])[:10]
    from mw_daily_target import CHANNEL_NAMES, NONSHOP_CHANNELS, shortfall
    try:
        need = shortfall(db, run_date, NONSHOP_CHANNELS)
    except Exception as error:  # noqa: BLE001 — 집계 실패면 보충하지 않는다(과다 보충 방지)
        return {"status": "partial", "note": f"미달 보충 집계 실패 — 보충 안 함: {type(error).__name__}: {str(error)[:140]}",
                "link": "", "evidence": {"failure_class": "transient", "fail_cause": "daily_target_unavailable"}}
    total_need = sum(int(v or 0) for v in need.values())
    if total_need <= 0:
        return {"status": "skipped", "note": "비쇼핑 4채널 오늘 목표(2편) 모두 달성 — 보충할 미달분 없음", "link": "",
                "evidence": {"need": need, "created": []}}
    minute = int(now.hour) * 60 + int(now.minute)
    day8 = run_date.replace("-", "")
    created, seq = [], 0

    def _insert(key, title, detail, category, sort_no):
        start = min(minute + (seq - 1) * 3, 1430)   # 3분 간격으로 흩어 둔다(한 tick 에 몰려 도는 것 방지)
        db.q("insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
             "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
             + lit(key) + ", 'slot', 'work', '{" + str(now.isoweekday()) + "}', " + str(start) + ", "
             + str(min(start + 60, 1439)) + ", " + lit(title[:120]) + ", " + lit(json.dumps(detail, ensure_ascii=False))
             + "::jsonb, " + lit(category) + ", '루다', '', 30, true, " + str(sort_no) + ", true, " + lit(run_date) + "::date, '{}') "
             "on conflict (slot_key) do nothing")
        created.append(key)

    for ch in _NEWSBF_CHANNELS:
        for n in range(1, int(need.get(ch) or 0) + 1):
            seq += 1
            detail = {"runner": "server", "handler": "news", "only_channels": [ch], "backfill": True,
                      "channel": ch, "channel_name": CHANNEL_NAMES.get(ch, ch),
                      "note": "18:30 미달 보충 — 오늘 목표 2편 중 미달분만"}
            _insert(f"newsbf-{day8}-{ch}-{n}", f"[미달보충] {CHANNEL_NAMES.get(ch, ch)}", detail, "뉴스", 1015 + seq)
    for n in range(1, int(need.get("nyunkkambbak") or 0) + 1):
        seq += 1
        detail = {"runner": "server", "handler": "produce", "channel": "nyunkkambbak", "channel_name": "눈깜빡",
                  "topic": "", "memo": "눈깜빡 체감형 쇼츠 — 착시 도표 자동 선정(전체 공개 이력 미사용 도표 우선)",
                  "link": "", "emergency": True, "daily_target_guard": True, "backfill": True,
                  "note": "18:30 미달 보충 — 눈깜빡 목표 2편 중 미달분"}
        _insert(f"blinkbf-{day8}-{n}", "[미달보충] 눈깜빡", detail, "제작", 1015 + seq)
    note = ("비쇼핑 미달 보충 편성 — 미달 "
            + ", ".join(f"{CHANNEL_NAMES.get(c, c)} {int(v)}" for c, v in need.items() if int(v or 0) > 0)
            + f" → 슬롯 {len(created)}개")
    return {"status": "done", "note": note[:1500], "link": "",
            "evidence": {"need": need, "created": created}}


# ================================================================ ⑬ 전단지 제휴 3차 — 게시·만료·재시도(2026-12-29 FP-4)
def handle_flyer_daily(ctx: dict) -> dict:
    """flyer-daily-1030 — draft 게이트 → ready → 카드·자산 커밋 → 게시(manual_confirm 스위치 ON 일 때만) → 허브 카드 커밋."""
    from mw_flyer_publish import run_daily
    return run_daily(ctx["db"], now=ctx["now"])


def handle_flyer_expire(ctx: dict) -> dict:
    """flyer-expire-0010 — 만료 → expired · 허브 카드 제거 · 상시 재검증 기한(revalidate_due) 처리."""
    from mw_flyer_publish import run_expire
    return run_expire(ctx["db"], now=ctx["now"])


def handle_flyer_tick(ctx: dict) -> dict:
    """flyer-tick — 재시도·재개 전담(저널 복구 · pending_remove/pending_card · 첫 댓글 · stale 회수 · ready 잔류 · queued 소진)."""
    from mw_flyer_publish import run_tick
    return run_tick(ctx["db"], now=ctx["now"])


def handle_flyer_cleanup(ctx: dict) -> dict:
    """2026-12-30 v1.1 FC-7 — flyer-cleanup-0420. 전단지 자산 청소(스위치 없음=dry-run · 7일 유예 · Pinterest 30일 유예 · 1커밋)."""
    from mw_flyer_cleanup import run_cleanup
    return run_cleanup(ctx["db"], now=ctx["now"])


def handle_flyer_plan(ctx: dict) -> dict:
    """2026-12-30 v1.1 FC-7 — flyer-plan-0740. 하루 배분 큐(Threads A/B · Pinterest · Tistory · Naver 월·수·금) · 지난 assigned_on 재배정 · 외부 게시 0."""
    from mw_flyer_plan import run_plan
    return run_plan(ctx["db"], now=ctx["now"])


def handle_flyer_pinterest(ctx: dict) -> dict:
    """2026-12-30 v1.1 2차 RH-1 — flyer-feed-0750. Pinterest RSS 2.0 feed.xml 갱신(배정 0건이면 변경 0 · 1커밋 · Pages 200)."""
    from mw_flyer_pinterest import run_pinterest
    return run_pinterest(ctx["db"], now=ctx["now"])


def handle_flyer_tistory(ctx: dict) -> dict:
    """2026-12-30 v1.1 2차 RH-1 — tistory-1300. 티스토리 배정 전건 순차(2027-01-02 C-3 · 집 서버 로컬 Chrome · 세션 없으면 skipped)."""
    from mw_flyer_tistory import run_tistory
    return run_tistory(ctx["db"], now=ctx["now"])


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
    "shop23": handle_shop23,
    "mini_night": handle_mini_night,
    "cabinet_check": handle_cabinet_check,
    "compile": handle_compile,
    "blog_handoff": handle_blog_handoff,
    "shop_queue": handle_shop_queue,
    "news_backfill": handle_news_backfill,
    "flyer_daily": handle_flyer_daily,
    "flyer_expire": handle_flyer_expire,
    "flyer_tick": handle_flyer_tick,
    "flyer_cleanup": handle_flyer_cleanup,
    "flyer_plan": handle_flyer_plan,
    "flyer_pinterest": handle_flyer_pinterest,
    "flyer_tistory": handle_flyer_tistory,
}
