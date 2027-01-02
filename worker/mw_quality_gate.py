# -*- coding: utf-8 -*-
"""mw_quality_gate.py — 공통 품질 게이트(PRE-IMG + POST-PG4) qg-v1 (2027-01-02).

설계 근거: specs/2027-01-02-공통-품질-게이트-PRE-IMG-PG4-최소안전스펙-v1.0.md
  · 마크 자문: reports/2027-01-02-공통-품질-게이트-마크-자문-v1.0.md
  · 뮤즈 TASK-574 조건부 합의: reports/2027-01-02-공통-품질-게이트-뮤즈-검토-TASK-574.md

구성
  ① PRE-IMG-GATE  : 생성 전 원본 사진 1장 → Gemini Vision 글자 전사·bbox 1회 → **판정은 코드가 한다**
                    ("읽히는 글자 1개 이상 또는 사람 얼굴 클로즈업 → `0원` 모션 motion_only 우회").
                    높이·면적 임계는 쓰지 않는다(기록용 근거값만). 429/오류 → motion_only(fail-safe).
  ② POST-PG4-GATE : 생성 후 클립 1개 → **5장 1회 호출**(9:16 입력본 + 1·4·7초 프레임 + 하단 전체 스트립 크롭)
                    → 6종 검사(가짜 로고·글자 번짐/뒤집힘·구조 변형·기형·크롭·밤↔낮 색감 단절).
                    위반 1건↑ = fail(→ replace_clip_motion) · 판정 불가 = unavailable(→ hold, fail-closed).
  ③ motion_fallback_argv : 실패 클립 0원 원본 모션 대체 ffmpeg argv
                    (`shorts_assembler.py` zoompan 식 재사용 · 1080×1920 · 24fps · 8초 · 무음). 실행은 하지 않는다.
  ④ annotate_scene_images : 6채널 연결점 — gate_enabled()일 때만 장면별 PRE 판정값(ai_video_ok) 기록.
  ⑤ clip_set_decision / GateStreak : 건 단위 처리(3클립 중 2개↑ 대체 → hold/0원 + 알림 · 연속 3클립 unavailable → 중단).

원칙
  · 표준 라이브러리 + PIL 만. DB·스케줄러 호출 없음. 키는 mw_gemini.gemini_key("mark") 재사용.
  · 플래그 QUALITY_GATE_ENABLED 기본 `0`(OFF) — `1|true|on` 일 때만 Gemini 를 부른다.
    OFF면 pre_img_gate 는 {decision:"ai_video", skipped:true, reason:"gate_off"} 즉시 반환(호출 0·비용 0),
    post_pg4_gate 는 호출자가 부르지 않는다(방어적으로 불려도 skip — Gemini 호출 0).
  · API 키·base64 원문은 로그·반환값에 남기지 않는다.
  · CLI(회귀 검증용): python worker/mw_quality_gate.py pre <img> [--json out.json]
                      python worker/mw_quality_gate.py post <clip> --ref <img> [--json out.json]
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

GATE_VERSION = "qg-v1"
PRE_PROMPT_VERSION = "pre-v1"
PRE_SHOP_PROMPT_VERSION = "pre-shop-v1"   # 2027-01-02 FLOW — 쇼핑 2채널 전용 PRE 세분화(QG_PRE_SHOP=1 일 때만)
POST_PG4_PROMPT_VERSION = "pg4-v1"
POST_PG4_V2_PROMPT_VERSION = "pg4-v2"     # 2027-01-02 FLOW — ⑦ product_detail 추가(쇼핑 클립 · check_set="pg4-v2")

# 기존 GEMINI_VIDEO_MODELS 와 같은 체인(1순위 → 429/오류 시 다음 모델)
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
POST_CHECK_KEYS = ("new_logo", "text_damage", "structure_change", "person_deformity", "crop_cut", "color_jump")
POST_CHECK_KEYS_V2 = POST_CHECK_KEYS + ("product_detail",)
POST_CHECK_SETS = {"pg4-v1": POST_CHECK_KEYS, "pg4-v2": POST_CHECK_KEYS_V2}
SHOP_CHANNELS = ("comma", "commafinds")
PRE_SHOP_FLAG = "QG_PRE_SHOP"
DEFAULT_FRAMES = (1.0, 4.0, 7.0)
DEFAULT_API_BASE = "https://generativelanguage.googleapis.com"
FLAG_NAME = "QUALITY_GATE_ENABLED"
UA_FALLBACK = "lab-studio-messenger-worker/1.0 (+https://fishboy917.github.io/lab-studio-messenger/)"
TRUTHY = ("1", "true", "on")

# shorts_assembler.py L813-820 의 zoompan 식 재사용 — 0원 원본 모션 대체
ZOOM_STEP = "min(1+0.00035*on,1.10)"
ZOOM_FILTER = ("zoompan=z='" + ZOOM_STEP + "':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'")

DEFAULT_POLICY = {
    "enabled": None,              # None → 환경변수 QUALITY_GATE_ENABLED(기본 0). True/False → 강제(CLI·시험용)
    "models": GEMINI_MODELS,
    "temperature": 0.1,
    "max_output_tokens": 900,
    "timeout_s": 120,
    "retry_delays": (1.5, 3.0),   # 429·5xx·타임아웃·JSON 오류 시 백오프 2회(총 3시도 = 모델 체인 3종)
    "max_long_side": 1280,        # 이미지 전처리: 긴 변 ≤1280px
    "jpeg_quality": 85,
    "frames": DEFAULT_FRAMES,     # POST 프레임 추출 시각(초)
    "crop_bottom_ratio": 0.30,    # 하단 전체 스트립 크롭: 프레임 높이의 하단 30%
    "crop_upscale": 2,            # 720×384 → 1440×768 (2배 업스케일)
    "ffmpeg": "ffmpeg",
    "api_base": None,             # None → env QUALITY_GATE_API_BASE or DEFAULT_API_BASE (시험용 스텁 주소)
    "keep_dir": None,             # None → tempfile.mkdtemp. 지정하면 프레임·크롭 파일 보관
    "transport": None,            # 시험용 주입: (url, payload, headers, timeout) -> dict
    "sleep": None,                # 시험용 주입: sleep(seconds)
}

# 2027-01-02 FLOW — 쇼핑 전용 PRE(pre-shop-v1): 상품 자체 라벨(on_product=true)은 통과 · 배경 글자·사람 클로즈업·판정 불가는 motion_only
PRE_SHOP_PROMPT = (
    "너는 쇼핑 상품 사진의 AI 영상 생성 전 소재 검사 담당자다. 이 사진 1장에서 AI 영상 생성기(이미지→영상)가 "
    "글자를 다시 그리다 망가뜨릴 수 있는 '읽히는 글자'를 찾아 전사하고, 그 글자가 상품 자체에 인쇄된 라벨·로고인지 "
    "배경의 간판·배너·워터마크인지 구분만 한다. 판정·추천은 하지 않는다.\n"
    "사진 안에서 사람이 읽을 수 있는 글자를 모두 찾아 각각:\n"
    "- str: 사진에서 읽히는 글자 그대로(읽을 수 없으면 빈 문자열)\n"
    "- readable: 사람이 읽을 수 있으면 true, 흐릿하거나 잘려 못 읽으면 false\n"
    "- kind: product_label | sign | pool_floor | banner | logo | watermark 중 하나\n"
    "- on_product: 그 글자가 상품(제품) 자체의 라벨·인쇄·각인·패키지 문구면 true, 배경 간판·배너·워터마크·바닥 글자면 false\n"
    "- bbox: [x0,y0,x1,y1] 0~1000 정규화 좌표(좌상단 원점)\n"
    "사람 얼굴이 화면을 크게 차지하는 클로즈업이면 person_closeup 을 true 로 둔다.\n"
    "사진에 실제로 보이는 글자만 적는다 — 무늬·빛 반사·물결처럼 글자로 읽히지 않는 것은 text_items 에 넣지 않는다.\n"
    "반드시 JSON 하나만 답하라(설명문 금지): "
    '{"has_text":true|false,"text_items":[{"str":"","readable":true,"kind":"product_label","on_product":true,"bbox":[0,0,0,0]}],'
    '"person_closeup":false,"notes":""}'
)

PRE_PROMPT = (
    "너는 AI 영상 생성 전 소재 검사 담당자다. 이 사진 1장에서 AI 영상 생성기(이미지→영상)가 글자를 다시 그리다 "
    "망가뜨릴 수 있는 '읽히는 글자'를 찾아 전사만 한다. 판정·추천은 하지 않는다.\n"
    "사진 안에서 사람이 읽을 수 있는 글자(간판·배너·로고·바닥 글자·워터마크·표지 등)를 모두 찾아 각각:\n"
    "- str: 사진에서 읽히는 글자 그대로(읽을 수 없으면 빈 문자열)\n"
    "- readable: 사람이 읽을 수 있으면 true, 흐릿하거나 잘려 못 읽으면 false\n"
    "- kind: sign | pool_floor | banner | logo | watermark 중 하나\n"
    "- bbox: [x0,y0,x1,y1] 0~1000 정규화 좌표(좌상단 원점)\n"
    "사람 얼굴이 화면을 크게 차지하는 클로즈업이면 person_closeup 을 true 로 둔다.\n"
    "사진에 실제로 보이는 글자만 적는다 — 무늬·빛 반사·물결처럼 글자로 읽히지 않는 것은 text_items 에 넣지 않는다.\n"
    "반드시 JSON 하나만 답하라(설명문 금지): "
    '{"has_text":true|false,"text_items":[{"str":"","readable":true,"kind":"sign","bbox":[0,0,0,0]}],'
    '"person_closeup":false,"notes":""}'
)

POST_PROMPT = (
    "너는 쇼핑 전단지 영상의 프레임 품질 검수자다. 이미지 1은 AI 영상 생성기(Veo)에 넣은 '입력 원본'(9:16 가공본, 정답), "
    "이미지 2~4는 생성된 8초 클립의 1·4·7초 프레임, 이미지 5는 1초 프레임 하단 30% 전체 폭 확대 크롭(작은 글자·가짜 로고 확인용)이다. "
    "이 클립은 원본 사진과 같은 장소를 천천히 비추는 영상이므로, 카메라 이동에 따른 시점·구도·사람 위치 차이는 위반이 아니다. "
    "원본과 대조해 아래 6가지를 각각 판정하라. "
    "① new_logo: 원본에 없던 새 로고·상표·워터마크 글자가 화면(특히 모서리·하단)에 새로 생겼는가 — 원본에 있던 간판 주변의 색·장식 변화는 여기서 제외 "
    "② text_damage: 원본에 있던 글자가 번지거나 뒤집히거나 다른 글자로 바뀌었는가 "
    "③ structure_change: 건물·풀·슬라이드 등 주요 시설이 통째로 추가·삭제되거나 다른 시설로 바뀌었는가 — 같은 장소·시설의 미세한 배치·모양 차이는 위반 아님 "
    "④ person_deformity: 사람·얼굴·손가락·발이 기형인가 "
    "⑤ crop_cut: 상품·시설이 과도하게 잘렸나 "
    "⑥ color_jump: 프레임 간 밤↔낮 색감·밝기 단절이 큰가. "
    "위반이 하나라도 있으면 그 항목의 pass 를 false 로 하고 fail_count 에는 pass=false 항목 수를 적는다. "
    "evidence 는 한국어로 짧게 적는다. 반드시 JSON 하나만(설명문 금지): "
    '{"checks":{"new_logo":{"pass":true,"evidence":""},"text_damage":{"pass":true,"evidence":""},'
    '"structure_change":{"pass":true,"evidence":""},"person_deformity":{"pass":true,"evidence":""},'
    '"crop_cut":{"pass":true,"evidence":""},"color_jump":{"pass":true,"evidence":""}},'
    '"overall":"pass|fail","fail_count":0,"notes":""}'
)

# 2027-01-02 FLOW — POST-PG4 v2(⑦ product_detail): 쇼핑 클립은 '상품 자체 고정'이 핵심 → 로고·라벨·지퍼·단추·패턴·질감 왜곡 검사 추가
POST_PROMPT_V2 = (
    "너는 AI 영상 생성기(Veo)로 만든 클립의 프레임 품질 검수자다. 이미지 1은 생성기에 넣은 '입력 원본'(정답), "
    "이미지 2~4는 생성된 8초 클립의 1·4·7초 프레임, 이미지 5는 1초 프레임 하단 30% 전체 폭 확대 크롭(작은 글자·가짜 로고 확인용)이다. "
    "이 클립은 원본 사진의 피사체(상품 또는 장소)를 천천히 비추는 영상이므로, 카메라 이동에 따른 시점·구도·사람 위치·빛·물결의 자연스러운 변화는 위반이 아니다. "
    "원본과 대조해 아래 7가지를 각각 판정하라. "
    "① new_logo: 원본에 없던 새 로고·상표·워터마크 글자가 화면(특히 모서리·하단)에 새로 생겼는가 "
    "② text_damage: 원본에 있던 글자(상품 라벨·인쇄 포함)가 번지거나 뒤집히거나 다른 글자로 바뀌었는가 — 원본에 있던 간판 주변의 색·장식 변화는 제외 "
    "③ structure_change: 피사체(상품 또는 장소의 주요 시설)가 통째로 추가·삭제되거나 다른 물건·다른 시설로 교체되었는가 "
    "— 같은 장소·시설의 미세한 배치·모양·조명·사람 위치·수면 변화는 위반 아님 "
    "④ person_deformity: 사람·얼굴·손가락·발이 기형인가 "
    "⑤ crop_cut: 피사체(상품 또는 장소 전체)가 과도하게 잘려 화면에서 빠졌나 "
    "⑥ color_jump: 프레임 간 밤↔낮 색감·밝기 단절이 큰가 "
    "⑦ product_detail: 상품(제품) 클립이면 로고·라벨 글자·지퍼·단추·패턴·질감이 원본과 달라졌는가 — 장소(리조트·워터파크 등)를 비추는 클립이면 원본의 주요 시설(건물·풀·슬라이드)이 그대로 있는지만 보고, 조명·물결·사람·질감 차이는 위반으로 보지 않는다. "
    "중요: ③·⑦ 은 같은 물건·같은 장소인지만 본다. 카메라 각도·조명·시간대·사람·물결·부분 가림으로 달라 보이는 것은 위반이 아니다(예: 밤 항공샷 워터파크에서 조명·수면·사람 위치가 달라 보여도 같은 풀·슬라이드·건물이 있으면 ③⑦ 모두 pass). "
    "위반이 하나라도 있으면 그 항목의 pass 를 false 로 하고 fail_count 에는 pass=false 항목 수를 적는다. "
    "evidence 는 한국어로 짧게 적는다. 반드시 JSON 하나만(설명문 금지): "
    '{"checks":{"new_logo":{"pass":true,"evidence":""},"text_damage":{"pass":true,"evidence":""},'
    '"structure_change":{"pass":true,"evidence":""},"person_deformity":{"pass":true,"evidence":""},'
    '"crop_cut":{"pass":true,"evidence":""},"color_jump":{"pass":true,"evidence":""},'
    '"product_detail":{"pass":true,"evidence":""}},'
    '"overall":"pass|fail","fail_count":0,"notes":""}'
)


class GateHttpError(RuntimeError):
    """HTTP/네트워크 오류 — code 0 은 타임아웃·네트워크."""

    def __init__(self, message: str = "", code: int = 0):
        super().__init__(message)
        self.code = int(code or 0)


class GatePayloadError(ValueError):
    """응답 본문·JSON 파싱 오류(재시도 대상)."""


# ---------------------------------------------------------------- 플래그 · 정책
def gate_enabled(policy: dict | None = None) -> bool:
    """QUALITY_GATE_ENABLED 기본 0(OFF). 1|true|on 일 때만 켜진다."""
    if isinstance(policy, dict) and policy.get("enabled") is not None:
        value = policy.get("enabled")
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in TRUTHY
    return str(os.environ.get(FLAG_NAME, "0") or "0").strip().lower() in TRUTHY


def pre_shop_enabled(policy: dict | None = None) -> bool:
    """QG_PRE_SHOP 기본 0(OFF). 1|true|on 이면 쇼핑 2채널 후보 컷에만 pre-shop-v1(pre_img_gate shop=True)."""
    if isinstance(policy, dict) and policy.get("pre_shop") is not None:
        value = policy.get("pre_shop")
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in TRUTHY
    return str(os.environ.get(PRE_SHOP_FLAG, "0") or "0").strip().lower() in TRUTHY


def shop_check_set(channel: str = "") -> str:
    """쇼핑 2채널이면 pg4-v2(7종 · ⑦ product_detail), 그 외 pg4-v1(6종)."""
    return "pg4-v2" if str(channel or "") in SHOP_CHANNELS else "pg4-v1"


def _load_policy(policy: dict | None = None) -> dict:
    pol = dict(DEFAULT_POLICY)
    if isinstance(policy, dict):
        for key, value in policy.items():
            if value is not None:
                pol[key] = value
    return pol


# ---------------------------------------------------------------- Gemini 호출(재시도·모델 체인)
def _api_key() -> str:
    key = ""
    try:
        import mw_gemini  # 같은 worker 디렉터리 — gemini_key("mark") = GEMINI_API_KEY_MARK 우선
        key = (mw_gemini.gemini_key("mark") or "").strip()
    except Exception:  # noqa: BLE001 - 단독 실행(자체점검) 시 환경변수 폴백
        key = ""
    if not key:
        key = (os.environ.get("GEMINI_API_KEY_MARK") or os.environ.get("GEMINI_API_KEY") or "").strip()
    return key


def _user_agent() -> str:
    return UA_FALLBACK


def _api_base(policy: dict) -> str:
    base = policy.get("api_base") or os.environ.get("QUALITY_GATE_API_BASE") or DEFAULT_API_BASE
    return str(base).rstrip("/")


def _usage(data: dict) -> dict:
    usage = data.get("usageMetadata") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return {"in": 0, "out": 0}

    def _int(v) -> int:
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return 0

    return {"in": _int(usage.get("promptTokenCount")), "out": _int(usage.get("candidatesTokenCount"))}


def _response_text(data: dict) -> str:
    if not isinstance(data, dict):
        raise GatePayloadError("response not object")
    cands = data.get("candidates")
    if not isinstance(cands, list) or not cands:
        feedback = data.get("promptFeedback")
        if feedback:
            raise GatePayloadError("prompt blocked: " + str(feedback)[:120])
        raise GatePayloadError("no candidates")
    content = cands[0].get("content") if isinstance(cands[0], dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list):
        raise GatePayloadError("no parts")
    return "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()


def _parse_json_text(text: str):
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        return json.loads(raw)
    except Exception as error:  # noqa: BLE001
        raise GatePayloadError("json parse: " + str(error)[:100]) from None


def _transport_post(url: str, payload: dict, headers: dict, timeout: int, policy: dict) -> dict:
    fn = policy.get("transport")
    if callable(fn):
        return fn(url, payload, headers, timeout)
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read(300).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        raise GateHttpError(f"HTTP {error.code}: {detail[:160]}", code=error.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise GateHttpError(f"network: {error}", code=0) from None
    try:
        return json.loads(body) if body.strip() else {}
    except Exception as error:  # noqa: BLE001
        raise GatePayloadError("response envelope json: " + str(error)[:100]) from None


def _gemini_call(parts: list, policy: dict, validator=None) -> dict:
    """1회 논리 호출: 모델 체인 + 재시도(백오프 1.5s·3s). JSON 파싱·스키마 검증 실패도 재시도한다.

    validator(data_dict) -> 정규화 값 | None(스키마 위반 → 재시도 뒤 unavailable).
    """
    models = tuple(policy.get("models") or GEMINI_MODELS) or GEMINI_MODELS
    delays = tuple(policy.get("retry_delays") or ())
    schedule = policy.get("sleep") or time.sleep
    key = _api_key()
    t0 = time.time()
    tokens = {"in": 0, "out": 0}
    retries = 0
    used_model = models[0]
    if not key:
        return {"ok": False, "data": None, "validated": None, "text": "", "model": used_model, "tokens": tokens,
                "elapsed_s": 0.0, "retries": 0, "error": "missing_api_key"}
    max_attempts = max(1, len(delays) + 1)
    attempt = 0
    last_err = ""
    while attempt < max_attempts:
        model = models[min(attempt, len(models) - 1)]
        used_model = model
        url = f"{_api_base(policy)}/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": float(policy.get("temperature", 0.1)),
                "maxOutputTokens": int(policy.get("max_output_tokens", 900)),
                "responseMimeType": "application/json",
            },
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": key, "User-Agent": _user_agent()}
        retryable = True
        try:
            data = _transport_post(url, payload, headers, int(policy.get("timeout_s", 120)), policy)
            usage = _usage(data)
            tokens["in"] += usage["in"]
            tokens["out"] += usage["out"]
            text = _response_text(data)
            if not text:
                raise GatePayloadError("empty response text")
            parsed = _parse_json_text(text)
            if not isinstance(parsed, dict):
                raise GatePayloadError("json not object")
            validated = None
            if validator is not None:
                validated = validator(parsed)
                if validated is None:
                    raise GatePayloadError("invalid payload schema")
            return {"ok": True, "data": parsed, "validated": validated, "text": text, "model": model, "tokens": tokens,
                    "elapsed_s": round(time.time() - t0, 2), "retries": retries, "error": ""}
        except GatePayloadError as error:
            last_err = str(error)[:240]
        except GateHttpError as error:
            last_err = str(error)[:240]
            retryable = error.code in (0, 404, 429, 500, 502, 503, 504)
        except Exception as error:  # noqa: BLE001
            last_err = f"{type(error).__name__}: {str(error)[:200]}"
        attempt += 1
        if not retryable or attempt >= max_attempts:
            break
        retries += 1
        delay = 0.0
        if delays:
            delay = float(delays[min(attempt - 1, len(delays) - 1)])
        if delay > 0:
            schedule(delay)
    return {"ok": False, "data": None, "validated": None, "text": "", "model": used_model, "tokens": tokens,
            "elapsed_s": round(time.time() - t0, 2), "retries": retries, "error": last_err or "unknown error"}


# ---------------------------------------------------------------- 이미지 전처리
def _preprocess_image(path, *, max_long_side: int = 1280, jpeg_quality: int = 85):
    """RGB 변환 · 긴 변 ≤1280px 축소(비율 유지) · JPEG q85. (원본 크기와 무관하게 토큰 동일)"""
    with Image.open(str(path)) as im:
        im = im.convert("RGB")
        width, height = im.size
        longest = max(width, height)
        if longest > int(max_long_side):
            scale = float(max_long_side) / float(longest)
            im = im.resize((max(1, int(round(width * scale))), max(1, int(round(height * scale)))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=int(jpeg_quality), optimize=True)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def _img_part(raw: bytes) -> dict:
    return {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(raw).decode("ascii")}}


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _bbox_metrics(items: list) -> tuple[float, float]:
    """기록용 근거값 — 0~1000 정규화 bbox 의 합계 면적% · 최대 높이%. (판정에는 쓰지 않는다)"""
    area = 0.0
    max_h = 0.0
    for it in items or []:
        bbox = it.get("bbox") if isinstance(it, dict) else None
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4):
            continue
        try:
            x0, y0, x1, y1 = [float(v) for v in bbox]
        except (TypeError, ValueError):
            continue
        w = abs(x1 - x0)
        h = abs(y1 - y0)
        area += (w * h) / 10000.0
        max_h = max(max_h, h / 10.0)
    return round(min(100.0, area), 3), round(max_h, 2)


# ---------------------------------------------------------------- PRE-IMG-GATE
def _pre_result(base: dict, *, decision: str, verdict: str, reason: str, items=None,
                text_area_pct: float = 0.0, max_text_h_pct: float = 0.0, person_closeup: bool = False,
                meta: dict | None = None, skipped: bool = False) -> dict:
    out = {
        "gate_version": GATE_VERSION,
        "prompt_version": PRE_PROMPT_VERSION,
        "decision": decision,
        "verdict": verdict,
        "text_items": list(items or []),
        "text_area_pct": float(text_area_pct),
        "max_text_h_pct": float(max_text_h_pct),
        "person_closeup": bool(person_closeup),
        "reason": str(reason or ""),
        "skipped": bool(skipped),
        "model": "",
        "tokens": {"in": 0, "out": 0},
        "elapsed_s": 0.0,
        "retries": 0,
        "input_sha256": "",
    }
    out.update(base)
    if meta:
        out.update(meta)
    return out


def _norm_bbox(value) -> list:
    """0~1000 정규화 bbox — 모델이 [[x0,y0,x1,y1]]처럼 한 겹 더 감싸 보내도 펁쳐서 [x0,y0,x1,y1] 로 정규화."""
    if isinstance(value, (list, tuple)) and len(value) == 1 and isinstance(value[0], (list, tuple)):
        value = value[0]
    if isinstance(value, (list, tuple)) and len(value) == 4:
        out = []
        for v in value:
            try:
                out.append(float(v))
            except (TypeError, ValueError):
                return []
        return out
    return []


def _parse_pre_payload(data) -> tuple[list, bool] | None:
    """PRE JSON 검증 — text_items(list) · person_closeup(bool) 필수. 아니면 None(→ unavailable)."""
    if not isinstance(data, dict):
        return None
    raw_items = data.get("text_items")
    if not isinstance(raw_items, list):
        return None
    person_closeup = data.get("person_closeup")
    if not isinstance(person_closeup, bool):
        return None
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            return None
        text = it.get("str")
        items.append({
            "str": "" if text is None else str(text),
            "readable": it.get("readable"),
            "kind": "" if it.get("kind") is None else str(it.get("kind")),
            "bbox": _norm_bbox(it.get("bbox")),
        })
    return items, person_closeup


def _parse_pre_payload_shop(data):
    """pre-shop-v1 JSON 검증 — text_items(list · 각 항목 on_product 선택) · person_closeup(bool) 필수."""
    if not isinstance(data, dict):
        return None
    raw_items = data.get("text_items")
    if not isinstance(raw_items, list):
        return None
    person_closeup = data.get("person_closeup")
    if not isinstance(person_closeup, bool):
        return None
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            return None
        text = it.get("str")
        on_product = it.get("on_product")
        if not isinstance(on_product, bool):
            on_product = None          # 판정 불가 → 읽히는 글자면 motion_only(fail-safe)
        items.append({
            "str": "" if text is None else str(text),
            "readable": it.get("readable"),
            "kind": "" if it.get("kind") is None else str(it.get("kind")),
            "on_product": on_product,
            "bbox": _norm_bbox(it.get("bbox")),
        })
    return items, person_closeup


def pre_img_gate(image_path, *, channel: str = "", policy: dict | None = None, shop: bool | None = None) -> dict:
    """PRE-IMG-GATE — 생성 전 원본 사진 1장.

    (기본 pre-v1) decision = "motion_only" ⟺ 읽히는 text_items ≥1 또는 person_closeup is True → 0원 모션 우회.
    (pre-shop-v1 · QG_PRE_SHOP=1 이고 쇼핑 2채널일 때만) 읽히는 글자가 모두 상품 자체 라벨(on_product=true)이면 ai_video,
      배경 간판·배너·워터마크(on_product is not True) 1개 이상·person_closeup·판정 불가 → motion_only.
    판정 불가(429·5xx·타임아웃·JSON/스키마 오류) → verdict "unavailable", decision "motion_only"(fail-safe).
    """
    pol = _load_policy(policy)
    base = {"channel": str(channel or ""), "image_path": str(image_path)}
    use_shop = bool(pre_shop_enabled(pol) and str(channel or "") in SHOP_CHANNELS) if shop is None else bool(shop)
    if not gate_enabled(pol):
        return _pre_result(base, decision="ai_video", verdict="pass", reason="gate_off", skipped=True,
                           meta={"prompt_version": (PRE_SHOP_PROMPT_VERSION if use_shop else PRE_PROMPT_VERSION)})
    try:
        raw, sha = _preprocess_image(image_path, max_long_side=int(pol["max_long_side"]),
                                     jpeg_quality=int(pol["jpeg_quality"]))
    except Exception as error:  # noqa: BLE001
        return _pre_result(base, decision="motion_only", verdict="unavailable",
                           reason=f"unavailable: image_error {type(error).__name__}: {str(error)[:120]}",
                           meta={"prompt_version": (PRE_SHOP_PROMPT_VERSION if use_shop else PRE_PROMPT_VERSION)})
    parts = [_img_part(raw), {"text": (PRE_SHOP_PROMPT if use_shop else PRE_PROMPT)}]
    res = _gemini_call(parts, pol, validator=(_parse_pre_payload_shop if use_shop else _parse_pre_payload))
    meta = {"model": res["model"], "tokens": res["tokens"], "elapsed_s": res["elapsed_s"],
            "retries": res["retries"], "input_sha256": sha,
            "prompt_version": (PRE_SHOP_PROMPT_VERSION if use_shop else PRE_PROMPT_VERSION)}
    if not res["ok"]:
        return _pre_result(base, decision="motion_only", verdict="unavailable",
                           reason="unavailable: " + (res["error"] or "call_failed"), meta=meta)
    items, person_closeup = res["validated"]
    # 판정은 코드가 한다: 전사 글자가 있고 readable 이 False 가 아닌 항목만 읽히는 글자로 본다.
    readable_items = [
        it for it in items
        if str(it.get("str") or "").strip() and it.get("readable") is not False
    ]
    area_pct, max_h_pct = _bbox_metrics(readable_items)
    if use_shop:
        off_product = [it for it in readable_items if it.get("on_product") is not True]
        decision = "motion_only" if (person_closeup is True or off_product) else "ai_video"
        if off_product:
            verdict = "block"
            sample = ", ".join(f"{str(it.get('str'))[:24]}({it.get('kind') or 'text'})" for it in off_product[:4])
            reason = "off_product_text: " + sample
        elif person_closeup is True:
            verdict = "block"
            reason = "person_closeup"
        elif readable_items:
            verdict = "pass"
            reason = "on_product_label_only"
        else:
            verdict = "pass"
            reason = "no_readable_text"
    else:
        decision = "motion_only" if (readable_items or person_closeup is True) else "ai_video"
        if readable_items:
            verdict = "block"
            sample = ", ".join(f"{str(it.get('str'))[:24]}({it.get('kind') or 'text'})" for it in readable_items[:4])
            reason = "readable_text: " + sample
        elif person_closeup is True:
            verdict = "block"
            reason = "person_closeup"
        else:
            verdict = "pass"
            reason = "no_readable_text"
    return _pre_result(base, decision=decision, verdict=verdict, reason=reason, items=readable_items,
                       text_area_pct=area_pct, max_text_h_pct=max_h_pct, person_closeup=person_closeup, meta=meta)


# ---------------------------------------------------------------- POST-PG4-GATE
def _post_result(base: dict, *, verdict: str, action: str, gen_type: str, checks=None, fail_count: int = 0,
                 meta: dict | None = None, reason: str = "", skipped: bool = False, extra: dict | None = None) -> dict:
    out = {
        "gate_version": GATE_VERSION,
        "prompt_version": POST_PG4_PROMPT_VERSION,
        "verdict": verdict,
        "checks": dict(checks or {}),
        "fail_count": int(fail_count or 0),
        "action": action,
        "gen_type": gen_type,
        "model": "",
        "tokens": {"in": 0, "out": 0},
        "elapsed_s": 0.0,
        "retries": 0,
        "input_sha256": "",
        "crop_sha256": "",
        "reason": str(reason or ""),
        "skipped": bool(skipped),
    }
    out.update(base)
    if meta:
        out.update(meta)
    if extra:
        out.update(extra)
    return out


def _parse_post_payload(data, keys=None):
    """POST JSON 검증 — check_set 항목(기본 6종 · pg4-v2 7종) 각각 {pass: bool, evidence} · fail_count int 필수. 아니면 None(→ unavailable)."""
    keys = tuple(keys or POST_CHECK_KEYS)
    if not isinstance(data, dict):
        return None
    raw_checks = data.get("checks")
    if not isinstance(raw_checks, dict):
        return None
    fail_count = data.get("fail_count")
    if isinstance(fail_count, bool) or not isinstance(fail_count, int):
        return None
    checks = {}
    for key in keys:
        item = raw_checks.get(key)
        if not isinstance(item, dict):
            return None
        passed = item.get("pass")
        if not isinstance(passed, bool):
            return None
        checks[key] = {"pass": passed, "evidence": "" if item.get("evidence") is None else str(item.get("evidence"))[:300]}
    return checks, fail_count, str(data.get("overall") or ""), str(data.get("notes") or "")[:300]


def _extract_frame(clip_path, at: float, out_path: Path, ffmpeg: str) -> None:
    cmd = [ffmpeg, "-y", "-v", "error", "-ss", ("%g" % float(at)), "-i", str(clip_path),
           "-frames:v", "1", "-q:v", "2", str(out_path)]
    run = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=90)
    if run.returncode != 0 or not out_path.is_file() or out_path.stat().st_size <= 0:
        detail = ((run.stderr or run.stdout or "") or "").strip()[-200:]
        raise RuntimeError(f"ffmpeg frame extract failed t={at}: {detail}")


def _crop_bottom_strip(frame_path, out_path: Path, *, ratio: float = 0.30, upscale: int = 2):
    """1초 프레임 하단 30%·전체 폭 스트립 크롭 → (필요 시) 2배 업스케일 → JPEG 저장. (원본 crop 픽셀 기준)"""
    with Image.open(str(frame_path)) as im:
        im = im.convert("RGB")
        width, height = im.size
        top = int(round(height * (1.0 - float(ratio))))
        crop = im.crop((0, top, width, height))
        if int(upscale) > 1:
            crop = crop.resize((crop.width * int(upscale), crop.height * int(upscale)), Image.LANCZOS)
        crop.save(str(out_path), "JPEG", quality=92, optimize=True)
        size = [width, height]
        crop_size = [crop.width, crop.height]
    raw = Path(out_path).read_bytes()
    return raw, hashlib.sha256(raw).hexdigest(), size, crop_size


def post_pg4_gate(clip_path, ref_image, *, frames=None, policy: dict | None = None, check_set: str | None = None) -> dict:
    """POST-PG4-GATE — 생성 후 클립 검수(5장 1회 호출).

    입력: ref_image(생성기에 넣은 9:16 가공본) + frames(1·4·7초) + 1초 프레임 하단 전체 스트립 크롭.
    check_set: "pg4-v1"(기본 · 6종) | "pg4-v2"(7종 · ⑦ product_detail — 쇼핑 클립). policy['check_set'] 로도 지정.
    verdict/action: pass → ready(ai) · fail → replace_clip_motion(post_motion_fallback)
                    unavailable → hold(fail-closed). 위반 1건 이상(조건부 포함) = fail.
    """
    pol = _load_policy(policy)
    frame_times = tuple(float(t) for t in (frames if frames is not None else pol.get("frames") or DEFAULT_FRAMES))
    cs = str(check_set or (policy if isinstance(policy, dict) else {}).get("check_set") or "pg4-v1").strip()
    if cs not in POST_CHECK_SETS:
        cs = "pg4-v1"
    keys = POST_CHECK_SETS[cs]
    prompt = POST_PROMPT_V2 if cs == "pg4-v2" else POST_PROMPT
    prompt_version = POST_PG4_V2_PROMPT_VERSION if cs == "pg4-v2" else POST_PG4_PROMPT_VERSION
    extra_meta = {"prompt_version": prompt_version, "check_set": cs, "check_keys": list(keys)}
    base = {"clip_path": str(clip_path), "ref_image": str(ref_image), "frames_s": list(frame_times)}
    if not gate_enabled(pol):
        return _post_result(base, verdict="skipped", action="ready", gen_type="",
                            reason="gate_off", skipped=True, meta=extra_meta)
    work_dir = pol.get("keep_dir")
    if work_dir:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        work = Path(work_dir)
    else:
        work = Path(tempfile.mkdtemp(prefix="qg_post_"))
    meta = {"frames_paths": [], "crop_path": "", "frames_image_size": [], "crop_size": []}
    try:
        # 1) 1·4·7초 프레임 추출(720×1280 원해상도 유지 — 전처리는 축소만 하므로 그대로 통과)
        frame_paths = []
        for at in frame_times:
            out = work / f"t{('%g' % at).replace('.', '_')}s.jpg"
            _extract_frame(clip_path, at, out, str(pol.get("ffmpeg") or "ffmpeg"))
            frame_paths.append(out)
        # 2) 하단 전체 스트립 크롭(1초 = 첫 프레임)
        crop_path = work / "crop_bottom.jpg"
        _crop_raw, crop_sha, frame_size, crop_size = _crop_bottom_strip(
            frame_paths[0], crop_path, ratio=float(pol["crop_bottom_ratio"]), upscale=int(pol["crop_upscale"]))
        meta.update({"frames_paths": [str(p) for p in frame_paths], "crop_path": str(crop_path),
                     "frames_image_size": frame_size, "crop_size": crop_size, "crop_sha256": crop_sha})
        # 3) 전처리(긴 변 ≤1280 · JPEG q85) → [ref, t1, t4, t7, crop] + 프롬프트 1회 호출
        paths = [ref_image] + frame_paths + [crop_path]
        parts = []
        hasher = hashlib.sha256()
        for p in paths:
            raw, _sha = _preprocess_image(p, max_long_side=int(pol["max_long_side"]),
                                          jpeg_quality=int(pol["jpeg_quality"]))
            hasher.update(raw)
            parts.append(_img_part(raw))
        input_sha = hasher.hexdigest()
        parts.append({"text": prompt})
        meta["input_sha256"] = input_sha
    except Exception as error:  # noqa: BLE001 — 프레임 추출·이미지 오류 → 판정 불가(hold)
        return _post_result(base, verdict="unavailable", action="hold", gen_type="",
                            reason=f"unavailable: input_error {type(error).__name__}: {str(error)[:140]}",
                            meta={**meta, **extra_meta})

    res = _gemini_call(parts, pol, validator=lambda d: _parse_post_payload(d, keys))
    meta.update({"model": res["model"], "tokens": res["tokens"], "elapsed_s": res["elapsed_s"],
                 "retries": res["retries"], "input_sha256": input_sha, **extra_meta})
    if not res["ok"]:
        return _post_result(base, verdict="unavailable", action="hold", gen_type="",
                            reason="unavailable: " + (res["error"] or "call_failed"), meta=meta,
                            extra={"raw_excerpt": (res["text"] or "")[:240]})
    checks, model_fail_count, overall_model, notes_model = res["validated"]
    computed_fail = sum(1 for key in keys if checks[key]["pass"] is False)
    if computed_fail == 0 and model_fail_count == 0:
        verdict, action, gen_type = "pass", "ready", "ai"
        fail_count = 0
        reason = f"all_{len(keys)}_checks_pass"
    else:
        verdict, action, gen_type = "fail", "replace_clip_motion", "post_motion_fallback"
        fail_count = computed_fail if computed_fail > 0 else model_fail_count
        failed_keys = [key for key in keys if checks[key]["pass"] is False]
        reason = "violation: " + ",".join(failed_keys) if failed_keys else "violation: fail_count>0"
    extra = {"overall_model": overall_model, "notes_model": notes_model,
             "fail_count_mismatch": bool(computed_fail != model_fail_count),
             "check_set": cs, "check_keys": list(keys)}
    return _post_result(base, verdict=verdict, action=action, gen_type=gen_type, checks=checks,
                        fail_count=fail_count, meta=meta, reason=reason, extra=extra)


# ---------------------------------------------------------------- 0원 모션 대체 (argv만 · 실행 안 함)
def motion_fallback_argv(image_path, out_path, *, seconds: float = 8, fps: int = 24) -> list[str]:
    """실패 클립만 0원 원본 모션으로 대체할 ffmpeg argv — 1080×1920 · 24fps · 8초 · 무음 mp4.

    shorts_assembler.py L813-820 zoompan 식(`min(1+0.00035*on,1.10)`) 재사용. 이 함수는 argv만 만든다.
    """
    fps = int(fps)
    seconds = float(seconds)
    vf = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
          f"fps={fps},format=yuv420p,"
          + ZOOM_FILTER + f":d=1:s=1080x1920:fps={fps}")
    return ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(fps), "-i", str(image_path),
            "-t", f"{seconds:.3f}", "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-r", str(fps), str(out_path)]


# ---------------------------------------------------------------- 연결점 · 건 단위 처리
def annotate_scene_images(images, channel: str = "", policy: dict | None = None) -> dict:
    """6채널 연결점(render_video 의 ensure_scene_images 직후) — gate_enabled()일 때만 장면별 PRE 판정값 기록.

    images_meta[i]["ai_video_ok"] = True(ai_video) / False(motion_only). 이미 판정된 항목은 다시 부르지 않는다.
    기본 OFF면 아무것도 하지 않는다(호출 0·비용 0·동작 변화 0).
    """
    pol = _load_policy(policy)
    if not images or not gate_enabled(pol):
        return {"skipped": True, "reason": "gate_off", "checked": 0}
    checked = 0
    for row in images:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("ai_video_ok"), bool):
            continue
        path = str(row.get("path") or "").strip()
        if not path or not Path(path).is_file():
            continue
        res = pre_img_gate(path, channel=channel, policy=pol)
        row["ai_video_ok"] = bool(res.get("decision") == "ai_video")
        row["pre_gate"] = {
            "gate_version": res.get("gate_version"), "prompt_version": res.get("prompt_version"),
            "verdict": res.get("verdict"), "decision": res.get("decision"),
            "reason": str(res.get("reason") or "")[:120], "model": res.get("model"),
            "text_area_pct": res.get("text_area_pct"), "max_text_h_pct": res.get("max_text_h_pct"),
            "person_closeup": res.get("person_closeup"), "skipped": bool(res.get("skipped")),
        }
        checked += 1
    return {"skipped": False, "reason": "", "checked": checked}


def clip_set_decision(results: list, *, total_clips: int | None = None) -> dict:
    """건 단위(클립 묶음) 처리 판정 — 뮤즈 TASK-574.

    · 통과(pass→ready)  : full → 풀영상
    · 1클립 대체(fail)  : partial_replace → 부분 대체(대체 클립 수 = replaced)
    · 3클립 중 2개↑ 대체: 부분 대체 게시 금지 → hold + 루다 알림 (전부 대체면 zero_motion 0원 전환 + 알림)
    · 하나라도 hold     : 건 hold + 알림
    """
    results = [r for r in (results or []) if isinstance(r, dict)]
    total = int(total_clips) if total_clips else len(results)
    ready = sum(1 for r in results if r.get("action") == "ready")
    replaced = sum(1 for r in results if r.get("action") == "replace_clip_motion")
    held = sum(1 for r in results if r.get("action") == "hold")
    missing = max(0, total - len(results))
    if held > 0 or missing > 0:
        decision = "hold"
    elif replaced == 0:
        decision = "full"
    elif total <= 1:
        decision = "zero_motion"
    elif replaced >= total:
        decision = "zero_motion"
    elif replaced >= 2:
        decision = "hold"
    else:
        decision = "partial_replace"
    bucket = {"full": "full_video", "partial_replace": "partial_replace",
              "zero_motion": "zero_motion", "hold": "hold"}[decision]
    return {
        "decision": decision,
        "bucket": bucket,
        "hold": decision == "hold",
        "notify": decision in ("hold", "zero_motion"),
        "total": total,
        "ready": ready,
        "replaced": replaced,
        "held": held,
        "missing": missing,
    }


class GateStreak:
    """클립 unavailable 연속 횟수 추적 — 연속 3건이면 호출자가 나머지 클립 생성을 멈추고 루다에게 알린다."""

    def __init__(self, limit: int = 3):
        self.limit = max(1, int(limit))
        self.consecutive = 0
        self.total_unavailable = 0

    def record(self, verdict: str) -> dict:
        value = str(verdict or "").strip().lower()
        if value == "unavailable":
            self.consecutive += 1
            self.total_unavailable += 1
        elif value == "skipped":
            pass
        else:
            self.consecutive = 0
        stop = self.consecutive >= self.limit
        return {"consecutive": self.consecutive, "stop": stop, "notify": stop,
                "total_unavailable": self.total_unavailable}


# ---------------------------------------------------------------- CLI (회귀 검증용)
def _cli(argv=None) -> int:
    parser = argparse.ArgumentParser(description="공통 품질 게이트 CLI — 회귀 검증용(플래그 무시하고 실행)")
    sub = parser.add_subparsers(dest="mode", required=True)
    p_pre = sub.add_parser("pre", help="PRE-IMG-GATE (원본 사진 1장)")
    p_pre.add_argument("image")
    p_pre.add_argument("--channel", default="")
    p_pre.add_argument("--json", dest="json_path", default="")
    p_pre.add_argument("--keep-dir", default="")
    p_post = sub.add_parser("post", help="POST-PG4-GATE (클립 + 9:16 참조 이미지)")
    p_post.add_argument("clip")
    p_post.add_argument("--ref", required=True)
    p_post.add_argument("--frames", default="1,4,7")
    p_post.add_argument("--json", dest="json_path", default="")
    p_post.add_argument("--keep-dir", default="")
    args = parser.parse_args(argv)
    policy = {"enabled": True}
    if getattr(args, "keep_dir", ""):
        policy["keep_dir"] = args.keep_dir
    if args.mode == "pre":
        result = pre_img_gate(args.image, channel=args.channel, policy=policy)
    else:
        try:
            frames = tuple(float(x) for x in str(args.frames).split(",") if str(x).strip())
        except ValueError:
            parser.error("--frames 는 쉼표로 구분한 초 목록(예: 1,4,7)")
        result = post_pg4_gate(args.clip, args.ref, frames=frames or DEFAULT_FRAMES, policy=policy)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    print(text)
    if getattr(args, "json_path", ""):
        Path(args.json_path).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    sys.exit(_cli())

