# -*- coding: utf-8 -*-
"""mw_news_handoff.py — 비쇼핑 뉴스 3채널(등대지기·벡터 라이더 랩·오늘의 한 장): 뮤즈 결과 JSON 파싱·검증·보정.

2026-12-24 N3 — 뉴스 대본 계약 v5(협의안 v1.3 + 오늘의 한 장 카드뉴스 분기):
 · version 5 · 등대 낭독 공백 제외 142~200자(30~45초) · 벡터 낭독 공백 제외 108~124자(20~25초) · card_facts = 장면 수(등대 4 · 벡터 3~4) · 카드 불릿 교차 중복 0
 · 영상 전체 서로 다른 숫자 토큰 ≤2(날짜·기간 표현 5종 제외 · 등대·벡터 공통) · official 장면 image_url 자동 채움
 · gakkeum(오늘의 한 장) = 7장 카드뉴스 JSON 계약(_validate_cardnews · CN-6 _cardnews_validate 와 같은 기준)
 · gakkeum 제작 슬롯 detail 은 muse_prepared 대신 cardnews_prepared · news_issue=False
2026-12-24 N6a 신규 — 협의안 v6.2 §3-3 결과 JSON 스키마 기준.
 - 구조 보정은 이 함수 안에서 한 번에 끝낸다(재호출 없음). 실패면 skip — compose_script 폴백 없음.

연결: mw_moa_trigger(뉴스 회수) → parse_result / validate_and_fix → slot 등록(N6b)
"""
from __future__ import annotations

import json
import re

from mw_channel_config import lh_news_format, news_visual_mode

MARKER = "[MUSE_NEWS]"
TEMPLATE_VERSION = 5

NEWS_CHANNELS = ("lighthouse", "vector", "gakkeum")
NEWS_CHANNEL_NAMES = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩", "gakkeum": "오늘의 한 장"}

LIGHTHOUSE_SHOTS = ("person", "card", "person", "person")   # 4장면 고정 ①인물 → ②카드/공식 → ③인물 → ④인물
SHOT_KINDS = ("person", "official", "card")
LH_TEXT_MAX_LINE = 16
VT_TEXT_MAX_LINE = 18
LH_TTS_MIN = 142          # 공백 제외 — 30~45초(4.75자/초 · --pad 0.35×4장면 1.4초 반영)
LH_TTS_MAX = 200
VT_TTS_MIN = 108          # 공백 제외 — 20~25초(실측 5.4자/초 · ko-KR-InJoonNeural +12% · --pad 0.35×3~4장면 1.05~1.4초 반영)
VT_TTS_MAX = 124
TITLE_MAX = 40
CARD_FACTS_MAX = 4
CARD_FACT_MAX_LEN = 28
NUMBER_TOKEN_MAX = 2      # 영상 전체 서로 다른 숫자 토큰 상한 — 날짜·기간 표현 제외

# 숫자 상한에서 빼는 날짜·기간 표현 — 긴 패턴부터 지운다(짧은 N일·N년이 먼저 먹지 않게).
_DATE_PERIOD_RES = (
    re.compile(r"\d{4}-\d{1,2}-\d{1,2}"),        # 2026-12-23
    re.compile(r"\d{1,2}\s*월\s*\d{1,2}\s*일"),   # 12월 31일
    re.compile(r"\d+\s*개월"),                   # 3개월
    re.compile(r"\d+\s*주"),                     # 2주
    re.compile(r"\d+\s*년"),                     # 2026년 · 10년
    re.compile(r"\d{1,2}\s*월"),                 # 1월
    re.compile(r"\d+\s*일"),                     # 3일
)

# 오늘의 한 장(gakkeum) 카드뉴스 7장 JSON 계약 — CN-6 _cardnews_validate 와 같은 기준
GAKKEUM_CARDNEWS_TOTAL = 7
GAKKEUM_TTS_MIN, GAKKEUM_TTS_MAX = 92, 124   # 공백 제외 글자 수
GAKKEUM_BANNED_WORDS = ("무료", "0원")
GAKKEUM_COVER_TITLE_MAX = 18
GAKKEUM_SUB_MAX = 26
GAKKEUM_HEAD_MAX = 16
GAKKEUM_LINE_MAX = 20
GAKKEUM_CTA_MAX = 20

_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)

# 2026-12-26 NB(v1.2) — 벡터 플랫폼 정책 변경 뉴스: 현장 라이더 우려 1줄(rider_concern) + 대응·확인 포인트 1줄(action_point) 필수
#   지시문(NB-4)·QM ㉓(NB-6)과 같은 정의 — 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의
#   정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외)
VT_PLATFORM_WORDS = ("배민", "배달의민족", "쿠팡이츠", "요기요", "배달앱", "배달 앱", "배달 플랫폼", "플랫폼 라이더", "배달 라이더", "라이더")
VT_POLICY_WORDS = ("정책", "수수료", "배차", "약관", "단가", "요금", "변경", "개편", "인상", "인하", "조정", "적용", "도입",
                   "정산", "등급", "보험", "의무화", "신설", "확대", "축소", "제한", "강화", "폐지", "바뀐다")
VT_RIDER_WORDS = ("수수료", "배차", "약관", "단가", "정산", "등급", "보험", "의무화", "라이더")
VT_POLICY_EXCLUDE_WORDS = ("소비자", "주가", "음식값", "음식 가격", "배달 음식", "실적")
VT_CONCERN_FIELD_MAX = 60


def is_vector_platform_policy(topic) -> bool:
    """벡터 플랫폼 정책 변경 뉴스인가 — 플랫폼·라이더 단어 + 정책 변경 단어.
    2026-12-26 NB v1.2 — 제외어(소비자·주가·음식값·실적)는 라이더 직결 정책어(VT_RIDER_WORDS)가 없을 때만 적용
    (예: '배민 라이더 수수료 변경, 소비자 부담 논란' 은 정책 뉴스 / '배달앱 소비자 요금 변경' 은 아님)."""
    t = str(topic or "")
    if not any(w in t for w in VT_PLATFORM_WORDS):
        return False
    if not any(w in t for w in VT_POLICY_WORDS):
        return False
    if not any(w in t for w in VT_RIDER_WORDS) and any(w in t for w in VT_POLICY_EXCLUDE_WORDS):
        return False
    return True


def handoff_from_desc(desc) -> dict:
    """[MUSE_NEWS] 태스크 description → 인계 JSON dict (실패 시 {})."""
    text = str(desc or "")
    pos = text.find(MARKER)
    if pos < 0:
        return {}
    rest = text[pos + len(MARKER):]
    start = rest.find("{")
    if start < 0:
        return {}
    try:
        obj, _ = json.JSONDecoder().raw_decode(rest[start:])
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def parse_result(markdown):
    """결과 페이지 마크다운 → ```json 코드블록의 JSON dict. 없으면 None."""
    text = str(markdown or "")
    m = _JSON_BLOCK_RE.search(text)
    raw = m.group(1) if m else ""
    if not raw:
        start, end = text.find("{"), text.rfind("}")
        raw = text[start:end + 1] if 0 <= start < end else ""
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def num_tokens(text) -> list:
    """숫자 토큰 목록 — 쉼표 제거·소수점 끝 0 정리. ('34만 원'→'34', '1,200원'→'1200')"""
    out = []
    for m in _NUM_TOKEN_RE.finditer(str(text or "")):
        tok = m.group(0).replace(",", "").strip(".")
        if "." in tok:
            tok = tok.rstrip("0").rstrip(".")
        if tok:
            out.append(tok)
    return out


def _strip_date_period(text) -> str:
    """숫자 상한 계산 전 날짜·기간 표현 제거 — 긴 패턴부터(YYYY-MM-DD·M월 D일·N개월·N주·N년·M월·N일)."""
    s = str(text or "")
    for rx in _DATE_PERIOD_RES:
        s = rx.sub(" ", s)
    return s


def capped_number_tokens(text) -> list:
    """숫자 상한(≤2)용 토큰 — 날짜·기간 표현을 뺀 뒤 num_tokens() · 한글 수사는 원래 digit 이 아니다."""
    return num_tokens(_strip_date_period(text))


def _norm_bullet(text) -> str:
    """카드 불릿 교차 중복 비교용 정규화(공백 접기)."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _validate_cardnews(payload, h):
    """오늘의 한 장(gakkeum) 결과 JSON — 7장 카드뉴스 계약(CN-6 _cardnews_validate 와 같은 기준).

    필수: cover(제목 ≤18자·부제 ≤26자) · cards 4(제목 ≤16자·줄 정확히 2줄·줄당 ≤20자) · summary 3(≤20자)
          · cta_sns.line('구독' 정확히 1개·'저장' 0개·≤20자) · tts 7줄(공백 제외 92~124자, 마지막 줄 질문+구독)
          · sources 1개 이상(name·date 둘 다 필수)
          · 금지어(무료·0원) 없음. 통과하면 version 을 TEMPLATE_VERSION 으로 맞춘다.
    """
    cn = payload if isinstance(payload, dict) else {}
    cover = cn.get("cover") if isinstance(cn.get("cover"), dict) else {}
    cards = cn.get("cards") if isinstance(cn.get("cards"), list) else []
    summary = cn.get("summary") if isinstance(cn.get("summary"), list) else []
    cta = cn.get("cta_sns") if isinstance(cn.get("cta_sns"), dict) else {}
    tts = cn.get("tts") if isinstance(cn.get("tts"), list) else []
    sources = [x for x in (cn.get("sources") or []) if isinstance(x, dict) and str(x.get("name") or "").strip() and str(x.get("date") or "").strip()]
    cover_t = str(cover.get("title") or "").strip()
    cover_sub = str(cover.get("sub") or "").strip()
    if not cover_t or len(cover_t) > GAKKEUM_COVER_TITLE_MAX or not cover_sub or len(cover_sub) > GAKKEUM_SUB_MAX:
        return ("skip", f"invalid_result: 카드뉴스 표지(제목 1~{GAKKEUM_COVER_TITLE_MAX}자·부제 1~{GAKKEUM_SUB_MAX}자) 없음")
    if len(cards) != 4 or len(summary) != 3 or len(tts) != GAKKEUM_CARDNEWS_TOTAL or not sources:
        return ("skip", f"invalid_result: 카드뉴스 7장 계약(cards 4·summary 3·tts 7·sources name·date) — "
                        f"cards {len(cards)}·summary {len(summary)}·tts {len(tts)}·sources {len(sources)}")
    for i, c in enumerate(cards):
        c = c if isinstance(c, dict) else {}
        head = str(c.get("head") or "").strip()
        lines = [str(x).strip() for x in (c.get("lines") or []) if str(x).strip()]
        if not head or len(head) > GAKKEUM_HEAD_MAX or len(lines) != 2 or any(len(x) > GAKKEUM_LINE_MAX for x in lines):
            return ("skip", f"invalid_result: 카드뉴스 본문 {i + 1}번(head ≤{GAKKEUM_HEAD_MAX}자·불릿 정확히 2줄 ≤{GAKKEUM_LINE_MAX}자)")
    for i, x in enumerate(summary):
        if not str(x or "").strip() or len(str(x).strip()) > GAKKEUM_LINE_MAX:
            return ("skip", f"invalid_result: 카드뉴스 요약 {i + 1}번(≤{GAKKEUM_LINE_MAX}자)")
    cta_line = str(cta.get("line") or "").strip()
    if cta_line.count("구독") != 1 or "저장" in cta_line:
        return ("skip", "invalid_result: 카드뉴스 마무리(cta_sns.line)는 '구독' 정확히 1개·'저장' 0개여야 합니다")
    if len(cta_line) > GAKKEUM_CTA_MAX:
        return ("skip", f"invalid_result: 카드뉴스 마무리(cta_sns.line) {GAKKEUM_CTA_MAX}자 초과")
    if not all(str(x or "").strip() for x in tts):
        return ("skip", "invalid_result: 카드뉴스 tts 7줄 중 빈 줄")
    total = sum(len(re.sub(r"\s+", "", str(x or ""))) for x in tts)
    if not (GAKKEUM_TTS_MIN <= total <= GAKKEUM_TTS_MAX):
        return ("skip", f"invalid_result: 카드뉴스 tts {total}자({GAKKEUM_TTS_MIN}~{GAKKEUM_TTS_MAX} 밖)")
    tail = str(tts[-1] or "")
    if "구독" not in tail or not any(m in tail for m in ("?", "요?", "까?", "나요", "세요")):
        return ("skip", "invalid_result: 카드뉴스 마지막 tts 질문·구독 없음")
    blob = json.dumps({"cover": cover, "cards": cards, "summary": summary, "cta_sns": cta, "tts": tts,
                       "caption": cn.get("caption"), "title": cn.get("title")}, ensure_ascii=False)
    bad = [w for w in GAKKEUM_BANNED_WORDS
           if (re.search(r"(?<![\d.,])0\s*원", blob) if w == "0원" else w in blob)]   # 0원은 단독 표현만 — "150원" 금액 오탐 방지
    if bad:
        return ("skip", "invalid_result: 카드뉴스 금지어 " + ",".join(bad))
    payload["version"] = TEMPLATE_VERSION
    return ("ok", payload)


def _allowed_tokens(handoff: dict) -> set:
    """facts ∪ source 에서 뽑은 허용 숫자 토큰 집합."""
    h = handoff if isinstance(handoff, dict) else {}
    blob = " ".join([str(x) for x in (h.get("facts") or [])])
    src = h.get("source") if isinstance(h.get("source"), dict) else {}
    blob += " " + " ".join(str(src.get(k) or "") for k in ("name", "date", "time", "url", "official_url"))
    blob += " " + str(h.get("topic") or "")
    return set(num_tokens(blob))


def _tts_len(tts: str, channel: str) -> int:
    s = str(tts or "")
    if channel in ("lighthouse", "vector"):
        return len(re.sub(r"\s", "", s))
    return len(s)


def _text_lines(text) -> list:
    return [ln for ln in str(text or "").split("\n")]


def _reuse_index(scene, pos: int) -> int:
    """reuse_of 값 정리 → 0(새 이미지) 또는 1부터의 앞 person 장면 번호."""
    try:
        n = int(scene.get("reuse_of") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if 0 < n < pos else 0


def validate_and_fix(payload, conf, task_row=None, handoff=None):
    """뮤즈 결과 JSON 검증·구조 보정. 반환 ("ok", payload) 또는 ("skip", "사유")."""
    if not isinstance(payload, dict):
        return ("skip", "invalid_result: payload 아님")
    h = handoff if isinstance(handoff, dict) and handoff else {}
    if not h and isinstance(task_row, dict):
        h = handoff_from_desc(task_row.get("description"))
    channel = str(payload.get("channel") or h.get("channel") or "").strip()
    conf_key = str((conf or {}).get("key") or "").strip() if isinstance(conf, dict) else ""
    if conf_key and channel and conf_key != channel:
        return ("skip", f"invalid_result: channel 불일치({channel} ≠ {conf_key})")
    channel = channel or conf_key
    if channel not in NEWS_CHANNELS:
        return ("skip", f"invalid_result: 지원하지 않는 채널({channel})")

    # ① 식별자 대조 — 다른 인계의 답이면 skip
    for key in ("task_id", "slot_key", "run_date"):
        want = str(h.get(key) or "").strip()
        got = str(payload.get(key) or "").strip()
        if want and got != want:
            return ("skip", f"invalid_result: {key} 불일치({got[:40]} ≠ {want[:40]})")

    # ② 거절 — 같은 회차 skipped 마감(폴백 없음·차순위 재인계 없음)
    status = str(payload.get("status") or "ok").strip().lower()
    if status == "reject":
        return ("skip", "muse_reject: " + str(payload.get("reject_reason") or "")[:160])
    if status not in ("", "ok"):
        return ("skip", f"invalid_result: status={status[:40]}")

    # ③ 주제 고정 대조(교체 금지)
    want_topic = str(h.get("topic") or "").strip()
    got_topic = str(payload.get("topic") or "").strip()
    if want_topic and got_topic and got_topic != want_topic:
        return ("skip", "invalid_result: topic 교체 금지 위반")

    if channel == "gakkeum":
        # 2026-12-24 N3 — 오늘의 한 장(gakkeum): 7장 카드뉴스 JSON 계약(장면 스키마 아님)
        return _validate_cardnews(payload, h)

    scenes = payload.get("scenes")
    if not isinstance(scenes, list) or not (3 <= len(scenes) <= 5):
        return ("skip", f"invalid_result: 장면 수 {0 if not isinstance(scenes, list) else len(scenes)}(3~5)")
    scenes = [s for s in scenes if isinstance(s, dict)]
    if len(scenes) != len(payload.get("scenes") or []):
        return ("skip", "invalid_result: 장면 형식")
    for i, sc in enumerate(scenes):
        if not str(sc.get("text") or "").strip() or not str(sc.get("tts") or "").strip():
            return ("skip", f"invalid_result: {i + 1}번 장면 text·tts 없음")
        shot = str(sc.get("shot") or "").strip()
        if shot not in SHOT_KINDS:
            return ("skip", f"invalid_result: {i + 1}번 장면 shot={shot!r}")

    # ④ 구조 보정 — pool_tag 비움 · shot 패턴/track · official→card · reuse_of
    src = h.get("source") if isinstance(h.get("source"), dict) else {}
    official_img = str(src.get("official_image_url") or "").strip()
    card_facts = payload.get("card_facts")
    if not isinstance(card_facts, list):
        card_facts = []
    card_facts = [str(x).strip() for x in card_facts if str(x).strip()]

    mode = news_visual_mode()
    _lh_v4 = (channel == "lighthouse" and lh_news_format() == "v4")   # 2027-01-02 LH v4 파일럿
    if mode == "card_only" and not _lh_v4:
        # 2026-12-24 A안 — 카드·인포그래픽 모드: 인물 실사(person) 금지 → 전 장면 card 로 정리.
        #   official 은 인계 source.official_image_url + 장면 image_url 이 둘 다 있을 때만 유지, 아니면 card.
        for sc in scenes:
            shot = str(sc.get("shot") or "")
            if shot == "official" and official_img:
                if not str(sc.get("image_url") or "").strip():
                    sc["image_url"] = official_img      # 2026-12-24 N3(C2) — official 장면 image_url 은 서버가 인계 값으로 채운다
                continue
            sc["shot"] = "card"
        if channel == "lighthouse" and len(scenes) != 4:
            return ("skip", f"invalid_result: 등대 장면은 4장면 고정({len(scenes)})")
        if channel == "vector" and len(scenes) > 4:
            return ("skip", f"invalid_result: 벡터 장면은 3~4({len(scenes)})")
        if not card_facts:
            return ("skip", "invalid_result: card_facts 없음(카드 모드 필수)")
        if len(card_facts) > CARD_FACTS_MAX or any(len(x) > CARD_FACT_MAX_LEN for x in card_facts):
            return ("skip", f"invalid_result: card_facts 초과({len(card_facts)}줄·28자 상한)")
        if len(card_facts) != len(scenes):
            return ("skip", f"invalid_result: card_facts 개수({len(card_facts)}) ≠ 장면 수({len(scenes)})")
        payload["card_facts"] = card_facts
        if channel == "vector":
            track = str(payload.get("track") or "").strip().upper()
            if track not in ("A", "B", "C"):
                return ("skip", f"invalid_result: 벡터 track={payload.get('track')!r}(A/B/C)")
            payload["track"] = track
        for sc in scenes:
            sc["pool_tag"] = ""
            sc["reuse_of"] = 0
    else:
        if channel == "lighthouse":
            if len(scenes) != 4:
                return ("skip", f"invalid_result: 등대 장면은 4장면 고정({len(scenes)})")
            if _lh_v4:
                # 2027-01-02 LH v4 — 1컷 공고문 실물(official · 실물 있을 때만) / 2~4컷 인물(person) · 카드 장면 없음
                for sc in scenes:
                    sc["shot"] = "person"
                if official_img or str(scenes[0].get("image_url") or "").strip():
                    scenes[0]["shot"] = "official"
                    if not str(scenes[0].get("image_url") or "").strip():
                        scenes[0]["image_url"] = official_img
                payload["card_facts"] = card_facts
            else:
                # ①person → ②card/official → ③person → ④person (첫·마지막 person 강제 보정)
                if str(scenes[0].get("shot") or "") != "person":
                    scenes[0]["shot"] = "person"
                if str(scenes[1].get("shot") or "") not in ("card", "official"):
                    scenes[1]["shot"] = "card"
                for idx in (2, 3):
                    if str(scenes[idx].get("shot") or "") != "person":
                        scenes[idx]["shot"] = "person"
                if not any(str(s.get("shot")) == "card" for s in scenes):
                    if any(str(s.get("shot")) == "official" for s in scenes):
                        pass
                    else:
                        return ("skip", "invalid_result: 등대 카드 장면 없음")
                if not card_facts:
                    return ("skip", "invalid_result: 등대 card_facts 없음")
                if len(card_facts) > CARD_FACTS_MAX or any(len(x) > CARD_FACT_MAX_LEN for x in card_facts):
                    return ("skip", f"invalid_result: card_facts 초과({len(card_facts)}줄·28자 상한)")
                payload["card_facts"] = card_facts
        else:
            if len(scenes) > 4:
                return ("skip", f"invalid_result: 벡터 장면은 3~4({len(scenes)})")
            # 첫 장면 shot=person 강제
            if str(scenes[0].get("shot") or "") != "person":
                scenes[0]["shot"] = "person"
            track = str(payload.get("track") or "").strip().upper()
            if track not in ("A", "B", "C"):
                return ("skip", f"invalid_result: 벡터 track={payload.get('track')!r}(A/B/C)")
            payload["track"] = track

        # 2026-12-24 N3 — v5: card_facts = 장면 수(등대 4 · 벡터 3~4) · 각 28자 (photo_mixed 포함)
        if not _lh_v4:
            if not card_facts:
                return ("skip", "invalid_result: card_facts 없음")
            if len(card_facts) > CARD_FACTS_MAX or any(len(x) > CARD_FACT_MAX_LEN for x in card_facts):
                return ("skip", f"invalid_result: card_facts 초과({len(card_facts)}줄·28자 상한)")
            if len(card_facts) != len(scenes):
                return ("skip", f"invalid_result: card_facts 개수({len(card_facts)}) ≠ 장면 수({len(scenes)})")
            payload["card_facts"] = card_facts

        # official 장면은 인계에 official_image_url 이 있을 때만 — 없으면 card 로 자동 변환
        for sc in scenes:
            if str(sc.get("shot") or "") == "official" and not official_img:
                sc["shot"] = "card"
                if not card_facts:
                    return ("skip", "invalid_result: official→card 변환인데 card_facts 없음")
            if str(sc.get("shot") or "") == "official":
                if not str(sc.get("image_url") or "").strip():
                    return ("skip", "invalid_result: official 장면 image_url 없음")

        # pool_tag 는 뮤즈가 비운다 — 서버(N8a)가 배정. 값이 있으면 지운다.
        for sc in scenes:
            sc["pool_tag"] = ""

        # reuse_of — 앞 번호의 shot=person 장면만 참조(자기·뒤·card·official → 0)
        for i, sc in enumerate(scenes):
            n = _reuse_index(sc, i)
            if n:
                ref = scenes[n - 1]
                if str(ref.get("shot") or "") != "person":
                    n = 0
            sc["reuse_of"] = n
        # 고유 인물 이미지 ≤2 — reuse_of=0 person 장면이 3개 이상이면 뒤쪽(④→③ 순)을 1번(첫 person) 재사용으로 강제
        first_person = next((i + 1 for i, sc in enumerate(scenes) if str(sc.get("shot")) == "person"), 0)
        while True:
            zero_people = [i for i, sc in enumerate(scenes)
                           if str(sc.get("shot")) == "person" and int(sc.get("reuse_of") or 0) == 0]
            if len(zero_people) <= 2 or not first_person:
                break
            target = zero_people[-1]
            if target + 1 == first_person:
                break
            scenes[target]["reuse_of"] = first_person

    # ⑤ 자막·title 길이 보정(상한 초과는 잘라서 보정)
    max_line = LH_TEXT_MAX_LINE if channel == "lighthouse" else VT_TEXT_MAX_LINE
    for i, sc in enumerate(scenes):
        lines = _text_lines(sc.get("text"))
        if len(lines) > 2:
            return ("skip", f"invalid_result: {i + 1}번 자막 2줄 초과")
        sc["text"] = "\n".join(ln[:max_line] for ln in lines)
    title = str(payload.get("title") or "").strip()
    if not title:
        return ("skip", "invalid_result: title 없음")
    payload["title"] = title[:TITLE_MAX]

    # ⑤-2 카드 불릿 교차 중복 0 — 카드마다 text 줄(≤2) + card_facts[장면 번호] 1줄
    if len(card_facts) == len(scenes):
        seen_bullets, dup_bullets = set(), []
        for i, sc in enumerate(scenes):
            bullets = [ln.strip() for ln in str(sc.get("text") or "").split("\n") if ln.strip()]
            bullets.append(str(card_facts[i]))
            for b in bullets:
                nb = _norm_bullet(b)
                if not nb:
                    continue
                if nb in seen_bullets:
                    dup_bullets.append(nb[:24])
                seen_bullets.add(nb)
        if dup_bullets:
            return ("skip", "invalid_result: 카드 불릿 교차 중복 — " + " / ".join(sorted(set(dup_bullets))[:4]))

    # ⑥ tts 길이(보정 아님 — 밖이면 skip)
    total = sum(_tts_len(s.get("tts"), channel) for s in scenes)
    if channel == "lighthouse":
        if not (LH_TTS_MIN <= total <= LH_TTS_MAX):
            return ("skip", f"invalid_result: 등대 tts {total}자(142~200 밖)")
        all_tts = " ".join(str(s.get("tts") or "") for s in scenes)
        first_blob = str(scenes[0].get("text") or "") + " " + str(scenes[0].get("tts") or "")
        if not num_tokens(first_blob):
            return ("skip", "invalid_result: 등대 첫 장면 숫자 훅 없음")
        last_blob = str(scenes[-1].get("text") or "") + " " + str(scenes[-1].get("tts") or "")
        if "?" not in last_blob:
            return ("skip", "invalid_result: 등대 마지막 장면 질문 없음")
        if "구독" not in last_blob:
            return ("skip", "invalid_result: 등대 마지막 장면 구독 안내 없음")
        if not any(x in all_tts for x in ("요", "니다")):
            return ("skip", "invalid_result: 등대 해요체 아님")
    else:
        if not (VT_TTS_MIN <= total <= VT_TTS_MAX):
            return ("skip", f"invalid_result: 벡터 tts {total}자(108~124 밖)")
        last_blob = str(scenes[-1].get("text") or "") + " " + str(scenes[-1].get("tts") or "")
        if "?" not in last_blob:
            return ("skip", "invalid_result: 벡터 마지막 장면 질문 없음")
        if "구독" not in last_blob:
            return ("skip", "invalid_result: 벡터 마지막 장면 구독 안내 없음")

    # ⑦ 출처 필수(등대 source.name) — 공식 링크가 없다고 reject 아님(카드 출처는 언론사명)
    if channel == "lighthouse":
        sname = str(payload.get("source", {}).get("name") if isinstance(payload.get("source"), dict) else "").strip()
        if not sname:
            return ("skip", "invalid_result: 등대 source.name 없음")

    # ⑧ 숫자·날짜·금액 토큰 대조 — facts ∪ source 밖 토큰이 있으면 보정 없이 skip
    allowed = _allowed_tokens(h)
    if allowed:
        blob_parts = [payload.get("title") or ""]
        blob_parts += [str(s.get("text") or "") for s in scenes]
        blob_parts += [str(s.get("tts") or "") for s in scenes]
        blob_parts += [str(x) for x in card_facts]
        bad = [t for t in num_tokens(" ".join(blob_parts)) if t not in allowed]
        if bad:
            return ("skip", "invalid_result: facts 밖 숫자 토큰 " + ",".join(sorted(set(bad))[:8]))

    # ⑧-2 숫자 상한 — 영상 전체(title + 장면 text·tts + card_facts) 서로 다른 숫자 토큰 ≤2 (날짜·기간 제외 · 등대·벡터 공통)
    blob_all = " ".join([str(payload.get("title") or "")]
                        + [str(s.get("text") or "") for s in scenes]
                        + [str(s.get("tts") or "") for s in scenes]
                        + [str(x) for x in card_facts])
    capped = sorted(set(capped_number_tokens(blob_all)))
    if len(capped) > NUMBER_TOKEN_MAX:
        return ("skip", f"invalid_result: 숫자 {len(capped)}개 — 상한 {NUMBER_TOKEN_MAX}개 초과({','.join(capped[:6])})")

    # ⑨ 2026-12-26 NB(v1.2) — 벡터 플랫폼 정책 변경 뉴스: 현장 라이더 우려 1줄 + 대응·확인 포인트 1줄 필수
    if channel == "vector":
        tp_h = str(h.get("topic") or "").strip()
        tp_p = str(payload.get("topic") or "").strip()
        if not tp_h and not tp_p:
            return ("skip", "invalid_result: 벡터 topic 없음 — 플랫폼 정책 뉴스 여부 판정 불가")
        if is_vector_platform_policy(tp_h) or is_vector_platform_policy(tp_p):
            concern_raw = payload.get("rider_concern")
            action_raw = payload.get("action_point")
            if concern_raw is None:
                concern_raw = ""
            if action_raw is None:
                action_raw = ""
            if not isinstance(concern_raw, str) or not isinstance(action_raw, str):
                return ("skip", "invalid_result: rider_concern·action_point 는 문자열 1줄이어야 함")
            concern = concern_raw.strip()
            action = action_raw.strip()
            if not concern or not action:
                return ("skip", "invalid_result: 벡터 플랫폼 정책 뉴스 — 현장 우려(rider_concern)·대응 확인 포인트(action_point) 1줄 필수")
            if "\n" in concern or "\r" in concern or "\n" in action or "\r" in action:
                return ("skip", "invalid_result: rider_concern·action_point 는 한 줄(개행 금지)")
            if len(concern) > VT_CONCERN_FIELD_MAX or len(action) > VT_CONCERN_FIELD_MAX:
                return ("skip", f"invalid_result: rider_concern·action_point 는 각 {VT_CONCERN_FIELD_MAX}자 이하 1줄")
            bad_fields = [t for t in num_tokens(concern + " " + action) if t not in (allowed or set())]
            if bad_fields:
                return ("skip", "invalid_result: 우려·대응 문장에 facts 밖 숫자 토큰 " + ",".join(sorted(set(bad_fields))[:6]))

    payload["scenes"] = scenes
    payload["version"] = TEMPLATE_VERSION
    return ("ok", payload)


# ============================================================ N6b — 제작 1회성 슬롯 등록 · skipped 마감 · 늦은 답
from datetime import datetime as _dt

from mw_core import KST as _KST, lit as _lit, log as _log


def _iso(dt) -> str:
    return dt.astimezone(_KST).isoformat(timespec="seconds")


def _slot_key_for(entry) -> str:
    task_id = str(entry.get("task_id") or (str(entry.get("key") or "").split(":")[-1]) or "").strip()
    return "muse-news-" + task_id[:8]


def _complete_news_task(db, task_id, details):
    """원 public.tasks 행 completed + task_events 기록(pending/in_progress 만)."""
    if not task_id:
        return None
    sql = (
        "with before as (select id, status from public.tasks where id = " + _lit(task_id) + "::uuid "
        "and status in ('pending','in_progress'))"
        ", upd as (update public.tasks set status = 'completed', updated_at = now() "
        "where id in (select id from before) returning id)"
        ", ev as (insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, actor_id, details) "
        "select b.id, 'status_changed', b.status, 'completed', 'agent', "
        "(select id from public.agents where agent_key = 'moa'), "
        + _lit(json.dumps(details, ensure_ascii=False)) + "::jsonb "
        "from before b join upd u on u.id = b.id returning task_id"
        ") select task_id::text as id from ev"
    )
    try:
        return db.q(sql)
    except Exception as err:  # noqa: BLE001
        _log("WARN", f"뉴스 태스크 완료 기록 실패 {str(task_id)[:8]}: {str(err)[:140]}")
        return None


def _notify_once(db, entry, kind, body) -> bool:
    """알림 1회 — lab_settings 중복 방지 키(news_skip:<task_id> · news_slot:<task_id>)를 먼저 넣은 쪽만 보낸다."""
    task_id = str(entry.get("task_id") or "").strip()
    if not task_id:
        return False
    key = f"{kind}:{task_id}"
    try:
        rows = db.q("insert into public.lab_settings (key, value) values (" + _lit(key) + ", 'true'::jsonb) "
                    "on conflict (key) do nothing returning key")
        if not (isinstance(rows, list) and rows):
            return False
    except Exception as err:  # noqa: BLE001
        _log("WARN", f"뉴스 알림 중복 키 기록 실패 {key}: {str(err)[:120]}")
        return False
    try:
        from mw_messages import insert_reply
        insert_reply(db, "ruda", str(body)[:3500], task_id or None)
    except Exception as err:  # noqa: BLE001
        _log("WARN", f"뉴스 알림 저장 실패 {key}: {str(err)[:120]}")
    return True


def register_produce_slot(db, entry, payload, now=None) -> str:
    """뮤즈 자료 확정 → 제작 1회성 슬롯(schedule_plan) 자동 등록. 멱등 slot_key=muse-news-<task8>. 반환 slot_key."""
    now = now or _dt.now(_KST)
    task_id = str(entry.get("task_id") or "").strip()
    slot_key = _slot_key_for(entry)
    handoff = entry.get("handoff") if isinstance(entry.get("handoff"), dict) else {}
    src = handoff.get("source") if isinstance(handoff.get("source"), dict) else {}
    topic = str(payload.get("topic") or handoff.get("topic") or entry.get("topic") or "").strip()
    channel = str(payload.get("channel") or entry.get("channel") or handoff.get("channel") or "").strip()
    channel_name = str(handoff.get("channel_name") or NEWS_CHANNEL_NAMES.get(channel, channel))
    start_min = now.hour * 60 + now.minute
    end_min = min(start_min + 60, 1439)
    today = now.date().isoformat()
    title = f"[뉴스] {channel_name} · {topic}"[:120]
    memo = " / ".join(str(x) for x in (handoff.get("facts") or []))[:500] or topic
    link = str(src.get("official_url") or src.get("url") or "").strip()[:400] or "https://news.google.com/"
    detail = {
        "emergency": True, "runner": "server", "handler": "produce",
        "channel": channel, "channel_name": channel_name, "topic": topic,
        "memo": memo, "link": link,
        "task_id": task_id,
        "news_source_name": str(src.get("name") or ""), "news_source_date": str(src.get("date") or ""),
        "article_url": str(src.get("url") or ""), "news_infographic": False,
        "meeting": entry.get("meeting") or handoff.get("meeting") or {},
        "date": today, "no_deadline_alert": True,
        "moa_trigger": {"state": "news", "task_no": str(entry.get("task_no") or ""),
                        "block_id": str(entry.get("block_id") or "")},
    }
    if channel == "gakkeum":
        # 2026-12-24 N3 — 오늘의 한 장: CN-6 가끔 분기(cardnews_prepared)로 가고 news_issue 는 쓰지 않는다
        detail["news_issue"] = False
        detail["cardnews_prepared"] = payload
    else:
        detail["news_issue"] = True
        detail["muse_prepared"] = payload
    sql = (
        "insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
        "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
        + _lit(slot_key) + ", 'slot', 'work', '{" + str(now.isoweekday()) + "}', " + str(start_min) + ", " + str(end_min) + ", "
        + _lit(title) + ", " + _lit(json.dumps(detail, ensure_ascii=False)) + "::jsonb, "
        "'제작', '루다', '', 90, true, " + str(1000 + now.hour) + ", true, " + _lit(today) + "::date, '{}') "
        "on conflict (slot_key) do nothing returning slot_key"
    )
    try:
        db.q(sql)
    except Exception as err:  # noqa: BLE001
        _log("WARN", f"뉴스 제작 슬롯 등록 실패 {slot_key}: {str(err)[:140]}")
        raise
    return slot_key


def handle_result(db, entry, payload, url, now=None):
    """뮤즈 결과 1건 검증 → ok 면 제작 슬롯 등록·완료 기록·알림 1회. 반환 ("ok", slot_key) | ("skip", reason)."""
    now = now or _dt.now(_KST)
    handoff = entry.get("handoff") if isinstance(entry.get("handoff"), dict) else {}
    ch = str(payload.get("channel") or entry.get("channel") or handoff.get("channel") or "").strip()
    verdict, out = validate_and_fix(payload, {"key": ch}, None, handoff)
    if verdict != "ok":
        return ("skip", str(out))
    payload = out
    slot_key = register_produce_slot(db, entry, payload, now)
    _complete_news_task(db, str(entry.get("task_id") or ""),
                        {"source": "moa_trigger", "mode": "news_handoff", "result": "slot",
                         "slot_key": slot_key, "result_url": str(url or ""), "at": _iso(now)})
    _notify_once(db, entry, "news_slot",
                 f"✅ [뉴스 자료 완료] {entry.get('task_no') or ''} · {entry.get('title') or ''} — 검증 통과 → 제작 슬롯 {slot_key} 등록")
    return ("ok", slot_key)


def mark_skipped(db, entry, reason, now=None):
    """제작 슬롯 없이 회차 마감. 순서 고정: ① 원 태스크 completed + task_events + news_topics skipped ② 알림 1회 ③ state=skipped·notified=true."""
    now = now or _dt.now(_KST)
    task_id = str(entry.get("task_id") or (str(entry.get("key") or "").split(":")[-1]) or "").strip()
    details = {"source": "moa_trigger", "mode": "news_handoff", "result": "skipped", "reason": str(reason)[:200],
               "notion_task_no": str(entry.get("task_no") or ""), "at": _iso(now)}
    _complete_news_task(db, task_id, details)
    try:   # news_topics(로컬 routines 파일)에 skipped 기록 — 채널 차단 해제
        import mw_routine_handlers as H
        state = H._load_news_topics(now)
        topic = str(entry.get("topic") or "")
        if topic:
            H._news_record_topic(state, topic, str(entry.get("channel") or ""), "skipped",
                                 str(entry.get("run_date") or now.date().isoformat()))
        H._save_news_topics(state)
    except Exception as err:  # noqa: BLE001
        _log("WARN", f"뉴스 skipped topics 기록 실패: {str(err)[:120]}")
    _notify_once(db, entry, "news_skip",
                 f"⏹️ [뉴스 인계 건너뜀] {entry.get('task_no') or ''} · {entry.get('title') or ''} — 사유: {str(reason)[:120]}")
    entry["state"] = "skipped"
    entry["notified"] = True
    entry["skip_reason"] = str(reason)[:200]
    entry["finished_at"] = _iso(now)
    return True


def record_late_reply(db, entry, url, now=None):
    """이미 skipped 마감된 회차에 늦게 도착한 완료 — 기록만(알림 0 · 슬롯 0)."""
    now = now or _dt.now(_KST)
    task_id = str(entry.get("task_id") or "").strip()
    details = {"source": "moa_trigger", "mode": "news_handoff", "result": "late_reply",
               "result_url": str(url or ""), "at": _iso(now)}
    if task_id:
        try:
            db.q("insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details) values ("
                 + _lit(task_id) + "::uuid, 'commented', null, null, 'agent', "
                 + _lit(json.dumps(details, ensure_ascii=False)) + "::jsonb)")
        except Exception as err:  # noqa: BLE001
            _log("WARN", f"뉴스 늦은 답 기록 실패 {task_id[:8]}: {str(err)[:120]}")
    entry["late_url"] = str(url or "")
    entry["late_at"] = _iso(now)
    return True
