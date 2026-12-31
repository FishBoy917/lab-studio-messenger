# -*- coding: utf-8 -*-
"""selfcheck_flyer_gate.py — 전단지 제휴 검증 게이트 G-01~G-13 자체 점검 (2026-12-29 FG-4).

DB·네트워크 없음(순수 함수) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. 실측 3건 fixture(양주눈꽃축제 · 그랜드 조선 부산 · 스플라스 리솜) 통과 + report 구조
  B~M. G-01~G-12 코드별 차단 사유(fail-closed · placeholder · 리뷰 인용 · 금지어 · 고지 정본 · 본문 안전)
  N. G-13 게시 직전 재게이트(row_hash 변경 → draft · 마감선 D-2 · 상시 재검증 revalidate_due)
  O. 고지 정본 A/B 가 코드 실물(mw_sns.ad_disclosure · hub-partners.json)과 글자 단위로 같은지 · 네트워크 의존 0
"""
import copy
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_gate as G  # noqa: E402
import mw_sns  # noqa: E402
from mw_core import REPO_ROOT  # noqa: E402

TODAY = date(2026, 12, 29)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


def mutate(base, **kw):
    d = copy.deepcopy(base)
    d.update(kw)
    return d


DUP_OK = G.db_dup_facts()

# ---------------------------------------------------------------- 실측 3건 fixture (2026-12-29 evidence 원문 값)
# 2026-12-31 DF — G-06 에 시작일 전(valid_from > 오늘) 차단(not_started)이 붙어, 자체점검 고정일(TODAY 2026-12-29) 기준으로
#   실측 원문 시작일(양주 2027-01-01 · 그랜드조선 2027-01-13)만 과거로 둔다(그 외 값은 원문 그대로).
FIX_YANGJU = {
    "partner": "coupang_travel", "mall": "", "platform": "coupang_travel", "disclosure_key": "coupang",
    "platform_label": "쿠팡트래블",
    "title": "2027 양주눈꽃축제 눈썰매장 입장권",
    "summary": ["평일 13,000원 · 주말·공휴일 16,000원", "2027.01.01~02.14 · 화요일 휴장 · 주차 무료"],
    "body_facts": [
        "평일 대인·소인 13,000원 (정가 16,000원 · 19% 할인)",
        "주말·공휴일 16,000원 (정가 19,000원)",
        "기간 2027.01.01 ~ 2027.02.14 · 매주 화요일 휴장",
        "경기도 양주시 장흥면 장흥자연휴양림 · 주차 무료",
        "눈썰매 8종 + 눈놀이광장 · 운영 10:00~17:00(입장마감 15:30)",
    ],
    "price": 13000, "orig_price": 16000, "discount_pct": 19,
    "price_text": "13,000원~", "orig_text": "16,000원", "off_text": "19%",
    "as_of": "2026-12-29", "valid_from": "2026-12-01", "valid_until": "2027-02-14",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 눈썰매/눈꽃축제",
    "source_url": "https://trip.coupang.com/tp/products/30000011323134",
    "official_media_url": "https://image15.coupangcdn.com/image/travelSeller/common/A00668506/5a549ac2.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:42:00+09:00",
    "media_sha256": "294c4708f72958dd4155defda16e7347fa467c9faa84d0160d8f0ddb7baacfb6",
    "tracking_url": "https://link.coupang.com/a/jRJlPDIKVU", "tracking_domain": "link.coupang.com",
    "hub_slug": "partner-coupang-travel-yangju-snow-festival",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "coupang_travel:2027양주눈꽃축제눈썰매장입장권",
    "account": "commafinds", "raw": {"ranking": 3}, "row_hash": "",
}
FIX_JOSUN = {
    "partner": "adpick", "mall": "trip.com", "platform": "adpick", "disclosure_key": "adpick",
    "platform_label": "애드픽·트립닷컴",
    "title": "그랜드 조선 부산 슈페리어 시티뷰 더블",
    "summary": ["1박 230,736원 (정가 528,000원 · 56%)", "해운대 · 헤븐리 풀 무료 입장"],
    "body_facts": [
        "정가 528,000원 → 230,736원 (56% 할인 · 세금·서비스비용 포함)",
        "2027.01.13~14 1박 · 성인 2명 기준 · 슈페리어 시티뷰 더블 27㎡",
        "무료 취소 2027.01.10 23:59 전 · 대기 없이 바로 확정",
        "헤븐리 풀(인피니티 풀) 무료 입장 1박당 1회 (성인 2명 + 만 13세 미만 2명)",
        "부산 해운대구 해운대해변로 292 · 체크인 15:00 · 체크아웃 11:00",
    ],
    "price": 230736, "orig_price": 528000, "discount_pct": 56,
    "price_text": "230,736원", "orig_text": "528,000원", "off_text": "56%",
    "as_of": "2026-12-29", "valid_from": "2026-12-01", "valid_until": "2027-01-14",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 호캉스(해운대 호텔)",
    "source_url": "https://kr.trip.com/hotels/detail/?hotelId=67688375&checkIn=2027-01-13&checkOut=2027-01-14&adult=2",
    # 실측 원본 파일명 1mc1912000uei4wk38F3F.jpg — 트립닷컴 이미지 CDN 호스트는 첫 실전 전 실측 추가(설계서 §12-8)
    "official_media_url": "https://kr.trip.com/images/1mc1912000uei4wk38F3F.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T11:15:00+09:00",
    "media_sha256": "cc8dedffb3a824905768f1765db28e31a38c3de4feb29ec4c7e9bd05ae44d861",
    "tracking_url": "https://bitl.bz/NvUUlT", "tracking_domain": "bitl.bz",
    "hub_slug": "partner-adpick-trip-grand-josun-busan",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "adpick:그랜드조선부산슈페리어시티뷰더블",
    "account": "commafinds", "raw": {"hotel_id": 67688375}, "row_hash": "",
}
FIX_SPLAS = {
    "partner": "coupang_travel", "mall": "", "platform": "coupang_travel", "disclosure_key": "coupang",
    "platform_label": "쿠팡트래블",
    "title": "스플라스 리솜 온천 워터파크 입장권 (~2027.02.28)",
    "summary": ["소인 28,100원~ (정가 40,000원 · 30%)", "충남 예산 덕산온천 · 상품평 86개"],
    "body_facts": [
        "대인 38,700원 · 소인 28,100원 (정가 40,000원 · 30% 할인)",
        "유효기간 2026.11.24 ~ 2027.02.28",
        "충청남도 예산군 덕산면 온천단지3로 45-7 · 덕산온천",
        "상품평 86개 · 별점 최고(★5)",
        "구매 후 알림톡 모바일티켓 QR → 현장 매표소에서 실물 티켓 교환",
    ],
    "price": 28100, "orig_price": 40000, "discount_pct": 30,
    "price_text": "28,100원~", "orig_text": "40,000원", "off_text": "30%",
    "as_of": "2026-12-28", "valid_from": "2026-11-24", "valid_until": "2027-02-28",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 온천/실내 워터파크",
    "source_url": "https://trip.coupang.com/tp/products/30000011473118",
    "official_media_url": "https://image.coupangcdn.com/image/travelSeller/common/A00221268/8bd01d7c.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-28T13:03:00+09:00",
    "media_sha256": "a34011c99e123ab1f6d92d1f063ffc7684ecdda4f274c629061b5bf598c78d9e",
    "tracking_url": "https://link.coupang.com/a/jQes9M5Y84", "tracking_domain": "link.coupang.com",
    "hub_slug": "partner-coupang-travel-splas-resom",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "coupang_travel:스플라스리솜온천워터파크입장권",
    "account": "commafinds", "raw": {"ranking": 1}, "row_hash": "",
}

CANON_A_COUPANG = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
GOOD_BODY = (
    CANON_A_COUPANG + "\n\n"
    "경기 양주 '제14회 양주눈꽃축제' 눈썰매장이에요.\n\n"
    "✔ 평일 대인·소인 13,000원 (정가 16,000원 · 19% 할인)\n"
    "✔ 기간 2027.01.01 ~ 2027.02.14 · 매주 화요일 휴장\n"
    "✔ 경기도 양주시 장흥면 장흥자연휴양림 · 주차 무료\n\n"
    "가격·재고는 2026.12.29 기준이니 결제 전에 확인하세요.\n\n#광고 #양주눈꽃축제\n\n"
    "https://link.coupang.com/a/jRJlPDIKVU"
)
GOOD_FIRST = ""   # 2026-12-30 FL — 전단지 본문 링크 1개 직접 표시 전환: 첫 댓글 없음
GOOD_DRAFT = {"body": GOOD_BODY, "first_comment": ""}


def gate(item, **kw):
    return G.run_gate(item, today=kw.pop("today", TODAY), dup=kw.pop("dup", DUP_OK), draft=kw.pop("draft", None))


def failed(report, code):
    return not report["checks"][code]["pass"]


# ====================================================================== A. 실측 3건 통과
for name, fx in (("양주", FIX_YANGJU), ("그랜드조선", FIX_JOSUN), ("스플라스", FIX_SPLAS)):
    r = gate(fx)
    ok_codes = [c for c in G.GATE_CODES[:12] if r["checks"][c]["pass"]]
    check(f"A {name} — G-01~G-12 전부 통과 · ok=True", r["ok"] is True and len(ok_codes) == 12 and r["blocked_reason"] == "",
          json.dumps({c: r["checks"][c] for c in G.GATE_CODES[:12] if not r["checks"][c]["pass"]}, ensure_ascii=False))
    check(f"A {name} — report 구조(gate_version·policy_version·checked_at·row_hash·checks)",
          r.get("gate_version") == "FG-2" and r.get("policy_version") == G.POLICY_VERSION
          and bool(r.get("checked_at")) and re.match(r"^[0-9a-f]{64}$", r.get("row_hash", ""))
          and list(r["checks"].keys()) == list(G.GATE_CODES[:12]))
check("A4 정상 draft(정본 A 첫 줄 · 맨 끝 추적 링크 1개 · 해시태그 2 · #광고 · 첫 댓글 없음) → G-10·G-12 통과",
      gate(FIX_YANGJU, draft=GOOD_DRAFT)["ok"] is True)
check("A5 본문 링크 토큰 = 추적 링크 1개 · 맨 끝 줄 일치 · body_link_problem ''",
      G.body_link_tokens(GOOD_BODY) == [FIX_YANGJU["tracking_url"]]
      and GOOD_BODY.strip().splitlines()[-1] == FIX_YANGJU["tracking_url"]
      and G.body_link_problem(GOOD_BODY, FIX_YANGJU["tracking_url"]) == "")

# ====================================================================== B. G-01 필수값
r = gate(mutate(FIX_YANGJU, as_of=None))
check("B1 as_of 누락 → G-01 missing:…as_of", failed(r, "G-01") and r["checks"]["G-01"]["reason"].startswith("missing:") and "as_of" in r["checks"]["G-01"]["reason"], r["checks"]["G-01"])
r = gate(mutate(FIX_YANGJU, title="양주 눈썰매장 가격 확인 필요"))
check("B2 placeholder '확인 필요' → placeholder:title", failed(r, "G-01") and r["checks"]["G-01"]["reason"] == "placeholder:title", r["checks"]["G-01"])
r = gate(mutate(FIX_YANGJU, policy_version="old"))
check("B3 policy_version 불일치 → policy_version_mismatch", failed(r, "G-01") and r["checks"]["G-01"]["reason"] == "policy_version_mismatch")
r = gate(mutate(FIX_YANGJU, body_facts=[]))
check("B4 body_facts 빈 목록 → missing 포함", failed(r, "G-01") and "body_facts" in r["checks"]["G-01"]["reason"])
r = gate(mutate(FIX_YANGJU, valid_until=None))
check("B5 기한 상품 valid_until 누락 → missing", failed(r, "G-01") and "valid_until" in r["checks"]["G-01"]["reason"])

# ====================================================================== C. G-02 제휴사·도메인 짝
r = gate(mutate(FIX_YANGJU, platform="adpick"))
check("C1 platform 불일치 → platform_mismatch", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "platform_mismatch")
r = gate(mutate(FIX_YANGJU, disclosure_key="adpick"))
check("C2 disclosure_key 불일치 → disclosure_key_mismatch", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "disclosure_key_mismatch")
r = gate(mutate(FIX_YANGJU, tracking_domain="bitl.bz"))
check("C3 추적 도메인 불일치 → tracking_domain_mismatch", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "tracking_domain_mismatch")
r = gate(mutate(FIX_YANGJU, tracking_url="https://bit.ly/abc123"))
check("C4 타사 단축 URL(bit.ly) → short_url_third_party", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "short_url_third_party", r["checks"]["G-02"])
r = gate(mutate(FIX_JOSUN, mall="yanolja"))
check("C5 애드픽 몰 허용목록 밖(야놀자) → mall_mismatch", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "mall_mismatch")
r = gate(mutate(FIX_YANGJU, tracking_url="https://link.coupang.com/x1"))
check("C6 추적 URL 형식(/a/ 아님) → tracking_url_format", failed(r, "G-02") and r["checks"]["G-02"]["reason"] == "tracking_url_format")

# ====================================================================== D. G-03 소재
r = gate(mutate(FIX_YANGJU, official_media_url="https://evil.example.com/a.jpg"))
check("D1 공식 호스트 밖 소재 URL → media_host_not_allowed", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "media_host_not_allowed")
r = gate(mutate(FIX_YANGJU, source_url="https://shop.example.com/item/1"))
check("D2 공식 호스트 밖 상세 URL → media_host_not_allowed", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "media_host_not_allowed")
r = gate(mutate(FIX_YANGJU, official_media_url=""))
check("D3 공식 소재 없음 → no_official_media (HARD FAIL)", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "no_official_media")
r = gate(mutate(FIX_YANGJU, media_source="review_gallery"))
check("D4 media_source 에 review → review_media_forbidden", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "review_media_forbidden")
r = gate(mutate(FIX_YANGJU, official_media_url="https://image.coupangcdn.com/review/user1.jpg"))
check("D4b 소재 URL 에 review → review_media_forbidden", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "review_media_forbidden")
r = gate(mutate(FIX_YANGJU, video_available=True))
check("D5 영상 있음(1순위)인데 이미지로 대체 → video_must_be_used", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "video_must_be_used")
r = gate(mutate(FIX_YANGJU, video_available=True, official_media_type="video", media_source="official_detail_video",
                official_media_url="https://image15.coupangcdn.com/video/travelSeller/1.mp4"))
check("D6 영상 있음 + 공식 영상 → G-03 통과", r["checks"]["G-03"]["pass"] is True, r["checks"]["G-03"])
r = gate(mutate(FIX_YANGJU, official_media_type="video"))
check("D7 영상 없음(video_available=False)인데 video 유형 → media_type_mismatch", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "media_type_mismatch")
r = gate(mutate(FIX_YANGJU, video_checked_at=None))
check("D8 영상 유무 확인 시각 없음 → video_checked_missing", failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "video_checked_missing")

# ====================================================================== E. G-04 리뷰 0건
r = gate(mutate(FIX_YANGJU, body_facts=["“객실이 정말 넓어요” 라는 후기"]))
check("E1 따옴표 인용 → review_quote_used", failed(r, "G-04") and r["checks"]["G-04"]["reason"] == "review_quote_used")
r = gate(mutate(FIX_YANGJU, summary=["리뷰에 따르면 친절해요"]))
check("E2 '리뷰에 따르면' → review_quote_used", failed(r, "G-04") and r["checks"]["G-04"]["reason"] == "review_quote_used")
r = gate(mutate(FIX_YANGJU, body_facts=["상품평 440개 · 별점 최고"]))
check("E3 '상품평 440개' 같은 개수 표기는 허용(fact)", r["checks"]["G-04"]["pass"] is True)

# ====================================================================== F. G-05 가격·할인율·as_of
r = gate(mutate(FIX_YANGJU, discount_pct=25))
check("F1 할인율 계산 불일치 → discount_mismatch", failed(r, "G-05") and r["checks"]["G-05"]["reason"] == "discount_mismatch")
r = gate(mutate(FIX_YANGJU, as_of="2026-12-26"))
check("F2 as_of 오래됨 → stale_as_of", failed(r, "G-05") and r["checks"]["G-05"]["reason"] == "stale_as_of")
r = gate(mutate(FIX_YANGJU, as_of="2026-12-30"))
check("F3 미래 as_of → future_as_of", failed(r, "G-05") and r["checks"]["G-05"]["reason"] == "future_as_of")
r = gate(mutate(FIX_YANGJU, price_text="12,000원~"))
check("F4 price_text 오기 → price_text_mismatch", failed(r, "G-05") and r["checks"]["G-05"]["reason"] == "price_text_mismatch")
FREE_ITEM = mutate(FIX_YANGJU, price=0, orig_price=0, discount_pct=0, price_text="사전등록 0원", orig_text="현장 20,000원", off_text="무료")
check("F5 무료 사전등록(price 0 · orig 0 · 무료 표기) → G-05 통과", gate(FREE_ITEM)["checks"]["G-05"]["pass"] is True, gate(FREE_ITEM)["checks"]["G-05"])
r = gate(mutate(FIX_YANGJU, orig_price=10000, price_text="13,000원~", orig_text="10,000원"))
check("F6 정가 <= 특가 → orig_price_invalid", failed(r, "G-05") and r["checks"]["G-05"]["reason"] == "orig_price_invalid")

# ====================================================================== G. G-06 유효기간·상시 재검증
r = gate(mutate(FIX_YANGJU, valid_from="2026-12-01", valid_until="2026-12-30"))
check("G1 마감선 D-1(2026-12-30) → too_soon", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "too_soon")
r = gate(mutate(FIX_YANGJU, valid_from="2026-12-01", valid_until="2026-12-28"))
check("G2 이미 만료 → already_expired", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "already_expired")
r = gate(mutate(FIX_YANGJU, valid_from="2027-03-01"))
check("G3 valid_from > valid_until → validity_invalid", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "validity_invalid")
ONGOING = mutate(FIX_YANGJU, ongoing=True, valid_until=None, valid_from=None, revalidate_at="2027-01-12")
check("G4 상시 상품(ongoing · valid_until null · revalidate_at = as_of+14일) → G-06 통과", gate(ONGOING)["checks"]["G-06"]["pass"] is True, gate(ONGOING)["checks"]["G-06"])
r = gate(mutate(ONGOING, revalidate_at="2027-01-10"))
check("G5 상시 재검증일이 as_of+14일 아님 → revalidate_at_mismatch", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "revalidate_at_mismatch")
r = gate(mutate(ONGOING, as_of="2026-12-01", revalidate_at="2026-12-15"))
check("G6 상시 재검증 기한 경과 → revalidate_due", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "revalidate_due", r["checks"]["G-06"])
r = gate(mutate(ONGOING, valid_until="2027-02-01"))
check("G7 상시인데 valid_until 있음 → validity_invalid", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "validity_invalid")
r = gate(mutate(FIX_YANGJU, valid_from="2026-12-30"))
check("G8 시작일 전(valid_from = 오늘+1) → G-06 not_started", failed(r, "G-06") and r["checks"]["G-06"]["reason"] == "not_started",
      r["checks"]["G-06"])
r = gate(mutate(FIX_YANGJU, valid_from="2026-12-29"))
check("G9 시작일 = 오늘(valid_from == today) → G-06 통과", r["checks"]["G-06"]["pass"] is True, r["checks"]["G-06"])

# ====================================================================== H. G-07 계절
r = gate(mutate(FIX_YANGJU, season_fit=False))
check("H1 season_fit=false → 'season_fit: 겨울 부적합' 차단", failed(r, "G-07") and r["checks"]["G-07"]["reason"].startswith("season_fit: 겨울 부적합"), r["checks"]["G-07"])
r = gate(mutate(FIX_YANGJU, season_fit="true"))
check("H2 season_fit 문자열 'true' → 차단(엄격 is True)", failed(r, "G-07"))
r = gate(mutate(FIX_YANGJU, season_tags=["summer"]))
check("H3 겨울인데 season_tags 여름만 → 차단", failed(r, "G-07"))
check("H4 season_tags 복수(winter+spring) 교집합 있음 → 통과", gate(mutate(FIX_YANGJU, season_tags=["winter", "spring"]))["checks"]["G-07"]["pass"] is True)

# ====================================================================== I. G-08 중복 0
r = gate(FIX_YANGJU, dup=None)
check("I1 dup 사실 없음 → dup_facts_missing (fail-closed)", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "dup_facts_missing")
r = gate(FIX_YANGJU, dup={"dedupe_30d": 0})
check("I2 dup 키 누락 → dup_facts_missing", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "dup_facts_missing")
r = gate(FIX_YANGJU, dup=G.db_dup_facts(dedupe_30d=1))
check("I3 30일 창 같은 dedupe_key → duplicate:recent_30d", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "duplicate:recent_30d")
r = gate(FIX_YANGJU, dup=G.db_dup_facts(tracking_30d=1))
check("I4 30일 창 같은 tracking_url → duplicate:recent_30d", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "duplicate:recent_30d")
r = gate(FIX_YANGJU, dup=G.db_dup_facts(hub_slug_exists=True))
check("I5 hub_slug 이미 있음 → duplicate:hub_slug", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "duplicate:hub_slug")
r = gate(FIX_YANGJU, dup=G.db_dup_facts(title_overlap=True))
check("I6 sns_logs posted 제목 겹침 → duplicate:title", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "duplicate:title")
r = gate(FIX_YANGJU, dup=G.db_dup_facts(link_overlap=True))
check("I7 sns_logs posted 링크 겹침 → duplicate:link", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "duplicate:link")
r = gate(mutate(FIX_YANGJU, hub_slug="Partner_Coupang Travel"))
check("I8 hub_slug 형식 위반 → hub_slug_format", failed(r, "G-08") and r["checks"]["G-08"]["reason"] == "hub_slug_format")

# ====================================================================== J. G-09 금지어
r = gate(mutate(FIX_YANGJU, title="땡처리 양주 눈썰매장"))
check("J1 쿠팡 금지어 '땡처리' → banned_phrase:땡처리", failed(r, "G-09") and r["checks"]["G-09"]["reason"] == "banned_phrase:땡처리")
r = gate(mutate(FIX_JOSUN, body_facts=["예약 시 보유 쿠폰 사용 가능"]))
check("J2 공통 금지어 '보유 쿠폰 사용 가능' → banned_phrase", failed(r, "G-09") and r["checks"]["G-09"]["reason"] == "banned_phrase:보유 쿠폰 사용 가능")
r = gate(mutate(FIX_YANGJU, summary=["최저가 보장 특가"]))
check("J3 '최저가 보장' → banned_phrase", failed(r, "G-09") and r["checks"]["G-09"]["reason"] == "banned_phrase:최저가 보장")
r = gate(FIX_YANGJU, draft={"body": CANON_A_COUPANG + "\n\n캐시백 5% 증정\n\n#광고", "first_comment": GOOD_FIRST})
check("J4 본문(draft)에 금지어 캐시백 → banned_phrase:캐시백", failed(r, "G-09") and r["checks"]["G-09"]["reason"] == "banned_phrase:캐시백", r["checks"]["G-09"])

# ====================================================================== K. G-10 대가성 고지 정본
r = gate(FIX_YANGJU, draft={"body": "양주 눈썰매장 소식\n\n" + CANON_A_COUPANG + "\n\n#광고", "first_comment": GOOD_FIRST})
check("K1 본문 첫 줄이 정본 A 아님 → disclosure_text_mismatch", failed(r, "G-10") and r["checks"]["G-10"]["reason"] == "disclosure_text_mismatch")
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY, "first_comment": "👉 https://link.coupang.com/a/jRJlPDIKVU\n" + CANON_A_COUPANG + "\n#광고"})
check("K2 첫 댓글이 정본 B 가 아님(A 문구) → disclosure_text_mismatch", failed(r, "G-10") and r["checks"]["G-10"]["reason"] == "disclosure_text_mismatch")
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY + "\nAD", "first_comment": GOOD_FIRST})
check("K3 'AD' 단독 축약 → disclosure_abbrev", failed(r, "G-10") and r["checks"]["G-10"]["reason"] == "disclosure_abbrev")
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY, "first_comment": GOOD_FIRST, "hub_disclosure": "광고글이에요"})
check("K4 허브 고지 문구 불일치 → disclosure_text_mismatch", failed(r, "G-10") and r["checks"]["G-10"]["reason"] == "disclosure_text_mismatch")
r = gate(FIX_YANGJU)
check("K5 draft 없음(1차 항목 검사) → G-10 통과(정본 정의 확인)", r["checks"]["G-10"]["pass"] is True)
r = gate(FIX_JOSUN, draft={"body": "애드픽 쇼핑메이트 활동의 일환으로 일정액의 수수료를 제공받습니다.\n\n부산 호캉스\n\n#광고\n\nhttps://bitl.bz/NvUUlT",
                           "first_comment": ""})
check("K6 애드픽 정본 A(첫 줄)·본문 맨 끝 추적 링크(첫 댓글 없음) → G-10·G-12 통과",
      r["checks"]["G-10"]["pass"] is True and r["checks"]["G-12"]["pass"] is True,
      (r["checks"]["G-10"], r["checks"]["G-12"]))

# ====================================================================== L. G-11 소재 원본성
r = gate(mutate(FIX_YANGJU, media_sha256=""))
check("L1 media_sha256 없음 → media_sha256_missing", failed(r, "G-11") and r["checks"]["G-11"]["reason"] == "media_sha256_missing")
r = gate(mutate(FIX_YANGJU, ai_image=True))
check("L2 AI 생성 이미지 → ai_image_forbidden", failed(r, "G-11") and r["checks"]["G-11"]["reason"] == "ai_image_forbidden")
r = gate(mutate(FIX_YANGJU, logo_used=True))
check("L3 로고 사용 → logo_forbidden", failed(r, "G-11") and r["checks"]["G-11"]["reason"] == "logo_forbidden")
r = gate(mutate(FIX_YANGJU, media_cropped=True))
check("L4 크롭/재편집 → media_reencoded", failed(r, "G-11") and r["checks"]["G-11"]["reason"] == "media_reencoded")
check("L5 실측 3건 모두 G-11 통과", all(gate(fx)["checks"]["G-11"]["pass"] for fx in (FIX_YANGJU, FIX_JOSUN, FIX_SPLAS)))

# ====================================================================== M. G-12 본문 안전 (2026-12-30 FL — 본문 맨 끝 추적 링크 1개 직접 표시)
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY + "\nhttps://link.coupang.com/a/jRJlPDIKVU", "first_comment": ""})
check("M1 본문에 링크 2개(맨 끝 추적 링크 + 같은/다른 링크) → too_many_links",
      failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "too_many_links", r["checks"]["G-12"])
r = gate(FIX_YANGJU, draft={"body": CANON_A_COUPANG + "\n\n양주 눈썰매장\n\n#광고\n\nhttps://bitl.bz/NvUUlT", "first_comment": ""})
check("M2 본문 링크 1개가 추적 링크가 아닌 다른 링크 → body_link_mismatch",
      failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "body_link_mismatch", r["checks"]["G-12"])
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY + "\n\n마지막 한 줄 더", "first_comment": ""})
check("M3 본문 링크가 맨 끝 줄이 아님(뒤에 글) → body_link_not_last",
      failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "body_link_not_last", r["checks"]["G-12"])
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY[:-len(FIX_YANGJU["tracking_url"])].rstrip(), "first_comment": ""})
check("M3b 본문 링크 0개 → body_link_missing",
      failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "body_link_missing", r["checks"]["G-12"])
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY + ("\n" + "가" * 260), "first_comment": ""})
check("M4 본문 500자 초과 → body_too_long", failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "body_too_long")
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY.replace("#광고 #양주눈꽃축제", "#광고 #양주눈꽃축제 #경기 #겨울"), "first_comment": ""})
check("M5 해시태그 3개 초과 → too_many_hashtags", failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "too_many_hashtags", r["checks"]["G-12"])
r = gate(FIX_YANGJU, draft={"body": GOOD_BODY.replace("#광고 ", ""), "first_comment": ""})
check("M5b #광고 없음 → missing_ad_hashtag", failed(r, "G-12") and r["checks"]["G-12"]["reason"] == "missing_ad_hashtag", r["checks"]["G-12"])
check("M6 draft 없음 → G-12 draft_absent 로 통과(1차 항목 검사)", gate(FIX_YANGJU)["checks"]["G-12"]["reason"] == "draft_absent")
check("M7 정상 본문 → G-12 통과", gate(FIX_YANGJU, draft=GOOD_DRAFT)["checks"]["G-12"]["pass"] is True)
check("M8 body_link_problem — 맨 도메인 링크도 토큰으로 잡는다(맨 끝 추적 링크 외 링크 금지)",
      G.body_link_tokens("안내 bitl.bz/NvUUlT\nhttps://link.coupang.com/a/jRJlPDIKVU") == ["bitl.bz/NvUUlT", "https://link.coupang.com/a/jRJlPDIKVU"]
      and G.body_link_problem("안내 bitl.bz/NvUUlT\nhttps://link.coupang.com/a/jRJlPDIKVU", FIX_YANGJU["tracking_url"]) == "too_many_links")

# ====================================================================== N. G-13 게시 직전 재게이트
rh = G.row_hash(FIX_YANGJU)
r = G.regate(FIX_YANGJU, stored_row_hash=rh, today=TODAY, dup=DUP_OK, draft=GOOD_DRAFT)
check("N1 row_hash 같음 + 조건 통과 → G-13 pass", r["ok"] is True and r["action"] == "pass" and r["code"] == "")
r = G.regate(mutate(FIX_YANGJU, price=12000, price_text="12,000원~", discount_pct=25), stored_row_hash=rh, today=TODAY, dup=DUP_OK, draft=GOOD_DRAFT)
check("N2 row_hash 바뀜(가격) → action='draft' · code='row_hash_changed' (게시 안 함)", r["ok"] is False and r["action"] == "draft" and r["code"] == "row_hash_changed")
D1_ITEM = mutate(FIX_YANGJU, valid_from="2026-12-01", valid_until="2026-12-31")
r = G.regate(D1_ITEM, stored_row_hash=G.row_hash(D1_ITEM), today=date(2026, 12, 30), dup=DUP_OK, draft=GOOD_DRAFT)
check("N3 마감선 D-1(valid_until = 오늘+1일) → blocked · code='too_soon'", r["ok"] is False and r["action"] == "blocked" and r["code"] == "too_soon", r)
r = G.regate(ONGOING, stored_row_hash=G.row_hash(ONGOING), today=date(2027, 1, 13), dup=DUP_OK, draft=GOOD_DRAFT)
check("N4 상시 상품 revalidate_at 경과 → blocked · code='revalidate_due'", r["ok"] is False and r["action"] == "blocked" and r["code"] == "revalidate_due", r)
r = G.regate(FIX_YANGJU, stored_row_hash="", today=TODAY, dup=DUP_OK, draft=GOOD_DRAFT)
check("N6 저장 row_hash 가 비어 있음 → action='draft' · code='row_hash_missing' (fail-closed)", r["ok"] is False and r["action"] == "draft" and r["code"] == "row_hash_missing", r)
NOT_STARTED = mutate(FIX_YANGJU, valid_from="2027-01-05")
r = G.regate(NOT_STARTED, stored_row_hash=G.row_hash(NOT_STARTED), today=TODAY, dup=DUP_OK, draft=GOOD_DRAFT)
check("N7 시작일 전(valid_from > 오늘) 게시 직전 재게이트 → blocked · code='not_started'",
      r["ok"] is False and r["action"] == "blocked" and r["code"] == "not_started", r)
check("N5 row_hash — 가격 변경 시 달라지고 제목만 변경 시 같다",
      G.row_hash(mutate(FIX_YANGJU, price=12000)) != rh and G.row_hash(mutate(FIX_YANGJU, title="다른 제목")) == rh)

# ====================================================================== O. 정본·의존성
for partner, key in (("coupang_travel", "coupang"), ("adpick", "adpick"), ("ohou", "ohou"), ("tenping", "tenping")):
    check(f"O1 {key} — 정본 B == mw_sns.ad_disclosure('{key}')",
          G.disclosure_b(partner) == mw_sns.ad_disclosure(key), repr(G.disclosure_b(partner)) + " vs " + repr(mw_sns.ad_disclosure(key)))
    sample = {"coupang": "https://link.coupang.com/a/X1", "adpick": "https://bitl.bz/X1",
              "ohou": "https://ozip.me/X1", "tenping": "https://poery.me/X1"}[key]
    check(f"O2 {key} — 첫 댓글 정본 == mw_sns.first_comment_text",
          G.first_comment_text(sample, partner) == mw_sns.first_comment_text(sample, key))
hub = json.loads((REPO_ROOT / "hub-partners.json").read_text(encoding="utf-8"))
disc = [str(x) for x in (hub.get("disclosures") or [])]
for partner in ("coupang_travel", "adpick", "ohou", "tenping"):
    check(f"O3 {partner} — 정본 A 가 hub-partners.json disclosures 에 그대로 있음", G.disclosure_a(partner) in disc, G.disclosure_a(partner))
src = (HERE / "mw_flyer_gate.py").read_text(encoding="utf-8")
check("O4 게이트는 네트워크·DB 의존 0 (urllib.request·requests·socket·db.q·urlopen 없음)",
      not any(tok in src for tok in ("urllib.request", "import requests", "socket", "db.q", "http.client", "urlopen")))
check("O5 GATE_VERSION='FG-2' · POLICY_VERSION='affiliate-policy-20261229'",
      G.GATE_VERSION == "FG-2" and G.POLICY_VERSION == "affiliate-policy-20261229")
check("O6 GATE_CODES = G-01..G-13 (13개) · evaluate 는 G-01~G-12 반환",
      G.GATE_CODES == tuple(f"G-{i:02d}" for i in range(1, 14)) and len(G.evaluate(FIX_YANGJU, today=TODAY, dup=DUP_OK)["checks"]) == 12)

# ====================================================================== P. 2026-12-29 FP-8 — 애드픽·트립닷컴 공식 갤러리 CDN 실측 호스트
r = gate(mutate(FIX_JOSUN, official_media_url="https://ak-d.tripcdn.com/images/1mc1912000uei4wk38F3F.jpg"))
check("P1 애드픽 트립닷컴 공식 갤러리 CDN(ak-d.tripcdn.com · 실측 원본 URL) → G-03 통과",
      r["checks"]["G-03"]["pass"] is True, r["checks"]["G-03"])
r = gate(mutate(FIX_JOSUN, official_media_url="https://aw-d.tripcdn.com/images/1mc5i12000uei4p627655.jpg"))
check("P2 tripcdn.com 하위 호스트(aw-d·dimg04 …)도 허용", r["checks"]["G-03"]["pass"] is True, r["checks"]["G-03"])
for bad_host in ("https://evil-tripcdn.com/images/x.jpg", "https://tripcdn.com.evil.kr/x.jpg",
                 "https://ak-d.tripcdn.com.attacker.kr/x.jpg"):
    r = gate(mutate(FIX_JOSUN, official_media_url=bad_host))
    check("P3 사칭 호스트 차단 — " + bad_host[:44],
          failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "media_host_not_allowed", r["checks"]["G-03"])
check("P4 adpick hosts 에 tripcdn.com 포함 · 다른 제휴사 hosts 무변경(tripcdn 없음)",
      "tripcdn.com" in G.PARTNERS["adpick"]["hosts"] and "tripcdn.com" not in G.PARTNERS["coupang_travel"]["hosts"]
      and "tripcdn.com" not in G.PARTNERS["ohou"]["hosts"] and "tripcdn.com" not in G.PARTNERS["tenping"]["hosts"])

# ====================================================================== Q. 2026-12-31 OH1 — 오늘의집 공식 상품 이미지 CDN(image.ohousecdn.com) 실측 호스트
OHOU_IMG = ("https://image.ohousecdn.com/i/bucketplace-v2-development/uploads/productions/"
            "164249353788080641.jpg?w=1200")
FIX_OHOU = mutate(FIX_YANGJU, partner="ohou", mall="", platform="ohou", disclosure_key="ohou",
                  platform_label="오늘의집",
                  source_url="https://store.ohou.se/goods/1158826", official_media_url=OHOU_IMG,
                  tracking_url="https://ozip.me/X1", tracking_domain="ozip.me",
                  hub_slug="partner-ohou-range-hood-filter", dedupe_key="ohou:주방3중망렌지후드필터")
r = gate(FIX_OHOU)
check("Q1 오늘의집 실측 상품(store.ohou.se 원문 · 공식 이미지 image.ohousecdn.com og:image) → G-03 통과 · G-01~G-12 전부 통과",
      r["ok"] is True and r["checks"]["G-03"]["pass"] is True,
      json.dumps({c: r["checks"][c] for c in G.GATE_CODES[:12] if not r["checks"][c]["pass"]}, ensure_ascii=False))
check("Q2 ohouse hosts = ohou.se + image.ohousecdn.com 1개만 추가 · 다른 제휴사 hosts 무변경(ohousecdn 없음)",
      G.PARTNERS["ohou"]["hosts"] == ("ohou.se", "image.ohousecdn.com")
      and all("ohousecdn.com" not in G.PARTNERS[p]["hosts"] for p in ("coupang_travel", "adpick", "tenping")))
for bad_media in ("https://asset.ohousecdn.com/static/AssetOhouseHorizontal/ohouse-horizontal.svg",
                  "https://prs.ohousecdn.com/x.jpg",
                  "https://image.ohousecdn.com.evil.kr/i/x.jpg",
                  "https://evil-image.ohousecdn.com/i/x.jpg"):
    r = gate(mutate(FIX_OHOU, official_media_url=bad_media))
    check("Q3 오늘의집 미허용·사칭 호스트 차단 — " + bad_media[:52],
          failed(r, "G-03") and r["checks"]["G-03"]["reason"] == "media_host_not_allowed", r["checks"]["G-03"])

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
