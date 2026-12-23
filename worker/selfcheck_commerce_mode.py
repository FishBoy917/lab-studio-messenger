# -*- coding: utf-8 -*-
"""selfcheck_commerce_mode.py — 2026-12-24 CF: 상품 기준 사입(resale) ↔ 제휴(affiliate) 전환 자체 점검.

DB·네트워크·외부패키지 없음(모의 DB·patch만). `python selfcheck_commerce_mode.py` → SELFCHECK OK n/n · exit 0.
점검 범위: 전환 스위치(COMMERCE_MODE) · 제휴 고지 문구 · CTA 분기 · 업로드 설명란·고정댓글 ·
          카피라이터 프롬프트/검증 · 재입고 기준 문구 · 출고 시점 스냅샷(제작·업로드 일관성) ·
          기존(스냅샷 없는) 행 무변경(회귀 0).
"""
import inspect
import json
import os
import sys
import tempfile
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

import mw_channel_config as C  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_sns as S  # noqa: E402
import mw_restock as R  # noqa: E402
import mw_moa_trigger as M  # noqa: E402
import mw_cabinet as CAB  # noqa: E402
import mw_emergency_source as E  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 24, 13, 40, tzinfo=KST)     # 조용한 시간(08:00~09:30) 밖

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


def env_ctx(mode):
    """COMMERCE_MODE 를 mode(None=미설정)로 고정하는 컨텍스트."""
    out = dict(os.environ)
    out.pop("COMMERCE_MODE", None)
    if mode is not None:
        out["COMMERCE_MODE"] = mode
    return patch.dict(os.environ, out, clear=True)


class FakeDB:
    """lab_settings select / tasks insert 만 응답하는 모의 DB."""

    def __init__(self):
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select value from public.lab_settings"):
            return []
        if s.startswith("insert into public.tasks"):
            return [{"id": "11111111-2222-3333-4444-555555555555"}]
        return []


def stock(comma=4, commafinds=0):
    def f(today=None):
        return {"date": "2026-12-24", "channels": {
            "comma": {"ready": comma, "usable": comma, "duplicate": 0, "no_date": 0},
            "commafinds": {"ready": commafinds, "usable": commafinds, "duplicate": 0, "no_date": 0}}}
    return f


REJ = [{"page_id": "p1", "title": "테스트 상품", "link": "https://www.coupang.com/vp/products/1",
        "reason": "가격 변동 — 캐비넷 10,000원 → 판매처 12,000원"}]


# ------------------------------------------------------------------ 1) 전환 스위치
def test_switch():
    with env_ctx(None):
        m0 = (C.commerce_mode(), C.is_affiliate_mode(), C.channel_is_resale("comma"), C.channel_is_resale("commafinds"))
    with env_ctx("affiliate"):
        m1 = (C.commerce_mode(), C.is_affiliate_mode(), C.channel_is_resale("comma"), C.channel_is_resale("commafinds"))
    with env_ctx("resale"):
        m2 = C.commerce_mode()
    with env_ctx(" RESALE "):
        m3 = C.commerce_mode()
    with env_ctx("AFFILIATE"):
        m4 = C.commerce_mode()
    with env_ctx("bogus"):
        m5 = C.commerce_mode()
    ok = (m0 == ("resale", False, True, False) and m1 == ("affiliate", True, False, False)
          and m2 == "resale" and m3 == "resale" and m4 == "affiliate" and m5 == "resale"
          and C.COMMERCE_MODE_ENV == "COMMERCE_MODE" and C.COMMERCE_MODES == ("resale", "affiliate"))
    check("switch: 미설정=resale(현행 유지)·affiliate만 제휴·잘못된 값=resale·대소문자", ok, f"{m0} {m1} {m2} {m3} {m4} {m5}")


def test_disclosure():
    cp = C.affiliate_disclosure("https://www.coupang.com/vp/products/123?itemId=1")
    al = C.affiliate_disclosure("https://s.click.aliexpress.com/e/_abc")
    al2 = C.affiliate_disclosure("https://ko.aliexpress.com/item/1005.html")
    ov = C.affiliate_disclosure("https://www.oliveyoung.co.kr/store/goods/getGoodsDetail.do?goodsNo=1")
    nv = C.affiliate_disclosure("https://search.shopping.naver.com/catalog/1")
    em = C.affiliate_disclosure("")
    ok = (cp == C.KO_COMMENT["disclosure"] and "쿠팡 파트너스" in cp and "수수료" in cp
          and al == C.KO_COMMENT["disclosure_aliexpress"] and al2 == al and "알리익스프레스" in al
          and ov == C.AFFILIATE_DISCLOSURE["other"] and nv == ov and em == ov
          and "제휴 링크" in ov and "수수료" in ov
          and C.affiliate_platform("https://www.coupang.com/x") == "coupang"
          and C.affiliate_platform("https://s.click.aliexpress.com/x") == "aliexpress"
          and C.affiliate_platform("https://search.shopping.naver.com/x") == "other")
    check("disclosure: 플랫폼별 고지 1줄(쿠팡·알리·그 외 공용) + 수수료 문구 포함", ok, f"{cp[:24]} / {al[:24]} / {ov[:24]}")


# ------------------------------------------------------------------ 2) CTA 분기 (제작)
def test_comma_cta():
    conf = C.get_channel("comma")
    conf_cf = C.get_channel("commafinds")
    job = {"cabinet_page_id": "pid-1", "channel": "comma"}
    with env_ctx("resale"):
        r = P.comma_is_resale(job, conf)
        cta_r = P.comma_cta(job, conf)
    with env_ctx("affiliate"):
        a = P.comma_is_resale(job, conf)
        cta_a = P.comma_cta(job, conf)
        snap_r = P.comma_is_resale({**job, "commerce_mode": "resale"}, conf)
        no_cab = P.comma_is_resale({"channel": "comma"}, conf)
        cf = P.comma_is_resale({**job, "channel": "commafinds"}, conf_cf)
    with env_ctx("resale"):
        snap_a = P.comma_is_resale({**job, "commerce_mode": "affiliate"}, conf)
    ok = (r is True and cta_r["chip"] == "구매 링크는 고정댓글" and cta_r["label"] == "구매 링크"
          and a is False and cta_a["chip"] == "프로필 링크 life.market" and cta_a["label"] == "프로필 링크"
          and cta_a["sub"] == "life.market"
          and snap_r is True and snap_a is False and no_cab is False and cf is False)
    check("comma_is_resale·cta: 사입 모드=국내 사입(고정댓글 칩) / 제휴 모드=국내도 제휴(프로필 칩) / 스냅샷 우선",
          ok, f"r={r} a={a} snap_r={snap_r} snap_a={snap_a} chip_a={cta_a.get('chip')}")


def test_footer_store():
    conf = C.get_channel("comma")
    ov = P.comma_footer({"link": "https://www.oliveyoung.co.kr/store/goods/getGoodsDetail.do?goodsNo=1"}, conf)
    cp = P.comma_footer({"link": "https://www.coupang.com/vp/products/1"}, conf)
    ok = ("올리브영" in ov["source"] and "쿠팡" in cp["source"])
    check("comma_footer: 올리브영 판매처 표기 추가(쿠팡 기존 유지)", ok, f"{ov['source']} / {cp['source']}")


# ------------------------------------------------------------------ 3) 업로드 설명란·고정댓글 (제휴 고지)
def _row(channel, link, cabinet=True, mode=None):
    meta = {"link": link, "images": []}
    if cabinet:
        cab = {"page_id": "pid-1", "channel": channel, "title": "테스트 상품", "price": 19900}
        if mode is not None:
            cab["detail"] = {"commerce_mode": mode}
        meta["cabinet"] = cab
    return {"id": "r1", "channel": channel, "title": "테스트 상품 2개 19,900원", "meta": meta,
            "slot_key": "", "run_date": "2026-12-24"}


def test_is_resale_and_upload():
    cp_link = "https://www.coupang.com/vp/products/1"
    al_link = "https://ko.aliexpress.com/item/1005.html"
    with env_ctx("affiliate"):
        r_aff = U.is_resale_row(_row("comma", cp_link))
        ca_aff = U.is_cabinet_affiliate(_row("comma", cp_link))
        r_cf = U.is_resale_row(_row("commafinds", al_link))
        ca_cf = U.is_cabinet_affiliate(_row("commafinds", al_link))
        r_legacy = U.is_resale_row(_row("comma", cp_link, cabinet=False))
        ca_legacy = U.is_cabinet_affiliate(_row("comma", cp_link, cabinet=False))
        r_snap_resale = U.is_resale_row(_row("comma", cp_link, mode="resale"))
        # 방어: meta·meta.cabinet·detail 이 딕셔너리가 아니면 예외 없이 캐비넷 상품이 아니다(또는 스냅샷 없음으로 처리)
        r_bad = U.is_resale_row({"channel": "comma", "title": "t", "meta": {"cabinet": "yes"}})
        ca_bad = U.is_cabinet_affiliate({"channel": "comma", "title": "t", "meta": {"cabinet": "yes"}})
        r_meta_bad = U.is_resale_row({"channel": "comma", "title": "t", "meta": "not-a-dict"})
        ca_meta_bad = U.is_cabinet_affiliate({"channel": "comma", "title": "t", "meta": "not-a-dict"})
        r_detail_bad = U.is_resale_row({"channel": "comma", "title": "t",
                                        "meta": {"cabinet": {"page_id": "p", "detail": "not-a-dict"}}})
        ca_detail_bad = U.is_cabinet_affiliate({"channel": "comma", "title": "t",
                                                "meta": {"cabinet": {"page_id": "p", "detail": "not-a-dict"}}})
        desc_aff = U.build_upload_payload(_row("comma", cp_link))["snippet"]["description"]
        desc_cf = U.build_upload_payload(_row("commafinds", al_link))["snippet"]["description"]
        desc_legacy = U.build_upload_payload(_row("comma", cp_link, cabinet=False))["snippet"]["description"]
        pin_aff = U.build_pinned_comment(_row("comma", cp_link))
        pin_cf = U.build_pinned_comment(_row("commafinds", al_link))
        pin_legacy = U.build_pinned_comment(_row("comma", cp_link, cabinet=False))
    with env_ctx("resale"):
        r_res = U.is_resale_row(_row("comma", cp_link))
        ca_res = U.is_cabinet_affiliate(_row("comma", cp_link))
        r_snap_aff = U.is_resale_row(_row("comma", cp_link, mode="affiliate"))
        desc_res = U.build_upload_payload(_row("comma", cp_link))["snippet"]["description"]
        pin_res = U.build_pinned_comment(_row("comma", cp_link))

    ok1 = (r_aff is False and ca_aff is True and r_cf is False and ca_cf is True
           and r_legacy is False and ca_legacy is False and r_snap_resale is True
           and r_bad is False and ca_bad is False
           and r_meta_bad is False and ca_meta_bad is False
           and r_detail_bad is False and ca_detail_bad is True)     # detail 비딕셔너리 → 스냅샷 없음 → 현재 스위치(affiliate)로 제휴
    ok2 = (r_res is True and ca_res is False and r_snap_aff is False)
    ok3 = (desc_aff.splitlines()[0] == C.KO_COMMENT["disclosure"]           # 설명란 첫 줄 = 쿠팡 파트너스 고지
           and C.KO_UPLOAD["shopping_note"] in desc_aff and C.KO_UPLOAD["resale_note"] not in desc_aff
           and desc_cf.splitlines()[0] == C.KO_COMMENT["disclosure_aliexpress"]
           and C.KO_COMMENT["disclosure"] not in desc_legacy                 # 스냅샷 없는 기존 행 무변경(회귀 0)
           and desc_res.splitlines()[0] == "테스트 상품 2개 19,900원"          # 사입 행은 첫 줄 고지 없음
           and C.KO_UPLOAD["resale_note"] in desc_res and "쿠팡 파트너스" not in desc_res)
    ok4 = (C.KO_PINNED["shopping_tail"] in pin_aff and C.KO_COMMENT["disclosure"] in pin_aff
           and "인포크" in pin_aff and pin_aff.endswith(cp_link)
           and C.KO_COMMENT["disclosure_aliexpress"] in pin_cf
           and C.KO_COMMENT["disclosure"] not in pin_legacy                 # 기존(캐비넷 아님) 행 무변경
           and C.KO_PINNED["resale_tail"] in pin_res and "쿠팡 파트너스" not in pin_res)
    check("is_resale_row·is_cabinet_affiliate: 제휴 모드/스냅샷/직구/기존 행 분기", ok1 and ok2,
          f"{r_aff},{ca_aff},{r_cf},{ca_cf},{r_legacy},{ca_legacy},{r_snap_resale} / {r_res},{ca_res},{r_snap_aff}")
    check("업로드 설명란: 캐비넷 제휴 = 첫 줄 고지(쿠팡·알리) / 사입=기존 문구 / 기존 행 무변경",
          ok3, desc_aff[:60] + " || " + desc_res[:40] + " || " + desc_legacy[:40])
    check("고정댓글 템플릿: 캐비넷 제휴 = shopping_tail + 고지 + 링크 / 사입·기존 행 무변경",
          ok4, pin_aff[:120] + " || " + pin_res[:60])


# ------------------------------------------------------------------ 4) 카피라이터 프롬프트·검증
def test_pinned_copy_prompt():
    p_cp = S.build_pinned_prompt({"channel": "comma", "title": "T", "link": "https://www.coupang.com/vp/products/1"})
    p_al = S.build_pinned_prompt({"channel": "comma", "title": "T", "link": "https://ko.aliexpress.com/item/1.html"})
    p_ov = S.build_pinned_prompt({"channel": "comma", "title": "T", "link": "https://www.oliveyoung.co.kr/x"})
    okp = (("대가성 고지" in p_cp and C.KO_COMMENT["disclosure"] in p_cp)
           and C.KO_COMMENT["disclosure_aliexpress"] in p_al
           and C.AFFILIATE_DISCLOSURE["other"] in p_ov and "수수료" in p_ov)

    orig = S._generate
    try:
        S._generate = lambda persona, prompt: ("📌 제목\n· 요약\n광고·제휴 링크가 포함되어 있습니다.\n질문?", "stub")
        r1 = S.generate_pinned_comment({"channel": "comma", "title": "T", "link": "https://www.coupang.com/x"}, "TEMPLATE")
        S._generate = lambda persona, prompt: ("📌 제목\n· 요약\n" + C.AFFILIATE_DISCLOSURE["other"] + "\n질문?", "stub")
        r2 = S.generate_pinned_comment({"channel": "comma", "title": "T", "link": "https://www.naver.com/x"}, "TEMPLATE")
    finally:
        S._generate = orig
    okr = (r1.get("ok") is False and r1.get("text") == "TEMPLATE" and "대가성" in str(r1.get("reason") or "")
           and r2.get("ok") is True and "수수료" in (r2.get("text") or ""))
    check("카피라이터: 프롬프트가 링크 플랫폼별 고지 문구를 주고, '수수료' 없는 카피는 폴백", okp and okr,
          f"cp={'쿠팡 파트너스' in p_cp} al={'어필리에이트' in p_al} ov={'제휴 링크' in p_ov} r1={r1.get('ok')} r2={r2.get('ok')}")


# ------------------------------------------------------------------ 5) 재입고 기준 문구 (mw_restock·mw_moa_trigger)
def _restock_sql(mode):
    db = FakeDB()
    with env_ctx(mode), patch.object(CAB, "cabinet_mode", return_value=True):
        r = R.request_restock("comma", rejected=REJ, db=db, stock_fn=stock(comma=4), now=NOW)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    return r, (ins[0] if ins else "")


def test_restock_prompt():
    r_a, sql_a = _restock_sql("affiliate")
    r_r, sql_r = _restock_sql("resale")
    ok1 = (r_a.get("requested") is True and "제휴(affiliate) 기준" in sql_a and "수수료율" in sql_a
           and '"commerce_mode": "affiliate"' in sql_a and "사입 전제" in sql_a
           and "지금 적용 중인 상품 기준" in sql_a
           and "제휴 링크 발급이 확인된 상품만" in sql_a and "제외 품목" in sql_a and "사입 불가 8분류는 제휴에서도 그대로 제외" in sql_a)
    ok2 = (r_r.get("requested") is True and "사입(resale) 기준" in sql_r and "통합 소싱 기준" not in sql_r
           and '"commerce_mode": "resale"' in sql_r)

    row = {"id": "task-uuid-1", "title": "[캐비넷 재입고] 국내(쉼표의자리) — 탈락 1건·보류 0건 · 대기 4건",
           "description": "[뮤즈 캐비넷 재입고 요청]\n[CABINET_RESTOCK] {\"channel\": \"comma\", \"need\": 1}"}
    with env_ctx("affiliate"):
        pa = M._restock_payload(row, NOW)
    with env_ctx("resale"):
        pr = M._restock_payload(row, NOW)
    ok3 = ("제휴(affiliate) 기준" in pa["instruction"] and "다시 세어" in pa["instruction"]
           and "제휴 링크 발급 확인된 상품만" in pa["instruction"]
           and "사입 불가 8분류는 제휴에서도 제외" in pa["instruction"]
           and "같은 통합 소싱 기준" in pr["instruction"] and "제휴(affiliate) 기준" not in pr["instruction"])
    check("재입고 요청 본문(mw_restock): 제휴 모드=제휴 기준 줄·payload commerce_mode / 사입 모드=사입 기준", ok1 and ok2,
          f"a={r_a.get('requested')} r={r_r.get('requested')}")
    check("재입고 지시문(mw_moa_trigger._restock_payload): 모드별 기준 문구", ok3, pa["instruction"][:160])


# ------------------------------------------------------------------ 6) 출고 시점 스냅샷 (제작·메타·긴급편성)
def test_producer_snapshot():
    with env_ctx("affiliate"):
        f_aff = P._cabinet_facts({"price": 19900, "cost": 19900, "product_info": {"specs": ["스펙1"]}})
        f_snap = P._cabinet_facts({"price": 19900, "cost": 8000, "commerce_mode": "resale",
                                   "product_info": {"specs": ["스펙1"]}})
    with env_ctx("resale"):
        f_res = P._cabinet_facts({"price": 19900, "cost": 8000, "product_info": {"specs": ["스펙1"]}})
    ok1 = ("원가" not in f_aff and "판매가 19,900원" in f_aff
           and "원가 8,000원" in f_snap and "원가 8,000원" in f_res)

    slot = {"title": "긴급", "start_min": 600, "detail": {
        "emergency": True, "channel": "comma", "channel_name": "쉼표의자리", "topic": "테스트 상품",
        "memo": "메모", "link": "https://www.coupang.com/x", "cabinet_page_id": "pid-1",
        "price": 19900, "cost": 19900, "commerce_mode": "affiliate"}}
    job = P.job_from_slot(None, slot, "emg-test", "2026-12-24")
    ok2 = job.get("commerce_mode") == "affiliate"
    meta = P.cabinet_meta(job)
    ok3 = ((meta.get("detail") or {}).get("commerce_mode") == "affiliate")

    src = inspect.getsource(E._assign_cabinet_product)
    ok4 = '"commerce_mode"' in src and "commerce_mode()" in src

    # 긴급 편성 배정 — checkout fields 의 스냅샷이 patch(update SQL)에 실린다
    class FakeDB2:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    with env_ctx("affiliate"), \
         patch.object(CAB, "checkout", return_value={"ok": True, "fields": {
             "topic": "테스트 상품", "memo": "m", "link": "https://www.coupang.com/x", "images": [],
             "image_kind": "product", "pre_images": [], "product_info": {}, "cost": 19900, "price": 19900,
             "hook": "훅", "valid_until": "2026-12-31", "shipping_fee": 0, "delivery_days": "1일",
             "origin": "한국", "cabinet_page_id": "pid-1", "shorts_type": "sale",
             "sourcing_evidence": "", "margin_rate": 3.0, "commerce_mode": "affiliate"}}):
        db2 = FakeDB2()
        res = E._assign_cabinet_product(db2, "emg-test", {}, "comma", "2026-12-24")
    upd = [s for s in db2.sqls if "update public.schedule_plan" in s]
    ok5 = bool(res.get("ok")) and bool(upd) and '"commerce_mode": "affiliate"' in upd[0]
    check("_cabinet_facts: 제휴 모드(원가 칸=구매가)엔 '원가' 미노출 · 스냅샷 resale 이면 기존대로", ok1,
          f"aff={f_aff[:60]} snap={f_snap[:60]}")
    check("job_from_slot·cabinet_meta: commerce_mode 스냅샷 통과(계획·긴급·재제작 공통)", ok2 and ok3, f"{job.get('commerce_mode')} {meta.get('detail')}")
    check("긴급 편성 _assign_cabinet_product: patch 에 commerce_mode 포함", ok4 and ok5, f"src={ok4} upd={ok5}")


def test_cabinet_snapshot_and_margin():
    # row_to_job_fields 스냅샷 + 제휴 모드 마진 skip(가격 변동은 유지)
    with env_ctx("affiliate"):
        fields = CAB.row_to_job_fields({"page_id": "p", "channel": "comma", "channel_label": "국내(쉼표의자리)",
                                         "title": "t", "summary": "", "demand": "", "link": "https://www.coupang.com/x",
                                         "price": 10000, "cost": 10000, "margin_rate": 3.0, "shipping_raw": "",
                                         "detail_raw": "", "hook": "", "valid_until": "2026-12-31"}, ["/x/1.jpg"])
        row = {"title": "t", "link": "https://www.coupang.com/x", "price": 10000, "cost": 10000, "channel": "comma"}

        def tool(name, params):
            return {"ok": True, "data": {"keyword": "t", "items": [
                {"title": "t", "link": "https://www.coupang.com/x", "price": 9500}], "checked_at": "2026-12-24T04:00:00"}}

        r_ok = CAB.recheck_price_stock(row, tool=tool)
    check("캐비넷 출고: 제휴 모드 국내 마진 25% 검사 skip(0% 마진 통과)·스냅샷 affiliate",
          fields.get("commerce_mode") == "affiliate" and r_ok.get("ok") is True and r_ok.get("verdict") == "ok",
          f"{fields.get('commerce_mode')} {r_ok.get('verdict')} {r_ok.get('reason')}")


def main():
    tests = [
        test_switch,
        test_disclosure,
        test_comma_cta,
        test_footer_store,
        test_is_resale_and_upload,
        test_pinned_copy_prompt,
        test_restock_prompt,
        test_producer_snapshot,
        test_cabinet_snapshot_and_margin,
    ]
    for t in tests:
        try:
            t()
        except Exception as e:  # noqa: BLE001
            check(t.__name__, False, f"{type(e).__name__}: {e}")
    if fails:
        print(f"FAIL ({len(fails)}건, 통과 {passed}/{total})")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")
    sys.exit(0)


if __name__ == "__main__":
    main()
