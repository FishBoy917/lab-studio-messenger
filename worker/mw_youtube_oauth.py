# -*- coding: utf-8 -*-
"""mw_youtube_oauth.py — YouTube Data API v3 OAuth(리프레시 토큰) · 업로드 · 썸네일 · 댓글 (2026-12-19)

P2 승인본 업로드(mw_upload.py)의 live 경로가 쓴다. 추가 패키지 없이 urllib REST 만 쓴다.
비밀값(토큰·시크릿)은 로그·DB·메시지·예외문에 절대 남기지 않는다.

계정 매핑 (메모리 기준 6채널 소유 계정 2개)
  fishboy917@gmail.com         → lighthouse(등대지기) · vector(벡터 라이더 랩) · comma(쉼표의자리) · gakkeum(오늘의 한 장)
  lighthouse.brother@gmail.com → nyunkkambbak(눈깜빡) · commafinds(쉼표 직구템)

자격 증명 두 가지 방식(둘 다 지원, 환경변수가 파일보다 우선)
  1) 환경변수
       YOUTUBE_OAUTH_CLIENT_ID / YOUTUBE_OAUTH_CLIENT_SECRET
       YOUTUBE_OAUTH_REFRESH_TOKEN_FISHBOY917 / YOUTUBE_OAUTH_REFRESH_TOKEN_LIGHTHOUSE
       (단일 계정용 YOUTUBE_OAUTH_REFRESH_TOKEN 은 fishboy917 폴백)
  2) 파일: LAB_YOUTUBE_OAUTH_FILE (기본 D:\\LabStudio\\workspace\\.secrets\\youtube_oauth.json)
       {"client_id":"…","client_secret":"…",
        "accounts":{"fishboy917":{"refresh_token":"…"},"lighthouse":{"refresh_token":"…"}}}
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3/"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3/"
TIMEOUT = 60

from mw_channel_config import ACCOUNT_EMAIL, CHANNEL_ACCOUNT, EXPECTED_CHANNEL
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


class YouTubeOAuthError(RuntimeError):
    """자격증명·API 오류. 메시지에 비밀값은 넣지 않는다. code=HTTP코드, reason=YouTube reason."""

    def __init__(self, message: str, code: int = 0, reason: str = ""):
        super().__init__(message)
        self.code = int(code or 0)
        self.reason = str(reason or "")


def oauth_file() -> Path:
    return Path(os.environ.get("LAB_YOUTUBE_OAUTH_FILE") or r"D:\LabStudio\workspace\.secrets\youtube_oauth.json")


def load_credentials() -> dict:
    """{client_id, client_secret, accounts:{acc:{refresh_token}}, file, sources} — 비밀값은 여기서만 다룬다."""
    cid = (os.environ.get("YOUTUBE_OAUTH_CLIENT_ID") or "").strip()
    sec = (os.environ.get("YOUTUBE_OAUTH_CLIENT_SECRET") or "").strip()
    accounts: dict[str, dict] = {}
    channels: dict[str, dict] = {}
    for acc in ("fishboy917", "lighthouse"):
        tok = (os.environ.get(f"YOUTUBE_OAUTH_REFRESH_TOKEN_{acc.upper()}") or "").strip()
        if tok:
            accounts[acc] = {"refresh_token": tok}
    single = (os.environ.get("YOUTUBE_OAUTH_REFRESH_TOKEN") or "").strip()
    if single and "fishboy917" not in accounts:
        accounts["fishboy917"] = {"refresh_token": single}
    path = oauth_file()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cid = cid or str(data.get("client_id") or "").strip()
            sec = sec or str(data.get("client_secret") or "").strip()
            for key, val in (data.get("accounts") or {}).items():
                if isinstance(val, dict) and str(val.get("refresh_token") or "").strip():
                    accounts.setdefault(key, {"refresh_token": str(val["refresh_token"]).strip()})
                elif isinstance(val, str) and val.strip():
                    accounts.setdefault(key, {"refresh_token": val.strip()})
            for key, val in (data.get("channels") or {}).items():
                if isinstance(val, dict) and str(val.get("refresh_token") or "").strip():
                    channels.setdefault(key, {"refresh_token": str(val["refresh_token"]).strip()})
        except Exception:  # noqa: BLE001 - 깨진 파일은 없는 것으로 본다
            pass
    return {"client_id": cid, "client_secret": sec, "accounts": accounts, "channels": channels, "file": str(path)}


def oauth_status() -> dict:
    """비밀값 없이 자격증명 준비 상태만 요약(진단·--check 용)."""
    cred = load_credentials()
    return {
        "client_id": bool(cred["client_id"]),
        "client_secret": bool(cred["client_secret"]),
        "file_exists": Path(cred["file"]).exists(),
        "file": cred["file"],
        "accounts": {acc: bool((cred["accounts"].get(acc) or {}).get("refresh_token"))
                     for acc in ("fishboy917", "lighthouse")},
        "scopes": SCOPES,
    }


def account_for_channel(channel: str) -> str:
    return CHANNEL_ACCOUNT.get(str(channel or "").strip(), "")


def missing_message(channel: str) -> str:
    acc = account_for_channel(channel) or "?"
    envname = "YOUTUBE_OAUTH_REFRESH_TOKEN_" + acc.upper()
    return (f"YouTube OAuth 자격증명 없음 — {acc}({ACCOUNT_EMAIL.get(acc, '')}) 리프레시 토큰"
            f"({envname} 또는 {oauth_file()})·클라이언트 ID/시크릿이 필요합니다")


_token_cache: dict[str, tuple[str, float]] = {}


def get_access_token(account: str, channel: str = "") -> str:
    """리프레시 토큰 → 액세스 토큰(메모리 캐시, 만료 60초 전 재발급). 채널별 토큰 우선."""
    acc = str(account or "").strip()
    ch = str(channel or "").strip()
    cache_key = f"ch:{ch}" if ch else acc
    cached = _token_cache.get(cache_key)
    if cached and cached[1] > time.time():
        return cached[0]
    cred = load_credentials()
    if not cred["client_id"] or not cred["client_secret"]:
        raise YouTubeOAuthError("YouTube OAuth 클라이언트 ID/시크릿 없음 (YOUTUBE_OAUTH_CLIENT_ID/SECRET 또는 youtube_oauth.json)")
    refresh = ""
    if ch:
        refresh = str((cred.get("channels") or {}).get(ch, {}).get("refresh_token") or "").strip()
    if not refresh:
        refresh = str((cred["accounts"].get(acc) or {}).get("refresh_token") or "").strip()
    if not refresh:
        raise YouTubeOAuthError("YouTube OAuth 리프레시 토큰 없음 — 계정 " + acc + "(" + ACCOUNT_EMAIL.get(acc, "") + ")")
    body = urllib.parse.urlencode({
        "client_id": cred["client_id"], "client_secret": cred["client_secret"],
        "refresh_token": refresh, "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = _error_summary(error)
        raise YouTubeOAuthError(f"토큰 갱신 실패({acc}): HTTP {error.code} {detail}") from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"토큰 갱신 요청 실패({acc}): {type(error).__name__}") from None
    token = str(data.get("access_token") or "")
    if not token:
        raise YouTubeOAuthError(f"토큰 응답에 access_token 없음({acc})")
    ttl = int(data.get("expires_in") or 3600)
    _token_cache[cache_key] = (token, time.time() + max(60, ttl - 60))
    return token


def _error_summary(error: urllib.error.HTTPError) -> str:
    """YouTube/Google 오류 JSON → 사람이 읽는 짧은 요약(reason·message). 비밀값 없음."""
    try:
        raw = error.read().decode("utf-8", "replace")
        data = json.loads(raw)
        err = data.get("error") or {}
        if isinstance(err, dict):
            reason = err.get("status") or err.get("message") or ""
            errs = err.get("errors") or []
            if errs and isinstance(errs, list):
                reason = str(errs[0].get("reason") or reason)
                msg = str(errs[0].get("message") or "")
                return f"{reason} — {msg[:160]}"
            return str(reason)[:200]
        return str(data.get("error_description") or data.get("error") or raw)[:200]
    except Exception:  # noqa: BLE001
        return ""


def _error_reason(error: urllib.error.HTTPError) -> tuple[str, str]:
    """HTTPError → (YouTube reason, 짧은 요약). 예: ('quotaExceeded', 'quotaExceeded — …')."""
    try:
        data = json.loads(error.read().decode("utf-8", "replace"))
        err = data.get("error") or {}
        errs = err.get("errors") or []
        reason = str((errs[0].get("reason") if errs else "") or err.get("status") or "")
        msg = str((errs[0].get("message") if errs else "") or err.get("message") or "")
        return reason[:80], (f"{reason} — {msg[:160]}" if msg else reason[:200])
    except Exception:  # noqa: BLE001
        return "", ""


def _get_json(url: str, token: str, what: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise YouTubeOAuthError(f"{what} 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"{what} 요청 실패: {type(error).__name__}") from None


def channel_mine(access_token: str) -> list[dict]:
    """토큰 계정이 소유한 채널 목록 [{id, title}]."""
    data = _get_json(API + "channels?part=snippet&mine=true", access_token, "channels.list")
    out = []
    for item in data.get("items") or []:
        sn = item.get("snippet") or {}
        out.append({"id": str(item.get("id") or ""), "title": str(sn.get("title") or "")})
    return out


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def verify_channel(channel: str, access_token: str) -> dict:
    """업로드 전 안전 검증 — 토큰 계정의 채널명이 기대 채널명과 일치할 때만 통과."""
    acc = account_for_channel(channel)
    expected = EXPECTED_CHANNEL.get(channel, "")
    if not acc:
        return {"ok": False, "account": "", "expected": expected, "actual": [], "reason": "계정 매핑 없음"}
    try:
        mine = channel_mine(access_token)
    except YouTubeOAuthError as error:
        return {"ok": False, "account": acc, "expected": expected, "actual": [], "reason": str(error)}
    titles = [c["title"] for c in mine]
    exp_n = _norm(expected)
    match = next((c for c in mine if exp_n and (exp_n in _norm(c["title"]) or _norm(c["title"]) in exp_n)), None)
    if not match:
        return {"ok": False, "account": acc, "expected": expected, "actual": titles,
                "reason": f"채널 불일치 — {acc} 토큰의 채널 {titles} 에 '{expected}' 없음"}
    return {"ok": True, "account": acc, "expected": expected, "actual": titles, "channel_id": match["id"]}


def upload_video(access_token: str, mp4_path: str, payload: dict, timeout: int = 600) -> str:
    """videos.insert (resumable) → video id. 불명확 실패 시 자동 재시도하지 않는다(중복 업로드 방지)."""
    path = Path(mp4_path)
    size = path.stat().st_size
    init_url = UPLOAD_API + "videos?uploadType=resumable&part=snippet,status"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(init_url, data=body, method="POST", headers={
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "video/mp4",
        "X-Upload-Content-Length": str(size),
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            location = resp.headers.get("Location") or ""
    except urllib.error.HTTPError as error:
        raise YouTubeOAuthError(f"videos.insert 초기화 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"videos.insert 초기화 요청 실패: {type(error).__name__}") from None
    if not location:
        raise YouTubeOAuthError("videos.insert 응답에 업로드 Location 헤더 없음")
    data = path.read_bytes()
    put = urllib.request.Request(location, data=data, method="PUT", headers={
        "Content-Type": "video/mp4", "Content-Length": str(size),
    })
    try:
        with urllib.request.urlopen(put, timeout=timeout) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise YouTubeOAuthError(f"videos.insert 업로드 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"videos.insert 업로드 통신 실패: {type(error).__name__}") from None
    video_id = str(out.get("id") or "")
    if not video_id:
        raise YouTubeOAuthError("videos.insert 응답에 video id 없음")
    return video_id


def set_thumbnail(access_token: str, video_id: str, image_path: str) -> bool:
    """thumbnails.set (media upload). 실패하면 예외 — 호출부가 graceful 처리."""
    path = Path(image_path)
    data = path.read_bytes()
    url = UPLOAD_API + "thumbnails/set?videoId=" + urllib.parse.quote(video_id) + "&uploadType=media"
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": "Bearer " + access_token,
        "Content-Type": "image/jpeg",
        "Content-Length": str(len(data)),
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            json.loads(resp.read().decode("utf-8") or "{}")
        return True
    except urllib.error.HTTPError as error:
        raise YouTubeOAuthError(f"thumbnails.set 실패: HTTP {error.code} {_error_summary(error)}") from None


def insert_comment(access_token: str, video_id: str, text: str) -> str:
    """commentThreads.insert — 최상위 댓글 1개. (YouTube API에는 '고정(pin)' 기능이 없다 — Studio에서 수동 고정)"""
    url = API + "commentThreads?part=snippet"
    body = json.dumps({
        "snippet": {
            "videoId": video_id,
            "topLevelComment": {"snippet": {"textOriginal": str(text or "")[:9000]}},
        }
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json; charset=UTF-8",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise YouTubeOAuthError(f"commentThreads.insert 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"commentThreads.insert 요청 실패: {type(error).__name__}") from None
    return str(out.get("id") or "")


def insert_reply(access_token: str, parent_id: str, text: str) -> str:
    """comments.insert — 최상위 댓글(parent_id)에 채널 이름으로 답글 1개. (쿼터 50 unit)"""
    parent_id = str(parent_id or "").strip()
    if not parent_id:
        raise YouTubeOAuthError("comments.insert 취소: parent_id 없음", code=0, reason="invalid_parent")
    url = API + "comments?part=snippet"
    body = json.dumps({"snippet": {"parentId": parent_id,
                                   "textOriginal": str(text or "")[:9000]}}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json; charset=UTF-8",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        reason, detail = _error_reason(error)
        raise YouTubeOAuthError(f"comments.insert 실패: HTTP {error.code} {detail}",
                                code=error.code, reason=reason) from None
    except Exception as error:  # noqa: BLE001
        raise YouTubeOAuthError(f"comments.insert 요청 실패: {type(error).__name__}",
                                code=0, reason="network") from None
    return str(out.get("id") or "")


def invalidate_token_cache(channel: str = "", account: str = "") -> None:
    """401 등 토큰 오류 시 캐시 키를 지워 다음 get_access_token 이 새 토큰을 받게 한다 (TASK-086 보완 3)."""
    ch = str(channel or "").strip()
    acc = str(account or "").strip()
    if ch:
        _token_cache.pop(f"ch:{ch}", None)
    if acc:
        _token_cache.pop(acc, None)
