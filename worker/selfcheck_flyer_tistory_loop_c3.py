# -*- coding: utf-8 -*-
"""selfcheck_flyer_tistory_loop_c3.py — 2027-01-02 C-3 자체점검: flyer_tistory 배정 전건 순차 발행.

DB·네트워크·Playwright 없음(주입 함수·스텁). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 정적 — 최대 4건(TISTORY_MAX_ITEMS) · today_items limit 4 · 간격 2분 · 타임아웃 08:18 · 슬롯 07:55~08:35
  B 정상 4건 — 계획된 순서대로 4건 모두 게시 · 건당 실측 2분25초면 추가 sleep 0 · done · posted 4
  C 빠른 건(20초) — 직전 건 시작 뒤 2분 미만이면 부족분만 sleep(100초) · 다음 건 시작이 2분 뒤
  D 건별 실패 격리 — 1번 게이트 차단(skipped) · 2번 발행 실패(partial) · 3번 성공 → 다음 건 계속 · partial · 건수 기록
  E 계정 단위 실패(429) — 루프 즉시 중단 · 잔여 N건 · 경고 1건 · partial
  F 타임아웃 08:18 — 넘으면 다음 건을 건드리지 않고 중단 · 잔여 N건(08:18 타임아웃) · partial
  G 간격 sleep 이 타임아웃을 넘기면 sleep 없이 중단
  H 슬롯 밖 수동 실행(13:00) — 시간 가드 없음 · 전건 처리
  I _account_failure 분류 — 세션·429·레이트리밋·#368·spam True / selector·url_not_found·404 False
"""
import os
import sys
import tempfile
import shutil
from datetime import datetime, timedelta
from pathlib import Path

try:  # cp949 콘솔·파이프에서도 깨지지 않게 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_flyer_gate as G  # noqa: E402
import mw_flyer_hub as HUB  # noqa: E402
import mw_flyer_publish as PUB  # noqa: E402
import mw_flyer_store as STORE  # noqa: E402
import mw_flyer_tistory as T  # noqa: E402
from mw_core import KST  # noqa: E402

# ====================================================================== A. 정적
src = (HERE / "mw_flyer_tistory.py").read_text(encoding="utf-8")
check("A1 상수 — TISTORY_MAX_ITEMS 4 · GAP 120 · DEADLINE 08:18(498) · SLOT 07:55(475)~08:35(515)",
      T.TISTORY_MAX_ITEMS == 4 and T.TISTORY_GAP_SECONDS == 120 and T.TISTORY_DEADLINE_HOUR_MIN == 8 * 60 + 18
      and T.TISTORY_SLOT_START_MIN == 7 * 60 + 55 and T.TISTORY_SLOT_GRACE_END_MIN == 8 * 60 + 35)
check("A2 today_items — limit TISTORY_MAX_ITEMS(4) · 예전 limit 1 제거",
      'limit " + str(int(TISTORY_MAX_ITEMS))' in src and "order by created_at asc limit 1)" not in src)
check("A3 run_tistory — for 루프 전건 · clock_func/sleep_func 주입 · 잔여/중단 기록",
      "for idx, item in enumerate(items):" in src and "clock_func=None, sleep_func=None" in src
      and "잔여 {remaining}건" in src and "08:18 타임아웃" in src and "계정 단위 실패로 중단" in src)
check("A4 루프 끝 evidence — posted·failed·skipped·remaining·aborted·items", all(
    k in src for k in ('ev["posted"]', 'ev["failed"]', 'ev["skipped"]', 'ev["remaining"]', 'ev["aborted"]', 'ev["items"]')))

# ====================================================================== 스텁
ITEMS = [{"id": "f%d" % i, "hub_slug": "partner-test-%d" % i, "partner": "coupang_travel", "platform": "coupang",
          "platform_label": "쿠팡트래블", "title": "테스트 특가 %d" % i, "body_facts": ["사실 %d" % i],
          "card_path": "hub-img/affiliate/partner-test-%d-info-card.png" % i,
          "tracking_url": "https://link.coupang.com/a/t%d" % i, "as_of": "2027-01-02", "valid_until": "2027-02-28",
          "season_reason": "겨울", "deliver_channel": "tistory", "assigned_on": "2027-01-03", "status": "draft",
          "raw": {}} for i in range(1, 5)]

ITEMS_BY_ID = {it["id"]: it for it in ITEMS}
SAVED = set()
JTMP = tempfile.mkdtemp(prefix="c3_journal_")
STATE = {"gate": {}, "assets": {}, "publish": {}, "sns": {}, "card": {}}
CALLS = []
SLEEPS = []
CLOCK = {"t": None}


def _clock():
    return CLOCK["t"]


def _sleep(sec):
    SLEEPS.append(round(float(sec), 1))
    CLOCK["t"] = CLOCK["t"] + timedelta(seconds=float(sec))


def _adv(sec):
    CLOCK["t"] = CLOCK["t"] + timedelta(seconds=float(sec))


class FakeDB:
    def __init__(self, armed_value=None):
        self.armed_value = armed_value if armed_value is not None else {"v": 1, "on": True, "mode": "public"}
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        low = sql.lower()
        if "from public.lab_settings" in low:
            return [{"rows": [{"value": self.armed_value}] if self.armed_value is not None else []}]
        import re as _re
        m = _re.search(r"evidence->>'flyer_id' = '([^']+)'", sql)
        if "from public.sns_logs where platform = 'tistory'" in low:
            return [{"rows": [{"id": "log-" + m.group(1), "status": "posted"}] if (m and m.group(1) in SAVED) else []}]
        if "insert into public.sns_logs" in low:
            m2 = _re.search(r'"flyer_id": "([^"]+)"', sql)
            fid = m2.group(1) if m2 else "x"
            return [{"id": "sns-" + fid}] if STATE["sns"].get(fid, True) else []
        return [{"rows": []}]


def _fake_check(ok=True):
    def _f(profile_dir=None):
        CALLS.append(("check_session",))
        return {"ok": ok, "url": "https://commadealnote.tistory.com/manage/newpost/?type=post" if ok else "x",
                "reason": "" if ok else "login_required", "via": "cdp"}
    return _f


def fake_publish(draft, item, mode="public"):
    fid = item.get("id")
    CALLS.append(("publish", fid, mode))
    cfg = STATE["publish"].get(fid)
    if cfg is None:
        cfg = {"ok": True, "url": "https://commadealnote.tistory.com/1%s" % str(fid)[-1], "public": True,
               "http_status": 200, "reason": "", "dur_s": 145, "during": None}
    if callable(cfg.get("during")):
        cfg["during"]()
    _adv(cfg.get("dur_s", 0))
    return {k: v for k, v in cfg.items() if k not in ("dur_s", "during")}


_orig = (T.today_items, G.run_gate, STORE.save_gate, STORE.set_fields, STORE.get, STORE.transition,
         PUB._dup_facts, PUB.ensure_assets, HUB.commit_card, T._journal_path)
T.today_items = lambda db, today: [dict(it) for it in ITEMS][:STATE.get("n", 4)]


def _save_gate(db, fid, report, **kw):
    CALLS.append(("save_gate", fid, bool(report.get("ok"))))
    return True


def _set_fields(db, fid, fields, **kw):
    CALLS.append(("set_fields", fid, dict(fields)))
    return True


def _get(db, fid):
    d = dict(ITEMS_BY_ID[fid])
    d["status"] = "ready" if STATE["gate"].get(fid, True) else "draft"
    return d


def _transition(db, fid, to_status, **kw):
    CALLS.append(("transition", fid, to_status))
    return True


def _dup_facts(db, item, repo_root):
    return {}


def _ensure_assets(db, item, repo_root, **kw):
    CALLS.append(("ensure_assets", item.get("id")))
    if STATE["assets"].get(item.get("id"), True):
        return {"ok": True, "commit": "abc", "card_rel": "x", "media_rel": "y"}
    return {"ok": False, "reason": "media_download_failed"}


def _commit_card(db, repo_root, item, **kw):
    CALLS.append(("commit_card", item.get("id")))
    fid = item.get("id")
    return dict(STATE["card"].get(fid, {"ok": True, "posted": True, "commit": "abc1234", "reason": ""}))


def _journal_path(fid):
    return Path(JTMP) / ("tistory-" + str(fid) + ".json")


G.run_gate = lambda item, **kw: ({"ok": True, "blocked_reason": "", "row_hash": "h"}
                                  if STATE["gate"].get(item.get("id"), True)
                                  else {"ok": False, "blocked_reason": "duplicate:recent_30d", "row_hash": "h"})
STORE.save_gate = _save_gate
STORE.set_fields = _set_fields
STORE.transition = _transition
STORE.get = _get
PUB._dup_facts = _dup_facts
PUB.ensure_assets = _ensure_assets
HUB.commit_card = _commit_card
T._journal_path = _journal_path


def _reset(now, n=4, gate=None, assets=None, publish=None, sns=None, card=None):
    CALLS.clear(); SLEEPS.clear(); SAVED.clear(); STATE.clear()
    STATE.update({"n": n, "gate": gate or {}, "assets": assets or {}, "publish": publish or {},
                  "sns": sns or {}, "card": card or {}})
    CLOCK["t"] = now
    for f in Path(JTMP).glob("tistory-*.json"):
        f.unlink()
    return now


try:
    # ------------------------------------------------------------------ B. 정상 4건 (건당 2분25초 → 추가 sleep 0)
    now = _reset(datetime(2027, 1, 3, 7, 55, tzinfo=KST))
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    pubs = [c[1] for c in CALLS if c[0] == "publish"]
    check("B1 4건 전건 게시(순서 f1→f4) · 추가 sleep 0(건당 145초 ≥ 2분) · done · posted 4",
          r["status"] == "done" and pubs == ["f1", "f2", "f3", "f4"] and SLEEPS == []
          and r["evidence"]["posted"] == 4 and r["evidence"]["failed"] == 0 and r["evidence"]["remaining"] == 0,
          (pubs, SLEEPS, r["status"]))
    check("B2 note — 4건 요약 + 건별 [posted] · evidence.items 4건",
          "티스토리 자동 발행 4건 — posted 4" in r["note"] and len(r["evidence"]["items"]) == 4
          and all(x["status"] == "posted" for x in r["evidence"]["items"]), r["note"][:200])
    check("B3 세션 확인은 1회만 · check_session 1건", sum(1 for c in CALLS if c[0] == "check_session") == 1)

    # ------------------------------------------------------------------ C. 빠른 건(20초) → 부족분 100초 sleep
    now = _reset(datetime(2027, 1, 3, 7, 55, tzinfo=KST), n=2,
                 publish={"f1": {"ok": True, "url": "https://commadealnote.tistory.com/11", "public": True,
                                 "http_status": 200, "reason": "", "dur_s": 20, "during": None},
                          "f2": {"ok": True, "url": "https://commadealnote.tistory.com/12", "public": True,
                                 "http_status": 200, "reason": "", "dur_s": 20, "during": None}})
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    check("C1 20초 만에 끝난 1번 뒤 부족분 100초 sleep 1회 · 2건 모두 게시 · done",
          SLEEPS == [100.0] and r["status"] == "done" and r["evidence"]["posted"] == 2, (SLEEPS, r["status"]))

    # ------------------------------------------------------------------ D. 건별 실패 격리
    now = _reset(datetime(2027, 1, 3, 7, 55, tzinfo=KST), n=3,
                 gate={"f1": False},
                 publish={"f2": {"ok": False, "url": "", "reason": "selector:title", "public": False, "dur_s": 30},
                          "f3": {"ok": True, "url": "https://commadealnote.tistory.com/13", "public": True,
                                 "http_status": 200, "reason": "", "dur_s": 145}})
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    pubs = [c[1] for c in CALLS if c[0] == "publish"]
    sts = [x["status"] for x in r["evidence"]["items"]]
    check("D1 1번 게이트 차단(skipped) · 2번 발행 실패(partial) · 3번 성공(posted) — 다음 건 계속",
          sts == ["skipped", "partial", "posted"] and pubs == ["f2", "f3"]
          and r["evidence"]["posted"] == 1 and r["evidence"]["failed"] == 1 and r["evidence"]["skipped"] == 1,
          (sts, pubs))
    check("D2 부분 성공 → partial · note 에 건별 상태·건수",
          r["status"] == "partial" and "posted 1 · failed 1 · skipped 1" in r["note"]
          and "[skipped]" in r["note"] and "[partial]" in r["note"] and "[posted]" in r["note"], r["note"][:240])

    # ------------------------------------------------------------------ E. 계정 단위 실패(429) → 즉시 중단
    now = _reset(datetime(2027, 1, 3, 7, 55, tzinfo=KST),
                 publish={"f1": {"ok": False, "url": "", "reason": "http:429", "public": False, "dur_s": 30}})
    fdb = FakeDB()
    r = T.run_tistory(fdb, now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    pubs = [c[1] for c in CALLS if c[0] == "publish"]
    check("E1 429 계정 단위 실패 → 루프 즉시 중단(게시 시도 1회) · 잔여 3건 · partial · aborted 'account'",
          pubs == ["f1"] and r["status"] == "partial" and r["evidence"]["remaining"] == 3
          and r["evidence"]["aborted"] == "account" and "잔여 3건 (계정 단위 실패로 중단)" in r["note"],
          (pubs, r["note"][:200]))
    check("E2 경고 1건 기록(insert into public.messages)", any("insert into public.messages" in s.lower() for s in fdb.sqls))

    # ------------------------------------------------------------------ F. 타임아웃 08:18
    slow = {"dur_s": 430}
    now = _reset(datetime(2027, 1, 3, 8, 5, tzinfo=KST),
                 publish={"f1": dict(slow, ok=True, url="https://commadealnote.tistory.com/11", public=True, http_status=200, reason=""),
                          "f2": dict(slow, ok=True, url="https://commadealnote.tistory.com/12", public=True, http_status=200, reason=""),
                          "f3": dict(slow, ok=True, url="https://commadealnote.tistory.com/13", public=True, http_status=200, reason=""),
                          "f4": dict(slow, ok=True, url="https://commadealnote.tistory.com/14", public=True, http_status=200, reason="")})
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    pubs = [c[1] for c in CALLS if c[0] == "publish"]
    check("F1 08:05 시작 — 2건(08:19:20) 뒤 08:18 초과 → 3·4번 미처리 · 잔여 2건(08:18 타임아웃) · partial",
          pubs == ["f1", "f2"] and r["status"] == "partial" and r["evidence"]["remaining"] == 2
          and r["evidence"]["aborted"] == "timeout" and "잔여 2건 (08:18 타임아웃)" in r["note"], (pubs, r["note"][:200]))
    check("F2 evidence.deadline = 08:18", r["evidence"].get("deadline") == "2027-01-03T08:18:00+09:00", r["evidence"].get("deadline"))

    # ------------------------------------------------------------------ G. 간격 sleep 이 타임아웃을 넘기면 sleep 없이 중단
    now = _reset(datetime(2027, 1, 3, 8, 16, 30, tzinfo=KST), n=2,
                 publish={"f1": {"ok": True, "url": "https://commadealnote.tistory.com/11", "public": True,
                                 "http_status": 200, "reason": "", "dur_s": 20},
                          "f2": {"ok": True, "url": "https://commadealnote.tistory.com/12", "public": True,
                                 "http_status": 200, "reason": "", "dur_s": 20}})
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    pubs = [c[1] for c in CALLS if c[0] == "publish"]
    check("G1 08:16:50 + 부족분 100초 → 08:18 초과 예상 → sleep 없이 중단 · 잔여 1건",
          pubs == ["f1"] and SLEEPS == [] and r["evidence"]["remaining"] == 1 and r["evidence"]["aborted"] == "timeout",
          (pubs, SLEEPS, r["evidence"].get("remaining")))

    # ------------------------------------------------------------------ H. 슬롯 밖(13:00) 수동 실행 → 가드 없음
    now = _reset(datetime(2027, 1, 3, 13, 0, tzinfo=KST), n=4,
                 publish={("f%d" % i): {"ok": True, "url": "https://commadealnote.tistory.com/2%d" % i, "public": True,
                                        "http_status": 200, "reason": "", "dur_s": 200} for i in range(1, 5)})
    r = T.run_tistory(FakeDB(), now=now, repo_root=HERE, check_func=_fake_check(True), publish_func=fake_publish,
                      clock_func=_clock, sleep_func=_sleep)
    check("H1 13:00 수동 실행 — 시간 가드 없음(deadline '') · 4건 모두 처리 · done",
          r["status"] == "done" and r["evidence"]["posted"] == 4 and r["evidence"]["deadline"] == "",
          (r["status"], r["evidence"].get("posted"), r["evidence"].get("deadline")))

    # ------------------------------------------------------------------ I. _account_failure 분류
    tr = [T._account_failure(x) for x in ("login_required", "http:429", "rate limit", "#368 계정 제한", "spam 감지")]
    fa = [T._account_failure(x) for x in ("selector:title", "publish:url_not_found", "http:404", "")]
    check("I1 계정 단위 실패 분류 — 세션·429·레이트리밋·#368·spam True / selector·url_not_found·404·빈값 False",
          all(tr) and not any(fa), (tr, fa))
finally:
    (T.today_items, G.run_gate, STORE.save_gate, STORE.set_fields, STORE.get, STORE.transition,
     PUB._dup_facts, PUB.ensure_assets, HUB.commit_card, T._journal_path) = _orig
    shutil.rmtree(JTMP, ignore_errors=True)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(CHECKED), len(CHECKED)))
sys.exit(0)

