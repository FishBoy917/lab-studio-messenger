#!/usr/bin/env python3
"""A1-4 링크 실동작 점검 스크립트.

표준 라이브러리만 사용하여 주어진 URL 목록에 대해 HEAD/GET 요청을 수행하고
결과를 JSON으로 출력한다.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request

try:  # 2026-12-25 AZ — Windows(집 서버)에서 시스템 인증서 저장소에 중간 CA가 없어 SSL 검증이 실패하는 호스트 대응
    import certifi
    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except Exception:  # noqa: BLE001 - certifi 없으면 기본 검증 그대로
    SSL_CONTEXT = None


def check_one(url: str, timeout: float = 3.0) -> dict:
    """단일 URL에 대해 HEAD(또는 GET) 요청으로 상태를 점검한다."""
    headers = {"User-Agent": "LabStudioLinkChecker/1.0"}
    methods = ["HEAD", "GET"]
    status = 0
    ok = False
    note = ""

    for attempt in range(2):
        for method in methods:
            try:
                req = urllib.request.Request(url, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as resp:
                    status = resp.status
                    if 200 <= status < 400:
                        ok = True
                        note = "ok"
                        return {"url": url, "status": status, "ok": ok, "note": note}
                    elif status in (403, 405, 501) and method == "HEAD":
                        # HEAD 거부 서버는 GET으로 재시도
                        continue
                    else:
                        note = f"HTTP status {status}"
                        return {"url": url, "status": status, "ok": ok, "note": note}
            except urllib.error.HTTPError as err:
                status = err.code
                if status in (403, 405, 501) and method == "HEAD":
                    continue
                if 500 <= status < 600 and attempt == 0:
                    time.sleep(0.5)
                    break  # 5xx 1회 재시도
                note = f"HTTPError {status}: {str(err.reason)[:100]}"
                return {"url": url, "status": status, "ok": ok, "note": note}
            except (urllib.error.URLError, TimeoutError, Exception) as err:
                if attempt == 0 and isinstance(err, (TimeoutError, urllib.error.URLError)):
                    time.sleep(0.5)
                    break
                note = str(err)[:120]
                return {"url": url, "status": status, "ok": ok, "note": note}

    return {"url": url, "status": status, "ok": ok, "note": note or "failed"}


def check_links(urls: list[str]) -> list[dict]:
    """URL 목록을 순서대로 점검하여 결과 리스트를 반환한다."""
    return [check_one(u) for u in urls if u and u.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description="A1-4 링크 실동작 점검")
    parser.add_argument("--urls", nargs="*", default=[], help="점검할 URL 목록")
    parser.add_argument("--file", help="URL이 줄바꿈으로 기록된 파일 경로")
    args = parser.parse_args()

    urls = list(args.urls)
    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8") as f:
                for line in f:
                    u = line.strip()
                    if u and not u.startswith("#"):
                        urls.append(u)
        except Exception as err:
            print(json.dumps({"checked": 0, "dead": [], "results": [], "error": str(err)}, ensure_ascii=False))
            sys.exit(1)

    results = check_links(urls)
    dead = [r["url"] for r in results if not r["ok"]]
    output = {
        "checked": len(results),
        "dead": dead,
        "results": results,
    }
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
