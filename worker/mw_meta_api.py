# -*- coding: utf-8 -*-
"""mw_meta_api.py — Meta 공식 API(Threads·Instagram Unified Login) SNS 게시 (2026-12-25 MA)

기존 chrome-sns-profile 브라우저 게시(mw_sns_post.post_to_threads)를 Meta 공식 API 로 바꾸는 통합 모듈.
  · Threads  : graph.threads.com/v1.0 — 글(TEXT) · 이미지 캐러셀(2~20장) · 자기 첫 댓글(reply_to_id, 링크+대가성 고지)
  · Instagram: graph.facebook.com/{version} — 이미지 캐러셀(2~10장, Unified Login SUAT · 만료 없음)
  · 2026-12-29 SEP — 전단지·제휴(flyer·travel) + 빈 값·미지 유형은 Instagram 게시 제외(코드 게이트 · fail-closed):
    publish_instagram_carousel / publish_instagram_reels(content_type=… 필수) → blocked=instagram_excluded · API 호출 0 ·
    tick_instagram_reels 후보 SQL 제외. 호출부는 카드뉴스 content_type="info" · 릴스 tick content_type=ctype(product 기본)
  · 2026-12-29 SEP — Threads 자기 첫 댓글 안정화: 컨테이너 준비(FINISHED) 대기 뒤 publish · 같은 컨테이너 publish 재시도 1회 ·
    재시도 전 /replies 로 내 댓글 확인(중복 게시 0)
  · 2026-12-30 PPAUSE — 일반 상품 제휴(내수·직구 상품) Instagram 릴스 일시 중지 스위치(lab_settings 'sns.product_pause'):
    tick_instagram_reels 가 후보 SQL(reels_candidate_sql(exclude_product=True))과 2차 가드로 product(content_type 없음 포함) 릴스를 건너뛴다.
    전단지(flyer·travel) 제외 · 오늘의 한 장 카드뉴스(info)·Threads 는 그대로. 스위치를 못 읽으면 중지(fail-closed).
  · Threads 장기 토큰: 60일 만료 → 만료 10일 전(발급·연장 50일 뒤) /refresh_access_token 으로 자동 연장 + 실패/만료 임박 알림
  · 오늘의 한 장 카드뉴스 7장: life_card_01~07.jpg → Supabase Storage 공개 URL → Threads·Instagram 캐러셀 게시

안전 스위치(.env):
  · SNS_PUBLISH_MODE = browser(기본) | api — 정확히 api 일 때만 Meta API, 그 밖의 값은 모두 browser(fail-closed)
  · SNS_CAROUSEL_ENABLED = 0(기본) | 1 — 오늘의 한 장 카드뉴스 캐러셀 게시 (SNS_PUBLISH_MODE=api 일 때만)
  · SNS_REELS_ENABLED = 0(기본) | 1 — 쇼핑 2채널(comma·commafinds) 업로드 완료 MP4 → Instagram 릴스(REELS) 게시 (SNS_PUBLISH_MODE=api 일 때만)
  · (선택) SNS_REELS_SINCE = ISO 시각 — 이 시각 이전에 업로드된 영상은 소급 게시하지 않는다 (없으면 첫 가동 시각을 meta_reels.json 에 1회 기록)
비밀값(.env · 금고 -> 집 서버 .env):
  THREADS_TOKEN_COMMA_SEAT · THREADS_TOKEN_ALZZAJIKGU · INSTAGRAM_TOKEN_COMMA_SEAT · INSTAGRAM_TOKEN_ALZZAJIKGU
  (선택) THREADS_TOKEN_COMMA_SEAT_EXPIRES · THREADS_TOKEN_ALZZAJIKGU_EXPIRES — 토큰 만료 ISO 시각(없으면 debug_token 조회)
자동 연장 토큰 보관: <WORKSPACE_DIR>/.secrets/meta_tokens.json (워커 전용 · 저장소 밖 · 기본 D:\\LabStudio\\workspace\\.secrets · 저장 시 .bak 백업 1벌)

연결: mw_sns_post._finish_post(Threads 글) · mw_sns_post.post_pending_sns → tick()(카드뉴스 캐러셀)
      mw_selfheal.run_once → tick_token_refresh()(Threads 토큰 50일 연장)
      mw_a1_producer.upload_to_storage(카드 이미지 업로드) · mw_messages.insert_reply(실패 알림)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, lit, log
from mw_channel_config import CHANNEL_CONFIG

# ---------------------------------------------------------------- 설정
THREADS_API = (os.environ.get("META_THREADS_API") or "https://graph.threads.com/v1.0").rstrip("/")
THREADS_REFRESH_URL = (os.environ.get("META_THREADS_REFRESH_URL") or "https://graph.threads.com/refresh_access_token").rstrip("/")
_GRAPH_VERSION = (os.environ.get("META_GRAPH_VERSION") or "v23.0").strip().strip("/")
GRAPH_API = (os.environ.get("META_GRAPH_API") or ("https://graph.facebook.com/" + _GRAPH_VERSION)).rstrip("/")

# 계정 ID 는 2026-12-25 발급 실호출(/me · /me/assigned_instagram_accounts)로 확인한 값. 토큰 값·만료일은 코드로 박지 않는다.
META_ACCOUNTS = {
    "comma": {
        "handle": "comma.seat",
        "threads_user": "29792375437071670", "threads_env": "THREADS_TOKEN_COMMA_SEAT",
        "ig_user": "17841413013742203", "ig_env": "INSTAGRAM_TOKEN_COMMA_SEAT",
    },
    "commafinds": {
        "handle": "alzzajikgu",
        "threads_user": "29353970524301985", "threads_env": "THREADS_TOKEN_ALZZAJIKGU",
        "ig_user": "17841455884859740", "ig_env": "INSTAGRAM_TOKEN_ALZZAJIKGU",
    },
}
# 채널 → Meta 계정 키 (오늘의 한 장은 기존 쉼표 SNS @comma.seat 계정에 게시)
CHANNEL_ACCOUNT = {"comma": "comma", "commafinds": "commafinds", "gakkeum": "comma"}
# 2026-12-25 AZ — 오늘의 한 장 카드뉴스(7장)를 @comma.seat 와 함께 @alzzajikgu(쉼표 직구템)에도 게시
CAROUSEL_FINDS_CHANNEL = "commafinds"

THREADS_TEXT_LIMIT = 500
THREADS_FIRST_COMMENT_ATTEMPTS = 2   # 2026-12-29 TF — 자기 첫 댓글: 실패 시 1회만 재시도(총 2회) · 본문 재게시 금지
THREADS_CAROUSEL_MAX = 20
INSTAGRAM_CAROUSEL_MAX = 10      # 2026-12-24 리뉴얼 협의안 §1-8: 인스타 API 문서에 2~10장 오류 코드가 있어 10장으로 제한
CAROUSEL_MIN = 2
CARDNEWS_CARD_COUNT = 7          # life_card_01~07.jpg 정확히 7장만 (scene_* fallback 없음)
TOKEN_TTL_DAYS = 60              # Threads 장기 토큰 수명
TOKEN_REFRESH_DAYS = 50          # 발급·연장 50일 뒤(만료 10일 전) 자동 연장
TOKEN_REFRESH_LEAD = timedelta(days=TOKEN_TTL_DAYS - TOKEN_REFRESH_DAYS)
TOKEN_URGENT_DAYS = 3            # 만료 3일 전 재알림

HTTP_TIMEOUT = int(os.environ.get("META_HTTP_TIMEOUT") or 30)
WAIT_TIMEOUT = int(os.environ.get("META_WAIT_TIMEOUT") or 90)       # 미디어 컨테이너 준비 대기(초)
WAIT_INTERVAL = float(os.environ.get("META_WAIT_INTERVAL") or 5)   # 상태 재확인 간격(초)
THREADS_COMMENT_RETRY_SEC = float(os.environ.get("META_FIRST_COMMENT_RETRY_SEC") or 3)   # 첫 댓글 재시도 전 대기(초 · 자체점검은 0)
THREADS_COMMENT_WAIT_TIMEOUT = int(os.environ.get("META_FIRST_COMMENT_WAIT_TIMEOUT") or 30)   # 2026-12-29 SEP — 첫 댓글 컨테이너 준비(FINISHED) 대기(초 · 자체점검은 1)
THREADS_COMMENT_PUBLISH_TRIES = 2   # 2026-12-29 SEP — 같은 컨테이너 threads_publish 재시도(준비 지연 'cannot be found' 대응)

MAX_ATTEMPTS = 3
RETRY_BACKOFF_MIN = (5, 15)          # 실패 1회 → 5분 뒤 · 2회 → 15분 뒤 · 3회째는 중단+알림(대기 없음)
SETUP_RETRY_MIN = 30                 # 토큰 없음·이미지 없음 등 준비 안 된 사유는 시도 횟수를 쓰지 않고 30분 뒤 재시도
CAROUSEL_WINDOW = timedelta(hours=24)  # 게시 기한(pinned_due_at) 경과 뒤 이 창을 넘기면 게시하지 않고 expired
STALE_CLAIM_MIN = 15                 # posting(게시 중 점유) 이 15분 넘게 남아 있으면 실패로 풀어 준다


def _env_int(name: str, default: int, low: int, high: int) -> int:
    """정수 환경변수 — 비었거나 숫자가 아니면 default · 범위 밖이면 경계로 클램프(모듈 로드 실패 방지)."""
    try:
        value = int(str(os.environ.get(name, "") or "").strip() or default)
    except ValueError:
        return default
    return max(low, min(high, value))


# 2026-12-26 IR — 쇼핑 2채널 Instagram 릴스(REELS)
REELS_WAIT_TIMEOUT = _env_int("META_REELS_WAIT_TIMEOUT", 300, 30, 900)   # 릴스 영상 컨테이너 준비 대기(초 · 30~900 클램프) — 이미지(90초)보다 길게
REELS_CAPTION_LIMIT = 2200           # Instagram 캡션 최대 길이
REELS_HASHTAG_MAX = 3                # 릴스 캡션 해시태그 상한 — 과도한 태그 금지(Threads 광고 초안과 같은 3개)
REELS_HUB_NOTE = "상품 정보와 구매 링크는 프로필 허브에서 확인할 수 있어요."
REELS_BANNED_MARKERS = ("life.market", "인포크", "inpock")   # 인포크 폐기(2026-12-25 IP) — 절대 쓰지 않는다
REELS_WINDOW = timedelta(hours=24)   # 공개(due) 뒤 이 창을 넘긴 영상은 게시하지 않는다(카드뉴스 캐러셀과 같은 규칙)
THREADS_VIDEO_WAIT_TIMEOUT = _env_int("META_THREADS_VIDEO_WAIT_TIMEOUT", 240, 30, 600)   # 2026-12-29 FP — Threads 영상 컨테이너 준비(FINISHED) 대기(초 · 30~600 클램프)


def _jsonb(value) -> str:
    """Python 값 → Postgres JSONB 리터럴."""
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    return now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)


def _parse_dt(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)


def _rows(db, sql: str) -> list[dict]:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _sig(token: str) -> str:
    """토큰 지문(앞 12자) — .env 토큰이 재발급됐는지 비교용. 값 자체는 남기지 않는다."""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:12] if token else ""


# ---------------------------------------------------------------- 안전 스위치
def _env_on(name: str) -> bool:
    return str(os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def publish_mode() -> str:
    """SNS 게시 경로 — SNS_PUBLISH_MODE 가 정확히 api 일 때만 공식 API, 그 밖의 값은 모두 browser(기존 Playwright · fail-closed)."""
    return "api" if str(os.environ.get("SNS_PUBLISH_MODE") or "").strip().lower() == "api" else "browser"


def carousel_enabled() -> bool:
    """오늘의 한 장 7장 캐러셀 게시 — SNS_PUBLISH_MODE=api + SNS_CAROUSEL_ENABLED=1 둘 다일 때만."""
    return publish_mode() == "api" and _env_on("SNS_CAROUSEL_ENABLED")


def reels_enabled() -> bool:
    """쇼핑 2채널 Instagram 릴스 게시 — SNS_PUBLISH_MODE=api + SNS_REELS_ENABLED=1 둘 다일 때만."""
    return publish_mode() == "api" and _env_on("SNS_REELS_ENABLED")


def reels_since(now: datetime | None = None) -> tuple[datetime | None, str]:
    """(since, error) — 소급 게시 방지 기준 시각. error 가 있으면 게시 보류(fail-closed · 설정을 추측하지 않는다).
    env SNS_REELS_SINCE 우선 · 없으면 첫 가동 시각을 meta_reels.json 에 1회 기록(이후 매 tick 같은 값).
    · SNS_REELS_SINCE 가 있는데 읽을 수 없으면 error(조용히 파일·지금 시각으로 떨어지지 않는다)
    · 파일을 못 쓰면 error — since 가 매 tick '지금'으로 전진해 릴스가 영영 안 올라가는 것을 막는다
    · 파일이 깨졌으면 error(운영자가 고칠 때까지 보류)"""
    raw_env = str(os.environ.get("SNS_REELS_SINCE") or "").strip()
    if raw_env:
        env_value = _parse_dt(raw_env)
        if env_value is None:
            return None, "SNS_REELS_SINCE 형식 오류: " + raw_env[:60]
        return env_value, ""
    path = _state_path().with_name("meta_reels.json")
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except OSError as error:
        return None, "meta_reels.json 읽기 실패: " + str(error)[:100]
    if text:
        try:
            saved = json.loads(text)
        except ValueError:
            return None, "meta_reels.json 깨짐"
        since = _parse_dt(saved.get("enabled_since")) if isinstance(saved, dict) else None
        if since:
            return since, ""
        return None, "meta_reels.json에 enabled_since 없음/형식 오류"
    atom = _as_kst(now)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"enabled_since": atom.isoformat(timespec="seconds")}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)     # 원자적 교체 — 동시에 읽어도 반쯤 쓴 JSON 을 보지 않는다(경쟁은 마지막 값)
    except OSError as error:
        return None, "meta_reels.json 쓰기 실패: " + str(error)[:100]
    return atom, ""


def account_key(channel: str) -> str:
    """채널 키 → Meta 계정 키(comma / commafinds). 계정이 없으면 빈 문자열."""
    return CHANNEL_ACCOUNT.get(str(channel or "").strip(), "")


# ---------------------------------------------------------------- 토큰 상태 파일
def _state_path() -> Path:
    """자동 연장 토큰 보관 파일 — 저장소 밖(WORKSPACE/.secrets). LAB_META_STATE_DIR 로 자리만 바꿀 수 있다."""
    override = str(os.environ.get("LAB_META_STATE_DIR") or "").strip()
    if override:
        return Path(override) / "meta_tokens.json"
    from mw_core import WORKSPACE_DIR
    return Path(WORKSPACE_DIR) / ".secrets" / "meta_tokens.json"


def _load_state() -> dict:
    path = _state_path()
    for candidate in (path, path.with_name(path.name + ".bak")):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def _save_state(state: dict) -> None:
    """원자적 저장 + 직전 상태 1벌 .bak 백업(상태 파일이 깨져도 새 토큰을 잃지 않는다)."""
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        if path.exists():
            try:
                shutil.copy2(path, path.with_name(path.name + ".bak"))
            except OSError:
                pass
        os.replace(tmp, path)
    except OSError as error:
        log("WARN", f"[Meta 토큰] 상태 저장 실패: {str(error)[:120]}")


def _saved_threads(state: dict, key: str) -> dict:
    threads = state.get("threads") if isinstance(state.get("threads"), dict) else {}
    saved = threads.get(key) if isinstance(threads.get(key), dict) else {}
    return saved


def _env_threads_token(key: str) -> str:
    return str(os.environ.get(META_ACCOUNTS[key]["threads_env"]) or "").strip()


def _state_token_valid(saved: dict, key: str) -> bool:
    """상태 파일 토큰을 써도 되는지 — .env 토큰이 재발급(지문 변경)됐으면 상태 토큰을 버린다."""
    token = str(saved.get("access_token") or "").strip()
    if not token:
        return False
    env_token = _env_threads_token(key)
    if env_token and saved.get("env_sig") and saved.get("env_sig") != _sig(env_token):
        return False
    expires = _parse_dt(saved.get("expires_at"))
    return expires is None or expires > _as_kst(None)


def threads_token(channel: str, state: dict | None = None) -> str:
    """Threads 토큰 — 자동 연장 상태 파일(유효기간 안 · .env 재발급 전) 우선, 없으면 .env 초기 토큰."""
    key = account_key(channel)
    if not key:
        return ""
    state = state if isinstance(state, dict) else _load_state()
    saved = _saved_threads(state, key)
    if _state_token_valid(saved, key):
        return str(saved.get("access_token") or "").strip()
    return _env_threads_token(key)


def instagram_token(channel: str) -> str:
    """Instagram(Unified Login SUAT · 만료 없음) 토큰 — .env 값만 쓴다."""
    key = account_key(channel)
    if not key:
        return ""
    return str(os.environ.get(META_ACCOUNTS[key]["ig_env"]) or "").strip()


def _expiry_of(key: str, state: dict) -> datetime | None:
    """Threads 토큰 만료 시각 — 상태 파일(.env 토큰 지문이 그대로일 때 · debug_token 으로 적은 만료도 재사용)
    → env <ENV>_EXPIRES → 없음(호출부가 debug_token 조회)."""
    saved = _saved_threads(state, key)
    env_token = _env_threads_token(key)
    sig_ok = (not env_token) or (not saved.get("env_sig")) or (saved.get("env_sig") == _sig(env_token))
    if saved.get("expires_at") and sig_ok:
        exp = _parse_dt(saved.get("expires_at"))
        if exp:
            return exp
    return _parse_dt(os.environ.get(META_ACCOUNTS[key]["threads_env"] + "_EXPIRES"))


def probe_threads_expiry(channel: str, state: dict | None = None, now: datetime | None = None):
    """debug_token(읽기 전용)으로 Threads 토큰의 실제 만료를 확인 → 상태 파일에 적는다.
    반환: datetime(만료) | "invalid"(토큰 무효) | None(확인 불가). 토큰 값은 로그·반환에 남기지 않는다."""
    atom = _as_kst(now)
    key = account_key(channel)
    if not key:
        return None
    state = state if isinstance(state, dict) else _load_state()
    token = threads_token(channel, state=state)
    if not token:
        return None
    res = _http("GET", f"{THREADS_API}/debug_token", params={"input_token": token, "access_token": token})
    if not res["ok"]:
        return None
    data = (res["json"] or {}).get("data") if isinstance(res["json"], dict) else None
    if not isinstance(data, dict):
        return None
    if data.get("is_valid") is False:
        return "invalid"
    try:
        expires_at = int(data.get("expires_at") or 0)
    except (TypeError, ValueError):
        expires_at = 0
    if expires_at <= 0:
        return None
    exp = datetime.fromtimestamp(expires_at, KST)
    threads_state = state.setdefault("threads", {})
    saved = threads_state.get(key) if isinstance(threads_state.get(key), dict) else {}
    saved = dict(saved)
    saved["expires_at"] = exp.isoformat(timespec="seconds")
    saved["token_checked_at"] = atom.isoformat(timespec="seconds")
    saved["env_sig"] = _sig(_env_threads_token(key))
    threads_state[key] = saved
    _save_state(state)
    return exp


# ---------------------------------------------------------------- HTTP
def _http(method: str, url: str, params: dict | None = None, data: dict | None = None,
          timeout: int | None = None) -> dict:
    """Meta API 호출 — 토큰·URL 은 로그·오류 문자열에 남기지 않고 응답만 돌려준다.
    반환: {"ok": bool, "status": int, "json": dict, "error": str}"""
    full = url
    if params:
        full += ("&" if "?" in full else "?") + urllib.parse.urlencode(params)
    body = urllib.parse.urlencode(data).encode("utf-8") if data else None
    req = urllib.request.Request(full, data=body, method=method, headers={
        "User-Agent": "lab-studio-meta-api/1.0",
        "Content-Type": "application/x-www-form-urlencoded",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout or HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            payload = json.loads(raw or "{}")
            return {"ok": True, "status": int(getattr(resp, "status", 200)), "json": payload, "error": ""}
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            payload = json.loads(error.read().decode("utf-8", "replace") or "{}")
            err = payload.get("error") if isinstance(payload, dict) else None
            if isinstance(err, dict):
                detail = str(err.get("error_user_msg") or err.get("message") or "")
                if err.get("code") is not None:
                    detail = (detail + f" (code {err.get('code')})").strip()
        except Exception:  # noqa: BLE001 - 오류 본문 파싱 실패는 상태코드로 대신한다
            detail = ""
        return {"ok": False, "status": int(error.code), "json": {}, "error": (detail or f"HTTP {error.code}")[:300]}
    except Exception as error:  # noqa: BLE001 - 네트워크 오류
        return {"ok": False, "status": 0, "json": {}, "error": f"{type(error).__name__}: {str(error)[:200]}"}


def _wait_container(kind: str, container_id: str, token: str, timeout: int | None = None) -> dict:
    """미디어 컨테이너 준비 상태 폴링 — FINISHED/PUBLISHED 만 통과, ERROR/EXPIRED/그 밖의 값은 실패(fail-closed).
    timeout 을 주면 그 값(초)으로 대기한다 — 릴스 영상 컨테이너는 REELS_WAIT_TIMEOUT."""
    deadline = time.monotonic() + (WAIT_TIMEOUT if timeout is None else timeout)
    last = ""
    while True:
        if kind == "threads":
            res = _http("GET", f"{THREADS_API}/{container_id}",
                        params={"fields": "status,error_message", "access_token": token})
        else:
            res = _http("GET", f"{GRAPH_API}/{container_id}",
                        params={"fields": "status_code,status", "access_token": token})
        if res["ok"]:
            body = res["json"] if isinstance(res["json"], dict) else {}
            # 2026-12-25 CA — status_code 를 먼저 읽고(Instagram), 콜론 앞 상태 단어만 쓴다
            #   (Instagram 의 status 는 "IN PROGRESS: MEDIA IS STILL BEING PROCESSED." 같은 설명 문장이다)
            raw = str(body.get("status_code") or body.get("status") or "").strip().upper()
            status = raw.split(":", 1)[0].strip().replace(" ", "_")
            last = status or "empty"
            if status in ("FINISHED", "PUBLISHED"):
                return {"ok": True, "status": status}
            if status == "IN_PROGRESS":
                pass
            elif status in ("ERROR", "EXPIRED"):
                return {"ok": False, "status": status,
                        "error": (status + ": " + str(body.get("error_message") or ""))[:200]}
            else:
                return {"ok": False, "status": status, "error": f"unexpected_status:{last}"}
        else:
            last = res["error"]
        if time.monotonic() >= deadline:
            return {"ok": False, "status": last, "error": f"status_wait_timeout ({last[:120]})"}
        time.sleep(max(0.0, WAIT_INTERVAL))


def _threads_permalink(media_id: str, token: str, acc: dict) -> str:
    res = _http("GET", f"{THREADS_API}/{media_id}", params={"fields": "permalink", "access_token": token})
    if res["ok"] and isinstance(res["json"], dict):
        url = str(res["json"].get("permalink") or "").strip()
        if url:
            return url
    return f"https://www.threads.com/@{acc['handle']}"


def _instagram_permalink(media_id: str, token: str) -> str:
    res = _http("GET", f"{GRAPH_API}/{media_id}", params={"fields": "permalink", "access_token": token})
    if res["ok"] and isinstance(res["json"], dict):
        url = str(res["json"].get("permalink") or "").strip()
        if url:
            return url
    return "https://www.instagram.com/"


def _missing_token_result(env_key: str) -> dict:
    return {"ok": False, "blocked": "missing_token", "error": env_key,
            "alert": f"[홍보] SNS API 게시 막힘 — 토큰 없음({env_key}). 집 서버 .env 확인이 필요합니다.",
            "manual": [f"집 서버 .env 에 {env_key} 추가 필요"]}


def _unknown_channel_result(channel: str) -> dict:
    return {"ok": False, "blocked": "unknown_channel", "error": f"Meta API 계정이 없는 채널: {channel}",
            "alert": f"[홍보] SNS API 게시 막힘 — 채널 '{channel}' 은 Meta API 계정이 없습니다.",
            "manual": [f"채널 '{channel}' 은 Meta API 토큰 계정 없음(browser 모드이거나 계정 확인 필요)"]}


def _instagram_content_blocked(content_type) -> bool:
    """2026-12-29 SEP — 유형이 Instagram 게시 불허인지 — mw_sns 기준표(허용: product·daily·info 뿐 · fail-closed).
    전단지·제휴(flyer·travel) + 빈 값·모르는 유형은 막는다. import 실패 시에도 허용 3종 외에는 막는다."""
    try:
        from mw_sns import sns_instagram_blocked   # 순환 import 없음(호출 시 1회)
        return bool(sns_instagram_blocked(content_type))
    except Exception:  # noqa: BLE001
        return str(content_type or "").strip().lower() not in ("product", "daily", "info")


def _instagram_blocked_result(content_type) -> dict:
    """Instagram 게시 불허 유형(전단지·제휴 flyer·travel · 빈 값·미지 유형) → API 호출 0 · Threads + hub 로만 게시."""
    return {"ok": False, "blocked": "instagram_excluded",
            "error": f"content_type={content_type!r} — Instagram 게시 허용 유형이 아님(product·daily·info 만)",
            "alert": "[홍보] Instagram 게시 막힘 — 이 유형은 Instagram에 올리지 않습니다(전단지·제휴는 Threads + hub 만).",
            "manual": ["전단지·제휴 게시물은 Threads(본문 링크 0 · 첫 댓글 링크) + hub.html 로만 게시"]}


# ---------------------------------------------------------------- Threads 게시
def _threads_publish_call(acc: dict, token: str, container_id: str) -> dict:
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads_publish",
                data={"creation_id": container_id, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "publish: " + res["error"], "container_id": container_id}
    media_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not media_id:
        return {"ok": False, "error": "no_media_id", "container_id": container_id}
    url = _threads_permalink(media_id, token, acc)
    return {"ok": True, "url": url, "media_id": media_id, "container_id": container_id,
            "method": "meta_api", "verified": "media_id"}


def _threads_publish(acc: dict, token: str, container_id: str, media: str = "CAROUSEL") -> dict:
    """미디어(이미지 캐러셀)는 준비 상태를 확인한 뒤 게시, 글(TEXT)은 준비 상태 조회 없이 바로 게시."""
    if media != "TEXT":
        wait = _wait_container("threads", container_id, token)
        if not wait.get("ok"):
            return {"ok": False, "error": "status: " + str(wait.get("error") or ""), "container_id": container_id}
    return _threads_publish_call(acc, token, container_id)


# 2026-12-29 SG — 스킴 없는 '맨 도메인'까지 잡는 링크 정규식. 오탐 방지: 일반 문장 속 마침표·영문 약어(e.g. U.S. A.M. etc.)와
#   수치(1.5kg · 2026.12.29 · 4.9점)는 잡지 않는다. 앞뒤에 단어문자·이메일/경로 기호(@ . _ / -)가 붙은 조각도 제외.
#   잡는 예: bitl.bz/NvUUlT · link.coupang.com/a/… · s.click.aliexpress.com/e/… · hub.html · naver.com · bit.ly/…
#            ozip.me/… · poery.me/… · *.com · *.kr · *.co.kr · *.me · *.bz
THREADS_BARE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9@._/-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:com|net|org|kr|me|bz|ly|io|shop|html|app|xyz|info|top|site|online|store|pub|link|cc|tv|gl|to)"
    r"(?:[/?#][^\s]*)?", re.I)


def _threads_has_link(text: str) -> bool:
    """본문(캡션)에 외부 링크(URL)가 있는지 — Threads 본문 링크 0 규칙(2026-12-29 TF).
    2026-12-29 SG — http(s)://·www. 외에 스킴 없는 맨 도메인(bitl.bz · hub.html · naver.com …)까지 잡는다."""
    raw = str(text or "")
    return bool(re.search(r"https?://|www\.", raw, re.I) or THREADS_BARE_DOMAIN_RE.search(raw))


def _threads_body_link_blocked(reason: str = "body_has_link") -> dict:
    """본문 링크 규칙 위반 → 게시하지 않음(API 호출 0).
    기본(body_has_link)은 글·캐러셀 등 Threads 본문 링크 0 — 링크·대가성 고지는 첫 번째 자기 댓글로 분리.
    2026-12-30 FL — 전단지 단일 이미지·영상(publish_threads_image/video · allow_body_link=True)은 본문 맨 끝 링크 1개만 허용한다."""
    table = {
        "body_has_link": ("[홍보] Threads 자동 게시 막힘 — 본문에 외부 링크가 있습니다. 링크는 첫 번째 댓글로 분리해야 합니다.",
                          ["sns_logs 본문에서 링크를 빼고 first_comment 로 옮겨 다시 승인해 주세요"]),
        "too_many_links": ("[홍보] Threads 자동 게시 막힘 — 본문에 링크가 2개 이상입니다(글당 링크 최대 1개).",
                           ["본문 맨 끝 제휴 링크 1개만 남기고 나머지 링크를 빼 주세요"]),
        "body_link_not_last": ("[홍보] Threads 자동 게시 막힘 — 본문 링크는 맨 끝 줄에 1개만 둬야 합니다.",
                               ["제휴 링크를 본문 마지막 줄로 옮겨 주세요"]),
        "body_link_missing": ("[홍보] Threads 자동 게시 막힘 — 전단지 본문 맨 끝 줄에 제휴 링크 1개가 필요합니다.",
                              ["본문 마지막 줄에 제휴 추적 링크를 넣어 주세요"]),
    }
    alert, manual = table.get(reason, table["body_has_link"])
    return {"ok": False, "blocked": reason, "alert": alert, "manual": manual}


def _threads_body_link_problem(body: str, allow_body_link: bool = False) -> str:
    """Threads 본문 링크 규칙 — 기본은 본문 링크 0(`body_has_link`).
    2026-12-30 FL — allow_body_link=True(전단지 단일 이미지·영상)면 **본문 맨 끝 줄에 링크 1개만** 허용:
    링크 0개 → `body_link_missing` · 2개 이상(같은 링크 중복 포함) → `too_many_links` · 맨 끝 줄이 링크가 아니다 → `body_link_not_last`.
    반환 '' 이면 통과."""
    raw = str(body or "")
    spans = []
    for m in re.finditer(r"https?://[^\s]+|www\.[^\s]+", raw, re.I):
        spans.append((m.start(), m.end()))
    for m in THREADS_BARE_DOMAIN_RE.finditer(raw):
        if any(s <= m.start() < e for s, e in spans):
            continue
        spans.append((m.start(), m.end()))
    spans.sort()
    if not allow_body_link:
        return "body_has_link" if spans else ""
    if not spans:
        return "body_link_missing"
    if len(spans) > 1:
        return "too_many_links"
    lines = [ln.strip() for ln in raw.strip().splitlines() if ln.strip()]
    s, e = spans[0]
    if not lines or lines[-1] != raw[s:e]:
        return "body_link_not_last"
    return ""


def _threads_first_comment_call(acc: dict, token: str, media_id: str, text: str) -> dict:
    """Threads 자기 첫 댓글 — 본문 media_id 를 reply_to_id 로 단 TEXT 컨테이너 → 준비(FINISHED) 확인 → threads_publish.
    2026-12-29 SEP — 컨테이너 직후 publish 하면 'The media with id … cannot be found.'(준비 전) 가 나므로
    _wait_container 로 준비를 확인한 뒤 게시하고, 같은 컨테이너 publish 를 1회 더 시도한다(새 컨테이너 중복 생성 0)."""
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                data={"media_type": "TEXT", "text": text, "reply_to_id": media_id, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "reply_container: " + res["error"]}
    container_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not container_id:
        return {"ok": False, "error": "no_reply_container_id"}
    wait = _wait_container("threads", container_id, token, timeout=THREADS_COMMENT_WAIT_TIMEOUT)
    if not wait.get("ok"):
        return {"ok": False, "status": wait.get("status"), "container_id": container_id,
                "error": "reply_status: " + str(wait.get("error") or "")}
    out: dict = {}
    for attempt in range(1, THREADS_COMMENT_PUBLISH_TRIES + 1):
        out = _threads_publish_call(acc, token, container_id)
        if out.get("ok"):
            return out
        if attempt < THREADS_COMMENT_PUBLISH_TRIES and "cannot be found" in str(out.get("error") or "").lower():
            # 'cannot be found' = 준비 전이라 게시 자체가 안 된 응답 → 같은 컨테이너 publish 만 1회 더(중복 게시 위험 0).
            # 다른 오류(응답 유실 가능)는 여기서 재시도하지 않고, _attach_threads_first_comment 가 /replies 확인 뒤 다음 시도.
            time.sleep(max(0.0, THREADS_COMMENT_RETRY_SEC))
            continue
        break
    out["container_id"] = container_id
    return out


def _threads_own_reply(acc: dict, token: str, media_id: str, text: str) -> dict | None:
    """본문에 이미 내가 같은 문구로 단 댓글이 있는지 /replies 로 확인 — 재시도 중복 게시 방지(2026-12-29 SEP)."""
    res = _http("GET", f"{THREADS_API}/{media_id}/replies",
                params={"fields": "id,text,username,permalink", "access_token": token})
    if not res.get("ok"):
        return None
    data = (res.get("json") or {}).get("data") if isinstance(res.get("json"), dict) else None
    handle = str(acc.get("handle") or "").strip().lower()
    # Threads 는 해시태그를 토픽으로 바꿔 '#' 를 떼고 돌려준다(#광고 → 광고) — 공백·# 무시하고 비교
    norm = lambda v: re.sub(r"[\s#]+", "", str(v or ""))
    want = norm(text)
    for item in (data if isinstance(data, list) else []):
        if not isinstance(item, dict):
            continue
        if (handle and str(item.get("username") or "").strip().lower() == handle
                and want and norm(item.get("text")) == want):
            return {"media_id": str(item.get("id") or ""), "url": str(item.get("permalink") or ""), "recovered": "replies"}
    return None


def _attach_threads_first_comment(acc: dict, token: str, out: dict, first_comment: str) -> dict:
    """본문 게시 성공 직후 자기 첫 댓글(추적 링크 + 대가성 고지) 게시 — 실패 1회 재시도 후 기록.
    댓글 게시가 실패해도 out['ok'](본문 게시)는 유지하고 본문을 절대 다시 게시하지 않는다."""
    note = str(first_comment or "").strip()
    if not note or not out.get("ok"):
        return out
    media_id = str(out.get("media_id") or "")
    if not media_id:
        out["first_comment"] = {"ok": False, "text": note[:THREADS_TEXT_LIMIT], "attempts": 0, "error": "no_media_id"}
        log("WARN", "[Threads] 자기 첫 댓글 건너뜀 — 본문 media_id 없음")
        return out
    if len(note) > THREADS_TEXT_LIMIT:
        out["first_comment"] = {"ok": False, "text": note[:THREADS_TEXT_LIMIT], "attempts": 0,
                                "error": f"text_too_long ({len(note)})"}
        log("WARN", f"[Threads] 자기 첫 댓글 {len(note)}자 > {THREADS_TEXT_LIMIT}자 — 게시 건너뜀(본문 게시는 유지)")
        return out
    res: dict = {}
    attempt = 0
    for attempt in range(1, THREADS_FIRST_COMMENT_ATTEMPTS + 1):
        res = _threads_first_comment_call(acc, token, media_id, note)
        if res.get("ok"):
            break
        if attempt < THREADS_FIRST_COMMENT_ATTEMPTS:
            time.sleep(max(0.0, THREADS_COMMENT_RETRY_SEC))
            found = _threads_own_reply(acc, token, media_id, note)   # 앞 시도가 실제 게시됐는데 응답만 유실된 경우
            if found:
                res = {"ok": True, "media_id": str(found.get("media_id") or ""),
                       "url": str(found.get("url") or ""), "verified": "replies_check"}
                break
    info: dict = {"ok": bool(res.get("ok")), "text": note, "attempts": attempt}
    if res.get("ok"):
        info["media_id"] = str(res.get("media_id") or "")
        info["url"] = str(res.get("url") or "")
        if res.get("verified"):
            info["verified"] = str(res.get("verified"))
    else:
        info["error"] = str(res.get("error") or "failed")[:200]
        log("WARN", f"[Threads] 자기 첫 댓글 실패(시도 {attempt}회) — 본문 media_id {media_id[:24]} · "
                    f"본문 재게시 금지 · {info['error'][:120]}")
    out["first_comment"] = info
    return out


def publish_threads_text(channel: str, text: str, first_comment: str = "") -> dict:
    """Threads 글(TEXT) 게시 — 500자를 넘으면 잘라내지 않고 blocked(text_too_long)로 알린다.
    2026-12-29 TF — 본문에 외부 링크가 있으면 blocked(body_has_link). 본문 게시 뒤 first_comment 가 있으면
    reply_to_id=본문 media_id 로 자기 첫 댓글(추적 링크 + 대가성 고지)을 게시(실패 1회 재시도 · 본문 재게시 금지)."""
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return _missing_token_result(acc["threads_env"])
    body = str(text or "").strip()
    if not body:
        return {"ok": False, "error": "empty_text"}
    if _threads_has_link(body):
        return _threads_body_link_blocked()
    if len(body) > THREADS_TEXT_LIMIT:
        return {"ok": False, "blocked": "text_too_long", "error": f"len {len(body)}",
                "alert": f"[홍보] Threads 자동 게시 막힘 — 승인된 본문이 {THREADS_TEXT_LIMIT}자를 넘어 API 로 게시할 수 없습니다({len(body)}자). 본문을 줄여 다시 승인해 주세요.",
                "manual": [f"승인된 sns_logs 본문이 {THREADS_TEXT_LIMIT}자 초과 — 대표가 줄여 재승인"]}
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                data={"media_type": "TEXT", "text": body, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "container: " + res["error"]}
    container_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not container_id:
        return {"ok": False, "error": "no_container_id"}
    out = _threads_publish(acc, token, container_id, media="TEXT")
    if out.get("ok"):
        _attach_threads_first_comment(acc, token, out, first_comment)
    return out


def publish_threads_carousel(channel: str, text: str, image_urls: list[str], first_comment: str = "") -> dict:
    """Threads 이미지 캐러셀(2~20장) — 항목 컨테이너들 → 항목 준비 대기 → CAROUSEL 컨테이너 → 준비 대기 → 공개.
    2026-12-29 TF — 본문(캡션) 외부 링크 0(있으면 body_has_link 차단) · 게시 뒤 first_comment 가 있으면 자기 첫 댓글 게시."""
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return _missing_token_result(acc["threads_env"])
    urls = [str(u).strip() for u in (image_urls or []) if str(u).strip()]
    if len(urls) < CAROUSEL_MIN or len(urls) > THREADS_CAROUSEL_MAX:
        return {"ok": False, "error": f"carousel_count ({len(urls)})"}
    body = str(text or "").strip()[:THREADS_TEXT_LIMIT]
    if _threads_has_link(body):
        return _threads_body_link_blocked()
    children: list[str] = []
    for url in urls:
        res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                    data={"media_type": "IMAGE", "image_url": url, "is_carousel_item": "true", "access_token": token})
        if not res["ok"]:
            return {"ok": False, "status": res["status"], "error": "item: " + res["error"]}
        child = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
        if not child:
            return {"ok": False, "error": "no_item_id"}
        children.append(child)
    # 2026-12-25 CA — 부모(CAROUSEL)를 만들기 전에 항목 7장이 준비(FINISHED)될 때까지 기다린다
    #   (준비 전 자식 ID 로 부모를 만들면 Meta 가 code 100 "하위 요소가 유효하지 않음" 을 돌려준다)
    for child in children:
        w = _wait_container("threads", child, token)
        if not w.get("ok"):
            return {"ok": False, "status": w.get("status"),
                    "error": "item: " + str(w.get("error") or ""), "items": children}
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                data={"media_type": "CAROUSEL", "children": ",".join(children), "text": body, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "carousel: " + res["error"]}
    parent = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not parent:
        return {"ok": False, "error": "no_carousel_id"}
    out = _threads_publish(acc, token, parent, media="CAROUSEL")
    out["items"] = children
    if out.get("ok"):
        _attach_threads_first_comment(acc, token, out, first_comment)
    return out


# ---------------------------------------------------------------- 2026-12-29 FP — Threads 단일 미디어(이미지 1장·영상 1개)·첫 댓글 복구·최근 글 조회
def publish_threads_image(channel: str, text: str, image_url: str, first_comment: str = "", *,
                          allow_body_link: bool = False) -> dict:
    """Threads 단일 이미지 게시(1장) + 자기 첫 댓글 — 전단지 카드(1080×1350) 1장용.
    publish_threads_carousel 은 2~20장만 받는다(1장 불가). 기본 규칙은 글 게시와 같다:
    본문 링크 0(있으면 blocked=body_has_link · API 호출 0) · 500자 · 게시 뒤 first_comment 가 있으면 자기 첫 댓글.
    2026-12-30 FL — 전단지 전용 allow_body_link=True: 본문 맨 끝 줄 제휴 링크 1개 직접 표시 허용(그 외 위치·2개 이상 차단 · 첫 댓글 없음)."""
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return _missing_token_result(acc["threads_env"])
    body = str(text or "").strip()
    if not body:
        return {"ok": False, "error": "empty_text"}
    link_problem = _threads_body_link_problem(body, allow_body_link=allow_body_link)
    if link_problem:
        return _threads_body_link_blocked(link_problem)
    if len(body) > THREADS_TEXT_LIMIT:
        return {"ok": False, "blocked": "text_too_long", "error": f"len {len(body)}",
                "alert": f"[홍보] Threads 자동 게시 막힘 — 승인된 본문이 {THREADS_TEXT_LIMIT}자를 넘어 API 로 게시할 수 없습니다({len(body)}자). 본문을 줄여 다시 승인해 주세요.",
                "manual": [f"승인된 sns_logs 본문이 {THREADS_TEXT_LIMIT}자 초과 — 대표가 줄여 재승인"]}
    url = str(image_url or "").strip()
    if not url:
        return {"ok": False, "error": "missing_image_url"}
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                data={"media_type": "IMAGE", "image_url": url, "text": body, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "container: " + res["error"]}
    container_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not container_id:
        return {"ok": False, "error": "no_container_id"}
    out = _threads_publish(acc, token, container_id, media="IMAGE")
    out["media_type"] = "image"
    if out.get("ok"):
        _attach_threads_first_comment(acc, token, out, first_comment)
    return out


def publish_threads_video(channel: str, text: str, video_url: str, first_comment: str = "", *,
                          allow_body_link: bool = False) -> dict:
    """Threads 영상 게시(1개) + 자기 첫 댓글 — 애드픽 공식 영상 1순위(설계서 §4-2-1).
    컨테이너(VIDEO) → 준비(FINISHED) 대기(THREADS_VIDEO_WAIT_TIMEOUT) → threads_publish. 본문 링크 0 · 500자 규칙 동일.
    2026-12-30 FL — 전단지 전용 allow_body_link=True: 본문 맨 끝 줄 제휴 링크 1개 직접 표시 허용(첫 댓글 없음)."""
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return _missing_token_result(acc["threads_env"])
    body = str(text or "").strip()
    if not body:
        return {"ok": False, "error": "empty_text"}
    link_problem = _threads_body_link_problem(body, allow_body_link=allow_body_link)
    if link_problem:
        return _threads_body_link_blocked(link_problem)
    if len(body) > THREADS_TEXT_LIMIT:
        return {"ok": False, "blocked": "text_too_long", "error": f"len {len(body)}",
                "alert": f"[홍보] Threads 자동 게시 막힘 — 승인된 본문이 {THREADS_TEXT_LIMIT}자를 넘어 API 로 게시할 수 없습니다({len(body)}자). 본문을 줄여 다시 승인해 주세요.",
                "manual": [f"승인된 sns_logs 본문이 {THREADS_TEXT_LIMIT}자 초과 — 대표가 줄여 재승인"]}
    url = str(video_url or "").strip()
    if not url:
        return {"ok": False, "error": "missing_video_url"}
    res = _http("POST", f"{THREADS_API}/{acc['threads_user']}/threads",
                data={"media_type": "VIDEO", "video_url": url, "text": body, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "container: " + res["error"]}
    container_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not container_id:
        return {"ok": False, "error": "no_container_id"}
    wait = _wait_container("threads", container_id, token, timeout=THREADS_VIDEO_WAIT_TIMEOUT)
    if not wait.get("ok"):
        return {"ok": False, "status": wait.get("status"), "container_id": container_id,
                "error": "status: " + str(wait.get("error") or "")}
    out = _threads_publish_call(acc, token, container_id)
    out["media_type"] = "video"
    if out.get("ok"):
        _attach_threads_first_comment(acc, token, out, first_comment)
    return out


def threads_find_own_reply(channel: str, media_id: str, text: str) -> dict:
    """본문에 이미 내가 같은 문구로 단 첫 댓글이 있는지 /replies 로 읽기만 한다(게시 0 · 중복 확인용).
    반환 {ok, found, media_id, url} — ok False 면 확인 실패(있음/없음 미확정)."""
    key = account_key(channel)
    if not key:
        return {"ok": False, "found": False, "media_id": "", "url": "", "error": "unknown_channel"}
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return {"ok": False, "found": False, "media_id": "", "url": "", "error": "missing_token"}
    mid = str(media_id or "").strip()
    note = str(text or "").strip()
    if not mid or not note:
        return {"ok": False, "found": False, "media_id": "", "url": "", "error": "missing_arg"}
    res = _http("GET", f"{THREADS_API}/{mid}/replies",
                params={"fields": "id,text,username,permalink", "access_token": token})
    if not res.get("ok"):
        return {"ok": False, "found": False, "media_id": "", "url": "", "error": str(res.get("error") or "replies_failed")[:200]}
    data = (res.get("json") or {}).get("data") if isinstance(res.get("json"), dict) else None
    handle = str(acc.get("handle") or "").strip().lower()
    norm = lambda v: re.sub(r"[\s#]+", "", str(v or ""))
    want = norm(note)
    for item in (data if isinstance(data, list) else []):
        if not isinstance(item, dict):
            continue
        if (handle and str(item.get("username") or "").strip().lower() == handle
                and want and norm(item.get("text")) == want):
            return {"ok": True, "found": True, "media_id": str(item.get("id") or ""),
                    "url": str(item.get("permalink") or "")}
    return {"ok": True, "found": False, "media_id": "", "url": ""}


def threads_first_comment(channel: str, media_id: str, text: str) -> dict:
    """자기 첫 댓글 1회 게시(부분 실패 복구용 · 중복 0) — /replies 먼저 확인 → 있으면 채택 · 없으면 1회 게시.
    본문을 다시 게시하지 않는다. flyer_tick R-4 와 수동 복구 절차(§5-3)가 부른다."""
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = threads_token(channel)
    if not token:
        return _missing_token_result(acc["threads_env"])
    mid = str(media_id or "").strip()
    note = str(text or "").strip()
    if not mid or not note:
        return {"ok": False, "error": "missing_arg"}
    if len(note) > THREADS_TEXT_LIMIT:
        return {"ok": False, "error": f"text_too_long ({len(note)})"}
    found = _threads_own_reply(acc, token, mid, note)
    if found:
        return {"ok": True, "already": True, "media_id": str(found.get("media_id") or ""),
                "url": str(found.get("url") or ""), "verified": "replies_check"}
    res = _threads_first_comment_call(acc, token, mid, note)
    out = {"ok": bool(res.get("ok")), "already": False,
           "media_id": str(res.get("media_id") or ""), "url": str(res.get("url") or "")}
    if not out["ok"]:
        out["error"] = str(res.get("error") or "failed")[:200]
    return out


def threads_recent_posts(channel: str, limit: int = 10) -> dict:
    """Threads 계정 최근 글 목록(GET /me/threads) — stale 회수의 중복 게시 확인용. 반환 {ok, posts:[{id,text,permalink,timestamp}], error}."""
    key = account_key(channel)
    if not key:
        return {"ok": False, "posts": [], "error": "unknown_channel"}
    token = threads_token(channel)
    if not token:
        return {"ok": False, "posts": [], "error": "missing_token"}
    n = max(1, min(50, int(limit or 10)))
    res = _http("GET", f"{THREADS_API}/me/threads",
                params={"fields": "id,text,permalink,timestamp", "limit": str(n), "access_token": token})
    if not res.get("ok"):
        return {"ok": False, "posts": [], "error": str(res.get("error") or "http_error")[:200]}
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    posts = [{"id": str(p.get("id") or ""), "text": str(p.get("text") or ""),
              "permalink": str(p.get("permalink") or ""), "timestamp": str(p.get("timestamp") or "")}
             for p in (body.get("data") or []) if isinstance(p, dict) and p.get("id")]
    return {"ok": True, "posts": posts, "error": ""}


# ---------------------------------------------------------------- Instagram 게시 (Unified Login · graph.facebook.com)
def publish_instagram_carousel(channel: str, caption: str, image_urls: list[str],
                               content_type: str = "") -> dict:
    """Instagram 이미지 캐러셀(2~10장) — 항목 컨테이너들 → CAROUSEL 컨테이너 → media_publish.
    2026-12-29 SEP — content_type 필수(기본값 없음 · fail-closed): 허용 유형 product·daily·info 외(전단지·제휴
    flyer·travel · 빈 값 · 모르는 유형)는 blocked(instagram_excluded) · API 호출 0."""
    if _instagram_content_blocked(content_type):
        return _instagram_blocked_result(content_type)
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = instagram_token(channel)
    if not token:
        return _missing_token_result(acc["ig_env"])
    urls = [str(u).strip() for u in (image_urls or []) if str(u).strip()]
    if len(urls) < CAROUSEL_MIN or len(urls) > INSTAGRAM_CAROUSEL_MAX:
        return {"ok": False, "error": f"carousel_count ({len(urls)})"}
    children: list[str] = []
    for url in urls:
        res = _http("POST", f"{GRAPH_API}/{acc['ig_user']}/media",
                    data={"image_url": url, "is_carousel_item": "true", "access_token": token})
        if not res["ok"]:
            return {"ok": False, "status": res["status"], "error": "item: " + res["error"]}
        child = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
        if not child:
            return {"ok": False, "error": "no_item_id"}
        children.append(child)
    res = _http("POST", f"{GRAPH_API}/{acc['ig_user']}/media",
                data={"media_type": "CAROUSEL", "children": ",".join(children),
                      "caption": str(caption or "").strip()[:2200], "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "carousel: " + res["error"]}
    container_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not container_id:
        return {"ok": False, "error": "no_carousel_id"}
    wait = _wait_container("instagram", container_id, token)
    if not wait.get("ok"):
        return {"ok": False, "error": "status: " + str(wait.get("error") or ""), "container_id": container_id}
    res = _http("POST", f"{GRAPH_API}/{acc['ig_user']}/media_publish",
                data={"creation_id": container_id, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "publish: " + res["error"], "container_id": container_id}
    media_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not media_id:
        return {"ok": False, "error": "no_media_id", "container_id": container_id}
    return {"ok": True, "url": _instagram_permalink(media_id, token), "media_id": media_id,
            "container_id": container_id, "method": "meta_api", "items": children}


def publish_instagram_reels(channel: str, caption: str, video_url: str,
                            container_id: str = "", on_container=None,
                            content_type: str = "") -> dict:
    """Instagram 릴스(REELS) — 영상 컨테이너 → status_code FINISHED 폴링 → media_publish.
    파일 업로드가 아니라 Meta 가 가져가는 공개 HTTPS URL(video_url)만 받는다(mp4_reviews.video_url = Storage 공개 URL).
    container_id 를 주면 새 컨테이너를 만들지 않고 그 컨테이너를 다시 쓴다(게시 직전에 끊긴 재시도 — 이중 게시 방지).
    on_container(container_id) 는 media_publish **직전**에 불린다 — 호출부가 재시도용으로 container_id 를 먼저 기록한다.
    2026-12-29 SEP — content_type 필수(기본값 없음 · fail-closed): 허용 유형 product·daily·info 외(전단지·제휴
    flyer·travel · 빈 값 · 모르는 유형)는 blocked(instagram_excluded) · API 호출 0."""
    if _instagram_content_blocked(content_type):
        return _instagram_blocked_result(content_type)
    key = account_key(channel)
    if not key:
        return _unknown_channel_result(channel)
    acc = META_ACCOUNTS[key]
    token = instagram_token(channel)
    if not token:
        return _missing_token_result(acc["ig_env"])
    url = str(video_url or "").strip()
    if not url.lower().startswith("https://"):
        return {"ok": False, "blocked": "missing_video_url", "error": "video_url",
                "alert": f"[홍보] 인스타 릴스 게시 막힘 — {channel} 영상 공개 URL 이 없습니다.",
                "manual": ["mp4_reviews.video_url(Storage 공개 URL) 확인 필요"]}
    body = str(caption or "").strip()
    if not body:
        return {"ok": False, "blocked": "empty_caption", "error": "caption",
                "alert": f"[홍보] 인스타 릴스 게시 막힘 — {channel} 캡션이 비었습니다."}
    cid = str(container_id or "").strip()
    wait = None
    if cid:                       # 재시도 — 이전에 만든 컨테이너 재사용(새 컨테이너를 만들면 이중 게시 위험)
        wait = _wait_container("instagram", cid, token, timeout=REELS_WAIT_TIMEOUT)
        if not wait.get("ok"):
            cid = ""             # 만료·오류 컨테이너는 버리고 새로 만든다
    if not cid:
        res = _http("POST", f"{GRAPH_API}/{acc['ig_user']}/media",
                    data={"media_type": "REELS", "video_url": url, "caption": body[:REELS_CAPTION_LIMIT],
                          "share_to_feed": "true", "access_token": token})
        if not res["ok"]:
            return {"ok": False, "status": res["status"], "error": "container: " + res["error"]}
        cid = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
        if not cid:
            return {"ok": False, "error": "no_container_id"}
        wait = _wait_container("instagram", cid, token, timeout=REELS_WAIT_TIMEOUT)
        if not wait.get("ok"):
            return {"ok": False, "error": "status: " + str(wait.get("error") or ""), "container_id": cid}
    container_id = cid
    if callable(on_container):    # media_publish 직전 선점 기록 — 여기서 끊겨도 다음 tick 이 같은 컨테이너를 다시 쓴다
        try:
            on_container(container_id)
        except Exception as error:  # noqa: BLE001 - 선점 기록 실패면 게시하지 않는다(기록 없는 게시 = 이중 게시 위험)
            return {"ok": False, "error": "container_record: " + f"{type(error).__name__}: {str(error)[:160]}",
                    "container_id": container_id}
    res = _http("POST", f"{GRAPH_API}/{acc['ig_user']}/media_publish",
                data={"creation_id": container_id, "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": "publish: " + res["error"], "container_id": container_id}
    media_id = str((res["json"] or {}).get("id") or "") if isinstance(res["json"], dict) else ""
    if not media_id:
        return {"ok": False, "error": "no_media_id", "container_id": container_id}
    return {"ok": True, "url": _instagram_permalink(media_id, token), "media_id": media_id,
            "container_id": container_id, "method": "meta_api", "verified": "media_id"}


# ---------------------------------------------------------------- Threads 토큰 자동 연장 (50일 주기)
def _send_alert(db, text: str) -> None:
    try:
        from mw_messages import insert_reply
        insert_reply(db, "ruda", text, None)
    except Exception as error:  # noqa: BLE001 - 알림 저장 실패가 본 작업을 막지 않는다
        log("WARN", f"[Meta 토큰] 알림 저장 오류: {str(error)[:120]}")


def refresh_threads_token(channel: str, state: dict | None = None, now: datetime | None = None) -> dict:
    """Threads 장기 토큰 연장 — 성공하면 새 토큰을 상태 파일에 저장(값은 로그에 남기지 않는다)."""
    atom = _as_kst(now)
    key = account_key(channel)
    if not key:
        return {"ok": False, "error": "unknown_channel"}
    state = state if isinstance(state, dict) else _load_state()
    token = threads_token(channel, state=state)
    if not token:
        return {"ok": False, "error": "missing_token"}
    res = _http("GET", THREADS_REFRESH_URL,
                params={"grant_type": "th_refresh_token", "access_token": token})
    if not res["ok"]:
        return {"ok": False, "status": res["status"], "error": res["error"]}
    body = res["json"] if isinstance(res["json"], dict) else {}
    new_token = str(body.get("access_token") or "").strip()
    try:
        expires_in = int(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    if not new_token or expires_in <= 0:
        return {"ok": False, "error": "invalid_refresh_response"}
    expires_at = (atom + timedelta(seconds=expires_in)).isoformat(timespec="seconds")
    threads_state = state.setdefault("threads", {})
    old = threads_state.get(key) if isinstance(threads_state.get(key), dict) else {}
    threads_state[key] = {"access_token": new_token, "expires_at": expires_at,
                          "refreshed_at": atom.isoformat(timespec="seconds"),
                          "prev_expires_at": str(old.get("expires_at") or ""),
                          "env_sig": _sig(_env_threads_token(key)),
                          "token_checked_at": atom.isoformat(timespec="seconds")}
    _save_state(state)
    return {"ok": True, "expires_at": expires_at, "expires_in": expires_in}


def tick_token_refresh(db, now: datetime | None = None) -> int:
    """만료 10일 전(발급·연장 50일 뒤) 도래한 Threads 토큰을 하루 1번 연장 시도.
    만료 시각은 상태 파일 → env <ENV>_EXPIRES → debug_token 조회 순으로 읽는다(만료일 하드코딩 없음).
    실패 알림은 계정·만료일마다 1회 · 만료 3일 전 임박 알림은 연장 시도 뒤에 1회(만료일마다)."""
    atom = _as_kst(now)
    today = atom.date().isoformat()
    state = _load_state()
    if not isinstance(state.get("threads"), dict):
        state["threads"] = {}
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}

    exps: dict[str, datetime] = {}
    for key in META_ACCOUNTS:
        acc = META_ACCOUNTS[key]
        exp = _expiry_of(key, state)
        if not exp:
            got = probe_threads_expiry(key, state=state, now=atom)
            if got == "invalid":
                log("WARN", f"[Meta 토큰] Threads @{acc['handle']} 토큰 무효(debug_token) — 재발급 필요")
                stamp = today
                if str(alerted.get(key + ":invalid") or "") != stamp:
                    alerted[key + ":invalid"] = stamp
                    _send_alert(db, f"[SNS] Threads 토큰 무효 — @{acc['handle']} · 콘솔에서 새 토큰을 발급받아 .env 를 바꿔 주세요.")
                continue
            exp = got if isinstance(got, datetime) else None
        if exp:
            exps[key] = exp

    done = 0
    if str(state.get("last_attempt_date") or "") != today:
        due_keys = [k for k, e in exps.items() if atom >= e - TOKEN_REFRESH_LEAD]
        if due_keys:
            state["last_attempt_date"] = today
            _save_state(state)
            for key in due_keys:
                acc = META_ACCOUNTS[key]
                res = refresh_threads_token(key, state=state, now=atom)
                if res.get("ok"):
                    done += 1
                    alerted.pop(key, None)
                    alerted.pop(key + ":urgent", None)
                    alerted.pop(key + ":invalid", None)
                    state["last_result"] = {"channel": key, "ok": True, "at": atom.isoformat(timespec="seconds"),
                                            "expires_at": res.get("expires_at") or "", "error": ""}
                    log("INFO", f"[Meta 토큰] Threads @{acc['handle']} 자동 연장 완료 — 만료 {str(res.get('expires_at') or '')[:19]}")
                    exps[key] = _expiry_of(key, state) or exps[key]
                    continue
                err = str(res.get("error") or "unknown")[:200]
                state["last_result"] = {"channel": key, "ok": False, "at": atom.isoformat(timespec="seconds"), "error": err}
                log("WARN", f"[Meta 토큰] Threads @{acc['handle']} 자동 연장 실패 — {err}")
                if err == "missing_token":
                    continue
                stamp = exps[key].isoformat(timespec="seconds")
                if str(alerted.get(key) or "") != stamp:
                    alerted[key] = stamp
                    _send_alert(db, f"[SNS] Threads 토큰 자동 연장 실패 — @{acc['handle']} · {err} · "
                                    f"만료 {stamp[:10]} 전에 새 토큰 발급이 필요합니다.")

    # 만료 3일 전 임박 재알림 — 연장 시도 뒤의 만료로 판정(오래 꺼져 있다 켜진 날에는 시도부터 하고 알린다)
    for key, exp in exps.items():
        acc = META_ACCOUNTS[key]
        if exp - atom <= timedelta(days=TOKEN_URGENT_DAYS):
            stamp = exp.isoformat(timespec="seconds")
            if str(alerted.get(key + ":urgent") or "") != stamp:
                alerted[key + ":urgent"] = stamp
                _send_alert(db, f"[SNS] Threads 토큰 만료 임박 — @{acc['handle']} · 만료 {stamp[:10]}. "
                                f"자동 연장이 확인되지 않았습니다. 집 서버 로그·상태 파일을 확인하고 필요하면 새 토큰을 발급해 주세요.")
                log("WARN", f"[Meta 토큰] Threads @{acc['handle']} 만료 임박({stamp[:10]}) — 연장 확인 필요")
    state["alerted"] = alerted
    _save_state(state)
    return done


# ---------------------------------------------------------------- 오늘의 한 장 카드뉴스 7장 캐러셀
_CAROUSEL_DUE_EXPR = ("coalesce((meta->>'pinned_due_at')::timestamptz, "
                      "(meta->>'publish_at_utc')::timestamptz + interval '60 seconds')")

CAROUSEL_CANDIDATE_SQL = (
    "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
    " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
    "        coalesce(upload_video_id,'') as upload_video_id, coalesce(meta,'{}'::jsonb) as meta,"
    "        " + _CAROUSEL_DUE_EXPR + " as due_at"
    " from public.mp4_reviews"
    " where channel = 'gakkeum' and upload_status = 'uploaded'"
    "   and jsonb_typeof(meta->'cardnews_prepared') = 'object'"
    "   and coalesce(meta->>'sns_carousel_status','') in ('', 'failed')"
    "   and coalesce((meta->>'sns_carousel_attempts')::int, 0) < 3"
    "   and " + _CAROUSEL_DUE_EXPR + " between now() - interval '24 hours' and now()"
    "   and (meta->>'sns_carousel_next_at' is null or (meta->>'sns_carousel_next_at')::timestamptz <= now())"
    " order by due_at asc limit 1) x"
)

# 기한(pinned_due_at) 경과 뒤 24시간 창을 넘긴 행은 게시하지 않고 expired 로 표시(과거분 일괄 게시 방지)
CAROUSEL_EXPIRE_SQL = (
    "update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
    "'{\"sns_carousel_status\": \"expired\", \"sns_carousel_error\": \"expired_window\"}'::jsonb"
    " where channel = 'gakkeum' and upload_status = 'uploaded'"
    "   and jsonb_typeof(meta->'cardnews_prepared') = 'object'"
    "   and coalesce(meta->>'sns_carousel_status','') in ('', 'failed')"
    "   and " + _CAROUSEL_DUE_EXPR + " < now() - interval '24 hours'"
)

# 게시 중(posting) 점유가 15분 넘게 남은 행 — 실패로 풀면서 시도 1회를 소모한다(무한 재게시 방지)
STALE_CLAIM_ROWS_SQL = (
    "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
    " select id::text as id, coalesce(title,'') as title, coalesce(meta,'{}'::jsonb) as meta"
    " from public.mp4_reviews"
    " where channel = 'gakkeum' and upload_status = 'uploaded'"
    "   and coalesce(meta->>'sns_carousel_status','') = 'posting'"
    "   and (meta->>'sns_carousel_claim_at')::timestamptz < now() - interval '15 minutes'"
    " order by (meta->>'sns_carousel_claim_at')::timestamptz asc limit 5) x"
)


def _recover_stale_claims(db, atom: datetime) -> int:
    """15분 넘게 posting 으로 남은 점유를 failed 로 풀고 attempts 를 1 소모(3회면 중단 알림 · 아니면 백오프).
    해제는 조건부 UPDATE(그 사이 상태·점유 시각이 그대로인 posting 행만) — 실제로 해제된 행에만 알림을 보낸다."""
    rows = _rows(db, STALE_CLAIM_ROWS_SQL)
    released = 0
    for row in rows:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        claim_at = str(meta.get("sns_carousel_claim_at") or "")
        attempts = int(meta.get("sns_carousel_attempts") or 0) + 1
        patch = {"sns_carousel_status": "failed", "sns_carousel_error": "stale_claim",
                 "sns_carousel_attempts": attempts, "sns_carousel_claim_at": None}
        if attempts >= MAX_ATTEMPTS:
            patch["sns_carousel_next_at"] = None
        else:
            patch["sns_carousel_next_at"] = (atom + timedelta(minutes=RETRY_BACKOFF_MIN[attempts - 1])).isoformat(timespec="seconds")
        sql = ("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
               + _jsonb(patch)
               + " where id = " + lit(rid) + "::uuid"
               + " and coalesce(meta->>'sns_carousel_status','') = 'posting'"
               + " and coalesce(meta->>'sns_carousel_claim_at','') = " + lit(claim_at)
               + " returning id::text as id")
        try:
            res = db.q(sql)
        except Exception as error:  # noqa: BLE001 - 해제 실패한 행은 다음 tick 에서 다시 본다
            log("WARN", f"[오늘의 한 장 SNS] 게시 점유 해제 실패 {rid[:8]}: {str(error)[:140]}")
            continue
        if not (isinstance(res, list) and res and isinstance(res[0], dict) and res[0].get("id")):
            continue          # 그 사이 posted 로 바뀌었거나 다른 프로세스가 먼저 해제 — 건드리지 않는다
        released += 1
        log("WARN", f"[오늘의 한 장 SNS] 게시 점유 해제 {rid[:8]} — attempts {attempts}/{MAX_ATTEMPTS}")
        if attempts >= MAX_ATTEMPTS:
            _send_alert(db, f"[홍보] 오늘의 한 장 카드뉴스 SNS 게시 중단 — {str(row.get('title') or '')[:60]} · "
                            f"게시 중 점유가 3회 풀려 더 시도하지 않습니다(stale_claim). 집 서버 로그 확인이 필요합니다.")
    return released


def cardnews_image_files(video_id: str) -> list[Path]:
    """카드뉴스 카드 파일 — life_card_01~07.jpg 정확히 7장만. 하나라도 없으면 빈 목록(scene_* fallback 없음)."""
    root = Path(os.environ.get("LAB_VIDEO_ROOT") or r"D:\LabStudio\videos")
    base = root / "03_assets" / str(video_id)
    files = [base / f"life_card_{i:02d}.jpg" for i in range(1, CARDNEWS_CARD_COUNT + 1)]
    if all(f.is_file() for f in files):
        return files
    return []


def upload_cardnews_images(video_id: str) -> list[str]:
    """life_card_01~07.jpg → Supabase Storage(mp4-reviews/sns-cards/<video_id>/) 공개 URL 7개."""
    files = cardnews_image_files(video_id)
    if len(files) != CARDNEWS_CARD_COUNT:
        return []
    try:
        from mw_a1_producer import upload_to_storage
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[오늘의 한 장 SNS] 이미지 업로더 불러오기 실패: {str(error)[:120]}")
        return []
    urls: list[str] = []
    for i, fp in enumerate(files, 1):
        try:
            size = fp.stat().st_size
            if size <= 0 or size > 8 * 1024 * 1024:
                return []
            urls.append(str(upload_to_storage(fp, f"sns-cards/{video_id}/card-{i:02d}.jpg", "image/jpeg")))
        except Exception as error:  # noqa: BLE001 - 한 장 실패면 캐러셀 전체를 시도하지 않는다
            log("WARN", f"[오늘의 한 장 SNS] 카드 업로드 실패 {str(video_id)[:8]} #{i}: {str(error)[:120]}")
            return []
    return urls


def _clip_line_boundary(text: str, limit: int) -> str:
    """limit 자 이내로 — 줄 경계에서 자르고 넘치면 말줄임표."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    nl = cut.rfind("\n")
    if nl >= limit // 2:
        return cut[:nl].rstrip() + "…"
    return cut.rstrip() + "…"


def _fit_caption(caption: str, limit: int) -> str:
    """뮤즈 caption 이 limit 을 넘으면 끝줄의 해시태그·출처 줄은 남기고 본문을 줄 경계로 줄인다."""
    if len(caption) <= limit:
        return caption
    lines = caption.split("\n")
    tail: list[str] = []
    while lines and (lines[-1].lstrip().startswith("#") or lines[-1].strip().startswith("출처")):
        tail.insert(0, lines.pop())
    tail_text = ("\n" + "\n".join(tail)) if tail else ""
    room = max(20, limit - len(tail_text) - 1)
    head = _clip_line_boundary("\n".join(lines).rstrip(), room)
    return (head + tail_text)[:limit]


def cardnews_caption(row: dict) -> str:
    """카드뉴스 캡션(Threads 500자 이내) — 뮤즈 caption 우선, 없으면 표지 제목 + 요약(뒤에서부터 줄임) + 출처 + 해시태그.
    출처·해시태그 줄은 남기고 요약부터 줄여 500자에 맞춘다."""
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    cn = meta.get("cardnews_prepared") if isinstance(meta.get("cardnews_prepared"), dict) else {}
    # 2026-12-25 CA — 뮤즈 caption 계약은 {first, body, hashtags} 객체다(dict 를 str() 로 그대로 게시하지 않는다)
    raw_caption = cn.get("caption")
    if isinstance(raw_caption, dict):
        first = str(raw_caption.get("first") or "").strip()
        body = str(raw_caption.get("body") or "").strip()
        tags = raw_caption.get("hashtags")
        if isinstance(tags, (list, tuple)):
            tag_line = " ".join(str(t).strip() for t in tags if str(t).strip())
        else:
            tag_line = str(tags or "").strip()
        caption = "\n\n".join(b for b in (first, body, tag_line) if b)
    else:
        caption = str(raw_caption or "").strip()
    if caption:
        return _fit_caption(caption, THREADS_TEXT_LIMIT)
    cover = cn.get("cover") if isinstance(cn.get("cover"), dict) else {}
    head = str(cover.get("title") or cn.get("title") or meta.get("topic") or row.get("title") or "").strip()
    summary = [str(x).strip() for x in (cn.get("summary") or []) if str(x).strip()]
    sources = [s for s in (cn.get("sources") or []) if isinstance(s, dict) and str(s.get("name") or "").strip()]
    source_line = ("출처: " + str(sources[0].get("name") or "").strip()) if sources else ""
    try:
        from mw_channel_config import CHANNEL_CONFIG
        tags = " ".join(str(t) for t in (CHANNEL_CONFIG.get("gakkeum", {}).get("hashtags") or []) if str(t).strip())
    except Exception:  # noqa: BLE001
        tags = ""

    def compose(lines: list[str]) -> str:
        parts = [head]
        if lines:
            parts += [""] + lines
        if source_line:
            parts += ["", source_line]
        if tags:
            parts += ["", tags]
        return "\n".join(parts).strip()

    lines = summary[:3]
    while lines and len(compose(lines)) > THREADS_TEXT_LIMIT:
        lines = lines[:-1]
    out = compose(lines)
    if len(out) > THREADS_TEXT_LIMIT:
        tail = ("\n\n" + source_line if source_line else "") + ("\n\n" + tags if tags else "")
        room = max(10, THREADS_TEXT_LIMIT - len(tail) - 1)
        out = (head[:room].rstrip() + "…" + tail)[:THREADS_TEXT_LIMIT]
    return out


def _publish_due(meta: dict) -> datetime | None:
    """게시 기한 = pinned_due_at(게시+1분) · 없으면 publish_at_utc+60초 · 둘 다 없으면 None(게시 안 함)."""
    due = _parse_dt(meta.get("pinned_due_at"))
    if due:
        return due
    published = _parse_dt(meta.get("publish_at_utc"))
    return (published + timedelta(seconds=60)) if published else None


def _claim_carousel(db, review_id: str, atom: datetime) -> bool:
    """게시 전 점유(claim) — 상태가 '' 또는 failed 인 행만 posting 으로 바꾼다. 실패하면 다른 처리 중."""
    sql = ("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
           + _jsonb({"sns_carousel_status": "posting", "sns_carousel_claim_at": atom.isoformat(timespec="seconds")})
           + " where id = " + lit(review_id) + "::uuid"
             " and coalesce(meta->>'sns_carousel_status','') in ('', 'failed')"
             " returning id::text as id")
    try:
        rows = db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[오늘의 한 장 SNS] 게시 점유 실패 {review_id[:8]}: {str(error)[:140]}")
        return False
    return bool(rows) and isinstance(rows[0], dict) and bool(rows[0].get("id"))


def _patch_meta(db, review_id: str, patch: dict) -> None:
    db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
         + _jsonb(patch) + " where id = " + lit(review_id) + "::uuid")


def publish_cardnews_carousel(row: dict, now: datetime | None = None, prev: dict | None = None,
                              db=None, review_id: str = "") -> dict:
    """카드뉴스 7장 → Storage 공개 URL → Instagram 캐러셀 게시(@comma.seat·@alzzajikgu 2계정 · Threads 게시 안 함 2026-12-31 GK).
    db 를 주면 플랫폼 성공 직후마다 진행(성공분)을 meta 에 바로 저장한다(크래시로 인한 중복 게시 차단)."""
    atom = _as_kst(now)
    prev = prev if isinstance(prev, dict) else {}
    video_id = str(row.get("id") or "").strip()
    rid = review_id or video_id

    images = [str(u) for u in (prev.get("images") or []) if str(u).strip()]
    if len(images) < CAROUSEL_MIN:
        images = upload_cardnews_images(video_id)
        if len(images) >= CAROUSEL_MIN and db is not None:
            _patch_meta(db, rid, {"sns_carousel_images": images})
    if len(images) < CAROUSEL_MIN:
        return {"ok": False, "error": "cardnews_images_missing", "not_ready": True, "blocked": False}

    caption = str(prev.get("caption") or "").strip()
    if not caption:
        caption = cardnews_caption(row)
        if caption and db is not None:
            _patch_meta(db, rid, {"sns_carousel_caption": caption})

    # 2026-12-31 GK — 오늘의 한 장은 Threads 게시 안 함(대표님 지시): Threads 호출 0 · Instagram 캐러셀만(2계정)
    threads = {"ok": False, "skipped": "threads_off"}
    ig_prev = prev.get("instagram") if isinstance(prev.get("instagram"), dict) else {}
    if ig_prev.get("ok"):
        instagram = ig_prev
    else:
        instagram = publish_instagram_carousel("gakkeum", caption, images, content_type="info")
        if instagram.get("ok") and db is not None:
            _patch_meta(db, rid, {"sns_carousel_instagram": instagram})
    # 2026-12-25 AZ — 같은 카드뉴스 7장을 @alzzajikgu(쉼표 직구템) Instagram 에도 함께 게시한다
    #   2026-12-31 GK — Threads 게시 안 함: @alzzajikgu Threads 도 호출 0 · Instagram 만
    threads_finds = {"ok": False, "skipped": "threads_off"}
    finds_ig_prev = prev.get("instagram_finds") if isinstance(prev.get("instagram_finds"), dict) else {}
    if finds_ig_prev.get("ok"):
        instagram_finds = finds_ig_prev
    else:
        instagram_finds = publish_instagram_carousel(CAROUSEL_FINDS_CHANNEL, caption, images, content_type="info")
        if instagram_finds.get("ok") and db is not None:
            _patch_meta(db, rid, {"sns_carousel_instagram_finds": instagram_finds})

    # 2026-12-31 GK — Threads 게시 안 함: 성공 조건은 Instagram 2계정(comma·commafinds)만
    ok = bool(instagram.get("ok")) and bool(instagram_finds.get("ok"))
    blocked = bool(instagram.get("blocked") or instagram_finds.get("blocked"))
    errors = []
    if not instagram.get("ok"):
        errors.append("instagram: " + str(instagram.get("error") or ""))
    if not instagram_finds.get("ok"):
        errors.append("instagram_finds: " + str(instagram_finds.get("error") or ""))
    return {"ok": ok, "blocked": blocked, "error": " · ".join(errors)[:300], "images": images, "caption": caption,
            "threads": threads, "instagram": instagram, "threads_finds": threads_finds,
            "instagram_finds": instagram_finds, "at": atom.isoformat(timespec="seconds")}


def _progress(meta: dict) -> dict:
    """meta 에 저장된 진행 상태(이미지·캡션·플랫폼 성공분)를 publish_cardnews_carousel 의 prev 모양으로."""
    return {"images": meta.get("sns_carousel_images") or [],
            "caption": meta.get("sns_carousel_caption") or "",
            "threads": meta.get("sns_carousel_threads") if isinstance(meta.get("sns_carousel_threads"), dict) else {},
            "instagram": meta.get("sns_carousel_instagram") if isinstance(meta.get("sns_carousel_instagram"), dict) else {},
            "threads_finds": meta.get("sns_carousel_threads_finds") if isinstance(meta.get("sns_carousel_threads_finds"), dict) else {},
            "instagram_finds": meta.get("sns_carousel_instagram_finds") if isinstance(meta.get("sns_carousel_instagram_finds"), dict) else {}}


def _sns_log_exists(db, review_id: str, channel: str = "gakkeum") -> bool:
    """sns_logs 멱등 — 같은 mp4_review 의 해당 계정 채널 daily 기록이 이미 있으면 다시 넣지 않는다."""
    try:
        rows = db.q("select 1 as x from public.sns_logs where channel = " + lit(channel) + " and kind = 'daily' "
                    "and evidence->>'mp4_review_id' = " + lit(review_id) + " limit 1")
        return bool(rows)
    except Exception:  # noqa: BLE001 - 확인 실패 시 기록을 막지 않는다(기록은 게시와 다른 단계)
        return False


def _log_cardnews_sns(db, row: dict, res: dict, atom: datetime, channel: str = "gakkeum") -> str:
    """카드 1건 = sns_logs kind='daily' 1행(platform='instagram' · 2026-12-31 GK Threads 게시 안 함) — 7:3 일상 비율에 그대로 반영된다. 멱등.
    channel='commafinds' 면 @alzzajikgu 게시분(instagram_finds)을 기록한다."""
    rid = str(row.get("id") or "")
    if _sns_log_exists(db, rid, channel):
        return ""
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    cn = meta.get("cardnews_prepared") if isinstance(meta.get("cardnews_prepared"), dict) else {}
    topic = str(cn.get("title") or row.get("title") or "").strip()[:300]
    suffix = "_finds" if str(channel) == CAROUSEL_FINDS_CHANNEL else ""
    threads = res.get("threads" + suffix) if isinstance(res.get("threads" + suffix), dict) else {}
    instagram = res.get("instagram" + suffix) if isinstance(res.get("instagram" + suffix), dict) else {}
    ev = {"mp4_review_id": rid, "video_id": str(row.get("upload_video_id") or ""),
          "card_set": "life_card", "image_count": len(res.get("images") or []),
          "threads": {"url": threads.get("url") or "", "media_id": threads.get("media_id") or ""},
          "instagram": {"url": instagram.get("url") or "", "media_id": instagram.get("media_id") or ""},
          "caption": (res.get("caption") or "")[:800], "at": atom.isoformat(timespec="seconds")}
    sql = ("insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, link_url, "
           "status, posted_url, evidence) values ("
           + ", ".join([lit("routine"), lit(str(row.get("slot_key") or "")), lit(channel), lit("instagram"),
                        lit("daily"), lit(topic), lit(str(res.get("caption") or "")[:4000]), lit(""),
                        lit("posted"), lit(str(instagram.get("url") or "")[:500]), _jsonb(ev)]) +
           ") returning id::text as id")
    rows = db.q(sql)
    return str(rows[0].get("id") or "") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else ""


def tick_cardnews_carousel(db, now: datetime | None = None) -> int:
    """게시 기한이 지난 '오늘의 한 장' 업로드 완료분 1건을 Instagram 캐러셀로 게시(1 tick 1건 · Threads 게시 안 함 2026-12-31 GK).
    기한 뒤 24시간 창을 넘긴 행은 expired 로 제외 · 실패는 백오프(1회 +5분 · 2회 +15분 · 3회째 중단) · 준비 안 된 사유는 시도 횟수 미소모."""
    if not carousel_enabled():
        return 0
    atom = _as_kst(now)
    today = atom.date().isoformat()
    try:
        _recover_stale_claims(db, atom)
        db.q(CAROUSEL_EXPIRE_SQL)
    except Exception as error:  # noqa: BLE001 - 정리 실패가 게시를 막지 않는다
        log("WARN", f"[오늘의 한 장 SNS] 만료·점유 정리 오류: {str(error)[:160]}")
    rows = _rows(db, CAROUSEL_CANDIDATE_SQL)
    for row in rows[:1]:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        due = _publish_due(meta)
        if not due or atom < due:
            continue
        if atom > due + CAROUSEL_WINDOW:
            _patch_meta(db, rid, {"sns_carousel_status": "expired", "sns_carousel_error": "expired_window"})
            continue
        nxt = _parse_dt(meta.get("sns_carousel_next_at"))
        if nxt and atom < nxt:
            continue
        if not _claim_carousel(db, rid, atom):
            continue
        attempts = int(meta.get("sns_carousel_attempts") or 0)
        prev = _progress(meta)
        try:
            res = publish_cardnews_carousel(row, atom, prev=prev, db=db, review_id=rid)
        except Exception as error:  # noqa: BLE001 - 예외도 실패로 기록해 점유가 남지 않게 한다
            res = {"ok": False, "blocked": False, "error": f"{type(error).__name__}: {str(error)[:200]}"}
        if res.get("ok"):
            _patch_meta(db, rid, {
                "sns_carousel_status": "posted", "sns_carousel_error": "", "sns_carousel_next_at": None,
                "sns_carousel_attempts": attempts + 1,
                "sns_carousel": {"threads": res.get("threads") or {}, "instagram": res.get("instagram") or {},
                                 "threads_finds": res.get("threads_finds") or {},
                                 "instagram_finds": res.get("instagram_finds") or {},
                                 "images": res.get("images") or [], "caption": res.get("caption") or ""}})
            try:
                _log_cardnews_sns(db, row, res, atom)
                _log_cardnews_sns(db, row, res, atom, channel=CAROUSEL_FINDS_CHANNEL)
            except Exception as error:  # noqa: BLE001 - 기록 실패가 게시를 되돌리지 않는다
                log("WARN", f"[오늘의 한 장 SNS] sns_logs 기록 실패: {str(error)[:140]}")
            log("INFO", f"[오늘의 한 장 SNS] 카드뉴스 캐러셀 게시 완료 {rid[:8]} — "
                        f"Instagram {str((res.get('instagram') or {}).get('url') or '-')[:70]} · "
                        f"@alzzajikgu Instagram {str((res.get('instagram_finds') or {}).get('url') or '-')[:70]} "
                        f"(Threads 게시 안 함)")
            return 1
        not_ready = bool(res.get("blocked")) or res.get("error") == "cardnews_images_missing"
        if not_ready:
            # 토큰·이미지 준비 안 됨 — 시도 횟수를 쓰지 않고 30분 뒤 다시 본다
            retry_at = (atom + timedelta(minutes=SETUP_RETRY_MIN)).isoformat(timespec="seconds")
            patch = {"sns_carousel_status": "failed", "sns_carousel_error": str(res.get("error") or "")[:300],
                     "sns_carousel_next_at": retry_at}
            if str(meta.get("sns_carousel_setup_alert_date") or "") != today:
                patch["sns_carousel_setup_alert_date"] = today
                _send_alert(db, f"[SNS] 오늘의 한 장 카드뉴스 게시 준비 안 됨 — {str(row.get('title') or '')[:50]} · "
                                f"{str(res.get('error') or '')[:120]} · 30분마다 다시 시도합니다.")
            _patch_meta(db, rid, patch)
            log("WARN", f"[오늘의 한 장 SNS] 준비 안 됨 {rid[:8]} — {str(res.get('error') or '')[:160]} (시도 횟수 유지)")
            continue
        new_attempts = attempts + 1
        patch = {"sns_carousel_status": "failed", "sns_carousel_error": str(res.get("error") or "")[:300],
                 "sns_carousel_attempts": new_attempts, "sns_carousel_claim_at": None}
        patch["sns_carousel"] = {"threads": res.get("threads") or {}, "instagram": res.get("instagram") or {},
                                 "threads_finds": res.get("threads_finds") or {},
                                 "instagram_finds": res.get("instagram_finds") or {},
                                 "images": res.get("images") or [], "caption": res.get("caption") or ""}
        if new_attempts >= MAX_ATTEMPTS:
            patch["sns_carousel_next_at"] = None
            _send_alert(db, f"[홍보] 오늘의 한 장 카드뉴스 SNS 게시 실패 — {str(row.get('title') or '')[:60]} · "
                            f"3회 시도 후 중단({str(res.get('error') or '')[:160]}). 집 서버 로그 확인이 필요합니다.")
        else:
            patch["sns_carousel_next_at"] = (atom + timedelta(
                minutes=RETRY_BACKOFF_MIN[min(new_attempts, len(RETRY_BACKOFF_MIN)) - 1])).isoformat(timespec="seconds")
        _patch_meta(db, rid, patch)
        log("WARN", f"[오늘의 한 장 SNS] 카드뉴스 캐러셀 게시 실패 {rid[:8]} ({new_attempts}/{MAX_ATTEMPTS}) — {str(res.get('error') or '')[:160]}")
    return 0


# ---------------------------------------------------------------- 쇼핑 2채널 Instagram 릴스 (2026-12-26 IR)
_REELS_DUE_EXPR = ("coalesce((meta->>'publish_at_utc')::timestamptz, uploaded_at) + interval '60 seconds'")
_REELS_NOTICE = {"date": "", "key": ""}


def reels_candidate_sql(since: datetime | None = None, exclude_product: bool = False) -> str:
    """릴스 게시 후보 1건 — 업로드 완료(upload_status='uploaded') · 미게시 · 시도<3 · 공개(due) 뒤 24시간 창 안.
    since 가 있으면 그 시각 이후에 업로드된 영상만(소급 게시 방지).
    2026-12-30 PPAUSE — exclude_product=True(일반 상품 제휴 SNS 일시 중지)면 product(content_type 없음 포함) 행을 후보에서 뻔다."""
    since_sql = ""
    if since is not None:
        since_sql = ("   and uploaded_at >= "
                     + lit(since.astimezone(KST).isoformat(timespec="seconds")) + "::timestamptz\n")
    pause_sql = ""
    if exclude_product:   # 2026-12-30 PPAUSE — 상품(내수·직구 · content_type 없음 포함) 릴스는 후보에서 뻔다
        pause_sql = "   and coalesce(nullif(trim(meta->>'content_type'),''),'product') <> 'product'\n"
    return (
        "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
        " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
        "        coalesce(upload_video_id,'') as upload_video_id, coalesce(video_url,'') as video_url,"
        "        coalesce(meta,'{}'::jsonb) as meta, " + _REELS_DUE_EXPR + " as due_at"
        " from public.mp4_reviews"
        " where channel in ('comma','commafinds') and upload_status = 'uploaded'"
        "   and coalesce(meta->'link_waiting'->>'status','') <> 'waiting'"   # 2026-12-28 CML — 내수 제휴 링크 대기 중에는 릴스를 올리지 않는다
        "   and coalesce(meta->>'content_type','') not in ('flyer','travel')"   # 2026-12-29 SEP — 전단지·제휴 유형은 Instagram 제외
        "   and coalesce(meta->>'sns_reels_status','') in ('', 'failed')"
        "   and coalesce((meta->>'sns_reels_attempts')::int, 0) < 3"
        "   and " + _REELS_DUE_EXPR + " between now() - interval '24 hours' and now()"
        + since_sql + pause_sql +
        "   and (meta->>'sns_reels_next_at' is null or (meta->>'sns_reels_next_at')::timestamptz <= now())"
        " order by due_at asc limit 1) x"
    )


REELS_STALE_CLAIM_ROWS_SQL = (
    "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
    " select id::text as id, coalesce(title,'') as title, channel, coalesce(meta,'{}'::jsonb) as meta"
    " from public.mp4_reviews"
    " where channel in ('comma','commafinds','gakkeum') and upload_status = 'uploaded'"   # 2026-12-31 GK — 오늘의 한 장 릴스 포함
    "   and coalesce(meta->>'sns_reels_status','') = 'posting'"
    "   and (meta->>'sns_reels_claim_at')::timestamptz < now() - interval '15 minutes'"
    " order by (meta->>'sns_reels_claim_at')::timestamptz asc limit 5) x"
)

# 게시는 성공했는데 sns_logs 기록이 실패한 행 — 재게시 없이 기록만 다시 시도한다(실패가 이어지면 5분 간격)
REELS_UNLOGGED_SQL = (
    "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
    " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
    "        coalesce(upload_video_id,'') as upload_video_id, coalesce(meta,'{}'::jsonb) as meta"
    " from public.mp4_reviews"
    " where channel in ('comma','commafinds') and upload_status = 'uploaded'"
    "   and coalesce(meta->>'sns_reels_status','') = 'posted'"
    "   and coalesce(meta->>'sns_reels_logged','') <> 'true'"
    "   and jsonb_typeof(meta->'sns_reels') = 'object'"
    "   and (meta->>'sns_reels_log_next_at' is null or (meta->>'sns_reels_log_next_at')::timestamptz <= now())"
    " order by updated_at asc limit 3) x"
)


def _reels_notice(db, atom: datetime, key: str, text: str) -> None:
    """릴스 준비 안 됨 알림 — 같은 사유(key)로 하루 1회만 보낸다."""
    today = atom.date().isoformat()
    if _REELS_NOTICE.get("date") == today and _REELS_NOTICE.get("key") == key:
        return
    _REELS_NOTICE["date"] = today
    _REELS_NOTICE["key"] = key
    _send_alert(db, text)


def _recover_reels_stale_claims(db, atom: datetime) -> int:
    """15분 넘게 posting 으로 남은 릴스 점유를 failed 로 풀고 attempts 를 1 소모(3회면 중단 알림 · 아니면 백오프).
    해제는 조건부 UPDATE(그 사이 상태·점유 시각이 그대로인 posting 행만) — 실제로 해제된 행에만 알림을 보낸다."""
    rows = _rows(db, REELS_STALE_CLAIM_ROWS_SQL)
    released = 0
    for row in rows:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        claim_at = str(meta.get("sns_reels_claim_at") or "")
        attempts = int(meta.get("sns_reels_attempts") or 0) + 1
        patch = {"sns_reels_status": "failed", "sns_reels_error": "stale_claim",
                 "sns_reels_attempts": attempts, "sns_reels_claim_at": None}
        if attempts >= MAX_ATTEMPTS:
            patch["sns_reels_next_at"] = None
        else:
            patch["sns_reels_next_at"] = (atom + timedelta(minutes=RETRY_BACKOFF_MIN[attempts - 1])).isoformat(timespec="seconds")
        sql = ("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
               + _jsonb(patch)
               + " where id = " + lit(rid) + "::uuid"
               + " and coalesce(meta->>'sns_reels_status','') = 'posting'"
               + " and coalesce(meta->>'sns_reels_claim_at','') = " + lit(claim_at)
               + " returning id::text as id")
        try:
            res = db.q(sql)
        except Exception as error:  # noqa: BLE001 - 해제 실패한 행은 다음 tick 에서 다시 본다
            log("WARN", f"[쇼핑 릴스] 게시 점유 해제 실패 {rid[:8]}: {str(error)[:140]}")
            continue
        if not (isinstance(res, list) and res and isinstance(res[0], dict) and res[0].get("id")):
            continue          # 그 사이 posted 로 바뀌었거나 다른 프로세스가 먼저 해제 — 건드리지 않는다
        released += 1
        log("WARN", f"[쇼핑 릴스] 게시 점유 해제 {rid[:8]} — attempts {attempts}/{MAX_ATTEMPTS}")
        if attempts >= MAX_ATTEMPTS:
            _send_alert(db, f"[홍보] 쇼핑 릴스 게시 중단 — {str(row.get('title') or '')[:60]} · "
                            f"게시 중 점유가 3회 풀려 더 시도하지 않습니다(stale_claim). 집 서버 로그 확인이 필요합니다.")
    return released


def _recover_reels_logs(db, atom: datetime) -> int:
    """게시는 성공했는데 sns_logs 기록이 실패한 행 — 재게시 없이 sns_logs 기록만 다시 시도(실패가 이어지면 5분 뒤)."""
    rows = _rows(db, REELS_UNLOGGED_SQL)
    done = 0
    for row in rows:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        saved = meta.get("sns_reels") if isinstance(meta.get("sns_reels"), dict) else {}
        if not saved:
            continue
        res = {"ok": True, "url": str(saved.get("url") or ""), "media_id": str(saved.get("media_id") or ""),
               "container_id": str(saved.get("container_id") or "")}
        logged = _log_reels_sns(db, row, res, str(saved.get("caption") or ""), str(saved.get("video_url") or ""),
                                atom, int(meta.get("sns_reels_attempts") or 0))
        if logged:
            _patch_meta(db, rid, {"sns_reels_logged": True, "sns_reels_log_next_at": None})
            done += 1
            log("INFO", f"[쇼핑 릴스] sns_logs 기록 복구 {rid[:8]} — {logged[:8]}")
        else:
            _patch_meta(db, rid, {"sns_reels_log_next_at": (atom + timedelta(minutes=RETRY_BACKOFF_MIN[0])).isoformat(timespec="seconds")})
            log("WARN", f"[쇼핑 릴스] sns_logs 기록 복구 실패 {rid[:8]} — 5분 뒤 재시도")
    return done


def reels_caption(row: dict) -> str:
    """인스타 릴스 캡션 — 대가성 문구(맨 첫 줄 · 더보기 전) + 제목 + 프로필 허브 안내 + 채널 해시태그(최대 3개).
    대가성 문구가 비거나 인포크·life.market 문구가 들어가면 빈 문자열(게시 차단 — fail-closed)."""
    ch = str(row.get("channel") or "").strip()
    conf = CHANNEL_CONFIG.get(ch) or {}
    title = str(row.get("title") or "").strip()[:120]
    if not title:
        return ""
    from mw_sns import ad_disclosure, channel_affiliate_platform   # 순환 import 없음(호출 시 1회)
    disclosure = str(ad_disclosure(channel_affiliate_platform(ch)) or "").strip()
    if not disclosure:
        return ""        # 대가성 문구가 없으면 광고 게시 금지(fail-closed)
    tags = " ".join(str(t).strip() for t in (conf.get("hashtags") or [])[:REELS_HASHTAG_MAX] if str(t).strip())
    # 2026-12-29 TF — 대가성 고지 첫 줄(더보기 전): [disclosure, title, hub note, tags] (12-26 회귀 복구)
    parts = [disclosure, title, REELS_HUB_NOTE]
    if tags:
        parts.append(tags)
    caption = "\n\n".join(parts).strip()[:REELS_CAPTION_LIMIT]
    low = caption.lower()
    if any(marker in low for marker in REELS_BANNED_MARKERS):
        return ""
    return caption


def _claim_reels(db, review_id: str, atom: datetime) -> bool:
    """게시 전 점유(claim) — 상태가 '' 또는 failed 인 행만 posting 으로 바꾼다. 실패하면 다른 처리 중."""
    sql = ("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
           + _jsonb({"sns_reels_status": "posting", "sns_reels_claim_at": atom.isoformat(timespec="seconds")})
           + " where id = " + lit(review_id) + "::uuid"
             " and coalesce(meta->>'sns_reels_status','') in ('', 'failed')"
             " returning id::text as id")
    try:
        rows = db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[쇼핑 릴스] 게시 점유 실패 {review_id[:8]}: {str(error)[:140]}")
        return False
    return bool(rows) and isinstance(rows[0], dict) and bool(rows[0].get("id"))


def _reels_log_state(db, review_id: str, channel: str = "") -> tuple[bool, str, str]:
    """이 리뷰의 인스타 릴스 sns_logs 행 — (조회 성공, id, status). 조회 실패면 (False, "", "") → 호출부는 게시 보류.
    channel 을 주면 그 채널 행만 본다(2026-12-31 GK — 오늘의 한 장 릴스 2계정: 채널별 1행)."""
    try:
        rows = db.q("select id::text as id, status from public.sns_logs where platform = 'instagram' and kind = 'reels' "
                    "and evidence->>'mp4_review_id' = " + lit(review_id)
                    + (" and channel = " + lit(channel) if channel else "") + " order by created_at desc limit 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[쇼핑 릴스] sns_logs 조회 실패 {review_id[:8]} — 게시 보류: {str(error)[:120]}")
        return False, "", ""
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return True, str(rows[0].get("id") or ""), str(rows[0].get("status") or "")
    return True, "", ""


def _reels_recent_duplicate(db, channel: str, title: str, now: datetime) -> bool | None:
    """같은 채널·같은 제목의 릴스 posted 행이 최근 14일 안에 있는지 — True 중복 · False 없음 · None 확인 실패."""
    topic = str(title or "").strip()[:300]
    if not topic:
        return False
    try:
        rows = db.q("select 1 as x from public.sns_logs where platform = 'instagram' and kind = 'reels' "
                    "and status = 'posted' and channel = " + lit(channel) + " and topic = " + lit(topic) +
                    " and created_at > " + lit((now - timedelta(days=14)).isoformat()) + " limit 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[쇼핑 릴스] 중복 검사 실패 — 게시 보류: {str(error)[:120]}")
        return None
    return bool(rows)


def _log_reels_sns(db, row: dict, res: dict, caption: str, video_url: str, atom: datetime, attempts: int,
                   status: str = "", decision: str = "", channel: str = "") -> str:
    """릴스 게시 결과 1건 = sns_logs 1행(platform='instagram' · kind='reels') — 같은 리뷰 행이 있으면 갱신(멱등).
    status: posted(성공) · failed(3회 최종 실패) · skipped(중복 등 사유). posted 면 evidence.post 로 pipeline_tracking O.
    channel 을 주면 그 채널(계정) 행으로 기록한다(2026-12-31 GK — 오늘의 한 장 릴스 2계정)."""
    rid = str(row.get("id") or "")
    ch = str(channel or row.get("channel") or "")
    ok = bool(res.get("ok"))
    final_status = status or ("posted" if ok else "failed")
    ev = {"mp4_review_id": rid, "video_id": str(row.get("upload_video_id") or ""), "channel": ch,
          "format": "reels", "video_url": video_url[:500], "caption": caption[:800], "attempts": attempts,
          "decision": decision, "error": "" if ok else str(res.get("error") or "")[:300],
          "at": atom.isoformat(timespec="seconds")}
    if ok:
        ev["post"] = {"at": atom.isoformat(timespec="seconds"), "url": str(res.get("url") or ""),
                      "method": "meta_api", "media_id": str(res.get("media_id") or ""),
                      "container_id": str(res.get("container_id") or "")}
    url = str(res.get("url") or "")[:500] if ok else ""
    try:
        state_ok, existing, _state = _reels_log_state(db, rid, ch)
        if not state_ok:
            return ""        # 조회 실패 — 기록 중복 여부를 모르니 쓰지 않는다(다음 복구 tick 에서 다시)
        if existing:
            db.q("update public.sns_logs set status = " + lit(final_status) + ", posted_url = " + lit(url)
                 + ", body = " + lit(caption[:4000])
                 + ", evidence = coalesce(evidence, '{}'::jsonb) || " + _jsonb(ev)
                 + " where id = " + lit(existing))
            return existing
        rows = db.q("insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, link_url, "
                    "status, posted_url, evidence) values ("
                    + ", ".join([lit("followup"), lit(str(row.get("slot_key") or "")), lit(ch), lit("instagram"),
                                 lit("reels"), lit(str(row.get("title") or "").strip()[:300]),
                                 lit(caption[:4000]), lit(""), lit(final_status), lit(url), _jsonb(ev)]) +
                    ") returning id::text as id")
        return str(rows[0].get("id") or "") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else ""
    except Exception as error:  # noqa: BLE001 - 기록 실패가 게시를 되돌리지 않는다(호출부가 복구 상태로 남긴다)
        log("WARN", f"[쇼핑 릴스] sns_logs 기록 실패 {rid[:8]}: {str(error)[:140]}")
        return ""


def _reels_gap_ok(db, now: datetime) -> bool:
    """기존 MIN_GAP_MIN(5분) 전역 간격 재사용 — Threads(_gap_ok)와 같은 기준(sns_logs posted 의 post.at)."""
    try:
        from mw_sns_post import _gap_ok
        return bool(_gap_ok(db, now))
    except Exception as error:  # noqa: BLE001 - 확인 실패 시 게시하지 않는다(fail-closed)
        log("WARN", f"[쇼핑 릴스] 간격 확인 실패: {str(error)[:120]}")
        return False


def tick_instagram_reels(db, now: datetime | None = None) -> int:
    """업로드 완료된 쇼핑 2채널 MP4 1건을 Instagram 릴스로 게시(1 tick 1건).
    공개(publish_at_utc)+60초 뒤 · 24시간 창 안 · since(첫 가동/env SNS_REELS_SINCE) 이후 업로드분만 ·
    posting 점유 · 실패 백오프(1회 +5분 · 2회 +15분 · 3회째 중단) · 준비 안 된 사유는 시도 횟수 미소모 ·
    sns_logs 조회 실패·since 설정 문제·중복 검사 실패는 게시 보류(fail-closed)."""
    if not reels_enabled():
        return 0
    atom = _as_kst(now)
    # 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지 스위치(못 읽으면 중지 · fail-closed)
    try:
        from mw_settings import product_sns_paused
        product_paused = bool(product_sns_paused(db))
    except Exception as error:  # noqa: BLE001 - 스위치 확인 실패 = 상품 릴스 게시 보류
        log("WARN", f"[쇼핑 릴스] 상품 제휴 중지 스위치 확인 실패 — 상품 릴스 게시 보류: {str(error)[:120]}")
        product_paused = True
    try:
        _recover_reels_stale_claims(db, atom)
    except Exception as error:  # noqa: BLE001 - 정리 실패가 게시를 막지 않는다
        log("WARN", f"[쇼핑 릴스] 점유 정리 오류: {str(error)[:160]}")
    try:
        _recover_reels_logs(db, atom)
    except Exception as error:  # noqa: BLE001 - 기록 복구 실패가 게시를 막지 않는다
        log("WARN", f"[쇼핑 릴스] 기록 복구 오류: {str(error)[:160]}")
    since, since_error = reels_since(atom)
    if since_error:
        _reels_notice(db, atom, "since:" + since_error[:40],
                      f"[SNS] 쇼핑 릴스 게시 보류 — 소급 기준 시각(SNS_REELS_SINCE·meta_reels.json) 문제: "
                      f"{since_error[:160]}. 고치기 전까지 릴스를 게시하지 않습니다.")
        return 0
    rows = _rows(db, reels_candidate_sql(since, exclude_product=product_paused))
    for row in rows[:1]:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        # mp4_reviews 의 comma·commafinds 업로드 영상은 전부 소싱 상품 영상(product) — content_type 미기재 기존 행은 product 로 해석
        ctype = str(meta.get("content_type") or "product").strip()
        if product_paused and ctype.lower() in ("", "product"):
            # 2026-12-30 PPAUSE — 일반 상품 제휴 SNS 일시 중지: 상품(content_type 없음 포함) 릴스는 게시하지 않는다
            #   (상태는 그대로 둔다 — 재개 뒤 24시간 창 안이면 게시 · 창 밖이면 소급 게시 없음)
            log("INFO", f"[쇼핑 릴스] 상품 제휴 SNS 일시 중지 — 게시 건너뜀 {rid[:8]}")
            continue
        if _instagram_content_blocked(ctype):
            # 2026-12-29 SEP — 전단지·제휴(flyer·travel) 유형은 Instagram 게시 제외(후보 SQL 제외 + 여기 2차 방어)
            _patch_meta(db, rid, {"sns_reels_status": "blocked_instagram_excluded",
                                  "sns_reels_error": "instagram_excluded_flyer",
                                  "sns_reels_claim_at": None, "sns_reels_next_at": None})
            log("WARN", f"[쇼핑 릴스] Instagram 제외 유형({ctype}) — 게시 건너뜀 {rid[:8]}")
            continue
        lw_meta = meta.get("link_waiting") if isinstance(meta.get("link_waiting"), dict) else {}
        if str(lw_meta.get("status") or "") == "waiting":
            continue        # 2026-12-28 CML — 내수 제휴 링크 대기(추적 링크 없음) 중에는 릴스를 게시하지 않는다
        due = _parse_dt(row.get("due_at"))
        if not due or atom < due:
            continue
        if atom > due + REELS_WINDOW:
            continue
        nxt = _parse_dt(meta.get("sns_reels_next_at"))
        if nxt and atom < nxt:
            continue
        state_ok, _log_id, log_status = _reels_log_state(db, rid)
        if not state_ok:
            continue          # sns_logs 조회 실패 — 이중 게시를 막기 위해 이번 tick 은 건너뛴다(fail-closed)
        if log_status == "posted":           # 지난번 게시 성공 뒤 meta 저장 전에 끊긴 경우 — 다시 게시하지 않는다
            _patch_meta(db, rid, {"sns_reels_status": "posted", "sns_reels_error": "", "sns_reels_next_at": None,
                                  "sns_reels_logged": True})
            continue
        ch = str(row.get("channel") or "")
        caption = reels_caption(row)
        if meta.get("sns_reels_allow_duplicate") is True:
            dup = False      # 운영자가 수정본 새 릴스 게시를 허용(meta.sns_reels_allow_duplicate=true) — 수동 예외
        else:
            dup = _reels_recent_duplicate(db, ch, str(row.get("title") or ""), atom)
        if dup is None:
            continue          # 중복 검사 실패 — 게시 보류(fail-closed)
        if dup:
            attempts_d = int(meta.get("sns_reels_attempts") or 0)
            _log_reels_sns(db, row, {"ok": False, "error": "duplicate_title_14d"}, caption,
                           str(row.get("video_url") or "").strip(), atom, attempts_d,
                           status="skipped", decision="skipped_duplicate")
            _patch_meta(db, rid, {"sns_reels_status": "skipped_duplicate", "sns_reels_error": "duplicate_title_14d",
                                  "sns_reels_claim_at": None, "sns_reels_next_at": None,
                                  "sns_reels_container_id": None})
            log("INFO", f"[쇼핑 릴스] 같은 제목 릴스가 14일 안에 있어 건너뜀 {rid[:8]} — {ch}")
            continue
        if not _reels_gap_ok(db, atom):
            continue
        if not _claim_reels(db, rid, atom):
            continue
        attempts = int(meta.get("sns_reels_attempts") or 0)
        video_url = str(row.get("video_url") or "").strip()
        prev_cid = str(meta.get("sns_reels_container_id") or "").strip()
        if not caption:
            res = {"ok": False, "blocked": "caption", "error": "reels_caption_empty"}
        else:
            try:
                res = publish_instagram_reels(
                    ch, caption, video_url, container_id=prev_cid, content_type=ctype,
                    on_container=lambda cid: _patch_meta(db, rid, {"sns_reels_container_id": cid}))
            except Exception as error:  # noqa: BLE001 - 예외도 실패로 기록해 점유가 남지 않게 한다
                res = {"ok": False, "blocked": False, "error": f"{type(error).__name__}: {str(error)[:200]}",
                       "container_id": prev_cid}
        if res.get("ok"):
            got_url = str(res.get("url") or "").strip()
            if not got_url or got_url.rstrip("/") == "https://www.instagram.com":
                # permalink 를 못 받았으면 증거 URL 로 인정하지 않는다(루트 주소 → 빈 값 · 경고·알림)
                res = dict(res, url="")
                _reels_notice(db, atom, "permalink",
                              f"[SNS] 쇼핑 릴스 permalink 확인 실패 — media_id {res.get('media_id')} · 증거 URL 없이 기록합니다.")
            saved = {"url": str(res.get("url") or ""), "media_id": str(res.get("media_id") or ""),
                     "container_id": str(res.get("container_id") or ""), "channel": ch,
                     "video_url": video_url, "caption": caption, "at": atom.isoformat(timespec="seconds")}
            logged = _log_reels_sns(db, row, res, caption, video_url, atom, attempts + 1)
            patch = {"sns_reels_status": "posted", "sns_reels_error": "", "sns_reels_next_at": None,
                     "sns_reels_attempts": attempts + 1, "sns_reels_logged": bool(logged), "sns_reels": saved,
                     "sns_reels_container_id": None}
            if not logged:
                patch["sns_reels_log_next_at"] = None     # 다음 tick 부터 기록 복구(_recover_reels_logs) 재시도
                log("WARN", f"[쇼핑 릴스] 게시 성공 · sns_logs 기록 실패 {rid[:8]} — 복구 상태로 남겨 재게시 없이 다시 기록합니다.")
            _patch_meta(db, rid, patch)
            log("INFO", f"[쇼핑 릴스] 게시 완료 {rid[:8]} — {ch} · {str(res.get('url') or '')[:70]}")
            return 1
        if res.get("blocked"):
            # 토큰 없음·영상 URL 없음·캡션 없음 등 준비 안 됨 — 시도 횟수를 쓰지 않고 30분 뒤 다시 본다
            retry_at = (atom + timedelta(minutes=SETUP_RETRY_MIN)).isoformat(timespec="seconds")
            patch = {"sns_reels_status": "failed", "sns_reels_error": str(res.get("error") or "")[:300],
                     "sns_reels_next_at": retry_at, "sns_reels_claim_at": None,
                     "sns_reels_container_id": str(res.get("container_id") or "") or None}
            today = atom.date().isoformat()
            if str(meta.get("sns_reels_setup_alert_date") or "") != today:
                patch["sns_reels_setup_alert_date"] = today
                _send_alert(db, f"[SNS] 쇼핑 릴스 게시 준비 안 됨 — {str(row.get('title') or '')[:50]} · "
                                f"{str(res.get('error') or '')[:120]} · 30분마다 다시 시도합니다.")
            _patch_meta(db, rid, patch)
            log("WARN", f"[쇼핑 릴스] 준비 안 됨 {rid[:8]} — {str(res.get('error') or '')[:160]} (시도 횟수 유지)")
            continue
        new_attempts = attempts + 1
        patch = {"sns_reels_status": "failed", "sns_reels_error": str(res.get("error") or "")[:300],
                 "sns_reels_attempts": new_attempts, "sns_reels_claim_at": None,
                 "sns_reels_container_id": str(res.get("container_id") or prev_cid or "") or None}
        if new_attempts >= MAX_ATTEMPTS:
            patch["sns_reels_next_at"] = None
            _log_reels_sns(db, row, res, caption, video_url, atom, new_attempts)
            _send_alert(db, f"[홍보] 쇼핑 릴스 게시 실패 — {str(row.get('title') or '')[:60]} · "
                            f"3회 시도 후 중단({str(res.get('error') or '')[:160]}). 집 서버 로그 확인이 필요합니다.")
        else:
            patch["sns_reels_next_at"] = (atom + timedelta(
                minutes=RETRY_BACKOFF_MIN[min(new_attempts, len(RETRY_BACKOFF_MIN)) - 1])).isoformat(timespec="seconds")
        _patch_meta(db, rid, patch)
        log("WARN", f"[쇼핑 릴스] 게시 실패 {rid[:8]} ({new_attempts}/{MAX_ATTEMPTS}) — {str(res.get('error') or '')[:160]}")
    return 0


# ---------------------------------------------------------------- 2026-12-31 GK — 오늘의 한 장(카드뉴스) Instagram 릴스 2계정
#   대표님 지시(2026-12-31): 한장 영상 업로드 후 Threads 게시 없음 · 인스타 카드뉴스 캐러셀 유지 +
#   영상 자체도 Instagram 릴스로 @comma.seat(gakkeum→comma) · @alzzajikgu(commafinds) 두 계정에 게시한다.
CARDNEWS_REELS_CHANNELS = ("gakkeum", "commafinds")
CARDNEWS_REELS_CONTENT_TYPE = "info"

def cardnews_reels_since(now: datetime | None = None) -> tuple[datetime | None, str]:
    """(since, error) — 오늘의 한 장 릴스 소급 게시 방지 기준 시각. error 면 게시 보류(fail-closed).
    env SNS_CARDNEWS_REELS_SINCE 우선 · 없으면 첫 가동 시각을 meta_cardnews_reels.json 에 1회 기록(이후 매 tick 같은 값)."""
    raw_env = str(os.environ.get("SNS_CARDNEWS_REELS_SINCE") or "").strip()
    if raw_env:
        env_value = _parse_dt(raw_env)
        if env_value is None:
            return None, "SNS_CARDNEWS_REELS_SINCE 형식 오류: " + raw_env[:60]
        return env_value, ""
    path = _state_path().with_name("meta_cardnews_reels.json")
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except OSError as error:
        return None, "meta_cardnews_reels.json 읽기 실패: " + str(error)[:100]
    if text:
        try:
            saved = json.loads(text)
        except ValueError:
            return None, "meta_cardnews_reels.json 깨짐"
        since = _parse_dt(saved.get("enabled_since")) if isinstance(saved, dict) else None
        if since:
            return since, ""
        return None, "meta_cardnews_reels.json에 enabled_since 없음/형식 오류"
    atom = _as_kst(now)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"enabled_since": atom.isoformat(timespec="seconds")}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as error:
        return None, "meta_cardnews_reels.json 쓰기 실패: " + str(error)[:100]
    return atom, ""


def cardnews_reels_candidate_sql(since: datetime | None = None) -> str:
    """오늘의 한 장 릴스 후보 1건 — uploaded·cardnews_prepared·미게시·시도<3 · 공개+60초 뒤 24시간 창 안 ·
    since 가 있으면 그 시각 이후 업로드분만(소급 게시 방지)."""
    since_sql = ""
    if since is not None:
        since_sql = ("   and uploaded_at >= "
                     + lit(since.astimezone(KST).isoformat(timespec="seconds")) + "::timestamptz\n")
    return (
        "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
        " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
        "        coalesce(upload_video_id,'') as upload_video_id, coalesce(video_url,'') as video_url,"
        "        coalesce(meta,'{}'::jsonb) as meta, " + _REELS_DUE_EXPR + " as due_at"
        " from public.mp4_reviews"
        " where channel = 'gakkeum' and upload_status = 'uploaded'"
        "   and jsonb_typeof(meta->'cardnews_prepared') = 'object'"
        "   and coalesce(meta->>'sns_reels_status','') in ('', 'failed')"
        "   and coalesce((meta->>'sns_reels_attempts')::int, 0) < 3"
        "   and " + _REELS_DUE_EXPR + " between now() - interval '24 hours' and now()\n"
        + since_sql +
        "   and (meta->>'sns_reels_next_at' is null or (meta->>'sns_reels_next_at')::timestamptz <= now())"
        " order by due_at asc limit 1) x"
    )


def cardnews_reels_caption(row: dict) -> str:
    """오늘의 한 장 릴스 캡션 — 카드뉴스 캡션(cardnews_caption · 500자) 그대로. 빈 값·금지 문구는 빈 문자열(게시 차단)."""
    cap = cardnews_caption(row)
    if not cap:
        return ""
    if any(marker in cap.lower() for marker in REELS_BANNED_MARKERS):
        return ""
    return cap[:REELS_CAPTION_LIMIT]


def _cardnews_reels_progress(meta: dict) -> dict:
    """계정별 진행 상태 — meta.sns_reels_accounts {채널키: {ok, url, media_id, container_id, at, logged}} 중 성공분."""
    saved = meta.get("sns_reels_accounts") if isinstance(meta.get("sns_reels_accounts"), dict) else {}
    return {ch: (saved.get(ch) if isinstance(saved.get(ch), dict) else {}) for ch in CARDNEWS_REELS_CHANNELS}


def tick_cardnews_reels(db, now: datetime | None = None) -> int:
    """2026-12-31 GK — 오늘의 한 장(카드뉴스) 영상 자체를 Instagram 릴스로 2계정(@comma.seat · @alzzajikgu) 게시(1 tick 1건).
    공개(publish_at_utc)+60초 뒤 · 24시간 창 안 · posting 점유 · 실패 백오프(1회 +5분 · 2회 +15분 · 3회째 중단) ·
    계정별 성공분은 meta.sns_reels_accounts 에 저장해 재시도 때 그 계정은 건너뛴다(이중 게시 0) ·
    content_type='info' · 준비 안 된 사유(영상 URL·캡션 없음·blocked)는 시도 횟수 미소모 · 30분 뒤 재시도 · Threads 호출 0."""
    if not reels_enabled():
        return 0
    atom = _as_kst(now)
    try:
        _recover_reels_stale_claims(db, atom)
    except Exception as error:  # noqa: BLE001 - 점유 정리 실패가 게시를 막지 않는다
        log("WARN", f"[오늘의 한 장 릴스] 점유 정리 오류: {str(error)[:160]}")
    since, since_error = cardnews_reels_since(atom)
    if since_error:
        _reels_notice(db, atom, "csince:" + since_error[:40],
                      f"[SNS] 오늘의 한 장 릴스 게시 보류 — 소급 기준 시각 문제: {since_error[:160]}. "
                      f"고치기 전까지 게시하지 않습니다.")
        return 0
    rows = _rows(db, cardnews_reels_candidate_sql(since))
    for row in rows[:1]:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        due = _parse_dt(row.get("due_at"))
        if not due or atom < due:
            continue
        if atom > due + REELS_WINDOW:
            continue
        nxt = _parse_dt(meta.get("sns_reels_next_at"))
        if nxt and atom < nxt:
            continue
        progress = _cardnews_reels_progress(meta)
        results = dict(progress)
        caption = str(meta.get("sns_reels_caption") or "").strip()
        video_url = str(row.get("video_url") or "").strip()
        attempts = int(meta.get("sns_reels_attempts") or 0)
        # 지난번 게시 성공 뒤 sns_logs 기록만 실패한 계정 — 재게시 없이 기록만 다시 시도
        for ch in CARDNEWS_REELS_CHANNELS:
            saved = progress.get(ch) or {}
            if saved.get("ok") and saved.get("logged") is False and caption:
                res = {"ok": True, "url": str(saved.get("url") or ""), "media_id": str(saved.get("media_id") or ""),
                       "container_id": str(saved.get("container_id") or "")}
                if _log_reels_sns(db, row, res, caption, video_url, atom, attempts, channel=ch):
                    results[ch] = dict(saved, logged=True)
                    _patch_meta(db, rid, {"sns_reels_accounts": results})
                    log("INFO", f"[오늘의 한 장 릴스] sns_logs 기록 복구 {rid[:8]} — {ch}")
        todo = [ch for ch in CARDNEWS_REELS_CHANNELS if not progress.get(ch, {}).get("ok")]
        if not todo:      # 두 계정 모두 성공 — posted 로 마감
            _patch_meta(db, rid, {"sns_reels_status": "posted", "sns_reels_error": "",
                                  "sns_reels_next_at": None, "sns_reels_claim_at": None})
            continue
        if not caption:
            caption = cardnews_reels_caption(row)
            if caption:
                _patch_meta(db, rid, {"sns_reels_caption": caption})
        not_ready = "" if caption else "caption"
        if not not_ready and not video_url.lower().startswith("https://"):
            not_ready = "video_url"
        if not_ready:
            retry_at = (atom + timedelta(minutes=SETUP_RETRY_MIN)).isoformat(timespec="seconds")
            _patch_meta(db, rid, {"sns_reels_status": "failed", "sns_reels_error": "not_ready_" + not_ready,
                                  "sns_reels_next_at": retry_at, "sns_reels_claim_at": None})
            today = atom.date().isoformat()
            if str(meta.get("sns_reels_setup_alert_date") or "") != today:
                _patch_meta(db, rid, {"sns_reels_setup_alert_date": today})
                _send_alert(db, f"[SNS] 오늘의 한 장 릴스 게시 준비 안 됨 — {str(row.get('title') or '')[:50]} · "
                                f"{not_ready} 없음 · 30분마다 다시 시도합니다.")
            log("WARN", f"[오늘의 한 장 릴스] 준비 안 됨 {rid[:8]} — {not_ready} (시도 횟수 유지)")
            continue
        if not _reels_gap_ok(db, atom):
            continue
        if not _claim_reels(db, rid, atom):
            continue
        failed: list[str] = []
        blocked: list[str] = []
        for ch in todo:
            prev = progress.get(ch) if isinstance(progress.get(ch), dict) else {}
            cid = str(prev.get("container_id") or "").strip()
            state_ok, _log_id, log_status = _reels_log_state(db, rid, ch)
            if not state_ok:
                blocked.append(ch + ":sns_logs_read")
                continue          # sns_logs 조회 실패 — 이중 게시를 막기 위해 이번 tick 은 건너뛴다
            if log_status == "posted":     # 지난번 게시 성공 뒤 meta 저장 전에 끊긴 경우 — 다시 게시하지 않는다
                results[ch] = {"ok": True, "url": str(prev.get("url") or ""), "recovered": True, "logged": True}
                _patch_meta(db, rid, {"sns_reels_accounts": results})
                continue
            if meta.get("sns_reels_allow_duplicate") is not True:
                dup = _reels_recent_duplicate(db, ch, str(row.get("title") or ""), atom)
                if dup is None:
                    blocked.append(ch + ":dup_check")
                    continue
                if dup:
                    _log_reels_sns(db, row, {"ok": False, "error": "duplicate_title_14d"}, caption, video_url,
                                   atom, attempts, status="skipped", decision="skipped_duplicate", channel=ch)
                    results[ch] = {"ok": True, "skipped": "duplicate_title_14d", "logged": True}
                    _patch_meta(db, rid, {"sns_reels_accounts": results})
                    continue

            def _keep_container(new_cid, _ch=ch, _prev=prev):
                results[_ch] = dict(_prev, container_id=new_cid)
                _patch_meta(db, rid, {"sns_reels_accounts": dict(results)})

            try:
                res = publish_instagram_reels(ch, caption, video_url, container_id=cid, content_type=CARDNEWS_REELS_CONTENT_TYPE,
                                              on_container=_keep_container)
            except Exception as error:  # noqa: BLE001 - 예외도 실패로 기록해 점유가 남지 않게 한다
                res = {"ok": False, "blocked": False, "error": f"{type(error).__name__}: {str(error)[:200]}",
                       "container_id": cid}
            if res.get("ok"):
                saved = {"ok": True, "url": str(res.get("url") or ""), "media_id": str(res.get("media_id") or ""),
                         "container_id": str(res.get("container_id") or ""), "at": atom.isoformat(timespec="seconds")}
                logged = _log_reels_sns(db, row, res, caption, video_url, atom, attempts + 1, channel=ch)
                saved["logged"] = bool(logged)
                results[ch] = saved
                _patch_meta(db, rid, {"sns_reels_accounts": results})
                if not logged:
                    log("WARN", f"[오늘의 한 장 릴스] 게시 성공 · sns_logs 기록 실패 {rid[:8]} — {ch} (다음 tick 에 기록만 재시도)")
                log("INFO", f"[오늘의 한 장 릴스] 게시 완료 {rid[:8]} — {ch} · {saved['url'][:70]}")
                continue
            if res.get("blocked"):
                blocked.append(ch + ":" + str(res.get("error") or ""))
                continue
            failed.append(ch + ":" + str(res.get("error") or "")[:120])
            if res.get("container_id"):
                results[ch] = dict(results.get(ch) or {}, container_id=str(res.get("container_id") or ""))
        if failed:
            new_attempts = attempts + 1
            patch = {"sns_reels_status": "failed", "sns_reels_error": " · ".join(failed)[:300],
                     "sns_reels_attempts": new_attempts, "sns_reels_claim_at": None, "sns_reels_accounts": results}
            if new_attempts >= MAX_ATTEMPTS:
                patch["sns_reels_next_at"] = None
                _send_alert(db, f"[홍보] 오늘의 한 장 릴스 게시 실패 — {str(row.get('title') or '')[:60]} · "
                                f"3회 시도 후 중단({' · '.join(failed)[:160]}). 집 서버 로그 확인이 필요합니다.")
            else:
                patch["sns_reels_next_at"] = (atom + timedelta(
                    minutes=RETRY_BACKOFF_MIN[min(new_attempts, len(RETRY_BACKOFF_MIN)) - 1])).isoformat(timespec="seconds")
            _patch_meta(db, rid, patch)
            log("WARN", f"[오늘의 한 장 릴스] 게시 실패 {rid[:8]} ({new_attempts}/{MAX_ATTEMPTS}) — {' · '.join(failed)[:160]}")
            continue
        if blocked:
            retry_at = (atom + timedelta(minutes=SETUP_RETRY_MIN)).isoformat(timespec="seconds")
            _patch_meta(db, rid, {"sns_reels_status": "failed", "sns_reels_error": " · ".join(blocked)[:300],
                                  "sns_reels_next_at": retry_at, "sns_reels_claim_at": None, "sns_reels_accounts": results})
            log("WARN", f"[오늘의 한 장 릴스] 준비 안 됨 {rid[:8]} — {' · '.join(blocked)[:160]} (시도 횟수 유지)")
            continue
        _patch_meta(db, rid, {"sns_reels_status": "posted", "sns_reels_error": "", "sns_reels_next_at": None,
                              "sns_reels_attempts": attempts + 1, "sns_reels_claim_at": None, "sns_reels_accounts": results})
        log("INFO", f"[오늘의 한 장 릴스] 게시 완료 {rid[:8]} — 2계정({', '.join(CARDNEWS_REELS_CHANNELS)})")
        return 1
    return 0


# ---------------------------------------------------------------- 주기 점검 (mw_sns_post.post_pending_sns 가 매 tick 호출)
def tick(db, now: datetime | None = None) -> dict:
    """오늘의 한 장 카드뉴스 캐러셀 · 쇼핑 2채널 Instagram 릴스 · 오늘의 한 장 Instagram 릴스 게시 점검.
    카드뉴스: SNS_PUBLISH_MODE=api + SNS_CAROUSEL_ENABLED=1 · 릴스: SNS_PUBLISH_MODE=api + SNS_REELS_ENABLED=1 일 때만 돈다
    (오늘의 한 장 릴스도 같은 SNS_REELS_ENABLED 스위치를 쓴다 · Threads 게시 없음).
    (Threads 토큰 자동 연장 tick_token_refresh 는 mw_selfheal.run_once 가 개발 모드와 무관하게 10분마다 부른다.)"""
    out = {"carousels": 0, "reels": 0, "cardnews_reels": 0}
    if carousel_enabled():
        try:
            out["carousels"] = tick_cardnews_carousel(db, now)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[오늘의 한 장 SNS] 주기 점검 오류: {str(error)[:160]}")
    if reels_enabled():
        try:
            out["reels"] = tick_instagram_reels(db, now)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[쇼핑 릴스] 주기 점검 오류: {str(error)[:160]}")
        try:
            out["cardnews_reels"] = tick_cardnews_reels(db, now)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[오늘의 한 장 릴스] 주기 점검 오류: {str(error)[:160]}")
    return out


# ---------------------------------------------------------------- 전환 전 점검
def preflight() -> dict:
    """전환 전 체크리스트용 — 스위치와 토큰 4종 존재 여부만 돌려준다(값은 담지 않는다).
    ok 가 False 면 SNS_PUBLISH_MODE=api 로 바꾸지 않는다."""
    out = {"publish_mode": publish_mode(), "carousel_enabled": carousel_enabled(), "tokens": {}, "ok": True}
    for key, acc in META_ACCOUNTS.items():
        t_ok = bool(threads_token(key) or _env_threads_token(key))
        i_ok = bool(instagram_token(key))
        out["tokens"][key] = {"threads_env": acc["threads_env"], "threads": t_ok,
                              "ig_env": acc["ig_env"], "instagram": i_ok}
        out["ok"] = out["ok"] and t_ok and i_ok
    out["ready_for_api"] = bool(out["ok"]) and out["publish_mode"] == "api"
    return out
