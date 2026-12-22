# -*- coding: utf-8 -*-
"""selfcheck_dyn_promo_run.py — 고정댓글 게시 완료 시 dyn-promo-<rid8> schedule_runs done(🟢) 기록 검증 (2026-12-22)

DB·네트워크·외부패키지 없이 `python selfcheck_dyn_promo_run.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_upload as U  # noqa: E402
import mw_sns as S  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, rows=None, fail_on_schedule_runs=False):
        self.rows = rows or []
        self.sqls = []
        self.fail_on_schedule_runs = fail_on_schedule_runs

    def q(self, sql):
        self.sqls.append(sql)
        if self.fail_on_schedule_runs and "public.schedule_runs" in sql:
            raise RuntimeError("HTTP 544 timeout")
        if sql.strip().startswith("select"):
            return [{"rows": self.rows}]
        return []


try:
    from mw_core import KST

    today = datetime.now(KST).date().isoformat()

    # 1) record_dyn_promo_done — 슬롯 키·상태·노트·링크·evidence·멱등 upsert
    db1 = FakeDB()
    rid = "3f4690ef-0a82-4196-ba7f-833ac58321b7"
    key = U.record_dyn_promo_done(db1, rid, "Ncbtuh0KKmk", "UgxyeADblvGu8DpAR3V4AaABAg",
                                  "https://www.youtube.com/shorts/Ncbtuh0KKmk",
                                  "2026-12-22T08:35:28+09:00")
    check("record returns slot_key", key == "dyn-promo-3f4690ef", key)
    sql = db1.sqls[-1] if db1.sqls else ""
    check("insert schedule_runs", sql.startswith("insert into public.schedule_runs"), sql[:80])
    check("slot_key dyn-promo", "'dyn-promo-3f4690ef'" in sql)
    check("run_date today KST", f"'{today}'::date" in sql, sql[:220])
    check("attempt 1 · status done", "1, 'done'" in sql)
    check("note 고정댓글 게시 완료", "'고정댓글 게시 완료'" in sql)
    check("link_url youtube", "'https://www.youtube.com/shorts/Ncbtuh0KKmk'" in sql)
    check("evidence youtube_id", '"youtube_id": "Ncbtuh0KKmk"' in sql.replace("'", '"'))
    check("evidence comment_id", '"comment_id": "UgxyeADblvGu8DpAR3V4AaABAg"' in sql.replace("'", '"'))
    check("on conflict upsert", "on conflict (slot_key, run_date, attempt) do update set" in sql)
    check("upsert sets done", "status = 'done'" in sql and "updated_at = now()" in sql)

    # 2) 빈 review_id → 아무것도 안 씀
    db2 = FakeDB()
    check("empty rid no write", U.record_dyn_promo_done(db2, "", "v", "c", "u") == "" and db2.sqls == [])

    # 3) post_due_pinned_comments 성공 경로 — 고정댓글 등록 후 schedule_runs done 기록
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = {"id": rid, "channel": "nyunkkambbak", "title": "t", "slot_key": "emg-20261222-0450",
           "upload_video_id": "Ncbtuh0KKmk", "upload_url": "https://www.youtube.com/shorts/Ncbtuh0KKmk",
           "meta": {"pinned_pending": True, "comment_id": "", "publish_at_utc": past}}
    import mw_youtube_oauth as O
    _o = (O.account_for_channel, O.get_access_token, O.insert_comment)
    O.account_for_channel = lambda ch: "acc"
    O.get_access_token = lambda acc, channel="": "tok"
    O.insert_comment = lambda tok, vid, text: "UgxyeADblvGu8DpAR3V4AaABAg"
    orig_gpc = S.generate_pinned_comment
    try:
        S.generate_pinned_comment = lambda data, template: {"ok": True, "text": "📌 카피\n구독해 주세요.",
                                                            "model": "groq:test", "fallback": False, "reason": ""}
        db3 = FakeDB([row])
        n3 = U.post_due_pinned_comments(db3)
        check("post_due returns 1", n3 == 1, str(n3))
        sr_sqls = [s for s in db3.sqls if "insert into public.schedule_runs" in s]
        check("post_due writes schedule_runs", len(sr_sqls) == 1, str(len(sr_sqls)))
        sr = sr_sqls[0] if sr_sqls else ""
        check("post_due slot_key dyn-promo-3f4690ef", "'dyn-promo-3f4690ef'" in sr)
        check("post_due evidence comment_id", "UgxyeADblvGu8DpAR3V4AaABAg" in sr)
        check("post_due link_url", "https://www.youtube.com/shorts/Ncbtuh0KKmk" in sr.replace("'", ""))
        check("post_due meta posted", any("update public.mp4_reviews" in s and "pinned_status" in s for s in db3.sqls))

        # 4) schedule_runs 기록이 실패해도 홍보(고정댓글) 흐름은 그대로 완료
        db4 = FakeDB([row], fail_on_schedule_runs=True)
        n4 = U.post_due_pinned_comments(db4)
        check("schedule_runs fail → pinned still done", n4 == 1, str(n4))
        check("schedule_runs fail → meta posted", any("update public.mp4_reviews" in s and "pinned_status" in s and '"posted"' in s for s in db4.sqls))

        # 5) 실패(댓글 등록 오류) 경로에서는 schedule_runs 기록 안 함
        O.insert_comment = lambda tok, vid, text: (_ for _ in ()).throw(RuntimeError("403"))
        db5 = FakeDB([row])
        n5 = U.post_due_pinned_comments(db5)
        check("comment fail → no schedule_runs", n5 == 0 and not any("insert into public.schedule_runs" in s for s in db5.sqls))
    finally:
        O.account_for_channel, O.get_access_token, O.insert_comment = _o
        S.generate_pinned_comment = orig_gpc

    # 6) post_due_pinned_comments 안에서 record_dyn_promo_done 를 try/except 로 호출하는지
    src = inspect.getsource(U.post_due_pinned_comments)
    check("post_due calls record_dyn_promo_done in try", "record_dyn_promo_done(db," in src
          and "dyn-promo 완료 기록 실패" in src and "WARN" in src)
except Exception as exc:  # noqa: BLE001
    fails.append("EXCEPTION: " + type(exc).__name__ + ": " + str(exc))

if fails:
    print("FAILED:", len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK — dyn_promo_run selfcheck passed")
sys.exit(0)
