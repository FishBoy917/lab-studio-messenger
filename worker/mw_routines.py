# -*- coding: utf-8 -*-
"""mw_routines.py — 스케줄 레지스트리(schedule_plan/schedule_runs)를 읽고 실행하는 공통 루틴 러너.

연결: messenger_worker.main → mw_routines.start_loop(db) · mw_routine_handlers.HANDLERS

대표님 업무 흐름도(2026-12-18)
  ① 스케줄표 읽기 — 30초마다 오늘(KST)·요일이 맞는 '서버 슬롯'(detail.runner='server')을 읽는다
     ("내 시간대 할 일 확인").
  ② 실행 — 시작 시각(start_min)이 지났고 오늘 기록이 없으면 schedule_runs 를 'running'(🟡)으로 잡고
     detail.handler 의 핸들러를 돌린다.
  ③ 자체 완료/누락 체크 — 성공 → done(🟢) / 부분 → partial / 실패 → retry(5분 뒤 자동 재시도, 최대 3회)
     → 다 실패 → failed(🔴) + 메신저 경고.
  ④ 당일 필수 완결 — 예정 시각+유예(end_min+grace_min)가 지나도록 기록이 없으면(missed) 누락으로 보고
     즉시 대기열에서 복구 실행 + 메신저 경고. 22:30 이 되어도 오늘 슬롯이 done 이 아니면 메신저 경고(1회).
  ⑤ 결과는 schedule_runs.note·link_url·evidence 에 남아 W1 시간표(get_schedule_week)가 그대로 읽는다.

DB 규칙 (2026-12-18_1900_schedule_routines.sql)
  · schedule_runs 는 (slot_key, run_date, attempt=1) 한 행을 upsert — 같은 날 여러 번 돌아도 줄이 늘지 않는다.
  · status: running(🟡 시작) · retry(재시도 대기) · done/partial(🟢) · failed(🔴) · skipped(쉼 — 제작회의 차단 포함)
  · tries: 시작할 때마다 +1. evidence.alerted=true 는 22:30 미완료 경고를 이미 보냈다는 표시.
"""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
from datetime import datetime, timedelta

import mw_mode
from mw_core import DB, KST, lit, log
from mw_messages import insert_reply

# 2027-01-02 STAB-4 — 429 완화: 기본 20초 → 60초 (Supabase Management API 120회/60초 한도 · 20초 tick 이 분당 66회 호출 실측)
#   · env ROUTINE_POLL 이 있으면 그 값(서버 worker/.env 도 60 으로 동시 변경) · env 없으면 기본 60
POLL_SECONDS = max(5, int(os.environ.get("ROUTINE_POLL", "60") or 60))
# 2026-12-22: 루틴 일시 중지는 mw_mode(전산팀 활성 개발 의뢰 건수 기반 자동 개발/운영 모드)가 판단한다.
#   개발 모드 진입 = 활성 개발 의뢰 ≥1 · 운영 복귀 = 0건 180초 유지 · 수동 고정 = MODE_OVERRIDE=dev|prod
#   런타임 플래그(mw_mode.routines_paused())라 워커 재기동 없이 즉시 토글된다.
# 2026-12-24 DS(대표님): 개발 모드에서도 가벼운 배치는 계속 돈다 — 멈추는 건 MP4 제작(렌더링)뿐.
#   재기동 때 중간에 잘리거나 파일이 꼬일 수 있는 제작 슬롯(PRODUCE_HANDLER_NAMES = produce·shop23)만
#   tick 안에서 건너뛰고, 승인 업로드·고정댓글·홍보/SNS·댓글봇·일상 루틴·캐비넷 출고는 그대로 실행한다.
RETRY_MINUTES = max(1, int(os.environ.get("ROUTINE_RETRY_MIN", "5") or 5))
MAX_TRIES = max(1, int(os.environ.get("ROUTINE_MAX_TRIES", "3") or 3))
DEADLINE_MIN = int(os.environ.get("ROUTINE_DEADLINE_MIN", str(22 * 60 + 30)) or (22 * 60 + 30))
STALE_RUNNING_MIN = 20          # running 인 채 이만큼 지나면 '중단'으로 보고 복구한다
CATCHUP_CUTOFF_MIN = 23 * 60 + 30   # 23:30 이후엔 새 복구 실행을 시작하지 않는다(자정 넘김 방지)
MISSED_SCAN_MIN = 7 * 60 + 15   # 07:15 — 누락(missed) 제작 슬롯을 당일 빈 공실(rest)로 자동 이관하는 일일 스캔 (2026-12-19)
# 2026-12-19 ② 제작 실패 자동복구 루프 — 일시(transient) 반환 실패 재시도: 즉시 → 5분 → 15분, 최대 3회
RETRY_DELAYS_MIN = (0, 5, 15)
FAIL_MAX_RETRIES = 3
DAILY_RETRY_CAP = 50


def _mismatch_retry_cap() -> int:
    """2027-01-02 P4 — mismatch_images(장면 정합성 불일치)일 때의 재시도 상한(중단 임계).

    의미 확정: '허용 개수'가 아니라 '중단 임계'다 — 재시도 예약 번호가 이 값을 넘으면 최종 실패한다.
    품질 게이트를 낮추는 값이 아니다(불일치를 통과시키지 않는다 · 재시도 횟수만 줄인다).
    env TRANSIENT_MAX_mismatch_images 미설정 = FAIL_MAX_RETRIES(3) → 현행과 동일 동작.
    """
    raw = str(os.environ.get("TRANSIENT_MAX_mismatch_images", "") or "").strip()
    if not raw:
        return FAIL_MAX_RETRIES
    try:
        v = int(raw)
    except ValueError:
        return FAIL_MAX_RETRIES
    return max(1, min(v, FAIL_MAX_RETRIES))

PLAN_SQL = """
select coalesce(json_agg(row_to_json(p) order by p.sort_order), '[]'::json) as rows from (
  select slot_key, title, weekdays, start_min, end_min, grace_min, sort_order,
         once_date::text as once_date,
         coalesce(detail->>'handler', '') as handler,
         coalesce(detail, '{}'::jsonb) as detail,
         coalesce(skip_dates,'{}'::date[])::text[] as skip_dates
  from public.schedule_plan
  where enabled and coalesce(detail->>'runner', '') = 'server'
) p
"""

RUNS_SQL = """
select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
  select slot_key, status, tries,
         started_at::text as started_at,
         finished_at::text as finished_at,
         next_retry_at::text as next_retry_at,
         coalesce(note, '') as note,
         coalesce(evidence, '{{}}'::jsonb) as evidence
  from public.schedule_runs
  where run_date = {date}::date and attempt = 1
) r
"""

_loop_state: dict = {"thread": None}


# ---------------------------------------------------------------- 작은 도우미
def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace(" ", "T").replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _rows(db: DB, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def _weekdays(value) -> list[int]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = []
    out = []
    for item in value or []:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            pass
    return out


def _hhmm(minute) -> str:
    minute = int(minute or 0) % (24 * 60)
    return f"{minute // 60:02d}:{minute % 60:02d}"


# ---------------------------------------------------------------- DB 체크인
def _start_run(db: DB, slot_key: str, run_date: str, tries: int) -> None:
    sql = f"""
    insert into public.schedule_runs
      (slot_key, run_date, attempt, status, started_at, finished_at, note, link_url,
       evidence, source, tries, next_retry_at, updated_at)
    values
      ({lit(slot_key)}, {lit(run_date)}::date, 1, 'running', now(), null, '실행 시작', '',
       '{{}}'::jsonb, 'cron', {int(tries)}, null, now())
    on conflict (slot_key, run_date, attempt) do update set
      status = 'running', started_at = now(), finished_at = null, note = '실행 시작',
      source = 'cron', tries = {int(tries)}, next_retry_at = null, updated_at = now()
    """
    db.q(sql)


def _finish_run(db: DB, slot_key: str, run_date: str, status: str, note: str,
                link: str = "", evidence: dict | None = None) -> None:
    sql = f"""
    update public.schedule_runs
       set status = {lit(status)}, finished_at = now(), note = {lit((note or '')[:2000])},
           link_url = {lit((link or '')[:500])}, updated_at = now(), next_retry_at = null,
           evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(evidence or {})}
     where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1
    """
    db.q(sql)


def _mark_retry_or_fail(db: DB, plan: dict, run_date: str, tries: int, note: str,
                        evidence: dict | None = None) -> None:
    slot_key = plan["slot_key"]
    title = plan.get("title") or slot_key
    if tries < MAX_TRIES:
        sql = f"""
        update public.schedule_runs
           set status = 'retry', finished_at = now(), note = {lit((note or '')[:2000])},
               updated_at = now(), next_retry_at = now() + interval '{RETRY_MINUTES} minutes',
               evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(evidence or {})}
         where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1
        """
        db.q(sql)
        log("WARN", f"루틴 재시도 예약 {slot_key} — {RETRY_MINUTES}분 뒤 (시도 {tries}/{MAX_TRIES}): {note[:120]}")
        return
    sql = f"""
    update public.schedule_runs
       set status = 'failed', finished_at = now(), note = {lit((note or '')[:2000])},
           updated_at = now(), next_retry_at = null,
           evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(evidence or {})}
     where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1
    """
    db.q(sql)
    _alert(db, f"⛔ [루틴 실패] {title} ({slot_key}) — 재시도 {tries}회 끝에 실패했습니다: "
               f"{(note or '')[:200]}. 대기열에 남겨 두었으니 당일 복구가 필요합니다.")


def _alert(db: DB, text: str) -> None:
    """메신저에 루다 이름으로 경고를 남긴다(대표 메시지가 아니라 직원 메시지라 워커가 다시 답하지 않는다)."""
    try:
        insert_reply(db, "ruda", text[:3500], None)
    except Exception as error:  # noqa: BLE001 - 경고 저장 실패가 루틴을 막지 않는다
        log("WARN", f"루틴 경고 메시지 저장 실패: {str(error)[:160]}")


# ---------------------------------------------------------------- ② 일시 실패 자동 재시도 (2026-12-19)
def _read_run_evidence(db: DB, slot_key: str, run_date: str) -> dict:
    """schedule_runs.evidence 재조회 — DB 오류(HTTP 544 등) 대비 최대 3회 재시도(가드)."""
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select coalesce(evidence, '{}'::jsonb) as evidence from public.schedule_runs "
           f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1 limit 1) x")
    for i in range(3):
        try:
            rows = _rows(db, sql)
            return (rows[0].get("evidence") or {}) if rows else {}
        except Exception as error:  # noqa: BLE001
            if i < 2:
                time.sleep(1.5)
                continue
            log("WARN", f"재시도 evidence 재조회 실패 {slot_key}: {str(error)[:120]}")
    return {}


def _daily_retry_count(db: DB, run_date: str) -> int:
    """오늘 자동 재시도 예약 누계(evidence.fail.attempts 합) — 일일 상한 50회."""
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select coalesce(sum(coalesce((evidence->'fail'->>'attempts')::int, 0)), 0)::int as n "
           f"from public.schedule_runs where run_date = {lit(run_date)}::date and attempt = 1 "
           "and evidence ? 'fail') x")
    try:
        rows = _rows(db, sql)
        return int((rows[0] if rows else {}).get("n") or 0)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"일일 재시도 누계 조회 실패: {str(error)[:120]}")
        return 0


def _is_topic_locked(plan: dict) -> bool:
    """긴급 편성(emg-*)·뉴스 이슈 편성 — 주제/소재 교체 금지(검색어·컷·후보 재선별만)."""
    key = str(plan.get("slot_key") or "")
    detail = plan.get("detail") or {}
    return (key.startswith("emg-") or bool(detail.get("emergency"))
            or "news" in key or bool(detail.get("topic_locked")) or bool(detail.get("news_issue")))


def _handle_transient_failure(db: DB, plan: dict, run_date: str, now: datetime, tries: int,
                              note: str, evidence: dict, status: str = "partial") -> None:
    """일시(transient) 반환 실패 → 즉시 → 5분 → 15분 자동 재시도(최대 3회). 소진 시 failed + 알림.

    · 카운터는 schedule_runs.evidence.fail JSONB 에 누적(스키마 변경 없음)
    · 긴급(emg-*)·뉴스 편성은 주제/소재를 바꾸지 않는다 — 같은 슬롯·같은 주제로만 재시도하고 task 는 pending 유지
    · 22:30(DEADLINE_MIN) 이후·일일 50회 초과 시 새 재시도 없이 최종 실패로 정리한다
    """
    slot_key = plan.get("slot_key") or ""
    title = plan.get("title") or slot_key
    cause = str(evidence.get("fail_cause") or "transient")
    max_retries = _mismatch_retry_cap() if cause == "mismatch_images" else FAIL_MAX_RETRIES   # 2027-01-02 P4
    current = _read_run_evidence(db, slot_key, run_date)          # DB 544 가드: 최신 evidence 재조회
    prev = current.get("fail") if isinstance(current.get("fail"), dict) else {}
    history = list(prev.get("history") or [])
    retries = int(prev.get("attempts") or 0) + 1                  # 예약할 재시도 번호(1..3)
    history.append({"at": now.isoformat(timespec="seconds"), "cause": cause, "note": (note or "")[:200]})
    same_twice = len(history) >= 2 and history[-1].get("cause") == history[-2].get("cause")
    minute = int(now.hour * 60 + now.minute)
    base_ev = {k: v for k, v in (evidence or {}).items() if k not in ("failure_class", "fail_cause")}
    base_ev.update({"failure_class": "transient", "fail_cause": cause})

    def _finish_failed(why: str, fail_ev: dict) -> None:
        ev = {**base_ev, "fail": fail_ev, "alerted": True}
        db.q(f"update public.schedule_runs set status = 'failed', finished_at = now(), "
             f"note = {lit(((note or '') + ' · ' + why)[:2000])}, next_retry_at = null, updated_at = now(), "
             f"evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(ev)} "
             f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
        log("WARN", f"자동 재시도 최종 실패 {slot_key} — {why} · cause={cause}")
        _alert(db, f"⛔ [자동복구 실패] {title} ({slot_key}) — {why} · 사유 {cause} · "
                   f"재시도 {max_retries}회 소진"
                   + (" · 긴급 편성이라 소재는 pending 유지" if _is_topic_locked(plan) else ""))
        try:
            _consecutive_check(db, plan, run_date)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"연속 장애 체크 오류 {slot_key}: {str(error)[:160]}")

    if retries > max_retries:
        _finish_failed(f"재시도 {max_retries}회 소진" + ("(mismatch_images)" if max_retries != FAIL_MAX_RETRIES else ""),
                       {"cause": cause, "attempts": max_retries, "history": history,
                        "force_alt": same_twice, "exhausted": True})
        return
    if minute >= DEADLINE_MIN:
        _finish_failed("22:30 마감 이후 신규 재시도 없음", {"cause": cause, "attempts": retries - 1, "history": history,
                                                       "force_alt": same_twice, "deadline": True})
        return
    if _daily_retry_count(db, run_date) >= DAILY_RETRY_CAP:
        _finish_failed("일일 자동 재시도 상한 50회 도달", {"cause": cause, "attempts": retries - 1, "history": history,
                                                      "force_alt": same_twice, "daily_cap": True})
        return

    delay = RETRY_DELAYS_MIN[min(retries - 1, len(RETRY_DELAYS_MIN) - 1)]
    next_at = now + timedelta(minutes=delay)
    fail_ev = {"cause": cause, "failure_class": "transient", "attempts": retries, "history": history,
               "next_retry_at": next_at.isoformat(timespec="seconds"), "force_alt": same_twice,
               "topic_locked": _is_topic_locked(plan)}
    ev = {**base_ev, "fail": fail_ev}
    delay_txt = "즉시" if delay == 0 else f"{delay}분 뒤"
    db.q(f"update public.schedule_runs set status = 'retry', finished_at = now(), "
         f"note = {lit(((note or '') + f' · 자동 재시도 {retries}/{max_retries} 예약({delay_txt})')[:2000])}, "
         f"next_retry_at = now() + interval '{int(delay)} minutes', updated_at = now(), "
         f"evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(ev)} "
         f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
    log("WARN", f"자동 재시도 예약 {slot_key} — {delay_txt} ({retries}/{max_retries}) cause={cause} force_alt={same_twice}")


# ---------------------------------------------------------------- 미완료 슬롯 자동 처리 (2026-12-19)
# 모아 #64952a50 · 마크 #88973d56 제작회의 합의:
#   · 예정 시각+유예(end_min+grace_min)가 지나도록 기록이 없으면 missed 로 마킹(대표 알림 없음)
#   · 매일 07:15 스캔으로 누락된 제작 슬롯을 당일 빈 공실(rest)로 자동 이관·보충 편성(알림 없음)
#   · 알림은 소재 소진(no_material) · failed · 동일 슬롯 2회 연속 장애일 때만 → + 해당 슬롯 enabled=false
#   대상은 detail.reschedule=true 인 제작 슬롯(01:00·03:00 및 그 대체 슬롯)만 — 다른 루틴은 기존 동작 유지.
def _is_produce_plan(plan: dict) -> bool:
    d = plan.get("detail") or {}
    return bool(d.get("reschedule")) or (plan.get("handler") or "") == "produce"


PRODUCE_HANDLER_NAMES = ("produce", "shop23")   # 영상 제작(A1 렌더) 핸들러 — 한 번에 한 편씩만


def _is_produce_slot(plan: dict) -> bool:
    """제작(영상 렌더) 슬롯인가 — produce·shop23 핸들러 또는 reschedule 제작 슬롯."""
    return (str(plan.get("handler") or "").strip() in PRODUCE_HANDLER_NAMES) or _is_produce_plan(plan)


def _running_produce_slot(plans_by_key: dict, runs: dict, exclude_slot: str = "",
                          now: datetime | None = None) -> str:
    """지금 실행 중(running · STALE_RUNNING_MIN 이내)인 다른 제작 슬롯의 slot_key — 없으면 ''.
    오래된 running 은 '중단'으로 보고 여기서는 세지 않는다(기존 stale 처리 몫)."""
    now = now or datetime.now(KST)
    for key, row in (runs or {}).items():
        if not key or key == exclude_slot:
            continue
        plan = (plans_by_key or {}).get(key) or {}
        if not _is_produce_slot(plan):
            continue
        if (row or {}).get("status") != "running":
            continue
        started = _parse_ts((row or {}).get("started_at"))
        if started and (now - started) > timedelta(minutes=STALE_RUNNING_MIN):
            continue
        return key
    return ""


def _pause_plan(db: DB, slot_key: str, why: str) -> None:
    """슬롯 일시 중지 — schedule_plan.enabled=false (시간표·러너에서 내려감)."""
    if not slot_key:
        return
    db.q(f"update public.schedule_plan set enabled = false, updated_at = now() "
         f"where slot_key = {lit(slot_key)}")
    log("WARN", f"슬롯 일시 중지(enabled=false) {slot_key} — {why[:120]}")


def _missed_mark(db: DB, plan: dict, run_date: str) -> dict:
    """예정+유예 경과 무기록 → schedule_runs 에 status='missed' 행을 조용히 만든다(메신저 알림 없음)."""
    slot_key = plan["slot_key"]
    end = int(plan.get("end_min") or 0)
    grace = int(plan.get("grace_min") or 0)
    evidence = {"missed": True, "auto": True, "window_end": _hhmm(end + grace)}
    sql = f"""
    insert into public.schedule_runs
      (slot_key, run_date, attempt, status, finished_at, note, evidence, source, tries, updated_at)
    values
      ({lit(slot_key)}, {lit(run_date)}::date, 1, 'missed', now(),
       '예정 시각+유예 경과 미실행 — 자동 missed 처리', {_jsonb(evidence)}, 'cron', 0, now())
    on conflict (slot_key, run_date, attempt) do nothing
    """
    db.q(sql)
    log("INFO", f"루틴 missed 마킹 {slot_key} — 유예 종료 {_hhmm(end + grace)} 경과 · 기록 없음")
    return {"slot_key": slot_key, "status": "missed", "tries": 0, "evidence": evidence, "note": ""}


def _consecutive_check(db: DB, plan: dict, run_date: str) -> None:
    """동일 슬롯 최근 기록 2회가 연속 missed/failed 면 → 메신저 1줄 경고 + 슬롯 enabled=false (1회만)."""
    detail = plan.get("detail") or {}
    orig = str(detail.get("rescheduled_from") or plan.get("slot_key") or "")
    if not orig:
        return
    rows = _rows(db, f"""
    select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
      select run_date::text as run_date, status, coalesce(evidence, '{{}}'::jsonb) as evidence
      from public.schedule_runs
      where slot_key = {lit(orig)} and attempt = 1 and run_date <= {lit(run_date)}::date
      order by run_date desc limit 3) x
    """)
    if len(rows) < 2:
        return
    latest = rows[0]
    if latest.get("status") not in ("missed", "failed") or rows[1].get("status") not in ("missed", "failed"):
        return
    ev = latest.get("evidence") or {}
    if isinstance(ev, dict) and ev.get("alerted"):
        return
    _alert(db, f"⚠️ [루틴 연속 장애] {plan.get('title') or orig} ({orig}) — 최근 2회 연속 "
               f"{rows[1].get('status')}/{latest.get('status')} 로 슬롯을 일시 중지(enabled=false)했습니다. 확인이 필요합니다.")
    _pause_plan(db, orig, "동일 슬롯 연속 장애")
    db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
         f"'{{\"alerted\": true}}'::jsonb, updated_at = now() "
         f"where slot_key = {lit(orig)} and run_date = {lit(run_date)}::date and attempt = 1")


# 2027-01-01 R-3/P-4 — `#week` 편성·직렬 큐 슬롯은 '소재 소진'으로 일시 중지(enabled=false)하지 않는다
# (단, 외부 수집원 마비·인증 만료·정책 차단·치명 오류 예외는 evidence.guard_exception 으로 별도 처리)
WEEK_PAUSE_PROTECTED_PREFIXES = ("shopq-", "shop-", "blink-", "news-")


def _week_pause_protected(plan: dict) -> bool:
    """#week 편성·직렬 큐 슬롯인가 — 이 슬롯이면 _pause_plan(소재 소진) 금지(P-4)."""
    plan = plan if isinstance(plan, dict) else {}
    detail = plan.get("detail") or {}
    key = str(plan.get("slot_key") or "")
    if detail.get("serial_queue") or detail.get("emergency"):
        return True
    if str(detail.get("handler") or plan.get("handler") or "") == "shop_queue":
        return True
    return key.startswith(WEEK_PAUSE_PROTECTED_PREFIXES)


def _post_result_rules(db: DB, plan: dict, run_date: str, status: str, evidence: dict) -> None:
    """제작(reschedule) 슬롯 결과 후처리 — ① 대체 소진/시스템 의심 ② 소재 소진 ③ 연속 장애일 때만 알림 + 슬롯 일시 중지."""
    if not _is_produce_plan(plan):
        return
    slot_key = plan.get("slot_key") or ""
    detail = plan.get("detail") or {}
    if evidence.get("substitute_exhausted") or evidence.get("system_suspect"):
        # 2027-01-01 R-3 — 대체 소진·circuit breaker: #week 슬롯 일시 중지 금지, 결과만 알림(뮤즈 긴급 입고·확인)
        tried = [t for t in (evidence.get("tried") or []) if isinstance(t, dict)]
        causes = ", ".join(sorted({str(t.get("cause") or "") for t in tried if str(t.get("cause") or "")}))[:120]
        if evidence.get("system_suspect"):
            msg = (f"⚠️ [대체 루프 중단 — 시스템 의심] {plan.get('title') or slot_key} ({slot_key}) — 같은 사유 연속 2건"
                   f"({evidence.get('fail_cause') or causes}) · 재고 소진 방지 중단 · 확인 필요")
        else:
            msg = (f"⚠️ [대체 소진] {plan.get('title') or slot_key} ({slot_key}) — 시도 {len(tried)}건 전부 불합격"
                   f"({causes or evidence.get('fail_cause') or '사유 미상'}) · 재고 0 → 뮤즈 긴급 입고 요청 · 다음 시도 대기")
        _alert(db, msg[:600])
        db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
             f"'{{\"alerted\": true}}'::jsonb, updated_at = now() "
             f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
        return
    if evidence.get("no_material") and not evidence.get("auto_source_excluded"):
        if _week_pause_protected(plan):
            # P-4 — #week 편성 슬롯은 '소재 소진'으로 끄지 않는다(시간표 빈칸 0) · 자동 대체·긴급 입고로 이어진다
            _alert(db, f"⚠️ [소재 소진] {plan.get('title') or slot_key} ({slot_key}) — #week 편성 슬롯이라 일시 중지하지 않고 "
                       f"자동 대체·긴급 입고를 기다립니다.")
            db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
                 f"'{{\"alerted\": true, \"pause_protected\": true}}'::jsonb, updated_at = now() "
                 f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
            return
        orig = str(detail.get("rescheduled_from") or slot_key)
        _alert(db, f"⚠️ [소재 소진] {plan.get('title') or slot_key} ({slot_key}) — [영상제작] 대기 소재가 없어 "
                   f"오늘 공실 보충을 하지 못했습니다. 슬롯을 일시 중지(enabled=false)합니다.")
        _pause_plan(db, orig, "소재 소진")
        db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
             f"'{{\"alerted\": true}}'::jsonb, updated_at = now() "
             f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
        return
    if status in ("missed", "failed"):
        _consecutive_check(db, plan, run_date)


def _reschedule_missed(db: DB, plans: list, runs: dict, now: datetime, run_date: str) -> None:
    """07:15 일일 스캔 — 오늘 missed 된 제작 슬롯을 오늘의 빈 공실(rest)로 자동 이관한다(조용히·멱등).

    · 대상: detail.reschedule=true · detail.rescheduled_from 없음(원래 슬롯만) · 오늘 status='missed'
      (② 자동 재시도로 status='retry'/'failed' 가 된 행은 대상이 아니다 — 이중 실행 없음)
    · 이미 오늘 대체 슬롯(detail.rescheduled_from = slot_key, once_date=오늘)이 있으면 건너뛴다
    · 배치: 오늘 요일의 kind='rest' 슬롯 중 start_min >= 현재 minute 인 가장 이른 것
    """
    minute = int(now.hour * 60 + now.minute)
    weekday = int(now.isoweekday())
    for plan in plans:
        slot_key = plan.get("slot_key") or ""
        detail = plan.get("detail") or {}
        if not detail.get("reschedule") or detail.get("rescheduled_from"):
            continue
        if weekday not in _weekdays(plan.get("weekdays")):
            continue
        row = runs.get(slot_key) or {}
        if row.get("status") != "missed":
            continue
        exists = _rows(db, f"""
        select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
          select slot_key from public.schedule_plan
          where coalesce(detail->>'rescheduled_from', '') = {lit(slot_key)}
            and once_date = {lit(run_date)}::date) x
        """)
        if exists:
            continue
        rest = _rows(db, f"""
        select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
          select slot_key, start_min, end_min from public.schedule_plan
          where enabled and kind = 'rest' and {weekday} = any(weekdays)
            and start_min is not null and start_min >= {int(minute)}
            and (once_date is null or once_date = {lit(run_date)}::date)
          order by start_min asc limit 1) x
        """)
        if not rest:
            db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
                 f"{_jsonb({'reschedule_skipped': '빈 공실 없음'})}, updated_at = now() "
                 f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
            continue
        target = rest[0]
        new_key = f"fix-{now.strftime('%Y%m%d')}-{slot_key}"
        new_detail = dict(detail)
        new_detail.update({"rescheduled_from": slot_key, "rescheduled": True, "date": run_date,
                           "note": "누락(07:15 스캔) → 당일 공실 자동 이관"})
        title = ("[공실보충] " + str(plan.get("title") or slot_key))[:120]
        db.q(f"""
        insert into public.schedule_plan
          (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
           assignee, action_name, grace_min, judged, sort_order, enabled, once_date)
        values
          ({lit(new_key)}, 'slot', 'work', '{{{weekday}}}'::smallint[], {int(target['start_min'])}, {int(target['end_min'])},
           {lit(title)}, {_jsonb(new_detail)}, '제작', '루다', '', 30, true,
           {int(plan.get('sort_order') or 0)}, true, {lit(run_date)}::date)
        on conflict (slot_key) do nothing
        """)
        window = f"{_hhmm(target['start_min'])}–{_hhmm(target['end_min'])}"
        ev = {"rescheduled": True, "rescheduled_slot": new_key,
              "rescheduled_at": now.isoformat(timespec="seconds"), "rescheduled_window": window}
        db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || {_jsonb(ev)}, "
             f"note = left(coalesce(note, '') || {lit(' → 당일 ' + _hhmm(target['start_min']) + ' 공실 보충 편성')}, 2000), "
             f"updated_at = now() "
             f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
        if isinstance(runs.get(slot_key), dict):
            runs[slot_key]["evidence"] = {**(runs[slot_key].get("evidence") or {}), **ev}
        log("INFO", f"공실 자동 이관 {slot_key} → {new_key} ({window})")


# ---------------------------------------------------------------- 한 슬롯 실행
def _run_slot(db: DB, plan: dict, run_date: str, now: datetime, tries_so_far: int) -> None:
    from mw_routine_handlers import HANDLERS  # 순환 import 방지: 호출 시점에 읽는다

    slot_key = plan["slot_key"]
    handler_name = (plan.get("handler") or "").strip()
    tries = int(tries_so_far or 0) + 1
    if handler_name not in HANDLERS:
        _start_run(db, slot_key, run_date, tries)
        _finish_run(db, slot_key, run_date, "failed", f"핸들러 없음: {handler_name!r}", "",
                    {"error": "handler_missing", "handler": handler_name})
        _alert(db, f"⛔ [루틴 실패] {plan.get('title') or slot_key} ({slot_key}) — "
                   f"핸들러 '{handler_name}' 가 등록되어 있지 않습니다.")
        return
    _start_run(db, slot_key, run_date, tries)
    log("INFO", f"루틴 시작 {slot_key} — {plan.get('title')} (시도 {tries}/{MAX_TRIES})")
    started = time.time()
    try:
        result = HANDLERS[handler_name]({
            "db": db, "slot_key": slot_key, "slot": plan, "run_date": run_date, "now": now,
        }) or {}
        status = result.get("status") or "done"
        if status == "blocked":          # 제작회의 등 사전 차단 → skipped 로 기록 (2026-12-19)
            status = "skipped"
        if status not in ("done", "partial", "skipped"):
            status = "done"
        note = str(result.get("note") or "")[:1500]
        link = str(result.get("link") or "")[:500]
        evidence = dict(result.get("evidence") or {})
        evidence["elapsed_s"] = round(time.time() - started, 1)
        evidence["handler"] = handler_name
        if status in ("partial", "skipped") and str(evidence.get("failure_class") or "") == "transient":
            # ② 자동복구 루프: 반환된 일시(transient) 실패도 즉시 → 5분 → 15분 재시도(최대 3회)
            _handle_transient_failure(db, plan, run_date, now, tries, note, evidence, status)
            return
        _finish_run(db, slot_key, run_date, status, note, link, evidence)
        log("INFO", f"루틴 완료 {slot_key} — {status} · {note[:140]!r}")
        # 2026-12-20(대표님): once_date 슬롯은 완료 후에도 enabled=true 유지 — tick 이 once != run_date 를 건너뛰므로
        # 재실행되지 않고, #week 상세에서 완료 결과(MP4 ID·유튜브 ID)를 계속 확인할 수 있다.
        try:  # 2026-12-19: 소재 소진(no_material) → 알림+일시 중지
            _post_result_rules(db, plan, run_date, status, evidence)
        except Exception as rule_error:  # noqa: BLE001
            log("WARN", f"루틴 후처리 오류 {slot_key}: {str(rule_error)[:160]}")
    except Exception as error:  # noqa: BLE001 - 실패는 retry/failed 로 남기고 계속 간다
        note = f"{type(error).__name__}: {str(error)[:300]}"
        log("ERROR", f"루틴 실패 {slot_key} (시도 {tries}/{MAX_TRIES}) — {note}")
        _mark_retry_or_fail(db, plan, run_date, tries, note,
                            {"error": note, "trace": traceback.format_exc(limit=3)[-900:]})
        if tries >= MAX_TRIES:
            try:  # failed 확정 — 동일 슬롯 2회 연속 장애 체크
                _consecutive_check(db, plan, run_date)
            except Exception as rule_error:  # noqa: BLE001
                log("WARN", f"연속 장애 체크 오류 {slot_key}: {str(rule_error)[:160]}")


# ---------------------------------------------------------------- 한 바퀴(tick)
def tick(db: DB, now: datetime | None = None) -> int:
    """스케줄표를 한 번 읽고, 지금 돌려야 할 슬롯을 실행한다. 실행한 슬롯 수를 돌려준다."""
    now = now or datetime.now(KST)
    run_date = now.date().isoformat()
    minute = now.hour * 60 + now.minute
    weekday = now.isoweekday()
    plans = _rows(db, PLAN_SQL)
    runs = {row["slot_key"]: row for row in _rows(db, RUNS_SQL.format(date=lit(run_date)))}
    plans_by_key = {p.get("slot_key") or "": p for p in plans}
    ran = 0
    paused = mw_mode.routines_paused()   # 2026-12-24 DS: 개발 모드여도 tick 은 계속 돈다 — 아래 제작 슬롯만 건너뛴다

    for plan in plans:
        slot_key = plan.get("slot_key") or ""
        try:
            if weekday not in _weekdays(plan.get("weekdays")):
                continue
            if paused and _is_produce_slot(plan):
                continue          # 2026-12-24 DS: 개발 모드 — MP4 제작(렌더) 슬롯만 보류(기록·missed·알림 없음, 복귀 뒤 정상 실행)
            once = str(plan.get("once_date") or "").strip()[:10]
            if once and once != run_date:
                continue          # 일회성(once_date) 슬롯 — 그 날에만 실행한다
            if run_date in (plan.get("skip_dates") or []):
                continue          # skip_dates 에 있는 날짜는 건너뛴다
            start = int(plan.get("start_min") or 0)
            end = int(plan.get("end_min") or start)
            grace = int(plan.get("grace_min") or 90)
            window_end = end + grace
            row = runs.get(slot_key)

            if row and row.get("status") == "running":
                started = _parse_ts(row.get("started_at"))
                if started and (now - started) > timedelta(minutes=STALE_RUNNING_MIN):
                    tries = int(row.get("tries") or 1)
                    _mark_retry_or_fail(db, plan, run_date, tries,
                                        "실행 중 중단됨(워커 재기동 등) — 자동 복구", {"stale_running": True})
                continue
            if row and row.get("status") in ("done", "partial", "skipped", "failed", "missed"):
                continue
            if minute < start:
                continue
            if minute > CATCHUP_CUTOFF_MIN:
                continue
            if row and row.get("status") == "retry":
                next_at = _parse_ts(row.get("next_retry_at"))
                if next_at and now < next_at:
                    continue
                _fail_ev = ((row.get("evidence") or {}).get("fail") or {}) if isinstance(row.get("evidence"), dict) else {}
                if not _fail_ev and int(row.get("tries") or 0) >= MAX_TRIES:
                    continue  # 기존 예외 재시도 MAX_TRIES 소진 — 다음 tick 에서 failed 로 정리된다
            if not row and minute > window_end:
                if _is_produce_plan(plan):
                    # 2026-12-19: 예정+유예 경과 무기록 → catch-up 대신 missed 로 조용히 마킹
                    # (대표 알림 없음 — 07:15 스캔이 당일 빈 공실로 자동 이관한다)
                    runs[slot_key] = _missed_mark(db, plan, run_date)
                    _consecutive_check(db, plan, run_date)
                    continue
                # 예정 시각+유예가 지나도록 기록이 없다 → 누락(🔴)으로 보고 대기열에서 즉시 복구한다
                log("WARN", f"루틴 누락 감지 {slot_key} — 예정 {_hhmm(start)} · 유예 종료 {_hhmm(window_end)} → 복구 실행")
                _alert(db, f"⏰ [루틴 누락 복구] {plan.get('title')} ({slot_key}) — 예정 시각 {_hhmm(start)}이 "
                           f"지나도록 실행 기록이 없어 지금 자동 복구 실행을 시작합니다.")
            if _is_produce_slot(plan):
                running_key = _running_produce_slot(plans_by_key, runs, slot_key, now)
                if running_key:
                    # 다른 제작 슬롯이 실행 중이면 skipped 로 종결하지 않고 기록 없이 대기한다
                    # → 다음 tick 에 다시 보고, end_min+grace_min(유예) 안이면 그대로 이어서 실행된다.
                    log("INFO", f"루틴 대기 {slot_key} — 다른 제작 슬롯 {running_key} 실행 중 · 유예 {_hhmm(window_end)} 까지 대기")
                    continue
            _run_slot(db, plan, run_date, now, (row or {}).get("tries") or 0)
            ran += 1
        except Exception as error:  # noqa: BLE001 - 슬롯 하나가 실패해도 나머지는 계속 본다
            log("ERROR", f"루틴 판단 오류 {slot_key}: {str(error)[:200]}")

    # 2026-12-18: P2 승인/수정 후속 루프 (mp4_reviews) — 매 tick(≈20초) 확인
    try:
        from mw_a1_followup import tick_followup
        tick_followup(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속 루프 오류: {str(error)[:200]}")

    # 2026-12-19: P2 승인 후 [홍보 후속] task → mw_sns 초안·허브 링크 점검·sns_logs 연결 (#057d42d9)
    try:
        from mw_sns import process_promo_followups
        process_promo_followups(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[홍보 후속] mw_sns 처리 오류: {str(error)[:200]}")

    # 2026-12-21: 일상 SNS 7:3 백그라운드 루틴 — 시간표 슬롯 없이 10:00·16:00 이후 3시간 창에서 1회 실행
    try:
        from mw_sns import run_background_promo
        run_background_promo(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[백그라운드 홍보] 실행 오류: {str(error)[:200]}")

    # 2026-12-23: 유튜브 6채널 댓글 봇 — 1시간 간격 게이트(내부 POLL_GAP_SEC)로 자동 답글·보류 알림
    try:
        from mw_comment_bot import tick_comment_bot
        tick_comment_bot(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] 실행 오류: {str(error)[:200]}")

    # 2026-12-28 MCM — Threads·Instagram 댓글 봇(Meta 공식 API) — 60분 폴링 게이트 · 답글은 지터 게이트 1건
    try:
        from mw_comment_meta import tick_sns_comment_bot
        tick_sns_comment_bot(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[Meta 댓글 봇] 실행 오류: {str(error)[:200]}")

    # 2026-12-20: SNS 자동 게시 서버 이관 (#9db7cc80)
    try:
        from mw_sns_post import post_pending_sns
        post_pending_sns(db, run_date, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"SNS 자동 게시 오류: {str(error)[:200]}")

    # 2026-12-25 SHP: 쇼핑 2채널 업로드·후속 단계 '실제 완료' 기록(pipeline_tracking) + 노션 동기화 — 180초에 한 번
    try:
        from mw_pipeline_track import tick as tick_pipeline_track
        tick_pipeline_track(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[완료 기록] 실행 오류: {str(error)[:200]}")

    # 2026-12-26 정상 운영 — 쇼핑 2채널 01:00~05:00 직렬 큐: 앞 편이 끝났으면 다음 편 하나만 만든다(05:00 상한)
    try:
        from mw_shop_queue import tick as tick_shop_queue
        tick_shop_queue(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[쇼핑 직렬 큐] 실행 오류: {str(error)[:200]}")

    # 2026-12-28 RCW-2 — 뮤즈 정기 충원(00:00부터 3시간마다) 회차 미실행·지연 감시: 회차당 1번만 평가
    try:
        from mw_restock_watch import tick as tick_restock_watch
        tick_restock_watch(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[정기 충원 감시] 실행 오류: {str(error)[:200]}")

    # 2026-12-28 MC — 일반 지시·블로그 발행·협업/합의 공통 중간 체크(Watchdog) — 10분 간격 게이트
    try:
        from mw_midcheck_watch import tick as tick_midcheck
        tick_midcheck(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[공통 중간 체크] 실행 오류: {str(error)[:200]}")

    _deadline_sweep(db, plans, runs, now, minute, weekday, run_date)

    # 2026-12-19: 매일 07:15 일일 스캔 — 누락(missed) 제작 슬롯을 당일 빈 공실(rest)로 자동 이관(멱등·알림 없음)
    if minute >= MISSED_SCAN_MIN:
        try:
            _reschedule_missed(db, plans, runs, now, run_date)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"공실 자동 이관 스캔 오류: {str(error)[:200]}")

    # 2027-01-02 FLOW — 구글 플로우 클립 큐 poll 1회(drop 감지 → POST-PG4 → 자동 조립·게시).
    #   FLOW_CLIP_ENABLED=0(기본) 이면 poll 이 DB·파일 접근 0 · 즉시 return(부하 0).
    try:
        from mw_flow_clip import poll as poll_flow_clips
        poll_flow_clips(db, now)
    except Exception as error:  # noqa: BLE001 - poll 오류가 다른 루틴을 막지 않는다
        log("WARN", f"[플로우 클립] poll 오류: {str(error)[:200]}")
    return ran


def _deadline_sweep(db: DB, plans: list, runs: dict, now: datetime, minute: int,
                    weekday: int, run_date: str) -> None:
    """22:30 이 되어도 오늘 끝내지 못한 슬롯이 있으면 메신저에 경고한다(슬롯당 1회).
    2026-12-24 DS: 개발 모드에서 보류한 MP4 제작 슬롯은 '미완료' 경고 대상에서 뺀다."""
    if minute < DEADLINE_MIN:
        return
    paused = mw_mode.routines_paused()
    pending = []
    for plan in plans:
        slot_key = plan.get("slot_key") or ""
        if weekday not in _weekdays(plan.get("weekdays")):
            continue
        if paused and _is_produce_slot(plan):
            continue          # 2026-12-24 DS: 개발 모드 제작 보류 슬롯은 미완료 경고 안 함
        if bool((plan.get("detail") or {}).get("no_deadline_alert")):
            continue  # 2026-12-21: 22:30 심야 볼륨 자동 전환 슬롯은 마감 미완료 경고 대상에서 제외
        row = runs.get(slot_key)
        if row and row.get("status") in ("done", "partial", "skipped"):
            continue
        evidence = row.get("evidence") if isinstance(row, dict) else {}
        if isinstance(evidence, dict) and evidence.get("alerted"):
            continue
        if isinstance(row, dict) and row.get("status") == "missed" and isinstance(evidence, dict) and evidence.get("rescheduled"):
            continue  # 2026-12-19: missed → 당일 공실로 이관된 건은 미완료 목록에서 제외
        pending.append((plan, row))
    if not pending:
        return
    titles = " · ".join((p.get("title") or p.get("slot_key")) for p, _ in pending)
    _alert(db, f"⛔ [루틴 미완료] 22:30 기준 오늘 아직 완료(🟢)되지 않은 주업무 {len(pending)}건 — "
               f"{titles[:600]}. 자동 재시도 중이거나 확인이 필요합니다.")
    for plan, row in pending:
        slot_key = plan.get("slot_key") or ""
        try:
            if row:  # 이미 있는 행에 alerted 표시만 더한다
                db.q(f"update public.schedule_runs set evidence = coalesce(evidence, '{{}}'::jsonb) || "
                     f"'{{\"alerted\": true}}'::jsonb, updated_at = now() "
                     f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1")
            else:  # 기록조차 없으면 미실행(🔴)으로 남기고 알림 표시
                db.q(f"insert into public.schedule_runs (slot_key, run_date, attempt, status, finished_at, "
                     f"note, evidence, source, tries, updated_at) values "
                     f"({lit(slot_key)}, {lit(run_date)}::date, 1, 'failed', now(), '22:30까지 미실행', "
                     f"'{{\"alerted\": true}}'::jsonb, 'cron', 0, now()) "
                     f"on conflict (slot_key, run_date, attempt) do nothing")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"루틴 경고 표시 실패 {slot_key}: {str(error)[:120]}")


# ---------------------------------------------------------------- 루프
def _loop(db: DB) -> None:
    log("INFO", f"공통 루틴 러너 시작 — {POLL_SECONDS}s 간격 · 재시도 {RETRY_MINUTES}분/{MAX_TRIES}회 · 마감 {_hhmm(DEADLINE_MIN)}")
    while True:
        # 2026-12-24 DS: 개발 모드에서도 tick 은 매번 돈다 — 멈추는 건 tick 안의 MP4 제작(produce·shop23) 슬롯뿐이고,
        #   승인 업로드·고정댓글·홍보/SNS·댓글봇·일상 루틴·캐비넷 출고는 계속 실행된다.
        try:
            tick(db)
        except Exception as error:  # noqa: BLE001 - 루프는 절대 죽지 않는다
            log("ERROR", f"루틴 러너 오류: {str(error)[:200]}")
        time.sleep(POLL_SECONDS)


EMERGENCY_SOURCE_POLL_SECONDS = max(5, int(os.environ.get("EMERGENCY_SOURCE_POLL", "30") or 30))   # 긴급·추가 편성 슬롯 자동 1차 소싱 감지 주기(초)


def _emergency_loop(db: DB) -> None:
    """긴급·추가 편성(detail.emergency) 슬롯이 등록되면 start_min 을 기다리지 않고 캐비넷 출고만 배정한다.
    2026-12-24 DS: 자체 소싱 제거 — 쇼핑 2채널·CABINET_MODE 의 뮤즈 캐비넷 출고 배정만 남는다(가벼워서 개발 모드에서도 계속 돈다)."""
    from mw_emergency_source import source_pending_emergency
    while True:
        try:
            source_pending_emergency(db)
        except Exception as error:  # noqa: BLE001 - 루프는 절대 죽지 않는다
            log("WARN", f"긴급 편성 캐비넷 배정 루프 오류: {str(error)[:160]}")
        time.sleep(EMERGENCY_SOURCE_POLL_SECONDS)


def start_loop(db: DB) -> None:
    if _loop_state.get("thread") is not None:
        return
    # 2026-12-22: 자동 개발/운영 모드 — 시작 즉시 활성 개발 의뢰 건수로 모드를 정하고, 20초마다 재판단한다.
    try:
        mw_mode.tick_mode(db)
    except Exception as error:  # noqa: BLE001 - 모드 판단 실패로 루틴을 막지 않는다
        log("WARN", f"자동 모드 초기 판단 실패: {str(error)[:160]}")
    try:
        mw_mode.start_loop(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"자동 모드 전환 스레드를 붙이지 못했습니다: {str(error)[:160]}")
    thread = threading.Thread(target=_loop, args=(db,), name="routine_runner", daemon=True)
    _loop_state["thread"] = thread
    thread.start()
    e_thread = threading.Thread(target=_emergency_loop, args=(db,), name="emergency_source_runner", daemon=True)
    _loop_state["emergency_thread"] = e_thread
    e_thread.start()

    try:
        import mw_moa_trigger
        mw_moa_trigger.start_loop(db)
    except Exception as error:
        log("WARN", f"모아 트리거 스레드를 붙이지 못했습니다(루틴은 계속): {error}")

    try:   # 2026-12-24 N12 — 비쇼핑 뉴스 2채널 인물 사진 풀 자동 생성 루프(PHOTO_POOL_PAUSED 기본 0=켜짐 · 개발 모드면 쉼)
        import mw_photo_pool
        mw_photo_pool.start_loop(db)
    except Exception as error:
        log("WARN", f"사진 풀 스레드를 붙이지 못했습니다(루틴은 계속): {error}")


if __name__ == "__main__":  # 단독 점검: python mw_routines.py [--once] [--slot <slot_key>] [--dry]
    import argparse
    import sys

    try:  # Windows 콘솔(cp1252)에서도 한글 출력이 깨지지 않게
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    from mw_core import load_env

    load_env()
    parser = argparse.ArgumentParser(description="공통 루틴 러너 단독 실행")
    parser.add_argument("--once", action="store_true", help="한 바퀴(tick)만 돌고 끝낸다")
    parser.add_argument("--slot", default="", help="이 슬롯 키 하나만 지금 바로 실행한다(점검용)")
    parser.add_argument("--dry", action="store_true", help="--slot 과 함께: DB 기록 없이 핸들러만 호출")
    args = parser.parse_args()

    _ref = os.environ.get("LAB_REF", "odqxvjmllpmpbqgrdeyv").strip()
    _db = DB(_ref, os.environ.get("SUPABASE_PAT", "").strip())
    if args.slot:
        from mw_routine_handlers import HANDLERS
        _now = datetime.now(KST)
        _plans = _rows(_db, PLAN_SQL)
        _plan = next((p for p in _plans if p.get("slot_key") == args.slot), None)
        if not _plan:
            raise SystemExit(f"서버 슬롯이 아님: {args.slot}")
        if args.dry:
            _res = HANDLERS[_plan["handler"]]({
                "db": _db, "slot_key": args.slot, "slot": _plan,
                "run_date": _now.date().isoformat(), "now": _now,
            }) or {}
            print(json.dumps(_res, ensure_ascii=False, indent=1, default=str)[:4000])
        else:
            _row = next((r for r in _rows(_db, RUNS_SQL.format(date=lit(_now.date().isoformat())))
                         if r["slot_key"] == args.slot), None)
            _run_slot(_db, _plan, _now.date().isoformat(), _now, (_row or {}).get("tries") or 0)
        raise SystemExit(0)
    if args.once:
        print("tick ran:", tick(_db))
        raise SystemExit(0)
    _loop(_db)
