# -*- coding: utf-8 -*-
"""selfcheck_shop_domino.py — 2026-12-29 SD: 당일 publishAt 상한(전날 지연분 차감) · 쇼핑 직렬 큐 도미노 차단 자체 점검.

대표님(03:27 "어제 건이 오늘 왜 올라오는지" · 03:38 "리밋 제도가 없으니 3편이 대기하는 문제가 내부적으로 있는것 같네요"):
  · 어제 이전 생성분이 오늘(KST) publishAt 으로 밀려 있으면(carried_in_counts) 그 편수만큼 오늘 만들 편수에서 뺀다.
  · 정규 공개 칸(채널당 2개)이 이미 차 있으면(2편) → 생성 스킵(arm already_met).
  · mw_publish.next_shop_publish_at 의 당일 늦은 칸(SD-1)은 selfcheck_shop_publish.py 가 따로 본다.
DB·네트워크·외부패키지 없이 `python selfcheck_shop_domino.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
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
import mw_daily_target as DT  # noqa: E402
import mw_restock  # noqa: E402
import mw_shop_queue as Q  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


DAY = "2026-12-29"
T0 = datetime(2026, 12, 29, 1, 0, tzinfo=KST)

# ---------------------------------------------------------------- 0) 정적 — 배선
src_dt = inspect.getsource(DT)
src_q = inspect.getsource(Q)
check("carried_in_counts · shop_shortfall 정의", "def carried_in_counts(" in src_dt and "def shop_shortfall(" in src_dt)
check("mw_shop_queue — shop_shortfall 를 shortfall 로 별칭 import",
      "from mw_daily_target import CHANNEL_NAMES, SHOP_CHANNELS, shop_shortfall as shortfall" in src_q)
check("mw_shop_queue 미달 계산 모두 shortfall(db, day, SHOP_CHANNELS) (4곳 + 2027-01-01 v2 열차 확인 1곳)",
      src_q.count("shortfall(db, day, SHOP_CHANNELS)") >= 4
      and src_q.count("shop_shortfall(") == 0,
      str(src_q.count("shortfall(db, day, SHOP_CHANNELS)")))
ci = inspect.getsource(DT.carried_in_counts)
check("carried_in_counts SQL — KST 날짜 비교 · run_date < 오늘(어제 이전) · status pending/approved",
      "at time zone 'Asia/Seoul')::date" in ci and "run_date < " in ci
      and "status in ('pending','approved')" in ci and "upload_status,'') not in ('failed','skipped')" in ci)
check("carried_in_counts SQL — publish_at 형식 가드(regex) · 쇼핑 2채널만",
      "~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T'" in ci and "channel in ('comma','commafinds')" in ci)
check("shop_shortfall — daily_status short 에서 carried 를 차감(max(0, …))",
      "daily_status(db, run_date, chans, exclude_slot_key)" in inspect.getsource(DT.shop_shortfall)
      and "max(0, base - int(carried.get(ch) or 0))" in inspect.getsource(DT.shop_shortfall))


# ---------------------------------------------------------------- 1) 가짜 DB
class FakeDB:
    def __init__(self, made=None, carried=None, slots=None, state=None):
        self.made = list(made or [])
        self.carried = list(carried or [])
        self.slots = list(slots or [])
        self.state = state
        self.spawned = []
        self.sqls = []
        self.plan_inserts = []
        self.runs_updates = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split())
        if "schedule_plan" in s and "shop-serial-0100" in s and "detail" in s:
            # 2027-01-02 STAB-1 — 목표 조회(기본 테스트는 채널당 2편 = 기존 산식과 같게)
            return [{"rows": [{"detail": {"targets": [{"count": 2, "channel": "comma"},
                                                         {"count": 2, "channel": "commafinds"}]}}]}]
        if "blink-daily-0330" in s and " as status" in s:
            return [{"rows": []}]
        if s.startswith("select value from public.lab_settings"):
            return [{"value": self.state}] if self.state else []
        if s.startswith("insert into public.lab_settings"):
            m = re.search(r"values \('shop_queue\.state', '(.*)'::jsonb", sql)
            if m:
                self.state = json.loads(m.group(1))
            return []
        if "from public.schedule_plan p" in s and "not exists" in s:   # inflight_counts
            return [{"rows": self.slots}]
        if "p.slot_key like 'shopq-" in s:                               # _spawned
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
        # carried_in_counts SQL — run_date < 오늘
        if "from public.mp4_reviews" in s and "run_date <" in s and "Asia/Seoul" in s:
            return [{"rows": self.carried}]
        # made_counts SQL
        if "from public.mp4_reviews" in s and "group by channel" in s:
            return [{"rows": self.made}]
        return []


STOCK = {"comma": 5, "commafinds": 5}
mw_cabinet.stock_counts = lambda today=None: {"date": today, "channels": {
    "comma": {"usable": STOCK["comma"]}, "commafinds": {"usable": STOCK["commafinds"]}}}
mw_cabinet.checkout = lambda channel, today=None, **kw: {
    "ok": True, "fields": {"channel": channel, "topic": "테스트 상품 " + channel,
                           "memo": "메모", "link": "https://shop.example/" + channel,
                           "cabinet_page_id": "pid-" + channel}}
mw_restock.request_restock = lambda channel, **kw: {"requested": True, "reason": "requested", "need": 1}


# ---------------------------------------------------------------- 2) carried_in_counts · shop_shortfall 산식
db = FakeDB(made=[{"channel": "comma", "n": 1}], carried=[{"channel": "commafinds", "n": 1}])
ci_map = DT.carried_in_counts(db, DAY)
check("carried_in_counts — 채널별 dict", ci_map == {"commafinds": 1}, str(ci_map))

# shortfall(기존)는 그대로 — 뉴스 등 다른 채널 무영향(전날 지연분 차감 없음)
db = FakeDB(made=[], carried=[{"channel": "commafinds", "n": 1}])
sf_old = DT.shortfall(db, DAY, DT.SHOP_CHANNELS)
check("기존 shortfall — 차감 없음(하위 호환 · 뉴스 등)", sf_old == {"comma": 2, "commafinds": 2}, str(sf_old))
sf_new = DT.shop_shortfall(db, DAY)
check("shop_shortfall — 전날 지연분 1편 차감(commafinds 2→1 · comma 2 그대로)",
      sf_new == {"comma": 2, "commafinds": 1}, str(sf_new))
db = FakeDB(made=[], carried=[{"channel": "comma", "n": 2}, {"channel": "commafinds", "n": 2}])
check("shop_shortfall — 오늘 공개 2편 이미 차면 0(생성 스킵)",
      DT.shop_shortfall(db, DAY) == {"comma": 0, "commafinds": 0}, str(DT.shop_shortfall(db, DAY)))
db = FakeDB(made=[{"channel": "commafinds", "n": 1}], carried=[{"channel": "commafinds", "n": 1}])
check("shop_shortfall — 오늘 만든 1편 + 전날 지연 1편 = 2편 → 0",
      DT.shop_shortfall(db, DAY)["commafinds"] == 0, str(DT.shop_shortfall(db, DAY)))
db = FakeDB(made=[], carried=[{"channel": "commafinds", "n": 1}])
check("shop_shortfall channels 인자 — 그 채널만(순서 유지)",
      list(DT.shop_shortfall(db, DAY, ("commafinds",)).keys()) == ["commafinds"]
      and DT.shop_shortfall(db, DAY, ("commafinds",)) == {"commafinds": 1})
db = FakeDB(made=[], carried=[{"channel": "commafinds", "n": 3}])
check("shop_shortfall — 3편 carry-in 이어도 0 아래로 안 내려감", DT.shop_shortfall(db, DAY)["commafinds"] == 0)
# inflight(오늘 만든 슬롯 진행 중)도 합산 유지 — 오늘 미시작 shopq 1개 + carried 1 → 0
db = FakeDB(made=[], carried=[{"channel": "commafinds", "n": 1}],
            slots=[{"slot_key": "shopq-20261229-01", "detail": {"channel": "commafinds"}, "run_status": ""}])
check("shop_shortfall — 진행 중 슬롯 + carry-in 합산 → 0",
      DT.shop_shortfall(db, DAY)["commafinds"] == 0, str(DT.shop_shortfall(db, DAY)))


# ---------------------------------------------------------------- 3) 직렬 큐 — carry-in 1편이면 오늘 총 3편만, 2편이면 스킵
def _run_queue(carried):
    db = FakeDB(made=[], carried=carried)
    res = Q.arm(db, T0, {"detail": {"cutoff_min": 300}})
    return db, res


db0, res0 = _run_queue([{"channel": "comma", "n": 2}, {"channel": "commafinds", "n": 2}])
check("carry-in 2편으로 오늘 공개 칸이 이미 참 → arm 스킵(슬롯 0)",
      res0.get("status") == "skipped" and len(db0.plan_inserts) == 0, str(res0)[:200])
check("arm 스킵 사유 — '오늘 목표(채널당 2편) 이미 달성'", "이미 달성" in str(res0.get("note") or ""), str(res0.get("note")))

db1, res1 = _run_queue([{"channel": "commafinds", "n": 1}])
check("carry-in commafinds 1편(어제 지연분) → arm 은 시작(첫 편 comma)",
      res1.get("status") == "done" and len(db1.plan_inserts) == 1
      and '"channel": "comma"' in db1.plan_inserts[0] and "started" in str(res1.get("evidence")), str(res1)[:200])

# 1편 완료 → 다음 편(tick) → 완료 → 다음 편 → 완료 → 종료까지 시뮬레이션
steps = 0
for _ in range(8):
    if not db1.spawned:
        break
    last = db1.spawned[-1]
    if last["run_status"] in ("", "running"):
        last["run_status"] = "done"
        # 그 편이 리뷰 1행을 만든다
        ch = last["channel"]
        cur = {r["channel"]: r["n"] for r in db1.made}
        cur[ch] = cur.get(ch, 0) + 1
        db1.made = [{"channel": k, "n": v} for k, v in cur.items()]
    made_before = len(db1.spawned)
    Q.tick(db1, now=T0 + timedelta(minutes=30 + steps * 10))
    steps += 1
    if len(db1.spawned) == made_before and db1.state and db1.state.get("active") is False:
        break
chan_seq = [s["channel"] for s in db1.spawned]
check("carry-in commafinds 1편 → 오늘 만든 슬롯 3편(comma·commafinds·comma) — 4편 아님",
      len(db1.spawned) == 3 and chan_seq == ["comma", "commafinds", "comma"], str(chan_seq))
check("큐 종료(done) — 남은 미달 0 (carry-in 차감된 목표 기준)",
      bool(db1.state) and db1.state.get("active") is False and db1.state.get("stop_reason") == "done",
      str(db1.state)[:240])
check("종료 기록 note — '오늘 목표 달성'", any("오늘 목표 달성" in u for u in db1.runs_updates), str(db1.runs_updates[-1:])[:200])

# carry-in 0 이면 평소처럼 4편
db2 = FakeDB(made=[], carried=[])
res2 = Q.arm(db2, T0, {"detail": {"cutoff_min": 300}})
for _ in range(8):
    if not db2.spawned:
        break
    last = db2.spawned[-1]
    if last["run_status"] in ("", "running"):
        last["run_status"] = "done"
        ch = last["channel"]
        cur = {r["channel"]: r["n"] for r in db2.made}
        cur[ch] = cur.get(ch, 0) + 1
        db2.made = [{"channel": k, "n": v} for k, v in cur.items()]
    before = len(db2.spawned)
    Q.tick(db2, now=T0 + timedelta(minutes=30))
    if len(db2.spawned) == before and db2.state and db2.state.get("active") is False:
        break
check("carry-in 0 이면 평소와 같이 4편(comma·commafinds·comma·commafinds)",
      [s["channel"] for s in db2.spawned] == ["comma", "commafinds", "comma", "commafinds"],
      str([s["channel"] for s in db2.spawned]))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
