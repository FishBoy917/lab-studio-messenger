# -*- coding: utf-8 -*-
"""selfcheck_github_signal.py — 전직원 GitHub 비상 신호 모듈 자체 점검 (2026-12-22)

`python3 worker/selfcheck_github_signal.py` 로 실행한다.
(② 실제 네트워크 실측은 `--offline` 옵션으로 건너뛸 수 있다.)

① 모의(mock) fetcher 단위 테스트 (네트워크 없음)
   - 전원 0 → {}
   - mark="1", rogi="1" → {"mark": "1", "rogi": "1"}
   - 네트워크 오류/None → 안전 무시
   - 미등록 에이전트 예외 처리 (None 반환, 네트워크 호출 없음)
   - 공백/개행 " 1 \\n" 파싱 정상
   - Contents API 요청 헤더(Accept: application/vnd.github.raw)·`?ref=main` 확인
   - API 실패 → raw URL 폴백, JSON(base64) 응답 폴백
② 실제 네트워크 실측: 5개 `{agent}-queue.txt` 공개 URL(인증 없이 HTTP GET) 모두 '0'

통과 → OK · exit 0 / 실패 → FAIL 목록 · exit 1
"""
import base64
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mw_github_signal as G  # noqa: E402

fails = []
passed = 0


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class _Resp:
    def __init__(self, body, status=200):
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _with_urlopen(fake, fn):
    """G.urllib.request.urlopen 을 fake 로 잠시 교체하고 fn() 실행 후 복원."""
    orig = urllib.request.urlopen
    urllib.request.urlopen = fake
    try:
        return fn()
    finally:
        urllib.request.urlopen = orig


# ---------------------------------------------------------------- ① 모의 fetcher
check("agents constant", G.GITHUB_SIGNAL_AGENTS == ("mark", "grok", "tori", "rogi", "cody"), str(G.GITHUB_SIGNAL_AGENTS))
check("moa not included", "moa" not in G.GITHUB_SIGNAL_AGENTS)
check("api url path", G.signal_url("mark", use_api=True).endswith("/contents/mark-queue.txt?ref=main"), G.signal_url("mark"))
check("raw url path", G.signal_url("mark", use_api=False).endswith("/main/mark-queue.txt"), G.signal_url("mark", use_api=False))

# ① 전원 0 → {}
check("all zero -> {}", G.poll_pending_signals(fetcher=lambda a: "0") == {})

# ② mark=1, rogi=1 → {"mark": "1", "rogi": "1"}
_mock_vals = {"mark": "1", "grok": "0", "tori": "0", "rogi": "1", "cody": "0"}
check("mark+rogi active", G.poll_pending_signals(fetcher=lambda a: _mock_vals.get(a)) == {"mark": "1", "rogi": "1"})


# ③ 네트워크 오류/None → 안전 무시
def _flaky_fetcher(agent):
    if agent == "mark":
        return "1"
    if agent == "grok":
        return None
    if agent == "tori":
        raise OSError("network down")
    if agent == "rogi":
        return " 0 \n"
    return " 1 \n"


check("none/error ignored", G.poll_pending_signals(fetcher=_flaky_fetcher) == {"mark": "1", "cody": "1"})


def _all_bad(agent):
    if agent in ("mark", "rogi"):
        return None
    raise RuntimeError("boom")


check("all bad -> {}", G.poll_pending_signals(fetcher=_all_bad) == {})

# ④ 미등록 에이전트 예외 처리 — 네트워크 호출 없이 None, 목록에서 제외
_called = {"n": 0}


def _never_called(req, timeout=None):
    _called["n"] += 1
    raise AssertionError("urlopen must not be called")


for bad in ("unknown", "moa", "../moa", "", None, "mark;drop"):
    check(f"unregistered {bad!r} -> None", _with_urlopen(_never_called, lambda b=bad: G.fetch_signal(b)) is None)
check("unregistered no network", _called["n"] == 0, str(_called["n"]))
check("unregistered skipped in poll",
      G.poll_pending_signals(agents=("mark", "nobody"), fetcher=lambda a: "1") == {"mark": "1"})

# ⑤ 공백/개행 파싱 " 1 \n" 정상 + API 요청 헤더·캐시 우회 확인
_saved_env = (os.environ.pop("GITHUB_TOKEN", None), os.environ.pop("GH_TOKEN", None))
try:
    _seen = {}


    def _ok_fake(req, timeout=None):
        _seen["url"] = req.full_url
        _seen["accept"] = req.get_header("Accept")
        _seen["auth"] = req.get_header("Authorization")
        _seen["cache"] = req.get_header("Cache-control") or req.get_header("Cache-Control")
        return _Resp(b" 1 \n")

    check("whitespace parse ' 1 \\n'", _with_urlopen(_ok_fake, lambda: G.fetch_signal("mark")) == "1")
    check("api ?ref=main", "?ref=main" in _seen.get("url", ""), str(_seen.get("url")))
    check("api accept raw", _seen.get("accept") == "application/vnd.github.raw", str(_seen.get("accept")))
    check("no auth header without token", not _seen.get("auth"), str(_seen.get("auth")))
    check("cache-control no-cache", str(_seen.get("cache", "")).lower() == "no-cache", str(_seen.get("cache")))

    check("whitespace parse ' 0 \\n'", _with_urlopen(lambda req, timeout=None: _Resp(b" 0 \n"), lambda: G.fetch_signal("mark")) == "0")
    check("blank body -> None", _with_urlopen(lambda req, timeout=None: _Resp(b"  \n"), lambda: G.fetch_signal("mark")) is None)
    check("empty body -> None", _with_urlopen(lambda req, timeout=None: _Resp(b""), lambda: G.fetch_signal("mark")) is None)

    # API 실패 → raw URL 폴백
    _tried = []


    def _api_fail_raw_ok(req, timeout=None):
        _tried.append(req.full_url)
        if "api.github.com" in req.full_url:
            raise OSError("rate limited")
        return _Resp(b"0\n")

    check("api fail -> raw fallback", _with_urlopen(_api_fail_raw_ok, lambda: G.fetch_signal("mark")) == "0")
    check("fallback tried both urls", len(_tried) == 2 and "raw.githubusercontent.com" in _tried[1], str(_tried))

    # 둘 다 실패 → None (예외 전파 금지)
    def _all_fail(req, timeout=None):
        raise OSError("down")

    check("network error -> None", _with_urlopen(_all_fail, lambda: G.fetch_signal("mark")) is None)

    # API가 404 상태 반환 → raw 폴백
    def _api_404(req, timeout=None):
        if "api.github.com" in req.full_url:
            return _Resp(b'{"message":"Not Found"}', status=404)
        return _Resp(b"0\n")

    check("api 404 -> raw fallback", _with_urlopen(_api_404, lambda: G.fetch_signal("mark")) == "0")

    # Accept 헤더 무시되어 JSON(base64) 응답이 온 경우
    _json_body = json.dumps({"content": base64.b64encode(b" 1 \n").decode("ascii")}).encode("utf-8")
    check("json base64 fallback", _with_urlopen(lambda req, timeout=None: _Resp(_json_body), lambda: G.fetch_signal("mark")) == "1")

    # raw URL 직접 조회(use_api=False)
    _raw_seen = {}


    def _raw_fake(req, timeout=None):
        _raw_seen["url"] = req.full_url
        return _Resp(b"0\n")

    check("use_api=False raw", _with_urlopen(_raw_fake, lambda: G.fetch_signal("rogi", use_api=False)) == "0")
    check("use_api=False url", _raw_seen.get("url", "").endswith("/main/rogi-queue.txt"), str(_raw_seen.get("url")))
finally:
    if _saved_env[0] is not None:
        os.environ["GITHUB_TOKEN"] = _saved_env[0]
    if _saved_env[1] is not None:
        os.environ["GH_TOKEN"] = _saved_env[1]

# ⑥ format_signal_status — 한글 1줄 요약
_empty_line = G.format_signal_status({})
_active_line = G.format_signal_status({"mark": "1", "rogi": "1"})
check("format empty", isinstance(_empty_line, str) and "대기 없음" in _empty_line and "\n" not in _empty_line, _empty_line)
check("format active", "2명" in _active_line and "mark=1" in _active_line and "rogi=1" in _active_line and "\n" not in _active_line, _active_line)

# ---------------------------------------------------------------- ② 실제 네트워크 실측
offline = "--offline" in sys.argv[1:]
if not offline:
    print("[real] 5개 공개 신호 파일 무인증 HTTP GET 실측")
    for _agent in G.GITHUB_SIGNAL_AGENTS:
        _raw_url = G.signal_url(_agent, use_api=False)
        _value = None
        _err = ""
        try:
            _req = urllib.request.Request(_raw_url, headers={"User-Agent": G.GITHUB_SIGNAL_UA, "Cache-Control": "no-cache"}, method="GET")
            with urllib.request.urlopen(_req, timeout=15) as _resp:
                _status = getattr(_resp, "status", None) or _resp.getcode()
                _body = _resp.read().decode("utf-8", "replace").strip()
            _value = _body
            check(f"real raw {_agent} status 200", _status == 200, str(_status))
        except Exception as e:  # noqa: BLE001
            _err = repr(e)
        check(f"real raw {_agent}-queue.txt == '0'", _value == "0", f"value={_value!r} err={_err}")
        _api_val = G.fetch_signal(_agent)
        check(f"real fetch_signal({_agent}) == '0'", _api_val == "0", repr(_api_val))
        print(f"  {_agent:5s} {_raw_url} -> {_value!r} (fetch_signal={_api_val!r})")

if fails:
    print(f"FAIL ({len(fails)}건, 통과 {passed}건)")
    for f in fails:
        print("  -", f)
    sys.exit(1)

print(f"OK — 모의 테스트 {passed}건 통과" + ("" if offline else " · 실제 5개 공개 URL 모두 '0' 확인"))
sys.exit(0)
