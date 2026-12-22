# -*- coding: utf-8 -*-
"""selfcheck_moa_trigger.py — 모아 트리거(mw_moa_trigger.py) 자체 점검 스크립트.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_moa_trigger as M  # noqa: E402

fails = []
passed = 0

def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))

class FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.sqls = []
    
    def q(self, sql):
        self.sqls.append(sql)
        return self.rows

def test_allocate_task_no():
    """1. allocate_task_no 번호 할당 검증"""
    rows = [{"cells": ["TASK-052", "", "", "", "", ""]},
            {"cells": ["TASK-054", "", "", "", "", ""]}]
    check("allocate_task_no basic", M.allocate_task_no(rows) == 55)
    check("allocate_task_no reserved", M.allocate_task_no(rows, ["TASK-055"]) == 56)

def test_find_row_by_key():
    """2. find_row_by_key 검증"""
    rows = [
        {"cells": ["TASK-001", "Title", "", "", "Instruction without key", ""]},
        {"cells": ["TASK-002", "Title", "", "", "Instruction with moa-trigger:emg:emg-20261222-1730", ""]}
    ]
    found = M.find_row_by_key(rows, "emg:emg-20261222-1730")
    check("find_row_by_key found", found == rows[1])
    check("find_row_by_key not found", M.find_row_by_key(rows, "nonexistent") is None)

def test_emg_payload():
    """3. _emg_payload 검증"""
    now = datetime.now(M.KST)
    future_slot = {"slot_key": "emg-20261222-1730", "title": "테스트", 
                   "start_min": (now + timedelta(hours=1)).hour * 60 + (now + timedelta(hours=1)).minute,
                   "detail": {"emergency": True, "channel": "comma", "topic": "주제"}}
    past_slot = {"slot_key": "emg-20261222-1000", "title": "테스트", 
                 "start_min": (now - timedelta(hours=1)).hour * 60 + (now - timedelta(hours=1)).minute,
                 "detail": {"emergency": True}}
    sourced_slot = {"slot_key": "emg-20261222-1100", "title": "테스트", 
                    "start_min": (now + timedelta(hours=1)).hour * 60 + (now + timedelta(hours=1)).minute,
                    "detail": {"emergency": True, "sourced_at": "2026-12-22T10:00:00+09:00"}}
    
    # Valid emergency slot
    payload = M._emg_payload(future_slot, now, 90)
    check("_emg_payload valid", payload is not None and "자동 키" in payload["instruction"])
    
    # Past slot
    check("_emg_payload past slot", M._emg_payload(past_slot, now, 30) is None)
    
    # Already sourced
    check("_emg_payload sourced", M._emg_payload(sourced_slot, now, 90) is None)

def test_cells_payload():
    """4. _cells_payload 검증"""
    long_text = "a" * 2100
    cells = M._cells_payload(["TASK-001", "Title", "Status", "Deadline", long_text, ""])
    check("_cells_payload 6 cells", len(cells) == 6)
    check("_cells_payload long text split", len(cells[4]) == 2 and all(len(item["text"]["content"]) <= 2000 for item in cells[4]))

def test_disabled_without_token():
    """5. NOTION_TOKEN 미설정 시 disabled 확인"""
    with patch.dict('os.environ', {'NOTION_TOKEN': ''}):
        db = FakeDB()
        result = M.process_once(db, dry=True)
        check("disabled without token", result.get("disabled") is True and "actions" not in result)

def test_baseline_skipping():
    """6. baseline 첫 호출 시 skipped 확인"""
    db = FakeDB([{"slot_key": "emg-20261222-1730", "title": "테스트", "start_min": 1050, 
                  "detail": {"emergency": True}}])
    with patch.object(M, '_load_state', return_value={}):
        result = M.process_once(db, dry=True)
        check("baseline first call", result.get("baseline") is True and result.get("skipped") == 1)

def test_new_emg_registration():
    """7. 신규 emg 등록 검증"""
    db = FakeDB([{"slot_key": "emg-20261222-1730", "title": "테스트", "start_min": 1050, 
                  "detail": {"emergency": True}}])
    with patch.object(M, '_load_state', return_value={"baseline_done": True}), \
         patch.object(M, 'notion_list_rows', return_value=[]), \
         patch.object(M, 'notion_append_row', return_value="block123") as mock_append:
        result = M.process_once(db, dry=True)
        check("new emg registration", mock_append.called and result.get("new") == ["emg:emg-20261222-1730"])

def test_queue_push_logic():
    """8. queue push/pull 로직 검증"""
    with patch.object(M, 'github_get_queue', side_effect=["0", "1"]), \
         patch.object(M, 'github_put_queue') as mock_put:
        # First call should push to "1"
        M.process_once(FakeDB(), dry=True)
        # Second call should not push
        M.process_once(FakeDB(), dry=True)
        check("queue push when 0", mock_put.call_args_list[0][0][0] == "1")
        check("queue no push when 1", mock_put.call_count == 1)

def test_completion_with_url():
    """9. 완료 처리(URL 있음) 검증"""
    db = FakeDB()
    with patch.object(M, '_load_state', return_value={"baseline_done": True, "seen": {
        "emg:emg-20261222-1730": {"state": "sent", "task_no": "TASK-001", "title": "테스트"}
    }}), \
         patch.object(M, 'notion_list_rows', return_value=[
             {"cells": ["TASK-001", "Title", "완료", "", "", "https://example.com"]}
         ]), \
         patch.object(M, 'insert_reply') as mock_reply, \
         patch.object(M, 'github_put_queue') as mock_put:
        result = M.process_once(db, dry=True)
        check("completion with url", 
              result.get("completed") == ["emg:emg-20261222-1730"] and 
              mock_reply.called and 
              mock_put.called)

def test_completion_without_url():
    """10. 완료 처리(URL 없음) 검증"""
    db = FakeDB()
    with patch.object(M, '_load_state', return_value={"baseline_done": True, "seen": {
        "emg:emg-20261222-1730": {"state": "sent", "task_no": "TASK-001", "title": "테스트"}
    }}), \
         patch.object(M, 'notion_list_rows', return_value=[
             {"cells": ["TASK-001", "Title", "완료", "", "", ""]}
         ]), \
         patch.object(M, 'insert_reply') as mock_reply:
        result = M.process_once(db, dry=True)
        check("completion without url", 
              result.get("completed") == ["emg:emg-20261222-1730"] and 
              "(결과 링크 없음)" in mock_reply.call_args[0][1])

def test_timeout_handling():
    """11. 타임아웃 처리 검증"""
    db = FakeDB()
    old_time = (datetime.now(M.KST) - timedelta(minutes=91)).isoformat()
    with patch.object(M, '_load_state', return_value={"baseline_done": True, "seen": {
        "emg:emg-20261222-1730": {"state": "sent", "sent_at": old_time, "task_no": "TASK-001", "title": "테스트"}
    }}), \
         patch.object(M, 'notion_list_rows', return_value=[]), \
         patch.object(M, 'insert_reply') as mock_reply, \
         patch.object(M, 'github_put_queue') as mock_put:
        result = M.process_once(db, dry=True)
        check("timeout handling", 
              result.get("timeouts") == ["emg:emg-20261222-1730"] and 
              mock_reply.called and 
              mock_put.called)

def test_duplicate_task_number():
    """12. 중복 번호 처리 검증"""
    db = FakeDB()
    with patch.object(M, '_load_state', return_value={"baseline_done": True}), \
         patch.object(M, 'notion_list_rows', side_effect=[
             [],
             [{"cells": ["TASK-001", "", "", "", "", ""]}, {"cells": ["TASK-001", "", "", "", "", ""]}]
         ]), \
         patch.object(M, 'notion_append_row', return_value="block123"), \
         patch.object(M, 'notion_update_row') as mock_update:
        M.process_once(db, dry=True)
        check("duplicate task number", mock_update.called)

def test_queue_owner_logic():
    """13. queue_owner False 시 PUT '0' 없음 검증"""
    db = FakeDB()
    with patch.object(M, '_load_state', return_value={"baseline_done": True, "queue_owner": False}), \
         patch.object(M, 'github_put_queue') as mock_put:
        M.process_once(db, dry=True)
        check("queue_owner False no put", not mock_put.called)

def test_next_backoff():
    """14. next_backoff 로직 검증"""
    check("next_backoff 0→30", M.next_backoff(0) == 30)
    check("next_backoff 30→60", M.next_backoff(30) == 60)
    check("next_backoff 120→240", M.next_backoff(120) == 240)
    check("next_backoff 300→300", M.next_backoff(300) == 300)
    check("next_backoff with retry_after", M.next_backoff(30, 90) == 90)

def test_page_id_from_url():
    """15. page_id_from_url 검증"""
    url = "https://app.notion.com/p/432670c13c7581dd9c9cde059eafcbd8"
    check("page_id_from_url", M.page_id_from_url(url) == "432670c1-3c75-81dd-9c9c-de059eafcbd8")

def main():
    tests = [
        test_allocate_task_no,
        test_find_row_by_key,
        test_emg_payload,
        test_cells_payload,
        test_disabled_without_token,
        test_baseline_skipping,
        test_new_emg_registration,
        test_queue_push_logic,
        test_completion_with_url,
        test_completion_without_url,
        test_timeout_handling,
        test_duplicate_task_number,
        test_queue_owner_logic,
        test_next_backoff,
        test_page_id_from_url,
    ]

    for test in tests:
        try:
            test()
        except Exception as e:
            check(f"{test.__doc__}", False, f"{type(e).__name__}: {e}")

    if fails:
        print(f"FAIL ({len(fails)}건, 통과 {passed}/15)")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/15")
    sys.exit(0)

if __name__ == "__main__":
    main()
