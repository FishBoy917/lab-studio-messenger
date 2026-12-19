# -*- coding: utf-8 -*-
"""selfcheck_discard_slot.py — MP4 폐기 시 W1 슬롯 비우기 자체 점검 (실제 mw_a1_followup._clear_schedule_slot 테스트)."""
from __future__ import annotations

import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw_a1_followup import _clear_schedule_slot

class FakeDB:
    """가짜 DB 객체 - 실행된 SQL을 기록하고 응답을 시뮬레이션"""
    def __init__(self, remaining: int = 0, task_id: str | None = "11111111-1111-1111-1111-111111111111"):
        self.executed = []
        self.remaining = remaining
        self.task_id = task_id

    def q(self, sql: str) -> list[dict[str, Any]]:
        self.executed.append(sql)
        
        if "select count(*) as n" in sql:
            return [{"n": self.remaining}]
            
        if "select detail->>'task_id'" in sql:
            return [{"task_id": self.task_id}] if self.task_id else []
            
        if "delete from public.schedule_runs" in sql:
            return [{"?column?": 1}]
            
        if "delete from public.schedule_plan" in sql:
            return [{"?column?": 1}]
            
        if "update public.tasks" in sql:
            return [{"?column?": 1}]
            
        if "insert into public.task_events" in sql:
            return []
            
        return []  # evidence update 등 기타 쿼리

def test_no_slot() -> bool:
    """slot_key 없는 row → skipped"""
    db = FakeDB(remaining=0)
    row = {"id": "test123", "slot_key": "", "run_date": ""}
    result = _clear_schedule_slot(db, row)
    if result != {"skipped": "no_slot"}:
        print("FAIL: no_slot - wrong result:", result)
        return False
    if db.executed:
        print("FAIL: no_slot - executed SQL when shouldn't:", db.executed)
        return False
    return True

def test_array_filter() -> bool:
    """배열 필터 SQL에 이 편 id와 evidence 조건"""
    db = FakeDB()
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    for sql in db.executed:
        if "jsonb_array_elements" in sql and "test123" in sql and "evidence ? 'reviews'" in sql:
            return True
    print("FAIL: array_filter - missing required conditions in SQL")
    return False

def test_delete_runs_when_empty() -> bool:
    """남은 편 0 → runs 삭제 실행"""
    db = FakeDB(remaining=0)
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if not any("delete from public.schedule_runs" in sql for sql in db.executed):
        print("FAIL: delete_runs_when_empty - no delete executed")
        return False
    return True

def test_no_delete_runs_when_remaining() -> bool:
    """남은 편 1 → runs 삭제 실행 안함"""
    db = FakeDB(remaining=1)
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if any("delete from public.schedule_runs" in sql for sql in db.executed):
        print("FAIL: no_delete_runs_when_remaining - delete executed when shouldn't")
        return False
    return True

def test_emg_slot_plan_deleted() -> bool:
    """emg 슬롯 → plan 삭제 실행"""
    db = FakeDB()
    row = {"id": "test123", "slot_key": "emg-20261219-1500", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if not any("delete from public.schedule_plan" in sql for sql in db.executed):
        print("FAIL: emg_slot_plan_deleted - no plan delete executed")
        return False
    return True

def test_regular_slot_plan_not_deleted() -> bool:
    """정규 슬롯 → plan 삭제 실행 안함"""
    db = FakeDB()
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if any("delete from public.schedule_plan" in sql for sql in db.executed):
        print("FAIL: regular_slot_plan_not_deleted - plan delete executed when shouldn't")
        return False
    return True

def test_emg_task_cancelled() -> bool:
    """emg 슬롯 task_id 있으면 task 취소 실행"""
    db = FakeDB(remaining=0, task_id="11111111-1111-1111-1111-111111111111")
    row = {"id": "test123", "slot_key": "emg-20261219-1500", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if not any("update public.tasks" in sql for sql in db.executed):
        print("FAIL: emg_task_cancelled - no task update executed")
        return False
    if not any("insert into public.task_events" in sql for sql in db.executed):
        print("FAIL: emg_task_cancelled - no task event inserted")
        return False
    return True

def test_regular_slot_no_task_update() -> bool:
    """정규 슬롯 → task update 실행 안함"""
    db = FakeDB()
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if any("update public.tasks" in sql for sql in db.executed):
        print("FAIL: regular_slot_no_task_update - task update executed when shouldn't")
        return False
    return True


def main() -> int:
    tests = [
        ("no_slot", test_no_slot),
        ("array_filter", test_array_filter),
        ("delete_runs_when_empty", test_delete_runs_when_empty),
        ("no_delete_runs_when_remaining", test_no_delete_runs_when_remaining),
        ("emg_slot_plan_deleted", test_emg_slot_plan_deleted),
        ("regular_slot_plan_not_deleted", test_regular_slot_plan_not_deleted),
        ("emg_task_cancelled", test_emg_task_cancelled),
        ("regular_slot_no_task_update", test_regular_slot_no_task_update),
    ]

    failed = []
    for name, test in tests:
        if not test():
            failed.append(name)

    if failed:
        print("FAILED TESTS:", ", ".join(failed))
        return 1
    
    print("OK")
    return 0

if __name__ == "__main__":
    sys.exit(main())
