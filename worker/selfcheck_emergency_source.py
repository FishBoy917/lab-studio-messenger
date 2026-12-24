# -*- coding: utf-8 -*-
"""selfcheck_emergency_source.py — 긴급·추가 편성 캐비넷 출고 배정 검증 (2026-12-19 · 2026-12-24 DS 개편)

2026-12-24 DS(대표님 — 소싱은 뮤즈 전담): 집 서버 자체 소싱(research_topic·top5_pool·모아 소싱 요청·기존 기록 재사용) 제거.
남는 것은 쇼핑 2채널·CABINET_MODE 의 노션 뮤즈 캐비넷 출고 배정(_assign_cabinet_product) 하나뿐이다.
DB·네트워크·외부패키지 없이 `python selfcheck_emergency_source.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_emergency_source as E  # noqa: E402
import mw_routines as R  # noqa: E402
import mw_a1_producer as P  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 19, 19, 0, tzinfo=KST)
tc = []
fails = []


def check(name, ok, detail=""):
    tc.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, plan_rows=None):
        self.plan_rows = plan_rows or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select") and "from public.schedule_plan" in s:
            return self.plan_rows
        return []


try:
    # ① needs_source (그대로)
    check("needs_source 빈 긴급", E.needs_source({"emergency": True, "memo": "", "link": "", "pre_images": []}) is True)
    check("needs_source memo 있음", E.needs_source({"emergency": True, "memo": "x"}) is False)
    check("needs_source link 있음", E.needs_source({"emergency": True, "link": "https://a"}) is False)
    check("needs_source pre_images 있음", E.needs_source({"emergency": True, "pre_images": ["C:/x.jpg"]}) is False)
    check("needs_source 긴급 아님", E.needs_source({"memo": ""}) is False)
    check("needs_source 행(detail 포함)", E.needs_source({"slot_key": "s", "detail": {"emergency": True}}) is True)

    # ② 2026-12-24 DS: 자체 소싱 심볼 제거
    for sym in ("research_topic", "build_source_prompt", "_extract_links", "match_score", "_tokens",
                "_local_cabinet_entries", "find_cabinet_source", "_assign_pool_product", "_request_moa_sourcing",
                "MOA_PERSONA", "SOURCE_MODELS", "CABINET_MATCH_MIN", "CABINET_FILES"):
        check("자체 소싱 심볼 제거: " + sym, not hasattr(E, sym))
    src_e = (HERE / "mw_emergency_source.py").read_text(encoding="utf-8")
    check("mw_emergency_source 에 mw_gemini 호출 없음", "call_gemini_report" not in src_e and "call_groq" not in src_e)
    check("mw_emergency_source 에 'insert into public.tasks' 없음", "insert into public.tasks" not in src_e.lower())
    check("캐비넷 출고 함수 유지", hasattr(E, "_assign_cabinet_product") and hasattr(E, "ensure_sourced")
          and hasattr(E, "source_pending_emergency"))

    # ③ 비쇼핑(vector) 빈 긴급 슬롯 → 자체 소싱 없음: ok False · reason self_sourcing_removed · DB 변경 0
    vec_plan = {"slot_key": "emg-vec-1", "title": "긴급 벡터", "weekdays": [6], "start_min": 600,
                "detail": {"emergency": True, "channel": "vector", "topic": "천룡인 갑질",
                           "memo": "", "link": "", "date": "2026-12-19"}}
    old_cab = os.environ.get("CABINET_MODE")
    os.environ.pop("CABINET_MODE", None)
    try:
        dbv = FakeDB()
        outv = E.ensure_sourced(dbv, dict(vec_plan, detail=dict(vec_plan["detail"])), "2026-12-19", NOW)
        check("비쇼핑 자체 소싱 없음 → self_sourcing_removed",
              outv.get("ok") is False and outv.get("reason") == "self_sourcing_removed", str(outv)[:200])
        check("비쇼핑 자체 소싱 없음 → 쓰기는 시도 마커 1건뿐(소싱 저장·태스크 0)",
              len(dbv.sqls) == 1 and "source_attempt_at" in dbv.sqls[0]
              and "insert into public.tasks" not in dbv.sqls[0].lower(), str(dbv.sqls)[:200])
        outl = E.source_pending_emergency(FakeDB(), plans=[dict(vec_plan, detail=dict(vec_plan["detail"]))], now=NOW)
        check("source_pending_emergency 비쇼핑 → 처리 1건 · ok False · reason self_sourcing_removed",
              len(outl) == 1 and outl[0].get("ok") is False and outl[0].get("reason") == "self_sourcing_removed",
              str(outl)[:200])
    finally:
        if old_cab is not None:
            os.environ["CABINET_MODE"] = old_cab

    # ④ 이미 채워진 슬롯 · 최근 시도 슬롯 · 다른 날짜 슬롯은 건너뛴다
    check("이미 채워진 슬롯 건너뜀", E.source_pending_emergency(
        FakeDB(), plans=[dict(vec_plan, detail=dict(vec_plan["detail"], memo="이미 있음"))], now=NOW) == [])
    recent = dict(vec_plan, detail=dict(vec_plan["detail"], source_attempt_at=(NOW - timedelta(minutes=1)).isoformat()))
    check("최근 시도 슬롯 건너뜀", E.source_pending_emergency(FakeDB(), plans=[recent], now=NOW) == [])
    other_day = dict(vec_plan, detail=dict(vec_plan["detail"], date="2026-12-18"))
    check("다른 날짜 슬롯 건너뜀", E.source_pending_emergency(FakeDB(), plans=[other_day], now=NOW) == [])

    # ⑤ 워커 루프·실행 훅 연결 확인
    check("mw_routines._emergency_loop", hasattr(R, "_emergency_loop") and callable(R._emergency_loop))
    check("mw_emergency_source.SOURCE_POLL_SECONDS", E.SOURCE_POLL_SECONDS == 30, str(E.SOURCE_POLL_SECONDS))
    src_r = inspect.getsource(R.start_loop)
    check("start_loop emergency thread", "_emergency_loop" in src_r and "emergency_source" in src_r)
    src_p = inspect.getsource(P.run_production)
    check("run_production auto source hook", "mw_emergency_source" in src_p and "ensure_sourced" in src_p and "needs_source" in src_p)

    # ⑥ P3: 쇼핑 긴급 슬롯 + CABINET_MODE=1 → 캐비넷 출고 성공·cabinet_page_id 저장·SOURCING 태스크 0
    import mw_cabinet as C
    os.environ["CABINET_MODE"] = "1"
    orig_checkout = C.checkout
    shop_plan = {"slot_key": "emg-20261219-1900", "title": "긴급 쇼핑", "weekdays": [6], "start_min": 600,
                 "detail": {"emergency": True, "channel": "comma", "topic": "", "memo": "", "link": "",
                            "date": "2026-12-19"}}
    try:
        calls = []

        def _fake_checkout(ch, today=None, exclude_page_ids=None, **kw):
            calls.append({"ch": ch, "today": today, "exclude": exclude_page_ids})
            return {"ok": True, "fields": {
                "topic": "캐비넷 상품", "memo": "한 줄 · 판매가 9,900원", "link": "https://shop.example/p/1",
                "cabinet_page_id": "cab-0001", "price": 9900, "cost": 5000, "hook": "훅",
                "valid_until": "2026-12-31", "pre_images": ["/x/1.jpg"],
                "images": [{"src": "/x/1.jpg", "kind": "product"}], "image_kind": "product",
                "product_info": {"specs": [], "selling_points": [], "cautions": []},
                "shorts_type": "sale", "shipping_fee": 3000, "delivery_days": "2~3일", "origin": "중국",
                "sourcing_evidence": "수요", "margin_rate": 49.5},
                "row": {"page_id": "cab-0001"}, "rejected": [], "reason": ""}

        C.checkout = _fake_checkout
        db5 = FakeDB()
        out7 = E.ensure_sourced(db5, dict(shop_plan, detail=dict(shop_plan["detail"])), "2026-12-19", NOW)
        check("P3 캐비넷 출고 ok", out7.get("ok") is True and out7.get("model") == "cabinet", str(out7)[:200])
        check("P3 캐비넷 fields 반환", (out7.get("fields") or {}).get("cabinet_page_id") == "cab-0001")
        check("P3 캐비넷 호출 ch", bool(calls) and calls[0]["ch"] == "comma", str(calls)[:120])
        check("P3 cabinet_page_id 저장 SQL",
              any(s.lstrip().lower().startswith("update public.schedule_plan")
                  and "cabinet_page_id" in s for s in db5.sqls))
        check("P3 SOURCING 태스크 미생성", not any("insert into public.tasks" in s.lower() for s in db5.sqls))

        # ⑦ checkout 실패(transient·cabinet_empty) → ok False + 시도 마커 저장, moa 소싱 태스크 0
        for _reason, _fclass in (("transient", "transient"), ("cabinet_empty", "permanent")):
            def _fail_checkout(ch, today=None, exclude_page_ids=None, **kw):
                return {"ok": False, "reason": _reason, "failure_class": _fclass, "rejected": []}
            C.checkout = _fail_checkout
            db6 = FakeDB()
            out8 = E.ensure_sourced(db6, dict(shop_plan, detail=dict(shop_plan["detail"])), "2026-12-19", NOW)
            check("P3 캐비넷 실패 " + _reason,
                  out8.get("ok") is False and out8.get("reason") == _reason
                  and (out8.get("failure_class") == "transient") == (_reason == "transient"), str(out8)[:200])
            check("P3 실패 시도 마커 " + _reason, any("source_attempt_at" in s for s in db6.sqls))
            check("P3 실패 moa 태스크 0 " + _reason,
                  not any("insert into public.tasks" in s.lower() for s in db6.sqls))
    finally:
        C.checkout = orig_checkout
        if old_cab is None:
            os.environ.pop("CABINET_MODE", None)
        else:
            os.environ["CABINET_MODE"] = old_cab
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(tc)}/{len(tc)}")
