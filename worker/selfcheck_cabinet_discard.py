# -*- coding: utf-8 -*-
"""selfcheck_cabinet_discard.py — P5 #mp4 폐기 → 노션 탈락·교체·재제작 연동 자체 점검(오프라인).

모의 DB(FakeDB) + mw_cabinet.mark_rejected monkeypatch 로 9항목.
통과 → SELFCHECK OK 9/9 · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import subprocess
import sys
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

import mw_a1_followup as F  # noqa: E402
import mw_cabinet  # noqa: E402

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
    """실행된 SQL을 기록하고 응답을 흉내 내는 가짜 DB."""

    def __init__(self, rows=None, plan_rows=None):
        self.executed = []
        self.rows = rows or []
        self.plan_rows = plan_rows or {}

    def q(self, sql):
        self.executed.append(sql)
        if "select coalesce(json_agg(row_to_json(r))" in sql:
            return [{"rows": json.dumps(self.rows, ensure_ascii=False)}]
        if "select coalesce(json_agg(row_to_json(t))" in sql:
            for key, val in self.plan_rows.items():
                if "'" + key + "'" in sql:
                    return [{"rows": json.dumps(val, ensure_ascii=False)}]
            return [{"rows": "[]"}]
        if "set followup_state = 'discarding'" in sql and self.rows:
            return [{"id": self.rows[0]["id"]}]
        if "set followup_state = 'revising'" in sql and self.rows:
            return [{"id": self.rows[0]["id"]}]
        if "select count(*) as n" in sql:
            return [{"n": 0}]
        return []


def _row(**kw):
    row = {"id": "11111111-1111-1111-1111-111111111111", "video_url": "", "thumb_url": "", "file_path": "",
           "slot_key": "", "run_date": "2026-12-22", "channel": "comma", "comment": "",
           "meta": {"cabinet": {"page_id": "page-abc", "channel": "comma", "title": "테스트 상품",
                                "detail": {"pre_images": ["/x/1.jpg"], "cabinet_page_id": "page-abc",
                                           "hook": "훅 문구", "topic": "주제", "memo": "메모",
                                           "link": "https://x.example/p"}}}}
    row.update(kw)
    return row


def _inserts(db):
    return [s for s in db.executed if "insert into public.schedule_plan" in s]


def _final(db):
    return [s for s in db.executed if "set followup_state = 'discarded'" in s]


def run_discard(row, plan_rows=None):
    db = FakeDB(rows=[row], plan_rows=plan_rows or {})
    calls = []

    def fake_reject(page_id, reason=""):
        calls.append((page_id, reason))
        return {"ok": True}

    with patch.object(mw_cabinet, "mark_rejected", side_effect=fake_reject):
        done = F._run_discards(db)
    return db, calls, done


def test_product_issue_next():
    """1. 상품 문제 폐기 → mark_rejected + 새 emg 슬롯(emergency·sourced_at) + followup_state='discarded'"""
    row = _row(comment="상품 문제: 품절·판매 종료")
    db, calls, done = run_discard(row)
    ins = _inserts(db)
    fin = _final(db)
    ok = (done == 1 and len(calls) == 1 and calls[0] == ("page-abc", "상품 문제: 품절·판매 종료")
          and len(ins) == 1 and "'emg-" in ins[0] and '"emergency": true' in ins[0]
          and '"sourced_at"' in ins[0] and "'긴급제작'" in ins[0]
          and len(fin) == 1 and '"cabinet_action": "rejected"' in fin[0])
    check("1 상품 문제 → 노션 탈락 + 다음 상품 교체 슬롯", ok, f"calls={calls} ins={len(ins)} fin={len(fin)}")


def test_edit_issue_same():
    """2. 편집 문제 → mark_rejected 미호출 + 같은 상품 detail 스냅샷으로 새 슬롯"""
    row = _row(comment="편집 문제: 화면 잘림·구도")
    db, calls, done = run_discard(row)
    ins = _inserts(db)
    ok = (done == 1 and len(calls) == 0 and len(ins) == 1
          and "pre_images" in ins[0] and "cabinet_page_id" in ins[0] and "훅 문구" in ins[0]
          and '"cabinet_replace_mode": "same"' in ins[0] and "'[재제작] " in ins[0])
    check("2 편집 문제 → 노션 유지 + 같은 상품 재제작 슬롯", ok, f"calls={calls} ins={len(ins)}")


def test_free_discard_default():
    """3. 자유 폐기(comment 빈 값) + page_id → 기본 상품 문제로 mark_rejected 사유 '대표 폐기'"""
    row = _row(comment="")
    db, calls, done = run_discard(row)
    ok = (done == 1 and len(calls) == 1 and calls[0] == ("page-abc", "대표 폐기")
          and len(_inserts(db)) == 1)
    check("3 자유 폐기 → 사유 '대표 폐기'", ok, f"calls={calls}")


def test_notion_fail_retry():
    """4. mark_rejected 예외 → followup_state='' 복구(재시도) · discard_failed 아님"""
    row = _row(comment="상품 문제: 품절·판매 종료")
    db = FakeDB(rows=[row])
    with patch.object(mw_cabinet, "mark_rejected", side_effect=RuntimeError("notion down")):
        done = F._run_discards(db)
    reset = [s for s in db.executed if "set followup_state = '', updated_at = now()" in s]
    failed = [s for s in db.executed if "discard_failed" in s]
    ok = (done == 0 and len(reset) == 1 and len(failed) == 0 and len(_inserts(db)) == 0)
    check("4 노션 실패 → followup_state='' 복구(재시도)", ok, f"reset={len(reset)} failed={len(failed)}")


def test_non_shopping_no_notion():
    """5. meta.cabinet 없는 리뷰(비쇼핑) → 노션 호출 없이 기존과 동일하게 정리·followup_state='discarded'"""
    row = _row(comment="사유: 장면 중복", meta={})
    db, calls, done = run_discard(row)
    ok = (done == 1 and len(calls) == 0 and len(_inserts(db)) == 0 and len(_final(db)) == 1)
    check("5 비쇼핑 폐기 → 노션 0회 · 기존 정리 그대로", ok, f"calls={calls} ins={len(_inserts(db))}")


def test_recurring_slot_next_run():
    """6. 반복 슬롯(night-shop-0100 · once_date NULL) + 상품 문제 → insert 없이 next_run 플래그"""
    row = _row(comment="상품 문제: 품절·판매 종료", slot_key="night-shop-0100")
    plan = {"night-shop-0100": [{"slot_key": "night-shop-0100", "enabled": True, "once_date": ""}]}
    db, calls, done = run_discard(row, plan_rows=plan)
    fin = _final(db)
    ok = (done == 1 and len(calls) == 1 and len(_inserts(db)) == 0 and len(fin) == 1
          and "next_run" in fin[0])
    check("6 반복 슬롯 + 상품 문제 → next_run 만 기록", ok, f"fin={(fin[0][:200] if fin else '')}")


def test_revisions_cabinet_detail():
    """7. _run_revisions — meta.cabinet.detail(pre_images 등)을 job에 펼침"""
    row = {"id": "rev-1", "channel": "comma", "channel_name": "쉼표의자리", "title": "제목",
           "comment": "편집 문제: 화면 잘림·구도", "revision_round": 1,
           "slot_key": "emg-20261222-0600", "run_date": "2026-12-22",
           "meta": {"topic": "주제", "memo": "메모", "link": "https://x.example/p",
                    "cabinet": {"page_id": "page-abc", "detail": {
                        "pre_images": ["/p/1.jpg"], "images": [{"src": "/p/1.jpg", "kind": "product"}],
                        "cabinet_page_id": "page-abc", "hook": "훅 문구",
                        "topic": "덮지 않을 주제", "memo": "덮지 않을 메모"}}}}
    db = FakeDB(rows=[row])
    captured = []

    def fake_pv(db_, job, **kw):
        captured.append(job)
        return {"ok": True, "review_id": "22222222-2222-2222-2222-222222222222"}

    import mw_a1_producer as P
    with patch.object(P, "produce_video", side_effect=fake_pv):
        done = F._run_revisions(db)
    j = captured[0] if captured else {}
    ok = (done == 1 and j.get("pre_images") == ["/p/1.jpg"] and j.get("cabinet_page_id") == "page-abc"
          and j.get("hook") == "훅 문구" and j.get("topic") == "주제" and j.get("memo") == "메모"
          and j.get("link") == "https://x.example/p")
    check("7 _run_revisions → meta.cabinet.detail 펼침", ok,
          f"job={ {k: j.get(k) for k in ('pre_images', 'cabinet_page_id', 'hook', 'topic')} }")


def test_both_groups_prefix():
    """8. '상품 문제: ... / 편집: ...' 두 그룹 동시 선택 → 접두어 상품 문제로 분류 → mark_rejected"""
    row = _row(comment="상품 문제: 품절·판매 종료 / 편집: 화면 잘림·구도")
    db, calls, done = run_discard(row)
    ok = (done == 1 and len(calls) == 1 and calls[0][1].startswith("상품 문제")
          and len(_inserts(db)) == 1)
    check("8 두 그룹 동시 → 상품 문제 접두어로 분류", ok, f"calls={calls}")


def test_existing_regressions():
    """9. 기존 selfcheck 회귀 — discard_slot(8)·mp4_wait_slot·dyn_promo_run OK"""
    names = ["selfcheck_discard_slot.py", "selfcheck_mp4_wait_slot.py", "selfcheck_dyn_promo_run.py"]
    rcs = {}
    for name in names:
        r = subprocess.run([sys.executable, name], cwd=str(HERE), capture_output=True, text=True)
        rcs[name] = r.returncode
    ok = all(v == 0 for v in rcs.values())
    check("9 기존 selfcheck 회귀(discard_slot·mp4_wait_slot·dyn_promo_run)", ok, str(rcs))


def main() -> int:
    tests = [test_product_issue_next, test_edit_issue_same, test_free_discard_default,
             test_notion_fail_retry, test_non_shopping_no_notion, test_recurring_slot_next_run,
             test_revisions_cabinet_detail, test_both_groups_prefix, test_existing_regressions]
    for t in tests:
        try:
            t()
        except Exception as error:  # noqa: BLE001
            check(t.__name__, False, f"{type(error).__name__}: {str(error)[:160]}")
    if fails:
        print("FAIL", len(fails), "건 —", " | ".join(fails)[:600])
        print(f"SELFCHECK FAIL {passed}/{total}")
        return 1
    print(f"SELFCHECK OK {passed}/{total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
