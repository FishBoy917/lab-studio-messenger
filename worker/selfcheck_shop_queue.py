# -*- coding: utf-8 -*-
"""selfcheck_shop_queue.py — 쇼핑 2채널 01:00~05:00 순차 직렬 큐 (2026-12-26 정상 운영) 자체 점검.

· arm(01:00) → 첫 편 1회성 슬롯 · tick 이 '앞 편 완료' 뒤 다음 편 하나씩(직렬) · 05:00 상한 안전 중단 ·
  재고 0 → 재입고 요청 + 20분 뒤 재시도 · 라운드로빈 · 일일 목표 가드(run_production) · 열결(handler) 확인.
DB·네트워크·외부패키지 없이 `python selfcheck_shop_queue.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import copy
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_cabinet  # noqa: E402
import mw_restock  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
import mw_routines as R  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_shop_queue as Q  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """lab_settings(shop_queue.state) · shopq 슬롯 목록 · schedule_plan insert · schedule_runs update 를 흉내낸다."""

    def __init__(self, state=None, spawned=None, blink=None):
        self.state = state
        self.spawned = list(spawned or [])
        self.blink = blink          # 눈깜빡 오전 슬롯 상태 {"status":..., "enabled":...} — None 이면 조회 결과 없음(양보 안 함)
        self.sqls = []
        self.plan_inserts = []
        self.runs_updates = []

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if "schedule_plan" in s and "shop-serial-0100" in s and "detail" in s:
            # 2027-01-02 STAB-1 — 목표 조회(기본 테스트는 채널당 2편 = 기존 SNEED 와 같은 값)
            return [{"rows": [{"detail": {"targets": [{"count": 2, "channel": "comma"},
                                                         {"count": 2, "channel": "commafinds"}]}}]}]
        if "blink-daily-0330" in s and " as status" in s:
            return [{"rows": [self.blink]}] if self.blink is not None else [{"rows": []}]
        if s.startswith("select value from public.lab_settings"):
            return [{"value": self.state}] if self.state else []
        if s.startswith("insert into public.lab_settings"):
            m = re.search(r"values \('shop_queue\.state', '(.*)'::jsonb", sql)
            if m:
                self.state = json.loads(m.group(1))
            return []
        if "p.slot_key like 'shopq-" in sql:
            return [{"rows": list(self.spawned)}]
        if s.startswith("insert into public.schedule_plan"):
            self.plan_inserts.append(sql)
            key = re.search(r"values \('(shopq-[^']+)'", sql).group(1)
            seq = int(re.search(r'"queue_seq": (\d+)', sql).group(1))
            ch = re.search(r'"channel": "([a-z]+)", "serial_queue"', sql)
            self.spawned.append({"slot_key": key, "seq": seq, "channel": ch.group(1) if ch else "",
                                 "run_status": "", "note": "", "evidence": {}})
            return []
        if s.startswith("update public.schedule_runs"):
            self.runs_updates.append(sql)
            return []
        return []


SNEED = {"comma": 2, "commafinds": 2}
STOCK = {"comma": 3, "commafinds": 2}
RESTOCK = []


def _set(need=None, stock=None):
    Q.shortfall = lambda db, day, channels=None: dict(SNEED if need is None else need)
    mw_cabinet.stock_counts = lambda today=None: {"date": today, "channels": {
        "comma": {"usable": (STOCK if stock is None else stock).get("comma", 0)},
        "commafinds": {"usable": (STOCK if stock is None else stock).get("commafinds", 0)}}}


def _restock(channel, rejected=None, deferred=None, source="", today=None, now=None, db=None, stock_fn=None,
             urgent=False, deadline=""):
    RESTOCK.append({"channel": channel, "source": source, "today": today, "urgent": bool(urgent), "deadline": deadline})
    return {"requested": True, "reason": "urgent_requested" if urgent else "requested", "need": 1,
            "task_id": "tid-" + str(channel), "urgent": bool(urgent)}


mw_restock.request_restock = _restock

# 2026-12-28 WQ-1: 슬롯 생성 전 실제 출고(체크아웃) 스텁 — 기본은 출고 성공, CHECKOUT_FAIL[채널] 로 실패 시나리오
CHECKOUT = []
CHECKOUT_FAIL = {}


def _checkout(channel, today=None, tool=None, fetch=None, exclude_page_ids=None, max_tries=6):
    CHECKOUT.append({"channel": channel, "today": today})
    why = CHECKOUT_FAIL.get(channel)
    if why:
        return {"ok": False, "reason": why,
                "failure_class": "permanent" if why == "cabinet_empty" else "transient"}
    return {"ok": True, "fields": {"channel": channel, "topic": "테스트 상품 " + channel,
                                   "memo": "메모", "link": "https://shop.example/" + channel,
                                   "cabinet_page_id": "pid-" + channel}}


mw_cabinet.checkout = _checkout

T0 = datetime(2026, 12, 27, 1, 0, tzinfo=KST)
DAY = "2026-12-27"

# ================================================================ 1) arm — 01:00 첫 편 슬롯 1개 + 상태 저장
_set(SNEED, STOCK)
RESTOCK.clear()
db = FakeDB()
res = Q.arm(db, T0, {"detail": {"cutoff_min": 300}})
check("arm status done", res["status"] == "done", str(res)[:200])
check("arm first slot key", res["evidence"].get("first_slot") == "shopq-20261227-01", str(res.get("evidence")))
check("arm one insert", len(db.plan_inserts) == 1)
sql = db.plan_inserts[0]
check("spawn handler produce", '"handler": "produce"' in sql)
check("spawn targets comma count1", '"targets": [{"channel": "comma", "count": 1}]' in sql, sql[:400])
check("spawn detail.channel (주간 #N 번호용)", '"channel": "comma"' in sql)
check("spawn serial_queue flag", '"serial_queue": true' in sql and '"queue_seq": 1' in sql)
check("spawn daily_target_guard", '"daily_target_guard": true' in sql)
check("spawn category 제작", "'제작'" in sql)
check("spawn once_date 2026-12-27", "'2026-12-27'::date" in sql)
check("spawn start_min 60", ", 60, 120, " in sql, sql[:300])
check("state saved active seq1 comma",
      db.state and db.state.get("active") is True and db.state.get("seq") == 1
      and db.state.get("last_channel") == "comma" and db.state.get("date") == DAY, str(db.state))
check("arm no restock when stock ok", len(RESTOCK) == 0)

# ================================================================ 2) tick — 앞 편 미종료(미시작·running·retry)면 대기
check("tick wait(no run)", Q.tick(db, T0 + timedelta(seconds=20)) == 0 and len(db.plan_inserts) == 1)
db.spawned[-1]["run_status"] = "running"
check("tick wait(running)", Q.tick(db, T0 + timedelta(minutes=1)) == 0 and len(db.plan_inserts) == 1)
db.spawned[-1]["run_status"] = "retry"
check("tick wait(retry)", Q.tick(db, T0 + timedelta(minutes=2)) == 0 and len(db.plan_inserts) == 1)

# ================================================================ 3) tick — 완료 → 다음 편 1개(라운드로빈 comma → commafinds)
db.spawned[-1]["run_status"] = "done"
made = Q.tick(db, T0 + timedelta(minutes=3))
check("tick spawn next after done", made == 1 and len(db.plan_inserts) == 2, f"made={made} n={len(db.plan_inserts)}")
check("next key -02", db.spawned[-1]["slot_key"] == "shopq-20261227-02", db.spawned[-1]["slot_key"])
check("round robin -> commafinds", '"channel": "commafinds"' in db.plan_inserts[-1]
      and db.state.get("last_channel") == "commafinds", db.state.get("last_channel"))

# ================================================================ 4) tick — 다음 완료 → 다시 comma(라운드로빈) · seq 3
db.spawned[-1]["run_status"] = "done"
made = Q.tick(db, T0 + timedelta(minutes=6))
check("tick seq3 comma", made == 1 and db.spawned[-1]["slot_key"] == "shopq-20261227-03"
      and '"channel": "comma"' in db.plan_inserts[-1])
check("spawn start_min now", ", 66, 126, " in db.plan_inserts[-1], db.plan_inserts[-1][:200])

# ================================================================ 5) 05:00 상한 — 2027-01-01 v2: 종료가 아니라 낮 대기 전환(캐치업이 이어 간다)
_set({"comma": 1, "commafinds": 1}, STOCK)
db.spawned[-1]["run_status"] = "skipped"
n_before = len(db.plan_inserts)
made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
check("cutoff v2 no spawn", made == 0 and len(db.plan_inserts) == n_before)
check("cutoff v2 -> active stays · phase day · no finish",
      db.state.get("active") is True and db.state.get("phase") == "day" and not db.runs_updates,
      str(db.state)[:200])
check("cutoff v2 wait_until +30m", db.state.get("wait_until") == "2026-12-27T05:30:00+09:00",
      str(db.state.get("wait_until")))
check("cutoff v2 idempotent (second tick 0, no finish)",
      Q.tick(db, datetime(2026, 12, 27, 5, 1, tzinfo=KST)) == 0 and not db.runs_updates)
# 05:00 이후 캐치업 — 30분 뒤 재고 있으면 이어서 다음 편을 만든다
db.spawned[-1]["run_status"] = "done"
made = Q.tick(db, datetime(2026, 12, 27, 5, 31, tzinfo=KST))
check("catchup after cutoff -> next spawn", made == 1 and db.state.get("active") is True, str(db.state)[:200])
# 5-L) v1 스위치(shop.loop_v2 off) 로 만든 상태("v":1)는 기존 cutoff 종료 그대로
import copy as _copy5
db5 = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                    "cutoff_min": 300, "attempts": {"comma": 1}, "v": 1},
             spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "running",
                       "note": "", "evidence": {}}])
made = Q.tick(db5, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
check("v1 cutoff still finishes (legacy)", made == 0 and db5.state.get("active") is False
      and db5.state.get("stop_reason") == "cutoff" and "05:00 야간 창 종료" in db5.runs_updates[-1],
      db5.runs_updates[-1][:200] if db5.runs_updates else "")

# ================================================================ 6) 목표 달성 종료(done)
_set({"comma": 0, "commafinds": 0}, STOCK)
db2 = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                    "cutoff_min": 300},
             spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "run_status": "done"}])
made = Q.tick(db2, T0 + timedelta(minutes=10))
check("all met -> finish done", made == 0 and db2.state.get("active") is False
      and db2.state.get("stop_reason") == "done", str(db2.state)[:200])
check("finish done status done", "status = 'done'" in db2.runs_updates[-1] and "오늘 목표 달성" in db2.runs_updates[-1])

# ================================================================ 7) 재고 0 — 재입고 요청 + 20분 대기 + 재시도 후 재고 생기면 다음 편
_set({"comma": 2, "commafinds": 0}, {"comma": 0, "commafinds": 0})
RESTOCK.clear()
db3 = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                    "cutoff_min": 300},
             spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "run_status": "done"}])
n0 = len(db3.plan_inserts)
made = Q.tick(db3, datetime(2026, 12, 27, 1, 30, tzinfo=KST))
check("no stock -> no spawn · restock asked", made == 0 and len(db3.plan_inserts) == n0
      and any(r["channel"] == "comma" for r in RESTOCK), str(RESTOCK))
check("no stock -> wait_until +20m", db3.state.get("wait_until") == "2026-12-27T01:50:00+09:00",
      str(db3.state.get("wait_until")))
n_restock = len(RESTOCK)
made = Q.tick(db3, datetime(2026, 12, 27, 1, 40, tzinfo=KST))   # 대기 중 → 아무 것도 안 함
check("waiting -> silent", made == 0 and len(RESTOCK) == n_restock and len(db3.plan_inserts) == n0)
made = Q.tick(db3, datetime(2026, 12, 27, 1, 51, tzinfo=KST))   # 대기 만료 · 아직 재고 0 → 재요청
check("wait expired still 0 -> restock again", made == 0 and len(RESTOCK) > n_restock)
_set({"comma": 2, "commafinds": 0}, {"comma": 1, "commafinds": 0})   # 재고 도착
made = Q.tick(db3, datetime(2026, 12, 27, 2, 12, tzinfo=KST))
check("stock arrived after wait -> spawn next", made == 1 and db3.spawned[-1]["slot_key"] == "shopq-20261227-02")

# ================================================================ 8) 01:00 시점 재고 0 — arm 이 대기 상태로 켜고 재입고 요청
_set({"comma": 1, "commafinds": 1}, {"comma": 0, "commafinds": 0})
RESTOCK.clear()
db4 = FakeDB()
res = Q.arm(db4, T0, {"detail": {}})
check("arm no stock -> done waiting", res["status"] == "done" and res["evidence"].get("queue") == "waiting_stock")
check("arm no stock -> state active seq0 wait", db4.state.get("active") is True and db4.state.get("seq") == 0
      and db4.state.get("wait_until") == "2026-12-27T01:20:00+09:00", str(db4.state)[:200])
check("arm no stock -> restock both", {r["channel"] for r in RESTOCK} == {"comma", "commafinds"}, str(RESTOCK))
check("arm no stock -> no insert", len(db4.plan_inserts) == 0)
check("tick before wait 0", Q.tick(db4, datetime(2026, 12, 27, 1, 10, tzinfo=KST)) == 0)
_set({"comma": 1, "commafinds": 1}, {"comma": 1, "commafinds": 0})   # comma 만 재고 도착
made = Q.tick(db4, datetime(2026, 12, 27, 1, 21, tzinfo=KST))
check("after wait stock comma -> spawn 01 comma", made == 1
      and db4.spawned[-1]["slot_key"] == "shopq-20261227-01" and '"channel": "comma"' in db4.plan_inserts[-1])

# ================================================================ 9) 경계 — 상한 지난 arm · 목표 달성 arm
res = Q.arm(FakeDB(), datetime(2026, 12, 27, 5, 10, tzinfo=KST), {"detail": {}})
check("arm after cutoff skipped", res["status"] == "skipped" and res["evidence"].get("queue") == "late_skip")
_set({"comma": 0, "commafinds": 0}, STOCK)
res = Q.arm(FakeDB(), T0, {"detail": {}})
check("arm already met skipped", res["status"] == "skipped" and res["evidence"].get("queue") == "already_met")

# ================================================================ 10) _pick_channel — 재고 0 채널 건너뛰기 · 라운드로빈
_set({"comma": 2, "commafinds": 1}, {"comma": 0, "commafinds": 1})
ch, need, stock = Q._pick_channel(db, DAY, "")
check("skip zero-stock channel", ch == "commafinds", ch)
_set({"comma": 1, "commafinds": 1}, {"comma": 2, "commafinds": 2})
check("rr from comma -> commafinds", Q._pick_channel(db, DAY, "comma")[0] == "commafinds")
check("rr from commafinds -> comma", Q._pick_channel(db, DAY, "commafinds")[0] == "comma")
check("rr none -> comma", Q._pick_channel(db, DAY, "")[0] == "comma")
_set({"comma": 0, "commafinds": 0}, {"comma": 2, "commafinds": 2})
check("no need -> ''", Q._pick_channel(db, DAY, "")[0] == "")

# ================================================================ 11) 연결 — HANDLERS 등록 · handle_shop_queue → arm · tick 훅
check("HANDLERS shop_queue", H.HANDLERS.get("shop_queue") is H.handle_shop_queue)
_call = {}
Q_arm_orig = Q.arm
Q.arm = lambda db, now, slot=None: _call.setdefault("arm", (db, now, slot)) or {"status": "done"}
try:
    H.handle_shop_queue({"db": db, "now": T0, "slot": {"detail": {"cutoff_min": 300}}, "slot_key": "shop-serial-0100",
                         "run_date": DAY})
finally:
    Q.arm = Q_arm_orig
check("handle_shop_queue -> arm", _call.get("arm") and _call["arm"][2].get("detail", {}).get("cutoff_min") == 300)
check("routines.tick hook", "from mw_shop_queue import tick as tick_shop_queue" in inspect.getsource(R.tick)
      and "tick_shop_queue(db)" in inspect.getsource(R.tick))

# ================================================================ 12) 일일 목표 가드 — run_production 은 오늘 목표 찬 채널을 만들지 않는다
class MadeDB:
    def __init__(self, n):
        self.n = n

    def q(self, sql):
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": [{"channel": "comma", "n": self.n}]}]
        return []


res = P.run_production(MadeDB(2), {"detail": {"daily_target_guard": True, "targets": [{"channel": "comma", "count": 1}],
                                              "channel": "comma"}}, "shopq-20261227-09", DAY)
check("guard reached -> skipped", res.get("status") == "skipped" and res.get("evidence", {}).get("daily_target_reached") is True,
      str(res)[:200])
check("guard note 일일 목표 도달", "일일 목표 도달" in res.get("note", "") and "2편" in res.get("note", ""), res.get("note"))


class _Sentinel(Exception):
    pass


_orig_job = P.job_from_slot


def _boom(*a, **k):
    raise _Sentinel()


P.job_from_slot = _boom
try:
    try:
        P.run_production(MadeDB(1), {"detail": {"daily_target_guard": True, "channel": "comma"}},
                         "shopq-20261227-10", DAY)
        _passed_guard = False
    except _Sentinel:
        _passed_guard = True   # 가드를 통과해 다음 단계(job_from_slot)까지 갔다
finally:
    P.job_from_slot = _orig_job
check("guard not reached -> proceeds", _passed_guard)

# blink 오전/오후 슬롯 — detail.emergency + channel nyunkkambbak + daily_target_guard (SQL 카드와 같은 모양)
class _MadeBlink:
    def q(self, sql):
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": [{"channel": "nyunkkambbak", "n": 2}]}]
        return []


res = P.run_production(_MadeBlink(), {"detail": {
    "emergency": True, "daily_target_guard": True, "channel": "nyunkkambbak", "channel_name": "눈깜빡"}},
    "blink-daily-0330", DAY)
check("blink guard reached -> skipped", res.get("status") == "skipped"
      and res.get("evidence", {}).get("channel") == "nyunkkambbak", str(res)[:200])

# ================================================================ 13) 멱등·상태 유실 복구 (마크 1차 필수 보완)
# 13-A) arm 재실행(01:00 슬롯 재시도) — 오늘 큐가 살아 있으면 상태 유지·새 편 0
_set(SNEED, STOCK)
db = FakeDB()
Q.arm(db, T0, {"detail": {}})
seq_before = db.state.get("seq")
n_ins = len(db.plan_inserts)
res = Q.arm(db, T0 + timedelta(seconds=30), {"detail": {}})
check("arm idempotent (active -> keep state)", res["status"] == "done"
      and res["evidence"].get("queue") == "already_active" and db.state.get("seq") == seq_before
      and len(db.plan_inserts) == n_ins, str(res)[:200])

# 13-B) 상태(lab_settings) 유실 — 오늘 shopq 슬롯이 남아 있으면 마지막 편 기준으로 상태를 되살려 계속한다
_set(SNEED, STOCK)
db = FakeDB(state=None, spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma",
                                   "run_status": "done", "note": "", "evidence": {}}])
made = Q.tick(db, T0 + timedelta(minutes=10))
check("state lost -> recover & continue", made == 1 and db.state.get("active") is True and bool(db.state.get("recovered_at"))
      and db.state.get("seq") == 2 and db.state.get("last_channel") == "commafinds"
      and db.spawned[-1]["slot_key"] == "shopq-20261227-02", str(db.state)[:200])

# 13-C) 상태 유실인데 오늘 shopq 슬롯도 없다 → 아무 것도 안 함
_set(SNEED, STOCK)
db = FakeDB(state=None, spawned=[])
check("state lost, no slots -> 0", Q.tick(db, T0 + timedelta(minutes=10)) == 0 and len(db.plan_inserts) == 0)

# 13-D) 어제 상태가 남아 있고 오늘 슬롯도 없다 → 0 (그날 01:00 arm 이 새로 쓴다)
_set(SNEED, STOCK)
db = FakeDB(state={"date": "2026-12-26", "active": True, "seq": 2, "last_channel": "comma", "wait_until": ""},
            spawned=[])
check("other-day state, no today slots -> 0", Q.tick(db, T0) == 0 and len(db.plan_inserts) == 0)

# 13-E) 오늘 정상 종료(active=False)된 뒤에는 오늘 슬롯이 있어도 다시 안 산다
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": False, "seq": 2, "last_channel": "comma", "wait_until": "",
                   "stop_reason": "done"},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done",
                      "note": "", "evidence": {}}])
check("finished today -> stays 0", Q.tick(db, T0 + timedelta(minutes=20)) == 0 and len(db.plan_inserts) == 0
      and db.state.get("active") is False)

# ================================================================ 14) skipped/failed 반복 · 상한 기록 시점 · 재동기화 (뮤즈 1차 필수 3)
# 14-A) 채널별 시도 상한(3회) 소진 — 더 안 만들고 attempt_cap 으로 종료·남은 편수 기록
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 3, "commafinds": 3}},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done",
                      "note": "", "evidence": {}}])
made = Q.tick(db, datetime(2026, 12, 27, 1, 30, tzinfo=KST))
check("attempt cap -> no spawn · finish attempt_cap", made == 0 and db.state.get("active") is False
      and db.state.get("stop_reason") == "attempt_cap" and len(db.plan_inserts) == 0, str(db.state)[:200])
check("attempt cap notice", "채널별 시도 상한(3회) 소진" in db.runs_updates[-1]
      and "'partial'" in db.runs_updates[-1], db.runs_updates[-1][:300])

# 14-B) skipped 뒤 냉각 20분 → 만료 뒤 다음 편(다른 채널)으로 이어 간다
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 1}},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "skipped",
                      "note": "", "evidence": {}}])
made = Q.tick(db, datetime(2026, 12, 27, 1, 10, tzinfo=KST))
check("skipped -> cooldown 20m (no spawn)", made == 0 and len(db.plan_inserts) == 0
      and db.state.get("wait_until") == "2026-12-27T01:30:00+09:00"
      and db.state.get("last_result_seq") == 1, str(db.state)[:200])
check("cooldown waiting -> silent", Q.tick(db, datetime(2026, 12, 27, 1, 20, tzinfo=KST)) == 0
      and len(db.plan_inserts) == 0)
made = Q.tick(db, datetime(2026, 12, 27, 1, 31, tzinfo=KST))
check("after cooldown -> next ch (commafinds)", made == 1 and db.spawned[-1]["slot_key"] == "shopq-20261227-02"
      and db.state.get("last_channel") == "commafinds"
      and db.state.get("attempts") == {"comma": 1, "commafinds": 1}, str(db.state)[:240])

# 14-C) 05:00 상한 — 앞 편이 running 이어도 그 시각에 바로 종료 기록(새 편 0) + 진행 중 슬롯 evidence
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 1}},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "running",
                      "note": "", "evidence": {}}])
made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
check("cutoff while running -> finish now", made == 0 and db.state.get("active") is False
      and db.state.get("stop_reason") == "cutoff" and len(db.plan_inserts) == 0)
check("cutoff while running -> queue_inflight recorded", '"queue_inflight": ["shopq-20261227-01"]' in db.runs_updates[-1],
      db.runs_updates[-1][-300:])

# 14-D) 앞 편 슬롯 행이 없다(slot_missing) → 05:00 전에도 종료 기록(active 로 남지 않는다)
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 2, "last_channel": "comma", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 1}},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done",
                      "note": "", "evidence": {}}])
made = Q.tick(db, datetime(2026, 12, 27, 2, 0, tzinfo=KST))
check("last slot row missing -> finish slot_missing", made == 0 and db.state.get("active") is False
      and db.state.get("stop_reason") == "slot_missing" and "직렬 슬롯 행 없음" in db.runs_updates[-1], str(db.state)[:200])

# 14-E) 상태 저장 실패 등으로 DB 에 더 뒤 편이 있으면 seq·시도 횟수를 DB 기준으로 재동기화
_set(SNEED, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 1}},
            spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done",
                      "note": "", "evidence": {}},
                     {"slot_key": "shopq-20261227-02", "seq": 2, "channel": "commafinds", "run_status": "done",
                      "note": "", "evidence": {}}])
made = Q.tick(db, datetime(2026, 12, 27, 1, 40, tzinfo=KST))
check("resync seq from DB -> next is seq3 comma", made == 1 and db.spawned[-1]["slot_key"] == "shopq-20261227-03"
      and db.state.get("seq") == 3 and db.state.get("last_channel") == "comma"
      and db.state.get("attempts") == {"comma": 2, "commafinds": 1}, str(db.state)[:240])

# 14-F) cutoff 종료 시 미달 0 이어도 진행 중 편이 남아 있으면 done 이 아니라 partial + queue_inflight (뮤즈 276 필수 2)
_SP4 = [{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}},
       {"slot_key": "shopq-20261227-02", "seq": 2, "channel": "commafinds", "run_status": "done", "note": "", "evidence": {}},
       {"slot_key": "shopq-20261227-03", "seq": 3, "channel": "comma", "run_status": "done", "note": "", "evidence": {}},
       {"slot_key": "shopq-20261227-04", "seq": 4, "channel": "commafinds", "run_status": "running", "note": "", "evidence": {}}]
_set({"comma": 0, "commafinds": 0}, STOCK)   # made 3 + 진행 중 1 = 목표 4 → shortfall 0
db = FakeDB(state={"date": DAY, "active": True, "seq": 4, "last_channel": "commafinds", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 2, "commafinds": 2}}, spawned=copy.deepcopy(_SP4))
made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
up = db.runs_updates[-1] if db.runs_updates else ""
check("cutoff + inflight only -> partial (not done)", made == 0 and "status = 'partial'" in up
      and "05:00 야간 창 종료" in up and "진행 중 1편 결과 대기" in up
      and '"queue_inflight": ["shopq-20261227-04"]' in up and "오늘 목표 달성" not in up, up[:300])

# 14-G) 미달 0 + 진행 중 0(전부 끝났음) → cutoff 시각이어도 done
_SP4done = copy.deepcopy(_SP4)
_SP4done[3]["run_status"] = "done"
_set({"comma": 0, "commafinds": 0}, STOCK)
db = FakeDB(state={"date": DAY, "active": True, "seq": 4, "last_channel": "commafinds", "wait_until": "",
                   "cutoff_min": 300, "attempts": {"comma": 2, "commafinds": 2}}, spawned=_SP4done)
made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
check("cutoff all done & no remaining -> done", made == 0 and "status = 'done'" in db.runs_updates[-1]
      and "오늘 목표 달성" in db.runs_updates[-1], db.runs_updates[-1][:200])

# 14-H) 종료 집계(shortfall) 실패 → done 이 아니라 partial (집계 실패를 '미달 0'으로 읽지 않는다)
def _fail_sf(db, day, channels=None, exclude_slot_key=""):
    raise RuntimeError("HTTP 544")


_saved_sf = Q.shortfall
Q.shortfall = _fail_sf
try:
    db = FakeDB(state={"date": DAY, "active": True, "seq": 4, "last_channel": "commafinds", "wait_until": "",
                       "cutoff_min": 300, "attempts": {"comma": 2, "commafinds": 2}},
                spawned=copy.deepcopy(_SP4done))
    made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
    up = db.runs_updates[-1] if db.runs_updates else ""
    check("finish counts failure -> partial", made == 0 and "status = 'partial'" in up
          and "종료 집계 실패" in up and '"queue_counts_failed": true' in up, up[:250])
finally:
    Q.shortfall = _saved_sf

# ================================================================ 15) 눈깜빡 오전 슬롯(03:30) 우선 양보 · 타임아웃 (마크 v1.1 필수 2)
_S = {"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
      "cutoff_min": 300, "attempts": {"comma": 1}}
_SP = [{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}}]

# 15-A) 03:40 · blink-daily-0330 아직 안 돌음(enabled·status '') → 큐 양보(새 편 0) · yield_blink 기록
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": "", "enabled": True})
made = Q.tick(db, datetime(2026, 12, 27, 3, 40, tzinfo=KST))
check("03:40 blink pending -> yield (no spawn)", made == 0 and len(db.plan_inserts) == 0
      and db.state.get("yield_blink") == DAY, str(db.state)[:200])

# 15-B) blink 이 running/retry 인 동안도 양보
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": "running", "enabled": True})
check("blink running -> yield", Q.tick(db, datetime(2026, 12, 27, 3, 45, tzinfo=KST)) == 0
      and len(db.plan_inserts) == 0)

# 15-C) blink 이 done(또는 missed·skipped·failed) → 양보 끝 → 다음 편
for _st in ("done", "partial", "missed", "skipped", "failed"):
    _set(SNEED, STOCK)
    db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": _st, "enabled": True})
    made = Q.tick(db, datetime(2026, 12, 27, 3, 50, tzinfo=KST))
    check(f"blink {_st} -> resume spawn", made == 1 and db.spawned[-1]["slot_key"] == "shopq-20261227-02", _st)

# 15-D) blink 슬롯 꺼져 있음 · 조회 결과 없음 → 양보 안 함(큐 안 멈춤)
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": "", "enabled": False})
check("blink disabled -> no yield", Q.tick(db, datetime(2026, 12, 27, 3, 40, tzinfo=KST)) == 1)
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink=None)
check("blink unknown -> no yield", Q.tick(db, datetime(2026, 12, 27, 3, 40, tzinfo=KST)) == 1)

# 15-E) 03:30 전엔 양보 없음 · 05:00(상한) 직전엔 양보 · 05:00 엔 cutoff 종료
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": "", "enabled": True})
check("03:20 before yield window -> normal spawn", Q.tick(db, datetime(2026, 12, 27, 3, 20, tzinfo=KST)) == 1)
_set(SNEED, STOCK)
db = FakeDB(state=copy.deepcopy(_S), spawned=copy.deepcopy(_SP), blink={"status": "", "enabled": True})
check("04:59 blink pending -> yield", Q.tick(db, datetime(2026, 12, 27, 4, 59, tzinfo=KST)) == 0
      and len(db.plan_inserts) == 0)
made = Q.tick(db, datetime(2026, 12, 27, 5, 0, tzinfo=KST))
check("05:00 -> cutoff finish (timeout)", made == 0 and db.state.get("active") is False
      and db.state.get("stop_reason") == "cutoff" and "'partial'" in db.runs_updates[-1], str(db.state)[:200])

# ================================================================ 16) 2026-12-28 WQ-1~3 — 출고 유효 상품 0건이면 슬롯 생성·제작회의 진입 스킵
from unittest.mock import patch  # noqa: E402

# 16-A) arm — 두 채널 모두 출고(체크아웃) 유효 상품 0건 → 슬롯 0 · 대기 · checkout_empty_until 기록
_set(SNEED, STOCK)
RESTOCK.clear()
CHECKOUT.clear()
CHECKOUT_FAIL.clear()
CHECKOUT_FAIL.update({"comma": "cabinet_empty", "commafinds": "price_changed"})
try:
    dbA = FakeDB()
    resA = Q.arm(dbA, T0)
    check("WQ-1 arm 출고 0건 — 슬롯 미생성", len(dbA.plan_inserts) == 0, str(len(dbA.plan_inserts)))
    check("WQ-1 arm 출고 0건 — note 문구", resA["status"] == "done" and "출고 유효 상품 0건" in resA["note"]
          and resA["evidence"].get("queue") == "waiting_stock", str(resA)[:200])
    check("WQ-1 arm 출고 0건 — checkout_empty_until 2채널 기록",
          set((dbA.state.get("checkout_empty_until") or {}).keys()) == {"comma", "commafinds"}
          and dbA.state.get("wait_until") == "2026-12-27T01:20:00+09:00", str(dbA.state)[:300])
    check("WQ-1 arm 출고 0건 — 체크아웃 2회 시도(두 채널)", [c["channel"] for c in CHECKOUT] == ["comma", "commafinds"], str(CHECKOUT))
finally:
    CHECKOUT_FAIL.clear()

# 16-B) tick — 한 채널만 출고 0건이면 그 채널은 쿨다운, 다른 채널로 슬롯 생성 (그 상품 필드 담아서)
_set(SNEED, STOCK)
CHECKOUT.clear()
CHECKOUT_FAIL["commafinds"] = "cabinet_empty"
_S16 = {"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
        "cutoff_min": 300, "attempts": {"comma": 1}}
_SP16 = [{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}}]
try:
    dbB = FakeDB(state=copy.deepcopy(_S16), spawned=copy.deepcopy(_SP16))
    made = Q.tick(dbB, datetime(2026, 12, 27, 1, 5, tzinfo=KST))
    ins = dbB.plan_inserts[-1] if dbB.plan_inserts else ""
    check("WQ-1 tick 한 채널 0건 — 다른 채널로 다음 편 생성", made == 1 and dbB.spawned[-1]["slot_key"] == "shopq-20261227-02"
          and dbB.spawned[-1]["channel"] == "comma", str(dbB.spawned[-1:]))
    check("WQ-1 tick 한 채널 0건 — 쿨다운 기록", "commafinds" in (dbB.state.get("checkout_empty_until") or {}),
          str(dbB.state.get("checkout_empty_until")))
    check("WQ-1 tick — 출고 상품 필드를 detail 에 담음(precheckout)", '"cabinet_precheckout": true' in ins
          and '"assign_source": "cabinet"' in ins and '"cabinet_page_id": "pid-comma"' in ins, ins[:400])
finally:
    CHECKOUT_FAIL.clear()

# 16-C) tick — 모든 채널 출고 0건 → 슬롯 0 · wait_until · 다음 tick 은 간격 대기(체크아웃 재시도 0)
_set(SNEED, STOCK)
CHECKOUT.clear()
CHECKOUT_FAIL.update({"comma": "cabinet_empty", "commafinds": "cabinet_empty"})
try:
    dbC = FakeDB(state=copy.deepcopy(_S16), spawned=copy.deepcopy(_SP16))
    made = Q.tick(dbC, datetime(2026, 12, 27, 1, 5, tzinfo=KST))
    check("WQ-1 tick 출고 0건 — 슬롯 미생성 · wait_until", made == 0 and len(dbC.plan_inserts) == 0
          and dbC.state.get("wait_until") == "2026-12-27T01:25:00+09:00", str(dbC.state)[:200])
    n_ck = len(CHECKOUT)
    made2 = Q.tick(dbC, datetime(2026, 12, 27, 1, 10, tzinfo=KST))
    check("WQ-1 tick 출고 0건 — 쿨다운 중 체크아웃 재시도 0", made2 == 0 and len(CHECKOUT) == n_ck)
    CHECKOUT_FAIL.clear()
    made3 = Q.tick(dbC, datetime(2026, 12, 27, 1, 26, tzinfo=KST))
    check("WQ-1 tick 쿨다운 뒤 출고 성공 → 슬롯 생성", made3 == 1 and len(dbC.plan_inserts) == 1, str(dbC.spawned[-1:]))
finally:
    CHECKOUT_FAIL.clear()

# 16-D) _stock_usable — 출고 0건 쿨다운 동안 그 채널 재고 0
_now16 = datetime(2026, 12, 27, 1, 5, tzinfo=KST)
_st16 = {"checkout_empty_until": {"comma": "2026-12-27T01:25:00+09:00"}}
_usable16 = Q._stock_usable(DAY, _st16, _now16)
check("WQ-1 _stock_usable 쿨다운 채널 0", _usable16.get("comma") == 0 and _usable16.get("commafinds") == STOCK["commafinds"],
      str(_usable16))
check("WQ-1 _stock_usable 쿨다운 끝나면 원복", Q._stock_usable(DAY, _st16, datetime(2026, 12, 27, 1, 26, tzinfo=KST)).get("comma") == STOCK["comma"])

# 16-E) producer — precheckout detail 이면 재출고 없이 그 상품으로 제작회의 진행
_pre_slot = {"title": "[쇼핑직렬] 쉼표의자리", "start_min": 60,
             "detail": {"channel": "comma", "handler": "produce", "cabinet_precheckout": True, "assign_source": "cabinet",
                        "cabinet_page_id": "pid-comma", "topic": "테스트 상품 comma", "memo": "메모",
                        "link": "https://shop.example/comma",
                        "targets": [{"channel": "comma", "count": 1}]}}
_seen16 = {}


def _fake_prod16(db, job):
    _seen16.update(job)
    return {"ok": True, "review_id": "rid-pre", "title": job.get("topic") or "t", "duration": 1.0,
            "video_url": "u"}


os.environ["CABINET_MODE"] = "1"
try:
    def _boom_checkout(*a, **k):
        raise AssertionError("precheckout 인데 cabinet_checkout 재호출!")

    with patch.object(P, "cabinet_checkout", side_effect=_boom_checkout), \
         patch.object(P, "produce_video", side_effect=_fake_prod16):
        rE = P._run_planned_production(FakeDB(), _pre_slot, "shopq-20261227-01", DAY, [("comma", 1)])
    check("WQ-1 producer precheckout — 재출고 없이 제작", _seen16.get("cabinet_page_id") == "pid-comma"
          and _seen16.get("topic") == "테스트 상품 comma" and rE.get("status") == "done",
          str({k: _seen16.get(k) for k in ("cabinet_page_id", "topic")}) + " / " + str(rE)[:120])

    # 16-F) producer — 편집 문제 → 재제작 슬롯 이관 기록(소재 없음·no_material 아님)
    with patch.object(P, "produce_video", return_value={"ok": False, "cabinet_edit_retry": True,
                                                        "reason": "meeting_blocked"}), \
         patch.object(P, "_reserve_cabinet_edit_retry", return_value={"mode": "new_slot", "slot_key": "emg-20261227-0106"}):
        rF = P._run_planned_production(FakeDB(), _pre_slot, "shopq-20261227-01", DAY, [("comma", 1)])
    check("WQ-2 edit_retry — 재제작 이관 note · no_material 아님", rF.get("status") == "skipped"
          and "재제작 슬롯으로 이관" in (rF.get("note") or "") and "emg-20261227-0106" in (rF.get("note") or "")
          and not (rF.get("evidence") or {}).get("no_material")
          and (rF.get("evidence") or {}).get("cabinet_edit_retry") is True, str(rF)[:300])

    # 16-G) emergency — 캐비넷 출고 유효 상품 0건(cabinet_empty) → 제작회의 진입 없이 즉시 skipped
    _emg_slot = {"title": "[교체] 쉼표의자리", "start_min": 600,
                 "detail": {"emergency": True, "channel": "comma", "topic": "", "memo": "", "link": "", "date": DAY}}


    def _no_produce(*a, **k):
        raise AssertionError("cabinet_empty 인데 produce_video(제작회의) 진입!")

    with patch("mw_emergency_source.ensure_sourced", return_value={"ok": False, "reason": "cabinet_empty",
                                                                  "failure_class": "permanent"}), \
         patch.object(P, "produce_video", side_effect=_no_produce):
        rG = P.run_production(FakeDB(), _emg_slot, "emg-20261227-0600", DAY)
    check("WQ-3 emergency cabinet_empty — 제작회의 미진입 스킵", rG.get("status") == "skipped"
          and "제작회의 미진입" in (rG.get("note") or "")
          and (rG.get("evidence") or {}).get("meeting_skipped") is True
          and (rG.get("evidence") or {}).get("cabinet_empty") is True, str(rG)[:300])
finally:
    os.environ.pop("CABINET_MODE", None)

# ================================================================ 17) 2027-01-02 P5 — SHOP_COOLDOWN_SCOPE=channel · 429 전역 냉각 유지
check("17 P5 SHOP_COOLDOWN_SCOPE 기본(미설정) = global", Q.cooldown_scope() == "global")
_scope_before = os.environ.get("SHOP_COOLDOWN_SCOPE")
os.environ["SHOP_COOLDOWN_SCOPE"] = "channel"
try:
    check("17 P5 SHOP_COOLDOWN_SCOPE=channel", Q.cooldown_scope() == "channel")
    # 17-A) channel 모드 — comma transient skipped → comma 만 20분 channel_wait · 같은 tick 에서 commafinds 로 이어 간다
    _set(SNEED, STOCK)
    db = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                       "cutoff_min": 300, "attempts": {"comma": 1}},
                spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "skipped",
                          "note": "", "evidence": {"failure_class": "transient"}}])
    made = Q.tick(db, datetime(2026, 12, 27, 1, 10, tzinfo=KST))
    check("17-A channel 냉각 — comma 만 channel_wait · 전역 wait_until 0 · 같은 tick 에 commafinds 스폰",
          made == 1 and db.spawned[-1]["channel"] == "commafinds"
          and (db.state.get("channel_wait") or {}).get("comma") == "2026-12-27T01:30:00+09:00"
          and not db.state.get("wait_until"), str(db.state)[:260])
    # 17-B) channel_wait 중인 comma 는 건너뛰고 다른 채널(commafinds)로 가고, 만료 뒤에는 comma 로 돌아온다
    _set(SNEED, STOCK)
    db2 = FakeDB(state={"date": DAY, "active": True, "seq": 2, "last_channel": "commafinds", "wait_until": "",
                        "cutoff_min": 300, "attempts": {"comma": 1, "commafinds": 1},
                        "channel_wait": {"comma": "2026-12-27T01:30:00+09:00"}},
                 spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "skipped",
                           "note": "", "evidence": {"failure_class": "transient"}},
                          {"slot_key": "shopq-20261227-02", "seq": 2, "channel": "commafinds", "run_status": "done",
                           "note": "", "evidence": {}}])
    made2 = Q.tick(db2, datetime(2026, 12, 27, 1, 20, tzinfo=KST))
    check("17-B channel_wait 진행 중인 comma 는 건너뛰고 commafinds 선택",
          made2 == 1 and db2.spawned[-1]["channel"] == "commafinds" and db2.spawned[-1]["seq"] == 3,
          str(db2.state)[:240])
    db2b = FakeDB(state={"date": DAY, "active": True, "seq": 3, "last_channel": "commafinds", "wait_until": "",
                         "cutoff_min": 300, "attempts": {"comma": 1, "commafinds": 2},
                         "channel_wait": {"comma": "2026-12-27T01:30:00+09:00"}},
                  spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "skipped",
                            "note": "", "evidence": {"failure_class": "transient"}},
                           {"slot_key": "shopq-20261227-02", "seq": 2, "channel": "commafinds", "run_status": "done",
                            "note": "", "evidence": {}},
                           {"slot_key": "shopq-20261227-03", "seq": 3, "channel": "commafinds", "run_status": "done",
                            "note": "", "evidence": {}}])
    made3 = Q.tick(db2b, datetime(2026, 12, 27, 1, 31, tzinfo=KST))
    check("17-B channel_wait 만료(01:31) → comma 다시 스폰",
          made3 == 1 and db2b.spawned[-1]["channel"] == "comma" and db2b.spawned[-1]["seq"] == 4,
          str(db2b.state)[:240])
    # 17-C) evidence 에 429 → scope=channel 이어도 전역 wait_until 유지·스폰 0
    _set(SNEED, STOCK)
    db3 = FakeDB(state={"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
                        "cutoff_min": 300, "attempts": {"comma": 1}},
                 spawned=[{"slot_key": "shopq-20261227-01", "seq": 1, "channel": "comma", "run_status": "failed",
                           "note": "", "evidence": {"failure_class": "transient", "error": "HTTP 429 Too Many Requests"}}])
    made4 = Q.tick(db3, datetime(2026, 12, 27, 1, 10, tzinfo=KST))
    check("17-C 429 증거 → 전역 wait_until 유지 · channel_wait 0 · 스폰 0",
          made4 == 0 and db3.state.get("wait_until") == "2026-12-27T01:30:00+09:00"
          and not db3.state.get("channel_wait") and len(db3.plan_inserts) == 0, str(db3.state)[:240])
finally:
    if _scope_before is None:
        os.environ.pop("SHOP_COOLDOWN_SCOPE", None)
    else:
        os.environ["SHOP_COOLDOWN_SCOPE"] = _scope_before

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
