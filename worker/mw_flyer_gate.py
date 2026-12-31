# -*- coding: utf-8 -*-
"""mw_flyer_gate.py — 전단지 제휴 검증 게이트 G-01~G-13 (순수 함수 · 네트워크 0) — 2026-12-29 FG-3

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §4-2 · §4-3 · §4-4 · §4-5 · §5-3 · §5-5
계약: 이 모듈은 DB·HTTP·LLM 을 부르지 않는다(같은 입력 → 같은 출력). DB 사실(30일 중복·허브 slug 점유 등)은
      호출자가 `dup` 로 넘긴다 — 빠지면 G-08 은 fail-closed(`dup_facts_missing`) 로 막는다.

  G-01 필수값 · placeholder 0        G-08 중복 0 (30일 창·hub_slug·제목/링크)
  G-02 제휴사·도메인·문구 짝          G-09 금지어·표현
  G-03 소재(공식 호스트·영상 1순위)   G-10 대가성 고지 정본 A/B (위치별 원문 일치)
  G-04 리뷰(상품평) 인용 0            G-11 소재 원본성(해시·AI 0·로고 0·크롭 0)
  G-05 가격·할인율·as_of 신선도       G-12 본문 안전(≤500자·맨 끝 링크 1개=추적 링크·해시태그 ≤3·#광고·첫 줄 고지)
  G-06 유효기간(마감선 D-2)·상시 재검증 G-13 게시 직전 재게이트(row_hash 변경 → draft / 마감선·계절·재검증 재확인)
  G-07 계절(season_fit is True)

  2026-12-30 FL — 대표님 결정(`11:46 KST` "본문에 있어야 색깔도 파란색으로 되니 그걸로 진행")으로 전단지 Threads 본문 규칙 전환:
  본문 링크 0 → **첫 줄 대가성 고지 유지 + 본문 맨 끝 줄 제휴 링크 1개 직접 표시**(글당 링크 최대 1개 · 같은 링크 도배 0 ·
  첫 댓글 중복 링크 없음 · 첫 댓글 없음). G-12 는 `body_link_problem()` 로 그 규칙만 검사한다.
  GATE_VERSION FG-2(2026-12-30 FL).

  결과: report = {gate_version, policy_version, checked_at, row_hash, ok, blocked_reason, checks:{'G-01':{pass,reason},…}}

  정본 B(첫 댓글 고지)는 `mw_sns.ad_disclosure(disclosure_key)` 실물 값 그대로다 — 설계서 §4-3 표의 애드픽 정본 B
  표기('…수수료를 받습니다.')는 코드 실물('…수수료를 제공받습니다.')과 달라 코드 실물을 정본으로 쓴다
  (selfcheck_flyer_gate 가 DISCLOSURE_B == mw_sns.ad_disclosure 를 단언한다).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

KST = timezone(timedelta(hours=9))

GATE_VERSION = "FG-2"   # 2026-12-30 FL — 전단지 본문 맨 끝 제휴 링크 1개 직접 표시(G-12)
POLICY_VERSION = "affiliate-policy-20261229"

SEASONS = ("winter", "spring", "summer", "autumn")
SEASON_KR = {"winter": "겨울", "spring": "봄", "summer": "여름", "autumn": "가을"}
SEASON_OF_MONTH = {12: "winter", 1: "winter", 2: "winter",
                   3: "spring", 4: "spring", 5: "spring",
                   6: "summer", 7: "summer", 8: "summer",
                   9: "autumn", 10: "autumn", 11: "autumn"}
# 계절 사전(키워드 기반 · KST 월) — 입력자 판정 참고용. 게이트는 season_fit is True + 계절 태그 교집합만 본다.
SEASON_KEYWORDS = {
    "winter": ("온천", "스파", "워터파크", "실내 워터파크", "스키", "보드", "눈썰매", "눈꽃",
               "호캉스", "방한", "온열", "난방", "핫팩", "김서림"),
    "spring": ("벚꽃", "꽃놀이", "나들이", "캠핑", "피크닉"),
    "summer": ("물놀이", "워터파크", "풀장", "장마", "제습", "냉방", "휴가", "펜션"),
    "autumn": ("단풍", "캠핑", "추석", "여행", "수확"),
}

MIN_LEAD_DAYS = 2                 # 게시 마감선 D-2 — valid_until >= 오늘 + 2일
ONGOING_REVALIDATE_DAYS = 14      # 상시 상품 revalidate_at = as_of + 14일
PRICE_FRESH_DAYS = 1              # as_of 는 오늘-1일 이내
MAX_BODY_CHARS = 500              # Threads 본문 상한
MAX_HASHTAGS = 3                  # #광고 포함

# ---------------------------------------------------------------- 제휴사 매트릭스 (4개 전단지 제휴사 · 설계서 §4-3)
# hosts = source_url · official_media_url 허용 호스트(같은 도메인·그 하위 도메인까지).
# 2026-12-29 FP 실측: 트립닷컴 호텔 상세 갤러리 이미지는 *.tripcdn.com(ak-d·aw-d·dimg04 …) — 원본 URL 200·331,529B 로 실물 확인 → adpick hosts 에 tripcdn.com 추가.
#   (마이리얼트립·트래블로카 CDN 은 미실측 — gate 가 fail-closed 로 막는다. 첫 사용 전 실측해 hosts 에 넣는다.)
PARTNERS = {
    "coupang_travel": {
        "partner": "coupang_travel", "platform": "coupang_travel", "malls": ("",),
        "disclosure_key": "coupang", "tracking_domain": "link.coupang.com",
        "tracking_prefix": "https://link.coupang.com/a/",
        "label": "쿠팡트래블", "cta": "쿠팡트래블에서 보기",
        "disclosure_a": "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.",
        "disclosure_b": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.",
        "hosts": ("coupang.com", "coupangcdn.com"),
        "banned": ("땡처리", "재고 정리", "반값 세일", "창고 정리", "링크 눌러주세요",
                   "🚀 쿠팡 바로가기", "쿠팡 공식", "공식 채널"),
    },
    "adpick": {
        "partner": "adpick", "platform": "adpick", "malls": ("trip.com", "myrealtrip", "traveloka"),
        "disclosure_key": "adpick", "tracking_domain": "bitl.bz",
        "tracking_prefix": "https://bitl.bz/",
        "label": "애드픽", "cta": "제휴몰에서 보기",
        "disclosure_a": "애드픽 쇼핑메이트 활동의 일환으로 일정액의 수수료를 제공받습니다.",
        "disclosure_b": "※ 애드픽 쇼핑메이트 활동의 일환으로 일정액의 수수료를 제공받습니다.",
        "hosts": ("adpick.co.kr", "trip.com", "myrealtrip.com", "traveloka.com", "bitl.bz", "tripcdn.com"),
        "banned": ("보유 쿠폰 사용 가능", "보유쿠폰 사용 가능"),
    },
    "ohou": {
        "partner": "ohou", "platform": "ohou", "malls": ("",),
        "disclosure_key": "ohou", "tracking_domain": "ozip.me",
        "tracking_prefix": "https://ozip.me/",
        "label": "오늘의집", "cta": "오늘의집에서 보기",
        "disclosure_a": "이 포스팅은 오늘의집 큐레이터 활동의 일환으로, 구매시 이에 따른 일정액의 수수료를 제공받습니다.",
        "disclosure_b": "이 포스팅은 오늘의집 큐레이터 활동의 일환으로, 구매시 이에 따른 일정액의 수수료를 제공받습니다.",
        # 2026-12-31 OH1 실측: 오늘의집 공식 상품 페이지(store.ohou.se/goods/1158826) 상품 이미지·og:image = image.ohousecdn.com(200 image/jpeg)
        #   → ohou hosts 에 image.ohousecdn.com 1개만 추가(asset·prs 등 다른 ohousecdn 하위 호스트는 미허용 · fail-closed 유지).
        "hosts": ("ohou.se", "image.ohousecdn.com"),
        "banned": (),
    },
    "tenping": {
        "partner": "tenping", "platform": "tenping", "malls": ("",),
        "disclosure_key": "tenping", "tracking_domain": "poery.me",
        "tracking_prefix": "https://poery.me/",
        "label": "텐핑", "cta": "텐핑에서 보기",
        "disclosure_a": "이 포스팅은 텐핑 소문내기 활동의 일환으로, 광고주로부터 경제적 대가(수수료)를 제공받습니다.",
        "disclosure_b": "이 포스팅은 텐핑 소문내기 활동의 일환으로, 광고주로부터 경제적 대가(수수료)를 제공받습니다.",
        "hosts": ("tenping.kr", "poery.me"),
        "banned": (),
    },
}

# 전 위치 공통 금지 표현 (설계서 §4-3 · 정책 표 §3·§4)
COMMON_BANNED = ("보유 쿠폰 사용 가능", "보유쿠폰 사용 가능", "최저가 보장", "캐시백", "경품", "100% 당첨")

# 제휴사가 아닌 후보(일반 쿠팡 파트너스 상품·알리·테무·네이버 커넥트)는 이 시스템에 넣지 않는다 — 기존 상품 영상(product) 경로.
PLACEHOLDER_TOKENS = ("확인 필요", "확인필요", "todo", "tbd", "placeholder", "미정", "??", "xxx")

HUB_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,79}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Threads 본문 링크 0 — mw_meta_api.THREADS_BARE_DOMAIN_RE 와 같은 규칙(스킴 없는 맨 도메인 포함 · 2026-12-29 SG-1)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9@._/-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:com|net|org|kr|me|bz|ly|io|shop|html|app|xyz|info|top|site|online|store|pub|link|cc|tv|gl|to)"
    r"(?:[/?#][^\s]*)?", re.I)

# 리뷰(상품평) 인용 패턴 — 2026-12-29 공식 회신(쿠팡 트래블·애드픽): 상품평 사진·글 절대 금지. '상품평 440개' 같은 개수 표기는 허용.
_REVIEW_QUOTE_RE = re.compile(r"[\"“”„‟「」『』]")
_REVIEW_PATTERNS = (
    re.compile(r"(리뷰|후기|상품평|사용평|구매평)\s*(에\s*따르면|인용|발췌|코멘트|평가|글\s*인용)"),
    re.compile(r"(구매자|이용자|사용자|방문자)\s*(리뷰|후기|평)"),
    re.compile(r"리뷰\s*(사진|이미지|캡처)"),
    re.compile(r"후기\s*(사진|이미지|캡처)"),
)

GATE_CODES = tuple(f"G-{i:02d}" for i in range(1, 14))

# row_hash 재게이트 기준 — 이 값들이 바뀌면 ready → draft 로 되돌려 G-01~G-12 를 다시 돈다(설계서 §3-2 row_hash).
ROW_HASH_FIELDS = ("price", "orig_price", "discount_pct", "valid_from", "valid_until", "ongoing",
                   "revalidate_at", "tracking_url", "official_media_url", "official_media_type",
                   "as_of", "season_tags", "source_url")

STATUSES = ("draft", "ready", "queued", "posting", "posted", "partial", "expired", "blocked")
HUB_STATES = ("none", "assets_committed", "pending_card", "committed", "pending_remove", "removed")


# ---------------------------------------------------------------- 작은 도우미
def _today_kst(now: datetime | None = None) -> date:
    return (now or datetime.now(KST)).astimezone(KST).date()


def _as_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(KST).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, (list, tuple, dict)) and len(value) == 0)


def _has_placeholder(*values) -> bool:
    """빈 문자열·placeholder('확인 필요' 등) 검사 — 문자열·문자열 목록 모두 펼쳐 본다."""
    for value in values:
        items = value if isinstance(value, (list, tuple)) else [value]
        for item in items:
            text = str(item or "").strip().lower()
            if not text:
                continue
            for token in PLACEHOLDER_TOKENS:
                if token in text:
                    return True
    return False


def host_of(url) -> str:
    try:
        return (urlparse(str(url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def host_allowed(url, hosts) -> bool:
    """허용 호스트와 같거나 그 하위 도메인이면 통과 — 예: coupang.com → trip.coupang.com · image15.coupangcdn.com."""
    host = host_of(url)
    if not host:
        return False
    for allowed in hosts:
        allowed = str(allowed or "").lower().lstrip(".")
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def has_link(text) -> bool:
    """Threads 본문 링크 유무 — 스킴(http·www.) + 맨 도메인."""
    raw = str(text or "")
    return bool(re.search(r"https?://|www\.", raw, re.I) or _BARE_DOMAIN_RE.search(raw))


def body_link_tokens(text) -> list:
    """본문에서 링크 토큰(스킴 URL · 맨 도메인)을 모두 찾는다 — 2026-12-30 FL 전단지 본문 링크 규칙 판정용.
    http(s)://·www. 로 시작하는 URL 을 먼저 잡고, 그 안에 겹치는 맨 도메인은 다시 세지 않는다."""
    raw = str(text or "")
    spans = []
    for m in re.finditer(r"https?://[^\s]+|www\.[^\s]+", raw, re.I):
        spans.append((m.start(), m.end()))
    for m in _BARE_DOMAIN_RE.finditer(raw):
        if any(s <= m.start() < e for s, e in spans):
            continue
        spans.append((m.start(), m.end()))
    spans.sort()
    return [raw[s:e] for s, e in spans]


def body_link_problem(body, tracking_url) -> str:
    """2026-12-30 FL — 전단지 Threads 본문 링크 규칙: **본문 맨 끝 줄에 추적 링크 1개만**.
    반환 '' 통과 | 'body_link_missing' 링크 0개 | 'too_many_links' 링크 2개 이상(같은 링크 도배 포함) |
         'body_link_mismatch' 추적 링크가 아닌 다른 링크 | 'body_link_not_last' 맨 끝 줄이 링크가 아님."""
    tokens = body_link_tokens(body)
    if not tokens:
        return "body_link_missing"
    if len(tokens) > 1:
        return "too_many_links"
    url = str(tracking_url or "").strip()
    if not url or tokens[0] != url:
        return "body_link_mismatch"
    lines = [ln.strip() for ln in str(body or "").strip().splitlines() if ln.strip()]
    if not lines or lines[-1] != url:
        return "body_link_not_last"
    return ""


def review_quote_used(*texts) -> bool:
    """상품평(리뷰) 인용 흔적 — 따옴표 인용·'리뷰에 따르면'·'구매자 후기' 등."""
    for text in texts:
        s = str(text or "")
        if not s.strip():
            continue
        if _REVIEW_QUOTE_RE.search(s) or any(p.search(s) for p in _REVIEW_PATTERNS):
            return True
    return False


def season_of(day: date | None = None) -> str:
    return SEASON_OF_MONTH[(day or _today_kst()).month]


def partner_spec(partner_or_key):
    """제휴사 키(또는 disclosure_key) → 매트릭스 행."""
    key = str(partner_or_key or "").strip()
    if key in PARTNERS:
        return PARTNERS[key]
    for spec in PARTNERS.values():
        if spec["disclosure_key"] == key:
            return spec
    return None


def disclosure_a(partner_or_key) -> str:
    spec = partner_spec(partner_or_key)
    return spec["disclosure_a"] if spec else ""


def disclosure_b(partner_or_key) -> str:
    spec = partner_spec(partner_or_key)
    return spec["disclosure_b"] if spec else ""


def first_comment_text(tracking_url, partner_or_key) -> str:
    """첫 댓글 정본 — `👉 {추적 링크}` + 줄바꿈 + 정본 B + 줄바꿈 + `#광고` (mw_sns.first_comment_text 와 같은 형식)."""
    url = str(tracking_url or "").strip()
    spec = partner_spec(partner_or_key)
    if not url or not spec:
        return ""
    return "👉 " + url + "\n" + spec["disclosure_b"] + "\n#광고"


def row_hash(item: dict) -> str:
    """재게이트 기준 해시 — 가격·기간·링크·소재 URL·as_of·계절 태그·출처 URL (정렬 고정 JSON → sha256).
    2026-12-30 B3: 빈 문자열(''·공백)은 None 과 같게 정규화한다 — 입력 JSON(revalidate_at='')과 DB 행(null)
    정규화 차이가 적재 시점 row_hash 와 DB 행 기준 row_hash 를 다르게 만들던 불일치 수정."""
    d = {}
    for key in ROW_HASH_FIELDS:
        value = (item or {}).get(key)
        if key == "season_tags":
            value = sorted(str(x) for x in (value or [])) if not isinstance(value, str) else [value]
        elif isinstance(value, str):
            value = value.strip() or None
        elif value is not None and not isinstance(value, (int, float, bool)):
            value = str(value)
        d[key] = value
    raw = json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 게이트 본체
def evaluate(item: dict, *, today: date | None = None, dup: dict | None = None,
             draft: dict | None = None) -> dict:
    """G-01~G-12 검사 → report. 하나라도 실패면 ok=False(blocked_reason = 첫 실패 사유 코드)."""
    item = item if isinstance(item, dict) else {}
    today = today or _today_kst()
    draft = draft if isinstance(draft, dict) else None
    checks: dict[str, dict] = {}

    def put(code: str, errs) -> None:
        errs = [e for e in (errs or []) if e]
        checks[code] = {"pass": not errs, "reason": errs[0] if errs else "ok"}

    def text_of(value) -> str:
        if isinstance(value, (list, tuple)):
            return "\n".join(str(x) for x in value)
        return str(value or "")

    partner = str(item.get("partner") or "").strip()
    spec = PARTNERS.get(partner)

    # ---- G-01 필수값 · placeholder 0
    errs = []
    required = ("partner", "platform", "disclosure_key", "platform_label", "title", "as_of", "source_url",
                "official_media_url", "official_media_type", "media_source", "tracking_url", "tracking_domain",
                "hub_slug", "dedupe_key", "policy_version")
    missing = [k for k in required if _blank(item.get(k))]
    facts = item.get("body_facts")
    if not isinstance(facts, list) or not [str(x).strip() for x in facts if str(x).strip()]:
        missing.append("body_facts")
    if item.get("price") is None:
        missing.append("price")
    if item.get("ongoing") is True:
        if _blank(item.get("revalidate_at")):
            missing.append("revalidate_at")
    else:
        for k in ("valid_from", "valid_until"):
            if _blank(item.get(k)):
                missing.append(k)
    if missing:
        errs.append("missing:" + ",".join(missing))
    else:
        for key in ("title", "platform_label", "price_text", "orig_text", "off_text", "season_reason",
                    "summary", "body_facts", "source_url", "official_media_url", "tracking_url"):
            if _has_placeholder(item.get(key)):
                errs.append("placeholder:" + key)
                break
        if item.get("policy_version") != POLICY_VERSION:
            errs.append("policy_version_mismatch")
    put("G-01", errs)

    # ---- G-02 제휴사·도메인·문구 짝
    errs = []
    if spec is None:
        errs.append("partner_unknown:" + (partner or "empty"))
    else:
        if str(item.get("platform") or "") != spec["platform"]:
            errs.append("platform_mismatch")
        if str(item.get("mall") or "") not in spec["malls"]:
            errs.append("mall_mismatch")
        if str(item.get("disclosure_key") or "") != spec["disclosure_key"]:
            errs.append("disclosure_key_mismatch")
        tracking_url = str(item.get("tracking_url") or "").strip()
        if re.search(r"(bit\.ly|t\.co|goo\.gl|tinyurl\.com|is\.gd)/", tracking_url, re.I):
            errs.append("short_url_third_party")
        if str(item.get("tracking_domain") or "") != spec["tracking_domain"]:
            errs.append("tracking_domain_mismatch")
        elif host_of(tracking_url) != spec["tracking_domain"]:
            errs.append("tracking_domain_mismatch")
        elif not tracking_url.startswith(spec["tracking_prefix"]) or len(tracking_url) <= len(spec["tracking_prefix"]):
            errs.append("tracking_url_format")
        if re.search(r"\s", tracking_url):
            errs.append("tracking_url_format")
    put("G-02", errs)

    # ---- G-03 소재(공식 호스트 · 영상 1순위 → 공식 이미지 2순위 → 없으면 HARD FAIL)
    errs = []
    source_url = str(item.get("source_url") or "").strip()
    media_url = str(item.get("official_media_url") or "").strip()
    media_type = str(item.get("official_media_type") or "").strip()
    media_source = str(item.get("media_source") or "").strip()
    if not source_url or not media_url:
        errs.append("no_official_media")
    if "review" in media_source.lower() or "review" in media_url.lower():
        errs.append("review_media_forbidden")
    if spec is not None:
        if source_url and not host_allowed(source_url, spec["hosts"]):
            errs.append("media_host_not_allowed")
        if media_url and not host_allowed(media_url, spec["hosts"]):
            errs.append("media_host_not_allowed")
    if media_source not in ("official_detail_video", "official_detail_gallery"):
        errs.append("media_source_invalid")
    video_available = item.get("video_available")
    if not isinstance(video_available, bool) or _blank(item.get("video_checked_at")):
        errs.append("video_checked_missing")
    elif video_available is True:
        # 영상이 실재하면 1순위 = 영상 (이미지로 대체 금지)
        if media_type != "video" or media_source != "official_detail_video":
            errs.append("video_must_be_used")
    else:
        if media_type not in ("video", "image"):
            errs.append("media_type_invalid")
        elif media_type != "image" or media_source != "official_detail_gallery":
            errs.append("media_type_mismatch")
    put("G-03", errs)

    # ---- G-04 리뷰(상품평) 사진·글 0건
    errs = []
    if review_quote_used(item.get("title"), text_of(item.get("summary")), text_of(item.get("body_facts"))):
        errs.append("review_quote_used")
    put("G-04", errs)

    # ---- G-05 가격·할인율·as_of 신선도
    errs = []
    price = item.get("price")
    orig = item.get("orig_price")
    pct = item.get("discount_pct")
    as_of = _as_date(item.get("as_of"))
    price_text = str(item.get("price_text") or "")
    orig_text = str(item.get("orig_text") or "")
    off_text = str(item.get("off_text") or "")
    if not isinstance(price, (int, float)) or isinstance(price, bool) or price < 0:
        errs.append("price_invalid")
    elif price == 0:
        # 무료 사전등록 등: orig_price 0 허용 · 할인율 없음 · '무료' 표기 필수
        if orig not in (0, None):
            errs.append("free_orig_invalid")
        if pct not in (0, None):
            errs.append("discount_mismatch")
        if "무료" not in (price_text + off_text):
            errs.append("price_text_mismatch")
    else:
        if not isinstance(orig, (int, float)) or isinstance(orig, bool) or orig <= price:
            errs.append("orig_price_invalid")
        else:
            expect = round((1 - float(price) / float(orig)) * 100)
            if pct is None or isinstance(pct, bool) or abs(int(pct) - expect) > 1:
                errs.append("discount_mismatch")
            elif (str(int(pct)) + "%") not in off_text:
                errs.append("off_text_mismatch")
        if f"{int(price):,}" not in price_text:
            errs.append("price_text_mismatch")
        if orig_text and isinstance(orig, (int, float)) and f"{int(orig):,}" not in orig_text:
            errs.append("orig_text_mismatch")
    if as_of is None:
        errs.append("as_of_invalid")
    elif as_of > today:
        errs.append("future_as_of")
    elif (today - as_of).days > PRICE_FRESH_DAYS:
        errs.append("stale_as_of")
    put("G-05", errs)

    # ---- G-06 유효기간(마감선 D-2) · 상시 상품 재검증
    errs = []
    ongoing = item.get("ongoing")
    valid_from = _as_date(item.get("valid_from"))
    valid_until = _as_date(item.get("valid_until"))
    revalidate_at = _as_date(item.get("revalidate_at"))
    if not isinstance(ongoing, bool):
        errs.append("ongoing_invalid")
    elif ongoing is True:
        if valid_until is not None or revalidate_at is None:
            errs.append("validity_invalid")
        else:
            if as_of is not None and revalidate_at != as_of + timedelta(days=ONGOING_REVALIDATE_DAYS):
                errs.append("revalidate_at_mismatch")
            if revalidate_at < today:
                errs.append("revalidate_due")
    else:
        if valid_from is None or valid_until is None:
            errs.append("validity_invalid")
        elif valid_from > valid_until:
            errs.append("validity_invalid")
        elif valid_from > today:
            errs.append("not_started")       # 2026-12-31 DF — 시작일 전(valid_from > 오늘) 상품은 적재·배정·게시 금지
        elif valid_until < today:
            errs.append("already_expired")
        elif valid_until < today + timedelta(days=MIN_LEAD_DAYS):
            errs.append("too_soon")
    put("G-06", errs)

    # ---- G-07 계절 (season_fit 은 정확히 True · 계절 태그 교집합)
    errs = []
    season = SEASON_OF_MONTH[today.month]
    tags = item.get("season_tags")
    if isinstance(tags, str):
        tags = [tags]
    tags = [str(t) for t in (tags or [])]
    if not tags:
        errs.append("season_tags_empty")
    if any(t not in SEASONS for t in tags):
        errs.append("season_tag_invalid")
    season_fit = item.get("season_fit")
    if season_fit is not True:
        errs.append("season_fit: " + SEASON_KR[season] + " 부적합 (season_fit=" + repr(season_fit)[:20] + ")")
    elif season not in tags:
        errs.append("season_fit: " + SEASON_KR[season] + " 부적합")
    put("G-07", errs)

    # ---- G-08 중복 0 (DB 사실은 dup 로 받는다 — 없으면 fail-closed)
    errs = []
    slug = str(item.get("hub_slug") or "")
    if not HUB_SLUG_RE.match(slug):
        errs.append("hub_slug_format")
    need = ("dedupe_30d", "tracking_30d", "hub_slug_exists", "title_overlap", "link_overlap")
    if not isinstance(dup, dict) or any(k not in dup for k in need):
        errs.append("dup_facts_missing")
    else:
        if int(dup.get("dedupe_30d") or 0) > 0 or int(dup.get("tracking_30d") or 0) > 0:
            errs.append("duplicate:recent_30d")
        if dup.get("hub_slug_exists"):
            errs.append("duplicate:hub_slug")
        if dup.get("title_overlap"):
            errs.append("duplicate:title")
        if dup.get("link_overlap"):
            errs.append("duplicate:link")
    put("G-08", errs)

    # ---- G-09 금지어·표현 (제목·요약·사실·가격 표기·본문이 있으면 본문까지)
    errs = []
    haystacks = [str(item.get("title") or ""), text_of(item.get("summary")), text_of(item.get("body_facts")),
                 price_text, orig_text, off_text, str(item.get("season_reason") or "")]
    if draft:
        haystacks += [str(draft.get("body") or ""), str(draft.get("first_comment") or "")]
    banned = list(COMMON_BANNED) + list((spec or {}).get("banned") or ())
    for phrase in banned:
        if any(phrase in hay for hay in haystacks):
            errs.append("banned_phrase:" + phrase)
            break
    put("G-09", errs)

    # ---- G-10 대가성 고지 정본 A/B (위치별 원문 일치)
    errs = []
    if spec is None:
        errs.append("disclosure_key_unknown")
    else:
        if str(item.get("disclosure_key") or "") != spec["disclosure_key"]:
            errs.append("disclosure_key_mismatch")
        if draft:
            canon_a = spec["disclosure_a"]
            canon_b = spec["disclosure_b"]
            body = draft.get("body")
            if body not in (None, ""):
                body = str(body)
                lines = body.split("\n")
                if lines[0].strip() != canon_a:
                    errs.append("disclosure_text_mismatch")
                if any(line.strip() in ("AD", "[AD]", "ad", "#AD") for line in lines):
                    errs.append("disclosure_abbrev")
            # 2026-12-30 FL — 전단지 본문 링크 직접 표시 전환: 새 전단지는 첫 댓글이 없다(first_comment 빈 값 → 검사 생략).
            #   예전 방식으로 이미 게시된 글의 복구 경로(_retry_first_comments)를 위해 값이 있으면 기존 정본 B 검사는 유지한다.
            first_comment = draft.get("first_comment")
            if first_comment not in (None, ""):
                expected = "👉 " + str(item.get("tracking_url") or "").strip() + "\n" + canon_b + "\n#광고"
                if str(first_comment).strip() != expected:
                    errs.append("disclosure_text_mismatch")
            for key in ("hub_disclosure", "card_disclosure"):
                value = draft.get(key)
                if value not in (None, "") and str(value).strip() != canon_a:
                    errs.append("disclosure_text_mismatch")
    put("G-10", errs)

    # ---- G-11 소재 원본성 (해시 기록 · AI 0 · 로고 0 · 크롭/재편집 0)
    errs = []
    if not SHA256_RE.match(str(item.get("media_sha256") or "").lower()):
        errs.append("media_sha256_missing")
    if item.get("media_ai_generated") is True or item.get("ai_image") is True:
        errs.append("ai_image_forbidden")
    if item.get("logo_used") is True:
        errs.append("logo_forbidden")
    if item.get("media_cropped") is True or item.get("media_reencoded") is True:
        errs.append("media_reencoded")
    if str(item.get("media_origin") or "official") != "official":
        errs.append("media_not_official")
    if draft:
        if draft.get("card_ai_image") is True or draft.get("card_logo_used") is True or draft.get("card_cropped") is True:
            errs.append("media_reencoded")
    put("G-11", errs)

    # ---- G-12 본문 안전 (Threads 규칙 — 본문 초안이 있을 때 원문 그대로 검사)
    #   2026-12-30 FL — 본문 링크 0 → 본문 맨 끝 줄 제휴 링크 1개 직접 표시(글당 링크 최대 1개 · 첫 댓글 링크 없음).
    errs = []
    body = (draft or {}).get("body")
    if body in (None, ""):
        checks["G-12"] = {"pass": True, "reason": "draft_absent"}
    else:
        body = str(body)
        if len(body) > MAX_BODY_CHARS:
            errs.append("body_too_long")
        link_problem = body_link_problem(body, item.get("tracking_url"))
        if link_problem:
            errs.append(link_problem)
        tags_found = re.findall(r"#[^\s#]+", body)
        if len(tags_found) > MAX_HASHTAGS:
            errs.append("too_many_hashtags")
        if "#광고" not in tags_found:
            errs.append("missing_ad_hashtag")
        if spec is not None and body.split("\n")[0].strip() != spec["disclosure_a"]:
            errs.append("disclosure_text_mismatch")
        put("G-12", errs)

    ok = all(bool(checks[c]["pass"]) for c in GATE_CODES[:12])
    blocked_reason = ""
    if not ok:
        for code in GATE_CODES[:12]:
            if not checks.get(code, {}).get("pass", False):
                blocked_reason = checks.get(code, {}).get("reason") or code
                break
    return {
        "gate_version": GATE_VERSION,
        "policy_version": POLICY_VERSION,
        "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
        "row_hash": row_hash(item),
        "ok": ok,
        "blocked_reason": blocked_reason,
        "checks": checks,
    }


def run_gate(item: dict, *, today: date | None = None, dup: dict | None = None,
             draft: dict | None = None) -> dict:
    """G-01~G-12 전체 게이트 — evaluate() 의 별칭(호출부 가독성 · 설계서 표기)."""
    return evaluate(item, today=today, dup=dup, draft=draft)


def db_dup_facts(dedupe_30d=0, tracking_30d=0, hub_slug_exists=False,
                 title_overlap=False, link_overlap=False) -> dict:
    """dup 인자 표준 모양 — store.find_dup_facts() 가 만드는 값과 같은 키."""
    return {"dedupe_30d": int(dedupe_30d), "tracking_30d": int(tracking_30d),
            "hub_slug_exists": bool(hub_slug_exists), "title_overlap": bool(title_overlap),
            "link_overlap": bool(link_overlap)}


def regate(item: dict, *, stored_row_hash: str, today: date | None = None, dup: dict | None = None,
           draft: dict | None = None) -> dict:
    """G-13 게시 직전 재게이트.
    - row_hash 가 바뀌었으면 게시하지 않고 draft 로 되돌려 G-01~G-12 재실행(action='draft', code='row_hash_changed').
    - 저장 해시(stored_row_hash)가 비어 있으면 fail-closed(action='draft', code='row_hash_missing') — 호출자는 DB 의 row_hash 를 넘긴다.
    - G-05(as_of)·G-06(마감선 D-2 · ongoing revalidate_due)·G-07(계절) 을 오늘 날짜로 다시 본다 — 실패면 blocked.
    반환: {ok, code, action: pass|draft|blocked, row_hash, report}"""
    today = today or _today_kst()
    current = row_hash(item)
    if not stored_row_hash:
        # 저장 해시가 비어 있으면 비교할 기준이 없다 — 게시하지 않고 draft 로(호출자는 save_gate 가 저장한 row_hash 를 넘긴다)
        return {"ok": False, "code": "row_hash_missing", "action": "draft", "row_hash": current, "report": None}
    if current != stored_row_hash:
        return {"ok": False, "code": "row_hash_changed", "action": "draft", "row_hash": current, "report": None}
    # 상시 상품 재검증 기한이 지났으면 다른 사유보다 먼저 revalidate_due 로 막는다(허브 카드는 유지 · 게시하지 않음)
    if item.get("ongoing") is True:
        revalidate_at = _as_date(item.get("revalidate_at"))
        if revalidate_at is not None and revalidate_at < today:
            return {"ok": False, "code": "revalidate_due", "action": "blocked", "row_hash": current, "report": None}
    report = run_gate(item, today=today, dup=dup, draft=draft)
    if not report["ok"]:
        return {"ok": False, "code": report["blocked_reason"] or "blocked", "action": "blocked",
                "row_hash": current, "report": report}
    return {"ok": True, "code": "", "action": "pass", "row_hash": current, "report": report}
