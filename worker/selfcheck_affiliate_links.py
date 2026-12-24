# -*- coding: utf-8 -*-
"""selfcheck_affiliate_links.py — 2026-12-24 AL: 제휴 링크 자동 발급(알리·쿠팡) + 업로드 가드 자체 점검.

DB·네트워크·브라우저 없음(모의 runner·모의 DB·patch만). `python selfcheck_affiliate_links.py` → OK n/n · exit 0.
점검 범위: 발급 스위치(AFFILIATE_LINK_MODE) · URL 판별·검증 · 캐시·대기열 · 재시도·속도 제한 ·
          쿠팡 브라우저 차단(2026-12-22 합의) · 수동 등록(--manual) · API 서명·응답 추출 ·
          checkout 연결(성공·실패 보류·재입고 미요청·사입 모드 무변화) · 업로드/고정댓글 가드 ·
          _URL_RE 마크다운 링크 버그 수정.
"""
import hashlib
import hmac
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_affiliate_link as L  # noqa: E402
import mw_affiliate_browser as B  # noqa: E402
import mw_cabinet as CAB  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_a1_followup as F  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 24, 13, 40, tzinfo=KST)   # 조용한 시간(08:00~09:30) 밖

# 상태 파일은 테스트 전용 임시 폴더로
_TMPDIR = tempfile.mkdtemp(prefix="al_selfcheck_")
L.STATE_PATH = Path(_TMPDIR) / "affiliate_links.json"

ALI_ITEM = "https://ko.aliexpress.com/item/1005004825418447.html"
ALI_ITEM_Q = "https://ko.aliexpress.com/item/1005004825418447.html?spm=a2g0o.detail&gatewayAdapt=glo2kor"
CP_ITEM = "https://www.coupang.com/vp/products/9682171979?itemId=23756832465&vendorItemId=90781295338"
S_CLICK = "https://s.click.aliexpress.com/e/_c4oQpsZj"
CP_SHORT = "https://link.coupang.com/a/jtY3vsKlFY"

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def reset_state():
    try:
        L.STATE_PATH.unlink()
    except FileNotFoundError:
        pass


def env_ctx(**overrides):
    """AFFILIATE_* · COMMERCE_MODE 를 깨끗한 값으로 고정하는 컨텍스트.

    SUPABASE_PAT·LAB_REF 도 뺀다 — selfcheck 가 실 DB(사내 메신저)에 알림을 쓰지 않도록.
    """
    out = {k: v for k, v in os.environ.items()
           if not k.startswith("AFFILIATE_") and k not in ("COMMERCE_MODE", "SUPABASE_PAT", "LAB_REF")}
    for key, val in overrides.items():
        if val is not None:
            out[key] = val
    return patch.dict(os.environ, out, clear=True)


class FakeDB:
    def __init__(self):
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if sql.strip().startswith("select"):
            return []
        if "insert into public.messages" in sql:
            return [{"id": "msg-1"}]
        return []


# ------------------------------------------------------------------ 1) 스위치
def test_switch():
    with env_ctx():
        m0 = (L.link_mode(), L.link_mode("aliexpress"), L.link_mode("coupang"), L.affiliate_link_enabled())
    with env_ctx(AFFILIATE_LINK_MODE="browser"):
        m1 = (L.link_mode(), L.link_mode("aliexpress"), L.link_mode("coupang"), L.affiliate_link_enabled())
    with env_ctx(AFFILIATE_LINK_MODE="api"):
        m2 = L.link_mode()
    with env_ctx(AFFILIATE_LINK_MODE=" BOGUS "):
        m3 = (L.link_mode(), L.affiliate_link_enabled())
    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_COUPANG_MODE="api"):
        m4 = (L.link_mode("aliexpress"), L.link_mode("coupang"))
    with env_ctx(AFFILIATE_COUPANG_MODE="api"):
        m5 = (L.link_mode(), L.link_mode("coupang"), L.affiliate_link_enabled())
    ok = (m0 == ("off", "off", "off", False) and m1 == ("browser", "browser", "browser", True)
          and m2 == "api" and m3 == ("off", False)
          and m4 == ("browser", "api") and m5 == ("off", "api", True))
    check("switch: 미설정=off(현행 유지)·browser/api·오타=off·플랫폼 덮어쓰기", ok, f"{m0} {m1} {m2} {m3} {m4} {m5}")


# ------------------------------------------------------------------ 2) URL 판별
def test_platform_and_link():
    ok1 = (L.platform_of(ALI_ITEM) == "aliexpress" and L.platform_of(CP_ITEM) == "coupang"
           and L.platform_of("https://www.domeggook.com/6576597") == "other"
           and L.platform_of("https://link.inpock.co.kr/life.market") == "other"
           and L.platform_of("") == "other"
           and L.platform_of("https://fakealiexpress.com/item/1.html") == "other"
           and L.platform_of("https://evilcoupang.com/vp/products/1") == "other"
           and L.platform_of(S_CLICK) == "aliexpress" and L.platform_of(CP_SHORT) == "coupang")
    ok2 = (L.is_affiliate_link(S_CLICK) is True and L.is_affiliate_link(ALI_ITEM) is False
           and L.is_affiliate_link(CP_SHORT) is True and L.is_affiliate_link(CP_ITEM) is False
           and L.is_affiliate_link("https://s.click.aliexpress.com/x") is False
           and L.is_affiliate_link("") is False and L.is_affiliate_link("https://link.coupang.com/") is False)
    check("platform_of: 알리·쿠팡·그 외(도매꾹·인포크) — fakealiexpress 같은 하위 아닌 유사 호스트는 other", ok1,
          f"{L.platform_of(ALI_ITEM)},{L.platform_of(CP_ITEM)},{L.platform_of('https://www.domeggook.com/6576597')}")
    check("is_affiliate_link: s.click/e/…·link.coupang.com만 True", ok2)


def test_link_key():
    k1 = L.link_key(ALI_ITEM)
    k2 = L.link_key(ALI_ITEM_Q)
    k3 = L.link_key(CP_ITEM)
    k4 = L.link_key("https://www.coupang.com/vp/products/9682171979")
    k3b = L.link_key("https://www.coupang.com/vp/products/9682171979?itemId=99999999999&vendorItemId=1")
    k5 = L.link_key("https://www.domeggook.com/6576597")
    ok = (k1 == "aliexpress:item:1005004825418447" and k1 == k2
          and k3 == "coupang:product:9682171979-item:23756832465"
          and k4 == "coupang:product:9682171979" and k3 != k3b and k3 != k4
          and k5 == "domeggook.com/6576597")
    check("link_key: 알리 item id·쿠팡 product id(+옵션 itemId) — 같은 상품 다른 옵션은 다른 키", ok,
          f"{k1} {k2} {k3} {k3b} {k5}")


# ------------------------------------------------------------------ 3) resolve — off·이미 제휴·캐시
def test_resolve_basic():
    reset_state()
    with env_ctx(COMMERCE_MODE="affiliate"):
        r_off = L.resolve(ALI_ITEM, channel="commafinds")
        r_already = L.resolve(S_CLICK, channel="commafinds")
        r_empty = L.resolve("")
    ok = (r_off["ok"] is False and r_off["skipped"] is True and r_off["reason"] == "mode_off"
          and r_already["ok"] is True and r_already["affiliate_url"] == S_CLICK and r_already["method"] == "already"
          and r_empty["ok"] is False and r_empty["skipped"] is False and r_empty["reason"] == "empty_link")
    check("resolve: 모드 off=skipped(현행 유지)·이미 제휴 링크=그대로·빈 링크 실패", ok,
          f"{r_off.get('reason')} / {r_already.get('method')} / {r_empty.get('reason')}")


# ------------------------------------------------------------------ 4) browser 발급·캐시·재시도
def test_browser_ok_and_cache():
    reset_state()
    calls = []

    def runner(tool, params):
        calls.append((tool, params))
        return {"ok": True, "data": {"affiliate_url": S_CLICK, "tracking_id": "default"}, "error": None}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="0"):
        r1 = L.resolve(ALI_ITEM, channel="commafinds", runner=runner, today="2026-12-24")
        r2 = L.resolve(ALI_ITEM_Q, channel="commafinds", runner=runner, today="2026-12-24")
    ok = (r1["ok"] is True and r1["affiliate_url"] == S_CLICK and r1["method"] == "browser" and r1["attempts"] == 1
          and len(calls) == 1 and calls[0][0] == "aliexpress_link" and calls[0][1]["tracking_id"] == "default"
          and r2["ok"] is True and r2["method"] == "browser" and r2["attempts"] == 0
          and len(calls) == 1)      # 두 번째는 캐시 — 브라우저를 다시 부르지 않는다
    check("browser 발급: 성공→캐시 저장, 같은 상품(쿼리 달라도) 재호출은 캐시", ok,
          f"r1={r1.get('ok')}/{r1.get('attempts')} r2={r2.get('method')}/{r2.get('attempts')} calls={len(calls)}")
    return r1


def test_browser_retry():
    reset_state()
    calls = []

    def runner(tool, params):
        calls.append(1)
        if len(calls) == 1:
            return {"ok": False, "data": None, "error": "no_result", "needs_login": False}
        return {"ok": True, "data": {"affiliate_url": S_CLICK}}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="0"):
        r = L.resolve(ALI_ITEM, runner=runner, today="2026-12-24")
    ok = r["ok"] is True and r["attempts"] == 2 and len(calls) == 2
    check("browser 실패 1회 → 재시도 1회 성공(attempts=2)", ok, f"{r.get('ok')} attempts={r.get('attempts')} calls={len(calls)}")


def test_browser_fatal_and_alert_once():
    reset_state()
    calls = []
    db = FakeDB()

    def runner(tool, params):
        calls.append(1)
        return {"ok": False, "data": None, "error": "needs_login", "needs_login": True}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="0",
                 AFFILIATE_BROWSER_DAILY_CAP="10"):
        r1 = L.resolve(ALI_ITEM, db=db, runner=runner, today="2026-12-24")
        r2 = L.resolve(ALI_ITEM, db=db, runner=runner, today="2026-12-24")
    msgs = [s for s in db.sqls if "insert into public.messages" in s]
    ok = (r1["ok"] is False and r1["reason"] == "needs_login" and r1["attempts"] == 1 and len(calls) == 2
          and r2["ok"] is False and len(msgs) == 1 and "제휴 링크 발급 실패" in msgs[0]
          and "알리익스프레스" in msgs[0])
    check("로그인 벽(needs_login)=재시도 없음·실패 알림은 하루 1회만", ok,
          f"attempts={r1.get('attempts')} calls={len(calls)} msgs={len(msgs)}")


def test_browser_daily_cap():
    reset_state()
    db = FakeDB()
    urls = [f"https://ko.aliexpress.com/item/10050048254184{i:02d}.html" for i in range(3)]

    def runner(tool, params):
        return {"ok": True, "data": {"affiliate_url": S_CLICK}}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="0",
                 AFFILIATE_BROWSER_DAILY_CAP="2"):
        rs = [L.resolve(u, db=db, runner=runner, today="2026-12-24") for u in urls]
    ok = (rs[0]["ok"] and rs[1]["ok"] and rs[2]["ok"] is False and rs[2]["reason"] == "browser_daily_cap")
    check("browser 하루 상한(기본 10, 여기선 2) — 3번째는 browser_daily_cap", ok,
          f"{[r.get('ok') for r in rs]} {rs[2].get('reason')}")

    # v1.3(뮤즈 TASK-123): 재시도 시도마다 상한을 다시 본다 — 상한 1 · 첫 시도 실패 → 두 번째 호출 없음
    #   (같은 s.click 링크가 이미 캐시에 있으면 첫 시도 전에 캐시로 끝나므로, 상한 테스트 전에 캐시를 비운다)
    reset_state()
    calls = []

    def runner_fail(tool, params):
        calls.append(1)
        return {"ok": False, "data": None, "error": "no_result", "needs_login": False}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="0",
                 AFFILIATE_BROWSER_DAILY_CAP="1"):
        r = L.resolve("https://ko.aliexpress.com/item/1005008487674110.html", db=FakeDB(), runner=runner_fail,
                      today="2026-12-24")
    ok2 = (r["ok"] is False and len(calls) == 1 and r["attempts"] == 1 and r["reason"] == "browser_daily_cap")
    check("browser 재시도에도 상한 검사: 상한 1 · 첫 시도 실패 → 두 번째 호출 없음(browser_daily_cap)", ok2,
          f"attempts={r.get('attempts')} calls={len(calls)} reason={r.get('reason')}")
