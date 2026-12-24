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

def test_evict_recall_20min():
    """25. 20분 경과 → 댓글 1회 + 큐 0일 때만 1 푸시(1이면 no-op) · recalled=true"""
    now = datetime(2026, 12, 23, 13, 0, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now, sent_min=25, deadline_min=35)}}
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "_notion_comment") as mock_comment, \
         patch.object(M, "github_get_queue", return_value="0"), \
         patch.object(M, "github_put_queue") as mock_put, \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(EvictDB(), now=now, dry=False)
        e = state["seen"]["evict:ev1"]
        check("evict: recall comment once", mock_comment.call_count == 1
              and mock_comment.call_args[0][0] == "b-ev1" and "리마인드" in mock_comment.call_args[0][1])
        check("evict: recall queue push 0→1", mock_put.call_count == 1 and mock_put.call_args[0][0] == "1")
        check("evict: recalled flag", e.get("recalled") is True and res.get("evict_recalled") == ["evict:ev1"])
        M.process_once(EvictDB(), now=now + timedelta(minutes=1), dry=False)
        check("evict: recall no duplicate", mock_comment.call_count == 1 and mock_reply.call_count == 0)
    state2 = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now, sent_min=25, deadline_min=35)}}
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state2), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "_notion_comment") as mock_comment2, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue") as mock_put2, \
         patch.object(M, "insert_reply"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        M.process_once(EvictDB(), now=now, dry=False)
        check("evict: recall queue already 1 → no put", mock_put2.call_count == 0
              and state2["seen"]["evict:ev1"].get("recalled") is True and mock_comment2.call_count == 1)


def test_evict_timeout_60():
    """26. 60분 경과 → timeout · 알림 1회 · 새 버전 0 · 지시문·마감 칸에 deadline_at 명시"""
    now = datetime(2026, 12, 23, 13, 40, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now, sent_min=65, deadline_min=-5, recalled=True)}}
    db = EvictDB(task_desc=_evict_desc())
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(G, "apply_muse_result") as mock_apply, \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(db, now=now, dry=False)
        e = state["seen"]["evict:ev1"]
        check("evict: timeout state", e.get("state") == "timeout" and e.get("verdict") == "timeout"
              and res.get("evict_timeout") == ["evict:ev1"] and res.get("timeouts") == ["evict:ev1"], str(e)[:200])
        check("evict: timeout reply once", mock_reply.call_count == 1 and "지연" in mock_reply.call_args[0][2])
        check("evict: timeout evidence", any('"verdict": "timeout"' in s for s in db.sqls))
        check("evict: timeout no version", not mock_apply.called)
    cand = M._evict_payload(_evict_task_row("ev1"), datetime(2026, 12, 23, 12, 35, tzinfo=M.KST))
    check("evict: deadline in cell+instruction", "마감 13:35 KST" in cand["deadline"]
          and "[마감] 2026-12-23 13:35 KST" in cand["instruction"], str(cand["deadline"]))


def test_evict_late_reply():
    """27. 타임아웃 뒤 완료 → late_reply 기록만(새 버전 0 · 알림 0)"""
    now = datetime(2026, 12, 23, 14, 0, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(
        now=now, sent_min=85, deadline_min=-25, state="timeout", notified=True, recalled=True)}}
    db = EvictDB(task_desc=_evict_desc())
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[_evict_done_row()]), \
         patch.object(G, "apply_muse_result") as mock_apply, \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(db, now=now, dry=False)
        e = state["seen"]["evict:ev1"]
        check("evict: late recorded", e.get("late_recorded") is True and res.get("evict_late") == ["evict:ev1"],
              str(res)[:200])
        check("evict: late evidence patch", any("schedule_runs" in s and "evict_muse" in s and "'late'" in s
                                                for s in db.sqls))
        check("evict: late no version no reply", not mock_apply.called and mock_reply.call_count == 0)
        res2 = M.process_once(db, now=now + timedelta(minutes=1), dry=False)
        check("evict: late recorded once", res2.get("evict_late") == [])


def test_evict_sweep_undetected():
    """28. 180분 초과 미감지 → sweep_evict_undetected 1회 정리(completed undetected_expired + 알림 1회)"""
    now = datetime(2026, 12, 23, 13, 0, tzinfo=M.KST)
    db = EvictDB()
    db.evict_pending = [{"id": "ev-old", "title": "[퇴출 평가] 2026-12-23 — D+3 퇴출 1편 (가끔,상추)",
                         "description": _evict_desc(), "status": "pending", "created_at": "2026-12-23T09:00:00+09:00"}]
    with patch.object(M, "insert_reply") as mock_reply:
        swept = M.sweep_evict_undetected(db, now)
    check("evict: sweep completes", swept == ["ev-old"]
          and any("update public.tasks set status = 'completed'" in s for s in db.sqls)
          and any("undetected_expired" in s for s in db.sqls), str(swept))
    check("evict: sweep notifies once", mock_reply.call_count == 1 and "미감지" in mock_reply.call_args[0][2])
    db2 = EvictDB()
    db2.evict_pending = [{"id": "ev-new", "title": "t", "description": _evict_desc(), "status": "pending",
                          "created_at": "2026-12-23T11:00:00+09:00"}]
    with patch.object(M, "insert_reply") as mr2:
        check("evict: sweep skips fresh", M.sweep_evict_undetected(db2, now) == [] and mr2.call_count == 0)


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

# ---------------------------------------------------------------- 2026-12-23: kind=evict(퇴출 영상 뮤즈 평가) 케이스
import mw_channel_guidance as G  # noqa: E402

_EVICT_ON = {"NOTION_TOKEN": "test-token", "EVICT_FEEDBACK_ENABLED": "1"}
_EVICT_OK_TEXT = ("```json\n" + json.dumps({
    "task_id": "evict-2026-12-23", "run_date": "2026-12-23",
    "channels": {"gakkeum": {
        "diagnosis": [{"video_id": "IICfjoV94vQ", "diagnosis": "진단"}],
        "guidance": [{"scope": "script",
                      "action": "겨울 실내 수경재배 대본은 첫 장면에서 성장이 멈춘 이유를 온도 숫자로 먼저 말하세요.",
                      "why_new": "이유", "evidence": "근거", "video_id": "IICfjoV94vQ"}],
        "edit": [], "already_applied_skipped": []}}}, ensure_ascii=False) + "\n```\n자유 설명")


def _evict_desc(run_date="2026-12-23"):
    payload = {"run_date": run_date,
               "evicted": [{"video_id": "IICfjoV94vQ", "channel": "gakkeum", "channel_name": "가끔,상추",
                            "title": "테스트 영상", "views": 152, "duration_sec": 20,
                            "published": "2026-12-19 19:52", "d3": "2026-12-22", "evicted_ok": True,
                            "joined": {}, "diagnosis": {"moa": "원인", "mark": ""}}],
               "candidates": ["후보 액션"], "active_guidance": {"gakkeum": {"version": 0, "items": []}}}
    return "[MUSE_EVICT] " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _evict_task_row(task_id="ev1", created_at="2026-12-23T09:00:00+09:00"):
    return {"id": task_id, "title": "[퇴출 평가] 2026-12-23 — D+3 퇴출 1편 (가끔,상추)",
            "description": _evict_desc(), "status": "pending", "created_at": created_at}


def _evict_entry(now, sent_min=5, deadline_min=55, **kw):
    entry = {"kind": "evict", "key": "evict:ev1", "slot_key": "", "task_no": "TASK-200", "block_id": "b-ev1",
             "title": "[뮤즈 퇴출 평가] 2026-12-23 — 가끔,상추 1편", "state": "sent",
             "sent_at": (now - timedelta(minutes=sent_min)).isoformat(timespec="seconds"),
             "deadline_at": (now + timedelta(minutes=deadline_min)).isoformat(timespec="seconds"),
             "notified": False, "recalled": False, "evict_fail": 0, "apply_fail": 0,
             "task_id": "ev1", "run_date": "2026-12-23"}
    entry.update(kw)
    return entry


def _evict_done_row():
    return {"id": "b-ev1", "cells": ["TASK-200", "[뮤즈 퇴출 평가] 2026-12-23 — 가끔,상추 1편", "완료", "",
                                    "moa-trigger:evict:ev1",
                                    "https://app.notion.com/p/43f670c13c7581a4b426e66f38fce711"]}


class EvictDB:
    """evict 흐름 라우팅 가짜 DB."""

    def __init__(self, task_desc="", task_id="ev1"):
        self.sqls = []
        self.task_desc = task_desc
        self.task_id = task_id
        self.evict_pending = []

    def q(self, sql):
        self.sqls.append(sql)
        if "description from public.tasks where id" in sql:
            return [{"description": self.task_desc}]
        if "from public.tasks" in sql and "[MUSE_EVICT]" in sql:
            return list(self.evict_pending)
        return []


def _evict_patches(row=None, table_rows=None, ready=None, **extra):
    """evict 테스트 공통 patch 묶음(Return list of patchers)."""
    ctx = None

    class Ctx:
        pass
    ctx = Ctx()
    ctx.row = row if row is not None else _evict_done_row()
    ctx.table_rows = table_rows if table_rows is not None else []
    ctx.ready = ready or {}
    return ctx


def test_evict_registration():
    """20. [MUSE_EVICT] 후보 1건 → 노션 행 1개 + seen 엔트리(kind evict · deadline_at=sent_at+60분)"""
    now = datetime(2026, 12, 23, 12, 35, tzinfo=M.KST)
    state = {"baseline_done": True}
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[_evict_task_row("ev1")]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "notion_append_row", return_value="blk-ev1") as mock_append, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(EvictDB(), now=now, dry=False)
        entry = (state.get("seen") or {}).get("evict:ev1") or {}
        cells = mock_append.call_args[0][0] if mock_append.called else []
        check("evict: register row", mock_append.called and res.get("new") == ["evict:ev1"], str(res)[:200])
        check("evict: entry kind/deadline", entry.get("kind") == "evict"
              and entry.get("deadline_at") == (now + timedelta(minutes=60)).isoformat(timespec="seconds")
              and entry.get("sent_at") == now.isoformat(timespec="seconds")
              and entry.get("run_date") == "2026-12-23" and entry.get("recalled") is False
              and entry.get("evict_fail") == 0 and entry.get("apply_fail") == 0, str(entry)[:200])
        check("evict: deadline cell", len(cells) == 6 and "마감 13:35 KST" in cells[3], str(cells[3])[:80] if cells else "")
        ins = cells[4] if len(cells) > 4 else ""
        check("evict: instruction", "[마감] 2026-12-23 13:35 KST" in ins
              and "[평가 대상 — D+3 자동 퇴출" in ins and "evict-2026-12-23" in ins
              and "moa-trigger:evict:ev1" in ins and "```json" in ins, ins[:200])


def test_evict_reuse_row():
    """21. 같은 행 재스캔 · 재시작 상태 재구성 → moa-trigger:evict:<task_id> 기존 행 재사용(새 행 0)"""
    now = datetime(2026, 12, 23, 12, 40, tzinfo=M.KST)
    existing = {"id": "blk-old", "cells": ["TASK-198", "[뮤즈 퇴출 평가] 2026-12-23 — 가끔,상추 1편", "대기", "",
                                            "... moa-trigger:evict:ev1 ...", ""]}
    state = {"baseline_done": True}
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[_evict_task_row("ev1")]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[existing]), \
         patch.object(M, "notion_append_row") as mock_append, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(EvictDB(), now=now, dry=False)
        entry = state["seen"]["evict:ev1"]
        check("evict: reuse existing row", not mock_append.called and entry.get("task_no") == "TASK-198"
              and entry.get("block_id") == "blk-old" and entry.get("reused") is True
              and res.get("new") == ["evict:ev1"], str(res)[:200])
        # 같은 행 재스캔 → 새 행 0(key 이미 seen)
        res2 = M.process_once(EvictDB(), now=now + timedelta(seconds=30), dry=False)
        check("evict: rescan no new row", not mock_append.called and res2.get("new") == [], str(res2)[:160])


def test_evict_completion():
    """22. 상태=완료 + 결과 링크 → 본문 전체(20,000자) 읽기 → JSON → apply_muse_result(evicted) → 완료·알림·evidence"""
    now = datetime(2026, 12, 23, 13, 0, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now)}}
    applied_ret = {"channels": {"gakkeum": {"version": 1, "applied": 1, "dropped": 0, "edit": 0}}, "no_change": [],
                   "dropped": [], "edit_candidates": [{"channel": "gakkeum", "action": "전환 1초 단축"}],
                   "muse_diagnosis": [{"channel": "gakkeum", "video_id": "IICfjoV94vQ", "diagnosis": "진단"}]}
    db = EvictDB(task_desc=_evict_desc())
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[_evict_done_row()]), \
         patch.object(M, "notion_page_summary", return_value=_EVICT_OK_TEXT) as mock_sum, \
         patch.object(G, "apply_muse_result", return_value=applied_ret) as mock_apply, \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        res = M.process_once(db, now=now, dry=False)
        entry = state["seen"]["evict:ev1"]
        check("evict: page read full 20000", mock_sum.called and mock_sum.call_args.kwargs.get("limit") == 20000,
              str(mock_sum.call_args)[:120])
        check("evict: apply called with evicted", mock_apply.called
              and len(mock_apply.call_args.kwargs.get("evicted") or []) == 1
              and mock_apply.call_args.kwargs.get("run_date") == "2026-12-23"
              and mock_apply.call_args.kwargs.get("task_no") == "TASK-200",
              str(mock_apply.call_args)[:200])
        check("evict: done state", entry.get("state") == "done" and entry.get("verdict") == "ok"
              and res.get("completed") == ["evict:ev1"] and res.get("evict_completed") == ["evict:ev1"])
        check("evict: task completed + events", any("update public.tasks set status = 'completed'" in s for s in db.sqls)
              and any("insert into public.task_events" in s for s in db.sqls))
        check("evict: reply once", mock_reply.call_count == 1 and "뮤즈 퇴출 평가 완료" in mock_reply.call_args[0][2]
              and "gakkeum v1" in mock_reply.call_args[0][2], str(mock_reply.call_args)[:200])
        check("evict: evidence patched", any("schedule_runs" in s and "evict_muse" in s
                                             and '"version_applied": {"gakkeum": 1}' in s for s in db.sqls))


def test_evict_invalid_retries():
    """23. 결과 JSON 없음/깨짐 → 3회 재시도 뒤 invalid_result · 새 버전 0 · 알림 1회"""
    now = datetime(2026, 12, 23, 13, 5, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now)}}
    db = EvictDB(task_desc=_evict_desc())
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[_evict_done_row()]), \
         patch.object(M, "notion_page_summary", return_value="JSON 코드블록 없는 결과 본문"), \
         patch.object(G, "apply_muse_result") as mock_apply, \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        for i in range(3):
            M.process_once(db, now=now + timedelta(minutes=i), dry=False)
        e = state["seen"]["evict:ev1"]
        check("evict: invalid 3 retries", e.get("state") == "invalid_result" and e.get("verdict") == "invalid"
              and e.get("evict_fail") == 3, str(e)[:200])
        check("evict: invalid no apply", not mock_apply.called)
        check("evict: invalid reply once", mock_reply.call_count == 1 and "무효" in mock_reply.call_args[0][2])
        check("evict: invalid evidence verdict", any('"verdict": "invalid"' in s for s in db.sqls))


def test_evict_apply_error():
    """24. apply_muse_result 예외 → apply_fail 별도 재시도(3회) → apply_error 마감(invalid 아님)"""
    now = datetime(2026, 12, 23, 13, 5, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"evict:ev1": _evict_entry(now=now)}}
    db = EvictDB(task_desc=_evict_desc())
    with patch.dict(os.environ, _EVICT_ON), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_state_path", return_value=_tmp_state()), \
         patch.object(M, "notion_list_rows", return_value=[_evict_done_row()]), \
         patch.object(M, "notion_page_summary", return_value=_EVICT_OK_TEXT), \
         patch.object(G, "apply_muse_result", side_effect=RuntimeError("db down")), \
         patch.object(M, "insert_reply") as mock_reply, \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "sweep_evict_undetected", return_value=[]):
        for i in range(3):
            M.process_once(db, now=now + timedelta(minutes=i), dry=False)
        e = state["seen"]["evict:ev1"]
        check("evict: apply_error after 3", e.get("state") == "apply_error" and e.get("verdict") == "apply_error"
              and e.get("apply_fail") == 3 and e.get("evict_fail") == 0, str(e)[:200])
        check("evict: apply_error reply once", mock_reply.call_count == 1 and "반영 실패" in mock_reply.call_args[0][2])
        check("evict: apply_error evidence", any('"verdict": "apply_error"' in s for s in db.sqls))

def _news_entry(now, sent_min=1, deadline_min=59, **kw):
    e = {"kind": "news", "key": "news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b", "slot_key": "",
         "task_no": "TASK-901", "block_id": "blk-n1", "title": "[뮤즈 뉴스 자료] 등대지기 — 기초연금",
         "state": "sent", "sent_at": M._iso(now - timedelta(minutes=sent_min)),
         "deadline_at": M._iso(now + timedelta(minutes=deadline_min)), "notified": False,
         "ready_at": None, "recalled": False, "body_hash": "", "row_status": "",
         "channel": "lighthouse", "topic": "기초연금", "run_date": "2026-12-24",
         "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
         "handoff": {"channel": "lighthouse", "topic": "기초연금", "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
                     "slot_key": "news-0900", "run_date": "2026-12-24", "facts": ["기초연금 34만 원"],
                     "source": {"url": "https://news.example/a", "name": "연합뉴스", "date": "2026-12-24"}}}
    e.update(kw)
    return e


class NewsDB:
    """process_once 뉴스 경로용 가짜 DB — 모든 select 는 빈 결과."""
    def __init__(self):
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        return []


def _news_patches(state):
    return (
        patch.object(M, "fetch_emergency_slots", return_value=[]),
        patch.object(M, "fetch_sourcing_tasks", return_value=[]),
        patch.object(M, "fetch_review_tasks", return_value=[]),
        patch.object(M, "fetch_restock_tasks", return_value=[]),
        patch.object(M, "fetch_evict_tasks", return_value=[]),
        patch.object(M, "fetch_news_tasks", return_value=[]),
        patch.object(M, "_load_state", return_value=state),
        patch.object(M, "_state_path", return_value=_tmp_state()),
        patch.object(M, "notion_list_rows", return_value=[]),
        patch.object(M, "sweep_evict_undetected", return_value=[]),
    )


def test_news_payload_and_instruction():
    """N5a. [MUSE_NEWS] 행 → kind=news 후보 · deadline_at=now+60분 · 지시문에 완성 예시·마감·자동 키"""
    now = datetime(2026, 12, 24, 0, 30, tzinfo=M.KST)
    handoff = _news_entry(now)["handoff"]
    handoff.update({"channel_name": "등대지기", "keywords": ["기초연금", "인상"],
                    "article_summary": "기초연금이 오른다.", "meeting": {"result": "pass"}})
    row = {"id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b", "title": "[뮤즈 뉴스] 등대지기 — 기초연금",
           "description": "[MUSE_NEWS]\n" + json.dumps(handoff, ensure_ascii=False)}
    p = M._news_payload(row, now)
    check("news payload: kind·key", bool(p) and p.get("kind") == "news"
          and p.get("key") == "news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b", str(p)[:120])
    check("news payload: deadline_at = now + 60분", p and p.get("deadline_at") == M._iso(now + timedelta(minutes=60)))
    ins = (p or {}).get("instruction") or ""
    check("news 지시문: 완성 예시·마감·자동 키·채널 규칙", all(x in ins for x in ("완성 예시", "등록 시각 + 60분", "moa-trigger:news:", "채널 규칙 요약")))
    check("news 지시문: facts·출처·결과 JSON 템플릿", all(x in ins for x in ("기초연금 34만 원", "연합뉴스", '"version":5')))
    check("news 지시문: 반려 기준·요약 잘림·한 번에 완성·숫자 허용 원천", all(x in ins for x in ("반려(reject) 기준", "한 번에 완성", "숫자는 facts ∪ source ∪ topic")))
    check("news 지시문: 깨진 인계 JSON → None", M._news_payload({"id": "x", "description": "[MUSE_NEWS]\n{broken"}, now) is None)
    check("_on_news: 기본 켜짐", M._on_news() is True)


def test_news_hash_stable():
    """N5b. 결과 페이지 해시 안정 — 같은 해시가 15초 이상 유지돼야 통과 · 본문이 바뀌면 다시 대기"""
    now = datetime(2026, 12, 24, 1, 0, tzinfo=M.KST)
    e = {}
    s1, _ = M._news_check_stable(e, now, "page-A")
    s2, _ = M._news_check_stable(e, now + timedelta(seconds=10), "page-A")
    s3, _ = M._news_check_stable(e, now + timedelta(seconds=20), "page-A")
    s4, h4 = M._news_check_stable(e, now + timedelta(seconds=25), "page-B")
    check("hash 안정: 첫 관측 False", s1 is False)
    check("hash 안정: 10초(<15) 아직 False", s2 is False)
    check("hash 안정: 20초(≥15) 같은 해시 True", s3 is True)
    check("hash 안정: 본문 변동 → False + 해시 갱신", s4 is False and e.get("hash_at") == M._iso(now + timedelta(seconds=25)))



def test_news_recall_20min():
    """N5b. 20분 무응답 → 노션 댓글 1회 + 큐 0일 때만 재신호 · recalled=true · 중복 없음"""
    now = datetime(2026, 12, 24, 1, 0, tzinfo=M.KST)
    state = {"baseline_done": True, "seen": {"news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b": _news_entry(now, sent_min=25, deadline_min=35)}}
    ps = _news_patches(state)
    with ps[0], ps[1], ps[2], ps[3], ps[4], ps[5], ps[6], ps[7], ps[8], ps[9], \
         patch.object(M, "_notion_comment") as mc, patch.object(M, "github_get_queue", return_value="0"), \
         patch.object(M, "github_put_queue") as mp:
        res = M.process_once(NewsDB(), now=now, dry=False)
        e = state["seen"]["news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b"]
        check("news 20분: 댓글 1회", mc.call_count == 1 and mc.call_args[0][0] == "blk-n1")
        check("news 20분: queue 0→1 재신호", mp.call_count == 1 and mp.call_args[0][0] == "1")
        check("news 20분: recalled 플래그·결과", e.get("recalled") is True and res.get("news_recalled") == [e["key"]])
        M.process_once(NewsDB(), now=now + timedelta(minutes=1), dry=False)
        check("news 20분: 재호출 중복 없음", mc.call_count == 1)


def test_news_timeout_skip():
    """N5b. ready_at 없이 마감 경과 → timeout skipped(mark_skipped 1회) · 상태 skipped"""
    now = datetime(2026, 12, 24, 1, 0, tzinfo=M.KST)
    key = "news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b"
    state = {"baseline_done": True, "seen": {key: _news_entry(now, sent_min=61, deadline_min=-1)}}
    ps = _news_patches(state)
    with ps[0], ps[1], ps[2], ps[3], ps[4], ps[5], ps[6], ps[7], ps[8], ps[9], \
         patch.object(M, "_notion_comment"), patch("mw_news_handoff.mark_skipped") as mskip:
        res = M.process_once(NewsDB(), now=now, dry=False)
        e = state["seen"][key]
        check("news timeout: mark_skipped('timeout') 1회", mskip.call_count == 1 and mskip.call_args[0][2] == "timeout",
              str(mskip.call_args)[:160] if mskip.call_count else "")
        check("news timeout: state=skipped · 결과 목록", e.get("state") == "skipped" and e["key"] in (res.get("news_skipped") or []))
        check("news timeout: timeouts 목록에도 기록", e["key"] in (res.get("timeouts") or []))


def test_news_stale_slot():
    """N5b. slot 상태인데 슬롯 날짜가 지나고 schedule_runs 행 0 → slot_not_run skipped 1회"""
    now = datetime(2026, 12, 24, 1, 0, tzinfo=M.KST)
    key = "news:task:7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b"
    ent = _news_entry(now, state="slot", news_slot_key="muse-news-7f3a9c2e", slot_date="2026-12-23", notified=True)
    state = {"baseline_done": True, "seen": {key: ent}}
    ps = _news_patches(state)
    with ps[0], ps[1], ps[2], ps[3], ps[4], ps[5], ps[6], ps[7], ps[8], ps[9], \
         patch.object(M, "_notion_comment"), patch("mw_news_handoff.mark_skipped") as mskip:
        M.process_once(NewsDB(), now=now, dry=False)
        check("news 스테일 슬롯: slot_not_run 마감", mskip.call_count == 1 and mskip.call_args[0][2] == "slot_not_run"
              and ent.get("state") == "skipped" and ent.get("slot_settled") is True,
              str(mskip.call_args)[:120] if mskip.call_count else str(ent)[:120])


def test_news_state_atomic():
    """N5a. 상태 파일 원자적 쓰기(.bak 보존) · 본 파일이 깨지면 .bak 복구"""
    p = _tmp_state()
    p.parent.mkdir(parents=True, exist_ok=True)
    with patch.object(M, "_state_path", return_value=p):
        M._save_state({"seen": {"a": 1}})
        M._save_state({"seen": {"a": 2}})
        check("state: .bak 생존", p.with_name(p.name + ".bak").exists())
        p.write_text("{broken", encoding="utf-8")
        recovered = M._load_state()
        check("state: 깨진 본 파일 → .bak 복구", isinstance(recovered, dict) and recovered.get("seen") == {"a": 1}, str(recovered)[:80])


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
        test_evict_registration,
        test_evict_reuse_row,
        test_evict_completion,
        test_evict_invalid_retries,
        test_evict_apply_error,
        test_evict_recall_20min,
        test_evict_timeout_60,
        test_evict_late_reply,
        test_evict_sweep_undetected,
        test_news_payload_and_instruction,
        test_news_hash_stable,
        test_news_recall_20min,
        test_news_timeout_skip,
        test_news_stale_slot,
        test_news_state_atomic,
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
