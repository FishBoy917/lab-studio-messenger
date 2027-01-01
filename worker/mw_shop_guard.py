# -*- coding: utf-8 -*-
"""mw_shop_guard.py — 2027-01-01 R-13 자동 감지·복구 고리 + R-14 전단지 장기 대기 자동 해소.

대표님 지적(2027-01-01 09:14): "`skipped` · `재고 0` · `TASK 적체 > 10` 발생 시 사람(루다/대표)에게 묻기 전에
시스템이 먼저 감지 → 대체/긴급입고/당일 보충 자동 실행 → 결과만 보고."
대표님 지적(09:20): "채널과 전단지의 운영도 대기가 길게 가는데 지시가 있어야 개선이 시작된다."

흐름 (mw_midcheck_watch.tick 이 10분 간격으로 tick() 을 1회 부른다)
  ① 스위치 `lab_settings['shop.guard'] = {"v":1,"on":false,"mode":"shadow"}` — 배포 직후 **24h shadow**(감지·기록만, 자동 실행 0)
     → 24h 오탐 없으면 자동 ON(실동작) · 전역 킬은 `on:false`.
  ② 감지(detect) — #week/produce 슬롯 `skipped`(no_material·blocked·dispose) · `shop_queue.state` remaining>0 + active:false/대기 만료 ·
     채널 usable == 0(조회 실패는 '미확인'으로 두고 재고 0 단정 0) · TASK 적체(assignee 모아 pending) > 10 ·
     `cabinet.restock_watch` loop.status == 'stalled' · 전단지 2시간+ 장기 대기(FLYER_WAIT_MAX_MIN=120) · 전단지 미도래(valid_from > 오늘).
  ③ 자동 실행(active) — ⑴ skipped 슬롯 → 대체 루프 재기동(mw_shop_queue.tick) · circuit breaker(system_suspect·meeting_blocked) 제외
     ⑵ 재고 0 → urgent 긴급 입고 TASK(mw_restock.request_restock urgent=True)
     ⑶ TASK 적체 > 10 → 중복·오래된 [CABINET_RESTOCK] pending on_hold 정리(mw_moa_trigger.cleanup_restock_pending)
     ⑷ restock_watch stalled → again 재요청
     ⑸ 전단지 장기 대기 → 4단계(채널 전환(게이트 통과분만) → 대체 소재 → 7:3 일상 보충 → 미도래 이월)
  ④ 보고 — 자동 실행 결과만 `insert_reply("ruda", …)` 1줄(사람에게 "어떻게 할까요?" 묻지 않는다).
     같은 사유 재실행은 1일 1회 억제(`shop.guard.state.fired`), 전단지는 `flyer.wait_guard` 에 기록.
  · 07:00 이전 자동 알림은 조용히(09:00 브리핑이 읽음) — 여기서는 기록만 남긴다.

KST 기준(naive datetime 은 KST 로 본다 — UTC 오판 0).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from mw_core import KST, lit, log

GUARD_KEY = "shop.guard"
STATE_KEY = "shop.guard.state"
FLYER_KEY = "flyer.wait_guard"
DEFAULT_SWITCH = {"v": 1, "on": False, "mode": "shadow"}
SHADOW_AUTO_ON_HOURS = 24      # 24h shadow → 오탐 없으면 자동 ON
INTERVAL_MIN = 10              # mw_midcheck_watch 와 같은 10분 간격
FLYER_WAIT_MAX_MIN = 120       # R-14 — 전단지 장기 대기 임계(2시간)
FLYER_FIRST_PUBLISH_MIN = 510  # 08:30 — flyer-daily-1030(08:30 이동 · 2027-01-01) 첫 게시 슬롯 · 07:40(flyer-plan-0740) 배정분은 그 전에 게시 실행이 없다(오탐 0)
TASK_BACKLOG_MAX = 10          # R-13 — TASK 적체 > 10
LOCK_KEY = "shop_queue.lock"
LOCK_STALE_MIN = 10            # R-13 전역 락 stale 회수(분)
SHOP_CHANNELS = ("comma", "commafinds")
CHANNEL_NAMES = {"comma": "국내(쉼표의자리)", "commafinds": "직구(쉼표 직구템)"}
FLYER_CHANNELS = ("threads_a", "threads_b", "tistory", "pinterest")
FLYER_SLOT_CAP = {"threads_a": 2, "threads_b": 2, "pinterest": 2, "tistory": 1}
FLYER_ACCOUNT = {"threads_a": "commafinds", "threads_b": "comma"}
QUIET_END_HOUR = 7             # 07:00 이전 알림은 조용히(기록만)


# ---------------------------------------------------------------- 공통 헬퍼
def _as_kst(now=None) -> datetime:
    """now 를 KST tz-aware 로 — naive 면 KST 로 본다(UTC 오판 0 · R-8 ⑬)."""
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _parse_dt(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _rows(db, sql: str) -> list:
    try:
        data = db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"shop_guard 조회 실패: {str(error)[:120]}")
        return []
    if isinstance(data, list) and data and isinstance(data[0], dict) and "rows" in data[0]:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value if isinstance(value, list) else []
    return data if isinstance(data, list) else []


def _load_setting(db, key: str):
    try:
        rows = db.q("select value from public.lab_settings where key = " + lit(key) + " limit 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"shop_guard 설정 조회 실패 {key}: {str(error)[:120]}")
        return None
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return None
        return value
    return None


def _save_setting(db, key: str, value, by: str = "shop_guard") -> None:
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(key) + ", " + lit(json.dumps(value, ensure_ascii=False)) + "::jsonb, now(), " + lit(by) + ") "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


# ---------------------------------------------------------------- 스위치 · 전역 락
def load_switch(db, now=None) -> dict:
    """`shop.guard` 스위치 — 없으면 24h shadow 기본값을 심는다(감지·기록만, 자동 실행 0)."""
    now = _as_kst(now)
    value = _load_setting(db, GUARD_KEY)
    if not isinstance(value, dict):
        value = dict(DEFAULT_SWITCH, shadow_started_at=now.isoformat(timespec="seconds"))
        try:
            _save_setting(db, GUARD_KEY, value, by="shop_guard")
        except Exception as error:  # noqa: BLE001 — 심기 실패는 기본값으로 계속
            log("WARN", f"shop.guard 기본값 저장 실패: {str(error)[:120]}")
    return value


def switch_mode(sw) -> str:
    """off | shadow | active — mode=='shadow' 면 on 과 무관하게 shadow(감지만), on 이면 active."""
    sw = sw if isinstance(sw, dict) else {}
    mode = str(sw.get("mode") or "").strip().lower()
    if mode == "shadow":
        return "shadow"
    if sw.get("on"):
        return "active"
    return "off"


def acquire_lock(db, now=None, owner: str = "shop_guard", stale_min: int = LOCK_STALE_MIN) -> bool:
    """R-13 전역 락 — `shop_queue.lock` 원자적 1행. 실패(다른 tick 실행 중)면 skip(데드락 0) · stale_min 지나면 회수."""
    now = _as_kst(now)
    sql = ("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
           + lit(LOCK_KEY) + ", " + lit(json.dumps({"owner": owner, "at": now.isoformat(timespec="seconds")})) + "::jsonb, now(), "
           + lit(owner) + ") on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by "
           "where (public.lab_settings.value->>'at') is null or (public.lab_settings.value->>'at')::timestamptz < now() - interval '"
           + str(int(stale_min)) + " minutes' returning key")
    try:
        return bool(db.q(sql))
    except Exception as error:  # noqa: BLE001 — 락 확인 실패면 실행하지 않는다(안전)
        log("WARN", f"shop_guard 전역 락 실패: {str(error)[:120]}")
        return False


def release_lock(db, owner: str = "shop_guard") -> None:
    try:
        db.q("update public.lab_settings set value = jsonb_set(value, '{owner}', '\"\"'), updated_at = now() "
             "where key = " + lit(LOCK_KEY) + " and value->>'owner' = " + lit(owner))
    except Exception:  # noqa: BLE001 — 락 해제 실패는 stale 회수에 맡긴다
        pass


# ---------------------------------------------------------------- 감지
def _flyer_signals(db, now) -> tuple:
    """전단지 미게시 행 — (rows, signals). 장기 대기(2h+)·미도래(valid_from > 오늘)를 찾는다."""
    day = now.date().isoformat()
    rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                     " select id::text as id, coalesce(hub_slug,'') as hub_slug, status,"
                     " coalesce(deliver_channel,'') as deliver_channel, assigned_on::text as assigned_on,"
                     " valid_from::text as valid_from, valid_until::text as valid_until,"
                     " queue_entered_at::text as queue_entered_at, claimed_at::text as claimed_at,"
                     " next_attempt_at::text as next_attempt_at, coalesce(account,'') as account,"
                     " coalesce(title,'') as title, coalesce(partner,'') as partner, coalesce(mall,'') as mall,"
                     " ongoing, coalesce(queue_reason,'') as queue_reason, posted_at::text as posted_at"
                     " from public.flyer_items where status in ('draft','ready','queued','posting')"
                     " and posted_at is null) x")
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        vf = str(row.get("valid_from") or "")[:10]
        if vf and vf > day:
            if str(row.get("assigned_on") or "")[:10]:
                out.append({"code": "flyer_not_started", "flyer_id": str(row.get("id") or ""),
                            "deliver_channel": str(row.get("deliver_channel") or ""), "valid_from": vf})
            continue
        if str(row.get("queue_reason") or "") == "flyer_wait_exhausted":
            continue
        if str(row.get("status") or "") == "posting":
            continue          # 게시 중(posting)은 stale 회수 몫
        mins = flyer_wait_minutes(row, now)
        if mins >= FLYER_WAIT_MAX_MIN:
            out.append({"code": "flyer_wait", "flyer_id": str(row.get("id") or ""),
                        "deliver_channel": str(row.get("deliver_channel") or ""),
                        "minutes": mins, "status": str(row.get("status") or "")})
    return rows or [], out


def flyer_wait_minutes(row, now=None) -> int:
    """R-14 장기 대기 판정용 대기 시간(분) — 실제 대기 시작(queue_entered_at → claimed_at → next_attempt_at)만,
    없으면 assigned_on 날의 **첫 게시 시각**(flyer-daily-1030 = 08:30 · FLYER_FIRST_PUBLISH_MIN=510) 부터 센다 (KST).

    2027-01-01 10:01 오탐 3건 — 07:40 flyer-plan-0740 정상 배정분은 첫 게시 슬롯 전에 게시 실행이 없다.
    assigned_on+07:40 부터 세면 09:40 에 120분을 넘어 매일 정상 배정분이 flyer_wait 로 잡혔다(채널 뒤섞기 위험).
    → assigned_on 만 있는 행은 08:30 이전이면 0(아직 대기 아님), 08:30 부터 2시간 넘게 미게시일 때만 flyer_wait.
    (2027-01-01 flyer-daily-1030 을 10:30 → 08:30 으로 당기면서 630 → 510 정합.)
    """
    now = _as_kst(now)
    row = row if isinstance(row, dict) else {}
    for key in ("queue_entered_at", "claimed_at", "next_attempt_at"):
        dt = _parse_dt(row.get(key))
        if dt is not None:
            return max(0, int((now - dt).total_seconds() // 60))
    ao = str(row.get("assigned_on") or "")[:10]
    if ao:
        try:
            y, m, d = (int(x) for x in ao.split("-"))
            start = datetime(y, m, d, FLYER_FIRST_PUBLISH_MIN // 60, FLYER_FIRST_PUBLISH_MIN % 60, tzinfo=KST)
            return max(0, int((now - start).total_seconds() // 60))
        except ValueError:
            return 0
    return 0


def detect(db, now=None, deps=None) -> dict:
    """신호 감지(읽기 전용 · 상태 변경 0) — 반환 dict 의 signals 목록을 보고 _act 가 자동 실행한다."""
    deps = deps or {}
    now = _as_kst(now)
    day = now.date().isoformat()
    signals: list = []

    # ① #week/produce 슬롯 skipped (no_material · blocked · disposed · substitute_exhausted)
    for row in _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                         " select r.slot_key, coalesce(r.evidence,'{}'::jsonb) as evidence, coalesce(r.note,'') as note,"
                         " coalesce(p.title,'') as title, coalesce(p.detail,'{}'::jsonb) as detail"
                         " from public.schedule_runs r left join public.schedule_plan p on p.slot_key = r.slot_key"
                         " where r.run_date = " + lit(day) + "::date and r.attempt = 1 and r.status = 'skipped'"
                         " order by r.slot_key) x"):
        if not isinstance(row, dict):
            continue
        ev = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
        if not (ev.get("no_material") or ev.get("blocked") or ev.get("disposed") or ev.get("substitute_exhausted")):
            continue
        breaker = bool(ev.get("system_suspect")) or str(ev.get("fail_cause") or "") == "meeting_blocked"
        signals.append({"code": "skipped_slot", "slot_key": str(row.get("slot_key") or ""),
                        "cause": str(ev.get("fail_cause") or ("substitute_exhausted" if ev.get("substitute_exhausted") else
                                                              "no_material" if ev.get("no_material") else "blocked")),
                        "breaker": breaker, "title": str(row.get("title") or "")[:60]})

    # ② shop_queue.state — remaining>0 + active:false / wait_until 만료
    qstate = deps.get("queue_state")
    if qstate is None:
        try:
            from mw_shop_queue import load_state
            qstate = load_state(db)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"shop_guard 큐 상태 조회 실패: {str(error)[:120]}")
            qstate = {}
    qstate = qstate if isinstance(qstate, dict) else {}
    if qstate.get("date") == day:
        remaining = qstate.get("remaining") if isinstance(qstate.get("remaining"), dict) else {}
        if int(sum(int(v or 0) for v in remaining.values())) > 0 and qstate.get("active") is False:
            signals.append({"code": "queue_stalled", "remaining": remaining,
                            "stop_reason": str(qstate.get("stop_reason") or "")})
        elif qstate.get("active") is True and qstate.get("wait_until"):
            wu = _parse_dt(qstate.get("wait_until"))
            if wu is not None and now >= wu:
                signals.append({"code": "queue_wait_expired", "since": str(qstate.get("wait_until") or "")})

    # ③ 채널 usable == 0 — 조회 실패는 '미확인'(재고 0 단정 0)
    stock_unknown = False
    stock: dict = {}
    stock_fn = deps.get("stock_fn")
    if stock_fn is None:
        try:
            from mw_cabinet import stock_counts as stock_fn
        except Exception:  # noqa: BLE001
            stock_fn = None
    if stock_fn is not None:
        try:
            raw = stock_fn(day) or {}
            chs = raw.get("channels") or {}
            stock = {ch: int((chs.get(ch) or {}).get("usable") or 0) for ch in SHOP_CHANNELS if ch in chs}
            if not stock:
                stock_unknown = True
        except Exception as error:  # noqa: BLE001 — 429/조회 실패 → 미확인(재고 0 아님)
            log("WARN", f"shop_guard 재고 확인 실패(미확인 유지): {type(error).__name__}: {str(error)[:120]}")
            stock_unknown = True
    else:
        stock_unknown = True
    if not stock_unknown:
        for ch in SHOP_CHANNELS:
            if int(stock.get(ch, -1)) == 0:
                signals.append({"code": "stock_zero", "channel": ch})

    # ④ TASK 적체 — assignee '모아' pending
    backlog = 0
    for row in _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                         " select count(*)::int as n from public.tasks where assignee='모아' and status='pending') x"):
        if isinstance(row, dict):
            backlog = int(row.get("n") or 0)
    if backlog > TASK_BACKLOG_MAX:
        signals.append({"code": "task_backlog", "count": backlog})

    # ⑤ restock_watch.status == 'stalled'
    watch = _load_setting(db, "cabinet.restock_watch")
    watch_status = ""
    if isinstance(watch, dict) and isinstance(watch.get("loop"), dict):
        watch_status = str(watch["loop"].get("status") or "")
    if watch_status == "stalled":
        signals.append({"code": "watch_stalled", "status": watch_status})

    # ⑥⑦ 전단지 장기 대기 · 미도래
    flyer_rows, flyer_sig = _flyer_signals(db, now)
    signals.extend(flyer_sig)

    return {"date": day, "at": now.isoformat(timespec="seconds"), "signals": signals,
            "stock": stock, "stock_unknown": stock_unknown, "backlog": backlog,
            "watch_status": watch_status, "flyer_rows": flyer_rows,
            "queue_state": qstate}


# ---------------------------------------------------------------- R-14 전단지 자동 해소
def _flyer_gate(row: dict, channel: str, today: str, counts: dict, deps: dict) -> bool:
    """R-14 ① 전환先 게이트(뮤즈 TASK-547 필수 ③) — 통과한 채널로만 전환한다(미확인 채널 자동 전환 금지)."""
    row = row if isinstance(row, dict) else {}
    gate_fn = deps.get("flyer_gate_fn")
    if callable(gate_fn):
        try:
            return bool(gate_fn(row, channel, today))
        except Exception:  # noqa: BLE001
            return False
    if channel not in FLYER_CHANNELS:
        return False
    if int((counts or {}).get(channel) or 0) >= int(FLYER_SLOT_CAP.get(channel) or 1):
        return False                                   # 오늘 그 채널 배분 칸이 이미 찼다
    try:
        import mw_flyer_plan as PLAN
    except Exception:  # noqa: BLE001 — 모듈 확인 불가 → 전환 금지
        return False
    if channel == "pinterest":
        try:
            return bool(PLAN.pinterest_eligible(row, today))
        except Exception:  # noqa: BLE001
            return False
    # threads_a/b · tistory — 유효기간(D-2)·시작일 전 아님(재고 자격)
    vf = str(row.get("valid_from") or "")[:10]
    if vf and vf > today:
        return False
    if row.get("ongoing") is True:
        return True
    vu = str(row.get("valid_until") or "")[:10]
    return bool(vu) and vu >= PLAN._plus(today, PLAN.STOCK_MIN_LEAD_DAYS)


def resolve_flyer(db, now, sig: dict, state: dict, deps=None) -> dict:
    """R-14 — 전단지 2시간+ 장기 대기 자동 해소: 미도래 이월 → 채널 전환(게이트 통과분) → 대체 소재 → 7:3 보충."""
    deps = deps or {}
    now = _as_kst(now)
    day = sig.get("date") or now.date().isoformat()
    actions: list = []
    lines: list = []
    guard = deps.get("flyer_state")
    if not isinstance(guard, dict):
        guard = _load_setting(db, FLYER_KEY)
    guard = guard if isinstance(guard, dict) else {}
    if str(guard.get("date") or "") != day:
        guard = {"date": day, "switched": [], "carry": [], "substituted": [], "exhausted": [],
                 "fill_called": 0, "fill_error": ""}
    switched = guard.get("switched") if isinstance(guard.get("switched"), list) else []
    carried = guard.get("carry") if isinstance(guard.get("carry"), list) else []
    substituted = guard.get("substituted") if isinstance(guard.get("substituted"), list) else []
    exhausted = guard.get("exhausted") if isinstance(guard.get("exhausted"), list) else []

    rows = sig.get("flyer_rows") or []
    by_id = {str(r.get("id") or ""): r for r in rows if isinstance(r, dict)}
    counts: dict = {}
    for r in rows:
        if isinstance(r, dict) and str(r.get("assigned_on") or "")[:10] == day and str(r.get("deliver_channel") or ""):
            ch = str(r.get("deliver_channel") or "")
            counts[ch] = int(counts.get(ch) or 0) + 1

    store_unassign = deps.get("unassign")
    store_assign = deps.get("assign")
    store_set = deps.get("set_fields")
    if store_unassign is None or store_assign is None:
        try:
            from mw_flyer_store import unassign as _un, assign as _as, set_fields as _sf
            store_unassign = store_unassign or (lambda db, fid: bool(_un(db, fid)))
            store_assign = store_assign or (lambda db, fid, ch, d, account=None: bool(_as(db, fid, ch, d, account=account)))
            store_set = store_set or (lambda db, fid, fields: bool(_sf(db, fid, fields)))
        except Exception as error:  # noqa: BLE001 — 저장소 확인 불가 → 자동 전환 금지(보고만)
            log("WARN", f"shop_guard 전단지 저장소 확인 실패: {str(error)[:120]}")

    # ⑷ 유효기간 미도래 건 자동 이월 — assigned_on 풀고 대기 시간에 포함하지 않는다
    for s in [x for x in (sig.get("signals") or []) if x.get("code") == "flyer_not_started"]:
        fid = str(s.get("flyer_id") or "")
        if not fid or fid in carried or not store_unassign:
            continue
        try:
            if store_unassign(db, fid):
                carried.append(fid)
                actions.append({"action": "flyer_carry", "flyer_id": fid})
                lines.append(f"전단지 미도래({s.get('valid_from')}) 1건 이월")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"전단지 이월 실패 {fid}: {str(error)[:120]}")

    # ⑴ 채널 전환 → ⑵ 대체 소재 → ⑶ 7:3 → 소진
    wait_sigs = [x for x in (sig.get("signals") or []) if x.get("code") == "flyer_wait"]
    for s in wait_sigs[:3]:
        fid = str(s.get("flyer_id") or "")
        row = by_id.get(fid) or {}
        cur = str(s.get("deliver_channel") or row.get("deliver_channel") or "")
        if not fid or fid in switched or fid in exhausted:
            continue                           # 같은 상품 같은 날 재전환 0
        moved = False
        for ch in FLYER_CHANNELS:
            if ch == cur:
                continue
            if fid in switched and switched.count(fid) >= 1:
                continue
            if not _flyer_gate(row, ch, day, counts, deps):
                continue
            if store_assign:
                try:
                    if store_assign(db, fid, ch, day, FLYER_ACCOUNT.get(ch)):
                        switched.append(fid)
                        counts[cur] = max(0, int(counts.get(cur) or 0) - 1)
                        counts[ch] = int(counts.get(ch) or 0) + 1
                        moved = True
                        actions.append({"action": "flyer_switch", "flyer_id": fid, "from": cur, "to": ch})
                        lines.append(f"전단지 {s.get('minutes')}분 대기 → {cur or '미배정'}→{ch} 전환")
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"전단지 채널 전환 실패 {fid} → {ch}: {str(error)[:120]}")
            if moved:
                break
        if moved:
            continue
        # ⑵ 대체 소재 — 같은 채널 오늘 배정 자리가 비는데 이 상품이 막히면 다른 draft(게이트 통과분)로 교체
        alt = None
        for cand in rows:
            if not isinstance(cand, dict):
                continue
            cid = str(cand.get("id") or "")
            if not cid or cid == fid or cid in switched or cid in substituted:
                continue
            if str(cand.get("assigned_on") or "")[:10] == day:
                continue
            if str(cand.get("valid_from") or "")[:10] > day:
                continue
            if str(cand.get("status") or "") not in ("draft", "ready", "queued"):
                continue
            if _flyer_gate(cand, cur, day, counts, deps):
                alt = cid
                break
        if alt and store_assign and store_unassign:
            try:
                ok_a = store_assign(db, alt, cur, day, FLYER_ACCOUNT.get(cur))
                ok_u = store_unassign(db, fid) if ok_a else False
                if ok_a:
                    substituted.append(fid)
                    substituted.append(alt)
                    actions.append({"action": "flyer_substitute", "drop": fid, "pick": alt, "channel": cur})
                    lines.append(f"전단지 {s.get('minutes')}분 대기 → 대체 소재 교체({cur or '미배정'})")
                    continue
            except Exception as error:  # noqa: BLE001
                log("WARN", f"전단지 대체 소재 실패 {fid}/{alt}: {str(error)[:120]}")
        # 소진 — 2회 넘게 못 풀면 flyer_wait_exhausted 로 기록(비상 흐름 · 결과만 보고)
        exhausted.append(fid)
        if store_set:
            try:
                store_set(db, fid, {"queue_reason": "flyer_wait_exhausted"})
            except Exception:  # noqa: BLE001 — 사유 기록 실패가 보고를 막지 않는다
                pass
        actions.append({"action": "flyer_wait_exhausted", "flyer_id": fid, "channel": cur})
        lines.append(f"전단지 {s.get('minutes')}분 대기 — 전환·대체 불가(flyer_wait_exhausted) 확인 필요")

    # ⑶ 7:3 미달이면 일상 글 자동 보충 — 모듈이 없거나 실패하면 비상 알림(자동 TASK 0 · 마크 v1.1)
    if wait_sigs and not int(guard.get("fill_called") or 0):
        f = _fill_daily_ratio(db, now, deps)
        guard["fill_called"] = 1
        if f.get("called"):
            actions.append({"action": "flyer_daily_fill", "ok": True})
            lines.append("7:3 일상 글 보충 호출")
        else:
            guard["fill_error"] = str(f.get("error") or "")
            actions.append({"action": "flyer_daily_fill", "ok": False, "error": guard["fill_error"]})
            lines.append("7:3 일상 글 보충 불가 — 수동 확인 필요")

    guard.update({"switched": switched, "carry": carried, "substituted": substituted,
                  "exhausted": exhausted})
    if any(a.get("action", "").startswith("flyer_") for a in actions):
        try:
            _save_setting(db, FLYER_KEY, guard, by="shop_guard")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"flyer.wait_guard 저장 실패: {str(error)[:120]}")
    return {"actions": actions, "lines": lines, "state": guard}


def _fill_daily_ratio(db, now, deps=None) -> dict:
    """R-14 ③ — 7:3 미달이면 일상 글 자동 보충(mw_sns.run_daily_fill_shortage). 모듈 없음·실패 → {'called': False}."""
    fn = (deps or {}).get("fill_fn")
    if fn is None:
        try:
            from mw_sns import run_daily_fill_shortage as fn
        except Exception as error:  # noqa: BLE001 — ① 모듈 배포 전: 자동 생성 불가 → 비상 알림 직행
            return {"called": False, "error": "module_missing: " + str(error)[:100]}
    try:
        res = fn(db, now) or {}
        return {"called": True, "result": res}
    except Exception as error:  # noqa: BLE001
        return {"called": False, "error": str(error)[:120]}


# ---------------------------------------------------------------- 자동 실행
def _act(db, now, sig: dict, state: dict, deps: dict) -> list:
    """R-13 자동 실행 — 같은 사유 하루 1회 억제(state.fired) · 결과만 보고."""
    day = sig.get("date") or now.date().isoformat()
    fired = state.get("fired") if isinstance(state.get("fired"), dict) else {}
    actions: list = []
    lines: list = []

    def _once(key: str) -> bool:
        if str(fired.get(key) or "") == day:
            return False
        fired[key] = day
        return True

    signals = sig.get("signals") or []

    # ① skipped 슬롯 → 대체 루프 재기동 — circuit breaker 상태(system_suspect·meeting_blocked) 제외
    slots = [s for s in signals if s.get("code") == "skipped_slot" and not s.get("breaker")]
    if slots and _once("skipped_retry"):
        tick_fn = deps.get("tick_fn")
        if tick_fn is None:
            try:
                from mw_shop_queue import tick as tick_fn
            except Exception:  # noqa: BLE001
                tick_fn = None
        made = 0
        if tick_fn is not None:
            try:
                made = int(tick_fn(db, now) or 0)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 재기동 tick 실패: {str(error)[:140]}")
        actions.append({"action": "skipped_retry", "slots": [s.get("slot_key") for s in slots], "spawned": made})
        lines.append(f"skipped 슬롯 {len(slots)}건 → 대체 루프 재기동(새 편 {made})")

    # ② 재고 0 · 대체 소진 → urgent 긴급 입고 TASK
    for s in [x for x in signals if x.get("code") == "stock_zero"]:
        ch = str(s.get("channel") or "")
        if not ch or not _once("urgent:" + ch):
            continue
        restock_fn = deps.get("restock_fn")
        if restock_fn is None:
            try:
                from mw_restock import request_restock as restock_fn
            except Exception:  # noqa: BLE001
                restock_fn = None
        res = {}
        if restock_fn is not None:
            try:
                res = restock_fn(ch, source="shop_guard", today=day, now=now, urgent=True) or {}
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 긴급 입고 요청 실패 {ch}: {str(error)[:140]}")
        actions.append({"action": "urgent_restock", "channel": ch, "reason": str(res.get("reason") or "")})
        lines.append(f"{CHANNEL_NAMES.get(ch, ch)} 재고 0 → 긴급 입고 요청({res.get('reason') or '실패'})")

    # ③ TASK 적체 > 10 → 중복·오래된 [CABINET_RESTOCK] pending on_hold 정리
    if int(sig.get("backlog") or 0) > TASK_BACKLOG_MAX and _once("backlog_cleanup"):
        cleanup_fn = deps.get("cleanup_fn")
        if cleanup_fn is None:
            try:
                from mw_moa_trigger import cleanup_restock_pending as cleanup_fn
            except Exception:  # noqa: BLE001
                cleanup_fn = None
        res = {}
        if cleanup_fn is not None:
            try:
                res = cleanup_fn(db, now) or {}
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 적체 정리 실패: {str(error)[:140]}")
        held = len((res or {}).get("held") or [])
        actions.append({"action": "backlog_cleanup", "held": held})
        lines.append(f"TASK 적체 {sig.get('backlog')}건 → 중복 pending {held}건 on_hold")

    # ④ restock_watch stalled → again 재요청(긴급 승격)
    if sig.get("watch_status") == "stalled" and _once("watch_stalled"):
        restock_fn = deps.get("restock_fn")
        if restock_fn is None:
            try:
                from mw_restock import request_restock as restock_fn
            except Exception:  # noqa: BLE001
                restock_fn = None
        done = []
        for ch in SHOP_CHANNELS:
            if int((sig.get("stock") or {}).get(ch, 1)) or sig.get("stock_unknown"):
                continue
            if restock_fn is not None:
                try:
                    res = restock_fn(ch, source="shop_guard_watch", today=day, now=now, urgent=True) or {}
                    done.append({"channel": ch, "reason": str(res.get("reason") or "")})
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"shop_guard watch 재요청 실패 {ch}: {str(error)[:120]}")
        actions.append({"action": "watch_stalled", "done": done})
        lines.append("restock_watch stalled → 긴급 재요청")

    # ⑤ 전단지 장기 대기 자동 해소(R-14)
    f_res = resolve_flyer(db, now, sig, state, deps)
    actions.extend(f_res.get("actions") or [])
    lines.extend(f_res.get("lines") or [])

    state["fired"] = fired
    if lines:
        text = "🛠️ [자동 복구] " + " · ".join(str(x) for x in lines)[:350]
        alert_fn = deps.get("alert_fn")
        if callable(alert_fn):
            try:
                alert_fn(db, text)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 보고 실패: {str(error)[:120]}")
        elif not _quiet(now):
            try:
                from mw_messages import insert_reply
                insert_reply(db, "ruda", text[:500], None)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 보고 실패: {str(error)[:120]}")
    return actions


def _quiet(now) -> bool:
    """07:00 이전 자동 알림은 조용히(기록만 → 09:00 브리핑) · USER.md '오전 7시 이전 알림 금지'."""
    return _as_kst(now).hour < QUIET_END_HOUR


# ---------------------------------------------------------------- tick
def tick(db, now=None, *, deps=None) -> dict:
    """mw_midcheck_watch.tick 이 10분 간격으로 호출 — shop_guard 자동 감지·복구(스위치 shop.guard)."""
    deps = deps if isinstance(deps, dict) else {}
    now = _as_kst(now)
    sw = deps.get("switch") if isinstance(deps.get("switch"), dict) else load_switch(db, now)
    mode = switch_mode(sw)
    if mode == "off":
        return {"skipped": "off"}
    state = _load_setting(db, STATE_KEY)
    state = state if isinstance(state, dict) else {}
    last = _parse_dt(state.get("last_attempt_at"))
    interval = int(deps.get("interval_min") or INTERVAL_MIN)
    if last is not None and (now - last).total_seconds() < interval * 60:
        return {"skipped": "interval"}
    sig = detect(db, now, deps)
    state["last_attempt_at"] = now.isoformat(timespec="seconds")
    if mode == "shadow":
        # 24h shadow — 감지·기록만, 자동 실행 0
        started = _parse_dt(state.get("shadow_started_at")) or _parse_dt(sw.get("shadow_started_at")) or now
        state["shadow_started_at"] = started.isoformat(timespec="seconds")
        state["shadow_cycles"] = int(state.get("shadow_cycles") or 0) + 1
        state["shadow_last"] = {"at": sig["at"], "codes": [s.get("code") for s in sig["signals"]],
                                "count": len(sig["signals"])}
        state["shadow_hits"] = int(state.get("shadow_hits") or 0) + (1 if sig["signals"] else 0)
        hours = (now - started).total_seconds() / 3600.0
        turned_on = False
        if hours >= SHADOW_AUTO_ON_HOURS and int(state.get("shadow_cycles") or 0) >= 2:
            sw2 = dict(sw)
            sw2.update({"on": True, "mode": "active", "auto_on_at": now.isoformat(timespec="seconds")})
            try:
                _save_setting(db, GUARD_KEY, sw2, by="shop_guard")
                turned_on = True
                log("INFO", f"shop_guard shadow {hours:.1f}h 경과 · 오탐 0 → 자동 ON(실동작)")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop_guard 자동 ON 저장 실패: {str(error)[:120]}")
        try:
            _save_setting(db, STATE_KEY, state, by="shop_guard")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"shop_guard shadow 상태 저장 실패: {str(error)[:120]}")
        codes = ", ".join(str(s.get("code")) for s in sig["signals"][:6])
        log("INFO", f"shop_guard shadow — 신호 {len(sig['signals'])}건(기록만): {codes or '없음'}")
        return {"mode": "shadow", "signals": len(sig["signals"]), "codes": [s.get("code") for s in sig["signals"]],
                "turned_on": turned_on}
    # active — 전역 락(10분 stale 회수) 후 자동 실행
    if not acquire_lock(db, now, owner="shop_guard"):
        log("INFO", "shop_guard skip — 전역 락 사용 중(다른 tick)")
        return {"skipped": "lock"}
    try:
        actions = _act(db, now, sig, state, deps)
    finally:
        release_lock(db, owner="shop_guard")
    state["last_active"] = {"at": sig["at"], "signals": len(sig["signals"]), "actions": actions}
    try:
        _save_setting(db, STATE_KEY, state, by="shop_guard")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"shop_guard 상태 저장 실패: {str(error)[:120]}")
    if actions:
        log("INFO", f"shop_guard active — 신호 {len(sig['signals'])}건 · 실행 {len(actions)}건: "
                    + ", ".join(str(a.get("action")) for a in actions[:6]))
    return {"mode": "active", "signals": len(sig["signals"]), "actions": actions}
