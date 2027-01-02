# -*- coding: utf-8 -*-
"""selfcheck_flyer_stats.py — 전단지 제휴 4차 성과·A/B·관제실 1칸·허브 비콘(mw_flyer_stats + UI 정적) 자체 점검 (2026-12-29 FC-6).

DB·네트워크 없음(FakeDB · 가짜 인사이트 fetch) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A Threads 인사이트 응답 해석 — 받은 키만(못 받은 키는 넣지 않는다)
  B D+1·D+3·D+7 판정 (posted_at KST 날짜)
  C sync_threads_insights — due 만 조회 · 모르는 키 버림 · 실패/빈 응답은 행 없음 · upsert 실패 표시
  D sync_hub_events — 어제·오늘 KST 하루 델타 · 오늘 활성 카드 0/0(실제 0) · 어제는 이벤트 행만
  E save_manual_console — 빠진 값은 키 없음(0 아님) · cumulative↔period · flyer_id NULL 기본 · 검증 실패
  F build_snapshot — posts/views/hub_clicks/partner_clicks/est_revenue_krw · by_partner · null 정직성 · 누적 최신/비누적 합
  G brief_line · snapshot_has_data — 미확인 표기 · 데이터 없으면 숨김
  H ab_report — 게시 순서 교대 · 요일 분포 · 표본 3건 미만 '경향' · 7일 미만 '집계 중' 제외 · CTR · 수익/1,000조회
  I write_snapshot_payload · sync_flyer — partners.flyer 교체+되읽기 · no_snapshot · 실패 격리
  J UI 정적 — 관제실 전단지 제휴 1칸(새 탭 0 · 쉬운 말 · 미확인) · js/traffic.js · js/hub-partners.js 비콘 · hub.html/traffic v5
"""
import copy
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_stats as S  # noqa: E402
from mw_core import KST  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


class FakeDB:
    """q(sql) — (needle in sql) 규칙을 먼저 맞춘 응답을 돌려준다. 없으면 []."""

    def __init__(self, rules=None, boom_needle=None):
        self.rules = list(rules or [])
        self.boom_needle = boom_needle
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if self.boom_needle and self.boom_needle in sql:
            raise RuntimeError("boom")
        for needle, resp in self.rules:
            if needle in sql:
                return resp(sql) if callable(resp) else resp
        return []

    def find(self, needle):
        return [s for s in self.sqls if needle in s]


NOW = datetime(2026, 12, 29, 20, 0, tzinfo=KST)
TODAY = date(2026, 12, 29)


def row_ins(rows):
    return [{"rows": rows}]


# ====================================================================== A. Threads 인사이트 응답 해석
m = S._parse_insights({"data": [
    {"name": "views", "values": [{"value": 120}]},
    {"name": "likes", "values": [{"value": 3}]},
    {"name": "shares", "values": [{"value": 9}]},
    {"name": "replies", "values": []},
    {"name": "reposts", "values": [{"value": "2"}]},
]})
check("A1 받은 키만 — views 120 · likes 3 · reposts 2 (문자열도 정수)",
      m == {"views": 120, "likes": 3, "reposts": 2}, m)
check("A2 모르는 지표(shares)·빈 values(replies) 는 키 없음(0 아님)", "shares" not in m and "replies" not in m)
check("A3 dict 아님 → {}", S._parse_insights(None) == {} and S._parse_insights([]) == {})
check("A4 value None · bool 은 버림",
      S._parse_insights({"data": [{"name": "views", "values": [{"value": None}]},
                                  {"name": "likes", "values": [{"value": True}]}]}) == {})

# ====================================================================== B. D+1·D+3·D+7 판정
check("B1 어제 게시 → due(D+1)", S.insight_due({"posted_at": "2026-12-28T10:30:00+09:00"}, TODAY) is True)
check("B2 3일 전 → due(D+3)", S.insight_due({"posted_at": "2026-12-26T09:00:00+09:00"}, TODAY) is True)
check("B3 7일 전 → due(D+7)", S.insight_due({"posted_at": "2026-12-22T09:00:00+09:00"}, TODAY) is True)
check("B4 2일 전·6일 전 → due 아님",
      S.insight_due({"posted_at": "2026-12-27T09:00:00+09:00"}, TODAY) is False
      and S.insight_due({"posted_at": "2026-12-23T09:00:00+09:00"}, TODAY) is False)
check("B5 posted_at 없음 → False", S.insight_due({"posted_at": None}, TODAY) is False)
check("B6 UTC 시각은 KST 날짜로 — 2026-12-27T16:00Z = 12-28 01:00 KST → D+1",
      S.insight_due({"posted_at": "2026-12-27T16:00:00+00:00"}, TODAY) is True)

# ====================================================================== C. sync_threads_insights
ROWS_SELECT = row_ins([
    {"id": "fid1", "partner": "coupang_travel", "hub_slug": "s1", "posted_media_id": "m1",
     "posted_at": "2026-12-28T10:00:00+09:00"},
    {"id": "fid2", "partner": "adpick", "hub_slug": "s2", "posted_media_id": "m2",
     "posted_at": "2026-12-27T10:00:00+09:00"},
])
INS_INSERT = [{"id": "1"}]
COLLECTED = row_ins([{"flyer_id": "fid2"}])
COLLECT_NEEDLE = "select distinct flyer_id::text as flyer_id from public.flyer_stats_daily"
calls = []


def fake_fetch(media_id):
    calls.append(media_id)
    if media_id == "m1":
        return {"ok": True, "metrics": {"views": 120, "likes": 3, "shares": 9}, "error": ""}
    return {"ok": True, "metrics": {}, "error": ""}


db = FakeDB([(COLLECT_NEEDLE, COLLECTED), ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", INS_INSERT)])
out = S.sync_threads_insights(db, NOW, fetch=fake_fetch)
ins_sqls = db.find("insert into public.flyer_stats_daily")
check("C1 due 인 건만 조회 — fetch 호출은 m1 하나", calls == ["m1"], calls)
check("C2 upsert 1건 · partner/flyer/stat_date/source=threads_insights · 지표는 views 120·likes 3 만(shares 버림)",
      len(ins_sqls) == 1 and "'coupang_travel'" in ins_sqls[0] and "'fid1'::uuid" in ins_sqls[0]
      and "'2026-12-29'::date" in ins_sqls[0] and "'threads_insights'" in ins_sqls[0]
      and '"views": 120' in ins_sqls[0] and '"likes": 3' in ins_sqls[0] and "shares" not in ins_sqls[0],
      ins_sqls[:1])
check("C3 결과 1건 ok True · metrics 정리", len(out) == 1 and out[0]["ok"] is True
      and out[0]["metrics"] == {"views": 120, "likes": 3}, out)
check("C4 못 받은 키(replies·reposts)는 sql 에 없다(0 아님)",
      "replies" not in ins_sqls[0] and "reposts" not in ins_sqls[0])
check("C5 on conflict upsert — (partner, flyer_id, stat_date, source)",
      "on conflict (partner, flyer_id, stat_date, source) do update" in ins_sqls[0])

# fetch 실패 → 행 없음
calls2 = []


def fail_fetch(media_id):
    calls2.append(media_id)
    return {"ok": False, "metrics": {}, "error": "permission"}


db2 = FakeDB([(COLLECT_NEEDLE, COLLECTED), ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", INS_INSERT)])
out2 = S.sync_threads_insights(db2, NOW, fetch=fail_fetch)
check("C6 fetch 실패(권한 등) → insert 0 · ok False · error 보존(미수집)",
      db2.find("insert into public.flyer_stats_daily") == [] and len(out2) == 1 and out2[0]["ok"] is False
      and out2[0]["error"] == "permission", out2)

# fetch 예외 → 삼킨다
db3 = FakeDB([(COLLECT_NEEDLE, COLLECTED), ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", INS_INSERT)])


def raise_fetch(media_id):
    raise RuntimeError("net")


out3 = S.sync_threads_insights(db3, NOW, fetch=raise_fetch)
check("C7 fetch 예외 → 그 건만 실패(raise 안 함) · insert 0",
      len(out3) == 1 and out3[0]["ok"] is False and out3[0]["error"] == "RuntimeError"
      and db3.find("insert into public.flyer_stats_daily") == [])

# fetch ok 이지만 빈 metrics → 행 없음
db4 = FakeDB([(COLLECT_NEEDLE, COLLECTED), ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", INS_INSERT)])
out4 = S.sync_threads_insights(db4, NOW, fetch=lambda mid: {"ok": True, "metrics": {}, "error": ""})
check("C8 빈 metrics → 행을 쓰지 않는다(0 아님)",
      db4.find("insert into public.flyer_stats_daily") == [] and out4[0]["ok"] is False
      and out4[0]["error"] == "empty_metrics", out4)

# upsert 실패
db5 = FakeDB([(COLLECT_NEEDLE, COLLECTED), ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", [])])
out5 = S.sync_threads_insights(db5, NOW, fetch=lambda mid: {"ok": True, "metrics": {"views": 1}, "error": ""})
check("C9 upsert 0행 → ok False · error upsert_failed", out5[0]["ok"] is False and out5[0]["error"] == "upsert_failed")

# due 없음
db6 = FakeDB([("where coalesce(posted_media_id", row_ins([]))])
c6 = []
out6 = S.sync_threads_insights(db6, NOW, fetch=lambda mid: c6.append(mid) or {"ok": True, "metrics": {"views": 1}})
check("C10 게시 행 없음 → 호출 0 · 결과 0", out6 == [] and c6 == [])

# 맞춤(catch-up) — D+1/3/7 을 놓쳤거나 그날 수집이 비었으면(행 없음) 2주 안에서 다음 동기화가 한 번 더 시도
c7 = []
db7 = FakeDB([(COLLECT_NEEDLE, row_ins([])), ("where coalesce(posted_media_id", ROWS_SELECT),
               ("insert into public.flyer_stats_daily", INS_INSERT)])
out7 = S.sync_threads_insights(db7, NOW, fetch=lambda mid: c7.append(mid) or {"ok": True, "metrics": {"views": 5}, "error": ""})
check("C11 수집 행이 없는 2일 전 게시물(fid2) → 맞춤 재시도 · due 인 fid1 과 함께 2건 조회",
      c7 == ["m1", "m2"] and len(out7) == 2, (c7, len(out7)))
c8 = []
db8 = FakeDB([(COLLECT_NEEDLE, row_ins([{"flyer_id": "fid1"}, {"flyer_id": "fid2"}])),
               ("where coalesce(posted_media_id", ROWS_SELECT), ("insert into public.flyer_stats_daily", INS_INSERT)])
out8 = S.sync_threads_insights(db8, NOW, fetch=lambda mid: c8.append(mid) or {"ok": True, "metrics": {"views": 5}, "error": ""})
check("C12 이미 수집한 fid2 는 다시 부르지 않는다 — due 인 fid1 만", c8 == ["m1"] and len(out8) == 1, c8)
check("C13 맞춤 상한 — 15일 지난 게시물은 부르지 않는다",
      S._catch_up_due({"posted_at": "2026-12-14T09:00:00+09:00"}, TODAY, "fx", set()) is False
      and S._catch_up_due({"posted_at": "2026-12-15T09:00:00+09:00"}, TODAY, "fx", set()) is True)

# ====================================================================== D. sync_hub_events


def hub_rows(sql):
    if "'2026-12-28'" in sql:
        return row_ins([{"flyer_id": "fid1", "partner": "coupang_travel", "hub_views": 4, "hub_clicks": 2}])
    if "'2026-12-29'" in sql:
        return row_ins([{"flyer_id": "fid1", "partner": "coupang_travel", "hub_views": 1, "hub_clicks": 1}])
    return row_ins([])


ZERO_ROWS = row_ins([{"flyer_id": "fid1", "partner": "coupang_travel"},
                     {"flyer_id": "fid2", "partner": "adpick"}])
db = FakeDB([("from public.flyer_events e join", hub_rows),
             ("where hub_active = true", ZERO_ROWS),
             ("insert into public.flyer_stats_daily", INS_INSERT)])
out = S.sync_hub_events(db, NOW)
hub_ins = db.find("insert into public.flyer_stats_daily")
check("D1 어제·오늘 델타 upsert — 어제 fid1(4/2) · 오늘 fid1(1/1) · 오늘 fid2 0/0 = 3건",
      len(out) == 3 and len(hub_ins) == 3, out)
check("D2 어제 델타 — stat_date 2026-12-28 · hub_events · hub_views 4 · hub_clicks 2",
      any("'2026-12-28'::date" in s and "'hub_events'" in s and '"hub_views": 4' in s and '"hub_clicks": 2' in s
          for s in hub_ins), hub_ins)
check("D3 오늘 활성 카드(fid2) 이벤트 없음 → 0/0 실제 0 행(비콘 살아 있음)",
      any("'fid2'::uuid" in s and '"hub_views": 0' in s and '"hub_clicks": 0' in s and "'2026-12-29'::date" in s
          for s in hub_ins), hub_ins)
check("D4 어제는 이벤트 있던 전단지만 — fid2 의 2026-12-28 행 없음",
      not any("'fid2'::uuid" in s and "'2026-12-28'::date" in s for s in hub_ins))
check("D5 KST 날짜 필터 — (created_at at time zone 'Asia/Seoul')::date",
      all("(e.created_at at time zone 'Asia/Seoul')::date" in s for s in db.find("from public.flyer_events e join")))

# ====================================================================== E. save_manual_console
db = FakeDB([("insert into public.flyer_stats_daily", INS_INSERT)])
check("E1 모르는 제휴사 → partner_unknown",
      S.save_manual_console(db, {"partner": "x", "partner_clicks": 1})["reason"].startswith("partner_unknown"))
check("E2 지표 하나도 없음 → no_metrics",
      S.save_manual_console(db, {"partner": "coupang_travel", "note": "빈 입력"})["reason"] == "no_metrics")
check("E3 숫자 아님 → bad_partner_clicks",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": "abc"})["reason"] == "bad_partner_clicks")
check("E4 음수 → bad_orders",
      S.save_manual_console(db, {"partner": "coupang_travel", "orders": -1})["reason"] == "bad_orders")
check("E5 cumulative 인데 period 없음 → period_required",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1, "cumulative": True})["reason"]
      == "period_required")
check("E6 period 순서 오류 → period_order",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1,
                                 "period_start": "2026-12-29", "period_end": "2026-12-01"})["reason"] == "period_order")
check("E7 stat_date 형식 오류 → bad_stat_date",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1, "stat_date": "2026/12/29"})["reason"]
      == "bad_stat_date")
check("E8 cumulative 문자열 → bad_cumulative",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1, "cumulative": "yes"})["reason"]
      == "bad_cumulative")

db = FakeDB([("insert into public.flyer_stats_daily", INS_INSERT)])
r9 = S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 10, "revenue_krw": 3000,
                                "period_start": "2026-12-01", "period_end": "2026-12-29"})
sql9 = db.find("insert into public.flyer_stats_daily")[-1] if db.find("insert into public.flyer_stats_daily") else ""
check("E9 제휴사 단위 기본(flyer_id NULL) · period 있으면 cumulative 기본 True · period_start/end 저장",
      r9.get("ok") is True and "null," in sql9 and "'manual_console'" in sql9 and "'2026-12-01'::date" in sql9
      and "'2026-12-29'::date" in sql9 and '"cumulative": true' in sql9 and '"partner_clicks": 10' in sql9
      and '"revenue_krw": 3000' in sql9, (sql9[:300], r9))

db = FakeDB([("insert into public.flyer_stats_daily", INS_INSERT)])
r10 = S.save_manual_console(db, {"partner": "adpick", "partner_clicks": 4})
sql10 = db.find("insert into public.flyer_stats_daily")[-1] if db.find("insert into public.flyer_stats_daily") else ""
check("E10 빠진 지표(revenue·orders)는 키 없음 — 0 으로 적지 않는다",
      r10.get("ok") is True and '"partner_clicks": 4' in sql10 and "revenue_krw" not in sql10 and "orders" not in sql10
      and '"cumulative": false' in sql10, sql10[:260])
check("E11 모르는 값 0 표기 없음 — '\"revenue_krw\": 0' 없음", '"revenue_krw": 0' not in sql10)

db = FakeDB([("select id::text as id from public.flyer_items where id", row_ins([])),
             ("insert into public.flyer_stats_daily", INS_INSERT)])
check("E12 flyer_id 없는 행 → flyer_not_found",
      S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1, "flyer_id": "fid-x"})["reason"]
      == "flyer_not_found")
db = FakeDB([("select id::text as id from public.flyer_items where id", row_ins([{"id": "fid1"}])),
             ("insert into public.flyer_stats_daily", INS_INSERT)])
r13 = S.save_manual_console(db, {"partner": "coupang_travel", "partner_clicks": 1, "flyer_id": "fid1"})
check("E13 flyer_id 있으면 그 전단지에 귀속('fid1'::uuid)",
      r13.get("ok") is True and any("'fid1'::uuid" in s for s in db.find("insert into public.flyer_stats_daily")))
check("E14 지표 숫자 문자열 '1,234' → 1234",
      S.save_manual_console(FakeDB([("insert into public.flyer_stats_daily", INS_INSERT)]),
                            {"partner": "coupang_travel", "revenue_krw": "1,234"})["metrics"]["revenue_krw"] == 1234)

# ====================================================================== F. build_snapshot
POSTS = row_ins([{"partner": "coupang_travel", "posts": 2, "posted_7d": 1},
                 {"partner": "adpick", "posts": 1, "posted_7d": 1}])
INSIGHTS = row_ins([
    {"flyer_id": "a", "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"views": 120, "likes": 3}},
    {"flyer_id": "b", "partner": "adpick", "stat_date": "2026-12-29", "metrics": {"views": 80}},
])
HUBTOT = row_ins([{"flyer_id": "a", "partner": "coupang_travel", "hub_views": 9, "hub_clicks": 5, "days": 2}])
MANUAL = row_ins([
    {"flyer_id": None, "partner": "coupang_travel", "stat_date": "2026-12-29", "period_start": "2026-12-01",
     "period_end": "2026-12-29", "metrics": {"partner_clicks": 10, "revenue_krw": 3000, "cumulative": True, "note": ""},
     "collected_at": "2026-12-29T09:00:00+09:00"},
    {"flyer_id": None, "partner": "adpick", "stat_date": "2026-12-29", "period_start": "2026-12-01",
     "period_end": "2026-12-29", "metrics": {"partner_clicks": 4, "cumulative": True, "note": ""},
     "collected_at": "2026-12-29T09:00:00+09:00"},
])
db = FakeDB([("group by partner) t", POSTS), ("source = 'threads_insights'", INSIGHTS),
             ("source = 'hub_events'", HUBTOT), ("source = 'manual_console'", MANUAL)])
snap = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F1 합계 — 게시 3 · 최근7일 2 · 조회 200 · 허브클릭 5 · 제휴사클릭 14 · 수익 3,000",
      snap["posts"] == 3 and snap["posted_7d"] == 2 and snap["views"] == 200 and snap["hub_clicks"] == 5
      and snap["partner_clicks"] == 14 and snap["est_revenue_krw"] == 3000, snap)
check("F2 updated_at = now(KST ISO seconds) · source flyer_stats",
      snap["updated_at"] == "2026-12-29T20:00:00+09:00" and snap["source"] == "flyer_stats", snap.get("updated_at"))
bp = snap["by_partner"]
check("F3 by_partner — 쿠팡트래블 {posts 2, views 120, clicks 10, hub_clicks 5, revenue 3000}",
      bp.get("coupang_travel") == {"posts": 2, "views": 120, "clicks": 10, "hub_clicks": 5, "orders": None,
                                   "revenue_krw": 3000}, bp.get("coupang_travel"))
check("F4 by_partner — 애드픽 {posts 1, views 80, clicks 4, hub_clicks None, revenue None} (모르는 값 null)",
      bp.get("adpick") == {"posts": 1, "views": 80, "clicks": 4, "hub_clicks": None, "orders": None,
                           "revenue_krw": None}, bp.get("adpick"))
check("F5 자료 없는 제휴사(오늘의집·텐핑)는 by_partner 에 넣지 않는다", "ohou" not in bp and "tenping" not in bp)

# 빈 상태 — 전부 null/0 정직
db = FakeDB([])
empty = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F6 빈 상태 — posts 0 · views/hub_clicks/partner_clicks/est_revenue null · by_partner {}",
      empty["posts"] == 0 and empty["views"] is None and empty["hub_clicks"] is None
      and empty["partner_clicks"] is None and empty["est_revenue_krw"] is None and empty["by_partner"] == {}, empty)

# 누적(cumulative) 최신 1행만 · 비누적 합
db = FakeDB([("source = 'manual_console'", row_ins([
    {"flyer_id": None, "partner": "coupang_travel", "stat_date": "2026-12-28", "metrics": {"partner_clicks": 7, "cumulative": True}},
    {"flyer_id": None, "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 12, "cumulative": True}},
]))])
s2 = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F7 cumulative 는 최신 행 1개(12) — 합(19) 아님", s2["partner_clicks"] == 12, s2.get("partner_clicks"))
db = FakeDB([("source = 'manual_console'", row_ins([
    {"flyer_id": None, "partner": "adpick", "stat_date": "2026-12-28", "metrics": {"partner_clicks": 3, "cumulative": False}},
    {"flyer_id": None, "partner": "adpick", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 4, "cumulative": False}},
]))])
s3 = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F8 비누적(cumulative false)은 합 — 3+4=7", s3["partner_clicks"] == 7, s3.get("partner_clicks"))
db = FakeDB([("source = 'manual_console'", row_ins([
    {"flyer_id": None, "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 10, "cumulative": True}},
    {"flyer_id": "fidX", "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 4, "cumulative": True}},
]))])
s4 = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F9 제휴사 단위 + 건별(flyer_id) 합 = 14 (설계 §3-4)", s4["partner_clicks"] == 14, s4.get("partner_clicks"))
db = FakeDB([("source = 'threads_insights'", row_ins([
    {"flyer_id": "a", "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"likes": 3}}]))])
s5 = S.build_snapshot(db, NOW, repo_root=str(HERE))
check("F10 인사이트에 views 키가 없으면 views null(0 아님) · 알려진 수치가 없는 제휴사는 by_partner 제외",
      s5["views"] is None and s5["by_partner"] == {}, s5)

# ====================================================================== G. brief_line · snapshot_has_data
check("G1 09시 브리핑 1줄 — 전단지 3건 · 조회 200 · 클릭 14 · 수익 3,000원",
      S.brief_line(snap) == "전단지 3건 · 조회 200 · 클릭 14 · 수익 3,000원", S.brief_line(snap))
check("G2 수익 모름 → 수익 미확인 · 조회 모름 → 미확인",
      S.brief_line({"posts": 1, "views": None, "hub_clicks": 5, "partner_clicks": None, "est_revenue_krw": None})
      == "전단지 1건 · 조회 미확인 · 클릭 5 · 수익 미확인",
      S.brief_line({"posts": 1, "views": None, "hub_clicks": 5, "partner_clicks": None, "est_revenue_krw": None}))
check("G3 데이터 없으면 빈 줄", S.brief_line(empty) == "" and S.snapshot_has_data(empty) is False)
check("G4 게시 0 이어도 수치가 있으면 보여 준다", S.snapshot_has_data({"posts": 0, "views": 10}) is True)

# ====================================================================== H. ab_report
FLYERS = row_ins([
    {"id": "f1", "partner": "coupang_travel", "status": "posted", "hub_slug": "s1",
     "posted_at": "2026-12-10T10:30:00+09:00", "created_at": "2026-12-10T09:00:00+09:00"},
    {"id": "f2", "partner": "adpick", "status": "posted", "hub_slug": "s2",
     "posted_at": "2026-12-12T10:30:00+09:00", "created_at": "2026-12-12T09:00:00+09:00"},
    {"id": "f3", "partner": "coupang_travel", "status": "posted", "hub_slug": "s3",
     "posted_at": "2026-12-15T10:30:00+09:00", "created_at": "2026-12-15T09:00:00+09:00"},
    {"id": "f4", "partner": "adpick", "status": "posted", "hub_slug": "s4",
     "posted_at": "2026-12-27T10:30:00+09:00", "created_at": "2026-12-27T09:00:00+09:00"},
])
AB_INS = row_ins([
    {"flyer_id": "f1", "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"views": 100}},
    {"flyer_id": "f2", "partner": "adpick", "stat_date": "2026-12-29", "metrics": {"views": 200}},
    {"flyer_id": "f3", "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"views": 100}},
    {"flyer_id": "f4", "partner": "adpick", "stat_date": "2026-12-29", "metrics": {"views": 50}},
])
AB_HUB = row_ins([
    {"flyer_id": "f1", "partner": "coupang_travel", "hub_views": 1, "hub_clicks": 3, "days": 1},
    {"flyer_id": "f2", "partner": "adpick", "hub_views": 1, "hub_clicks": 1, "days": 1},
    {"flyer_id": "f3", "partner": "coupang_travel", "hub_views": 1, "hub_clicks": 2, "days": 1},
    {"flyer_id": "f4", "partner": "adpick", "hub_views": 1, "hub_clicks": 1, "days": 1},
])
AB_MAN = row_ins([
    {"flyer_id": None, "partner": "coupang_travel", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 30, "revenue_krw": 9000, "cumulative": True}},
    {"flyer_id": None, "partner": "adpick", "stat_date": "2026-12-29", "metrics": {"partner_clicks": 10, "cumulative": True}},
])
db = FakeDB([("from public.flyer_items where coalesce(posted_url", FLYERS), ("source = 'threads_insights'", AB_INS),
             ("source = 'hub_events'", AB_HUB), ("source = 'manual_console'", AB_MAN)])
ab = S.ab_report(db, NOW)
cp = ab["partners"]["coupang_travel"]
ad = ab["partners"]["adpick"]
check("H1 게시 순서(created_at 순) 교대 — [쿠팡트래블, 애드픽, 쿠팡트래블, 애드픽] → alternating True",
      ab["sequence"] == ["coupang_travel", "adpick", "coupang_travel", "adpick"] and ab["alternating"] is True, ab.get("sequence"))
check("H2 표본 — 쿠팡트래블 정착 2건(12-10·12-15) · 애드픽 정착 1건(12-12) + 집계 중 1건(12-27)",
      cp["settled"] == 2 and cp["accumulating"] == 0 and ad["settled"] == 1 and ad["accumulating"] == 1,
      (cp["settled"], ad["settled"], ad["accumulating"]))
check("H3 7일 미만 게시물(f4)은 조회·허브클릭에서 제외 — 애드픽 views 200(50 제외) · hub_clicks 1",
      ad["views"] == 200 and ad["hub_clicks"] == 1, (ad["views"], ad["hub_clicks"]))
check("H4 CTR = 제휴사 클릭 ÷ 조회 — 쿠팡 30/200=0.15 · 애드픽 10/200=0.05", cp["ctr"] == 0.15 and ad["ctr"] == 0.05,
      (cp["ctr"], ad["ctr"]))
check("H5 수익/1,000조회 — 쿠팡 9000/200×1000=45000.0 · 애드픽 수익 모름 → null",
      cp["revenue_per_1k_views"] == 45000.0 and ad["revenue_per_1k_views"] is None,
      (cp["revenue_per_1k_views"], ad["revenue_per_1k_views"]))
check("H6 표본 3건 미만 → '경향' 표기 · sample_ok False",
      cp["sample_ok"] is False and "경향" in cp["verdict_note"] and ad["sample_ok"] is False
      and "경향" in ad["verdict_note"], (cp["verdict_note"], ad["verdict_note"]))
check("H7 요일 분포 — 게시일 요일(월~일) 집계 합 = 게시 수", sum(cp["weekday_dist"].values()) == 2
      and sum(ad["weekday_dist"].values()) == 2
      and cp["weekday_dist"][S.WEEKDAY_KR[date(2026, 12, 10).weekday()]] == 1, cp["weekday_dist"])

# 표본 3건 이상 → 관찰
FLYERS3 = row_ins(FLYERS[0]["rows"] + [
    {"id": "f5", "partner": "coupang_travel", "status": "posted", "hub_slug": "s5",
     "posted_at": "2026-12-16T10:30:00+09:00", "created_at": "2026-12-16T09:00:00+09:00"}])
db = FakeDB([("from public.flyer_items where coalesce(posted_url", FLYERS3), ("source = 'threads_insights'", AB_INS),
             ("source = 'hub_events'", AB_HUB), ("source = 'manual_console'", AB_MAN)])
ab3 = S.ab_report(db, NOW)
check("H8 정착 3건이면 sample_ok True · '관찰'",
      ab3["partners"]["coupang_travel"]["sample_ok"] is True
      and ab3["partners"]["coupang_travel"]["verdict_note"] == "관찰"
      and ab3["alternating"] is True,
      (ab3["partners"]["coupang_travel"]["verdict_note"], ab3["alternating"]))
# 교대가 깨진 순서 — 연속 같은 제휴사
FLYERS_BAD = row_ins([FLYERS[0]["rows"][0], FLYERS[0]["rows"][2]])
db = FakeDB([("from public.flyer_items where coalesce(posted_url", FLYERS_BAD),
             ("source = 'threads_insights'", AB_INS), ("source = 'hub_events'", AB_HUB),
             ("source = 'manual_console'", AB_MAN)])
ab_bad = S.ab_report(db, NOW)
check("H8b [쿠팡트래블, 쿠팡트래블] → alternating False", ab_bad["sequence"] == ["coupang_travel", "coupang_travel"]
      and ab_bad["alternating"] is False, ab_bad.get("sequence"))

# 조회 모름 → ctr null
db = FakeDB([("from public.flyer_items where coalesce(posted_url", FLYERS), ("source = 'threads_insights'", row_ins([])),
             ("source = 'hub_events'", row_ins([])), ("source = 'manual_console'", AB_MAN)])
abn = S.ab_report(db, NOW)
check("H9 조회를 모르면 CTR · 수익/1,000조회 null(추정 0 아님)",
      abn["partners"]["coupang_travel"]["views"] is None and abn["partners"]["coupang_travel"]["ctr"] is None
      and abn["partners"]["coupang_travel"]["revenue_per_1k_views"] is None)
db = FakeDB([("from public.flyer_items where coalesce(posted_url", row_ins([]))])
abe = S.ab_report(db, NOW)
check("H10 게시 0 → sequence [] · alternating False · partners {}", abe["sequence"] == [] and abe["alternating"] is False
      and abe["partners"] == {}, abe)

# ====================================================================== I. write_snapshot_payload · sync_flyer
PAY = {"posts": 1, "posted_7d": 1, "views": 10, "hub_clicks": 1, "partner_clicks": None,
       "est_revenue_krw": None, "by_partner": {}, "updated_at": "2026-12-29T20:00:00+09:00", "source": "flyer_stats"}
db = FakeDB([("select id::text as id from public.traffic_snapshots", [{"id": "snap-1"}]),
             ("update public.traffic_snapshots", []),
             ("payload->'partners'->'flyer'->>'updated_at'", [{"updated_at": PAY["updated_at"]}])])
w = S.write_snapshot_payload(db, PAY, NOW)
upd = db.find("update public.traffic_snapshots")
check("I1 스냅샷 교체 — jsonb_set '{partners,flyer}' · 되읽기 일치 → ok True · snapshot_id",
      w.get("ok") is True and w.get("snapshot_id") == "snap-1" and len(upd) == 1
      and "{partners,flyer}" in upd[0] and "'snap-1'::uuid" in upd[0], w)
db = FakeDB([("select id::text as id from public.traffic_snapshots", [{"id": "snap-1"}]),
             ("update public.traffic_snapshots", []),
             ("payload->'partners'->'flyer'->>'updated_at'", [{"updated_at": "other"}])])
w2 = S.write_snapshot_payload(db, PAY, NOW)
check("I2 되읽기 불일치 → ok False update_not_verified(성공으로 안 찍는다)", w2.get("ok") is False
      and w2.get("reason") == "update_not_verified", w2)
db = FakeDB([("select id::text as id from public.traffic_snapshots", [])])
w3 = S.write_snapshot_payload(db, PAY, NOW)
check("I3 스냅샷 없음 → no_snapshot · update 0", w3.get("reason") == "no_snapshot"
      and db.find("update public.traffic_snapshots") == [], w3)


def sync_rules(db_readback=True):
    return [
        (COLLECT_NEEDLE, COLLECTED),
        ("where coalesce(posted_media_id", ROWS_SELECT),
        ("insert into public.flyer_stats_daily", INS_INSERT),
        ("from public.flyer_events e join", hub_rows),
        ("where hub_active = true", ZERO_ROWS),
        ("group by partner) t", POSTS),
        ("source = 'threads_insights'", INSIGHTS),
        ("source = 'hub_events'", HUBTOT),
        ("source = 'manual_console'", MANUAL),
        ("select id::text as id from public.traffic_snapshots", [{"id": "snap-1"}]),
        ("update public.traffic_snapshots", []),
        ("payload->'partners'->'flyer'->>'updated_at'",
         (lambda sql: [{"updated_at": "2026-12-29T20:00:00+09:00"}]) if db_readback else [{"updated_at": "x"}]),
        ("from public.flyer_items where coalesce(posted_url", FLYERS),
        ("insert into public.lab_settings", []),
    ]


_fetch_calls = []
out = S.sync_flyer(FakeDB(sync_rules()), NOW, fetch=lambda mid: _fetch_calls.append(mid) or {"ok": True, "metrics": {"views": 120}, "error": ""}, repo_root=str(HERE))
check("I4 sync_flyer — ok True · threads 1건 · hub_events 3건 · snapshot posts 3 · snapshot_write ok · ab 있음 · warnings []",
      out["ok"] is True and len(out["threads"]) == 1 and len(out["hub_events"]) == 3
      and out["snapshot"].get("posts") == 3 and out["snapshot_write"].get("ok") is True
      and out["ab"].get("sequence") is not None and out["warnings"] == [], out.get("warnings"))
# lab_settings 사본 두 개(traffic.flyer_summary · flyer.ab_report)
db = FakeDB(sync_rules())
out = S.sync_flyer(db, NOW, fetch=lambda mid: {"ok": True, "metrics": {"views": 120}, "error": ""}, repo_root=str(HERE))
ls = db.find("insert into public.lab_settings")
check("I5 lab_settings 사본 2개 — traffic.flyer_summary · flyer.ab_report",
      any("'traffic.flyer_summary'" in s for s in ls) and any("'flyer.ab_report'" in s for s in ls), [s[:120] for s in ls])
# 실패 격리 — threads 단계 예외 → 나머지 계속
db = FakeDB(sync_rules(), boom_needle="where coalesce(posted_media_id")
out = S.sync_flyer(db, NOW, fetch=lambda mid: {"ok": True, "metrics": {"views": 1}, "error": ""}, repo_root=str(HERE))
check("I6 한 단계 예외 격리 — ok False · warnings 에 threads · 스냅샷은 그대로 기록",
      out["ok"] is False and any(w.startswith("threads:") for w in out["warnings"])
      and out["snapshot"].get("posts") == 3 and out["snapshot_write"].get("ok") is True, out.get("warnings"))
# 되읽기 불일치 → ok False · 경고
out = S.sync_flyer(FakeDB(sync_rules(db_readback=False)), NOW, fetch=lambda mid: {"ok": True, "metrics": {"views": 1}, "error": ""}, repo_root=str(HERE))
check("I7 스냅샷 되읽기 불일치 → ok False · warnings snapshot", out["ok"] is False
      and any(w.startswith("snapshot:") for w in out["warnings"]), out.get("warnings"))

# ====================================================================== J. UI 정적 (index.html · traffic.js · hub-partners.js · hub.html)
IDX = (ROOT / "index.html").read_text(encoding="utf-8")
TRAFFIC = (ROOT / "js" / "traffic.js").read_text(encoding="utf-8")
HUBJS = (ROOT / "js" / "hub-partners.js").read_text(encoding="utf-8")
HUBHTML = (ROOT / "hub.html").read_text(encoding="utf-8")
MAIN = (ROOT / "js" / "main.js").read_text(encoding="utf-8")
TABS = (ROOT / "js" / "tabs.js").read_text(encoding="utf-8")
DATA = (ROOT / "js" / "data.js").read_text(encoding="utf-8")

check("J1 2026-12-30 US — 트래픽 탭의 전단지 제휴 1칸 제거(tr-flyer-grid · tr-flyer 없음 · 🧾 전단지 탭으로 일원화)",
      'tr-flyer-grid' not in IDX and 'id="tr-flyer"' not in IDX
      and 'id="tr-flyer-main"' not in IDX and 'id="tr-flyer-partners"' not in IDX)
check("J2 2026-12-30 FL/YL — 새 최상위 탭 1개(🧾 전단지) 추가 · 탭 버튼 9개 · tab-btn-flyer · tab-flyer · 트래픽 6줄 막대 없음",
      IDX.count('class="tab"') == 9 and 'id="tab-btn-flyer"' in IDX and 'id="tab-flyer"' in IDX
      and 'tr-yt-links' not in IDX and 'tr-flyer-grid' not in IDX
      and 'https://www.youtube.com/channel/${ch.channel_id}' in TRAFFIC)
check("J3 index.html main.js v=91 · traffic v9 import 3곳(main·tabs·data)",
      './js/main.js?v=91' in IDX and "import './traffic.js?v=9';" in MAIN
      and "from './traffic.js?v=9';" in TABS and "from './traffic.js?v=9';" in DATA)
check("J4 traffic.js — 전단지 제휴 요약 렌더 제거(partners.flyer 읽기 0 · renderFlyerStat/hasFlyerData 없음)",
      "partners.flyer" not in TRAFFIC and "renderFlyerStat" not in TRAFFIC and "hasFlyerData" not in TRAFFIC
      and "FLYER_PARTNER_LABEL" not in TRAFFIC)
check("J5 traffic.js — '집계 기준·비고'는 payload.note 한 줄만(전단지 비고 섞임 0)",
      "noteBody.textContent = noteText;" in TRAFFIC and "flyerNote" not in TRAFFIC
      and "mergedNote" not in TRAFFIC)
check("J6 traffic.js — 제휴사 한 줄·전단지 카드 문구 잔존 0(전단지 문구는 🧾 flyer.js 한 곳)",
      "by_partner" not in TRAFFIC and "tr-flyer" not in TRAFFIC and "전단지 제휴 —" not in TRAFFIC
      and "renderFlyerStat" not in TRAFFIC)
check("J7 traffic.js — 내부 코드·모델명 없음(확인용 문자열에 영문 키 없음)", "gpt" not in TRAFFIC.lower()
      and "openai" not in TRAFFIC.lower() and "coupang_travel" not in TRAFFIC)
check("J8 hub-partners.js — record_flyer_event anon RPC · p_slug/p_kind · keepalive",
      "/rest/v1/rpc/record_flyer_event" in HUBJS and "p_kind: kind" in HUBJS and "p_slug: slug" in HUBJS
      and "keepalive: true" in HUBJS and "sb_publishable_" in HUBJS)
check("J9 hub-partners.js — hub_view 탭당 1회(sessionStorage) · hub_click 카드 클릭(data-slug)",
      'flyerBeacon(slug, "hub_view")' in HUBJS and "flyer-view:" not in HUBJS and '"flyer-hub-view:"' in HUBJS
      and "sessionStorage.getItem(key)" in HUBJS and 'data-slug="${esc(p.slug || "")}"' in HUBJS
      and 'flyerBeacon(card.dataset.slug, "hub_click")' in HUBJS and 'closest("a.partner-card")' in HUBJS)
check("J10 hub-partners.js — 비콘 호출은 한 곳(FLYER_BEACON_URL fetch 1곳) · 실패해도 화면·이동 유지(.catch)",
      HUBJS.count("fetch(FLYER_BEACON_URL,") == 1 and ".catch(() => {})" in HUBJS
      and HUBJS.count("flyerBeacon(") == 3)
check("J11 hub.html — hub-partners.js?v=4(2027-01-02 HUB-SRC 캐시 무효 · 2차 PI-2 v3 이력) · 라이브 카드(hub-partners.json)는 그대로",
      "js/hub-partners.js?v=4" in HUBHTML)

# ====================================================================== K. 2026-12-30 LV — 자기정비 10분 tick (tick_flyer_live)
FRESH_ROW = [{"updated_at": "2026-12-29T19:58:00+09:00"}]   # NOW(20:00)에서 2분 전 — 간격(5분) 안
STALE_ROW = [{"updated_at": "2026-12-29T19:40:00+09:00"}]   # 20분 전 — 동기화한다
check("K1 tick_flyer_live — 상수 FLYER_LIVE_MIN=5 · 함수 존재",
      S.FLYER_LIVE_MIN == 5 and callable(getattr(S, "tick_flyer_live", None)))
db = FakeDB([("payload->'partners'->'flyer'->>'updated_at'", FRESH_ROW)])
out = S.tick_flyer_live(db, NOW)
check("K2 tick_flyer_live — 최신 동기화가 5분 안이면 건너뛴다(ok True · skipped True · reason fresh · 동기화 쿼리 0)",
      out.get("ok") is True and out.get("skipped") is True and out.get("reason") == "fresh"
      and len(db.sqls) == 1 and "traffic_snapshots" in db.sqls[0], out)
_calls = []
_real_sync = S.sync_flyer
S.sync_flyer = lambda d, n: (_calls.append(1) or {"ok": True, "snapshot": {"updated_at": "2026-12-29T20:00:00+09:00"}, "warnings": []})
try:
    db = FakeDB([("payload->'partners'->'flyer'->>'updated_at'", STALE_ROW)])
    out = S.tick_flyer_live(db, NOW)
finally:
    S.sync_flyer = _real_sync
check("K3 tick_flyer_live — 5분이 지났으면 sync_flyer 를 부른다(skipped False · updated_at 반환)",
      out.get("ok") is True and out.get("skipped") is False and len(_calls) == 1
      and out.get("updated_at") == "2026-12-29T20:00:00+09:00", out)
_calls2 = []
S.sync_flyer = lambda d, n: (_calls2.append(1) or {"ok": True, "snapshot": {"updated_at": "2026-12-29T20:00:00+09:00"}, "warnings": []})
try:
    out = S.tick_flyer_live(FakeDB([("payload->'partners'->'flyer'->>'updated_at'", FRESH_ROW)]), NOW, force=True)
finally:
    S.sync_flyer = _real_sync
check("K4 tick_flyer_live force=True — 간격 무시하고 동기화", out.get("skipped") is False and len(_calls2) == 1, out)
def _boom(d, n):
    raise RuntimeError("boom")
S.sync_flyer = _boom
try:
    out = S.tick_flyer_live(FakeDB([("payload->'partners'->'flyer'->>'updated_at'", STALE_ROW)]), NOW)
finally:
    S.sync_flyer = _real_sync
check("K5 tick_flyer_live — sync_flyer 예외도 삼킨다(ok False · 예외 밖으로 0)", out.get("ok") is False and out.get("skipped") is False, out)
SH = (ROOT / "worker" / "mw_selfheal.py").read_text(encoding="utf-8")
check("K6 mw_selfheal.run_once — 자기정비 10분 tick 에서 tick_flyer_live 호출 · 반환 ok False 는 WARN 로그 · 예외도 WARN",
      "from mw_flyer_stats import tick_flyer_live" in SH and "flyer_live = tick_flyer_live(db, now)" in SH
      and 'if isinstance(flyer_live, dict) and flyer_live.get("ok") is False:' in SH
      and "[전단지 라이브] 동기화 실패" in SH and "[전단지 라이브] 자기정비 점검 오류" in SH)

# ====================================================================== 결과
if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
