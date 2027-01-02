# -*- coding: utf-8 -*-
"""selfcheck_vector_tax_keywords.py — 벡터 라이더 랩 검색어·키워드 세무 축(세금·원천징수·소득세·프리랜서) 추가 자체점검 (2027-01-01 VK).

대표님 지시(2027-01-01 16:49 KST): "벡터 검색어·키워드에 세금/원천징수/소득세/프리랜서도 추가"
 - NEWS_QUERIES 벡터 그룹에 세무 검색어 4개(배달 라이더 세금·배달 라이더 원천징수·배달 라이더 소득세·프리랜서 원천징수)
 - NEWS_KEYWORDS 에 원천징수·소득세·프리랜서 추가("세금"은 등대 줄에 기존 포함)
 - 2027-01-01 원천징수 3.3%→2.2% 기사 제목이 벡터 키워드 게이트를 통과하고 1차 제외 필터에 걸리지 않는지 확인

DB·네트워크 없음 — `python selfcheck_vector_tax_keywords.py` → SELFCHECK OK n/n · exit 0
"""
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

import mw_routine_handlers as R  # noqa: E402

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


RH = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
VT_Q = [q for g, q in R.NEWS_QUERIES if g == "벡터"]
KW = R.NEWS_KEYWORDS

# ---------------------------------------------------------------- 1. 검색어 4개 추가(기존 12개 유지 → 16개 · 2027-01-02 ZC 장비 축 4개 추가 → 20개)
check("VK-1 벡터 검색어 = 기존 12개 + 세무 4개 + 장비 4개 = 20개", len(VT_Q) == 20, str(len(VT_Q)))
for _q in ("배달 라이더 세금 when:2d", "배달 라이더 원천징수 when:2d",
           "배달 라이더 소득세 when:2d", "프리랜서 원천징수 when:2d"):
    check(f"VK-2 벡터 검색어 포함: {_q}", ("벡터", _q) in R.NEWS_QUERIES)
check("VK-3 기존 벡터 검색어 유지(배달 수수료·배달의민족 쿠팡이츠·오토바이 교통법)",
      ("벡터", "배달 수수료 when:2d") in R.NEWS_QUERIES
      and ("벡터", "배달의민족 쿠팡이츠 when:2d") in R.NEWS_QUERIES
      and ("벡터", "오토바이 교통법 when:2d") in R.NEWS_QUERIES)
check("VK-4 세무 검색어는 벡터 그룹에만(등대·오늘의 한 장 그룹에 원천징수/프리랜서 검색어 없음)",
      not any(g != "벡터" and ("원천징수" in q or "프리랜서" in q) for g, q in R.NEWS_QUERIES))

# ---------------------------------------------------------------- 2. 키워드 4종(세금 기존 + 원천징수·소득세·프리랜서 추가)
for _k in ("세금", "원천징수", "소득세", "프리랜서"):
    check(f"VK-5 NEWS_KEYWORDS 포함: {_k}", _k in KW)
check("VK-6 NEWS_KEYWORDS_GAKKEUM 은 그대로(원천징수·프리랜서 미추가 · 세금 미포함 유지)",
      "원천징수" not in R.NEWS_KEYWORDS_GAKKEUM and "프리랜서" not in R.NEWS_KEYWORDS_GAKKEUM
      and "세금" not in R.NEWS_KEYWORDS_GAKKEUM)

# ---------------------------------------------------------------- 3. 실기사 제목 게이트 통과
TITLES = [
    "프리랜서 원천징수 3.3%, 1월 1일부터 2.2%…누가 그대로 3.3% 떼나 - 중기이코노미",
    "27 달라지는 세제] 프리랜서 원천징수 3.3%→2.2%…월세공제 한도 1400만원 - 세정일보",
    "월세 세액공제 한도 1000만→1400만원…프리랜서 원천징수 3.3→2.2% - 한국부동산뉴스",
]
for _t in TITLES:
    check("VK-7 제목 키워드 게이트 통과(벡터 그룹 → NEWS_KEYWORDS): " + _t[:34],
          any(kw in _t for kw in KW))
for _t in TITLES[:2]:
    check("VK-8 1차 제외 필터 통과(벡터): " + _t[:34], R._news_target_drop("vector", _t) == ("", ""),
          str(R._news_target_drop("vector", _t)))
# 언론사 꼬리 '한국부동산뉴스'는 기존 하드 제외어 '부동산'에 걸린다(세무 축과 무관한 기존 규칙 · 다른 언론사 기사로 수집됨)
check("VK-8b 기존 규칙 유지: 부동산 언론사 꼬리 제목은 하드 제외(부동산) — 회귀 아님",
      R._news_target_drop("vector", TITLES[2]) == ("부동산", ""), str(R._news_target_drop("vector", TITLES[2])))

# ---------------------------------------------------------------- 4. 소스 연결 확인
check("VK-9 handle_news 키워드 게이트 줄 유지(오늘의 한 장만 GAKKEUM 키워드)",
      '_kws = NEWS_KEYWORDS_GAKKEUM if group == "오늘의 한 장" else NEWS_KEYWORDS' in RH)
check("VK-10 세무 검색어 주석에 대표님 지시 이력", "2027-01-01 VK" in RH)
check("VK-11 판독 프롬프트 벡터 관심 축에 라이더·프리랜서 세금(원천징수·소득세) 명시",
      "라이더·프리랜서 세금(원천징수·소득세)" in RH
      and "라이더·프리랜서는 원천징수·소득세 쪽을 벡터로 고른다" in RH)
check("VK-12 기존 관심 축 문구 유지(등대·오늘의 한 장 배분 불변)",
      "등대지기(시니어) = 상속·증여·재산세" in RH and "오늘의 한 장(일반인) = 소득세·과표·비과세·연말정산" in RH
      and "직장인 소득세·과표·비과세·연말정산·식대/대중교통 공제 같은 일반인 생활 세금은 오늘의 한 장이 고른다" in RH)

if fails:
    print("FAIL ·", len(fails), "/", total)
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total} · exit 0")
