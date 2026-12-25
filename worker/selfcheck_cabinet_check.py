# -*- coding: utf-8 -*-
"""selfcheck_cabinet_check.py — 캐비넷 입고·만료 1회 자동 점검(C1·C2) 오프라인 자체 점검(12항목).

통과 → SELFCHECK OK 12/12 · exit 0, 실패 → FAIL (n건 ...) · exit 1
네트워크·실 DB·실 노션 호출 없음 — 모의 객체(monkeypatch)만 사용한다.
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
import mw_routine_handlers as H  # noqa: E402
import mw_sourcing_selfheal as SH  # noqa: E402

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


KST = timezone(timedelta(hours=9))
TODAY = "2026-12-23"
EXPIRE_REASON = "유효기간 만료(7일 경과)"


def _row(pid, status="대기", channel="comma", valid_until="2026-12-30", title="상품", link="",
         reject_reason=""):
    """mw_cabinet.parse_page() 산출 형태와 같은 최소 행."""
    return {"page_id": pid, "url": "", "created_time": "2026-12-20T00:00:00Z",
            "last_edited_time": "", "title": title, "channel": channel,
            "channel_label": "", "summary": "", "demand": "", "link": link,
            "price": None, "cost": None, "margin_rate": None, "shipping_raw": "",
            "detail_raw": "", "images_raw": "", "image_urls": [], "hook": "",
            "valid_until": valid_until, "status": status, "reject_reason": reject_reason}


def _channels(comma, commafinds):
    return {"date": TODAY, "channels": {"comma": comma, "commafinds": commafinds}}


def _ch(usable, ready=None, duplicate=0, no_date=0, queried=None):
    return {"ready": usable if ready is None else ready, "usable": usable,
            "duplicate": duplicate, "no_date": no_date,
            "queried": queried if queried is not None else usable}


class FakeDB:
    """schedule_runs 이전 기록 조회 + lab_settings upsert 만 흉내 내는 가짜 DB."""

    def __init__(self, prev=None, fail_settings=False):
        self.executed = []
        self.prev = prev            # dict 면 schedule_runs.evidence, None 이면 이전 기록 없음
        self.fail_settings = fail_settings

    def q(self, sql):
        self.executed.append(sql)
        if "from public.schedule_runs" in sql:
            rows = [{"evidence": self.prev}] if isinstance(self.prev, dict) else []
            return [{"rows": rows}]
        if "insert into public.lab_settings" in sql:
            if self.fail_settings:
                raise RuntimeError("lab_settings down")
            return [{"?column?": 1}]
        return []


def _ctx(db):
    return {"db": db, "slot_key": "cabinet-check-0930", "run_date": TODAY,
            "now": datetime(2026, 12, 23, 9, 30, 12, tzinfo=KST)}


def _run_handler(db, sweep, stock, mode=True, reply=None):
    """handle_cabinet_check 1회 호출 — mw_cabinet 3함수·insert_reply 를 모의로 바꾼다."""
    calls = []

    def fake_reply(*args, **kwargs):
        calls.append(args)
        if isinstance(reply, Exception):
            raise reply
        return {"ok": True}

    with patch.object(C, "cabinet_mode", return_value=mode), \
         patch.object(C, "expire_stale", return_value=sweep), \
         patch.object(C, "stock_counts", return_value=stock), \
         patch.object(H, "insert_reply", side_effect=fake_reply), \
         patch.object(SH, "run_daily", return_value={"ok": True, "refreshed": False, "reason": "test",
                                                     "signature": "", "counts": {}}):
        out = H.handle_cabinet_check(_ctx(db))
    return out, calls


def test_expire_filter_and_targets():
    """1. expire_stale 조회 필터·대상 판정·queried 행 수"""
    rows = [
        _row("e1", valid_until="2026-12-16"),                        # 만료 → 탈락
        _row("e2", valid_until="2026-12-18", title="둘째"),           # 만료 → 탈락
        _row("eq", valid_until=TODAY),                               # 오늘 == today → 대상 아님
        _row("fut", valid_until="2026-12-30"),                       # 미래 → 대상 아님
        _row("used", status="사용완료", valid_until="2026-12-01"),      # 사용완료 → 대상 아님
        _row("nodate", valid_until=""),                              # 유효기간 없음 → 대상 아님
    ]
    seen = {}

    def fake_query(filter_body=None, sorts=None, **kw):
        seen["filter"] = filter_body
        return list(rows)

    calls = []
    with patch.object(C, "query", side_effect=fake_query), \
         patch.object(C, "mark_rejected", side_effect=lambda pid, reason="": calls.append((pid, reason))):
        out = C.expire_stale(TODAY)
    want_filter = {"and": [
        {"property": "상태", "select": {"equals": "대기"}},
        {"property": "유효기간", "date": {"before": TODAY}},
    ]}
    ok = (seen.get("filter") == want_filter
          and calls == [("e1", EXPIRE_REASON), ("e2", EXPIRE_REASON)]
          and out.get("ok") is True and out.get("expired_count") == 2
          and out.get("queried") == 6 and out.get("errors") == [])
    check("1 expire_stale 필터·대상·queried", ok, f"calls={calls} out={str(out)[:200]}")


def test_expire_partial_failure():
    """2. expire_stale 부분 실패 — 한 건 실패해도 나머지 계속·ok False·errors 1건"""
    rows = [_row("a", valid_until="2026-12-10"), _row("b", valid_until="2026-12-11"),
            _row("c", valid_until="2026-12-12")]
    calls = []

    def fake_reject(pid, reason=""):
        calls.append(pid)
        if pid == "b":
            raise RuntimeError("PATCH 실패")
        return {"ok": True}

    with patch.object(C, "query", return_value=rows), \
         patch.object(C, "mark_rejected", side_effect=fake_reject):
        out = C.expire_stale(TODAY)
    ok = (calls == ["a", "b", "c"] and out.get("ok") is False and len(out.get("errors") or []) == 1
          and out.get("expired_count") == 2 and out["errors"][0]["page_id"] == "b")
    check("2 expire_stale 부분 실패", ok, f"calls={calls} out={str(out)[:200]}")


def test_expire_query_exception():
    """3. expire_stale 조회 예외 — query 예외를 그대로 던진다"""
    with patch.object(C, "query", side_effect=RuntimeError("notion down")):
        try:
            C.expire_stale(TODAY)
            raised = False
        except RuntimeError as error:
            raised = "notion down" in str(error)
    check("3 expire_stale 조회 예외 전파", raised, "RuntimeError가 올라오지 않음")


def test_stock_counts():
    """4. stock_counts — 30일 중복 제외 usable + 유효기간 빈 대기 행 no_date + queried"""
    comma_ready = [_row("c1", title="중복상품", valid_until="2026-12-30"),
                   _row("c2", title="새상품", valid_until="2026-12-31")]
    comma_all = comma_ready + [_row("c3", title="날짜없음", valid_until="")]

    def fake_query_ready(channel, today=None):
        return list(comma_ready) if channel == "comma" else []

    def fake_query(filter_body=None, **kw):
        flt = json.dumps(filter_body or {}, ensure_ascii=False)
        if "쉼표의자리" in flt:
            return list(comma_all)
        return []

    with patch.object(C, "recent_duplicates", return_value=({"중복상품"}, set())), \
         patch.object(C, "query_ready", side_effect=fake_query_ready), \
         patch.object(C, "query", side_effect=fake_query):
        out = C.stock_counts(TODAY)
    chs = out.get("channels") or {}
    ok = (chs.get("comma") == {"ready": 2, "usable": 1, "duplicate": 1, "no_date": 1, "queried": 3}
          and chs.get("commafinds") == {"ready": 0, "usable": 0, "duplicate": 0, "no_date": 0, "queried": 0})
    check("4 stock_counts usable·duplicate·no_date·queried", ok, f"out={str(out)[:260]}")


def test_skipped_when_mode_off():
    """5. handle_cabinet_check — CABINET_MODE 꺼짐 → skipped·노션/알림/DB 0회"""
    db = FakeDB()
    called = []
    with patch.object(C, "cabinet_mode", return_value=False), \
         patch.object(C, "expire_stale", side_effect=lambda **k: called.append("expire")), \
         patch.object(C, "stock_counts", side_effect=lambda **k: called.append("stock")), \
         patch.object(H, "insert_reply", side_effect=lambda *a, **k: called.append("reply")):
        out = H.handle_cabinet_check(_ctx(db))
    ok = (out.get("status") == "skipped" and out.get("evidence", {}).get("cabinet_mode") is False
          and called == [] and db.executed == [])
    check("5 mode 꺼짐 → skipped(호출 0)", ok, f"out={str(out)[:160]} db={db.executed[:2]}")


def test_normal_silent():
    """6. 정상(국내 2·직구 1·만료 1) → done·알림 0·evidence(stock·query_rows·checked_at +09:00)"""
    sweep = {"ok": True, "date": TODAY, "expired": [{"page_id": "e1", "title": "t", "channel": "comma",
             "valid_until": "2026-12-16"}], "expired_count": 1, "errors": [], "queried": 7}
    stock = _channels(_ch(2, queried=2), _ch(1, queried=1))
    db = FakeDB()
    out, calls = _run_handler(db, sweep, stock)
    ev = out.get("evidence") or {}
    upsert = [s for s in db.executed if "cabinet.stock" in s]
    ok = (out.get("status") == "done" and calls == []
          and ev.get("stock") == {"comma": 2, "commafinds": 1}
          and ev.get("expired_count") == 1 and ev.get("alerted") is False
          and str(ev.get("checked_at") or "").endswith("+09:00")
          and ev.get("query_rows") == {"expire": 7, "comma": 2, "commafinds": 1}
          and "쉼표의자리 2건" in (out.get("note") or "") and "쉼표 직구템 1건" in (out.get("note") or "")
          and ev.get("failure_class") == ""
          and len(upsert) == 1 and "on conflict (key) do update" in upsert[0])
    check("6 정상 → done·알림 0·evidence", ok, f"out={str(out)[:300]} calls={calls} upsert={len(upsert)}")


def test_shortage_alert_once():
    """7. 재고 부족(국내 0·직구 1) → insert_reply 1회·ruda·쉬운 한글 / 둘 다 0건도 1회"""
    sweep = {"ok": True, "date": TODAY, "expired": [], "expired_count": 0, "errors": [], "queried": 1}
    stock = _channels(_ch(0, queried=0), _ch(1, queried=1))
    out, calls = _run_handler(FakeDB(), sweep, stock)
    ev = out.get("evidence") or {}
    text = calls[0][2] if calls and len(calls[0]) > 2 else ""
    ok = (out.get("status") == "done" and len(calls) == 1 and calls[0][1] == "ruda"
          and "재고 부족" in text and "쉼표의자리" in text
          and "comma" not in text and "cabinet" not in text and "stock" not in text
          and ev.get("shortage") == ["comma"] and ev.get("alerted") is True)
    stock_both = _channels(_ch(0), _ch(0))
    out2, calls2 = _run_handler(FakeDB(), sweep, stock_both)
    ok2 = (len(calls2) == 1 and (out2.get("evidence") or {}).get("shortage") == ["comma", "commafinds"]
           and (out2.get("evidence") or {}).get("alerted") is True)
    check("7 재고 부족 알림 1회", ok and ok2, f"calls={len(calls)} text={text[:120]} ev={str(ev)[:160]}")


def test_sweep_partial():
    """8. 만료 정리 부분 실패 → partial·transient·cabinet_expire_partial"""
    sweep = {"ok": False, "date": TODAY, "expired": [], "expired_count": 0,
             "errors": [{"page_id": "x", "error": "boom"}], "queried": 1}
    out, calls = _run_handler(FakeDB(), sweep, _channels(_ch(2), _ch(1)))
    ev = out.get("evidence") or {}
    ok = (out.get("status") == "partial" and ev.get("failure_class") == "transient"
          and ev.get("fail_cause") == "cabinet_expire_partial" and calls == []
          and "만료 정리 실패 1건" in (out.get("note") or ""))
    check("8 만료 부분 실패 → partial+transient", ok, f"out={str(out)[:220]}")


def test_registered_and_settings_failure_tolerated():
    """9. HANDLERS 등록 + lab_settings upsert 1회(+09:00) · db.q 예외에도 done 유지"""
    sweep = {"ok": True, "date": TODAY, "expired": [], "expired_count": 0, "errors": [], "queried": 1}
    stock = _channels(_ch(1, queried=1), _ch(1, queried=1))
    db = FakeDB(fail_settings=True)
    out, calls = _run_handler(db, sweep, stock)
    upsert = [s for s in db.executed if "cabinet.stock" in s]
    ok = (H.HANDLERS.get("cabinet_check") is H.handle_cabinet_check
          and len(upsert) == 1 and "'cabinet.stock'" in upsert[0]
          and "on conflict (key) do update" in upsert[0] and "+09:00" in upsert[0]
          and out.get("status") == "done")
    check("9 HANDLERS 등록·upsert·기록 실패에도 done", ok, f"out={str(out)[:200]} upsert={len(upsert)}")


def test_retry_no_duplicate_alert():
    """10. 재시도(partial)와 재고 0건 겹침 → 알림 최대 1회(2차 재시도에서 재발송 0)"""
    sweep_bad = {"ok": False, "date": TODAY, "expired": [], "expired_count": 0,
                 "errors": [{"page_id": "x", "error": "boom"}], "queried": 1}
    sweep_ok = {"ok": True, "date": TODAY, "expired": [], "expired_count": 0, "errors": [], "queried": 1}
    stock = _channels(_ch(0, queried=0), _ch(1, queried=1))
    db1 = FakeDB()
    out1, calls1 = _run_handler(db1, sweep_bad, stock)
    ev1 = out1.get("evidence") or {}
    first_ok = (out1.get("status") == "partial" and len(calls1) == 1 and ev1.get("alerted") is True
                and ev1.get("fail_cause") == "cabinet_expire_partial")
    db2 = FakeDB(prev={"alerted": True})
    out2, calls2 = _run_handler(db2, sweep_ok, stock)
    ev2 = out2.get("evidence") or {}
    second_ok = (out2.get("status") == "done" and calls2 == [] and ev2.get("alerted") is True
                 and ev2.get("failure_class") == "")
    check("10 재시도 중복 알림 방지(최대 1회)", first_ok and second_ok,
          f"1차 calls={len(calls1)} out1={str(out1)[:160]} / 2차 calls={len(calls2)} out2={str(out2)[:160]}")


def test_alert_save_failure_retry():
    """11. insert_reply 저장 실패 → alerted False·partial·cabinet_alert_failed → 재시도 성공 시 alerted True"""
    sweep_ok = {"ok": True, "date": TODAY, "expired": [], "expired_count": 0, "errors": [], "queried": 1}
    stock = _channels(_ch(0, queried=0), _ch(1, queried=1))
    db1 = FakeDB()
    out1, calls1 = _run_handler(db1, sweep_ok, stock, reply=RuntimeError("db down"))
    ev1 = out1.get("evidence") or {}
    first_ok = (out1.get("status") == "partial" and ev1.get("alerted") is False
                and ev1.get("failure_class") == "transient" and ev1.get("fail_cause") == "cabinet_alert_failed"
                and len(calls1) == 1)
    db2 = FakeDB(prev={"alerted": False})
    out2, calls2 = _run_handler(db2, sweep_ok, stock)
    ev2 = out2.get("evidence") or {}
    second_ok = (out2.get("status") == "done" and len(calls2) == 1 and ev2.get("alerted") is True)
    check("11 알림 저장 실패 → alerted False·재시도", first_ok and second_ok,
          f"out1={str(out1)[:200]} / out2={str(out2)[:160]}")


def test_no_date_count_and_mention():
    """12. 유효기간 빈 대기 행 — evidence.no_date·note 병기 + 부족 알림 문구 병기"""
    sweep = {"ok": True, "date": TODAY, "expired": [], "expired_count": 0, "errors": [], "queried": 2}
    stock = _channels(_ch(1, queried=4, no_date=1), _ch(1, queried=1))
    out, calls = _run_handler(FakeDB(), sweep, stock)
    ev = out.get("evidence") or {}
    ok1 = (calls == [] and ev.get("no_date") == {"comma": 1, "commafinds": 0}
           and ev.get("no_date_total") == 1 and "유효기간 빈 대기 1건" in (out.get("note") or ""))
    stock_short = _channels(_ch(0, queried=4, no_date=1), _ch(1, queried=1))
    out2, calls2 = _run_handler(FakeDB(), sweep, stock_short)
    text = calls2[0][2] if calls2 and len(calls2[0]) > 2 else ""
    ok2 = (len(calls2) == 1 and "유효기간이 비어 있는 대기 상품 1건" in text)
    check("12 유효기간 빈 대기 행 표시", ok1 and ok2, f"out={str(out)[:180]} alert={text[:120]}")


def main():
    tests = [
        test_expire_filter_and_targets,
        test_expire_partial_failure,
        test_expire_query_exception,
        test_stock_counts,
        test_skipped_when_mode_off,
        test_normal_silent,
        test_shortage_alert_once,
        test_sweep_partial,
        test_registered_and_settings_failure_tolerated,
        test_retry_no_duplicate_alert,
        test_alert_save_failure_retry,
        test_no_date_count_and_mention,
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
