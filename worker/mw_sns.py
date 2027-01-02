# -*- coding: utf-8 -*-
"""mw_sns.py — 홍보팀 SNS·댓글 자동화 본모듈 (#057d42d9, 2026-12-19)

연결: mw_routine_handlers.handle_promo(10:00·16:00 promo 루틴) · mw_routines.tick(process_promo_followups)
     · mw_youtube.build_pinned_comment(고정댓글 초안) · scripts/link_check.check_one(링크 점검)
     · mw_sns_post.post_pending_sns(Threads 자동 게시)

하는 일
  1) 채널별 자체 허브 링크 연결 — link_for(db, channel):
       https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=<channel>
       (2026-12-25 IP — 인포크 종합몰 폐기: 등록 상품 수와 무관하게 허브로 보낸다)
  2) 일상 스레드/인스타 홍보 초안 생성 — Groq(openai/gpt-oss-120b) → 실패 시 Gemini 무료 모델 폴백.
     12/17~12/18 수동 홍보 루틴의 문구 규칙 그대로: 허위 1인칭 체험담 금지, 효과 과장·근거 없는 수치·
     제품명·가격·구매 링크 금지, 존댓말 단문, 마지막 질문, 해시태그 ≤ 2.
  3) 상품/자체 허브 링크 유효성 검사(HTTP 상태) — 허브 링크 200 을 완료 기준으로 한다.
     쿠팡 파트너스 링크의 403 은 데이터센터 IP 차단(12/17 실측)이라 실패가 아닌 reachable_unknown 경고.
  4) 실행 이력 public.sns_logs 기록(status='draft').
  5) 7:3 비율(최근 10건 일상 7 : 광고 3) 유지 — 광고 초안은 최근 10건 광고가 3건 미만일 때만 1건.
  6) P2 승인 후 [홍보 후속] task(모아)가 생기면 초안·링크 점검·로그를 붙여 준다(process_promo_followups).
  7) 2026-12-29 TF — Threads 본문 링크 0 → 첫 번째 자기 댓글(first_comment)에 추적·허브 링크 + 대가성 고지(#광고).
     대가성 고지 문구는 본문 첫 줄(더보기 전) 고정 + 첫 댓글에도 같은 문구.
     generate_ad_draft·[홍보 후속] 초안은 body(링크 0) + first_comment 로 분리 저장하고,
     게시는 mw_meta_api 가 reply_to_id(본문 media_id)로 단다. 외부 댓글봇 답글엔 링크 0건 유지.
  8) 2026-12-29 SEP — SNS 채널 분리 운영(대표 확정): SNS_PLATFORMS 기준표로 유형별 허용 플랫폼을 정한다
     (product → youtube·instagram·threads·hub · daily/info → instagram·threads·blog · flyer/travel → threads·hub = Instagram 절대 제외).
     sns_instagram_blocked() 를 mw_meta_api 의 Instagram 게시 함수들이 코드 게이트로 막는다(fail-closed). log_flyer_post() 는 전단지 기록.
  9) 2026-12-30 PPAUSE — 일반 상품 제휴(내수·직구 상품 promo) Threads 게시 일시 중지 스위치(lab_settings 'sns.product_pause').
     켜지면(paused) ⑴ run_promo 는 상품 광고 초안을 만들지 않는다(일상 초안 2건은 그대로 — 7:3 유지)
     ⑵ process_promo_followups 는 상품(쇼핑 2채널) [홍보 후속] 초안을 건너뛴다(task 에 [mw_sns] 건너뜀 표시만).
     게시 단계 가드는 mw_sns_post — 전단지 제휴(flyer/travel) · 일상/정보(daily/info) ·
     유튜브 쇼츠·고정댓글 · hub.html 등록은 그대로 둔다.
     2027-01-01 PRA — 이 스위치는 Threads 전용: 쇼핑 2채널 Instagram 릴스는 mw_meta_api 가 스위치와 무관하게 계속 게시한다.
  10) 2026-12-30 FL — 대표님 결정(11:46 KST) 전단지(flyer) Threads 게시 규칙 전환: 첫 댓글 링크 분리 → **첫 줄 대가성 고지 유지 +
     본문 맨 끝 줄 제휴 링크 1개 직접 표시**(글당 링크 최대 1개 · 같은 링크 도토 0 · 첫 댓글 없음).
     compose·게이트는 mw_flyer_publish/mw_flyer_gate, 게시는 mw_meta_api.publish_threads_image/video(allow_body_link=True).
     일반 상품 광고 초안(7)과 [홍보 후속] 은 종전대로 본문 링크 0 + 첫 댓글(first_comment_text) 그대로다.

안전 게이트: 외부 SNS(Threads·Instagram) 자동 게시는 mw_sns_post (AI 1차 검수 → 대표 #mp4 결재 승인 → 게시) 로만 한다(직접 게시 없음).
게시는 루다/대표 확인 후. YouTube 댓글 실제 게시는 mw_youtube.post_comment(OAuth 있을 때만).

공개 시간표 연동(2026-12-19 대표 확정 · worker/mw_publish.py)
  · promo-1000(오전 10:00) → channel 'comma'  (쉼표의자리 10:00 공개 직후)
  · promo-1600(오후 16:00) → channel 'commafinds' (쉼표 직구템 16:00 공개 직후)
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, REPO_ROOT, lit, log
from mw_gemini import call_gemini, call_groq
from mw_channel_config import (CHANNEL_CONFIG, CHANNEL_NAMES, CHANNEL_SNS, SHOPPING_CHANNELS,
                               affiliate_disclosure, affiliate_platform)

# ---------------------------------------------------------------- 상수
HUB_BASE = (os.environ.get("LAB_HUB_BASE") or
            "https://fishboy917.github.io/lab-studio-messenger/hub.html").strip()
DEFAULT_CHANNEL = "comma"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
AD_RATIO_WINDOW = 10          # 최근 10건 기준
AD_RATIO_MAX = 3              # 광고 최대 3건
MIN_GAP_HOURS = 2             # 게시 최소 간격 안내 기준
# 2026-12-25 SHP — 채널-몰 짝(국내=쿠팡 · 직구=알리). mw_hub_register.HUB_PLATFORM 과 같은 짝.
CHANNEL_AFFILIATE_PLATFORM = {"comma": "coupang", "commafinds": "aliexpress"}
# 2026-12-31 GK — 오늘의 한 장(gakkeum)은 Threads 게시 안 함(대표님 지시) — 인스타(카드뉴스 캐러셀·영상 릴스)만.
THREADS_OFF_CHANNELS = ("gakkeum",)


def channel_affiliate_platform(channel: str) -> str:
    """채널 → 제휴 플랫폼 키(coupang | aliexpress | other) — 대가성 문구를 채널-몰 짝으로 고른다."""
    return CHANNEL_AFFILIATE_PLATFORM.get(str(channel or "").strip(), "other")


def ad_disclosure(platform: str) -> str:
    """광고 초안 대가성 문구 — 제휴사별로 고른다(알리 상품에 '쿠팡 파트너스' 문구 금지).
    2026-12-29 TF — notes/affiliate-platform-policy-gate-20261229.md 마스터 표 8개 제휴사:
    쿠팡·알리·오늘의집(ohou/ozip.me)·텐핑(tenping/poery.me)·테무(temu)·네이버(naver)·애드픽(adpick) + 그 외 일반 문구."""
    pf = str(platform or "").strip().lower()
    if pf == "aliexpress":
        return "※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다."
    if pf == "coupang":
        return "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다."
    if pf in ("ohou", "ohouse", "todayhouse") or "ozip.me" in pf:
        return "이 포스팅은 오늘의집 큐레이터 활동의 일환으로, 구매시 이에 따른 일정액의 수수료를 제공받습니다."
    if "tenping" in pf or "poery.me" in pf:
        return "이 포스팅은 텐핑 소문내기 활동의 일환으로, 광고주로부터 경제적 대가(수수료)를 제공받습니다."
    if "temu" in pf:                                      # 2026-12-29 TF — 제휴사 마스터 표(8개) 일치
        return "※ 테무 제휴 활동의 일환으로 일정액의 수수료를 제공받습니다."
    if "naver" in pf:
        return "※ 네이버 쇼핑 커넥트 활동의 일환으로 일정액의 수수료를 제공받습니다."
    if "adpick" in pf:
        return "※ 애드픽 쇼핑메이트 활동의 일환으로 일정액의 수수료를 제공받습니다."
    return "※ 이 게시물에는 제휴 링크가 포함되어 있으며, 구매 시 일정액의 수수료를 받습니다."


DISCLOSURE_MARKERS = ("※", "제휴", "파트너스", "어필리에이트", "큐레이터", "소문내기", "대가", "커넥트", "쇼핑메이트")


def is_disclosure_line(line: str) -> bool:
    """대가성 고지 줄인지 — '수수료' + 판매처·제휴 표시가 함께 있는 줄(본문 첫 줄 고정용)."""
    text = str(line or "")
    return "수수료" in text and any(m in text for m in DISCLOSURE_MARKERS)


def strip_disclosure(line: str) -> str:
    """고지 문구만 걷어낸 나머지 — '※ …' 앞 문장은 보존, '이 포스팅은 …' 고지로 시작하면 빈 문자열."""
    text = str(line or "").strip()
    if not is_disclosure_line(text):
        return text
    pos = text.find("※")
    if pos > 0:
        return text[:pos].strip()
    for lead in ("이 포스팅은", "본 포스팅은"):
        if text.startswith(lead):
            return ""
    parts = re.split(r"(?<=[.다])\s+", text)
    kept = [part for part in parts if not ("수수료" in part and any(m in part for m in DISCLOSURE_MARKERS))]
    return " ".join(kept).strip()


def first_comment_text(link: str, platform: str) -> str:
    """2026-12-29 TF — Threads 자기 첫 댓글 문구(추적·허브 링크 + 대가성 고지 + #광고) — 일반 상품 광고·[홍보 후속] 전용.
    본문(body)에는 링크 0개 — 링크는 이 첫 번째 댓글에만 넣는다.
    2026-12-30 FL — 전단지(flyer)는 이 경로를 쓰지 않는다: 본문 맨 끝에 제휴 링크 1개를 직접 표시하고 첫 댓글이 없다."""
    url = str(link or "").strip()
    if not url:
        return ""
    return ("👉 " + url + "\n" + ad_disclosure(platform).strip() + "\n#광고").strip()


# ---------------------------------------------------------------- 2026-12-29 SEP — SNS 채널 분리 운영
# 대표님 확정(2026-12-29 10:53) · notes/affiliate-platform-policy-gate-20261229.md §4 — 유형(content_type)별
# 게시 허용 플랫폼의 유일한 기준표(정책 표 그대로: SNS 플랫폼 + hub + blog 포함).
#   · product (소싱/상품 영상 · 내수·직구) → youtube · instagram(릴스) · threads · hub
#   · daily / info (일상·정보 글)          → instagram · threads · blog
#   · flyer / travel (전단지 제휴)          → threads · hub  (Instagram 절대 제외 — 코드 게이트가 이 표로 막는다)
# 별칭은 한글 표기용 최소한만 둔다. "제휴"·"영상"·"글"·"상품" 같은 넓은 말은 상품·전단지 어느 쪽인지 모호해
# 별칭으로 두지 않는다(프로그램 호출은 기준 키 product·daily·info·flyer·travel 을 그대로 넘긴다).
SNS_PLATFORMS = {
    "product": ("youtube", "instagram", "threads", "hub"),
    "daily": ("instagram", "threads", "blog"),
    "info": ("instagram", "threads", "blog"),
    "flyer": ("threads", "hub"),
    "travel": ("threads", "hub"),
}
SNS_INSTAGRAM_BLOCKED_TYPES = ("flyer", "travel")
SNS_CONTENT_TYPE_ALIASES = {
    "내수": "product", "직구": "product", "상품영상": "product", "상품 영상": "product", "reels": "product",
    "일상": "daily", "정보": "info",
    "전단지": "flyer", "제휴전단지": "flyer", "애드픽": "flyer", "adpick": "flyer",
    "여행": "travel", "쿠팡트래블": "travel", "쿠팡 트래블": "travel", "coupang_travel": "travel",
}


def sns_content_type(value) -> str:
    """유형 문자열 → 기준 키(product | daily | info | flyer | travel). 모르는 값은 소문자 원문 그대로(허용 목록 없음)."""
    v = str(value or "").strip().lower().replace("-", "_")
    return SNS_CONTENT_TYPE_ALIASES.get(v, v)


def sns_platforms_for(content_type) -> tuple[str, ...]:
    """유형별 게시 허용 플랫폼 — 기준표에 없는 유형(빈 값 포함)은 빈 튜플(막힘 · fail-closed)."""
    return tuple(SNS_PLATFORMS.get(sns_content_type(content_type), ()))


def sns_platform_allowed(content_type, platform) -> bool:
    """이 유형을 이 플랫폼에 게시해도 되는가 — 전단지·제휴(flyer·travel)는 instagram 불가."""
    return str(platform or "").strip().lower() in sns_platforms_for(content_type)


def sns_instagram_blocked(content_type) -> bool:
    """Instagram 게시 불허 — 기준표에 instagram 이 없는 유형은 모두 True (flyer·travel + 빈 값·모르는 유형 · fail-closed).
    product(내수·직구 상품 영상)·daily·info 만 False. 코드 게이트(mw_meta_api)가 이 함수로 막는다."""
    return not sns_platform_allowed(content_type, "instagram")


# ---------------------------------------------------------------- 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지
def is_product_ad_row(row: dict) -> bool:
    """일반 상품 제휴(내수·직구) 광고 행인가 — kind='ad' 이고 전단지·여행이 아닌 것.
    2026-12-30 PPAUSE — 전단지(source='flyer' 또는 evidence.content_type 이 flyer/travel) · 일상(daily)은 False."""
    r = row or {}
    if str(r.get("kind") or "") != "ad":
        return False
    if str(r.get("source") or "") == "flyer":
        return False
    ev = r.get("evidence") if isinstance(r.get("evidence"), dict) else {}
    return str(ev.get("content_type") or "") not in ("flyer", "travel")


def product_sns_pause_enabled(db) -> bool:
    """2026-12-30 PPAUSE — 상품 제휴 SNS 일시 중지 스위치(mw_settings.product_sns_paused) 랩퍼.
    못 읽으면 중지로 본다(fail-closed) — 상품 광고 초안을 만들지 않는다."""
    try:
        from mw_settings import product_sns_paused
        return bool(product_sns_paused(db))
    except Exception as error:  # noqa: BLE001 - 스위치 확인 실패 = 상품 광고 초안 보류
        log("WARN", f"[상품 제휴 중지 스위치] 확인 실패 — 상품 광고 초안 보류: {str(error)[:120]}")
        return True


def sns_account_channels() -> tuple[str, ...]:
    """Threads 계정이 매핑된 채널 — Meta 계정 매핑(mw_meta_api.CHANNEL_ACCOUNT)이 있는 채널만 SNS 글이 게시된다."""
    try:
        from mw_meta_api import CHANNEL_ACCOUNT
        return tuple(k for k, v in CHANNEL_ACCOUNT.items() if v)
    except Exception:  # noqa: BLE001 - 매핑을 못 읽으면 기본 3채널
        return ("comma", "commafinds", "gakkeum")


def account_channels(channel: str) -> tuple[str, ...]:
    """같은 Meta SNS 계정으로 게시되는 채널 묶음 — 7:3 비율·중복 검사를 계정 단위로 센다 (2026-12-25 AZ).
    comma·gakkeum → @comma.seat / commafinds → @alzzajikgu."""
    ch = str(channel or DEFAULT_CHANNEL).strip() or DEFAULT_CHANNEL
    try:
        from mw_meta_api import CHANNEL_ACCOUNT
        key = CHANNEL_ACCOUNT.get(ch) or ""
        if key:
            return tuple(k for k, v in CHANNEL_ACCOUNT.items() if v == key)
    except Exception:  # noqa: BLE001 - 매핑을 못 읽으면 그 채널만 센다
        pass
    return (ch,)


# 일상 스레드 주제 풀 (원룸·자취 살림 — 특정 상품명·가격 없이 공감·팁)
TOPIC_POOL = [
    "겨울철 좁은 욕실 물기와 곰팡이",
    "좁은 원룸의 충전기·케이블 정리",
    "겨울 원룸 창문 결로와 환기",
    "원룸 주방 조리대 수납과 기름때",
    "작은 옷장의 계절옷 정리",
    "냉장고 반찬통 정리와 유통기한 메모",
    "원룸 현관 신발·외투 정리",
    "겨울 실내 빨래 건조와 냄새",
    "싱크대 배수구 냄새 관리",
    "원룸 침대 시트·이불 관리",
    "전자레인지·인덕션 주변 기름때",
    "화장대·세면대 물때 정리",
    "좁은 책상 위 선 정리와 멀티탭",
    "겨울철 실내 습도와 가습기 관리",
    "현관문 틈새 바람과 문풍지 점검",
    "쓰레기 분리배출 요일과 봉투 정리",
    "원룸 벽면 손자국·테이프 자국",
    "주방 후드 필터 청소 주기",
    "욕실 수건·매트 교체 주기",
    "침대 밑 먼지와 틈새 청소",
    "작은 냉동실 칸칸이 정리",
    "원룸 인터폰·현관 보안 습관",
    "겨울철 문 손잡이·스위치 소독",
    "싱크대·욕실 타일 곰팡이 예방",
    "원룸 싱크대 상부장 정리와 유통기한 확인",
    "욕실 배수구 머리카락 거름망 관리",
    "겨울철 현관 우산꽂이와 물기 정리",
    "원룸 벽 콘센트 먼지와 안전 점검",
    "작은 냉장고 냄새 제거와 제빙기 청소",
    "침대 옆 협탁 정리와 수면 습관",
    "원룸 빨래 건조대 자리와 통풍",
    "주방 싱크대 하부장 곰팡이와 냄새",
    "작은 화장실 환풍기 먼지 청소",
    "현관문 소음 줄이는 문풍지 점검",
    "냉동실 성에 제거와 보관 순서",
    "원룸 책상 조명과 눈 피로 관리",
    "난방비 아끼는 단열 커튼과 창문 봉인",
    "겨울 전기요금 줄이는 온풍기 사용 습관",
    "보일러 온도와 외출 모드 설정 점검",
    "겨울 김서림 방지 — 욕실 거울 안개 줄이기",
    "전기장판 안전 사용과 접는 법",
    "겨울 손·발 시림 줄이는 실내 보온 습관",
    "난방 중 실내 빨래 냄새 잡기",
    "문풍지·단열시트 붙이는 위치",
    "겨울철 결로 줄이는 환기 3분 루틴",
    "가습기 물때와 필터 교체 주기",
    "주방 서랍 칸막이로 수저 정리",
    "냉장고 문 포켓 정리와 양념통",
    "욕실 샴푸·린스 바닥 정리대",
    "베란다 창고처럼 쓰지 않기 — 정리 순서",
    "이불·겨울옷 압축팩 보관",
    "서랍 속 양말·속옷 정리 칸",
    "책상 서류 보관함과 영수증 정리",
    "셀프 수납함 라벨 붙이기",
    "청소기·걸레 보관 자리 만들기",
    "원룸 베란다 화분 정리대",
    "문 뒤 후크 활용 수납",
    "좁은 주방 행주·조리도구 걸이",
    "배수구 트랩 냄새 역류 막기",
    "냉장고 김치 냄새 옮지 않게",
    "화장실 물때·석회 제거 순서",
    "싱크대 수전 물때 닦이기",
    "원룸 카펫·매트 먼지 털기",
    "고무장갑·행주 삶아 쓰기",
    "전자레인지 내부 냄새 제거",
    "정수기·커피머신 물때 관리",
    "창틀 먼지·물때 청소",
    "현관 매트 털기 주기",
    "베개·쿠션 먼지 진드기 관리",
    "변기 물때와 냄새 관리",
    "자취 한 끼 — 냉장고 재료 소진 순서",
    "전기밥솥 보온 시간과 밥 냄새",
    "계란·두부 유통기한과 보관 위치",
    "냉동밥 소분 보관과 데우기",
    "컵라면·즉석밥 양 줄이는 한 끼 조합",
    "양념장 소분해 두기",
    "냉장고 채소 신선도 유지법",
    "주방 세제 희석과 사용량",
    "프라이팬 기름때와 코팅 관리",
    "도시락 통 냄새 없이 씻기",
    "수세미 교체 주기와 삶기",
    "혼밥 식사 준비 5분 루틴",
    "수경재배 양액 농도와 교체 주기",
    "수경재배 상추 잎 수확 시기",
    "베란다 허브 키우기 물 주기",
    "수경재배 뿌리 썩음 예방",
    "겨울 실내 식물 냉해 막기",
    "수경재배 스펀지·정식 포트 관리",
    "식물 LED 등 빛 시간 조절",
    "수경재배 물 높이와 산소",
    "겨울철 오토바이 헬멧 김서림 줄이기",
    "추위 대비 손난로·핫팩 챙기기",
    "비 오는 날 배달 가방 방수 포장",
    "오토바이 시트 젖었을 때 관리",
    "장갑 젖었을 때 빨리 말리기",
    "겨울 라이더 보온 레이어 순서",
    "배달 가방 냄새와 위생 관리",
    "야간 운행 반사·시야 점검",
    "추운 날 배터리 방전 예방",
    "오토바이 체인·브레이크 겨울 점검",
    "라이더 허리·어깨 스트레칭",
    "장시간 운전 손목·목 관리",
    "겨울철 전기요금 아끼는 콘센트 습관",
    "공과금 자동이체일 정리",
    "카드 결제일과 고정지출 점검",
    "통신비 할인·약정 만료일 확인",
    "지출 영수증 앱으로 모으기",
    "연말정산 미리 준비 서류",
    "건강보험료·국민연금 확인 시기",
    "지방세·재산세 납부 달력",
    "스마트폰 야간 모드와 수면",
    "스마트폰 배터리 수명 관리",
    "겨울철 스마트폰 방전 대비",
    "사진·파일 정리 루틴",
    "비밀번호 관리 메모 대신 관리",
    "구독 서비스 결제 점검",
    "알림 정리와 집중 시간",
    "전기 감전 예방 멀티탭 정리",
    "재택 작업 책상 어깨 자세",
    "일주일 식단·장보기 메모",
    "연말 모임 뒤 음식물 쓰레기 처리",
    "명절·연휴 앞 전력·수도 점검",
    "택배 포장재 분리배출",
    "배달 음식 용기 세척과 분리배출",
    "폐건전지·폐형광등 버리는 곳",
    "오래된 약 버리기",
    "이불·패딩 세탁 시기",
    "김장·절임 배추 보관",
    "겨울 대비 차량(자전거·오토바이) 점검",
    "해가 짧은 날 일과 시간 관리",
    "원룸 소음 줄이는 발소리 매트",
    "이웃 층간소음 예방 생활 습관",
    "환기 어려운 겨울 실내 공기 정화",
    "미세먼지 많은 날 환기 시간",
    "침구 세탁·건조 주기",
    "욕실 난방 없이 따뜻하게 쓰기",
    "원룸 보일러실·가스 점검",
    "냉장고 정전 대비 보관",
    "비상용 물·손전등 준비",
    "새해 목표 작은 습관 하나 정하기",
]

DAILY_PERSONA = (
    "너는 한국어 스레드(Threads) 글을 쓰는 카피라이터다. 규칙: "
    "1) 실제로 겪지 않은 일을 겪은 것처럼 쓰지 않는다(허위 체험담 금지). "
    "특히 '저는 ~했어요', '~해봤는데 좋았어요', '덕분에 ~할 수 있었어요' 같은 1인칭 경험담을 절대 쓰지 않는다. "
    "운영자는 판매자이지 소비 후기를 쓰는 사람이 아니다. '~라는 분들이 많더라고요', '~하는 방법도 있어요' 같은 일반적 관찰·제안만 쓴다. "
    "2) 판매·효능 과장, 최상급 표현, 효과 보장, 근거 없는 수치·민간요법(베이킹소다·식초 배합 비율 등) 금지. "
    "3) 짧은 단문 위주, 존댓말, 담백한 말투. 이모지는 0~1개. "
    "4) 광고 문구·구매 유도·가격·제품명·링크는 넣지 않는다. "
    "5) 마지막은 부담 없는 질문 한 줄로 끝낸다. "
    "6) 해시태그는 최대 2개. "
    "7) 결과는 글 본문 하나만 출력한다(설명·번호·따옴표 없이)."
)

AD_PERSONA = (
    "너는 한국어 스레드·인스타그램용 짧은 광고 초안을 쓰는 카피라이터다. 규칙: "
    "1) 상품 정보에 주어진 사실만 쓴다(가격·구성·스펙을 지어내지 않는다). "
    "2) 허위 1인칭 체험담 금지 — '제가 써봤는데' 같은 말을 쓰지 않는다. "
    "3) 과장·최상급·효과 보장 금지. "
    "4) 맨 첫 줄에 지시에 준 대가성 문구를 글자 그대로 한 줄 넣는다(다른 플랫폼 문구로 바꾸지 않는다 — 쿠팡 파트너스 / 알리익스프레스 어필리에이트). "
    "5) 링크 주소(URL)는 본문에 쓰지 않는다 — 링크는 첫 번째 댓글에 따로 붙는다. "
    "6) 4~6문장, 해시태그 최대 3개. 결과는 글 본문 하나만 출력한다."
)


PINNED_HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")

PINNED_PERSONA = (
    "너는 유튜브 쇼츠 고정댓글을 쓰는 홍보팀 카피라이터다. 규칙: "
    "1) 실제로 겪지 않은 일을 겪은 것처럼 쓰지 않는다(허위 체험담 금지). 과장·최상급·효과 보장·근거 없는 수치 금지. "
    "2) 첫 줄은 '📌 ' 로 시작해 영상 제목을 자연스럽게 다듬은 한 줄, 그 아래 핵심 내용을 담백한 존댓말 단문 2~3줄로 요약하고, "
    "마지막에 공감을 부르는 질문 한 줄로 끝낸다. "
    "3) 쇼핑(쇼핑 2채널·상품 쇼츠)은 상품·가격·혜택을 주어진 사실만 쓰고 대가성 고지 문구를 반드시 포함한다 "
    "(지시에 준 대가성 고지 문구를 글자 그대로 한 줄 넣는다 — 다른 플랫폼 문구로 바꾸지 않는다). "
    "4) 정보성 채널은 공감·구독 유도 톤으로 쓴다. "
    "5) 링크 주소는 쓰지 않는다(링크는 시스템이 붙인다). 6) 400자 이내. "
    "7) 결과는 고정댓글 본문 하나만 출력한다(설명·따옴표·코드블록 없이). "
    "8) 원산지는 지시에 준 값만 쓰고, 없으면 원산지 문구를 만들지 않는다('원산지는 별도 표기되지 않았습니다'·'원산지 미표시' 같은 문구 금지)."
)

# 2026-12-25 SHP — 원산지 정보가 없는 상품에서 모델이 '원산지 미표기' 문구를 지어내면 템플릿으로 폴백한다.
ORIGIN_MISSING_PHRASES = ("별도 표기되지 않", "원산지가 별도", "원산지 미표시", "원산지 미표기",
                          "원산지는 표기되지", "원산지 정보 없음", "원산지 상단 미",
                          "원산지 미상", "원산지 확인되지", "원산지가 확인되지", "원산지 정보가 없")


def pinned_channel_kind(channel: str, shop23: bool = False, resale: bool = False) -> str:
    """고정댓글 유형 — english / shop23 / resale / shopping / info."""
    conf = CHANNEL_CONFIG.get(str(channel or "").strip()) or {}
    if conf.get("english"):
        return "english"
    if shop23:
        return "shop23"
    if resale and conf.get("shopping"):
        return "resale"
    if conf.get("shopping"):
        return "shopping"
    return "info"


def build_pinned_prompt(data: dict) -> str:
    data = data or {}
    ch = str(data.get("channel") or "").strip()
    kind = pinned_channel_kind(ch, bool(data.get("shop23")), bool(data.get("resale")))
    conf = CHANNEL_CONFIG.get(ch) or {}
    name = str(data.get("channel_name") or conf.get("name") or ch)
    lines = [f"영상 채널: {name} ({ch}) · 유형: {kind}",
             f"제목: {str(data.get('title') or '').strip()[:200]}"]
    summary = str(data.get("summary") or "").strip()
    if summary:
        lines.append(f"요약: {summary[:600]}")
    link = str(data.get("link") or "").strip()
    if link:
        lines.append(f"참고 링크(본문에 쓰지 말고 시스템이 붙임): {link}")
    # 2026-12-25 SHP — 원산지(고시 정보): 있으면 그 값만 쓰게 하고, 없으면 원산지 문구 자체를 금지한다
    origin = str(data.get("origin") or "").strip()
    if origin:
        lines.append(f"원산지(고시 정보): {origin} — 이 값만 쓰세요(다른 나라로 바꾸지 마세요).")
    elif kind in ("shopping", "shop23", "resale"):
        lines.append("원산지 정보 없음 — 원산지를 언급하지 마세요. '원산지는 별도 표기되지 않았습니다' 같은 문구도 쓰지 마세요.")
    hint = str((conf.get("pinned") or {}).get("comment_prompt") or "").strip()
    if kind == "english":
        lines.append(hint or "Write in English only. No Korean characters at all.")
    elif kind == "shopping":
        # 2026-12-24 CF: 플랫폼별 공정위 고지 문구 — 판매처 주소(link)로 고른다(쿠팡·알리·그 외 제휴)
        lines.append("쇼핑 채널 — 대가성 고지 문구를 반드시 한 줄 포함하세요(이 문구 그대로): " + affiliate_disclosure(link))
    elif kind == "shop23":
        lines.append("상품 쇼츠(23:00 공개) — 대가성 고지 문구를 반드시 한 줄 포함하세요: ※ 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.")
    elif kind == "resale":
        lines.append("사입(직접 판매) 상품 — 제휴 수수료 고지 문구('쿠팡 파트너스'·'어필리에이트')는 넣지 마세요. "
                     "판매처 링크 안내와 주어진 사실 정보만 담백하게 쓰세요.")
    else:
        lines.append("정보성 채널 — 공감·구독 유도 톤으로 써 주세요.")
    lines.append("고정댓글 본문만 출력하세요.")
    return "\n".join(lines)


SHOP23_PINNED_DISCLOSURE = "※ 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다."


def pinned_disclosure_exact(kind: str, link: str) -> str:
    """2026-12-26 TY: 고정댓글 대가성 고지 '정확한 원문' — LLM 이 글자를 바꿔 쓰지 못하게 글자 그대로 대조한다.
    · shopping: 쿠팡·알리 링크일 때만(affiliate_disclosure(link) 원문) · 그 외 플랫폼은 ''(기존 느슨한 검사 유지)
    · shop23: 고정 문구 1종(프롬프트 216행 원문과 같은 문자열) · 그 외 유형: ''(검사 없음)"""
    if kind == "shop23":
        return SHOP23_PINNED_DISCLOSURE
    if kind == "shopping" and affiliate_platform(link) in ("coupang", "aliexpress"):
        return affiliate_disclosure(link)
    return ""


def enforce_pinned_disclosure(text: str, expected: str) -> str:
    """LLM 이 대가성 고지 문구를 오타·바꿔쓰기로 냈으면(2026-12-25 UGREEN v2: '알리익스프레이스')
    '수수료'가 든 고지 줄 하나를 정확한 원문으로 교체해 돌려준다.
    · 고지 줄이 아예 없거나 · 정확한 원문과 함께 틀린 고지 줄이 더 있거나 · 바꾼 뒤에도 틀린 고지 줄이 남으면 ''(호출부가 템플릿 폴백)."""
    if not expected:
        return text
    marks = ("※", "제휴", "파트너스", "어필리에이트")

    def _disclosure_line(line: str) -> bool:
        return "수수료" in line and any(m in line for m in marks)

    lines = str(text or "").splitlines()
    bad = [i for i, ln in enumerate(lines) if _disclosure_line(ln) and expected not in ln]
    has_good = any(expected in ln for ln in lines)
    if not bad:
        return text if has_good else ""
    if has_good:
        return ""                        # 정확한 원문과 틀린 고지 줄이 함께 있으면 템플릿 폴백(뮤즈 TASK-272 필수 1)
    i = bad[0]
    ln = lines[i]
    pos = ln.find("※")
    if pos >= 0:                      # 고지 문구가 다른 문장과 한 줄에 있어도 ※ 부터 끝만 교체(앞 문장 보존)
        lines[i] = ln[:pos].rstrip() + ((" " if ln[:pos].strip() else "") + expected)
    else:
        lines[i] = expected
    out = "\n".join(lines)
    if expected not in out:
        return ""
    if any(_disclosure_line(x) and expected not in x for x in out.splitlines()):
        return ""                        # 아직 틀린 고지 줄이 남아 있으면 템플릿 폴백
    return out


def generate_pinned_comment(data: dict, template: str) -> dict:
    """홍보팀 카피라이터(무료: Groq → Gemini 폴백, _generate 재사용)가 고정댓글을 1건 작성.
    부적합(영어 채널 한글·쇼핑 대가성 고지 누락·빈 응답)이거나 모델 실패 시 기본 템플릿(template) 폴백."""
    data = data or {}
    ch = str(data.get("channel") or "").strip()
    kind = pinned_channel_kind(ch, bool(data.get("shop23")), bool(data.get("resale")))
    prompt = build_pinned_prompt(data)

    def _fallback(reason: str) -> dict:
        return {"ok": False, "text": template, "model": "template", "fallback": True, "reason": str(reason)[:160]}

    try:
        text, model = _generate(PINNED_PERSONA, prompt)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"고정댓글 카피 생성 실패({kind}): {str(error)[:120]}")
        return _fallback(f"generate 실패: {error}")
    text = (text or "").strip()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text).strip().strip('"').strip("“”").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)[:400].strip()
    if len(text) < 10:
        return _fallback("빈 응답")
    if kind == "english" and PINNED_HANGUL_RE.search(text):
        return _fallback("영어 채널에 한글 포함")
    if kind in ("shopping", "shop23"):
        expected = pinned_disclosure_exact(kind, str(data.get("link") or "").strip())
        if expected:
            fixed = enforce_pinned_disclosure(text, expected)
            if not fixed:
                return _fallback("쇼핑 대가성 고지 문구 불일치 — 정확한 원문 없음")
            text = fixed
    if kind in ("shopping", "shop23") and not ("수수료" in text and any(w in text for w in ("쿠팡", "파트너스", "어필리에이트", "제휴"))):
        return _fallback("쇼핑 대가성 문구 누락")   # 2026-12-24 CF: '수수료' + 제휴 표현이 함께 있어야 통과
    if not str(data.get("origin") or "").strip() and any(p in text for p in ORIGIN_MISSING_PHRASES):
        return _fallback("원산지 정보 없는 상품에 원산지 미표기 문구 생성")   # 2026-12-25 SHP — 추측 문구 차단
    link = str(data.get("link") or "").strip()
    if link and link not in text:
        text = (text + "\n" + link)[:500]
    return {"ok": True, "text": text, "model": str(model or "copy"), "fallback": False, "reason": ""}

# ---------------------------------------------------------------- 공통
def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def hub_link(channel: str) -> str:
    ch = (channel or DEFAULT_CHANNEL).strip()
    return f"{HUB_BASE}?ch={ch}"


def link_for(db, channel: str) -> str:
    """채널별 자체 허브 링크 — 2026-12-25 IP: 인포크 종합몰 폐기, 등록 상품이 없어도 허브로 보낸다.
    모르는 채널이면 기본 채널(comma) 허브 링크."""
    ch = (channel or DEFAULT_CHANNEL).strip()
    return hub_link(ch if ch in CHANNEL_NAMES else DEFAULT_CHANNEL)


def check_links(urls: list[str]) -> list[dict]:
    """scripts/link_check.check_one 재사용 — HTTP 상태 점검."""
    scripts_dir = str(Path(REPO_ROOT) / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from link_check import check_one  # type: ignore
    except Exception as error:  # noqa: BLE001
        log("WARN", f"link_check 로드 실패: {str(error)[:140]}")
        return [{"url": u, "status": 0, "ok": False, "note": "link_check_load_failed"} for u in urls]
    out = []
    for url in urls:
        try:
            res = check_one(url, timeout=8.0)
        except TypeError:  # 구버전 시그니처
            res = check_one(url)
        except Exception as error:  # noqa: BLE001
            res = {"url": url, "status": 0, "ok": False, "note": str(error)[:120]}
        res = dict(res)
        if res.get("ok"):
            res["verdict"] = "ok"
        elif int(res.get("status") or 0) == 403:
            res["verdict"] = "reachable_unknown"   # 쿠팡 데이터센터 IP 차단(12/17 실측)
        else:
            res["verdict"] = "fail"
        out.append(res)
    return out


# ---------------------------------------------------------------- 초안 생성
def _clean_body(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text).strip()
    text = text.strip('"').strip("“”").strip()
    text = re.sub(r"https?://\S+", "", text).strip()  # 일상 초안에는 링크 금지
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:700].strip()


def _generate(persona: str, prompt: str) -> tuple[str, str]:
    """Groq(무료) 우선 → Gemini 무료 모델 폴백. (본문, 모델 라벨)"""
    errors = []
    try:
        label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
        text = call_groq(persona, prompt)
        if text and text.strip():
            return text.strip(), f"groq:{label}"
    except Exception as error:  # noqa: BLE001
        errors.append(f"groq:{str(error)[:80]}")
    for model in GEMINI_MODELS:
        try:
            text = call_gemini(model, persona, prompt)
            if text and text.strip():
                return text.strip(), f"gemini:{model}"
        except Exception as error:  # noqa: BLE001
            errors.append(f"{model}:{str(error)[:60]}")
    raise RuntimeError("초안 생성 실패 — " + " | ".join(errors))


def _recent_topics(db, channel: str | None = None) -> list[str]:
    """최근 14일 안에 이 계정이 쓴 일상 주제 — is_duplicate_topic 과 같은 14일 창(2026-12-25 AZ: 계정별)."""
    try:
        scope = ""
        if channel:
            scope = " and channel in (" + ", ".join(lit(c) for c in account_channels(channel)) + ")"
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select topic from public.sns_logs where kind = 'daily' "
                         "and status in ('posted','draft','pending','approved') "
                         "and created_at > now() - interval '14 days'" + scope +
                         " order by created_at desc limit 60) t")
        return [str(r.get("topic") or "") for r in rows]
    except Exception:  # noqa: BLE001
        return []


def generate_daily_drafts(db, n: int = 2, channel: str = DEFAULT_CHANNEL) -> list[dict]:
    """일상·공감 스레드 초안 n건 — 최근 사용한 주제를 피해 고른다."""
    used = set(_recent_topics(db, channel))
    pool = [t for t in TOPIC_POOL if t not in used] or list(TOPIC_POOL)
    # 날짜 기준 회전 오프셋(같은 날 반복 실행 방지)
    offset = (datetime.now(KST).date().toordinal() * 5 + datetime.now(KST).hour) % max(1, len(pool))
    pool = pool[offset:] + pool[:offset]
    account = CHANNEL_SNS.get((channel or DEFAULT_CHANNEL).strip(), CHANNEL_SNS[DEFAULT_CHANNEL])
    drafts = []
    for i in range(max(1, min(n, 4))):
        topic = pool[i % len(pool)]
        prompt = (f"계정: {account['handle']} '{account['label']}' — 생활용품을 소개하는 계정. 독자: {account['audience']}.\n"
                  f"쓸 글: 광고가 아닌 일상 공감·살림 팁. 주제는 '{topic}'.\n"
                  "제품명·가격·링크 없이 3~5문장. 마지막은 부담 없는 질문 한 줄, 해시태그 최대 2개.")
        try:
            body, model = _generate(DAILY_PERSONA, prompt)
            body = _clean_body(body)
            if not body:
                raise RuntimeError("빈 초안")
            drafts.append({"topic": topic, "body": body, "model": model, "platform": "threads"})
        except Exception as error:  # noqa: BLE001
            log("WARN", f"일상 초안 {i + 1} 실패: {str(error)[:160]}")
    return drafts


def pick_ad_product(db, channel: str = DEFAULT_CHANNEL) -> dict | None:
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select slug, channel, emoji, title, subtitle, price, original_price, "
                         "affiliate_platform, detail_status, selling_points, cautions "
                         "from public.commerce_products where active and channel = " + lit(channel) +
                         " order by (detail_status = 'full') desc, sort_order, slug limit 1) t")
        return rows[0] if rows else None
    except Exception as error:  # noqa: BLE001
        log("WARN", f"광고 상품 조회 실패: {str(error)[:140]}")
        return None


def generate_ad_draft(db, product: dict, channel: str | None = None) -> dict | None:
    """상품 카드 1개 → 짧은 광고 초안 — 본문(링크 0 · 대가성 문구) + first_comment(허브 링크 + 대가성 고지)."""
    ch = channel or product.get("channel") or DEFAULT_CHANNEL
    link = link_for(db, ch)
    points = product.get("selling_points") or []
    # 2026-12-25 SHP — 대가성 문구는 상품의 판매처(affiliate_platform: coupang/aliexpress)로 고른다(알리 상품에 쿠팡 파트너스 금지)
    disclosure = ad_disclosure(str(product.get("affiliate_platform") or "other"))
    price = product.get("price")
    prompt = f"채널: {CHANNEL_NAMES.get(ch, ch)} ({ch})\n상품명: {product.get('title')}\n"
    if isinstance(price, int):
        prompt += f"가격: {price:,}원\n"
    prompt += "핵심 소구점: " + " / ".join(points[:3]) + "\n"
    if product.get("cautions"):
        prompt += "주의사항: " + " / ".join(product.get("cautions") or [])[:1] + "\n"
    prompt += (f"대가성 문구(본문 첫 줄 · 글자 그대로): {disclosure}\n"
               "링크 주소(URL)는 본문에 쓰지 않는다 — 링크는 첫 번째 댓글에 따로 붙는다.\n"
               "위 상품을 소개하는 4~6문장 초안을 써라.")
    try:
        body, model = _generate(AD_PERSONA, prompt)
        body = (body or "").strip()
        if not body:
            raise RuntimeError("빈 초안")
        body = re.sub(r"https?://\S+", "", body)          # 2026-12-29 TF — 본문 링크 0(링크는 첫 댓글로 분리)
        body = re.sub(r"[ \t]+\n", "\n", body).strip()
        # 2026-12-29 TF — 대가성 고지는 본문 첫 줄(더보기 전) 고정: 모델이 다른 위치·문구로 쓴 고지 줄을 걷어내고 맨 앞에 정확한 문구
        kept = []
        for ln in body.split("\n"):
            if is_disclosure_line(ln):
                rest_line = strip_disclosure(ln)     # 고지와 같은 줄에 본문이 있으면 본문만 남긴다
                if rest_line:
                    kept.append(rest_line)
            else:
                kept.append(ln)
        core = "\n".join(kept).strip()
        while "\n\n\n" in core:
            core = core.replace("\n\n\n", "\n\n")
        body = (disclosure + "\n\n" + core).strip() if core else disclosure
        platform = str(product.get("affiliate_platform") or "other")
        return {"topic": product.get("title") or "", "body": body[:900], "model": model,
                "platform": "threads", "link": link,
                "first_comment": first_comment_text(link, platform)}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"광고 초안 실패: {str(error)[:160]}")
        return None


# ---------------------------------------------------------------- 로그
def write_log(db, *, source="routine", slot_key="", channel="", platform="threads", kind="daily",
              topic="", body="", first_comment="", link_url="", link_status=None, link_ok=None,
              status="draft", posted_url="", evidence=None) -> str:
    sql = (
        "insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, first_comment, "
        "link_url, link_status, link_ok, status, posted_url, evidence) values ("
        + ", ".join([
            lit(source), lit(slot_key), lit(channel), lit(platform), lit(kind), lit(topic[:300]),
            lit(body[:4000]), lit(str(first_comment or "")[:500]), lit(link_url[:500]),
            "null" if link_status is None else str(int(link_status)),
            "null" if link_ok is None else ("true" if link_ok else "false"),
            lit(status), lit(posted_url[:500]), _jsonb(evidence or {}),
        ]) + ") returning id::text as id"
    )
    rows = db.q(sql)
    return str(rows[0]["id"]) if isinstance(rows, list) and rows else ""


def log_flyer_post(db, *, channel="commafinds", topic="", body="", first_comment="", link_url="",
                   posted_url="", evidence=None) -> str:
    """2026-12-29 SEP — 전단지 제휴(Threads 전용) 게시 기록 — kind='ad' · source='flyer' · evidence.content_type='flyer'.
    같은 posted_url 이 이미 있으면 기존 행 id 를 돌려준다(중복 기록 0 · 광고 2건으로 세지 않음).
    기본 channel commafinds = @alzzajikgu 계정(account_channels('commafinds') == ('commafinds',)) →
    recent_kind_counts(Threads 7:3)가 이 행을 그 계정의 광고 1건으로 센다.
    2026-12-30 FL — 전단지 본문 링크 1개 직접 표시 전환: body 맨 끝에 제휴 링크 1개 · first_comment 는 빈 값(첫 댓글 없음)."""
    url = str(posted_url or "").strip()[:500]
    if url:
        rows = db.q("select id::text as id from public.sns_logs where source = 'flyer' and kind = 'ad' "
                    "and posted_url = " + lit(url) + " limit 1")
        if isinstance(rows, list) and rows and rows[0].get("id"):
            return str(rows[0]["id"])
    ev = dict(evidence or {})
    ev["content_type"] = "flyer"
    return write_log(db, source="flyer", slot_key="", channel=channel, platform="threads", kind="ad",
                     topic=topic, body=body, first_comment=first_comment, link_url=link_url,
                     link_status=None, link_ok=None, status="posted", posted_url=url, evidence=ev)


def recent_kind_counts(db, channel: str | None = None) -> dict:
    """최근 10건(posted 만)의 daily/ad 수 — channel 을 주면 같은 Meta 계정 채널 묶음만 센다(계정별 7:3).
    2026-12-30 v1.1 — status = 'posted' 만 센다(draft·pending·approved 제외) → 일상 글이 실제로 게시된 뒤에만 광고 자리가 연다(순서 역전 0)."""
    try:
        scope = ""
        if channel:
            scope = " and channel in (" + ", ".join(lit(c) for c in account_channels(channel)) + ")"
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select kind from public.sns_logs where status = 'posted' "
                         "and kind in ('daily','ad')" + scope + " order by created_at desc limit 10) t")
        daily = sum(1 for r in rows if r.get("kind") == "daily")
        ad = sum(1 for r in rows if r.get("kind") == "ad")
        return {"daily": daily, "ad": ad, "total": len(rows)}
    except Exception:  # noqa: BLE001
        return {"daily": 0, "ad": 0, "total": 0}


def last_post_age_hours(db) -> float | None:
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select extract(epoch from (now() - max(created_at)))/3600.0 as age "
                         "from public.sns_logs where status = 'posted') t")
        if rows and rows[0].get("age") is not None:
            return round(float(rows[0]["age"]), 2)
    except Exception:  # noqa: BLE001
        pass
    return None


def flyer_waiting(db) -> bool:
    """7:3 광고 자리 우선순위(2026-12-29 FP) — 대기 중 전단지(flyer_items ready·queued, 아직 유효)가 있으면 True.
    신규 전단지 → 복구 대기 → promo 초안 순서 — promo 광고 초안은 이 값이 False 일 때만 만든다(같은 7:3 카운터 공유).
    확인 실패는 False(초안 생성은 기존 counts['ad']<3 가드가 계속 막는다)."""
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select id from public.flyer_items where status in ('ready','queued') "
                         "and (valid_until is null or valid_until >= (now() at time zone 'Asia/Seoul')::date) "
                         "limit 1) t")
        return bool(rows)
    except Exception:  # noqa: BLE001 - 확인 실패 → False (기존 counts 가드만으로)
        return False


# ---------------------------------------------------------------- 10:00 · 16:00 홍보 루틴 본체
def run_promo(db, slot_key: str, run_date: str, channel: str | None = None) -> dict:
    """promo-1000 / promo-1600 — 초안 생성 → 링크 점검 → sns_logs 기록(초안까지만, 자동 게시 없음).

    2026-12-19 확정 공개 시간표 연동: promo-1000 → comma(쉼표의자리 10:00 공개),
    promo-1600 → commafinds(쉼표 직구템 16:00 공개). channel 인자는 명시할 때만 우선한다.
    """
    ch = (channel or DEFAULT_CHANNEL).strip()
    hub = hub_link(ch)
    hub_check = check_links([hub])[0]
    hub_ok = bool(hub_check.get("ok")) and int(hub_check.get("status") or 0) == 200

    counts = recent_kind_counts(db, ch)
    fwaiting = flyer_waiting(db)      # 2026-12-29 FP — 7:3 우선순위(신규 전단지 → 복구 대기 → promo 초안): 대기 전단지 있으면 광고 초안 보류
    product_paused = product_sns_pause_enabled(db)   # 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지(상품 광고 초안만 생략 · 일상 초안은 그대로)
    allow_ad = counts["ad"] < AD_RATIO_MAX and hub_ok and not fwaiting and not product_paused
    product = pick_ad_product(db, ch) if allow_ad else None

    drafts = generate_daily_drafts(db, 2, ch)
    ad_draft = generate_ad_draft(db, product, ch) if product else None

    logged_ids = []
    evidence_drafts = []
    for d in drafts:
        row_id = write_log(db, source="routine", slot_key=slot_key, channel=ch, platform=d.get("platform", "threads"),
                           kind="daily", topic=d.get("topic", ""), body=d.get("body", ""),
                           link_url="", link_status=None, link_ok=None, status="draft",
                           evidence={"model": d.get("model"), "hub_check": hub_check, "run_date": run_date})
        logged_ids.append(row_id)
        evidence_drafts.append({"id": row_id[:8], "kind": "daily", "topic": d.get("topic"),
                                "model": d.get("model"), "body": d.get("body", "")[:160]})
    if ad_draft:
        link = ad_draft.get("link") or hub
        checks = check_links([link]) if link != hub else [hub_check]
        c = checks[0]
        first_comment = (ad_draft.get("first_comment")
                         or first_comment_text(link, str((product or {}).get("affiliate_platform") or "other")))
        row_id = write_log(db, source="routine", slot_key=slot_key, channel=ch, platform="threads",
                           kind="ad", topic=ad_draft.get("topic", ""), body=ad_draft.get("body", ""),
                           first_comment=first_comment,
                           link_url=link, link_status=c.get("status"), link_ok=bool(c.get("ok")),
                           status="draft", evidence={"model": ad_draft.get("model"), "link_check": c,
                                                      "product": product.get("slug") if product else "",
                                                      "run_date": run_date})
        logged_ids.append(row_id)
        evidence_drafts.append({"id": row_id[:8], "kind": "ad", "topic": ad_draft.get("topic"),
                                "model": ad_draft.get("model"), "body": ad_draft.get("body", "")[:160],
                                "first_comment": first_comment[:160],
                                "link": link, "link_status": c.get("status"), "link_ok": c.get("ok")})

    ok = bool(drafts) and hub_ok
    status = "done" if ok else ("partial" if (drafts or ad_draft) else "failed")
    note = (f"홍보 초안 {len(drafts)}건" + (f" + 광고 1건" if ad_draft else "") +
            f" · 허브 링크 HTTP {hub_check.get('status')} ({'OK' if hub_ok else '확인 필요'})" +
            f" · sns_logs {len(logged_ids)}건 저장 (초안 — 게시는 루다/대표 확인 후)")
    if product_paused:
        note += " · 상품 제휴 SNS 일시 중지 — 상품 광고 초안 생략"
    log("INFO", f"홍보 루틴 {slot_key} — {note}")
    return {
        "status": status, "note": note, "link": hub,
        "evidence": {
            "slot_key": slot_key, "run_date": run_date, "channel": ch,
            "hub_url": hub, "hub_check": hub_check,
            "ratio_window": counts, "ad_allowed": bool(allow_ad), "flyer_waiting": bool(fwaiting),
            "product_paused": bool(product_paused),
            "ad_product": (product or {}).get("slug") if product else "",
            "sns_log_ids": logged_ids, "drafts": evidence_drafts,
            "min_gap_hours": MIN_GAP_HOURS, "last_post_age_hours": last_post_age_hours(db),
            "auto_post": False,
            "manual": ["Threads/인스타 게시는 루다 또는 대표 확인 후 직접",
                       "게시 후 sns_logs.status='posted'·posted_url 갱신"],
        },
    }


# ---------------------------------------------------------------- P2 승인 후 [홍보 후속] 연결
FOLLOWUP_MARKER = "[mw_sns]"


def _channel_from_task(title: str, description: str) -> str:
    m = re.search(r"\(([a-z]+)\)\s*$", description or "", re.M)
    if m and m.group(1) in CHANNEL_NAMES:
        return m.group(1)
    for key, name in CHANNEL_NAMES.items():
        if name and name in (title or ""):
            return key
    return DEFAULT_CHANNEL


def _video_id_from_task(description: str) -> str:
    m = re.search(r"업로드 영상 ID:\s*([A-Za-z0-9_-]+)", description or "")
    return m.group(1) if m else ""


def process_promo_followups(db, limit: int = 3) -> int:
    """[홍보 후속] pending task → SNS 초안 + 링크 점검 + sns_logs 저장 + task 설명에 [mw_sns] 블록 append."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select id::text as id, title, coalesce(description,'') as description, status "
                     "from public.tasks where title like '[홍보 후속]%' and status in ('pending','in_progress') "
                     "and coalesce(description,'') not like '%" + FOLLOWUP_MARKER + "%' "
                     f"order by created_at limit {int(limit)}) t")
    done = 0
    product_paused = product_sns_pause_enabled(db)   # 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지
    for row in rows:
        tid = row["id"]
        title = row.get("title") or ""
        desc = row.get("description") or ""
        ch = _channel_from_task(title, desc)
        vid = _video_id_from_task(desc)
        title_core = title.replace("[홍보 후속]", "").strip()
        if ch not in sns_account_channels():   # 2026-12-25 AZ — Threads 계정 없는 채널은 SNS 후속 초안을 만들지 않는다
            note = (f"\n\n{FOLLOWUP_MARKER} 건너뜀 {datetime.now(KST):%Y-%m-%d %H:%M} — "
                    f"Threads 계정이 없는 채널({ch})이라 SNS 초안을 만들지 않습니다.\n")
            try:
                db.q("update public.tasks set description = coalesce(description,'') || " + lit(note) +
                     ", updated_at = now() where id = " + lit(tid) + "::uuid and coalesce(description,'') not like '%"
                     + FOLLOWUP_MARKER + "%'")
            except Exception as error:  # noqa: BLE001 - 표시 실패가 다른 채널 처리까지 막지 않는다
                log("WARN", f"[홍보 후속] 채널 제외 표시 실패 {tid[:8]}: {str(error)[:120]}")
            continue
        if ch in THREADS_OFF_CHANNELS:   # 2026-12-31 GK — Threads 게시 안 함 채널: Threads 후속 초안을 만들지 않는다
            note = (f"\n\n{FOLLOWUP_MARKER} 건너뜀 {datetime.now(KST):%Y-%m-%d %H:%M} — "
                    f"Threads 게시 안 함 채널({ch})이라 Threads 후속 초안을 만들지 않습니다.\n")
            try:
                db.q("update public.tasks set description = coalesce(description,'') || " + lit(note) +
                     ", updated_at = now() where id = " + lit(tid) + "::uuid and coalesce(description,'') not like '%"
                     + FOLLOWUP_MARKER + "%'")
            except Exception as error:  # noqa: BLE001 - 표시 실패가 다른 채널 처리까지 막지 않는다
                log("WARN", f"[홍보 후속] Threads 제외 표시 실패 {tid[:8]}: {str(error)[:120]}")
            continue
        if ch in SHOPPING_CHANNELS and product_paused:
            # 2026-12-30 PPAUSE — 일반 상품 제휴(내수·직구) SNS 게시 일시 중지: 상품 [홍보 후속] 초안을 만들지 않고 표시만 남긴다
            note = (f"\n\n{FOLLOWUP_MARKER} 건너뜀 {datetime.now(KST):%Y-%m-%d %H:%M} — "
                    "일반 상품 제휴 SNS 게시 일시 중지 중이라 상품 SNS 초안을 만들지 않습니다\n")
            try:
                db.q("update public.tasks set description = coalesce(description,'') || " + lit(note) +
                     ", updated_at = now() where id = " + lit(tid) + "::uuid and coalesce(description,'') not like '%"
                     + FOLLOWUP_MARKER + "%'")
            except Exception as error:  # noqa: BLE001 - 표시 실패가 다른 채널 처리까지 막지 않는다
                log("WARN", f"[홍보 후속] 상품 중지 표시 실패 {tid[:8]}: {str(error)[:120]}")
            continue
        # 설명에 이미 들어 있는 고정댓글 초안을 그대로 안내에 쓴다
        pin = ""
        m = re.search(r"■ 고정댓글 초안\s*\n(.+?)(?:\n\n|\Z)", desc, re.S)
        if m:
            pin = m.group(1).strip()[:800]
        conf = CHANNEL_CONFIG.get(ch) or {}
        followup_body = str(conf.get("followup_body") or "")
        followup_url = str(conf.get("followup_url") or "")
        if followup_body and followup_url:
            hub = followup_url  # 2026-12-23: [홍보 후속] hub UnboundLocalError 수정 — if 분기에서도 link_url 로 쓸 hub 정의
            check = check_links([followup_url])[0]
            body = followup_body.format(title_core=title_core)
        elif ch in SHOPPING_CHANNELS:
            hub = link_for(db, ch)
            check = check_links([hub])[0]
            # 2026-12-25 SHP — 채널-몰 짝(국내=쿠팡 · 직구=알리)으로 대가성 문구를 고른다(알리 상품에 쿠팡 파트너스 금지)
            platform_note = ad_disclosure(channel_affiliate_platform(ch))
            # 2026-12-29 TF — 본문 링크 0 · 링크 + 대가성 고지는 첫 번째 자기 댓글(first_comment)로 분리
            body = (f"{platform_note}\n\n{title_core}\n\n영상에서 자세히 다뤘습니다. 채널 전문몰에서 상품·정보 확인하세요.").strip()
            first_comment = first_comment_text(hub, channel_affiliate_platform(ch))
        else:
            # 2026-12-25 AZ — 비쇼핑(정보) 채널의 일상 후속 글은 daily 규칙상 본문 URL 금지(validate_draft 'url' → skipped_url)
            #   링크 없이 제목과 한 줄 안내만 남긴다
            hub = ""
            check = {"url": "", "status": None, "ok": None, "note": "no_link_daily"}
            body = f"{title_core}\n\n영상에서 자세히 다뤘습니다. 궁금한 점은 댓글로 남겨 주세요."
            first_comment = ""
        try:
            draft = generate_ad_draft(db, {"title": title_core, "channel": ch, "price": None,
                                            "selling_points": [], "cautions": [],
                                            "affiliate_platform": channel_affiliate_platform(ch)},
                                      ch) if ch in SHOPPING_CHANNELS else None
            if ch in SHOPPING_CHANNELS and draft and draft.get("body"):
                body = draft["body"]
                model = draft.get("model", "")
                if draft.get("first_comment"):
                    first_comment = draft["first_comment"]
            else:
                model = "template"
        except Exception as error:  # noqa: BLE001
            model = "template"
            log("WARN", f"홍보 후속 초안 생성 실패 {tid[:8]}: {str(error)[:120]}")
        log_id = write_log(db, source="followup", slot_key="", channel=ch, platform="threads",
                           kind="ad" if ch in SHOPPING_CHANNELS else "daily", topic=title_core[:200],
                           body=body, first_comment=first_comment,
                           link_url=hub, link_status=check.get("status"), link_ok=check.get("ok"),
                           status="draft", evidence={"task_id": tid, "video_id": vid, "model": model,
                                                      "link_check": check})
        link_note = f"허브 링크 HTTP {check.get('status')}" if hub else "링크 없음"
        block = (f"\n\n{FOLLOWUP_MARKER} 자동초안 {datetime.now(KST):%Y-%m-%d %H:%M} · "
                 f"{link_note} · sns_logs #{log_id[:8]}\n{body}\n")
        if first_comment:
            block += f"[첫 댓글 초안]\n{first_comment}\n"
        if pin:
            block += f"[고정댓글 초안(참고)]\n{pin[:500]}\n"
        claimed = db.q(
            "update public.tasks set description = coalesce(description,'') || " + lit(block) +
            ", updated_at = now() where id = " + lit(tid) + "::uuid and coalesce(description,'') not like '%"
            + FOLLOWUP_MARKER + "%' returning id::text as id"
        )
        if isinstance(claimed, list) and claimed:
            done += 1
            log("INFO", f"[홍보 후속] {tid[:8]} → mw_sns 초안·링크점검·sns_logs #{log_id[:8]} 연결")
    return done


# ---------------------------------------------------------------- 2026-12-30 v1.1 — 7:3 일상 글 자동 보충 (FC-4)
DAILY_FILL_SWITCH_KEY = "sns.daily_fill"   # lab_settings — {"v":1,"on":true} 일 때만(없음/다름 → OFF · fail-closed)
DAILY_FILL_SWITCH_V = 1
DAILY_FILL_TARGET = 5                      # 계정당 하루 5건 시작(대표님 확정 · 뮤즈 ⑥)
DAILY_FILL_MAX = 6                         # 막힌 날만 6건(최근 10건 광고 >= 3 이거나 그 계정 queued 전단지 >= 1)
DAILY_FILL_GAP_MINUTES = 120               # 계정 내 최소 2시간 간격
DAILY_FILL_CHANNELS = ("comma", "commafinds")   # 계정 A @comma.seat(comma) · B @alzzajikgu(commafinds)
DAILY_FILL_SLOT_KEY = "daily-fill"


def daily_fill_enabled(db) -> bool:
    """sns.daily_fill 스위치 — {"v":1,"on":true} 일 때만 True. 없음·다름·오류 → False(1차는 OFF)."""
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select value from public.lab_settings where key = " + lit(DAILY_FILL_SWITCH_KEY) + " limit 1) t")
        if not rows:
            return False
        value = rows[0].get("value")
        if isinstance(value, str):
            value = json.loads(value)
        return isinstance(value, dict) and value.get("v") == DAILY_FILL_SWITCH_V and value.get("on") is True
    except Exception:  # noqa: BLE001 - 못 읽으면 OFF(fail-closed)
        return False


def _daily_fill_account(channel: str) -> str:
    """계정 대표 채널 → flyer_items.account 값 — comma(·gakkeum) → 'comma' · commafinds → 'commafinds'."""
    return "comma" if str(channel or "").strip() in ("comma", "gakkeum") else "commafinds"


def _daily_fill_target(db, channel: str) -> int:
    """오늘 목표 — 5건 · 막힌 날만 6건(최근 10건 posted 광고 >= 3 이거나 그 계정 queued 전단지 >= 1)."""
    try:
        counts = recent_kind_counts(db, channel)
        queued = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                           "select id from public.flyer_items where status = 'queued' and account = "
                           + lit(_daily_fill_account(channel)) + " limit 1) t")
        return DAILY_FILL_MAX if (int(counts.get("ad") or 0) >= AD_RATIO_MAX or bool(queued)) else DAILY_FILL_TARGET
    except Exception:  # noqa: BLE001 - 확인 실패 → 기본 5건
        return DAILY_FILL_TARGET


def _daily_created_times(db, channel: str, today: str) -> list:
    """오늘(KST) 그 계정 채널 묶음의 일상 글 생성 시각(KST ISO) — 목표 계산·2시간 간격 판정."""
    chans = ", ".join(lit(c) for c in account_channels(channel))
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select to_char(created_at at time zone 'Asia/Seoul', 'YYYY-MM-DD\"T\"HH24:MI:SS') as created_kst "
                     "from public.sns_logs where kind = 'daily' and platform = 'threads' "
                     "and status in ('draft','pending','approved','posted') "
                     "and channel in (" + chans + ") "
                     "and (created_at at time zone 'Asia/Seoul')::date = " + lit(today) + "::date "
                     "order by created_at desc) t")
    return [str(r.get("created_kst") or "") for r in rows if str(r.get("created_kst") or "")]


def run_daily_fill(db, now: datetime | None = None) -> dict:
    """7:3 일상 글 자동 보충(2026-12-30 v1.1) — 계정당 5건/일 시작 · 막힌 날만 6건 · 계정 내 2시간 이상 간격.
    스위치 sns.daily_fill OFF(기본)면 아무것도 하지 않는다. 생성은 기존 generate_daily_drafts(무료 LLM 경로) 1건씩 ·
    실패는 skip(억지 채우기 0) · 링크 0 · 광고 0. 새 schedule_plan 슬롯 0 (run_background_promo 끝에서 호출)."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    today = now.date().isoformat()
    ev = {"date": today, "accounts": [], "created": []}
    try:   # 2027-01-02 OSMU — OSMU_MODE=1 이면 하루 1주제 → 4출력으로 위임(기본 0 = 현행 그대로)
        from mw_osmu import osmu_enabled, run_osmu
        if osmu_enabled():
            return run_osmu(db, now)
    except Exception as error:  # noqa: BLE001 - OSMU 오류가 기존 일상 보충을 막지 않는다
        log("WARN", f"[OSMU] 위임 오류: {str(error)[:140]}")
    if not daily_fill_enabled(db):
        return {"status": "done", "skipped": True, "reason": "switch_off", "note": "일상 보충 — 스위치 OFF", "evidence": ev}
    for channel in DAILY_FILL_CHANNELS:
        times = _daily_created_times(db, channel, today)
        target = _daily_fill_target(db, channel)
        row = {"channel": channel, "account": _daily_fill_account(channel), "target": target, "count": len(times), "action": ""}
        if len(times) >= target:
            row["action"] = "full"
            ev["accounts"].append(row)
            continue
        if times:
            try:
                last_dt = datetime.fromisoformat(max(times)).replace(tzinfo=KST)
                if (now - last_dt) < timedelta(minutes=DAILY_FILL_GAP_MINUTES):
                    row["action"] = "gap_wait"
                    ev["accounts"].append(row)
                    continue
            except ValueError:
                pass
        drafts = generate_daily_drafts(db, 1, channel)
        if not drafts:
            row["action"] = "generate_failed"
            ev["accounts"].append(row)
            continue
        d = drafts[0]
        log_id = write_log(db, source="routine", slot_key=DAILY_FILL_SLOT_KEY, channel=channel, platform="threads",
                           kind="daily", topic=d.get("topic", ""), body=d.get("body", ""),
                           link_url="", link_status=None, link_ok=None, status="draft",
                           evidence={"fill": "daily_fill", "run_date": today, "model": d.get("model"),
                                     "account": _daily_fill_account(channel)})
        row["action"] = "created"
        row["sns_log_id"] = log_id
        row["topic"] = d.get("topic", "")
        ev["accounts"].append(row)
        ev["created"].append(log_id)
    note = "일상 보충 — " + (" · ".join(f"{r['channel']} {r['count']}/{r['target']} {r['action']}" for r in ev["accounts"]) or "변화 없음")
    if ev["created"]:
        log("INFO", "[일상 보충] " + note[:160])
    return {"status": "done", "note": note[:1500], "link": "", "evidence": ev}


def run_daily_fill_shortage(db, now: datetime | None = None) -> dict:
    """2026-12-31 DF — 전단지 배정(flyer-plan 07:40) 전 7:3 자리 미리 열기.
    계정별 최근 10건(posted) 광고가 3건 이상이면 부족분(max(0, 광고수 − 2))만큼 일상 글 초안을 지금 만든다.
    스위치 sns.daily_fill OFF 면 동작 0 · 2시간 간격 면제(만든 초안은 created_at 이 잡혀 다음 run_daily_fill 간격에 반영) ·
    오늘 목표(5건 · 막힌 날 6건) 안에서만(초과 생성 0) · 링크 0 · 광고 0 · 생성은 generate_daily_drafts(무료 LLM) 1건씩."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    today = now.date().isoformat()
    ev = {"date": today, "accounts": [], "created": []}
    if not daily_fill_enabled(db):
        return {"status": "done", "skipped": True, "reason": "switch_off", "note": "일상 보충(사전) — 스위치 OFF", "evidence": ev}
    for channel in DAILY_FILL_CHANNELS:
        try:
            recent_ad = int(recent_kind_counts(db, channel).get("ad") or 0)
            need = max(0, recent_ad - (AD_RATIO_MAX - 1))       # 7:3 — 최근 10건 광고를 2건까지 남기고 일상 글이 밀어낸다
            room = max(0, _daily_fill_target(db, channel) - len(_daily_created_times(db, channel, today)))
            n = min(need, room)
            row = {"channel": channel, "recent_ad": recent_ad, "need": need, "room": room, "created": 0, "action": ""}
            if n <= 0:
                row["action"] = "enough" if need <= 0 else "target_full"
                ev["accounts"].append(row)
                continue
            for _ in range(n):
                drafts = generate_daily_drafts(db, 1, channel)
                if not drafts:
                    break
                d = drafts[0]
                log_id = write_log(db, source="routine", slot_key=DAILY_FILL_SLOT_KEY, channel=channel, platform="threads",
                                   kind="daily", topic=d.get("topic", ""), body=d.get("body", ""),
                                   link_url="", link_status=None, link_ok=None, status="draft",
                                   evidence={"fill": "daily_fill_shortage", "run_date": today, "model": d.get("model"),
                                             "account": _daily_fill_account(channel)})
                row["created"] += 1
                ev["created"].append(log_id)
            row["action"] = "created" if row["created"] else "generate_failed"
            ev["accounts"].append(row)
        except Exception as error:  # noqa: BLE001 - 한 계정 실패가 다른 계정·배정을 막지 않는다
            ev["accounts"].append({"channel": channel, "action": "error", "error": str(error)[:120]})
    note = "일상 보충(사전) — " + (" · ".join(
        f"{r['channel']} 광고 {r.get('recent_ad', 0)}·부족 {r.get('need', 0)}·생성 {r.get('created', 0)}" for r in ev["accounts"])
        or "변화 없음")
    if ev["created"]:
        log("INFO", "[일상 보충] " + note[:160])
    return {"status": "done", "note": note[:1500], "link": "", "evidence": ev}


# ---------------------------------------------------------------- 일상 SNS 7:3 백그라운드 루틴 (2026-12-21)
BG_PROMO_SLOTS = (("promo-bg-1000", "comma", 600), ("promo-bg-1600", "commafinds", 960))


def run_background_promo(db, now: datetime | None = None) -> int:
    """일상 SNS 7:3 백그라운드 루틴 — 시간표 슬롯·schedule_runs 없이 10:00·16:00 이후 3시간 창에서 1회 조용히 실행."""
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    minute = now.hour * 60 + now.minute
    run_date = now.date().isoformat()
    done = 0
    for slot_key, ch, due in BG_PROMO_SLOTS:
        if minute < due or minute > due + 180:
            continue
        try:
            prev = db.q("select 1 from public.sns_logs where source='routine' and slot_key=" + lit(slot_key)
                        + " and evidence->>'run_date'=" + lit(run_date) + " limit 1")
            if isinstance(prev, list) and prev:
                continue
            res = run_promo(db, slot_key, run_date, channel=ch)
            ev = res.get("evidence") or {}
            try:
                from mw_youtube import channel_unanswered_counts
                ev["unanswered_comments"] = channel_unanswered_counts(db)
            except Exception:  # noqa: BLE001
                pass
            ids = [str(i) for i in (ev.get("sns_log_ids") or []) if str(i).strip()]
            if ids and ev.get("unanswered_comments") is not None:
                db.q("update public.sns_logs set evidence = coalesce(evidence, '{}'::jsonb) || "
                     + _jsonb({"unanswered_comments": ev["unanswered_comments"]})
                     + " where id::text in (" + ", ".join(lit(i) for i in ids) + ")")
            done += 1
            log("INFO", f"[백그라운드 홍보] {slot_key} — " + str(res.get("note") or "")[:120])
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[백그라운드 홍보] {slot_key} 실패: {str(error)[:160]}")
    # 2026-12-30 v1.1 — 7:3 일상 글 자동 보충(스위치 sns.daily_fill OFF 기본 → 동작 0) · tick 마다 불러도 1건/2시간·목표 상한으로 멱등
    try:
        run_daily_fill(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[일상 보충] 실행 오류: {str(error)[:160]}")
    try:      # 2027-01-02 OSMU — 원자료함 48h '원자료 대기' 1줄 플래그(하루 1회만 조회)
        from mw_osmu import check_blog_raw_status
        check_blog_raw_status(db, now)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[OSMU] 원자료함 상태 확인 오류: {str(error)[:140]}")
    return done
