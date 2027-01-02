# -*- coding: utf-8 -*-
"""selfcheck_flyer_tistory.py — 전단지 캐비넷 v1.1 2차 티스토리 자동 발행(mw_flyer_tistory) · SQL-2 · PI-1 자체 점검 (2026-12-30 SC-1 · TS-2 갱신).

DB·네트워크·Playwright 없음(무거운 의존은 주입 함수로 대체) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A compose_tistory — 제목 ≤100 · 첫 줄 대가성 고지 정본 A · ✔ body_facts · 카드 PNG URL · 기준일 · 제휴 링크 1개 · #ad · escape · 태그
  B run_tistory — 배정 0건 skipped · 스위치 OFF skipped(기본) · switch mode(없음→public 기본 · private 존중) · 세션 없음 skipped(게시 0)
                  · 게이트 차단 skipped · 자산 실패 partial · 공개 발행 실패 partial · 공개 미확인(public=False) partial(posted 금지)
                  · 중복/저널 skipped · 공개 성공 = sns_logs posted(visibility public) → ready→posting→partial → 허브 카드 커밋 → posted · raw.tistory
                  · sns_logs 실패 partial · 허브 카드 커밋 실패 partial(posted 아님) · 비공개(mode='private') = pending·ready 유지·posted 아님
                  · mode 오타 → skipped · HTTP 실패 시 캡처 URL 보존 · 발행 URL 호스트·글 경로 검증
  C 정적 — SQL-2 3슬롯 멱등(handler 3값 · 시각 · feed 08:15 > plan 유예 08:10) · HANDLERS 등록 · hub-partners.js ?p 착지
           · hub.html v=3 · 비공식 API 0 · 프로필 경로 · 스위치 상수 · TS-2(CDP 9228 우선 연결 · 실물 셀렉터 open20/open0 · TinyMCE setContent · HTTP 200 확인)
  D check_session·HTTP 확인 — playwright 없음/실패에도 예외 없이 ok False 사유 반환 · _verify_http/_http_status
    · TS-3 _wait_post_url /manage/posts/ 목록 추출(_pick_manage_post_url · 최상단 제목 일치 · 불일치·중복 fail-closed)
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
        self.armed_value = armed_value if armed_value is not None else {"v": 1, "on": True, "mode": "public"}
        self.saved = saved or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        low = sql.lower()
        if "from public.lab_settings" in low:
            return [{"rows": [{"value": self.armed_value}] if self.armed_value is not None else []}]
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
                "reason": "" if ok else "login_required", "via": "cdp"}
    return _f


def fake_publish(draft_, item_, mode="public"):
    CALLS.append(("publish", draft_.get("title"), mode))
    default = {"ok": True, "url": "https://commadealnote.tistory.com/123", "public": True, "http_status": 200, "reason": ""}
    return dict(STATE.get("publish_result") or default)


orig = {
    "today_items": T.today_items, "run_gate": G.run_gate, "save_gate": STORE.save_gate,
    "set_fields": STORE.set_fields, "get": STORE.get, "dup_facts": PUB._dup_facts,
    "ensure_assets": PUB.ensure_assets, "insert_sns": T._insert_sns_log,
    "journal_path": T._journal_path, "transition": STORE.transition, "commit_card": HUB.commit_card,
}
JTMP = tempfile.mkdtemp(prefix="cab2_journal_")
try:
    def _save_gate(db, fid, report, **kw):
        CALLS.append(("save_gate", bool(report.get("ok")), str(report.get("blocked_reason") or "")))
        return True

    def _set_fields(db, fid, fields, **kw):
        CALLS.append(("set_fields", dict(fields)))
        return True

    def _transition(db, fid, to_status, **kw):
        CALLS.append(("transition", to_status, dict(kw.get("fields") or {})))
        STATE["item_status"] = to_status
        return True

    def _get(db, fid):
        d = dict(ITEM)
        d["status"] = STATE.get("item_status", "draft")
        return d

    def _commit_card(db, repo_root, item, **kw):
        CALLS.append(("commit_card", str((item or {}).get("status") or "")))
        return dict(STATE.get("card_result") or {"ok": True, "posted": True, "commit": "abc1234", "reason": ""})

    def _ensure_assets(db, item, repo_root, **kw):
        CALLS.append(("ensure_assets",))
        return dict(STATE.get("assets_result") or {"ok": True, "commit": "abc", "card_rel": "x", "media_rel": "y"})

    def _dup_facts(db, item, repo_root):
        return {"dedupe_30d": 0, "tracking_30d": 0, "hub_slug_exists": False, "title_overlap": False, "link_overlap": False}

    def _insert_sns(db, item, draft_, url, **kw):
        CALLS.append(("insert_sns_log", url, kw.get("visibility", "private")))
        if STATE.get("sns_id_override", "default") != "default":
            return STATE.get("sns_id_override")
        return orig["insert_sns"](db, item, draft_, url, **kw)

    def _journal_path(fid):
        return Path(JTMP) / ("tistory-" + str(fid) + ".json")

    STORE.save_gate = _save_gate
    STORE.set_fields = _set_fields
    STORE.transition = _transition
    STORE.get = _get
    PUB._dup_facts = _dup_facts
    PUB.ensure_assets = _ensure_assets
    HUB.commit_card = _commit_card
    T._insert_sns_log = _insert_sns
    T._journal_path = _journal_path

    # B1 — 오늘 tistory 배정 0건 → skipped · 스위치/세션 확인 0회
    CALLS.clear(); STATE.clear()
    T.today_items = lambda db, today: []
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B1 배정 0건 → skipped · 세션 확인/게시 0회", res["status"] == "skipped" and "0건" in res["note"] and CALLS == [])

    # B2 — 스위치 없음(기본 OFF) → skipped · 세션/게시 0회 (fail-closed)
    CALLS.clear(); STATE.clear()
    T.today_items = lambda db, today: [dict(ITEM)]
    res = T.run_tistory(FakeDB([], armed_value={}), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B2 스위치 flyer.tistory_auto 없음(기본 OFF) → skipped · 세션·게이트·게시 0회",
          res["status"] == "skipped" and "flyer.tistory_auto" in res["note"] and CALLS == [] and res["evidence"]["armed"] is False)
    res2 = T.run_tistory(FakeDB([], armed_value={"v": 1, "on": False}), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B2b 스위치 on=false → skipped", res2["status"] == "skipped" and CALLS == [])

    # B2c — switch(): mode 없음 → 기본 public · mode private 존중 · on=false → armed False · 오타/예상 밖 값 → "" (공개로 가지 않음)
    sw_def = T.switch(FakeDB(armed_value={"v": 1, "on": True}))
    sw_priv = T.switch(FakeDB(armed_value={"v": 1, "on": True, "mode": "private"}))
    sw_off = T.switch(FakeDB(armed_value={"v": 1, "on": False, "mode": "public"}))
    sw_bad = T.switch(FakeDB(armed_value={"v": 1, "on": True, "mode": "privte"}))
    check("B2c switch() — mode 없음 → 기본 public · mode 'private' 존중 · on=false → armed False · 오타('privte') → mode '' (fail-closed)",
          sw_def == {"armed": True, "mode": "public"} and sw_priv == {"armed": True, "mode": "private"}
          and sw_off == {"armed": False, "mode": ""} and sw_bad == {"armed": True, "mode": ""}, (sw_def, sw_priv, sw_off, sw_bad))

    # B2d — 스위치 mode 오타 → skipped · 세션·게이트·발행 0 (공개로도 비공개로도 저장 안 함)
    CALLS.clear(); STATE.clear()
    res_bad = T.run_tistory(FakeDB([], armed_value={"v": 1, "on": True, "mode": "privte"}), now=NOW, repo_root=HERE,
                            check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B2d 스위치 mode 오타 → skipped · 세션·게이트·발행 0 (posted 금지 · fail-closed)",
          res_bad["status"] == "skipped" and "mode" in res_bad["note"] and CALLS == [], res_bad.get("note"))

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

    # B6 — 공개 발행 실패 → partial · last_error 기록 · sns_logs 0 · 저널은 publish_failed 로 남음(성공 확정 전 삭제 안 함)
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": False, "reason": "selector:title", "url": ""}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    j_fail = json.loads(_journal_path("f1").read_text(encoding="utf-8")) if _journal_path("f1").exists() else {}
    check("B6 공개 발행 실패 → partial · last_error 'tistory:selector:title' · sns_logs·commit_card 0 · 저널 publish_failed(public) 유지",
          res["status"] == "partial"
          and any(c[0] == "set_fields" and str(c[1].get("last_error", "")).startswith("tistory:selector:title") for c in CALLS)
          and not any(c[0] == "insert_sns_log" for c in CALLS) and not any(c[0] == "commit_card" for c in CALLS)
          and j_fail.get("stage") == "publish_failed" and j_fail.get("mode") == "public")
    _journal_path("f1").unlink(missing_ok=True)

    # B6b — 공개 모드인데 public=False(비공개로 오인) → partial · posted 기록 금지 (fail-closed)
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": True, "url": "https://commadealnote.tistory.com/123", "public": False, "reason": ""}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B6b 공개 모드인데 public=False → partial · sns_logs·commit_card 0 (posted 금지 · fail-closed)",
          res["status"] == "partial" and not any(c[0] == "insert_sns_log" for c in CALLS)
          and not any(c[0] == "commit_card" for c in CALLS) and res["evidence"]["stage"] == "publish")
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

    # B9 — 공개 성공: 공개 발행 → sns_logs(posted·public) → ready→posting→partial → 허브 카드 커밋 → posted · raw.tistory
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": True, "url": "https://commadealnote.tistory.com/123", "public": True, "http_status": 200, "reason": ""}
    fdb = FakeDB([])
    res = T.run_tistory(fdb, now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    order = [c[0] if c[0] != "transition" else ("transition:" + c[1]) for c in CALLS]
    ins_sql = [s_ for s_ in fdb.sqls if "insert into public.sns_logs" in s_.lower()]
    final_set = [c[1] for c in CALLS if c[0] == "set_fields"]
    tr = {c[1]: c[2] for c in CALLS if c[0] == "transition"}
    check("B9 공개 성공 — 순서 check→save_gate→assets→publish → insert_sns → posting→partial → commit_card → set_fields(raw) · status done · link=URL",
          res["status"] == "done" and res["link"] == "https://commadealnote.tistory.com/123"
          and order == ["check_session", "save_gate", "ensure_assets", "publish", "insert_sns_log", "transition:posting",
                        "transition:partial", "commit_card", "set_fields"],
          order)
    check("B10 sns_logs INSERT — source 'flyer' · slot_key 'tistory-1300' · channel 'commadealnote' · platform 'tistory' · kind 'ad' · status 'posted' · visibility public · card_url · gate_version FG-2 · post_public true",
          len(ins_sql) == 1 and "'flyer'" in ins_sql[0] and "'tistory-1300'" in ins_sql[0] and "'commadealnote'" in ins_sql[0]
          and "'tistory'" in ins_sql[0] and "'ad'" in ins_sql[0] and ", 'posted', " in ins_sql[0]
          and ", 'pending', " not in ins_sql[0] and '"visibility": "public"' in ins_sql[0] and '"post_public": true' in ins_sql[0]
          and '"gate_version": "FG-2"' in ins_sql[0] and '"link_placement": "body"' in ins_sql[0]
          and "info-card.png" in ins_sql[0] and "https://commadealnote.tistory.com/123" in ins_sql[0], ins_sql[:1])
    raw_ts = ((final_set[0].get("raw") or {}).get("tistory") or {}) if final_set else {}
    check("B11 flyer_items — posting→partial 에 sns_log_id·posted_url·first_comment_ok·posted_media_id '' · raw.tistory(public·url·sns_log_id·card_url) · set_fields 에 status 없음(posted 는 commit_card mark_posted)",
          all(k in tr.get("partial", {}) for k in ("sns_log_id", "posted_url", "posted_at"))
          and tr.get("partial", {}).get("first_comment_ok") is True and tr.get("partial", {}).get("posted_media_id") == ""
          and tr.get("partial", {}).get("sns_log_id") == "11111111-1111-1111-1111-111111111111"
          and len(final_set) == 1 and "status" not in final_set[0] and "posted_url" not in final_set[0]
          and raw_ts.get("visibility") == "public" and raw_ts.get("url") == "https://commadealnote.tistory.com/123"
          and raw_ts.get("sns_log_id") == "11111111-1111-1111-1111-111111111111" and "info-card.png" in str(raw_ts.get("card_url")), (tr, raw_ts))
    j_saved = json.loads(_journal_path("f1").read_text(encoding="utf-8")) if _journal_path("f1").exists() else {}
    check("B12 저널 파일 = saved · mode public · url 기록", j_saved.get("stage") == "saved" and j_saved.get("mode") == "public"
          and j_saved.get("url") == "https://commadealnote.tistory.com/123")
    _journal_path("f1").unlink(missing_ok=True)

    # B13 — sns_logs id 없음 → partial (commit_card·raw 0)
    CALLS.clear(); STATE.clear()
    STATE["sns_id_override"] = ""
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B13 sns_logs 기록 실패 → partial · commit_card 0 · raw 기록 0 (posted 금지)",
          res["status"] == "partial" and not any(c[0] == "commit_card" for c in CALLS)
          and not any(c[0] == "set_fields" and "raw" in c[1] for c in CALLS))
    _journal_path("f1").unlink(missing_ok=True)

    # B14 — 허브 카드 커밋 실패 → partial (posted 아님 · 재게시 금지)
    CALLS.clear(); STATE.clear()
    STATE["card_result"] = {"ok": False, "posted": False, "reason": "lock_busy"}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    check("B14 허브 카드 커밋 실패 → partial(posted 아님) · link=URL · note '허브 카드'",
          res["status"] == "partial" and "허브 카드" in res["note"] and res["link"] == "https://commadealnote.tistory.com/123"
          and res["evidence"]["card"].get("card_ok") is False and STATE.get("item_status") != "posted")
    _journal_path("f1").unlink(missing_ok=True)

    # B16 — HTTP 200 확인 실패(글이 올라갔을 수 있음) → partial · 캡처 URL·사유를 저널·last_error 에 보존(수동 대조) · posted 0
    CALLS.clear(); STATE.clear()
    STATE["publish_result"] = {"ok": False, "url": "https://commadealnote.tistory.com/999", "public": True,
                               "http_status": 404, "reason": "http:404"}
    res = T.run_tistory(FakeDB([]), now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    j_url = json.loads(_journal_path("f1").read_text(encoding="utf-8")) if _journal_path("f1").exists() else {}
    check("B16 HTTP 실패 → partial · 저널 publish_failed 에 캡처 URL·사유 보존 · last_error 에 url= · sns_logs·commit_card 0",
          res["status"] == "partial" and j_url.get("stage") == "publish_failed"
          and j_url.get("url") == "https://commadealnote.tistory.com/999" and j_url.get("reason") == "http:404"
          and any(c[0] == "set_fields" and "url=https://commadealnote.tistory.com/999" in str(c[1].get("last_error", "")) for c in CALLS)
          and not any(c[0] in ("insert_sns_log", "commit_card") for c in CALLS), (j_url, CALLS))
    _journal_path("f1").unlink(missing_ok=True)

    # B15 — 비공개(mode='private') 성공 → 비공개 저장 · sns_logs pending · ready 유지 · posted 아님
    CALLS.clear(); STATE.clear()
    fdb = FakeDB([], armed_value={"v": 1, "on": True, "mode": "private"})
    STATE["publish_result"] = {"ok": True, "url": "https://commadealnote.tistory.com/manage/newpost#", "public": False, "reason": ""}
    res = T.run_tistory(fdb, now=NOW, repo_root=HERE, check_func=fake_check_factory(True), publish_func=fake_publish)
    ins_priv = [s_ for s_ in fdb.sqls if "insert into public.sns_logs" in s_.lower()]
    fin_priv = [c[1] for c in CALLS if c[0] == "set_fields"]
    check("B15 비공개(mode='private') 성공 → done · sns_logs pending·visibility private · commit_card 0 · status posted 아님(ready 유지)·raw private",
          res["status"] == "done" and any(c[0] == "publish" and c[2] == "private" for c in CALLS)
          and len(ins_priv) == 1 and ", 'pending', " in ins_priv[0] and '"visibility": "private"' in ins_priv[0]
          and not any(c[0] == "commit_card" for c in CALLS) and len(fin_priv) == 1 and "status" not in fin_priv[0]
          and ((fin_priv[0].get("raw") or {}).get("tistory") or {}).get("visibility") == "private", (ins_priv[:1], fin_priv))
    _journal_path("f1").unlink(missing_ok=True)
finally:
    T.today_items = orig["today_items"]
    G.run_gate = orig["run_gate"]
    STORE.save_gate = orig["save_gate"]
    STORE.set_fields = orig["set_fields"]
    STORE.transition = orig["transition"]
    STORE.get = orig["get"]
    PUB._dup_facts = orig["dup_facts"]
    PUB.ensure_assets = orig["ensure_assets"]
    HUB.commit_card = orig["commit_card"]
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
check("C10 PI-2 hub.html — hub-partners.js 캐시 무효(v4 · 2027-01-02 HUB-SRC)", 'js/hub-partners.js?v=4' in hub and 'js/hub-partners.js?v=2' not in hub)

src = (HERE / "mw_flyer_tistory.py").read_text(encoding="utf-8")
check("C11 TS-1 정적 — 비공식 API 0(/manage/post.json 없음) · 클라우드 브라우저 0 · 프록시 0",
      "post.json" not in src and "proxy" not in src.lower() and "lab_cloud" not in src.lower())
check("C12 TS-2 정적 — 프로필 기본 D:\\LabStudio\\chrome-tistory-profile · MANAGE_URL · LOGIN_MARK · 스위치 상수 flyer.tistory_auto · CDP_URL 9228 · 기본 모드 public",
      T.PROFILE_DIR == r"D:\LabStudio\chrome-tistory-profile" and T.MANAGE_URL.startswith("https://commadealnote.tistory.com/manage/")
      and T.LOGIN_MARK == "tistory.com/auth/login" and T.ARM_KEY == "flyer.tistory_auto"
      and T.CDP_URL == "http://127.0.0.1:9228" and T.MODE_DEFAULT == "public")
check("C13 TS-2 정적 — CDP 우선(connect_over_cdp → 새 탭 new_page → page.close · ctx.close fallback) · 실물 셀렉터 7종(open20/open0 · basicSet) · TinyMCE setContent · 예외 삼킴(raise 없음)",
      "connect_over_cdp" in src and "CDP_URL" in src and "page.close()" in src and "ctx.close()" in src
      and all(k in T.SELECTORS for k in ("title", "editor", "tag", "publish_layer", "visibility_public", "visibility_private", "publish_submit"))
      and T.SELECTORS["visibility_public"] == "#open20" and T.SELECTORS["visibility_private"] == "#open0"
      and "basicSet" in src and "activeEditor" in src and "setContent" in src
      and "value='private'" not in src and "value='public'" not in src and "raise " not in src)
check("C14 TS-2 정적 — 하루 1건(limit 1) · assigned_on=오늘 · deliver_channel='tistory' · status='draft' · Playwright 는 함수 안 지연 import",
      "limit 1" in src and "deliver_channel = 'tistory'" in src and "assigned_on = " in src and "status = 'draft'" in src
      and "from playwright.sync_api import sync_playwright" in src and src.find("from playwright") > src.find("def check_session"))
check("C15 TS-2 정적 — 공개 ok 는 HTTP 200 확인 뒤에만(_verify_http) · 공개는 posted·비공개는 pending(status = \"posted\" if public else \"pending\") · hub commit_card · 저널 실패에도 삭제(unlink) 없음",
      "_verify_http" in src and "http_status" in src and 'status = "posted" if public else "pending"' in src
      and "lit(status)" in src and "commit_card" in src and ".unlink(" not in src and "publish_failed" in src)
check("C16 TS-2 정적 — 공개 확인(ok + public is True + URL) 아니면 posted 금지 · 비공개 mode 는 pending/ready 유지 · HTTP_ATTEMPTS=3 · 공개 버튼 '공개 발행' 확인",
      'res.get("public") is True' in src and "VIS_PRIVATE if str(mode" in src and "HTTP_ATTEMPTS = 3" in src
      and "공개 발행" in src and "visibility:private" in src and '"open0"' in src)
check("C17 TS-2 v1.1 정적 — 발행 URL 호스트·글 경로 검증(HOST commadealnote.tistory.com · _valid_post_url · publish:url_invalid) · HTTP 실패 시 캡처 URL 보존(seen_url → 저널 url·last_error) · mode 오타는 skipped",
      'HOST = "commadealnote.tistory.com"' in src and "_valid_post_url" in src and "publish:url_invalid" in src
      and 'path.isdigit()' in src and 'path.startswith("entry/")' in src
      and "seen_url" in src and '"url": seen_url' in src
      and 'mode not in (VIS_PUBLIC, VIS_PRIVATE)' in src)
check("C18 TS-3 정적 — 글 관리(/manage/posts/) 목록 추출(_is_manage_posts_url · _pick_manage_post_url · MANAGE_ROWS_JS ul.list_post > li · strong.tit_post a.link_cont) · 발행 시 제목 전달(_wait_post_url(page, title=draft.title))",
      T.MANAGE_POSTS_MARK == "/manage/posts" and "ul.list_post > li" in T.MANAGE_ROWS_JS
      and "strong.tit_post a.link_cont" in T.MANAGE_ROWS_JS and "a.getAttribute('title')" in T.MANAGE_ROWS_JS
      and "def _is_manage_posts_url" in src and "def _pick_manage_post_url" in src
      and "== MANAGE_POSTS_MARK" in src and "_is_manage_posts_url(cur)" in src
      and '_wait_post_url(page, title=str(draft.get("title") or ""))' in src
      and "allrows[0][1] != want" in src and "> 1:" in src)


# ====================================================================== D. check_session · HTTP 확인
# 프로필 생성이 불가능한 경로(이 파일 하위) — 자체점검에서 CDP·Chrome 을 실제로 띄우지 않는다(서버에서 D1·D3 이 Chrome 을 열지 않게)
BAD_PROFILE = os.path.join(str(HERE), "selfcheck_flyer_tistory.py", "no-profile")
try:
    sres = T.check_session(BAD_PROFILE, cdp_url="http://127.0.0.1:1", timeout_ms=1500)
    check("D1 check_session — CDP 없음·launch 실패에도 예외 없이 dict · ok False · reason 있음",
          isinstance(sres, dict) and sres.get("ok") is False and bool(sres.get("reason")))
except Exception as e:  # noqa: BLE001
    check("D1 check_session — CDP 없음·launch 실패에도 예외 없이 dict · ok False · reason 있음", False, repr(e))
_seq = {"n": 0}


def _fake_http(url, code):
    def _f(u):
        _seq["n"] += 1
        return code if isinstance(code, int) else code(_seq["n"], u)
    return _f


try:
    hv_ok = T._verify_http("https://commadealnote.tistory.com/9", http_get=_fake_http("", lambda n, u: 500 if n == 1 else 200),
                           attempts=2, delay_s=0)
    hv_bad = T._verify_http("https://commadealnote.tistory.com/9", http_get=_fake_http("", 404), attempts=2, delay_s=0)
    st0 = T._http_status("https://x", http_get=lambda u: (_ for _ in ()).throw(RuntimeError("boom")))
    check("D2 _verify_http — 첫 500 뒤 200 → ok True · 계속 404 → ok False status 404 · http_get 예외 → _http_status 0",
          hv_ok.get("ok") is True and hv_ok.get("status") == 200
          and hv_bad.get("ok") is False and hv_bad.get("status") == 404 and st0 == 0, (hv_ok, hv_bad, st0))
except Exception as e:  # noqa: BLE001
    check("D2 _verify_http — 첫 500 뒤 200 → ok True · 계속 404 → ok False status 404 · http_get 예외 → _http_status 0", False, repr(e))
try:
    _m = T.publish_tistory({"title": "t", "body_html": "<p>#ad</p>", "tags": []}, {"tracking_url": ""},
                           profile_dir=BAD_PROFILE, cdp_url="http://127.0.0.1:1",
                           timeout_ms=1500, mode="public")
    check("D3 publish_tistory — playwright/실패에도 예외 없이 dict · ok False · reason · url 없음 (posted 기록으로 이어지지 않음 · Chrome 미기동)",
          isinstance(_m, dict) and _m.get("ok") is False and bool(_m.get("reason")) and not _m.get("url"))
except Exception as e:  # noqa: BLE001
    check("D3 publish_tistory — playwright/실패에도 예외 없이 dict · ok False · reason · url 없음 (posted 기록으로 이어지지 않음 · Chrome 미기동)", False, repr(e))


try:
    _vp = {
        "num": T._valid_post_url("https://commadealnote.tistory.com/1"),
        "entry": T._valid_post_url("https://commadealnote.tistory.com/entry/ski-deal"),
        "home": T._valid_post_url("https://commadealnote.tistory.com/"),
        "home2": T._valid_post_url("https://commadealnote.tistory.com"),
        "manage": T._valid_post_url("https://commadealnote.tistory.com/manage/posts/"),
        "otherhost": T._valid_post_url("https://otherblog.tistory.com/1"),
        "evil": T._valid_post_url("https://commadealnote.tistory.com.evil.com/1"),
        "empty": T._valid_post_url(""),
    }
    check("D4 _valid_post_url — 글 URL(/1 · /entry/…)만 True · 홈·관리·타 호스트·유사 도메인·빈 값 False",
          _vp["num"] is True and _vp["entry"] is True and _vp["home"] is False and _vp["home2"] is False
          and _vp["manage"] is False and _vp["otherhost"] is False and _vp["evil"] is False and _vp["empty"] is False, _vp)
except Exception as e:  # noqa: BLE001
    check("D4 _valid_post_url — 글 URL(/1 · /entry/…)만 True · 홈·관리·타 호스트·유사 도메인·빈 값 False", False, repr(e))


# ---------------------------------------------------------------- D5~D9 TS-3 /manage/posts/ 목록 추출
T_TITLE = "비발디파크 스노위랜드·오션월드 패밀리 3인권 (~2027.03.01)"
_U2 = "https://commadealnote.tistory.com/2"
_U1 = "https://commadealnote.tistory.com/1"
try:
    rows_ok = [{"href": _U2, "title": T_TITLE}, {"href": _U1, "title": "휘닉스파크 블루캐니언 워터파크 대인권 (~2027.03.31)"}]
    pick_ok = T._pick_manage_post_url(rows_ok, T_TITLE)
    pick_ws = T._pick_manage_post_url([{"href": _U2, "title": "  " + T_TITLE.replace(" ", "  ") + " "}], T_TITLE)
    pick_miss = T._pick_manage_post_url(rows_ok, "다른 제목")
    pick_dup = T._pick_manage_post_url(rows_ok + [{"href": "https://commadealnote.tistory.com/3", "title": T_TITLE}], T_TITLE)
    pick_empty_title = T._pick_manage_post_url(rows_ok, "")
    pick_bad_href = T._pick_manage_post_url([{"href": "https://commadealnote.tistory.com/manage/posts/", "title": T_TITLE},
                                             {"href": "https://otherblog.tistory.com/2", "title": T_TITLE}], T_TITLE)
    pick_not_list = T._pick_manage_post_url(None, T_TITLE)
    check("D5 _pick_manage_post_url — 최상단(최신) 행 제목 정확 일치 → 그 글 URL · 공백 정규화 일치 허용",
          pick_ok == _U2 and pick_ws == _U2, (pick_ok, pick_ws))
    check("D6 _pick_manage_post_url — 제목 불일치·같은 제목 중복·빈 제목·비정상 URL 만 있는 목록·None → '' (fail-closed)",
          pick_miss == "" and pick_dup == "" and pick_empty_title == "" and pick_bad_href == "" and pick_not_list == "", 
          (pick_miss, pick_dup, pick_empty_title, pick_bad_href, pick_not_list))
    check("D7 _is_manage_posts_url — /manage/posts · /manage/posts/ · ?visibility=all 쿼리만 True · 글 URL·에디터·타 호스트·빈 값 False",
          T._is_manage_posts_url("https://commadealnote.tistory.com/manage/posts/") is True
          and T._is_manage_posts_url("https://commadealnote.tistory.com/manage/posts") is True
          and T._is_manage_posts_url("https://commadealnote.tistory.com/manage/posts/?visibility=all") is True
          and T._is_manage_posts_url(_U2) is False
          and T._is_manage_posts_url("https://commadealnote.tistory.com/manage/newpost/?type=post") is False
          and T._is_manage_posts_url("https://otherblog.tistory.com/manage/posts/") is False
          and T._is_manage_posts_url("") is False)
except Exception as e:  # noqa: BLE001
    check("D5 _pick_manage_post_url — 최상단(최신) 행 제목 정확 일치 → 그 글 URL · 공백 정규화 일치 허용", False, repr(e))
    check("D6 _pick_manage_post_url — 제목 불일치·같은 제목 중복·빈 제목·비정상 URL 만 있는 목록·None → '' (fail-closed)", False, repr(e))
    check("D7 _is_manage_posts_url — /manage/posts · /manage/posts/ · ?visibility=all 쿼리만 True · 글 URL·에디터·타 호스트·빈 값 False", False, repr(e))


class _FakePage:
    """_wait_post_url 테스트용 — 실제 브라우저 없이 url·evaluate 응답만 흉내."""
    def __init__(self, url, eval_seq=None, raise_first=0):
        self.url = url
        self.eval_seq = list(eval_seq or [])
        self.eval_calls = 0
        self.waits = 0
        self.raise_first = int(raise_first)

    def wait_for_timeout(self, ms):
        self.waits += 1

    def evaluate(self, js, *a):
        self.eval_calls += 1
        if self.eval_calls <= self.raise_first:
            raise RuntimeError("Execution context was destroyed")
        if not self.eval_seq:
            return None
        if len(self.eval_seq) > 1:
            return self.eval_seq.pop(0)
        return self.eval_seq[0]


try:
    _direct = T._wait_post_url(_FakePage(_U2), timeout_s=0.2, title=T_TITLE)
    _mp = T._wait_post_url(_FakePage("https://commadealnote.tistory.com/manage/posts/", [rows_ok]), timeout_s=0.2, title=T_TITLE)
    _mp_q = T._wait_post_url(_FakePage("https://commadealnote.tistory.com/manage/posts/?visibility=all", [rows_ok]),
                             timeout_s=0.2, title=T_TITLE)
    check("D8 _wait_post_url — ⑴ 글 URL 로 바로 이동 → 그 URL(종전 동작) ⑵ /manage/posts/ 이동 → 목록 최상단 제목 일치 행의 글 링크 추출(쿼리 URL 포함)",
          _direct == _U2 and _mp == _U2 and _mp_q == _U2, (_direct, _mp, _mp_q))
    stale = [{"href": _U1, "title": "휘닉스파크 블루캐니언 워터파크 대인권 (~2027.03.31)"}]
    _poll_page = _FakePage("https://commadealnote.tistory.com/manage/posts/", [stale, rows_ok])
    _poll = T._wait_post_url(_poll_page, timeout_s=1.5, title=T_TITLE)
    _nohit_page = _FakePage("https://commadealnote.tistory.com/manage/posts/", [stale])
    _nohit = T._wait_post_url(_nohit_page, timeout_s=0.05, title=T_TITLE)
    _notitle = T._wait_post_url(_FakePage("https://commadealnote.tistory.com/manage/posts/", [rows_ok]), timeout_s=0.05, title="")
    _dupp = T._wait_post_url(_FakePage("https://commadealnote.tistory.com/manage/posts/",
                                       [rows_ok + [{"href": "https://commadealnote.tistory.com/3", "title": T_TITLE}]]),
                             timeout_s=0.05, title=T_TITLE)
    check("D9 _wait_post_url — 목록이 아직 갱신 전이면 다음 폴링에 일치 행 추출 · 끝내 불일치·빈 제목·제목 중복 → '' (fail-closed · posted 기록 금지)",
          _poll == _U2 and _poll_page.eval_calls >= 2 and _nohit == "" and _notitle == "" and _dupp == "",
          (_poll, _poll_page.eval_calls, _nohit, _notitle, _dupp))
except Exception as e:  # noqa: BLE001
    check("D8 _wait_post_url — ⑴ 글 URL 로 바로 이동 → 그 URL(종전 동작) ⑵ /manage/posts/ 이동 → 목록 최상단 제목 일치 행의 글 링크 추출(쿼리 URL 포함)", False, repr(e))
    check("D9 _wait_post_url — 목록이 아직 갱신 전이면 다음 폴링에 일치 행 추출 · 끝내 불일치·빈 제목·제목 중복 → '' (fail-closed · posted 기록 금지)", False, repr(e))


try:
    _top_bad = T._pick_manage_post_url(
        [{"href": "https://commadealnote.tistory.com/manage/posts/", "title": T_TITLE},
         {"href": _U1, "title": T_TITLE}], T_TITLE)
    _top_bad2 = T._pick_manage_post_url(
        [{"href": "https://otherblog.tistory.com/9", "title": T_TITLE},
         {"href": _U1, "title": T_TITLE}], T_TITLE)
    _top_only_bad = T._pick_manage_post_url(
        [{"href": "https://commadealnote.tistory.com/", "title": T_TITLE},
         {"href": _U1, "title": "다른 제목"}], T_TITLE)
    check("D10 _pick_manage_post_url — 최상단 확정이 URL 필터보다 먼저: 최상단 비정상 URL + 두 번째 행 같은 제목 일치 → '' (두 번째 옛 글을 최상단으로 끌어올리지 않음)",
          _top_bad == "" and _top_bad2 == "" and _top_only_bad == "", (_top_bad, _top_bad2, _top_only_bad))
except Exception as e:  # noqa: BLE001
    check("D10 _pick_manage_post_url — 최상단 확정이 URL 필터보다 먼저: 최상단 비정상 URL + 두 번째 행 같은 제목 일치 → '' (두 번째 옛 글을 최상단으로 끌어올리지 않음)", False, repr(e))

try:
    _ex_page = _FakePage("https://commadealnote.tistory.com/manage/posts/", [rows_ok], raise_first=1)
    _ex_pick = T._wait_post_url(_ex_page, timeout_s=1.5, title=T_TITLE)
    _ex_always = _FakePage("https://commadealnote.tistory.com/manage/posts/", [rows_ok], raise_first=10 ** 9)
    _ex_none = T._wait_post_url(_ex_always, timeout_s=0.05, title=T_TITLE)
    check("D11 _wait_post_url — evaluate 예외(이동 중 실행 컨텍스트 소멸 등) → 예외가 밖으로 새지 않고 다음 폴링 재시도로 추출 · 계속 실패하면 '' (fail-closed)",
          _ex_pick == _U2 and _ex_page.eval_calls >= 2 and _ex_none == "" and _ex_always.eval_calls >= 1,
          (_ex_pick, _ex_page.eval_calls, _ex_none, _ex_always.eval_calls))
except Exception as e:  # noqa: BLE001
    check("D11 _wait_post_url — evaluate 예외(이동 중 실행 컨텍스트 소멸 등) → 예외가 밖으로 새지 않고 다음 폴링 재시도로 추출 · 계속 실패하면 '' (fail-closed)", False, repr(e))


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
