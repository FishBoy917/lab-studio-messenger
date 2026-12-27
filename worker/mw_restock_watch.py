# -*- coding: utf-8 -*-
"""mw_restock_watch.py — 2026-12-28 RCW-2: 뮤즈 정기 충원 지연·미실행 자동 감시 + 실수량 카운터 체크 루프.

배경(대표님 2026-12-28 05:09 "3시간 간격의 입고 처리가 지연이 되었는데.. 왜 시스템에선 가만히 있었는지",
      05:17 "소싱을 요청 했다고 해서 시스템이 될때까지 기다리지 말고 중간중간 입고 수량을 체크해서 뮤즈에게 요청하는 방식…",
      05:21 "요청 -> 30분 단위 체크 -> 국내n건, 직구n건 부족 or 추가 등 으로 카운터을 지정하면 되지 않을까요?"):
  · 정기 충원(00:00부터 3시간마다 — 00·03·06·09·12·15·18·21시 KST · 00:00 이 핵심 메인 회차)은
    뮤즈 자체 스케줄러가 돌린다. 12/27·12/28 04:00 회차가 실행 흔적 0으로 미실행됐고
    01:00~05:00 쇼핑 제작이 재고 0으로 멈췄는데도 집 서버에는 감시·알림 장치가 0줄이었다.

mw_routines.tick 이 매 tick 호출하는 tick() 이 두 가지를 한다:
  (A) 실수량 카운터 체크 루프(stock_loop · 30분 단위)
      ① 요청 시 기준 수량(base_dom/base_ovr)과 목표(target_dom/target_ovr) — mw_restock.state['last_request'] 에 기록된 값.
      ② 30분(LOOP_MIN)마다 현재 대기 수량(국내/직구)을 직접 세어 부족 국내 N건 · 직구 M건 = max(0, 목표 − 대기) 계산.
      ③ 직전 체크 대비 +1건 이상 늘었으면 '정상 진행 중(progressing)'으로 기록하고 다음 30분 유지.
      ④ 직전 체크 대비 +0건 이하이고 아직 부족(N>0 또는 M>0)이면 → 딱 부족한 수량(국내 N건 · 직구 M건)으로
         즉시 재요청/독려(request_restock again=True · source='restock_watch_loop' · need = TARGET_STOCK − 대기).
         무한 도배 방지 상한은 '회차당 최대 재요청 횟수'(RESTOCK_WATCH_RENUDGE_CAP · 기본 2 · 채널별 · 회차=00:00부터 3시간 블록).
      ⑤ N=0 그리고 M=0 이면 '완료·종료(done)'.
  (B) 회차 감시(_round_check) — 유예(기본 60분)가 지난 가장 최근 정기 충원 회차에 대해, 대기 재고가 LOW_STOCK(기본 3)건
      미만인데 회차 시각 이후 새로 입고된 '대기' 행(created_time ≥ 회차 시각)이 0건이면 '지연·미실행'으로
      판정해 회차당 1번만: ① 자동 경고 기록(메신저 루다 이름 insert_reply + lab_settings['cabinet.restock_watch']
      (09:00 브리핑이 읽음) + public.tasks 기록 행 assignee 루다 · [RESTOCK_WATCH]) ② 자동 재입고 의뢰 1회.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from mw_core import KST, lit, log

STATE_KEY = "cabinet.restock_watch"
CHANNELS = (("comma", "국내(쉼표의자리)"), ("commafinds", "직구(쉼표 직구템)"))
NAMES = dict(CHANNELS)
DEFAULT_ROUND_HOURS = "0,3,6,9,12,15,18,21"   # 00:00부터 3시간마다 (TASK-236 · 운영 지침 '충원 주기')
DEFAULT_GRACE_MIN = 60                        # 회차 시각 + 60분 유예(45~60분) 뒤 판정
DEFAULT_LOW_STOCK = 3                         # 회차 감시 경고 기준 — 대기 이 아래면 부족
DEFAULT_LOOP_MIN = 30                         # 실수량 카운터 체크 간격(분) — 30분 단위
DEFAULT_TARGET_STOCK = 5                      # 정기 충원 목표 대기 수량(재입고 TARGET_STOCK 과 동일)
DEFAULT_RENUDGE_CAP = 2                       # 회차당 최대 재요청/독려 횟수(채널별 · 회차 = 00:00부터 3시간 블록)
KEEP_ROUNDS = 8


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, "")).strip() or default)
    except ValueError:
        return default


def _on() -> bool:
    return os.environ.get("RESTOCK_WATCH_ENABLED", "1").lower() not in ("0", "false", "no", "off")


def _round_hours() -> list:
    raw = os.environ.get("RESTOCK_WATCH_ROUND_HOURS", DEFAULT_ROUND_HOURS)
    out = []
    for part in str(raw).split(","):
        try:
            h = int(part.strip())
        except ValueError:
            continue
        if 0 <= h <= 23 and h not in out:
            out.append(h)
    return sorted(out) or [0, 3, 6, 9, 12, 15, 18, 21]


def _kst(now=None) -> datetime:
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt
    except ValueError:
        return None


def due_round(now=None, grace_min: int | None = None):
    """유예가 지난 가장 최근 정기 충원 회차 — (회차 datetime, 회차 키 'YYYY-MM-DDTHH:00') · 없으면 (None, '')."""
    now = _kst(now)
    grace = _env_int("RESTOCK_WATCH_GRACE_MIN", DEFAULT_GRACE_MIN) if grace_min is None else int(grace_min)
    base = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    best = None
    for day in (0, 1):
        for h in _round_hours():
            rt = base + timedelta(days=day, hours=h)
            if now >= rt + timedelta(minutes=grace) and (best is None or rt > best):
                best = rt
    if best is None:
        return None, ""
    return best, best.strftime("%Y-%m-%dT%H:%M")


def _load_state(db) -> dict:
    rows = db.q("select value from public.lab_settings where key = " + lit(STATE_KEY) + " limit 1")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        if isinstance(value, dict):
            return value
    return {}


def _save_state(db, state: dict) -> None:
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(STATE_KEY) + ", " + lit(json.dumps(state, ensure_ascii=False)) + "::jsonb, now(), 'restock_watch') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


def _default_stock(today: str) -> dict:
    from mw_cabinet import stock_counts
    return stock_counts(today)


def _default_query(round_dt: datetime) -> list:
    """회차 시각 이후 수정된 캐비넷 행 — 신규 입고·탈락·출고 등 '결과 기록' 판정용."""
    from mw_cabinet import query
    iso = round_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return query(filter_body={"timestamp": "last_edited_time",
                              "last_edited_time": {"on_or_after": iso}},
                 sorts=[{"timestamp": "last_edited_time", "direction": "descending"}],
                 page_size=100, max_pages=2)


def _default_request(channel: str, today: str, now, db, again: bool = False) -> dict:
    from mw_restock import request_restock
    return request_restock(channel, source=("restock_watch_loop" if again else "restock_watch"),
                           today=today, now=now, db=db, again=bool(again)) or {}


def _default_restock_state(db) -> dict:
    """mw_restock.state('cabinet.restock') — '요청 시 기준 수량·목표'(last_request)를 읽기 위한 것."""
    from mw_restock import _load_state as _load_restock_state
    return _load_restock_state(db) or {}


def _default_alert(db, text: str) -> None:
    from mw_messages import insert_reply
    insert_reply(db, "ruda", text[:3500], None)


def current_round_key(now=None) -> str:
    """지금 시각이 속한 정기 충원 회차 키('YYYY-MM-DDTHH:00') — 00:00부터 3시간 블록. '회차당 재요청 횟수'의 기준."""
    now = _kst(now)
    hours = [h for h in _round_hours() if h <= now.hour]
    if hours:
        return now.strftime("%Y-%m-%d") + "T%02d:00" % max(hours)
    last = _round_hours()[-1]
    return (now - timedelta(days=1)).strftime("%Y-%m-%d") + "T%02d:00" % last


def _insert_task(db, title: str, description: str) -> str:
    """public.tasks 기록 행(assignee 루다 · pending) — 경고 이력이 태스크 기록으로 남는다."""
    who = ", (select representative_user_id from app_private.settings where singleton))"
    sql = ("insert into public.tasks (title, description, status, assignee, created_by) values ("
           + lit(str(title)[:180]) + ", " + lit(str(description)[:8000]) + ", 'pending', '루다'" + who
           + " returning id::text as id")
    rows = db.q(sql)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


def _prune_rounds(rounds: dict) -> dict:
    if len(rounds) <= KEEP_ROUNDS:
        return rounds
    keys = sorted(rounds.keys())[-KEEP_ROUNDS:]
    return {k: rounds[k] for k in keys}


def _count_fresh(rows, round_dt: datetime, channel: str = "") -> int:
    """회차 시각 이후 '새로 입고된 대기 행' 수 — 2026-12-28 뮤즈 TASK-340·341 필수 보완.

    신규 생성(created_time ≥ 회차 시각) + 상태 '대기' + 구분(국내/직구) 있는 상품 행만 센다.
    channel 을 주면 그 채널 행만 센다(채널별 판정 — 한 채널만 입고돼도 다른 저재고 채널 경고가 꺼지지 않게).
    탈락·사용완료·기존 행 수정(01:00 제작 출고가 기존 대기 행을 사용완료로 바꾸는 것 등)은
    활동으로 세지 않는다. 운영 지침 안내 행(상태 보류·구분 없음)도 제외.
    """
    n = 0
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if str(r.get("status") or "") != "대기":
            continue
        ch = str(r.get("channel") or "")
        if not ch or (channel and ch != channel):
            continue
        created = _parse_dt(r.get("created_time"))
        if created is not None and created >= round_dt:
            n += 1
    return n


def stock_loop(db, now, state: dict, stock_fn=None, request_fn=None, restock_state_fn=None):
    """(A) 실수량 카운터 체크 루프 — 30분(LOOP_MIN)마다 대기 수량을 직접 세어 부족분을 다시 요청/독려한다.

    대표님 05:21 확정: 요청 시 base/target 기록 → 30분 단위 체크 → 부족 국내 N건 · 직구 M건 계산 →
      직전 체크 대비 +1건 이상 늘면 '정상 진행 중' · +0건 이하이고 부족하면 딱 그 부족 수량으로 즉시 재요청/독려 ·
      N=0 && M=0 이면 '완료·종료'. 상한은 회차당 최대 재요청 횟수(RESTOCK_WATCH_RENUDGE_CAP)만.
    반환: 아직 간격 전이면 None, 실행했으면 결과 dict.
    """
    now = _kst(now)
    interval = max(5, _env_int("RESTOCK_WATCH_LOOP_MIN", DEFAULT_LOOP_MIN))
    lp = state.get("loop") if isinstance(state.get("loop"), dict) else {}
    lp = dict(lp)
    today = now.date().isoformat()
    if str(lp.get("date") or "") != today:
        lp = {"date": today, "last_check_at": "", "last_stock": {}, "history": []}
    last_at = _parse_dt(lp.get("last_check_at"))
    if last_at is not None and (now - last_at).total_seconds() < interval * 60:
        return None
    try:
        stock = (stock_fn or _default_stock)(today)
    except Exception as error:  # noqa: BLE001 — 조회 실패는 다음 tick 에 다시 본다(간격 기록 안 함)
        log("WARN", f"[정기 충원 감시] 실수량 체크 실패: {str(error)[:140]}")
        return {"error": "stock"}
    chs = (stock or {}).get("channels") or {}
    usable = {"dom": int((chs.get("comma") or {}).get("usable") or 0),
              "ovr": int((chs.get("commafinds") or {}).get("usable") or 0)}
    # ① 요청 시 기준 수량·목표 — mw_restock.state['last_request'](요청 때 기록) 우선
    try:
        rs = (restock_state_fn or _default_restock_state)(db) or {}
    except Exception as error:  # noqa: BLE001 — 기준 조회 실패는 기본 목표·직전 체크값으로 대체
        log("WARN", f"[정기 충원 감시] 요청 기준 조회 실패: {str(error)[:140]}")
        rs = {}
    lr = rs.get("last_request") if isinstance(rs.get("last_request"), dict) else {}
    target_default = _env_int("RESTOCK_WATCH_TARGET_STOCK", DEFAULT_TARGET_STOCK)
    target = {"dom": int(((lr.get("target") or {}).get("dom")) or target_default),
              "ovr": int(((lr.get("target") or {}).get("ovr")) or target_default)}
    base = lr.get("base") if isinstance(lr.get("base"), dict) else dict(lp.get("last_stock") or {})
    base_at = str(lr.get("at") or lp.get("base_at") or "")
    prev = lp.get("last_stock") if isinstance(lp.get("last_stock"), dict) else {}
    # ② 부족 국내 N건 · 직구 M건
    shortage = {"dom": max(0, target["dom"] - usable["dom"]),
                "ovr": max(0, target["ovr"] - usable["ovr"])}
    delta = {"dom": None, "ovr": None}
    if prev:
        delta = {"dom": usable["dom"] - int(prev.get("dom") or 0),
                 "ovr": usable["ovr"] - int(prev.get("ovr") or 0)}
    rk = current_round_key(now)
    renudge = lp.get("renudge") if isinstance(lp.get("renudge"), dict) else {}
    if renudge.get("round_key") != rk:
        renudge = {"round_key": rk, "counts": {"dom": 0, "ovr": 0}}
    counts = dict(renudge.get("counts") or {})
    cap = max(1, _env_int("RESTOCK_WATCH_RENUDGE_CAP", DEFAULT_RENUDGE_CAP))
    asked = {}
    if shortage["dom"] == 0 and shortage["ovr"] == 0:
        status = "done"                    # ⑤ N=0 && M=0 → 완료·종료
    elif not prev:
        status = "baseline"                # 첫 체크(또는 날짜 바뀜 첫 체크) — 기준만 잡는다
    elif (int(delta.get("dom") or 0) + int(delta.get("ovr") or 0)) >= 1:
        status = "progressing"             # ③ 직전 체크 대비 +1건 이상 → 정상 진행 중 · 다음 30분
    else:
        status = "stalled"                 # ④ +0건 이하 · 아직 부족 → 딱 부족한 수량으로 즉시 재요청/독려
        for key, ch in (("dom", "comma"), ("ovr", "commafinds")):
            if shortage[key] <= 0:
                continue
            if int(counts.get(key) or 0) >= cap:
                asked[ch] = {"requested": False, "reason": "round_cap", "task_id": "",
                             "need": shortage[key]}
                continue
            try:
                res = (request_fn or _default_request)(ch, today, now, db, True) or {}
            except Exception as error:  # noqa: BLE001 — 다시 요청 실패가 체크 루프를 막지 않는다
                res = {"requested": False, "reason": "error", "detail": str(error)[:160]}
            asked[ch] = {"requested": bool(res.get("requested")), "reason": str(res.get("reason") or ""),
                         "task_id": str(res.get("task_id") or ""), "need": shortage[key]}
            if res.get("requested"):
                counts[key] = int(counts.get(key) or 0) + 1
    lp.update({"last_check_at": now.isoformat(timespec="seconds"), "last_stock": usable,
               "base": base, "base_at": base_at, "target": target,
               "shortage": shortage, "delta": delta, "round_key": rk, "status": status,
               "renudge": {"round_key": rk, "counts": counts}, "last_asked": asked})
    hist = lp.get("history") if isinstance(lp.get("history"), list) else []
    hist.append({"at": lp["last_check_at"], "dom": usable["dom"], "ovr": usable["ovr"],
                 "shortage": shortage, "delta": delta, "status": status,
                 "asked": {k: {"requested": v.get("requested"), "reason": v.get("reason")}
                           for k, v in asked.items()}})
    lp["history"] = hist[-12:]
    state["loop"] = lp
    if asked or status in ("stalled", "done"):
        log("INFO", f"[정기 충원 감시] 실수량 체크 {status} — 대기 국내 {usable['dom']}·직구 {usable['ovr']} · "
                    f"부족 국내 {shortage['dom']}건·직구 {shortage['ovr']}건 · delta {delta} · "
                    f"다시 요청 {asked}")
    return {"checked_at": lp["last_check_at"], "stock": usable, "shortage": shortage, "delta": delta,
            "status": status, "asked": asked, "round_key": rk,
            "base": base, "target": target}


def _round_check(db, now, state: dict, rt, rk: str, stock_fn=None, query_fn=None,
                 request_fn=None, alert_fn=None) -> dict:
    """(B) 정기 충원 회차 감시 — 유예가 지난 회차를 1번만 평가한다."""
    rounds = state.get("rounds") if isinstance(state.get("rounds"), dict) else {}
    prev = rounds.get(rk) if isinstance(rounds.get(rk), dict) else {}
    if prev.get("evaluated") is True:
        return {"round": rk, "result": prev.get("result") or "", "skipped": "evaluated"}
    today = now.date().isoformat()
    try:
        stock = (stock_fn or _default_stock)(today)
    except Exception as error:  # noqa: BLE001 — 재고 조회 실패는 다음 tick 에 다시 본다
        log("WARN", f"[정기 충원 감시] 재고 확인 실패 {rk}: {str(error)[:140]}")
        return {"error": "stock", "round": rk}
    chs = (stock or {}).get("channels") or {}
    usable = {ch: int((chs.get(ch) or {}).get("usable") or 0) for ch, _ in CHANNELS}
    low = [ch for ch, _ in CHANNELS if usable[ch] < _env_int("RESTOCK_WATCH_LOW_STOCK", DEFAULT_LOW_STOCK)]

    entry = {"round": rk, "evaluated": False, "checked_at": now.isoformat(timespec="seconds"),
             "stock": usable, "low": low, "fresh": {}, "warned": False, "restock": {}}
    if not low:
        entry.update({"evaluated": True, "result": "ok"})
        _store(db, state, rk, entry)
        return {"round": rk, "result": "ok", "stock": usable, "low": low}

    try:
        rows = (query_fn or _default_query)(rt)
    except Exception as error:  # noqa: BLE001 — 조회 실패는 다음 tick 에 다시 본다(경고·요청 전에 확인)
        log("WARN", f"[정기 충원 감시] 캐비넷 변동 조회 실패 {rk}: {str(error)[:140]}")
        return {"error": "query", "round": rk}
    # 뮤즈 TASK-341 필수 보완 1 — fresh 를 채널별로 따로 센다: 한 채널만 새로 입고돼도
    #   다른 저재고 채널의 경고·자동 재입고 요청이 꺼지지 않게.
    fresh_map = {ch: _count_fresh(rows, rt, ch) for ch, _ in CHANNELS}
    needing = [ch for ch in low if fresh_map.get(ch, 0) == 0]
    entry["fresh"] = fresh_map
    entry["fresh_by_low"] = {ch: fresh_map.get(ch, 0) for ch in low}
    if not needing:
        entry.update({"evaluated": True, "result": "active"})
        _store(db, state, rk, entry)
        return {"round": rk, "result": "active", "stock": usable, "low": low, "fresh": fresh_map}

    # ── 지연·미실행 판정: ① 자동 재입고 의뢰 1회(채널별 · 같은 회차 1회) ─────────────────────────
    asked = {}
    for ch in needing:
        if ch in (prev.get("restock") or {}):
            asked[ch] = prev["restock"][ch]
            continue
        try:
            res = (request_fn or _default_request)(ch, today, now, db) or {}
        except Exception as error:  # noqa: BLE001 — 재입고 요청 실패가 경고를 막지 않는다
            res = {"requested": False, "reason": "error", "detail": str(error)[:160]}
        asked[ch] = {"requested": bool(res.get("requested")), "reason": str(res.get("reason") or ""),
                     "task_id": str(res.get("task_id") or ""), "need": res.get("need")}
    entry["restock"] = asked

    # ── ② 자동 경고 기록 ───────────────────────────────────────────────────────────────────
    names_txt = " · ".join(f"{NAMES[ch]} {usable[ch]}건" for ch, _ in CHANNELS)
    low_txt = ", ".join(f"{NAMES[ch]} {usable[ch]}건" for ch in needing)
    fresh_txt = ", ".join(f"{NAMES[ch]} {fresh_map.get(ch, 0)}건" for ch in low if fresh_map.get(ch, 0) > 0)
    asks_txt = []
    for ch in needing:
        a = asked.get(ch) or {}
        if a.get("requested"):
            asks_txt.append(f"{NAMES[ch]} → 재입고 요청함(#{str(a.get('task_id') or '')[:8]})")
        elif a.get("reason") == "requested":
            asks_txt.append(f"{NAMES[ch]} → 재입고 요청함")
        else:
            asks_txt.append(f"{NAMES[ch]} → 재입고 요청 안 함({a.get('reason') or '사유 없음'})")
    round_label = rt.strftime("%Y-%m-%d %H:%M")
    lines = [
        f"⚠️ [캐비넷 정기 충원 지연] {round_label} 회차 — 유예 {_env_int('RESTOCK_WATCH_GRACE_MIN', DEFAULT_GRACE_MIN)}분이 지났는데 "
        f"이 회차 새 입고·결과 기록이 0건입니다.",
        f"· 대기 재고: {names_txt} (경고 기준 {_env_int('RESTOCK_WATCH_LOW_STOCK', DEFAULT_LOW_STOCK)}건 미만 — {low_txt})",
        "· 이 회차 새 입고(대기 신규): " + (fresh_txt or "0건"),
        "· 뮤즈 정기 충원 스케줄러(00·03·06·09·12·15·18·21시)가 이 회차를 실행하지 않았을 가능성이 있습니다.",
        "· 자동 재입고 의뢰 1회: " + " / ".join(asks_txt),
    ]
    message = "\n".join(lines)
    alerted = False
    try:
        (alert_fn or _default_alert)(db, message)
        alerted = True
    except Exception as error:  # noqa: BLE001 — 경고 저장 실패는 다음 tick 에 다시 시도(entry.evaluated 는 False 유지)
        log("WARN", f"[정기 충원 감시] 경고 메시지 저장 실패 {rk}: {str(error)[:140]}")
    task_id = ""
    if alerted:
        try:
            task_id = _insert_task(db, f"[캐비넷 정기 충원 지연] {round_label} 회차 — {low_txt} · 신규 입고 0건",
                                   message + "\n\n[RESTOCK_WATCH] " + json.dumps(
                                       {"round": rk, "stock": usable, "low": low, "fresh": fresh_map,
                                        "needing": needing, "restock": asked}, ensure_ascii=False))
        except Exception as error:  # noqa: BLE001 — 태스크 기록 실패가 경고를 되돌리지 않는다
            log("WARN", f"[정기 충원 감시] 기록 태스크 저장 실패 {rk}: {str(error)[:140]}")

    entry.update({"evaluated": bool(alerted), "result": "warned" if alerted else "alert_failed",
                  "warned": bool(alerted), "alerted_at": now.isoformat(timespec="seconds") if alerted else "",
                  "message": message, "task_id": task_id, "needing": needing})
    if alerted:
        alerts = state.get("alerts_today") if isinstance(state.get("alerts_today"), list) else []
        if state.get("alerts_today_date") != today:
            alerts = []
        alerts.append({"round": rk, "at": entry["alerted_at"], "stock": usable, "low": low,
                       "needing": needing, "message": message, "task_id": task_id})
        state["alerts_today"] = alerts[-8:]
        state["alerts_today_date"] = today
        state["last_alert"] = {"round": rk, "at": entry["alerted_at"], "message": message, "task_id": task_id}
        log("WARN", f"[정기 충원 감시] {rk} 회차 미실행/지연 경고 — {low_txt} · 신규 기록 0건 · "
                    f"재입고 의뢰 {', '.join(ch for ch in low if (asked.get(ch) or {}).get('requested')) or '없음'}")
    _store(db, state, rk, entry, prune=False)
    return {"round": rk, "result": entry["result"], "stock": usable, "low": low, "fresh": fresh_map,
            "needing": needing, "restock": asked, "task_id": task_id}


def tick(db, now=None, stock_fn=None, query_fn=None, request_fn=None, alert_fn=None,
         restock_state_fn=None) -> dict:
    """감시 1회(mw_routines.tick 이 매 tick 호출) — (A) 실수량 카운터 체크 루프 + (B) 회차 감시."""
    if not _on():
        return {"skipped": "disabled"}
    now = _kst(now)
    try:
        state = _load_state(db)
    except Exception as error:  # noqa: BLE001 — 상태 조회 실패는 다음 tick 에 다시 본다
        log("WARN", f"[정기 충원 감시] 상태 조회 실패: {str(error)[:140]}")
        return {"error": "state"}
    try:
        from mw_cabinet import cabinet_mode
        if not cabinet_mode():
            return {"skipped": "cabinet_mode_off"}
    except Exception:  # noqa: BLE001 — 모드 확인 실패는 감시를 막지 않는다
        pass
    out = {}
    try:  # (A) 실수량 체크 루프 — 40분 간격
        loop_res = stock_loop(db, now, state, stock_fn=stock_fn, request_fn=request_fn,
                              restock_state_fn=restock_state_fn)
    except Exception as error:  # noqa: BLE001 — 루프 오류가 회차 감시를 막지 않는다
        log("WARN", f"[정기 충원 감시] 실수량 체크 루프 오류: {str(error)[:140]}")
        loop_res = None
    if loop_res is not None:
        out.update(loop_res)
        if not loop_res.get("error"):
            try:
                _save_state(db, state)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"[정기 충원 감시] 실수량 체크 상태 저장 실패: {str(error)[:140]}")
    # (B) 회차 감시 — 유예가 지난 가장 최근 회차를 1번만 평가
    rt, rk = due_round(now)
    if rk:
        try:
            out.update(_round_check(db, now, state, rt, rk, stock_fn=stock_fn, query_fn=query_fn,
                                    request_fn=request_fn, alert_fn=alert_fn))
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[정기 충원 감시] 회차 감시 오류 {rk}: {str(error)[:140]}")
            out["error"] = "round"
            out["round"] = rk
    else:
        out["round"] = ""
    return out


def _store(db, state: dict, rk: str, entry: dict, prune: bool = True) -> None:
    rounds = state.get("rounds") if isinstance(state.get("rounds"), dict) else {}
    rounds[rk] = entry
    state["rounds"] = _prune_rounds(rounds) if prune else rounds
    state["updated_at"] = entry.get("checked_at") or ""
    try:
        _save_state(db, state)
    except Exception as error:  # noqa: BLE001 — 상태 저장 실패가 감시 결과를 되돌리지 않는다
        log("WARN", f"[정기 충원 감시] 상태 저장 실패 {rk}: {str(error)[:140]}")
