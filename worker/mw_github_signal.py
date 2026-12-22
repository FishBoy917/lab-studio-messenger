# -*- coding: utf-8 -*-
"""mw_github_signal.py — 전직원 GitHub 비상 신호 파일({agent}-queue.txt) 경량 감시 모듈

· 대상(5명): mark, grok, tori, rogi, cody  (모아는 별도 moa-queue.txt 사용 — 이 모듈에서 건드리지 않음)
· 저장소 루트의 공개 신호 파일 `{agent}-queue.txt` 를 GitHub Contents API
  (`Accept: application/vnd.github.raw`, 캐시 우회 `?ref=main`)로 읽는다.
  API가 실패(레이트 리밋·일시 오류)하면 공개 raw URL로 1회 폴백한다.
· 공개 저장소이므로 파일에는 0/1 같은 짧은 숫자 신호만 둔다(비밀·개인정보·업무 본문 금지).
· 기존 워커 루틴에는 자동 연결하지 않는다(opt-in). 비상 시 워커에서 명시 호출한다.
· 표준 라이브러리만 사용한다.

CLI:
  python3 worker/mw_github_signal.py --check   # 5명 공개 URL 즉시 실측 출력 (exit 0)
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.request

GITHUB_SIGNAL_AGENTS = ("mark", "grok", "tori", "rogi", "cody")
GITHUB_SIGNAL_REPO = os.environ.get("GITHUB_SIGNAL_REPO", "FishBoy917/lab-studio-messenger")
GITHUB_SIGNAL_BRANCH = os.environ.get("GITHUB_SIGNAL_BRANCH", "main")
GITHUB_SIGNAL_TIMEOUT = 10
GITHUB_SIGNAL_UA = "lab-studio-gh-signal/1.0"
_AGENT_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_API_BASE = "https://api.github.com/repos/{repo}/contents/{path}?ref={branch}"
_RAW_BASE = "https://raw.githubusercontent.com/{repo}/{branch}/{path}"


def _normalize_agent(agent):
    """에이전트 이름을 소문자로 정규화. 형식이 이상하면 None."""
    if agent is None:
        return None
    name = str(agent).strip().lower()
    if not _AGENT_RE.match(name):
        return None
    return name


def signal_path(agent):
    """저장소 루트 기준 신호 파일 경로 (예: 'mark-queue.txt')."""
    return f"{agent}-queue.txt"


def signal_url(agent, use_api=True):
    """공개 신호 파일 URL."""
    path = signal_path(agent)
    if use_api:
        return _API_BASE.format(repo=GITHUB_SIGNAL_REPO, path=path, branch=GITHUB_SIGNAL_BRANCH)
    return _RAW_BASE.format(repo=GITHUB_SIGNAL_REPO, branch=GITHUB_SIGNAL_BRANCH, path=path)


def _http_get(url, headers=None, timeout=GITHUB_SIGNAL_TIMEOUT):
    """HTTP GET 후 본문 bytes 반환. 200이 아니면 None. 네트워크 예외는 호출부에서 처리."""
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", None)
        if status is None and hasattr(resp, "getcode"):
            status = resp.getcode()
        if status is not None and status != 200:
            return None
        return resp.read()


def _parse_signal(raw):
    """응답 본문을 신호 문자열로 파싱. 빈 값·오류는 None.

    - 보통은 Accept: raw 로 받은 평문(예: '0\\n', ' 1 \\n') → 앞뒤 공백 제거.
    - 헤더가 무시되어 Contents API JSON({'content': base64})이 오면 base64 디코드.
    """
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8", "replace")
        except Exception:
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except Exception:
            return None
        if not isinstance(data, dict) or not data.get("content"):
            return None
        try:
            text = base64.b64decode(data.get("content") or "").decode("utf-8", "replace").strip()
        except Exception:
            return None
    return text or None


def fetch_signal(agent, timeout=GITHUB_SIGNAL_TIMEOUT, use_api=True):
    """`{agent}-queue.txt` 내용을 읽어 앞뒤 공백 제거 후 반환. 실패·미등록 에이전트는 None.

    예외를 밖으로 던지지 않는다.
    """
    name = _normalize_agent(agent)
    if name is None or name not in GITHUB_SIGNAL_AGENTS:
        return None

    base_headers = {"User-Agent": GITHUB_SIGNAL_UA, "Cache-Control": "no-cache"}
    if use_api:
        headers = dict(base_headers)
        headers["Accept"] = "application/vnd.github.raw"
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            raw = _http_get(signal_url(name, use_api=True), headers, timeout)
        except Exception:
            raw = None
        if raw is None:
            # API 실패(레이트 리밋·권한·일시 오류) → 공개 raw URL 1회 폴백
            return fetch_signal(name, timeout=timeout, use_api=False)
        return _parse_signal(raw)

    try:
        raw = _http_get(signal_url(name, use_api=False), base_headers, timeout)
    except Exception:
        return None
    return _parse_signal(raw)


def poll_pending_signals(agents=GITHUB_SIGNAL_AGENTS, fetcher=fetch_signal):
    """'0'이 아닌(활성화된) 직원만 {'agent': '값'} dict 로 반환.

    · None/빈 값/예외는 안전하게 무시한다.
    · 미등록 에이전트는 건너뛴다.
    """
    active = {}
    for agent in agents or ():
        name = _normalize_agent(agent)
        if name is None or name not in GITHUB_SIGNAL_AGENTS:
            continue
        try:
            value = fetcher(name)
        except Exception:
            continue
        if value is None:
            continue
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", "replace")
            except Exception:
                continue
        value = str(value).strip()
        if not value or value == "0":
            continue
        active[name] = value
    return active


def format_signal_status(signals):
    """활성 신호 dict 를 사람이 읽기 쉬운 한글 1줄 요약으로."""
    if not signals:
        return "GitHub 비상 신호: 대기 없음 (5명 전원 0)"
    parts = ", ".join(f"{name}={value}" for name, value in signals.items())
    return f"GitHub 비상 신호: {len(signals)}명 대기 중 ({parts})"


def _check_once():
    """--check: 5명 공개 URL 실측 출력 (항상 exit 0)."""
    print(f"[mw_github_signal] repo={GITHUB_SIGNAL_REPO} branch={GITHUB_SIGNAL_BRANCH}")
    for agent in GITHUB_SIGNAL_AGENTS:
        raw_value = fetch_signal(agent, use_api=False)
        api_value = fetch_signal(agent, use_api=True)
        ok = (raw_value == "0" and api_value == "0")
        print(f"  {agent:5s} {signal_url(agent, use_api=False)} -> raw={raw_value!r} api={api_value!r} [{'OK' if ok else 'FAIL'}]")
    signals = poll_pending_signals()
    print(format_signal_status(signals))
    return 0


if __name__ == "__main__":
    if "--check" in sys.argv[1:]:
        sys.exit(_check_once())
    print("usage: python3 worker/mw_github_signal.py --check")
    sys.exit(0)
