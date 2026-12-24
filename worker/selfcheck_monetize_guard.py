# -*- coding: utf-8 -*-
"""selfcheck_monetize_guard.py — 수익화 링크 가드(국내=쿠팡 · 직구=알리) + upload_status 'skipped' CHECK (2026-12-25 SHP) 자체 점검.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_cabinet as CAB  # noqa: E402
import mw_upload as U  # noqa: E402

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


class env_ctx:
    def __init__(self, **kw):
        self.new = kw
        self.old = {}
        self.clear = kw.pop("_clear", None)

    def __enter__(self):
        for k, v in self.new.items():
            self.old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        return self

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


CP_ITEM = "https://www.coupang.com/vp/products/9682171979?itemId=23756832465&vendorItemId=90781295338"
CP_SHORT = "https://link.coupang.com/a/jKNkwcK1me"
ALI_ITEM = "https://ko.aliexpress.com/item/1005004825418447.html"
S_CLICK = "https://s.click.aliexpress.com/e/_c4oQpsZj"
NAVER = "https://brand.naver.com/crnk/products/13377514062"


def _aff_row(link, channel="comma"):
    return {"id": "r1", "channel": channel, "title": "테스트 상품", "upload_video_id": "vid1",
            "slot_key": "", "run_date": "2026-12-25",
            "meta": {"link": link, "images": [], "cabinet": {"page_id": "pid-1", "channel": channel,
                                                              "title": "테스트 상품", "price": 19900,
                                                              "detail": {"commerce_mode": "affiliate"}}}}


def test_reason():
    r = U.monetizable_link_reason
    ok = (r("comma", CP_ITEM) == "" and r("comma", CP_SHORT) == ""
          and "수익화 링크 아님" in r("comma", NAVER) and "쿠팡" in r("comma", NAVER)
          and "수익화 링크 아님" in r("comma", ALI_ITEM) and "수익화 링크 아님" in r("comma", S_CLICK)
          and r("commafinds", ALI_ITEM) == "" and r("commafinds", S_CLICK) == ""
          and "수익화 링크 아님" in r("commafinds", CP_ITEM) and "수익화 링크 아님" in r("commafinds", NAVER)
          and "수익화 링크 없음" in r("comma", "") and "수익화 링크 없음" in r("commafinds", "")
          and r("vector", NAVER) == "" and r("", NAVER) == ""
          and "수익화 링크 아님" in r("comma", "https://coupang.com.evil.test/x")
          and "수익화 링크 아님" in r("comma", "https://notcoupang.com/x")
          and "수익화 링크 아님" in r("commafinds", "https://aliexpress.com.evil.test/item/1.html"))
    check("monetizable_link_reason: 국내=쿠팡(coupang.com·link.coupang.com) · 직구=알리(aliexpress.com·s.click)만 통과, 네이버·타몰·가짜 도메인 차단",
          ok, f"{r('comma', NAVER)[:40]} | {r('commafinds', CP_ITEM)[:40]}")


def test_active():
    with env_ctx(COMMERCE_MODE="affiliate"):
        a1, a2 = U.monetize_guard_active("comma"), U.monetize_guard_active("commafinds")
    with env_ctx(COMMERCE_MODE="resale"):
        b1, b2 = U.monetize_guard_active("comma"), U.monetize_guard_active("commafinds")
    with env_ctx(COMMERCE_MODE=None):
        c1 = U.monetize_guard_active("comma")
    check("monetize_guard_active: 직구는 항상 · 국내(comma)는 제휴 모드(COMMERCE_MODE=affiliate)일 때만 · 그 밖 채널은 False",
          a1 is True and a2 is True and b1 is False and b2 is True and c1 is False and U.monetize_guard_active("vector") is False)


def test_guard_row():
    with env_ctx(COMMERCE_MODE="affiliate"):
        g_ok = U.monetizable_link_guard(_aff_row(CP_SHORT))
        g_naver = U.monetizable_link_guard(_aff_row(NAVER))
        g_raw_cp = U.monetizable_link_guard(_aff_row(CP_ITEM))
        g_legacy = U.monetizable_link_guard({"channel": "comma", "meta": {"link": NAVER}})   # 캐비넷 아님(기존 행) → 무영향
    with env_ctx(COMMERCE_MODE="affiliate"):
        g_cf_ok = U.monetizable_link_guard(_aff_row(S_CLICK, "commafinds"))
        g_cf_bad = U.monetizable_link_guard(_aff_row(CP_SHORT, "commafinds"))
    check("monetizable_link_guard: 캐비넷 제휴 행만 — 국내 쿠팡 통과·네이버 차단, 직구 알리 통과·쿠팡 차단, 캐비넷 아닌 기존 행 무영향",
          g_ok == "" and "수익화 링크 아님" in g_naver and g_raw_cp == "" and g_legacy == ""
          and g_cf_ok == "" and "수익화 링크 아님" in g_cf_bad,
          f"ok={g_ok!r} naver={g_naver[:30]} legacy={g_legacy!r}")


def test_upload_review_skip():
    import mw_youtube as Y
    orig_pre = Y.upload_precheck
    Y.upload_precheck = lambda db, rid: {"ok": True}
    try:
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser", LAB_UPLOAD_MODE="live"):
            res_naver = U.upload_review(object(), _aff_row(NAVER))
            res_cp = U.upload_review(object(), _aff_row(CP_ITEM))
        with env_ctx(COMMERCE_MODE="affiliate", AFFILIATE_LINK_MODE="browser"):
            res_cf_naver = U.upload_review(object(), _aff_row(NAVER, "commafinds"))
    finally:
        Y.upload_precheck = orig_pre
    ok = (res_naver.get("ok") is False and res_naver.get("skip") is True and "수익화 링크 아님" in str(res_naver.get("reason"))
          and res_cp.get("ok") is False and res_cp.get("skip") is True and "원본 비제휴 URL 게시 금지" in str(res_cp.get("reason"))
          and res_cf_naver.get("ok") is False and res_cf_naver.get("skip") is True
          and "수익화 링크 아님" in str(res_cf_naver.get("reason")))
    check("upload_review: 비제휴 네이버 링크(국내·직구)는 skip=True '수익화 링크 아님' · 쿠팡 원본 링크는 기존 제휴 가드가 차단",
          ok, f"naver={res_naver.get('skip')}/{str(res_naver.get('reason'))[:30]} cp={res_cp.get('skip')}")


def test_checkout_guard():
    """직구(commafinds) 후보 1(네이버 링크) 탈락 → 후보 2(알리 링크) 정상 출고."""
    today = "2026-12-25"

    def _row(pid, title, link):
        return {"page_id": pid, "channel": "commafinds", "channel_label": "직구(쉼표 직구템)", "title": title,
                "summary": "설명", "demand": "근거", "link": link, "price": 10000, "cost": 10000,
                "margin_rate": 7.0, "shipping_raw": "무료배송 · 원산지 중국", "detail_raw": "핵심 스펙",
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

    rejected = []

    def mark_rej(pid, reason=""):
        rejected.append((pid, reason))

    with env_ctx(COMMERCE_MODE="affiliate"), \
         patch.object(CAB, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(CAB, "pick_ready", _pick([_row("p1", "네이버 상품", NAVER), _row("p2", "알리 상품", ALI_ITEM)])), \
         patch.object(CAB, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(CAB, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
         patch.object(CAB, "mark_rejected", mark_rej), \
         patch.object(CAB, "_notify_restock", lambda *a, **k: {}):
        res = CAB.checkout("commafinds", today)
    ok = (res.get("ok") is True and res.get("row", {}).get("page_id") == "p2"
          and len(rejected) == 1 and rejected[0][0] == "p1" and "수익화 링크 아님" in rejected[0][1])
    check("checkout: 수익화 링크 아닌 후보(네이버)는 탈락 사유를 남기고 다음 후보(알리)로 출고", ok,
          f"ok={res.get('ok')} row={res.get('row', {}).get('page_id')} rej={rejected[0][1][:40] if rejected else ''}")
    src = inspect.getsource(CAB.checkout)
    check("checkout 소스: mw_upload.monetizable_link_reason 가드 호출 · 탈락 사유 접두어 '수익화 링크 아님' 재입고 허용",
          "monetizable_link_reason" in src and "monetize_guard_active" in src
          and "수익화 링크 아님" in CAB.RESTOCKABLE_REJECT_PREFIXES and "수익화 링크 없음" in CAB.RESTOCKABLE_REJECT_PREFIXES)


def test_skipped_sql():
    p = ROOT / "sql" / "2026-12-25_0700_mp4_upload_status_skipped.sql"
    sql = p.read_text(encoding="utf-8") if p.is_file() else ""
    ok = (p.is_file() and "drop constraint if exists mp4_reviews_upload_status_check" in sql
          and "add constraint mp4_reviews_upload_status_check" in sql
          and "'skipped'" in sql and "'dry_run'" in sql and "'uploaded'" in sql and "'failed'" in sql
          and "comment on column public.mp4_reviews.upload_status" in sql and "확인(읽기)" in sql and "되돌리기" in sql)
    check("SQL 카드(별도): mp4_reviews_upload_status_check 에 'skipped' 추가 · 멱등 drop/add · 되돌리기·확인 SQL", ok)

    # v1.1(뮤즈 TASK-189 필수 보완 2) — 원산지: detail 이 '상단 미' 여도 product_info 에 실제 값이 있으면 그걸 쓴다
    prow = {"meta": {"cabinet": {"detail": {"origin": "상단 미", "product_info": {"origin": "중국"}}}}}
    prow2 = {"meta": {"cabinet": {"detail": {"origin": "중국", "product_info": {"origin": ""}}}}}
    prow3 = {"meta": {"cabinet": {"detail": {"origin": "상단 미", "product_info": {"origin": "확인 필요"}}}}}
    check("product_origin: detail '상단 미' → product_info '중국' 폴백 · '중국' 우선 · 모두 미확인이면 ''",
          U.product_origin(prow) == "중국" and U.product_origin(prow2) == "중국" and U.product_origin(prow3) == "")


test_reason()
test_active()
test_guard_row()
test_upload_review_skip()
test_checkout_guard()
test_skipped_sql()

if fails:
    print("FAIL (%d건 / %d)" % (len(fails), total))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total}")
