# -*- coding: utf-8 -*-
"""mw_gemini.py — Gemini / Groq 호출·JSON 헬퍼 (텍스트·영상·조사 보고용).

연결: mw_prompts(generate) · mw_task_report(generate_task_report) · mw_handle(QuotaBlocked)
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from mw_core import UA, log

# ---------------------------------------------------------------- 모델 호출
def http_json(url: str, payload: dict, headers: dict, timeout: int = 60, retries: int = 3,
              retry_429: bool = True, retry_delay: float = 1.5):
    data = json.dumps(payload).encode()
    last = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, method="POST")
        for key, value in headers.items():
            req.add_header(key, value)
        req.add_header("User-Agent", UA)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read(400).decode("utf-8", "replace")
            last = f"HTTP {error.code}: {detail}"
            if error.code in (429, 500, 502, 503, 504):
                # 429(무료 한도)는 같은 모델을 다시 두드려도 같다 — 대화 호출은 바로 다음 모델로 넘긴다.
                if error.code == 429 and not retry_429:
                    raise RuntimeError(last) from None
                if attempt + 1 < attempts:
                    time.sleep(retry_delay * (attempt + 1))
                continue
            raise RuntimeError(last) from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last = f"network: {error}"
            if attempt + 1 < attempts:
                time.sleep(retry_delay * (attempt + 1))
    raise RuntimeError(last or "unknown error")


def call_gemini(model: str, persona: str, user_text: str) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": 0.55, "maxOutputTokens": 1200},
    }
    # 대화 답장: 429(한도)은 바로 실패→다음 모델 폴백, 5xx·네트워크만 1회 재시도(총 25초 상한).
    data = http_json(url, payload, {}, timeout=25, retries=2, retry_429=False, retry_delay=0.5)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini 빈 응답")
    return text.strip()


GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")


class QuotaBlocked(RuntimeError):
    """Gemini 무료 한도(429) — 재시도해도 이번엔 안 되므로 정직하게 답하고 멈춘다."""


QUOTA_NOTE = ("지금 Gemini 무료 한도(영상 입력)에 걸려 영상을 직접 보지 못했습니다. "
              "한도가 풀린 뒤 링크만 다시 보내주시면 바로 요약해 드리고, "
              "급하시면 영상 설명·자막을 글로 주시면 그걸로 적용 포인트를 정리하겠습니다.")
MARK_COOLDOWN_MIN = 15   # 한도에 걸린 뒤 이 시간 동안은 영상 호출을 건너뛴다


def call_groq(persona: str, user_text: str) -> str:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY 없음")
    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "system", "content": persona},
                     {"role": "user", "content": user_text}],
        "temperature": 0.6,
        "max_tokens": 1200,
        "reasoning_effort": "low",
    }
    data = http_json("https://api.groq.com/openai/v1/chat/completions", payload,
                     {"Authorization": "Bearer " + key}, timeout=25, retries=2, retry_429=False, retry_delay=0.5)
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        raise RuntimeError(f"groq 응답 형식 이상: {str(data)[:200]}")
    if not text or not text.strip():
        raise RuntimeError("groq 빈 응답")
    return text.strip()

# 지시 조사 보고용 모델/토큰 상수 (mw_task_report 가 사용)
TASK_REPORT_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
TASK_REPORT_MAX_TOKENS = 2600


def call_gemini_video(model: str, persona: str, user_text: str, video_url: str,
                      timeout: int = 180) -> str:
    """Gemini에 유튜브 URL을 file_data로 직접 넘겨 영상을 보게 한다(공식 지원 방식)."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [
            {"file_data": {"file_uri": video_url}},
            {"text": user_text},
        ]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 4096},
    }
    data = http_json(url, payload, {}, timeout=timeout, retries=1)
    try:
        candidate = data["candidates"][0]
        parts = candidate["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini(영상) 응답 형식 이상: {str(data)[:200]}")
    if candidate.get("finishReason") == "MAX_TOKENS":
        log("WARN", f"gemini(영상) {model} 응답이 토큰 한도에서 잘림")
    if not text.strip():
        raise RuntimeError("gemini(영상) 빈 응답")
    return text.strip()


def call_gemini_images(model: str, persona: str, user_text: str, image_paths, timeout: int = 60) -> str:
    """상품 실사 사진(로컬 경로)을 inline_data 로 함께 보여 주고 Gemini 텍스트 응답을 받는다."""
    import base64
    import io
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    parts = []
    for p in (image_paths or []):
        try:
            from PIL import Image
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((640, 640), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=72)
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode("ascii")}})
        except Exception:
            continue
    if not parts:
        raise RuntimeError("사진 없음")
    parts.append({"text": user_text})
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.5, "maxOutputTokens": 1600},
    }
    data = http_json(url, payload, {}, timeout=timeout, retries=2, retry_429=False, retry_delay=0.8)
    try:
        ps = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in ps if not part.get("thought"))
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini(사진) 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini(사진) 빈 응답")
    return text.strip()


def call_gemini_report(model: str, persona: str, user_text: str,
                       search: bool = False) -> tuple[str, list[str]]:
    """조사 보고용 Gemini 호출 — 보고서 분량(maxOutputTokens 2600), 선택적으로 Google Search 그라운딩."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": TASK_REPORT_MAX_TOKENS},
    }
    if search:
        payload["tools"] = [{"google_search": {}}]
    data = http_json(url, payload, {}, timeout=150, retries=1)  # 한도 429 는 빨리 다음 후보로
    try:
        cand = data["candidates"][0]
        parts = cand.get("content", {}).get("parts", []) or []
        text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"gemini 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini 빈 응답")
    sources: list[str] = []
    if search:
        meta = cand.get("groundingMetadata") or {}
        for chunk in meta.get("groundingChunks") or []:
            web = (chunk or {}).get("web") or {}
            uri = str(web.get("uri") or "").strip()
            if uri and uri not in sources:
                sources.append(uri)
    return text.strip(), sources
