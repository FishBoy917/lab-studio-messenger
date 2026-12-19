# -*- coding: utf-8 -*-
"""mw_sns_post.py — 홍보팀 Threads 자동 게시 모듈 (모아 #9db7cc80, 2026-12-20)

하는 일:
1) validate_draft() - SNS 초안 유효성 검사(길이·1인칭 체험담·가격·링크 등)
2) post_to_threads() - Playwright로 Threads에 실제 게시 시도
3) post_pending_sns() - mw_routines.tick()에서 호출되는 주 게시 루프

연결:
- mw_routines.tick() → post_pending_sns() 매 tick 호출
- mw_sns.py 생성 초안 → 이 모듈이 실제 게시 담당
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

import psutil
from playwright.sync_api import sync_playwright

from mw_core import KST, lit, log
from mw_messages import insert_reply


def _jsonb(value) -> str:
    """Convert Python value to Postgres JSONB literal."""
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"

# 상수
MIN_GAP_MIN = 5
MAX_TRIES = 3
PROFILE_DIR = os.environ.get("LAB_SNS_PROFILE_DIR") or r"D:\LabStudio\chrome-sns-profile"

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
        if "http://" in body or "https://" in body:
            return False, "url"
        if re.search(r"(제가|저는|저도)[^.]{0,25}(해봤|써봤|먹어봤|사봤|좋았|만족)", body) or "덕분에" in body:
            return False, "first_person"
        if re.search(r"[0-9]{1,3}(,[0-9]{3})*\s*원", body):
            return False, "price"
        if "수수료를 받습니다" in body:
            return False, "disclosure"
        if len(re.findall(r"#\w+", body)) >= 3:
            return False, "hashtags"
    
    # 광고(ad) 추가 검사        
    elif kind == "ad":
        if "수수료를 받습니다" not in body:
            return False, "no_disclosure"
        if not link or link not in body:
            return False, "no_link"
    
    return True, ""

# ---------------------------------------------------------------- 중복 주제 검사
def is_duplicate_topic(db, topic: str, now: datetime) -> bool:
    """같은 주제가 최근 14일 내에 게시되었는지 확인."""
    if not topic:
        return False
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select 1 from public.sns_logs "
           "where status = 'posted' and topic = " + lit(topic) +
           " and created_at > " + lit((now - timedelta(days=14)).isoformat()) + " limit 1) x")
    rows = db.q(sql)
    return bool(rows and rows[0].get("rows"))

# ---------------------------------------------------------------- Threads 게시
def post_to_threads(text: str) -> dict:
    """Playwright로 Threads에 게시 시도 — 결과 dict."""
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
                for btn in [
                    "div[role='button']:has-text('게시')",
                    "button:has-text('게시')", 
                    "div[role='button']:has-text('Post')"
                ]:
                    try:
                        page.locator(btn).first.click(timeout=15000)
                        break
                    except Exception:
                        continue
                
                # 게시 완료 확인
                page.wait_for_url("**/post/**", timeout=30000)
                return {"ok": True, "url": page.url}
                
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
def candidate_sql(run_date: str) -> str:
    """게시 후보 조회 SQL — selfcheck 검증용."""
    return (f"select id::text, slot_key, channel, platform, kind, topic, body, link_url, source, "
            f"coalesce(evidence,'{{}}'::jsonb) as evidence from public.sns_logs "
            f"where status='draft' and platform='threads' and kind in ('daily','ad') "
            f"and ( (source='routine' and evidence->>'run_date' = {lit(run_date)}) "
            f"or (source='followup' and (created_at at time zone 'Asia/Seoul')::date = {lit(run_date)}::date) ) "
            f"and coalesce((evidence->>'post_tries')::int, 0) < 3 "
            f"order by created_at asc limit 1")

# ---------------------------------------------------------------- 주 게시 루프
def post_pending_sns(db, run_date: str, now: datetime) -> int:
    """대기 중인 SNS 게시 처리 — 처리 건수 반환."""
    # 최소 게시 간격 확인
    last_at = db.q("select coalesce(max((evidence->'post'->>'at')::timestamptz), null) as last_at "
                   "from public.sns_logs where status='posted'")
    if last_at and isinstance(last_at, list) and last_at[0].get("last_at"):
        last = datetime.fromisoformat(str(last_at[0]["last_at"])).astimezone(KST)
        if (now - last) < timedelta(minutes=MIN_GAP_MIN):
            return 0
    
    # 후보 조회
    row = db.q(candidate_sql(run_date))
    if not row or not isinstance(row, list) or not row[0]:
        return 0
    row = row[0]
    
    # 초안 검증
    valid, reason = validate_draft(row)
    if not valid:
        db.q(f"update public.sns_logs set status='skipped', evidence=coalesce(evidence,'{{}}'::jsonb) || "
             f"{_jsonb({'decision': f'skipped_{reason}'})} where id={lit(row['id'])}")
        return 1
    
    # 중복 주제 확인
    if is_duplicate_topic(db, row.get("topic"), now):
        db.q(f"update public.sns_logs set status='skipped', evidence=coalesce(evidence,'{{}}'::jsonb) || "
             f"{_jsonb({'decision': 'skipped_duplicate'})} where id={lit(row['id'])}")
        return 1
    
    # 게시 시도
    result = post_to_threads(row["body"])
    tries = int((row.get("evidence") or {}).get("post_tries") or 0) + 1
    
    if result.get("ok"):
        db.q(f"update public.sns_logs set status='posted', posted_url={lit(result['url'])}, "
             f"evidence=evidence || {_jsonb({'post': {'at': now.isoformat(), 'url': result['url'], 'method': 'playwright'}})} "
             f"where id={lit(row['id'])}")
    elif result.get("blocked"):
        # 동일 사유 24시간 내 알림 여부 확인
        alerted = db.q(f"select 1 from public.sns_logs where platform='threads' and "
                       f"evidence->>'blocked'={lit(result['blocked'])} and "
                       f"(evidence->>'alerted_at')::timestamptz > now() - interval '24 hours' limit 1")
        ev = {"blocked": result["blocked"], "manual": [
            f"서버 크롬 프로필({PROFILE_DIR}) threads.com 1회 로그인 필요"
        ]}
        if not alerted:
            ev["alerted_at"] = now.isoformat()
            insert_reply(db, "ruda", 
                f"[홍보] Threads 자동 게시 막힘 — {result['blocked']}. "
                f"서버 크롬 프로필({PROFILE_DIR}) threads.com 로그인이 필요합니다.", None)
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

# ---------------------------------------------------------------- CLI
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
        if candidate:
            valid, reason = validate_draft(candidate)
            candidate["valid"] = valid
            candidate["valid_reason"] = reason
        print(json.dumps({"ok": True, "now": now.isoformat(), "candidate": candidate}, 
                         ensure_ascii=False, indent=2))
        return 0
    
    if args.post:
        row = db.q(f"select id::text, body from public.sns_logs where id = {lit(args.post)} limit 1")
        if not row:
            print(json.dumps({"ok": False, "error": "not_found"}, ensure_ascii=False))
            return 1
        result = post_to_threads(row[0]["body"])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    
    print(json.dumps({"ok": False, "error": "no_action"}, ensure_ascii=False))
    return 1

if __name__ == "__main__":
    sys.exit(main())
