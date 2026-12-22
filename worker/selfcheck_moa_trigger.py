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
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_moa_trigger as M  # noqa: E402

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

def _tmp_state():
    return Path(tempfile.mkdtemp()) / "moa_trigger_state.json"

def _future_slot(minutes=60, slot_key="emg-20261222-1730"):
    t = datetime.now(M.KST) + timedelta(minutes=minutes)
    return {"slot_key": slot_key, "title": "테스트",
            "start_min": t.hour * 60 + t.minute,
            "detail": {"emergency": True, "channel": "comma", "topic": "주제", "channel_name": "쉼표의자리"}}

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
    future_slot = _future_slot(60)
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
    db = FakeDB([_future_slot(60)])
    state = {}
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value=state), \
         patch.object(M, '_state_path', return_value=_tmp_state()):
        result = M.process_once(db, dry=True)
        check("baseline first call", result.get("baseline") is True and result.get("skipped") == 1,
              str(result)[:200])

def test_new_emg_registration():
    """7. 신규 emg 등록 검증"""
    db = FakeDB([_future_slot(60, "emg-test-1")])
    state = {"baseline_done": True}
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value=state), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'notion_list_rows', return_value=[]), \
         patch.object(M, 'notion_append_row', return_value="blk1") as mock_append, \
         patch.object(M, 'github_get_queue', return_value="1"), \
         patch.object(M, 'github_put_queue'):
        result = M.process_once(db, dry=False)
        seen_entry = (state.get("seen") or {}).get("emg:emg-test-1") or {}
        check("new emg registration", mock_append.called and result.get("new") == ["emg:emg-test-1"]
              and seen_entry.get("state") == "sent"
              and any("schedule_plan" in s for s in db.sqls),
              str(result)[:200])

def test_queue_push_logic():
    """8. queue push/pull 로직 검증"""
    st = {"baseline_done": True, "pending_push": True, "queue_owner": False,
          "seen": {"emg:keep": {"state": "sent", "notified": True}}}
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', side_effect=[dict(st), dict(st)]), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'github_get_queue', side_effect=["0", "1"]), \
         patch.object(M, 'github_put_queue') as mock_put:
        # First call should push to "1"
        M.process_once(FakeDB(), dry=False)
        # Second call should not push
        M.process_once(FakeDB(), dry=False)
        check("queue push when 0", bool(mock_put.call_args_list) and mock_put.call_args_list[0][0][0] == "1")
        check("queue no push when 1", mock_put.call_count == 1, f"calls={mock_put.call_count}")

def test_completion_with_url():
    """9. 완료 처리(URL 있음) 검증"""
    db = FakeDB()
    row = {"id": "b1", "cells": ["TASK-001", "Title", "완료", "", "moa-trigger:emg:x1", "https://example.com"]}
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value={"baseline_done": True, "queue_owner": True, "seen": {
             "emg:x1": {"state": "sent", "task_no": "TASK-001", "title": "테스트", "block_id": "b1"}
         }}), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'notion_list_rows', return_value=[row]), \
         patch.object(M, 'notion_page_summary', return_value="결과 요약"), \
         patch.object(M, 'insert_reply') as mock_reply, \
         patch.object(M, 'github_put_queue') as mock_put:
        result = M.process_once(db, dry=False)
        check("completion with url", 
              result.get("completed") == ["emg:x1"] and 
              mock_reply.called and 
              mock_put.called,
              str(result)[:200])

def test_completion_without_url():
    """10. 완료 처리(URL 없음) 검증"""
    db = FakeDB()
    row = {"id": "b1", "cells": ["TASK-001", "Title", "완료", "", "moa-trigger:emg:x1", ""]}
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value={"baseline_done": True, "seen": {
             "emg:x1": {"state": "sent", "task_no": "TASK-001", "title": "테스트", "block_id": "b1"}
         }}), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'notion_list_rows', return_value=[row]), \
         patch.object(M, 'insert_reply') as mock_reply, \
         patch.object(M, 'github_put_queue'):
        result = M.process_once(db, dry=False)
        check("completion without url", 
              result.get("completed") == ["emg:x1"] and 
              mock_reply.called and
              "(결과 링크 없음)" in mock_reply.call_args[0][2],
              str(result)[:200])

def test_timeout_handling():
    """11. 타임아웃 처리 검증"""
    db = FakeDB()
    old_time = (datetime.now(M.KST) - timedelta(minutes=91)).isoformat()
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value={"baseline_done": True, "queue_owner": True, "seen": {
             "emg:x1": {"state": "sent", "sent_at": old_time, "task_no": "TASK-001", "title": "테스트", "block_id": "b1"}
         }}), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'notion_list_rows', return_value=[]), \
         patch.object(M, 'insert_reply') as mock_reply, \
         patch.object(M, 'github_put_queue') as mock_put:
        result = M.process_once(db, dry=False)
        check("timeout handling", 
              result.get("timeouts") == ["emg:x1"] and 
              mock_reply.called and 
              mock_put.called,
              str(result)[:200])

def test_duplicate_task_number():
    """12. 중복 번호 처리 검증"""
    db = FakeDB([_future_slot(60, "emg-dup-1")])
    dup_rows = [{"id": "a", "cells": ["TASK-001", "", "", "", "", ""]},
                {"id": "b", "cells": ["TASK-001", "", "", "", "", ""]}]
    with patch.dict(os.environ, {"NOTION_TOKEN": "test-token"}), \
         patch.object(M, '_load_state', return_value={"baseline_done": True}), \
         patch.object(M, '_state_path', return_value=_tmp_state()), \
         patch.object(M, 'notion_list_rows', side_effect=[[], dup_rows, []]), \
         patch.object(M, 'notion_append_row', return_value="block123"), \
         patch.object(M, 'notion_update_row') as mock_update, \
         patch.object(M, 'github_get_queue', return_value="1"), \
         patch.object(M, 'github_put_queue'):
        result = M.process_once(db, dry=False)
        check("duplicate task number", mock_update.called, str(result)[:200])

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

def test_hyperlink_url_extraction():
    """16. 노션 링크 셀(hyperlinked rich_text)에서 URL 추출 확인 — href·text.link.url"""
    href = "https://app.notion.com/p/43e670c13c75818c8cf4ef4618647bb6"
    linked = [{"type": "text", "plain_text": "결과 페이지", "href": href,
               "text": {"content": "결과 페이지", "link": {"url": href}}}]
    plain = [{"type": "text", "plain_text": "제목"}]
    block = {"id": "row1", "type": "table_row", "table_row": {"cells": [
        plain, plain, [{"plain_text": "완료"}], plain, plain, linked]}}
    with patch.object(M, '_notion_call', return_value={"results": [block], "has_more": False}):
        rows = M.notion_list_rows()
    cell_text = rows[0]["cells"][5] if rows else ""
    check("hyperlink href url", M._extract_url(cell_text) == href, cell_text[:120])
    linked2 = [{"plain_text": "결과", "text": {"content": "결과", "link": {"url": href}}}]
    check("hyperlink text.link url", M._extract_url(M._rich_plain_linked(linked2)) == href)
    check("hyperlink dict cell", M._extract_url(M._row_str_cell({"rich_text": linked})) == href)
    check("hyperlink no duplicate", M._rich_plain_linked([{"plain_text": href, "href": href}]) == href)

def test_review_evidence():
    """17. [MUSE_REVIEW] 본문에 커밋 stat·diff·검증 요약 첨부 (git 실패해도 원문 유지)"""
    def fake_git(args, timeout=5):
        s = " ".join(str(a) for a in args)
        if "rev-parse" in s:
            return "abcdef1234567890" if "abcdef1" in s else "HEAD"
        if "--stat" in s:
            return " worker/x.py | 4 ++--\n 1 file changed, 2 insertions(+), 2 deletions(-)"
        if "show" in s and "-s" in s:
            return "abcdef1 테스트 커밋"
        if "show" in s:
            return "diff --git a/worker/x.py b/worker/x.py\n+print('hello')"
        return ""
    desc = "[MUSE_REVIEW]\n1. abcdef1: 변경 확인\n검증: py_compile OK · SELFCHECK OK 18/18"
    with patch.object(M, '_git', side_effect=fake_git):
        block = M._review_evidence(desc)
        diff_only = M._review_diff_block(desc)
    check("review evidence has stat+diff",
          "[코드 근거" in block and "abcdef1" in block and "print('hello')" in block, block[:200])
    check("review evidence has verify", "SELFCHECK OK 18/18" in block)
    check("review evidence length cap", len(diff_only) <= 1500, f"len={len(diff_only)}")
    row = {"id": "t1", "title": "[MUSE_REVIEW] 점검", "description": desc}
    with patch.object(M, '_git', side_effect=fake_git):
        payload = M._review_payload(row, datetime.now(M.KST))
    check("review payload attached",
          payload is not None and "[코드 근거" in payload["instruction"] and "원 태스크" in payload["instruction"])
    with patch.object(M, '_git', side_effect=RuntimeError("no git")):
        payload2 = M._review_payload(row, datetime.now(M.KST))
    check("review payload survives git fail",
          payload2 is not None and "abcdef1" in payload2["instruction"] and "[코드 근거" not in payload2["instruction"])

def test_sourcing_raw_material():
    """18. [SOURCING_TASK] 실측 원자료 첨부(DB 조회·미수집 표기·설명 원자료 유지)"""
    desc = ('[소싱 보완] 쉼표의자리\n[SOURCING_TASK] '
            '{"channel": "comma", "need": 1, "slugs": [], "source": "pre-source-2100"}')
    row_db = [{
        "slug": "comma-test-1", "channel": "comma", "title": "테스트 상품",
        "price": 15900, "cost": 8200, "shipping_fee": 0, "shipping_days": "2~3일",
        "origin": "중국", "specs": ["스펙A", "확인 필요", "스펙C"],
        "images": ["hub-img/a.jpg", "hub-img/b.jpg"], "detail_status": "full", "active": True,
        "updated_at": "2026-12-22 19:00:00",
    }]
    fdb = FakeDB(row_db)
    payload = M._src_payload({"id": "s1", "title": "[소싱 보완] 쉼표의자리", "description": desc},
                             datetime.now(M.KST), fdb)
    ins = payload["instruction"] if payload else ""
    check("sourcing raw section",
          "[실측 원자료" in ins and "테스트 상품" in ins and "원가 8,200원" in ins, ins[:300])
    check("sourcing raw image url",
          "https://fishboy917.github.io/lab-studio-messenger/hub-img/a.jpg" in ins)
    check("sourcing raw no placeholder", "확인 필요" not in ins)
    check("sourcing single criteria — 판매 가능성만",
          "고정 카테고리 제한 없음" in ins and "실제 판매 가능 여부" in ins and "재검사하지 마세요" in ins,
          ins[:300])
    check("sourcing criteria keeps no-guess rule",
          "실측 원자료에 없는 가격·원가·배송비·원산지·이미지는 지어내지 말고" in ins)
    check("sourcing db active filter",
          bool(fdb.sqls) and "and active = true" in fdb.sqls[0], (fdb.sqls or [""])[0][:240])
    big_rows = [{"slug": f"comma-big-{i}", "channel": "comma", "title": f"상품 {i}",
                 "price": 15900, "cost": 8200, "shipping_fee": 0, "shipping_days": "2~3일",
                 "origin": "중국", "specs": [("스펙" + str(i)) * 40 for _ in range(6)],
                 "images": [f"hub-img/{i}-{j}.jpg" for j in range(4)],
                 "detail_status": "full", "active": True, "updated_at": "2026-12-22 19:00:00"}
                for i in range(6)]
    with patch.dict(os.environ, {"MOA_TRIGGER_SOURCING_RAW_MAX": ""}):
        raw = M._sourcing_raw_block(desc, "", FakeDB(big_rows))
    check("sourcing raw default cap 6000", 2200 < len(raw) <= 6000, f"len={len(raw)}")
    with patch.object(M, '_local_sourcing_rows', return_value=[]):
        empty = M._src_payload({"id": "s2", "title": "[소싱 보완] 쉼표 직구템", "description": desc},
                               datetime.now(M.KST), FakeDB([]))
    check("sourcing raw missing note",
          "아직 집 서버 실측 수집 전 — 수집 완료 후 재의뢰 필요" in (empty or {}).get("instruction", ""))
    desc_raw = desc + '\n{"price": 1000, "cost": 500, "origin": "한국"}'
    with patch.object(M, '_sourcing_db_rows') as mock_q:
        p3 = M._src_payload({"id": "s3", "title": "x", "description": desc_raw},
                            datetime.now(M.KST), FakeDB([]))
    check("sourcing desc raw kept",
          "그대로 사용" in p3["instruction"] and '"price": 1000' in p3["instruction"] and not mock_q.called)

def test_cabinet_mode_gate():
    """19. CABINET_MODE 가드 — _on_sourcing/_on_review · process_once([SOURCING_TASK] 차단, [MUSE_REVIEW] 유지)"""
    old = os.environ.pop("CABINET_MODE", None)
    try:
        check("cabinet_mode unset → _on_sourcing True", M._on_sourcing() is True)
        check("cabinet_mode unset → _on_review True", M._on_review() is True)
        with patch.dict(os.environ, {"CABINET_MODE": "1"}):
            check("CABINET_MODE=1 → _on_sourcing False", M._on_sourcing() is False)
            check("CABINET_MODE=1 → _on_review True", M._on_review() is True)
        with patch.dict(os.environ, {"CABINET_MODE": "0"}):
            check("CABINET_MODE=0 → _on_sourcing True", M._on_sourcing() is True)
    finally:
        if old is not None:
            os.environ["CABINET_MODE"] = old

    src_row = {"id": "s1", "title": "[소싱 보완] 쉼표의자리", "description": "[SOURCING_TASK] {}"}
    review_row = {"id": "r1", "title": "[MUSE_REVIEW] 점검", "description": "x"}
    src_payload = {"key": "sourcing:s1", "kind": "sourcing", "title": "t1",
                   "deadline": "2026-12-23 03:00", "instruction": "x"}
    review_payload = {"key": "review:r1", "kind": "review", "title": "t2",
                      "deadline": "2026-12-23 03:00", "instruction": "y"}

    def _run_once(env):
        with patch.dict(os.environ, env), \
             patch.object(M, "fetch_emergency_slots", return_value=[]), \
             patch.object(M, "fetch_sourcing_tasks", return_value=[src_row]), \
             patch.object(M, "fetch_review_tasks", return_value=[review_row]), \
             patch.object(M, "_src_payload", return_value=src_payload), \
             patch.object(M, "_review_payload", return_value=review_payload), \
             patch.object(M, "_load_state", return_value={"baseline_done": True}), \
             patch.object(M, "_state_path", return_value=_tmp_state()), \
             patch.object(M, "notion_list_rows", return_value=[]), \
             patch.object(M, "github_get_queue", return_value="1"), \
             patch.object(M, "github_put_queue"):
            return M.process_once(FakeDB(), dry=True)

    r1 = _run_once({"CABINET_MODE": "1", "NOTION_TOKEN": "test-token"})
    r2 = _run_once({"NOTION_TOKEN": "test-token"})
    check("CABINET_MODE=1 process_once → review만 검출",
          r1.get("detected") == ["review:r1"], str(r1.get("detected")))
    check("CABINET_MODE 미설정 process_once → 둘 다 검출",
          r2.get("detected") == ["sourcing:s1", "review:r1"], str(r2.get("detected")))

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
        test_hyperlink_url_extraction,
        test_review_evidence,
        test_sourcing_raw_material,
        test_cabinet_mode_gate,
    ]

    for test in tests:
        try:
            test()
        except Exception as e:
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
