# -*- coding: utf-8 -*-
"""selfcheck_flyer_tistory.py — 전단지 캐비넷 v1.1 2차 티스토리 자동 발행(mw_flyer_tistory) · SQL-2 · PI-1 자체 점검 (2026-12-30 SC-1).

DB·네트워크·Playwright 없음(무거운 의존은 주입 함수로 대체) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A compose_tistory — 제목 ≤100 · 첫 줄 대가성 고지 정본 A · ✔ body_facts · 카드 PNG URL · 기준일 · 제휴 링크 1개 · #ad · escape · 태그
  B run_tistory — 배정 0건 skipped · 스위치 OFF skipped(기본) · 세션 없음 skipped(게시 0) · 게이트 차단 skipped
                  · 자산 실패 partial · 게시 실패 partial · 중복/저널 skipped · 성공 = 비공개 저장(pending·visibility=private · posted 아님)
                  · sns_logs 실패 partial
  C 정적 — SQL-2 3슬롯 멱등(handler 3값 · 시각 · feed 08:15 > plan 유예 08:10) · HANDLERS 등록 · hub-partners.js ?p 착지
           · hub.html v=3 · 비공식 API 0 · 프로필 경로 · 스위치 상수
  D check_session — playwright 없음/실패에도 예외 없이 ok False 사유 반환
  E PI-1 동작 테스트(node) — 진행 중 / 종료 / 파라미터 없음 3케이스 (?p 판정은 hub-partners.json 로드 뒤 · 안내 HTML 은 정적)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import mw_flyer_gate as G  # noqa: E402
import mw_flyer_hub as HUB  # noqa: E402
import mw_flyer_publish as PUB  # noqa: E402
import mw_flyer_store as STORE  # noqa: E402
import mw_flyer_tistory as T  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


NOW = datetime(2026, 12, 31, 13, 0, tzinfo=T.KST)
BASE = str(HUB.PAGES_BASE).rstrip("/")
ITEM = {
    "id": "f1", "hub_slug": "partner-coupang-travel-ski-1", "partner": "coupang_travel",
    "platform": "coupang", "platform_label": "쿠팡트래블", "title": "휘닉스파크 블루캐니언 워터파크 대인권 특가",
    "body_facts": ["대인권 25,000원 (정가 40,000원)", "기간 2027.02.28까지 & 추가혜택"],
    "card_path": "hub-img/affiliate/partner-coupang-travel-ski-1-info-card.png",
    "tracking_url": "https://link.coupang.com/a/ski1", "as_of": "2026-12-30", "valid_until": "2027-02-28",
    "season_reason": "겨울 물놀이", "deliver_channel": "tistory", "assigned_on": "2026-12-31", "status": "draft",
    "raw": {},
}

# ====================================================================== A. compose_tistory
draft = T.compose_tistory(ITEM, today=NOW.date())
bh = draft["body_html"]
check("A1 제목 = item.title (≤100자 절단)",
      draft["title"] == ITEM["title"] and T.compose_tistory(dict(ITEM, title="가" * 150))["title"] == "가" * 100)
check("A2 body_html 첫 블록 = 대가성 고지 정본 A(굵게)",
      bh.startswith("<p><strong>이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.</strong></p>"))
check("A3 소개(title — season_reason) + ✔ body_facts 목록",
      "휘닉스파크 블루캐니언 워터파크 대인권 특가 — 겨울 물놀이" in bh
      and "<ul><li>✔ 대인권 25,000원 (정가 40,000원)</li><li>✔ 기간 2027.02.28까지 &amp; 추가혜택</li></ul>" in bh)
check("A4 카드 PNG 절대 URL(card_path 우선)",
      ('<p><img src="' + BASE + '/hub-img/affiliate/partner-coupang-travel-ski-1-info-card.png"') in bh)
draft2 = T.compose_tistory(dict(ITEM, card_path=""), today=NOW.date())
check("A5 card_path 빈값 → 기본 경로 · 기준일 안내 문구",
      ("<img src=\"" + BASE + "/hub-img/affiliate/partner-coupang-travel-ski-1-info-card.png\"") in draft2["body_html"]
      and "가격·재고는 2026.12.30 기준이니 결제 전에 확인하세요." in bh)
check("A6 제휴 링크 1개(anchor) + 마지막 #ad",
      bh.count("<a href=") == 1 and 'href="https://link.coupang.com/a/ski1"' in bh and bh.rstrip().endswith("<p>#ad</p>"))
esc_title = "<특가> & 스키"
check("A7 html escape — 제목·사실의 < > & 이스케이프",
      T.compose_tistory(dict(ITEM, title=esc_title), today=NOW.date())["body_html"].count("&lt;특가&gt; &amp; 스키") >= 1
      and "<특가>" not in T.compose_tistory(dict(ITEM, title=esc_title), today=NOW.date())["body_html"])
check("A8 태그 = [platform_label, 특가, 제휴] 최대 5",
      draft["tags"] == ["쿠팡트래블", "특가", "제휴"] and len(T.compose_tistory(ITEM)["tags"]) <= 5)
check("A9 결정적 — 같은 입력 → 같은 결과 · 빈 item 도 예외 0",
      T.compose_tistory(ITEM, today=NOW.date()) == draft and isinstance(T.compose_tistory({}), dict))


# ====================================================================== B. run_tistory
class FakeDB:
    def __init__(self, rows=None, sns_id="11111111-1111-1111-1111-111111111111", armed_value=None, saved=None):
        self.rows = rows or []
        self.sns_id = sns_id
        self.armed_value = armed_value if armed_value is not None else {"v": 1, "on": True}
        self.saved = saved or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        low = sql.lower()
        if "from public.lab_settings" in low:
            return [{"rows": [{"value": self.armed_value}]}]
        if "from public.sns_logs where platform = 'tistory'" in low:
            return [{"rows": self.saved}]
        if "deliver_channel = 'tistory'" in low:
            return [{"rows": self.rows}]
        if "insert into public.sns_logs" in low:
            return [{"id": self.sns_id}] if self.sns_id else []
        if "from public.flyer_items where id =" in low:
            return [{"rows": [dict(ITEM)]}]
        if "update public.flyer_items" in low:
            return [{"id": ITEM["id"]}]
        return [{"rows": []}]


CALLS = []
STATE = {}


def fake_check_factory(ok):
    def _f(profile_dir=None):
        CALLS.append(("check_session",))
        return {"ok": ok, "url": ("https://commadealnote.tistory.com/manage/newpost/?type=post" if ok
                                   else "https://www.tistory.com/auth/login?redirectUrl=xxx"),
                "reason": "" if ok else "login_required"}
    return _f


def fake_publish(draft_, item_):
    CALLS.append(("publish", draft_.get("title")))
    return dict(STATE.get("publish_result") or {"ok": True, "url": "https://commadealnote.tistory.com/123", "reason": ""})


orig = {
    "today_items": T.today_items, "run_gate": G.run_gate, "save_gate": STORE.save_gate,
    "set_fields": STORE.set_fields, "get": STORE.get, "dup_facts": PUB._dup_facts,
    "ensure_assets": PUB.ensure_assets, "insert_sns": T._insert_sns_log,
    "armed": T.armed, "already_saved": T.already_saved, "journal_path": T._journal_path,
}
JTMP = tempfile.mkdtemp(prefix="cab2_journal_")
try:
    def _save_gate(db, fid, report, **kw):
        CALLS.append(("save_gate", bool(report.get("ok")), str(report.get("blocked_reason") or "")))
        return True

    def _set_fields(db, fid, fields, **kw):
        CALLS.append(("set_fields", dict(fields)))
        return True

    def _get(db, fid):
        return dict(ITEM)

    def _ensure_assets(db, item, repo_root, **kw):
        CALLS.append(("ensure_assets",))
        return dict(STATE.get("assets_result") or {"ok": True, "commit": "abc", "card_rel": "x", "media_rel": "y"})

    def _dup_facts(db, item, repo_root):
        return {"dedupe_30d": 0, "tracking_30d": 0, "hub_slug_exists": False, "title_overlap": False, "link_overlap": False}

    def _insert_sns(db, item, draft_, url):
        CALLS.append(("insert_sns_log", url))
        if STATE.get("sns_id_override", "default") != "default":
            return STATE.get("sns_id_override")
        return orig["insert_sns"](db, item, draft_, url)

    def _journal_path(fid):
        return Path(JTMP) / ("tistory-" + str(fid) + ".json")

    STORE.save_gate = _save_gate
    STORE.set_fields = _set_fields
    STORE.get = _get
    PUB._dup_facts = _dup_facts
    PUB.ensure_assets = _ensure_assets
    T._insert_sns_log = _insert_sns
    T._journal_path = _journal_path

    # B1 — 오늘 tistory 배정 0건 → skipped · 스위치/세션 확인 0회
    CALLS.clear(); STATE.clear()
    T.today_items = lambda db, today: []
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B1 배정 0건 → skipped · 세션 확인/게시 0회", res["status"] == "skipped" and "0건" in res["note"] and CALLS == [])

    # B2 — 스위치 없음(기본 OFF) → skipped · 세션/게시 0회 (미검증 셀렉터 자동 무장 방지)
    CALLS.clear(); STATE.clear()
    T.today_items = lambda db, today: [dict(ITEM)]
    res = T.run_tistory(FakeDB([], armed_value={}), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B2 스위치 flyer.tistory_auto 없음(기본 OFF) → skipped · 세션·게이트·게시 0회",
          res["status"] == "skipped" and "flyer.tistory_auto" in res["note"] and CALLS == [] and res["evidence"]["armed"] is False)
    res2 = T.run_tistory(FakeDB([], armed_value={"v": 1, "on": False}), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B2b 스위치 on=false → skipped", res2["status"] == "skipped" and CALLS == [])

    # B3 — 세션 없음 → skipped · 게이트/게시/기록 0회 (fail-closed)
    CALLS.clear(); STATE.clear()
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(False), publish_func=fake_publish)
    check("B3 로그인 세션 없음 → skipped · 게이트·게시·기록 0회 (외부 게시 0)",
          res["status"] == "skipped" and "로그인 세션 없음" in res["note"]
          and CALLS == [("check_session",)] and res["evidence"]["session"].get("reason") == "login_required")

    # B4 — 게이트 차단 → skipped · 게시 0회
    CALLS.clear(); STATE.clear()
    G.run_gate = lambda item, **kw: {"ok": False, "blocked_reason": "duplicate:recent_30d", "row_hash": "h"}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B4 게이트 차단 → skipped · save_gate(False) · 게시 0회",
          res["status"] == "skipped" and "게이트 차단" in res["note"] and "duplicate:recent_30d" in res["note"]
          and any(c[0] == "save_gate" and c[1] is False for c in CALLS) and not any(c[0] == "publish" for c in CALLS))

    # B5 — 자산 실패 → partial · 게시 0회
    CALLS.clear(); STATE.clear()
    G.run_gate = lambda item, **kw: {"ok": True, "blocked_reason": "", "row_hash": "h"}
    STATE["assets_result"] = {"ok": False, "reason": "media_download_failed"}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B5 자산 실패 → partial · 게시 0회", res["status"] == "partial" and "자산" in res["note"]
          and not any(c[0] == "publish" for c in CALLS))

    # B6 — 게시 실패 → partial · last_error 기록 · sns_logs 0 · 저널은 publish_failed 로 남음(성공 확정 전 삭제 안 함)
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": False, "reason": "selector:title", "url": ""}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    j_fail = json.loads(_journal_path("f1").read_text(encoding="utf-8")) if _journal_path("f1").exists() else {}
    check("B6 게시 실패 → partial · last_error 'tistory:selector:title' · sns_logs 0 · 저널 publish_failed 유지(삭제 안 함)",
          res["status"] == "partial"
          and any(c[0] == "set_fields" and str(c[1].get("last_error", "")).startswith("tistory:selector:title") for c in CALLS)
          and not any(c[0] == "insert_sns_log" for c in CALLS) and j_fail.get("stage") == "publish_failed")
    _journal_path("f1").unlink(missing_ok=True)

    # B7 — 이미 sns_logs 기록 있음 → skipped (재게시 방지)
    CALLS.clear(); STATE.clear()
    res = T.run_tistory(FakeDB([], saved=[{"id": "old", "status": "pending"}]), now=NOW, repo_root=HERE,
                        check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B7 sns_logs 에 같은 flyer_id 기록 존재 → skipped · 게시 0회",
          res["status"] == "skipped" and "이미 기록" in res["note"] and not any(c[0] == "publish" for c in CALLS))

    # B8 — 저널 존재 → skipped (재게시 방지)
    CALLS.clear(); STATE.clear()
    _journal_path("f1").write_text(json.dumps({"stage": "saved", "url": "https://t/1"}), encoding="utf-8")
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    _journal_path("f1").unlink(missing_ok=True)
    check("B8 저널 존재 → skipped · 게시 0회",
          res["status"] == "skipped" and "저널" in res["note"] and not any(c[0] == "publish" for c in CALLS))

    # B9 — 성공: 비공개 저장 → sns_logs(pending·visibility=private) → flyer_items raw.tistory (posted 아님)
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": True, "url": "https://commadealnote.tistory.com/123", "reason": ""}
    fdb = FakeDB([])
    res = T.run_tistory(fdb, now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    order = [c[0] for c in CALLS]
    ins_sql = [s for s in fdb.sqls if "insert into public.sns_logs" in s.lower()]
    final_set = [c[1] for c in CALLS if c[0] == "set_fields"]
    check("B9 성공 — 순서 check→save_gate→assets→publish→insert_sns→set_fields(raw) · status done · link=URL",
          res["status"] == "done" and res["link"] == "https://commadealnote.tistory.com/123"
          and order == ["check_session", "save_gate", "ensure_assets", "publish", "insert_sns_log", "set_fields"],
          order)
    check("B10 sns_logs INSERT — source 'flyer' · slot_key 'tistory-1300' · channel 'commadealnote' · platform 'tistory' · kind 'ad' · status 'pending'(posted 아님) · visibility private",
          len(ins_sql) == 1 and "'flyer'" in ins_sql[0] and "'tistory-1300'" in ins_sql[0] and "'commadealnote'" in ins_sql[0]
          and "'tistory'" in ins_sql[0] and "'ad'" in ins_sql[0] and ", 'pending', " in ins_sql[0]
          and ", 'posted', " not in ins_sql[0]
          and '"visibility": "private"' in ins_sql[0] and "https://commadealnote.tistory.com/123" in ins_sql[0])
    check("B11 flyer_items — status 'posted' 로 바꾸지 않음(ready 유지) · raw.tistory 에 visibility private·url·sns_log_id 기록 · posted_url 기록 0",
          len(final_set) == 1 and "status" not in final_set[0] and "posted_url" not in final_set[0]
          and final_set[0].get("raw", {}).get("tistory", {}).get("visibility") == "private"
          and final_set[0].get("raw", {}).get("tistory", {}).get("url") == "https://commadealnote.tistory.com/123"
          and final_set[0].get("raw", {}).get("tistory", {}).get("sns_log_id") == "11111111-1111-1111-1111-111111111111")
    check("B12 저널 파일 = saved · url 기록", _journal_path("f1").exists()
          and json.loads(_journal_path("f1").read_text(encoding="utf-8")).get("url") == "https://commadealnote.tistory.com/123")
    _journal_path("f1").unlink(missing_ok=True)

    # B13 — sns_logs id 없음 → partial
    CALLS.clear(); STATE.clear()
    STATE["sns_id_override"] = ""
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B13 sns_logs 기록 실패 → partial · raw 기록 0",
          res["status"] == "partial" and not any(c[0] == "set_fields" and "raw" in c[1] for c in CALLS))
    _journal_path("f1").unlink(missing_ok=True)
finally:
    T.today_items = orig["today_items"]
    G.run_gate = orig["run_gate"]
    STORE.save_gate = orig["save_gate"]
    STORE.set_fields = orig["set_fields"]
    STORE.get = orig["get"]
    PUB._dup_facts = orig["dup_facts"]
    PUB.ensure_assets = orig["ensure_assets"]
    T._insert_sns_log = orig["insert_sns"]
    T._journal_path = orig["journal_path"]
    shutil.rmtree(JTMP, ignore_errors=True)


# ====================================================================== C. 정적
sql_path = ROOT / "sql" / "2026-12-30_1900_flyer_v11_phase2.sql"
sql = sql_path.read_text(encoding="utf-8") if sql_path.exists() else ""
check("C1 SQL-2 파일 존재 · 3슬롯 멱등(where not exists) INSERT",
      sql_path.exists() and sql.count("where not exists (select 1 from public.schedule_plan where slot_key =") == 3)
check("C2 SQL-2 — flyer-plan-0740 07:40(460~475) grace 15 handler flyer_plan",
      "'flyer-plan-0740'" in sql and "460, 475" in sql and '"handler":"flyer_plan"' in sql and "15, true, 55" in sql)
check("C3 SQL-2 — flyer-feed-0815 08:15(495~505) grace 10 handler flyer_pinterest · 시작 08:15 > plan 유예 종료 08:10",
      "'flyer-feed-0815'" in sql and "495, 505" in sql and '"handler":"flyer_pinterest"' in sql
      and "10, true, 56" in sql and 475 + 15 < 495 and "flyer-feed-0750" not in sql)
check("C4 SQL-2 — tistory-1300 13:00(780~800) grace 20 handler flyer_tistory",
      "'tistory-1300'" in sql and "780, 800" in sql and '"handler":"flyer_tistory"' in sql and "20, true, 79" in sql)
check("C5 SQL-2 — 스위치(lab_settings) INSERT 0 · category '제휴' · 되돌리기 delete 에 handler·시각 조건",
      "insert into public.lab_settings" not in sql.lower() and sql.count("'제휴', '루다'") == 3
      and "and detail->>'handler' = 'flyer_plan' and start_min = 460 and end_min = 475" in sql
      and "and detail->>'handler' = 'flyer_pinterest' and start_min = 495 and end_min = 505" in sql
      and "and detail->>'handler' = 'flyer_tistory' and start_min = 780 and end_min = 800" in sql)

import mw_routine_handlers as H  # noqa: E402
check("C6 HANDLERS — flyer_pinterest · flyer_tistory 등록(같은 함수 객체) · 기존 flyer 5종 유지",
      H.HANDLERS.get("flyer_pinterest") is H.handle_flyer_pinterest
      and H.HANDLERS.get("flyer_tistory") is H.handle_flyer_tistory
      and all(k in H.HANDLERS for k in ("flyer_daily", "flyer_expire", "flyer_tick", "flyer_cleanup", "flyer_plan")))
hp = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
check("C7 handle_flyer_pinterest → mw_flyer_pinterest.run_pinterest · handle_flyer_tistory → mw_flyer_tistory.run_tistory",
      "from mw_flyer_pinterest import run_pinterest" in hp and "from mw_flyer_tistory import run_tistory" in hp)

js = (ROOT / "js" / "hub-partners.js").read_text(encoding="utf-8")
hub = (ROOT / "hub.html").read_text(encoding="utf-8")
check("C8 PI-1 hub-partners.js — ?p 착지(partnerSlugFromUrl · 종료된 특가예요 · 진행 중인 다른 특가 보기 → · highlightPartnerCard)",
      "partnerSlugFromUrl" in js and "종료된 특가예요" in js and "진행 중인 다른 특가 보기 →" in js
      and 'href="hub.html"' in js and "highlightPartnerCard" in js and "flyerExpiredNoticeHtml" in js)
check("C9 PI-1 — ?p 없으면 기존 동작 · ?p 판정은 hub-partners.json 로드 뒤(items 계산 뒤) · 안내 HTML 정적(slug 미삽입)",
      "let active = deepHit ? partnerCatOf(deepHit) : partnerCatFromUrl();" in js
      and js.find("const items = Array.isArray(data.products)") < js.find("const pSlug = partnerSlugFromUrl()")
      and "insertAdjacentHTML(\"afterbegin\", flyerExpiredNoticeHtml())" in js
      and "flyerExpiredNoticeHtml(pSlug" not in js
      and "innerHTML = `${pSlug" not in js and "innerHTML = pSlug" not in js)
check("C10 PI-2 hub.html — hub-partners.js?v=3 (캐시 무효)", 'js/hub-partners.js?v=3' in hub and 'js/hub-partners.js?v=2' not in hub)

src = (HERE / "mw_flyer_tistory.py").read_text(encoding="utf-8")
check("C11 TS-1 정적 — 비공식 API 0(/manage/post.json 없음) · 클라우드 브라우저 0 · 프록시 0",
      "post.json" not in src and "proxy" not in src.lower() and "lab_cloud" not in src.lower())
check("C12 TS-1 정적 — 프로필 기본 D:\\LabStudio\\chrome-tistory-profile · MANAGE_URL · LOGIN_MARK · 스위치 상수 flyer.tistory_auto",
      T.PROFILE_DIR == r"D:\LabStudio\chrome-tistory-profile" and T.MANAGE_URL.startswith("https://commadealnote.tistory.com/manage/")
      and T.LOGIN_MARK == "tistory.com/auth/login" and T.ARM_KEY == "flyer.tistory_auto" and '"on": true' in src.replace("on\":true", "on\": true").replace('"on":true', '"on": true'))
check("C13 TS-1 정적 — 셀렉터 6종 · 비공개(private)만(공개 발행 없음) · 예외 삼킴(raise 없음) · 컨텍스트 finally close",
      all(k in T.SELECTORS for k in ("title", "editor", "tag", "publish_layer", "visibility_private", "publish_submit"))
      and "value='private'" in T.SELECTORS["visibility_private"] and "value='public'" not in src
      and "raise " not in src and src.count("ctx.close()") >= 2)
check("C14 TS-1 정적 — 하루 1건(limit 1) · assigned_on=오늘 · deliver_channel='tistory' · status='draft' · Playwright 는 함수 안 지연 import",
      "limit 1" in src and "deliver_channel = 'tistory'" in src and "assigned_on = " in src and "status = 'draft'" in src
      and "from playwright.sync_api import sync_playwright" in src and src.find("from playwright") > src.find("def check_session"))
check("C15 TS-1 정적 — 비공개 저장은 posted 아님(sns_logs status 'pending' · hub commit_card 호출 없음) · 저널 실패 시에도 삭제(unlink) 없음",
      ", 'pending', " in src and ", 'posted', " not in src and "commit_card" not in src and "status = 'posted'" not in src and "status='posted'" not in src
      and ".unlink(" not in src and "publish_failed" in src)


# ====================================================================== D. check_session
try:
    sres = T.check_session("/nonexistent-tistory-profile-dir-selftest")
    check("D1 check_session — 예외 없이 dict · ok False · reason 있음",
          isinstance(sres, dict) and sres.get("ok") is False and bool(sres.get("reason")))
except Exception as e:  # noqa: BLE001
    check("D1 check_session — 예외 없이 dict · ok False · reason 있음", False, repr(e))


# ====================================================================== E. PI-1 동작 테스트 (node · 진행 중 / 종료 / 파라미터 없음)
NODE_HARNESS = r"""
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const [hubjs, dataPath, mode] = process.argv.slice(2);
const data = JSON.parse(fs.readFileSync(dataPath, 'utf8'));
const products = Array.isArray(data.products) ? data.products : [];
const first = products[0] || {};
const slug = mode === 'hit' ? String(first.slug || '') : 'no-such-slug-expired';
class El {
  constructor(id) { this.id = id; this.hidden = true; this._html = ''; this.textContent = ''; this.style = {}; this.dataset = {};
    this.classList = { add() {}, remove() {}, contains() { return false; } }; this.listeners = {}; this.inserted = []; }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = String(v); }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  insertAdjacentHTML(pos, html) { this.inserted.push(String(html)); this._html = String(html) + this._html; }
  querySelectorAll(sel) {
    if (sel.indexOf('data-cat') >= 0) return [];
    if (sel.indexOf('partner-card') >= 0) {
      const out = []; const re = /class="card partner-card"[^>]*data-slug="([^"]*)"/g; let m;
      while ((m = re.exec(this._html))) { const e = new El('card'); e.dataset = { slug: m[1] }; out.push(e); }
      return out;
    }
    return [];
  }
  querySelector() { return null; }
  scrollIntoView() { globalThis.__scrolled = true; }
}
const els = {};
for (const id of ['partnerSection', 'partnerCards', 'partnerTabs', 'partnerDisc']) els[id] = new El(id);
globalThis.document = { getElementById: (id) => els[id] || null };
globalThis.location = { search: mode === 'none' ? '' : ('?p=' + encodeURIComponent(slug)), href: 'https://example.test/hub.html', hash: '' };
globalThis.history = { replaceState() {}, state: null };
globalThis.sessionStorage = { _s: {}, getItem(k) { return this._s[k] || null; }, setItem(k, v) { this._s[k] = String(v); } };
globalThis.window = globalThis;
globalThis.__hubCommerce = { ready: Promise.resolve(), products: () => [], channel: () => null, cardHtml: () => '', sortProducts: (l) => l, openBySlug: (s) => { globalThis.__opened = s; } };
globalThis.fetch = async (url) => {
  if (String(url).indexOf('hub-partners.json') >= 0) return { ok: true, json: async () => data };
  return { ok: true, json: async () => ({}) };
};
await import(pathToFileURL(hubjs).href + '?mode=' + mode + '&t=' + Date.now());
await new Promise((r) => setTimeout(r, 120));
const notice = els.partnerSection.inserted.join('');
const tabs = els.partnerTabs.innerHTML || '';
const mActive = tabs.match(/class="partner-tab active"[^>]*data-cat="([^"]+)"/);
console.log(JSON.stringify({ mode, notice: notice.length > 0, expired: notice.indexOf('종료된 특가예요') >= 0,
  hubLink: notice.indexOf('href="hub.html"') >= 0, scrolled: !!globalThis.__scrolled,
  active: mActive ? mActive[1] : '', rendered: (els.partnerCards.innerHTML || '').length > 0 }));
"""

node_bin = shutil.which("node") or shutil.which("nodejs")
if not node_bin:
    for cand in ("/workspace/envs/node20/bin/node", "/usr/local/bin/node"):
        if os.path.exists(cand):
            node_bin = cand
            break
E = {}
if node_bin:
    ntmp = tempfile.mkdtemp(prefix="cab2_node_")
    try:
        hap = Path(ntmp) / "harness.mjs"
        hap.write_text(NODE_HARNESS, encoding="utf-8")
        hubjs = str(ROOT / "js" / "hub-partners.js")
        datap = str(ROOT / "hub-partners.json")
        for m in ("hit", "miss", "none"):
            r = subprocess.run([node_bin, str(hap), hubjs, datap, m], capture_output=True, timeout=60)
            out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            E[m] = json.loads(out[-1]) if out else {"err": (r.stderr or b"").decode("utf-8", "replace")[:200]}
    except Exception as e:  # noqa: BLE001
        E = {"err": repr(e)[:200]}
    finally:
        shutil.rmtree(ntmp, ignore_errors=True)
else:
    E = {"err": "node_not_found"}

check("E1 PI-1 진행 중(?p=실존 slug) → 종료 안내 0 · 카드 스크롤·강조(scrolled) · 그 카테고리 탭 활성",
      E.get("hit", {}).get("notice") is False and E["hit"].get("scrolled") is True
      and E["hit"].get("active") not in ("", "all") and E["hit"].get("rendered") is True, E)
check("E2 PI-1 종료(?p=없는 slug) → '종료된 특가예요' 안내 + hub.html 링크 · 스크롤 0 · 목록은 그대로 렌더",
      E.get("miss", {}).get("notice") is True and E["miss"].get("expired") is True and E["miss"].get("hubLink") is True
      and E["miss"].get("scrolled") is False and E["miss"].get("rendered") is True, E)
check("E3 PI-1 파라미터 없음 → 안내 0 · 강조 0 (기존 동작)",
      E.get("none", {}).get("notice") is False and E["none"].get("scrolled") is False and E["none"].get("rendered") is True, E)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
