# -*- coding: utf-8 -*-
"""selfcheck_mp4_wait_slot.py — 검수 통과(pending) 대기 슬롯 자동 등록 + dyn-pub/dyn-promo 짧은 명칭 검증 (2026-12-22)

DB·네트워크·외부패키지 없이 `python selfcheck_mp4_wait_slot.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import inspect
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔·subprocess 캡처에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_followup as F  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_upload as U  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """SQL을 기록하고 정해진 응답을 돌려주는 가짜 DB."""

    def __init__(self, plan_rows=None, discard_rows=None, upload_status=None):
        self.executed = []
        self.plan_rows = plan_rows or {}
        self.discard_rows = discard_rows
        self.upload_status = upload_status or {}

    def q(self, sql: str):
        self.executed.append(sql)
        if "from public.schedule_plan" in sql and "select" in sql.lower() and "json_agg" in sql:
            # slot_key = '...' 또는 detail->>'mp4_review_id' = '...' 조건별 응답
            for key, rows in self.plan_rows.items():
                if key in sql:
                    return [{"rows": json.dumps(rows, ensure_ascii=False)}]
            return [{"rows": "[]"}]
        if "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (" in sql and "status = 'discarded'" in sql:
            return [{"rows": json.dumps(self.discard_rows or [], ensure_ascii=False)}]
        if "update public.mp4_reviews set followup_state = 'discarding'" in sql:
            return [{"id": (self.discard_rows or [{}])[0].get("id", "")}]
        if "insert into public.tasks" in sql and "returning id::text as id" in sql:
            return [{"id": "99999999-9999-9999-9999-999999999999"}]
        if "select count(*) as n" in sql:
            return [{"n": 0}]
        return []


# ---------------------------------------------------------------- 1) 짧은 채널명
try:
    check("short vector", C.short_name("vector") == "벡터")
    check("short lighthouse", C.short_name("lighthouse") == "등대")
    check("short nyunkkambbak", C.short_name("nyunkkambbak") == "눈깜빡")
    check("short comma", C.short_name("comma") == "쉼표")
    check("short commafinds", C.short_name("commafinds") == "직구", C.short_name("commafinds"))
    check("short gakkeum", C.short_name("gakkeum") == "한장")
    check("short by name", C.short_name("등대지기") == "등대")
    check("slot_card_title nyun", P.slot_card_title({"slot_start_min": 180, "channel": "nyunkkambbak"}) == "03:00 눈깜빡")
    check("slot_card_title vector", P.slot_card_title({"slot_start_min": 600, "channel": "vector"}) == "10:00 벡터")
    check("slot_card_title commafinds", P.slot_card_title({"slot_start_min": 960, "channel": "commafinds"}) == "16:00 직구")

    # ------------------------------------------------------------ 2) register_pending_slot — 반복 슬롯에서 만든 pending → mp4-wait 등록
    db = FakeDB()
    job = {"slot_key": "night-nonshop-0300", "run_date": "2026-12-22", "task_id": "11111111-2222-3333-4444-555555555555",
           "channel": "lighthouse", "source": "plan"}
    res = P.register_pending_slot(db, "abcdef12-3456-7890-abcd-ef1234567890", job, {"key": "lighthouse"})
    check("register returns key", res.get("slot_key") == "mp4-wait-abcdef12", str(res))
    check("register title 등대", res.get("title") == "등대", str(res))
    ins = [s for s in db.executed if s.startswith("insert into public.schedule_plan")]
    check("register insert once", len(ins) == 1, str(len(ins)))
    sql = ins[0] if ins else ""
    check("insert slot_key", "'mp4-wait-abcdef12'" in sql)
    check("insert category 업로드", "'업로드'" in sql)
    check("insert enabled true + judged false", "0, false, 53, true," in sql)
    check("insert once_date today KST", "::date" in sql and "'업로드'" in sql)
    check("insert detail role", "'role': 'mp4_pending'" in sql.replace('"', "'"))
    check("insert detail review id", "abcdef12-3456-7890-abcd-ef1234567890" in sql)
    check("insert detail channel", "'channel': 'lighthouse'" in sql.replace('"', "'"))
    check("insert detail source_task_id", "11111111-2222-3333-4444-555555555555" in sql)
    check("insert on conflict do nothing", "on conflict (slot_key) do nothing" in sql)

    # vector(이슈) → '벡터'
    db2 = FakeDB()
    res2 = P.register_pending_slot(db2, "bbbbbbbb-0000-0000-0000-000000000000",
                                   {"slot_key": "night-nonshop-0300", "channel": "vector"}, {"key": "vector"})
    check("register vector title", res2.get("title") == "벡터" and res2.get("slot_key") == "mp4-wait-bbbbbbbb", str(res2))

    # ------------------------------------------------------------ 3) 중복 방지 ① — 이미 같은 리뷰 대기 슬롯 있음 → skipped
    db3 = FakeDB(plan_rows={"mp4-wait-cccccccc": [{"slot_key": "mp4-wait-cccccccc", "enabled": True}]})
    res3 = P.register_pending_slot(db3, "cccccccc-0000-0000-0000-000000000000",
                                   {"slot_key": "night-nonshop-0300"}, {"key": "vector"})
    check("dedup exists skipped", res3.get("skipped") == "exists", str(res3))
    check("dedup exists no insert", not any(s.startswith("insert into public.schedule_plan") for s in db3.executed))

    # ------------------------------------------------------------ 4) 중복 방지 ② — emg-* 1회성 슬롯이 켜져 있으면 등록 안 함
    db4 = FakeDB(plan_rows={"emg-20261222-0450": [{"slot_key": "emg-20261222-0450", "enabled": True, "once_date": "2026-12-22"}]})
    res4 = P.register_pending_slot(db4, "dddddddd-0000-0000-0000-000000000000",
                                   {"slot_key": "emg-20261222-0450", "channel": "nyunkkambbak"}, {"key": "nyunkkambbak"})
    check("emg source skipped", res4.get("skipped") == "source_slot", str(res4))
    check("emg source no insert", not any(s.startswith("insert into public.schedule_plan") for s in db4.executed))

    # plan-* 1회성도 같은 규칙
    db5 = FakeDB(plan_rows={"plan-20261222-2030": [{"slot_key": "plan-20261222-2030", "enabled": True, "once_date": "2026-12-22"}]})
    res5 = P.register_pending_slot(db5, "eeeeeeee-0000-0000-0000-000000000000",
                                   {"slot_key": "plan-20261222-2030", "channel": "vector"}, {"key": "vector"})
    check("plan source skipped", res5.get("skipped") == "source_slot", str(res5))

    # emg 슬롯이 이미 꺼져 있으면(정리 뒤) 대기 슬롯 등록 OK
    db6 = FakeDB(plan_rows={"emg-20261222-0450": [{"slot_key": "emg-20261222-0450", "enabled": False, "once_date": "2026-12-22"}]})
    res6 = P.register_pending_slot(db6, "ffffffff-0000-0000-0000-000000000000",
                                   {"slot_key": "emg-20261222-0450", "channel": "vector"}, {"key": "vector"})
    check("emg off -> register", res6.get("slot_key") == "mp4-wait-ffffffff", str(res6))

    # insert_review 안에서 register_pending_slot 을 try/except 로 호출하는지
    src_ins = inspect.getsource(P.insert_review)
    check("insert_review calls register_pending_slot", "register_pending_slot(db, _rid, job, conf)" in src_ins)
    check("insert_review parent wait disable", "mp4-wait-' + parent_id[:8]" in src_ins)

    # ------------------------------------------------------------ 5) dyn-pub / dyn-promo 제목 짧은 명칭 + mp4-wait '제작 완료' 유지 (promo_followup · 2026-12-25 MP)
    db7 = FakeDB()
    row = {"id": "abcdef12-3456-7890-abcd-ef1234567890", "channel": "lighthouse", "channel_name": "등대지기",
           "title": "테스트 제목", "slot_key": "night-nonshop-0300", "run_date": "2026-12-22",
           "meta": {"link": ""}, "file_hash": "sha", "file_path": ""}
    upload = {"ok": True, "mode": "uploaded", "video_id": "VID123", "url": "https://youtu.be/VID123",
              "publish_at": "2026-12-22T09:30:00+09:00"}
    promo = U.promo_followup(db7, row, upload)
    plan_sql = [s for s in db7.executed if "insert into public.schedule_plan" in s]
    pub_sql = next((s for s in plan_sql if "'dyn-pub-abcdef12'" in s), "")
    pro_sql = next((s for s in plan_sql if "'dyn-promo-abcdef12'" in s), "")
    check("dyn-pub not created", not pub_sql, pub_sql[:260])
    check("only dyn-promo dyn row created", len([s for s in plan_sql if "'dyn-pub-" in s or "'dyn-promo-" in s]) == 1 and bool(pro_sql), str(len(plan_sql)))
    check("dyn-promo created", bool(pro_sql))
    check("dyn-promo title 등대(홍보)", "'등대(홍보)'" in pro_sql, pro_sql[:260])
    check("dyn-promo no old prefix", "[홍보]" not in pro_sql and "고정댓글+SNS" not in pro_sql)
    check("dyn-promo kind slot", ", 'slot', 'work'," in pro_sql, pro_sql[:260])
    check("no dyn_publish_slot evidence", not any("dyn_publish_slot" in s for s in db7.executed))
    # 2026-12-25 MP: uploaded → mp4-wait 를 끄지 않고 '제작 완료(🟢)' 1회성 슬롯으로 유지 (#N ↔ #N(홍보) 2종 짝)
    wait_off = [s for s in db7.executed if "set enabled = false" in s and "'mp4-wait-abcdef12'" in s]
    check("uploaded → mp4-wait 안 끔", not wait_off, str(wait_off)[:200])
    wait_up = next((s for s in plan_sql if "'mp4-wait-abcdef12'" in s), "")
    check("업로드 완료 슬롯 upsert", bool(wait_up), str(len(plan_sql)))
    check("업로드 완료 슬롯 category 제작", ", '제작', '—', '', 0, false, 53, true, " in wait_up, wait_up[:260])
    check("업로드 완료 슬롯 role mp4_done", "'role': 'mp4_done'" in wait_up.replace('"', "'"), wait_up[:260])
    check("업로드 완료 슬롯 enabled true·once_date", "enabled = true, once_date = " in wait_up, wait_up[-260:])
    check("업로드 완료 슬롯 detail 유지 병합 + runner/handler 키 제거", "(coalesce(public.schedule_plan.detail, '{}'::jsonb) - 'runner' - 'handler' - 'emergency' - 'reschedule') ||" in wait_up, wait_up[-300:])
    check("업로드 완료 슬롯 제목 등대", "'등대'" in wait_up, wait_up[:260])
    wait_run = next((s for s in db7.executed if "insert into public.schedule_runs" in s and "'mp4-wait-abcdef12'" in s), "")
    check("업로드 완료 실행기록 done", bool(wait_run) and ", 1, 'done'," in wait_run and "'업로드 완료'" in wait_run, wait_run[:260])
    check("업로드 완료 실행기록 evidence", "VID123" in wait_run and "abcdef12-3456-7890-abcd-ef1234567890" in wait_run, wait_run[:400])
    # v1.2 (뮤즈 TASK-209 필수 보완 1·2): 순서·시각 고정·PLAN_SQL 밖
    _i_run = next((i for i, s in enumerate(db7.executed) if "insert into public.schedule_runs" in s and "'mp4-wait-abcdef12'" in s), -1)
    _i_plan = next((i for i, s in enumerate(db7.executed) if "insert into public.schedule_plan" in s and "'mp4-wait-abcdef12'" in s), -1)
    # 2026-12-25 UP-1/UP-2: schedule_runs.slot_key → schedule_plan(slot_key) FK — 부모 슬롯 upsert 가 먼저여야 한다
    check("슬롯 upsert 먼저 → 실행기록 done (FK 부모 schedule_plan 선행)", 0 <= _i_plan < _i_run, f"plan {_i_plan} vs run {_i_run}")

    class _FKDB(FakeDB):
        def __init__(self, fail_run=False):
            super().__init__()
            self.plan_ok = False
            self.fail_run = fail_run
            self.order = []

        def q(self, sql):
            if "insert into public.schedule_plan" in sql and "'mp4-wait-abcdef12'" in sql:
                self.plan_ok = True
                self.order.append("plan")
            if "insert into public.schedule_runs" in sql and "'mp4-wait-abcdef12'" in sql:
                self.order.append("run")
                if self.fail_run:
                    raise RuntimeError("HTTP Error 400: Bad Request")
                if not self.plan_ok:
                    raise RuntimeError("HTTP Error 400: Bad Request (schedule_runs_slot_key_fkey)")
            return super().q(sql)

    _fkdb = _FKDB()
    _fk_exc = ""
    try:
        U.keep_upload_slot_done(_fkdb, "abcdef12-3456-7890-abcd-ef1234567890", row, upload)
    except Exception as exc:  # noqa: BLE001
        _fk_exc = type(exc).__name__ + ": " + str(exc)
    check("FK 순서 — 부모 슬롯이 없어도 keep_upload_slot_done 예외 0 · plan→run 순서",
          _fk_exc == "" and _fkdb.order == ["plan", "run"], _fk_exc + " " + str(_fkdb.order))

    _fkf = _FKDB(fail_run=True)
    _fkf_exc = ""
    try:
        U.keep_upload_slot_done(_fkf, "abcdef12-3456-7890-abcd-ef1234567890", row, upload)
    except Exception as exc:  # noqa: BLE001
        _fkf_exc = type(exc).__name__
    check("실행기록 insert 실패 → 슬롯 enabled=false 되돌림(안전장치 유지)",
          _fkf_exc == "RuntimeError" and any("update public.schedule_plan set enabled = false" in s
                                              and "'mp4-wait-abcdef12'" in s for s in _fkf.executed),
          _fkf_exc + " " + str(_fkf.executed[-2:])[:200])
    _ksrc = inspect.getsource(U.keep_upload_slot_done)
    check("시각 기준 uploaded_at(KST) 고정", "uploaded_at at time zone 'Asia/Seoul'" in _ksrc and "replace(tzinfo=KST)" in _ksrc)
    _djson = wait_up.split("|| ", 1)[1] if "|| " in wait_up else ""
    check("완료 슬롯 완료 detail 에 runner·handler 없음", bool(_djson) and '"runner"' not in _djson and '"handler"' not in _djson, _djson[:200])
    _rt = (HERE / "mw_routines.py").read_text(encoding="utf-8")
    check("mw_routines PLAN_SQL 은 runner='server' 만", "where enabled and coalesce(detail->>'runner', '') = 'server'" in _rt)
    check("_deadline_sweep 도 같은 plans(PLAN_SQL) 를 받는다", "_deadline_sweep(db, plans, runs" in _rt)
    check("promo return slot_key", promo.get("slot_key") == "dyn-promo-abcdef12", str(promo))

    # nyunkkambbak 홍보 제목 → 눈깜빡(홍보)
    db8 = FakeDB()
    row8 = {"id": "12345678-0000-0000-0000-000000000000", "channel": "nyunkkambbak", "channel_name": "눈깜빡",
            "title": "T", "slot_key": "night-nonshop-0300", "run_date": "2026-12-22", "meta": {}}
    U.promo_followup(db8, row8, upload)
    pro8 = next((s for s in db8.executed if "insert into public.schedule_plan" in s and "'dyn-promo-12345678'" in s), "")
    check("nyun promo title 눈깜빡(홍보)", "'눈깜빡(홍보)'" in pro8, pro8[:200])

    # publish_at 없음(예약 공개 없음) → dyn 행 없음 · slot_key ""
    db10 = FakeDB()
    row10 = {"id": "abcdef12-3456-7890-abcd-ef1234567890", "channel": "lighthouse", "channel_name": "등대지기",
             "title": "T", "slot_key": "night-nonshop-0300", "run_date": "2026-12-22", "meta": {}}
    up10 = {"ok": True, "mode": "uploaded", "video_id": "VID123", "url": "https://youtu.be/VID123"}
    promo10 = U.promo_followup(db10, row10, up10)
    plan10 = [s for s in db10.executed if "insert into public.schedule_plan" in s and ("'dyn-pub-" in s or "'dyn-promo-" in s)]
    check("no publish_at -> no dyn rows", len(plan10) == 0, str(len(plan10)))
    check("no publish_at -> slot_key empty", promo10.get("slot_key") == "", str(promo10))
    wait10 = next((s for s in db10.executed if "insert into public.schedule_plan" in s and "'mp4-wait-abcdef12'" in s), "")
    check("no publish_at 에도 업로드 완료 슬롯 유지", bool(wait10) and "'제작'" in wait10)

    # dry_run(실제 업로드 아님) → 전처럼 mp4-wait 를 끈다
    db11 = FakeDB()
    up11 = {"ok": True, "mode": "dry_run", "video_id": "dry-run-abcdef12", "url": "", "publish_at": ""}
    U.promo_followup(db11, row10, up11)
    check("dry_run still disables mp4-wait",
          any("set enabled = false" in s and "'mp4-wait-abcdef12'" in s for s in db11.executed), str(db11.executed[-2:])[:200])

    # ------------------------------------------------------------ 6) 폐기 경로(_run_discards) → mp4-wait 비활성화
    db9 = FakeDB(discard_rows=[{"id": "abcdef12-3456-7890-abcd-ef1234567890", "video_url": "", "thumb_url": "",
                                "file_path": "", "slot_key": "night-nonshop-0300", "run_date": "2026-12-22"}])
    F._run_discards(db9)
    check("discard disables mp4-wait",
          any("update public.schedule_plan set enabled = false" in s and "'mp4-wait-abcdef12'" in s for s in db9.executed),
          str(db9.executed[-3:])[:300])

    # ------------------------------------------------------------ 7) regex: 주간표 필터에 업로드·홍보 포함, 캐시 버프
    week = (HERE.parent / "js" / "week.js").read_text(encoding="utf-8")
    check("week VIDEO_CATEGORIES has 업로드", "'업로드'" in week.split("VIDEO_CATEGORIES = new Set(", 1)[1].split(");", 1)[0])
    check("week VIDEO_CATEGORIES has 홍보", "'홍보'" in week.split("VIDEO_CATEGORIES = new Set(", 1)[1].split(");", 1)[0])
    check("week mp4_pending label", "role === 'mp4_pending'" in week and "업로드 대기" in week)
    sb = (HERE.parent / "js" / "schedule-bridge.js").read_text(encoding="utf-8")
    check("bridge week v=18", "./week.js?v=18" in sb)
    mj = (HERE.parent / "js" / "main.js").read_text(encoding="utf-8")
    check("main bridge v=16", "./schedule-bridge.js?v=16" in mj)
    idx = (HERE.parent / "index.html").read_text(encoding="utf-8")
    check("index main v=77", "./js/main.js?v=77" in idx)
except Exception as exc:  # noqa: BLE001
    fails.append("EXCEPTION: " + type(exc).__name__ + ": " + str(exc))

if fails:
    print("FAILED:", len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK — mp4_wait_slot selfcheck passed")
sys.exit(0)
