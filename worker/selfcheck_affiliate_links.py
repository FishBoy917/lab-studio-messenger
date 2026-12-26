# -*- coding: utf-8 -*-
"""selfcheck_affiliate_links.py — 2026-12-24 AL: 제휴 링크 자동 발급(알리·쿠팡) + 업로드 가드 자체 점검.

DB·네트워크·브라우저 없음(모의 runner·모의 DB·patch만). `python selfcheck_affiliate_links.py` → OK n/n · exit 0.
점검 범위: 발급 스위치(AFFILIATE_LINK_MODE) · URL 판별·검증 · 캐시·대기열 · 재시도·속도 제한 ·
          쿠팡 브라우저 차단(2026-12-22 합의) · 수동 등록(--manual) · API 서명·응답 추출 ·
          checkout 무호출(발급 시점 이동 — 원본 URL 그대로) · 업로드 직전 발급(ensure_affiliate_link)·몰별 스위치 분리 ·
          업로드/고정댓글 가드 ·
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
    ALIEXPRESS_*·COUPANG_* 도 뺀다 — 실 키가 있는 서버에서 api 모드 테스트가 실제 API 를 부르지 않도록.
    LAB_UPLOAD_MODE·LAB_UPLOAD_PRIVACY 도 뺀다 — 서버 .env 가 live 여도 selfcheck 는 항상 dry-run 분기로 돈다.
    """
    out = {k: v for k, v in os.environ.items()
           if not k.startswith("AFFILIATE_") and not k.startswith("ALIEXPRESS_") and not k.startswith("COUPANG_")
           and k not in ("COMMERCE_MODE", "SUPABASE_PAT", "LAB_REF", "LAB_UPLOAD_MODE", "LAB_UPLOAD_PRIVACY")}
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
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api"):
        m6 = (L.link_mode(), L.link_mode("aliexpress"), L.link_mode("coupang"),
              L.platform_enabled("aliexpress"), L.platform_enabled("coupang"),
              L.platform_enabled("other"), L.affiliate_link_enabled())
    ok = (m0 == ("off", "off", "off", False) and m1 == ("browser", "browser", "browser", True)
          and m2 == "api" and m3 == ("off", False)
          and m4 == ("browser", "api") and m5 == ("off", "api", True)
          and m6 == ("off", "api", "off", True, False, False, True))
    check("switch: 미설정=off(현행 유지)·browser/api·오타=off·플랫폼 덮어쓰기·몰별 platform_enabled(알리만 api → 알리 True·쿠팡 False)",
          ok, f"{m0} {m1} {m2} {m3} {m4} {m5} {m6}")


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


# ------------------------------------------------------------------ 5) 쿠팡 — browser 금지 · 수동 대기열 · manual 등록
def test_browser_interval_reservation():
    """v1.4(뮤즈 TASK-124): browser 최소 간격은 예약된 호출 시각 기준 — 연속 acquire 에서 대기가 누적된다."""
    reset_state()
    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="8",
                 AFFILIATE_BROWSER_DAILY_CAP="10"):
        a1 = L._browser_acquire("2026-12-24")
        a2 = L._browser_acquire("2026-12-24")
        a3 = L._browser_acquire("2026-12-24")
    ok = (a1[0] is True and a1[2] == 0.0
          and a2[0] is True and 7.0 <= a2[2] <= 8.5
          and a3[0] is True and 15.0 <= a3[2] <= 16.5)
    check("browser 간격 예약: 연속 acquire 대기가 예약 시각 기준으로 누적(wait≈0→8→16)", ok, f"{a1} {a2} {a3}")

    # v1.5(뮤즈 TASK-125): resolve 는 예약 wait 를 15초 상한으로 자르지 않고 그대로 잔다(가짜 sleep 으로 기록)
    reset_state()
    slept = []
    calls = []

    def runner(tool, params):
        calls.append(1)
        return {"ok": True, "data": {"affiliate_url": S_CLICK}}

    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="8",
                 AFFILIATE_BROWSER_DAILY_CAP="10"), \
         patch.object(L.time, "sleep", lambda seconds: slept.append(seconds)):
        L._browser_acquire("2026-12-24")      # 슬롯 1 예약(t0)
        L._browser_acquire("2026-12-24")      # 슬롯 2 예약(t0+8)
        r = L.resolve("https://ko.aliexpress.com/item/1005008395026123.html", db=FakeDB(), runner=runner,
                      today="2026-12-24")
    ok2 = (r["ok"] is True and len(slept) == 1 and 15.0 <= slept[0] <= 16.5 and len(calls) == 1)
    check("browser 간격 예약: resolve 대기 15초 상한 없음(예약 wait≈16초 그대로)·호출 1회", ok2,
          f"slept={slept} ok={r.get('ok')} calls={len(calls)}")

    # v1.5 경미 메모: 날짜가 바뀌어도 last_at 은 유지(자정 경계 간격 끊김 없음) · count 는 날짜 기준 리셋
    reset_state()
    with env_ctx(AFFILIATE_LINK_MODE="browser", AFFILIATE_BROWSER_MIN_INTERVAL_S="8",
                 AFFILIATE_BROWSER_DAILY_CAP="10"):
        d1 = L._browser_acquire("2026-12-24")
        d2 = L._browser_acquire("2026-12-25")
    st_b = L._state_keys(L._load_state()).get("browser") or {}
    ok3 = (d1[0] and d2[0] and 7.0 <= d2[2] <= 8.5 and st_b.get("date") == "2026-12-25"
           and int(st_b.get("count") or 0) == 1)
    check("browser 간격 예약: 날짜 변경 시 count 리셋·last_at 유지(대기 ≈8초 유지)", ok3,
          f"d1={d1} d2={d2} browser={st_b}")


def test_coupang_blocked_and_manual():
    reset_state()
    calls = []
    db = FakeDB()

    def runner(tool, params):
        calls.append(1)
        return {"ok": True, "data": {"affiliate_url": S_CLICK}}

    with env_ctx(AFFILIATE_LINK_MODE="browser"):
        r1 = L.resolve(CP_ITEM, channel="comma", db=db, runner=runner, today="2026-12-24")
        r2 = L.resolve(CP_ITEM, channel="comma", db=db, runner=runner, today="2026-12-24")
    st = L._state_keys(L._load_state())
    ok1 = (r1["ok"] is False and r1["reason"] == "coupang_browser_blocked" and len(calls) == 0
           and r1["queued"] >= 1 and len(st["manual_queue"]) == 1
           and r2["reason"] == "coupang_browser_blocked" and len(st["manual_queue"]) == 1)  # 대기열 중복 없음
    bad = L.manual_register(CP_ITEM, "https://www.coupang.com/vp/products/1")
    good = L.manual_register(CP_ITEM, CP_SHORT)
    st2 = L._state_keys(L._load_state())
    with env_ctx(AFFILIATE_LINK_MODE="browser"):
        r3 = L.resolve(CP_ITEM, channel="comma", db=db, runner=runner, today="2026-12-24")
    ok2 = (bad["ok"] is False and good["ok"] is True and len(st2["manual_queue"]) == 0
           and r3["ok"] is True and r3["affiliate_url"] == CP_SHORT and r3["method"] == "manual")
    check("쿠팡(browser 모드)=browser_blocked·브라우저 호출 0·수동 대기열 1건(중복 없음)", ok1,
          f"{r1.get('reason')} calls={len(calls)} queue={len(st['manual_queue'])}")
    check("수동 등록 --manual: 형식 검증 → 캐시 저장·대기열 해제 → 다음 출고는 그 링크 사용", ok2,
          f"bad={bad.get('ok')} good={good.get('ok')} r3={r3.get('method')}")

    # v1.3(뮤즈 TASK-123): 원본·제휴 링크의 플랫폼이 다르면 거부 · 원본이 이미 제휴 링크/other 면 거부
    m1 = L.manual_register(ALI_ITEM, CP_SHORT)              # 알리 원본 + 쿠팡 제휴 링크 → platform_mismatch
    m2 = L.manual_register(CP_ITEM, S_CLICK)                # 쿠팡 원본 + 알리 제휴 링크 → platform_mismatch
    m3 = L.manual_register(S_CLICK, S_CLICK)                # 원본이 이미 제휴 링크
    m4 = L.manual_register("https://www.domeggook.com/6576597", CP_SHORT)   # 지원 밖 플랫폼
    m5 = L.manual_register("", CP_SHORT)
    ok3 = (m1["ok"] is False and m1["reason"] == "platform_mismatch"
           and m2["ok"] is False and m2["reason"] == "platform_mismatch"
           and m3["ok"] is False and m3["reason"] == "source_is_affiliate"
           and m4["ok"] is False and m4["reason"] == "unsupported_platform"
           and m5["ok"] is False and m5["reason"] == "empty_source_url")
    check("--manual: 플랫폼 다른 제휴 링크·이미 제휴인 원본·other 원본·빈 원본 거부", ok3,
          f"{m1.get('reason')}/{m2.get('reason')}/{m3.get('reason')}/{m4.get('reason')}/{m5.get('reason')}")


# ------------------------------------------------------------------ 6) API 서명·응답 추출·미설정
def test_api_sign_and_extract():
    params = {"method": "aliexpress.affiliate.link.generate", "app_key": "k", "timestamp": "1700000000000",
              "sign_method": "md5", "v": "2.0", "format": "json", "param": '{"source_values":["u"]}'}
    sign = L.ali_sign(params, "s3cr3t")
    expect_joined = "".join(k + params[k] for k in sorted(params))
    expect = hashlib.md5(("s3cr3t" + expect_joined + "s3cr3t").encode("utf-8")).hexdigest().upper()
    ok_sign = sign == expect and len(sign) == 32 and sign.isupper()

    auth = L.coupang_authorization("POST", L.COUPANG_DEEPLINK_PATH, "", "acc", "sec", "261223T093000Z")
    expect_sig = hmac.new(b"sec", ("261223T093000Z" + "POST" + L.COUPANG_DEEPLINK_PATH).encode(), hashlib.sha256).hexdigest()
    ok_auth = ("CEA algorithm=HmacSHA256" in auth and "access-key=acc" in auth
               and "signed-date=261223T093000Z" in auth and f"signature={expect_sig}" in auth)

    ali_resp = {"aliexpress_affiliate_link_generate_response": {"resp_result": {"resp_code": 200, "result": {
        "promotion_links": {"promotion_link": [{"promotion_link": S_CLICK + "?x=1", "source_value": ALI_ITEM}]}}}}}
    cp_resp = {"rCode": 0, "data": [{"originalUrl": CP_ITEM, "shortenUrl": CP_SHORT}]}
    ok_ext = (L._extract_affiliate(ali_resp, "aliexpress") == S_CLICK
              and L._extract_affiliate(cp_resp, "coupang") == CP_SHORT
              and L._extract_affiliate({"x": "no link here"}, "aliexpress") == "")

    with env_ctx(AFFILIATE_LINK_MODE="api"):
        r_ali = L.resolve(ALI_ITEM, db=FakeDB(), today="2026-12-24")
        reset_state()
        r_cp = L.resolve(CP_ITEM, channel="comma", db=FakeDB(), today="2026-12-24")
    ok_cfg = (r_ali["ok"] is False and r_ali["reason"] == "api_not_configured"
              and r_cp["ok"] is False and r_cp["reason"] == "api_not_configured" and r_cp["queued"] >= 1)
    check("ali_sign: TOP md5 서명(secret+정렬 keyvalue+secret·대문자)", ok_sign, sign)
    check("coupang_authorization: HMAC-SHA256 CEA 헤더", ok_auth, auth[:80])
    check("_extract_affiliate: 알리·쿠팡 응답에서 추적 링크 추출", ok_ext)
    check("api 모드 키 미설정 → api_not_configured(쿠팡은 수동 대기열)", ok_cfg,
          f"{r_ali.get('reason')} / {r_cp.get('reason')} queued={r_cp.get('queued')}")


def test_api_mock_success():
    """api 모드 성공 경로 — urlopen 만 가짜 응답으로 바꿔 서명·요청·파싱까지 확인."""
    reset_state()

    class _Resp:
        def __init__(self, payload):
            self.payload = json.dumps(payload).encode("utf-8")

        def read(self):
            return self.payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    seen = {}

    def fake_urlopen(req, timeout=30):
        seen["url"] = req.full_url
        seen["auth"] = req.headers.get("Authorization")
        body = req.data.decode("utf-8")
        if "api-sg.aliexpress.com" in req.full_url:
            seen["ali_body"] = body
            return _Resp({"aliexpress_affiliate_link_generate_response": {"resp_result": {"result": {
                "promotion_links": {"promotion_link": [{"promotion_link": S_CLICK}]}}}}})
        return _Resp({"data": [{"originalUrl": CP_ITEM, "shortenUrl": CP_SHORT}]})

    with env_ctx(AFFILIATE_LINK_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s",
                 COUPANG_ACCESS_KEY="acc", COUPANG_SECRET_KEY="sec"):
        with patch("urllib.request.urlopen", fake_urlopen):
            r_ali = L.resolve(ALI_ITEM, db=FakeDB(), today="2026-12-24")
            r_cp = L.resolve(CP_ITEM, channel="comma", db=FakeDB(), today="2026-12-24")
    ok = (r_ali["ok"] is True and r_ali["affiliate_url"] == S_CLICK and r_ali["method"] == "api"
          and r_cp["ok"] is True and r_cp["affiliate_url"] == CP_SHORT and r_cp["method"] == "api"
          and seen.get("url", "").startswith("https://api-gateway.coupang.com")
          and str(seen.get("auth") or "").startswith("CEA "))
    check("api 모드 모의 응답: 알리·쿠팡 발급 성공·쿠팡 CEA 인증 헤더 전송", ok,
          f"ali={r_ali.get('ok')} cp={r_cp.get('ok')} url={seen.get('url')}")
    ali_body = seen.get("ali_body", "")
    ok_param = ("param=" not in ali_body and "promotion_link_type=0" in ali_body and "source_values=" in ali_body
                and "tracking_id=" in ali_body and "sign=" in ali_body)
    check("알리 발급 요청(실호출 수정): 최상위 promotion_link_type·source_values·tracking_id + 서명 — 'param' 래핑 없음",
          ok_param, ali_body[:160])


# ------------------------------------------------------------------ 7) 알리 browser 모듈 가드(브라우저 실행 없음)
def test_browser_module_guards():
    ok = (B.check_source_url(ALI_ITEM) is None
          and B.check_source_url("https://ko.aliexpress.com/item/1.html") is None
          and B.check_source_url(CP_ITEM) == "forbidden_domain"
          and B.check_source_url("https://partners.coupang.com/") == "forbidden_domain"
          and B.check_source_url("https://www.domeggook.com/6576597") == "unsupported_domain"
          and B.check_source_url("ftp://ko.aliexpress.com/x") == "bad_url"
          and B.check_page_url("https://portals.aliexpress.com/x") is None
          and B.check_page_url("https://www.coupang.com/x") == "forbidden_domain"
          and "coupang.com" in B.FORBIDDEN_HOSTS
          and "aliexpress.com" in B.ALLOWED_HOST_SUFFIXES)
    check("mw_affiliate_browser 가드: 알리만 허용·쿠팡 도메인 금지(페이지·원본 URL)", ok)


# ------------------------------------------------------------------ 8) _URL_RE 마크다운 링크 버그
def test_url_re_markdown():
    md = ("[https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/a.png]"
          "(https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/a.png)")
    clean = "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/a.png"
    page = {"id": "p1", "url": "", "created_time": "", "last_edited_time": "",
            "properties": {"상품명": {"title": [{"plain_text": "테스트"}]},
                           "구분": {"select": {"name": "국내(쉼표의자리)"}},
                           "실물 이미지": {"rich_text": [{"plain_text": md, "href": None}]}}}
    parsed = CAB.parse_page(page)
    page2 = {**page, "properties": {**page["properties"], "실물 이미지": {"rich_text": [
        {"plain_text": clean + " 그리고 " + clean + ".", "href": None}]}}}
    parsed2 = CAB.parse_page(page2)
    ok = (parsed["image_urls"] == [clean] and parsed2["image_urls"] == [clean]
          and "]" not in parsed["image_urls"][0])
    check("_URL_RE(AL-3): 마크다운 링크 [url](url)·문장 끝 문장부호에서 URL이 깨지지 않는다", ok,
          str(parsed["image_urls"])[:160])


# ------------------------------------------------------------------ 9) checkout — 발급 시점 이동(출고 무호출)
def test_checkout_precheck_only():
    """2026-12-26 AP: checkout 은 제휴 '사전 체크'(precheck_link)만 부르고 발급(resolve)은 부르지 않는다 —
    출고 fields.link 는 원본 판매처 URL 그대로(실제 meta.link 갱신은 업로드 직전 ensure_affiliate_link)."""
    today = "2026-12-24"

    def _row(pid, title, link, channel="commafinds"):
        # 2026-12-25 SHP — 수익화 링크 가드(국내=쿠팡 · 직구=알리)로 쿠팡 상품은 국내(comma) 채널로 돌린다
        label = "국내(쉼표의자리)" if channel == "comma" else "직구(쉼표 직구템)"
        return {"page_id": pid, "channel": channel, "channel_label": label, "title": title,
                "summary": "설명", "demand": "근거", "link": link, "price": 10000, "cost": 10000,
                "margin_rate": 7.0, "shipping_raw": "무료배송 · 원산지 중국", "detail_raw": "핵심 스펙\n- 스펙1",
                "hook": "훅", "valid_until": "2026-12-31"}

    DL_OK = {"ok": True, "paths": ["/tmp/a.jpg", "/tmp/b.jpg"], "rel": [], "failed": [],
             "network_failed": [], "transient": False, "reason": ""}

    def _pick(cands):
        def fp(channel, today=None, dups=None, exclude_ids=None):
            ex = exclude_ids or set()
            for r in cands:
                if r["page_id"] not in ex:
                    return r
            return None
        return fp

    prechecked = []

    def _pre(url, channel="", tracking_id=""):
        prechecked.append((url, channel))
        return {"ok": True, "verdict": "off", "affiliate_url": "", "platform": "", "method": "", "reason": "mode_off"}

    def _run(cands, commerce="affiliate", mode="api", channel="commafinds"):
        notified, rejected = [], []
        with env_ctx(COMMERCE_MODE=commerce, AFFILIATE_LINK_MODE=mode), \
             patch.object(CAB, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
             patch.object(CAB, "pick_ready", _pick(cands)), \
             patch.object(CAB, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
             patch.object(CAB, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
             patch.object(CAB, "mark_rejected", lambda pid, reason="": rejected.append((pid, reason))), \
             patch.object(CAB, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: notified.append((ch, rej, dfr))), \
             patch.object(L, "precheck_link", _pre):
            res = CAB.checkout(channel, today)
            return res, notified, rejected

    called = []

    def no_resolve(*a, **k):
        called.append(1)
        raise AssertionError("checkout 에서 resolve 호출 금지")

    with patch.object(L, "resolve", no_resolve):
        r_api, n_api, rej_api = _run([_row("p1", "알리 상품", ALI_ITEM)], mode="api")
        r_br, _, _ = _run([_row("p1", "알리 상품", ALI_ITEM)], mode="browser")
        r_cp, _, _ = _run([_row("p1", "쿠팡 상품", CP_ITEM, channel="comma")], mode="api", channel="comma")
        r_res, _, _ = _run([_row("p1", "사입 상품", ALI_ITEM)], commerce="resale", mode="api")
    ok = (r_api["ok"] is True and r_api["fields"]["link"] == ALI_ITEM and not called
          and r_br["ok"] is True and r_br["fields"]["link"] == ALI_ITEM
          and r_cp["ok"] is True and r_cp["fields"]["link"] == CP_ITEM
          and r_res["ok"] is True and r_res["fields"]["link"] == ALI_ITEM
          and r_api.get("link_deferred") == [] and n_api == [] and rej_api == []
          and len(prechecked) == 4)
    check("checkout(AP): 제휴 사전 체크(precheck_link)만 1회 · resolve 호출 0 · 원본 URL 그대로 출고(보류 없음)", ok,
          f"api={r_api.get('ok')}/{r_api.get('fields', {}).get('link')} called={len(called)} pre={len(prechecked)}")


# ------------------------------------------------------------------ 9b) 2026-12-26 AP 제휴 가능 여부 사전 체크
def _ali_resp_with_link():
    return {"aliexpress_affiliate_link_generate_response": {"resp_result": {
        "resp_code": 200, "resp_msg": "Call succeeds",
        "result": {"total_result_count": 1, "tracking_id": "default",
                   "promotion_links": {"promotion_link": [{"promotion_link": S_CLICK, "source_value": ALI_ITEM}]}}}}}


def _ali_resp_no_link():
    """2026-12-26 09:10 실측 Xiaomi 응답: resp_code 200 'Call succeeds' · total_result_count 1 · source_value만 있고 promotion_link 없음."""
    return {"aliexpress_affiliate_link_generate_response": {"resp_result": {
        "resp_code": 200, "resp_msg": "Call succeeds",
        "result": {"total_result_count": 1, "tracking_id": "default",
                   "promotion_links": {"promotion_link": [{"source_value": ALI_ITEM}]}}}}}


class _AliResp:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_affiliate_precheck():
    reset_state()

    # 1) resp_code 200 + promotion_link 없음 → non_affiliate
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", lambda req, timeout=30: _AliResp(_ali_resp_no_link())):
        r = L.precheck_link(ALI_ITEM, channel="commafinds")
    check("AP precheck: resp_code 200 + promotion_link 없음 → non_affiliate",
          r.get("ok") is False and r.get("verdict") == "non_affiliate" and "ali_api_no_link" in r.get("reason", ""),
          str(r)[:200])

    # 2) error_response(API 오류) → transient
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", lambda req, timeout=30: _AliResp({"error_response": {"code": "15", "msg": "limit"}})):
        r2 = L.precheck_link(ALI_ITEM)
    check("AP precheck: error_response 응답 → transient(탈락 아님)", r2.get("ok") is False and r2.get("verdict") == "transient", str(r2)[:200])

    # 3) resp_code 405 → transient
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", lambda req, timeout=30: _AliResp({"aliexpress_affiliate_link_generate_response": {
             "resp_result": {"resp_code": 405, "resp_msg": "The result is empty", "result": {}}}})):
        r3 = L.precheck_link(ALI_ITEM)
    check("AP precheck: resp_code 405 → transient", r3.get("ok") is False and r3.get("verdict") == "transient", str(r3)[:200])

    # 4) timeout / HTTP 429·5xx → ali_api_error → transient
    import urllib.error

    def _boom(*a, **k):
        raise TimeoutError("timed out")

    def _http429(req, timeout=30):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", _boom):
        r4 = L.precheck_link(ALI_ITEM)
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", _http429):
        r5 = L.precheck_link(ALI_ITEM)
    check("AP precheck: timeout·HTTP 429 → ali_api_error → transient",
          r4.get("verdict") == "transient" and "ali_api_error" in r4.get("reason", "")
          and r5.get("verdict") == "transient" and "ali_api_error" in r5.get("reason", ""),
          f"{r4.get('verdict')}/{r4.get('reason')} · {r5.get('verdict')}/{r5.get('reason')}")

    # 5) 키 미설정(api_not_configured) → transient
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api"):
        r6 = L.precheck_link(ALI_ITEM)
    check("AP precheck: 키 미설정(api_not_configured) → transient",
          r6.get("verdict") == "transient" and r6.get("reason") == "api_not_configured", str(r6)[:160])

    # 6) off·browser 모드 → 호출 0 · off(현행 유지)
    calls = []

    def _counting(req, timeout=30):
        calls.append(1)
        return _AliResp(_ali_resp_with_link())

    with env_ctx(), patch("urllib.request.urlopen", _counting):
        r7 = L.precheck_link(ALI_ITEM)
    with env_ctx(AFFILIATE_LINK_MODE="browser"), patch("urllib.request.urlopen", _counting):
        r8 = L.precheck_link(ALI_ITEM)
    check("AP precheck: off·browser 모드는 API 호출 0 · verdict off(현행 유지)",
          r7.get("ok") is True and r7.get("verdict") == "off" and r8.get("ok") is True and r8.get("verdict") == "off"
          and calls == [], f"{r7} {r8} calls={len(calls)}")

    # 7) 성공 → ok + 캐시 저장 · 두 번째는 캐시(API 추가 호출 0)
    reset_state()
    calls2 = []

    def _counting2(req, timeout=30):
        calls2.append(1)
        return _AliResp(_ali_resp_with_link())

    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", _counting2):
        r9 = L.precheck_link(ALI_ITEM, channel="commafinds")
        r10 = L.precheck_link(ALI_ITEM_Q, channel="commafinds")
    check("AP precheck: 성공 → ok + 캐시 · 같은 상품 두 번째는 캐시(API 호출 1회만)",
          r9.get("ok") is True and r9.get("verdict") == "ok" and r9.get("method") == "api"
          and r9.get("affiliate_url") == S_CLICK
          and r10.get("verdict") == "ok" and r10.get("method") == "cache" and len(calls2) == 1,
          f"{r9.get('verdict')}/{r9.get('method')} {r10.get('method')} calls={len(calls2)}")

    # 8) 이미 제휴 링크 → API 호출 0 · 이미 ok
    reset_state()
    with env_ctx(AFFILIATE_ALIEXPRESS_MODE="api", ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s"), \
         patch("urllib.request.urlopen", _counting):
        r11 = L.precheck_link(S_CLICK)
    check("AP precheck: 이미 제휴 링크 → API 호출 0 · ok(already)",
          r11.get("ok") is True and r11.get("method") == "already", str(r11)[:160])

    # 9) classify_precheck_reason 직접 확인
    okcls = (L.classify_precheck_reason("ali_api_no_link: {...}", 200, False) == "non_affiliate"
             and L.classify_precheck_reason("ali_api_no_link: {...}", 200, True) == "transient"
             and L.classify_precheck_reason("ali_api_no_link: {...}", 405, False) == "transient"
             and L.classify_precheck_reason("ali_api_no_link: {...}", None, False) == "transient"
             and L.classify_precheck_reason("ali_api_error:HTTPError", None, False) == "transient"
             and L.classify_precheck_reason("api_not_configured", None, False) == "transient")
    check("AP classify: resp_code 200+비오류만 non_affiliate · 나머지 transient", okcls)


def test_checkout_precheck_flow():
    """AP — checkout(출고) 전에 제휴 가능 여부를 확인: promotion_link 없음 → [NON_AFFILIATE] 탈락 · 일시 오류 → 대기 보류."""
    reset_state()
    today = "2026-12-26"
    XIAOMI = "https://ko.aliexpress.com/item/1005009567914956.html"
    UGREEN = "https://ko.aliexpress.com/item/1005009391020333.html"

    def _row(pid, title, link):
        return {"page_id": pid, "channel": "commafinds", "channel_label": "직구(쉼표 직구템)", "title": title,
                "summary": "설명", "demand": "근거", "link": link, "price": 22100, "cost": 15000,
                "margin_rate": 4.0, "shipping_raw": "무료배송 · 원산지 중국", "detail_raw": "핵심 스펙\n- 스펙1",
                "hook": "훅", "valid_until": "2026-12-31"}

    DL_OK = {"ok": True, "paths": ["/tmp/a.jpg", "/tmp/b.jpg"], "rel": [], "failed": [], "network_failed": [],
             "transient": False, "reason": ""}

    def _pick(cands):
        def fp(channel, today=None, dups=None, exclude_ids=None):
            ex = exclude_ids or set()
            for r in cands:
                if r["page_id"] not in ex:
                    return r
            return None
        return fp

    def fake_urlopen(req, timeout=30):
        body = req.data.decode("utf-8")
        if "1005009567914956" in body:
            return _AliResp(_ali_resp_no_link())      # Xiaomi 실측: promotion_link 없음
        return _AliResp(_ali_resp_with_link())         # UGREEN: 정상 발급

    rejected, deferred_seen = [], []
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api",
                 ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s", LAB_UPLOAD_MODE="live"), \
         patch("urllib.request.urlopen", fake_urlopen), \
         patch.object(CAB, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(CAB, "pick_ready", _pick([_row("p1", "Xiaomi 저울", XIAOMI), _row("p2", "UGREEN 카드리더기", UGREEN)])), \
         patch.object(CAB, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(CAB, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
         patch.object(CAB, "mark_rejected", lambda pid, reason="": rejected.append((pid, reason))), \
         patch.object(CAB, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: deferred_seen.extend(dfr or [])):
        res = CAB.checkout("commafinds", today)
    check("AP checkout: promotion_link 없음 Xiaomi → [NON_AFFILIATE] 탈락 · 다음 후보 UGREEN 출고",
          res.get("ok") is True and res.get("row", {}).get("page_id") == "p2"
          and len(rejected) == 1 and rejected[0][0] == "p1" and rejected[0][1].startswith("[NON_AFFILIATE]")
          and res.get("fields", {}).get("link") == UGREEN,
          f"ok={res.get('ok')} row={res.get('row', {}).get('page_id')} rej={rejected[:1]}")
    check("AP checkout: NON_AFFILIATE 사유 표준 코드 분류·재입고 허용",
          CAB._reject_code(rejected[0][1]) == "NON_AFFILIATE"
          and CAB.restockable_reject({"status": CAB.STATUS_REJECTED, "reject_reason": rejected[0][1]}) is True)
    check("AP checkout: 성공한 UGREEN 은 캐시에 저장 → 업로드 직전 resolve 는 API 추가 호출 0",
          (L.cache_get(UGREEN) or {}).get("affiliate_url") == S_CLICK)

    # 일시 오류 → 탈락 아님 · 대기 보류(deferred stage affiliate)
    reset_state()

    def _timeout_urlopen(req, timeout=30):
        raise TimeoutError("timed out")

    rejected2, deferred2 = [], []
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api",
                 ALIEXPRESS_APP_KEY="k", ALIEXPRESS_APP_SECRET="s", LAB_UPLOAD_MODE="live"), \
         patch("urllib.request.urlopen", _timeout_urlopen), \
         patch.object(CAB, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(CAB, "pick_ready", _pick([_row("p3", "UGREEN Uno", "https://ko.aliexpress.com/item/1005013807975609.html")])), \
         patch.object(CAB, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(CAB, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
         patch.object(CAB, "mark_rejected", lambda pid, reason="": rejected2.append((pid, reason))), \
         patch.object(CAB, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: deferred2.extend(dfr or [])):
        res_t = CAB.checkout("commafinds", today)
    check("AP checkout: 알리 API timeout → 탈락 0 · 대기 보류(deferred stage affiliate) · transient",
          res_t.get("ok") is False and res_t.get("reason") == "transient" and rejected2 == []
          and len(deferred2) == 1 and deferred2[0].get("stage") == "affiliate",
          f"{res_t.get('ok')}/{res_t.get('reason')} rej={rejected2} dfr={deferred2[:1]}")


# ------------------------------------------------------------------ 10) 업로드·고정댓글 가드
def _aff_row(link, mode="browser", channel="comma"):
    return {"id": "r1", "channel": channel, "title": "테스트 상품", "upload_video_id": "vid1",
            "slot_key": "", "run_date": "2026-12-24",
            "meta": {"link": link, "images": [], "cabinet": {"page_id": "pid-1", "channel": channel,
                                                            "title": "테스트 상품", "price": 19900,
                                                            "detail": {"commerce_mode": "affiliate"}}}}


def test_upload_guard():
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser", LAB_UPLOAD_MODE="live"):
        g_raw = U.affiliate_link_guard(_aff_row(CP_ITEM))
        g_aff = U.affiliate_link_guard(_aff_row(S_CLICK))
        g_legacy = U.affiliate_link_guard({"channel": "comma", "meta": {"link": CP_ITEM}})
        g_empty = U.affiliate_link_guard(_aff_row(""))
    with env_ctx(COMMERCE_MODE="affiliate", LAB_UPLOAD_MODE="live"):
        g_off = U.affiliate_link_guard(_aff_row(CP_ITEM))
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser"):
        g_dry_pin = U.affiliate_link_guard(_aff_row(CP_ITEM))
        g_dry_up = U.affiliate_link_guard(_aff_row(CP_ITEM), upload_validation=True)
    ok = (bool(g_raw) and "원본 비제휴 URL 게시 금지" in g_raw and g_aff == "" and g_legacy == ""
          and bool(g_empty) and g_off == ""
          and bool(g_dry_pin) and "원본 비제휴 URL 게시 금지" in g_dry_pin and g_dry_up == "")
    check("affiliate_link_guard: live 원본 링크 차단·제휴 링크 통과·기존 행/off 무영향 · dry 는 고정댓글 경로 차단·upload 검증만 통과",
          ok, f"{g_raw[:40]} | {g_aff} | {g_off} | {g_dry_pin[:24]} | {g_dry_up}")

    # upload_review — live: 업로드 게이트 통과 뒤 가드에서 skip / dry-run: 발급 없이 원본 URL 로 검증만
    import mw_youtube as Y
    orig_pre = Y.upload_precheck
    try:
        Y.upload_precheck = lambda db, rid: {"ok": True}
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser", LAB_UPLOAD_MODE="live"):
            res = U.upload_review(FakeDB(), _aff_row(CP_ITEM))
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser"):
            res_dry = U.upload_review(FakeDB(), _aff_row(CP_ITEM))
            res2 = U.upload_review(FakeDB(), _aff_row(S_CLICK, channel="commafinds"))
    finally:
        Y.upload_precheck = orig_pre
    desc_dry = str((res_dry.get("payload") or {}).get("snippet", {}).get("description") or "")
    ok2 = (res.get("ok") is False and res.get("skip") is True and "원본 비제휴 URL 게시 금지" in str(res.get("reason"))
           and res_dry.get("ok") is True and res_dry.get("mode") == "dry_run"
           and desc_dry.splitlines()[0] == U.affiliate_disclosure(CP_ITEM) and CP_ITEM in desc_dry
           and res2.get("skip") is None and res2.get("ok") is True)
    check("upload_review(live): 원본 링크 캐비넷 행은 skip=True 안전 중단 · dry-run: 발급 없이 원본 URL 로 검증만", ok2,
          f"raw={res.get('ok')}/{res.get('skip')} dry={res_dry.get('ok')}/{res_dry.get('mode')} aff={res2.get('ok')}")

    # post_due_pinned_comments — 고정댓글 가드(live)
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = _aff_row(CP_ITEM)
    row["meta"] = dict(row["meta"], pinned_pending=True, comment_id="", publish_at_utc=past)

    class _FakeDB:
        def __init__(self, rows):
            self.rows, self.sqls = rows, []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.rows}]
            return []

    import mw_youtube_oauth as O
    orig = (O.account_for_channel, O.get_access_token, O.insert_comment)
    called = []
    O.account_for_channel = lambda ch: "acc"
    O.get_access_token = lambda acc, channel="": "tok"
    O.insert_comment = lambda tok, vid, text: (called.append(text) or "cmt-1")
    try:
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser", LAB_UPLOAD_MODE="live"):
            db = _FakeDB([row])
            n = U.post_due_pinned_comments(db)
    finally:
        O.account_for_channel, O.get_access_token, O.insert_comment = orig
    ok3 = (n == 0 and called == [] and any("pinned_status" in s and "blocked" in s for s in db.sqls))
    check("post_due_pinned_comments: 제휴 링크 아니면 고정댓글도 달지 않고 blocked 기록", ok3,
          f"n={n} called={len(called)}")

    # post_due_pinned_comments — dry 환경에서도 원본 링크는 모드와 무관하게 blocked (v1.2: 가드 완화는 upload 검증에만)
    row_d = _aff_row(CP_ITEM)
    row_d["meta"] = dict(row_d["meta"], pinned_pending=True, comment_id="", publish_at_utc=past)
    called_d = []
    O.account_for_channel = lambda ch: "acc"
    O.get_access_token = lambda acc, channel="": "tok"
    O.insert_comment = lambda tok, vid, text: (called_d.append(text) or "cmt-d")
    try:
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser"):
            db_d = _FakeDB([row_d])
            n_d = U.post_due_pinned_comments(db_d)
    finally:
        O.account_for_channel, O.get_access_token, O.insert_comment = orig
    ok4 = (n_d == 0 and called_d == [] and any("pinned_status" in s and "blocked" in s for s in db_d.sqls))
    check("post_due_pinned_comments(dry): 원본 링크는 모드와 무관하게 blocked — insert 0", ok4,
          f"n={n_d} called={len(called_d)}")


# ------------------------------------------------------------------ 11) 업로드 skipped 처리(mw_a1_followup · 발급 시점 이동 훅)
def test_followup_skip():
    class _DB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": [{"id": "3f4690ef-0a82-4196-ba7f-833ac58321b7", "channel": "comma",
                                   "channel_name": "쉼표의자리", "title": "테스트 상품", "file_path": "",
                                   "file_hash": "", "slot_key": "", "run_date": "2026-12-24",
                                   "meta": {"link": CP_ITEM}}]}]
            if "returning id::text as id" in sql:
                return [{"id": "3f4690ef-0a82-4196-ba7f-833ac58321b7"}]
            if "insert into public.messages" in sql:
                return [{"id": "msg-1"}]
            return []

    db = _DB()
    orig_up, orig_ens = U.upload_review, U.ensure_affiliate_link
    U.upload_review = lambda db_, row: {"ok": False, "skip": True, "reason": "제휴 링크 발급 미확인 — 원본 비제휴 URL 게시 금지(안전 중단)"}
    U.ensure_affiliate_link = lambda db_, row: None
    try:
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser"):
            n = F._run_approved(db)
    finally:
        U.upload_review, U.ensure_affiliate_link = orig_up, orig_ens
    sql_skip = [s for s in db.sqls if "upload_status = 'skipped'" in s]
    msgs = [s for s in db.sqls if "insert into public.messages" in s]
    ok = n == 1 and len(sql_skip) == 1 and "upload_skipped" in sql_skip[0] and len(msgs) == 1 \
        and "업로드 안전 중단" in msgs[0]
    check("_run_approved: skip 결과 → upload_status='skipped' 기록 + 알림 1회(루다 명의)", ok,
          f"n={n} skip_sql={len(sql_skip)} msgs={len(msgs)}")
    check("mw_a1_followup 소스에 skipped 분기 존재", "res.get(\"skip\")" in inspect.getsource(F._run_approved))

    # 2026-12-24 AL(발급 시점 이동): ensure_affiliate_link 실패(skip) → upload_review 는 부르지 않고 같은 skipped 가드로 중단
    reset_state()
    db2 = _DB()
    called = []
    U.upload_review = lambda db_, row: (called.append(1) or {"ok": True})
    U.ensure_affiliate_link = lambda db_, row: {"ok": False, "skip": True,
        "reason": "제휴 링크 발급 실패 — needs_login · 원본 비제휴 URL 게시 금지(안전 중단)"}
    try:
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api"):
            n2 = F._run_approved(db2)
    finally:
        U.upload_review, U.ensure_affiliate_link = orig_up, orig_ens
    sql_skip2 = [s for s in db2.sqls if "upload_status = 'skipped'" in s]
    msgs2 = [s for s in db2.sqls if "insert into public.messages" in s]
    ok2 = (n2 == 1 and len(sql_skip2) == 1 and "upload_skipped" in sql_skip2[0] and len(msgs2) == 1
           and "제휴 링크 발급 실패" in msgs2[0] and called == [])
    check("_run_approved: 업로드 직전 발급(ensure_affiliate_link) 실패 → upload_review 호출 0 · 같은 skipped 기록 + 알림",
          ok2, f"n={n2} skip_sql={len(sql_skip2)} msgs={len(msgs2)} called={len(called)}")
    check("_run_approved 소스에 ensure_affiliate_link 훅 존재", "ensure_affiliate_link(" in inspect.getsource(F._run_approved))


def test_notify_once_atomic():
    reset_state()
    db = FakeDB()
    with env_ctx():
        r1 = L.notify_once(db, "same-day-key", "msg", today="2026-12-24")
        r2 = L.notify_once(db, "same-day-key", "msg", today="2026-12-24")
        r3 = L.notify_once(db, "same-day-key", "msg", today="2026-12-25")
        r_nodb = L.notify_once(None, "no-db-key", "msg", today="2026-12-24")
        r_nodb2 = L.notify_once(FakeDB(), "no-db-key", "msg", today="2026-12-24")
    msgs = [s for s in db.sqls if "insert into public.messages" in s]
    st = L._state_keys(L._load_state())
    ok = (r1 is True and r2 is False and r3 is True and len(msgs) == 2
          and r_nodb is False and r_nodb2 is True and st["alerts"].get("no-db-key") == "2026-12-24")
    check("notify_once: 하루 1회 선점(같은 날 2번째는 안 보냄)·다음 날 재허용·DB 없으면 선점 되돌림", ok,
          f"{r1}/{r2}/{r3} msgs={len(msgs)} nodb={r_nodb}/{r_nodb2}")


def test_state_corrupt_and_cross_process():
    """v1.3(뮤즈 TASK-123): 깨진 상태 파일 덮어쓰기 방지 · 프로세스 간 파일 잠금(동시 쓰기 보존)."""
    reset_state()
    L.STATE_PATH.write_text("{broken json", encoding="utf-8")
    out = L.cache_put(ALI_ITEM, S_CLICK, platform="aliexpress", method="browser")
    kept = L.STATE_PATH.read_text(encoding="utf-8")
    bak = L.STATE_PATH.with_name(L.STATE_PATH.name + ".corrupt")
    ok1 = (out is None and kept == "{broken json" and bak.exists()
           and bak.read_text(encoding="utf-8") == "{broken json")
    check("상태 파일이 깨지면 .corrupt 백업만 남기고 덮어쓰지 않는다(캐시·대기열 보존)", ok1,
          f"out={out} kept={kept[:20]!r} bak={bak.exists()}")
    try:
        bak.unlink()
    except FileNotFoundError:
        pass

    reset_state()
    env = dict(os.environ)
    env["AFFILIATE_LINK_STATE_PATH"] = str(L.STATE_PATH)
    head = "import sys; sys.path.insert(0, %r)\nimport mw_affiliate_link as L\n" % str(HERE)
    codes = [
        head + "print(L.manual_register('https://www.coupang.com/vp/products/111222333?itemId=222', 'https://link.coupang.com/a/p111').get('ok'))\n",
        head + "print(L.queue_manual('https://ko.aliexpress.com/item/1005009999999999.html', channel='commafinds', reason='t'))\n",
        head + "print(L.queue_manual('https://ko.aliexpress.com/item/1005008888888888.html', channel='commafinds', reason='t'))\n",
    ]
    procs = [subprocess.Popen([sys.executable, "-c", c], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for c in codes]
    outs = [p.communicate(timeout=90)[0].strip() for p in procs]
    st = L._state_keys(L._load_state())
    key_cp = L.link_key("https://www.coupang.com/vp/products/111222333?itemId=222")
    qkeys = [L.link_key(q.get("url", "")) for q in st["manual_queue"]]
    ok2 = (st["links"].get(key_cp, {}).get("affiliate_url") == "https://link.coupang.com/a/p111"
           and "aliexpress:item:1005009999999999" in qkeys and "aliexpress:item:1005008888888888" in qkeys
           and len(st["manual_queue"]) == 2)
    check("프로세스 3개 동시 쓰기(manual_register 1 + queue_manual 2) → 기록 모두 보존(파일 잠금)", ok2,
          f"qkeys={qkeys} outs={outs}")


def test_module_load_failure_guard():
    """스위치 ON 인데 mw_affiliate_link 로드 실패 → 알리 행은 업로드 가드·ensure 가 원본 링크 통과를 막는다.
    2026-12-24 AL(발급 시점 이동): checkout 은 발급을 하지 않으므로 모듈이 없어도 원본 URL 그대로 출고한다."""
    today = "2026-12-24"

    def _row(pid, title, link):
        return {"page_id": pid, "channel": "commafinds", "channel_label": "직구(쉼표 직구템)", "title": title,
                "summary": "설명", "demand": "근거", "link": link, "price": 10000, "cost": 10000,
                "margin_rate": 7.0, "shipping_raw": "무료배송 · 원산지 중국", "detail_raw": "핵심 스펙\n- 스펙1",
                "hook": "훅", "valid_until": "2026-12-31"}

    DL_OK = {"ok": True, "paths": ["/tmp/a.jpg", "/tmp/b.jpg"], "rel": [], "failed": [],
             "network_failed": [], "transient": False, "reason": ""}

    def _pick(cands):
        def fp(channel, today=None, dups=None, exclude_ids=None):
            ex = exclude_ids or set()
            for r in cands:
                if r["page_id"] not in ex:
                    return r
            return None
        return fp

    def _run(cands, mode):
        env = {"COMMERCE_MODE": "affiliate"}
        if mode is not None:
            env["AFFILIATE_LINK_MODE"] = mode
        with env_ctx(**env), patch.dict(sys.modules, {"mw_affiliate_link": None}), \
             patch.object(CAB, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
             patch.object(CAB, "pick_ready", _pick(cands)), \
             patch.object(CAB, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
             patch.object(CAB, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
             patch.object(CAB, "mark_rejected", lambda pid, reason="": None), \
             patch.object(CAB, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: None):
            return CAB.checkout("commafinds", today)

    res_on = _run([_row("p1", "알리 상품", ALI_ITEM)], "api")
    res_off = _run([_row("p1", "알리 상품", ALI_ITEM)], None)
    ok0 = (res_on["ok"] is True and res_on["fields"]["link"] == ALI_ITEM
           and res_off["ok"] is True and res_off["fields"]["link"] == ALI_ITEM)
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"), \
         patch.dict(sys.modules, {"mw_affiliate_link": None}):
        g_ali = U.affiliate_link_guard(_aff_row(ALI_ITEM))
        g_cp = U.affiliate_link_guard(_aff_row(CP_ITEM))
        e_ali = U.ensure_affiliate_link(FakeDB(), _aff_row(ALI_ITEM))
        e_cp = U.ensure_affiliate_link(FakeDB(), _aff_row(CP_ITEM))
    with env_ctx(COMMERCE_MODE="affiliate", LAB_UPLOAD_MODE="live"), patch.dict(sys.modules, {"mw_affiliate_link": None}):
        g_off = U.affiliate_link_guard(_aff_row(ALI_ITEM))
        e_off = U.ensure_affiliate_link(FakeDB(), _aff_row(ALI_ITEM))
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api"), patch.dict(sys.modules, {"mw_affiliate_link": None}):
        g_dry = U.affiliate_link_guard(_aff_row(ALI_ITEM))
        g_dry_up = U.affiliate_link_guard(_aff_row(ALI_ITEM), upload_validation=True)
        e_dry = U.ensure_affiliate_link(FakeDB(), _aff_row(ALI_ITEM))
    ok1 = (bool(g_ali) and "모듈 로드 실패" in g_ali and g_cp == ""
           and isinstance(e_ali, dict) and e_ali.get("skip") is True and "모듈 로드 실패" in str(e_ali.get("reason"))
           and e_cp is None)
    ok2 = g_off == "" and e_off is None
    ok3 = g_dry_up == "" and bool(g_dry) and "모듈 로드 실패" in g_dry and e_dry is None
    check("모듈 로드 실패: checkout 은 원본 URL 그대로 출고(호출 0) · 알리 행은 가드·ensure 가 차단 · 쿠팡(off) 행 무영향",
          ok0 and ok1, f"res={res_on.get('ok')}/{res_on.get('fields', {}).get('link')} g_ali={str(g_ali)[:24]} e_cp={e_cp}")
    check("모듈 로드 실패 + 스위치 off → 가드·ensure 모두 현행 통과", ok2, f"g_off={g_off!r} e_off={e_off}")
    check("모듈 로드 실패 + dry-run: ensure 무동작 · upload 검증 가드 통과 · 고정댓글 가드는 차단", ok3,
          f"g_dry={str(g_dry)[:24]} g_dry_up={g_dry_up!r} e_dry={e_dry}")


def test_ensure_affiliate_link():
    """2026-12-24 AL(발급 시점 이동): 업로드 직전(live) 발급 — 알리만 api 일 때 알리 행만 발급하고 쿠팡 행은 현행 유지."""
    reset_state()
    calls = []

    def fake_resolve(url, channel="", db=None, **kw):
        calls.append(url)
        return {"ok": True, "affiliate_url": S_CLICK, "platform": "aliexpress", "method": "api",
                "reason": "", "attempts": 1, "skipped": False, "queued": 0}

    db = FakeDB()
    row = _aff_row(ALI_ITEM)
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", fake_resolve):
            e1 = U.ensure_affiliate_link(db, row)
        g1 = U.affiliate_link_guard(row)
        desc = U.build_upload_payload(row)["snippet"]["description"]
        pin = U.build_pinned_comment(row)
    upd = [s for s in db.sqls if "update public.mp4_reviews" in s and S_CLICK in s]
    ok1 = (e1 is None and calls == [ALI_ITEM] and row["meta"]["link"] == S_CLICK
           and len(upd) == 1 and "affiliate_issue" in upd[0]
           and g1 == "" and desc.splitlines()[0] == U.affiliate_disclosure(S_CLICK)
           and S_CLICK in desc and S_CLICK in pin)
    check("ensure(알리 api·알리 행·live): 업로드 직전 발급 → meta.link 저장 + DB UPDATE + 설명란 첫 줄 고지·링크·고정댓글 링크",
          ok1, f"e={e1} link={row['meta'].get('link')} upd={len(upd)} g={g1[:30]}")

    # 알리만 api — 쿠팡(국내) 행: 발급 시도 없이 현행 유지(원본 URL 통과) — 알리 ON 이 쿠팡을 보류시키지 않는다
    reset_state()
    db2 = FakeDB()
    row2 = _aff_row(CP_ITEM)
    cp_calls = []

    def cp_resolve(*a, **k):
        cp_calls.append(1)
        return {"ok": True, "affiliate_url": CP_SHORT, "method": "api", "platform": "coupang"}

    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", cp_resolve):
            e2 = U.ensure_affiliate_link(db2, row2)
        g2 = U.affiliate_link_guard(row2)
    ok2 = (e2 is None and row2["meta"]["link"] == CP_ITEM and g2 == "" and cp_calls == []
           and not any("update public.mp4_reviews" in s for s in db2.sqls))
    check("몰별 스위치 분리(알리 api·쿠팡 off): 쿠팡 행은 발급 호출 0·원본 URL 통과 — 알리 ON 에 보류되지 않는다",
          ok2, f"e={e2} link={row2['meta'].get('link')} g={g2[:30]} calls={len(cp_calls)}")

    # 발급 실패 → {"ok": False, "skip": True, "reason": ...} (원본 URL 게시 금지) / DB UPDATE 없음
    db3 = FakeDB()
    row3 = _aff_row(ALI_ITEM)

    def fail_resolve(url, channel="", db=None, **kw):
        return {"ok": False, "affiliate_url": "", "platform": "aliexpress", "method": "",
                "reason": "needs_login", "attempts": 1, "skipped": False, "queued": 0}

    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", fail_resolve):
            e3 = U.ensure_affiliate_link(db3, row3)
    ok3 = (isinstance(e3, dict) and e3.get("ok") is False and e3.get("skip") is True
           and "needs_login" in str(e3.get("reason")) and "원본 비제휴 URL 게시 금지" in str(e3.get("reason"))
           and row3["meta"]["link"] == ALI_ITEM
           and not any("update public.mp4_reviews" in s for s in db3.sqls))
    check("ensure 발급 실패: skip=True + 사유(원본 비제휴 URL 게시 금지) · meta.link 미변경·DB UPDATE 0",
          ok3, f"e={str(e3)[:80]}")

    # 이미 제휴 링크·스위치 off → 발급 호출 0(현행 유지)
    reset_state()
    called = []

    def spy_resolve(*a, **k):
        called.append(1)
        return {"ok": True, "affiliate_url": S_CLICK, "method": "api", "platform": "aliexpress"}

    row4 = _aff_row(S_CLICK)
    row5 = _aff_row(ALI_ITEM)
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", spy_resolve):
            e4 = U.ensure_affiliate_link(FakeDB(), row4)
    with env_ctx(COMMERCE_MODE="affiliate", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", spy_resolve):
            e5 = U.ensure_affiliate_link(FakeDB(), row5)
    ok4 = e4 is None and e5 is None and row5["meta"]["link"] == ALI_ITEM and called == []
    check("ensure: 이미 제휴 링크·스위치 off 는 발급 호출 없이 통과(현행 유지)", ok4,
          f"e4={e4} e5={e5} called={len(called)} link5={row5['meta'].get('link')}")

    # dry-run(기본) — live 가 아니면 발급 호출 0 · DB UPDATE 0 · 가드 요구 0(skip 0) · 원본 URL 그대로
    reset_state()
    db6 = FakeDB()
    row6 = _aff_row(ALI_ITEM)
    dry_calls = []

    def dry_resolve(*a, **k):
        dry_calls.append(1)
        return {"ok": True, "affiliate_url": S_CLICK, "method": "api", "platform": "aliexpress"}

    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api"):
        with patch.object(L, "resolve", dry_resolve):
            e6 = U.ensure_affiliate_link(db6, row6)
        g6_up = U.affiliate_link_guard(row6, upload_validation=True)
        g6_pin = U.affiliate_link_guard(row6)
    ok6 = (e6 is None and g6_up == "" and bool(g6_pin) and dry_calls == []
           and row6["meta"]["link"] == ALI_ITEM
           and not any("update public.mp4_reviews" in s for s in db6.sqls))
    check("ensure(dry-run): 발급 호출 0·DB UPDATE 0 · upload 검증 가드만 통과 · 고정댓글 가드는 차단", ok6,
          f"e={e6} g_up={g6_up!r} g_pin={g6_pin[:20]} calls={len(dry_calls)}")

    # DB UPDATE 실패 → 예외 전파 없이 같은 skip 경로 반환 · row["meta"] 미변경
    class _BoomDB(FakeDB):
        def q(self, sql):
            self.sqls.append(sql)
            if "update public.mp4_reviews" in sql:
                raise RuntimeError("db down")
            return []

    db7 = _BoomDB()
    row7 = _aff_row(ALI_ITEM)
    with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_ALIEXPRESS_MODE="api", LAB_UPLOAD_MODE="live"):
        with patch.object(L, "resolve", fake_resolve):
            e7 = U.ensure_affiliate_link(db7, row7)
    ok7 = (isinstance(e7, dict) and e7.get("ok") is False and e7.get("skip") is True
           and "제휴 링크 저장 실패" in str(e7.get("reason"))
           and row7["meta"]["link"] == ALI_ITEM and row7["meta"].get("affiliate_issue") is None)
    check("ensure DB UPDATE 실패: 예외 없이 skip=True 반환 · row.meta.link 미변경", ok7, f"e={str(e7)[:90]}")


def main():
    tests = [
        test_switch,
        test_platform_and_link,
        test_link_key,
        test_resolve_basic,
        test_browser_ok_and_cache,
        test_browser_retry,
        test_browser_fatal_and_alert_once,
        test_browser_daily_cap,
        test_browser_interval_reservation,
        test_coupang_blocked_and_manual,
        test_api_sign_and_extract,
        test_api_mock_success,
        test_browser_module_guards,
        test_url_re_markdown,
        test_checkout_precheck_only,
        test_affiliate_precheck,
        test_checkout_precheck_flow,
        test_notify_once_atomic,
        test_state_corrupt_and_cross_process,
        test_module_load_failure_guard,
        test_ensure_affiliate_link,
        test_upload_guard,
        test_followup_skip,
    ]
    for t in tests:
        try:
            t()
        except Exception as error:  # noqa: BLE001
            check(t.__name__, False, f"{type(error).__name__}: {error}")
    if fails:
        print(f"FAIL ({len(fails)}건, 통과 {passed}/{total})")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")
    sys.exit(0)


if __name__ == "__main__":
    main()
