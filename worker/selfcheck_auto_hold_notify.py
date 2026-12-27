# -*- coding: utf-8 -*-
"""selfcheck_auto_hold_notify.py — CAB-3 v1.1 자동 승인 보류 알림 자체 점검 (2026-12-28 · 뮤즈 TASK-309 필수 4).

오프라인 · 네트워크 0 — 가짜 DB(HoldDB)로 `_mark_auto_hold` 가 만드는 SQL 계약(WHERE·returning·notify 플래그)을 흉내 낸다.
확인 항목: 첫 알림 1회 · 같은 사유 반복 0회 · 사유 변경 시 재알림 1회 · 발송 실패 후 다음 tick 재시도 ·
          발송 성공 후에만 닫힘(notify_ok) · pending 유지 · job+사유 코드 dedupe · parse_empty/spec_missing/spec_short 분리 ·
          코드 없는 구형 보류는 건드리지 않음.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_followup as F  # noqa: E402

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


class HoldDB:
    """mp4_reviews.auto_hold 기록·알림 상태 SQL 계약을 흉내 내는 가짜 DB."""

    def __init__(self, states=None, msg_fail=False):
        self.states = dict(states or {})   # rid -> {reason, code, notify_ok, notify_tries}
        self.msg_fail = msg_fail
        self.msgs = []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.messages" in sql:
            if self.msg_fail:
                raise RuntimeError("messages insert failed")
            self.msgs.append(sql)
            return [{"id": "msg-%d" % len(self.msgs)}]
        if "jsonb_build_object('auto_hold'" in sql:
            rid = re.search(r"id = '([0-9a-f-]+)'::uuid", sql).group(1)
            reason = re.search(r"->>'reason',''\) = '((?:[^']|'')*)'", sql).group(1).replace("''", "'")
            code = re.search(r"->>'code',''\) = '([^']*)'", sql).group(1)
            st = self.states.get(rid)
            if st is None:
                matched = True
            else:
                matched = (str(st.get("reason") or "") != reason
                           or (str(st.get("code") or "") != "" and str(st.get("code") or "") != code)
                           or (str(st.get("code") or "") == code and str(st.get("notify_ok")).lower() != "true"))
            if not matched:
                return []
            if st is None or not (str(st.get("reason") or "") == reason and str(st.get("code") or "") == code):
                st = {"reason": reason, "code": code, "notify_ok": False, "notify_tries": 0}
                self.states[rid] = st
            st["reason"] = reason
            st["code"] = code
            return [{"id": rid, "notify_tries": int(st.get("notify_tries") or 0)}]
        if "jsonb_set(coalesce(meta, '{}'::jsonb), '{auto_hold}'" in sql:
            rid = re.search(r"id = '([0-9a-f-]+)'::uuid", sql).group(1)
            st = self.states.setdefault(rid, {})
            m_ok = re.search(r'"notify_ok": (true|false)', sql)
            if m_ok:
                st["notify_ok"] = m_ok.group(1) == "true"
            m_try = re.search(r'"notify_tries": (\d+)', sql)
            if m_try:
                st["notify_tries"] = int(m_try.group(1))
            return [{"id": rid}]
        return []


def _row(rid, spec_label=False, specs=None, title="테스트 상품"):
    return {"id": rid, "title": title,
            "meta": {"cabinet": {"detail": {"product_info": {"spec_label": spec_label, "specs": list(specs or [])}}}}}


def test_codes():
    check("parse_empty — '스펙:' 라벨 있음 · specs 빈 배열",
          F._auto_hold_code(["실측 스펙"], _row("a1", True, [])) == "parse_empty")
    check("spec_short — '스펙:' 라벨 있음 · specs 1개(기준 미달)",
          F._auto_hold_code(["실측 스펙"], _row("a2", True, ["무게 1kg"])) == "spec_short")
    check("spec_missing — '스펙:' 라벨 없음 · specs 빈 배열",
          F._auto_hold_code(["실측 스펙"], _row("a3", False, [])) == "spec_missing")
    check("다른 사유 코드 — 실물 사진/판매가/일일 리밋",
          F._auto_hold_code(["실물 사진", "판매가"], _row("a4")) == "photo"
          and F._auto_hold_code(["일일 리밋(2편)"], _row("a5")) == "daily_limit")


def test_first_notify_once():
    rid = "11111111-0000-0000-0000-000000000001"
    db = HoldDB()
    row = _row(rid, False, [], title="리빙박스 테스트")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:00:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("첫 보류 → 메신저 1회 · notify_ok True · 코드 기록",
          len(db.msgs) == 1 and st.get("notify_ok") is True and st.get("code") == "spec_missing"
          and st.get("notify_tries") == 1, str(st))
    check("pending 유지 — mp4_reviews UPDATE 전부 status='pending' 조건",
          bool([s for s in db.sqls if s.startswith("update public.mp4_reviews")])
          and all("status = 'pending'" in s for s in db.sqls if s.startswith("update public.mp4_reviews")))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:00:20+09:00", title=row["title"], row=row)
    check("같은 사유 반복 → 알림 0회(성공 후 닫힘)", len(db.msgs) == 1)
    F._mark_auto_hold(db, rid, ["실측 스펙", "원산지"], "2026-12-28T03:00:40+09:00", title=row["title"], row=row)
    check("사유 변경 → 재알림 1회", len(db.msgs) == 2 and db.states[rid].get("notify_ok") is True)
    F._mark_auto_hold(db, rid, ["실측 스펙", "원산지"], "2026-12-28T03:01:00+09:00", title=row["title"], row=row)
    check("바뀐 사유를 다시 반복 → 알림 0회", len(db.msgs) == 2)


def test_failure_retry():
    rid = "22222222-0000-0000-0000-000000000002"
    db = HoldDB(msg_fail=True)
    row = _row(rid, True, [], title="파싱 오탐 의심")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("발송 실패 → notify_ok False · tries 1 · 보류 기록은 남음",
          st.get("notify_ok") is False and st.get("notify_tries") == 1 and st.get("code") == "parse_empty"
          and len(db.msgs) == 0, str(st))
    db.msg_fail = False
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:20+09:00", title=row["title"], row=row)
    check("다음 tick 재시도 성공 → 알림 1회 · notify_ok True · tries 2",
          len(db.msgs) == 1 and db.states[rid].get("notify_ok") is True and db.states[rid].get("notify_tries") == 2,
          str(db.states[rid]))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:40+09:00", title=row["title"], row=row)
    check("성공 뒤에는 다시 알림 0회", len(db.msgs) == 1)


def test_legacy_and_job_key():
    rid = "33333333-0000-0000-0000-000000000003"
    db = HoldDB(states={rid: {"reason": "실측 스펙", "code": "", "notify_ok": None, "notify_tries": 0}})
    row = _row(rid, False, [], title="구형 보류")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:02:00+09:00", title=row["title"], row=row)
    check("코드 없는 구형 같은 사유 보류는 건드리지 않음(알림 0)",
          len(db.msgs) == 0 and db.states[rid].get("code") == "")
    rid2 = "44444444-0000-0000-0000-000000000004"
    row2 = _row(rid2, True, [], title="다른 job")
    F._mark_auto_hold(db, rid2, ["실측 스펙"], "2026-12-28T03:02:20+09:00", title=row2["title"], row=row2)
    check("다른 job(행) 은 같은 코드라도 따로 1회 알림(job+코드 dedupe)", len(db.msgs) == 1
          and db.states[rid2].get("notify_ok") is True)


def test_sql_contract():
    src = F._mark_auto_hold.__doc__ or ""
    import inspect
    body = inspect.getsource(F._mark_auto_hold)
    check("record SQL — notify_ok/notified_at/notify_tries 플래그 분리",
          "notify_ok" in body and "notified_at" in body and "notify_tries" in body and "returning id::text as id" in body)
    check("record SQL — 사유 코드 dedupe(job+코드) 조건", "coalesce(meta->'auto_hold'->>'code','')" in body
          and "coalesce(meta->'auto_hold'->>'notify_ok','false') <> 'true'" in body)
    check("record SQL — 같은 사유·코드면 notify 플래그 보존(재시도)", "then '{}'::jsonb else " in body)
    check("알림 문구 — 승인/폐기는 대표님 결정 몫", "영상 자동 승인 보류" in body and "대표님 결정 몫" in body)


def main():
    global total
    for fn in (test_codes, test_first_notify_once, test_failure_retry, test_legacy_and_job_key, test_sql_contract):
        try:
            fn()
        except Exception as error:  # noqa: BLE001
            import traceback
            fails.append(f"{fn.__name__} 예외 — {type(error).__name__}: {error}")
            total += 1
            traceback.print_exc()
    print(f"passed {passed}/{total}")
    if fails:
        print("FAIL (%d건 / %d)" % (len(fails), total))
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")


if __name__ == "__main__":
    main()
