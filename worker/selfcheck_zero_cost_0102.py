# -*- coding: utf-8 -*-
"""selfcheck_zero_cost_0102.py — 2027-01-02 ZC: 0원 개선 3가지(눈깜빡 A/B 제목 · 벡터 장비 우선 · 전단지 제목 공식) 자체점검.

대표님 확정(2027-01-02 15:32 KST · 마크·뮤즈 최종 합의 `reports/2027-01-02-6채널-트렌드-마크-뮤즈-최종협의결과.md`):
  ① 눈깜빡 — 제목 앞머리 A or B 고르기 질문(`Do the colors disappear or stay?`) · TE 엔진 규칙·저대비·카운트다운은 그대로
  ② 벡터 라이더 랩 — RSS/판독 선정에서 오토바이 장비·용품(헬멧 김서림·방한·블랙박스·거치대) 소재 최우선(뉴스 슬롯 대체 금지)
  ③ 여행 전단지 — 제목 공식 `[시설] [N%할인] [가격대] + 본문 링크 확인📌`(고정댓글 없는 현행 = 본문 링크) · 제휴 고지 유지

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import inspect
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

import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_flyer_gate as G  # noqa: E402
import mw_flyer_publish as FP  # noqa: E402
import mw_routine_handlers as R  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


_cs = inspect.getsource(P.compose_script)
_psrc = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
_rsrc = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
_fsrc = (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8")

# ====================================================================== N. 눈깜빡 — A or B 고르기 질문 앞머리
check("N1 눈깜빡 영어 프롬프트 — TITLE OPENER RULE(A-or-B choice question) 1줄",
      "TITLE OPENER RULE (A-or-B choice question — hard, 2027-01-02)" in _cs
      and 'uses the word \\"or\\"' in _cs and "Do the colors disappear or stay?" in _cs
      and "the title MUST BEGIN with a short A-or-B choice question" in _cs)
check("N2 TITLE OPENER RULE 은 눈깜빡 영어 블록에 정확히 1곳", _cs.count("TITLE OPENER RULE") == 1,
      str(_cs.count("TITLE OPENER RULE")))
check("N3 TE 엔진 규칙 유지 — ENGINE RULE 1줄 그대로(at least 2 of 4요소)",
      "ENGINE RULE (title + first 2 seconds — hard)" in _cs and "at least 2 of:" in _cs
      and "CONDITION (if / when)" in _cs and "RESULT PROMISE" in _cs)
check("N4 저대비·카운트다운 규격 무변경 — 3컷 · 1컷 24자·숫자 15 · 2컷 15초 응시",
      "장면은 정확히 3개다" in _cs and "text 는 영어 24자 이내에 숫자 15 포함" in _cs
      and "2컷(15초 응시)" in _cs and "3컷(결과 확인, 7~10초)" in _cs)
check("N5 제목 영어 전용 규칙 유지", '제목(\\"title\\")도 반드시 영어로 쓴다' in _cs)
_titles = C.CHANNEL_CONFIG["nyunkkambbak"].get("fallback_titles") or []
check("N6 눈깜빡 폴백 제목 3종 — 모두 `... or ...?` A/B 질문형",
      len(_titles) == 3 and all(re.search(r"\bor\b", t) and t.strip().endswith("?") for t in _titles), str(_titles))
check("N7 눈깜빡 채널 규격 유지(25~30초·영어 음성 채널)",
      C.CHANNEL_CONFIG["nyunkkambbak"].get("min_s") == 25 and C.CHANNEL_CONFIG["nyunkkambbak"].get("max_s") == 30
      and C.CHANNEL_CONFIG["nyunkkambbak"].get("english") is True)

# ====================================================================== V. 벡터 — 장비·용품 소재 최우선
_vt_q = [q for g, q in R.NEWS_QUERIES if g == "벡터"]
_equip = ("오토바이 헬멧 when:7d", "오토바이 방한 when:7d", "이륜차 블랙박스 when:7d", "오토바이 거치대 when:7d")
check("V1 벡터 RSS 검색어 — 장비 4개(헬멧·방한·블랙박스·거치대) 추가",
      all(("벡터", q) in R.NEWS_QUERIES for q in _equip) and len(_vt_q) == 20, str(len(_vt_q)))
check("V2 장비 검색어는 벡터 그룹에만(다른 채널 그룹 0)",
      not any(g != "벡터" and any(k in q for k in ("헬멧", "방한", "블랙박스", "거치대")) for g, q in R.NEWS_QUERIES))
check("V3 NEWS_KEYWORDS — 장비 5단어(헬멧·김서림·방한·블랙박스·거치대)",
      all(k in R.NEWS_KEYWORDS for k in ("헬멧", "김서림", "방한", "블랙박스", "거치대")))
check("V4 판독 프롬프트 — 벡터 장비·용품 소재 최우선 1줄 + 뉴스 슬롯 대체 금지 문구",
      "벡터 장비·용품 소재 최우선(대표님 2027-01-02 확정 · 마크·뮤즈 합의)" in _rsrc
      and "같은 뉴스 슬롯 안의 소재 우선순위일 뿐이다" in _rsrc
      and "뉴스 슬롯을 다른 소재로 대체하지 않는다" in _rsrc
      and "슬롯 시간표·구성을 바꾸거나" in _rsrc)
check("V5 뉴스 슬롯 무변경 — NEWS_SLOT_CHANNELS 그대로(오늘의 한 장·벡터·등대지기)",
      R.NEWS_SLOT_CHANNELS == ("gakkeum", "vector", "lighthouse"))
check("V6 기존 벡터 검색어 유지(배달 수수료·배달의민족 쿠팡이츠·원천징수·프리랜서)",
      ("벡터", "배달 수수료 when:2d") in R.NEWS_QUERIES and ("벡터", "배달의민족 쿠팡이츠 when:2d") in R.NEWS_QUERIES
      and ("벡터", "배달 라이더 원천징수 when:2d") in R.NEWS_QUERIES and ("벡터", "프리랜서 원천징수 when:2d") in R.NEWS_QUERIES)
for _t in ("겨울철 오토바이 헬멧 김서림 방한용품 불티", "이륜차 블랙박스 판매 급증", "오토바이 거치대 인기"):
    check("V7 장비 기사 제목 키워드 게이트·1차 제외 필터 통과: " + _t[:24],
          any(kw in _t for kw in R.NEWS_KEYWORDS) and R._news_target_drop("vector", _t) == ("", ""),
          str(R._news_target_drop("vector", _t)))

# ====================================================================== F. 전단지 — 제목 공식
check("F1 제목 공식 상수 — `[시설] [N%할인] [가격대] + 본문 링크 확인📌`",
      FP.FLYER_TITLE_FORMULA_RULE == "[시설] [N%할인] [가격대] + 본문 링크 확인📌"
      and FP.FLYER_TITLE_TAIL == "본문 링크 확인📌")
_fixture = {"title": "대구 아쿠아리움 입장권 (~2027.01.31)", "discount_pct": 27, "price": 19600}
check("F2 제목 공식 계산 — 실측 할인율·가격대·마감 괄호 유지",
      FP.flyer_title_formula(_fixture)
      == "[대구 아쿠아리움 입장권] 27%할인 1만원대 본문 링크 확인📌 (~2027.01.31)",
      FP.flyer_title_formula(_fixture))
check("F3 제목 공식 계산 — 1박 가격 괄호 · 만원대",
      FP.flyer_title_formula({"title": "여수 깔라까따 호텔 & 리조트 더스위트 (1박 158,354원)",
                              "discount_pct": 27, "price": 158354})
      == "[여수 깔라까따 호텔 & 리조트 더스위트] 27%할인 15만원대 본문 링크 확인📌 (1박 158,354원)",
      FP.flyer_title_formula({"title": "여수 깔라까따 호텔 & 리조트 더스위트 (1박 158,354원)",
                              "discount_pct": 27, "price": 158354}))
check("F4 할인율·가격 없으면 그 조각 생략(없는 숫자 지어내기 0)",
      FP.flyer_title_formula({"title": "그랜드 조선 제주 디럭스", "price": None, "discount_pct": None})
      == "[그랜드 조선 제주 디럭스] 본문 링크 확인📌"
      and FP.flyer_title_formula({}) == "본문 링크 확인📌")
check("F5 가격대 경계 — 9,500→9천원대 · 10,000→1만원대 · 347,900→34만원대 · 0→무료 · 없음→빈값",
      FP.flyer_price_band(9500) == "9천원대" and FP.flyer_price_band(10000) == "1만원대"
      and FP.flyer_price_band(347900) == "34만원대" and FP.flyer_price_band(0) == "무료"
      and FP.flyer_price_band(None) == "")
_item = {"title": "대구 아쿠아리움 입장권 (~2027.01.31)", "partner": "coupang_travel", "discount_pct": 27,
         "price": 19600, "price_text": "19,600원", "body_facts": ["청소년·소인 19,600원 (정가 27,000원 · 27% 할인)"],
         "season_reason": "겨울 · 대구 동구 실내 아쿠아리움", "season_tags": ["winter"], "as_of": "2027-01-01",
         "tracking_url": "https://link.coupang.com/a/test1", "platform_label": "쿠팡트래블"}
_post = FP.compose_post(_item)
check("F6 본문 첫 줄 = 제휴 고지 정본 A 유지 · 첫 댓글 없음(본문 링크 직접 표시 그대로)",
      _post["body"].split("\n")[0] == G.disclosure_a("coupang_travel") and _post["first_comment"] == ""
      and _post["body"].strip().splitlines()[-1] == "https://link.coupang.com/a/test1")
check("F7 제목 공식 문구는 고정댓글을 안내하지 않는다(고정댓글 없는 현행과 일치)",
      "고정댓글" not in FP.FLYER_TITLE_FORMULA_RULE and "본문 링크 확인📌" in FP.FLYER_TITLE_FORMULA_RULE
      and "고정댓글이 없으므로" in _fsrc)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
