# -*- coding: utf-8 -*-
"""selfcheck_flyer_daily_c2.py — 2027-01-02 C-2 자체점검: flyer_daily 전건 직렬 게시 + 08:22 시간 예산 가드.

DB·네트워크 없음(run_daily 의 DB·게시·자산 함수를 스텁으로 교체).
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 정적 — 시간 예산 상수(07:45·08:25·08:22) · 게시 루프 진입 전·publish_ready 뒤 가드 · 계정당 2건 가드 유지
  B 정상 — 두 계정 4건(계정당 2건) 직렬 게시 · evidence 에 건별 account·stage·reason·elapsed_s · status done
  C 게시 루프 진입 전 이미 08:22 초과(08:23) → 게시 0 · partial · note '미처리 N건 → flyer_tick 인계' · remaining=전체
  D 도중 08:22 초과 — publish_ready 직후 가드 → 다음 계정 미처리 · partial · remaining 정확 · note
  E 슬롯 밖 수동 실행(10:30) → 시간 가드 없음 · 정상 게시(done)
  F note — 게시 표기에 계정·사유(account:stage(reason))
  G confirmed — partial 여도 게시된 URL link 반환 · 스위치 OFF(manual_confirm) 는 게시 0·자산만
"""
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

try:  # cp949 콘솔·파이프에서도 로그가 깨지지 않게 UTF-8 로 출력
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


import mw_flyer_publish as P  # noqa: E402
from mw_core import KST  # noqa: E402

# ====================================================================== A. 정적
src = (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8")
rd_src = src[src.index("def run_daily("):src.index("def _note_daily(")]
check("A1 상수 — DAILY_SLOT_START_MIN 07:45 · DAILY_SLOT_END_MIN 08:25 · DAILY_DEADLINE_HOUR_MIN 08:22",
      P.DAILY_SLOT_START_MIN == 465 and P.DAILY_SLOT_END_MIN == 505 and P.DAILY_DEADLINE_HOUR_MIN == 502)
check("A2 게시 루프 진입 전 가드(if _over_budget()) · publish_ready 호출 뒤에도 가드",
      "if _over_budget():" in rd_src
      and rd_src.index("if _over_budget():") < rd_src.index("STORE.claim_preview(db, acct)")
      and rd_src.index('res = publish_ready(db, fresh') < rd_src.rindex("if _over_budget():"))
check("A3 partial 반환 + note '미처리 N건 → flyer_tick 인계' · 계정당 2건 가드 유지",
      '"status": "partial" if ev["budget_over"] else "done"' in rd_src
      and "미처리 {ev['remaining']}건 → flyer_tick 인계" in rd_src
      and "if published >= PUBLISH_PER_ACCOUNT:" in rd_src)
check("A4 건별 evidence — account · elapsed_s", '"account": acct' in rd_src and '"elapsed_s"' in rd_src)

# ====================================================================== 스텁
CALLS = []
ASSETS = []
STATE = {"auto": True, "publish": None, "ready": {}}


class FakeStore:
    QUEUE_REASONS = ("7_3_wait", "daily_cap")
    DELIVER_THREADS = ("threads_a", "threads_b")

    def list_by_status(self, db, status, limit=10):
        return []

    def get(self, db, fid):
        return {"id": fid}

    def save_gate(self, *a, **k):
        return True

    def mark_queued(self, *a, **k):
        return True

    def claim_preview(self, db, acct):
        return {"ok": True}


def fake_ready_rows(db, now, limit=10, account=None):
    return list(STATE["ready"].get(account or "", []))


def fake_ensure_assets(db, item, repo_root, today=None, **kw):
    ASSETS.append(item.get("id"))
    return {"ok": True, "skipped": False, "reason": ""}


def fake_publish_ready(db, fresh, *, now=None, repo_root=None, claimed_by="flyer_tick"):
    CALLS.append((fresh.get("id"), claimed_by))
    if callable(STATE["publish"]):
        return STATE["publish"](fresh)
    return {"ok": True, "stage": "posted", "reason": "", "flyer_id": fresh.get("id"),
            "posted_url": "https://www.threads.com/@x/post/" + str(fresh.get("id")), "first_comment_ok": True}


_orig = (P.STORE, P._ready_rows, P.ensure_assets, P.publish_ready, P.auto_publish)


class SeqClock:
    """호출마다 정해진 시각 목록을 돌려주는 시계(마지막 값 유지)."""

    def __init__(self, times):
        self.times = list(times)
        self.i = 0

    def __call__(self):
        v = self.times[min(self.i, len(self.times) - 1)]
        self.i += 1
        return v


def _row(fid):
    return {"id": fid, "deliver_channel": "threads_a"}


try:
    P.STORE = FakeStore()
    P._ready_rows = fake_ready_rows
    P.ensure_assets = fake_ensure_assets
    P.publish_ready = fake_publish_ready
    P.auto_publish = lambda db: bool(STATE["auto"])

    # B — 정상: 계정 A 2건 + B 2건 → 4건 직렬 게시
    CALLS.clear(); ASSETS.clear()
    STATE["auto"] = True; STATE["publish"] = None
    STATE["ready"] = {"commafinds": [_row("a1"), _row("a2"), _row("a3")], "comma": [_row("b1"), _row("b2")]}
    now_b = datetime(2027, 1, 4, 7, 45, tzinfo=KST)
    clk_b = SeqClock([datetime(2027, 1, 4, 7, 45, tzinfo=KST)])
    r = P.run_daily(None, now=now_b, repo_root=HERE, clock_func=clk_b)
    stages = [x.get("stage") for x in r["evidence"]["publish"]]
    accts = [x.get("account") for x in r["evidence"]["publish"]]
    check("B1 계정당 2건 — commafinds 2 + comma 2 = 4건 직렬 게시 · a3 는 게시 안 함(상한 2)",
          r["status"] == "done" and len(CALLS) == 4 and [c[0] for c in CALLS] == ["a1", "a2", "b1", "b2"]
          and stages == ["posted"] * 4 and accts == ["commafinds", "commafinds", "comma", "comma"],
          (CALLS, stages, accts))
    check("B2 evidence 건별 account·stage·elapsed_s·reason 키 · evidence.deadline=08:22 · budget_over False",
          all(k in r["evidence"]["publish"][0] for k in ("account", "stage", "elapsed_s", "reason", "flyer_id"))
          and r["evidence"].get("deadline") == "2027-01-04T08:22:00+09:00"
          and r["evidence"].get("budget_over") is False and r["evidence"].get("remaining") == 0,
          r["evidence"].get("deadline"))
    check("B3 note — 게시 표기에 계정(commafinds:posted, ...) · 미처리 문구 없음",
          "commafinds:posted" in r["note"] and "comma:posted" in r["note"] and "미처리" not in r["note"], r["note"])
    check("B4 link — 첫 게시 URL 반환", r["link"] == "https://www.threads.com/@x/post/a1", r["link"])

    # C — 게시 루프 진입 전 이미 08:23(슬롯 안) → 남은 건 건드리지 않고 partial
    CALLS.clear(); ASSETS.clear()
    STATE["ready"] = {"commafinds": [_row("c1"), _row("c2")], "comma": [_row("c3")]}
    now_c = datetime(2027, 1, 4, 8, 23, tzinfo=KST)
    r = P.run_daily(None, now=now_c, repo_root=HERE,
                    clock_func=lambda: datetime(2027, 1, 4, 8, 23, 30, tzinfo=KST))
    check("C1 08:23 시작 → 게시 0 · 자산 0 · partial · note '미처리 3건 → flyer_tick 인계'",
          r["status"] == "partial" and CALLS == [] and ASSETS == []
          and "미처리 3건 → flyer_tick 인계" in r["note"] and r["evidence"]["budget_over"] is True
          and r["evidence"]["remaining"] == 3, (r["status"], r["note"], CALLS))

    # D — 도중 08:22 초과: A 2건 게시 뒤 시계가 08:22 → 다음 계정 B 2건 미처리
    CALLS.clear(); ASSETS.clear()
    STATE["ready"] = {"commafinds": [_row("d1"), _row("d2")], "comma": [_row("d3"), _row("d4")]}
    now_d = datetime(2027, 1, 4, 7, 45, tzinfo=KST)
    # 호출 순: loop1 진입(07:45) → a1 시도 전(07:45) → a1 후(07:47) → a2 시도 전(07:47) → a2 후(08:22!) → 다음 확인(08:22)
    clk_d = SeqClock([datetime(2027, 1, 4, 7, 45, tzinfo=KST), datetime(2027, 1, 4, 7, 45, tzinfo=KST),
                      datetime(2027, 1, 4, 7, 47, tzinfo=KST), datetime(2027, 1, 4, 7, 47, tzinfo=KST),
                      datetime(2027, 1, 4, 8, 22, tzinfo=KST), datetime(2027, 1, 4, 8, 22, tzinfo=KST),
                      datetime(2027, 1, 4, 8, 22, tzinfo=KST)])
    r = P.run_daily(None, now=now_d, repo_root=HERE, clock_func=clk_d)
    check("D1 publish_ready 직후 08:22 → 다음 건·다음 계정 미처리(게시 2건만) · partial · remaining 2",
          r["status"] == "partial" and [c[0] for c in CALLS] == ["d1", "d2"]
          and r["evidence"]["budget_over"] is True and r["evidence"]["remaining"] == 2
          and "미처리 2건 → flyer_tick 인계" in r["note"], (CALLS, r["evidence"].get("remaining"), r["note"]))

    # E — 슬롯 밖 수동 실행(10:30) → 시간 가드 없음
    CALLS.clear(); ASSETS.clear()
    STATE["ready"] = {"commafinds": [_row("e1")], "comma": []}
    now_e = datetime(2027, 1, 4, 10, 30, tzinfo=KST)
    r = P.run_daily(None, now=now_e, repo_root=HERE,
                    clock_func=lambda: datetime(2027, 1, 4, 10, 30, 5, tzinfo=KST))
    check("E1 10:30 수동 실행 — 가드 없음(게시 1건 · done · deadline '')",
          r["status"] == "done" and [c[0] for c in CALLS] == ["e1"]
          and r["evidence"]["deadline"] == "" and r["evidence"]["budget_over"] is False, (r["status"], r["note"]))

    # F — 사유가 있으면 note 에 stage(reason) 표시 · 실패는 계정 중단
    CALLS.clear(); ASSETS.clear()
    STATE["ready"] = {"commafinds": [_row("f1"), _row("f2")], "comma": []}
    STATE["publish"] = lambda fresh: {"ok": False, "stage": "queued", "reason": "7_3_wait",
                                      "flyer_id": fresh.get("id")}
    r = P.run_daily(None, now=datetime(2027, 1, 4, 7, 45, tzinfo=KST), repo_root=HERE,
                    clock_func=lambda: datetime(2027, 1, 4, 7, 45, 10, tzinfo=KST))
    check("F1 queued(7_3_wait) → 그 계정 중단(게시 시도 1) · note 'commafinds:queued(7_3_wait)'",
          len(CALLS) == 1 and "commafinds:queued(7_3_wait)" in r["note"] and r["status"] == "done", r["note"])

    # G — manual_confirm(스위치 OFF) → 게시 0 · 자산 준비만 (기존 동작) · partial 아님
    CALLS.clear(); ASSETS.clear()
    STATE["auto"] = False; STATE["publish"] = None
    STATE["ready"] = {"commafinds": [_row("g1")], "comma": [_row("g2")]}
    r = P.run_daily(None, now=datetime(2027, 1, 4, 7, 45, tzinfo=KST), repo_root=HERE,
                    clock_func=lambda: datetime(2027, 1, 4, 7, 45, 10, tzinfo=KST))
    check("G1 스위치 OFF — 게시 0 · 자산 2건 준비 · confirm_mode True · done",
          CALLS == [] and ASSETS == ["g1", "g2"] and r["evidence"]["confirm_mode"] is True
          and r["status"] == "done", (CALLS, ASSETS))
    STATE["auto"] = True
finally:
    (P.STORE, P._ready_rows, P.ensure_assets, P.publish_ready, P.auto_publish) = _orig

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(CHECKED), len(CHECKED)))
sys.exit(0)

