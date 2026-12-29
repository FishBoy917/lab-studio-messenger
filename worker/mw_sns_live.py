# -*- coding: utf-8 -*-
"""mw_sns_live.py — Threads 실제 라이브 글 수 실측·저장 (2026-12-30 SNS-LIVE)

목적
  관제실 📊 채널 트래픽 'SNS 활동' 카드의 스레드 숫자를 우리 DB 기록(sns_logs posted 누적)이 아니라
  **지금 계정에 살아있는 Threads 글 수**로 보여 준다(Threads API GET 실측 · 0원 · 읽기 전용).

경로
  · 계정 2개 — @comma.seat(채널 comma · 쉼표의자리) · @alzzajikgu(채널 commafinds · 쉼표 직구템)
  · GET /{threads-user-id}/threads?fields=id,is_reply&limit=100 (페이지네이션 after) — 읽기만 한다(게시 0)
  · 답글(is_reply=true)은 빼고 최상위 글만 센다.
  · 토큰은 mw_meta_api.threads_token(channel) 재사용(자동 연장 상태 파일 → .env) · 토큰 값은 로그·오류 문자열에 남기지 않는다.

저장 (public.sns_live_counts · platform='threads' · account=채널 키)
  · 성공: post_count=새 값 · ok=true · measured_at=now() · checked_at=now() · error=''
  · 실패: post_count·measured_at 은 **그대로**(0으로 덮지 않는다 · 직전 실측 유지) · ok=false · checked_at=now() · error
  · 실패해도 예외를 밖으로 던지지 않는다(자기정비·대시보드 본체를 막지 않는다).

실행
  · mw_selfheal.run_once 가 10분 주기로 tick_threads_live(db, now) 를 부른다(개발 모드와 무관).
  · tick 은 마지막 확인(checked_at)이 LIVE_REFRESH_MIN(5분) 안이고 성공 기록이 있으면 건너뛴다 —
    자기정비 10분 주기면 매번 갱신, 잦은 호출은 스로틀. force=True 면 스로틀 없이 지금 실측한다.
  · get_channel_counts() 가 threads_live·threads_live_state('ok'|'stale'|'unknown'|'partial')를 만들어 관제실이 읽는다.
    LIVE_STALE_MIN(90분) 보다 오래됐거나 한 계정이라도 최신 확인이 실패(ok=false)면 'stale'(직전 실측값 유지).
    두 계정 중 한 계정만 측정됐으면(measured_accounts < 2) 합계는 null·state 'partial' — 부분 합계를 라이브로 보여 주지 않는다.
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from mw_core import KST, lit, log

LIVE_PLATFORM = "threads"
LIVE_ACCOUNTS = (("comma", "comma.seat"), ("commafinds", "alzzajikgu"))
LIVE_REFRESH_MIN = 5          # checked_at 이 이 안이면 tick 이 건너뛴다(자기정비 10분 주기 = 매번 갱신)
LIVE_PAGE_LIMIT = 100
LIVE_MAX_PAGES = 20
LIVE_STALE_MIN = 90           # sql get_channel_counts() 의 threads_live_state='stale' 기준과 같은 값


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if getattr(now, "tzinfo", None) is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _safe_error(value) -> str:
    """오류 문자열에서 토큰 값을 지우고 200자로 자른다."""
    text = str(value or "")
    for name in ("THREADS_TOKEN_ALZZAJIKGU", "THREADS_TOKEN_COMMA_SEAT"):
        secret = str(os.environ.get(name) or "").strip()
        if secret and secret in text:
            text = text.replace(secret, "[redacted]")
    return text[:200]


def count_threads_posts(channel: str, http=None, sleep=time.sleep) -> dict:
    """Threads 계정 1개의 최상위 글 수 — GET /{threads-user-id}/threads 페이지네이션.
    반환 {ok, count, pages, error}. 실패하면 ok=False · count=None (0 으로 덮지 않는다)."""
    try:
        import mw_meta_api as MA
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "count": None, "pages": 0, "error": "import:" + type(error).__name__}
    key = MA.account_key(channel)
    if not key:
        return {"ok": False, "count": None, "pages": 0, "error": "unknown_channel"}
    token = MA.threads_token(channel)
    if not token:
        return {"ok": False, "count": None, "pages": 0, "error": "missing_token"}
    uid = str((MA.META_ACCOUNTS.get(key) or {}).get("threads_user") or "").strip()
    if not uid:
        return {"ok": False, "count": None, "pages": 0, "error": "missing_user_id"}
    call = http or MA._http
    count, pages, after = 0, 0, ""
    while pages < LIVE_MAX_PAGES:
        params = {"fields": "id,is_reply", "limit": str(LIVE_PAGE_LIMIT), "access_token": token}
        if after:
            params["after"] = after
        res = call("GET", f"{MA.THREADS_API}/{uid}/threads", params=params)
        if not isinstance(res, dict) or not res.get("ok"):
            return {"ok": False, "count": None, "pages": pages,
                    "error": _safe_error((res or {}).get("error") or "http_error")}
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        if body.get("error"):
            return {"ok": False, "count": None, "pages": pages, "error": "api_error"}
        for item in (body.get("data") or []):
            if isinstance(item, dict) and item.get("id") and not item.get("is_reply"):
                count += 1
        pages += 1
        paging = body.get("paging") if isinstance(body.get("paging"), dict) else {}
        after = str(((paging.get("cursors") or {}).get("after")) or "") if paging.get("next") else ""
        if not after:
            return {"ok": True, "count": count, "pages": pages, "error": ""}
        try:
            sleep(0.2)   # 페이지 사이 예의상 간격(자체점검은 0)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": False, "count": None, "pages": pages, "error": "too_many_pages"}


def _upsert_success(db, account: str, handle: str, count: int):
    sql = ("insert into public.sns_live_counts"
           " (platform, account, handle, post_count, ok, measured_at, checked_at, error, updated_at) "
           "values (" + lit(LIVE_PLATFORM) + ", " + lit(account) + ", " + lit(handle) + ", "
           + str(int(count)) + ", true, now(), now(), '', now()) "
           "on conflict (platform, account) do update set handle = excluded.handle, "
           "post_count = excluded.post_count, ok = true, measured_at = excluded.measured_at, "
           "checked_at = excluded.checked_at, error = '', updated_at = excluded.updated_at "
           "returning post_count, ok")
    return db.q(sql)


def _upsert_failure(db, account: str, handle: str, error: str):
    # 실패: post_count·measured_at 은 건드리지 않는다(직전 실측 유지 · 0 으로 덮지 않는다).
    sql = ("insert into public.sns_live_counts"
           " (platform, account, handle, post_count, ok, measured_at, checked_at, error, updated_at) "
           "values (" + lit(LIVE_PLATFORM) + ", " + lit(account) + ", " + lit(handle) + ", "
           "0, false, null, now(), " + lit(_safe_error(error)) + ", now()) "
           "on conflict (platform, account) do update set handle = excluded.handle, "
           "ok = false, checked_at = now(), error = excluded.error, updated_at = now() "
           "returning post_count, ok")
    return db.q(sql)


def sync_threads_live(db, now=None, http=None) -> dict:
    """두 Threads 계정 라이브 글 수 실측 → public.sns_live_counts 저장.
    반환 {ok, total, measured, accounts:{account:{ok,count,error}}, errors:[...]}.
    한 계정이 실패해도 다른 계정은 저장하고, 실패 계정은 직전 실측값을 그대로 둔다(0 아님)."""
    out = {"ok": True, "total": None, "measured": 0, "accounts": {}, "errors": []}
    total = 0
    for account, handle in LIVE_ACCOUNTS:
        res = count_threads_posts(account, http=http)
        if res.get("ok"):
            count = int(res.get("count") or 0)
            try:
                _upsert_success(db, account, handle, count)
            except Exception as error:  # noqa: BLE001
                out["ok"] = False
                out["accounts"][account] = {"ok": False, "count": None, "error": "db:" + type(error).__name__}
                out["errors"].append(account + ":db")
                continue
            out["accounts"][account] = {"ok": True, "count": count, "error": ""}
            out["measured"] += 1
            total += count
        else:
            err = _safe_error(res.get("error") or "failed")
            try:
                _upsert_failure(db, account, handle, err)
            except Exception:  # noqa: BLE001 - 저장 실패는 아래 errors 로만 남긴다
                pass
            out["ok"] = False
            out["accounts"][account] = {"ok": False, "count": None, "error": err}
            out["errors"].append(account + ":" + err)
    out["total"] = total if out["measured"] else None
    return out


def tick_threads_live(db, now=None, force: bool = False, http=None) -> dict:
    """자기정비 주기 호출 — 마지막 확인(checked_at)이 LIVE_REFRESH_MIN 안이고 성공 기록이 있으면 건너뛴다."""
    atom = _as_kst(now)
    if not force:
        rows = []
        try:
            rows = db.q("select extract(epoch from max(checked_at)) as checked_epoch, "
                        "count(*) filter (where ok) as ok_rows "
                        "from public.sns_live_counts where platform = 'threads'")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[SNS 라이브] 상태 조회 실패 — 지금 한 번 실측합니다: {str(error)[:120]}")
        row = rows[0] if isinstance(rows, list) and rows else {}
        try:
            last_epoch = float(row.get("checked_epoch")) if row.get("checked_epoch") is not None else None
        except (TypeError, ValueError):
            last_epoch = None
        try:
            ok_rows = int(row.get("ok_rows") or 0)
        except (TypeError, ValueError):
            ok_rows = 0
        if ok_rows > 0 and last_epoch is not None:
            age = atom.timestamp() - last_epoch
            if 0 <= age < LIVE_REFRESH_MIN * 60:
                return {"ok": True, "skipped": "fresh", "age_sec": int(age), "measured": 0}
    out = sync_threads_live(db, now=atom, http=http)
    if not out.get("ok"):
        log("WARN", f"[SNS 라이브] Threads 라이브 글 수 갱신 실패 — 직전 실측값 유지: {str(out.get('errors'))[:160]}")
    return out
