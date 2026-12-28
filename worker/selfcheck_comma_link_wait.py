# -*- coding: utf-8 -*-
"""selfcheck_comma_link_wait.py — 내수(쉼표의자리) 제휴 링크 대기 · 루다 호출 파이프라인 (2026-12-28 CML) 자체 점검.

DB·네트워크·외부패키지 없이 `python selfcheck_comma_link_wait.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_followup as F  # noqa: E402
import mw_hub_register as H  # noqa: E402
import mw_link_wait as L  # noqa: E402
import mw_meta_api as M  # noqa: E402
import mw_messages  # noqa: E402
import mw_upload as U  # noqa: E402
from mw_core import KST  # noqa: E402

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


RID = "aa9f3964-1111-4222-8333-944455556666"
OLD = "https://www.coupang.com/vp/products/45079642?itemId=161304182&vendorItemId=3380243040"
NEW = "https://link.coupang.com/a/jP1AfEYC9A"


def _row(link=OLD, channel="comma", mode="affiliate", with_cabinet=True):
    meta = {"link": link, "topic": "트라택 EVA 폼롤러", "pinned_pending": True,
            "pinned_due_at": "2026-12-28T09:31:00Z", "publish_at": "2026-12-28T18:30:00+09:00",
            "publish_at_utc": "2026-12-28T09:30:00Z"}
    if with_cabinet:
        meta["cabinet"] = {"page_id": "443670c1-3c75-8185-839f-c0b4e08ac930", "channel": channel,
                           "title": "트라택 EVA 폼롤러 원형 91cm",
                           "detail": {"commerce_mode": mode, "topic": "트라택 EVA 폼롤러 원형 91cm",
                                      "link": link, "price": 31980}}
    return {"id": RID, "channel": channel, "title": "91cm 롱 폼롤러로 등 전체 피로 풀기", "status": "approved",
            "upload_status": "", "upload_video_id": "", "upload_url": "", "followup_state": "",
            "slot_key": "shopq-20261228-05", "run_date": "2026-12-28", "meta": meta}


def _jsonb_literals(sql):
    out = []
    for m in re.finditer(r"'((?:[^']|'')*)'::jsonb", sql):
        raw = m.group(1).replace("''", "'")
        try:
            v = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(v, dict) and v:
            out.append(v)
    return out


class LinkWaitDB:
    """mp4_reviews 1행 상태를 들고 다니는 가짜 DB — CML SQL 계약을 그대로 흉내 낸다."""

    def __init__(self, row):
        self.row = row
        self.sqls = []
        self.tasks = []
        self.messages = []
        self.retry_ready = False
        self.existing_promo = ""
        self.existing_call_task = ""
        self.allow_reclaim = False
        self.fail_state_update = False

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split())
        low = s.lower()
        if low.startswith("select"):
            if "from public.mp4_reviews where id = " in s and "limit 1" in s:
                m = re.search(r"id = '([0-9a-fA-F-]+)'::uuid", s)
                if m and m.group(1) == self.row["id"]:
                    return [{"rows": [self.row]}]
                return [{"rows": []}]
            if "status = 'approved' and upload_status = ''" in s and "order by updated_at limit 2" in s:
                r = self.row
                if (r["status"] == "approved" and r["upload_status"] == ""
                        and r["followup_state"] in ("", "approved_ready")
                        and r["meta"].get("manual_check_required") != "true"):
                    return [{"rows": [r]}]
                return [{"rows": []}]
            if "coalesce(followup_state,'') = 'link_waiting'" in s and "order by updated_at limit 5" in s:
                r = self.row
                lw = r["meta"].get("link_waiting") or {}
                if (r["status"] == "approved" and r["upload_status"] == "uploaded"
                        and r["followup_state"] == "link_waiting" and lw.get("status") in ("waiting", "releasing")):
                    return [{"rows": [r]}]
                return [{"rows": []}]
            if "coalesce(followup_state,'') in ('', 'uploading')" in s and "not like 'https://link.coupang.com/%'" in s and "order by updated_at limit 3" in s:
                r = self.row
                if (r["channel"] == "comma" and r["status"] == "approved" and r["upload_status"] == "uploaded"
                        and r["followup_state"] in ("", "uploading")
                        and not str(r["meta"].get("link") or "").startswith("https://link.coupang.com/")):
                    return [{"rows": [r]}]
                return [{"rows": []}]
            if "desc_link_ok" in s and "order by updated_at limit 2" in s:
                r = self.row
                lw = r["meta"].get("link_waiting") or {}
                rel = lw.get("release") or {}
                if (self.retry_ready and r["status"] == "approved" and r["upload_status"] == "uploaded"
                        and lw.get("status") == "released" and str(rel.get("desc_link_ok")).lower() == "false"
                        and int(rel.get("desc_tries") or 0) < 3):
                    return [{"rows": [r]}]
                return [{"rows": []}]
            if "from public.tasks" in s and "[홍보 후속]" in s:
                return [{"rows": ([{"id": self.existing_promo}] if self.existing_promo else [])}]
            if "from public.tasks" in s and "[제휴 링크]" in s:
                return [{"rows": ([{"id": self.existing_call_task}] if self.existing_call_task else [])}]
            return [{"rows": []}]
        if "insert into public.tasks" in s:
            self.tasks.append(s)
            return [{"id": "task-uuid-0001"}]
        if "insert into public.messages" in s:
            self.messages.append(s)
            return [{"id": "msg-0001"}]
        if "update public.mp4_reviews" in s:
            return self._apply_update(s)
        return []

    def _apply_update(self, sql):
        row = self.row
        lits = _jsonb_literals(sql)
        if "set followup_state = 'uploading'" in sql:
            if row["status"] == "approved" and row["upload_status"] == "" and row["followup_state"] in ("", "approved_ready"):
                row["followup_state"] = "uploading"
                return [{"id": row["id"]}]
            return []
        if "uploaded_at = now()" in sql and "upload_status = " in sql:
            row["upload_status"] = "uploaded"
            row["upload_video_id"] = "vid00000001"
            row["upload_url"] = "https://www.youtube.com/shorts/vid00000001"
            return []
        if "followup_state = 'link_waiting'" in sql:
            if self.fail_state_update:
                raise RuntimeError("state update failed")
            if row["followup_state"] == "link_waiting":
                return []
            row["followup_state"] = "link_waiting"
            mm = row["meta"].setdefault("link_waiting", {})
            for v in lits:
                if v.get("status") == "waiting":
                    mm.update(v)
            return [{"id": row["id"]}]
        if "jsonb_build_object('link_waiting'" in sql:
            mm = row["meta"].setdefault("link_waiting", {})
            for v in lits:
                if v.get("status") == "releasing":
                    ok_claim = mm.get("status") == "waiting" or (mm.get("status") == "releasing" and self.allow_reclaim)
                    if not ok_claim:
                        return []
                    mm.update(v)
                    return [{"id": row["id"]}]
                if v.get("status") == "waiting" and "claim_at" in v:
                    if mm.get("status") != "releasing":
                        return []
                    mm.update(v)
                    return []
                if v.get("status") == "released":
                    mm.update(v)
                    row["followup_state"] = "promo_done"
                    for w in lits:
                        if isinstance(w.get("hub"), dict):
                            row["meta"]["hub"] = w["hub"]
                    return []
                if "desc_link_ok" in v or "desc_tries" in v or "desc_alerted" in v:
                    rel = mm.setdefault("release", {})
                    rel.update(v)
                    return []
            for v in lits:
                if "task_id" in v or "notify_ok" in v:
                    mm.update(v)
            return []
        return []


# ------------------------------------------------------------------ 1) 스위치·순수 함수
try:
    os.environ.pop("COMMA_REQUIRE_AFFILIATE_LINK", None)
    on_default = L.comma_link_wait_enabled()
    offs = []
    for val in ("0", "false", "OFF", " no "):
        with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": val}):
            offs.append(L.comma_link_wait_enabled())
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}):
        on1 = L.comma_link_wait_enabled()
    check("종료 스위치 COMMA_REQUIRE_AFFILIATE_LINK — 미설정 기본 ON · 0/false/off/no → OFF · 1 → ON",
          on_default is True and offs == [False, False, False, False] and on1 is True,
          f"{on_default}/{offs}/{on1}")
    check("is_comma_tracking_link — https://link.coupang.com/ 만 True(원본 쿠팡·http·빈 값 False · 공백 다듬음)",
          L.is_comma_tracking_link("https://link.coupang.com/a/jP1xLSmv0u") is True
          and L.is_comma_tracking_link("  https://link.coupang.com/a/x  ") is True
          and L.is_comma_tracking_link(OLD) is False
          and L.is_comma_tracking_link("http://link.coupang.com/a/x") is False
          and L.is_comma_tracking_link("") is False)
    check("comma_link_wait_needed — comma 제휴 행 + 원본 링크 → True · 추적 링크 → False",
          L.comma_link_wait_needed(_row(OLD)) is True and L.comma_link_wait_needed(_row(NEW)) is False)
    check("comma_link_wait_needed — 직구(commafinds)·비제휴(resale)·캐비넷 아님 → False",
          L.comma_link_wait_needed(_row(OLD, channel="commafinds")) is False
          and L.comma_link_wait_needed(_row(OLD, mode="resale")) is False
          and L.comma_link_wait_needed(_row(OLD, with_cabinet=False)) is False)
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "0"}):
        check("스위치 OFF → comma_link_wait_needed False(기존 동작)",
              L.comma_link_wait_needed(_row(OLD)) is False)
    tt, td = L.link_wait_task_text(_row(OLD))
    check("루다 호출 task 문구 — 제목 [제휴 링크] 쉼표의자리 · … · 설명에 원본 링크·mp4_review_id·자동 해제 안내",
          tt.startswith("[제휴 링크] 쉼표의자리 · ") and len(tt) <= 180
          and OLD in td and RID in td and "link.coupang.com" in td and "루다" in td
          and "20초" in td and "두 번 하지 않습니다" in td, td[:120])
    nt = L.link_wait_notify_text(_row(OLD))
    check("메신저 1줄 문구 — 🔗 [제휴 링크 필요] · 영상 ID 포함 · 3500자 이하",
          nt.startswith("🔗 [제휴 링크 필요] 쉼표의자리 · ") and "link.coupang.com" in nt and len(nt) <= 3500)
except Exception as error:  # noqa: BLE001
    check("스위치·순수 함수 블록 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 2) 업로드 완료 → link_waiting + 루다 호출 1회
promo_calls, hub_calls, keep_calls, desc_calls = [], [], [], []


def _fake_promo(db, row, upload):
    promo_calls.append((row.get("id"), upload.get("mode"), upload.get("video_id")))
    return {"task_id": "promo-task-0001", "slot_key": "dyn-promo-aa9f3964", "run_date": "2026-12-28"}


def _fake_hub(db, row, upload=None):
    hub_calls.append((row.get("id"), upload.get("mode") if isinstance(upload, dict) else ""))
    return {"ok": True, "slug": "cab-443670c13c7581b48621d25ec59a4ea0"}


def _fake_keep(db, review_id, row, upload, now=None, promo_slot=""):
    keep_calls.append(review_id)
    return "mp4-wait-" + review_id[:8]


def _fake_desc(row, old_link, new_link, token=""):
    desc_calls.append((old_link, new_link))
    return {"ok": True, "changed": True, "note": "설명란 링크 교체"}


def _run_approved_upload_wait():
    db = LinkWaitDB(_row(OLD))
    up = {"ok": True, "mode": "uploaded", "video_id": "vid00000001", "url": "https://www.youtube.com/shorts/vid00000001",
          "publish_at": "2026-12-28T18:30:00+09:00", "publish_at_utc": "2026-12-28T09:30:00Z",
          "pinned_pending": True, "pinned_due_at": "2026-12-28T09:31:00Z", "pinned_model": ""}
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(U, "ensure_affiliate_link", lambda d, r: None), \
            patch.object(U, "upload_review", lambda d, r: dict(up)), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "keep_upload_slot_done", _fake_keep), \
            patch.object(H, "register_hub_product", _fake_hub), \
            patch.object(mw_messages, "insert_reply", lambda d, k, body, t: (db.messages.append(body) or "msg-0001")):
        n = F._run_approved(db)
    return db, n


try:
    db1, n1 = _run_approved_upload_wait()
    lw1 = (db1.row["meta"].get("link_waiting") or {})
    check("업로드 완료 + 원본 링크 → followup_state='link_waiting' · meta.link_waiting.status='waiting'(원본 링크 보관)",
          n1 == 1 and db1.row["followup_state"] == "link_waiting" and lw1.get("status") == "waiting"
          and lw1.get("link") == OLD and bool(lw1.get("at")), str(lw1)[:160])
    check("업로드 대기 분기 — 홍보 후속(promo_followup)·자체 허브 등록 호출 0 (원본 URL 선게시 금지)",
          promo_calls == [] and hub_calls == [], f"promo={promo_calls} hub={hub_calls}")
    check("업로드 대기 분기 — mp4-wait 제작 완료 슬롯 유지(keep_upload_slot_done) 1회",
          keep_calls == [RID], str(keep_calls))
    check("루다 자동 호출 — public.tasks 대기 행 1건(assignee '루다' · pending · [제휴 링크] 제목·설명) +",
          len(db1.tasks) == 1 and "'pending', '루다'" in db1.tasks[0] and "[제휴 링크] 쉼표의자리" in db1.tasks[0]
          and RID in db1.tasks[0], str(len(db1.tasks)))
    check("루다 자동 호출 — 사내 메신저 1줄(insert_reply ruda) · meta.link_waiting.task_id·notify_ok 기록",
          len(db1.messages) == 1 and "🔗 [제휴 링크 필요]" in db1.messages[0]
          and lw1.get("task_id") == "task-uuid-0001" and lw1.get("notify_ok") is True,
          f"msgs={len(db1.messages)} lw={str(lw1)[:120]}")

    # 2-2) 같은 영상 중복 호출 금지 — 다음 tick(링크 없음) → 호출 0
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub), \
            patch.object(mw_messages, "insert_reply", lambda d, k, body, t: (db1.messages.append(body) or "msg-0001")):
        r_wait = L.tick_comma_link_wait(db1, now=datetime(2026, 12, 28, 11, 0, 0, tzinfo=KST))
        r_again = L.ensure_comma_link_wait_call(db1, RID)
        r_wait2 = L.tick_comma_link_wait(db1, now=datetime(2026, 12, 28, 11, 0, 20, tzinfo=KST))
    check("링크 없음 tick — 해제 0 · 루다 호출 중복 0(task 1건·메신저 1줄 그대로) · 홍보·허브·설명란 호출 0",
          r_wait == 0 and r_wait2 == 0 and len(db1.tasks) == 1 and len(db1.messages) == 1
          and r_again.get("called") is False and promo_calls == [] and hub_calls == [] and desc_calls == [],
          f"wait={r_wait}/{r_wait2} tasks={len(db1.tasks)} msgs={len(db1.messages)}")

    # 2-3) 추적 링크 도착 → 같은 tick 자동 해제 1회
    db1.row["meta"]["link"] = NEW
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub):
        r_rel = L.tick_comma_link_wait(db1, now=datetime(2026, 12, 28, 11, 1, 0, tzinfo=KST))
        r_rel2 = L.tick_comma_link_wait(db1, now=datetime(2026, 12, 28, 11, 1, 20, tzinfo=KST))
    lw_rel = db1.row["meta"].get("link_waiting") or {}
    rel1 = lw_rel.get("release") or {}
    check("추적 링크 감지 → 해제 1회 · followup_state='promo_done' · link_waiting.status='released'(tracking_link)",
          r_rel == 1 and r_rel2 == 0 and db1.row["followup_state"] == "promo_done"
          and lw_rel.get("status") == "released" and lw_rel.get("released_by") == "tracking_link", str(lw_rel)[:200])
    check("해제 — 설명란 링크 교체(원본→추적) · 자체 허브 등록 · 홍보 후속 각 1회 · 두 번째 tick 에 중복 0",
          desc_calls == [(OLD, NEW)] and len(hub_calls) == 1 and len(promo_calls) == 1
          and rel1.get("hub_ok") is True and rel1.get("desc_link_ok") is True
          and rel1.get("promo_task_id") == "promo-task-0001" and rel1.get("dyn_promo_slot") == "dyn-promo-aa9f3964",
          f"desc={len(desc_calls)} hub={len(hub_calls)} promo={len(promo_calls)} rel={rel1}")
    check("해제 — meta.hub 기록(자체 허브 slug · ok) + link_waiting.release 결과 저장",
          (db1.row["meta"].get("hub") or {}).get("ok") is True
          and (db1.row["meta"].get("hub") or {}).get("slug") == "cab-443670c13c7581b48621d25ec59a4ea0")
    check("해제 — 프로모션 upload 맥락(publish_at·video_id·url) 이 promo_followup 에 그대로 전달",
          promo_calls and promo_calls[0][1] == "uploaded" and promo_calls[0][2] == "vid00000001",
          str(promo_calls))
except Exception as error:  # noqa: BLE001
    check("업로드·해제 시나리오 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 3) 종료 스위치 OFF·점유 회수·설명란 재시도
try:
    # 3-1) 스위치 OFF — 대기 행은 기존 동작으로 해제(설명란 교체 생략)
    db2 = LinkWaitDB(_row(OLD))
    db2.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000002", "followup_state": "link_waiting"})
    db2.row["meta"]["link_waiting"] = {"status": "waiting", "at": "2026-12-28T10:00:00+09:00", "link": OLD,
                                       "task_id": "task-uuid-0001", "notify_ok": True}
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "0"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub):
        r_sw = L.tick_comma_link_wait(db2, now=datetime(2026, 12, 28, 11, 5, 0, tzinfo=KST))
    lw2 = db2.row["meta"].get("link_waiting") or {}
    check("종료 스위치 OFF + 원본 링크 대기 행 → 해제(released_by='switch_off') · 설명란 교체 0 · 홍보 1회",
          r_sw == 1 and lw2.get("released_by") == "switch_off" and desc_calls == [] and len(promo_calls) == 1
          and db2.row["followup_state"] == "promo_done", str(lw2)[:160])

    # 3-2) releasing 점유 — 방금 잡은 점유는 건너뛰고 10분 넘은 점유는 회수해 해제
    db3 = LinkWaitDB(_row(NEW))
    db3.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000003", "followup_state": "link_waiting"})
    fresh = (datetime(2026, 12, 28, 11, 10, 0, tzinfo=KST)).isoformat(timespec="seconds")
    db3.row["meta"]["link_waiting"] = {"status": "releasing", "claim_at": fresh, "link": OLD}
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub):
        r_fresh = L.tick_comma_link_wait(db3, now=datetime(2026, 12, 28, 11, 11, 0, tzinfo=KST))
        db3.allow_reclaim = True      # 10분 넘은 점유 — 원자 점유 SQL(claim_at < now()-10분) 통과
        r_stale = L.tick_comma_link_wait(db3, now=datetime(2026, 12, 28, 11, 21, 0, tzinfo=KST))
    check("releasing 점유 — 1분 지난 점유는 대기(해제 0) · 10분 넘은 점유는 회수해 해제 1회",
          r_fresh == 0 and r_stale == 1 and (db3.row["meta"].get("link_waiting") or {}).get("status") == "released",
          f"fresh={r_fresh} stale={r_stale}")

    # 3-3) 설명란 교체 실패 → released 는 되고, 1분 뒤 tick 이 재시도해 성공하면 desc_link_ok True
    db4 = LinkWaitDB(_row(NEW))
    db4.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000004", "followup_state": "link_waiting"})
    db4.row["meta"]["link_waiting"] = {"status": "waiting", "at": "2026-12-28T10:00:00+09:00", "link": OLD,
                                       "task_id": "task-uuid-0001", "notify_ok": True}
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(H, "register_hub_product", _fake_hub), \
            patch.object(L, "update_description_link", lambda r, o, n, token="": {"ok": False, "changed": False, "error": "GET 500"}):
        r_fail = L.tick_comma_link_wait(db4, now=datetime(2026, 12, 28, 11, 15, 0, tzinfo=KST))
    rel4 = ((db4.row["meta"].get("link_waiting") or {}).get("release") or {})
    check("설명란 교체 실패 → 해제는 그대로(release·promo 1회) · release.desc_link_ok=False 기록",
          r_fail == 1 and rel4.get("desc_link_ok") is False and rel4.get("desc_link_error") == "GET 500"
          and len(promo_calls) == 1, str(rel4)[:160])
    db4.retry_ready = True
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(H, "register_hub_product", _fake_hub), \
            patch.object(L, "update_description_link", _fake_desc):
        r_retry = L.tick_comma_link_wait(db4, now=datetime(2026, 12, 28, 11, 16, 0, tzinfo=KST))
        r_retry2 = L.tick_comma_link_wait(db4, now=datetime(2026, 12, 28, 11, 17, 0, tzinfo=KST))
    rel4b = ((db4.row["meta"].get("link_waiting") or {}).get("release") or {})
    check("설명란 재시도 — 1분 뒤 tick 이 update_description_link 1회 재호출 → desc_link_ok True · desc_tries 1 · 해제 건수 0",
          r_retry == 0 and r_retry2 == 0 and rel4b.get("desc_link_ok") is True and int(rel4b.get("desc_tries") or 0) == 1
          and len(desc_calls) == 1 and len(promo_calls) == 1, str(rel4b)[:160])
    # 3-4) 해제 재시도 — 같은 영상의 [홍보 후속] task 가 이미 있으면 promo_followup 재호출 0(기존 id 재사용)
    db5 = LinkWaitDB(_row(NEW))
    db5.existing_promo = "promo-task-OLD"
    db5.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000005", "followup_state": "link_waiting"})
    db5.row["meta"]["link_waiting"] = {"status": "waiting", "at": "2026-12-28T10:00:00+09:00", "link": OLD,
                                       "task_id": "task-uuid-0001", "notify_ok": True}
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub):
        r_dup = L.tick_comma_link_wait(db5, now=datetime(2026, 12, 28, 11, 30, 0, tzinfo=KST))
    rel5 = ((db5.row["meta"].get("link_waiting") or {}).get("release") or {})
    check("해제 재시도 중복 방지 — 기존 [홍보 후속] task 있으면 promo_followup 재호출 0 · 기존 id 재사용",
          r_dup == 1 and promo_calls == [] and rel5.get("promo_task_id") == "promo-task-OLD",
          f"promo={promo_calls} rel={str(rel5)[:120]}")
except Exception as error:  # noqa: BLE001
    check("종료 스위치·점유 회수·설명란 재시도 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 4) update_description_link — videos.update(part=snippet) 계약
try:
    seen = []

    def _api_factory(mode):
        def _api(method, url, token, body=None, timeout=30):
            seen.append((method, url, body))
            if method == "GET":
                if mode == "get500":
                    return 500, {"error": "backend"}
                desc = "제목\n\n참고: " + (OLD if mode != "missing_old" else "https://other.example/x") + "\n끝"
                if mode == "already":
                    desc = "제목\n\n참고: " + NEW + "\n끝"
                return 200, {"items": [{"snippet": {"title": "T", "description": desc, "tags": ["a", "b"],
                                                    "categoryId": "22", "defaultLanguage": "ko",
                                                    "defaultAudioLanguage": "ko"}}]}
            if method == "PUT":
                if mode == "put403":
                    return 403, {"error": "forbidden"}
                return 200, {"snippet": {"description": body["snippet"]["description"]}}
            return 500, {}
        return _api

    row = {"id": RID, "channel": "comma", "upload_video_id": "vidXYZ", "meta": {}}
    with patch.object(L, "_yt_api_json", _api_factory("ok")):
        ok_res = L.update_description_link(row, OLD, NEW, token="tok")
    put_body = [b for (m, u, b) in seen if m == "PUT"][0]
    sn = put_body["snippet"]
    check("update_description_link — GET→PUT(snippet) 로 원본 링크만 추적 링크로 교체 · 제목·태그·categoryId·언어 보존",
          ok_res.get("ok") is True and ok_res.get("changed") is True and OLD not in sn["description"]
          and NEW in sn["description"] and sn["title"] == "T" and sn["tags"] == ["a", "b"]
          and sn["categoryId"] == "22" and sn["defaultLanguage"] == "ko"
          and sn["defaultAudioLanguage"] == "ko" and put_body["id"] == "vidXYZ", str(ok_res))
    seen.clear()
    with patch.object(L, "_yt_api_json", _api_factory("already")):
        r_al = L.update_description_link(row, OLD, NEW, token="tok")
    check("update_description_link — 이미 추적 링크 포함 → 변경 0(ok True · PUT 0회)",
          r_al.get("ok") is True and r_al.get("changed") is False and not any(m == "PUT" for m, _, _ in seen))
    seen.clear()
    with patch.object(L, "_yt_api_json", _api_factory("missing_old")):
        r_mi = L.update_description_link(row, OLD, NEW, token="tok")
    check("update_description_link — 설명란에 원본 링크 없음(수동 편집 등) → 변경 0(ok True · PUT 0회)",
          r_mi.get("ok") is True and r_mi.get("changed") is False and not any(m == "PUT" for m, _, _ in seen))
    with patch.object(L, "_yt_api_json", _api_factory("get500")):
        r_g = L.update_description_link(row, OLD, NEW, token="tok")
    with patch.object(L, "_yt_api_json", _api_factory("put403")):
        r_p = L.update_description_link(row, OLD, NEW, token="tok")
    check("update_description_link — GET 500 · PUT 403 → ok False(예외 없음) · 원본 링크 아님(new) → ok False",
          r_g.get("ok") is False and "GET 500" in str(r_g.get("error"))
          and r_p.get("ok") is False and "PUT 403" in str(r_p.get("error"))
          and L.update_description_link(row, OLD, OLD, token="tok").get("ok") is False)
    check("update_description_link — video_id 없음 → ok False",
          L.update_description_link({"id": RID, "channel": "comma", "upload_video_id": ""}, OLD, NEW, token="tok").get("ok") is False)
except Exception as error:  # noqa: BLE001
    check("update_description_link 블록 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 5) 고정댓글·IG 릴스 게이트 (대기 중 게시 금지)
try:
    pd_src = inspect.getsource(U.post_due_pinned_comments)
    check("고정댓글 SQL·코드 — link_waiting='waiting' 행 제외(<> 'waiting' + 코드 continue)",
          "link_waiting" in pd_src and "<> 'waiting'" in pd_src
          and '== "waiting":' in pd_src and "내수 제휴 링크 대기" in pd_src)
    rc_sql = M.reels_candidate_sql()
    check("IG 릴스 후보 SQL — link_waiting='waiting' 제외 · tick_instagram_reels 코드 게이트",
          "link_waiting" in rc_sql and "<> 'waiting'" in rc_sql and "link_waiting" in inspect.getsource(M.tick_instagram_reels))

    class _PinDB:
        def __init__(self, rows):
            self.rows, self.sqls = rows, []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.rows}]
            return []

    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    prow = {"id": RID, "channel": "comma", "title": "t", "slot_key": "", "upload_video_id": "vid1", "upload_url": "",
            "meta": {"pinned_pending": True, "comment_id": "", "publish_at_utc": past, "link": OLD,
                     "link_waiting": {"status": "waiting", "at": "2026-12-28T10:00:00+09:00", "link": OLD}}}
    import mw_youtube_oauth as O
    orig_o = (O.account_for_channel, O.get_access_token, O.insert_comment)
    O.account_for_channel = lambda ch: (_ for _ in ()).throw(AssertionError("대기 중에는 고정댓글 계정 조회 금지"))
    O.get_access_token = lambda *a, **k: (_ for _ in ()).throw(AssertionError("대기 중에는 토큰 조회 금지"))
    O.insert_comment = lambda *a, **k: (_ for _ in ()).throw(AssertionError("대기 중에는 고정댓글 금지"))
    dbp = _PinDB([prow])
    try:
        n_pin = U.post_due_pinned_comments(dbp)
    finally:
        O.account_for_channel, O.get_access_token, O.insert_comment = orig_o
    check("post_due_pinned_comments — link_waiting='waiting' 행은 due 지나도 게시 0(계정·댓글 호출 0 · blocked 기록 0)",
          n_pin == 0 and not any("pinned_status" in s for s in dbp.sqls), f"n={n_pin}")
except Exception as error:  # noqa: BLE001
    check("고정댓글·릴스 게이트 블록 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 6) 연결(배선) 정적 확인
try:
    ra_src = inspect.getsource(F._run_approved)
    tf_src = inspect.getsource(F.tick_followup)
    rd_src = inspect.getsource(F._run_discards)
    check("_run_approved — 업로드 성공 + comma_link_wait_needed → start_comma_link_wait 분기 (기존 홍보·허브 경로는 else)",
          "comma_link_wait_needed_for(db, rid, row2)" in ra_src and "start_comma_link_wait(db, rid, res)" in ra_src
          and "if str(res.get(\"mode\") or \"\") == \"uploaded\"" in ra_src)
    check("tick_followup — tick_comma_link_wait 호출(고정댓글보다 먼저) · 반환에 link_wait 포함",
          "tick_comma_link_wait(db)" in tf_src and '"link_wait": link_wait' in tf_src
          and tf_src.find("tick_comma_link_wait(db)") < tf_src.find("post_due_pinned_comments(db)"))
    check("_run_discards — link_waiting 상태로 폐기된 행도 정리 대상(빈 상태와 함께)",
          rd_src.count("in ('', 'link_waiting')") >= 2)
    check("상수·스위치 존재 — COMMA_LINK_REQUIRE_ENV · COMMA_TRACK_PREFIX · LINK_WAIT_* ",
          L.COMMA_LINK_REQUIRE_ENV == "COMMA_REQUIRE_AFFILIATE_LINK"
          and L.COMMA_TRACK_PREFIX == "https://link.coupang.com/" and L.LINK_WAIT_STALE_MIN == 10
          and L.LINK_WAIT_DESC_MAX_TRIES == 3)
except Exception as error:  # noqa: BLE001
    check("배선 정적 확인 블록 예외 없음", False, f"{type(error).__name__}: {error}")


# ------------------------------------------------------------------ 7) v1.1(뮤즈 TASK-364 필수 보완 2) — 시작 실패 복구 · 원자성
try:
    # 7-1) 시작 기록 실패 → ok False(성공으로 반환 안 함) → tick 복구 스캔이 다시 시작(waiting + 루다 호출 1회)
    db6 = LinkWaitDB(_row(OLD))
    db6.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000006",
                    "upload_url": "https://www.youtube.com/shorts/vid00000006", "followup_state": "uploading"})
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    db6.fail_state_update = True
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "keep_upload_slot_done", _fake_keep), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub), \
            patch.object(mw_messages, "insert_reply", lambda d, k, body, t: (d.messages.append(body) or "msg-0001")):
        st_fail = L.start_comma_link_wait(db6, RID, {"mode": "uploaded", "video_id": "vid00000006",
                                                      "url": "https://www.youtube.com/shorts/vid00000006", "publish_at": ""})
        fs_after_fail = db6.row["followup_state"]
        tasks_after_fail, msgs_after_fail = len(db6.tasks), len(db6.messages)
        db6.fail_state_update = False
        r_rec = L.tick_comma_link_wait(db6, now=datetime(2026, 12, 28, 11, 40, 0, tzinfo=KST))
        r_rec2 = L.tick_comma_link_wait(db6, now=datetime(2026, 12, 28, 11, 40, 20, tzinfo=KST))
    lw6 = db6.row["meta"].get("link_waiting") or {}
    check("시작 기록 실패 → ok False 반환(성공 아님) · task·메신저 0 · followup_state='uploading' 유지",
          st_fail.get("ok") is False and fs_after_fail == "uploading" and tasks_after_fail == 0 and msgs_after_fail == 0,
          f"{st_fail} fs={fs_after_fail}")
    check("복구 스캔 — 업로드 완료·시작 못 탄 행을 다음 tick 이 다시 시작: link_waiting waiting + 루다 호출 1회 · 반복 tick 중복 0",
          lw6.get("status") == "waiting" and db6.row["followup_state"] == "link_waiting"
          and len(db6.tasks) == 1 and len(db6.messages) == 1 and lw6.get("notify_ok") is True
          and r_rec == 0 and r_rec2 == 0 and promo_calls == [] and hub_calls == [],
          f"lw={str(lw6)[:100]} tasks={len(db6.tasks)} msgs={len(db6.messages)}")

    # 7-2) 이미 다른 tick 이 releasing 점유(fresh)한 행은 원자 점유 조건이 막는다 — 해제 0
    db7 = LinkWaitDB(_row(NEW))
    db7.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000007", "followup_state": "link_waiting"})
    db7.row["meta"]["link_waiting"] = {"status": "releasing", "claim_at": "2026-12-28T11:40:00+09:00", "link": OLD}
    promo_calls.clear(); hub_calls.clear(); desc_calls.clear()
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "promo_followup", _fake_promo), \
            patch.object(L, "update_description_link", _fake_desc), \
            patch.object(H, "register_hub_product", _fake_hub):
        r_block = L.tick_comma_link_wait(db7, now=datetime(2026, 12, 28, 11, 40, 20, tzinfo=KST))
    claim_sqls = [q for q in db7.sqls if "status = 'releasing'" in q and "update public.mp4_reviews" in q]
    check("원자 점유 SQL — 점유 조건이 waiting 또는 releasing+claim_at 10분 초과만 허용(동시 tick 이중 해제 0)",
          r_block == 0 and not promo_calls and "'waiting'" in inspect.getsource(L.tick_comma_link_wait)
          and "claim_at')::timestamptz < now() - interval '10 minutes'" in inspect.getsource(L.tick_comma_link_wait),
          f"r_block={r_block} promo={len(promo_calls)} claim_sqls={len(claim_sqls)}")

    # 7-3) ensure — task insert 뒤 task_id 기록 전에 끊긴 경우: 설명의 mp4_review_id 로 기존 [제휴 링크] task 재사용(중복 0)
    db8 = LinkWaitDB(_row(OLD))
    db8.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000008", "followup_state": "link_waiting"})
    db8.row["meta"]["link_waiting"] = {"status": "waiting", "at": "2026-12-28T10:00:00+09:00", "link": OLD}
    db8.existing_call_task = "task-OLD-0001"
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(mw_messages, "insert_reply", lambda d, k, body, t: (d.messages.append(body) or "msg-0001")):
        res8 = L.ensure_comma_link_wait_call(db8, RID)
    lw8 = db8.row["meta"].get("link_waiting") or {}
    check("루다 호출 재사용 — [제휴 링크] task 가 이미 있으면 insert 0 · 기존 id 기록 · 메신저 1줄",
          len(db8.tasks) == 0 and res8.get("task_id") == "task-OLD-0001" and lw8.get("task_id") == "task-OLD-0001"
          and len(db8.messages) == 1, f"tasks={len(db8.tasks)} res={res8}")

    # 7-4) 설명란 교체 3회 소진 → 메신저 1줄 경보(1회)
    db9 = LinkWaitDB(_row(NEW))
    db9.row.update({"upload_status": "uploaded", "upload_video_id": "vid00000009", "followup_state": "link_waiting"})
    db9.row["meta"]["link_waiting"] = {"status": "released", "link": OLD, "released_by": "tracking_link",
                                       "release": {"desc_link_ok": False, "desc_tries": 2}}
    db9.retry_ready = True
    with patch.dict(os.environ, {"COMMA_REQUIRE_AFFILIATE_LINK": "1"}), \
            patch.object(L, "update_description_link", lambda r, o, n, token="": {"ok": False, "changed": False, "error": "GET 500"}), \
            patch.object(mw_messages, "insert_reply", lambda d, k, body, t: (d.messages.append(body) or "msg-0001")):
        L.tick_comma_link_wait(db9, now=datetime(2026, 12, 28, 11, 50, 0, tzinfo=KST))
    rel9 = ((db9.row["meta"].get("link_waiting") or {}).get("release") or {})
    check("설명란 교체 3회 소진 — 경보 메신저 1줄 + desc_alerted 기록(1회)",
          len(db9.messages) == 1 and "설명란 링크 교체 실패" in db9.messages[0] and rel9.get("desc_alerted") is True,
          f"msgs={len(db9.messages)} rel={str(rel9)[:120]}")
except Exception as error:  # noqa: BLE001
    check("v1.1 복구·원자성 블록 예외 없음", False, f"{type(error).__name__}: {error}")


if fails:
    print(f"FAIL ({len(fails)}건 / {total})")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total} · exit 0")
