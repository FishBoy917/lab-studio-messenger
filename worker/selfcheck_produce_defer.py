# -*- coding: utf-8 -*-
"""selfcheck_produce_defer.py — 다른 제작 슬롯 실행 중일 때 후속 produce 슬롯 대기(defer) 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_produce_defer.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_routines as R  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 19, 19, 0, 30, tzinfo=KST)
fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


try:
    p_by = {
        "emg-20261219-1800": {"slot_key": "emg-20261219-1800", "handler": "produce", "detail": {"emergency": True}},
        "emg-20261219-1900": {"slot_key": "emg-20261219-1900", "handler": "produce", "detail": {"emergency": True}},
        "promo-1000": {"slot_key": "promo-1000", "handler": "promo", "detail": {}},
        "shop23-produce-1030": {"slot_key": "shop23-produce-1030", "handler": "shop23", "detail": {}},
        "fix-x": {"slot_key": "fix-x", "handler": "", "detail": {"reschedule": True}},
    }
    check("produce slot", R._is_produce_slot(p_by["emg-20261219-1800"]) is True)
    check("shop23 produce slot", R._is_produce_slot(p_by["shop23-produce-1030"]) is True)
    check("reschedule produce slot", R._is_produce_slot(p_by["fix-x"]) is True)
    check("promo not produce", R._is_produce_slot(p_by["promo-1000"]) is False)
    runs = {"emg-20261219-1800": {"status": "running", "started_at": (NOW - timedelta(minutes=10)).isoformat()}}
    got = R._running_produce_slot(p_by, runs, "emg-20261219-1900", NOW)
    check("defer when other running", got == "emg-20261219-1800", str(got))
    runs_self = {"emg-20261219-1900": {"status": "running", "started_at": NOW.isoformat()}}
    check("self excluded", R._running_produce_slot(p_by, runs_self, "emg-20261219-1900", NOW) == "")
    runs_stale = {"emg-20261219-1800": {"status": "running", "started_at": (NOW - timedelta(minutes=25)).isoformat()}}
    check("stale not counted", R._running_produce_slot(p_by, runs_stale, "emg-20261219-1900", NOW) == "")
    runs_promo = {"promo-1000": {"status": "running", "started_at": NOW.isoformat()}}
    check("non-produce not counted", R._running_produce_slot(p_by, runs_promo, "emg-20261219-1900", NOW) == "")

    plans = [
        {"slot_key": "emg-20261219-1800", "title": "1800", "weekdays": [6], "start_min": 1080, "end_min": 1140,
         "grace_min": 90, "sort_order": 1, "handler": "produce", "detail": {"emergency": True}},
        {"slot_key": "emg-20261219-1900", "title": "1900", "weekdays": [6], "start_min": 1140, "end_min": 1200,
         "grace_min": 90, "sort_order": 2, "handler": "produce", "detail": {"emergency": True}},
    ]

    class FakeDB:
        def __init__(self, run_rows):
            self.run_rows = run_rows
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.schedule_plan" in sql:
                return [{"rows": plans}]
            if "from public.schedule_runs" in sql:
                return [{"rows": self.run_rows}]
            return []

    def run_tick(run_rows):
        calls = []
        db = FakeDB(run_rows)
        orig_slot, orig_rows = R._run_slot, R._rows
        import mw_a1_followup
        import mw_sns
        of1, of2 = mw_a1_followup.tick_followup, mw_sns.process_promo_followups
        R._run_slot = lambda db_, plan, run_date, now, tries: calls.append(plan["slot_key"])
        mw_a1_followup.tick_followup = lambda db_: None
        mw_sns.process_promo_followups = lambda db_, limit=3: 0
        try:
            ran = R.tick(db, now=NOW)
        finally:
            R._run_slot, R._rows = orig_slot, orig_rows
            mw_a1_followup.tick_followup, mw_sns.process_promo_followups = of1, of2
        return ran, calls, db

    running_1800 = {"slot_key": "emg-20261219-1800", "status": "running", "tries": 1,
                    "started_at": (NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S+09:00"),
                    "finished_at": None, "next_retry_at": None, "note": "", "evidence": {}}
    ran, calls, db = run_tick([running_1800])
    check("tick defer: no run", calls == [], str(calls))
    check("tick defer: ran 0", ran == 0, str(ran))
    check("tick defer: no write", not any(("insert into public.schedule_runs" in s or "update public.schedule_runs" in s) for s in db.sqls))

    done_1800 = dict(running_1800, status="done", finished_at=NOW.strftime("%Y-%m-%dT%H:%M:%S+09:00"))
    ran, calls, db = run_tick([done_1800])
    check("tick after done: run 1900", calls == ["emg-20261219-1900"], str(calls))

    skipped_1900 = {"slot_key": "emg-20261219-1900", "status": "skipped", "tries": 1,
                    "started_at": NOW.strftime("%Y-%m-%dT%H:%M:%S+09:00"),
                    "finished_at": NOW.strftime("%Y-%m-%dT%H:%M:%S+09:00"), "next_retry_at": None,
                    "note": "skip", "evidence": {}}
    ran, calls, db = run_tick([done_1800, skipped_1900])
    check("tick skipped regression: no rerun", calls == [], str(calls))
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
