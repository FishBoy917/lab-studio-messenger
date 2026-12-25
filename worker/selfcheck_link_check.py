# -*- coding: utf-8 -*-
"""selfcheck_link_check.py — scripts/link_check.py SSL 검증 컨텍스트(AZ) 자체점검 (2026-12-25)

네트워크 없음: urlopen 을 가짜로 바꿔 `certifi.where()` 기반 SSL_CONTEXT 전달과
SSL·HTTP 오류 분기를 확인한다. verify 해제(verify=False · CERT_NONE)는 소스에서도 금지한다.
통과 → SELFCHECK OK · exit 0, 실패 → 목록 출력 · exit 1
"""
import importlib.util
import inspect
import os
import ssl
import sys
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

spec = importlib.util.spec_from_file_location("link_check", ROOT / "scripts" / "link_check.py")
LC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(LC)

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeResp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


try:
    src = inspect.getsource(LC)

    # 1) SSL 컨텍스트 — certifi 번들 + 검증 유지(verify=False 금지)
    check("certifi.where() 기반 SSL_CONTEXT",
          "import certifi" in src and "ssl.create_default_context(cafile=certifi.where())" in src)
    check("검증 해제 금지", "verify=False" not in src and "_create_unverified_context" not in src
          and "CERT_NONE" not in src)
    try:
        import certifi  # noqa: F401
        have_certifi = True
    except Exception:  # noqa: BLE001
        have_certifi = False
    if have_certifi:
        check("certifi 있으면 SSL_CONTEXT 생성", LC.SSL_CONTEXT is not None)
    check("SSL_CONTEXT 검증 모드 CERT_REQUIRED",
          LC.SSL_CONTEXT is not None and LC.SSL_CONTEXT.verify_mode == ssl.CERT_REQUIRED)
    check("UA 헤더 유지", "LabStudioLinkChecker/1.0" in src)

    orig_urlopen = LC.urllib.request.urlopen

    # 2) urlopen 에 context=SSL_CONTEXT 전달 · 200 → ok
    seen = []

    def fake_200(req, timeout=None, context=None, **kw):
        seen.append({"url": getattr(req, "full_url", str(req)), "timeout": timeout, "context": context})
        return FakeResp(200)

    LC.urllib.request.urlopen = fake_200
    try:
        r = LC.check_one("https://link.inpock.co.kr/life.market", timeout=5.0)
        check("check_one 200 → ok", r.get("ok") is True and r.get("status") == 200 and r.get("note") == "ok", str(r))
        check("urlopen context=SSL_CONTEXT 전달", len(seen) == 1 and seen[0]["context"] is LC.SSL_CONTEXT,
              str(seen))
    finally:
        LC.urllib.request.urlopen = orig_urlopen

    # 3) HEAD 403 → GET 재시도 → 실패 반환(context 는 그대로)
    methods = []
    ctxs = []

    def fake_403(req, timeout=None, context=None, **kw):
        methods.append(req.get_method())
        ctxs.append(context)
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

    LC.urllib.request.urlopen = fake_403
    try:
        r = LC.check_one("https://example.com/x", timeout=1.0)
        check("HEAD 403 → GET 재시도 → 403 실패 반환",
              methods == ["HEAD", "GET"] and r.get("ok") is False and r.get("status") == 403, str(r))
        check("재시도에도 context=SSL_CONTEXT", all(c is LC.SSL_CONTEXT for c in ctxs))
    finally:
        LC.urllib.request.urlopen = orig_urlopen

    # 4) SSL 인증서 오류 → ok False · 상태 0 · 원문 note(1회 재시도)
    ssl_calls = []

    def fake_ssl(req, timeout=None, context=None, **kw):
        ssl_calls.append(context)
        raise urllib.error.URLError(ssl.SSLCertVerificationError(
            1, "certificate verify failed: unable to get local issuer certificate"))

    LC.urllib.request.urlopen = fake_ssl
    try:
        r = LC.check_one("https://link.inpock.co.kr/life.market", timeout=1.0)
        check("SSL 오류 → ok False · status 0 · note 유지",
              r.get("ok") is False and r.get("status") == 0 and "unable to get local issuer" in str(r.get("note")), str(r))
        check("SSL 오류 시에도 context=SSL_CONTEXT (검증 끄지 않음)",
              len(ssl_calls) == 2 and all(c is LC.SSL_CONTEXT for c in ssl_calls))
    finally:
        LC.urllib.request.urlopen = orig_urlopen

    # 5) check_links — 목록 순서대로 점검 결과 반환
    LC.urllib.request.urlopen = fake_200
    try:
        out = LC.check_links(["https://a.example/1", "https://b.example/2", ""])
        check("check_links 빈 값 제외 · 2건", len(out) == 2 and all(x.get("ok") for x in out))
    finally:
        LC.urllib.request.urlopen = orig_urlopen

except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {total[0] - len(fails)}/{total[0]}")
sys.exit(0)
