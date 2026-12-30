# -*- coding: utf-8 -*-
"""mw_a1_meeting.py — '제작회의' 게이트 (2026-12-19, 대표님 지시 #56661)

소싱 → A1 영상제작 직전에 소재 1건을 3가지로 점검한다.
  ① 시기·유행·시의성 — 유효기간(valid_until)·지금 올려도 되는지
  ② 실물/공식 이미지 또는 장면 시각 자료 확보 여부 — 채널별 요건 (하드 규칙)
  ③ 채널 타겟·수익/조회 관점 적합성 — 벡터는 '뉴스 헤드라인 요약' 금지,
     배달 노동자 생계·현장 영향(단가·수수료·배달료·사고·안전·세무·정산 등) 다각도 검증 필수

기준 미달이면 렌더링(대본·장면 이미지 소싱·TTS·FFmpeg·업로드·마크 검수) 전에 차단한다.
반환: {"result": "pass"|"blocked", "reasons": [...], "checks": {...}, "model": "...", "checked_at": "..."}

연결
  · mw_a1_producer.produce_video() 첫머리 — blocked 면 {"ok": False, "reason": "meeting_blocked", "meeting": ...}
  · mw_a1_producer.run_production() — blocked → status "skipped" + schedule_runs.evidence.gate + 메신저 1줄 경고
  · 수정 요청(revision) 재제작은 bypass (이미 통과한 소재를 대표 코멘트로 고치는 것)
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime

from mw_core import KST, log
from mw_channel_config import NEWS_LOCAL_EXCLUDE, NEWS_OFFICIAL_ONLY_KEYWORDS, PRODUCT_CHANNELS, SHOP23_CHANNELS, VISUAL_POLICY, fit_criteria_text, is_shopping, news_visual_mode

MEETING_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
MIN_IMAGE_BYTES = 4000

IMAGE_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+\.(?:jpe?g|png|webp)(?:\?[^\s\"'<>)\]]*)?", re.I)
URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)
OFFICIAL_HOST_RE = re.compile(r"https?://(?:[a-z0-9-]+\.)+(?:go\.kr|or\.kr|gov|gokr|gov\.kr)(?::\d+)?(?:[/?#]|$)", re.I)
OFFICIAL_LINK_RE = re.compile(r"https?://[^\s\"<>\']*(?:go\.kr|or\.kr|gov\.kr|\.gov(?:\b|/))", re.I)
OFFICIAL_WORD_RE = re.compile(r"공고문?|포스터|공식|official|poster|보도자료|공문|안내문|notice|announcement|leaflet", re.I)
WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"'<>|\r\n]+\.(?:jpe?g|png|webp)", re.I)

MEETING_PERSONA = ("당신은 Lab Studio의 '제작회의' 심의자입니다. 모아(소싱 담당)가 가져온 소싱 결과가 소싱 규칙을 "
                   "충족하는지와 현재 시의성·유행에 맞는지를 영상제작 직전에 사전 체크해 통과(pass) 또는 "
                   "반려(blocked)를 판정합니다. 추측 금지, 아래 입력만 근거로 씁니다. JSON 하나만 출력하세요.")

MEETING_PROMPT = """당신은 Lab Studio의 '제작회의' 심의자입니다. 영상제작 직전에 소재 1건을 점검해 통과(pass) 또는 차단(blocked)을 판정합니다. JSON 외 텍스트를 쓰지 마세요.

[오늘] {today} (KST)
[채널] {channel_name} — 타겟: {target}
[주제] {topic}
[메모] {memo}
[참고 링크] {link}
[확보한 시각 자료] {images_desc}
[시각 자료 요건] {visual_label} — 이 요건은 프로그램이 이미 확인해 통과시켰다.

점검 기준 (3가지를 판정):
① timeliness 시기·유행·시의성 — 이 주제를 지금(오늘) 영상으로 올려도 되는가?
   유효기간·마감(신청 기간·행사일·계절·시즌·뉴스 시점)이 지났거나, 지나간 유행·철지난 소재·이미 끝난 이벤트면 fail.
   시의성에 의문이 있으면 보수적으로 fail.
② fit 채널 타겟·수익/조회 적합성 — 채널 고정 타겟과 수익/조회 관점에 맞는가?
{fit_criteria}
   타겟을 벗어나거나 주제와 무관한 내용이면 fail.
③ meta 메타 주제 — 채널 성장·구독자·유튜버·유튜브 수익·수익화·알고리즘·조회수 올리기·썸네일·크리에이터·편집 팁·유튜브 운영처럼
   시청자(라이더·시니어·쇼핑 구매자)의 삶과 무관한 '메타 주제'는 즉시 탈락(fail)이다.

[판정 규칙] ①·②·③ 모두 통과일 때만 result="pass" 입니다. 하나라도 미달이면 result="blocked" 이고 reasons 에 사유를 적으세요.
출력 JSON 하나만:
{{"result":"pass"|"blocked","checks":{{"timeliness":{{"pass":true,"reason":".."}},"fit":{{"pass":true,"reason":".."}},"meta":{{"pass":true,"reason":".."}}}},"reasons":[]}}"""


# ---------------------------------------------------------------- 작은 도우미
def _now_text() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def _parse_date(value) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    m = re.search(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _as_items(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _candidate_from_item(item, default_kind: str) -> dict:
    if isinstance(item, dict):
        src = str(item.get("src") or item.get("path") or item.get("url") or item.get("file") or "").strip()
        kind = str(item.get("kind") or item.get("type") or default_kind or "").strip().lower()
        return {"src": src, "kind": kind, "note": str(item.get("note") or "")[:200]}
    return {"src": str(item or "").strip(), "kind": str(default_kind or "").strip().lower(), "note": ""}


def _validate_src(src: str, kind: str) -> tuple[bool, str]:
    s = str(src or "").strip()
    if not s:
        return False, "빈 값"
    if s.lower().startswith(("http://", "https://")):
        if kind == "official":
            return True, "official-url"
        if IMAGE_URL_RE.match(s):
            return True, "image-url"
        return False, "이미지 URL 아님"
    try:
        if os.path.isfile(s) and os.path.splitext(s)[1].lower() in IMAGE_EXT and os.path.getsize(s) >= MIN_IMAGE_BYTES:
            return True, "file"
    except OSError:
        pass
    return False, "로컬 파일 없음/이미지 아님"


def _kind_of(src: str, explicit: str, context: str, channel_key: str) -> str:
    kind = (explicit or "").strip().lower()
    if kind in ("product", "official", "scene"):
        # 주소가 공식(.go.kr·.or.kr·.gov)이면 explicit 보다 official 우선
        if OFFICIAL_HOST_RE.search(src) and kind != "official":
            return "official"
        return kind
    if OFFICIAL_HOST_RE.search(src) or OFFICIAL_WORD_RE.search(src):
        return "official"
    if is_shopping(channel_key):
        return "product"
    return "scene"


def collect_images(job: dict, channel_key: str) -> list[dict]:
    """job 에서 시각 자료 후보를 모은다(명시 필드 → memo·link·description 텍스트)."""
    items: list[dict] = []
    default_kind = str(job.get("image_kind") or "").strip().lower()
    for key in ("images", "image", "source_images", "photos",
                "poster", "poster_url", "official_image", "official_image_url"):
        for raw in _as_items(job.get(key)):
            cand = _candidate_from_item(raw, default_kind)
            if not cand["src"]:
                continue
            if "official" in key or "poster" in key:
                cand["kind"] = "official"
            items.append(cand)

    context = " ".join(str(job.get(k) or "") for k in ("memo", "link", "description"))
    for m in WIN_PATH_RE.findall(context):
        items.append({"src": m, "kind": "", "note": "text-path"})
    for m in URL_RE.findall(context):
        if IMAGE_URL_RE.match(m) or OFFICIAL_HOST_RE.match(m):
            items.append({"src": m, "kind": "", "note": "text-url"})

    seen: set[str] = set()
    out: list[dict] = []
    for it in items:
        src = it["src"].strip()
        if not src or src.lower() in seen:
            continue
        seen.add(src.lower())
        kind = _kind_of(src, it.get("kind") or "", context, channel_key)
        valid, detail = _validate_src(src, kind)
        out.append({"src": src[:300], "kind": kind, "note": it.get("note") or "",
                    "valid": valid, "detail": detail})
    return out


def _auto_scene_available(conf: dict) -> bool:
    """A1 장면 이미지 자동 소싱이 이 채널에 준비돼 있는가 — 채널 설정(image.queries) 조회."""
    return bool(((conf or {}).get("image") or {}).get("queries"))


def check_visual_assets(job: dict, conf: dict) -> dict:
    """② 시각 자료 확보 여부 — 채널별 요건(하드 규칙).

    2026-12-19(모아 #120e49a1 · 마크 #10873bd9 합의): 등대·벡터 '상품 쇼츠'(publish_track='shop23')는
    official(정부·공공 포스터) 대신 scene(확보 이미지 또는 A1 자동 실사 소싱) 요건으로 완화한다.
    """
    channel_key = str(conf.get("key") or job.get("channel") or "").strip()
    policy = dict(conf.get("visual") or VISUAL_POLICY.get(channel_key) or VISUAL_POLICY["vector"])
    if str(job.get("publish_track") or "") == "shop23" and channel_key in SHOP23_CHANNELS:
        policy = VISUAL_POLICY["comma"]   # scene 자동 소싱 완화 제거 → 실물 상품(product) 요건
    required = policy["kind"]
    images = collect_images(job, channel_key)
    valid = [img for img in images if img.get("valid")]
    if required == "official":
        hit = [img for img in valid if img["kind"] == "official"]
    elif required == "product":
        hit = [img for img in valid if img["kind"] == "product"]
    else:
        hit = valid
    auto_scene = required == "scene" and _auto_scene_available(conf)
    news_official = ""
    news_infographic = ""
    if required == "official" and job.get("news_issue"):
        m = OFFICIAL_LINK_RE.search(" ".join(str(job.get(k) or "") for k in ("link", "memo", "source_url", "official_link")))
        news_official = m.group(0) if m else ""
        # 2026-12-21: 공식 포스터가 없어도 기사 출처(언론사명·기사일자)가 있으면 자체 Pillow 인포그래픽으로 통과
        # 단, 복지금·보조금 신청 안내 등 공고문 원본 필수 주제는 제외한다.
        official_only = any(w in str(job.get("topic") or "") for w in NEWS_OFFICIAL_ONLY_KEYWORDS)
        if not news_official and not official_only and job.get("news_infographic") and str(job.get("news_source_name") or "").strip():
            news_infographic = (str(job.get("news_source_name") or "").strip() + " · " + str(job.get("news_source_date") or "").strip())
    card_required = False
    if (required == "official" and channel_key == "lighthouse"
            and not (hit or news_official or news_infographic)
            and str(job.get("publish_track") or "") != "shop23"):
        _txt = " ".join(str(job.get(k) or "") for k in ("topic", "memo", "description"))
        if not any(w in _txt for w in NEWS_LOCAL_EXCLUDE):
            card_required = True
    if (news_visual_mode() == "card_only" and channel_key in ("lighthouse", "vector")
            and str(job.get("publish_track") or "") != "shop23"):
        # 2026-12-24 A안 — 뉴스 카드·인포그래픽 모드: 인물 실사 없이 자체 Pillow 뉴스 카드(＋공식 이미지)로 제작 → 시각 자료 게이트 통과
        _cr = "뉴스 카드·인포그래픽(card_only) — 장면마다 자체 Pillow 뉴스 카드(사실·출처)로 제작"
        if hit:
            _cr += " · 확보 이미지 " + str(len(hit)) + "장"
        if news_official:
            _cr += " · 공식 출처 링크 확인"
        return {"pass": True, "required_kind": required,
                "label": "뉴스 카드·인포그래픽(자체 Pillow 카드 · 공식 이미지 포함)",
                "reason": _cr, "found": images[:8], "auto_scene": False,
                "news_official_link": news_official, "card_required": True, "card_only": True}
    passed = bool(hit) or auto_scene or bool(news_official) or bool(news_infographic) or card_required
    if passed:
        if hit:
            reason = "확보 이미지 " + str(len(hit)) + "장 — " + ", ".join(sorted({i["kind"] for i in hit}) or ["auto_scene"])
        elif news_official:
            reason = "공식 출처 링크 확인(뉴스 이슈) — " + news_official[:120]
        elif news_infographic:
            reason = "기사 출처 기반 자체 인포그래픽(뉴스 이슈) — " + news_infographic[:100]
        elif card_required:
            reason = "전국 공통 정책 — 자체 Pillow 요약 카드로 제작(출처 표기)"
        else:
            reason = "A1 장면 이미지 자동 실사 소싱 가능"
    else:
        reason = policy.get("fail_reason") or f"{policy.get('label')} 미확보"
        if images and not hit:
            reason += f" · 후보 {len(images)}개가 요건({required})에 맞지 않거나 파일이 없음"
    return {"pass": passed, "required_kind": required, "label": policy.get("label") or "",
            "reason": reason, "found": images[:8], "auto_scene": auto_scene, "news_official_link": news_official,
            "card_required": card_required}


# ---------------------------------------------------------------- 소싱 결과 규칙 충족 체크 (쇼핑 2채널 상세페이지 풀 정보)
_INFO_KEYS = {
    "specs": ("specs", "spec", "specification", "스펙", "상세스펙"),
    "selling_points": ("selling_points", "sellingPoints", "points", "소구점"),
    "cautions": ("cautions", "disadvantages", "weak_points", "단점", "주의사항"),
    "cost": ("cost", "cost_price", "원가", "도매가", "공급가"),
    "shipping_fee": ("shipping_fee", "shipping", "배송비"),
    "delivery_days": ("delivery_days", "delivery", "배송소요일", "배송기간"),
    "certification": ("certification", "인증"),
    "origin": ("origin", "원산지"),
}
_INFO_TEXT_RE = {
    "specs": re.compile(r"스펙|사이즈|크기|무게|재질|색상|옵션|구성품"),
    "selling_points": re.compile(r"소구점|장점|특징|메리트"),
    "cautions": re.compile(r"단점|주의|유의"),
    "cost": re.compile(r"원가|도매가|공급가|매입가"),
    "shipping_fee": re.compile(r"배송비"),
    "delivery_days": re.compile(r"배송\s*소요|배송\s*기간|배송\s*일|출고"),
    "certification": re.compile(r"인증|KC|kc"),
    "origin": re.compile(r"원산지"),
}


def _info_value(info: dict, key: str):
    for name in _INFO_KEYS[key]:
        if name in info:
            v = info[name]
            if v is None or v == "" or v == [] or v == {}:
                continue
            if v == 0 and key != "shipping_fee":
                continue
            return v
    return None


def _info_present(info: dict, key: str, text: str) -> bool:
    return bool(_info_value(info, key)) or bool(_INFO_TEXT_RE[key].search(text or ""))


def check_product_info(job: dict, conf: dict, visual: dict | None = None) -> dict:
    """#56724 — 쇼핑 2채널: 상품 상세페이지 제작용 풀 정보 4종 체크(하드 규칙)."""
    channel_key = str(conf.get("key") or job.get("channel") or "").strip()
    if channel_key not in PRODUCT_CHANNELS:
        return {"required": False, "pass": True, "missing": [],
                "reason": "쇼핑 2채널 아님 — 상세페이지 풀 정보 요건 없음"}
    info: dict = {}
    if isinstance(job.get("product_info"), dict):
        info = dict(job["product_info"])
    for k in ("specs", "spec", "selling_points", "cautions", "cost", "shipping_fee",
              "delivery_days", "certification", "origin"):
        if job.get(k) and k not in info:
            info[k] = job.get(k)
    text = " ".join(str(job.get(k) or "") for k in ("memo", "description", "topic"))
    if info:
        text = text + " " + json.dumps(info, ensure_ascii=False, default=str)
    images = collect_images(job, channel_key)
    n_images = len([i for i in images if i.get("valid") and i.get("kind") == "product"])
    missing: list[str] = []
    if n_images < 2:
        missing.append(f"고화질 실물·디테일 이미지 여러 컷({n_images}컷 — 대표 컷 + 사용/크기/구성품 컷 2컷 이상)")
    for key, label in (("specs", "상세 스펙(사이즈·무게·재질·색상/옵션·구성품)"),
                       ("selling_points", "핵심 소구점 3가지"),
                       ("cautions", "실사용 단점/주의사항"),
                       ("cost", "원가"), ("shipping_fee", "배송비"), ("delivery_days", "배송 소요일")):
        if not _info_present(info, key, text):
            missing.append(label)
    points_val = _info_value(info, "selling_points")
    if isinstance(points_val, list) and 0 < len(points_val) < 3:
        missing.append(f"핵심 소구점 3가지(현재 {len(points_val)}가지)")
    has_cert_origin = _info_present(info, "certification", text) or _info_present(info, "origin", text)
    return {"required": True, "pass": not missing, "missing": missing,
            "found": {"images": n_images,
                      "specs": _info_present(info, "specs", text),
                      "selling_points": _info_present(info, "selling_points", text),
                      "cautions": _info_present(info, "cautions", text),
                      "cost": _info_present(info, "cost", text),
                      "shipping_fee": _info_present(info, "shipping_fee", text),
                      "delivery_days": _info_present(info, "delivery_days", text),
                      "certification_or_origin": has_cert_origin},
            "reason": ("상세페이지 풀 정보 미비 — " + "; ".join(missing)) if missing else
                      (f"상세페이지 풀 정보 4종 확보(이미지 {n_images}컷"
                       + ("" if has_cert_origin else " · 인증/원산지 미확인(가능 범위)") + ")")}


# ---------------------------------------------------------------- LLM 판독 (① 시의성 · ③ 적합성)
def _parse_verdict(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    result = str(data.get("result") or "").strip().lower()
    if result not in ("pass", "blocked"):
        return None
    checks = data.get("checks") if isinstance(data.get("checks"), dict) else {}
    timeliness = checks.get("timeliness") if isinstance(checks.get("timeliness"), dict) else {}
    fit = checks.get("fit") if isinstance(checks.get("fit"), dict) else {}
    meta = checks.get("meta") if isinstance(checks.get("meta"), dict) else {}
    reasons: list[str] = []
    if isinstance(data.get("reasons"), list):
        reasons = [str(r)[:200] for r in data["reasons"] if str(r).strip()]
    for label, item in (("시의성", timeliness), ("적합성", fit), ("메타 주제", meta)):
        if item.get("pass") is False:
            txt = str(item.get("reason") or "").strip()[:200]
            reasons.append(f"{label}: {txt}" if txt else f"{label} 기준 미달")
    blocked = (result == "blocked" or timeliness.get("pass") is False or fit.get("pass") is False
               or meta.get("pass") is False)
    return {"blocked": blocked,
            "timeliness": {"pass": timeliness.get("pass") is not False, "reason": str(timeliness.get("reason") or "")[:300]},
            "fit": {"pass": fit.get("pass") is not False, "reason": str(fit.get("reason") or "")[:300]},
            "meta": {"pass": meta.get("pass") is not False, "reason": str(meta.get("reason") or "")[:300]},
            "reasons": reasons}


def _llm_judge(job: dict, conf: dict, today: date, visual: dict, guidance: str = "") -> tuple[dict | None, str]:
    from mw_gemini import call_gemini, call_groq
    images_desc = ", ".join(f"{i['kind']}:{str(i['src'])[:80]}" for i in (visual.get("found") or []) if i.get("valid"))[:400]
    if visual.get("auto_scene") and not images_desc:
        images_desc = "A1 장면 이미지 자동 실사 소싱으로 확보(확보 이미지 0장)"
    prompt = MEETING_PROMPT.format(
        today=today.isoformat(),
        channel_name=conf.get("name") or job.get("channel_name") or job.get("channel") or "",
        target=conf.get("target") or "",
        topic=str(job.get("topic") or job.get("title") or job.get("slot_title") or "")[:300],
        memo=str(job.get("memo") or "")[:500] or "(없음)",
        link=str(job.get("link") or "")[:300] or "(없음)",
        images_desc=images_desc or "(없음)",
        visual_label=visual.get("label") or "",
        fit_criteria=((conf.get("meeting") or {}).get("fit_criteria") or fit_criteria_text()),
    )
    if str(job.get("publish_track") or "") == "shop23":
        # 12-17 3채널 맞춤 상품 쇼츠 기획 — 광고가 아닌 상품 정보 안내 톤(정보 3 : 상품 1)
        prompt += ("\n\n※ 이 소재는 등대지기·벡터 채널의 '상품 쇼츠'(3채널 맞춤 상품 쇼츠 기획)다 — "
                   "광고가 아닌 상품 정보 안내 톤(정보 3 : 상품 1 · 가격·할인·구매 유도 금지 · 마지막 1~2장면 상품 소개). "
                   "fit 은 이 상품 정보가 채널 타겟(라이더 / 40~70대 시니어)에게 유용한지로 판단하라 — 뉴스·정책 이슈 소재가 아니다.")
    _ck_ld = str(conf.get("key") or "")
    if _ck_ld == "lighthouse":
        prompt += ("\n\n[등대지기 판독 기준] 40~70대 시니어 전용 — 주제 축은 크게 복지(연금·지원금·일자리·복지주택 등 시니어 본인 실익)다. 주제 범위는 ① 복지(기초생활·주거급여·긴급복지·의료비·장기요양·복지주택·공공임대 등 전국 공통 제도) ② 지원금(기초연금·에너지바우처·통신비 감면·정부 지원금 신청) ③ 연금(국민연금·주택연금·퇴직연금·노후 준비) ④ 일자리(시니어 일자리·노인 일자리·재취업 지원) ⑤ 생활 경제(물가·금리·전기·가스·통신비·건강보험료) ⑥ 세금·공과금(연말정산·종합소득세·재산세·자동차세·공과금 감면)다. 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 전달해야 한다(제3자 기사 전달체·뉴스 요약체 금지). "
                   "단순 건강·운동·식단·다이어트 일반 기사(예: 식단·운동으로 당뇨 발병 위험 감소)는 blocked — 건강은 지원·제도(건강검진 지원·의료비 지원 등)로 연결될 때만 허용. "
                   "특정 시·군·구·읍면동 한정 모집·공고·지원(지자체 공고문)·지역 지원금은 blocked. 전국 제도라도 특정 지자체에서만 먼저 시행하는 지역 시범사업은 중앙부처·공공기관 공식 보도자료가 동반된 경우에만 허용. "
                   "단순한 내용(물 마셔라·날씨 등)·해법 없는 우울한 주제·젊은 층 주제·의료 진단·치료 지시·투자 추천도 blocked. "
                   + ("대본 구조는 다정한 해요체·짧은 단문(~입니다/~합니다 공고문체 금지), 4장면(30~45초·낭독 공백 제외 142~200자), 첫 3초 손익 훅(통계·제목형 금지)+첫 장면 핵심 숫자 1개, 영상 전체 숫자 ≤2개(날짜·기간 제외), ③ 실익·행동 1줄(자막), 마지막 장면 질문·구독이며 이미지는 장면마다 자체 뉴스 카드(인포그래픽·출처 표기)·card_facts 4줄로 구성한다. fit 은 이 범위·구조 기준으로 판정하라."
                      if news_visual_mode() == "card_only" else
                      "대본 구조는 다정한 해요체·짧은 단문(~입니다/~합니다 공고문체 금지), 한 화면 2줄 이하(한 줄 15~20자), 주변 안내 문구 2~3회, 첫 2초 숫자 훅, 마지막 2초 질문·구독이며 "
                      "이미지는 [앞: 인물 이미지] → [중간: 공식 이미지·자료] → [마지막: 인물 이미지] 구성을 기본 전제로 한다. fit 은 이 범위·구조 기준으로 판정하라."))
    elif _ck_ld == "vector" and str(job.get("publish_track") or "") != "shop23":
        prompt += ("\n\n[벡터 라이더 랩 판독 기준] 주제 3트랙 — A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈(배달 플랫폼 배민·배달의민족·쿠팡이츠·요기요·배달앱 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경과 라이더 안전·현장 수익 직결 이슈만) / C. 공감·썰 중 하나여야 한다. "
                   "배달·라이더와 직결되지 않는 일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 blocked. "
                   "화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')이어야 한다. "
                   + ("채널 성장·구독자·유튜버 메타 주제는 즉시 탈락. 3~4장면·20~25초(절대 35초 초과 금지)·공백 제외 108~124자, 현장감 있는 동료 말투(짧고 직설, 공감 먼저), 첫 3초 현장 불편·문제 1장면(기사 요약·헤드라인 금지), 영상 전체 숫자 ≤2개(날짜·기간 제외), 실전 대응·확인 포인트 1줄이 ③ text 첫 줄(3장면이면 ③ 마지막 장면), 배달 플랫폼 정책 변경 뉴스면 현장 라이더 입장의 현실적 우려 1줄도 대본에 넣어야 한다(없으면 fail · 사실 기반, 허위·비방 금지 · 출처 없는 집단 발언 귀속 금지), 장면 이미지는 자체 뉴스 카드(인포그래픽·출처 표기)·card_facts 3~4줄로 구성한다. fit 은 이 기준으로 판정하라."
                      if news_visual_mode() == "card_only" else
                      "채널 성장·구독자·유튜버 메타 주제는 즉시 탈락. 길이 20~25초(절대 35초 초과 금지)·공백 제외 108~124자, 현장감 있는 동료 말투(짧고 직설, 공감 먼저), "
                      "장면 이미지는 9:16 실사·한국 도시 거리·헬멧 쓴 라이더·한글 간판(그림체 금지)이며 첫 컷에 인물 이미지가 반드시 있어야 한다. fit 은 이 기준으로 판정하라."))
    if guidance:   # 2026-12-23: 최신 활성 채널 지침(topic·meeting) — 비어 있으면 프롬프트 원문 그대로
        prompt += "\n\n[채널 지침 — 최신 활성]\n" + guidance
    errors: list[str] = []
    for model in MEETING_MODELS:
        try:
            raw = call_gemini(model, MEETING_PERSONA, prompt)
            verdict = _parse_verdict(raw)
            if verdict:
                return verdict, f"gemini:{model}"
            errors.append(f"{model}: JSON 판정 없음")
        except Exception as error:  # noqa: BLE001 - 다음 모델로
            errors.append(f"{model}: {str(error)[:120]}")
            log("WARN", f"제작회의 판독 {model} 실패: {str(error)[:140]}")
    try:
        raw = call_groq(MEETING_PERSONA, prompt)
        verdict = _parse_verdict(raw)
        if verdict:
            return verdict, "groq"
        errors.append("groq: JSON 판정 없음")
    except Exception as error:  # noqa: BLE001
        errors.append(f"groq: {str(error)[:120]}")
    return None, " | ".join(errors)[:400]


# ---------------------------------------------------------------- 게이트 진입점
def run_production_meeting(db, job: dict, conf: dict, today: date | None = None) -> dict:
    """제작회의 게이트 — 반환 result 가 'pass' 일 때만 렌더링으로 넘긴다.
    
    반환값 구조:
    {
        "result": "pass"|"blocked",
        "reasons": [str],  # 불합격 사유 목록
        "checks": {  # 각 검사 항목 결과
            "valid_until": {"pass": bool, "value": str},
            "visual": {"pass": bool, "reason": str},
            "sourcing": {"pass": bool, "reason": str},
            "timeliness": {"pass": bool, "reason": str},
            "fit": {"pass": bool, "reason": str}
        },
        "channel": str,
        "channel_name": str,
        "product_id": str,  # 입력 job에서 추출
        "source_url": str,  # 입력 job에서 추출
        ... (기타 메타데이터)
    }
    """
    conf = conf or {}
    channel_key = str(conf.get("key") or job.get("channel") or "").strip()
    today = today or datetime.now(KST).date()
    checks: dict = {}
    # 2026-12-23: 최신 활성 채널 지침(topic·meeting) — 스위치 OFF·지침 없으면 ""(프롬프트 원문 그대로)
    _guidance_text, _guidance_version = "", 0
    try:
        from mw_channel_guidance import active as _cg_active, hint as _cg_hint
        _guidance_version = int((_cg_active(db, channel_key) or {}).get("version") or 0)
        _guidance_text = _cg_hint(db, channel_key, ("topic", "meeting"))
    except Exception:  # noqa: BLE001
        _guidance_text, _guidance_version = "", 0
    checks["guidance_version"] = _guidance_version
    reasons: list[str] = []
    is_cabinet = bool(str(job.get("cabinet_page_id") or "").strip())

    # ①-가 shop23 상품 상세 하드 게이트 — detail_status == 'full' 만 통과
    if str(job.get("publish_track") or "") == "shop23":
        text_prod = str(job.get("memo") or "") + " " + str(job.get("description") or "")
        m_slug = re.search(r"slug:\s*([A-Za-z0-9_\-]+)", text_prod)
        slug = m_slug.group(1) if m_slug else ""
        prod = {}
        if slug:
            try:
                rp = db.q("select detail_status, images, specs, selling_points, cost from public.commerce_products where slug = '" + slug.replace("'", "''") + "' limit 1")
                if isinstance(rp, list):
                    prod = rp[0] if rp else {}
            except Exception as error:  # noqa: BLE001
                log("WARN", f"shop23 상품 조회 실패 {slug}: {str(error)[:120]}")
        errs = []
        imgs = [str(x).strip() for x in (prod.get("images") or []) if str(x).strip()] if isinstance(prod.get("images"), (list, tuple)) else []
        if not slug:
            errs.append("상품 slug 없음(메모에 '(자체 허브 slug: ...)' 없음)")
        elif not prod:
            errs.append("commerce_products 에 slug 없음: " + slug)
        else:
            if str(prod.get("detail_status") or "") != "full":
                errs.append("상품 상세 미완비(detail_status=" + str(prod.get("detail_status") or "없음") + ") — 'full' 이어야 함")
            if not imgs: errs.append("실물 이미지 0장")
            if not prod.get("specs"): errs.append("specs 비어 있음")
            if not prod.get("selling_points"): errs.append("selling_points 비어 있음")
            if prod.get("cost") in (None, "", 0): errs.append("원가(cost) 미입력")
            job["cost"] = prod.get("cost")
        paths = []
        if not errs:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            paths = [os.path.join(root, p.replace("/", os.sep)) for p in imgs]
            paths = [p for p in paths if os.path.isfile(p)]
            if not paths: errs.append("상품 이미지 파일이 hub-img 에서 확인되지 않음")
        checks["product_detail"] = {"pass": not errs, "slug": slug, "detail_status": str(prod.get("detail_status") or ""), "images": imgs, "reason": "; ".join(errs) or "detail_status=full 확인"}
        if errs:
            reasons.append("shop23 상품 상세 미달 — " + "; ".join(errs))
        else:
            job["images"] = [{"src": p, "kind": "product"} for p in paths]

    # ① 유효기간 (하드 규칙) — valid_until·expires_at·deadline 이 오늘보다 이전이면 차단
    raw_valid = str(job.get("valid_until") or job.get("expires_at") or job.get("deadline") or "").strip()
    valid_until = _parse_date(raw_valid)
    if valid_until:
        ok = today <= valid_until
        checks["valid_until"] = {"pass": ok, "value": valid_until.isoformat(), "today": today.isoformat()}
        if not ok:
            reasons.append(f"유효기간 만료(valid_until={valid_until.isoformat()} · 오늘 {today.isoformat()})")
            if is_cabinet:
                from mw_a1_producer import _reject_cabinet_job
                _reject_cabinet_job(job, "유효기간 만료")

    # ② 시각 자료 (하드 규칙) — 채널별 요건
    visual = check_visual_assets(job, conf)
    checks["visual"] = {"pass": visual["pass"], "required_kind": visual["required_kind"],
                        "label": visual["label"], "reason": visual["reason"],
                        "auto_scene": visual["auto_scene"],
                        "card_required": bool(visual.get("card_required")),
                        "card_only": bool(visual.get("card_only")),
                        "found": [{"src": i["src"], "kind": i["kind"], "valid": i["valid"],
                                   "detail": i["detail"]} for i in (visual.get("found") or [])]}
    if not visual["pass"]:
        reasons.append(visual["reason"])
        if is_cabinet:
            from mw_a1_producer import _reject_cabinet_job
            _reject_cabinet_job(job, "실물 사진 확보 실패")

    # ②-b 소싱 결과가 소싱 규칙을 충족하는지(쇼핑 2채널: 상세페이지 풀 정보 4종)
    # 2026-12-28 CAB-2 v1.1: 캐비넷 출고 상품도 실측 스펙 ≥ min_specs(3)은 제작회의에서 확인한다('생략' 제거).
    #  blocked 사유에 specs 개수 + 원본 '스펙:' 라벨 유무를 함께 남겨 기재 부족(spec_missing)과 파싱 오탐(parse_empty)을 가른다.
    #  차단해도 _reject_cabinet_job(노션 탈락)은 부르지 않는다 — 스펙 부족은 파싱·기재 문제일 수 있어 정상 상품을 탈락시키지 않는다.
    if is_cabinet:
        pinfo = job.get("product_info") if isinstance(job.get("product_info"), dict) else {}
        raw_specs = pinfo.get("specs") if isinstance(pinfo.get("specs"), list) else []
        mins = 3
        specs = [str(x).strip() for x in raw_specs if str(x).strip()]
        try:
            from mw_channel_config import SHORTS_COMMON_REQ, SHORTS_PLACEHOLDER_MARKERS, SHORTS_SPEC_COPY_RE
            mins = int(SHORTS_COMMON_REQ.get("min_specs") or mins)
            specs = [x for x in specs if not any(m in x for m in SHORTS_PLACEHOLDER_MARKERS) and not SHORTS_SPEC_COPY_RE.match(x)]
        except Exception:  # noqa: BLE001 - 기준 상수를 못 읽으면 기본값(3)으로 센다
            pass
        spec_label = bool(pinfo.get("spec_label"))
        legacy_spec = "spec_label" not in pinfo   # 2026-12-28 CAB-4 v1.2: 라벨 키 없는 구형 스냅샷 — 라벨 유무 미상
        spec_ok = len(specs) >= mins
        label_known = spec_label or legacy_spec
        code = "" if spec_ok else ("parse_empty" if (label_known and not specs) else ("spec_short" if label_known else "spec_missing"))
        if spec_ok:
            src_reason = f"캐비넷 출고 상품 — 실측 스펙 {len(specs)}개(기준 {mins}개) 확인"
        elif code == "parse_empty":
            src_reason = (f"캐비넷 출고 상품 — 실측 스펙 부족({len(specs)}/{mins}) — 구형 스냅샷(spec_label 없음) · 파싱 오탐 의심(parse_empty)"
                          if legacy_spec else
                          f"캐비넷 출고 상품 — 실측 스펙 부족({len(specs)}/{mins}) — 원본에 '스펙:' 라벨 있음 · 파싱 오탐 의심(parse_empty)")
        elif code == "spec_short":
            src_reason = f"캐비넷 출고 상품 — 실측 스펙 부족({len(specs)}/{mins}) — '스펙:' 라벨 있음 · 항목 수 확인(spec_short)"
        else:
            src_reason = f"캐비넷 출고 상품 — 실측 스펙 부족({len(specs)}/{mins}) — 상세 정보에 '스펙:' 줄 기재 확인(spec_missing)"
        checks["sourcing"] = {"required": True, "pass": spec_ok, "skipped": "", "code": code,
                              "found": {"specs": len(specs), "min_specs": mins, "spec_label": spec_label},
                              "reason": src_reason}
        if not spec_ok:
            reasons.append(src_reason)
    else:
        sourcing = check_product_info(job, conf, visual)
        checks["sourcing"] = sourcing
        if sourcing.get("required") and not sourcing.get("pass"):
            reasons.append(sourcing.get("reason") or "소싱 규칙 미충족")

    # ②-c 2026-12-22: 눈깜빡 착시 도표(chart_type) 교차 편 중복 금지 — 하드 게이트(2026-12-24: 전체 공개 이력 기준으로 확대).
    #   전 종 소진 뒤의 LRU 재사용 1종은 produce_video가 job["recent_chart_types"]에서 빼고 넘긴다(job.get("chart_reuse")=True) — 그 경우만 같은 종류라도 통과.
    if channel_key == "nyunkkambbak" and str(job.get("chart_type") or "").strip():
        _ct = str(job.get("chart_type")).strip()
        _recent = [str(x) for x in (job.get("recent_chart_types") or []) if str(x).strip()]
        checks["chart_type"] = {"pass": _ct not in _recent, "chart_type": _ct, "recent": _recent,
                                "reuse": bool(job.get("chart_reuse"))}
        if _ct in _recent:
            reasons.append(f"착시 도표 종류 중복 — 이전에 이미 쓴 chart_type({_ct}) · 사용 이력 {', '.join(_recent)}")

    base = {"channel": channel_key, "channel_name": conf.get("name") or job.get("channel_name") or "",
            "topic": str(job.get("topic") or job.get("title") or job.get("slot_title") or "")[:150],
            "slot_key": str(job.get("slot_key") or ""), "checked_at": _now_text(),
            "today": today.isoformat(), "guidance_version": _guidance_version}

    if reasons:      # 하드 규칙에서 이미 차단 — LLM 호출 없이 끝낸다(토큰·비용 절약)
        log("INFO", f"제작회의 차단(하드 규칙): {base['channel_name']} · {base['topic'][:50]} — {reasons[0][:120]}")
        return {**base, "result": "blocked", "reasons": reasons, "checks": checks,
                "model": "rules", "stage": "rules"}

    if is_cabinet:  # 캐비넷 상품 — 하드 규칙 통과 시 LLM 시의성 판정 생략(대본 뒤 shop_script_fit_check 1회)
        return {**base, "result": "pass", "reasons": [], "checks": checks,
                "model": "cabinet_rules", "stage": "rules"}

    # ③ 시기·유행·시의성 + 채널 타겟·수익/조회 적합성 — LLM 판독
    if _guidance_text:
        verdict, model = _llm_judge(job, conf, today, visual, guidance=_guidance_text)
    else:   # 지침 없으면 기존 호출 그대로(기존 호출부·테스트 호환)
        verdict, model = _llm_judge(job, conf, today, visual)
    if verdict is None:
        reason = "제작회의 판독 불가(모델 호출 실패) — 보수적 차단: " + model[:200]
        checks["timeliness"] = {"pass": False, "reason": reason}
        checks["fit"] = {"pass": False, "reason": reason}
        log("WARN", f"제작회의 판독 불가 — 차단: {base['channel_name']} · {base['topic'][:50]}")
        return {**base, "result": "blocked", "reasons": [reason], "checks": checks,
                "model": "unavailable", "stage": "llm", "error": model[:300]}

    checks["timeliness"] = verdict["timeliness"]
    checks["fit"] = verdict["fit"]
    checks["meta"] = verdict.get("meta") or {"pass": True, "reason": ""}
    if verdict["blocked"]:
        reasons = verdict["reasons"] or ["제작회의 기준 미달"]
        log("INFO", f"제작회의 차단(LLM): {base['channel_name']} · {base['topic'][:50]} — {' / '.join(reasons)[:160]}")
        return {**base, "result": "blocked", "reasons": reasons, "checks": checks,
                "model": model, "stage": "llm"}
    log("INFO", f"제작회의 통과: {base['channel_name']} · {base['topic'][:50]} ({model})")
    return {**base, "result": "pass", "reasons": [], "checks": checks, "model": model, "stage": "llm"}


def meeting_summary(meeting: dict) -> str:
    """로그·노트용 한 줄 요약."""
    result = str((meeting or {}).get("result") or "")
    reasons = meeting.get("reasons") or []
    if result == "pass":
        return "제작회의 통과"
    return "제작회의 차단 — " + ("; ".join(str(r) for r in reasons)[:300] or "사유 없음")


SHOP_MEETING_PROMPT = """당신은 Lab Studio 쇼핑 숏츠의 제작 검토자입니다. 아래 상품 실사 사진(2~4장)과 대본을 보고
영상으로 자연스러운지만 가볍게 판정합니다. JSON 외 텍스트를 쓰지 마세요.
[채널] {channel_name} — {target}
[지금] {now_text} KST — 이 날짜의 월·계절을 기준으로 판정한다.
[상품] {topic}
[영상 훅(첫 3초 목표)] {hook}
[수요 근거(소구 이유)] {demand}
[사진 순서] {photo_desc}
[대본] {script}
점검 기준:
① script_flow — 4구간(①첫 2초 생활 고충 해결 훅 ②특징/스펙 ③'딱 하나 아쉬운 점' 1문장 ④가격·핵심 정리+구체 질문+구독과 좋아요)으로 이어지고, 각 장면 대본이 사진 순서와 맞는가? (사진이 4장 미만이면 ④구간은 ①구간 대표 사진 재사용 — 순환 배정이라 정상이다.) 공식몰 안내체('~구성되어 있습니다')면 문제.
② hook3s — 첫 3초(첫 장면)가 **지금 이 계절·생활 불편 + '이게 왜 필요한지' 공감 1문장**으로 시작되고, 위 [수요 근거(소구 이유)]·[영상 훅]이 대본·첫 3초·자막에 실제로 반영됐는가? 스펙 나열(크기·무게·소재·규격 숫자 — cm·kg·mAh·단·겹·개입 등)이나 상품명 나열로 시작하면 fail, 가격·개수 문구만 있고 고충 훅이 없으면 fail(개수·가격은 ④ 장면 본문 후반에 있으면 정상). 수요 근거의 내부 수치(검색량·경쟁강도·판매량·원가·마진)를 대본·자막에 인용하면 fail. [수요 근거]·[영상 훅] 중 (없음)인 항목은 반영 요구에서 제외하고 있는 항목만 반영 여부를 보며, 둘 다 없으면 계절·생활 불편 공감 1문장과 스펙 나열 금지로만 판정한다. 결과물 선공개(해결된 모습·절약)가 첫 장면에 있으면 가점.
③ photo_layout — 사진 배치·구도(상품 전체 보이기)가 영상에 어울리는가?
④ season_fit — 위 [지금] 날짜의 월·계절에 어울리는 소재·사용 맥락인지 확인한다(예: 겨울이면 방한·발열·실내 맥락, 비시즌 상품을 억지로 연결하지 않는다). 시즌에 맞지 않으면 result="blocked" 와 reasons 에 사유를 적고 checks.season_fit.pass=false 로 적는다.
①~③ 셋 다 통과이고 ④ 도 맞을 때만 result="pass". 하나라도 문제 있으면 result="blocked" 와 reasons.
출력 JSON 하나만(checks 4키 모두 필수 · season_fit 누락·hook3s 누락 시 차단): {{"result":"pass"|"blocked","checks":{{"script_flow":{{"pass":true,"reason":".."}},"hook3s":{{"pass":true,"reason":".."}},"photo_layout":{{"pass":true,"reason":".."}},"season_fit":{{"pass":true,"reason":".."}}}},"reasons":[]}}"""


def _parse_shop_verdict(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    result = str(data.get("result") or "").strip().lower()
    if result not in ("pass", "blocked"):
        return None
    checks = data.get("checks") if isinstance(data.get("checks"), dict) else {}
    out_checks = {}
    for key in ("script_flow", "photo_layout"):
        item = checks.get(key) if isinstance(checks.get(key), dict) else {}
        out_checks[key] = {"pass": item.get("pass") is not False, "reason": str(item.get("reason") or "")[:200]}
    # 2026-12-30 HK: hook3s 하드 파싱 게이트 — 첫 3초 스펙 나열 금지·계절/생활 불편 공감 훅·소구 이유 반영(checks.hook3s.pass 가 true 일 때만 통과)
    _hk = checks.get("hook3s") if isinstance(checks.get("hook3s"), dict) else None
    _hk_ok = bool(_hk) and _hk.get("pass") is True
    out_checks["hook3s"] = {"pass": _hk_ok, "reason": str((_hk or {}).get("reason") or "")[:200]}
    # 2026-12-29 SF-1: season_fit 하드 파싱 게이트 — checks.season_fit.pass 가 true 일 때만 통과(누락·false → 무조건 blocked)
    _sf = checks.get("season_fit") if isinstance(checks.get("season_fit"), dict) else None
    _sf_ok = bool(_sf) and _sf.get("pass") is True
    out_checks["season_fit"] = {"pass": _sf_ok, "reason": str((_sf or {}).get("reason") or "")[:200]}
    raw_reasons = data.get("reasons")
    reasons = [str(r)[:200] for r in raw_reasons if str(r).strip()] if isinstance(raw_reasons, list) else []
    blocked = result == "blocked" or any(v["pass"] is False for v in out_checks.values())
    if not _sf_ok and not any(r.startswith("season_fit:") for r in reasons):
        _sf_why = out_checks["season_fit"]["reason"] or ("시즌 부적합" if _sf else "판정 누락 — 보수적 차단")
        reasons.append("season_fit: " + _sf_why)
    if not _hk_ok and not any(r.startswith("hook3s:") for r in reasons):
        _hk_why = out_checks["hook3s"]["reason"] or ("첫 3초 스펙 나열·소구 이유 미반영" if _hk else "판정 누락 — 보수적 차단")
        reasons.append("hook3s: " + _hk_why)
    if blocked and not reasons:
        reasons = [f"{k}: {v['reason']}" if v["reason"] else k for k, v in out_checks.items() if not v["pass"]]
    return {"result": "blocked" if blocked else "pass", "checks": out_checks, "reasons": reasons}


def shop_script_fit_check(job: dict, conf: dict, script: dict, image_paths=None, hook: str = "", db=None) -> dict:
    """캐비넷 상품 대본 뒤 1회 라이트 판정 — 대본 흐름·3초 훅·사진 배치(JSON). 실패·판정 불가 → blocked/unavailable.

    2026-12-29 GL-1: db 가 있으면 채널 지침(topic·meeting)을 프롬프트 끝 1줄로 붙인다 — 캐비넷 상품은
    run_production_meeting 이 cabinet_rules 로 조기 반환해 meeting 지침이 갈 곳이 없었다.
    지침이 없거나 스위치 OFF·db 없음·조회 실패면 프롬프트 원문은 한 글자도 바뀌지 않는다.
    """
    from mw_gemini import call_gemini, call_groq
    conf = conf or {}
    channel_key = str(conf.get("key") or job.get("channel") or "").strip()
    topic = str(job.get("topic") or job.get("title") or job.get("slot_title") or "")[:150]
    scenes = (script or {}).get("scenes") or [] if isinstance(script, dict) else []
    narr = " / ".join(f"{i}. {str((s or {}).get('text') or '')} | {str((s or {}).get('tts') or '')}"
                      for i, s in enumerate(scenes, 1))[:1200]
    paths = [str(p) for p in (image_paths or []) if str(p or "").strip()]
    photo_desc = ", ".join(f"{i}번 {os.path.basename(p)}" for i, p in enumerate(paths, 1))[:400] or "(사진 없음)"
    # 2026-12-29 WC-9(뮤즈 TASK-395 필수 확인 → v1.1): 프롬프트에 [지금] 날짜·월 주입 — ④ season_fit 판정 기준
    prompt = SHOP_MEETING_PROMPT.format(
        channel_name=conf.get("name") or job.get("channel_name") or channel_key,
        target=conf.get("target") or "", topic=topic,
        hook=(str(hook or "").strip() or "(없음)")[:200],
        demand=(" ".join(str(job.get("sourcing_evidence") or "").split()).strip() or "(없음)")[:200],
        photo_desc=photo_desc, script=narr or "(대본 없음)", now_text=_now_text())
    # 2026-12-29 GL-1: 채널 지침(topic·meeting)을 프롬프트 끝 1줄로 붙임 — 지침 없으면 원문 그대로
    _cg_text = ""
    if db is not None:
        try:
            from mw_channel_guidance import hint as _cg_hint
            _cg_text = _cg_hint(db, channel_key, ("topic", "meeting")) or ""
        except Exception as _cg_err:  # noqa: BLE001 — 지침 조회 실패가 기존 판정을 막지 않는다
            _cg_text = ""
            log("WARN", f"쇼핑 제작회의 지침 조회 실패({channel_key}): {str(_cg_err)[:120]}")
    if _cg_text:
        prompt += ("\n[채널 지침 — 지난 퇴출 영상 평가에서 나온 제작 기준. 이 판정은 아래 대본·훅·사진만 보므로 "
                   "지침 중 대본·자막·훅·사진에서 확인할 수 있는 부분에만 반영한다. 조인 자료(가격·배송비·원산지 확인표 등)처럼 "
                   "이 프롬프트에 없는 자료를 요구하는 항목은 소싱 단계에서 이미 확인한 것으로 보고 이 판정만으로 차단하지 않는다. "
                   "출력 JSON 형식은 그대로 지킨다]\n" + _cg_text)
    base = {"channel": channel_key, "channel_name": conf.get("name") or job.get("channel_name") or "",
            "topic": topic, "slot_key": str(job.get("slot_key") or ""), "checked_at": _now_text(),
            "guidance_injected": bool(_cg_text)}
    def _shop_fit_result(verdict: dict, model_name: str) -> dict:
        # 2026-12-29 SF-1: 통과·차단 모두 INFO 로그 + 시즌 판정 결과를 함께 남긴다
        _sf_ok = bool(((verdict.get("checks") or {}).get("season_fit") or {}).get("pass"))
        if verdict.get("result") == "pass":
            log("INFO", f"제작회의 통과(대본·훅·사진·시즌): {base['channel_name']} · {base['topic'][:50]} "
                        f"({model_name}) · season_fit=pass")
        else:
            log("INFO", f"제작회의 차단(대본·훅·사진·시즌): {base['channel_name']} · {base['topic'][:50]} — "
                        f"{' / '.join(str(r) for r in (verdict.get('reasons') or []))[:160]} ({model_name}) · "
                        f"season_fit={'pass' if _sf_ok else 'fail'}")
        return {**base, "result": verdict["result"], "reasons": verdict["reasons"],
                "checks": verdict["checks"], "model": model_name, "stage": "shop_script"}

    errors: list[str] = []
    for model in MEETING_MODELS:
        try:
            raw = call_gemini(model, MEETING_PERSONA, prompt)
            verdict = _parse_shop_verdict(raw)
            if verdict:
                return _shop_fit_result(verdict, f"gemini:{model}")
            errors.append(f"{model}: JSON 판정 없음")
        except Exception as error:  # noqa: BLE001 - 다음 모델로
            errors.append(f"{model}: {str(error)[:120]}")
            log("WARN", f"쇼핑 대본 판정 {model} 실패: {str(error)[:140]}")
    try:
        raw = call_groq(MEETING_PERSONA, prompt)
        verdict = _parse_shop_verdict(raw)
        if verdict:
            return _shop_fit_result(verdict, "groq")
        errors.append("groq: JSON 판정 없음")
    except Exception as error:  # noqa: BLE001
        errors.append(f"groq: {str(error)[:120]}")
    log("INFO", f"제작회의 차단(판정 불가): {base['channel_name']} · {base['topic'][:50]} — {' | '.join(errors)[:160]}")
    return {**base, "result": "blocked", "reasons": ["쇼핑 대본 판정 불가 — " + " | ".join(errors)[:200]],
            "checks": {}, "model": "unavailable", "stage": "shop_script"}
