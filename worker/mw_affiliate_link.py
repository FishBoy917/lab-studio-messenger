# -*- coding: utf-8 -*-
"""mw_affiliate_link.py — 제휴 링크 자동 발급(알리익스프레스·쿠팡 파트너스) 공용 모듈 (2026-12-24 AL-1 · v1.3).

하는 일
  캐비넷 `판매처 주소`(원본 상품 URL)를 제휴 추적 링크로 바꾼다.
    · 알리익스프레스  https://ko.aliexpress.com/item/<id>.html → https://s.click.aliexpress.com/e/_xxx
    · 쿠팡 파트너스    https://www.coupang.com/vp/products/<id>… → https://link.coupang.com/a/xxx
  바뀐 링크는 출고 fields["link"] → mp4_reviews.meta.link → 설명란·고정댓글에 그대로 들어간다.

스위치(환경변수)
  · AFFILIATE_LINK_MODE = off(기본) | browser | api
      미설정·오타 = off → 배포만으로는 동작이 바뀌지 않는다(현행: 원본 주소 그대로).
  · AFFILIATE_ALIEXPRESS_MODE / AFFILIATE_COUPANG_MODE — 플랫폼별 덮어쓰기(선택, 없으면 위 전체 모드).
  · 알리 api 모드: ALIEXPRESS_APP_KEY · ALIEXPRESS_APP_SECRET (선택 ALIEXPRESS_TRACKING_ID, 기본 "default")
  · 쿠팡 api 모드: COUPANG_ACCESS_KEY · COUPANG_SECRET_KEY (선택 COUPANG_SUB_ID)
  · browser 모드 안전 가드: AFFILIATE_BROWSER_DAILY_CAP(기본 10) · AFFILIATE_BROWSER_MIN_INTERVAL_S(기본 8)
                            AFFILIATE_BROWSER_TIMEOUT_S(기본 120)
  · 상태 파일 경로 바꾸기(선택): AFFILIATE_LINK_STATE_PATH (기본 worker/state/affiliate_links.json)

정책(2026-12-22 모아·마크 합의 — reports/2026-12-22-제휴대량등록-쿠팡-테무접속-모아마크-협의.md)
  · 쿠팡 파트너스는 2026-12-04 AI·자동화 접근 금지 정책 때문에 브라우저 자동화를 쓰지 않는다
    → browser 모드에서도 쿠팡은 발급하지 않는다(쿠팡은 api 모드만. 최종승인 뒤 Access/Secret Key).
  · 알리 browser 모드는 소량만(하루 상한·최소 간격·캡차/로그인 벽이면 즉시 중단). 공식 API 승인 뒤 api 모드로 전환.
  · 쿠팡처럼 자동 경로가 없는 링크는 수동 대기열(manual_queue)에 쌓고, 사람이 만든 간편링크를
    `--manual <원본 URL> <제휴 링크>` 로 등록하면 캐시에서 꺼내 쓴다.

안전 가드
  · 발급은 최대 2회 시도(1회 재시도). fatal(로그인 벽·캡차·정책 차단·상한)은 재시도하지 않는다.
  · browser 모드는 **시도마다** 잠금 안에서 하루 상한 확인 + 호출 수 기록을 한 번에 한다(원자적).
  · 실패하면 ok=False — 호출부(mw_cabinet.checkout)가 출고를 보류한다(원본 비제휴 URL로 게시하지 않는다).
  · 같은 실패는 하루 1회만 사내 메신저로 알린다(notify_once · 루다 명의 1줄).
  · 발급한 링크는 worker/state/affiliate_links.json 에 캐시(원본 URL 정규화 키 → 제휴 링크, 300일).

상태 파일 동시성(v1.3)
  워커 프로세스와 사람이 쓰는 `--manual` CLI 가 같은 파일을 동시에 쓰지 않도록
  스레드 잠금(_STATE_LOCK) + **프로세스 간 파일 잠금**(Windows msvcrt · 그 외 fcntl, `<state>.lock`)을 겹쳐 잡는다.
  임시 파일 이름은 프로세스·스레드마다 다르게 쓰고 `os.replace` 로 바꾼다.
  상태 파일이 깨져 읽을 수 없으면 `<state>.corrupt` 로 백업만 남기고 그 상태로 저장하지 않는다(기존 캐시·대기열 보존).

CLI
  python worker/mw_affiliate_link.py --check
  python worker/mw_affiliate_link.py --resolve <원본 URL>
  python worker/mw_affiliate_link.py --queue
  python worker/mw_affiliate_link.py --manual <원본 URL> <제휴 링크>
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # 단독 실행(CLI)에서도 동작하도록 mw_core 가 없으면 print 로 대신한다
    from mw_core import log
except Exception:  # noqa: BLE001
    def log(level, msg):
        print(f"[{level}] {msg}", flush=True)

KST = timezone(timedelta(hours=9))
STATE_PATH = Path(__file__).resolve().parent / "state" / "affiliate_links.json"
STATE_ENV = "AFFILIATE_LINK_STATE_PATH"
LOCK_TIMEOUT_S = 15.0
BROWSER_PATH = Path(__file__).resolve().parent / "mw_affiliate_browser.py"

GLOBAL_ENV = "AFFILIATE_LINK_MODE"
MODES = ("off", "browser", "api")
PER_ENV = {"aliexpress": "AFFILIATE_ALIEXPRESS_MODE", "coupang": "AFFILIATE_COUPANG_MODE"}
BROWSER_PLATFORMS = ("aliexpress",)   # 2026-12-22 합의 — 쿠팡 웹 자동화 금지
ALIEXPRESS_API_URL = "https://api-sg.aliexpress.com/sync"
COUPANG_API_HOST = "https://api-gateway.coupang.com"
COUPANG_DEEPLINK_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/deeplink"
CACHE_TTL_DAYS = 300
PLATFORM_LABELS = {"aliexpress": "알리익스프레스", "coupang": "쿠팡 파트너스"}

S_CLICK_RE = re.compile(r"https?://s\.click\.aliexpress\.com/e/[A-Za-z0-9_\-]+")
COUPANG_SHORT_RE = re.compile(r"https?://link\.coupang\.com/[A-Za-z0-9_\-/]+")
_STATE_LOCK = threading.RLock()


class StateError(Exception):
    """상태 파일이 깨져 읽을 수 없음."""


# ---------------------------------------------------------------- 환경·스위치
def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default) or "").strip()


def _int_env(name: str, default: int) -> int:
    try:
        val = _env(name)
        return int(val) if val != "" else int(default)
    except Exception:  # noqa: BLE001
        return int(default)


def _today(today=None) -> str:
    return str(today or datetime.now(KST).date().isoformat())[:10]


def link_mode(platform: str = "") -> str:
    """발급 모드 — off | browser | api. 플랫폼별 env 가 있으면 우선. 미설정·오타는 off."""
    p = str(platform or "").strip().lower()
    per = _env(PER_ENV.get(p, "")).lower() if p in PER_ENV else ""
    val = (per or _env(GLOBAL_ENV)).lower()
    return val if val in MODES else "off"


def affiliate_link_enabled() -> bool:
    """제휴 링크 자동 발급이 하나라도 켜져 있는가(off = 현행 유지)."""
    return any(link_mode(p) != "off" for p in PER_ENV)


def ali_tracking_id() -> str:
    return _env("ALIEXPRESS_TRACKING_ID") or "default"


def browser_cap() -> int:
    return max(1, _int_env("AFFILIATE_BROWSER_DAILY_CAP", 10))


def browser_min_interval() -> int:
    return max(0, _int_env("AFFILIATE_BROWSER_MIN_INTERVAL_S", 8))


# ---------------------------------------------------------------- URL 판별
def _host_is(host: str, domain: str) -> bool:
    """호스트가 도메인과 정확히 같거나 점(.) 접미사 하위 도메인일 때만 True(fakealiexpress.com 차단)."""
    h = str(host or "").lower().strip(".")
    d = str(domain or "").lower().strip(".")
    return bool(h) and (h == d or h.endswith("." + d))


def platform_of(url: str) -> str:
    """판매처 URL → aliexpress | coupang | other."""
    try:
        host = (urllib.parse.urlsplit(str(url or "").strip()).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return "other"
    if _host_is(host, "aliexpress.com") or _host_is(host, "aliexpress.us"):
        return "aliexpress"
    if _host_is(host, "coupang.com"):
        return "coupang"
    return "other"


def is_affiliate_link(url: str) -> bool:
    """제휴 추적 링크인가 — s.click.aliexpress.com/e/… 또는 link.coupang.com."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:  # noqa: BLE001
        return False
    host = (u.hostname or "").lower()
    if host == "s.click.aliexpress.com":
        return (u.path or "").startswith("/e/")
    if host == "link.coupang.com":
        return bool(u.path) and u.path != "/"
    return False


def link_key(url: str) -> str:
    """캐시·대기열 키 — 같은 상품이면 쿼리스트링이 달라도 같은 키.
    알리: item id · 쿠팡: product id(+ itemId 가 있으면 옵션까지 구분 — 같은 상품 다른 옵션은 다른 키)."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:  # noqa: BLE001
        return str(url or "").strip().lower()
    host = (u.hostname or "").lower().removeprefix("www.")
    path = (u.path or "").rstrip("/")
    plat = platform_of(url)
    if plat == "aliexpress":
        m = re.search(r"/item/(\d+)", path)
        if m:
            return "aliexpress:item:" + m.group(1)
    if plat == "coupang":
        m = re.search(r"/vp/products/(\d+)", path)
        if m:
            qs = urllib.parse.parse_qs(u.query or "")
            item_id = (qs.get("itemId") or [""])[0].strip()
            return "coupang:product:" + m.group(1) + ("-item:" + item_id if item_id else "")
    return host + path


# ---------------------------------------------------------------- 상태 파일 (스레드 + 프로세스 잠금)
def state_path() -> Path:
    env = _env(STATE_ENV)
    return Path(env) if env else STATE_PATH


@contextmanager
def _file_lock():
    """프로세스 간 파일 잠금 — 워커와 `--manual` CLI 가 같은 상태 파일을 동시에 쓰지 못하게.

    Windows: msvcrt.locking(LK_NBLCK) 반복 · 그 외: fcntl.flock(LOCK_EX|LOCK_NB).
    잠금 전용 파일 `<state>.lock` 을 1바이트 잠근다. 15초 안에 못 잡으면 TimeoutError.
    """
    lock_file = state_path().with_name(state_path().name + ".lock")
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    handle = open(lock_file, "a+b")
    locked = False
    try:
        deadline = time.time() + LOCK_TIMEOUT_S
        while True:
            try:
                handle.seek(0)
                try:
                    import msvcrt  # Windows
                    if os.path.getsize(lock_file) == 0:
                        handle.write(b"0")
                        handle.flush()
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except ImportError:
                    import fcntl  # POSIX
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.time() >= deadline:
                    raise TimeoutError("state file lock timeout")
                time.sleep(0.05)
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                try:
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except ImportError:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except Exception:  # noqa: BLE001
                pass
        try:
            handle.close()
        except Exception:  # noqa: BLE001
            pass


def _load_state(strict: bool = False) -> dict:
    path = state_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state is not an object")
        return data
    except Exception as error:  # noqa: BLE001
        if strict:
            raise StateError(str(error))
        log("WARN", f"제휴 링크 상태 파일 읽기 실패: {str(error)[:120]}")
        return {}


def _save_state(state: dict) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # 프로세스·스레드별 고유
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"제휴 링크 상태 파일 저장 실패: {str(error)[:120]}")


def _backup_corrupt(error) -> None:
    """깨진 상태 파일 — 원본은 그대로 두고 `<state>.corrupt` 사본만 남긴 뒤 쓰기를 중단한다."""
    path = state_path()
    try:
        if path.exists():
            shutil.copyfile(path, path.with_name(path.name + ".corrupt"))
    except Exception:  # noqa: BLE001
        pass
    log("WARN", f"제휴 링크 상태 파일 손상 — 백업 후 쓰기 중단: {str(error)[:120]}")


def _state_keys(state: dict) -> dict:
    for key in ("links", "alerts"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    if not isinstance(state.get("manual_queue"), list):
        state["manual_queue"] = []
    return state


def _with_state(fn, write: bool = True):
    """스레드·프로세스 잠금 안에서 상태 읽기 → fn(state) → (write 면) 저장. fn 결과를 돌려준다.

    상태 파일이 깨져 읽을 수 없으면 백업만 남기고 None 을 돌려준다 — 그 상태로 저장해 기존 캐시·대기열을 지우지 않는다.
    """
    try:
        with _STATE_LOCK:
            with _file_lock():
                try:
                    st = _state_keys(_load_state(strict=True))
                except StateError as error:
                    _backup_corrupt(error)
                    return None
                out = fn(st)
                if write:
                    _save_state(st)
                return out
    except Exception as error:  # noqa: BLE001
        log("WARN", f"제휴 링크 상태 접근 실패: {str(error)[:120]}")
        return None


def cache_get(url: str):
    """캐시된 제휴 링크(만료 전·형식 검증 통과) → dict 또는 None."""
    key = link_key(url)
    if not key:
        return None
    st = _with_state(lambda s: dict(s["links"]), write=False)
    item = (st or {}).get(key)
    if not isinstance(item, dict):
        return None
    out = str(item.get("affiliate_url") or "").strip()
    if not is_affiliate_link(out):
        return None
    exp = str(item.get("expires_at") or "")
    if exp and exp < _today():
        return None
    return item


def cache_put(url: str, affiliate_url: str, platform: str = "", method: str = ""):
    """발급 성공 링크를 캐시에 저장(+ 수동 대기열에서 제거)."""
    key = link_key(url)
    au = str(affiliate_url or "").strip()
    if not key or not is_affiliate_link(au):
        return None
    now = datetime.now(KST)

    def fn(st):
        item = {"affiliate_url": au, "platform": platform or platform_of(url) or platform_of(au),
                "method": method or "", "source_url": str(url or "")[:500],
                "issued_at": now.isoformat(timespec="seconds"),
                "expires_at": (now + timedelta(days=CACHE_TTL_DAYS)).date().isoformat()}
        st["links"][key] = item
        st["manual_queue"] = [q for q in st["manual_queue"]
                              if not (isinstance(q, dict) and link_key(q.get("url", "")) == key)]
        return item

    return _with_state(fn)


def queue_manual(url: str, channel: str = "", platform: str = "", reason: str = "") -> int:
    """수동 등록 대기열에 추가(중복 키 무시) → 대기열 길이."""
    key = link_key(url)
    if not key:
        return 0

    def fn(st):
        for q in st["manual_queue"]:
            if isinstance(q, dict) and link_key(q.get("url", "")) == key:
                q["reason"] = str(reason or "")[:200]
                q["seen_at"] = datetime.now(KST).isoformat(timespec="seconds")
                return len(st["manual_queue"])
        st["manual_queue"].append({"url": str(url or "")[:500], "channel": str(channel or ""),
                                   "platform": platform or platform_of(url), "reason": str(reason or "")[:200],
                                   "added_at": datetime.now(KST).isoformat(timespec="seconds")})
        return len(st["manual_queue"])

    out = _with_state(fn)
    return int(out) if isinstance(out, int) else 0


def manual_register(source_url: str, affiliate_url: str) -> dict:
    """사람이 만든 제휴 링크(예: 쿠팡 파트너스 간편링크) 등록 — CLI --manual.

    원본 URL 과 제휴 링크의 플랫폼이 같아야 하고, 원본이 이미 제휴 링크거나 지원 밖 플랫폼이면 거부한다.
    """
    src = str(source_url or "").strip()
    au = str(affiliate_url or "").strip()
    if not src:
        return {"ok": False, "reason": "empty_source_url"}
    if is_affiliate_link(src):
        return {"ok": False, "reason": "source_is_affiliate"}
    platform = platform_of(src)
    if platform == "other":
        return {"ok": False, "reason": "unsupported_platform"}
    if not is_affiliate_link(au):
        return {"ok": False, "reason": "invalid_affiliate_url"}
    if platform_of(au) != platform:
        return {"ok": False, "reason": "platform_mismatch"}
    item = cache_put(src, au, platform=platform, method="manual")
    if not item:
        return {"ok": False, "reason": "state_unreadable"}
    return {"ok": True, "item": item}
