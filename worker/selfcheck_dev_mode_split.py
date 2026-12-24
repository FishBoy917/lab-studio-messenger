# -*- coding: utf-8 -*-
"""selfcheck_dev_mode_split.py — 개발 모드 경량 배치 분리 + 구형 자체 소싱 잔재 제거 검증 (2026-12-24 DS)

2026-12-24 대표님 지시: 개발 모드(dev)에서도 가벼운 배치는 계속 돈다 —
  · 계속 실행: 승인 완료 업로드 · 고정댓글(+1분) · 홍보/SNS · 댓글봇(1시간) · 일상 루틴 슬롯 · 캐비넷 출고 · 폐기 정리
  · 계속 정지: MP4 제작(렌더링) — handler produce·shop23 슬롯 + mw_a1_followup._run_revisions(수정 재제작) 뿐
  · 구형 자체 소싱(pre_source·research_topic·top5_pool·모아 소싱 요청) 제거
DB·네트워크 없이 `python selfcheck_dev_mode_split.py` 로 실행한다. 통과 → SELFCHECK OK n/n · exit 0
"""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_mode as M  # noqa: E402
import mw_routines as R  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
import mw_a1_followup as F  # noqa: E402
import mw_emergency_source as E  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_sns as S  # noqa: E402
import mw_comment_bot as CB  # noqa: E402
import mw_sns_post as SP  # noqa: E402
import mw_affiliate_link as A  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=KST)   # 목요일(isoweekday 4) 12:00
WEEKDAY = 4
tc = []
fails = []


def check(name, ok, detail=""):
    tc.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def set_mode(dev: bool) -> bool:
    """개발 모드(True) / 운영 모드(False) 로 mw_mode 런타임 상태를 만든다."""
    saved = {k: os.environ.get(k) for k in ("MODE_OVERRIDE", "ROUTINE_PAUSED")}
    os.environ.pop("MODE_OVERRIDE", None)
    os.environ.pop("ROUTINE_PAUSED", None)
    try:
        M.reset_state()
        M.tick_mode(None, count=(1 if dev else 0), persist=False)
        return M.routines_paused()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TickDB:
    """tick 용 FakeDB — schedule_plan 만 plans 로 돌려주고 나머지 select 는 빈 행."""

    def __init__(self, plans):
        self.plans = plans
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select") and "public.schedule_plan" in s:
            return [{"rows": self.plans}]
        if s.startswith("select"):
            return [{"rows": []}]
        return []


class RowDB:
    """_recover_stale_uploads 용 FakeDB — 조회 행을 돌려주고 update 는 미리 정한 결과."""

    def __init__(self, rows, updated=None):
        self.rows = rows
        self.updated = updated if updated is not None else [{"id": "x"}]
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select"):
            return [{"rows": self.rows}]
        if "followup_state = 'approved_ready'" in s:
            return self.updated
        return []


def _plan(slot_key, handler, **detail):
    return {"slot_key": slot_key, "title": slot_key, "weekdays": [WEEKDAY], "start_min": 0, "end_min": 720,
            "grace_min": 90, "once_date": "", "skip_dates": [], "handler": handler, "detail": detail}


plans = [_plan("p-produce", "produce"), _plan("p-shop23", "shop23"),
         _plan("p-ledger", "ledger"), _plan("p-dash", "dashboard")]

try:
    # ------------------------------------------------------------ 1) 정적 확인
    check("mw_routines 에 mw_mode.routines_paused() 2곳 이상(자동 모드 자체점검 정적 단언 호환)",
          (HERE / "mw_routines.py").read_text(encoding="utf-8").count("mw_mode.routines_paused()") >= 2)
    src_loop = inspect.getsource(R._loop)
    check("_loop — tick 을 개발 모드 게이트로 감싸지 않는다", "tick(db)" in src_loop and "routines_paused" not in src_loop)
    src_em = inspect.getsource(R._emergency_loop)
    check("_emergency_loop — 개발 모드 게이트 제거(캐비넷 배정은 가벼워 계속)", "routines_paused" not in src_em)
    src_tick = inspect.getsource(R.tick)
    check("tick — paused 변수 + _is_produce_slot(plan) 건너뛰기",
          "paused = mw_mode.routines_paused()" in src_tick and "_is_produce_slot(plan)" in src_tick)
    check("tick — 가벼운 후속 루프 호출 유지",
          all(x in src_tick for x in ("tick_followup", "process_promo_followups", "run_background_promo",
                                      "tick_comment_bot", "post_pending_sns")))
    src_dl = inspect.getsource(R._deadline_sweep)
    check("_deadline_sweep — 개발 모드 제작 슬롯 미완료 경고 제외",
          "routines_paused" in src_dl and "_is_produce_slot(plan)" in src_dl)
    check("PRODUCE_HANDLER_NAMES = produce·shop23", R.PRODUCE_HANDLER_NAMES == ("produce", "shop23"))
    src_tf = inspect.getsource(F.tick_followup)
    check("tick_followup — dev_paused 로 _run_revisions 만 분기",
          "dev_paused" in src_tf and "_run_revisions(db)" in src_tf
          and "post_due_pinned_comments(db)" in src_tf and "_run_approved(db)" in src_tf)
    check("_run_approved — manual_check_required(재기동 회수) 행은 자동 재시도 제외",
          "manual_check_required" in inspect.getsource(F._run_approved))
    check("mw_routine_handlers — pre_source 제거", "pre_source" not in H.HANDLERS
          and not hasattr(H, "handle_pre_source") and not hasattr(H, "_pre_source_candidates")
          and not hasattr(H, "_ensure_top5_shortage_task"))
    check("mw_emergency_source — 자체 소싱 심볼 제거", not hasattr(E, "research_topic") and not hasattr(E, "_request_moa_sourcing")
          and not hasattr(E, "_assign_pool_product") and not hasattr(E, "find_cabinet_source"))

    # ------------------------------------------------------------ 2) tick — 개발 모드
    called = []
    light = []

    def _rec(name, bucket=None):
        b = called if bucket is None else bucket

        def _f(*a, **k):
            b.append(name)
            return {} if bucket is None else 0
        return _f

    orig_h = {k: H.HANDLERS.get(k) for k in ("produce", "shop23", "ledger", "dashboard")}
    orig_l = (F.tick_followup, S.process_promo_followups, S.run_background_promo, CB.tick_comment_bot, SP.post_pending_sns)
    try:
        H.HANDLERS["produce"] = _rec("produce")
        H.HANDLERS["shop23"] = _rec("shop23")
        H.HANDLERS["ledger"] = _rec("ledger")
        H.HANDLERS["dashboard"] = _rec("dashboard")
        F.tick_followup = _rec("tick_followup", light)
        S.process_promo_followups = _rec("process_promo_followups", light)
        S.run_background_promo = _rec("run_background_promo", light)
        CB.tick_comment_bot = _rec("tick_comment_bot", light)
        SP.post_pending_sns = _rec("post_pending_sns", light)

        dev = set_mode(True)
        db_dev = TickDB(plans)
        R.tick(db_dev, now=NOW)
        check("개발 모드 — MP4 제작(produce·shop23)만 멈춤", dev and called == ["ledger", "dashboard"], str(called))
        check("개발 모드 — 제작 슬롯은 기록(insert schedule_runs) 없음",
              not any("insert into public.schedule_runs" in q and ("p-produce" in q or "p-shop23" in q) for q in db_dev.sqls))
        check("개발 모드 — 가벼운 후속 루프(승인 업로드·고정댓글·홍보/SNS·댓글봇·SNS 게시) 계속 실행",
              light == ["tick_followup", "process_promo_followups", "run_background_promo", "tick_comment_bot", "post_pending_sns"],
              str(light))

        called.clear()
        light.clear()
        prod = set_mode(False)
        R.tick(TickDB(plans), now=NOW)
        check("운영 모드 — 제작 슬롯 포함 전부 실행", (not prod) and called == ["produce", "shop23", "ledger", "dashboard"], str(called))
    finally:
        for k, v in orig_h.items():
            if v is None:
                H.HANDLERS.pop(k, None)
            else:
                H.HANDLERS[k] = v
        (F.tick_followup, S.process_promo_followups, S.run_background_promo,
         CB.tick_comment_bot, SP.post_pending_sns) = orig_l

    # ------------------------------------------------------------ 3) _deadline_sweep — 개발 모드 제작 슬롯 경고 제외
    alerts = []
    orig_reply = R.insert_reply
    R.insert_reply = lambda db_, who, text, tid: alerts.append(text)
    try:
        set_mode(True)
        R._deadline_sweep(TickDB(plans), plans, {}, NOW.replace(hour=22, minute=40), 22 * 60 + 40, WEEKDAY, "2026-12-24")
        check("_deadline_sweep(개발 모드) — produce·shop23 는 경고 제외 · ledger·dashboard 만 미완료 경고",
              len(alerts) == 1 and "p-ledger" in alerts[0] and "p-produce" not in alerts[0] and "p-shop23" not in alerts[0],
              str(alerts)[:200])
        alerts.clear()
        set_mode(False)
        R._deadline_sweep(TickDB(plans), plans, {}, NOW.replace(hour=22, minute=40), 22 * 60 + 40, WEEKDAY, "2026-12-24")
        check("_deadline_sweep(운영 모드) — 제작 슬롯 포함 미완료 경고", len(alerts) == 1 and "p-produce" in alerts[0],
              str(alerts)[:200])
    finally:
        R.insert_reply = orig_reply

    # ------------------------------------------------------------ 4) tick_followup — 개발 모드에서 재제작만 보류
    calls2 = []

    def _frec(name, ret):
        def _f(*a, **k):
            calls2.append(name)
            return ret
        return _f

    orig_f = (F._run_revisions, F._run_approved, F._run_discards, F._recover_stale_uploads, U.post_due_pinned_comments)
    try:
        F._run_revisions = _frec("revisions", 0)
        F._run_approved = _frec("approved", 0)
        F._run_discards = _frec("discards", 0)
        F._recover_stale_uploads = _frec("recover", 0)
        U.post_due_pinned_comments = _frec("pinned", 0)

        set_mode(True)
        F.tick_followup(TickDB([]))
        check("tick_followup(개발 모드) — 재제작만 보류 · 승인 업로드·고정댓글·폐기·업로드 회수 계속",
              calls2 == ["recover", "approved", "discards", "pinned"], str(calls2))
        calls2.clear()
        set_mode(False)
        F.tick_followup(TickDB([]))
        check("tick_followup(운영 모드) — 재제작 포함 전부 실행",
              calls2 == ["revisions", "recover", "approved", "discards", "pinned"], str(calls2))
    finally:
        (F._run_revisions, F._run_approved, F._run_discards,
         F._recover_stale_uploads, U.post_due_pinned_comments) = orig_f

    # ------------------------------------------------------------ 5) _recover_stale_uploads — 재기동 중단 claim 회수
    notes = []
    orig_notify = A.notify_once
    A.notify_once = lambda db_, key, text, today=None: (notes.append((key, text)) or True)
    try:
        rid = "3f4690ef-0a82-4196-ba7f-833ac58321b7"
        db1 = RowDB([{"id": rid, "channel": "comma", "title": "테스트"}])
        n1 = F._recover_stale_uploads(db1)
        upd = [q for q in db1.sqls if "followup_state = 'approved_ready'" in q]
        check("승인 업로드 회수 — uploading→approved_ready + upload_recovered + manual_check_required(자동 재시도 차단) + 알림 1회",
              n1 == 1 and len(upd) == 1 and "upload_recovered" in upd[0] and "manual_check_required" in upd[0]
              and "followup_state = 'uploading'" in upd[0] and "upload_status = ''" in upd[0]
              and len(notes) == 1 and notes[0][0] == "upload_recover:" + rid[:8], f"n={n1} notes={len(notes)}")
        db2 = RowDB([], updated=[])
        check("승인 업로드 회수 — 대상 없음 → 0 · update 0", F._recover_stale_uploads(db2) == 0 and len(db2.sqls) == 1)
        db3 = RowDB([{"id": rid, "channel": "comma", "title": "테스트"}], updated=[])
        n3 = F._recover_stale_uploads(db3)
        check("승인 업로드 회수 — 조건부 update 경합(0행) → 되돌림·알림 없음", n3 == 0, f"n={n3}")
    finally:
        A.notify_once = orig_notify
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(tc)}/{len(tc)}")

