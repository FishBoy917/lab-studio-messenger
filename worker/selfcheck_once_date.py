# -*- coding: utf-8 -*-
"""selfcheck_once_date.py — 일회성(once_date) 슬롯은 그 날에만 실행되고 완료 뒤 enabled=false 되는지 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_once_date.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_routines as R  # noqa: E402

KST = timezone(timedelta(hours=9))
fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, run_rows):
        self.run_rows = run_rows
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.schedule_plan" in sql and "json_agg" in sql:
            return [{"rows": PLANS}]
        if "from public.schedule_runs" in sql:
            return [{"rows": self.run_rows}]
        return []


PLANS = [{"slot_key": "emg-20261219-1800", "title": "긴급 1800", "weekdays": [6], "start_min": 600,
          "end_min": 660, "grace_min": 90, "sort_order": 1, "once_date": "2026-12-19",
          "handler": "produce", "detail": {"emergency": True}}]

try:
    def run_tick(now, run_rows=()):
        calls = []
        db = FakeDB(list(run_rows))
        orig = R._run_slot
        import mw_a1_followup
        import mw_sns
        of1, of2 = mw_a1_followup.tick_followup, mw_sns.process_promo_followups
        R._run_slot = lambda db_, plan, run_date, now_, tries: calls.append(plan["slot_key"])
        mw_a1_followup.tick_followup = lambda db_: None
        mw_sns.process_promo_followups = lambda db_, limit=3: 0
        try:
            ran = R.tick(db, now=now)
        finally:
            R._run_slot = orig
            mw_a1_followup.tick_followup, mw_sns.process_promo_followups = of1, of2
        return ran, calls, db

    check("PLAN_SQL once_date", "once_date" in R.PLAN_SQL)
    # 같은 날(12-19 토 10:00) → 실행된다
    ran, calls, db = run_tick(datetime(2026, 12, 19, 10, 0, tzinfo=KST))
    check("same day runs", calls == ["emg-20261219-1800"], str(calls))
    # 다음 주 토요일(12-26 토 10:00) → 실행하지 않는다
    ran, calls, db = run_tick(datetime(2026, 12, 26, 10, 0, tzinfo=KST))
    check("next week skipped", calls == [], str(calls))
    # 다른 날(12-20 일) → 실행하지 않는다
    ran, calls, db = run_tick(datetime(2026, 12, 20, 10, 0, tzinfo=KST))
    check("other day skipped", calls == [], str(calls))
    # 완료 후 enabled=false 로직 존재
    src = inspect.getsource(R._run_slot)
    check("disable after done", "enabled = false" in src and "once_date is not null" in src and 'status == "done"' in src)
    check("tick once gate", "once != run_date" in inspect.getsource(R.tick))
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
