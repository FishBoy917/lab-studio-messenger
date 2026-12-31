# -*- coding: utf-8 -*-
"""mw_flyer_store.py — 전단지 제휴 1차: flyer_items 상태 저장소 (2026-12-29 FG-2)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §3-2 · §3-5 · §4-5 · §5-4 · §5-5
연결: mw_flyer_gate(순수 게이트) 가 만든 report 를 save_gate() 로 저장 · 2~3차(카드·허브·게시)가 이 함수들로 상태를 옮긴다.

원칙
  · DB 접근은 mw_core.DB.q(Supabase Management API /database/query) — 무상태(요청마다 별 트랜잭션)라
    세션 잠금(pg_advisory_lock)은 쓰지 않는다. 직렬화가 필요한 곳(30일 중복 창 · 7:3 claim · 게시 기록)은
    전부 SQL RPC 안(pg_advisory_xact_lock)에서 한다 — 이 모듈은 RPC 를 부르기만 한다.
  · 상태 기계: draft → ready → (queued) → posting → partial → posted / expired · 언제든 blocked(expired 제외).
    posted 는 본문 + 첫 댓글(first_comment_ok) + sns_logs(sns_log_id) + 허브 카드 커밋(hub_state=committed) 이
    전부 성공했을 때만이다 — 게시 직후에는 partial(hub_state=pending_card) 로 둔다.
  · 모든 후속 UPDATE 는 claim_token 조건(fencing)을 건다 — 토큰이 다르면 다른 워커가 회수한 것이다.
  · 기존 행 갱신: refresh(json) = 게시 전(같은 행 UPDATE → row_hash 재계산 → draft → 재게이트) /
    refresh_posted(json) = 게시 후(재게시 절대 없음 · 값만 갱신 · blocked(revalidate_due) → posted 복귀).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from mw_core import lit

KST = timezone(timedelta(hours=9))

STATUSES = ("draft", "ready", "queued", "posting", "posted", "partial", "expired", "blocked")
HUB_STATES = ("none", "assets_committed", "pending_card", "committed", "pending_remove", "removed")
QUEUE_REASONS = ("7_3_wait", "daily_cap")

# 상태 전이표(설계서 §3-5) — can_transition() 이 이 표만 본다.
TRANSITIONS = {
    "draft": ("ready", "blocked", "draft", "expired"),
    "ready": ("queued", "posting", "blocked", "draft", "expired"),
    "queued": ("ready", "posting", "blocked", "expired", "draft"),
    "posting": ("partial", "ready", "blocked"),
    "partial": ("posted", "expired", "blocked"),
    "posted": ("expired", "blocked"),
    "blocked": ("draft", "ready", "expired"),
    "expired": (),
}

ACCOUNT = "commafinds"            # @alzzajikgu — 기본 계정(Threads A). account_channels('commafinds') == ('commafinds',)
ACCOUNTS = ("commafinds", "comma")   # 2026-12-30 v1.1 — Threads A @alzzajikgu(commafinds) · B @comma.seat(comma)
DELIVER_CHANNELS = ("threads_a", "threads_b", "pinterest", "tistory", "naver")   # deliver_channel CHECK 5값(+빈 값)
DELIVER_THREADS = ("threads_a", "threads_b")       # Threads 게시 파이프라인이 gate·publish 하는 배정 채널
CHANNEL_ACCOUNT = {"threads_a": "commafinds", "threads_b": "comma"}   # deliver_channel → flyer_items.account
STOCK_TARGET_MIN = 10             # 2026-12-30 v1.1 — 캐비넷 목표 재고(하한)
STOCK_TARGET_MAX = 15             # 2026-12-30 v1.1 — 캐비넷 목표 재고(상한)
REFILL_PER_DAY_START = (6, 8)     # 2026-12-30 v1.1 — 시작 2주 신규 보충 물량/일(부족분만)
DRAFT_LEAD_DAYS = 2               # draft 재고 폐기 기준 — valid_until < 오늘+2 (G-06 마감선 D-2)
SLOT_KEY = "commafinds"           # flyer_ad_slot.key (기본 계정 · 2026-12-30 v1.1 부터 실제 key = 행의 account)
SLOT_TTL_SECONDS = 180            # lease 최대 3분
STALE_CLAIM_MINUTES = 15          # posting 15분 넘으면 회수 후보
DEDUPE_WINDOW_DAYS = 30           # 30일 중복 창
AD_RATIO_WINDOW = 10              # 최근 10건
AD_RATIO_MAX = 3                  # 광고 최대 3건
DAILY_AD_CAP = 1                  # 하루 1건
DAILY_AD_CAP_ACCOUNT = 2          # 2026-12-30 v1.1 — 계정당 하루 2건 (flyer_ad_claim v1.1 과 같은 값 · claim_preview 도 이 값)

# ingest · refresh(json) 이 받는 입력 필드(설계서 §3-2 컬럼 목록과 같은 이름)
ITEM_DATA_FIELDS = (
    "partner", "mall", "platform", "disclosure_key", "platform_label", "title", "summary", "body_facts",
    "price", "orig_price", "discount_pct", "price_text", "orig_text", "off_text",
    "as_of", "valid_from", "valid_until", "ongoing", "revalidate_at",
    "season_tags", "season_fit", "season_reason",
    "source_url", "official_media_url", "official_media_type", "media_source",
    "video_available", "video_checked_at", "media_sha256",
    "tracking_url", "tracking_domain", "hub_slug",
    "policy_version", "dedupe_key", "account", "raw", "row_hash",
)
# refresh(json)·refresh_posted(json) 이 같은 행에 다시 쓰는 필드 (status·게시 기록·claim 은 건드리지 않는다)
REFRESH_FIELDS = (
    "title", "summary", "body_facts", "price", "orig_price", "discount_pct", "price_text", "orig_text", "off_text",
    "as_of", "valid_from", "valid_until", "ongoing", "revalidate_at",
    "season_tags", "season_fit", "season_reason",
    "source_url", "official_media_url", "official_media_type", "media_source",
    "video_available", "video_checked_at", "media_sha256",
    "tracking_url", "tracking_domain", "policy_version", "raw",
)

JSONB_COLS = ("summary", "body_facts", "raw", "gate_report")
ARRAY_COLS = ("season_tags",)


# ---------------------------------------------------------------- SQL 값 직렬화
def sql_value(col: str, value) -> str:
    """파이썬 값 → SQL 리터럴(jsonb·text[]·bool·숫자·문자열)."""
    if value is None:
        return "null"
    if col in JSONB_COLS:
        return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"
    if col in ARRAY_COLS:
        if isinstance(value, str):
            value = [value]
        items = [str(x).strip() for x in (value or []) if str(x).strip()]
        if not items:
            return "'{}'::text[]"
        return "array[" + ", ".join(lit(x) for x in items) + "]::text[]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    return lit(str(value))


def _set_clause(fields: dict) -> str:
    parts = [f"{k} = {sql_value(k, v)}" for k, v in (fields or {}).items()]
    return ", ".join(parts)


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _one(db, sql: str) -> dict | None:
    rows = _rows(db, sql)
    return rows[0] if rows else None


def _today_kst(now: datetime | None = None) -> str:
    return (now or datetime.now(KST)).astimezone(KST).date().isoformat()


# ---------------------------------------------------------------- 상태 전이 (순수)
def can_transition(from_status: str, to_status: str) -> bool:
    return str(to_status or "") in TRANSITIONS.get(str(from_status or ""), ())


# ---------------------------------------------------------------- 읽기
def get(db, flyer_id) -> dict | None:
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where id = " + lit(str(flyer_id)) + " limit 1) t")
    return _one(db, sql)


def get_by_slug(db, hub_slug) -> dict | None:
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where hub_slug = " + lit(str(hub_slug)) + " limit 1) t")
    return _one(db, sql)


def list_by_status(db, status: str, limit: int = 50) -> list:
    if status not in STATUSES:
        raise ValueError("unknown status: " + str(status))
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where status = " + lit(status)
           + " order by created_at desc limit " + str(int(limit)) + ") t")
    return _rows(db, sql)


# ---------------------------------------------------------------- 쓰기 — 공통
def transition(db, flyer_id, to_status: str, *, from_statuses=None, claim_token=None,
               fields: dict | None = None, extra_where: str = "") -> bool:
    """조건부 상태 전이 — where 에 현재 상태(from_statuses) · claim_token(fencing) · extra_where 를 건다. 1행 이상 바뀌면 True."""
    if to_status not in STATUSES:
        raise ValueError("unknown status: " + str(to_status))
    for frm in (from_statuses or ()):
        if not can_transition(frm, to_status):
            raise ValueError(f"transition not allowed: {frm} -> {to_status}")
    sets = ["status = " + lit(to_status)]
    extra = _set_clause(fields or {})
    if extra:
        sets.append(extra)
    sets.append("updated_at = now()")
    where = ["id = " + lit(str(flyer_id))]
    if from_statuses:
        where.append("status in (" + ", ".join(lit(s) for s in from_statuses) + ")")
    if claim_token is not None:
        where.append("claim_token = " + lit(str(claim_token)))
    if extra_where:
        where.append("(" + extra_where + ")")
    sql = ("update public.flyer_items set " + ", ".join(sets)
           + " where " + " and ".join(where) + " returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def set_fields(db, flyer_id, fields: dict, *, expect_statuses=None, claim_token=None,
               extra_where: str = "") -> bool:
    """상태는 그대로 두고 필드만 조건부 UPDATE (updated_at 갱신)."""
    sets = [_set_clause(fields or {})] if fields else []
    sets.append("updated_at = now()")
    where = ["id = " + lit(str(flyer_id))]
    if expect_statuses:
        where.append("status in (" + ", ".join(lit(s) for s in expect_statuses) + ")")
    if claim_token is not None:
        where.append("claim_token = " + lit(str(claim_token)))
    if extra_where:
        where.append("(" + extra_where + ")")
    sql = ("update public.flyer_items set " + ", ".join(sets)
           + " where " + " and ".join(where) + " returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def save_gate(db, flyer_id, report: dict, *, claim_token=None) -> bool:
    """게이트 report 저장 + 상태 전이 — 통과 → ready(사유 비움) / 실패 → blocked(blocked_reason)."""
    report = report or {}
    if report.get("ok"):
        return transition(db, flyer_id, "ready", from_statuses=("draft", "blocked"), claim_token=claim_token,
                          fields={"gate_report": report, "blocked_reason": "", "queue_reason": "",
                                  "row_hash": str(report.get("row_hash") or ""),
                                  "policy_version": str(report.get("policy_version") or "")})
    return mark_blocked(db, flyer_id, str(report.get("blocked_reason") or "gate_failed"), report=report,
                        claim_token=claim_token)


def mark_blocked(db, flyer_id, reason: str, *, report: dict | None = None, claim_token=None) -> bool:
    """blocked — expired 는 되돌리지 않는다(새 행 · 새 hub_slug)."""
    fields = {"blocked_reason": str(reason or "blocked")}
    if report is not None:
        fields["gate_report"] = report
    return transition(db, flyer_id, "blocked", claim_token=claim_token, fields=fields,
                      extra_where="status <> 'expired'")


def mark_ready(db, flyer_id, *, report: dict | None = None) -> bool:
    fields = {"blocked_reason": "", "queue_reason": ""}
    if report is not None:
        fields["gate_report"] = report
    return transition(db, flyer_id, "ready", from_statuses=("draft", "blocked"), fields=fields)


# ---------------------------------------------------------------- ingest (RPC 경유 · 30일 중복 창 원자 INSERT)
def ingest(db, item: dict) -> dict:
    """flyer_ingest RPC — pg_advisory_xact_lock(해시 정렬 순서) + 30일 창 검사 + INSERT 를 한 트랜잭션에서.
    반환 {ok, id, status:'draft', hub_slug} 또는 {ok:False, reason:'duplicate_30d'|'hub_slug_exists'|'constraint_violation'|…}."""
    payload = {k: item.get(k) for k in ITEM_DATA_FIELDS if k in item}
    sql = "select public.flyer_ingest(" + lit(json.dumps(payload, ensure_ascii=False, default=str)) + "::jsonb) as r"
    data = db.q(sql)
    row = data[0] if isinstance(data, list) and data else {}
    value = row.get("r") if isinstance(row, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return value if isinstance(value, dict) else {"ok": False, "reason": "empty_response"}


def find_dup_facts(db, *, dedupe_key: str, tracking_url: str, hub_slug: str, title: str = "",
                   exclude_id: str = "") -> dict:
    """게이트 G-08 이 받는 DB 사실(30일 창 안의 같은 dedupe_key·tracking_url · hub_slug 점유 · sns_logs posted 제목·링크 겹침).
    hub-partners.json 과의 제목·링크 겹침은 허브 파일을 읽는 호출자(2차 mw_flyer_hub)가 덧붙인다."""
    exclude = ""
    if exclude_id:
        exclude = " and id <> " + lit(str(exclude_id)) + "::uuid"
    key = lit(str(dedupe_key or ""))
    url = lit(str(tracking_url or ""))
    slug = lit(str(hub_slug or ""))
    win = f" and created_at > now() - interval '{DEDUPE_WINDOW_DAYS} days'"
    sql = ("select json_build_object("
           "'dedupe_30d', (select count(*) from public.flyer_items where dedupe_key = " + key
           + " and status not in ('blocked')" + win + exclude + "), "
           "'tracking_30d', (select count(*) from public.flyer_items where tracking_url = " + url
           + " and status not in ('blocked')" + win + exclude + "), "
           "'hub_slug_exists', exists(select 1 from public.flyer_items where hub_slug = " + slug + exclude + "), "
           "'title_overlap', exists(select 1 from public.sns_logs where status = 'posted' and source = 'flyer' "
           "and topic = " + lit(str(title or "")) + "), "
           "'link_overlap', exists(select 1 from public.sns_logs where status = 'posted' "
           "and link_url = " + url + ")) as f")
    row = _one(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (" + sql + ") t")
    facts = (row or {}).get("f") or {}
    if isinstance(facts, str):
        try:
            facts = json.loads(facts)
        except ValueError:
            facts = {}
    return {"dedupe_30d": int(facts.get("dedupe_30d") or 0), "tracking_30d": int(facts.get("tracking_30d") or 0),
            "hub_slug_exists": bool(facts.get("hub_slug_exists")),
            "title_overlap": bool(facts.get("title_overlap")),
            "link_overlap": bool(facts.get("link_overlap"))}


# ---------------------------------------------------------------- 기존 행 갱신 (v1.2)
def refresh(db, flyer_id, item: dict, *, row_hash_value: str = "", policy_version: str = "") -> bool:
    """게시 전 갱신 — 같은 행 UPDATE(새 행 없음 · 30일 중복 규칙과 무관) → row_hash 재계산 → status='draft' → 재게이트.
    queued·blocked(stale_as_of·too_soon·season)·ready 잔류만 대상. queue_entered_at 은 유지한다."""
    fields = {k: item.get(k) for k in REFRESH_FIELDS if k in item}
    if row_hash_value:
        fields["row_hash"] = str(row_hash_value)
    if policy_version:
        fields["policy_version"] = str(policy_version)
    fields["blocked_reason"] = ""
    fields["gate_report"] = {"reset": "refresh", "at": datetime.now(KST).isoformat(timespec="seconds")}
    return transition(db, flyer_id, "draft", from_statuses=("ready", "queued", "blocked", "draft"),
                      fields=fields, extra_where="coalesce(posted_url, '') = ''")


def refresh_posted(db, flyer_id, item: dict, *, row_hash_value: str = "", policy_version: str = "") -> bool:
    """게시 후 재검증 갱신 — 재게시 절대 없음(status 를 ready·posting·draft 로 바꾸지 않는다).
    같은 행의 값(가격·as_of·revalidate_at·body_facts 등)만 갱신하고, blocked(revalidate_due) 였던 행은
    완료 조건(first_comment_ok=true · sns_log_id is not null · hub_state='committed')을 갖췄을 때만 posted 로 복귀,
    하나라도 남았으면 partial 로 돌려 재시도 대상에 남긴다(뮤즈 TASK-419 필수 보완 1)."""
    fields = {k: item.get(k) for k in REFRESH_FIELDS if k in item}
    if row_hash_value:
        fields["row_hash"] = str(row_hash_value)
    if policy_version:
        fields["policy_version"] = str(policy_version)
    sets = [_set_clause(fields)] if fields else []
    # 복귀는 mark_posted 와 같은 완료 조건(first_comment_ok · sns_log_id · hub_state=committed)을 모두 갖춘 행만 —
    # 조건이 남은 행(partial 경유)은 posted 가 아니라 partial 로 돌려 재시도 경로(flyer_tick R-2·R-4·R-5)를 유지한다.
    sets.append("status = case when status = 'blocked' and blocked_reason = 'revalidate_due' then "
                "case when first_comment_ok = true and sns_log_id is not null and hub_state = 'committed' "
                "then 'posted' else 'partial' end else status end")
    sets.append("blocked_reason = case when status = 'blocked' and blocked_reason = 'revalidate_due' then '' else blocked_reason end")
    sets.append("updated_at = now()")
    sql = ("update public.flyer_items set " + ", ".join(sets)
           + " where id = " + lit(str(flyer_id))
           + " and coalesce(posted_url, '') <> '' and status in ('posted', 'partial', 'blocked')"
           + " returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


# ---------------------------------------------------------------- 7:3 · 하루 상한 · claim · 기록 (RPC)
def claim(db, flyer_id, claimed_by: str = "worker") -> dict:
    """flyer_ad_claim RPC — 7:3(광고<3) · 하루 1건 상한 · lease(최대 3분) 확인 뒤 ready/queued → posting.
    조건 미달이면 {ok:False, queued:True, queue_reason:'7_3_wait'|'daily_cap'} 로 queued 처리(게시 안 함 · sns_logs 0행)."""
    sql = ("select public.flyer_ad_claim(" + lit(str(flyer_id)) + "::uuid, " + lit(str(claimed_by or "worker"))
           + ") as r")
    data = db.q(sql)
    row = data[0] if isinstance(data, list) and data else {}
    value = row.get("r") if isinstance(row, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return value if isinstance(value, dict) else {"ok": False, "reason": "empty_response"}


def record_post(db, *, flyer_id, claim_token, topic: str = "", body: str = "", first_comment: str = "",
                link_url: str = "", posted_url: str = "", posted_media_id: str = "",
                first_comment_ok: bool = False, first_comment_media_id: str = "",
                evidence: dict | None = None, posted_at=None, last_error: str = "",
                channel: str = ACCOUNT) -> dict:
    """flyer_ad_record RPC — sns_logs INSERT(같은 posted_url 이면 재사용) → flyer_items 갱신
    (status='partial' · first_comment_ok · hub_state pending_card) → lease 삭제. 모두 claim_token 조건(fencing)."""
    ev = dict(evidence or {})
    ev.setdefault("content_type", "flyer")
    when = ("'" + str(posted_at).replace("'", "''") + "'::timestamptz") if posted_at else "now()"
    sql = ("select public.flyer_ad_record("
           + lit(str(flyer_id)) + "::uuid, " + lit(str(claim_token)) + "::uuid, "
           + lit(str(channel or ACCOUNT)) + ", " + lit(str(topic or "")[:300]) + ", " + lit(str(body or "")[:4000]) + ", "
           + lit(str(first_comment or "")[:500]) + ", " + lit(str(link_url or "")[:500]) + ", "
           + lit(str(posted_url or "")[:500]) + ", " + lit(str(posted_media_id or "")[:200]) + ", "
           + ("true" if first_comment_ok else "false") + ", " + lit(str(first_comment_media_id or "")[:200]) + ", "
           + lit(json.dumps(ev, ensure_ascii=False, default=str)) + "::jsonb, " + when + ", "
           + lit(str(last_error or "")[:500]) + ") as r")
    data = db.q(sql)
    row = data[0] if isinstance(data, list) and data else {}
    value = row.get("r") if isinstance(row, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return value if isinstance(value, dict) else {"ok": False, "reason": "empty_response"}


def release(db, token) -> bool:
    """flyer_ad_release RPC — 실패·예외 경로에서도 반드시 호출(finally). lease 가 없거나 토큰이 다르면 False."""
    sql = "select public.flyer_ad_release(" + lit(str(token)) + "::uuid) as r"
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return bool(data[0].get("r"))
    return False


def pre_post_check(db, flyer_id, claim_token) -> dict:
    """Threads API 호출 직전 — claim_token 일치 · 아직 안 올라갔음(posted_url='') 확인. 불일치면 호출하지 않는다."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select (claim_token = " + lit(str(claim_token)) + "::uuid) as token_ok, "
           "coalesce(posted_url, '') as posted_url, status from public.flyer_items where id = "
           + lit(str(flyer_id)) + " limit 1) t")
    row = _one(db, sql) or {}
    ok = bool(row.get("token_ok")) and not str(row.get("posted_url") or "").strip() and row.get("status") == "posting"
    return {"ok": ok, "status": row.get("status") or "", "posted_url": row.get("posted_url") or "",
            "token_ok": bool(row.get("token_ok"))}


def recent_counts(db) -> dict:
    """최근 10건(posted 만 · daily+ad · @alzzajikgu 계정 묶음)의 daily/ad 수 — mw_sns.recent_kind_counts 와 같은 규칙.
    2026-12-30 v1.1 — draft·pending·approved 는 세지 않는다(일상 글이 실제로 posted 된 뒤에만 광고 자리가 연다 · 순서 역전 방지)."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select kind from public.sns_logs where status = 'posted' and kind in ('daily','ad') "
           "and channel = " + lit(ACCOUNT) + " "
           "order by created_at desc limit " + str(AD_RATIO_WINDOW) + ") t")
    rows = _rows(db, sql)
    daily = sum(1 for r in rows if r.get("kind") == "daily")
    ad = sum(1 for r in rows if r.get("kind") == "ad")
    return {"daily": daily, "ad": ad, "total": len(rows)}


def today_ad_count(db, today: str | None = None) -> int:
    """오늘(KST) posted 광고 수 — sns_logs 전체 source(수동 복구 포함) · 하루 1건 상한의 집계원."""
    day = today or _today_kst()
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select count(*)::int as n from public.sns_logs where channel = " + lit(ACCOUNT)
           + " and kind = 'ad' and status = 'posted' "
           "and (created_at at time zone 'Asia/Seoul')::date = " + lit(day) + "::date) t")
    row = _one(db, sql) or {}
    return int(row.get("n") or 0)


def claim_preview(db, account: str = ACCOUNT) -> dict:
    """2026-12-31 DF — flyer_ad_claim dry 확인(읽기 전용 · 상태 변경 0). 자산(카드·영상) 제작 전에 먼저 본다.
    flyer_ad_claim v1.1 과 같은 규칙: 최근 10건(status='posted' · daily+ad · 계정 채널 묶음) 광고 >= 3 → 7_3_wait ·
    오늘(KST) posted 광고 >= 2 → daily_cap · 살아 있는 lease(같은 account key) → lease_busy.
    반환 {ok, reason, queue_reason: ''|'7_3_wait'|'daily_cap', lease_busy, recent_ad, today_ad, account}."""
    acct = str(account or ACCOUNT).strip() or ACCOUNT
    chans = "('comma','gakkeum')" if acct == "comma" else "('" + acct.replace("'", "") + "')"
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select (select count(*) filter (where kind = 'ad')::int from (select kind from public.sns_logs "
           "where status = 'posted' and kind in ('daily','ad') and channel in " + chans + " "
           "order by created_at desc limit 10) r) as recent_ad, "
           "(select count(*)::int from public.sns_logs where channel in " + chans + " and kind = 'ad' and status = 'posted' "
           "and (created_at at time zone 'Asia/Seoul')::date = (now() at time zone 'Asia/Seoul')::date) as today_ad, "
           "(select count(*)::int from public.flyer_ad_slot where key = " + lit(acct) + " "
           "and expires_at is not null and expires_at >= now()) as lease_rows) t")
    row = _one(db, sql) or {}
    recent_ad = int(row.get("recent_ad") or 0)
    today_ad = int(row.get("today_ad") or 0)
    lease_busy = int(row.get("lease_rows") or 0) > 0
    reason = ""
    if recent_ad >= AD_RATIO_MAX:
        reason = "7_3_wait"
    elif today_ad >= DAILY_AD_CAP_ACCOUNT:
        reason = "daily_cap"
    return {"ok": not reason and not lease_busy, "reason": reason or ("lease_busy" if lease_busy else ""),
            "queue_reason": reason, "lease_busy": lease_busy,
            "recent_ad": recent_ad, "today_ad": today_ad, "account": acct}


# ---------------------------------------------------------------- 배정 큐 · 재고 (2026-12-30 v1.1)
def assign(db, flyer_id, deliver_channel: str, assigned_on: str, account: str | None = None) -> bool:
    """배정 기록 — deliver_channel·assigned_on(+ Threads A/B 면 account). draft·blocked 만."""
    channel = str(deliver_channel or "")
    if channel not in DELIVER_CHANNELS:
        raise ValueError("unknown deliver_channel: " + channel)
    fields = {"deliver_channel": channel, "assigned_on": str(assigned_on or "")[:10]}
    if account is not None:
        if account not in ACCOUNTS:
            raise ValueError("unknown account: " + str(account))
        fields["account"] = account
    return set_fields(db, flyer_id, fields, expect_statuses=("draft", "blocked"))


def unassign(db, flyer_id) -> bool:
    """배정 해제 — deliver_channel='' · assigned_on=null (지난 assigned_on 미게시 행 재배정 · 2026-12-30 v1.1)."""
    return set_fields(db, flyer_id, {"deliver_channel": "", "assigned_on": None},
                      expect_statuses=("draft", "ready", "queued", "blocked"))


def stock_summary(db) -> dict:
    """재고(draft) 요약 — total + 제휴사(축)별 수. 목표 10~15건 유지·부족분만 보충(2026-12-30 v1.1)."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select partner, count(*)::int as n from public.flyer_items where status = 'draft' "
           "group by partner order by partner) t")
    rows = _rows(db, sql)
    by_partner = {str(r.get("partner") or ""): int(r.get("n") or 0) for r in rows if r.get("partner")}
    total = sum(by_partner.values())
    return {"total": total, "by_partner": by_partner, "target_min": STOCK_TARGET_MIN,
            "target_max": STOCK_TARGET_MAX, "refill_start": list(REFILL_PER_DAY_START)}


# ---------------------------------------------------------------- posting stale 회수
def stale_claims(db, minutes: int = STALE_CLAIM_MINUTES) -> list:
    """status='posting' 이고 claimed_at 이 minutes 분 넘은 회수 후보."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where status = 'posting' and claimed_at is not null "
           "and claimed_at < now() - interval '" + str(int(minutes)) + " minutes' "
           "order by claimed_at limit 20) t")
    return _rows(db, sql)


def recover_stale(db, row: dict, dup: dict | None = None) -> bool:
    """stale posting 회수 — **먼저 Threads 에 이미 올라갔는지 확인한 결과(dup)** 를 받는다(중복 게시 0).
    dup={posted_url, posted_media_id} 가 있으면 게시 완료로 마감(partial · posted_url) ·
    없으면 ready 로 회수(claim_token 비움 · last_error='stale_claim_recovered'). 둘 다 claim_token 조건."""
    flyer_id = str(row.get("id"))
    token = row.get("claim_token")
    if not token:
        return False
    if dup and str(dup.get("posted_url") or "").strip():
        sets = ["status = 'partial'",
                "posted_url = " + lit(str(dup.get("posted_url"))[:500]),
                "posted_media_id = " + lit(str(dup.get("posted_media_id") or "")[:200]),
                "last_error = 'stale_recovered_posted'",
                "updated_at = now()"]
    else:
        sets = ["status = 'ready'", "claim_token = null", "claimed_at = null", "claimed_by = ''",
                "last_error = 'stale_claim_recovered'", "updated_at = now()"]
    sql = ("update public.flyer_items set " + ", ".join(sets)
           + " where id = " + lit(flyer_id) + " and status = 'posting' and claim_token = " + lit(str(token))
           + " returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


# ---------------------------------------------------------------- 만료 · 상시 재검증
def expire_action(row: dict, today: str | None = None) -> str:
    """만료 스캔 판정(순수) — 'expire' | 'revalidate_due' | ''.
    ready·queued·posted·partial: valid_until < 오늘 이면 expired(허브 카드 제거 대상) · ongoing 이고 revalidate_at < 오늘이면 blocked(revalidate_due).
    2026-12-30 v1.1 — draft(재고) 는 마감선 D-2 안으로 들어오면(valid_until < 오늘+2) expired(stock_too_soon · 허브 노출 0)."""
    day = str(today or _today_kst())
    status = str(row.get("status") or "")
    valid_until = str(row.get("valid_until") or "")[:10]
    if status == "draft":
        if not valid_until:
            return ""
        try:
            too_soon_before = (date.fromisoformat(day) + timedelta(days=DRAFT_LEAD_DAYS)).isoformat()
        except ValueError:
            too_soon_before = day
        return "expire" if valid_until < too_soon_before else ""
    if status not in ("ready", "queued", "posted", "partial"):
        return ""
    if valid_until and valid_until < day:
        return "expire"
    if row.get("ongoing") is True:
        revalidate_at = str(row.get("revalidate_at") or "")[:10]
        if revalidate_at and revalidate_at < day:
            return "revalidate_due"
    return ""


def expire_candidates(db, today: str | None = None) -> list:
    day = str(today or _today_kst())
    try:
        too_soon_before = (date.fromisoformat(day) + timedelta(days=DRAFT_LEAD_DAYS)).isoformat()
    except ValueError:
        too_soon_before = day
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select * from public.flyer_items where ("
           "(status in ('ready','queued','posted','partial') and ("
           "(valid_until is not null and valid_until < " + lit(day) + "::date) or "
           "(ongoing = true and revalidate_at is not null and revalidate_at < " + lit(day) + "::date))) or "
           "(status = 'draft' and valid_until is not null and valid_until < " + lit(too_soon_before) + "::date)) "
           "order by valid_until nulls last limit 200) t")
    return _rows(db, sql)


def mark_expired(db, flyer_id) -> bool:
    """expired — 허브에 노출 중이면(hub_active) hub_state='pending_remove' 로 두어 제거 커밋 재시도 대상이 되게 한다
    (DB 가 실제 노출과 어긋나지 않게 · hub_active 는 제거 커밋 확인 뒤에만 false).
    2026-12-30 v1.1 — draft 재고(too_soon) 도 expired 로 폐기한다(30일 중복 창 유지)."""
    sql = ("update public.flyer_items set status = 'expired', "
           "hub_state = case when hub_active and hub_state not in ('pending_remove','removed') "
           "then 'pending_remove' else hub_state end, updated_at = now() "
           "where id = " + lit(str(flyer_id))
           + " and status in ('draft','ready','queued','posted','partial') returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def mark_revalidate_due(db, flyer_id, today: str | None = None) -> bool:
    """상시 상품 재검증 기한 경과 → blocked(revalidate_due). 허브 카드는 그대로 둔다(hub_state 변경 없음)."""
    day = str(today or _today_kst())
    sql = ("update public.flyer_items set status = 'blocked', blocked_reason = 'revalidate_due', updated_at = now() "
           "where id = " + lit(str(flyer_id))
           + " and status in ('ready','queued','posted','partial') and ongoing = true "
           "and revalidate_at is not null and revalidate_at < " + lit(day) + "::date returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def expire_due(db, today: str | None = None) -> dict:
    """매일 00:10 flyer_expire 가 부르는 한 번의 스캔 — expired 와 revalidate_due 를 처리하고 slug 목록을 돌려준다."""
    day = str(today or _today_kst())
    out = {"expired": [], "revalidate_due": [], "hub_remove": []}
    for row in expire_candidates(db, day):
        action = expire_action(row, day)
        if action == "expire":
            if mark_expired(db, row.get("id")):
                out["expired"].append(row.get("hub_slug") or "")
                if row.get("hub_active"):
                    out["hub_remove"].append(row.get("hub_slug") or "")
        elif action == "revalidate_due":
            if mark_revalidate_due(db, row.get("id"), day):
                out["revalidate_due"].append(row.get("hub_slug") or "")
    return out


# ---------------------------------------------------------------- hub_state 전이
def set_hub_state(db, flyer_id, hub_state: str, **fields) -> bool:
    """허브 상태 전이 — none → assets_committed → pending_card → committed / pending_remove → removed."""
    if hub_state not in HUB_STATES:
        raise ValueError("unknown hub_state: " + str(hub_state))
    payload = {"hub_state": hub_state}
    payload.update({k: v for k, v in fields.items() if k in (
        "hub_active", "hub_committed_at", "card_path", "media_path")})
    return set_fields(db, flyer_id, payload)


def mark_posted(db, flyer_id) -> bool:
    """허브 카드 커밋까지 성공한 뒤에만 posted — partial + first_comment_ok + sns_log_id + posted_url 조건을 SQL 에서 함께 건다
    (첫 댓글·기록이 남은 건이 카드 커밋만으로 posted 가 되지 않게 — 뮤즈 TASK-418 메모)."""
    sql = ("update public.flyer_items set status = 'posted', hub_state = 'committed', hub_active = true, "
           "hub_committed_at = coalesce(hub_committed_at, now()), updated_at = now() "
           "where id = " + lit(str(flyer_id))
           + " and status = 'partial' and first_comment_ok = true and sns_log_id is not null "
           "and coalesce(posted_url, '') <> '' returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def mark_hub_removed(db, flyer_id) -> bool:
    """허브 카드 제거 커밋 + Pages 확인 뒤에만 hub_state='removed' · hub_active=false."""
    sql = ("update public.flyer_items set hub_state = 'removed', hub_active = false, updated_at = now() "
           "where id = " + lit(str(flyer_id))
           + " and hub_state = 'pending_remove' returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def mark_queued(db, flyer_id, reason: str) -> bool:
    """queued(7_3_wait | daily_cap) — sns_logs 행은 만들지 않는다(대기만으로 7:3 카운터를 소비하지 않게)."""
    if reason not in QUEUE_REASONS:
        raise ValueError("unknown queue_reason: " + str(reason))
    sql = ("update public.flyer_items set status = 'queued', queue_reason = " + lit(reason)
           + ", queue_entered_at = coalesce(queue_entered_at, now()), updated_at = now() "
           "where id = " + lit(str(flyer_id)) + " and status in ('ready','queued') returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def release_queue(db, flyer_id) -> bool:
    """queued → ready (여유 생김 · queue_entered_at 은 지운다 · 새로 넣을 때 다시 기록)."""
    sql = ("update public.flyer_items set status = 'ready', queue_reason = '', queue_entered_at = null, "
           "updated_at = now() where id = " + lit(str(flyer_id))
           + " and status = 'queued' returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def record_first_comment_failure(db, flyer_id, *, claim_token=None, error: str = "") -> bool:
    """첫 댓글 실패 — status='partial' · first_comment_ok=false · next_retry_at(+5분) · attempts +1.
    본문은 이미 올라갔으므로 재게시 금지 — flyer_tick R-4 가 /replies 확인 뒤 1회만 재시도한다."""
    sql = ("update public.flyer_items set status = 'partial', first_comment_ok = false, "
           "first_comment_attempts = first_comment_attempts + 1, "
           "first_comment_next_retry_at = now() + interval '5 minutes', "
           "last_error = " + lit(str(error or "first_comment_failed")[:500]) + ", updated_at = now() "
           "where id = " + lit(str(flyer_id)) + " and status in ('partial', 'posting') "
           + ("and claim_token = " + lit(str(claim_token)) if claim_token is not None else "")
           + " returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)
