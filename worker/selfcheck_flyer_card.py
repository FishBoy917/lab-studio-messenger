# -*- coding: utf-8 -*-
"""selfcheck_flyer_card.py — 전단지 제휴 2차 카드 렌더러(mw_flyer_card) 자체 점검 (2026-12-29 FH-2).

DB·네트워크 없음(임시 폴더에 PNG 렌더) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 상수·경로(1080×1350 · 4MB · card_rel/official_rel · TEMPLATE_TONES 4 · 상품 데이터 하드코딩 0 · 네트워크 의존 0)
  B 실측 fixture 렌더 — 양주눈꽃축제(쿠팡트래블) · 그랜드 조선 부산(애드픽) — 크기·PNG·고지 띠·비율 유지·넘침 0
  C official_poster_missing(영상 + 포스터 없음) · official_image_missing · unknown_partner · missing_title
  D 넘침 검출 · 무료/상시 상품 · 유효기간·계절·기준일 문구 · 제휴사 4곳 고지 정본 일치
  E 공식 원본 사본 바이트 동일·해시 불일치 차단 · stage_assets(repo_root 배치)
  F inspect_card 실물 검사 · MAX_CARD_BYTES 초과 차단
"""
import copy
import hashlib
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_card as C  # noqa: E402
import mw_flyer_gate as G  # noqa: E402
from mw_core import REPO_ROOT  # noqa: E402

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


OFFICIAL_DIR = REPO_ROOT / "hub-img" / "affiliate"
YANGJU_IMG = OFFICIAL_DIR / "coupang-travel-yangju-snow-festival-official-1.jpg"
JOSUN_IMG = OFFICIAL_DIR / "adpick-trip-grand-josun-busan-official-1.jpg"
OHOU_IMG = OFFICIAL_DIR / "ohou-hoodfilter-official-1.jpg"
TENPING_IMG = OFFICIAL_DIR / "tenping-koreabuild-creative-800x1200.png"

# ---------------------------------------------------------------- 실측 3건 fixture (selfcheck_flyer_gate 와 같은 값)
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
    "as_of": "2026-12-29", "valid_from": "2027-01-01", "valid_until": "2027-02-14",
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
    "as_of": "2026-12-29", "valid_from": "2027-01-13", "valid_until": "2027-01-14",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 호캉스(해운대 호텔)",
    "source_url": "https://kr.trip.com/hotels/detail/?hotelId=67688375&checkIn=2027-01-13&checkOut=2027-01-14&adult=2",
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
FIX_OHOU = {
    "partner": "ohou", "mall": "", "platform": "ohou", "disclosure_key": "ohou", "platform_label": "오늘의집",
    "title": "품격리빙 주방 3중망 렌지 후드필터",
    "summary": ["정가 18,000원 → 9,600원 (47% 할인)", "3중망 알루미늄 · 주방 후드용"],
    "body_facts": ["정가 18,000원 → 9,600원 (47% 할인)", "3중망 알루미늄 필터 · 주방 후드용"],
    "price": 9600, "orig_price": 18000, "discount_pct": 47,
    "price_text": "9,600원", "orig_text": "18,000원", "off_text": "47%",
    "as_of": "2026-12-29", "valid_from": "2026-12-01", "valid_until": "2027-03-31",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 주방 난방",
    "source_url": "https://ohou.se/productions/1",
    "official_media_url": "https://ohou.se/img/1.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": "", "tracking_url": "https://ozip.me/FcJvfq9?af", "tracking_domain": "ozip.me",
    "hub_slug": "partner-ohou-hoodfilter-test", "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "ohou:테스트", "account": "commafinds", "raw": {}, "row_hash": "",
}
FIX_FREE = {
    "partner": "tenping", "mall": "", "platform": "tenping", "disclosure_key": "tenping", "platform_label": "텐핑",
    "title": "2027 코리아빌드위크 무료 사전등록",
    "summary": ["2월 17~20일 · 일산 킨텍스 제1전시장", "사전등록 0원 · 현장등록 20,000원"],
    "body_facts": ["사전등록 무료 (현장등록 20,000원)", "2027.02.17 ~ 02.20 · 일산 킨텍스 제1전시장"],
    "price": 0, "orig_price": 0, "discount_pct": 0,
    "price_text": "사전등록 0원", "orig_text": "", "off_text": "무료",
    "as_of": "2026-12-29", "valid_from": None, "valid_until": None,
    "ongoing": True, "revalidate_at": "2027-01-12",
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 실내 박람회",
    "source_url": "https://www.tenping.kr/campaign/1",
    "official_media_url": "https://www.tenping.kr/img/1.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": "", "tracking_url": "https://poery.me/AbCdEf", "tracking_domain": "poery.me",
    "hub_slug": "partner-tenping-koreabuild-test", "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "tenping:테스트", "account": "commafinds", "raw": {}, "row_hash": "",
}

SRC = (HERE / "mw_flyer_card.py").read_text(encoding="utf-8")

# ====================================================================== A. 상수·경로·의존성
check("A0 글꼴(Pretendard) 확보 — assets/fonts 또는 FLYER_FONT_DIR/시스템 폴백", bool(C.font_path("Bold")), C.font_path("Bold"))
check("A1 W/H = 1080×1350 · MAX_CARD_BYTES = 4MB · FOOTER_H 76", C.W == 1080 and C.H == 1350
      and C.MAX_CARD_BYTES == 4 * 1024 * 1024 and C.FOOTER_H == 76)
check("A2 card_rel(slug) = hub-img/affiliate/<slug>-info-card.png",
      C.card_rel("partner-x") == "hub-img/affiliate/partner-x-info-card.png")
check("A3 official_rel — 이미지 .jpg · 영상 .mp4 (official_media_type 기준)",
      C.official_rel("partner-x", {"official_media_type": "image"}) == "hub-img/affiliate/partner-x-official-1.jpg"
      and C.official_rel("partner-x", {"official_media_type": "video"}) == "hub-img/affiliate/partner-x-official-1.mp4")
check("A4 TEMPLATE_TONES = 제휴사 4곳(gate.PARTNERS 와 같은 키) · 필수 색 키 10개",
      tuple(C.TEMPLATE_TONES.keys()) == tuple(G.PARTNERS.keys())
      and all(all(k in tone for k in C.TONE_KEYS) for tone in C.TEMPLATE_TONES.values()))
check("A5 고지 정본 A 4곳이 소스에 하드코딩 0 (mw_flyer_gate.disclosure_a 참조)",
      all(G.disclosure_a(p) not in SRC for p in G.PARTNERS) and "이 포스팅은" not in SRC
      and "애드픽 쇼핑메이트" not in SRC)
check("A6 상품 숫자 하드코딩 0 (실측 fixture 의 가격 문자열이 소스에 없음)", "13,000" not in SRC and "230,736" not in SRC)
check("A7 네트워크·DB 의존 0 (urllib.request·requests·socket·db.q·urlopen 없음)",
      not any(tok in SRC for tok in ("urllib.request", "import requests", "socket", "db.q", "http.client", "urlopen")))
check("A8 mw_flyer_gate 를 그대로 쓴다(G is mw_flyer_gate) · disclosure_a 호출", getattr(C, "G", None) is G and "G.disclosure_a(" in SRC)
check("A9 CTA_TEXT == '자세한 정보·링크는 본문 링크 · 프로필 허브에서 →' · '첫 댓글' 문구 0 (FL-2 본문 링크 1개 규칙)",
      C.CTA_TEXT == "자세한 정보·링크는 본문 링크 · 프로필 허브에서 →" and "첫 댓글" not in C.CTA_TEXT and "첫 댓글" not in SRC,
      C.CTA_TEXT)
check("A10 row_hash — 날짜 빈 값(''·공백)은 None 과 같은 해시 (DB 행 null 정규화 · 적재 row_hash == DB 행 row_hash)",
      G.row_hash(mutate(FIX_YANGJU, revalidate_at="")) == G.row_hash(FIX_YANGJU)
      and G.row_hash(mutate(FIX_YANGJU, revalidate_at="  ")) == G.row_hash(FIX_YANGJU)
      and G.row_hash(mutate(FIX_FREE, valid_from="", valid_until="")) == G.row_hash(FIX_FREE))

# ====================================================================== B. 실측 fixture 렌더
with tempfile.TemporaryDirectory() as TD:
    tmp = Path(TD)

    r_y = C.render_card(FIX_YANGJU, YANGJU_IMG, tmp / "yangju.png")
    check("B1 양주눈꽃축제 렌더 ok · 1080×1350 · PNG · 4MB 이하",
          r_y.get("ok") is True and r_y.get("width") == 1080 and r_y.get("height") == 1350
          and r_y.get("format") == "PNG" and 0 < int(r_y.get("bytes") or 0) <= C.MAX_CARD_BYTES,
          {k: r_y.get(k) for k in ("ok", "reason", "width", "height", "bytes")})
    check("B2 양주 — checks 6개 모두 True (size·format·bytes·disclosure·overflow·ratio)",
          r_y.get("checks") == {"size_ok": True, "format_ok": True, "bytes_ok": True,
                                "disclosure_match": True, "overflow_zero": True, "image_ratio_ok": True}, r_y.get("checks"))
    check("B3 양주 — 하단 고지 띠 == gate.disclosure_a('coupang_travel')",
          r_y.get("footer_text") == G.disclosure_a("coupang_travel") and r_y.get("disclosure") == G.disclosure_a("coupang_travel"))
    check("B4 양주 — 이미지 비율 오차 ≤ 0.01 (crop 0 · 원본 860×1222 비율 유지)",
          r_y["image"]["orig_w"] == 860 and r_y["image"]["orig_h"] == 1222 and r_y["image"]["ratio_err"] <= C.IMAGE_RATIO_TOL,
          r_y.get("image"))
    check("B5 양주 — 제목 1~2줄로 맞춰 렌더 · 넘침 목록 비어 있음",
          1 <= len(r_y.get("title_lines") or []) <= 2 and r_y.get("overflow") == [])
    check("B6 양주 — 파일이 실제로 생겼고 sha256 64hex · 크기 inspect 와 일치",
          (tmp / "yangju.png").is_file() and len(r_y.get("sha256") or "") == 64
          and hashlib.sha256((tmp / "yangju.png").read_bytes()).hexdigest() == r_y["sha256"])

    r_j = C.render_card(FIX_JOSUN, JOSUN_IMG, tmp / "josun.png")
    check("B7 그랜드 조선 부산(애드픽) 렌더 ok · checks 6개 True",
          r_j.get("ok") is True and all(r_j.get("checks", {}).values()) and len(r_j.get("checks", {})) == 6, r_j.get("reason"))
    check("B8 그랜드 조선 — 고지 띠 == gate.disclosure_a('adpick')",
          r_j.get("footer_text") == G.disclosure_a("adpick"), r_j.get("footer_text"))
    check("B9 그랜드 조선 — 이미지 비율 유지(1535×1920 · 오차 ≤ 0.01)",
          r_j["image"]["orig_w"] == 1535 and r_j["image"]["orig_h"] == 1920 and r_j["image"]["ratio_err"] <= C.IMAGE_RATIO_TOL)

    # 제휴사 4곳 고지 정본 일치 — 오늘의집·텐핑까지 렌더로 확인
    r_o = C.render_card(FIX_OHOU, OHOU_IMG, tmp / "ohou.png")
    r_f = C.render_card(FIX_FREE, TENPING_IMG, tmp / "free.png")
    check("B10 오늘의집 렌더 ok · 고지 띠 == gate.disclosure_a('ohou')",
          r_o.get("ok") is True and r_o.get("footer_text") == G.disclosure_a("ohou"), r_o.get("reason"))
    check("B11 텐핑(무료·상시) 렌더 ok · 고지 띠 == gate.disclosure_a('tenping')",
          r_f.get("ok") is True and r_f.get("footer_text") == G.disclosure_a("tenping"), r_f.get("reason"))

    # ====================================================================== C. 차단 사유
    r_v = C.render_card(mutate(FIX_YANGJU, official_media_type="video"), None, tmp / "v1.png")
    check("C1 영상 상품 + 공식 포스터 없음 → ok False · reason='official_poster_missing' (설계서 §4-2-1)",
          r_v.get("ok") is False and r_v.get("reason") == "official_poster_missing" and not (tmp / "v1.png").exists(), r_v.get("reason"))
    r_v2 = C.render_card(mutate(FIX_YANGJU, official_media_type="video"), YANGJU_IMG, tmp / "v2.png")
    check("C2 영상 상품 + 공식 포스터 있음 → 카드 렌더 ok · 공식 사본 경로는 .mp4",
          r_v2.get("ok") is True and C.official_rel(FIX_YANGJU["hub_slug"], {"official_media_type": "video"}).endswith(".mp4"))
    r_m = C.render_card(FIX_YANGJU, str(tmp / "no-such.jpg"), tmp / "m.png")
    check("C3 공식 이미지 파일 없음 → reason='official_image_missing'", r_m.get("ok") is False and r_m.get("reason") == "official_image_missing")
    r_p = C.render_card(mutate(FIX_YANGJU, partner="unknown_mall"), YANGJU_IMG, tmp / "p.png")
    check("C4 모르는 제휴사 → reason='unknown_partner'", r_p.get("ok") is False and r_p.get("reason") == "unknown_partner")
    r_t = C.render_card(mutate(FIX_YANGJU, title="  "), YANGJU_IMG, tmp / "t.png")
    check("C5 제목 빈 값 → reason='missing_title'", r_t.get("ok") is False and r_t.get("reason") == "missing_title")

    # ====================================================================== D. 넘침 검출 · 문구
    r_ov = C.render_card(mutate(FIX_YANGJU, title="가" * 90,
                                body_facts=["나" * 300, "다" * 300]), YANGJU_IMG, tmp / "ov.png")
    check("D1 긴 제목·긴 사실 → overflow_zero False · ok False · overflow 목록 1개 이상",
          r_ov.get("ok") is False and r_ov["checks"]["overflow_zero"] is False and len(r_ov.get("overflow") or []) >= 1,
          r_ov.get("overflow"))
    check("D2 유효기간 문구 — 기한 상품 '유효기간 YYYY.MM.DD ~ YYYY.MM.DD'",
          C.validity_text(FIX_YANGJU) == "유효기간 2027.01.01 ~ 2027.02.14", C.validity_text(FIX_YANGJU))
    check("D3 상시 상품 — '상시 상품 · 재검증 YYYY.MM.DD' · 기준일 'YYYY.MM.DD 기준, 가격·재고 변동 가능'",
          C.validity_text(FIX_FREE) == "상시 상품 · 재검증 2027.01.12"
          and C.basis_text(FIX_YANGJU) == "2026.12.29 기준, 가격·재고 변동 가능")
    check("D4 계절 라벨 — winter → '겨울호' · 계절 태그 없으면 빈 문자열",
          C.season_label(FIX_YANGJU) == "겨울호" and C.season_label({"season_tags": []}) == "")
    check("D5 지역·테마 — raw.region_theme 우선 · 없으면 season_reason",
          C.region_theme(mutate(FIX_YANGJU, raw={"region_theme": "경기 양주 · 눈썰매"})) == "경기 양주 · 눈썰매"
          and C.region_theme(mutate(FIX_YANGJU, raw={})) == FIX_YANGJU["season_reason"])
    check("D6 body_facts 는 앞 2줄만 쓴다", C._fact_lines(FIX_YANGJU) == FIX_YANGJU["body_facts"][:2])
    check("D7 render 결과 키 — ok·path·width·height·bytes·sha256·disclosure·footer_text·checks·overflow·image·title_lines",
          all(k in r_y for k in ("ok", "path", "width", "height", "bytes", "sha256", "disclosure", "footer_text",
                                 "checks", "overflow", "image", "title_lines")))
    check("D8 checks 키 == size_ok·format_ok·bytes_ok·disclosure_match·overflow_zero·image_ratio_ok",
          set(r_y["checks"].keys()) == {"size_ok", "format_ok", "bytes_ok", "disclosure_match", "overflow_zero", "image_ratio_ok"})

    # ====================================================================== E. 공식 원본 사본 · stage_assets
    dest = tmp / "copy" / "o.jpg"
    cp = C.copy_official_media(YANGJU_IMG, dest, FIX_YANGJU["media_sha256"])
    check("E1 copy_official_media — 바이트 동일 사본 · 해시 일치 · dest 기록",
          cp.get("ok") is True and dest.read_bytes() == YANGJU_IMG.read_bytes()
          and cp.get("sha256") == FIX_YANGJU["media_sha256"] and cp.get("bytes") == YANGJU_IMG.stat().st_size)
    dest_bad = tmp / "copy" / "bad.jpg"
    cp_bad = C.copy_official_media(YANGJU_IMG, dest_bad, "0" * 64)
    check("E2 해시 불일치 → ok False · reason='media_sha256_mismatch' · 파일 안 씀",
          cp_bad.get("ok") is False and cp_bad.get("reason") == "media_sha256_mismatch" and not dest_bad.exists())
    root = tmp / "repo"
    st = C.stage_assets(root, FIX_YANGJU, YANGJU_IMG)
    check("E3 stage_assets — 카드·공식 원본을 repo_root/hub-img/affiliate/ 에 배치 · 반환 경로 일치",
          st.get("ok") is True and (root / st["card_rel"]).is_file() and (root / st["media_rel"]).is_file()
          and st["card_rel"] == "hub-img/affiliate/partner-coupang-travel-yangju-snow-festival-info-card.png"
          and st["media_rel"] == "hub-img/affiliate/partner-coupang-travel-yangju-snow-festival-official-1.jpg"
          and st["card_bytes"] == (root / st["card_rel"]).stat().st_size
          and st["media_bytes"] == YANGJU_IMG.stat().st_size,
          st.get("reason"))
    st2 = C.stage_assets(root, mutate(FIX_YANGJU, hub_slug=""), YANGJU_IMG)
    check("E4 hub_slug 없음 → stage_assets ok False · reason='missing_field:hub_slug'",
          st2.get("ok") is False and st2.get("reason") == "missing_field:hub_slug")
    st3 = C.stage_assets(root, FIX_JOSUN, JOSUN_IMG)
    check("E5 stage_assets 애드픽 — 공식 사본 해시 == item.media_sha256 (cc8dedff…)",
          st3.get("ok") is True and st3.get("media_sha256") == FIX_JOSUN["media_sha256"])

    # ====================================================================== F. inspect_card
    ins = C.inspect_card(tmp / "yangju.png")
    check("F1 inspect_card 실물 — ok True · PNG · 1080×1350 · bytes == 파일 크기",
          ins.get("ok") is True and ins.get("format") == "PNG" and ins.get("width") == 1080 and ins.get("height") == 1350
          and ins.get("bytes") == (tmp / "yangju.png").stat().st_size)
    ins_missing = C.inspect_card(tmp / "none.png")
    check("F2 inspect_card 없는 파일 → ok False · reason='missing_file'",
          ins_missing.get("ok") is False and ins_missing.get("reason") == "missing_file")
    ins_small = tmp / "small.png"
    from PIL import Image  # noqa: E402
    Image.new("RGB", (10, 10), (0, 0, 0)).save(ins_small, "PNG")
    ins_small_r = C.inspect_card(ins_small)
    check("F3 1080×1350 아닌 PNG → inspect_card ok False", ins_small_r.get("ok") is False)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
