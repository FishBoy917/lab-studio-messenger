# -*- coding: utf-8 -*-
"""selfcheck_autorecover.py — 제작 실패 자동복구 루프(②) 자체 점검 (2026-12-19)

DB·네트워크 없이 FakeDB 로 실행. `python selfcheck_autorecover.py` → OK · exit 0 / FAIL · exit 1
- 재시도 스케줄 즉시(0분) → 5분 → 15분, 최대 3회 소진 시 failed + 알림
- 같은 사유 2회 연속 → force_alt(다른 방법) 강제
- 22:30 마감·일일 50회 상한, 긴급(emg-*)·뉴스 편성 주제 고정(topic_locked, task pending 유지)
- Vision None(오류) → match="error" 분리, alt 검색어 확장, failure_class 반환
"""
from __future__ import annotations

import inspect
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_channel_config as C  # noqa: E402
import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_routines as R  # noqa: E402

fails: list[str] = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """schedule_runs.evidence / 일일 누계 SQL 에만 응답하는 가짜 DB(그 외 빈 결과)."""

    def __init__(self, evidence=None, daily=0):
        self.evidence = evidence if evidence is not None else {}
        self.daily = daily
        self.sql: list[str] = []

    def q(self, sql):
        self.sql.append(sql)
        if "as n" in sql and "evidence ? 'fail'" in sql:
            return [{"rows": [{"n": self.daily}]}]
        if "from public.schedule_runs where slot_key" in sql and "attempt = 1 limit 1" in sql and "select coalesce(evidence" in sql:
            return [{"rows": [{"evidence": self.evidence}]}]
        return []


def last_update(db):
    us = [s for s in db.sql if s.startswith("update public.schedule_runs")]
    return us[-1] if us else ""


# ① 상수
check("constants", R.RETRY_DELAYS_MIN == (0, 5, 15) and R.FAIL_MAX_RETRIES == 3 and R.DAILY_RETRY_CAP == 50)

# ② 긴급·뉴스 주제 고정 판별
check("topic emg prefix", R._is_topic_locked({"slot_key": "emg-20261219-2000"}) is True)
check("topic emg detail", R._is_topic_locked({"slot_key": "x-1", "detail": {"emergency": True}}) is True)
check("topic news", R._is_topic_locked({"slot_key": "news-2015"}) is True)
check("topic locked flag", R._is_topic_locked({"slot_key": "p", "detail": {"topic_locked": True}}) is True)
check("topic normal", R._is_topic_locked({"slot_key": "night-nonshop-0300", "detail": {}}) is False)

ALERTS: list[str] = []
orig_alert = R._alert
orig_conc = R._consecutive_check
R._alert = lambda db, text: ALERTS.append(text)
R._consecutive_check = lambda db, plan, run_date: None
NOW = datetime(2026, 12, 19, 21, 10)
plan = {"slot_key": "emg-20261219-2000", "title": "[긴급] 눈깜빡", "detail": {"emergency": True}}
ev1 = {"failure_class": "transient", "fail_cause": "mismatch_images", "handler": "produce"}

try:
    # ③ 1회차 실패 → 즉시(0분) 재시도 예약, attempts 1, force_alt False, topic_locked True
    ALERTS.clear()
    db = FakeDB({})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 1, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("retry1 status retry", "set status = 'retry'" in u and "interval '0 minutes'" in u, u[:200])
    check("retry1 attempts 1", '"attempts": 1' in u and '"force_alt": false' in u, u[:300])
    check("retry1 topic_locked", '"topic_locked": true' in u)
    check("retry1 no alert", not ALERTS)

    # ④ 2회차 같은 사유 → 5분, force_alt true
    ALERTS.clear()
    prev = {"fail": {"attempts": 1, "cause": "mismatch_images",
                     "history": [{"at": NOW.isoformat(timespec="seconds"), "cause": "mismatch_images", "note": "mismatch"}]}}
    db = FakeDB({"fail": prev["fail"]})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 2, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("retry2 5min", "interval '5 minutes'" in u and '"attempts": 2' in u, u[:200])
    check("retry2 force_alt", '"force_alt": true' in u, u[:300])

    # ⑤ 3회차 → 15분
    db = FakeDB({"fail": {"attempts": 2, "history": [{"cause": "a"}, {"cause": "b"}]}})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 3, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("retry3 15min", "interval '15 minutes'" in u and '"attempts": 3' in u, u[:200])

    # ⑥ 4회차(소진) → failed + 알림(긴급 pending 유지 문구)
    ALERTS.clear()
    db = FakeDB({"fail": {"attempts": 3, "history": [{"cause": "a"}, {"cause": "b"}, {"cause": "c"}]}})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 4, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("exhausted failed", "set status = 'failed'" in u and '"exhausted": true' in u, u[:200])
    check("exhausted alert", len(ALERTS) == 1 and "자동복구 실패" in ALERTS[0] and "pending 유지" in ALERTS[0], str(ALERTS))

    # ⑦ 22:30 이후 → 신규 재시도 없이 failed(deadline)
    ALERTS.clear()
    db = FakeDB({})
    R._handle_transient_failure(db, plan, "2026-12-19", datetime(2026, 12, 19, 22, 31), 1, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("deadline failed", "set status = 'failed'" in u and '"deadline": true' in u, u[:200])
    check("deadline alert", len(ALERTS) == 1 and "22:30" in ALERTS[0], str(ALERTS))

    # ⑧ 일일 상한 50 → failed(daily_cap)
    ALERTS.clear()
    db = FakeDB({}, daily=50)
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 1, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("daily cap failed", "set status = 'failed'" in u and '"daily_cap": true' in u, u[:200])
    check("daily cap alert", len(ALERTS) == 1 and "50회" in ALERTS[0], str(ALERTS))
finally:
    R._alert = orig_alert
    R._consecutive_check = orig_conc

# ⑨ Vision 결과 구분: True/False/None → verified/mismatch/error
if I.Image is None:
    check("PIL", False, "Pillow 없음")
else:
    tmp_root = Path(tempfile.mkdtemp(prefix="autorecover_"))
    orig_root = I.ASSET_ROOT
    orig_verify = I._vision_verify
    try:
        I.ASSET_ROOT = tmp_root
        img = tmp_root / "a.jpg"
        I.Image.new("RGB", (108, 192), (120, 120, 120)).save(img, "JPEG")
        script = {"title": "Checker Shadow Illusion", "scenes": [
            {"text": "Look closely", "tts": "Look closely.", "image_prompt": "checker shadow illusion"},
            {"text": "Look again", "tts": "Look again.", "image_prompt": "checkerboard"}]}
        recs = [{"scene": 1, "path": str(img)}, {"scene": 2, "path": str(img)}]
        for val, want in ((True, "verified"), (False, "mismatch"), (None, "error")):
            I._vision_verify = lambda *a, v=val: v
            out = I.verify_scene_images(script, [dict(r) for r in recs])
            check(f"vision {val} → {want}", [r.get("match") for r in out] == [want, want], str(out))
    finally:
        I.ASSET_ROOT = orig_root
        I._vision_verify = orig_verify
        shutil.rmtree(tmp_root, ignore_errors=True)

# ⑩ alt 검색어 확장
conf = C.get_channel("nyunkkambbak")
scene = {"image_query": "Ebbinghaus illusion", "image_prompt": "diagram"}
q_plain = I.build_queries(scene, conf, "Ebbinghaus illusion", 0, alt=False)
q_alt = I.build_queries(scene, conf, "Ebbinghaus illusion", 1, alt=True)
check("queries alt adds variants", "Ebbinghaus illusion diagram" in q_alt and "Ebbinghaus illusion explained" in q_alt
      and "Ebbinghaus illusion diagram" not in q_plain, str(q_alt))

# ⑪ producer: 재시도 이력 읽기·failure_class 반환
class FakeP:
    def __init__(self, ev):
        self.ev = ev
        self.sql = []

    def q(self, sql):
        self.sql.append(sql)
        return [{"rows": [{"evidence": self.ev}]}]


ctx = P._job_retry_context(FakeP({"fail": {"force_alt": True, "attempts": 2}}),
                           {"slot_key": "emg-20261219-2000", "run_date": "2026-12-19"})
check("job retry context", ctx.get("force_alt") is True and ctx.get("attempts") == 2, str(ctx))
check("job retry context empty", P._job_retry_context(FakeP({}), {"slot_key": "", "run_date": ""}) == {})

src_pv = inspect.getsource(P.produce_video)
for token in ('"failure_class": "transient"', '"failure_class": "deterministic"', "alt=force_alt"):
    check(f"produce_video token {token}", token in src_pv)
check("run_production failure_class", "failure_class" in inspect.getsource(P.run_production))
check("planned failure_class", "failure_class" in inspect.getsource(P._run_planned_production))
check("shop23 failure_class", "failure_class" in inspect.getsource(P.run_shop23_production))
src_rt = inspect.getsource(R._run_slot)
check("run_slot transient branch", "_handle_transient_failure" in src_rt and 'evidence.get("failure_class")' in src_rt)

# ⑯ 2027-01-02 P4 — TRANSIENT_MAX_mismatch_images: 재시도 상한(중단 임계 · 허용 개수 아님) · 기본 3 = 현행
check("P4 _mismatch_retry_cap 기본(미설정) = 3", R._mismatch_retry_cap() == 3)
os.environ["TRANSIENT_MAX_mismatch_images"] = "1"
try:
    check("P4 TRANSIENT_MAX_mismatch_images=1 → 1", R._mismatch_retry_cap() == 1, str(R._mismatch_retry_cap()))
    ALERTS.clear()
    db = FakeDB({})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 1, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("P4 mismatch 상한1 — 첫 재시도 1회 예약(attempts 1 · 0분)",
          "set status = 'retry'" in u and '"attempts": 1' in u, u[:200])
    ALERTS.clear()
    db = FakeDB({"fail": {"attempts": 1, "cause": "mismatch_images",
                           "history": [{"at": NOW.isoformat(timespec="seconds"), "cause": "mismatch_images", "note": "m"}]}})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 2, "mismatch", dict(ev1), "partial")
    u = last_update(db)
    check("P4 mismatch 상한1 — 2회차(예약번호 2)는 최종 실패(재시도 1회 소진)",
          "set status = 'failed'" in u and "재시도 1회 소진(mismatch_images)" in u and '"attempts": 1' in u, u[:300])
    ev_other = {"failure_class": "transient", "fail_cause": "render_error", "handler": "produce"}
    db = FakeDB({"fail": {"attempts": 1, "history": [{"cause": "render_error"}]}})
    R._handle_transient_failure(db, plan, "2026-12-19", NOW, 2, "err", dict(ev_other), "partial")
    u = last_update(db)
    check("P4 다른 cause 는 환경값 1 이어도 기존 3회 상한 유지",
          "set status = 'retry'" in u and '"attempts": 2' in u, u[:200])
finally:
    os.environ.pop("TRANSIENT_MAX_mismatch_images", None)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
