# -*- coding: utf-8 -*-
"""selfcheck_partner_stats.py — 관제실 상단 ③ 알리 제휴 실적 자동 동기화 자체 점검 (2026-12-26 TOP4).

· 미국 서부 시간(PST/PDT · 서머타임) · 179일 창 · status 4종 병합 · sub_order_id 중복 제거
· estimated_paid_commission USD 합산 · Invalid 제외 · 정산 완료 금액 · 405(빈 결과) 정상 처리
· 오류·타임아웃·키 없음 → 아무것도 쓰지 않고 기존 값 유지(fail-safe)
· 최신 스냅샷 payload.partners.aliexpress 교체(jsonb_set) + lab_settings 사본
· handle_dashboard(dash-0900/1400/2000) 연결 — 동기화가 실패해도 대시보드는 done
DB·네트워크·외부패키지 없이 `python selfcheck_partner_stats.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import hashlib
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_core  # noqa: E402
import mw_partner_stats as PS  # noqa: E402
import mw_routine_handlers as RH  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def order(sid, status, paid, fin=None):
    return {"sub_order_id": sid, "order_id": sid, "order_status": status,
            "estimated_paid_commission": paid, "estimated_finished_commission": fin}


# 실측 6건 (2026-12-26 11:50 KST): Payment Completed 4건(5·21·57·1548¢) + Buyer Confirmed Receipt 2건(10·56¢)
LIVE_ORDERS = [
    order("1001", "Payment Completed", 5),
    order("1002", "Payment Completed", 21),
    order("1003", "Payment Completed", 57),
    order("1004", "Payment Completed", 1548),
    order("2001", "Buyer Confirmed Receipt", 10, 10),
    order("2002", "Buyer Confirmed Receipt", 56, 56),
]

# ================================================================ 1) 미국 서부 시간(PST/PDT) · 179일 창
winter = PS.pst_now(datetime(2026, 12, 26, 11, 40, tzinfo=KST))     # KST 11:40 → UTC 02:40 → PST 18:40(전날)
check("pst_now 겨울(PST -8): 12-26 11:40 KST → 12-25 18:40", winter == datetime(2026, 12, 25, 18, 40), str(winter))
summer = PS.pst_now(datetime(2026, 7, 1, 10, 0, tzinfo=KST))        # KST 10:00 → UTC 01:00 → PDT 18:00(전날)
check("pst_now 여름(PDT -7): 7-01 10:00 KST → 6-30 18:00", summer == datetime(2026, 6, 30, 18, 0), str(summer))
check("서머타임 시작 경계 2026-03-08 09:59 UTC → PST · 10:00 UTC → PDT",
      PS._us_dst(datetime(2026, 3, 8, 9, 59, tzinfo=timezone.utc)) is False
      and PS._us_dst(datetime(2026, 3, 8, 10, 0, tzinfo=timezone.utc)) is True)
check("서머타임 종료 경계 2026-11-01 08:59 UTC → PDT · 09:00 UTC → PST",
      PS._us_dst(datetime(2026, 11, 1, 8, 59, tzinfo=timezone.utc)) is True
      and PS._us_dst(datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)) is False)
st, en = PS.window(datetime(2026, 12, 26, 11, 40, tzinfo=KST))
d1 = datetime.strptime(st, "%Y-%m-%d %H:%M:%S")
d2 = datetime.strptime(en, "%Y-%m-%d %H:%M:%S")
check("window 179일 창 · 형식 YYYY-MM-DD HH:MM:SS", (d2 - d1) == timedelta(days=179) and len(st) == 19 and len(en) == 19,
      f"{st} ~ {en}")
check("window end = pst_now(now)", en == "2026-12-25 18:40:00", en)
check("WINDOW_DAYS 179 (API 최대 180일 안쪽)", PS.WINDOW_DAYS == 179 and PS.PAGE_SIZE == 50)
check("status 4종 고정", PS.ALI_STATUSES == ("Completed Settlement", "Buyer Confirmed Receipt",
                                             "Payment Completed", "Invalid"))

# ================================================================ 2) summarize — 실측 6건 → $16.97 · 정산 전
s = PS.summarize(LIVE_ORDERS)
check("실측 6건: orders 6 · est 16.97 · settled 0", s["orders"] == 6 and s["est_usd"] == 16.97 and s["settled_usd"] == 0.0,
      str(s))
p = PS.build_payload(s, datetime(2026, 12, 26, 14, 0, 5, tzinfo=KST))
check("build_payload 모양 — est_usd·orders·settled_usd·note·updated_at·source",
      p["est_usd"] == 16.97 and p["orders"] == 6 and p["settled_usd"] == 0.0 and p["note"] == "정산 전"
      and p["updated_at"] == "2026-12-26T14:00:05+09:00" and p["source"] == PS.METHOD == "aliexpress.affiliate.order.list",
      str(p))
check("build_payload 에 external_clicks 없음(외부 클릭 API 없음 — 옛 수동값 제거)", "external_clicks" not in p)

# Invalid 제외
s_inv = PS.summarize(LIVE_ORDERS + [order("9", "Invalid", 999, 999)])
check("Invalid 주문은 건수·금액에서 제외", s_inv["orders"] == 6 and s_inv["est_usd"] == 16.97 and s_inv["invalid"] == 1,
      str(s_inv))

# Completed Settlement → 정산 완료 금액
s_set = PS.summarize(LIVE_ORDERS + [order("3001", "Completed Settlement", 500, 500)])
check("Completed Settlement 1건(500¢): orders 7 · est 21.97 · settled 5.00",
      s_set["orders"] == 7 and s_set["est_usd"] == 21.97 and s_set["settled_usd"] == 5.0
      and s_set["settled_orders"] == 1, str(s_set))
p_set = PS.build_payload(s_set, datetime(2026, 12, 26, 14, 0, 5, tzinfo=KST))
check("정산 완료가 있으면 note = '정산 완료 $5.00'", p_set["note"] == "정산 완료 $5.00", p_set["note"])

# sub_order_id 중복 — 같은 주문이 두 status 로 오면 높은 단계 하나만
dup = [order("5001", "Payment Completed", 100), order("5001", "Completed Settlement", 100, 100)]
s_dup = PS.summarize(dup)
check("sub_order_id 중복: 1건으로 합쳐 합산 1회($1.00 · 정산 $1.00)",
      s_dup["orders"] == 1 and s_dup["est_usd"] == 1.0 and s_dup["settled_usd"] == 1.0, str(s_dup))
check("중복 시 높은 단계(Completed Settlement) 유지", PS._status_of(PS.merge_orders(dup)[0]) == "Completed Settlement")
check("중복 역순으로 와도 높은 단계 유지",
      PS._status_of(PS.merge_orders(list(reversed(dup)))[0]) == "Completed Settlement"
      and PS.summarize(list(reversed(dup)))["settled_usd"] == 1.0)

# 값 모양 방어 — 문자열 센트 · None · 빈 주문
s_str = PS.summarize([order("6001", "Payment Completed", "57"), order("6002", "Payment Completed", None),
                      {"order_status": "Payment Completed"}])
check("문자열 센트·None·sub_order_id 없음 방어", s_str["orders"] == 2 and s_str["est_usd"] == 0.57, str(s_str))
check("빈 목록 → 0건 0.00", PS.summarize([]) == {"orders": 0, "est_usd": 0.0, "settled_usd": 0.0,
                                                  "settled_orders": 0, "invalid": 0})
check("_cents 방어(' 12 ', 'abc', None)", PS._cents(" 12 ") == 12 and PS._cents("abc") == 0 and PS._cents(None) == 0)

# ================================================================ 3) fetch_orders — status 4종 · 405 빈 결과 · 쪽 넘김 · 오류 시 전체 실패
def mk_call(script):
    """script: (status, page_no) -> 응답 dict. 호출 기록을 남긴다."""
    calls = []

    def call(method, extra):
        calls.append((method, dict(extra)))
        key = (extra.get("status"), int(extra.get("page_no") or 1))
        return script(key, extra)
    return call, calls


def ok_res(orders, total_page=1):
    return {"ok": True, "empty": False, "resp_code": 200, "msg": "Call succeeds",
            "result": {"orders": {"order": orders}, "total_record_count": len(orders),
                       "total_page_no": total_page, "current_record_count": len(orders)}}


def empty_res():
    return {"ok": True, "empty": True, "resp_code": 405, "msg": "The result is empty", "result": {}}


def _script(key, extra):
    st, pg = key
    if st == "Payment Completed" and pg == 1:
        return ok_res(LIVE_ORDERS[:4])
    if st == "Buyer Confirmed Receipt":
        return ok_res(LIVE_ORDERS[4:])
    return empty_res()


call, calls = mk_call(_script)
res = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=call)
check("fetch_orders 4종 합계 6건 · $16.97", res["ok"] and len(res["orders"]) == 6
      and PS.summarize(res["orders"])["est_usd"] == 16.97, str(res)[:200])
check("fetch_orders status 4종 모두 조회(405 는 정상 0건)", len(calls) == 4
      and [c[1]["status"] for c in calls] == list(PS.ALI_STATUSES), str([c[1]["status"] for c in calls]))
first_extra = calls[0][1]
check("요청 조건 — start_time·end_time·page_size 50·page_no 1·locale_site global",
      first_extra.get("start_time") == "2026-06-29 18:40:00" and first_extra.get("end_time") == "2026-12-25 18:40:00"
      and str(first_extra.get("page_size")) == "50" and str(first_extra.get("page_no")) == "1"
      and first_extra.get("locale_site") == "global", str(first_extra))
check("method = aliexpress.affiliate.order.list", calls[0][0] == "aliexpress.affiliate.order.list")
check("status_counts 기록(405 두 종은 0)", res["status_counts"] == {"Completed Settlement": 0, "Buyer Confirmed Receipt": 2,
                                                              "Payment Completed": 4, "Invalid": 0}, str(res["status_counts"]))


def _paged(key, extra):
    st, pg = key
    if st == "Payment Completed" and pg == 1:
        return ok_res(LIVE_ORDERS[:2], total_page=2)
    if st == "Payment Completed" and pg == 2:
        return ok_res(LIVE_ORDERS[2:4], total_page=2)
    if st == "Buyer Confirmed Receipt":
        return ok_res(LIVE_ORDERS[4:], total_page=1)
    return empty_res()


call2, calls2 = mk_call(_paged)
res2 = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=call2)
check("쪽 넘김(total_page_no 2) — 2쪽까지 읽어 6건", res2["ok"] and len(res2["orders"]) == 6 and res2["pages"] == 3
      and len(calls2) == 5, f"n={len(calls2)} pages={res2.get('pages')}")


def _paged_dup(key, extra):
    st, pg = key
    if st == "Payment Completed" and pg == 1:
        return ok_res([LIVE_ORDERS[0]], total_page=2)
    if st == "Payment Completed" and pg == 2:
        return ok_res([LIVE_ORDERS[0]], total_page=2)   # 같은 주문이 다음 쪽에 또
    if st == "Buyer Confirmed Receipt":
        return ok_res([], total_page=1)
    return empty_res()


res_dup = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=mk_call(_paged_dup)[0])
check("쪽 사이 중복 sub_order_id 도 1건", res_dup["ok"] and len(res_dup["orders"]) == 1)


def _one_fail(key, extra):
    if key[0] == "Buyer Confirmed Receipt":
        return {"ok": False, "error": "resp_code:500:System error"}
    return _script(key, extra)


res_fail = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=mk_call(_one_fail)[0])
check("한 status 라도 오류면 전체 실패(부분 합계 금지)", res_fail["ok"] is False
      and "resp_code:500" in str(res_fail.get("error")) and not res_fail.get("orders"), str(res_fail))

# 쪽 상한 — total_page_no 가 MAX_PAGES 를 넘으면 남은 쪽을 버린 부분 합계가 되므로 전체 실패(fail-safe)
calls_page = []


def _endless(method, extra):
    calls_page.append(extra.get("page_no"))
    return ok_res([order("7" + str(len(calls_page)), "Payment Completed", 1)], total_page=PS.MAX_PAGES + 1)


res_cap = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=_endless)
check("쪽 상한 초과(total_page_no 21) → 전체 실패 · 부분 합계 없음", res_cap["ok"] is False
      and "too_many_pages" in str(res_cap.get("error")) and not res_cap.get("orders")
      and len(calls_page) == 1, f"{str(res_cap)[:120]} calls={len(calls_page)}")


def _no_total(key, extra):
    r = _script(key, extra)
    if r.get("ok") and not r.get("empty"):
        r = dict(r)
        r["result"] = {k: v for k, v in r["result"].items() if k != "total_page_no"}
    return r


res_nt = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=mk_call(_no_total)[0])
check("total_page_no 없음 → 쪽 수 확정 불가로 전체 실패", res_nt["ok"] is False
      and "bad_total_page_no" in str(res_nt.get("error")), str(res_nt)[:120])


def _bad_total(key, extra):
    r = _script(key, extra)
    if r.get("ok") and not r.get("empty"):
        r = dict(r)
        r["result"] = dict(r["result"], total_page_no="abc")
    return r


res_bt = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=mk_call(_bad_total)[0])
check("total_page_no 이상값 → 전체 실패", res_bt["ok"] is False and "bad_total_page_no" in str(res_bt.get("error")),
      str(res_bt)[:120])


def _empty_before_last(key, extra):
    st, pg = key
    if st == "Payment Completed" and pg == 1:
        return ok_res([], total_page=2)
    if st == "Payment Completed" and pg == 2:
        return ok_res(LIVE_ORDERS[:4], total_page=2)
    if st == "Buyer Confirmed Receipt":
        return ok_res(LIVE_ORDERS[4:], total_page=1)
    return empty_res()


res_eb = PS.fetch_orders(now=datetime(2026, 12, 26, 11, 40, tzinfo=KST), call=mk_call(_empty_before_last)[0])
check("중간 쪽이 비었는데 뒤 쪽이 남음 → 전체 실패", res_eb["ok"] is False
      and "empty_page_before_last" in str(res_eb.get("error")), str(res_eb)[:120])

# ================================================================ 4) _classify — 200 · 405 · 400 · error_response · 깨진 응답
c200 = PS._classify({"aliexpress_affiliate_order_list_response": {"resp_result": {
    "resp_code": 200, "resp_msg": "Call succeeds", "result": {"orders": {"order": []}}}}})
check("_classify 200 → ok", c200["ok"] is True and c200["empty"] is False and c200["resp_code"] == 200)
c405 = PS._classify({"aliexpress_affiliate_order_list_response": {"resp_result": {
    "resp_code": 405, "resp_msg": "The result is empty"}}})
check("_classify 405 → ok + empty(정상 0건)", c405["ok"] is True and c405["empty"] is True and c405["resp_code"] == 405)
c400 = PS._classify({"aliexpress_affiliate_order_list_response": {"resp_result": {
    "resp_code": 400, "resp_msg": "The time span beyond 180 days"}}})
check("_classify 400 → 실패", c400["ok"] is False and "resp_code:400" in c400["error"], str(c400))
cerr = PS._classify({"error_response": {"code": "InsufficientPermission", "msg": "App does not have permission"}})
check("_classify error_response → 실패", cerr["ok"] is False and cerr["error"].startswith("error_response:InsufficientPermission"),
      str(cerr))
check("_classify 이상한 응답 → 실패", PS._classify({})["ok"] is False and PS._classify("x")["ok"] is False
      and PS._classify({"foo": {"resp_result": {"resp_code": 200}}})["ok"] is False)

# ================================================================ 5) 서명·환경변수
par = PS._ali_params(PS.METHOD, {"status": "Payment Completed", "page_no": 1, "empty": "", "none": None},
                     "key123", 1700000000000)
check("_ali_params 공통 6종 + 조건(빈 값 제외)",
      par["method"] == PS.METHOD and par["app_key"] == "key123" and par["timestamp"] == "1700000000000"
      and par["sign_method"] == "md5" and par["v"] == "2.0" and par["format"] == "json"
      and par["status"] == "Payment Completed" and par["page_no"] == "1"
      and "empty" not in par and "none" not in par, str(par))
want_sign = hashlib.md5(("sec" + "".join(k + v for k, v in sorted(par.items())) + "sec").encode()).hexdigest().upper()
check("ali_sign md5 대문자 서명 규칙", PS.ali_sign(par, "sec") == want_sign)

_old_key, _old_sec = os.environ.pop("ALIEXPRESS_APP_KEY", ""), os.environ.pop("ALIEXPRESS_APP_SECRET", "")
try:
    noenv = PS._ali_call(PS.METHOD, {"status": "Payment Completed"})
finally:
    if _old_key:
        os.environ["ALIEXPRESS_APP_KEY"] = _old_key
    if _old_sec:
        os.environ["ALIEXPRESS_APP_SECRET"] = _old_sec
check("키 없음 → api_not_configured(실패 처리)", noenv["ok"] is False and noenv["error"] == "api_not_configured")


# ================================================================ 6) sync_aliexpress — 최신 스냅샷 교체 · fail-safe
class FakeDB:
    """traffic_snapshots 최신 id · update(쓴 updated_at 기억) · 되읽기 확인 · lab_settings 사본을 흉내낸다."""

    def __init__(self, snap="11111111-2222-3333-4444-555555555555", snap_rows=None, fail_lab=False, fail_upd=False,
                 verify_bad=False, verify_empty=False, verify_raise=False):
        self.snap = snap
        self.snap_rows = snap_rows
        self.fail_lab = fail_lab
        self.fail_upd = fail_upd
        self.verify_bad = verify_bad
        self.verify_empty = verify_empty
        self.verify_raise = verify_raise
        self.stored_updated_at = ""
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if s.startswith("select id::text as id from public.traffic_snapshots"):
            if self.snap_rows is not None:
                return self.snap_rows
            return [{"id": self.snap}] if self.snap else []
        if s.startswith("update public.traffic_snapshots"):
            if self.fail_upd:
                raise RuntimeError("HTTP 544")
            m = re.search(r'"updated_at": "([^"]+)"', sql)
            if m and "'{partners,aliexpress}'" in sql:
                self.stored_updated_at = m.group(1)
            return []
        if "payload->'partners'->'aliexpress'->>'updated_at'" in s:
            if self.verify_raise:
                raise RuntimeError("verify boom")
            if self.verify_empty:
                return []
            if self.verify_bad:
                return [{"updated_at": "1999-01-01T00:00:00+09:00"}]
            return [{"updated_at": self.stored_updated_at}]
        if s.startswith("insert into public.lab_settings"):
            if self.fail_lab:
                raise RuntimeError("lab_settings boom")
            return []
        return []


NOW = datetime(2026, 12, 26, 14, 0, 5, tzinfo=KST)
call3, _ = mk_call(_script)
db = FakeDB()
sync = PS.sync_aliexpress(db, NOW, call=call3)
check("sync 성공 — ok · snapshot_id · aliexpress", sync["ok"] is True and sync["snapshot_id"] == db.snap
      and sync["aliexpress"]["est_usd"] == 16.97 and sync["aliexpress"]["orders"] == 6, str(sync)[:200])
upd = [s for s in db.sqls if s.startswith("update public.traffic_snapshots")]
check("스냅샷 update 1회 — 이중 jsonb_set({partners} 보장 → {partners,aliexpress}) · 최신 id", len(upd) == 1
      and "jsonb_set(jsonb_set(coalesce(payload, '{}'::jsonb), '{partners}', " in upd[0]
      and "case when jsonb_typeof(payload->'partners') = 'object' then payload->'partners' else '{}'::jsonb end" in upd[0]
      and "'{partners,aliexpress}', " in upd[0]
      and ("where id = '" + db.snap + "'::uuid") in upd[0], upd[0][:260] if upd else "")
check("update 뒤 되읽어 updated_at 확인 (select)", any("payload->'partners'->'aliexpress'->>'updated_at'" in s
                                                   for s in db.sqls))
check("update 본문에 $16.97 · 6 · 정산 전 · 갱신 시각", upd and '"est_usd": 16.97' in upd[0] and '"orders": 6' in upd[0]
      and '"note": "정산 전"' in upd[0] and '"updated_at": "2026-12-26T14:00:05+09:00"' in upd[0])
lab = [s for s in db.sqls if s.startswith("insert into public.lab_settings")]
check("lab_settings 사본 — key traffic.ali_summary · on conflict", len(lab) == 1
      and "'traffic.ali_summary'" in lab[0] and "on conflict (key) do update" in lab[0])

# 실패 1 — API 오류: SQL 0건(아무것도 쓰지 않는다)
db_f = FakeDB()
sync_f = PS.sync_aliexpress(db_f, NOW, call=mk_call(_one_fail)[0])
check("API 오류 → ok False · kept_previous · DB 쓰기 0", sync_f["ok"] is False and sync_f.get("kept_previous") is True
      and db_f.sqls == [], f"{str(sync_f)[:120]} sqls={len(db_f.sqls)}")

# 실패 2 — 스냅샷 없음: update 없음
db_none = FakeDB(snap_rows=[])
sync_n = PS.sync_aliexpress(db_none, NOW, call=mk_call(_script)[0])
check("스냅샷 없음 → ok False no_snapshot · update 0",
      sync_n["ok"] is False and sync_n["reason"] == "no_snapshot"
      and not any(s.startswith("update ") for s in db_none.sqls), str(sync_n))

# 실패 3 — lab_settings 사본이 실패해도 동기화 성공은 유지(update 는 이미 반영)
db_lab = FakeDB(fail_lab=True)
sync_lab = PS.sync_aliexpress(db_lab, NOW, call=mk_call(_script)[0])
check("사본 기록 실패해도 update 성공이면 ok True", sync_lab["ok"] is True
      and any(s.startswith("update public.traffic_snapshots") for s in db_lab.sqls))

# 실패 4 — update 오류는 그대로 올라간다(handle_dashboard 가 잡아 WARN + 기존 값 유지)
db_up = FakeDB(fail_upd=True)
try:
    PS.sync_aliexpress(db_up, NOW, call=mk_call(_script)[0])
    _raised = False
except RuntimeError:
    _raised = True
check("스냅샷 update 오류는 호출부로 전파", _raised)

# 실패 5 — update 뒤 되읽은 updated_at 이 다르면(반영 안 됨) ok=False · 사본도 쓰지 않는다
db_vb = FakeDB(verify_bad=True)
sync_vb = PS.sync_aliexpress(db_vb, NOW, call=mk_call(_script)[0])
check("반영 확인 불일치 → ok False update_not_verified · 사본 기록 0", sync_vb["ok"] is False
      and sync_vb.get("reason") == "update_not_verified"
      and not any(s.startswith("insert into public.lab_settings") for s in db_vb.sqls), str(sync_vb))
db_ve = FakeDB(verify_empty=True)
sync_ve = PS.sync_aliexpress(db_ve, NOW, call=mk_call(_script)[0])
check("반영 확인 조회가 빈 결과 → ok False", sync_ve["ok"] is False and sync_ve.get("reason") == "update_not_verified")
db_vr = FakeDB(verify_raise=True)
sync_vr = PS.sync_aliexpress(db_vr, NOW, call=mk_call(_script)[0])
check("반영 확인 조회 예외 → ok False (성공으로 찍지 않음)", sync_vr["ok"] is False
      and sync_vr.get("reason") == "update_not_verified")

# 쪽 상한 초과를 만나면 sync 도 쓰기 0
db_cap2 = FakeDB()
sync_cap = PS.sync_aliexpress(db_cap2, NOW, call=_endless)
check("쪽 상한 초과 → sync ok False · DB 쓰기 0", sync_cap["ok"] is False and db_cap2.sqls == [],
      f"{str(sync_cap)[:120]} sqls={len(db_cap2.sqls)}")

# 405 만(주문 0건) → 0건 0.00 으로 저장(정상)
def _all_empty(key, extra):
    return empty_res()


sync_zero = PS.sync_aliexpress(FakeDB(), NOW, call=_all_empty)
check("전부 405(주문 0건) → ok True · 0건 $0.00", sync_zero["ok"] is True
      and sync_zero["aliexpress"]["orders"] == 0 and sync_zero["aliexpress"]["est_usd"] == 0.0)

# ================================================================ 7) handle_dashboard 연결 — 실패해도 done
class DashDB:
    def __init__(self, captured="2026-12-26T13:55:00+09:00"):
        self.sqls = []
        self.captured = captured

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if s.startswith("select id::text as id, captured_at::text as captured_at, payload::text as payload") and "traffic_snapshots" in s:
            payload = json.dumps({"captured_at": self.captured, "channels": [
                {"key": "comma", "name": "쉼표의자리", "subs_total": 10, "videos": [{"views": 120}]}]}, ensure_ascii=False)
            return [{"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "captured_at": self.captured, "payload": payload}]
        if "from public.iot_snapshots" in s:
            return [{"updated_at": self.captured}]
        if "from public.commerce_products" in s:
            return [{"updated_at": self.captured, "products": 6}]
        return []


_orig_sync = PS.sync_aliexpress
SEEN = {}


def _fake_sync(db, now=None, call=None):
    SEEN["called"] = True
    return {"ok": True, "aliexpress": {"est_usd": 16.97, "orders": 6, "settled_usd": 0.0, "note": "정산 전",
                                        "updated_at": "2026-12-26T14:00:05+09:00"},
            "snapshot_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "pages": 4}


PS.sync_aliexpress = _fake_sync
try:
    out = RH.handle_dashboard({"db": DashDB(), "now": NOW, "run_date": "2026-12-26"})
finally:
    PS.sync_aliexpress = _orig_sync
check("handle_dashboard → 동기화 호출 1회", SEEN.get("called") is True)
check("handle_dashboard done · note 에 알리 자동 $16.97(6건)", out["status"] == "done"
      and "알리 자동 $16.97(6건)" in out["note"], out.get("note", "")[-80:])
check("evidence.ali_sync — ok · est_usd · orders", out["evidence"]["ali_sync"]["ok"] is True
      and out["evidence"]["ali_sync"]["aliexpress"]["est_usd"] == 16.97
      and out["evidence"]["ali_sync"]["aliexpress"]["orders"] == 6)
check("eval next 문구에 알리 자동 집계 안내", any("알리 제휴 수익은 주문 자동 집계" in (l.get("text") or "")
                                            for l in out["evidence"]["eval_lines"]))


def _boom_sync(db, now=None, call=None):
    raise RuntimeError("boom")


PS.sync_aliexpress = _boom_sync
try:
    out_b = RH.handle_dashboard({"db": DashDB(), "now": NOW, "run_date": "2026-12-26"})
finally:
    PS.sync_aliexpress = _orig_sync
check("동기화 예외 → 대시보드 still done · 기존 값 유지 문구", out_b["status"] == "done"
      and "알리 자동 갱신 실패(기존 값 유지)" in out_b["note"] and out_b["evidence"]["ali_sync"]["ok"] is False,
      out_b.get("note", "")[-80:])

src = inspect.getsource(RH.handle_dashboard)
check("handle_dashboard 원문 — sync_aliexpress import + try/except", "from mw_partner_stats import sync_aliexpress" in src
      and "sync_aliexpress(db, now)" in src and "except Exception as error:" in src)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
