# -*- coding: utf-8 -*-
"""selfcheck_cabinet_inbound.py — 캐비넷 직구 입고 실전 버그 4건(B1~B5) + 회귀 자체 점검 (2026-12-23 B6).

통과 → SELFCHECK OK 13/13 · exit 0, 실패 → FAIL (n건 ...) · exit 1
네트워크·실 DB·실 노션 호출 없음 — fetch/tool 모의 함수만 쓴다.
"""
import json
import os
import sys
import tempfile
import types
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

# 2026-12-24 CF: 이 파일의 기존 단언(test_12 comma 마진 25% 회귀 포함)은 사입(resale) 기준 전제다 — 서버 env 와 무관하게 고정한다.
os.environ["COMMERCE_MODE"] = "resale"

# 2026-12-23 B6(v2): 패치 전 원본 C.__file__ 경로를 변수에 저장 —
# 13항 중복 정의 검사는 (C.__file__ 패치와 무관하게) 이 원본 경로를 읽는다.
ORIG_CABINET_FILE = C.__file__

# mw_sourcing_agent 는 recheck_price_stock 안에서 lazy import된다 — 오프라인 테스트용 스텁
if "mw_sourcing_agent" not in sys.modules:
    _stub = types.ModuleType("mw_sourcing_agent")
    _stub.browser_tool = lambda *a, **k: None
    sys.modules["mw_sourcing_agent"] = _stub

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


# ── 실측 원문 (2026-12-23 08:51 KST · 노션 캐비넷 첫 직구 5건) ────────────────
URL_A = "https://ae-pic-a1.aliexpress-media.com/kf/Sbac09c93e7e349428ec9ebace705bc3fn.jpg_220x220q75.jpg_.avif"
URL_B = "https://ae-pic-a1.aliexpress-media.com/kf/S6cc9a6d590ec43c5baef78ddd715ef5cv.jpg_220x220q75.jpg_.avif"
CLEAN_A = "https://ae-pic-a1.aliexpress-media.com/kf/Sbac09c93e7e349428ec9ebace705bc3fn.jpg"
CLEAN_B = "https://ae-pic-a1.aliexpress-media.com/kf/S6cc9a6d590ec43c5baef78ddd715ef5cv.jpg"

DETAIL_5 = [
    "옵션 Cream 55L 선택 표시(블루·크림·그린·화이트·노랑 5가지 컬러, 55L·84L·143L 사이즈). 최대 143L 수용량 표시, 접이식, 쌓을 수 있음, 플라스틱 프레임·재료, 직사각형·평판 패널 도어, 조립 도구 포함 표시. 주의: 최대 권장 하중 5(단위 페이지 표시 없음), 1인당 최대 10개. 알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)",
    "옵션 black-A 선택 표시(그레이·블랙 계열 14종). 재료 부직포, 프레임 소재 금속, 조립 필요, 바퀴·뚜껑형 슬라이드 구조, 재사용 가능, 고농도 화학 물질 없음 표시. 주의: 조립 도구 포함 아니요 표시, 1인당 이 가격 최대 1개, 판매 단위 1개. 알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)",
    "옵션 36L 선택 표시(36L/72L/110L 사이즈 언급). 직사각형, 접이식, 브랜드 SEAMETAL, 옥스포드 천 소재·방수 성능, 금속·합금 핸들, 다중 수납 공간, 고농도 화학 물질 없음 표시. 주의: 1인당 이 가격 최대 3개. 알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)",
    "옵션 Yellow L 선택 표시(Blue/Cream white/Green/White/Yellow L·XL 등 10가지). 용량 50리터, 재료·프레임 플라스틱, 접기 가능, 쌓을 수 있음, 직사각형·평판 패널 도어, 조립 도구 포함 표시. 주의: 최대 권장 하중 5(단위 페이지 표시 없음), 1인당 이 가격 최대 10개. 알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)",
    "옵션 검정색 선택 표시. 재료 금속, 2층 구조, 아래 큰 서랍 인출형, 접이식 가능, 설치 나사·클립 방식, 고농도 화학 물질 없음 표시. 주의: 단 8개 남음 표시, 유사 상품 리뷰·판매량 집계 안내 표시. 알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)",
]

SHIP_LONG_1 = "무료배송, 도착 표시 12월 29일-1월 05일, 원산지 중국(CN Zhejiang 표시)"
SHIP_LONG_2 = "무료배송, 도착 표시 12월 29일-1월 05일, 택배회사 CJLogistics·Korea ePOST etc. 표시, 원산지 중국"
SHIP_SHORT = "무료배송, 도착 표시 12월 27일-29일, 택배회사 CJLogistics·Korea ePOST etc. 표시, 원산지 중국"


def test_1_image_candidates_alie_primary():
    """1. image_candidates 알리 원본 최우선 (+ 꼬리 없는 원본 URL assert)"""
    cands = C.image_candidates([URL_A, URL_B])
    ok = len(cands) == 8 and cands[0] == CLEAN_A and cands[1] == CLEAN_B
    ok = ok and not any(x.endswith((".jpg.jpg", ".jpg.png", ".jpg.webp")) for x in cands)
    ok = ok and not any("_220x220" in x and not x.endswith(".avif") for x in cands)
    ok = ok and cands[-2] == URL_A and cands[-1] == URL_B
    # v2(필수 보완 3): 꼬리 없는 원본 URL 입력 → 첫 후보가 그 URL 자체
    clean = C.image_candidates([CLEAN_A])
    ok2 = bool(clean) and clean[0] == CLEAN_A and not any(".jpg.jpg" in x for x in clean)
    check("image_candidates 알리 원본 최우선", ok and ok2,
          f"cands={cands} clean={clean}")


def test_2_image_candidates_regression():
    """2. image_candidates 회귀 — 네이버 변형·비알리 avif"""
    naver = C.image_candidates(["https://shop.example.com/main_1/abc.jpg"])
    ok = bool(naver) and naver[0] == "https://shop.example.com/main_1/abc.jpg"
    ok = ok and all(f"https://shop.example.com/main_1/abc.{n}.jpg" in naver for n in range(1, 6))
    av = C.image_candidates(["https://ex.com/p/b.avif"])
    ok2 = bool(av) and av[0] == "https://ex.com/p/b.avif" and "https://ex.com/p/b" in av
    check("image_candidates 회귀", ok and ok2, f"naver={naver} av={av}")


def test_3_download_images_alie_original_two():
    """3. download_images 알리 원본 2장 확보"""
    seen = []

    def fake_fetch(url):
        seen.append(url)
        if url in (CLEAN_A, CLEAN_B):
            return b"\xff\xd8\xff\xe0" + b"\x00" * 5000
        raise ConnectionError("404")

    row = {"page_id": "pid12345-0000-0000-0000-000000000000", "image_urls": [URL_A, URL_B]}
    with tempfile.TemporaryDirectory() as td:
        fake_file = Path(td) / "worker" / "mw_cabinet.py"
        fake_file.parent.mkdir(parents=True, exist_ok=True)
        with patch.object(C, "__file__", str(fake_file)):
            res = C.download_images(row, fetch=fake_fetch)
    ok = (res.get("ok") is True and len(res.get("paths") or []) == 2
          and res.get("rel") == ["hub-img/cab-pid12345000000000000000000000000-1.jpg",
                                 "hub-img/cab-pid12345000000000000000000000000-2.jpg"]
          and bool(seen) and seen[0] == CLEAN_A)
    check("download_images 알리 원본 2장", ok,
          f"ok={res.get('ok')} rel={res.get('rel')} seen0={seen[:1]} reason={res.get('reason')}")


def test_4_parse_detail_paragraph_row2():
    """4. parse_detail 한 문단(2행) — '없음' 부분일치 보존"""
    r = C.parse_detail(DETAIL_5[1])
    joined = json.dumps(r, ensure_ascii=False)
    ok = ("고농도 화학 물질 없음 표시" in r.get("specs", [])
          and len(r.get("specs", [])) >= 3 and len(r.get("selling_points", [])) >= 1
          and len(r.get("cautions", [])) >= 2 and "알리익스프레스 제휴" not in joined)
    check("parse_detail 한 문단(2행)", ok, f"r={str(r)[:240]}")


def test_5_parse_detail_measured_5():
    """5. parse_detail 실측 5건 전수"""
    ok = True
    detail = ""
    for i, raw in enumerate(DETAIL_5):
        r = C.parse_detail(raw)
        joined = json.dumps(r, ensure_ascii=False)
        one = (len(r.get("specs", [])) >= 3 and len(r.get("selling_points", [])) >= 1
               and len(r.get("cautions", [])) >= 1 and "제휴" not in joined and "수수료" not in joined)
        if not one:
            ok = False
            detail = f"row{i + 1} lens={ {k: len(v) for k, v in r.items()} }"
    check("parse_detail 실측 5건 전수", ok, detail)


def test_6_parse_detail_placeholder_exact():
    """6. parse_detail 플레이스홀더 전체값만 (+ 제휴 문장 빈 리스트 assert)"""
    e = {"specs": [], "selling_points": [], "cautions": []}
    r1 = C.parse_detail("스펙\n- 없음\n- 확인 필요\n- 미확인\n- 고농도 화학 물질 없음 표시")
    ok1 = (r1.get("specs") == ["고농도 화학 물질 없음 표시"]
           and r1.get("selling_points") == [] and r1.get("cautions") == [])
    r2 = C.parse_detail("없음. 확인 필요. 미확인. 접이식")
    ok2 = (r2.get("specs") == [] and r2.get("selling_points") == ["접이식"]
           and r2.get("cautions") == [])
    r3 = C.parse_detail("없음. 확인 필요.")
    r4 = C.parse_detail("알리익스프레스 제휴(SiteStripe) 예상 수수료 약 7.0%(2026-12-10 확인 기준)")
    ok3 = r3 == e and r4 == e
    check("parse_detail 플레이스홀더 전체값만", ok1 and ok2 and ok3,
          f"r1={r1} r2={r2} r3={r3} r4={r4}")


def test_7_parse_detail_legacy_format():
    """7. parse_detail 기존 서식 회귀"""
    r = C.parse_detail("핵심 스펙\n- 스펙1\n- 스펙2\n장점\n- 장점1\n주의사항\n- 주의1")
    ok = (r.get("specs") == ["스펙1", "스펙2"] and r.get("selling_points") == ["장점1"]
          and r.get("cautions") == ["주의1"])
    check("parse_detail 기존 서식 회귀", ok, f"r={r}")


def test_8_parse_shipping_long():
    """8. parse_shipping 날짜 범위(장기)"""
    s1 = C.parse_shipping(SHIP_LONG_1)
    s2 = C.parse_shipping(SHIP_LONG_2)
    ok1 = s1 == {"shipping_fee": 0, "delivery_days": "12월 29일~1월 05일", "origin": "중국(CN Zhejiang)"}
    ok2 = s2 == {"shipping_fee": 0, "delivery_days": "12월 29일~1월 05일", "origin": "중국"}
    ok3 = s1.get("delivery_days") != "29일" and "표시" not in (s1.get("origin") or "")
    check("parse_shipping 날짜 범위(장기)", ok1 and ok2 and ok3, f"s1={s1} s2={s2}")


def test_9_parse_shipping_short():
    """9. parse_shipping 날짜 범위(단기)"""
    s = C.parse_shipping(SHIP_SHORT)
    ok = s == {"shipping_fee": 0, "delivery_days": "12월 27일~29일", "origin": "중국"}
    check("parse_shipping 날짜 범위(단기)", ok, f"s={s}")


def test_10_parse_shipping_regression():
    """10. parse_shipping 기존 회귀"""
    a = C.parse_shipping("배송비 3,000원 · 배송기간 2~3일 · 원산지 중국")
    b = C.parse_shipping("배송기간 5일 소요 · 원산지 중국")
    ok = (a == {"shipping_fee": 3000, "delivery_days": "2~3일", "origin": "중국"}
          and b.get("delivery_days") == "5일")
    check("parse_shipping 기존 회귀", ok, f"a={a} b={b}")


def test_11_recheck_price_stock_commafinds():
    """11. recheck_price_stock commafinds — 마진 25% 검사 제외(실제 래퍼 모양)"""
    row = {"title": "테스트 직구", "link": "https://ko.aliexpress.com/item/1005007065929168.html",
           "price": 14076, "cost": 14076, "channel": "commafinds"}

    def make_tool(price_krw):
        def _tool(name, params):
            if name == "aliexpress_product":
                return {"ok": True, "tool": "aliexpress_product",
                        "data": {"title": "테스트 직구", "price_krw": price_krw, "price": price_krw,
                                 "currency": "KRW", "url": row["link"], "images": []},
                        "error": None, "needs_login": False, "elapsed_s": 0.1}
            return None
        return _tool

    def tool_fail(name, params):
        if name == "aliexpress_product":
            return {"ok": False, "tool": "aliexpress_product", "data": None,
                    "error": "timeout", "needs_login": False, "elapsed_s": 0.1}
        return None

    r_ok = C.recheck_price_stock(row, tool=make_tool(14076))
    r_up = C.recheck_price_stock(row, tool=make_tool(16000))
    r_dn = C.recheck_price_stock(row, tool=make_tool(13000))
    r_fail = C.recheck_price_stock(row, tool=tool_fail)
    ok = (r_ok.get("ok") is True and r_ok.get("verdict") == "ok"
          and r_up.get("verdict") == "price_changed" and "가격 변동" in (r_up.get("reason") or "")
          and r_dn.get("ok") is True and r_dn.get("observed_price") == 13000
          and r_fail.get("ok") is False and r_fail.get("verdict") == "transient")
    check("recheck_price_stock commafinds", ok,
          f"ok={r_ok.get('verdict')} up={r_up.get('verdict')}/{r_up.get('reason')} dn={r_dn.get('verdict')} fail={r_fail.get('verdict')}")


def test_12_recheck_price_stock_comma_regression():
    """12. recheck_price_stock comma 회귀 — 마진 25% 미만 유지 + 품절 text 마커 + uncertain 통과"""
    row = {"title": "테스트 상품", "link": "https://example.com/product",
           "price": 10000, "cost": 8200, "channel": "comma"}
    row2 = {"title": "테스트 상품", "link": "https://example.com/product",
            "price": 10000, "cost": 6000, "channel": "comma"}

    def wrap(tool, data):
        return {"ok": True, "tool": tool, "data": data, "error": None, "needs_login": False, "elapsed_s": 0.1}

    def item(price):
        return {"title": "테스트 상품", "link": "https://example.com/product", "price": price,
                "prices": [price], "shipping_fee": 0, "rating": None, "review_count": None,
                "purchase_count": None, "image_url": ""}

    def tool_with(price):
        def _tool(name, params):
            if name == "naver_shopping_search":
                return wrap(name, {"keyword": "테스트 상품", "items": [item(price)], "checked_at": "2026-12-23T11:50:00"})
            return None
        return _tool

    def tool_page(text):
        def _tool(name, params):
            if name == "naver_shopping_search":
                return wrap(name, {"keyword": "테스트 상품", "items": [], "checked_at": "2026-12-23T11:50:00"})
            if name == "fetch_page":
                return wrap(name, {"url": "https://example.com/product", "title": "테스트 상품", "text": text, "images": []})
            return None
        return _tool

    r_low = C.recheck_price_stock(row, tool=tool_with(9500))
    r_ok = C.recheck_price_stock(row2, tool=tool_with(10000))
    r_out = C.recheck_price_stock(row, tool=tool_page("이 상품은 현재 품절입니다."))
    r_unc = C.recheck_price_stock(row, tool=tool_page("상품 상세 안내"))
    ok = (r_low.get("verdict") == "price_changed" and "마진율 25% 미만" in (r_low.get("reason") or "")
          and r_ok.get("ok") is True
          and r_out.get("verdict") == "out_of_stock"
          and r_unc.get("ok") is True and r_unc.get("verdict") == "ok"
          and r_unc.get("match_confidence") == "uncertain")
    check("recheck_price_stock comma 회귀", ok,
          f"low={r_low.get('verdict')}/{r_low.get('reason')} ok={r_ok.get('verdict')} out={r_out.get('verdict')} unc={r_unc.get('verdict')}/{r_unc.get('match_confidence')}")


def test_13_one_copy_and_row_to_job_fields():
    """13. 중복 정의 1벌 + row_to_job_fields 연결 (원본 경로 변수 사용)"""
    src = Path(ORIG_CABINET_FILE).read_text(encoding="utf-8")
    ok = (src.count("def image_candidates(") == 1 and src.count("def download_images(") == 1
          and src.count("def recheck_price_stock(") == 1)
    row1 = {
        "page_id": "43e670c1-3c75-8117-0000-000000000000",
        "title": "대용량 보관함 접이식 옷 보관함",
        "channel": "commafinds", "channel_label": "직구(쉼표 직구템)",
        "summary": "양면 휴대용 디자인의 대용량 접이식 옷 보관함",
        "demand": "검색어 'foldable storage box large' 확인",
        "link": "https://ko.aliexpress.com/item/1005007065929168.html",
        "price": 14076, "cost": 14076, "margin_rate": 7,
        "shipping_raw": SHIP_LONG_1, "detail_raw": DETAIL_5[0],
        "image_urls": [URL_A, URL_B], "hook": "이불·겨울옷 한 번에",
        "valid_until": "2026-12-30", "status": "대기",
    }
    j = C.row_to_job_fields(row1, ["/tmp/a1.jpg", "/tmp/a2.jpg"])
    pi = j.get("product_info") or {}
    ok2 = (len(pi.get("specs") or []) >= 3 and j.get("delivery_days") == "12월 29일~1월 05일"
           and j.get("origin") == "중국(CN Zhejiang)")
    check("중복 정의 1벌 + row_to_job_fields 연결", ok and ok2,
          f"counts={src.count('def image_candidates(')}/{src.count('def download_images(')}/{src.count('def recheck_price_stock(')} "
          f"specs={len(pi.get('specs') or [])} dd={j.get('delivery_days')} origin={j.get('origin')}")


def main():
    tests = [
        test_1_image_candidates_alie_primary,
        test_2_image_candidates_regression,
        test_3_download_images_alie_original_two,
        test_4_parse_detail_paragraph_row2,
        test_5_parse_detail_measured_5,
        test_6_parse_detail_placeholder_exact,
        test_7_parse_detail_legacy_format,
        test_8_parse_shipping_long,
        test_9_parse_shipping_short,
        test_10_parse_shipping_regression,
        test_11_recheck_price_stock_commafinds,
        test_12_recheck_price_stock_comma_regression,
        test_13_one_copy_and_row_to_job_fields,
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
