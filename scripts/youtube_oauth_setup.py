#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""youtube_oauth_setup.py — YouTube Data API v3 OAuth 동의 도우미 (2026-12-19)

대표님이 딱 한 번 실행하는 스크립트: Google OAuth 클라이언트(데스크톱 앱) JSON 으로
계정별 리프레시 토큰을 받아 D:\\LabStudio\\workspace\\.secrets\\youtube_oauth.json 에 저장한다.

  # 1) 두 계정 토큰 발급 (브라우저가 같은 PC 면 자동 콜백 / 아니면 --manual 로 리디렉트 URL 붙여넣기)
  python scripts/youtube_oauth_setup.py --client-json C:\\...\\client_secret_xxx.json --account fishboy917
  python scripts/youtube_oauth_setup.py --client-json C:\\...\\client_secret_xxx.json --account lighthouse

  # 2) 확인 (토큰으로 두 계정의 채널 목록을 읽어 6채널과 대조)
  python scripts/youtube_oauth_setup.py --check

스코프: youtube.upload(업로드) + youtube.force-ssl(댓글)
  · 동의 화면이 '테스트' 상태면 리프레시 토큰이 7일 만료 → '프로덕션 게시' 권장.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parent.parent / "worker"
if str(WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(WORKER_DIR))

import mw_youtube_oauth as YO  # noqa: E402

KST = timezone(timedelta(hours=9))
ACCOUNTS = ("fishboy917", "lighthouse")
REDIRECT_PORT = 8765
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}"


def _read_client(path: str) -> tuple[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    block = data.get("installed") or data.get("web") or data
    cid = str(block.get("client_id") or "").strip()
    sec = str(block.get("client_secret") or "").strip()
    if not cid or not sec:
        raise SystemExit("클라이언트 JSON 에 client_id / client_secret 이 없습니다: " + path)
    return cid, sec


def _auth_url(cid: str, account: str) -> str:
    params = {
        "client_id": cid,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(YO.SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "login_hint": YO.ACCOUNT_EMAIL.get(account, ""),
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)


def _extract_code(text: str) -> str:
    text = (text or "").strip()
    if "code=" in text:
        q = urllib.parse.urlparse(text).query
        code = urllib.parse.parse_qs(q).get("code", [""])[0]
        if code:
            return code
    return text


def _wait_callback() -> str:
    holder = {"code": ""}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.urlparse(self.path).query
            code = urllib.parse.parse_qs(q).get("code", [""])[0]
            holder["code"] = code or ""
            msg = "승인 완료 — 이 창을 닫고 PowerShell 로 돌아가세요." if code else "code 가 없습니다. 다시 시도해 주세요."
            body = ("<!doctype html><meta charset='utf-8'><body style='font-family:sans-serif;padding:32px'><h2>"
                    + msg + "</h2></body>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: D401 - 조용히
            return

    srv = HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    srv.timeout = 300
    srv.handle_request()
    srv.server_close()
    return holder["code"]


def _exchange(cid: str, sec: str, code: str) -> dict:
    body = urllib.parse.urlencode({
        "code": code, "client_id": cid, "client_secret": sec,
        "redirect_uri": REDIRECT_URI, "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(YO.TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            detail = error.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            detail = ""
        raise SystemExit(f"토큰 교환 실패: HTTP {error.code} {detail}")


def cmd_setup(args) -> int:
    account = args.account
    if account not in ACCOUNTS:
        raise SystemExit("--account 는 fishboy917 또는 lighthouse")
    cid, sec = _read_client(args.client_json)
    url = _auth_url(cid, account)
    print("\n1) 아래 URL 을 브라우저에서 열어 '" + YO.ACCOUNT_EMAIL.get(account, account) + "' 계정으로 로그인·허용하세요:\n")
    print(url)
    print()
    if args.manual:
        print("2) 승인 후 브라우저 주소창의 주소(또는 code)를 통째로 붙여넣고 Enter:")
        code = _extract_code(input("> "))
    else:
        print("2) 브라우저가 이 PC(127.0.0.1:" + str(REDIRECT_PORT) + ")로 돌아오기를 최대 5분 기다립니다... "
              "(다른 기기에서 여는 경우 Ctrl+C 후 --manual 로 다시 실행)")
        code = _wait_callback()
    if not code:
        raise SystemExit("인증 코드를 받지 못했습니다.")
    tok = _exchange(cid, sec, code)
    refresh = str(tok.get("refresh_token") or "").strip()
    if not refresh:
        raise SystemExit("응답에 refresh_token 이 없습니다. (동의 화면에서 '허용'을 다시 눌러 prompt=consent 로 재시도해 주세요)")
    out_path = Path(args.out) if args.out else YO.oauth_file()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
    data["client_id"] = cid
    data["client_secret"] = sec
    accounts = data.get("accounts") or {}
    accounts[account] = {
        "refresh_token": refresh,
        "email": YO.ACCOUNT_EMAIL.get(account, ""),
        "obtained_at": datetime.now(KST).isoformat(timespec="seconds"),
    }
    data["accounts"] = accounts
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n저장 완료: {out_path} · 계정 {account} 리프레시 토큰 등록")
    print("다음: python scripts/youtube_oauth_setup.py --check")
    return 0


def cmd_check(args) -> int:
    st = YO.oauth_status()
    print(json.dumps(st, ensure_ascii=False, indent=1))
    ok = st["client_id"] and st["client_secret"]
    for account in ACCOUNTS:
        if not st["accounts"].get(account):
            print(f"[{account}] 리프레시 토큰 없음")
            continue
        try:
            token = YO.get_access_token(account)
            mine = YO.channel_mine(token)
        except YO.YouTubeOAuthError as error:
            print(f"[{account}] 실패: {str(error)[:200]}")
            ok = False
            continue
        print(f"[{account}] 채널 {len(mine)}개: " + ", ".join(f"{c['title']}({c['id']})" for c in mine))
    for ch, acc in YO.CHANNEL_ACCOUNT.items():
        if not st["accounts"].get(acc):
            continue
        try:
            token = YO.get_access_token(acc, channel=ch)
            ver = YO.verify_channel(ch, token)
        except YO.YouTubeOAuthError as error:
            print(f"  - {YO.EXPECTED_CHANNEL.get(ch, ch)} ({ch}): 실패 {str(error)[:120]}")
            ok = False
            continue
        mark = "OK" if ver.get("ok") else "불일치"
        print(f"  - {YO.EXPECTED_CHANNEL.get(ch, ch)} ({ch}) → {acc}: {mark}")
        ok = ok and bool(ver.get("ok"))
    print("\n결과:", "준비 완료 — LAB_UPLOAD_MODE=live 로 전환 가능" if ok else "아직 준비되지 않음")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="YouTube Data API v3 OAuth 동의 도우미")
    ap.add_argument("--client-json", help="Google Cloud OAuth 클라이언트(데스크톱 앱) JSON 경로")
    ap.add_argument("--account", choices=list(ACCOUNTS), help="토큰을 받을 계정")
    ap.add_argument("--manual", action="store_true", help="리디렉트 URL/코드를 직접 붙여넣기")
    ap.add_argument("--out", help="저장 경로(기본: D:\\LabStudio\\workspace\\.secrets\\youtube_oauth.json)")
    ap.add_argument("--check", action="store_true", help="저장된 토큰으로 채널 확인")
    args = ap.parse_args(argv)
    if args.check:
        return cmd_check(args)
    if not args.client_json or not args.account:
        ap.error("--client-json 과 --account 가 필요합니다 (또는 --check)")
    return cmd_setup(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
