# -*- coding: utf-8 -*-
"""selfcheck_restock_watch.py — RCW-2 뮤즈 정기 충원 지연·미실행 자동 감시 + 실수량 체크 루프(mw_restock_watch) 자체 점검.

오프라인(모의 DB·stock_fn·query_fn·request_fn·alert_fn 만 사용, 네트워크 0).
통과 → SELFCHECK OK 38/38 · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_restock_watch as W  # noqa: E402
import mw_cabinet as C  # noqa: E402
from unittest.mock import patch  # noqa: E402


def T(db, **kw):
    """cabinet_mode()=True 로 감싼 tick — 대부분 시나리오가 캐비넷 모드 ON 전제."""
    kw.setdefault("restock_state_fn", lambda _db: {})
    with patch.object(C, "cabinet_mode", return_value=True):
        return W.tick(db, **kw)

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 28, 1, 5, 0, tzinfo=KST)   # 00:00 회차(유예 60분) → 01:00 경과 직후

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """lab_settings select/insert · tasks insert 만 응답하는 모의 DB."""

    def __init__(self, state=None, fail_task=False, fail_state=False):
        self.state = state
        self.fail_task = fail_task
        self.fail_state = fail_state
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select value from public.lab_settings"):
            if self.fail_state:
                raise RuntimeError("state down")
            return [{"value": self.state}] if self.state is not None else []
        if s.startswith("insert into public.tasks"):
            if self.fail_task:
                raise RuntimeError("db down")
            return [{"id": "99999999-1111-2222-3333-444444444444"}]
        return []


def stock(comma=1, commafinds=0):
    def f(today=None):
        return {"date": "2026-12-28", "channels": {
            "comma": {"ready": comma, "usable": comma, "duplicate": 0, "no_date": 0},
            "commafinds": {"ready": commafinds, "usable": commafinds, "duplicate": 0, "no_date": 0}}}
    return f


def no_rows(_round_dt):
    return []


def fresh_rows(_round_dt):
    return [{"page_id": "p1", "status": "대기", "channel": "comma",
             "created_time": "2026-12-27T16:30:00.000Z",        # 2026-12-28 01:30 KST · 신규 생성
             "last_edited_time": "2026-12-27T16:30:00.000Z"},
            {"page_id": "p2", "status": "대기", "channel": "commafinds",
             "created_time": "2026-12-27T16:40:00.000Z",
             "last_edited_time": "2026-12-27T16:40:00.000Z"}]


def make_request(calls, result=None):
    def f(ch, today, now, db, again=False):
        calls.append({"channel": ch, "today": today, "now": now.isoformat(), "again": bool(again)})
        return result or {"requested": True, "reason": "requested", "task_id": "aaaa1111-bbbb-2222-3333-444444444444", "need": 5}
    return f


def make_alert(calls, boom=False):
    def f(db, text):
        calls.append(text)
        if boom:
            raise RuntimeError("alert down")
    return f


def _sql_lits(sql):
    out = []
    i = 0
    while True:
        j = sql.find("'", i)
        if j < 0:
            break
        k = j + 1
        buf = []
        while k < len(sql):
            if sql[k] == "'":
                if k + 1 < len(sql) and sql[k + 1] == "'":
                    buf.append("'")
                    k += 2
                    continue
                break
            buf.append(sql[k])
            k += 1
        out.append("".join(buf))
        i = k + 1
    return out


def saved_state(db):
    st = [s for s in db.sqls if "insert into public.lab_settings" in s]
    if not st:
        return None
    lits = _sql_lits(st[-1])
    if len(lits) < 2:
        return None
    try:
        return json.loads(lits[1])
    except Exception:  # noqa: BLE001
        return None


def test_due_round():
    rt, rk = W.due_round(datetime(2026, 12, 28, 1, 5, tzinfo=KST))
    rt2, rk2 = W.due_round(datetime(2026, 12, 28, 0, 59, tzinfo=KST))
    rt3, rk3 = W.due_round(datetime(2026, 12, 28, 2, 59, tzinfo=KST))
    rt4, rk4 = W.due_round(datetime(2026, 12, 28, 4, 0, 1, tzinfo=KST))
    ok = (rk == "2026-12-28T00:00" and rt.hour == 0 and rt.day == 28
          and rk2 == "2026-12-27T21:00" and rt2.day == 27 and rt2.hour == 21
          and rk3 == "2026-12-28T00:00" and rk4 == "2026-12-28T03:00")
    check("1 due_round (유예 60분 · 00·03·06·09·12·15·18·21)", ok, f"{rk} / {rk2} / {rk3} / {rk4}")


def test_stock_ok_no_alert():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=5, commafinds=5), query_fn=no_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db)
    ok = (r.get("result") == "ok" and not alerts and not reqs
          and st["rounds"]["2026-12-28T00:00"]["evaluated"] is True
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("2 재고 충분(5/5) → 정상 닫힘 · 경고 0", ok, f"{r} {alerts}")


def test_low_stock_threshold_only_one_channel():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=4, commafinds=2), query_fn=no_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (r.get("result") == "warned" and r.get("low") == ["commafinds"]
          and len(reqs) == 1 and reqs[0]["channel"] == "commafinds")
    check("3 기준(3건) 미만 채널만 경고·요청 (국내 4 정상 · 직구 2 부족)", ok, f"{r} reqs={reqs}")


def test_fresh_record_no_alert():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=fresh_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db)
    ok = (r.get("result") == "active" and r.get("fresh") == {"comma": 1, "commafinds": 1}
          and not alerts and not reqs
          and st["rounds"]["2026-12-28T00:00"]["result"] == "active")
    check("4 재고 부족이지만 회차 뒤 신규 기록 1건 → 경고 없음(활동 확인)", ok, f"{r}")


def test_warn_and_request_once():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db)
    ent = st["rounds"]["2026-12-28T00:00"]
    task_sql = [s for s in db.sqls if "insert into public.tasks" in s]
    ok = (r.get("result") == "warned" and len(alerts) == 1 and len(reqs) == 2
          and {x["channel"] for x in reqs} == {"comma", "commafinds"}
          and "정기 충원 지연" in alerts[0] and "2026-12-28 00:00" in alerts[0]
          and "자동 재입고 의뢰 1회" in alerts[0]
          and ent["evaluated"] is True and ent["warned"] is True
          and ent["fresh"] == {"comma": 0, "commafinds": 0}
          and ent["restock"]["comma"]["requested"] is True and ent["restock"]["commafinds"]["requested"] is True
          and len(task_sql) == 1 and "[RESTOCK_WATCH]" in task_sql[0] and "'루다'" in task_sql[0]
          and "'pending'" in task_sql[0]
          and st["last_alert"]["round"] == "2026-12-28T00:00" and len(st["alerts_today"]) == 1
          and r.get("task_id", "").startswith("99999999"))
    check("5 미실행 판정 → 경고 1회 + 채널별 재입고 의뢰 1회 + tasks 기록 + 상태", ok,
          f"{r} alerts={len(alerts)} reqs={reqs} task={task_sql[:1]}")


def test_same_round_once():
    db = FakeDB(state={})
    alerts, reqs = [], []
    T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
           request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    r2 = T(db, now=NOW + timedelta(minutes=1), stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
                request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (r2.get("skipped") == "evaluated" and len(alerts) == 1 and len(reqs) == 2)
    check("6 같은 회차 두 번째 tick → evaluated skip (경고·요청 중복 0)", ok, f"{r2} alerts={len(alerts)} reqs={len(reqs)}")


def test_next_round_reevaluates():
    db = FakeDB(state={})
    alerts, reqs = [], []
    T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
           request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    r2 = T(db, now=datetime(2026, 12, 28, 4, 5, tzinfo=KST), stock_fn=stock(comma=1, commafinds=0),
                query_fn=no_rows, request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (r2.get("round") == "2026-12-28T03:00" and r2.get("result") == "warned"
          and len(alerts) == 2 and len([x for x in reqs if not x["again"]]) == 4)
    check("7 다음 회차(03:00 + 60분) → 새로 평가(경고·요청 각 1회씩 추가)", ok, f"{r2} alerts={len(alerts)}")


def test_alert_failed_retries_next_tick_without_rerequest():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r1 = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
                request_fn=make_request(reqs), alert_fn=make_alert(alerts, boom=True))
    r2 = T(db, now=NOW + timedelta(minutes=1), stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
                request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (r1.get("result") == "alert_failed" and r2.get("result") == "warned"
          and len(reqs) == 2 and len(alerts) == 2)
    check("8 경고 저장 실패 → 다음 tick 재시도 · 재입고 요청은 같은 회차 다시 안 함", ok,
          f"r1={r1.get('result')} r2={r2.get('result')} reqs={len(reqs)} alerts={len(alerts)}")


def test_fresh_count_excludes_guide_and_old():
    rt = datetime(2026, 12, 28, 0, 0, tzinfo=KST)
    rows = [
        {"status": "보류", "channel": "", "created_time": "2026-12-27T16:30:00.000Z"},         # 운영 지침 행
        {"status": "대기", "channel": "comma", "created_time": "2026-12-27T14:59:00.000Z"},    # 23:59 KST (회차 전)
        {"status": "대기", "channel": "comma", "created_time": "2026-12-27T15:00:00.000Z"},    # 00:00 KST (회차 정각) ✔
        {"status": "탈락", "channel": "commafinds", "created_time": "2026-12-27T15:01:00.000Z"},  # 탈락 → 제외
        {"status": "사용완료", "channel": "comma", "created_time": "2026-12-27T15:02:00.000Z"},  # 사용완료 → 제외
    ]
    n = W._count_fresh(rows, rt)
    ok = n == 1
    check("9 신규 '대기' 입고만 셈 — 운영 지침·회차 전·탈락·사용완료 제외(Z→KST 변환)", ok, f"n={n}")


def test_fresh_excludes_used_or_rejected_edits_only():
    """9b. 뮤즈 TASK-340 필수 보완 — 회차 뒤 사용완료·탈락 수정만 있으면(제작 출고 등) fresh 0 → 경고한다"""
    rt = datetime(2026, 12, 28, 0, 30, tzinfo=KST)
    rows = [
        {"status": "사용완료", "channel": "comma", "created_time": "2026-12-20T01:00:00.000Z",
         "last_edited_time": "2026-12-27T16:10:00.000Z"},   # 01:10 KST · 기존 대기 행을 제작이 사용완료로 바꿈
        {"status": "탈락", "channel": "commafinds", "created_time": "2026-12-20T02:00:00.000Z",
         "last_edited_time": "2026-12-27T16:20:00.000Z"},   # 01:20 KST · 기존 행이 탈락으로 바뀜
    ]
    n = W._count_fresh(rows, rt)
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=datetime(2026, 12, 28, 1, 5, tzinfo=KST), stock_fn=stock(comma=1, commafinds=0),
          query_fn=lambda _rt: rows, request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (n == 0 and r.get("fresh") == {"comma": 0, "commafinds": 0}
          and r.get("result") == "warned" and len(alerts) == 1)
    check("9b 회차 뒤 사용완료·탈락 수정만 있으면 경고한다", ok, f"n={n} r={r.get('result')} alerts={len(alerts)}")


def test_fresh_channel_wise_warns_other_low_channel():
    """9c. 뮤즈 TASK-341 필수 보완 1 — 한 채널만 새 입고돼도 다른 저재고 채널은 경고·자동 재입고 요청을 받는다"""
    rows = [{"status": "대기", "channel": "comma",
             "created_time": "2026-12-27T16:30:00.000Z", "last_edited_time": "2026-12-27T16:30:00.000Z"}]
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=lambda _rt: rows,
          request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db)
    ent = st["rounds"]["2026-12-28T00:00"]
    ok = (r.get("result") == "warned" and r.get("fresh") == {"comma": 1, "commafinds": 0}
          and r.get("needing") == ["commafinds"]
          and ent.get("needing") == ["commafinds"]
          and len(alerts) == 1 and "직구(쉼표 직구템) 0건" in alerts[0] and "국내(쉼표의자리) 1건" in alerts[0]
          and len(reqs) == 1 and reqs[0]["channel"] == "commafinds")
    check("9c 한 채널만 새 입고 → 다른 저재고 채널은 경고·요청 유지", ok,
          f"r={r.get('result')} needing={r.get('needing')} reqs={reqs}")


def test_disabled():
    os.environ["RESTOCK_WATCH_ENABLED"] = "0"
    try:
        r = W.tick(FakeDB(state={}), now=NOW)
    finally:
        os.environ.pop("RESTOCK_WATCH_ENABLED", None)
    ok = r.get("skipped") == "disabled"
    check("10 RESTOCK_WATCH_ENABLED=0 → 건너뜀", ok, str(r))


def test_grace_and_low_env_override():
    os.environ["RESTOCK_WATCH_GRACE_MIN"] = "45"
    os.environ["RESTOCK_WATCH_LOW_STOCK"] = "2"
    try:
        rt, rk = W.due_round(datetime(2026, 12, 28, 0, 44, tzinfo=KST))
        rt2, rk2 = W.due_round(datetime(2026, 12, 28, 0, 45, tzinfo=KST))
        db = FakeDB(state={})
        alerts, reqs = [], []
        r = T(db, now=rt2 + timedelta(minutes=1), stock_fn=stock(comma=2, commafinds=2),
                   query_fn=no_rows, request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    finally:
        os.environ.pop("RESTOCK_WATCH_GRACE_MIN", None)
        os.environ.pop("RESTOCK_WATCH_LOW_STOCK", None)
    ok = (rk == "2026-12-27T21:00" and rk2 == "2026-12-28T00:00"
          and r.get("result") == "ok")
    check("11 유예 45분·기준 2건 env override", ok, f"{rk}/{rk2} {r}")


def test_state_error():
    db = FakeDB(state={}, fail_state=True)
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
               request_fn=make_request([]), alert_fn=make_alert([]))
    ok = r.get("error") == "state"
    check("12 상태 조회 실패 → 다음 tick 재시도(error=state)", ok, str(r))


def test_query_error():
    def boom(_rt):
        raise RuntimeError("notion down")
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=boom,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db) or {}
    ok = (r.get("error") == "query" and not alerts and not reqs
          and not (st.get("rounds") or {}).get("2026-12-28T00:00"))
    check("13 캐비넷 변동 조회 실패 → 경고·요청 0 · 다음 tick 재시도", ok, str(r))


def test_request_cooldown_reason_is_recorded():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
               request_fn=make_request(reqs, {"requested": False, "reason": "cooldown_same_day"}),
               alert_fn=make_alert(alerts))
    st = saved_state(db)
    ent = st["rounds"]["2026-12-28T00:00"]
    ok = (r.get("result") == "warned" and ent["restock"]["comma"]["requested"] is False
          and ent["restock"]["comma"]["reason"] == "cooldown_same_day"
          and "cooldown_same_day" in alerts[0] and "재입고 요청 안 함" in alerts[0])
    check("14 재입고 요청이 쿨다운으로 막히면 사유를 경고문·상태에 남긴다", ok, alerts[0][-160:])


def test_request_exception_does_not_block_alert():
    def boom(ch, today, now, db, again=False):
        raise RuntimeError("request down")
    db = FakeDB(state={})
    alerts = []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
               request_fn=boom, alert_fn=make_alert(alerts))
    ok = (r.get("result") == "warned" and len(alerts) == 1
          and r.get("restock", {}).get("comma", {}).get("reason") == "error")
    check("15 재입고 요청 예외 → 경고는 그대로 저장(error 기록)", ok, f"{r.get('restock')}")


def test_task_insert_failure_does_not_block_warning():
    db = FakeDB(state={}, fail_task=True)
    alerts, reqs = [], []
    r = T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = r.get("result") == "warned" and r.get("task_id") == "" and len(alerts) == 1
    check("16 tasks 기록 실패해도 경고·상태는 저장", ok, str(r))


def test_rounds_pruned():
    rounds = {f"2026-12-{d:02d}T{h:02d}:00": {"evaluated": True} for d in range(1, 4) for h in (0, 3, 6)}
    pruned = W._prune_rounds(dict(rounds))
    ok = len(pruned) == W.KEEP_ROUNDS and "2026-12-01T00:00" not in pruned and max(pruned) in pruned
    check("17 rounds 최근 8개만 유지", ok, f"n={len(pruned)}")


def test_cabinet_mode_off_skips():
    db = FakeDB(state={})
    with patch.object(C, "cabinet_mode", return_value=False):
        r = W.tick(db, now=NOW, stock_fn=stock(comma=0, commafinds=0), query_fn=no_rows)
    ok = r.get("skipped") == "cabinet_mode_off"
    check("18 cabinet_mode off → 감시 건너뜀", ok, str(r))


def test_routines_calls_watch():
    src = open(HERE / "mw_routines.py", encoding="utf-8").read()
    i = src.find("from mw_restock_watch import tick as tick_restock_watch")
    ok = i > 0 and "tick_restock_watch(db, now)" in src
    check("19 mw_routines.tick 이 매 tick mw_restock_watch.tick 호출", ok, f"i={i}")


def test_module_no_network_imports():
    src = open(HERE / "mw_restock_watch.py", encoding="utf-8").read()
    ok = ("def tick(" in src and "def due_round(" in src
          and "from mw_restock import request_restock" in src
          and "insert_reply(db, \"ruda\"" in src
          and "insert into public.tasks" in src and "[RESTOCK_WATCH]" in src)
    check("20 소스 확인 — tick/due_round · request_restock · ruda 경고 · tasks 기록", ok, "")


def test_first_tick_after_midnight_uses_prev_day_round_key():
    db = FakeDB(state={})
    alerts, reqs = [], []
    r = T(db, now=datetime(2026, 12, 28, 0, 30, tzinfo=KST),
               stock_fn=stock(comma=0, commafinds=0), query_fn=no_rows,
               request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    ok = (r.get("round") == "2026-12-27T21:00" and r.get("result") == "warned")
    check("21 자정 직후(00:30) → 전날 21:00 회차(유예 60분) 판정", ok, str(r.get("round")))


def test_stock_fn_error_retries():
    def boom(today=None):
        raise RuntimeError("notion down")
    db = FakeDB(state={})
    r = T(db, now=NOW, stock_fn=boom, query_fn=no_rows,
               request_fn=make_request([]), alert_fn=make_alert([]))
    ok = r.get("error") == "stock" and saved_state(db) is None
    check("22 재고 조회 실패 → error=stock · 상태 기록 0(다음 tick 재시도)", ok, str(r))


def test_two_rounds_keys_in_state():
    db = FakeDB(state={})
    alerts, reqs = [], []
    T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
           request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    T(db, now=datetime(2026, 12, 28, 4, 5, tzinfo=KST), stock_fn=stock(comma=1, commafinds=0),
           query_fn=no_rows, request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    st = saved_state(db)
    ok = set(st["rounds"].keys()) == {"2026-12-28T00:00", "2026-12-28T03:00"} and len(st["alerts_today"]) == 2
    check("23 하루 두 회차 상태·alerts_today 누적(2건)", ok, str(list(st["rounds"].keys())))


def test_alert_includes_round_stock_and_asks():
    db = FakeDB(state={})
    alerts, reqs = [], []
    T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
           request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    t = alerts[0] if alerts else ""
    ok = ("대기 재고" in t and "국내(쉼표의자리) 1건" in t and "직구(쉼표 직구템) 0건" in t
          and "재입고 요청함" in t and "경고 기준 3건 미만" in t)
    check("24 경고문에 회차·대기 재고·재입고 요청 결과 포함", ok, t[:200])


def loop_tick(db, now, stock_fn, reqs, alerts=None, **kw):
    """실수량 체크 루프만 보기 위한 tick 호출(kw: restock_state_fn 등)."""
    return T(db, now=now, stock_fn=stock_fn, query_fn=kw.get("query_fn", no_rows),
             request_fn=make_request(reqs), alert_fn=make_alert(alerts if alerts is not None else []),
             restock_state_fn=kw.get("restock_state_fn", lambda _db: {}))


def test_loop_first_check_baseline_only():
    """25. 실수량 체크 루프: 첫 체크는 기준만 잡고 재요청 0 (status baseline · 부족 N/M 계산은 함)"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    r = loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = (lp.get("status") == "baseline"
          and lp.get("last_stock") == {"dom": 1, "ovr": 0}
          and lp.get("shortage") == {"dom": 4, "ovr": 5}
          and lp.get("target") == {"dom": 5, "ovr": 5}
          and lp.get("last_asked") == {} and not any(x["again"] for x in reqs))
    check("25 loop_first_check_baseline_only", ok, f"loop={lp} reqs={reqs}")


def test_loop_30min_unchanged_stalled_renudge():
    """26. 30분 뒤 재고 그대로(+0건) · 부족(N=4,M=5) → stalled → 딱 부족 수량으로 다시 요청/독려(again=True)"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    n0 = len(reqs)
    r = loop_tick(db, NOW + timedelta(minutes=30), stock(comma=1, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    nudges = [x for x in reqs[n0:] if x["again"]]
    ok = (lp.get("status") == "stalled" and len(nudges) == 2
          and {x["channel"] for x in nudges} == {"comma", "commafinds"}
          and lp.get("last_asked", {}).get("comma", {}).get("need") == 4
          and lp.get("last_asked", {}).get("commafinds", {}).get("need") == 5
          and lp.get("renudge", {}).get("counts") == {"dom": 1, "ovr": 1}
          and lp.get("delta") == {"dom": 0, "ovr": 0})
    check("26 loop_30min_unchanged_stalled_renudge", ok, f"lp={lp} nudges={nudges}")


def test_loop_progressing_when_increase():
    """27. 직전 체크 대비 +1건 이상 늘면 progressing — 다시 요청 0 · 다음 30분 유지"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    n0 = len(reqs)
    r = loop_tick(db, NOW + timedelta(minutes=30), stock(comma=2, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = (lp.get("status") == "progressing" and lp.get("delta") == {"dom": 1, "ovr": 0}
          and lp.get("shortage") == {"dom": 3, "ovr": 5} and lp.get("last_asked") == {}
          and not any(x["again"] for x in reqs[n0:]))
    check("27 loop_progressing_when_increase", ok, f"lp={lp}")


def test_loop_done_when_target_met():
    """28. N=0 && M=0 → done(완료·종료) · 다시 요청 0"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    loop_tick(db, NOW + timedelta(minutes=30), stock(comma=5, commafinds=5), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = (lp.get("status") == "done" and lp.get("shortage") == {"dom": 0, "ovr": 0}
          and not any(x["again"] for x in reqs))
    check("28 loop_done_when_target_met", ok, f"lp={lp}")


def test_loop_interval_guard():
    """29. 간격(30분) 전에는 체크 안 함 — 20분 뒤 tick 은 loop 결과 없음"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    r = loop_tick(db, NOW + timedelta(minutes=20), stock(comma=1, commafinds=0), reqs, alerts)
    ok = "status" not in r and not any(x["again"] for x in reqs)
    check("29 loop_interval_guard", ok, f"r={r}")


def test_loop_date_rollover_resets_baseline():
    """30. 날짜가 바뀌면 기준값 초기화 — 첫 체크는 다시 요청 0(baseline)"""
    state = {"loop": {"date": "2026-12-27", "last_check_at": "2026-12-27T23:50:00+09:00",
                      "last_stock": {"dom": 0, "ovr": 0}}}
    db = FakeDB(state=state)
    reqs, alerts = [], []
    loop_tick(db, datetime(2026, 12, 28, 0, 30, tzinfo=KST), stock(comma=1, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = lp.get("date") == "2026-12-28" and lp.get("status") == "baseline" and not any(x["again"] for x in reqs)
    check("30 loop_date_rollover_resets_baseline", ok, f"loop={lp}")


def test_loop_stock_error_not_saved():
    """31. 실수량 체크 재고 조회 실패 → error=stock · last_check_at 기록 안 함(다음 tick 재시도)"""
    def boom(today=None):
        raise RuntimeError("notion down")
    db = FakeDB(state={})
    r = T(db, now=NOW, stock_fn=boom, query_fn=no_rows, request_fn=make_request([]), alert_fn=make_alert([]))
    st = saved_state(db) or {}
    ok = r.get("error") == "stock" and "loop" not in st
    check("31 loop_stock_error_not_saved", ok, f"{r} st={list(st.keys())}")


def test_loop_nudge_uses_again_true_and_round_uses_false():
    """32. 다시 요청은 again=True · 회차 감시 자동 의뢰는 again=False 로 부른다"""
    db = FakeDB(state={})
    reqs, alerts = [], []
    T(db, now=NOW, stock_fn=stock(comma=1, commafinds=0), query_fn=no_rows,
      request_fn=make_request(reqs), alert_fn=make_alert(alerts))
    round_reqs = list(reqs)
    loop_tick(db, NOW + timedelta(minutes=30), stock(comma=1, commafinds=0), reqs, alerts)
    loop_reqs = reqs[len(round_reqs):]
    ok = (len(round_reqs) == 2 and all(not x["again"] for x in round_reqs)
          and len(loop_reqs) == 2 and all(x["again"] for x in loop_reqs))
    check("32 loop_nudge_uses_again_true_and_round_uses_false", ok,
          f"round={round_reqs} loop={loop_reqs}")


def test_loop_renudge_cap_per_round():
    """33. 회차당 최대 재요청 횟수(RESTOCK_WATCH_RENUDGE_CAP=2) — 국내 상한 소진 → round_cap · 직구는 1회 더 요청"""
    state = {"loop": {"date": "2026-12-28", "last_check_at": "2026-12-28T00:35:00+09:00",
                      "last_stock": {"dom": 1, "ovr": 0},
                      "renudge": {"round_key": "2026-12-28T00:00", "counts": {"dom": 2, "ovr": 0}}}}
    db = FakeDB(state=state)
    reqs, alerts = [], []
    r = loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    asked = lp.get("last_asked") or {}
    ok = (lp.get("status") == "stalled"
          and asked.get("comma", {}).get("requested") is False and asked.get("comma", {}).get("reason") == "round_cap"
          and asked.get("commafinds", {}).get("requested") is True
          and lp.get("renudge", {}).get("counts") == {"dom": 2, "ovr": 1}
          and len([x for x in reqs if x["again"]]) == 1 and reqs[-1]["channel"] == "commafinds")
    check("33 loop_renudge_cap_per_round", ok, f"asked={asked} counts={lp.get('renudge')}")


def test_loop_renudge_counts_reset_new_round():
    """34. 회차가 바뀌면(00:00 블록 → 새 회차) 재요청 횟수 초기화 — 다시 요청 가능"""
    state = {"loop": {"date": "2026-12-28", "last_check_at": "2026-12-28T03:35:00+09:00",
                      "last_stock": {"dom": 1, "ovr": 0},
                      "renudge": {"round_key": "2026-12-28T00:00", "counts": {"dom": 2, "ovr": 2}}}}
    db = FakeDB(state=state)
    reqs, alerts = [], []
    r = loop_tick(db, datetime(2026, 12, 28, 5, 0, tzinfo=KST), stock(comma=1, commafinds=0), reqs, alerts)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = (lp.get("round_key") == "2026-12-28T03:00" and lp.get("status") == "stalled"
          and lp.get("renudge", {}).get("counts") == {"dom": 1, "ovr": 1}
          and len([x for x in reqs if x["again"]]) == 2)
    check("34 loop_renudge_counts_reset_new_round", ok, f"lp={lp.get('round_key')} {lp.get('renudge')}")


def test_loop_base_target_from_request_record():
    """35. 요청 시 기준 수량·목표 — mw_restock last_request(base_dom/base_ovr·target)를 읽어 기록"""
    rs = {"last_request": {"at": "2026-12-28T00:55:00+09:00", "channel": "comma",
                           "base": {"dom": 1, "ovr": 0}, "target": {"dom": 5, "ovr": 5}}}
    db = FakeDB(state={})
    reqs, alerts = [], []
    loop_tick(db, NOW, stock(comma=1, commafinds=0), reqs, alerts, restock_state_fn=lambda _db: rs)
    st = saved_state(db)
    lp = (st or {}).get("loop") or {}
    ok = (lp.get("base") == {"dom": 1, "ovr": 0} and lp.get("target") == {"dom": 5, "ovr": 5}
          and lp.get("base_at") == "2026-12-28T00:55:00+09:00"
          and lp.get("shortage") == {"dom": 4, "ovr": 5})
    check("35 loop_base_target_from_request_record", ok, f"lp={lp}")


def test_current_round_key():
    ok = (W.current_round_key(datetime(2026, 12, 28, 5, 10, tzinfo=KST)) == "2026-12-28T03:00"
          and W.current_round_key(datetime(2026, 12, 28, 0, 7, tzinfo=KST)) == "2026-12-28T00:00"
          and W.current_round_key(datetime(2026, 12, 28, 23, 59, tzinfo=KST)) == "2026-12-28T21:00"
          and W.current_round_key(datetime(2026, 12, 28, 3, 0, tzinfo=KST)) == "2026-12-28T03:00")
    check("36 current_round_key (00:00부터 3시간 블록)", ok, "")


def main():
    tests = [
        test_due_round,
        test_stock_ok_no_alert,
        test_low_stock_threshold_only_one_channel,
        test_fresh_record_no_alert,
        test_warn_and_request_once,
        test_same_round_once,
        test_next_round_reevaluates,
        test_alert_failed_retries_next_tick_without_rerequest,
        test_fresh_count_excludes_guide_and_old,
        test_fresh_excludes_used_or_rejected_edits_only,
        test_fresh_channel_wise_warns_other_low_channel,
        test_disabled,
        test_grace_and_low_env_override,
        test_state_error,
        test_query_error,
        test_request_cooldown_reason_is_recorded,
        test_request_exception_does_not_block_alert,
        test_task_insert_failure_does_not_block_warning,
        test_rounds_pruned,
        test_cabinet_mode_off_skips,
        test_routines_calls_watch,
        test_module_no_network_imports,
        test_first_tick_after_midnight_uses_prev_day_round_key,
        test_stock_fn_error_retries,
        test_two_rounds_keys_in_state,
        test_alert_includes_round_stock_and_asks,
        test_loop_first_check_baseline_only,
        test_loop_30min_unchanged_stalled_renudge,
        test_loop_progressing_when_increase,
        test_loop_done_when_target_met,
        test_loop_interval_guard,
        test_loop_date_rollover_resets_baseline,
        test_loop_stock_error_not_saved,
        test_loop_nudge_uses_again_true_and_round_uses_false,
        test_loop_renudge_cap_per_round,
        test_loop_renudge_counts_reset_new_round,
        test_loop_base_target_from_request_record,
        test_current_round_key,
    ]
    for test in tests:
        try:
            test()
        except Exception as e:  # noqa: BLE001
            check(f"{test.__doc__}", False, f"{type(e).__name__}: {e}")

    if fails:
        print(f"FAIL ({len(fails)}건, 통과 {passed}/{total})")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")
    sys.exit(0)


if __name__ == "__main__":
    main()
