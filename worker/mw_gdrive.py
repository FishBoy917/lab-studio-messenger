# -*- coding: utf-8 -*-
"""mw_gdrive.py — Google Drive API v3 읽기 전용 모듈 (마크 Gemini 조사용).

연결: mw_handle · mw_prompts · mw_context

2026-12-19 구현 (모아 #da1df9dc · 마크 #14c5b016)
- 표준 라이브러리만 사용 (google-api-python-client 없음)
- 읽기 전용 (GET + OAuth token POST만 허용)
- 파일 목록 조회·텍스트 추출·다운로드 기능
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3/"
EXPORT_API = "https://www.googleapis.com/drive/v3/files/{file_id}/export"
DOWNLOAD_API = "https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
TIMEOUT = 60
CACHE_DIR = Path(r"D:\LabStudio\drive_cache")
MAX_CACHE_SIZE = 10 * 1024 * 1024 * 1024  # 10GB
CHUNK_SIZE = 65536  # 64KB
TOKEN_PATH = Path(r"D:\LabStudio\workspace\.secrets\gdrive_oauth.json")
TOKEN_CACHE: dict[str, tuple[str, float]] = {}  # {scope: (token, expires_at)}

class DriveError(RuntimeError):
    """Drive API 오류. 메시지에 비밀값은 넣지 않는다."""

def _error_summary(error: urllib.error.HTTPError) -> str:
    """Drive/Google 오류 JSON → 사람이 읽는 짧은 요약(reason·message)."""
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
    except Exception:
        return ""

def _get_json(url: str, token: str, what: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise DriveError(f"{what} 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:
        raise DriveError(f"{what} 요청 실패: {type(error).__name__}") from None

def _get_access_token() -> str:
    """리프레시 토큰 → 액세스 토큰(메모리 캐시, 만료 45분 전 재발급)."""
    cached = TOKEN_CACHE.get("drive")
    if cached and cached[1] > time.time():
        return cached[0]
    
    try:
        cred = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    except Exception as error:
        raise DriveError(f"토큰 파일 읽기 실패: {error}") from None
    
    body = urllib.parse.urlencode({
        "client_id": cred["client_id"],
        "client_secret": cred["client_secret"],
        "refresh_token": cred["refresh_token"],
        "grant_type": "refresh_token",
    }).encode("utf-8")
    
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise DriveError(f"토큰 갱신 실패(RefreshError): HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:
        raise DriveError(f"토큰 갱신 요청 실패: {type(error).__name__}") from None
    
    token = str(data.get("access_token") or "")
    if not token:
        raise DriveError("토큰 응답에 access_token 없음")
    
    ttl = int(data.get("expires_in") or 3600)
    TOKEN_CACHE["drive"] = (token, time.time() + max(60, ttl - 60 * 15))  # 45분 유효
    return token

def _clean_cache() -> None:
    """캐시 폴더 총 용량이 10GB 초과면 오래된 파일부터 삭제."""
    if not CACHE_DIR.exists():
        return
    
    files = []
    total = 0
    for path in CACHE_DIR.iterdir():
        if path.is_file():
            stat = path.stat()
            files.append((stat.st_mtime, path, stat.st_size))
            total += stat.st_size
    
    if total <= MAX_CACHE_SIZE:
        return
    
    files.sort()  # 오래된 순
    for mtime, path, size in files:
        try:
            path.unlink()
            total -= size
            if total <= MAX_CACHE_SIZE * 0.9:  # 10% 여유
                break
        except OSError:
            pass

def list_files(query: str | None = None, folder_id: str | None = None, limit: int = 100) -> list[dict]:
    """Drive 파일 목록 조회. fields: id, name, mimeType, size, modifiedTime, parents."""
    token = _get_access_token()
    params = {
        "fields": "files(id,name,mimeType,size,modifiedTime,parents)",
        "pageSize": min(1000, max(1, limit)),
        "orderBy": "modifiedTime desc",
        "q": "trashed = false",
    }
    if query:
        params["q"] += f" and ({query})"
    if folder_id:
        params["q"] += f" and '{folder_id}' in parents"
    
    url = API + "files?" + urllib.parse.urlencode(params)
    try:
        data = _get_json(url, token, "files.list")
    except DriveError as error:
        if "HTTP 401" not in str(error):
            raise
        data = _get_json(url, _refresh_token(), "files.list")
    return data.get("files", [])[:limit]

def search_files(query: str, limit: int = 100) -> list[dict]:
    """Drive 전체 검색 — fullText contains '검색어' (빈 검색어는 빈 목록)."""
    text = str(query or "").strip()
    if not text:
        return []
    escaped = text.replace("\\", "\\\\").replace("'", "\\'")
    return list_files(query=f"fullText contains '{escaped}'", limit=limit)

def _refresh_token() -> str:
    """액세스 토큰 캐시를 비우고 새로 발급(HTTP 401 만료 시 1회 재시도용)."""
    TOKEN_CACHE.pop("drive", None)
    return _get_access_token()

def read_text_or_export(file_id: str, mime_type: str | None = None, max_chars: int = 20000) -> str:
    """텍스트 파일 내용 또는 Google Docs/Sheets/Slides 내보내기."""
    token = _get_access_token()
    
    # 먼저 메타데이터로 mimeType 확인
    meta_url = API + f"files/{file_id}?fields=mimeType"
    try:
        meta = _get_json(meta_url, token, "files.get")
    except DriveError as error:
        if "HTTP 401" not in str(error):
            raise
        token = _refresh_token()
        meta = _get_json(meta_url, token, "files.get")
    mime_type = mime_type or meta.get("mimeType", "")
    
    # Google 문서 형식은 텍스트로 내보내기
    if mime_type in (
        "application/vnd.google-apps.document",
        "application/vnd.google-apps.spreadsheet", 
        "application/vnd.google-apps.presentation",
    ):
        export_mime = {
            "document": "text/plain",
            "spreadsheet": "text/csv",
            "presentation": "text/plain",
        }.get(mime_type.split(".")[-1], "text/plain")
        url = EXPORT_API.format(file_id=file_id) + "?mimeType=" + urllib.parse.quote(export_mime)
    else:
        url = DOWNLOAD_API.format(file_id=file_id)
    
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = resp.read(max_chars + 100).decode("utf-8", "replace")
            return data[:max_chars]
    except urllib.error.HTTPError as error:
        raise DriveError(f"파일 읽기 실패: HTTP {error.code} {_error_summary(error)}") from None
    except Exception as error:
        raise DriveError(f"파일 읽기 요청 실패: {type(error).__name__}") from None

def download_file(file_id: str, dest_name: str | None = None, max_mb: int = 500) -> dict:
    """파일 다운로드. {'ok': bool, 'path': str, 'reason': str}."""
    token = _get_access_token()
    
    # 먼저 크기 확인
    meta_url = API + f"files/{file_id}?fields=name,mimeType,size"
    try:
        meta = _get_json(meta_url, token, "files.get")
    except DriveError as error:
        if "HTTP 401" not in str(error):
            raise
        token = _refresh_token()
        meta = _get_json(meta_url, token, "files.get")
    size = int(meta.get("size", 0))
    if size > max_mb * 1024 * 1024:
        return {"ok": False, "reason": "too_large"}
    
    # 캐시 폴더 정리
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _clean_cache()
    
    # 다운로드 경로
    name = dest_name or meta.get("name", file_id)
    name = Path(str(name)).name or file_id
    path = CACHE_DIR / name
    
    # 스트리밍 다운로드
    url = DOWNLOAD_API.format(file_id=file_id)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp, path.open("wb") as f:
            while True:
                chunk = resp.read(CHUNK_SIZE)
                if not chunk:
                    break
                f.write(chunk)
        return {"ok": True, "path": str(path)}
    except urllib.error.HTTPError as error:
        return {"ok": False, "reason": f"HTTP {error.code} {_error_summary(error)}"}
    except Exception as error:
        return {"ok": False, "reason": f"{type(error).__name__}"}
