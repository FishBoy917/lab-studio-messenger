# -*- coding: utf-8 -*-
"""selfcheck_flyer_store.py — 전단지 제휴 1차 저장소(mw_flyer_store · sql flyer_*) 자체 점검 (2026-12-29 FG-5).

DB·네트워크 없음(FakeDB + SQL 정적 검증) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 상태 전이표(TRANSITIONS · can_transition · transition 가드)
  B~D transition SQL · save_gate · ingest(RPC 경유)
  E 30일 중복 원자성(정적 — sql/2026-12-30_1030_flyer_items.sql: pg_advisory_xact_lock 해시 정렬 · 30일 창 · blocked 제외)
  F claim · record · release · pre_post_check · 7:3/하루 상한 집계 규칙
  G claim_token fencing · 첫 댓글 실패 · hub_state 전이
  H posting stale 회수(먼저 Threads 중복 확인 · dup 있으면 partial/posted_url · 없으면 ready)
  I 만료 · 상시 재검증(revalidate_due)
  J 기존 행 갱신 — refresh(게시 전 → draft) / refresh_posted(게시 후 · 재게시 0)
  K hub-partners 중복 사실 · queued 전환
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_store as S  # noqa: E402
from mw_core import REPO_ROOT  # noqa: E402

SQL_PATH = REPO_ROOT / "sql" / "2026-12-30_1030_flyer_items.sql"

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


class FakeDB:
    """q(sql) 호출을 기록하고 준비한 응답을 순서대로 돌려준다(기본: update 1행 성공)."""

    def __init__(self, *responses):
        self.sqls = []
        self.responses = list(responses)

    def q(self, sql):
        self.sqls.append(sql)
        if self.responses:
            return self.responses.pop(0)
        return [{"id": "row-1"}]

    @property
    def last(self):
        return self.sqls[-1] if self.sqls else ""


# ====================================================================== A. 상태 전이표
check("A1 draft → ready·blocked·expired (refresh 재게이트용 draft→draft · 2026-12-30 v1.1 재고 too_soon 폐기 draft→expired) · posting 불가",
      S.can_transition("draft", "ready") and S.can_transition("draft", "blocked") and S.can_transition("draft", "draft")
      and S.can_transition("draft", "expired") and not S.can_transition("draft", "posting"))
check("A2 ready → queued·posting·blocked·expired·draft · posted 불가",
      all(S.can_transition("ready", t) for t in ("queued", "posting", "blocked", "expired", "draft"))
      and not S.can_transition("ready", "posted"))
check("A3 queued → ready·posting·blocked·expired·draft · posted 불가",
      all(S.can_transition("queued", t) for t in ("ready", "posting", "blocked", "expired", "draft"))
      and not S.can_transition("queued", "posted"))
check("A4 posting → partial·ready·blocked · posted 직행 불가(카드 커밋 뒤 partial→posted)",
      all(S.can_transition("posting", t) for t in ("partial", "ready", "blocked")) and not S.can_transition("posting", "posted"))
check("A5 partial → posted·expired·blocked · ready 되돌림 불가(본문 재게시 0)",
      all(S.can_transition("partial", t) for t in ("posted", "expired", "blocked")) and not S.can_transition("partial", "ready"))
check("A6 posted → expired·blocked · ready 불가", S.can_transition("posted", "expired") and S.can_transition("posted", "blocked")
      and not S.can_transition("posted", "ready"))
check("A7 blocked → draft·ready·expired · posting 불가",
      all(S.can_transition("blocked", t) for t in ("draft", "ready", "expired")) and not S.can_transition("blocked", "posting"))
check("A8 expired 는 되돌리지 않는다(전이 0)", S.TRANSITIONS["expired"] == ()
      and not any(S.can_transition("expired", t) for t in S.STATUSES))
try:
    S.transition(FakeDB(), "f1", "posted", from_statuses=("ready",))
    illegal_ok = False
except ValueError:
    illegal_ok = True
check("A9 transition() 불법 전이(ready→posted) → ValueError", illegal_ok)
try:
    S.transition(FakeDB(), "f1", "weird")
    unknown_ok = False
except ValueError:
    unknown_ok = True
check("A10 transition() 모르는 상태 → ValueError", unknown_ok)

# ====================================================================== B. transition SQL
db = FakeDB([{"id": "f1"}])
ok = S.transition(db, "f1", "ready", from_statuses=("draft", "blocked"), fields={"blocked_reason": ""})
check("B1 transition — status='ready' · status in ('draft','blocked') · returning id · True",
      ok is True and "status = 'ready'" in db.last and "status in ('draft', 'blocked')" in db.last and "returning id" in db.last)
db = FakeDB([{"id": "f1"}])
S.transition(db, "f1", "partial", claim_token="tok-1", fields={"posted_url": "https://x"})
check("B2 claim_token 주면 where 에 claim_token = 'tok-1' (fencing)", "claim_token = 'tok-1'" in db.last and "and status in" not in db.last)
db = FakeDB([])
ok = S.transition(db, "f1", "blocked", extra_where="status <> 'expired'")
check("B3 extra_where 적용 · 0행이면 False", "status <> 'expired'" in db.last and ok is False)

# ====================================================================== C. save_gate
db = FakeDB([{"id": "f1"}])
ok = S.save_gate(db, "f1", {"ok": True, "row_hash": "h" * 64, "policy_version": "affiliate-policy-20261229"})
check("C1 게이트 통과 report → status='ready' · gate_report jsonb · row_hash · policy_version",
      ok and "status = 'ready'" in db.last and "gate_report = " in db.last and "'::jsonb" in db.last
      and "row_hash = '" + "h" * 64 + "'" in db.last and "affiliate-policy-20261229" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.save_gate(db, "f1", {"ok": False, "blocked_reason": "banned_phrase:땡처리"})
check("C2 게이트 실패 report → status='blocked' · blocked_reason", ok and "status = 'blocked'" in db.last and "banned_phrase:땡처리" in db.last)
db = FakeDB([{"id": "f1"}])
S.mark_blocked(db, "f1", "partner_takedown")
check("C3 mark_blocked — expired 는 건드리지 않는다(status <> 'expired')", "status <> 'expired'" in db.last and "partner_takedown" in db.last)

# ====================================================================== D. ingest (RPC 경유)
item = {"partner": "coupang_travel", "title": "양주눈꽃축제", "hub_slug": "partner-coupang-travel-yangju-snow-festival",
        "dedupe_key": "k1", "tracking_url": "https://link.coupang.com/a/jRJlPDIKVU", "season_tags": ["winter"],
        "body_facts": ["fact"], "price": 13000, "note": "무시되는 키"}
db = FakeDB([{"r": {"ok": True, "id": "f1", "status": "draft", "hub_slug": item["hub_slug"]}}])
res = S.ingest(db, item)
check("D1 ingest → public.flyer_ingest(jsonb) RPC 호출 · 결과 그대로", "public.flyer_ingest(" in db.last and "::jsonb" in db.last
      and res.get("ok") is True and res.get("status") == "draft")
check("D2 ingest payload — 필드 포함 · 모르는 키 제외", "partner-coupang-travel-yangju-snow-festival" in db.last
      and "'dedupe_key'" in db.last or "dedupe_key" in db.last)
check("D2b ingest payload 에 note(모르는 키) 없음", "무시되는 키" not in db.last)
db = FakeDB([{"r": {"ok": False, "reason": "duplicate_30d", "existing_id": "old-1"}}])
res = S.ingest(db, item)
check("D3 RPC 중복 응답 → ok False · duplicate_30d 그대로", res.get("ok") is False and res.get("reason") == "duplicate_30d")
db = FakeDB([])
res = S.ingest(db, item)
check("D4 RPC 빈 응답 → ok False · empty_response(fail-closed)", res.get("ok") is False and res.get("reason") == "empty_response")
src_store = (HERE / "mw_flyer_store.py").read_text(encoding="utf-8")
check("D5 저장소가 flyer_items 에 직접 INSERT 하지 않는다(중복 창은 RPC 한 곳에서만)",
      "insert into public.flyer_items" not in src_store.lower())

# ====================================================================== E. 30일 중복 원자성 · 스키마 (SQL 정적)
check("E1 sql/2026-12-30_1030_flyer_items.sql 존재", SQL_PATH.exists(), str(SQL_PATH))
sql_text = SQL_PATH.read_text(encoding="utf-8") if SQL_PATH.exists() else ""
sqll = sql_text.lower()
check("E2 flyer_ingest — pg_advisory_xact_lock + hashtext('flyer:dedupe:' · 'flyer:track:')",
      "pg_advisory_xact_lock" in sqll and "hashtext('flyer:dedupe:'" in sqll and "hashtext('flyer:track:'" in sqll)
check("E3 잠금 순서 고정 — 작은 해시 먼저(v_h1 <= v_h2 → v_h1 먼저 · else v_h2 먼저)",
      "if v_h1 <= v_h2 then" in sql_text and "perform pg_advisory_xact_lock(v_h1);" in sql_text
      and "perform pg_advisory_xact_lock(v_h2);" in sql_text)
check("E4 세션 잠금 pg_advisory_lock( 없음 — xact 잠금만", "pg_advisory_lock(" not in sqll.replace("pg_advisory_xact_lock(", ""))
check("E5 30일 창 — interval '30 days' · status not in ('blocked') · (dedupe_key = v_dedupe or tracking_url = v_track)",
      "interval '30 days'" in sqll and "status not in ('blocked')" in sqll
      and "(dedupe_key = v_dedupe or tracking_url = v_track)" in sqll)
check("E6 스키마 — flyer_stats_daily unique nulls not distinct · 교차 CHECK 3종",
      "unique nulls not distinct (partner, flyer_id, stat_date, source)" in sqll
      and "flyer_partner_identity_ck" in sqll and "flyer_validity_ck" in sqll and "flyer_media_type_ck" in sqll)
check("E7 flyer_stats_daily 출처별 필수값 CHECK(insights·hub_events → flyer_id 필수 · manual_console cumulative → period 필수)",
      "flyer_stats_source_ck" in sqll and "coalesce(metrics->>'cumulative','false') <> 'true'" in sqll)
check("E8 lease — flyer_ad_slot · interval '3 minutes' · sns_ad_slot:commafinds 잠금",
      "flyer_ad_slot" in sqll and "interval '3 minutes'" in sqll and "hashtext('sns_ad_slot:commafinds')" in sqll)
check("E9 record_flyer_event — 상한 2000/500 · anon 허용 · hub_view/hub_click 만",
      "v_cnt >= 2000" in sql_text and "v_cnt >= 500" in sql_text
      and "grant execute on function public.record_flyer_event(text, text) to anon" in sql_text
      and "'hub_view','hub_click'" in sql_text)
check("E10 RLS — flyer_items·flyer_events·flyer_stats_daily·flyer_ad_slot enable + is_representative()",
      sql_text.count("enable row level security") == 4 and sql_text.count("is_representative()") >= 6)
check("E11 flyer_ad_record — sns_logs source 'flyer' kind 'ad' channel commafinds content_type flyer · 같은 posted_url 재사용(중복 0)",
      "where source = 'flyer' and kind = 'ad' and posted_url = btrim(p_posted_url)" in sql_text
      and "jsonb_build_object('content_type','flyer')" in sql_text and "values ('flyer', '', 'commafinds', 'threads', 'ad'," in sql_text)
check("E12 flyer_ad_record — 게시 성공 뒤 status='partial' · hub_state pending_card · 첫 댓글 실패 시 +5분 재시도",
      "status = 'partial'" in sql_text and "then 'pending_card' else v_row.hub_state end" in sql_text
      and "first_comment_next_retry_at = case when coalesce(p_first_comment_ok,false) then null else now() + interval '5 minutes' end" in sql_text)
check("E13 flyer_ad_claim — 최근 10건 limit 10 · 광고 < 3 → 7_3_wait · 오늘 posted 광고 ≥1 → daily_cap",
      "limit 10) t;" in sql_text and "if v_recent_ad >= 3 then" in sql_text and "v_reason := '7_3_wait'" in sql_text
      and "elsif v_today_ad >= 1 then" in sql_text and "v_reason := 'daily_cap'" in sql_text
      and "(created_at at time zone 'Asia/Seoul')::date = (now() at time zone 'Asia/Seoul')::date" in sql_text)
check("E14 flyer_ad_claim — queued 는 sns_logs 를 만들지 않는다(queued 경로에 insert into public.sns_logs 없음)",
      "insert into public.sns_logs" in sqll and sqll.count("insert into public.sns_logs") == 1)
check("E15 claim_token fencing — flyer_ad_record 가 claim_token 불일치를 거절하고 UPDATE 에도 claim_token 조건",
      "if v_row.claim_token is null or v_row.claim_token <> p_claim_token then" in sql_text
      and "where id = p_flyer_id and claim_token = p_claim_token;" in sql_text)
check("E16 flyer_ad_release — holder_token 조건 DELETE", "delete from public.flyer_ad_slot where holder_token = p_token;" in sql_text)
check("E17 account 고정 — flyer_items CHECK (account = 'commafinds') · flyer_ingest 는 payload account 를 쓰지 않고 'commafinds' 로 저장",
      "account text not null default 'commafinds' check (account = 'commafinds')" in sql_text
      and "coalesce(p->>'account','commafinds')" not in sql_text and "'draft', coalesce(p->>'policy_version',''), v_dedupe, 'commafinds'," in sql_text)
check("E18 빈 posted_url 차단 — flyer_ad_record 가 btrim(p_posted_url)='' 이면 missing_posted_url 로 기록 없이 반환",
      "if p_posted_url is null or btrim(p_posted_url) = '' then" in sql_text and "'missing_posted_url'" in sql_text
      and "posted_url = btrim(p_posted_url)" in sql_text and "and posted_url = btrim(p_posted_url)" in sql_text)
check("E19 tracking_url 은 trim 값(v_track)으로 저장 — 입력 공백과 중복 검사 기준이 같은 값",
      "v_track, p->>'tracking_domain', v_slug," in sql_text)

# ====================================================================== F. claim · record · release · pre_post_check
db = FakeDB([{"r": {"ok": True, "claim_token": "t-1", "status": "posting"}}])
res = S.claim(db, "f1", "worker")
check("F1 claim → public.flyer_ad_claim('f1'::uuid, 'worker')", "public.flyer_ad_claim('f1'::uuid, 'worker')" in db.last and res.get("ok") is True)
db = FakeDB([{"r": {"ok": False, "queued": True, "queue_reason": "7_3_wait"}}])
res = S.claim(db, "f1")
check("F2 claim 조건 미달 응답(queued·7_3_wait) 그대로", res.get("queued") is True and res.get("queue_reason") == "7_3_wait")
db = FakeDB([{"r": {"ok": True, "sns_log_id": "log-1", "status": "partial"}}])
res = S.record_post(db, flyer_id="f1", claim_token="t-1", topic="제목", body="본문", first_comment="👉 l\n고지\n#광고",
                    link_url="https://link.coupang.com/a/X", posted_url="https://www.threads.com/@alzzajikgu/post/AAA",
                    posted_media_id="1797", first_comment_ok=True, first_comment_media_id="1812",
                    evidence={"flyer_id": "f1", "hub_slug": "s"})
check("F3 record_post → public.flyer_ad_record('f1'::uuid, 't-1'::uuid, …) · evidence content_type flyer · true(첫 댓글)",
      "public.flyer_ad_record('f1'::uuid, 't-1'::uuid, " in db.last and "content_type" in db.last
      and ", true, '1812'," in db.last and res.get("status") == "partial")
db = FakeDB([{"r": True}])
ok = S.release(db, "t-1")
check("F4 release → public.flyer_ad_release('t-1'::uuid)", ok is True and "public.flyer_ad_release('t-1'::uuid)" in db.last)
db = FakeDB([{"rows": [{"token_ok": True, "posted_url": "", "status": "posting"}]}])
check("F5 pre_post_check — 토큰 일치·미게시·posting → ok True", S.pre_post_check(db, "f1", "t-1")["ok"] is True)
db = FakeDB([{"rows": [{"token_ok": False, "posted_url": "", "status": "posting"}]}])
check("F6 pre_post_check — 토큰 불일치 → ok False (Threads 호출 금지)", S.pre_post_check(db, "f1", "t-old")["ok"] is False)
db = FakeDB([{"rows": [{"token_ok": True, "posted_url": "https://www.threads.com/x", "status": "partial"}]}])
check("F7 pre_post_check — 이미 posted_url 있음 → ok False (중복 게시 0)", S.pre_post_check(db, "f1", "t-1")["ok"] is False)
db = FakeDB([{"rows": [{"kind": "ad"}, {"kind": "daily"}, {"kind": "ad"}, {"kind": "daily"}]}])
c = S.recent_counts(db)
check("F8 recent_counts — 최근 10건(posted 만 · 2026-12-30 v1.1 순서 역전 방지 · daily·ad · commafinds) → ad 2 · daily 2",
      c == {"daily": 2, "ad": 2, "total": 4} and "limit 10" in db.last and "status = 'posted'" in db.last
      and "status in ('draft','posted')" not in db.last and "kind in ('daily','ad')" in db.last)
db = FakeDB([{"rows": [{"n": 1}]}])
n = S.today_ad_count(db, "2026-12-29")
check("F9 today_ad_count — sns_logs 전체 source · KST 오늘 · posted · ad",
      n == 1 and "at time zone 'Asia/Seoul')::date = '2026-12-29'::date" in db.last and "kind = 'ad' and status = 'posted'" in db.last)
db = FakeDB([{"rows": [{"recent_ad": 3, "today_ad": 0, "lease_rows": 0}]}])
pv = S.claim_preview(db, "commafinds")
check("F10 claim_preview(dry) — 최근 10건 posted 광고 3건 → ok False · 7_3_wait · 읽기 전용 SQL(status='posted' · limit 10 · channel in ('commafinds') · lease key)",
      pv.get("ok") is False and pv.get("queue_reason") == "7_3_wait" and pv.get("reason") == "7_3_wait"
      and "status = 'posted'" in db.last and "limit 10" in db.last and "channel in ('commafinds')" in db.last
      and "flyer_ad_slot where key = 'commafinds'" in db.last and "insert" not in db.last.lower()
      and "update " not in db.last.lower() and "delete" not in db.last.lower(), pv)
db = FakeDB([{"rows": [{"recent_ad": 1, "today_ad": 2, "lease_rows": 0}]}])
pv = S.claim_preview(db, "commafinds")
check("F11 claim_preview(dry) — 오늘 posted 광고 2건 → daily_cap (계정당 2건 · flyer_ad_claim v1.1 과 같은 값)",
      pv.get("ok") is False and pv.get("queue_reason") == "daily_cap" and S.DAILY_AD_CAP_ACCOUNT == 2, pv)
db = FakeDB([{"rows": [{"recent_ad": 0, "today_ad": 0, "lease_rows": 1}]}])
pv = S.claim_preview(db, "commafinds")
check("F12 claim_preview(dry) — 살아 있는 lease → ok False · lease_busy(queued 아님 · queue_reason '')",
      pv.get("ok") is False and pv.get("queue_reason") == "" and pv.get("lease_busy") is True and pv.get("reason") == "lease_busy", pv)
db = FakeDB([{"rows": [{"recent_ad": 2, "today_ad": 1, "lease_rows": 0}]}])
pv = S.claim_preview(db, "comma")
check("F13 claim_preview(dry) — 계정 comma → channel in ('comma','gakkeum') · key = 'comma' · 자리 있으면 ok True",
      pv.get("ok") is True and pv.get("queue_reason") == "" and pv.get("reason") == ""
      and "channel in ('comma','gakkeum')" in db.last and "flyer_ad_slot where key = 'comma'" in db.last, pv)

# ====================================================================== G. fencing · 첫 댓글 실패 · hub_state
db = FakeDB([{"id": "f1"}])
ok = S.mark_posted(db, "f1")
check("G1 mark_posted — status='partial' · first_comment_ok = true · sns_log_id is not null · posted_url <> '' 조건",
      ok and "status = 'partial' and first_comment_ok = true and sns_log_id is not null" in db.last
      and "coalesce(posted_url, '') <> ''" in db.last)
check("G2 mark_posted — hub_state='committed' · hub_active=true", "hub_state = 'committed'" in db.last and "hub_active = true" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.record_first_comment_failure(db, "f1", claim_token="t-1", error="e1")
check("G3 첫 댓글 실패 — partial · first_comment_ok=false · attempts+1 · +5분 재시도 · claim_token 조건",
      ok and "status = 'partial', first_comment_ok = false" in db.last and "first_comment_attempts = first_comment_attempts + 1" in db.last
      and "interval '5 minutes'" in db.last and "claim_token = 't-1'" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.mark_hub_removed(db, "f1")
check("G4 mark_hub_removed — hub_state='pending_remove' 조건 · hub_state='removed' · hub_active=false",
      ok and "hub_state = 'pending_remove'" in db.last and "hub_state = 'removed', hub_active = false" in db.last)
db = FakeDB([{"id": "f1"}])
S.set_hub_state(db, "f1", "assets_committed", card_path="hub-img/affiliate/x-card.png", media_path="hub-img/affiliate/x-1.jpg")
check("G5 set_hub_state — hub_state='assets_committed' · card_path·media_path 기록",
      "hub_state = 'assets_committed'" in db.last and "x-card.png" in db.last and "x-1.jpg" in db.last)
try:
    S.set_hub_state(FakeDB(), "f1", "weird")
    h_ok = False
except ValueError:
    h_ok = True
check("G6 set_hub_state 모르는 값 → ValueError", h_ok)

# ====================================================================== H. stale 회수
db = FakeDB([{"rows": [{"id": "f1"}]}])
rows = S.stale_claims(db)
check("H1 stale_claims — status='posting' · claimed_at < now() - interval '15 minutes'",
      rows == [{"id": "f1"}] and "status = 'posting'" in db.last and "claimed_at < now() - interval '15 minutes'" in db.last)
db = FakeDB([{"id": "f1"}])
row = {"id": "f1", "claim_token": "t-1", "status": "posting"}
ok = S.recover_stale(db, row, dup={"posted_url": "https://www.threads.com/@alzzajikgu/post/AAA", "posted_media_id": "1797"})
check("H2 stale 회수 — Threads 중복 확인에서 이미 올라갔으면 partial + posted_url (status='ready' 아님)",
      ok and "status = 'partial'" in db.last and "https://www.threads.com/@alzzajikgu/post/AAA" in db.last
      and "status = 'ready'" not in db.last and "claim_token = 't-1'" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.recover_stale(db, row, dup=None)
check("H3 stale 회수 — 미게시면 ready · claim_token=null (claim_token 조건)",
      ok and "status = 'ready'" in db.last and "claim_token = null" in db.last and "claim_token = 't-1'" in db.last)
check("H4 stale 회수 — 토큰 없으면 False (회수 안 함)", S.recover_stale(FakeDB(), {"id": "f1", "claim_token": None}) is False)

# ====================================================================== I. 만료 · 상시 재검증
check("I1 expire_action — valid_until < 오늘이면 expire · 경계(=오늘)는 아님",
      S.expire_action({"status": "ready", "valid_until": "2026-12-28"}, "2026-12-29") == "expire"
      and S.expire_action({"status": "posted", "valid_until": "2026-12-28"}, "2026-12-29") == "expire"
      and S.expire_action({"status": "ready", "valid_until": "2026-12-29"}, "2026-12-29") == "")
check("I2 expire_action — draft(재고)는 마감선 D-2 안(valid_until < 오늘+2) → expire · 경계(=오늘+2) 아님 · ongoing·expired·blocked 는 대상 아님 (2026-12-30 v1.1)",
      S.expire_action({"status": "draft", "valid_until": "2026-12-30"}, "2026-12-29") == "expire"
      and S.expire_action({"status": "draft", "valid_until": "2026-12-31"}, "2026-12-29") == ""
      and S.expire_action({"status": "draft", "valid_until": "2027-01-05"}, "2026-12-29") == ""
      and S.expire_action({"status": "draft", "valid_until": None, "ongoing": True}, "2026-12-29") == ""
      and S.expire_action({"status": "expired", "valid_until": "2026-12-01"}, "2026-12-29") == ""
      and S.expire_action({"status": "blocked", "valid_until": "2026-12-01"}, "2026-12-29") == "")
check("I3 expire_action — 상시 상품 revalidate_at 경과 → revalidate_due (valid_until null)",
      S.expire_action({"status": "posted", "valid_until": None, "ongoing": True, "revalidate_at": "2026-12-15"}, "2026-12-29") == "revalidate_due"
      and S.expire_action({"status": "posted", "valid_until": None, "ongoing": True, "revalidate_at": "2027-01-12"}, "2026-12-29") == "")
db = FakeDB([{"id": "f1"}])
ok = S.mark_expired(db, "f1")
check("I4 mark_expired — status='expired' · draft 포함(v1.1 재고 폐기) · hub_active 면 hub_state pending_remove (실제 노출과 어긋나지 않게)",
      ok and "status = 'expired'" in db.last and "case when hub_active and hub_state not in ('pending_remove','removed')" in db.last
      and "then 'pending_remove'" in db.last and "status in ('draft','ready','queued','posted','partial')" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.mark_revalidate_due(db, "f1", "2026-12-29")
check("I5 mark_revalidate_due — blocked · blocked_reason='revalidate_due' · ongoing · revalidate_at < 오늘 조건 · hub_state 변경 없음",
      ok and "blocked_reason = 'revalidate_due'" in db.last and "ongoing = true" in db.last
      and "revalidate_at < '2026-12-29'::date" in db.last and "hub_state" not in db.last)
db = FakeDB(
    [{"rows": [{"id": "f1", "hub_slug": "s1", "status": "posted", "valid_until": "2026-12-28", "hub_active": True},
               {"id": "f2", "hub_slug": "s2", "status": "posted", "valid_until": None, "ongoing": True, "revalidate_at": "2026-12-01", "hub_active": True}]}],
    [{"id": "f1"}], [{"id": "f2"}],
)
out = S.expire_due(db, "2026-12-29")
check("I6 expire_due — expired 1건(hub_remove s1) + revalidate_due 1건(s2)",
      out["expired"] == ["s1"] and out["hub_remove"] == ["s1"] and out["revalidate_due"] == ["s2"], out)
check("I7 expire_candidates — status in (ready·queued·posted·partial) · valid_until < · revalidate_at <  + draft(v1.1) valid_until < 오늘+2('2026-12-31')",
      "status in ('ready','queued','posted','partial')" in db.sqls[0] and "valid_until < '2026-12-29'::date" in db.sqls[0]
      and "revalidate_at < '2026-12-29'::date" in db.sqls[0]
      and "status = 'draft' and valid_until is not null and valid_until < '2026-12-31'::date" in db.sqls[0])

# ====================================================================== J. refresh / refresh_posted
db = FakeDB([{"id": "f1"}])
ok = S.refresh(db, "f1", {"price": 14000, "price_text": "14,000원~", "as_of": "2026-12-30", "body_facts": ["f"]},
               row_hash_value="h2", policy_version="affiliate-policy-20261229")
check("J1 refresh(게시 전) — status='draft' · row_hash · gate_report 초기화 · blocked_reason='' · posted_url 없을 때만",
      ok and "status = 'draft'" in db.last and "row_hash = 'h2'" in db.last and "reset" in db.last
      and "coalesce(posted_url, '') = ''" in db.last and "status in ('ready', 'queued', 'blocked', 'draft')" in db.last)
check("J2 refresh — queue_entered_at 은 건드리지 않는다(queue 순서 유지)", "queue_entered_at" not in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.refresh_posted(db, "f1", {"price": 14000, "price_text": "14,000원~", "as_of": "2026-12-30", "revalidate_at": "2027-01-13", "body_facts": ["f"]},
                     row_hash_value="h3")
check("J3 refresh_posted(게시 후) — 재게시 없음(draft/ready/posting 으로 안 바꿈) · posted_url 있는 행만",
      ok and "status = 'draft'" not in db.last and "status = 'ready'" not in db.last and "status = 'posting'" not in db.last
      and "coalesce(posted_url, '') <> ''" in db.last and "status in ('posted', 'partial', 'blocked')" in db.last)
check("J4 refresh_posted — blocked(revalidate_due) 복귀는 완료 조건(first_comment_ok · sns_log_id · hub_state=committed)을 갖춘 행만 posted, 아니면 partial · 게시 기록은 손대지 않음",
      "status = 'blocked' and blocked_reason = 'revalidate_due' then case when first_comment_ok = true and sns_log_id is not null and hub_state = 'committed' then 'posted' else 'partial' end" in db.last
      and "posted_url =" not in db.last and "sns_log_id =" not in db.last and "posted_at =" not in db.last
      and "posted_media_id =" not in db.last)
check("J6 refresh_posted — partial 경유 행(첫 댓글·기록·카드 미완)이 blocked(revalidate_due) 에서 posted 로 잘못 닫히지 않게 'partial' 복귀 분기 존재",
      "then 'posted' else 'partial' end" in db.last and "first_comment_ok = true and sns_log_id is not null and hub_state = 'committed'" in db.last)
check("J5 refresh_posted — 가격·기간·사실(body_facts jsonb) 값 갱신", "price = 14000" in db.last and "'::jsonb" in db.last and "revalidate_at = '2027-01-13'" in db.last)

# ====================================================================== K. 중복 사실 · queued
db = FakeDB([{"rows": [{"f": {"dedupe_30d": 1, "tracking_30d": 0, "hub_slug_exists": False, "title_overlap": False, "link_overlap": False}}]}])
facts = S.find_dup_facts(db, dedupe_key="k1", tracking_url="https://link.coupang.com/a/X", hub_slug="s1", title="t")
q = db.last.lower()
check("K1 find_dup_facts — 30일 창 dedupe_key·tracking_url · hub_slug 점유 · sns_logs posted 제목·링크 겹침",
      facts["dedupe_30d"] == 1 and "interval '30 days'" in q and "status not in ('blocked')" in q
      and "where hub_slug = 's1'" in q and "from public.sns_logs where status = 'posted'" in q)
db = FakeDB([{"id": "f1"}])
ok = S.mark_queued(db, "f1", "daily_cap")
check("K2 mark_queued — status='queued' · queue_reason · queue_entered_at · ready/queued 만",
      ok and "status = 'queued'" in db.last and "queue_reason = 'daily_cap'" in db.last
      and "coalesce(queue_entered_at, now())" in db.last and "status in ('ready','queued')" in db.last)
try:
    S.mark_queued(FakeDB(), "f1", "whatever")
    q_ok = False
except ValueError:
    q_ok = True
check("K3 mark_queued 모르는 사유 → ValueError", q_ok)
db = FakeDB([{"id": "f1"}])
ok = S.release_queue(db, "f1")
check("K4 release_queue — queued → ready · queue_reason='' · queue_entered_at=null",
      ok and "status = 'ready'" in db.last and "queue_reason = ''" in db.last and "queue_entered_at = null" in db.last)

# ====================================================================== L. 2026-12-30 v1.1 — 배정 큐 · 재고 · SQL-1 정적
check("L1 상수 — ACCOUNTS(commafinds·comma) · DELIVER_CHANNELS 5값 · DELIVER_THREADS 2값 · CHANNEL_ACCOUNT · 재고 목표 10~15 · 보충 6~8",
      S.ACCOUNTS == ("commafinds", "comma")
      and S.DELIVER_CHANNELS == ("threads_a", "threads_b", "pinterest", "tistory", "naver")
      and S.DELIVER_THREADS == ("threads_a", "threads_b")
      and S.CHANNEL_ACCOUNT == {"threads_a": "commafinds", "threads_b": "comma"}
      and S.STOCK_TARGET_MIN == 10 and S.STOCK_TARGET_MAX == 15 and S.REFILL_PER_DAY_START == (6, 8)
      and S.DRAFT_LEAD_DAYS == 2)
db = FakeDB([{"id": "f1"}])
ok = S.assign(db, "f1", "threads_a", "2026-12-30", account="commafinds")
check("L2 assign — deliver_channel·assigned_on·account · status in ('draft', 'blocked') 조건",
      ok and "deliver_channel = 'threads_a'" in db.last and "assigned_on = '2026-12-30'" in db.last
      and "account = 'commafinds'" in db.last and "status in ('draft', 'blocked')" in db.last)
db = FakeDB([{"id": "f1"}])
ok = S.assign(db, "f1", "threads_b", "2026-12-30", account="comma")
check("L3 assign threads_b — account comma", ok and "account = 'comma'" in db.last and "deliver_channel = 'threads_b'" in db.last)
for bad in ("threads_c", "instagram", "commafinds"):
    try:
        S.assign(FakeDB(), "f1", bad, "2026-12-30")
        bad_ok = False
    except ValueError:
        bad_ok = True
    check("L4 assign 모르는 채널(%s) → ValueError" % bad, bad_ok)
try:
    S.assign(FakeDB(), "f1", "threads_a", "2026-12-30", account="other")
    acc_ok = False
except ValueError:
    acc_ok = True
check("L5 assign 모르는 account → ValueError", acc_ok)
db = FakeDB([{"id": "f1"}])
ok = S.unassign(db, "f1")
check("L6 unassign — deliver_channel='' · assigned_on=null · ready/queued/blocked/draft",
      ok and "deliver_channel = ''" in db.last and "assigned_on = null" in db.last
      and "status in ('draft', 'ready', 'queued', 'blocked')" in db.last)
db = FakeDB([{"rows": [{"partner": "coupang_travel", "n": 4}, {"partner": "adpick", "n": 3}, {"partner": "ohou", "n": 2}, {"partner": "tenping", "n": 1}]}])
st = S.stock_summary(db)
check("L7 stock_summary — 재고(draft) total 10 · 축별 · 목표 10~15 상수",
      st["total"] == 10 and st["by_partner"] == {"coupang_travel": 4, "adpick": 3, "ohou": 2, "tenping": 1}
      and st["target_min"] == 10 and st["target_max"] == 15 and "where status = 'draft'" in db.last)

SQL11 = REPO_ROOT / "sql" / "2026-12-30_1700_flyer_cabinet_v11.sql"
check("L8 sql/2026-12-30_1700_flyer_cabinet_v11.sql 존재 (신규 · 멱등)", SQL11.exists(), str(SQL11))
sql11 = SQL11.read_text(encoding="utf-8") if SQL11.exists() else ""
sq11 = sql11.lower()
check("L9 SQL-1 — deliver_channel·assigned_on 컬럼 2 + CHECK 6값 + 인덱스",
      "add column if not exists deliver_channel text not null default ''" in sq11
      and "add column if not exists assigned_on date" in sq11
      and "check (deliver_channel in ('', 'threads_a', 'threads_b', 'pinterest', 'tistory', 'naver'))" in sq11
      and "create index if not exists flyer_items_deliver_idx" in sq11)
check("L10 SQL-1 — account CHECK in ('commafinds', 'comma') · sns_logs.platform + tistory/pinterest/naver",
      "check (account in ('commafinds', 'comma'))" in sq11
      and "check (platform in ('threads', 'instagram', 'youtube', 'tistory', 'pinterest', 'naver'))" in sq11)
check("L11 SQL-1 — flyer_ad_claim v1.1 계정별 lock('sns_ad_slot:' || v_row.account) · status='posted' 만 · channel = any(v_channels) · 계정당 2건(>= 2) · 응답 account",
      "hashtext('sns_ad_slot:' || v_row.account)" in sql11
      and "where status = 'posted' and kind in ('daily','ad')" in sql11
      and "and channel = any(v_channels)" in sql11
      and "elsif v_today_ad >= 2 then" in sql11
      and "v_channels := case when v_row.account = 'comma' then array['comma','gakkeum'] else array[v_row.account] end;" in sql11
      and "'account', v_row.account" in sql11)
check("L12 SQL-1 — flyer_ad_record v1.1 channel = v_row.account · 계정별 lock · lease 삭제 key = v_row.account",
      "values ('flyer', '', v_row.account, 'threads', 'ad'," in sql11
      and "perform pg_advisory_xact_lock(hashtext('sns_ad_slot:' || v_row.account));" in sql11
      and "delete from public.flyer_ad_slot where key = v_row.account and holder_token = p_claim_token;" in sql11)
check("L13 SQL-1 — flyer-cleanup-0420 슬롯 행 (04:20 · handler flyer_cleanup · category 제휴 · 멱등 where not exists)",
      "'flyer-cleanup-0420'" in sql11 and '"handler":"flyer_cleanup"' in sql11
      and "where not exists (select 1 from public.schedule_plan where slot_key = 'flyer-cleanup-0420')" in sq11
      and "'제휴'" in sql11)
check("L14 SQL-1 — 세션 잠금 없음(xact 잠금만) · 새 표 0(create table 없음)",
      "create table" not in sq11 and "pg_advisory_lock(" not in sq11.replace("pg_advisory_xact_lock(", ""))

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
