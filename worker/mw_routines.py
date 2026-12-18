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

from mw_core import DB, KST, lit, log
from mw_messages import insert_reply

POLL_SECONDS = max(5, int(os.environ.get("ROUTINE_POLL", "20") or 20))
RETRY_MINUTES = max(1, int(os.environ.get("ROUTINE_RETRY_MIN", "5") or 5))
MAX_TRIES = max(1, int(os.environ.get("ROUTINE_MAX_TRIES", "3") or 3))
DEADLINE_MIN = int(os.environ.get("ROUTINE_DEADLINE_MIN", str(22 * 60 + 30)) or (22 * 60 + 30))
STALE_RUNNING_MIN = 20          # running 인 채 이만큼 지나면 '중단'으로 보고 복구한다
CATCHUP_CUTOFF_MIN = 23 * 60 + 30   # 23:30 이후엔 새 복구 실행을 시작하지 않는다(자정 넘김 방지)

PLAN_SQL = """
select coalesce(json_agg(row_to_json(p) order by p.sort_order), '[]'::json) as rows from (
  select slot_key, title, weekdays, start_min, end_min, grace_min, sort_order,
         coalesce(detail->>'handler', '') as handler,
         coalesce(detail, '{}'::jsonb) as detail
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
        _finish_run(db, slot_key, run_date, status, note, link, evidence)
        log("INFO", f"루틴 완료 {slot_key} — {status} · {note[:140]!r}")
    except Exception as error:  # noqa: BLE001 - 실패는 retry/failed 로 남기고 계속 간다
        note = f"{type(error).__name__}: {str(error)[:300]}"
        log("ERROR", f"루틴 실패 {slot_key} (시도 {tries}/{MAX_TRIES}) — {note}")
        _mark_retry_or_fail(db, plan, run_date, tries, note,
                            {"error": note, "trace": traceback.format_exc(limit=3)[-900:]})


# ---------------------------------------------------------------- 한 바퀴(tick)
def tick(db: DB, now: datetime | None = None) -> int:
    """스케줄표를 한 번 읽고, 지금 돌려야 할 슬롯을 실행한다. 실행한 슬롯 수를 돌려준다."""
    now = now or datetime.now(KST)
    run_date = now.date().isoformat()
    minute = now.hour * 60 + now.minute
    weekday = now.isoweekday()
    plans = _rows(db, PLAN_SQL)
    runs = {row["slot_key"]: row for row in _rows(db, RUNS_SQL.format(date=lit(run_date)))}
    ran = 0

    for plan in plans:
        slot_key = plan.get("slot_key") or ""
        try:
            if weekday not in _weekdays(plan.get("weekdays")):
                continue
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
            if row and row.get("status") in ("done", "partial", "skipped", "failed"):
                continue
            if minute < start:
                continue
            if minute > CATCHUP_CUTOFF_MIN:
                continue
            if row and row.get("status") == "retry":
                next_at = _parse_ts(row.get("next_retry_at"))
                if next_at and now < next_at:
                    continue
                if int(row.get("tries") or 0) >= MAX_TRIES:
                    continue  # 이미 MAX_TRIES 소진 — 다음 tick 에서 failed 로 정리된다
            if not row and minute > window_end:
                # 예정 시각+유예가 지나도록 기록이 없다 → 누락(🔴)으로 보고 대기열에서 즉시 복구한다
                log("WARN", f"루틴 누락 감지 {slot_key} — 예정 {_hhmm(start)} · 유예 종료 {_hhmm(window_end)} → 복구 실행")
                _alert(db, f"⏰ [루틴 누락 복구] {plan.get('title')} ({slot_key}) — 예정 시각 {_hhmm(start)}이 "
                           f"지나도록 실행 기록이 없어 지금 자동 복구 실행을 시작합니다.")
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

    _deadline_sweep(db, plans, runs, now, minute, weekday, run_date)
    return ran


def _deadline_sweep(db: DB, plans: list, runs: dict, now: datetime, minute: int,
                    weekday: int, run_date: str) -> None:
    """22:30 이 되어도 오늘 끝내지 못한 슬롯이 있으면 메신저에 경고한다(슬롯당 1회)."""
    if minute < DEADLINE_MIN:
        return
    pending = []
    for plan in plans:
        slot_key = plan.get("slot_key") or ""
        if weekday not in _weekdays(plan.get("weekdays")):
            continue
        row = runs.get(slot_key)
        if row and row.get("status") in ("done", "partial", "skipped"):
            continue
        evidence = row.get("evidence") if isinstance(row, dict) else {}
        if isinstance(evidence, dict) and evidence.get("alerted"):
            continue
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
        try:
            tick(db)
        except Exception as error:  # noqa: BLE001 - 루프는 절대 죽지 않는다
            log("ERROR", f"루틴 러너 오류: {str(error)[:200]}")
        time.sleep(POLL_SECONDS)


def start_loop(db: DB) -> None:
    if _loop_state.get("thread") is not None:
        return
    thread = threading.Thread(target=_loop, args=(db,), name="routine_runner", daemon=True)
    _loop_state["thread"] = thread
    thread.start()


if __name__ == "__main__":  # 단독 점검: python mw_routines.py [--once] [--slot <slot_key>] [--dry]
    import argparse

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
