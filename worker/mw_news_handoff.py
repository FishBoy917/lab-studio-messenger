# -*- coding: utf-8 -*-
"""mw_news_handoff.py — 비쇼핑 뉴스 2채널(등대지기·벡터 라이더 랩): 뮤즈 결과 JSON 파싱·검증·보정.

2026-12-24 N6a 신규 — 협의안 v6.2 §3-3 결과 JSON 스키마 기준.
 - parse_result(markdown)             : 결과 페이지 본문 → ```json 코드블록 추출 → dict
 - validate_and_fix(payload, conf, task_row, handoff) : ("ok", payload) | ("skip", "사유")
   · 식별자(task_id·slot_key·run_date·channel)·주제 대조 · status=reject → skip(muse_reject)
   · 등대 4장면 고정(①person → ②card/official → ③person → ④person) · 첫·마지막 person 보정 · card ≥1
   · 벡터 3~4장면 · 첫 장면 person 보정 · track ∈ {A,B,C}
   · pool_tag 비움(서버 배정) · reuse_of 1부터(앞 person 장면만) · reuse_of=0 person ≤2 (3개 이상 → 뒤쪽을 1번 재사용)
   · official 은 인계 source.official_image_url 이 있을 때만, 없으면 card 로 자동 변환
   · title ≤40자 · 자막 한 줄 상한(등대 16·벡터 18) 2줄 이하 · tts 길이(등대 공백 제외 238~276 · 벡터 공백 포함 200~260)
   · 숫자·날짜·금액 토큰 대조(facts ∪ source 밖 토큰 → 보정 없이 skip)
 - 구조 보정은 이 함수 안에서 한 번에 끝낸다(재호출 없음). 실패면 skip — compose_script 폴백 없음.

연결: mw_moa_trigger(뉴스 회수) → parse_result / validate_and_fix → slot 등록(N6b)
"""
from __future__ import annotations

import json
import re

MARKER = "[MUSE_NEWS]"
TEMPLATE_VERSION = 4

LIGHTHOUSE_SHOTS = ("person", "card", "person", "person")   # 4장면 고정 ①인물 → ②카드/공식 → ③인물 → ④인물
SHOT_KINDS = ("person", "official", "card")
LH_TEXT_MAX_LINE = 16
VT_TEXT_MAX_LINE = 18
LH_TTS_MIN = 238          # 공백 제외
LH_TTS_MAX = 276
VT_TTS_MIN = 200          # 공백 포함
VT_TTS_MAX = 260
TITLE_MAX = 40
CARD_FACTS_MAX = 3
CARD_FACT_MAX_LEN = 28

_NUM_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)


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
    if channel == "lighthouse":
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
    if channel not in ("lighthouse", "vector"):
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

    if channel == "lighthouse":
        if len(scenes) != 4:
            return ("skip", f"invalid_result: 등대 장면은 4장면 고정({len(scenes)})")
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

    # ⑥ tts 길이(보정 아님 — 밖이면 skip)
    total = sum(_tts_len(s.get("tts"), channel) for s in scenes)
    if channel == "lighthouse":
        if not (LH_TTS_MIN <= total <= LH_TTS_MAX):
            return ("skip", f"invalid_result: 등대 tts {total}자(238~276 밖)")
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
            return ("skip", f"invalid_result: 벡터 tts {total}자(200~260 밖)")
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

    payload["scenes"] = scenes
    payload["version"] = TEMPLATE_VERSION
    return ("ok", payload)
