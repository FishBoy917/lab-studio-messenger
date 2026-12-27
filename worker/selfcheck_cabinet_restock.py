# -*- coding: utf-8 -*-
"""selfcheck_cabinet_restock.py — 캐비넷 재입고 요청(mw_restock.py · mw_moa_trigger restock 연결) 자체 점검.

오프라인(모의 DB·stock_fn·patch 만 사용, 네트워크 0).
통과 → SELFCHECK OK 33/33 · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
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

import mw_cabinet as C  # noqa: E402
import mw_moa_trigger as M  # noqa: E402
import mw_restock as R  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 23, 13, 50, tzinfo=KST)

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
    """lab_settings select / tasks insert / lab_settings insert 만 응답하는 모의 DB."""

    def __init__(self, state=None, fail_tasks=False, fail_state_select=False):
        self.state = state
        self.fail_tasks = fail_tasks
        self.fail_state_select = fail_state_select
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select value from public.lab_settings"):
            if self.fail_state_select:
                raise RuntimeError("state down")
            return [{"value": self.state}] if self.state else []
        if s.startswith("insert into public.tasks"):
            if self.fail_tasks:
                raise RuntimeError("db down")
            return [{"id": "11111111-2222-3333-4444-555555555555"}]
        return []


def stock(comma=4, commafinds=0, dup=0):
    def f(today=None):
        return {"date": "2026-12-23", "channels": {
            "comma": {"ready": comma, "usable": comma, "duplicate": dup, "no_date": 0},
            "commafinds": {"ready": commafinds, "usable": commafinds, "duplicate": 0, "no_date": 0}}}
    return f


REJ = [{"page_id": "p1", "title": "돋보기안경 독서돋보기", "link": "https://www.domeggook.com/67471113",
        "reason": "이미지 주소 접속 불가 — 2장 모두 실패 (www.hdbucket.com: 도메인 없음(DNS 실패)) · 예: https://www.hdbucket.com/a.jpg"}]


def _sql_lits(sql):
    """SQL 문자열 리터럴('...') 목록 추출 — insert description 확인용."""
    out = []
    i = 0
    while True:
        j = sql.find("'", i)
        if j < 0:
            break
        k = j + 1
        buf = []
        while k < len(sql):
            if sql[k] == "'":
                if k + 1 < len(sql) and sql[k + 1] == "'":
                    buf.append("'")
                    k += 2
                    continue
                break
            buf.append(sql[k])
            k += 1
        out.append("".join(buf))
        i = k + 1
    return out


def test_mode_off():
    """1. cabinet_mode() False → requested=False, reason=cabinet_mode_off (DB 호출 0)"""
    db = FakeDB()
    with patch.object(C, "cabinet_mode", return_value=False):
        r = R.request_restock("comma", rejected=REJ, db=db, stock_fn=stock(), now=NOW)
    check("1 mode_off", r["requested"] is False and r["reason"] == "cabinet_mode_off" and db.sqls == [],
          str(r))


def test_quiet_window():
    """2. 08:30 / 09:29 → quiet_0800_0930 skip · 09:30 → 허용"""
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r1 = R.request_restock("comma", rejected=REJ, db=FakeDB(), now=datetime(2026, 12, 23, 8, 30, tzinfo=KST))
        r2 = R.request_restock("comma", rejected=REJ, db=FakeDB(), now=datetime(2026, 12, 23, 9, 29, tzinfo=KST))
        r3 = R.request_restock("comma", rejected=REJ, db=FakeDB(), now=datetime(2026, 12, 23, 9, 30, tzinfo=KST))
    ok = (r1["requested"] is False and r1["reason"] == "quiet_0800_0930"
          and r2["requested"] is False and r2["reason"] == "quiet_0800_0930"
          and r3["requested"] is True)
    check("2 quiet_0800_0930", ok, f"{r1} {r2} {r3}")


def test_stock_above_threshold():
    """3. usable>=5 → stock_above_threshold skip (tasks insert 0)"""
    db = FakeDB()
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=5)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = (r["requested"] is False and r["reason"] == "stock_above_threshold"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("3 stock_above_threshold", ok, str(r))


def test_trigger_insert():
    """4. usable=4 + 탈락 1건 → requested=True · need=1 · insert SQL 내용"""
    db = FakeDB()
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    sql = ins[0] if ins else ""
    ok = (r["requested"] is True and r["need"] == 1 and r["usable"] == 4
          and str(r.get("task_id", "")).startswith("11111111")
          and bool(sql)
          and "[캐비넷 재입고]" in sql and "[CABINET_RESTOCK]" in sql
          and "돋보기안경 독서돋보기" in sql and "이미지 주소 접속 불가" in sql
          and "https://www.domeggook.com/67471113" in sql
          and "현재 대기 재고: 4건" in sql and "대체품 1건" in sql
          and "'모아'" in sql and "app_private.settings" in sql)
    check("4 trigger_insert", ok, f"{r} / {sql[:500]}")


def test_state_saved():
    """5. lab_settings['cabinet.restock'] upsert — RCW-1: 요청 직후에는 pending 에만(쿨다운 count 0 · channels 비움)"""
    db = FakeDB()
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    st = [s for s in db.sqls if "insert into public.lab_settings" in s]
    saved = None
    if st:
        try:
            saved = json.loads(_sql_lits(st[0])[1])
        except Exception:  # noqa: BLE001
            saved = None
    pend = (saved or {}).get("pending", {}).get("comma") or {}
    ok = (bool(st) and "cabinet.restock" in st[0] and isinstance(saved, dict)
          and saved.get("date") == "2026-12-23" and saved.get("count") == 0 and saved.get("channels") == {}
          and pend.get("task_id", "").startswith("11111111") and pend.get("attempts") == 1
          and pend.get("requested_at") == "2026-12-23T13:50:00+09:00")
    check("5 state_saved", ok, st[0][:400] if st else "")


def test_cooldown_same_day():
    """6. 같은 날 같은 채널 재호출 → cooldown_same_day skip (tasks insert 0)"""
    db = FakeDB(state={"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T13:50:00+09:00"}})
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = (r["requested"] is False and r["reason"] == "cooldown_same_day"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("6 cooldown_same_day", ok, str(r))


def test_other_channel_same_day():
    """7. 같은 날 다른 채널(count 1) → 허용(need=5) · 제목에 채널명 구분"""
    db = FakeDB(state={"date": "2026-12-23", "count": 1, "channels": {"comma": "x"}})
    rej2 = [{"page_id": "q1", "title": "직구상품", "reason": "가격 변동 — 캐비넷 14,076원 → 판매처 15,625원",
             "link": "https://aliexpress.com/x"}]
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4, commafinds=0)):
        r = R.request_restock("commafinds", rejected=rej2, db=db, now=NOW)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    ok = (r["requested"] is True and r["need"] == 5 and "국내" not in (r.get("title") or "")
          and "직구" in (r.get("title") or "") and bool(ins) and "대체품 5건" in ins[0])
    check("7 other_channel_same_day", ok, str(r))


def test_daily_cap():
    """8. 같은 날 count=2 → daily_cap skip"""
    db = FakeDB(state={"date": "2026-12-23", "count": 2, "channels": {"comma": "x"}})
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("commafinds", rejected=REJ, db=db, now=NOW)
    ok = r["requested"] is False and r["reason"] == "daily_cap"
    check("8 daily_cap", ok, str(r))


def test_next_day_reset():
    """9. 어제 상태(date≠today) → 허용(리셋)"""
    db = FakeDB(state={"date": "2026-12-22", "count": 2, "channels": {"comma": "x", "commafinds": "y"}})
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = r["requested"] is True
    check("9 next_day_reset", ok, str(r))


def test_db_error_swallowed():
    """10. tasks insert 예외 → requested=False, reason=error (raise 없음)"""
    db = FakeDB(fail_tasks=True)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = r["requested"] is False and r["reason"] == "error"
    check("10 insert_error_swallowed", ok, str(r))


def test_no_db_token():
    """11. SUPABASE_PAT 없음 → no_db_token"""
    old = os.environ.pop("SUPABASE_PAT", None)
    try:
        with patch.object(C, "cabinet_mode", return_value=True):
            r = R.request_restock("comma", rejected=REJ, now=NOW)
    finally:
        if old is not None:
            os.environ["SUPABASE_PAT"] = old
    ok = r["requested"] is False and r["reason"] == "no_db_token"
    check("11 no_db_token", ok, str(r))


def test_restock_payload():
    """12. _restock_payload(row) → kind=restock · key=restock:<id> · 제목·지시문"""
    row = {"id": "task-uuid-1",
           "title": "[캐비넷 재입고] 국내(쉼표의자리) — 탈락 1건·보류 0건 · 대기 4건",
           "description": "[뮤즈 캐비넷 재입고 요청] 국내(쉼표의자리)\n...[CABINET_RESTOCK] {\"channel\": \"comma\"}",
           "status": "pending"}
    p = M._restock_payload(row, NOW)
    ok = (bool(p) and p["kind"] == "restock" and p["key"] == "restock:task-uuid-1"
          and p["task_id"] == "task-uuid-1"
          and p["title"] == "[뮤즈 캐비넷 재입고] 국내(쉼표의자리) — 탈락 1건·보류 0건 · 대기 4건"
          and "moa-trigger:restock:task-uuid-1" in p["instruction"]
          and "[CABINET_RESTOCK]" in p["instruction"])
    check("12 restock_payload", ok, str(p)[:400])


def test_process_once_detects_restock():
    """13. process_once — CABINET_MODE=1 에서 [SOURCING_TASK] 차단 유지 · [CABINET_RESTOCK] 검출"""
    row = {"id": "task-uuid-1",
           "title": "[캐비넷 재입고] 국내(쉼표의자리) — 탈락 1건·보류 0건 · 대기 4건",
           "description": "[뮤즈 캐비넷 재입고 요청]\n[CABINET_RESTOCK] {\"channel\": \"comma\"}", "status": "pending"}
    src_row = {"id": "src-uuid-1", "title": "[SOURCING_TASK] 옛 소싱 보완",
               "description": "[SOURCING_TASK] {\"kind\": \"sourcing\"}", "status": "pending"}
    env = {"CABINET_MODE": "1", "NOTION_TOKEN": "test-token", "MOA_TRIGGER_ON_SOURCING": "1"}
    with patch.dict(os.environ, env), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[src_row]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_restock_tasks", return_value=[row]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "_load_state", return_value={"baseline_done": True}), \
         patch.object(M, "_state_path", return_value=Path(os.environ.get("TEMP", "/tmp")) / "r1_restock_state.json"), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"):
        res = M.process_once(FakeDB(), dry=True)
    ok = res.get("detected") == ["restock:task-uuid-1"]
    check("13 process_once_detect", ok, str(res.get("detected")))


def test_on_restock_flag():
    """14. _on_restock() — MOA_TRIGGER_ON_RESTOCK=0 → False · 기본 True"""
    with patch.dict(os.environ, {"MOA_TRIGGER_ON_RESTOCK": "0"}):
        off = M._on_restock()
    env = dict(os.environ)
    env.pop("MOA_TRIGGER_ON_RESTOCK", None)
    with patch.dict(os.environ, env, clear=True):
        default_on = M._on_restock()
    ok = off is False and default_on is True
    check("14 on_restock_flag", ok, f"off={off} default={default_on}")


def test_completion_record():
    """15. 완료 회수 — kind=restock → _record_review_result(mode=muse_restock) SQL"""

    class DBQ:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return [{"id": "ok"}]

    db = DBQ()
    entry = {"kind": "restock", "key": "restock:task-uuid-1", "task_no": "TASK-096", "block_id": "blk",
             "title": "[뮤즈 캐비넷 재입고] 국내 — 탈락 1건", "state": "sent", "task_id": "task-uuid-1",
             "slot_key": ""}
    out = M._record_review_result(db, entry, "https://app.notion.com/p/x", "대체품 1건 입고 완료", NOW,
                                  mode="muse_restock")
    src = open(HERE / "mw_moa_trigger.py", encoding="utf-8").read()
    ok = (any("update public.tasks set status = 'completed'" in s for s in db.sqls)
          and any('"mode": "muse_restock"' in s for s in db.sqls)
          and 'entry.get("kind") == "restock"' in src
          and 'mode="muse_restock"' in src)
    check("15 completion_record", ok, str(out)[:200])


def test_timeout_message():
    """16. 지연 문구 — kind=restock → [뮤즈 캐비넷 재입고 지연]"""
    old = datetime(2026, 12, 23, 11, 0, tzinfo=KST)
    state = {"baseline_done": True, "seen": {
        "restock:task-uuid-1": {"kind": "restock", "key": "restock:task-uuid-1", "task_no": "TASK-096",
                                "block_id": "blk", "title": "[뮤즈 캐비넷 재입고] 국내 — 탈락 1건",
                                "state": "sent", "sent_at": old.isoformat(), "notified": False,
                                "task_id": "task-uuid-1", "slot_key": ""}}}
    replies = []
    env = {"NOTION_TOKEN": "test-token", "EVICT_FEEDBACK_ENABLED": "0"}
    with patch.dict(os.environ, env), \
         patch.object(M, "_load_state", return_value=state), \
         patch.object(M, "_save_state"), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_restock_tasks", return_value=[]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"), \
         patch.object(M, "insert_reply", side_effect=lambda db, who, body, tid=None: replies.append(body) or "ok"):
        M.process_once(FakeDB(), now=NOW, dry=False)
    ok = (len(replies) == 1 and replies[0].startswith("⚠️ [뮤즈 캐비넷 재입고 지연]")
          and "TASK-096" in replies[0])
    check("16 timeout_message", ok, str(replies)[:300])


def test_24h_window_and_seen_dedupe():
    """17. 24시간 감지창 · 16분 지난 pending 행 검출 · 이미 seen 인 restock:<id> 중복 등록 0"""
    sql_ok = ("15 minutes" not in M._RESTOCK_SQL and "24 hours" in M._RESTOCK_SQL
              and "CABINET_RESTOCK" in M._RESTOCK_SQL)
    row = {"id": "task-uuid-2",
           "title": "[캐비넷 재입고] 국내(쉼표의자리) — 탈락 1건·보류 0건 · 대기 4건",
           "description": "[뮤즈 캐비넷 재입고 요청]\n[CABINET_RESTOCK] {\"channel\": \"comma\"}",
           "status": "pending",
           "created_at": (datetime(2026, 12, 23, 13, 34, tzinfo=KST)).isoformat()}
    env = {"NOTION_TOKEN": "test-token", "EVICT_FEEDBACK_ENABLED": "0", "CABINET_MODE": "1"}

    seen_state = {"baseline_done": True, "seen": {}}
    with patch.dict(os.environ, env), \
         patch.object(M, "_load_state", return_value=seen_state), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_restock_tasks", return_value=[row]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"):
        res1 = M.process_once(FakeDB(), now=NOW, dry=True)

    seen_state2 = {"baseline_done": True,
                   "seen": {"restock:task-uuid-2": {"state": "sent", "notified": True,
                                                    "kind": "restock", "key": "restock:task-uuid-2",
                                                    "title": "x", "task_no": "TASK-097", "block_id": "b"}}}
    with patch.dict(os.environ, env), \
         patch.object(M, "_load_state", return_value=seen_state2), \
         patch.object(M, "fetch_emergency_slots", return_value=[]), \
         patch.object(M, "fetch_sourcing_tasks", return_value=[]), \
         patch.object(M, "fetch_review_tasks", return_value=[]), \
         patch.object(M, "fetch_restock_tasks", return_value=[row]), \
         patch.object(M, "fetch_evict_tasks", return_value=[]), \
         patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "github_get_queue", return_value="1"), \
         patch.object(M, "github_put_queue"):
        res2 = M.process_once(FakeDB(), now=NOW, dry=True)

    ok = (sql_ok and res1.get("detected") == ["restock:task-uuid-2"]
          and "restock:task-uuid-2" in (res1.get("new") or [])
          and res2.get("detected") == ["restock:task-uuid-2"] and res2.get("new") == [])
    check("17 24h_window_seen_dedupe", ok, f"sql={sql_ok} r1={res1.get('new')} r2={res2.get('new')}")


def test_state_select_error_aborts():
    """18. 상태 조회 실패 → requested=False, reason=error · tasks insert 0"""
    db = FakeDB(fail_state_select=True)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = (r["requested"] is False and r["reason"] == "error"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("18 state_select_error_aborts", ok, str(r))


def test_long_input_truncation_and_recheck_text():
    """19. 긴 입력 절단 방지 — 탈락 10건·긴 사유 → [CABINET_RESTOCK] JSON 파싱 가능(8건) + 재확인 문구"""
    big = [{"page_id": f"p{i}", "title": "상품명" + str(i) * 20, "reason": "사유" + "가" * 150,
            "link": "https://shop.example/" + str(i) * 10} for i in range(10)]
    db = FakeDB()
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=big, db=db, now=NOW)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    sql = ins[0] if ins else ""
    lits = _sql_lits(sql)
    desc = ""
    for piece in lits:
        if "[CABINET_RESTOCK]" in piece:
            desc = piece
            break
    rowp = {"id": "task-uuid-9",
            "title": "[캐비넷 재입고] 국내(쉼표의자리) — 탈락 10건·보류 0건 · 대기 4건",
            "description": desc}
    p = M._restock_payload(rowp, NOW) if desc else None
    ins_text = p["instruction"] if p else ""
    parsed = None
    try:
        json_part = ins_text.split("[CABINET_RESTOCK] ", 1)[1].split("\n", 1)[0]
        parsed = json.loads(json_part)
    except Exception:  # noqa: BLE001
        parsed = None
    ok = (r["requested"] is True and bool(parsed)
          and parsed.get("need") == 1 and parsed.get("stock", {}).get("usable") == 4
          and len(parsed.get("rejected") or []) == 8
          and "다시 세어" in ins_text and "5건 이상이면 입고 없이" in ins_text
          and "… (생략)" in ins_text)
    check("19 long_input_payload_intact", ok,
          f"len={len(ins_text)} parsed={str(parsed)[:200]} tail={ins_text[-120:]}")


def test_cooldown_pending_within_2h():
    """20. RCW-1: 노션 등록 확인 전(pending) 1시간 경과 → cooldown_pending (재요청 0)"""
    st = {"date": "2026-12-23", "count": 0, "channels": {},
          "pending": {"comma": {"task_id": "t-1", "requested_at": "2026-12-23T12:50:00+09:00", "attempts": 1}}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = (r["requested"] is False and r["reason"] == "cooldown_pending"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("20 cooldown_pending_within_2h", ok, str(r))


def test_retry_after_2h():
    """21. RCW-1: pending 2시간 경과(첫 요청 실패) → 같은 날 1회 재요청 허용 · attempts 2"""
    st = {"date": "2026-12-23", "count": 0, "channels": {},
          "pending": {"comma": {"task_id": "t-1", "requested_at": "2026-12-23T10:50:00+09:00", "attempts": 1}}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    saved = None
    st_sql = [s for s in db.sqls if "insert into public.lab_settings" in s]
    if st_sql:
        try:
            saved = json.loads(_sql_lits(st_sql[-1])[1])
        except Exception:  # noqa: BLE001
            saved = None
    pend = ((saved or {}).get("pending") or {}).get("comma") or {}
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    ok = (r["requested"] is True and len(ins) == 1 and pend.get("attempts") == 2
          and (saved or {}).get("count") == 0 and (saved or {}).get("channels") == {})
    check("21 retry_after_2h", ok, f"{r} saved={str(saved)[:200]}")


def test_retry_cap_same_day():
    """22. RCW-1: pending attempts 2 (재요청까지 쓴 뒤) → retry_cap (같은 날 최대 2회)"""
    st = {"date": "2026-12-23", "count": 0, "channels": {},
          "pending": {"comma": {"task_id": "t-2", "requested_at": "2026-12-23T09:00:00+09:00", "attempts": 2}}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW)
    ok = (r["requested"] is False and r["reason"] == "retry_cap"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("22 retry_cap_same_day", ok, str(r))


def test_mark_registered_counts_cooldown():
    """23. RCW-1: mark_registered(노션 TASK 등록 성공) → channels·count 기록 · 이후 cooldown_same_day"""
    st = {"date": "2026-12-23", "count": 0, "channels": {},
          "pending": {"comma": {"task_id": "11111111-2222-3333-4444-555555555555",
                              "requested_at": "2026-12-23T13:40:00+09:00", "attempts": 1}}}
    db = FakeDB(state=st)
    res = R.mark_registered("11111111-2222-3333-4444-555555555555", "TASK-340", now=NOW, db=db)
    st_sql = [s for s in db.sqls if "insert into public.lab_settings" in s]
    saved = json.loads(_sql_lits(st_sql[-1])[1]) if st_sql else {}
    ok1 = (res.get("updated") is True and res.get("channel") == "comma" and res.get("count") == 1
           and saved.get("channels", {}).get("comma") == "2026-12-23T13:50:00+09:00"
           and saved.get("pending") == {} and saved.get("count") == 1 and saved.get("last_task_no") == "TASK-340")
    db2 = FakeDB(state=saved)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=4)):
        r2 = R.request_restock("comma", rejected=REJ, db=db2, now=NOW)
    ok = ok1 and r2["requested"] is False and r2["reason"] == "cooldown_same_day"
    check("23 mark_registered_counts_cooldown", ok, f"{res} saved={str(saved)[:200]} r2={r2}")


def test_mark_registered_unknown_noop():
    """24. RCW-1: pending 에 없는 task_id → not_pending (상태 변경 0)"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "x"}, "pending": {}}
    db = FakeDB(state=st)
    res = R.mark_registered("nope", "TASK-999", now=NOW, db=db)
    ok = (res.get("updated") is False and res.get("reason") == "not_pending"
          and not any("insert into public.lab_settings" in s for s in db.sqls))
    check("24 mark_registered_unknown_noop", ok, str(res))


def test_trigger_calls_mark_registered():
    """25. RCW-1: mw_moa_trigger._register_new 이 노션 등록 성공 뒤 mark_registered 를 부른다"""
    src = open(HERE / "mw_moa_trigger.py", encoding="utf-8").read()
    i = src.find("from mw_restock import mark_registered")
    ok = (i > 0 and 'candidate["kind"] == "restock"' in src[max(0, i - 400):i]
          and "mark_registered(candidate[\"task_id\"], task_no" in src)
    check("25 trigger_calls_mark_registered", ok, f"i={i}")


def test_again_too_soon():
    """26. RCW-1 v1.1: again=True 다시 요청 — 직전 요청 40분 미만이면 again_too_soon"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T11:00:00+09:00"},
          "pending": {}, "last_request_at": {"comma": "2026-12-23T13:40:00+09:00"}, "nudge_counts": {}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ok = (r["requested"] is False and r["reason"] == "again_too_soon"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("26 again_too_soon", ok, str(r))


def test_again_allowed_after_gap():
    """27. RCW-1 v1.2: 등록된 채널도 30분 지났으면 again=True 다시 요청 허용 · last_request 에 base/target 기록"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T11:00:00+09:00"},
          "pending": {}, "last_request_at": {"comma": "2026-12-23T13:05:00+09:00"}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1, commafinds=0)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    st_sql = [s for s in db.sqls if "insert into public.lab_settings" in s]
    saved = json.loads(_sql_lits(st_sql[-1])[1]) if st_sql else {}
    lr = saved.get("last_request") or {}
    ok = (r["requested"] is True
          and lr.get("base") == {"dom": 1, "ovr": 0} and lr.get("target") == {"dom": 5, "ovr": 5}
          and lr.get("again") is True and lr.get("channel") == "comma" and lr.get("need") == 4
          and saved.get("last_request_at", {}).get("comma") == "2026-12-23T13:50:00+09:00"
          and saved.get("pending", {}).get("comma", {}).get("again") is True
          and saved.get("count") == 1 and "comma" in (saved.get("channels") or {}))
    check("27 again_allowed_after_gap", ok, f"{r} saved={str(saved)[:300]}")


def test_again_ignores_registered_channel():
    """28. RCW-1 v1.2: 등록 성공한 채널(cooldown_same_day)도 again=True 는 통과(횟수 상한은 회차당 재요청 횟수로만)"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T11:00:00+09:00"},
          "pending": {}, "last_request_at": {"comma": "2026-12-23T13:10:00+09:00"}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=2, commafinds=0)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    ok = r["requested"] is True and len(ins) == 1 and r.get("need") == 3
    check("28 again_ignores_registered_channel", ok, str(r))


def test_again_pending_cooldown():
    """29. RCW-1 v1.1: 전달 대기(pending) 2시간 미만이면 again=True 도 cooldown_pending"""
    st = {"date": "2026-12-23", "count": 0, "channels": {},
          "pending": {"comma": {"task_id": "t-1", "requested_at": "2026-12-23T12:50:00+09:00", "attempts": 1}},
          "last_request_at": {"comma": "2026-12-23T12:50:00+09:00"}, "nudge_counts": {}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ok = (r["requested"] is False and r["reason"] == "cooldown_pending"
          and not any("insert into public.tasks" in s for s in db.sqls))
    check("29 again_pending_cooldown", ok, str(r))


def test_again_supersede_markers():
    """30. RCW-1 v1.3 (뮤즈 TASK-341 필수 보완 2): 다시 요청 제목·본문에 '이전 요청 대체 · 한 결과 페이지' 표기"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T11:00:00+09:00"},
          "pending": {}, "last_request_at": {"comma": "2026-12-23T13:10:00+09:00"},
          "last_task_ids": {"comma": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"},
          "last_ats": {"comma": "2026-12-23T13:10:00+09:00"}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1, commafinds=0)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    sql = ins[0] if ins else ""
    ok = (r["requested"] is True and "[캐비넷 재입고·재요청]" in sql and "이전 요청 대체" in sql
          and "한 결과 페이지" in sql and "재요청(독려)" in sql and "직전 task #aaaaaaaa" in sql
          and "대체품 4건" in sql)
    check("30 again_supersede_markers", ok, sql[:400])


def test_restock_payload_strips_again_prefix():
    """31. RCW-2 v1.3: 제목 '[캐비넷 재입고·재요청] …' 도 접두어가 벗겨져 노션 제목이 깔끔하다"""
    row = {"id": "task-uuid-2",
           "title": "[캐비넷 재입고·재요청] 직구(쉼표 직구템) — 대체품 5건 (대기 0건 · 이전 요청 대체)",
           "description": "[뮤즈 캐비넷 재입고 요청]\n[CABINET_RESTOCK] {\"channel\": \"commafinds\"}", "status": "pending"}
    p = M._restock_payload(row, NOW)
    ok = (bool(p) and p["title"] == "[뮤즈 캐비넷 재입고] 직구(쉼표 직구템) — 대체품 5건 (대기 0건 · 이전 요청 대체)"
          and p["key"] == "restock:task-uuid-2")
    check("31 restock_payload_strips_again_prefix", ok, str(p.get("title") if p else None))


def test_again_prev_ref_channel_specific():
    """32. RCW-1 v1.4 (뮤즈 TASK-342 필수 보완 1): 두 채널 연속 again — 각 본문이 자기 채널의 직전 task 만 가리킨다"""
    st = {"date": "2026-12-23", "count": 2, "channels": {"comma": "x", "commafinds": "y"}, "pending": {},
          "last_request_at": {"comma": "2026-12-23T12:00:00+09:00", "commafinds": "2026-12-23T12:00:00+09:00"},
          "last_task_ids": {"comma": "aaaaaaaa-1111-1111-1111-111111111111",
                            "commafinds": "bbbbbbbb-2222-2222-2222-222222222222"},
          "last_ats": {"comma": "2026-12-23T12:00:00+09:00", "commafinds": "2026-12-23T12:00:00+09:00"}}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1, commafinds=0)):
        r1 = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ins1 = [x for x in db.sqls if "insert into public.tasks" in x]
    st_sql1 = [x for x in db.sqls if "insert into public.lab_settings" in x]
    saved1 = json.loads(_sql_lits(st_sql1[-1])[1]) if st_sql1 else {}
    db2 = FakeDB(state=saved1)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1, commafinds=0)):
        r2 = R.request_restock("commafinds", rejected=REJ, db=db2, now=NOW, again=True)
    ins2 = [x for x in db2.sqls if "insert into public.tasks" in x]
    sql1 = ins1[0] if ins1 else ""
    sql2 = ins2[0] if ins2 else ""
    ok = (r1["requested"] is True and r2["requested"] is True
          and "직전 task #aaaaaaaa" in sql1 and "#bbbbbbbb" not in sql1
          and "직전 task #bbbbbbbb" in sql2 and "#aaaaaaaa" not in sql2
          and saved1.get("last_task_ids", {}).get("commafinds") == "bbbbbbbb-2222-2222-2222-222222222222"
          and saved1.get("last_task_ids", {}).get("comma", "").startswith("11111111"))
    check("32 again_prev_ref_channel_specific", ok, f"sql1={sql1[:200]} sql2={sql2[:200]}")


def test_again_prev_ref_omitted_for_legacy_state():
    """33. RCW-1 v1.4: 채널별 기록이 없는 구 상태(last_task_id 전역만) → '직전 task' 참조 생략(틀린 참조 금지)"""
    st = {"date": "2026-12-23", "count": 1, "channels": {"comma": "2026-12-23T11:00:00+09:00"}, "pending": {},
          "last_request_at": {"comma": "2026-12-23T13:10:00+09:00"},
          "last_task_id": "cccccccc-3333-3333-3333-333333333333", "last_at": "2026-12-23T13:10:00+09:00"}
    db = FakeDB(state=st)
    with patch.object(C, "cabinet_mode", return_value=True), \
         patch.object(C, "stock_counts", side_effect=stock(comma=1, commafinds=0)):
        r = R.request_restock("comma", rejected=REJ, db=db, now=NOW, again=True)
    ins = [x for x in db.sqls if "insert into public.tasks" in x]
    sql = ins[0] if ins else ""
    ok = (r["requested"] is True and "직전 요청을 대체합니다" in sql and "직전 task #" not in sql
          and "#cccccccc" not in sql and "한 결과 페이지" in sql)
    check("33 again_prev_ref_omitted_for_legacy_state", ok, sql[:300])


def main():
    tests = [
        test_mode_off,
        test_quiet_window,
        test_stock_above_threshold,
        test_trigger_insert,
        test_state_saved,
        test_cooldown_same_day,
        test_other_channel_same_day,
        test_daily_cap,
        test_next_day_reset,
        test_db_error_swallowed,
        test_no_db_token,
        test_restock_payload,
        test_process_once_detects_restock,
        test_on_restock_flag,
        test_completion_record,
        test_timeout_message,
        test_24h_window_and_seen_dedupe,
        test_state_select_error_aborts,
        test_long_input_truncation_and_recheck_text,
        test_cooldown_pending_within_2h,
        test_retry_after_2h,
        test_retry_cap_same_day,
        test_mark_registered_counts_cooldown,
        test_mark_registered_unknown_noop,
        test_trigger_calls_mark_registered,
        test_again_too_soon,
        test_again_allowed_after_gap,
        test_again_ignores_registered_channel,
        test_again_pending_cooldown,
        test_again_supersede_markers,
        test_restock_payload_strips_again_prefix,
        test_again_prev_ref_channel_specific,
        test_again_prev_ref_omitted_for_legacy_state,
    ]

    for test in tests:
        try:
            test()
        except Exception as e:  # noqa: BLE001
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
