# -*- coding: utf-8 -*-
"""mw_sns_post.py — 홍보팀 Threads 자동 게시 모듈 (모아 #9db7cc80, 2026-12-20)

하는 일:
1) validate_draft() - SNS 초안 유효성 검사(길이·1인칭 체험담·가격·링크 등)
2) post_to_threads() - Playwright로 Threads에 실제 게시 시도
3) post_pending_sns() - mw_routines.tick()에서 호출되는 주 게시 루프
4) AI 1차 검수 + 대표 승인 게이트 (임시 안정화 기간)
   · 2026-12-26 P2: 스위치 post.switches.sns — OFF(수동·기본)=승인 글만 게시 · ON(자동)=검수 PASS pending 자동 승인·게시
   · 2026-12-29 TF: Threads 본문 링크 0(validate_draft 'body_link' 반려) → 첫 번째 자기 댓글(first_comment)에
     추적 링크 + 대가성 고지. _finish_post 가 publish_threads_text(..., row['first_comment']) 로 게시·기록한다.
   · 2026-12-30 PPAUSE: 스위치 lab_settings 'sns.product_pause' {"v":1,"paused":true} — 일반 상품 제휴(내수·직구)
     광고 행(kind='ad' · 전단지·여행 아님)만 후보 SQL(draft·pending·approved)과 _finish_post·--post CLI 에서 뺀다.
     daily(일상·정보) · 전단지 광고(source='flyer' · content_type flyer/travel)는 그대로 게시된다. 못 읽으면 중지(fail-closed).

연결:
- mw_routines.tick() → post_pending_sns() 매 tick 호출
- mw_sns.py 생성 초안 → 이 모듈이 실제 게시 담당
- #mp4 결재함 → sns_review_decide RPC 호출
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import psutil
from playwright.sync_api import sync_playwright

from mw_core import KST, lit, log, proc_flags
from mw_gemini import call_gemini
from mw_messages import insert_reply


def _jsonb(value) -> str:
    """Convert Python value to Postgres JSONB literal."""
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"

# 상수
MIN_GAP_MIN = 5
MAX_TRIES = 3
PROFILE_DIR = os.environ.get("LAB_SNS_PROFILE_DIR") or r"D:\LabStudio\chrome-sns-profile"
APPROVAL_GATE = os.environ.get("LAB_SNS_APPROVAL_GATE", "1").strip() == "1"  # 임시 안정화 기간 기본 ON
AI_REVIEW_MODEL = "gemini-3.5-flash-lite"  # mw_sns.GEMINI_MODELS 와 동일 계열

# ---------------------------------------------------------------- 오디오·AI 검수
def video_has_audio(path: str) -> bool:
    """ffprobe 로 오디오 스트림 유무 확인 — ffprobe 없음/오류는 False."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=20, **proc_flags())  # 2026-12-26 CNW-1: 숨은 콘솔 창 방지
    except Exception:
        return False
    if out.returncode != 0:
        return False
    return "audio" in (out.stdout or "").lower()


def _video_path_of(row: dict) -> str:
    kind = str(row.get("kind") or "")
    if kind not in ("video", "shorts", "reel"):
        return ""
    for key in ("video_path", "media_path", "file_path", "path"):
        if row.get(key):
            return str(row[key])
    return ""


REVIEW_PERSONA = (
    "너는 한국어 SNS(Threads) 게시 전 검수자다. "
    "아래 초안이 그대로 게시돼도 되는지 심사해 JSON 하나만 출력하라."
)


def _extract_json(text: str):
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i:j + 1])
    except Exception:
        return None


def ai_review_draft(row: dict) -> dict | None:
    """마크(내용·톤)·모아(금기·대가성·링크) 1차 AI 검수 — 통과 dict 또는 None(파싱/호출 실패)."""
    payload = {
        "kind": row.get("kind") or "",
        "topic": row.get("topic") or "",
        "body": row.get("body") or "",
        "first_comment": row.get("first_comment") or "",
        "link_url": row.get("link_url") or "",
        "channel": row.get("channel") or "",
    }
    user_text = (
        "검사 항목:\n"
        "(a) 허위·과장·효과 보장·근거 없는 수치 없음\n"
        "(b) 1인칭 체험담('제가 해봤어요'·'덕분에') 없음\n"
        "(c) 존댓말·담백한 톤 유지\n"
        "(d) daily 는 가격·상품명·URL·구매 유도 없음 / ad 는 대가성 문구가 본문 첫 줄('수수료' 포함) + 본문에 URL(링크) 0개 · first_comment 에 link_url·대가성 문구 포함\n"
        "(e) 해시태그 개수: 초안 kind 에 맞는 상한(daily 2개 · ad 3개)만 적용한다. 상한을 넘을 때만 fail (예: ad 초안의 해시태그 3개는 통과). "
        "daily 기준을 ad 에 적용하지 않는다.\n"
        "(f) topic·body 모순 없음\n"
        "(g) ad 대가성 문구 판매처 일치: channel 이 commafinds(알리)면 '알리익스프레스 어필리에이트' 문구, "
        "comma(쿠팡)면 '쿠팡 파트너스' 문구여야 한다(다른 판매처 문구면 fail)\n\n"
        "출력 JSON 형식: {\"pass\": true|false, \"summary\": \"한 문장\", \"issues\": [\"...\"]}\n\n"
        "초안:\n" + json.dumps(payload, ensure_ascii=False)
    )
    try:
        raw = call_gemini(AI_REVIEW_MODEL, REVIEW_PERSONA, user_text)
    except Exception:
        return None
    data = _extract_json(raw)
    if not isinstance(data, dict):
        return None
    passed = data.get("pass")
    if isinstance(passed, str):
        passed = passed.strip().lower() in ("true", "1", "yes", "pass")
    if not isinstance(passed, bool):
        return None
    issues = data.get("issues")
    if not isinstance(issues, list):
        issues = [str(issues)] if issues else []
    return {
        "at": datetime.now(KST).isoformat(),
        "model": AI_REVIEW_MODEL,
        "by": "마크·모아 (Gemini flash-lite)",
        "pass": passed,
        "summary": str(data.get("summary") or "").strip(),
        "issues": [str(x) for x in issues][:20],
    }


# ---------------------------------------------------------------- 페이지 분류
def classify_page(url: str, text: str) -> str:
    """Threads 페이지 상태 분류 — needs_login | captcha | ok."""
    url = (url or "").lower()
    text = (text or "").lower()
    if "login" in url or "log in" in text or "로그인" in text:
        return "needs_login"
    if "challenge" in url or "보안 확인" in text or "captcha" in text or "verify" in text:
        return "captcha"
    return "ok"

# ---------------------------------------------------------------- 초안 검증
def _body_has_link(text: str) -> bool:
    """본문(캡션)에 외부 링크가 있는지 — 2026-12-29 SG: http(s)://·www. 외에 스킴 없는 맨 도메인(bitl.bz · hub.html ·
    naver.com · *.co.kr …)까지 잡는다(mw_meta_api._threads_has_link 와 같은 규칙 · 오탐 방지 포함)."""
    from mw_meta_api import _threads_has_link
    return bool(_threads_has_link(text))


def _has_ad_disclosure(text: str) -> bool:
    """대가성 고지 문구가 있는지 — '수수료' + 판매처·제휴 표시(파트너스·어필리에이트·큐레이터·소문내기·제휴·대가)."""
    s = str(text or "")
    return "수수료" in s and any(m in s for m in ("파트너스", "어필리에이트", "큐레이터", "소문내기", "제휴", "대가",
                                                    "커넥트", "쇼핑메이트"))


def validate_draft(row: dict) -> tuple[bool, str]:
    """SNS 초안 유효성 검사 — (ok: bool, reason: str)."""
    body = str(row.get("body") or "")
    link = str(row.get("link_url") or "")
    kind = str(row.get("kind") or "")
    
    # 공통 검사
    if len(body) < 30 or len(body) > 700:
        return False, "length"
    
    # 일상(daily) 추가 검사
    if kind == "daily":
        if _body_has_link(body):   # 2026-12-29 SG — www.·맨 도메인까지(기존 http(s):// 만 검사)
            return False, "url"
        if re.search(r"(제가|저는|저도)[^.]{0,25}(해봤|써봤|먹어봤|사봤|좋았|만족)", body) or "덕분에" in body:
            return False, "first_person"
        if re.search(r"[0-9]{1,3}(,[0-9]{3})*\s*원", body):
            return False, "price"
        if "수수료를 받습니다" in body:
            return False, "disclosure"
        if len(re.findall(r"#\w+", body)) >= 3:
            return False, "hashtags"
    
    # 광고(ad) 추가 검사 — 2026-12-29 TF: 본문 링크 0 · 대가성 고지 첫 줄 → 첫 번째 자기 댓글(first_comment)에 추적 링크 + 대가성 고지
    elif kind == "ad":
        if _body_has_link(body):   # 2026-12-29 SG — 맨 도메인까지 본문 링크 0
            return False, "body_link"
        if not _has_ad_disclosure(body):
            return False, "no_disclosure"
        first_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
        # 2026-12-29 TF — 대가성 고지는 본문 첫 줄(더보기 전)에 — 고지 줄이 맨 앞에서 시작해야 한다
        if not _has_ad_disclosure(first_line) or not first_line.startswith(("※", "이 포스팅은", "본 포스팅은")):
            return False, "disclosure_not_first"
        note = str(row.get("first_comment") or "")
        if not note:
            return False, "no_first_comment"
        if not link or link not in note:
            return False, "first_comment_no_link"
        if not _has_ad_disclosure(note):
            return False, "first_comment_no_disclosure"
        if len(re.findall(r"#\w+", body)) >= 4:   # 2026-12-25 SHP — AD_PERSONA '해시태그 최대 3개' 코드 가드
            return False, "hashtags"
    
    return True, ""

# ---------------------------------------------------------------- 중복 주제 검사
def is_duplicate_topic(db, topic: str, now: datetime, channel: str | None = None) -> bool:
    """같은 주제가 최근 14일 내에 게시되었는지 확인.
    channel 을 주면 같은 Meta SNS 계정의 채널 묶음(comma·gakkeum / commafinds)에서만 본다 — 계정별 7:3 (2026-12-25 AZ).
    Threads 초안 전용이다 — platform='threads' 만 본다(Instagram 릴스 기록 platform='instagram'·kind='reels' 는 세지 않는다 · 2026-12-26 IR)."""
    if not topic:
        return False
    scope = ""
    if channel:
        try:
            from mw_sns import account_channels
            channels = account_channels(channel)
        except Exception:  # noqa: BLE001 - 매핑을 못 읽으면 그 채널만 본다
            channels = (str(channel),)
        scope = " and channel in (" + ", ".join(lit(c) for c in channels) + ")"
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select 1 from public.sns_logs "
           "where status = 'posted' and platform = 'threads' and topic = " + lit(topic) + scope +
           " and created_at > " + lit((now - timedelta(days=14)).isoformat()) + " limit 1) x")
    rows = db.q(sql)
    return bool(rows and rows[0].get("rows"))

# ---------------------------------------------------------------- Threads 게시
def _threads_handle(channel: str = "comma") -> str:
    """채널별 Threads 핸들(@ 제외) — mw_channel_config.CHANNEL_SNS 우선."""
    try:
        from mw_channel_config import CHANNEL_SNS
        handle = str((CHANNEL_SNS.get(channel) or {}).get("handle") or "")
    except Exception:
        handle = ""
    if not handle and str(channel or "") == "comma":
        handle = "@comma.seat"
    return handle.strip().lstrip("@")


def _profile_post_url(ctx, channel: str, text: str) -> str:
    """프로필 페이지에서 방금 올린 본문 앞부분과 매칭되는 최신 글 /post/ 링크 찾기."""
    handle = _threads_handle(channel)
    needle = re.sub(r"\s+", " ", str(text or "")).strip()[:30]
    if not handle or len(needle) < 8:
        return ""
    page = None
    try:
        page = ctx.new_page()
        for _ in range(3):
            try:
                page.goto("https://www.threads.com/@" + handle, timeout=45000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
            except Exception:
                page.wait_for_timeout(2000)
                continue
            found = page.evaluate(
                """([h, n]) => {
                  const seen = new Set();
                  for (const a of document.querySelectorAll("a[href*='/post/']")) {
                    const m = (a.href || "").match(/\\/post\\/([A-Za-z0-9_-]+)/);
                    if (!m || seen.has(m[1])) continue;
                    seen.add(m[1]);
                    let el = a, t = "";
                    for (let i = 0; i < 12 && el; i++) {
                      el = el.parentElement;
                      if (!el) break;
                      t = (el.innerText || "").replace(/\\s+/g, " ").trim();
                      if (t.length >= 40) break;
                    }
                    if (t.includes(n)) return "https://www.threads.com/@" + h + "/post/" + m[1];
                  }
                  return "";
                }""",
                [handle, needle],
            )
            if found:
                return str(found)
            page.wait_for_timeout(2000)
    except Exception:
        return ""
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass
    return ""


def _confirm_post_result(page, ctx, channel: str, text: str) -> dict:
    """게시 클릭 뒤 판정 — /post/<id> 이동·홈(threads.com) 이동 모두 정상 진행으로 본다."""
    deadline = time.monotonic() + 30
    home_seen = False
    while time.monotonic() < deadline:
        cur = page.url or ""
        if re.search(r"/post/[A-Za-z0-9_-]+", cur):
            return {"ok": True, "url": cur.split("?")[0], "verified": "post_url"}
        if re.match(r"^https://(www\.)?threads\.com/?$", cur):
            home_seen = True
            break
        try:
            page.wait_for_timeout(500)
        except Exception:
            break
    if home_seen:
        found = _profile_post_url(ctx, channel, text)
        if found:
            return {"ok": True, "url": found, "verified": "profile"}
        handle = _threads_handle(channel) or "comma.seat"
        return {"ok": True, "url": "https://www.threads.com/@" + handle, "verified": "home_redirect"}
    return {"ok": False, "error": "post_confirm_timeout"}


def post_to_threads(text: str, channel: str = "comma") -> dict:
    """Playwright로 Threads에 게시 시도 — 결과 dict.
    2026-12-29 SG — browser 대체 경로도 본문 링크 0 가드: 링크(맨 도메인 포함)가 있으면 브라우저를 열지 않고 blocked."""
    if _body_has_link(text):
        return {"ok": False, "blocked": "body_has_link", "error": "body_has_link"}
    if not os.path.isdir(PROFILE_DIR):
        return {"ok": False, "blocked": "needs_login"}
    
    start = time.monotonic()
    deadline = start + 150  # 전체 150초 제한
    
    try:
        with sync_playwright() as p:
            for attempt in range(2):  # 프로필 잠김 시 1회 재시도
                try:
                    ctx = p.chromium.launch_persistent_context(
                        user_data_dir=PROFILE_DIR,
                        channel="chrome",
                        headless=True,
                        locale="ko-KR",
                        viewport={"width": 1280, "height": 900}
                    )
                    break
                except Exception as e:
                    if attempt == 0 and any(w in str(e) for w in [
                        "TargetClosedError", "ProcessSingleton", "already in use", "lock", "잠금"
                    ]):
                        # 크롬 프로세스 강제 종료 후 재시도
                        for proc in psutil.process_iter():
                            try:
                                if ("chrome" in proc.name().lower() or "chromium" in proc.name().lower()) and \
                                   PROFILE_DIR in " ".join(proc.cmdline()):
                                    proc.kill()
                            except (psutil.NoSuchProcess, psutil.AccessDenied):
                                pass
                        time.sleep(2)
                        continue
                    return {"ok": False, "error": "profile_locked"}
            
            page = ctx.new_page()
            try:
                page.goto(
                    "https://www.threads.com/intent/post?text=" + urllib.parse.quote(text),
                    timeout=90000,
                    wait_until="domcontentloaded"
                )
                
                # 페이지 상태 확인
                status = classify_page(page.url, page.inner_text("body")[:4000])
                if status != "ok":
                    return {"ok": False, "blocked": status}
                
                # 게시 버튼 클릭
                clicked = False
                for btn in [
                    "div[role='button']:has-text('게시')",
                    "button:has-text('게시')", 
                    "div[role='button']:has-text('Post')"
                ]:
                    try:
                        page.locator(btn).first.click(timeout=15000)
                        clicked = True
                        break
                    except Exception:
                        continue
                if not clicked:
                    return {"ok": False, "error": "post_button_not_found"}
                
                # 게시 완료 확인 — /post/ 이동·홈(threads.com) 이동 모두 정상 진행으로 본다
                return _confirm_post_result(page, ctx, channel, text)
                
            finally:
                try:
                    page.close()
                except Exception:
                    pass
                try:
                    ctx.close()
                except Exception:
                    pass
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    finally:
        if time.monotonic() > deadline:
            return {"ok": False, "error": "deadline_exceeded"}

# ---------------------------------------------------------------- 후보 쿼리
# 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 게시 일시 중지(lab_settings 'sns.product_pause')
#   중지 중에는 상품 광고(kind='ad' · 전단지·여행 아님) 행만 후보 SQL 에서 뻔다.
#   daily(일상·정보) · 전단지 광고(source='flyer' · content_type flyer/travel) · 그 밖의 행은 그대로 통과한다.
#   스위치를 못 읽으면 중지(fail-closed) — 게시하지 않는다.
def product_sns_paused_guard(db) -> bool:
    """2026-12-30 PPAUSE — mw_settings.product_sns_paused 래퍼. 못 읽으면 True(중지 · fail-closed)."""
    try:
        from mw_settings import product_sns_paused
        return bool(product_sns_paused(db))
    except Exception as error:  # noqa: BLE001 - 스위치 확인 실패 = 상품 광고 게시 보류
        log("WARN", f"[상품 제휴 중지 스위치] 확인 실패 — 상품 광고 게시 보류: {str(error)[:120]}")
        return True


def product_pause_sql() -> str:
    """2026-12-30 PPAUSE — 후보 SQL 에 붙는 상품 광고 제외 조건(아니면 "")."""
    return ("and not (kind = 'ad' and coalesce(source,'') <> 'flyer' "
            "and coalesce(evidence->>'content_type','') not in ('flyer','travel')) ")


def is_product_ad_row(row: dict) -> bool:
    """2026-12-30 PPAUSE — 일반 상품 제휴 광고 행인가 — kind='ad' 이고 전단지·여행이 아닌 것.
    전단지(source='flyer' 또는 evidence.content_type 이 flyer/travel) · 일상(daily)은 False."""
    r = row or {}
    if str(r.get("kind") or "") != "ad":
        return False
    if str(r.get("source") or "") == "flyer":
        return False
    ev = r.get("evidence") if isinstance(r.get("evidence"), dict) else {}
    return str(ev.get("content_type") or "") not in ("flyer", "travel")


def candidate_sql(run_date: str, exclude_product: bool = False) -> str:
    """게시 후보 조회 SQL — selfcheck 검증용.
    2026-12-30 PPAUSE — exclude_product=True(일반 상품 제휴 SNS 일시 중지)면 상품 광고 행을 후보에서 뻔다."""
    return (f"select id::text, slot_key, channel, platform, kind, topic, body, coalesce(first_comment,'') as first_comment, link_url, source, "
            f"coalesce(evidence,'{{}}'::jsonb) as evidence from public.sns_logs "
            f"where status='draft' and platform='threads' and kind in ('daily','ad') "
            f"and ( (source='routine' and evidence->>'run_date' = {lit(run_date)}) "
            f"or (source='followup' and (created_at at time zone 'Asia/Seoul')::date = {lit(run_date)}::date) ) "
            f"and coalesce((evidence->>'post_tries')::int, 0) < 3 "
            + (product_pause_sql() if exclude_product else "") +
            f"order by created_at asc limit 1")


def approved_sql(run_date: str, exclude_product: bool = False) -> str:
    """대표 승인(approved) 게시 대기 후보 조회 SQL.
    2026-12-30 PPAUSE — exclude_product=True 면 상품 광고 행을 후보에서 뻔다(일상·전단지는 그대로)."""
    return (f"select id::text, slot_key, channel, platform, kind, topic, body, coalesce(first_comment,'') as first_comment, link_url, source, "
            f"coalesce(evidence,'{{}}'::jsonb) as evidence from public.sns_logs "
            f"where status='approved' and platform='threads' and kind in ('daily','ad') "
            f"and ( (source='routine' and evidence->>'run_date' = {lit(run_date)}) "
            f"or (source='followup' and (created_at at time zone 'Asia/Seoul')::date = {lit(run_date)}::date) ) "
            + (product_pause_sql() if exclude_product else "") +
            f"order by created_at asc limit 1")


def pending_sql(run_date: str, exclude_product: bool = False) -> str:
    """2026-12-26 P2 — 자동 게시 후보: 대표 승인 대기(pending) threads 글(오늘 것만 — approved_sql 과 같은 창).
    2026-12-30 PPAUSE — exclude_product=True 면 상품 광고 행을 후보에서 뻔다."""
    return (f"select id::text, slot_key, channel, platform, kind, topic, body, coalesce(first_comment,'') as first_comment, link_url, source, "
            f"coalesce(evidence,'{{}}'::jsonb) as evidence from public.sns_logs "
            f"where status='pending' and platform='threads' and kind in ('daily','ad') "
            f"and ( (source='routine' and evidence->>'run_date' = {lit(run_date)}) "
            f"or (source='followup' and (created_at at time zone 'Asia/Seoul')::date = {lit(run_date)}::date) ) "
            + (product_pause_sql() if exclude_product else "") +
            f"order by created_at asc limit 10")


def _gap_ok(db, now: datetime) -> bool:
    last_at = db.q("select coalesce(max((evidence->'post'->>'at')::timestamptz), null) as last_at "
                   "from public.sns_logs where status='posted'")
    if last_at and isinstance(last_at, list) and last_at[0].get("last_at"):
        last = datetime.fromisoformat(str(last_at[0]["last_at"])).astimezone(KST)
        if (now - last) < timedelta(minutes=MIN_GAP_MIN):
            return False
    return True


def _skip_row(db, row: dict, decision: str, extra: dict | None = None) -> None:
    ev = {"decision": decision}
    if extra:
        ev.update(extra)
    db.q(f"update public.sns_logs set status='skipped', evidence=coalesce(evidence,'{{}}'::jsonb) || "
         f"{_jsonb(ev)} where id={lit(row['id'])}")


def _notify_ai_rejected(db, row: dict, now: datetime, review: dict) -> None:
    try:
        already = db.q(
            "select 1 from public.sns_logs where evidence->>'decision'='skipped_ai_review' "
            "and evidence->>'rejected_date'=" + lit(now.date().isoformat()) +
            " and id<>" + lit(row.get("id")) + " limit 1")
    except Exception:
        already = []
    if already:
        return
    summary = str((review or {}).get("summary") or "사유 미상")[:300]
    try:
        insert_reply(db, "ruda", f"[홍보] SNS 초안 1차 검수 반려 — {summary}", None)
    except Exception:
        pass


def _review_failure(db, row: dict, now: datetime) -> int:
    ev = row.get("evidence") or {}
    tries = int(ev.get("review_error_tries") or 0) + 1
    patch = {"review_error_tries": tries}
    if tries >= 3:
        patch["review_error"] = {"at": now.isoformat(), "model": AI_REVIEW_MODEL, "tries": tries}
    db.q(f"update public.sns_logs set evidence=coalesce(evidence,'{{}}'::jsonb) || "
         f"{_jsonb(patch)} where id={lit(row['id'])}")
    return 0


# ---------------------------------------------------------------- 7:3 광고 게시 lease (2026-12-29 FP)
AD_SLOT_KEY = "commafinds"          # flyer_ad_slot.key — 전단지(flyer_ad_claim)와 광고(ad) 공용 7:3 lease
AD_SLOT_TTL_SECONDS = 900           # lease 15분 — 최악 게시 창(영상 대기 최대 600초 + 첫 댓글 대기·재시도)을 덮는다 · flyer_ad_claim 과 같은 값(2026-12-29 v1.1 뮤즈 TASK-429 보완)


def _ad_slot_acquire(db) -> str:
    """광고 게시(kind='ad') 전 7:3 lease 획득 — flyer_ad_slot 1행(key='commafinds' · 최대 15분).
    단일 SQL(ON CONFLICT ... DO UPDATE ... WHERE expires_at < now())로 원자적 — 살아 있는 lease 가 있으면 '' (다음 tick 에 다시).
    전단지(flyer_ad_claim)와 같은 lease 를 쓴다: 확인과 게시 사이에 다른 광고가 끼어 3을 넘는 경합 0."""
    token = str(uuid.uuid4())
    sql = ("insert into public.flyer_ad_slot (key, holder_token, expires_at, updated_at) values ("
           + lit(AD_SLOT_KEY) + ", '" + token + "'::uuid, now() + interval '" + str(AD_SLOT_TTL_SECONDS) + " seconds', now()) "
           "on conflict (key) do update set holder_token = excluded.holder_token, expires_at = excluded.expires_at, updated_at = now() "
           "where public.flyer_ad_slot.expires_at < now() returning holder_token::text as token")
    try:
        rows = db.q(sql)
    except Exception as error:  # noqa: BLE001 - lease 확인 실패 = 게시하지 않는다(fail-closed)
        log("WARN", f"[홍보] 7:3 lease 확인 실패 — 이번 tick 광고 게시 보류: {str(error)[:120]}")
        return ""
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and rows[0].get("token"):
        return str(rows[0]["token"])
    return ""


def _ad_slot_release(db, token: str) -> None:
    """lease 해제(내 토큰만) — 실패해도 TTL(15분)로 풀린다."""
    if not token:
        return
    tok = str(token).replace("'", "")
    try:
        db.q("delete from public.flyer_ad_slot where key = " + lit(AD_SLOT_KEY) + " and holder_token = '" + tok + "'::uuid")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[홍보] 7:3 lease 해제 실패(TTL 만료 대기): {str(error)[:120]}")


def _finish_post(db, row: dict, now: datetime) -> int:
    from mw_meta_api import publish_mode, publish_threads_text
    mode = publish_mode()
    kind = str(row.get("kind") or "")
    # 2026-12-30 PPAUSE — 최종 가드: 일반 상품 제휴 SNS 일시 중지 중에는 상품 광고 행을 게시하지 않는다(일상·전단지·전단지 광고는 그대로)
    if is_product_ad_row(row) and product_sns_paused_guard(db):
        log("INFO", f"[홍보] 일반 상품 제휴 SNS 일시 중지 — 게시 보류: {str(row.get('topic') or '')[:60]}")
        return 0
    fc_note = str(row.get("first_comment") or "").strip()
    if kind != "ad":
        fc_note = ""                 # 2026-12-29 TF — 첫 댓글(링크 + 대가성 고지)은 광고(ad) 행에만 단다
    if kind == "ad":
        # 2026-12-29 TF — 게시 직전 최종 가드(validate_draft 를 거치지 않은 승인·수동 행 포함):
        #   첫 댓글에 링크·대가성 고지가 없거나 API 모드가 아니면 본문도 게시하지 않는다(blocked · API 호출 0)
        link_url = str(row.get("link_url") or "").strip()
        why = ""
        if not fc_note:
            why = "first_comment_missing"
        elif not link_url or link_url not in fc_note:
            why = "first_comment_no_link"
        elif not _has_ad_disclosure(fc_note):
            why = "first_comment_no_disclosure"
        elif mode != "api":
            why = "first_comment_requires_api"
        if why:
            try:
                insert_reply(db, "ruda", f"[홍보] Threads 광고 게시 차단 — {str(row.get('topic') or '')[:80]} · {why}", None)
            except Exception:  # noqa: BLE001 - 알림 실패가 차단 기록을 막지 않는다
                pass
            db.q(f"update public.sns_logs set status='blocked', evidence=coalesce(evidence,'{{}}'::jsonb) || "
                 f"{_jsonb({'blocked': why, 'blocked_at': now.isoformat()})} where id={lit(row['id'])}")
            log("WARN", f"[홍보] Threads 광고 게시 차단 {why} — {str(row.get('topic') or '')[:60]}")
            return 1
    ad_slot_token = ""
    if kind == "ad":
        # 2026-12-29 FP — 광고 게시 전 7:3 lease(flyer_ad_slot) 획득 — 사용 중이면 이번 tick 은 게시하지 않는다(시도 횟수 안 씀)
        ad_slot_token = _ad_slot_acquire(db)
        if not ad_slot_token:
            log("INFO", f"[홍보] 7:3 lease 사용 중 — 광고 게시 보류(다음 tick): {str(row.get('topic') or '')[:60]}")
            return 0
    try:
        if mode == "api":      # 2026-12-25 MA — 브라우저(chrome-sns-profile) → Meta 공식 API(Threads)
            # 2026-12-29 TF — 본문(링크 0) 게시 뒤 첫 번째 자기 댓글(first_comment: 추적 링크 + 대가성 고지) 자동 게시
            result = publish_threads_text(row.get("channel") or "comma", row.get("body") or "", fc_note)
            result.setdefault("method", "meta_api")
        else:
            result = post_to_threads(row["body"], row.get("channel") or "comma")
            result.setdefault("method", "playwright")
    finally:
        if ad_slot_token:
            _ad_slot_release(db, ad_slot_token)
    tries = int((row.get("evidence") or {}).get("post_tries") or 0) + 1

    if result.get("ok"):
        post_ev = {"at": now.isoformat(), "url": result["url"], "method": result.get("method") or "playwright",
                   "verified": result.get("verified", "")}
        for key in ("media_id", "container_id"):
            if result.get(key):
                post_ev[key] = result[key]
        fc = result.get("first_comment") if isinstance(result.get("first_comment"), dict) else None
        if fc:
            post_ev["first_comment"] = {k: fc.get(k) for k in ("ok", "media_id", "url", "attempts", "error", "text")
                                        if fc.get(k) is not None}
            if not fc.get("ok"):
                log("WARN", f"[홍보] Threads 첫 댓글 게시 실패 — 본문은 게시됨(재게시 금지): "
                            f"{str(row.get('topic') or '')[:60]} · {str(fc.get('error') or '')[:120]}")
                try:
                    insert_reply(db, "ruda", f"[홍보] Threads 첫 댓글 게시 실패 — {str(row.get('topic') or '')[:80]} · "
                                             f"본문은 게시됨(재게시 금지) · {str(fc.get('error') or '')[:120]}", None)
                except Exception:  # noqa: BLE001 - 알림 실패가 게시 기록을 막지 않는다
                    pass
        db.q(f"update public.sns_logs set status='posted', posted_url={lit(result['url'])}, "
             f"evidence=evidence || {_jsonb({'post': post_ev})} "
             f"where id={lit(row['id'])}")
    elif result.get("blocked"):
        # 동일 사유 24시간 내 알림 여부 확인
        alerted = db.q(f"select 1 from public.sns_logs where platform='threads' and "
                       f"channel={lit(row.get('channel') or '')} and "
                       f"evidence->>'blocked'={lit(result['blocked'])} and "
                       f"(evidence->>'alerted_at')::timestamptz > now() - interval '24 hours' limit 1")
        ev = {"blocked": result["blocked"], "manual": result.get("manual") or [
            f"서버 크롬 프로필({PROFILE_DIR}) threads.com 1회 로그인 필요"
        ]}
        if not alerted:
            ev["alerted_at"] = now.isoformat()
            insert_reply(db, "ruda", result.get("alert") or (
                f"[홍보] Threads 자동 게시 막힘 — {result['blocked']}. "
                f"서버 크롬 프로필({PROFILE_DIR}) threads.com 로그인이 필요합니다."), None)
        db.q(f"update public.sns_logs set status='blocked', evidence=coalesce(evidence,'{{}}'::jsonb) || "
             f"{_jsonb(ev)} where id={lit(row['id'])}")
    else:
        ev = {"post_tries": tries, "post_error": result.get("error")}
        if tries >= MAX_TRIES:
            db.q(f"update public.sns_logs set status='failed', evidence=coalesce(evidence,'{{}}'::jsonb) || "
                 f"{_jsonb(ev)} where id={lit(row['id'])}")
        else:
            db.q(f"update public.sns_logs set evidence=coalesce(evidence,'{{}}'::jsonb) || "
                 f"{_jsonb(ev)} where id={lit(row['id'])}")

    return 1


# ---------------------------------------------------------------- 주 게시 루프
def _meta_tick(db, now) -> None:
    """2026-12-25 MA — Meta API 주기 점검(오늘의 한 장 카드뉴스 캐러셀 게시 — 토큰 자동 연장은 mw_selfheal)."""
    try:
        from mw_meta_api import tick as meta_tick
        meta_tick(db, now)
    except Exception as error:  # noqa: BLE001 - 부가 점검이 본 게시 흐름을 막지 않는다
        log("WARN", f"[Meta API] 주기 점검 오류: {str(error)[:160]}")


# ---------------------------------------------------------------- SNS 자동 승인 (2026-12-26 P2 — 스위치 ON=자동)
def auto_sns_issue(row: dict) -> str:
    """SNS 자동 게시 게이트 — 통과면 '' · 아니면 보류 사유(짧은 한국어).

    AI 검수 pass=true + issues 0 + 정책 검증(validate_draft) PASS 가 모두 맞아야 한다.
    ad 글은 링크 확인(evidence.link_check.ok)이 False 면 자동으로 올리지 않는다(수동 몫)."""
    ev = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
    rev = ev.get("review") if isinstance(ev.get("review"), dict) else {}
    if rev.get("pass") is not True:
        return "AI 검수 통과 아님"
    issues = rev.get("issues")
    if not isinstance(issues, list) or len(issues) > 0:
        return "AI 검수 지적 있음"
    try:
        valid, reason = validate_draft(row)
    except Exception:  # noqa: BLE001 - 정책 검증을 못 하면 올리지 않는다
        return "정책 검증 오류"
    if not valid:
        return "정책 검증 실패(" + str(reason) + ")"
    lc = ev.get("link_check") if isinstance(ev.get("link_check"), dict) else {}
    if str(row.get("kind") or "") == "ad" and lc.get("ok") is False:
        return "링크 확인 실패"
    return ""


def _auto_approve_pending_sns(db, run_date: str, now: datetime) -> int:
    """SNS 자동 게시 스위치 ON(자동) — AI 검수 pass + issues 0 + 정책 검증 PASS 인 pending 1건을 approved 로 올린다.
    조건 미달·최근 14일 같은 주제(중복)·링크 확인 실패는 pending 그대로 두고 evidence.auto_hold 에 사유만 남긴다."""
    try:
        rows = db.q(pending_sql(run_date, exclude_product=product_sns_paused_guard(db)))
    except Exception as error:  # noqa: BLE001 - 조회 실패면 이번 tick 자동 승인 없음(수동 흐름은 그대로)
        log("WARN", f"[SNS 자동 승인] pending 조회 실패: {str(error)[:140]}")
        return 0
    for row in (rows if isinstance(rows, list) else []):
        if not isinstance(row, dict) or not row.get("id"):
            continue
        why = auto_sns_issue(row)
        if not why:
            try:
                if is_duplicate_topic(db, row.get("topic"), now, row.get("channel")):
                    why = "최근 14일 같은 주제 게시됨"
            except Exception:  # noqa: BLE001 - 중복 확인 실패면 올리지 않는다
                why = "중복 확인 실패"
        if why:
            try:
                db.q(f"update public.sns_logs set evidence=coalesce(evidence,'{{}}'::jsonb) || "
                     f"{_jsonb({'auto_hold': {'at': now.isoformat(), 'reason': why[:120]}})} where id={lit(row['id'])} "
                     f"and coalesce(evidence->'auto_hold'->>'reason','') <> {lit(why[:120])}")
            except Exception:  # noqa: BLE001 - 사유 기록 실패가 자동 승인을 막지 않는다
                pass
            continue
        claimed = db.q(f"update public.sns_logs set status='approved', evidence=coalesce(evidence,'{{}}'::jsonb) || "
                       f"{_jsonb({'auto_approved': True, 'auto_approved_at': now.isoformat(), 'auto_approved_by': '자동 스위치', 'auto_hold': None})} "
                       f"where id={lit(row['id'])} and status='pending' returning id::text as id")
        if isinstance(claimed, list) and claimed and str((claimed[0] or {}).get("id") or "") == str(row["id"]):
            log("INFO", f"[SNS 자동 승인] {str(row.get('channel') or '')} · {str(row.get('kind') or '')} — {str(row.get('topic') or '')[:50]}")
            return 1
    return 0


def _revert_auto_approved_sns(db, now: datetime) -> int:
    """SNS 자동 게시 스위치를 다시 껐을 때(off · 수동) — 자동 승인으로 approved 가 됐지만 아직 게시 전인 글을
    pending 으로 되돌린다(대표 재결재 대기). posted·failed 등은 건드리지 않는다."""
    res = db.q(f"update public.sns_logs set status='pending', evidence=coalesce(evidence,'{{}}'::jsonb) || "
               f"{_jsonb({'auto_approved': False, 'auto_reverted_at': now.isoformat()})} "
               f"where status='approved' and coalesce(evidence->>'auto_approved','') = 'true' "
               f"and coalesce(evidence->'post'->>'at','') = '' returning id::text as id")
    n = len(res) if isinstance(res, list) else 0
    if n:
        log("INFO", f"[SNS 자동 승인 되돌림] {n}건 — 스위치 수동(off) 복귀 · 대표 재결재 대기")
    return n


def post_pending_sns(db, run_date: str, now: datetime) -> int:
    """대기 중인 SNS 게시 처리 — 처리 건수 반환.
    2026-12-26 P2 — 스위치 post.switches.sns 는 '수동 승인(off·기본) ↔ 자동 승인(on)' 전환이다.
    · 대표 승인이 끝난 글(approved)과 카드뉴스 캐러셀은 스위치와 무관하게 기존처럼 진행한다.
    · 스위치 ON(자동)일 때만 AI 검수 pass·issues 0·정책 검증 PASS 인 pending 1건을 대표 승인 없이 approved 로 올려 게시한다.
    · OFF(수동) → 자동 승인으로 approved 가 된 미게시 글을 pending 으로 되돌린다. unknown(못 읽음) → 자동 승인·되돌림 없음."""
    try:
        from mw_settings import post_switch_state
        sns_state = post_switch_state(db, "sns")
    except Exception as error:  # noqa: BLE001 - 스위치 확인 실패 = 못 읽음 → 수동과 같게(자동 승인 안 함)
        log("WARN", f"[SNS 게시 스위치] 확인 실패 — 자동 승인 없이 진행: {str(error)[:120]}")
        sns_state = "unknown"
    product_paused = product_sns_paused_guard(db)   # 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지(상품 광고만 후보 제외 · daily·전단지 그대로)
    _meta_tick(db, now)          # 오늘의 한 장 카드뉴스 캐러셀 — 승인된 영상의 부속 게시물 · 스위치와 무관
    if APPROVAL_GATE:
        # (A) AI 1차 검수 단계 — draft 후보 1건
        rows = db.q(candidate_sql(run_date, exclude_product=product_paused))
        row = rows[0] if isinstance(rows, list) and rows and rows[0] else None
        if row:
            valid, reason = validate_draft(row)
            if not valid:
                _skip_row(db, row, f"skipped_{reason}")
                return 1
            if is_duplicate_topic(db, row.get("topic"), now, row.get("channel")):
                _skip_row(db, row, "skipped_duplicate")
                return 1
            review = ai_review_draft(row)
            if review is None:
                return _review_failure(db, row, now)
            if not review.get("pass"):
                _notify_ai_rejected(db, row, now, review)
                _skip_row(db, row, "skipped_ai_review", {
                    "review": review, "rejected_date": now.date().isoformat()})
                return 1
            if _video_path_of(row) or str(row.get("kind") or "") in ("video", "shorts", "reel"):
                if not video_has_audio(_video_path_of(row)):
                    _skip_row(db, row, "skipped_no_audio", {"review": review})
                    return 1
            db.q(f"update public.sns_logs set status='pending', evidence=coalesce(evidence,'{{}}'::jsonb) || "
                 f"{_jsonb({'review': review, 'pending_at': now.isoformat()})} where id={lit(row['id'])}")
            return 1

        # (A2) 2026-12-26 P2 — 자동 모드(ON)면 검수 통과 pending 1건을 대표 승인 없이 approved 로 올린다
        if sns_state == "on":
            try:
                _auto_approve_pending_sns(db, run_date, now)
            except Exception as error:  # noqa: BLE001 - 자동 승인 오류가 수동 게시 흐름을 막지 않는다
                log("WARN", f"[SNS 자동 승인] 오류: {str(error)[:140]}")
        elif sns_state == "off":
            try:
                _revert_auto_approved_sns(db, now)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"[SNS 자동 승인 되돌림] 오류: {str(error)[:140]}")

        # (B) 대표 승인(approved) 게시 단계 — 수동 승인·자동 승인 모두 스위치와 무관하게 게시
        rows = db.q(approved_sql(run_date, exclude_product=product_paused))
        row = rows[0] if isinstance(rows, list) and rows and rows[0] else None
        if not row:
            return 0
        if not _gap_ok(db, now):
            return 0
        return _finish_post(db, row, now)

    # APPROVAL_GATE=0 — AI 검수 통과 후 즉시 게시 (기존 즉시 게시 흐름 + AI 검수 · 승인 단계가 없어 스위치 범위 밖)
    if not _gap_ok(db, now):
        return 0
    rows = db.q(candidate_sql(run_date, exclude_product=product_paused))
    row = rows[0] if isinstance(rows, list) and rows and rows[0] else None
    if not row:
        return 0
    valid, reason = validate_draft(row)
    if not valid:
        _skip_row(db, row, f"skipped_{reason}")
        return 1
    if is_duplicate_topic(db, row.get("topic"), now, row.get("channel")):
        _skip_row(db, row, "skipped_duplicate")
        return 1
    review = ai_review_draft(row)
    if review is None:
        return _review_failure(db, row, now)
    if not review.get("pass"):
        _notify_ai_rejected(db, row, now, review)
        _skip_row(db, row, "skipped_ai_review", {
            "review": review, "rejected_date": now.date().isoformat()})
        return 1
    if _video_path_of(row) or str(row.get("kind") or "") in ("video", "shorts", "reel"):
        if not video_has_audio(_video_path_of(row)):
            _skip_row(db, row, "skipped_no_audio", {"review": review})
            return 1
    return _finish_post(db, row, now)

# ---------------------------------------------------------------- CLI
def cli_post_guard(row: dict) -> tuple[bool, str]:
    """2026-12-29 SG — --post CLI 가드: validate_draft(본문 링크 0·고지 첫 줄·first_comment) + 본문 링크 0 재확인.
    광고(ad)는 첫 댓글 게시가 필요해 API 모드에서만 허용한다(아니면 first_comment_requires_api)."""
    valid, reason = validate_draft(row)
    if not valid:
        return False, reason
    if _body_has_link(row.get("body") or ""):
        return False, "body_has_link"
    if str(row.get("kind") or "") == "ad":
        from mw_meta_api import publish_mode
        if publish_mode() != "api":
            return False, "first_comment_requires_api"
    return True, ""


def cli_product_pause_blocked(db, row: dict) -> bool:
    """2026-12-30 PPAUSE — --post CLI 가드: 일반 상품 제휴 SNS 일시 중지 중 상품 광고(kind='ad' · 전단지·여행 아님)면 True(게시 금지).
    스위치를 못 읽으면 True(fail-closed) · 전단지 광고(source='flyer' · content_type flyer/travel)는 허용."""
    if str(row.get("kind") or "") != "ad":
        return False
    if not product_sns_paused_guard(db):
        return False
    try:
        rows = db.q("select coalesce(source,'') as source, coalesce(evidence->>'content_type','') as ct "
                    f"from public.sns_logs where id = {lit(row.get('id') or '')} limit 1")
        meta = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    except Exception:  # noqa: BLE001 - 확인 실패 → 게시하지 않는다(fail-closed)
        return True
    return not (str(meta.get("source") or "") == "flyer" or str(meta.get("ct") or "") in ("flyer", "travel"))


def main(argv=None):
    """CLI: --dry(후보 검사만) 또는 --post <id>(직접 게시)."""
    parser = argparse.ArgumentParser(description="홍보팀 SNS 자동 게시 도구")
    parser.add_argument("--dry", action="store_true", help="오늘 후보 1건 검사(게시 안 함)")
    parser.add_argument("--post", default="", help="sns_logs.id 1건 직접 게시 시도")
    args = parser.parse_args(argv or sys.argv[1:])
    
    from mw_core import DB
    db = DB(os.environ.get("LAB_REF", ""), os.environ.get("SUPABASE_PAT", ""))
    now = datetime.now(KST)
    
    if args.dry:
        row = db.q(candidate_sql(now.date().isoformat()))
        candidate = row[0] if row else None
        review_result = None
        if candidate:
            valid, reason = validate_draft(candidate)
            candidate["valid"] = valid
            candidate["valid_reason"] = reason
            if valid:
                review_result = ai_review_draft(candidate)
            candidate["review"] = review_result
        print(json.dumps({"ok": True, "now": now.isoformat(), "candidate": candidate,
                          "review_result": review_result},
                         ensure_ascii=False, indent=2))
        return 0
    
    if args.post:
        row = db.q(f"select id::text, body, channel, kind, link_url, first_comment, topic from public.sns_logs "
                   f"where id = {lit(args.post)} limit 1")
        if not row:
            print(json.dumps({"ok": False, "error": "not_found"}, ensure_ascii=False))
            return 1
        # 2026-12-29 SG — CLI 직접 게시도 validate_draft(본문 링크 0 포함)·링크 검사 가드 통과 필수(실패 = 게시 0)
        ok_cli, why_cli = cli_post_guard(row[0])
        if not ok_cli:
            print(json.dumps({"ok": False, "blocked": why_cli, "error": "blocked:" + why_cli}, ensure_ascii=False))
            return 1
        if cli_product_pause_blocked(db, row[0]):
            print(json.dumps({"ok": False, "blocked": "product_paused", "error": "blocked:product_paused"}, ensure_ascii=False))
            return 1
        if str(row[0].get("kind") or "") == "ad":
            # 광고는 본문 링크 0 + 첫 댓글(추적 링크·대가성 고지) — API 경로로만 게시한다(cli_post_guard 가 api 모드 확인)
            from mw_meta_api import publish_threads_text
            result = publish_threads_text(row[0].get("channel") or "comma", row[0].get("body") or "",
                                          row[0].get("first_comment") or "")
        else:
            result = post_to_threads(row[0]["body"], row[0].get("channel") or "comma")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    
    print(json.dumps({"ok": False, "error": "no_action"}, ensure_ascii=False))
    return 1

if __name__ == "__main__":
    sys.exit(main())
