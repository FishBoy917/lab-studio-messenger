# -*- coding: utf-8 -*-
"""selfcheck_post_switches.py — 게시 스위치(post.switches) 자체 점검 (2026-12-26 CS · DB·네트워크 없음).

검사
 1) mw_settings.post_switch_state — 'on'/'off'/'unknown' 3상태 · post_switch(fail-closed) · 캐시 1회
 2) mw_a1_followup — _run_approved 스위치 게이트 · _hold_due_publish(예약 공개 보류) · _resume_held_publish(재개)
    · _sync_publish_hold 3상태(unknown 이면 아무것도 안 건드림) · 고정댓글 게이트(소스)
 3) mw_sns_post — post_pending_sns 스위치 OFF 게이트(소스) · mw_routine_handlers 뉴스 키 보존(소스)
 4) 관제실 UI — 설정 탭 폐기 · 진행현황 숨김 · #mp4 3D 스위치 2개(판정 규칙은 워커와 동일) (소스)
통과 → SELFCHECK OK N/N · exit 0
"""
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_settings as S  # noqa: E402
import mw_a1_followup as F  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def sw_rows(value):
    return [{"key": "post.switches", "value": value}]


class SetDB:
    """lab_settings 응답용 가짜 DB."""

    def __init__(self, rows=None, boom=False):
        self.rows = rows or []
        self.boom = boom
        self.calls = 0

    def q(self, sql):
        self.calls += 1
        if self.boom:
            raise RuntimeError("lab_settings down")
        return [{"rows": self.rows}]


class HoldDB:
    """mp4_reviews 조회 · lab_settings · update 를 기록하는 가짜 DB."""

    def __init__(self, review_rows=None, switches=None, boom=False):
        self.review_rows = review_rows or []
        self.switches = switches if switches is not None else []
        self.boom = boom
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            if self.boom:
                raise RuntimeError("lab_settings down")
            return [{"rows": self.switches}]
        if "from public.mp4_reviews" in sql:
            return [{"rows": json.dumps(self.review_rows, ensure_ascii=False)}]
        if sql.startswith("update public.mp4_reviews"):
            return [{"id": "x"}]
        return []


FAR = "2099-01-01T10:00:00+09:00"
FAR_UTC = "2099-01-01T01:00:00Z"
PAST = "2020-01-01T10:00:00+09:00"
PAST_UTC = "2020-01-01T01:00:00Z"


def full_status(**kw):
    st = {"privacyStatus": "private", "publishAt": FAR_UTC, "embeddable": True, "license": "youtube",
          "publicStatsViewable": True, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    st.update(kw)
    return st


try:
    # ------------------------------------------------------------ 1) mw_settings — 3상태 + post_switch
    S.clear_cache()
    db0 = SetDB([])
    check("post_switch_state: 키 없음 → 'on' · post_switch True",
          S.post_switch_state(db0, "video") == "on" and S.post_switch(db0, "sns") is True)
    check("post_switch: 60초 캐시 1회 조회", db0.calls == 1, f"calls={db0.calls}")

    S.clear_cache()
    db1 = SetDB(sw_rows({"video": True, "sns": False}))
    check("post_switch_state: true/false 그대로",
          S.post_switch_state(db1, "video") == "on" and S.post_switch_state(db1, "sns") == "off")

    S.clear_cache()
    db2 = SetDB(sw_rows(json.dumps({"video": False, "sns": True})))
    check("post_switch_state: 문자열 JSON 도 읽는다",
          S.post_switch_state(db2, "video") == "off" and S.post_switch_state(db2, "sns") == "on")

    S.clear_cache()
    db3 = SetDB(sw_rows({"video": False}))
    check("post_switch_state: 이름 누락은 'on'",
          S.post_switch_state(db3, "video") == "off" and S.post_switch_state(db3, "sns") == "on")

    S.clear_cache()
    db4 = SetDB(sw_rows({"video": "yes", "sns": 1}))
    check("post_switch_state: 이상한 값(true 외) → 'off'",
          S.post_switch_state(db4, "video") == "off" and S.post_switch_state(db4, "sns") == "off")

    S.clear_cache()
    db5 = SetDB(sw_rows("oops"))
    check("post_switch_state: 깨진 문자열 → 'off'", S.post_switch_state(db5, "video") == "off")

    S.clear_cache()
    db6 = SetDB(sw_rows([1, 2]))
    check("post_switch_state: 객체 아님(list) → 'off'", S.post_switch_state(db6, "video") == "off")

    S.clear_cache()
    db7 = SetDB(boom=True)
    check("post_switch_state: DB 오류 → 'unknown' · post_switch False(fail-closed)",
          S.post_switch_state(db7, "video") == "unknown" and S.post_switch(db7, "video") is False
          and S.post_switch(db7, "sns") is False)

    S.clear_cache()
    check("post_switch_state: db None → 'unknown' · post_switch False",
          S.post_switch_state(None, "video") == "unknown" and S.post_switch(None, "video") is False)

    S.clear_cache()
    check("get_setting 기존 동작 유지(없으면 default)", S.get_setting(SetDB(boom=True), "news.max_per_run", 1) == 1)

    # ------------------------------------------------------------ 2) mw_a1_followup — 업로드 게이트
    S.clear_cache()
    db_off = HoldDB(review_rows=[], switches=sw_rows({"video": False, "sns": True}))
    n_off = F._run_approved(db_off)
    check("_run_approved: 영상 게시 OFF → 업로드 0 · mp4_reviews 조회 전에 멈춤",
          n_off == 0 and not any("from public.mp4_reviews" in s for s in db_off.sqls), f"n={n_off}")

    S.clear_cache()
    db_on = HoldDB(review_rows=[], switches=sw_rows({"video": True, "sns": False}))
    n_on = F._run_approved(db_on)
    check("_run_approved: 영상 게시 ON → 예전처럼 승인 목록 조회로 들어감",
          n_on == 0 and any("from public.mp4_reviews" in s for s in db_on.sqls), f"n={n_on}")

    S.clear_cache()
    db_err = HoldDB(review_rows=[], boom=True)
    check("_run_approved: 스위치 읽기 실패(unknown) → 못 읽음과 같게 보류(fail-closed) · mp4 조회 전 멈춤",
          F._run_approved(db_err) == 0 and not any("from public.mp4_reviews" in s for s in db_err.sqls))
    src_ra = inspect.getsource(F._run_approved)
    check("_run_approved 소스: post_switch(db, \"video\") 게이트", 'post_switch(db, "video")' in src_ra)
    src_tf = inspect.getsource(F.tick_followup)
    check("tick_followup 소스: _sync_publish_hold(db) 호출", "_sync_publish_hold(db)" in src_tf)
    check("tick_followup 소스: 고정댓글도 영상 게시 스위치 ON 일 때만(if post_switch(db, \"video\"):)",
          'if post_switch(db, "video"):' in src_tf and "post_due_pinned_comments(db)" in src_tf)
    src_sync = inspect.getsource(F._sync_publish_hold)
    check("_sync_publish_hold 소스: 3상태 — off→보류 · on→재개 · 그 외(unknown)→아무것도 안 함",
          'post_switch_state(db, "video")' in src_sync and 'st == "off"' in src_sync and 'st == "on"' in src_sync
          and src_sync.rstrip().endswith("return 0"))

    # ------------------------------------------------------------ 2-b) 3상태 — unknown 이면 예약 공개를 건드리지 않는다
    calls = {"get": 0, "set": []}
    orig = (F._yt_sw_token, F._yt_sw_get, F._yt_sw_set)
    try:
        F._yt_sw_token = lambda ch: "tok-" + ch
        F._yt_sw_get = lambda vid, tok: (calls.__setitem__("get", calls["get"] + 1) or full_status())
        F._yt_sw_set = lambda vid, tok, st, publish_at="": (calls["set"].append((vid, publish_at, st)) or {"id": vid})

        S.clear_cache()
        db_unk = HoldDB(review_rows=[{"id": "u1", "channel": "comma", "upload_video_id": "VIDU",
                                      "meta": {"publish_at": FAR, "publish_at_utc": FAR_UTC}}], boom=True)
        n_unk = F._sync_publish_hold(db_unk)
        check("_sync_publish_hold unknown(읽기 실패): 보류·재개 둘 다 안 함 — YouTube 호출 0 · mp4_reviews 조회 0",
              n_unk == 0 and calls["get"] == 0 and len(calls["set"]) == 0
              and not any("from public.mp4_reviews" in s for s in db_unk.sqls), f"n={n_unk}")

        # -------------------------------------------------------- 2-c) 예약 공개 보류 (명시적 OFF)
        FAKE_UP = {"id": "aaaa1111-0000-0000-0000-000000000000", "channel": "comma", "title": "t",
                   "upload_video_id": "VID1",
                   "meta": {"publish_at": FAR, "publish_at_utc": FAR_UTC, "pinned_pending": True}}
        calls["set"].clear()
        S.clear_cache()
        dbh = HoldDB(review_rows=[FAKE_UP], switches=sw_rows({"video": False}))
        n = F._sync_publish_hold(dbh)
        upd_sql = "\n".join(s for s in dbh.sqls if s.startswith("update public.mp4_reviews"))
        check("OFF 보류: publish_at 인자 빈 값으로 update 호출", n == 1 and len(calls["set"]) == 1
              and calls["set"][0][1] == "" and calls["set"][0][0] == "VID1")
        check("OFF 보류: meta publish_hold held · 고정댓글 필드는 건드리지 않는다(게이트가 막음)",
              '"publish_hold": "held"' in upd_sql and '"publish_hold_prev_at"' in upd_sql
              and '"pinned_pending"' not in upd_sql and '"pinned_hold"' not in upd_sql, upd_sql[:200])

        calls["set"].clear()
        F._yt_sw_get = lambda vid, tok: {"privacyStatus": "public"}
        S.clear_cache()
        dbm = HoldDB(review_rows=[FAKE_UP], switches=sw_rows({"video": False}))
        n = F._sync_publish_hold(dbm)
        check("OFF 보류: 이미 공개된 영상은 되돌리지 않고 missed 표시",
              n == 0 and not calls["set"] and any('"publish_hold": "missed"' in s for s in dbm.sqls))

        calls["set"].clear()
        F._yt_sw_get = lambda vid, tok: {"privacyStatus": "private", "publishAt": FAR_UTC}
        S.clear_cache()
        dbk = HoldDB(review_rows=[FAKE_UP], switches=sw_rows({"video": False}))
        n = F._sync_publish_hold(dbk)
        check("OFF 보류: 필수 3필드(embeddable·license·publicStatsViewable)가 빠지면 쓰지 않고 건너뜀",
              n == 0 and not calls["set"])

        # 필수 보완 1 — boolean 2필드(selfDeclaredMadeForKids·containsSyntheticMedia)는 응답에 없어도 건너뛰지 않는다
        calls["set"].clear()
        F._yt_sw_get = lambda vid, tok: {"privacyStatus": "private", "publishAt": FAR_UTC,
                                         "embeddable": True, "license": "youtube", "publicStatsViewable": True}
        S.clear_cache()
        dbb = HoldDB(review_rows=[FAKE_UP], switches=sw_rows({"video": False}))
        n = F._sync_publish_hold(dbb)
        check("OFF 보류: boolean 2필드가 응답에 없어도 건너뛰지 않고 보류한다(무음 실패 없음)",
              n == 1 and len(calls["set"]) == 1)

        # 예약 시각이 이미 지난 행 · 형식이 깨진 행은 건드리지 않는다 (SQL 캐스트 없이 파이썬에서 판정)
        calls["set"].clear()
        F._yt_sw_get = lambda vid, tok: full_status()
        PAST_ROW = dict(FAKE_UP, id="past-1", meta={"publish_at": PAST, "publish_at_utc": PAST_UTC})
        BAD_ROW = dict(FAKE_UP, id="bad-1", meta={"publish_at": "not-a-date", "publish_at_utc": ""})
        S.clear_cache()
        dbx = HoldDB(review_rows=[PAST_ROW, BAD_ROW], switches=sw_rows({"video": False}))
        n = F._sync_publish_hold(dbx)
        check("OFF 보류: 지난 예약·형식 깨진 publish_at 행은 건너뜀(예외 없음)", n == 0 and not calls["set"])
        check("OFF 보류 SQL: timestamptz 캐스트 없이 형식 가드(~ '^[0-9]{4}-...')만",
              any("from public.mp4_reviews" in s and "(meta->>'publish_at')::timestamptz" not in s
                  and "~ '^[0-9]{4}" in s for s in dbx.sqls))

        # -------------------------------------------------------- 2-d) 예약 공개 재개 (ON · 원래 시각이 남음)
        calls["set"].clear()
        F._yt_sw_get = lambda vid, tok: {"privacyStatus": "private", "embeddable": True, "license": "youtube",
                                          "publicStatsViewable": True, "selfDeclaredMadeForKids": False,
                                          "containsSyntheticMedia": True}
        HELD = {"id": "bbbb2222-0000-0000-0000-000000000000", "channel": "comma", "title": "t", "slot_key": "night-1",
                "upload_video_id": "VID2",
                "meta": {"publish_at": FAR, "publish_at_utc": FAR_UTC, "publish_hold": "held",
                         "pinned_pending": True, "comment_id": ""}}
        S.clear_cache()
        dbr = HoldDB(review_rows=[HELD], switches=sw_rows({"video": True}))
        n = F._sync_publish_hold(dbr)
        upd_sql = "\n".join(s for s in dbr.sqls if s.startswith("update public.mp4_reviews"))
        check("ON 재개: 남은 원래 시각 그대로 publishAt 복원",
              n == 1 and len(calls["set"]) == 1 and calls["set"][0][1] == FAR_UTC)
        check("ON 재개: publish_hold 비움 · 고정댓글 예약 시각 = 새 공개(UTC)+1분",
              '"publish_hold": ""' in upd_sql and '"pinned_due_at": "2099-01-01T01:01:00Z"' in upd_sql, upd_sql[:240])

        # -------------------------------------------------------- 2-e) 예약 시각이 지났으면 새 시각(지금+30분)
        calls["set"].clear()
        PAST_HELD = dict(HELD, meta=dict(HELD["meta"], publish_at=PAST, publish_at_utc=PAST_UTC))
        S.clear_cache()
        dbp = HoldDB(review_rows=[PAST_HELD], switches=sw_rows({"video": True}))
        n = F._sync_publish_hold(dbp)
        upd_sql = "\n".join(s for s in dbp.sqls if s.startswith("update public.mp4_reviews"))
        m = re.search(r'"publish_at_utc": "([^"]+)"', upd_sql)
        delta_ok = False
        if m:
            got = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            gap = (got - datetime.now(timezone.utc)).total_seconds()
            delta_ok = 29 * 60 <= gap <= 31 * 60
        check("ON 재개: 원래 시각이 지났으면 지금+30분 새 예약", n == 1 and len(calls["set"]) == 1
              and calls["set"][0][1] == (m.group(1) if m else "") and delta_ok, str(m.group(1) if m else ""))
    finally:
        F._yt_sw_token, F._yt_sw_get, F._yt_sw_set = orig
        S.clear_cache()

    # ------------------------------------------------------------ 2-f) _yt_sw_set 본문 (urllib 만 가짜로)
    import urllib.request as _ur
    sent = []

    class _Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    orig_open = _ur.urlopen
    try:
        _ur.urlopen = lambda req, timeout=30: (sent.append(json.loads(req.data.decode("utf-8"))) or _Resp(b'{"id":"VID"}'))
        F._yt_sw_set("VID", "tok", full_status())
        F._yt_sw_set("VID", "tok", {"privacyStatus": "private", "embeddable": True, "license": "youtube",
                                     "publicStatsViewable": True, "selfDeclaredMadeForKids": False,
                                     "containsSyntheticMedia": True}, publish_at=FAR_UTC)
    finally:
        _ur.urlopen = orig_open
    b0 = sent[0]["status"] if sent else {}
    b1 = sent[1]["status"] if len(sent) > 1 else {}
    check("_yt_sw_set 취소 본문: privacyStatus private + 필수 3필드 · publishAt 없음 · boolean 2필드는 싣지 않음",
          len(sent) == 2 and sent[0].get("id") == "VID" and b0.get("privacyStatus") == "private"
          and "publishAt" not in b0 and all(k in b0 for k in F._YT_SW_KEEP)
          and not any(k in b0 for k in F._YT_SW_BOOL), str(b0)[:220])
    check("_yt_sw_set 재개 본문: publishAt 실림 + 필수 3필드 · boolean 2필드 없음",
          b1.get("privacyStatus") == "private" and b1.get("publishAt") == FAR_UTC
          and all(k in b1 for k in F._YT_SW_KEEP) and not any(k in b1 for k in F._YT_SW_BOOL), str(b1)[:220])

    # ------------------------------------------------------------ 3) mw_sns_post · 뉴스 키 보존 (소스)
    sns_src = rd("worker/mw_sns_post.py")
    check("mw_sns_post: post_switch(db, \"sns\") 게이트", 'post_switch(db, "sns")' in sns_src and "if not sns_on:" in sns_src)
    check("mw_sns_post: OFF 면 카드뉴스 캐러셀(_meta_tick)도 건너뜀", "if sns_on:\n        _meta_tick(db, now)" in sns_src)
    check("mw_sns_post: AI 1차 검수(pending)는 스위치와 무관하게 계속",
          "if not sns_on:\n            return 0\n        rows = db.q(approved_sql(run_date))" in sns_src)
    rh = rd("worker/mw_routine_handlers.py")
    check("뉴스 키 보존 — handle_news 가 news.max_per_run · news.channels 를 그대로 읽는다",
          'get_setting(db, "news.max_per_run"' in rh and 'get_setting(db, "news.channels"' in rh)

    # ------------------------------------------------------------ 4) 관제실 UI (소스)
    tabs = rd("js/tabs.js")
    idx = rd("index.html")
    mp4 = rd("js/mp4-review.js")
    css = rd("css/styles.css")
    check("tabs.js: 설정 탭 코드 제거(renderSettings·settings 없음)", "renderSettings" not in tabs and '"settings"' not in tabs)
    check("tabs.js: 진행현황 숨김 플래그 · TABS 조건부(추적 코드는 유지)",
          "progress: false" in tabs and '"mp4", ...(TAB_FLAGS.progress ? ["progress"] : []),' in tabs
          and "import { renderProgress } from './progress.js?v=3';" in tabs
          and 'if (state.tab === "progress") renderProgress();' in tabs)
    check("index.html: 설정 버튼·섹션 삭제", "tab-btn-settings" not in idx and "tab-settings" not in idx and "settings-root" not in idx)
    check("index.html: 진행현황 버튼 hidden data-feature=progress",
          'data-tab="progress" hidden data-feature="progress"' in idx)
    check("index.html: #mp4 결재 헤더에 스위치 자리 #mp4-switches", 'id="mp4-switches"' in idx
          and idx.find('id="mp4-switches"') < idx.find('id="mp4-refresh"'))
    check("mp4-review.js: 스위치 2종 로드·그리기·저장(DB 재읽기·1분 안내)", all(x in mp4 for x in (
        "SWITCH_KEY = 'post.switches'", "영상 게시", "SNS 게시", "loadSwitches", "paintSwitches", "toggleSwitch",
        "role=\"switch\"", "lab_setting_save", "await loadSwitches()", "1분 안에 반영돼요", "swWaitSns")))
    check("mp4-review.js: 판정 규칙이 워커와 같다 — null/없음만 켜짐 · x === true 만 켜짐",
          "function swPick(x) { return (x === undefined || x === null) ? true : x === true; }" in mp4
          and "if (typeof v !== 'object' || Array.isArray(v)) return { video: false, sns: false };" in mp4
          and "catch (_) { return { video: false, sns: false }; }" in mp4
          and "20초 안에 반영" not in mp4)
    check("mp4-review.js: 15초 갱신·새로고침에도 스위치 다시 읽기",
          "loadSnsReview(true);\n    loadSwitches(true);\n  }, 15000);" in mp4
          and "loadSnsReview(); loadSwitches(true); });" in mp4)
    check("styles.css: 딸깍 토글 스위치 스타일(.mp4-sw · on/off · active · disabled · dark)",
          all(x in css for x in (".mp4-sw {", ".mp4-sw.on {", ".mp4-sw:active:not(:disabled)",
                                 ".mp4-sw:disabled {", '[data-theme="dark"] .mp4-sw.on')))
    check("mp4-review.js: 딸깍 토글 — 짧은 상태(켜짐/꺼짐)·상세는 title·aria-label·대문 카드 잔존 0",
          '<span class="mp4-sw-track" aria-hidden="true"><i></i></span>' in mp4
          and " title=\"' + esc(d.label + ' — ' + hint) + '\" aria-label=\"' + esc(d.label + ' — ' + hint) + '\"" in mp4
          and "mp4-sw-h" not in mp4)
    check("mp4-review.js: esc() 가 큰따옴표·작은따옴표까지 이스케이프(속성 안전)",
          "replace(/\"/g, '&quot;')" in mp4.split('function esc(s) {', 1)[1][:260]
          and "replace(/'/g, '&#39;')" in mp4.split('function esc(s) {', 1)[1][:260])
    check("styles.css: 딸깍 토글 pill(.mp4-sw-track 42×24 · 흰 노브 i · on 초록 · OFF 회색 · 터치영역/감속)",
          ".mp4-sw .mp4-sw-track {" in css and ".mp4-sw .mp4-sw-track i {" in css
          and ".mp4-sw.on .mp4-sw-track {" in css and ".mp4-sw.on .mp4-sw-track i {" in css
          and "width: 42px; height: 24px;" in css
          and ".mp4-sw::before {" in css and "prefers-reduced-motion: reduce" in css)
    check("캐시 버프: styles 20 · main 77 · tabs 20 · mp4-review 18",
          "css/styles.css?v=20" in idx and "./js/main.js?v=77" in idx
          and "from './mp4-review.js?v=18'" in tabs
          and "import { setTab } from './tabs.js?v=20';" in rd("js/auth.js")
          and "from'./tabs.js?v=20'" in rd("js/notify.js"))

except Exception as exc:  # noqa: BLE001
    check("run", False, f"{type(exc).__name__}: {exc}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED) - len(fails)}/{len(CHECKED)}")

