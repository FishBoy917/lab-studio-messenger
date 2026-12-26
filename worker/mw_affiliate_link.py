# -*- coding: utf-8 -*-
"""mw_affiliate_link.py — 제휴 링크 자동 발급(알리익스프레스·쿠팡 파트너스) 공용 모듈 (2026-12-24 AL-1 · v1.3).

하는 일
  캐비넷 `판매처 주소`(원본 상품 URL)를 제휴 추적 링크로 바꾼다.
    · 알리익스프레스  https://ko.aliexpress.com/item/<id>.html → https://s.click.aliexpress.com/e/_xxx
    · 쿠팡 파트너스    https://www.coupang.com/vp/products/<id>… → https://link.coupang.com/a/xxx
  2026-12-24 AL(발급 시점 이동): 발급은 캐비넷 출고가 아니라 업로드 직전(mw_upload.ensure_affiliate_link — 승인 통과 뒤)에 한다.
  출고 때는 원본 판매처 주소만 meta.link 에 남기고(MP4 실패·반려분 발급 호출 0), 업로드 직전에 이 모듈의 resolve 로
  바꿔 mp4_reviews.meta.link 에 저장 → 설명란 첫 줄·공개 +1분 고정댓글에 그대로 들어간다.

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
  · 실패하면 ok=False — 호출부(mw_upload.ensure_affiliate_link)가 업로드 직전에 안전 중단(skipped)한다(원본 비제휴 URL로 게시하지 않는다).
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
    from mw_core import log, proc_flags
except Exception:  # noqa: BLE001
    def log(level, msg):
        print(f"[{level}] {msg}", flush=True)

    def proc_flags() -> dict:  # 2026-12-26 CNW-2: mw_core 없이 단독 실행(CLI) 폴백
        return {}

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


def platform_enabled(platform: str) -> bool:
    """2026-12-24 AL(몰별 스위치 분리): 그 몰(aliexpress|coupang)의 자동 발급이 켜져 있는가.

    알리만 AFFILIATE_ALIEXPRESS_MODE=api 로 켜고 쿠팡은 off 로 두면, 업로드 가드는
    알리 행에만 제휴 링크를 요구하고 쿠팡(국내) 행은 현행(원본 URL) 그대로 통과시킨다.
    """
    p = str(platform or "").strip().lower()
    return p in PER_ENV and link_mode(p) != "off"


def ali_tracking_id(channel: str = "") -> str:
    """알리 트래킹ID — 전역 ALIEXPRESS_TRACKING_ID(없으면 'default').
    2026-12-25 NY: channel 이 있으면 그 채널 전용 env(ALIEXPRESS_TRACKING_ID_<CHANNEL 대문자>)를 우선한다."""
    ch = str(channel or "").strip().upper()
    if ch:
        per = str(_env("ALIEXPRESS_TRACKING_ID_" + ch) or "").strip()
        if per:
            return per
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


# ---------------------------------------------------------------- 알림(하루 1회)
def _default_db():
    token = _env("SUPABASE_PAT")
    if not token:
        return None
    try:
        from mw_core import DB
        return DB(_env("LAB_REF") or "odqxvjmllpmpbqgrdeyv", token)
    except Exception:  # noqa: BLE001
        return None


def notify_once(db, key: str, text: str, today=None) -> bool:
    """같은 키 알림은 하루 1회만 사내 메신저(루다 명의 1줄)로 보낸다. 보냈으면 True.

    동시성: 잠금(스레드+프로세스) 안에서 '오늘 보냄' 표시를 **먼저 선점**하고(원자적) 보낸다.
    발송이 실패하면(DB 없음·오류) 선점을 되돌려 다음 호출이 다시 시도할 수 있게 한다.
    """
    k = str(key or "affiliate_link")[:120]
    day = _today(today)

    def reserve(st):
        if st["alerts"].get(k) == day:
            return False
        st["alerts"][k] = day
        if len(st["alerts"]) > 100:
            st["alerts"] = dict(list(st["alerts"].items())[-100:])
        return True

    if not _with_state(reserve):
        return False
    try:
        if db is None:
            db = _default_db()
        if db is None:
            raise RuntimeError("no_db")
        from mw_messages import insert_reply
        insert_reply(db, "ruda", str(text or "")[:3500], None)
    except Exception as error:  # noqa: BLE001 - 알림 실패가 발급 결과를 막지 않는다
        log("WARN", f"제휴 링크 알림 실패: {str(error)[:120]}")

        def revert(st):
            if st["alerts"].get(k) == day:
                st["alerts"].pop(k, None)

        _with_state(revert)
        return False
    return True


# ---------------------------------------------------------------- browser 모드 속도 제한 (시도마다 원자적)
def _browser_acquire(today=None):
    """browser 모드 시도 1회분 — 잠금 안에서 하루 상한 확인 + 호출 수·예약 시각 기록을 한 번에(원자적).

    반환: (허용, 사유, 대기 초). 상한이면 기록하지 않고 (False, "browser_daily_cap", 0).
    v1.4(뮤즈 TASK-124): last_at 에 **예약된 호출 시각**(time.time() + wait)을 기록한다 —
    resolve 가 이 wait 만큼 자고 호출하므로, 다음 호출의 대기가 직전 실제 호출 시각 기준으로 계산돼
    연속 후보(체크아웃 최대 6건)에서도 최소 간격이 지켜진다(동시 프로세스에서는 슬롯 예약처럼 동작).
    """
    day = _today(today)

    def fn(st):
        b = st.get("browser") if isinstance(st.get("browser"), dict) else {}
        last_at = float(b.get("last_at") or 0)
        if b.get("date") != day:
            # v1.5(뮤즈 TASK-125): 날짜가 바뀌어도 last_at 은 유지 — 자정 경계에서도 최소 간격이 끊기지 않는다
            b = {"date": day, "count": 0, "last_at": last_at}
        if int(b.get("count") or 0) >= browser_cap():
            return (False, "browser_daily_cap", 0.0)
        now = time.time()
        wait = max(0.0, browser_min_interval() - (now - float(b.get("last_at") or 0)))
        b["count"] = int(b.get("count") or 0) + 1
        b["last_at"] = now + wait          # 예약된 호출 시각 — 다음 acquire 가 이 시각을 기준으로 대기를 계산
        st["browser"] = b
        return (True, "", wait)

    out = _with_state(fn)
    if isinstance(out, tuple):
        return out
    return (False, "state_unreadable", 0.0)


# ---------------------------------------------------------------- 서명(오프라인 검증 가능)
def ali_sign(params: dict, secret: str) -> str:
    """알리 TOP 서명(md5) — sign·빈 값 제외 → 키 정렬 → secret+keyvalue…+secret 의 MD5 대문자."""
    parts = sorted((str(k), str(v)) for k, v in (params or {}).items()
                   if k != "sign" and v is not None and str(v) != "")
    joined = "".join(k + v for k, v in parts)
    return hashlib.md5((str(secret) + joined + str(secret)).encode("utf-8")).hexdigest().upper()


def coupang_authorization(method: str, path: str, query: str = "", access_key: str = "",
                          secret_key: str = "", signed_date: str = "") -> str:
    """쿠팡 파트너스 API HMAC-SHA256 CEA 인증 헤더."""
    message = str(signed_date) + str(method).upper() + str(path) + str(query or "")
    signature = hmac.new(str(secret_key).encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return (f"CEA algorithm=HmacSHA256, access-key={access_key}, "
            f"signed-date={signed_date}, signature={signature}")


def _walk_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _walk_strings(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _walk_strings(value)


def _extract_affiliate(obj, platform: str) -> str:
    """응답(JSON) 안의 문자열에서 제휴 추적 링크 1개를 찾는다(키 이름 변동에 견고)."""
    pattern = S_CLICK_RE if platform == "aliexpress" else COUPANG_SHORT_RE
    for text in _walk_strings(obj):
        m = pattern.search(text or "")
        if m:
            return m.group(0).rstrip(".,;)\"'")
    return ""


# ---------------------------------------------------------------- 발급 경로 — 알리 공식 API(api 모드)
def _ali_resp_code(data) -> tuple:
    """알리 TOP 응답의 (resp_code, error_response) — 2026-12-26 AP(사전 체크).
    resp_code 200 + 링크 없음 = 이 상품은 제휴 대상 아님(non_affiliate) · 그 밖(오류 응답·형식 다름)은 일시 오류로 본다."""
    err = isinstance(data, dict) and bool(data.get("error_response"))
    code = None
    try:
        node = data.get("aliexpress_affiliate_link_generate_response") if isinstance(data, dict) else None
        res = (node or {}).get("resp_result") or {}
        if res.get("resp_code") is not None:
            code = int(res.get("resp_code"))
    except (TypeError, ValueError, AttributeError):
        code = None
    return code, err


def _ali_api(url: str, tracking_id: str = "") -> dict:
    app_key = _env("ALIEXPRESS_APP_KEY")
    secret = _env("ALIEXPRESS_APP_SECRET")
    if not app_key or not secret:
        return {"ok": False, "reason": "api_not_configured", "fatal": False}
    # 2026-12-24 AL(실호출 검증 수정): source_values·tracking_id·promotion_link_type 은 "param" JSON 으로
    # 싸지 않고 TOP 공통 파라미터와 같은 최상위 레벨에 넣어 서명한다 — 싸서 보내면 실제 API 가
    # MissingParameter: promotion_link_type 을 돌려준다(실호출 resp_code 200 확인 형식).
    params = {"method": "aliexpress.affiliate.link.generate", "app_key": app_key,
              "timestamp": str(int(time.time() * 1000)), "sign_method": "md5", "v": "2.0", "format": "json",
              "promotion_link_type": "0", "source_values": url,
              "tracking_id": str(tracking_id or "").strip() or ali_tracking_id()}
    params["sign"] = ali_sign(params, secret)
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(ALIEXPRESS_API_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
                                          "User-Agent": "lab-studio-affiliate-link/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": ("ali_api_error:" + type(error).__name__)[:120], "fatal": False}
    link = _extract_affiliate(data, "aliexpress")
    if link:
        return {"ok": True, "affiliate_url": link}
    code, err = _ali_resp_code(data)
    return {"ok": False, "reason": ("ali_api_no_link: " + str(data)[:80])[:120], "fatal": False,
            "resp_code": code, "error_response": err}


# ---------------------------------------------------------------- 발급 경로 — 쿠팡 딥링크 API(api 모드·최종승인 뒤)
def _coupang_api(url: str) -> dict:
    access = _env("COUPANG_ACCESS_KEY")
    secret = _env("COUPANG_SECRET_KEY")
    if not access or not secret:
        return {"ok": False, "reason": "api_not_configured", "fatal": False}
    signed_date = datetime.now(timezone.utc).strftime("%y%m%dT%H%M%SZ")
    auth = coupang_authorization("POST", COUPANG_DEEPLINK_PATH, "", access, secret, signed_date)
    payload = {"coupangUrls": [url]}
    sub_id = _env("COUPANG_SUB_ID")
    if sub_id:
        payload["subId"] = sub_id
    req = urllib.request.Request(COUPANG_API_HOST + COUPANG_DEEPLINK_PATH,
                                 data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Authorization": auth, "Content-Type": "application/json",
                                          "User-Agent": "lab-studio-affiliate-link/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": ("coupang_api_error:" + type(error).__name__)[:120], "fatal": False}
    link = _extract_affiliate(data, "coupang")
    if link:
        return {"ok": True, "affiliate_url": link}
    return {"ok": False, "reason": ("coupang_api_no_link: " + str(data)[:80])[:120], "fatal": False}


# ---------------------------------------------------------------- 발급 경로 — 알리 포털 브라우저(browser 모드·소량)
def _run_browser(tool: str, params: dict, timeout_s=None) -> dict:
    """mw_affiliate_browser.py 서브프로세스 실행 → 한 줄 JSON 파싱(mw_sourcing_agent.browser_tool 과 같은 방식)."""
    timeout_s = int(timeout_s or _int_env("AFFILIATE_BROWSER_TIMEOUT_S", 120))
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as handle:
            temp_path = handle.name
            json.dump({"tool": tool, "params": params or {}}, handle, ensure_ascii=False)
        proc = subprocess.run([sys.executable, str(BROWSER_PATH), "--job", temp_path], timeout=timeout_s,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              **proc_flags())  # 2026-12-26 CNW-2: 숨은 콘솔 창 방지
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if lines:
            return json.loads(lines[-1])
        return {"ok": False, "error": "empty_output"}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": (type(error).__name__ + ":" + str(error))[:160]}
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _browser_generate(url: str, runner=None, tracking_id: str = "") -> dict:
    resp = (runner or _run_browser)("aliexpress_link", {"url": url,
                                                        "tracking_id": str(tracking_id or "").strip() or ali_tracking_id()})
    data = (resp or {}).get("data") if isinstance(resp, dict) else None
    link = str((data or {}).get("affiliate_url") or "").strip() if isinstance(data, dict) else ""
    if isinstance(resp, dict) and resp.get("ok") and is_affiliate_link(link):
        return {"ok": True, "affiliate_url": link}
    err = str((resp or {}).get("error") or (resp or {}).get("reason") or "browser_failed") \
        if isinstance(resp, dict) else "browser_failed"
    fatal = bool(isinstance(resp, dict) and (resp.get("needs_login") or err in ("needs_login", "captcha")))
    return {"ok": False, "reason": err[:120], "fatal": fatal}


def _generate_once(url: str, platform: str, mode: str, runner=None, tracking_id: str = "") -> dict:
    if mode == "browser":
        if platform not in BROWSER_PLATFORMS:
            return {"ok": False, "reason": "browser_blocked_policy", "fatal": True}
        return _browser_generate(url, runner=runner, tracking_id=tracking_id)
    if mode == "api":
        if platform == "aliexpress":
            return _ali_api(url, tracking_id=tracking_id)
        if platform == "coupang":
            return _coupang_api(url)
    return {"ok": False, "reason": "unsupported_platform", "fatal": True}


# ---------------------------------------------------------------- 공개 진입점
def resolve(url: str, channel: str = "", db=None, runner=None, today=None, now=None, tracking_id: str = "") -> dict:
    """원본 판매처 URL → 제휴 추적 링크.

    반환: {"ok", "affiliate_url", "platform", "method", "reason", "attempts", "skipped", "queued"}
      · ok=True  → affiliate_url 을 링크로 쓴다.
      · ok=False & skipped=True → 변환 대상이 아님(모드 off) — 호출부는 현행(원본 링크) 유지.
      · ok=False → 발급 실패 — 호출부(mw_upload.ensure_affiliate_link)는 업로드를 건너뛴다(원본 비제휴 URL 로 게시하지 않는다).
    """
    src = str(url or "").strip()
    day = _today(today)
    # 2026-12-25 NY: 채널별 트래킹ID — 호출부가 넘긴 tracking_id 우선, 없으면 channel 전용 env → 전역
    tid = str(tracking_id or "").strip() or ali_tracking_id(channel)

    def _fail(reason, platform="", attempts=0, skipped=False, queued=0):
        return {"ok": False, "affiliate_url": "", "platform": platform, "method": "", "reason": reason,
                "attempts": attempts, "skipped": skipped, "queued": queued}

    if not src:
        return _fail("empty_link")
    if is_affiliate_link(src):
        return {"ok": True, "affiliate_url": src, "platform": platform_of(src), "method": "already",
                "reason": "", "attempts": 0, "skipped": False, "queued": 0}
    platform = platform_of(src)
    cached = cache_get(src)
    if cached:
        return {"ok": True, "affiliate_url": str(cached["affiliate_url"]), "platform": platform,
                "method": str(cached.get("method") or "cache"), "reason": "",
                "attempts": 0, "skipped": False, "queued": 0}
    mode = link_mode(platform)
    if mode == "off":
        return _fail("mode_off", platform, skipped=True)

    result = None
    attempts = 0
    if platform == "other":
        result = {"ok": False, "reason": "unsupported_platform", "fatal": True}
    elif platform == "coupang" and mode == "browser":
        # 2026-12-22 합의: 쿠팡은 웹 자동화 금지 — browser 모드에서도 쿠팡은 발급하지 않는다
        result = {"ok": False, "reason": "coupang_browser_blocked", "fatal": True}
    elif mode == "api":
        for attempt in (1, 2):                  # 1회 재시도 포함 최대 2회
            attempts = attempt
            result = _generate_once(src, platform, mode, runner=runner, tracking_id=tid)
            if result.get("ok") or result.get("fatal"):
                break
    else:                                       # browser — 시도마다 상한·간격을 다시 확인(원자적 확인+기록)
        for attempt in (1, 2):
            allowed, why, wait = _browser_acquire(day)
            if not allowed:
                result = {"ok": False, "reason": why, "fatal": True}
                break
            attempts = attempt
            if wait > 0:
                time.sleep(wait)     # 사람 속도 간격(시도마다) — v1.5(뮤즈 TASK-125): 예약 시각까지 그대로 잔다(15초 상한으로 자르지 않음)
            result = _generate_once(src, platform, mode, runner=runner, tracking_id=tid)
            if result.get("ok") or result.get("fatal"):
                break

    if result and result.get("ok"):
        link = str(result.get("affiliate_url") or "").strip()
        if is_affiliate_link(link):
            method = "browser" if mode == "browser" else "api"
            cache_put(src, link, platform=platform, method=method)
            return {"ok": True, "affiliate_url": link, "platform": platform, "method": method,
                    "reason": "", "attempts": attempts, "skipped": False, "queued": 0}
        result = {"ok": False, "reason": "invalid_affiliate_url", "fatal": False}

    reason = str((result or {}).get("reason") or "unknown")[:120]
    queued = 0
    if platform == "coupang" or reason == "api_not_configured":
        queued = queue_manual(src, channel=channel, platform=platform, reason=reason)
    try:
        label = PLATFORM_LABELS.get(platform, platform or "제휴")
        notify_once(db, f"affiliate_link:{platform}:{reason}",
                    f"🔗 [제휴 링크 발급 실패] {label} — {reason} · 업로드 보류(원본 링크 게시 안 함)"
                    + (f" · 수동 대기열 {queued}건" if queued else ""), today=day)
    except Exception as error:  # noqa: BLE001 - 알림 실패가 발급 결과를 막지 않는다
        log("WARN", f"제휴 링크 실패 알림 오류: {str(error)[:120]}")
    return _fail(reason, platform, attempts=attempts, queued=queued)


# ---------------------------------------------------------------- 2026-12-26 AP: 출고 전 제휴 가능 여부 사전 체크
def classify_precheck_reason(reason, resp_code=None, error_response=False) -> str:
    """사전 체크 실패 사유 → 'non_affiliate'(영구 탈락) | 'transient'(대기 보류).

    · ali_api_no_link 라도 resp_code 200(정상 응답)에 링크만 없을 때만 non_affiliate —
      2026-12-26 실측 Xiaomi(1005009567914956): resp_code 200 'Call succeeds' · total_result_count 1 · promotion_link 없음.
    · 네트워크·타임아웃·HTTP 오류(ali_api_error:*)·키 미설정·error_response·그 밖의 resp_code 는 전부 transient(보수적).
    """
    r = str(reason or "").strip()
    if r.startswith("ali_api_no_link") and not error_response and resp_code == 200:
        return "non_affiliate"
    return "transient"


def precheck_link(url: str, channel: str = "", tracking_id: str = "") -> dict:
    """출고(checkout) 단계 제휴 가능 여부 사전 체크 — MP4 제작 전에 1회 확인한다(2026-12-26 AP).

    반환: {"ok": True, "verdict": "ok"|"off", "affiliate_url", "platform", "method", "reason"}
          {"ok": False, "verdict": "non_affiliate"|"transient", "platform", "reason"}
      · ok/off → 출고 진행(현행과 같다). non_affiliate → 호출부가 [NON_AFFILIATE] 탈락.
        transient → 호출부가 대기 보류(탈락 아님).
      · api 모드일 때만 호출한다(1회 · 재시도 없음). browser 모드·off 는 호출 0 → off(현행 유지).
      · 성공하면 캐시에 저장 → 업로드 직전 ensure_affiliate_link 의 resolve 는 캐시로 즉시 통과(API 추가 호출 0).
    """
    src = str(url or "").strip()
    if not src:
        return {"ok": True, "verdict": "off", "affiliate_url": "", "platform": "", "method": "", "reason": "empty_link"}
    platform = platform_of(src)
    if is_affiliate_link(src):
        return {"ok": True, "verdict": "ok", "affiliate_url": src, "platform": platform, "method": "already", "reason": ""}
    cached = cache_get(src)
    if cached:
        return {"ok": True, "verdict": "ok", "affiliate_url": str(cached.get("affiliate_url") or ""),
                "platform": platform, "method": "cache", "reason": ""}
    mode = link_mode(platform)
    if mode != "api" or platform not in ("aliexpress", "coupang"):
        return {"ok": True, "verdict": "off", "affiliate_url": "", "platform": platform, "method": "",
                "reason": "mode_" + str(mode or "off")}
    tid = str(tracking_id or "").strip() or ali_tracking_id(channel)
    result = _generate_once(src, platform, mode, tracking_id=tid) or {}
    if result.get("ok"):
        link = str(result.get("affiliate_url") or "").strip()
        if is_affiliate_link(link):
            cache_put(src, link, platform=platform, method="api")
            return {"ok": True, "verdict": "ok", "affiliate_url": link, "platform": platform,
                    "method": "api", "reason": ""}
        result = {"ok": False, "reason": "invalid_affiliate_url"}
    reason = str(result.get("reason") or "unknown")[:120]
    verdict = classify_precheck_reason(reason, result.get("resp_code"), bool(result.get("error_response")))
    return {"ok": False, "verdict": verdict, "affiliate_url": "", "platform": platform, "method": "",
            "reason": reason}


# ---------------------------------------------------------------- CLI
def _cli_main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        st = _state_keys(_load_state() or {})
        out = {"enabled": affiliate_link_enabled(), "mode": link_mode(),
               "aliexpress": link_mode("aliexpress"), "coupang": link_mode("coupang"),
               "browser_cap": browser_cap(), "browser_min_interval_s": browser_min_interval(),
               "cached_links": len(st["links"]), "manual_queue": len(st["manual_queue"]),
               "alerts_today": sum(1 for v in st["alerts"].values() if v == _today())}
        print(json.dumps(out, ensure_ascii=False))
        return 0
    if "--queue" in argv:
        print(json.dumps(_state_keys(_load_state() or {})["manual_queue"], ensure_ascii=False))
        return 0
    if "--manual" in argv:
        idx = argv.index("--manual")
        if len(argv) < idx + 3:
            print("usage: --manual <source_url> <affiliate_url>")
            return 2
        print(json.dumps(manual_register(argv[idx + 1], argv[idx + 2]), ensure_ascii=False))
        return 0
    if "--resolve" in argv:
        idx = argv.index("--resolve")
        if len(argv) < idx + 2:
            print("usage: --resolve <url>")
            return 2
        print(json.dumps(resolve(argv[idx + 1]), ensure_ascii=False))
        return 0
    print("usage: mw_affiliate_link.py [--check | --queue | --manual <src> <aff> | --resolve <url>]")
    return 0


if __name__ == "__main__":
    sys.exit(_cli_main())
