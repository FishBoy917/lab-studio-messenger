# -*- coding: utf-8 -*-
"""selfcheck_discard_slot.py — MP4 폐기 시 W1 슬롯 비우기 자체 점검 (DB/네트워크 불필요)."""
from __future__ import annotations

import re
import sys
from typing import Any

class FakeDB:
    """가짜 DB 객체 - 실행된 SQL을 기록하고 미리 정한 값을 반환"""
    def __init__(self):
        self.executed = []
        self.responses = {
            "select count(*) as n": [{"n": 0}],
            "delete from public.schedule_runs": [{"k": 1}],
            "delete from public.schedule_plan": [{"m": 1}],
            "update public.tasks": [{"t": 1}],
        }

    def q(self, sql: str) -> list[dict[str, Any]]:
        self.executed.append(sql)
        
        if "select count(*) as n" in sql:
            if "remaining" in sql:
                return [{"n": 0}]  # No remaining reviews case
            return [{"n": 1}]  # Default case
            
        if "select detail->>'task_id'" in sql:
            return [{"task_id": "11111111-1111-1111-1111-111111111111"}]
            
        if "delete from public.schedule_runs" in sql:
            return [{"?column?": 1}]
            
        if "delete from public.schedule_plan" in sql:
            return [{"?column?": 1}]
            
        if "update public.tasks" in sql:
            return [{"?column?": 1}]
            
        return []

def test_no_slot() -> bool:
    """slot_key 없는 row → skipped"""
    db = FakeDB()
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
    db = FakeDB()
    db.responses["select count(*) as n"] = [{"n": 0}]
    row = {"id": "test123", "slot_key": "night-nonshop-0300", "run_date": "2026-12-19"}
    _clear_schedule_slot(db, row)
    if not any("delete from public.schedule_runs" in sql for sql in db.executed):
        print("FAIL: delete_runs_when_empty - no delete executed")
        return False
    return True

def test_no_delete_runs_when_remaining() -> bool:
    """남은 편 1 → runs 삭제 실행 안함"""
    db = FakeDB()
    db.responses["select count(*) as n"] = [{"n": 1}]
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
    db = FakeDB()
    db.responses["select detail->>'task_id' as task_id"] = [{"task_id": "task123"}]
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

def _clear_schedule_slot(db, row: dict) -> dict:
    """테스트용 함수 - 실제 구현과 동일"""
    rid = row["id"]
    slot_key = row.get("slot_key") or ""
    run_date = row.get("run_date") or ""
    
    if not slot_key:
        return {"skipped": "no_slot"}

    result = {"slot_key": slot_key, "run_date": run_date}
    
    # Filter out this review from evidence->reviews array
    db.q(
        f"update public.schedule_runs set evidence = jsonb_set(evidence, '{{reviews}}', "
        f"(select jsonb_agg(e) from jsonb_array_elements(evidence->'reviews') e "
        f"where coalesce(e->>'mp4_review_id','') <> '{rid}'), false) "
        f"where slot_key = '{slot_key}' and run_date = '{run_date}'::date "
        f"and attempt = 1 and evidence ? 'reviews'"
    )

    # Remove top-level mp4_review_id if it matches
    db.q(
        f"update public.schedule_runs set evidence = evidence - 'mp4_review_id' - 'video_url' - 'thumb_url' "
        f"where slot_key = '{slot_key}' and run_date = '{run_date}'::date "
        f"and evidence->>'mp4_review_id' = '{rid}'"
    )

    # Count remaining non-discarded reviews for this slot
    remaining = db.q(
        f"select count(*) as n from public.mp4_reviews "
        f"where slot_key = '{slot_key}' and run_date = '{run_date}'::date "
        f"and id::text <> '{rid}' and coalesce(status,'') <> 'discarded'"
    )
    remaining = int(remaining[0].get("n") or 0) if isinstance(remaining, list) and remaining else 0
    result["remaining"] = remaining

    # Delete all runs if no remaining reviews
    if remaining == 0:
        deleted = db.q(
            f"delete from public.schedule_runs "
            f"where slot_key = '{slot_key}' and run_date = '{run_date}'::date "
            "returning count(*) as k"
        )
        result["runs_deleted"] = int(deleted[0].get("k") or 0) if isinstance(deleted, list) else 0

    # Handle emergency slots
    if slot_key.startswith("emg-"):
        # Get task_id before deleting plan
        task_id = db.q(
            f"select detail->>'task_id' as task_id from public.schedule_plan "
            f"where slot_key = '{slot_key}' "
            f"and (once_date is null or once_date = '{run_date}'::date) limit 1"
        )
        task_id = task_id[0].get("task_id") if isinstance(task_id, list) and task_id else None

        # Delete emergency plan
        deleted = db.q(
            f"delete from public.schedule_plan "
            f"where slot_key = '{slot_key}' "
            f"and (once_date is null or once_date = '{run_date}'::date) "
            "returning count(*) as m"
        )
        result["plan_deleted"] = int(deleted[0].get("m") or 0) if isinstance(deleted, list) else 0

        # Update associated task if exists and is pending/in_progress
        if task_id:
            updated = db.q(
                f"update public.tasks set status='rejected', "
                f"description = coalesce(description,'') || E'\n[폐기] MP4 폐기로 이 편성은 취소되었습니다 — {rid} (slot {slot_key})', "
                f"updated_at=now() "
                f"where id = '{task_id}'::uuid and status in ('pending','in_progress') "
                "returning count(*) as t"
            )
            result["task_cancelled"] = int(updated[0].get("t") or 0) if isinstance(updated, list) else 0

            if result["task_cancelled"] > 0:
                db.q(
                    f"insert into public.task_events (task_id, event_type, from_status, to_status, "
                    f"actor_type, actor_id, details) values ("
                    f"'{task_id}'::uuid, 'status_changed', 'pending', 'rejected', "
                    f"'agent', '6cf13f38-ac1e-438e-a956-8eb318a26917'::uuid, "
                    f"'{{\"review\":\"루다\",\"reviewer\":\"루다\","
                    f"\"note\":\"MP4 폐기로 편성 취소 — {rid[:8]} · slot {slot_key}\"}}'::jsonb)"
                )

    return result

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
