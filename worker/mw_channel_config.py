# -*- coding: utf-8 -*-
"""mw_channel_config.py — Lab Studio 6채널 설정 단일 기준(Single Source of Truth) (2026-12-19)

대표님 지시("채널별로 세팅이 틀리면 모듈화 해야 되는 거 아닌가요?")로, 채널별로 흩어져 있던
언어·화면 라벨·설명/해시태그·고정댓글 템플릿·제작 톤 기준·음성/길이·시각 자료 요건·이미지 테마·
공개 시간표·YouTube 계정·SNS 계정을 이 파일 한곳에 모은다.
다른 worker 모듈은 채널별 분기·문구를 직접 들고 있지 않고 여기서 조회만 한다.

연결: mw_a1_producer · mw_upload · mw_youtube · mw_youtube_oauth · mw_sns · mw_publish ·
      mw_a1_meeting · mw_a1_images · mw_routine_handlers
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

CHANNEL_ORDER = ("comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak")
DEFAULT_CHANNEL = "vector"
DEFAULT_IMAGE_CHANNEL = "gakkeum"

# 2026-12-24 A안 — 뉴스 2채널(등대지기·벡터) 시각 모드 스위치: card_only(기본, 뉴스 카드·인포그래픽) | photo_mixed(인물 실사 혼합)
NEWS_VISUAL_MODES = ("card_only", "photo_mixed")
DEFAULT_NEWS_VISUAL_MODE = "card_only"


def news_visual_mode() -> str:
    """뉴스 2채널 시각 모드 — NEWS_VISUAL_MODE=card_only(기본) | photo_mixed. 모르는 값은 기본 card_only."""
    import os   # CF-1 의 최상위 os import 와 겹치지 않게 지역 import
    v = str(os.environ.get("NEWS_VISUAL_MODE", DEFAULT_NEWS_VISUAL_MODE) or "").strip().lower()
    return v if v in NEWS_VISUAL_MODES else DEFAULT_NEWS_VISUAL_MODE


# 2027-01-02 LH v4 — 등대지기 새 포맷 스위치(기본 card = 현행 카드 그대로 · v4 에서만 새 포맷)
LH_NEWS_FORMATS = ("card", "v4")
DEFAULT_LH_NEWS_FORMAT = "card"
LH_SUB_STYLES = ("bar_line", "two_tier")
DEFAULT_LH_SUB_STYLE = "bar_line"


def lh_news_format() -> str:
    """등대지기 뉴스 포맷 스위치 — LH_NEWS_FORMAT=card(기본·현행 카드뉴스) | v4(1컷 공고문 실물+빨간 박스·2~4컷 인물·카드 미호출)."""
    v = str(os.environ.get("LH_NEWS_FORMAT", DEFAULT_LH_NEWS_FORMAT) or "").strip().lower()
    return v if v in LH_NEWS_FORMATS else DEFAULT_LH_NEWS_FORMAT


def lh_sub_style() -> str:
    """등대지기 자막 스타일 스위치 — LH_SUB_STYLE=bar_line(기본·현행) | two_tier(2단 자막 · 대표님 재확정 전 기본값 금지)."""
    v = str(os.environ.get("LH_SUB_STYLE", DEFAULT_LH_SUB_STYLE) or "").strip().lower()
    return v if v in LH_SUB_STYLES else DEFAULT_LH_SUB_STYLE


# 2027-01-02 YR — 해시태그 연도 자동화(#2026년 → #{연도}년): 매년 손으로 고치지 않게 KST 기준 현재 연도를 쓴다.
#   CHANNEL_CONFIG 안에는 토큰 "#{년}년" 만 두고 조회(resolve_hashtags) 때 실제 연도로 바꾼다.
#   (워커가 여러 날 떠 있어도 해가 바뀌면 새 연도가 나오게 — 모듈 로드 시 1회 계산하지 않는다)
_KST = timezone(timedelta(hours=9))
YEAR_HASHTAG_TOKEN = "#{년}년"


def kst_year(now=None) -> int:
    """KST(UTC+9) 기준 연도. now 를 주면 그 시각 기준(연도 주입 테스트용)."""
    if now is None:
        dt = datetime.now(_KST)
    elif isinstance(now, (int, float)):
        dt = datetime.fromtimestamp(now, _KST)
    elif isinstance(now, str):
        dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
        dt = dt.replace(tzinfo=_KST) if dt.tzinfo is None else dt.astimezone(_KST)
    else:
        dt = now.replace(tzinfo=_KST) if now.tzinfo is None else now.astimezone(_KST)
    return int(dt.year)


def year_hashtag(now=None) -> str:
    """연도 해시태그 — 예: '#2027년' (KST 기준 · 해가 바뀌면 자동)."""
    return "#%d년" % kst_year(now)


def resolve_hashtags(tags, now=None) -> list:
    """해시태그 목록의 연도 토큰('#{년}년')을 KST 현재 연도로 바꿔 새 목록으로 돌려준다."""
    y = year_hashtag(now)
    return [y if str(t) == YEAR_HASHTAG_TOKEN else str(t) for t in (tags or [])]

# 한국어 채널 공통 문구 템플릿 (현행 코드 문구 그대로)
KO_UPLOAD = {
    "tagline": "{name} 쇼츠", "link_prefix": "참고: ", "credits_prefix": "이미지 출처: ",
    "ai_notice": "이 영상은 AI 음성·편집이 사용되었습니다.",
    "shopping_note": "상품 링크는 프로필(허브)에 있어요.",
    "resale_note": "구매 정보는 고정댓글의 판매처 링크에서 확인할 수 있어요.",
}
KO_PINNED = {
    "info_tail": "출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요.",
    "shopping_tail": "상품 링크는 프로필 허브에 있어요. 광고·제휴 링크가 포함되어 있습니다.",
    "shop23_tail": "영상 속 제품은 프로필 링크(허브) {zone} 구역에 있어요. 이 링크로 구매하시면 제가 수수료를 받습니다.",
    "resale_tail": "영상 속 상품의 판매처는 아래 링크에서 확인할 수 있어요.",
}
KO_COMMENT = {
    "title_prefix": "📌 ", "link_prefix": "👉 ", "link_label": "👉 자세한 내용·출처: ",
    "default_question": "여러분은 어떻게 생각하시나요? 댓글로 남겨 주세요.",
    "disclosure": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.",
    "disclosure_aliexpress": "※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.",
}
SHOP_COMMENT = {**KO_COMMENT, "title_prefix": "🛍️ "}

# ---------------------------------------------------------------- 2026-12-24 CF: 상품 기준 전환 스위치(사입 ↔ 제휴)
# 대표님 지시(2026-12-24 04:07): "아직 우리 채널이 수익화 기준이 아니기에 제휴 기준으로 변경" —
# 코드에 박힌 국내(comma)=사입 전제를 환경변수 하나로 뒤집고, 수익화 기준 달성 뒤 같은 스위치로 되돌린다.
COMMERCE_MODE_ENV = "COMMERCE_MODE"
COMMERCE_MODES = ("resale", "affiliate")


def commerce_mode() -> str:
    """상품 기준 — env COMMERCE_MODE. 'affiliate'만 제휴, 그 밖(미설정 포함)은 현행 'resale'(배포만으로는 동작이 바뀌지 않는다)."""
    val = str(os.environ.get(COMMERCE_MODE_ENV, "") or "").strip().lower()
    return val if val in COMMERCE_MODES else "resale"


def is_affiliate_mode() -> bool:
    """제휴(affiliate) 기준인가 — 국내(comma)가 제휴로 전환된다."""
    return commerce_mode() == "affiliate"


def channel_is_resale(key_or_name: str = "") -> bool:
    """이 채널이 지금 사입(resale) 기준인가 — 국내(comma)만 제휴 전환 대상, 직구(commafinds)는 원래 제휴."""
    return channel_key(key_or_name) == "comma" and commerce_mode() == "resale"


# 제휴 고지 문구 — 공정위 '경제적 이해관계 표시'(제목 또는 첫 부분). 판매처 주소로 플랫폼을 고른다.
AFFILIATE_DISCLOSURE = {
    "coupang": KO_COMMENT["disclosure"],
    "aliexpress": KO_COMMENT["disclosure_aliexpress"],
    "other": "※ 이 영상에는 제휴 링크가 포함되어 있으며, 구매 시 일정액의 수수료를 받습니다.",
}


def affiliate_platform(link: str = "") -> str:
    """판매처 주소 → 제휴 플랫폼 키(coupang | aliexpress | other)."""
    u = str(link or "").lower()
    if "coupang" in u:
        return "coupang"
    if "aliexpress" in u or "s.click" in u:
        return "aliexpress"
    return "other"


def affiliate_disclosure(link: str = "") -> str:
    """제휴 상품 경제적 이해관계 고지 1줄 — 설명란 첫 줄·고정댓글·카피라이터 프롬프트 공용."""
    return AFFILIATE_DISCLOSURE.get(affiliate_platform(link)) or AFFILIATE_DISCLOSURE["other"]


# ---------------------------------------------------------------- 2026-12-25 NY — 눈깜빡 전용 제휴·롱폼 설정 조회(다른 5채널 무관)
def _nyun_block(key: str) -> dict:
    """눈깜빡 설정 블록 사본 — CHANNEL_CONFIG['nyunkkambbak'][key] (없으면 {})."""
    conf = CHANNEL_CONFIG.get("nyunkkambbak") or {}
    block = conf.get(key)
    return dict(block) if isinstance(block, dict) else {}


def nyun_affiliate_conf() -> dict:
    """눈깜빡 제휴 상수 — env 로 덮어쓴다(BLINK_AFFILIATE_ENABLED · BLINK_AFFILIATE_URL · BLINK_AFFILIATE_TRACKING_ID)."""
    c = _nyun_block("affiliate")
    flag = str(os.environ.get(c.get("enabled_env") or "BLINK_AFFILIATE_ENABLED", "") or "").strip().lower()
    if flag in ("0", "false", "off", "no"):
        c["enabled"] = False
    url = str(os.environ.get(c.get("link_env") or "BLINK_AFFILIATE_URL", "") or "").strip()
    if url:
        c["default_link"] = url
    tid = str(os.environ.get(c.get("tracking_env") or "BLINK_AFFILIATE_TRACKING_ID", "") or "").strip()
    if tid:
        c["tracking_id"] = tid
    return c


def nyun_affiliate_enabled() -> bool:
    """눈깜빡 제휴 자동화가 켜졌는가(기본 ON — BLINK_AFFILIATE_ENABLED=0 으로 끈다)."""
    return bool(nyun_affiliate_conf().get("enabled"))


def nyun_affiliate_link() -> str:
    """눈깜빡 기본 제휴 링크 — 테스트 기간 Infinity Cube(blinked) 링크."""
    return str(nyun_affiliate_conf().get("default_link") or "").strip()


def nyun_affiliate_tracking_id() -> str:
    """눈깜빡 전용 알리 트래킹ID — 기본 blinked."""
    return str(nyun_affiliate_conf().get("tracking_id") or "blinked").strip() or "blinked"


def nyun_description_disclosure() -> str:
    """눈깜빡 설명란 첫 줄 영문 제휴 고지."""
    return str(nyun_affiliate_conf().get("description_disclosure") or "").strip()


def nyun_pinned_comment() -> str:
    """눈깜빡 검증된 고정댓글 문안(생 URL 없음 — Link in bio)."""
    return str(nyun_affiliate_conf().get("pinned_comment") or "").strip()


def nyun_longform_conf() -> dict:
    """눈깜빡 롱폼 컴필레이션 상수 — env NYUN_LONGFORM_MIN_SECONDS 로 트리거 초(기본 480)를 바꿀 수 있다."""
    c = _nyun_block("longform")
    try:
        raw = str(os.environ.get("NYUN_LONGFORM_MIN_SECONDS", "") or "").strip()
        if raw:
            c["min_clip_seconds"] = max(1, int(float(raw)))
    except ValueError:
        pass
    return c


SCENE_VISUAL = {"kind": "scene", "label": "장면 시각 자료(확보 이미지 또는 A1 자동 실사 소싱)"}
PRODUCT_VISUAL = {"kind": "product", "label": "실물 상품 사진/샘플",
                  "fail_reason": "실물 이미지/샘플 미확보 — 쇼핑 채널은 실물 이미지가 없으면 제작 후보로 올리지 않는다"}

# 2026-12-23 쉼표 2채널 원조 포맷 복원(4구간·리뷰어 화법·카드 레이아웃·+3Hz) — comma/commafinds 전용
COMMA_FORMAT_CHANNELS = ("comma", "commafinds")
_COMMON_COMMA_FORMAT = {
    "style": "comma", "scenes": 4, "cues_per_scene": 2, "max_cue_chars": 12,
    "pad": 0.16, "tail": 0.30, "motion_zoom": 1.045,
    # 2026-12-30 SZ — 흰 카드(940×996)·액자 제거 → 풀블리드 + 그리드 세이프존(2:3 중앙 크롭 y 150~1770)
    "grid_safe_top": 150, "grid_safe_bottom": 1770, "badge_y": 170, "head_y": 436, "pill_x": 44, "pill_y": 512,
    "chip_y": 1392, "footer_y": 1716, "cap_bottom": 1700, "cap_l": 44, "cap_r": 1036, "cap_size": 84, "cap_min": 54,
    "cta_affiliate": {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"},
    "cta_resale": {"label": "구매 링크", "sub": "고정댓글", "chip": "구매 링크는 고정댓글"},
}

CHANNEL_CONFIG = {
    "comma": {
        "key": "comma", "name": "쉼표의자리", "name_en": "쉼표의자리", "label": "쉼표의자리",
        "language": "ko", "english": False, "shopping": True, "category_id": "26",
        "target": "요즘 검색·판매가 많은 인기 상품을 찾는 20~40대 — 품목 카테고리 제한 없음",
        "tone": "일상에 쓸모 있고 검색량·판매 지표가 검증된 인기 상품이며 실물 이미지로 상품이 확인돼야 pass.",
        "voice": "ko-KR-SunHiNeural", "rate": "+12%", "accent": "#FFCE3C",
        "pitch": "+3Hz",
        "comma_format": {**_COMMON_COMMA_FORMAT, "footer_channel": "쉼표의자리 · 원룸 살림꿀템"},
        "bgm": "comma", "min_s": 16, "max_s": 20, "lufs": -15,
        "hashtags": ["#쉼표의자리", "#생활꿀템", "#자취꿀템", "#원룸살림"], "tags": [],
        "upload": KO_UPLOAD, "pinned": KO_PINNED, "comment": SHOP_COMMENT, "visual": PRODUCT_VISUAL,
        "image": {"theme": "clean minimalist beauty products and cozy pet lifestyle, bright realistic photo",
                  "queries": ["olive young beauty product flatlay", "k-beauty skincare texture", "pet supplies product shot", "happy dog toy lifestyle"]},
        "account": "fishboy917", "shop23": False,
        "publish": {"times": ("10:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7),
                    "slot_key": "publish-1000", "slot_title": "쉼표의자리 공개"},
        "sns": {"handle": "@comma.seat", "label": "쉼표의자리", "audience": "20~40대 여성, 원룸·자취 살림"},
        "fallback_titles": [], "followup_body": "", "followup_url": "",
        "qm_tone": "잔잔한 일상 감성. 일상에 쓸모 있는 인기 상품을 담백하고 친근한 말투로 소개한다. BGM은 밝고 산뜻한 생활감. 상품 스펙·가격은 정확하게 안내하고 과장·최상급·허위 체험담·근거 없는 효능은 금지.",
    },
    "commafinds": {
        "key": "commafinds", "name": "쉼표 직구템", "name_en": "쉼표 직구템", "label": "쉼표 직구템",
        "language": "ko", "english": False, "shopping": True, "category_id": "26",
        "target": "가성비 좋은 직구 실용템을 찾는 20~40대 — 품목 카테고리 제한 없음",
        "tone": "일상에 쓸모 있고 검색량·판매 지표가 검증된 인기 상품이며 실물 이미지로 상품이 확인돼야 pass.",
        "voice": "ko-KR-SunHiNeural", "rate": "+12%", "accent": "#FFCE3C",
        "pitch": "+3Hz",
        "comma_format": {**_COMMON_COMMA_FORMAT, "footer_channel": "쉼표 직구템 · 중국 직구 살림템"},
        "bgm": "jikgu", "min_s": 16, "max_s": 20, "lufs": -15,
        "hashtags": ["#쉼표직구템", "#알리직구", "#직구꿀템", "#가성비템"], "tags": [],
        "upload": KO_UPLOAD, "pinned": KO_PINNED, "comment": SHOP_COMMENT, "visual": PRODUCT_VISUAL,
        "image": {"theme": "rugged outdoor camping gear and modern car bike accessories, bright realistic photo",
                  "queries": ["ultralight camping gear setup", "portable outdoor stove equipment", "motorcycle phone mount waterproof", "car interior accessory"]},
        "account": "lighthouse", "shop23": False,
        "publish": {"times": ("16:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7),
                    "slot_key": "publish-1600", "slot_title": "쉼표 직구템 공개"},
        "sns": {"handle": "@alzzajikgu", "label": "쉼표 직구템", "audience": "가성비 직구 꿀템을 찾는 3050 직장인·자취"},
        "fallback_titles": [], "followup_body": "", "followup_url": "",
        "qm_tone": "가성비 직구 아이템을 발견한 설렘을 실용적이고 간결한 말투로 전한다. BGM은 경쾌하고 리듬감 있는 직구 언박싱 분위기. 스펙·가격·배송 정보를 명확히 안내하고 과장·허위 후기·구매 강요는 금지.",
    },
    "vector": {
        "key": "vector", "name": "벡터 라이더 랩", "name_en": "벡터 라이더 랩", "label": "벡터 라이더 랩",
        "language": "ko", "english": False, "shopping": False, "category_id": "27",
        "target": "배달 플랫폼 정책·수수료·배차·약관·단가와 라이더 안전·현장 수익이 궁금한 배달 라이더",
        "tone": ("주제 3트랙 — A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈 / C. 공감·썰 중 하나에 속해야 pass. "
                 "B 뉴스·이슈는 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경과 라이더 안전·현장 수익에 직결되는 이슈만 허용한다. "
                 "배달·라이더와 직결되지 않는 일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 탈락. "
                 "화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')이어야 pass. "
                 "뉴스 헤드라인 요약만 있으면 fail. 그 이슈가 배달 노동자의 생계·현장에 미치는 영향 "
                 "(단가·수수료·배달료·사고·안전·세무·정산 등)을 여러 방면으로 확인·검증한 내용이어야 pass. "
                 "채널 성장·구독자·유튜버 메타 주제는 즉시 탈락."),
        "voice": "ko-KR-InJoonNeural", "rate": "+12%", "accent": "#FFCA2E",
        "bgm": "vector", "min_s": 20, "max_s": 25, "lufs": -16,
        "hashtags": ["#배달라이더", "#라이더정보", "#배달수수료", "#벡터라이더랩"], "tags": [],
        "upload": KO_UPLOAD, "pinned": KO_PINNED, "comment": KO_COMMENT, "visual": SCENE_VISUAL,
        "image": {"theme": "delivery rider with scooter and helmet on a Korean city street, real action photo, daylight",
                  "queries": ["delivery scooter", "food delivery motorcycle", "motorcycle helmet", "Seoul street scooter"]},
        "account": "fishboy917", "shop23": True,
        # 2027-01-02 STAB-3 — 공개 시간표 09/13/18 동기화: 뉴스 슬롯 news-1300(벡터 13:00 · 이슈 있을 때만)
        "publish": {"times": ("13:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "",
                    "slot_key": "publish-1000-vector", "slot_title": "벡터 라이더 랩 공개"},
        "sns": {"handle": "@VectorRider3", "label": "벡터 라이더 랩", "audience": "수익·생존·현장 뉴스·공감(3트랙)에 관심 있는 배달 라이더"},
        "fallback_titles": [], "followup_body": "", "followup_url": "",
        "qm_tone": "배달 현장의 실제 목소리. 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')이어야 한다. 현장감 있는 동료 말투(짧고 직설, 공감 먼저). 라이더가 오토바이 위·쉬는 시간에 듣는 현장감 있는 정보 어조로, 배달 노동자의 생계·현장에 미치는 영향을 사실 중심으로 짚는다. BGM은 힘 있고 리드미컬한 라이더 분위기. 뉴스 헤드라인 요약·선정적 자극·상품 광고 톤은 금지. 20~25초(절대 35초 초과 금지), 공백 제외 108~124자, 장면 이미지는 9:16 실사·한국 도시 거리·헬멧 쓴 라이더·한글 간판이며 첫 컷에 인물 이미지가 반드시 있고 그림체(일러스트·만화·3D)는 금지.",
    },
    "lighthouse": {
        "key": "lighthouse", "name": "등대지기", "name_en": "등대지기", "label": "등대지기",
        "language": "ko", "english": False, "shopping": False, "category_id": "27",
        "target": "복지(연금·지원금·일자리·복지주택)·생활 경제·세금·공과금이 필요한 40~70대 시니어",
        "tone": ("주제 범위 — 40~70대 시니어 전용, 크게 복지: ① 복지(기초생활·주거급여·긴급복지·의료비·장기요양·복지주택·공공임대 등 전국 공통 제도) "
                 "② 지원금(기초연금·에너지바우처·통신비 감면·정부 지원금 신청) ③ 연금(국민연금·주택연금·퇴직연금·노후 준비) "
                 "④ 일자리(시니어 일자리·노인 일자리·재취업 지원) ⑤ 생활 경제(물가·금리·전기·가스·통신비·건강보험료) ⑥ 세금·공과금(연말정산·종합소득세·재산세·자동차세·공과금 감면) 중 하나에 "
                 "40~70대 시니어 삶에 직접 쓸모 있는 공식 근거 중심이어야 pass. "
                 "화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 전달한다. "
                 "단순 건강·운동·식단·다이어트 기사(예: 식단·운동으로 당뇨 발병 위험 감소)는 탈락 — 건강은 지원·제도(건강검진 지원·의료비 지원 등)로 연결될 때만 허용. "
                 "특정 시·군·구·읍면동 한정 모집·공고·지원(지자체 공고문)은 탈락. "
                 "단순한 내용(물 마셔라·날씨 등)·해법 없는 우울한 주제·젊은 층 주제·의료 진단·치료 지시·투자 추천도 탈락."),
        "voice": "ko-KR-SunHiNeural", "rate": "-5%", "accent": "#964832",
        "bgm": "beacon", "min_s": 30, "max_s": 45, "lufs": -16,
        "hashtags": ["#등대지기", "#시니어정보", "#복지혜택", YEAR_HASHTAG_TOKEN], "tags": [],
        "upload": KO_UPLOAD, "pinned": KO_PINNED, "comment": KO_COMMENT,
        "visual": {"kind": "official", "label": "정부·지자체 공식 포스터/공고문",
                   "fail_reason": "정부·지자체 공식 포스터/공고문 이미지 미확보"},
        "image": {"theme": "warm Korean home with official paper documents and a senior person's hands, realistic photo",
                  "queries": ["senior citizen Korea", "home paperwork documents", "Korean village senior", "pension documents"]},
        "account": "fishboy917", "shop23": True,
        # 2027-01-02 STAB-3 — 공개 시간표 09/13/18 동기화: 뉴스 슬롯 news-1800(등대지기 18:00 · 이슈 있을 때만)
        "publish": {"times": ("18:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "",
                    "slot_key": "publish-1200-lighthouse", "slot_title": "등대지기 공개"},
        "sns": {"handle": "@등대지기-c4m", "label": "등대지기", "audience": "복지·제도 정보가 필요한 40~70대 시니어"},
        "fallback_titles": [], "followup_body": "", "followup_url": "",
        "qm_tone": "따뜻하고 정중한 시니어 존댓말 — 다정한 해요체·짧은 단문('~입니다/~합니다' 공고문체·반말·과장 광고 톤 금지). 복지·지원금·연금·일자리·복지주택·생활 경제·세금·공과금 정보를 천천히, 공식 근거 중심으로 차분하게 안내한다. 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 전하고, 제3자 기사 전달체·뉴스 요약체로 끝내지 않는다. 한 화면 2줄 이하(한 줄 15~20자), 주변 안내 문구 2~3회, 첫 2초 숫자 훅, 마지막 2초 질문·구독. 경제 주제는 시니어 눈높이의 쉬운 생활 단어로 풀어 쓰고, 어려운 금융·경제 용어(예: 환헤지)는 쉬운 생활 단어로 바꾸거나 괄호로 짧게 풀어 쓴다(낭독은 괄호를 읽지 않으니 말로 풀어 쓴다). BGM은 잔잔하고 신뢰감 있는 따뜻한 분위기. 공포·과장·광고 톤·어려운 행정·금융 용어·의료 진단·투자 추천은 금지. 이미지 구성은 [앞: 인물 이미지] → [중간: 공식 이미지·자료] → [마지막: 인물 이미지]를 기본 전제로 한다.",
    },
    "gakkeum": {
        "key": "gakkeum", "name": "오늘의 한 장", "name_en": "오늘의 한 장", "label": "오늘의 한 장",
        "language": "ko", "english": False, "shopping": False, "category_id": "22",
        "target": "전국민 생활·제도·일반 시사·경제·건강 뉴스를 카드 한 장으로 읽는 사람",
        "tone": "전국민 생활·제도·일반 시사·경제·건강 뉴스를 3줄 훅으로 요약한 생활 카드뉴스여야 pass. 등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)과 벡터 전용(배달 플랫폼·라이더) 영역 소재·정치·갈등 소재는 fail. 산재 처리·식단·건강 같은 일반 이슈는 이 채널로 배정한다.",
        "voice": "ko-KR-SunHiNeural", "rate": "-8%", "accent": "#96EC84",
        "bgm": "sangchu", "min_s": 20, "max_s": 27, "lufs": -15,
        "hashtags": ["#오늘의한장", "#카드뉴스", "#뉴스요약", "#생활정보"], "tags": [],
        "upload": KO_UPLOAD, "pinned": KO_PINNED, "comment": KO_COMMENT, "visual": SCENE_VISUAL,
        # 2026-12-24 CN(v1.2) — 오늘의 한 장은 자체 카드뉴스(CN-7)만 그린다. 수경재배 문구 제거 · queries 는 회의 시각자료 게이트(_auto_scene_available)용 자리만 유지
        "image": {"theme": "clean Korean life cardnews, neutral paper background, simple flat home and daily-life icons, no text",
                  "queries": ["korean life tips", "daily life infographic", "home living tips", "korean lifestyle card"]},
        "account": "fishboy917", "shop23": False,
        # 2027-01-02 STAB-3 — 공개 시간표 09/13/18 동기화: 뉴스 슬롯 news-0900(오늘의 한 장 09:00 · 이슈 있을 때만)
        "publish": {"times": ("09:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "",
                    "slot_key": "", "slot_title": ""},
        "sns": {"handle": "@comma.seat", "label": "오늘의 한 장", "audience": "생활·경제 뉴스를 카드 한 장으로 읽는 20~60대"},
        "fallback_titles": [], "followup_body": "", "followup_url": "",
        "qm_tone": "차분하고 담백한 생활 카드뉴스 톤. 뉴스 한 건을 7장 카드(표지·본문 4·요약·마무리)로 나눠 핵심만 짧은 문장으로 정리한다. BGM은 잔잔한 힐링 톤을 유지한다. 과장·최상급·공포 마케팅·정치·갈등·의료·법률 단정·기사 원문 복사는 금지.",
    },
    "nyunkkambbak": {
        "key": "nyunkkambbak", "name": "눈깜빡", "name_en": "Blink Lab", "label": "BLINK LAB",
        "language": "en", "english": True, "shopping": False, "category_id": "24",
        "target": "심심한 사람 누구나(글로벌 착시·시각 실험)",
        "tone": "착시·시각 실험 등 심심한 사람 누구나 볼 소재여야 pass.",
        "voice": "en-US-AriaNeural", "rate": "+10%", "accent": "#F5B400",
        "bgm": "blinking", "min_s": 25, "max_s": 30, "lufs": -16,
        "hashtags": ["#opticalillusion", "#illusion", "#eyetest", "#visualtest", "#shorts"],
        "tags": ["optical illusion", "optical illusions", "eye test", "brain teaser", "visual test",
                 "mind trick", "color illusion", "checker shadow illusion", "shorts"],
        "upload": {
            "tagline": "A blink-and-miss optical illusion from Blink Lab.", "link_prefix": "More: ",
            "credits_prefix": "Image credits: ", "shopping_note": "",
            "ai_notice": "Narration and editing in this video were made with AI.",
        },
        "pinned": {"info_tail": "Every illusion here can fool your eyes — did this one?\nSubscribe for a new illusion.",
                   "shopping_tail": "", "shop23_tail": "",
                   "comment_prompt": "Write in English only. No Korean characters at all. End with a short question like 'Did your eyes fool you? Tell me in the comments.'"},
        "comment": {**KO_COMMENT, "link_label": "👉 Full source: ",
                    "default_question": "Did your eyes fool you? Tell me in the comments."},
        "visual": SCENE_VISUAL,
        "image": {"theme": "minimal optical illusion shapes, clean bright background, geometric",
                  "queries": ["optical illusion", "geometric pattern", "optical illusion circles"]},
        "account": "lighthouse", "shop23": False,
        "publish": {"times": ("12:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "",
                    "slot_key": "publish-1200", "slot_title": "눈깜빡 공개"},
        "sns": {"handle": "@눈깜빡", "label": "눈깜빡", "audience": "심심한 사람 누구나(글로벌 착시·시각 실험)"},
        # 2027-01-02 ZC — 눈깜빡 제목 A/B 고르기 질문 앞머리(대표님 확정 · 마크·뮤즈 합의): 폴백 제목도 같은 형식(`... or ...?`)
        "fallback_titles": ["Do the Colors Disappear or Stay?",
                            "Did It Move or Stay Still?",
                            "Is the Dot Moving or Still?"],
        "followup_body": ("{title_core}\n\nA new optical illusion you can try in seconds — did your eyes fool you?\n"
                          "👉 https://www.youtube.com/channel/UCqHDTgeNBG0yiUHdeBJaFbQ"),
        "followup_url": "https://www.youtube.com/channel/UCqHDTgeNBG0yiUHdeBJaFbQ",
        "qm_tone": "영어 25~30초 체감형 착시 실험. 1컷(3~4초) 강한 호기심 훅+응시 안내 → 2컷(최소 15초) 가운데 응시점을 뚫어지게 보는 정적 응시(낭독 후 BGM만 흐르는 것은 의도된 연출) → 3컷(7~10초) 결과 확인·질문·Subscribe 유도 흐름을 지킨다. BGM은 가볍고 빠른 회전의 미니멀한 분위기. 긴 설명·과장된 효과음·한국어 혼입은 금지.",
        # 2026-12-25 NY(A) — 눈깜빡 글로벌 제휴 2주 테스트 자동화 (전용 트래킹ID blinked · Link in bio 고정댓글 · Studio 자동 고정)
        #   TASK-112 판단 근거: 쇼츠 댓글·설명 링크는 클릭 불가 → 프로필 링크(Link in bio)로 보내고 고정댓글은 고정 문안 그대로.
        "affiliate": {
            "enabled": True,
            "platform": "aliexpress",
            "tracking_id": "blinked",
            "default_link": "https://s.click.aliexpress.com/e/_c45jDntY",
            "product_id": "1005009580206114",
            "source_url": "https://www.aliexpress.com/item/1005009580206114.html",
            "link_env": "BLINK_AFFILIATE_URL",
            "tracking_env": "BLINK_AFFILIATE_TRACKING_ID",
            "enabled_env": "BLINK_AFFILIATE_ENABLED",
            "disclosure": "(affiliate link) #ad",
            "description_disclosure": "(affiliate link) #ad — I may earn a commission from purchases through the link in my channel profile.",
            "pinned_comment": ("What did you see first? 👀\n"
                               "I found a little illusion cube that does this in real life — link in channel profile (bio) 👆\n"
                               "(affiliate link) #ad"),
            "auto_pin": True,
        },
        # 2026-12-25 NY(B) — 눈깜빡 롱폼 자동 컴필레이션 (대상 쇼츠 누적 길이 ≥ 480초 자동 감지 · 날짜 하드코딩 없음)
        "longform": {
            "enabled": True,
            "min_clip_seconds": 480,
            "min_views": 1000,
            "clip_min_sec": 15,
            "max_clips": 30,
            "intro_sec": 12.0,
            "outro_sec": 12.0,
            "title_card_sec": 3.0,
            "width": 1920, "height": 1080, "fps": 30, "lufs": -14,
            "voice": "en-US-AriaNeural", "rate": "+10%",
            "bgm": "blinking",
            "hashtags": ["#opticalillusion", "#opticalillusions", "#braintest", "#eyetest", "#visualtest"],
            "tags": ["optical illusion", "optical illusions", "eye test", "brain teaser", "visual test",
                     "mind trick", "color illusion", "checker shadow illusion"],
            "title_template": "{n} Optical Illusions That Fool Your Brain — Stare 15 Seconds Each (Vol. {vol})",
            "desc_intro": "{n} quick optical illusions. Stare at the center dot for 15 seconds and see what happens.",
            "desc_outro": "Did your eyes fool you? Tell us in the comments.\nSubscribe for a new illusion every day.",
            "ai_notice": "Narration and editing in this video were made with AI.",
            "pinned_tail": "Chapters in the description 👇",
            "chart_names": {
                "afterimage": "Afterimage Illusion", "motion_aftereffect": "Motion Aftereffect",
                "cafe_wall": "Café Wall Illusion", "hering": "Hering Illusion",
                "muller_lyer": "Müller-Lyer Illusion", "ebbinghaus": "Ebbinghaus Illusion",
                "checker_shadow": "Checker Shadow Illusion", "ponzo": "Ponzo Illusion",
                "hermann_grid": "Hermann Grid Illusion", "scintillating_grid": "Scintillating Grid Illusion",
                "zollner": "Zöllner Illusion", "poggendorff": "Poggendorff Illusion",
                "kanizsa_triangle": "Kanizsa Triangle", "jastrow": "Jastrow Illusion",
                "troxler_fading": "Troxler Fading Illusion",
            },
        },
    },
}

# 2026-12-19 눈깜빡 이미지 정책 분리 — 채널별 이미지(SVG·AI·재사용)·BGM 볼륨·대본 검증 규칙
_IMAGE_POLICY_BASE = {
    "comma":        {"allow_svg": False, "allow_pollinations": True,  "reuse_zoom_ok": False, "crop_mode": "pad_full"},
    "commafinds":   {"allow_svg": False, "allow_pollinations": True,  "reuse_zoom_ok": False, "crop_mode": "pad_full"},
    "vector":       {"allow_svg": False, "allow_pollinations": True,  "reuse_zoom_ok": False, "crop_mode": "pad"},
    "lighthouse":   {"allow_svg": False, "allow_pollinations": True,  "reuse_zoom_ok": False, "crop_mode": "pad"},
    "gakkeum":      {"allow_svg": False, "allow_pollinations": False, "reuse_zoom_ok": False, "crop_mode": "pad"},   # 2026-12-24 CN(v1.2) — 오늘의 한 장: 자체 카드뉴스(이미지 소싱 0)
    "nyunkkambbak": {"allow_svg": True,  "allow_pollinations": False, "reuse_zoom_ok": True, "crop_mode": "pad"},
}
_BGM_VOLUME_BASE = {k: 0.10 for k in CHANNEL_ORDER}
_SCRIPT_RULES_KO = {"forbid_hangul": False, "subscribe_keywords": ["구독"],
                    "question_markers": ["?", "요?", "까?", "나요", "세요"]}
_SCRIPT_RULES_EN = {"forbid_hangul": True, "subscribe_keywords": ["subscribe"], "question_markers": ["?"]}
for _k in CHANNEL_ORDER:
    CHANNEL_CONFIG[_k]["image_policy"] = dict(_IMAGE_POLICY_BASE[_k])
    CHANNEL_CONFIG[_k]["bgm_volume"] = float(_BGM_VOLUME_BASE[_k])
    CHANNEL_CONFIG[_k]["script_rules"] = dict(_SCRIPT_RULES_EN if CHANNEL_CONFIG[_k].get("english") else _SCRIPT_RULES_KO)

IMAGE_POLICY = {k: dict(CHANNEL_CONFIG[k]["image_policy"]) for k in CHANNEL_ORDER}
BGM_VOLUMES = {k: float(CHANNEL_CONFIG[k]["bgm_volume"]) for k in CHANNEL_ORDER}
DEFAULT_BGM_VOLUME = 0.10
SCRIPT_RULES = {k: dict(CHANNEL_CONFIG[k]["script_rules"]) for k in CHANNEL_ORDER}

NAME_TO_KEY = {
    "가끔,상추": "gakkeum", "가끔상추": "gakkeum", "오늘의 한 장": "gakkeum", "오늘의한장": "gakkeum",
    "벡터 라이더 랩": "vector", "벡터": "vector",
    "등대지기": "lighthouse", "등대": "lighthouse", "쉼표의자리": "comma", "쉼표 직구템": "commafinds",
    "쉼표직구템": "commafinds", "눈깜빡": "nyunkkambbak",
}

# 2026-12-20 대표님 확정 — 채널별 소싱 허용 카테고리(단일 관리). 트래픽 통계에 따라 이 목록만 바꾸면 된다.
SOURCING_CATEGORIES = {
    "commafinds": ("캠핑/아웃도어", "차량/바이크"),
    "comma": ("올리브영 뷰티", "반려견/반려동물"),
}
SOURCING_CATEGORY_ALIASES = {  # 별칭 → 정식 카테고리명 (필요 시)
    "캠핑": "캠핑/아웃도어", "아웃도어": "캠핑/아웃도어", "캠핑/아웃도어": "캠핑/아웃도어",
    "차량": "차량/바이크", "바이크": "차량/바이크", "차량/바이크": "차량/바이크",
    "뷰티": "올리브영 뷰티", "화장품": "올리브영 뷰티", "올리브영": "올리브영 뷰티", "올리브영 뷰티": "올리브영 뷰티",
    "반려견": "반려견/반려동물", "반려동물": "반려견/반려동물", "반려견/반려동물": "반려견/반려동물",
}

# 카테고리별 판별 키워드(하드코딩 분산 금지)
SOURCING_CATEGORY_KEYWORDS = {
    "캠핑/아웃도어": ("캠핑", "아웃도어", "낚시", "백패킹", "등산", "차박", "텐트", "타프", "랜턴", "스토브", "스틱", "코펠", "버너", "체어", "테이블"),
    "차량/바이크": ("차량", "바이크", "자동차", "오토바이", "트렁크", "커버", "햇빛", "선글라스", "거치대", "컵홀더", "정리함", "차량용", "트레이"),
    "올리브영 뷰티": ("뷰티", "화장품", "올리브영", "스킨", "에센스", "세럼", "크림", "토너", "립", "마스크", "선크림", "클렌징", "앰플", "립밤", "핸드크림", "바디로션"),
    "반려견/반려동물": ("반려견", "반려동물", "강아지", "애견", "펫", "개껌", "리드줄", "하네스", "배변", "사료", "고양이", "모래", "캣타워", "덴탈", "배변패드")
}

# 차단 키워드
SOURCING_CATEGORY_BLOCK = {
    "캠핑/아웃도어": ("충전", "led", "무선", "배터리", "usb", "전기", "콘센트", "플러그", "주방", "조리"),
    "차량/바이크": ("충전", "led", "무선", "배터리", "usb", "전기", "콘센트", "플러그"),
    "올리브영 뷰티": ("충전", "led", "무선", "배터리", "usb", "전기", "콘센트", "플러그"),
    "반려견/반려동물": ("충전", "led", "무선", "배터리", "usb", "전기", "콘센트", "플러그")
}

# ---------------------------------------------------------------- 2026-12-21 쇼핑 소싱 구조 개편 v1.0 (모아·마크 합의)
SOURCING_CATEGORY_FREE = True                 # 2026-12-21 대표님 완화: 품목 카테고리 제한 해제(트래픽·판매지표 위주)
SOURCING_GRADES_PASS = ("최상", "좋음", "보통")
SOURCING_MIN_SEARCH = 300                     # 월간 검색수 하한

# ---------------------------------------------------------------- 2026-12-22 SH-2: 사입 최상단 기준 — 사입 불가 품목 하드 제외 (SOURCING_CATEGORY_FREE 여부와 무관)
RESALE_EXCLUDE_KEYWORDS = {
    "신선·냉동식품": (
        "과메기", "김치", "깍두기", "냉동", "냉장", "신선식품", "신선물", "수산물", "해산물", "어패류",
        "생선", "육회", "물회", "참치회", "회덮밥", "연어", "새우", "게장", "조개", "명란", "젓갈", "건어물",
        "멸치", "황태", "오징어", "낙지", "문어", "고등어", "갈치", "삼겹살", "목살", "소고기", "돼지고기",
        "닭고기", "한우", "정육", "계란", "달걀", "과일", "딸기", "포도", "수박", "참외", "채소", "야채",
        "상추", "배추", "반찬", "밀키트", "도시락", "유통기한", "아이스크림", "떡볶이",
    ),
    "의약품·건기식": (
        "의약품", "의약외품", "약국", "처방", "감기약", "해열제", "진통제", "소화제", "수면제", "연고",
        "안약", "점안액", "영양제", "건강기능식품", "건기식", "비타민", "유산균", "프로바이오틱스",
        "콜라겐", "오메가3", "홍삼", "한약", "다이어트 보조제", "의료기기", "혈압계", "혈당계", "체온계",
        "치료", "효능",
    ),
    "주류·담배": (
        "와인", "소주", "맥주", "위스키", "고량주", "막걸리", "전통주", "사케", "보드카", "칵테일",
        "담배", "전자담배", "시가",
    ),
    "통관금지·위험물": (
        "모조품", "짝퉁", "레플리카", "가품", "총기", "도검", "마약", "대마", "화약", "폭죽",
        "인화성", "부탄", "가스통", "리튬배터리", "보조배터리",
    ),
    # 2026-12-22 대표님 확정("다 포함 해야 실제 사입 시 적용되지 않을까요? 나중을 위한 실전 연습이니") — 추가 4분류
    "상온식품·음료": (
        "과자", "스낵", "초콜릿", "젤리", "사탕", "캔디", "빵", "케이크", "쿠키", "라면", "컵라면",
        "우동", "국수", "파스타", "쌀", "잡곡", "견과류", "시리얼", "음료", "음료수", "탄산", "주스",
        "커피", "원두", "티백", "녹차", "홍차", "양념", "소스", "간장", "고추장", "된장", "참기름",
        "식용유", "통조림", "참치캔", "햄", "소시지", "육포", "식품", "먹거리",
    ),
    "반려동물_사료·간식": (
        "강아지사료", "고양이사료", "펫사료", "반려견사료", "반려묘사료", "애견사료", "사료",
        "강아지간식", "고양이간식", "펫간식", "반려견간식", "애견간식", "개껌", "츄르", "캣닙", "트릿",
    ),
    "KC인증·전열·유아": (
        "전기장판", "온수매트", "전기요", "히터", "온풍기", "난방기", "헤어드라이기", "고데기", "전기포트",
        "멀티탭", "충전기", "어댑터", "콘센트", "전자레인지", "유아용", "아기용", "신생아", "젖병",
        "이유식", "쪽쪽이", "카시트", "유모차", "아기띠", "보행기", "유아완구", "어린이완구", "장난감",
    ),
    "파손·고위험_화장품": (
        "유리컵", "유리병", "와인글라스", "거울", "전신거울", "대형가구", "장롱", "침대", "매트리스",
        "소파", "냉장고", "세탁기", "건조기", "TV", "향수", "스킨케어", "로션", "에센스", "앰플",
        "세럼", "립스틱", "립밤", "파운데이션", "쿠션팩트", "자외선차단제", "선크림", "마스크팩",
    ),
}
# 오탐 방지 — 이 문구들은 매칭 전에 지운다(예: 와인잔·냉동실 정리함·커피머신·사료통)
# 2026-12-22 추가 4분류 예외 — 꼭 필요한 것만. *긴 문구를 먼저 둔다(앞 문구가 지워지면 뒤가 안 걸림)*
RESALE_EXCLUDE_ALLOW = (
    "와인잔", "와인오프너", "와인거치대", "와인랙", "와인스토퍼", "소주잔", "맥주잔", "위스키잔",
    "병따개", "냉동실", "냉동고",
    # 상온식품·음료 예외 (주방용품·조리기구)
    "커피머신", "커피포트", "커피그라인더", "커피메이커", "원두분쇄기", "커피잔", "커피컵", "빵칼",
    "라면포트", "식용유통", "양념통", "소스통", "티백보관함", "쌀통", "밀폐용기",
    # 반려동물_사료·간식 예외 (그릇·통·간식볼)
    "사료그릇", "사료통", "간식주머니", "간식통", "간식볼", "햄스터장난감", "햄스터",
    # KC인증·전열·유아 예외 (반려동물 장난감은 유아 장난감이 아니다)
    "강아지장난감", "반려견장난감", "고양이장난감", "반려묘장난감", "펫장난감", "애견장난감", "반려동물장난감",
    # 파손·고위험_화장품 예외 (대형가전 액세서리 — 가전 본체만 차단)
    "냉장고정리함", "냉장고정리대", "냉장고정리", "냉장고선반", "냉장고수납", "냉장고커버",
    "냉장고걸이", "냉장고포켓", "냉장고타트", "보조거울",
)
# 분류별 추가 예외 — 다른 분류 키워드가 우연히 걸리는 것을 그 분류에서만 막는다
# (예: '냉장고'는 신선·냉동식품의 '냉장/김치'에는 걸리지 않게 하고, '파손·고위험_화장품'에서 차단)
RESALE_EXCLUDE_ALLOW_BY_CAT = {
    "신선·냉동식품": ("김치냉장고", "냉장고"),
}


def resale_exclude_match(text: str = "") -> str:
    """사입 불가 품목 키워드 매칭 — '분류:키워드' 반환, 없으면 ''. (소문자·공백 제거 후 부분 문자열 매칭)"""
    raw = str(text or "").lower().replace(" ", "")
    if not raw:
        return ""
    base = raw
    for _allow in RESALE_EXCLUDE_ALLOW:
        base = base.replace(str(_allow).lower().replace(" ", ""), "")
    for _cat, _kws in RESALE_EXCLUDE_KEYWORDS.items():
        t = base
        for _allow in RESALE_EXCLUDE_ALLOW_BY_CAT.get(_cat, ()):
            t = t.replace(str(_allow).lower().replace(" ", ""), "")
        if not t:
            continue
        for _kw in _kws:
            _k = str(_kw).lower().replace(" ", "")
            if _k and _k in t:
                return _cat + ":" + _kw
    return ""


# ---------------------------------------------------------------- 2026-12-22 쇼츠 구분: 상품판매쇼츠(sale) / 상품안내쇼츠(guide)
# 대표님 지시: "내부적으로 쇼츠 구분이 없는 것 같음(상품안내쇼츠,상품판매쇼츠), 판매용쇼츠 경우 이미지 4장,
# 상세페이지용 스펙 필요, 설명용쇼츠 동일, 활용성 안내" — 판정 로직을 이 한 곳에 집중한다.
SHORTS_TYPES = ("sale", "guide")                 # sale = 상품판매쇼츠 / guide = 상품안내쇼츠
SHORTS_TYPE_LABELS = {"sale": "상품판매쇼츠", "guide": "상품안내쇼츠"}
# 2026-12-22: 최소 2장 · 4장 우선
SHORTS_COMMON_REQ = {"min_images": 2, "require_specs": True, "min_specs": 3, "crop_mode": "pad_full"}
SHORTS_TYPE_REQ = {
    "sale": {"require_cost": True, "require_origin": True, "require_shipping_days": True,
             "min_cautions": 2, "require_resale_exclude_pass": True},
    "guide": {"require_usage_guide": True, "min_usage_guide": 1},
}
# '확인 필요'·AI 면책문구 등 더미/플레이스홀더 (mw_sourcing_store.PLACEHOLDER_MARKERS 와 같은 목록)
SHORTS_PLACEHOLDER_MARKERS = (
    "확인 필요", "확인필요", "확인 후 기재", "미확인", "정보 없음", "알 수 없음", "옵션 참조", "추후 기재",
    "해당사항 없음", "해당사항없음", "해당 없음", "해당없음",
    "AI에 의해 생성", "AI 에 의해 생성", "AI에 의해 작성", "AI가 생성", "AI 생성", "생성형 AI",
    "판매자 문의", "상세페이지 참조", "상품 상세 참조", "TBD", "N/A", "n/a",
)
SHORTS_SPEC_COPY_RE = re.compile(r"^(상품명|가격|평점|리뷰|구매|배송비|판매가|할인|링크|배송)\s*[:：]")


def normalize_shorts_type(value) -> str:
    """쇼츠 유형 정규화 — 빈 값은 기존 호환 기본값 'sale'."""
    return str(value or "").strip().lower() or "sale"


def _shorts_text_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        value = [str(value)]
    return [str(x).strip() for x in value if str(x).strip()]


def _shorts_placeholder_in(text) -> str:
    s = str(text or "")
    return next((m for m in SHORTS_PLACEHOLDER_MARKERS if m in s), "")


def validate_shorts_payload(shorts_type: str = "sale", payload: dict = None) -> dict:
    """상품판매쇼츠(sale)·상품안내쇼츠(guide) 필수 요건 판정 — 공통 + 유형별.

    공통(SHORTS_COMMON_REQ): 이미지 4장 이상 · 상세페이지용 실제 스펙 3개 이상(빈칸·확인 필요·AI면책 금지) · pad_full.
    sale: 원가(cost) · 원산지(origin) · 배송일(shipping_days) · 주의사항(cautions) 2개 이상 · 사입 불가 품목 통과.
    guide: 위 공통 + 활용성 안내(usage_guide: 어디에·어떻게 쓰는지 1개 이상, 빈칸·면책 금지).
    반환: {"ok": bool, "shorts_type": str, "missing": [str]}
    """
    p = payload if isinstance(payload, dict) else {}
    raw_type = shorts_type if shorts_type not in (None, "") else p.get("shorts_type")
    st = normalize_shorts_type(raw_type)
    missing = []
    if st not in SHORTS_TYPES:
        return {"ok": False, "shorts_type": st, "missing": ["shorts_type"]}

    # --- 공통 ---
    crop = str(p.get("crop_mode") or SHORTS_COMMON_REQ["crop_mode"]).strip().lower()
    if crop != SHORTS_COMMON_REQ["crop_mode"]:
        missing.append("crop_mode")
    images = _shorts_text_list(p.get("images"))
    if len(images) < int(SHORTS_COMMON_REQ["min_images"]):
        missing.append("images")
    raw_specs = _shorts_text_list(p.get("specs"))
    spec_ph = next((m for s in raw_specs for m in [_shorts_placeholder_in(s)] if m), "")
    if spec_ph:
        missing.append("specs:placeholder:" + spec_ph)
    specs = [s for s in raw_specs if not _shorts_placeholder_in(s) and not SHORTS_SPEC_COPY_RE.match(s)]
    if len(specs) < int(SHORTS_COMMON_REQ["min_specs"]):
        missing.append("specs")

    # --- 유형별 ---
    req = SHORTS_TYPE_REQ[st]
    if st == "sale":
        c = p.get("cost")
        try:
            cost_ok = (not isinstance(c, bool)) and c is not None and int(c) >= 1
        except (TypeError, ValueError):
            cost_ok = False
        if not cost_ok:
            missing.append("cost")
        origin = str(p.get("origin") or "").strip()
        o_ph = _shorts_placeholder_in(origin)
        if not origin or o_ph:
            missing.append("origin" + (":placeholder:" + o_ph if o_ph else ""))
        sd = str(p.get("shipping_days") or "").strip()
        sd_ph = _shorts_placeholder_in(sd)
        if not sd or sd_ph:
            missing.append("shipping_days" + (":placeholder:" + sd_ph if sd_ph else ""))
        elif not re.search(r"\d|당일|익일|즉시|오늘|내일", sd):
            missing.append("shipping_days:not_real")
        raw_cautions = _shorts_text_list(p.get("cautions"))
        cau_ph = next((m for s in raw_cautions for m in [_shorts_placeholder_in(s)] if m), "")
        if cau_ph:
            missing.append("cautions:placeholder:" + cau_ph)
        cautions = list(dict.fromkeys([s for s in raw_cautions if not _shorts_placeholder_in(s)]))
        if len(cautions) < int(req["min_cautions"]):
            missing.append("cautions")
        hit = resale_exclude_match(" ".join([str(p.get("title") or ""), str(p.get("subtitle") or ""),
                                             str(p.get("category") or "")]))
        if hit:
            missing.append("resale_excluded:" + hit)
    elif st == "guide":
        raw_usage = _shorts_text_list(p.get("usage_guide"))
        ug_ph = next((m for s in raw_usage for m in [_shorts_placeholder_in(s)] if m), "")
        if ug_ph:
            missing.append("usage_guide:placeholder:" + ug_ph)
        usage = [s for s in raw_usage if not _shorts_placeholder_in(s)]
        if len(usage) < int(req["min_usage_guide"]):
            missing.append("usage_guide")

    missing = list(dict.fromkeys(missing))
    return {"ok": not missing, "shorts_type": st, "missing": missing}
SOURCING_CATEGORY_DATALAB = {                 # 네이버 데이터랩 분야별 인기검색어 분야 cid
    "올리브영 뷰티": "50000002",              # 화장품/미용
    "캠핑/아웃도어": "50000007",              # 스포츠/레저
    "반려견/반려동물": "",                    # 전용 분야 없음
    "차량/바이크": "",
}
SOURCING_CATEGORY_SEEDS = {                   # 네이버 쇼핑 검색 시드 (대분류 문자열 금지)
    "올리브영 뷰티": ("올리브영 추천템", "수분 크림", "립밤"),
    "반려견/반려동물": ("강아지 간식", "강아지 용품", "고양이 용품"),
    "캠핑/아웃도어": ("캠핑 용품", "캠핑 랜턴", "등산 용품"),
    "차량/바이크": ("차량용품", "자동차 트렁크 정리", "오토바이 용품"),
}

# ---------------------------------------------------------------- 2026-12-20 소재찾기·품질 규칙 설정 (모듈 1·4·5)
# 뉴스 이슈 타겟 제외 키워드 — 프로그램 1차 필터 + 판독 프롬프트에 함께 쓴다.
# 2026-12-22 LD-1: 특정 지자체(시·군·구·읍면동) 한정 모집·공고·지원 제외 키워드 — 등대지기 뉴스 1차 필터·제작회의 공용
NEWS_LOCAL_EXCLUDE = (
    "구청", "군청", "주민센터", "행정복지센터", "읍사무소", "면사무소", "지자체", "지역화폐", "관내",
    "거주 주민", "지역 주민", "지역주민", "참여자 모집", "모집 공고", "모집공고", "지역 한정",
    "도민", "군민", "구민", "시민 대상",
    "서울시", "부산시", "인천시", "대구시", "광주시", "대전시", "울산시", "세종시",
    "경기도", "강원도", "충청북도", "충청남도", "전라북도", "전라남도", "경상북도", "경상남도", "제주도",
    "수원시", "성남시", "고양시", "용인시", "김포시", "화성시", "부천시", "안산시", "안양시", "평택시",
)
NEWS_TARGET_FILTER = {
    "lighthouse": {
        "exclude": ["청소년", "청년", "영유아", "임산부", "여성청소년", "생리용품", "육아", "출산", "어린이집",
                    "해외", "미국", "일본", "중국", "유럽", "연예", "아이돌", "게임", "주식", "코인",
                    "식단", "운동", "다이어트", "절식", "비만", "체중", "혈당", "걷기", "혈압", "골다공증", "낙상",
                    "근감소증", "건강식", "영양제", "스트레칭", "유산소", "근력", "수면", "예방접종"] + list(NEWS_LOCAL_EXCLUDE),
        # 2026-12-26 NB v1.1 — soft(건강·운동 단어)로 떨어진 제도·지원 기사는 unless 단어가 함께 있으면 통과(오탐 방지)
        "soft": ["식단", "운동", "다이어트", "절식", "비만", "체중", "혈당", "걷기", "혈압", "골다공증", "낙상",
                 "근감소증", "건강식", "영양제", "스트레칭", "유산소", "근력", "수면", "예방접종"],
        "unless": ["지원", "지원금", "신청", "감면", "경감", "본인부담", "무료", "급여", "수당", "지급", "확대",
                   "바우처", "보험료", "세금", "공과금", "복지", "제도", "대상"],
    },
    "vector": {
        "exclude": ["연예", "아이돌", "정치", "대선", "부동산", "주식", "코인", "해외축구", "야구", "게임", "날씨",
                    "근로복지공단", "고용노동부", "노동부", "사회보험", "사각지대", "추진단", "실업급여", "최저임금",
                    "국민연금", "기초연금", "기초생활", "건강보험", "장기요양", "지원금", "보조금", "복지"],
        # 2026-12-26 NB v1.1 — soft(일반 노동·제도 단어)로 떨어진 라이더 직결 기사는 unless(플랫폼·라이더) 단어가 함께 있으면 통과(오탐 방지)
        "soft": ["근로복지공단", "고용노동부", "노동부", "사회보험", "사각지대", "추진단", "실업급여", "최저임금",
                 "국민연금", "기초연금", "기초생활", "건강보험", "장기요양", "지원금", "보조금", "복지"],
        "unless": ["배달", "라이더", "배민", "배달의민족", "쿠팡이츠", "요기요", "배달앱", "플랫폼", "이륜차", "오토바이"],
    },
    # 2026-12-24 N3 — 오늘의 한 장(gakkeum): 등대지기(시니어·연금·복지·금융)·벡터(배달·라이더·이륜차) 영역과 정치·갈등 제외 — 일반 생활·경제·트렌드만
    "gakkeum": {
        "exclude": ["연금", "기초생활", "수급", "지원금", "보조금", "장기요양", "어르신", "시니어", "노인",
                    "배달", "라이더", "이륜차", "오토바이", "수수료", "배달료", "배민", "쿠팡이츠", "천룡인", "화물엘리베이터",
                    "정치", "대선", "국회", "여당", "야당", "탄핵", "시위", "집회", "갈등", "분쟁", "논란",
                    "연예", "아이돌", "해외축구", "야구", "게임", "주식", "코인"] + list(NEWS_LOCAL_EXCLUDE),
    },
}

# 뉴스 후보 트래픽 합격선(기본값 — 실운영 분포로 보정 가능)
# 2026-12-25 NR — 뉴스 3채널 트래픽은 뉴스 RSS 언급수 단일 기준(alt_news_mentions 3→1).
#   YouTube 조회수(min_views·days_within·min_comments·min_sub_ratio)는 뉴스 채널 판정에 쓰지 않는다(키는 호환용으로 남김).
TOPIC_TRAFFIC = {
    "vector": {"days_within": 3, "min_views": 1000, "min_comments": 5, "min_sub_ratio": 0.5, "alt_news_mentions": 1},
    "gakkeum": {"alt_news_mentions": 1},
    "lighthouse": {"days_within": 7, "official_required": True},
}

# 2026-12-21: 등대지기 뉴스 — 정부·지자체 공고문 원본이 반드시 필요한 주제(공식 링크 없이는 차단 유지)
NEWS_OFFICIAL_ONLY_KEYWORDS = ("복지금", "보조금", "지원금 신청", "신청 접수", "신청 안내", "신청서", "접수 안내",
                               "공모", "공고문", "지급 신청", "신청 기간")

# 후보 0건일 때 상시 주제 풀(앞에서부터 1건, 최근 7일 중복은 제외)
FALLBACK_TOPICS = {
    "vector": ["배달 수수료·단가 정산 구조", "이륜차 산재보험 적용", "배달 라이더 안전·법규 변화",
               "배달 라이더 세금·종합소득세", "배달 현장 갑질·출입 제한", "라이더 하루 공감 이야기"],
    "lighthouse": ["기초연금 신청·지급 기준", "주거급여 지원 기준", "통신비 감면 제도",
                   "전기·가스요금 감면 제도", "국민연금·주택연금 노후 준비", "연말정산·종합소득세 미리 알기",
                   "건강보험료·의료비 지원 제도", "에너지바우처 신청 기준", "노인 일자리 신청 기준", "복지주택·공공임대 신청 기준"],
}

# 공통 품질 규칙(집 서버 백업 JSON 이식) — 메타 주제 키워드와 구체 수치 명시 하드 적용 채널
QUALITY_META_KEYWORDS = (
    "채널 성장", "구독자", "유튜버", "유튜브 수익", "유튜브 수익화", "수익화", "알고리즘",
    "조회수 올리", "썸네일", "크리에이터", "편집 팁", "유튜브 운영",
)
QUALITY_CONCRETE_NUMBER_CHANNELS = ("lighthouse",)

# 자동 소재 수집 대상에서 제외하는 채널 — 계획 슬롯에 대기 소재가 없어도 '정상 건너뜀'(알림·슬롯 중지 없음)
AUTO_SOURCE_EXCLUDED = ("gakkeum",)

# 쇼핑 카테고리별 TOP 풀 크기
SOURCING_TOP_N = 5

def sourcing_categories(key_or_name: str = "") -> tuple[str, ...]:
    """해당 채널 허용 카테고리(모르면 ())."""
    key = channel_key(key_or_name)
    return SOURCING_CATEGORIES.get(key, ())

def normalize_sourcing_category(channel: str, raw: str = "") -> str:
    """별칭/부분문자열 → 정식명(허용 목록 밖이면 "")."""
    if not raw:
        return ""
    key = channel_key(channel)
    allowed = SOURCING_CATEGORIES.get(key, ())
    # 정식명이면 바로 반환
    if raw in allowed:
        return raw
    # 별칭 확인
    norm = SOURCING_CATEGORY_ALIASES.get(raw, "")
    if norm in allowed:
        return norm
    # 허용 목록에서 부분 일치 확인
    for cat in allowed:
        if raw in cat:
            return cat
    return ""

# ---------------------------------------------------------------- 파생 상수 (다른 모듈은 여기서 조회만 한다)
CHANNEL_KEYS = CHANNEL_ORDER
CHANNEL_NAMES = {k: c["name"] for k, c in CHANNEL_CONFIG.items()}
SHOPPING_CHANNELS = tuple(k for k in CHANNEL_ORDER if CHANNEL_CONFIG[k].get("shopping"))
PRODUCT_CHANNELS = SHOPPING_CHANNELS
SHOP23_CHANNELS = ("lighthouse", "vector")       # 현행 순서 그대로
ENGLISH_CHANNELS = tuple(k for k in CHANNEL_ORDER if CHANNEL_CONFIG[k].get("english"))

PUBLISH_SCHEDULE = {
    k: {f: CHANNEL_CONFIG[k]["publish"][f] for f in ("times", "weekdays", "promo_slot")
        if CHANNEL_CONFIG[k]["publish"].get(f)}
    for k in CHANNEL_ORDER
}
PUBLISH_SLOT_ORDER = ("comma", "vector", "nyunkkambbak", "lighthouse", "commafinds")
PUBLISH_SLOTS = tuple(
    {"slot_key": CHANNEL_CONFIG[k]["publish"]["slot_key"], "weekdays": CHANNEL_CONFIG[k]["publish"]["weekdays"],
     "time": CHANNEL_CONFIG[k]["publish"]["times"][0], "channel": k,
     "title": CHANNEL_CONFIG[k]["publish"]["slot_title"]}
    for k in PUBLISH_SLOT_ORDER if CHANNEL_CONFIG[k]["publish"].get("slot_key")
)
# 2026-12-21: 홍보 고정 슬롯(promo-1000·1600) 제거 — PROMO_SLOT_CHANNEL 삭제

CHANNEL_ACCOUNT = {k: CHANNEL_CONFIG[k]["account"] for k in CHANNEL_ORDER}
EXPECTED_CHANNEL = {k: CHANNEL_CONFIG[k]["name"] for k in CHANNEL_ORDER}
ACCOUNT_EMAIL = {"fishboy917": "fishboy917@gmail.com", "lighthouse": "lighthouse.brother@gmail.com"}

VISUAL_POLICY = {k: dict(CHANNEL_CONFIG[k]["visual"]) for k in CHANNEL_ORDER}
CHANNEL_THEME = {k: CHANNEL_CONFIG[k]["image"]["theme"] for k in CHANNEL_ORDER}
CHANNEL_QUERIES = {k: list(CHANNEL_CONFIG[k]["image"]["queries"]) for k in CHANNEL_ORDER}
CHANNEL_SNS = {k: dict(CHANNEL_CONFIG[k]["sns"]) for k in CHANNEL_ORDER if CHANNEL_CONFIG[k].get("sns")}
CHANNEL_UPLOAD_META = CHANNEL_CONFIG     # 하위 호환: mw_upload 의 옛 이름 그대로

# 제작회의 프롬프트(fit 기준) 줄 순서 — 현행 문구 순서 그대로
MEETING_FIT_GROUPS = (("vector",), ("lighthouse",), ("comma", "commafinds"), ("gakkeum",), ("nyunkkambbak",))


def channel_key(raw: str) -> str:
    """채널 키 또는 한글 별칭 → 채널 키. 모르면 DEFAULT_CHANNEL."""
    raw = str(raw or "").strip()
    if raw in CHANNEL_CONFIG:
        return raw
    return NAME_TO_KEY.get(raw, DEFAULT_CHANNEL)


def get_channel(key_or_name: str = "") -> dict:
    """채널 설정 복사본(모르면 DEFAULT_CHANNEL)."""
    cfg = CHANNEL_CONFIG[channel_key(key_or_name)]
    return {**cfg, "key": cfg["key"]}


def channel_name(key: str) -> str:
    return CHANNEL_CONFIG[channel_key(key)]["name"]


# 2026-12-22 대표님 지시 — 주간시간표·#mp4 카드용 짧은 채널 이름(약칭). 좁은 칸에 맞춘 표기 한곳 관리.
CHANNEL_SHORT_NAME = {"comma": "쉼표", "commafinds": "직구", "vector": "벡터",
                      "lighthouse": "등대", "gakkeum": "한장", "nyunkkambbak": "눈깜빡"}


def short_name(key_or_name: str = "") -> str:
    """채널 짧은 이름(약칭) — vector→벡터 · lighthouse→등대 · commafinds→직구. 모르면 정식 이름."""
    key = channel_key(key_or_name)
    return CHANNEL_SHORT_NAME.get(key) or CHANNEL_CONFIG[key]["name"]


def comma_format(key_or_name: str = "") -> dict:
    """쉼표 2채널 전용 포맷 설정 복사본(다른 채널·미지정은 {})."""
    cfg = CHANNEL_CONFIG[channel_key(key_or_name)]
    return dict(cfg.get("comma_format") or {})


def image_policy(key_or_name: str = "") -> dict:
    """채널 이미지 정책 복사본(모르면 DEFAULT_CHANNEL)."""
    cfg = CHANNEL_CONFIG[channel_key(key_or_name)]
    return dict(cfg.get("image_policy") or {})


def script_rules(key_or_name: str = "") -> dict:
    """채널 대본 검증 규칙 복사본(모르면 DEFAULT_CHANNEL)."""
    cfg = CHANNEL_CONFIG[channel_key(key_or_name)]
    return dict(cfg.get("script_rules") or {})


def is_english(key: str) -> bool:
    return bool(CHANNEL_CONFIG[channel_key(key)].get("english"))


def is_shopping(key: str) -> bool:
    return bool(CHANNEL_CONFIG[channel_key(key)].get("shopping"))


def fit_criteria_text() -> str:
    """제작회의 프롬프트의 채널별 fit 기준 줄 — 현행 문구 그대로."""
    lines = []
    for group in MEETING_FIT_GROUPS:
        names = "·".join(CHANNEL_CONFIG[k]["name"] for k in group)
        lines.append(f"   · {names}: {CHANNEL_CONFIG[group[0]]['tone']}")
    return "\n".join(lines)

# QM 프롬프트 템플릿 조각들
QM_SKELETON = """당신은 유튜브 쇼츠(세로 영상) 품질 검수자 '마크'입니다. 첨부한 영상을 처음부터 끝까지 직접 보고 들은 것만 판정하세요. 추측 금지. JSON 외 텍스트는 절대 쓰지 마세요.
영상 정보: 채널 {channel_name} · 제목 "{title}" · 요구 길이 {min_s}~{max_s}초 · 타겟 {target}
장면 이미지: {images_note}
장면 표(번호|대본|기대 이미지|실제 이미지):
{scene_table}
대본(내레이션 순서): {script}

① 재생·규격: 영상이 정상 재생되고 세로 9:16(1080×1920) 영상인가?
② 길이: 실제 길이가 요구 범위 {min_s}~{max_s}초 안인가?
③ 자막: 화면 자막이 잘리거나 겹치지 않고 읽히는가? 오탈자는 없는가?
④ 음성: 음성이 들리고 발음이 명료한가? 무음·깨짐 구간이 있는가?
⑤ 첫 2초 훅: 첫 2초 안에 숫자가 화면·음성에 나오는가?
⑥ 마지막 2초: 시청자 질문과 {subscribe_label} 안내가 화면·음성에 있는가?
⑦ 움직임: 영상이 완전히 멈춘 정지 화면으로만 이어지지 않고 장면 전환이나 움직임이 있는가?
⑧ 적합성: 채널 타겟과 톤에 맞고, 과장·허위·주제와 무관한 내용이 없는가?
"""
QM_ITEM9 = """⑨ 사물·실사 이미지: 장면마다 주제에 맞는 사물/실사 이미지(실사 사진·영상)가 실제로 보이는가? 배경 그라데이션·단색 바탕에 자막만 있고 주제에 맞는 사물/실사 이미지가 보이지 않는 장면이 하나라도 있으면 **무조건 fail**이다."""
QM_ITEM9B = """⑨-b 장면별 대본↔화면 내용 일치: 각 장면의 화면 그림이 그 장면의 대본·내레이션 내용을 실제로 설명하는가? 장면 표의 '기대 이미지'와 실제 화면이 하나라도 어긋나면 **무조건 fail**(예: 대본은 체커보드 두 칸인데 화면은 건물 사진). 같은 착시 도표를 확대·비교 컷에 재사용한 경우에도 각 컷 화면이 그 컷 대본(확대·비교)대로 보이는지 장면별로 판정한다. 장면 간 같은 화면이 반복되면 fail."""
QM_ITEM10 = """⑩ 화면 구도(공통): 9:16 세로 화면에서 주요 피사체가 한쪽으로 쏠리지 않고 중앙/구도가 안정적인가? 피사체가 프레임 밖으로 잘리거나 한쪽에 치우쳐 화면 절반 이상이 비어 있으면 fail. 주요 피사체·도표·글자가 화면 가장자리에서 잘렸거나, 기울어짐·기기 테두리 때문에 어색하거나, 피사체가 중앙에서 크게 벗어나면 fail."""
QM_ITEM11 = """⑪ 채널별 QM 톤: 이 영상이 우리 채널의 감정선·어조·BGM 분위기·금기 기준에 맞는가? 금기사항을 어기면 fail."""
QM_TAIL = """[채널 QM 톤 기준] {qm_tone}

[판정 규칙] ①~⑪ 모두 pass 일 때만 overall 은 "pass" 입니다. 하나라도 fail 이면 overall 은 "fail" 이고 fatal_defects 에 이유를 적으세요. 특히 ⑨·⑨-b(배경만 있거나 내용 불일치)는 다른 항목이 모두 pass 여도 overall "fail"(무조건 반려)입니다.
출력은 반드시 아래 JSON 하나만:
{{"overall":"pass"|"fail","summary":"한두 문장 요약","items":{{"item1_playback":{{"pass":true,"evidence":"..","timestamps":[]}},"item2_duration":{{"pass":true,"observed_seconds":0,"evidence":".."}},"item3_subtitles":{{"pass":true,"evidence":".."}},"item4_voice":{{"pass":true,"evidence":".."}},"item5_first2s":{{"pass":true,"evidence":".."}},"item6_ending":{{"pass":true,"evidence":".."}},"item7_motion":{{"pass":true,"evidence":".."}},"item8_relevance":{{"pass":true,"evidence":".."}},"item9_visual_objects":{{"pass":true,"evidence":"..","timestamps":[]}},"item9b_scene_match":{{"pass":true,"evidence":"..","scenes":[{{"scene":1,"saw":"화면에 보인 것"}}]}},"item10_framing":{{"pass":true,"evidence":".."}},"item11_channel_tone":{{"pass":true,"evidence":".."}}}},"fatal_defects":[]}}
"""

COMMA_QM_BLOCK = (
    "\n[쉼표 2채널 전용 항목 — ⑫~⑰ · 위 [판정 규칙]의 ①~⑪ 에 더해 ⑫~⑰ 도 모두 pass 여야 overall=\"pass\" 이며, "
    "아래 키를 items 객체 안에 추가해 판정하세요]\n"
    "⑫ 첫 2초 생활 고충 훅: 첫 2초 안에 이 상품이 해결하는 구체적 생활 고충·불편(예 '욕실 선반 녹슬었나요?', '현관 악취 그대로인가요?')이 "
    "화면 자막과 첫 음성에 함께 나오는가? 가격·개수 문구만 있거나 막연한 칭찬('대박', '꿀템')이면 fail. "
    "상품 정보에 없는 고충·허위 체험담·과장은 fail. 첫 화면(자막·배지·head·pill) 어디에도 가격('원')이 보이면 fail. "
    "가격(원)과 개수(또는 규격 수치)는 ④ 장면(본문 후반)에 정확히 나오면 통과다. "
    "상품 정보와 다른 가격이면 fail.\n"
    "⑬ 딱 하나 아쉬운 점: ⚠️ '딱 하나 아쉬운 점' 구간이 1개 있고 단점을 딱 1개만 말하는가? 없거나 2개 이상이면 fail.\n"
    "⑭ 리뷰어 말투: '~끝'·'~금지'·'~아꼈어요'·'~마세요' 같은 리뷰어 화법인가? '~구성되어 있습니다'·'~입니다'·'~합니다' 같은 공식몰·홈쇼핑 안내체면 fail. "
    "BGM 이 보이스를 덮지 않고 무음 구간이 없는가.\n"
    "⑮ 구체 질문+구독: 마지막 2초에 대상 맞춤 구체 질문(예 '옷장에 뭐가 쌓였나요?')과 '구독과 좋아요'가 음성(화면 문구 있으면 가점)에 함께 있는가? "
    "'지금 바로 준비하세요' 같은 일반 문구면 fail.\n"
    "⑯ 풀블리드·세이프존 레이아웃: 상품 사진이 흰 카드·액자·좌우 여백 없이 화면 가로를 꽉 채우는 풀블리드(상품 전체 보임 — 확대 크롭이면 fail)이고, "
    "상단 앰버 배지 캡슐(Shorts 그리드 2:3 크롭에서 잘리지 않음) + 사진 위 head·구간 pill·CTA 칩 + 하단은 흰/크림 자막박스 없이 반투명 검정 그라데이션 음영 위 "
    "2줄 큰 자막(1줄 흰색/2줄 앰버·검정 외곽선, 한 줄 9자 안팎, 총 7~9큐) + 최하단 고정 푸터 1줄(채널명)인가? 이 틀이 아니면 fail.\n"
    "⑰ F6 구도·짜임새: ① 텅 빈 여백 25% 초과 금지(풀블리드 사진·블러 앰비언트 배경·그라데이션 음영은 빈 여백으로 세지 않음) "
    "② 같은 구간 오버레이 유형·같은 사진 2장면 연속 금지 ③ 정지 화면 없이 완만한 움직임(줌) ④ 상품 사진 위·아래 빈 흰 여백 금지 — 하나라도 어긋나면 fail.\n"
    "출력 JSON 의 items 안에 추가할 키: \"item12_first2s_pain_hook\":{{\"pass\":true,\"evidence\":\"..\"}}, "
    "\"item13_one_weakness\":{{\"pass\":true,\"evidence\":\"..\"}}, \"item14_reviewer_tone\":{{\"pass\":true,\"evidence\":\"..\"}}, "
    "\"item15_question_subscribe\":{{\"pass\":true,\"evidence\":\"..\"}}, \"item16_comma_layout\":{{\"pass\":true,\"evidence\":\"..\"}}, "
    "\"item17_f6_composition\":{{\"pass\":true,\"evidence\":\"..\"}}\n"
)

def channel_audit_template(key_or_name: str = "") -> str:
    """채널별 마크 QM 프롬프트 템플릿 — 공통 뼈대(①~⑧) + 채널 qm 아이템(⑨·⑨-b·⑩·⑪) + 꼬리."""
    cfg = CHANNEL_CONFIG.get(channel_key(key_or_name)) or {}
    items = (cfg.get("qm") or {}).get("items") or {}
    parts = [QM_SKELETON]
    for name, default in (("item9", QM_ITEM9), ("item9b", QM_ITEM9B),
                          ("item10", QM_ITEM10), ("item11", QM_ITEM11)):
        parts.append(str(items.get(name) or default) + "\n")
    notes = [str(x).strip() for x in ((cfg.get("qm") or {}).get("notes") or []) if str(x).strip()]
    if notes:
        parts.append("\n[채널 전용 판정 기준]\n" + "\n".join(notes) + "\n")
    # 2026-12-22: qm.forbidden(금기 목록)도 QM 프롬프트에 싣는다 — 비어 있으면 현행 프롬프트 그대로.
    forb = [str(x).strip() for x in ((cfg.get("qm") or {}).get("forbidden") or []) if str(x).strip()]
    if forb:
        parts.append("\n[채널 금기 — 하나라도 어기면 fail]\n" + "\n".join(forb) + "\n")
    parts.append(QM_TAIL)
    if channel_key(key_or_name) in COMMA_FORMAT_CHANNELS:
        parts.append(COMMA_QM_BLOCK)
    return "".join(parts)

MEETING_FIT_TEXT = fit_criteria_text()
# Add meeting/qm blocks to each channel config
for _k in CHANNEL_ORDER:
    CHANNEL_CONFIG[_k]["meeting"] = {
        "timeliness_required": True,
        "fit_criteria": MEETING_FIT_TEXT,
        "hard_rules": [
            "유효기간·마감(신청 기간·행사일·계절·시즌·뉴스 시점)이 지났거나, 지나간 유행·철지난 소재·이미 끝난 이벤트면 fail.",
            "시의성에 의문이 있으면 보수적으로 fail.",
        ],
    }
    CHANNEL_CONFIG[_k]["qm"] = {
        "items": {"item9": QM_ITEM9, "item9b": QM_ITEM9B, "item10": QM_ITEM10, "item11": QM_ITEM11},
        "forbidden": [],
    }

# 2026-12-20 모듈 3: 눈깜빡은 실사 사진 대신 Pillow 생성 착시 도표를 쓴다 — QM ⑨·⑨-b 문구를 생성 도표 기준으로 바꾼다.
CHANNEL_CONFIG["nyunkkambbak"]["qm"]["items"].update({
    "item9": "⑨ 생성 착시 도표: 1·2컷에 주제에 맞는 체감형 착시 도표(Pillow 로 생성한 도표)가 실제로 보이는가? 3컷은 결과 확인 화면(흰 화면+십자·회색 화면+십자·곧은 가로/세로선 확인·같은 회색 연결 띠·같은 크기 두 원·같은 길이 두 막대 등 템플릿별 결과 화면+십자)으로 정상이다. 1·2컷의 장면표 '생성기록(종류·수치·응시점·정답)'과 실제 화면의 도형·응시점이 맞아야 하며, 자막만 있고 도표가 보이지 않으면 **무조건 fail**이다.",
    "item9b": "⑨-b 장면별 대본↔화면 내용 일치: 1컷(훅 도표)→2컷(응시 도표·정중앙 응시점)→3컷(결과 확인 화면) 흐름이 대본과 맞는가? 장면 표의 '기대 이미지'와 '생성기록(종류·핵심 수치·정답)'이 실제 화면과 하나라도 어긋나면 **무조건 fail**. 1컷과 2컷은 같은 착시 도표의 다른 배율(훅 0.94배→응시 전체)로 보여 주는 정상 구성이며, 3컷은 결과 확인 화면으로 정상이다. 서로 다른 장면인데 똑같은 화면이 반복되면 fail.",
})
CHANNEL_CONFIG["nyunkkambbak"]["qm"]["notes"] = [
    "⑦(item7_motion) 움직임: 눈깜빡은 착시 응시 집중을 위해 모든 컷에 줌·팬 모션을 넣지 않는다 — 1컷·2컷·3컷 모두 완전히 고정된 정지 화면을 컷 전환으로만 이어 간다. 2컷 응시 구간(최소 15초)이 흔들리지 않는 정지는 의도된 연출이므로, 장면 전환(1컷→2컷→3컷)이 있고 컷 안의 도표·글자·응시점이 가만히 있으면 ⑦은 pass다. 반대로 1컷·2컷·3컷 중 어느 컷이든 도표·글자·응시점이 확대·이동·흔들리면(같은 컷 안에서 화면이 달라지면) 착시가 깨지므로 ⑦은 fail이다.",
    "④ 음성: 2컷 응시 구간(최소 15초)에서 낭독이 끝난 뒤 배경음악만 흐르는 정적 구간은 시선 고정을 위한 의도된 연출이므로 무음·깨짐으로 fail 하지 않는다(1컷·3컷 낭독은 또렷해야 한다).",
    "② 길이: 25~30초가 정상이며 2컷은 최소 15초 고정이다.",
    "⑨-b: 3컷 결과 확인 화면(흰 화면·회색 화면·정렬 확인선·같은 회색 연결 띠·같은 크기 두 원·같은 길이 두 막대)은 정상 구성이다.",
    "⑨-b: 착시 도표 종류(chart_type) 교차 편 중복 금지 — 이번 편 생성기록의 종류가 이전 공개 이력의 착시 종류({recent_chart_types}) 중 하나와 같으면 이전 편과 같은 착시이므로 overall \"fail\"(무조건 반려)이다. 단 활성 15종을 전부 쓴 뒤에는 가장 오래 안 쓴 종류를 LRU로 다시 쓸 수 있고, 그 재사용 1종은 이 목록에서 빠진 채 전달되므로 정상이다.",
]
# 2026-12-22: 눈깜빡 착시 도표(chart_type) 교차 편 중복 금지 — 금기 목록
CHANNEL_CONFIG["nyunkkambbak"]["qm"]["forbidden"] = [
    "이전 편과 같은 착시 도표(chart_type) — 이전 공개 이력의 착시 종류({recent_chart_types}) 중 하나와 같은 종류이면 fail",
]
# 2026-12-22 LD-1: 등대지기·벡터 QM 보충 노트(문장·말투·이미지 배치·3트랙)
CHANNEL_CONFIG["lighthouse"]["qm"]["notes"] = [
    "④ 말투·구조: 다정한 해요체·짧은 단문이어야 한다('~입니다/~합니다' 공고문체·반말·과장 광고 톤은 fail). 한 화면 자막은 2줄 이하(한 줄 15~20자), 주변 안내 문구(\"주변 어르신께 알려 주세요\" 등)가 2~3회 나와야 한다.",
    "⑤ 첫 2초 안에 숫자가 화면과 음성에 있어야 하고, 마지막 2초에 질문과 구독 안내가 있어야 한다. 구체 수치(금액·기간·대상)가 있는지 확인하라.",
    "⑧ 경제 주제는 전문 금융·정책 용어 대신 시니어 눈높이의 쉬운 생활 단어로 풀어 썼는지 확인하라 — '환헤지'·'수탁자 책임활동'·'전략적자산배분' 같은 어려운 용어를 풀이 없이 제목·자막·카드 불릿·낭독(tts)에 그대로 썼으면 fail(예: 환헤지 → 환율 방어 · 제목·자막·불릿은 괄호 풀이 허용, 낭독은 쉬운 말로 바꾸거나 말로 풀어 쓰기). 의료 진단·치료 지시, 투자 추천은 fail.",
    "⑨ 이미지 구성: [앞: 인물 이미지] → [중간: 공식 이미지·자료] → [마지막: 인물 이미지] 구성을 기본 전제로 한다. 첫 컷과 마지막 컷에 50~70대 시니어 인물이 보이지 않으면 fail(단, 전국 공통 정책의 자체 Pillow 요약 카드는 중간 장면으로 인정).",
]
CHANNEL_CONFIG["vector"]["qm"]["notes"] = [
    "② 길이: 20~25초가 정상이며 35초를 초과하면 fail.",
    "④ 말투: 현장감 있는 동료 말투(짧고 직설, 공감 먼저). 뉴스 헤드라인 요약·딱딱한 보도체·상품 광고 톤은 fail.",
    "⑧ 주제 3트랙: A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈(배달 플랫폼 배민·배달의민족·쿠팡이츠·요기요·배달앱 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 + 라이더 안전·현장 수익 직결만) / C. 공감·썰 중 하나여야 한다. 배달·라이더와 직결되지 않는 일반 노동·제도 뉴스(예: 산재 처리 단축)면 fail. 채널 성장·구독자·유튜버 메타 주제는 fail.",
    "⑨ 이미지: 9:16 실사·한국 도시 거리·헬멧 쓴 라이더·한글 간판이어야 하며 그림체(일러스트·만화·3D)는 fail. 첫 컷(첫 이미지)에 인물(헬멧 쓴 라이더)이 없으면 fail.",
]

# 2026-12-22 SH-2: 쇼핑 2채널(쉼표의자리·쉼표 직구템) QM ⑩ — 상품 전체 보이기(pad_full) 기준 + 보충 노트
SHOP_PRODUCT_ITEM10 = ("⑩ 상품 구도(전체 보이기): 9:16 세로 화면에서 상품 전체가 잘리지 않고 한눈에 보여야 한다(좌우/상하 크롭 금지). "
                       "상품 일부가 프레임 밖으로 잘렸거나 확대 크롭돼 일부만 보이면 fail. "
                       "비율 유지 축소한 상품이 흐린 배경·여백 위 중앙에 온전히 보이면 정상이다(화면 상·하단의 배경 여백은 fail 사유가 아니다).")
# 2026-12-24 N11 — 뉴스 2채널 QM 보완: ⑤(벡터 숫자 없는 훅 허용) · ⑨(등대 자체 요약 카드 중간 장면 인정) · ⑨-b(등대 카드 장면 기대=카드(사실·출처))
CHANNEL_CONFIG["vector"]["qm"]["notes"].append(
    "⑤ 첫 2초 훅: 숫자가 없는 주제(공감·썰·뉴스)면 숫자 없는 훅도 허용한다(오탐 방지). 등대지기만 첫 2초 숫자 필수다.")
CHANNEL_CONFIG["lighthouse"]["qm"]["notes"].append(
    "⑤ 첫 2초 훅: 첫 2초 안에 숫자가 화면·음성에 반드시 있어야 한다(등대지기 필수 유지).")
CHANNEL_CONFIG["lighthouse"]["qm"]["items"]["item9"] = (
    "⑨ 사물·실사 이미지 / 자체 요약 카드: 장면마다 주제에 맞는 사물·실사 이미지(인물 실사 사진·공식 이미지) 또는 전국 공통 정책의 자체 Pillow 요약 카드가 실제로 보이는가? "
    "배경 그라데이션·단색 바탕에 자막만 있고 주제에 맞는 사물·실사·카드가 보이지 않는 장면이 하나라도 있으면 **무조건 fail**이다. "
    "4장면 고정 ① 인물 → ② 카드/공식 → ③ 인물 → ④ 인물 구성이며, 첫 컷·마지막 컷에 50~70대 시니어 인물이 보여야 한다"
    "(②의 자체 요약 카드는 중간 장면으로 인정 — 카드가 실사 사물이 아니라는 이유로 fail 하지 않는다).")
CHANNEL_CONFIG["lighthouse"]["qm"]["items"]["item9b"] = (
    QM_ITEM9B + " 뉴스 카드 장면(자체 Pillow 요약 카드)은 장면 표의 '기대: 카드(사실·출처)' 와 카드 불릿·출처가 실제 화면과 일치하면 통과다.")
# 2026-12-24 A안 — NEWS_VISUAL_MODE=card_only(기본)면 등대·벡터 QM 문구를 '뉴스 카드·인포그래픽' 기준으로 전환(인물 실사 필수 해제)
if news_visual_mode() == "card_only":
    CHANNEL_CONFIG["lighthouse"]["qm_tone"] = CHANNEL_CONFIG["lighthouse"]["qm_tone"].replace(
        "이미지 구성은 [앞: 인물 이미지] → [중간: 공식 이미지·자료] → [마지막: 인물 이미지]를 기본 전제로 한다.",
        "이미지 구성은 장면마다 자체 뉴스 카드(인포그래픽·출처 표기)로 구성한다.")
    CHANNEL_CONFIG["vector"]["qm_tone"] = CHANNEL_CONFIG["vector"]["qm_tone"].replace(
        "장면 이미지는 9:16 실사·한국 도시 거리·헬멧 쓴 라이더·한글 간판이며 첫 컷에 인물 이미지가 반드시 있고 그림체(일러스트·만화·3D)는 금지.",
        "장면 이미지는 자체 뉴스 카드(인포그래픽·출처 표기)로 구성하며, 카드 안 핵심 텍스트·수치·출처가 선명하고 읽기 쉬워야 한다.")
    # 2026-12-24 N3 — 등대 30~45초·첫 3초 손익 훅·숫자 ≤2(날짜·기간 제외)·실익·행동 1줄 기준으로 qm_tone 문구 정리
    CHANNEL_CONFIG["lighthouse"]["qm_tone"] = CHANNEL_CONFIG["lighthouse"]["qm_tone"].replace(
        "한 화면 2줄 이하(한 줄 15~20자), 주변 안내 문구 2~3회, 첫 2초 숫자 훅, 마지막 2초 질문·구독.",
        "한 화면 2줄 이하(한 줄 16자), 첫 3초 손익 훅(첫 장면에 핵심 숫자 1개), 영상 전체 서로 다른 숫자 최대 2개(날짜·기간 제외), ③ 실익·행동 1줄, 마지막 장면 질문·구독.")
    _QM9_CARD = (
        "⑨ 뉴스 카드·인포그래픽: 장면마다 주제에 맞는 뉴스 카드·인포그래픽(자체 Pillow 카드·공식 이미지) 또는 실사 사물 이미지가 실제로 보이는가? "
        "배경 그라데이션·단색 바탕에 자막만 있고 카드·사물 이미지가 보이지 않는 장면이 하나라도 있으면 **무조건 fail**이다. "
        "카드·인포그래픽 장면은 카드 안의 핵심 텍스트·수치·출처가 선명하고 읽기 쉬워야 한다(잘림·겹침·흐림·깨진 글자는 fail). "
        "인물 실사 사진은 요구하지 않는다")
    CHANNEL_CONFIG["lighthouse"]["qm"]["items"]["item9"] = _QM9_CARD + "(첫·마지막 컷에 시니어 인물이 없어도 fail 아님)."
    CHANNEL_CONFIG["vector"]["qm"]["items"]["item9"] = _QM9_CARD + "(첫 컷에 헬멧 쓴 라이더가 없어도 fail 아님)."
    CHANNEL_CONFIG["lighthouse"]["qm"]["notes"] = [
        n for n in CHANNEL_CONFIG["lighthouse"]["qm"]["notes"]
        if not str(n).startswith("⑨ 이미지 구성:")]
    CHANNEL_CONFIG["lighthouse"]["qm"]["notes"].append(
        "⑨ 이미지 구성(카드·인포그래픽 모드): 장면마다 자체 Pillow 뉴스 카드(사실·출처 인포그래픽) 또는 공식 이미지·실사 사물 이미지면 정상이다. "
        "첫·마지막 컷에 50~70대 시니어 인물 실사가 없어도 fail 하지 않는다. "
        "카드 장면도 하단에 낭독 자막 띠가 표시된다(카드 본문은 위, 낭독 자막 띠가 그 아래, 출처·푸터는 맨 아래 — 2026-12-30 LH). 카드는 근거 표·요약 박스 없이 라벨·핵심 숫자·설명으로 내용을 보여 주고, 낭독 자막 띠와 같은 문구를 카드 안에 다시 쓰지 않는다(같은 문구 2회 중복 금지).")
    CHANNEL_CONFIG["vector"]["qm"]["notes"] = [
        n for n in CHANNEL_CONFIG["vector"]["qm"]["notes"]
        if not str(n).startswith("⑨ 이미지:")]
    CHANNEL_CONFIG["vector"]["qm"]["notes"].append(
        "⑨ 이미지(카드·인포그래픽 모드): 장면마다 자체 Pillow 뉴스 카드(사실·출처 인포그래픽) 또는 공식 이미지·실사 사물 이미지면 정상이다. "
        "첫 컷에 인물(헬멧 쓴 라이더) 실사가 없어도 fail 하지 않는다. "
        "카드 장면도 하단에 흰 낭독 자막 박스가 표시된다(카드 본문·푸터는 위, 자막은 그 아래 — 2026-12-27 UD v8). 카드는 근거 표·핵심 숫자·요약 박스로 내용을 보여 준다.")
    # 2026-12-24 N3 — 뉴스 대본 계약 v5 QM 노트(등대: 3초 손익 훅·숫자 ≤2·실익·행동 1줄 / 벡터: 문제→대응 1줄·숫자 ≤2)
    CHANNEL_CONFIG["lighthouse"]["qm"]["notes"] = [
        ("④ 말투·구조: 다정한 해요체·짧은 단문이어야 한다('~입니다/~합니다' 공고문체·반말·과장 광고 톤은 fail). 한 화면 자막은 2줄 이하(한 줄 16자), 주변 안내 문구(\"주변 어르신께 알려 주세요\" 등)가 2~3회 나와야 한다."
         if str(n).startswith("④ 말투·구조:") else n)
        for n in CHANNEL_CONFIG["lighthouse"]["qm"]["notes"] if not str(n).startswith("⑤ 첫 2초 훅:")]
    CHANNEL_CONFIG["lighthouse"]["qm"]["notes"] += [
        "⑤ 첫 3초 훅(㉑): 첫 문장(첫 3초)이 통계·제목형('…가 79% 늘었습니다')이 아니라 시청자 상황·손익을 찌르는 1문장이어야 하고, 첫 장면에 핵심 숫자 1개가 화면·음성에 있어야 한다. 없으면 fail.",
        "⑤-2 숫자 상한(㉒): 영상 전체(title + 장면 text·tts + card_facts)에서 서로 다른 숫자 토큰 ≤2개. 날짜·기간 표현(YYYY-MM-DD · N년/YYYY년 · M월/M월 D일 · N일 · N개월/N주)과 한글 수사(한 푼·두 분), 카드 하단 출처 표기는 세지 않는다. 3개 이상이면 fail(코드 N6a 가 같은 규칙으로 먼저 거른다).",
        "⑥ 실익·행동 1줄(㉓): ③ 장면 자막(text)에 \"오늘 내가 뭘 확인하면 되나\" 실익·행동 1줄이 보여야 한다(예: \"주민센터 가서 오늘 신청하세요\"). 없으면 fail. ④ 장면은 질문·구독.",
        "② 길이: 30~45초가 정상이다(낭독 공백 제외 142~200자). 길이는 코드가 ffprobe 실측값으로 판정해 우선한다.",
    ]
    CHANNEL_CONFIG["vector"]["qm"]["notes"] = [
        n for n in CHANNEL_CONFIG["vector"]["qm"]["notes"] if not str(n).startswith("⑤ 첫 2초 훅:")]
    CHANNEL_CONFIG["vector"]["qm"]["notes"] += [
        "⑤ 첫 3초 훅(㉑): 기사 요약·헤드라인이 아니라 현장 불편·문제를 찌르는 1문장이어야 한다. 없으면 fail.",
        "⑤-2 숫자 상한(㉒): 영상 전체 서로 다른 숫자 토큰 ≤2개(날짜·기간 표현·한글 수사·출처 표기 제외 — 등대지기와 같은 목록). 3개 이상이면 fail.",
        "⑥ 실전 대응 1줄(㉓): 실전 대응·꿀팁 1줄이 자막(text)에 보여야 한다 — 3장면이면 ③(마지막 장면), 4장면이면 ③ text 첫 줄. 없으면 fail.",
    ]
for _shop_key in ("comma", "commafinds"):
    CHANNEL_CONFIG[_shop_key]["qm"]["items"]["item10"] = SHOP_PRODUCT_ITEM10
    CHANNEL_CONFIG[_shop_key]["qm"]["notes"] = [
        "⑩ 상품 사진은 pad_full(전체 보이기) 구성이다 — 상품이 좌우/상하로 잘리거나 일부만 확대돼 보이면 fail. 흐린 배경·여백 위에 상품 전체가 중앙에 온전히 보이면 정상.",
        "⑨ pad_full 상품 컷은 상·하단에 흐린 배경 여백이 생기지만 상품이 온전히 보이므로 '배경만 있는 장면'으로 fail 하지 않는다(상품이 실제로 보이는 장면만).",
        "⑧ 스펙·가격은 상품 정보와 일치해야 하며, 대본·자막·설명에 '확인 필요'·'AI에 의해 생성' 같은 빈칸·면책 문구가 나오면 fail.",
        "⑤ 첫 3초 안에 생활 고충 훅(화면·음성)이 있으면 통과한다 — 숫자가 없어도 통과(캐비넷 영상 훅 기준 · 가격·개수는 본문 후반 ④ 장면에 있으면 된다).",
    ]

# 2026-12-24 CN — 오늘의 한 장(가끔): 자체 Pillow 생활 카드뉴스 7장(QM ⑨·⑨-b·노트를 카드 기준으로 전환)
CARDNEWS_QM_ITEM9 = (
    "⑨ 생활 카드뉴스 카드: 장면마다 자체 Pillow 생활 카드(1080×1920 세로 화면 전체를 연한 아이보리 바탕으로 채우는 풀 카드 · 상단 연두 헤더 바에 쪽번호 n/7)가 실제로 보이는가? "
    "배경 그라데이션·단색 바탕에 자막만 있고 카드가 보이지 않는 장면이 하나라도 있으면 **무조건 fail**이다. "
    "카드 안 제목·본문·쪽번호(n/7)가 선명하고 읽기 쉬워야 한다(잘림·겹침·흐림·□ 깨진 글자는 fail). "
    "카드가 좌우로 잘려 일부만 보이거나 하단에 검은 여백이 남으면 fail.")
CHANNEL_CONFIG["gakkeum"]["qm"]["items"]["item9"] = CARDNEWS_QM_ITEM9
CHANNEL_CONFIG["gakkeum"]["qm"]["items"]["item9b"] = (
    QM_ITEM9B + " 생활 카드뉴스 카드 장면은 장면 표의 '기대'와 카드 제목·본문·쪽번호가 실제 화면과 일치하면 통과다.")
CHANNEL_CONFIG["gakkeum"]["qm"]["notes"] = [
    "② 길이: 20~27초가 정상이다(공백 제외 tts 92~124자).",
    "④ 음성: 카드 글을 그대로 읽지 않고 해설하는 낭독이 또렷하면 정상이다. 카드뉴스 장면은 카드 제목과 똑같은 하단 자막을 표시하지 않는다(2027-01-02 — 중복 자막 제거 · 씬 text·SRT는 유지).",
    "⑤ 첫 2초 훅: 표지 카드의 제목·부제로 훅을 걸면 숫자가 없어도 허용한다(단, 내용에 숫자가 있으면 첫 컷에 쓰는 것이 원칙).",
    "⑦ 움직임: 카드뉴스는 7장 카드를 바로바로 넘기는 구성이라 줌·전환이 없어도 정상이다(2027-01-02 — 0.0초부터 선명한 하드컷 전환 · 상단 진행 바 유지).",
    "⑨ 카드뉴스 카드 장면은 카드 안 텍스트만으로 안내한다(하단 자막 박스 없음 — 2027-01-02 · 씬 text·SRT는 유지).",
]

# 2026-12-26 NB(v1.1) — 3뉴스 채널 소재 경계 + 벡터 플랫폼 정책 변경 우려 1줄(대표님 지시)
CHANNEL_CONFIG["lighthouse"]["qm"]["notes"].append(
    "④-2 소재 경계: 크게 복지 — 40~70대 시니어 복지(연금·지원금·일자리·복지주택)·생활 경제·세금·공과금 전용이다. 단순 건강·운동·식단·다이어트 일반 기사(예: 식단·운동으로 당뇨 발병 위험 감소)면 fail.")
CHANNEL_CONFIG["vector"]["qm"]["notes"].append(
    "⑥-2 플랫폼 정책 변경 우려·대응 1줄: 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외) 뉴스면 "
    "① 현장 라이더 입장의 현실적 우려 1줄과 ② 대응·확인 포인트 1줄이 자막·낭독에 함께 보여야 한다. 하나라도 없거나, 출처 없이 '라이더들은 ~라고 우려한다'처럼 집단 발언으로 귀속하거나 사실이 아닌 단정·비방·명예훼손 표현이면 fail. 플랫폼 정책 변경 뉴스가 아니면 통과.")
CHANNEL_CONFIG["gakkeum"]["qm"]["notes"].append(
    "⑧ 소재 경계: 전국민 생활·제도·일반 시사·경제·건강 전용이다. 등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)·벡터 전용(배달 플랫폼·라이더) 소재면 fail. 산재 처리·식단·건강 같은 일반 이슈는 이 채널이다.")
# 2026-12-26 NB-9 — 등대·벡터 1인칭 화법 보강(대표님 지시 17:42·17:44)
CHANNEL_CONFIG["lighthouse"]["qm"]["notes"].append(
    "④-3 1인칭 기준: 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점이어야 한다. 제3자 기사 전달체·뉴스 요약체('정부가 ~를 발표했습니다' 등)로만 전하면 fail.")
CHANNEL_CONFIG["vector"]["qm"]["notes"].append(
    "⑥-3 1인칭 시점: 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')이어야 한다. 기사 요약·보도체로만 전하면 fail.")
