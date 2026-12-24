# -*- coding: utf-8 -*-
"""selfcheck_ali_price_parse.py — 직구(알리) 가격 재확인 오탐 수정(원가·미선택 옵션가) 자체 점검 (2026-12-25 SHP).

실측 근거(2026-12-25 06:11~06:12 탈락 3건 · 라이브 ko.aliexpress.com DOM 직접 확인):
  ① Ortizan 스피커    — 매출가 ₩32,400 인데 원가 ₩67,500 을 읽어 탈락
  ② UGREEN 마우스     — 매출가 ₩22,922 인데 원가 ₩38,777 을 읽어 탈락
  ③ 로코렌 파워뱅크   — 10000mAh(34,336원) 행인데 기본 선택 5000mAh(원가 23,830) 가격을 읽어 탈락
                         (10000mAh 옵션 클릭 후 실측 현재가 ₩34,336 · 원가 ₩39,299 확인)

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import os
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

import mw_cabinet as C  # noqa: E402
import mw_sourcing_browser as B  # noqa: E402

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


# 라이브 페이지에서 캡처한 ALI_PRICE_JS 결과(필요한 필드만)
ORTIZAN = {"current": ["₩32,400"], "origin": ["원가 ₩67,500"], "selected": ["검정색"],
           "body": ["원가 ₩67,500", "₩32,400", "₩35,100 할인됨"]}
UGREEN = {"current": ["₩22,922"], "origin": ["원가 ₩38,777"], "selected": [],
          "body": ["원가 ₩38,777", "₩22,922", "₩15,855 할인됨"]}
ROCOREN_5000 = {"current": ["₩19,925"], "origin": ["원가 ₩23,830"], "selected": ["5000mAh (5000밀리암페어시)"],
                "body": ["원가 ₩23,830", "₩19,925", "₩3,905 할인됨"]}
ROCOREN_10000 = {"current": ["₩34,336"], "origin": ["원가 ₩39,299"], "selected": ["10000mAh"],
                 "body": ["원가 ₩39,299", "₩34,336", "₩4,963 할인됨"]}


def test_price():
    a, sa = B.ali_price_from_info(ORTIZAN)
    b, sb = B.ali_price_from_info(UGREEN)
    c, sc = B.ali_price_from_info(ROCOREN_5000)
    d, sd = B.ali_price_from_info(ROCOREN_10000)
    check("ali_price_from_info: 라이브 3건 현재가 파싱 — Ortizan 32,400 · UGREEN 22,922 · 로코렌(5000) 19,925 · (10000) 34,336 (원가 아님)",
          (a, b, c, d) == (32400.0, 22922.0, 19925.0, 34336.0) and sa == sb == sc == sd == "current",
          f"{a}/{b}/{c}/{d} ({sa},{sb},{sc},{sd})")

    # 현재가 요소가 없을 때 본문 줄 폴백 — '원가' 줄·바로 다음 줄·'할인됨' 줄을 판매가로 읽지 않는다
    f1, s1 = B.ali_price_from_info({"body": ["원가", "₩38,777", "₩22,922", "₩15,855 할인됨"]})
    f2, s2 = B.ali_price_from_info({"body": ["원가 ₩67,500", "₩32,400", "₩35,100 할인됨"]})
    f3, s3 = B.ali_price_from_info({"origin": ["원가 ₩67,500"], "body": []})
    check("ali_price_from_info: 본문 폴백 — '원가' 줄·바로 다음 줄(UGREEN 실측 레이아웃)·'할인됨' 줄 제외 · 판매가 없으면 None",
          (f1, f2) == (22922.0, 32400.0) and s1 == s2 == "body" and f3 is None and s3 == "",
          f"fallback {f1}/{f2}/{f3}")


def test_option_selected():
    ok = (B.ali_option_selected(ROCOREN_5000, ["10000mAh"]) is False
          and B.ali_option_selected(ROCOREN_5000, ["5000mAh"]) is True
          and B.ali_option_selected(ROCOREN_10000, ["10000mAh"]) is True
          and B.ali_option_selected(ROCOREN_5000, []) is True
          and B.ali_option_selected({"selected": []}, ["10000mAh"]) is False)
    check("ali_option_selected: 선택 SKU(5000mAh) 와 목표 토큰(10000mAh) 불일치 → 클릭 필요 · 토큰 없으면 그대로", ok)
    # v1.1(뮤즈 TASK-189 필수 보완 4) — 목표 토큰 '전부' 일치 기준(용량·사이즈 두 축이면 둘 다)
    two = {"selected": ["10000mAh", "Silver"]}
    ok2 = (B.ali_option_selected(two, ["10000mAh", "Silver"]) is True
           and B.ali_option_selected(ROCOREN_5000, ["5000mAh", "Silver"]) is False
           and B.ali_option_selected(ROCOREN_10000, ["10000mAh", "30cm"]) is False)
    check("ali_option_selected v1.1: 목표 토큰 전부 일치해야 True — 하나만 맞으면 클릭 필요(용량+색상/사이즈 두 축)", ok2)
    # v1.2(뮤즈 TASK-190 필수 보완 1) — 부분 문자열 경계 · 쉼표 숫자 정규화
    ok3 = (B.ali_option_selected({"selected": ["15000mAh"]}, ["5000mAh"]) is False
           and B.ali_option_selected({"selected": ["172L"]}, ["72L"]) is False
           and B.ali_option_selected({"selected": ["12매"]}, ["2매"]) is False
           and B.ali_option_selected({"selected": ["10,000mAh"]}, ["10000mAh"]) is True
           and B.ali_option_selected({"selected": ["10000mAh "]}, ["10000mAh"]) is True)
    check("ali_option_selected v1.2: 경계 매칭 — 5000mAh≠15000mAh · 72L≠172L · 2매≠12매 · 선택 '10,000mAh' 는 10000mAh 와 일치",
          ok3 and B._ali_tok_in_text("72l", "172l") is False and B._ali_tok_in_text("72l", "블랙 72l 정리함") is True)


def test_tokens():
    roc = C.ali_option_tokens({"title": "로코렌 10000mAh 마그네틱 파워뱅크 Silver",
                               "detail_raw": "옵션 Silver 일반 표시가 34,336원. 10000mAh, 마그네틱 15W, USB-C 20W."})
    seam = C.ali_option_tokens({"title": "SEAMETAL 접이식 트렁크 보관함 72L",
                                "detail_raw": "제휴용. 옵션 72L 고정 표시가 21,100원, 무료배송."})
    ort = C.ali_option_tokens({"title": "Ortizan 블루투스 스피커 40W 검정색",
                               "detail_raw": "옵션 검정색 일반 표시가 32,400원. 40W, 블루투스 5.3, 재생 30시간, IP7."})
    ug = C.ali_option_tokens({"title": "UGREEN 블루투스 5.4 무선 마우스 Mouse",
                              "detail_raw": "옵션 Mouse 일반 표시가 22,922원. 블루투스 5.4+2.4G, 5000DPI, 6버튼."})
    check("ali_option_tokens: 로코렌→['10000mAh'] · SEAMETAL→['72L'] · Ortizan/UGREEN→[] (와트·DPI·시간은 옵션 토큰 아님)",
          roc == ["10000mAh"] and seam == ["72L"] and ort == [] and ug == [], f"{roc}/{seam}/{ort}/{ug}")
    # v1.1(뮤즈 TASK-189 필수 보완 4) — 상세에 5000/10000 나열돼 있어도 제목의 10000mAh 가 목표 · 단위별 첫 토큰 · 제목에 없을 때만 상세
    roc_list = C.ali_option_tokens({"title": "로코렌 10000mAh 마그네틱 파워뱅크", "detail_raw": "옵션 5000mAh/10000mAh 중 선택, 기본 5000mAh"})
    two_units = C.ali_option_tokens({"title": "보조배터리 10000mAh 30cm 케이블 포함", "detail_raw": "옵션 5000mAh"})
    same_unit = C.ali_option_tokens({"title": "파워뱅크 5000mAh 10000mAh 세트", "detail_raw": "옵션 10000mAh"})
    det_only = C.ali_option_tokens({"title": "보조배터리 마그네틱", "detail_raw": "옵션 10000mAh 고정, 기본 5000mAh"})
    check("ali_option_tokens v1.1: 상세 5000/10000 나열 제목 10000mAh → ['10000mAh'] · 두 축이면 ['10000mAh','30cm'] · 같은 단위 여럿이면 첫 토큰 · 제목에 없으면 상세 첫 토큰",
          roc_list == ["10000mAh"] and two_units == ["10000mAh", "30cm"] and same_unit == ["5000mAh"] and det_only == ["10000mAh"],
          f"{roc_list}/{two_units}/{same_unit}/{det_only}")
    # v1.2(뮤즈 TASK-190 필수 보완 1) — 쉼표 숫자 정규화 · 합산 표기(×2=) 목표 제외
    comma = C.ali_option_tokens({"title": "로코렌 10,000mAh 마그네틱 파워뱅크", "detail_raw": "옵션 5000mAh / 10000mAh, 기본 5000mAh"})
    calc = C.ali_option_tokens({"title": "보조배터리 5000mAh×2=10000mAh", "detail_raw": "옵션 10000mAh"})
    calc2 = C.ali_option_tokens({"title": "보조배터리 10000mAh", "detail_raw": "구성 5000mAh×2=10000mAh"})
    check("ali_option_tokens v1.2: '10,000mAh' 제목 → ['10000mAh'] · 제목이 합산 표기뿐이면 목표 없음 [] · 정상 제목은 그대로",
          comma == ["10000mAh"] and calc == [] and calc2 == ["10000mAh"], f"{comma}/{calc}/{calc2}")
    # v1.3(뮤즈 TASK-191 필수 보완 1) — 합산 문맥은 용량 토큰끼리 연산(×2·x2·=·+)할 때만 · '+ 케이스'·'+ 22.5W' 는 구성·스펙 나열
    plus_case = C.ali_option_tokens({"title": "보조배터리 10000mAh + 케이스 포함 고속충전"})
    plus_watt = C.ali_option_tokens({"title": "보조배터리 10000mAh + 22.5W 고속충전"})
    x2_space = C.ali_option_tokens({"title": "보조배터리 5000mAh x2 = 10000mAh"})
    plus_sum = C.ali_option_tokens({"title": "보조배터리 5000mAh+5000mAh=10000mAh"})
    check("ali_option_tokens v1.3: '10000mAh + 케이스'·'10000mAh + 22.5W' → ['10000mAh'] · '5000mAh x2 = 10000mAh'·'5000mAh+5000mAh=10000mAh' → []",
          plus_case == ["10000mAh"] and plus_watt == ["10000mAh"] and x2_space == [] and plus_sum == [],
          f"{plus_case}/{plus_watt}/{x2_space}/{plus_sum}")


def test_recheck_passes_tokens():
    seen = {}

    def tool(name, params):
        seen["name"], seen["params"] = name, params
        if name == "aliexpress_product":
            return {"ok": True, "data": {"price_krw": 34336, "currency": "KRW", "price": 34336, "stock_status": ""}}
        return {"ok": False, "data": None}

    row = {"channel": "commafinds", "title": "로코렌 10000mAh 마그네틱 파워뱅크 Silver",
           "link": "https://ko.aliexpress.com/item/1005007977968607.html", "price": 34336, "cost": 34336,
           "detail_raw": "옵션 Silver 일반 표시가 34,336원. 10000mAh, 마그네틱 15W, USB-C 20W."}
    res = C.recheck_price_stock(row, tool=tool)
    check("recheck_price_stock(알리): aliexpress_product 에 option_tokens ['10000mAh'] 를 넘기고 현재가 일치 → ok",
          seen.get("params", {}).get("option_tokens") == ["10000mAh"] and res.get("ok") is True
          and res.get("observed_price") == 34336 and res.get("verdict") == "ok",
          f"params={seen.get('params')} res={res.get('verdict')}/{res.get('observed_price')}")

    # 오탐 회귀: 가격이 실제로 바뀌었으면(예: 캐비넷 34,336 → 판매처 39,299) 여전히 price_changed 로 탈락해야 한다
    def tool2(name, params):
        return {"ok": True, "data": {"price_krw": 39299, "currency": "KRW", "price": 39299, "stock_status": ""}}

    res2 = C.recheck_price_stock(row, tool=tool2)
    check("recheck_price_stock(알리): 실제 가격 변동(34,336 → 39,299)은 기존대로 price_changed 탈락",
          res2.get("ok") is False and res2.get("verdict") == "price_changed", str(res2.get("verdict")))


def test_source():
    src = inspect.getsource(B.aliexpress_product)
    ok = ("ALI_PRICE_JS" in src and "ali_price_from_info(" in src and "option_tokens" in src
          and "ALI_CLICK_OPTION_JS" in src and "ali_option_selected(" in src
          and 'm_price = re.search(r"[₩$¥￥]' not in src
          and "price-kr--current--" in B.ALI_PRICE_JS and "sku-item--selected" in B.ALI_PRICE_JS
          and "sku-item" in B.ALI_CLICK_OPTION_JS and "clicked.push" in B.ALI_CLICK_OPTION_JS
          and "hasTok(" in B.ALI_CLICK_OPTION_JS and ".replace(/,/g, '')" in B.ALI_CLICK_OPTION_JS
          and "_ali_tok_in_text(t, sel)" in inspect.getsource(B.ali_option_selected)
          and "option_tokens" in inspect.getsource(C.recheck_price_stock)
          and "ali_option_tokens(row)" in inspect.getsource(C.recheck_price_stock))
    check("소스: aliexpress_product 현재가 요소 우선·옵션 클릭·본문 폴백(기존 첫 통화 regex 제거) · recheck 가 option_tokens 전달",
          ok)


test_price()
test_option_selected()
test_tokens()
test_recheck_passes_tokens()
test_source()

if fails:
    print("FAIL (%d건 / %d)" % (len(fails), total))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total}")
