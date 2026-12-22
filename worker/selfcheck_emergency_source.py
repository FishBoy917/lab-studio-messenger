# -*- coding: utf-8 -*-
"""selfcheck_emergency_source.py — 긴급·추가 편성 자동 1차 소싱(캐비넷 먼저 → 새 소싱) 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_emergency_source.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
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
fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, plan_rows=None, review_rows=None, product_rows=None):
        self.plan_rows = plan_rows or []
        self.review_rows = review_rows or []
        self.product_rows = product_rows or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select") and "from public.schedule_plan" in s:
            return self.plan_rows
        if s.startswith("select") and "from public.mp4_reviews" in s:
            return self.review_rows
        if s.startswith("select") and "from public.commerce_products" in s:
            return self.product_rows
        return []


try:
    check("needs_source 빈 긴급", E.needs_source({"emergency": True, "memo": "", "link": "", "pre_images": []}) is True)
    check("needs_source memo 있음", E.needs_source({"emergency": True, "memo": "x"}) is False)
    check("needs_source link 있음", E.needs_source({"emergency": True, "link": "https://a"}) is False)
    check("needs_source pre_images 있음", E.needs_source({"emergency": True, "pre_images": ["C:/x.jpg"]}) is False)
    check("needs_source 긴급 아님", E.needs_source({"memo": ""}) is False)
    check("needs_source 행(detail 포함)", E.needs_source({"slot_key": "s", "detail": {"emergency": True}}) is True)

    s1 = E.match_score("흙 없이 물만으로 키우는 집 안 3단 텃밭 겨울 근황", "겨울 실내 온도에 멈춰버린 3단 수경재배 텃밭 근황")
    check("match_score 비슷한 제목", s1 >= E.CABINET_MATCH_MIN, str(s1))
    s2 = E.match_score("천룡인 갑질을 당하고 있을 수밖에 없는 배달 라이더", "흙 없이 물만으로 키우는 집 안 3단 텃밭 겨울 근황")
    check("match_score 다른 주제", s2 < E.CABINET_MATCH_MIN, str(s2))

    persona, prompt = E.build_source_prompt({"slot_key": "emg-x", "title": "t", "detail": {"emergency": True, "channel_name": "벡터 라이더 랩", "topic": "천룡인 갑질 배달 라이더"}}, "2026-12-19")
    check("prompt topic", "천룡인 갑질 배달 라이더" in prompt and "벡터 라이더 랩" in prompt)
    check("prompt persona", "모아" in persona)
    check("extract links", E._extract_links("본문 https://a.example/x 끝", ["https://b.example/y"]) == "https://b.example/y https://a.example/x")

    target = {"slot_key": "emg-x", "title": "긴급 테스트", "weekdays": [6], "start_min": 600,
              "detail": {"emergency": True, "channel": "vector", "topic": "천룡인 아파트 갑질 배달 라이더 문제",
                         "memo": "", "link": "", "date": "2026-12-19"}}

    # ① 캐비넷(schedule_plan) 에 같은 주제 기록이 있으면 → 새 소싱 없이 재사용
    orig_research = E.research_topic
    called = []

    def _boom(plan, today=""):
        called.append(1)
        raise AssertionError("새 소싱이 호출되면 안 됨")

    E.research_topic = _boom
    try:
        db = FakeDB(plan_rows=[{"slot_key": "old-1", "title": "옛 긴급", "detail": {
            "channel": "vector", "topic": "천룡인 아파트 갑질 배달 라이더", "memo": "기존 캐비넷 근거", "link": "https://old.example"}}])
        out = E.source_pending_emergency(db, plans=[dict(target, detail=dict(target["detail"]))], now=NOW)
        check("캐비넷 재사용 처리 1건", len(out) == 1 and out[0].get("ok") is True, str(out)[:200])
        check("캐비넷 모델 표시", str(out[0].get("model", "")).startswith("cabinet:schedule_plan"), str(out[0].get("model")))
        check("캐비넷 memo", out[0].get("memo") == "기존 캐비넷 근거", str(out[0].get("memo")))
        check("캐비넷 → 새 소싱 안 함", called == [], str(called))
        check("캐비넷 update SQL", any(s.lstrip().lower().startswith("update public.schedule_plan") for s in db.sqls))
    finally:
        E.research_topic = orig_research

    # ② 캐비넷에 없으면 → 모아 새 소싱 호출
    E.research_topic = lambda plan, today="": {"memo": "새 소싱 근거 memo", "link": "https://new.example", "model": "gemini:test"}
    try:
        db2 = FakeDB()
        out2 = E.source_pending_emergency(db2, plans=[dict(target, detail=dict(target["detail"]))], now=NOW)
        check("새 소싱 처리 1건", len(out2) == 1 and out2[0].get("ok") is True, str(out2)[:200])
        check("새 소싱 모델", out2[0].get("model") == "gemini:test", str(out2[0].get("model")))
        check("새 소싱 memo", out2[0].get("memo") == "새 소싱 근거 memo")
        check("새 소싱 update SQL", any("update public.schedule_plan" in s and "새 소싱 근거 memo" in s for s in db2.sqls))

        # ③ 이미 memo 가 채워진 슬롯은 다시 소싱하지 않는다
        filled = dict(target, detail=dict(target["detail"], memo="이미 있음"))
        out3 = E.source_pending_emergency(db2, plans=[filled], now=NOW)
        check("이미 채워진 슬롯 건너뜀", out3 == [], str(out3)[:200])

        # ④ 최근 실패(10분 이내) 슬롯은 재시도하지 않는다
        recent = dict(target, detail=dict(target["detail"], source_attempt_at=(NOW - timedelta(minutes=1)).isoformat()))
        out4 = E.source_pending_emergency(db2, plans=[recent], now=NOW)
        check("최근 시도 슬롯 건너뜀", out4 == [], str(out4)[:200])
    finally:
        E.research_topic = orig_research

    # ⑤ 새 소싱 실패 → ok False + 시도 마커 저장
    def _fail(plan, today=""):
        raise RuntimeError("모든 모델 실패")

    E.research_topic = _fail
    try:
        db3 = FakeDB()
        out5 = E.source_pending_emergency(db3, plans=[dict(target, detail=dict(target["detail"]))], now=NOW)
        check("실패 시 ok False", len(out5) == 1 and out5[0].get("ok") is False, str(out5)[:200])
        check("실패 시도 마커 SQL", any("source_attempt_at" in s for s in db3.sqls))
    finally:
        E.research_topic = orig_research

    # ⑥ 오늘 날짜가 아닌 긴급 슬롯은 건너뛴다
    other_day = dict(target, detail=dict(target["detail"], date="2026-12-18"))
    E.research_topic = lambda plan, today="": {"memo": "x" * 30, "link": "", "model": "gemini:test"}
    try:
        out6 = E.source_pending_emergency(FakeDB(), plans=[other_day], now=NOW)
        check("다른 날짜 슬롯 건너뜀", out6 == [], str(out6)[:200])
    finally:
        E.research_topic = orig_research

    # ⑦ 워커 루프·실행 훅 연결 확인
    check("mw_routines._emergency_loop", hasattr(R, "_emergency_loop") and callable(R._emergency_loop))
    check("mw_emergency_source.SOURCE_POLL_SECONDS", E.SOURCE_POLL_SECONDS == 30, str(E.SOURCE_POLL_SECONDS))
    src_r = inspect.getsource(R.start_loop)
    check("start_loop emergency thread", "_emergency_loop" in src_r and "emergency_source" in src_r)
    src_p = inspect.getsource(P.run_production)
    check("run_production auto source hook", "mw_emergency_source" in src_p and "ensure_sourced" in src_p and "needs_source" in src_p)

    # ⑧ CABINET_MODE=1이면 _request_moa_sourcing은 DB insert 없이 reason=cabinet_mode
    old_cab = os.environ.pop("CABINET_MODE", None)
    os.environ["CABINET_MODE"] = "1"
    try:
        db4 = FakeDB()
        r4 = E._request_moa_sourcing(db4, {"emergency": True}, "emg-20261223-0330", "comma", NOW)
        check("cabinet_mode=1 _request_moa_sourcing reason",
              r4.get("reason") == "cabinet_mode" and r4.get("ok") is False, str(r4)[:200])
        check("cabinet_mode=1 DB insert 없음",
              not any("insert into public.tasks" in s.lower() for s in db4.sqls))
    finally:
        os.environ.pop("CABINET_MODE", None)
        if old_cab is not None:
            os.environ["CABINET_MODE"] = old_cab

    # ⑨ P3: 쇼핑 긴급 슬롯 + CABINET_MODE=1 → 캐비넷 출고 성공 시 fields 반환·cabinet_page_id 저장·SOURCING 태스크 0
    import mw_cabinet as C
    old_cab = os.environ.get("CABINET_MODE")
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

        # ⑩ checkout 실패(transient·cabinet_empty) → ok False + 시도 마커 저장, moa 소싱 태스크 0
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

        # ⑪ 비쇼핑(vector) 긴급 슬롯은 기존 research_topic 경로 그대로
        vec_plan = {"slot_key": "emg-vec-1", "title": "긴급 벡터", "weekdays": [6], "start_min": 600,
                    "detail": {"emergency": True, "channel": "vector", "topic": "천룡인 갑질",
                               "memo": "", "link": "", "date": "2026-12-19"}}
        E.research_topic = lambda plan, today="": {"memo": "벡터 리서치", "link": "https://news.example/1",
                                                   "model": "gemini:vec"}
        db7 = FakeDB()
        out9 = E.ensure_sourced(db7, vec_plan, "2026-12-19", NOW)
        check("P3 비쇼핑 research_topic 유지", out9.get("ok") is True and out9.get("model") == "gemini:vec", str(out9)[:200])
    finally:
        C.checkout = orig_checkout
        E.research_topic = orig_research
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
print("OK")
