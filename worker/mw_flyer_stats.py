# -*- coding: utf-8 -*-
"""mw_flyer_stats.py — 전단지 제휴 4차: 성과 집계 · A/B · 관제실 스냅샷 (2026-12-29 FC-2)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §3-4 · §6-1~6-4 · §7 4차 FC-2

하는 일 — `sync_flyer(db, now)` (handle_dashboard 09·14·20시 + 자기정비 10분 tick `tick_flyer_live` 에서 호출)
  1) Threads 인사이트 — 게시된 전단지의 media_id 로 D+1 · D+3 · D+7 에 lifetime 값(views·likes·replies·reposts)을 읽어
     `flyer_stats_daily(source='threads_insights')` 에 upsert. **못 받은 키는 넣지 않는다(0 아님 · null 정직성)**.
     권한 없음·오류면 그 건은 건너뛰고 '미수집'으로 둔다(추정 0 금지).
  2) 허브 비콘 — `flyer_events` 의 어제(KST 마감 확정)·오늘(진행) 하루 델타(hub_views·hub_clicks)를
     `flyer_stats_daily(source='hub_events')` 에 upsert. 우리 쪽 참고치(제휴사 콘솔 클릭이 기준).
  3) 수동 콘솔 — `save_manual_console(db, entry)`: 제휴사 콘솔 화면 숫자 그대로(`source='manual_console'` · `flyer_id` NULL = 제휴사 단위 기본).
     cumulative=true 면 period_start·period_end 필수(같은 기간끼리만 비교). 빠진 지표는 키를 넣지 않는다(0 아님).
  4) 관제실 스냅샷 — 최신 `traffic_snapshots.payload.partners.flyer` 를 `build_snapshot(db, now)` 로 교체
     (+ 되읽어 확인 · `lab_settings['traffic.flyer_summary']` 사본).
  5) A/B — `ab_report(db, now)`: 제휴사별 게시 수·조회·콘솔 클릭·수익 · CTR(= 제휴사 클릭 ÷ 조회) · 수익/1,000조회 ·
     게시 순서 교대(1번째 쿠팡 트래블 ↔ 2번째 애드픽) · 요일 분포 · **표본 3건 미만은 '경향'** · 7일 미만 게시물은 '집계 중' 제외.
     → `lab_settings['flyer.ab_report']` 사본(1/2(토) 10:00 주간 보고용).

정직성 규칙 (§6-1)
  · 못 받은 값은 키가 없거나 None(null) — 0 으로 적지 않는다. 0 은 실제 0 일 때만(예: 오늘 비콘 0건).
  · 귀속이 제휴사 단위까지만 가능하면 제휴사 단위로 비교한다(건별 가정 금지 · flyer_id NULL 행이 기본).
  · CTR · 수익/1,000조회 는 두 입력(클릭·수익 과 조회) 중 하나라도 모르면 None.
  · 이 모듈은 외부 게시·수정 호출 0 — 읽기 + flyer_stats_daily upsert + 스냅샷/lab_settings 갱신만 한다.

CLI (집 서버 worker 폴더에서)
  python mw_flyer_stats.py sync
  python mw_flyer_stats.py ab
  python mw_flyer_stats.py manual <entry.json 또는 '{...}'>
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone

import mw_flyer_gate as G

try:
    from mw_core import lit, log
except Exception:  # noqa: BLE001 — 단독 실행 보호

    def lit(value) -> str:
        if value is None:
            return "null"
        return "'" + str(value).replace("'", "''") + "'"

    def log(level: str, message: str) -> None:
        print(f"[{level}] {message}", flush=True)

KST = timezone(timedelta(hours=9))

ACCOUNT = "commafinds"
PARTNERS = tuple(G.PARTNERS)                                         # ('coupang_travel','adpick','ohou','tenping')
PARTNER_LABELS = {k: v["label"] for k, v in G.PARTNERS.items()}     # 라벨 정본 = 게이트 매트릭스
SOURCE_THREADS = "threads_insights"
SOURCE_HUB = "hub_events"
SOURCE_MANUAL = "manual_console"
SOURCES = (SOURCE_THREADS, SOURCE_HUB, SOURCE_MANUAL)

INSIGHT_METRICS = ("views", "likes", "replies", "reposts")
INSIGHT_DAYS = (1, 3, 7)            # D+1 · D+3 · D+7 (posted_at KST 날짜 기준)
CATCH_UP_MAX_DAYS = 14               # 그날 수집을 놓쳤거나 비었으면(행 없음) 2주 안에서 다음 동기화가 한 번 더 시도
MIN_SAMPLE = 3                      # 표본 3건 미만 = "경향"
SETTLE_DAYS = 7                     # 7일 미만 게시물 = "집계 중" — A/B 표본에서 제외
HUB_BACKFILL_DAYS = 1               # hub_events 델타: 어제 + 오늘
MANUAL_NUM_KEYS = ("partner_clicks", "orders", "revenue_krw")
WEEKDAY_KR = ("월", "화", "수", "목", "금", "토", "일")

SETTING_KEY = "traffic.flyer_summary"    # 동기화 결과 사본(lab_settings · 관측용)
AB_SETTING_KEY = "flyer.ab_report"       # A/B 표 사본(lab_settings · 주간 보고용)
SNAPSHOT_SOURCE = "flyer_stats"
AXIS_METRICS = ("ctr", "revenue_per_1k_views")
FLYER_LIVE_MIN = 5                    # 2026-12-30 LV — 자기정비(10분) tick 이 이 간격 안이면 건너뛴다(재기동·중복 호출 스로틀)


# ---------------------------------------------------------------- 공통 도우미
def _as_kst(now=None) -> datetime:
    t = now or datetime.now(KST)
    if t.tzinfo is None:
        return t.replace(tzinfo=KST)
    return t.astimezone(KST)


def _iso(t) -> str:
    return _as_kst(t).isoformat(timespec="seconds")


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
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


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _parse_dt(value):
    """'2026-12-29T10:30:00+09:00' · '2026-12-29 10:30:00+00' · date → aware datetime(KST). 실패면 None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(KST) if value.tzinfo else value.replace(tzinfo=KST)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=KST)
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.fromisoformat(text[:10] + "T00:00:00+09:00")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _metrics_of(row_or_metrics) -> dict:
    """metrics jsonb(문자열일 수 있음) → dict."""
    value = row_or_metrics.get("metrics") if isinstance(row_or_metrics, dict) and "metrics" in row_or_metrics else row_or_metrics
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


def _metric_int(row, key):
    """metrics[key] → int. 없거나 null 이면 None(0 아님)."""
    m = _metrics_of(row)
    value = m.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sum_known(values):
    """알려진 값(not None)만 합한다 — 하나도 없으면 None."""
    known = [int(v) for v in values if v is not None]
    return sum(known) if known else None


def _upsert_stat(db, partner: str, flyer_id, stat_date: str, source: str, metrics: dict,
                 period_start=None, period_end=None) -> bool:
    """flyer_stats_daily upsert — unique nulls not distinct (partner, flyer_id, stat_date, source)."""
    fid = (lit(str(flyer_id)) + "::uuid") if flyer_id else "null"
    ps = (lit(str(period_start)) + "::date") if period_start else "null"
    pe = (lit(str(period_end)) + "::date") if period_end else "null"
    sql = ("insert into public.flyer_stats_daily (partner, flyer_id, stat_date, source, period_start, period_end, metrics, collected_at) "
           "values (" + lit(partner) + ", " + fid + ", " + lit(str(stat_date)) + "::date, " + lit(source) + ", "
           + ps + ", " + pe + ", " + lit(_dumps(metrics)) + "::jsonb, now()) "
           "on conflict (partner, flyer_id, stat_date, source) do update set "
           "period_start = excluded.period_start, period_end = excluded.period_end, "
           "metrics = excluded.metrics, collected_at = now() returning id::text as id")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def save_setting(db, key: str, value: dict) -> bool:
    """lab_settings 사본 upsert (관측용 — 실패해도 동기화 성공을 막지 않는다)."""
    sql = ("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
           + lit(key) + ", " + lit(_dumps(value)) + "::jsonb, now(), 'dashboard') "
           "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")
    db.q(sql)
    return True


# ================================================================ 1) Threads 인사이트 (D+1 · D+3 · D+7)
def _parse_insights(payload) -> dict:
    """Threads insights 응답 → {views: n, …}. 받은 키만 넣는다(못 받은 키는 넣지 않는다)."""
    out: dict = {}
    if not isinstance(payload, dict):
        return out
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name not in INSIGHT_METRICS:
            continue
        values = item.get("values") or []
        if not isinstance(values, list) or not values or not isinstance(values[0], dict):
            continue
        value = values[0].get("value")
        if value is None or isinstance(value, bool):
            continue
        try:
            out[name] = int(value)
        except (TypeError, ValueError):
            continue
    return out


def fetch_threads_insights(media_id, channel: str = ACCOUNT, timeout: int = 30) -> dict:
    """Threads 미디어 인사이트 1회 조회 — 반환 {ok, metrics, error}. 토큰·URL 은 오류 문자열에 남기지 않는다."""
    media_id = str(media_id or "").strip()
    if not media_id:
        return {"ok": False, "metrics": {}, "error": "no_media_id"}
    try:
        import mw_meta_api as MA
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "metrics": {}, "error": "import:" + type(error).__name__}
    token = MA.threads_token(channel)
    if not token:
        return {"ok": False, "metrics": {}, "error": "no_token"}
    res = MA._http("GET", f"{MA.THREADS_API}/{media_id}/insights",
                   params={"metric": ",".join(INSIGHT_METRICS), "access_token": token}, timeout=timeout)
    if not isinstance(res, dict) or not res.get("ok"):
        return {"ok": False, "metrics": {}, "error": str((res or {}).get("error") or "http_error")[:160]}
    body = res.get("json")
    if not isinstance(body, dict):
        return {"ok": False, "metrics": {}, "error": "bad_response"}
    if body.get("error"):
        return {"ok": False, "metrics": {}, "error": "api_error"}
    return {"ok": True, "metrics": _parse_insights(body), "error": ""}


def _posted_date(row: dict):
    dt = _parse_dt(row.get("posted_at"))
    return dt.date() if dt else None


def insight_due(row: dict, today: date) -> bool:
    """D+1 · D+3 · D+7 판정 — posted_at(KST) 날짜와 today 의 날짜 차이가 1·3·7 이면 True."""
    posted = _posted_date(row)
    if posted is None:
        return False
    return (today - posted).days in INSIGHT_DAYS


def _insight_collected(db) -> set:
    """이미 threads_insights 행이 있는 flyer_id — 맞춤(catch-up) 재시도 판단용."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select distinct flyer_id::text as flyer_id from public.flyer_stats_daily "
                     "where source = 'threads_insights' and flyer_id is not null) t")
    return {str(r.get("flyer_id") or "") for r in rows}


def _catch_up_due(row: dict, today: date, flyer_id: str, collected: set) -> bool:
    """D+1·D+3·D+7 을 놓쳤거나 그날 수집이 비었을 때(행 없음) CATCH_UP_MAX_DAYS 안에서 한 번 더 시도한다(미수집 방치 0)."""
    if flyer_id in collected:
        return False
    posted = _posted_date(row)
    if posted is None:
        return False
    return 2 <= (today - posted).days <= CATCH_UP_MAX_DAYS


def sync_threads_insights(db, now=None, fetch=None) -> list:
    """게시된 전단지 중 D+1·D+3·D+7 인 건 → 인사이트 조회 → flyer_stats_daily(threads_insights) upsert.
    fetch(media_id) -> {ok, metrics, error}. 받은 키가 없거나 실패면 행을 쓰지 않는다(미수집)."""
    now = _as_kst(now)
    today = now.date()
    fetch = fetch or fetch_threads_insights
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select id::text as id, partner, coalesce(hub_slug,'') as hub_slug, "
                     "coalesce(posted_media_id,'') as posted_media_id, posted_at::text as posted_at "
                     "from public.flyer_items where coalesce(posted_media_id,'') <> '' and posted_at is not null "
                     "and status in ('posted','partial','expired') order by posted_at desc limit 200) t")
    collected = _insight_collected(db)
    out: list = []
    for row in rows:
        partner = str(row.get("partner") or "")
        fid = str(row.get("id") or "")
        media_id = str(row.get("posted_media_id") or "")
        if partner not in PARTNERS or not fid:
            continue
        if not insight_due(row, today) and not _catch_up_due(row, today, fid, collected):
            continue
        try:
            res = fetch(media_id) or {}
        except Exception as error:  # noqa: BLE001 — 한 건 실패가 나머지를 막지 않는다
            res = {"ok": False, "metrics": {}, "error": f"{type(error).__name__}"}
        metrics = res.get("metrics") if isinstance(res.get("metrics"), dict) else {}
        metrics = {k: int(v) for k, v in metrics.items() if k in INSIGHT_METRICS and v is not None}
        if not res.get("ok") or not metrics:
            out.append({"flyer_id": fid, "slug": row.get("hub_slug") or "", "media_id": media_id,
                        "ok": False, "metrics": {}, "error": str(res.get("error") or "empty_metrics")[:120],
                        "stat_date": today.isoformat()})
            continue
        ok = _upsert_stat(db, partner, fid, today.isoformat(), SOURCE_THREADS, metrics)
        out.append({"flyer_id": fid, "slug": row.get("hub_slug") or "", "media_id": media_id,
                    "ok": bool(ok), "metrics": metrics, "error": "" if ok else "upsert_failed",
                    "stat_date": today.isoformat()})
    return out


# ================================================================ 2) 허브 비콘 하루 델타 (어제 · 오늘 KST)
def sync_hub_events(db, now=None) -> list:
    """flyer_events 의 하루(KST 00:00~24:00) 델타 → flyer_stats_daily(source='hub_events') upsert.
    · 어제(마감 확정) + 오늘(진행 — 동기화할 때마다 최신 델타로 덮는다).
    · 오늘은 활성 허브 카드(hub_active)에 이벤트가 없으면 0/0 도 실제 0(비콘이 살아 있으니 참).
    · 어제는 이벤트가 있던 전단지만 기록한다. 델타 합 = 기간 합산."""
    now = _as_kst(now)
    today = now.date()
    days = [today - timedelta(days=HUB_BACKFILL_DAYS), today] if HUB_BACKFILL_DAYS else [today]
    out: list = []
    for day in days:
        d = day.isoformat()
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select f.id::text as flyer_id, f.partner, "
                         "count(*) filter (where e.event_kind = 'hub_view')::int as hub_views, "
                         "count(*) filter (where e.event_kind = 'hub_click')::int as hub_clicks "
                         "from public.flyer_events e join public.flyer_items f on f.id = e.flyer_id "
                         "where (e.created_at at time zone 'Asia/Seoul')::date = " + lit(d) + "::date "
                         "group by f.id, f.partner order by f.partner, f.id) t")
        seen = set()
        for row in rows:
            fid = str(row.get("flyer_id") or "")
            partner = str(row.get("partner") or "")
            if not fid or partner not in PARTNERS:
                continue
            seen.add(fid)
            metrics = {"hub_views": int(row.get("hub_views") or 0), "hub_clicks": int(row.get("hub_clicks") or 0)}
            ok = _upsert_stat(db, partner, fid, d, SOURCE_HUB, metrics)
            out.append({"flyer_id": fid, "partner": partner, "stat_date": d, "ok": bool(ok), "metrics": metrics})
        if day == today:
            zeros = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                              "select id::text as flyer_id, partner from public.flyer_items where hub_active = true) t")
            for row in zeros:
                fid = str(row.get("flyer_id") or "")
                partner = str(row.get("partner") or "")
                if not fid or fid in seen or partner not in PARTNERS:
                    continue
                metrics = {"hub_views": 0, "hub_clicks": 0}
                ok = _upsert_stat(db, partner, fid, d, SOURCE_HUB, metrics)
                out.append({"flyer_id": fid, "partner": partner, "stat_date": d, "ok": bool(ok), "metrics": metrics})
    return out


# ================================================================ 3) 수동 콘솔 입력 (제휴사 화면 숫자 그대로)
def save_manual_console(db, entry: dict) -> dict:
    """제휴사 콘솔 화면 숫자 그대로를 manual_console 행으로 저장 (flyer_id NULL = 제휴사 단위 기본).

    entry = {partner(필수), partner_clicks?, orders?, revenue_krw?, cumulative?, period_start?, period_end?,
             stat_date?, flyer_id?, note?}
      · 빠진 지표는 키를 넣지 않는다 — 0 으로 적지 않는다(모름 = 키 없음).
      · cumulative=true(기본값: period_start·period_end 가 둘 다 있으면 true) 면 period_start·period_end 필수.
      · stat_date 기본 = 오늘(KST). flyer_id 를 주면 그 전단지에 귀속(링크별 통계가 있을 때만).
    반환 {ok, reason?, …}"""
    entry = entry if isinstance(entry, dict) else {}
    partner = str(entry.get("partner") or "").strip()
    if partner not in PARTNERS:
        return {"ok": False, "reason": "partner_unknown:" + (partner or "empty")}
    today = _as_kst(None).date()
    stat_date = str(entry.get("stat_date") or "").strip() or today.isoformat()
    try:
        date.fromisoformat(stat_date)
    except ValueError:
        return {"ok": False, "reason": "bad_stat_date"}

    metrics: dict = {}
    for key in MANUAL_NUM_KEYS:
        value = entry.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue                                   # 모름 — 키 없음(0 아님)
        if isinstance(value, bool):
            return {"ok": False, "reason": "bad_" + key}
        if isinstance(value, int):
            num = value
        elif isinstance(value, float) and value.is_integer():
            num = int(value)
        else:
            text = str(value).replace(",", "").strip()
            if not text.lstrip("-").isdigit():
                return {"ok": False, "reason": "bad_" + key}
            num = int(text)
        if num < 0:
            return {"ok": False, "reason": "bad_" + key}
        metrics[key] = num
    if not metrics:
        return {"ok": False, "reason": "no_metrics"}

    period_start = str(entry.get("period_start") or "").strip() or None
    period_end = str(entry.get("period_end") or "").strip() or None
    cumulative = entry.get("cumulative")
    if cumulative is None:
        cumulative = bool(period_start and period_end)
    if not isinstance(cumulative, bool):
        return {"ok": False, "reason": "bad_cumulative"}
    for key, value in (("period_start", period_start), ("period_end", period_end)):
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError:
                return {"ok": False, "reason": "bad_" + key}
    if cumulative and (not period_start or not period_end):
        return {"ok": False, "reason": "period_required"}
    if period_start and period_end and period_start > period_end:
        return {"ok": False, "reason": "period_order"}

    flyer_id = str(entry.get("flyer_id") or "").strip() or None
    if flyer_id:
        rows = _one(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                        "select id::text as id from public.flyer_items where id = " + lit(flyer_id) + "::uuid limit 1) t")
        if not rows:
            return {"ok": False, "reason": "flyer_not_found"}

    metrics["cumulative"] = cumulative
    metrics["note"] = str(entry.get("note") or "").strip()[:200]
    ok = _upsert_stat(db, partner, flyer_id, stat_date, SOURCE_MANUAL, metrics,
                      period_start=period_start, period_end=period_end)
    if not ok:
        return {"ok": False, "reason": "upsert_failed"}
    return {"ok": True, "partner": partner, "stat_date": stat_date, "flyer_id": flyer_id,
            "period_start": period_start, "period_end": period_end, "metrics": metrics}


# ================================================================ 4) 관제실 스냅샷 (payload.partners.flyer)
def _is_cumulative(row: dict) -> bool:
    m = _metrics_of(row)
    value = m.get("cumulative")
    return value is True or str(value).lower() == "true"


def _manual_value(rows: list, key: str):
    """manual_console 행 목록에서 지표 하나 — 누적(cumulative)은 가장 최신 1행, 비누적은 합. 값이 없으면 None."""
    if not rows:
        return None
    cum = [r for r in rows if _is_cumulative(r)]
    non = [r for r in rows if not _is_cumulative(r)]
    total = 0
    seen = False
    if cum:
        cum.sort(key=lambda r: (str(r.get("stat_date") or ""), str(r.get("period_end") or ""),
                                str(r.get("collected_at") or "")))
        value = _metric_int(cum[-1], key)
        if value is not None:
            total += value
            seen = True
    for r in non:
        value = _metric_int(r, key)
        if value is not None:
            total += value
            seen = True
    return total if seen else None


def _manual_totals(manual_rows: list, partner: str) -> dict:
    """제휴사 단위 manual_console 합계 — 제휴사 단위 행(flyer_id NULL) + (있으면) 건별 행 합(설계 §3-4)."""
    rows = [r for r in manual_rows if str(r.get("partner") or "") == partner]
    level = [r for r in rows if not str(r.get("flyer_id") or "").strip()]
    per_flyer: dict = {}
    for r in rows:
        fid = str(r.get("flyer_id") or "").strip()
        if fid:
            per_flyer.setdefault(fid, []).append(r)
    out: dict = {}
    for key in ("partner_clicks", "orders", "revenue_krw"):
        base = _manual_value(level, key)
        extra = None
        for _fid, rs in per_flyer.items():
            value = _manual_value(rs, key)
            if value is None:
                continue
            extra = (extra or 0) + value
        if base is None and extra is None:
            out[key] = None
        else:
            out[key] = int(base or 0) + int(extra or 0)
    return out


def _post_totals(db, now) -> dict:
    """제휴사별 게시 수·최근 7일·오늘 게시 수 (posted_url 이 있는 행만 — 실제 게시물)."""
    since = (now - timedelta(days=7)).isoformat(timespec="seconds")
    today = now.date().isoformat()
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select partner, count(*) filter (where coalesce(posted_url,'') <> '')::int as posts, "
                     "count(*) filter (where coalesce(posted_url,'') <> '' and posted_at is not null "
                     "and posted_at >= " + lit(since) + "::timestamptz)::int as posted_7d, "
                     "count(*) filter (where coalesce(posted_url,'') <> '' and posted_at is not null "
                     "and (posted_at at time zone 'Asia/Seoul')::date = " + lit(today) + "::date)::int as posted_today "
                     "from public.flyer_items group by partner) t")
    out = {p: {"posts": 0, "posted_7d": 0, "posted_today": 0} for p in PARTNERS}
    for row in rows:
        partner = str(row.get("partner") or "")
        if partner in out:
            out[partner] = {"posts": int(row.get("posts") or 0), "posted_7d": int(row.get("posted_7d") or 0),
                            "posted_today": int(row.get("posted_today") or 0)}
    return out


def _latest_insights(db) -> list:
    """전단지별 최신 threads_insights 행(lifetime 누적 — stat_date 최신 · 같으면 collected_at 최신)."""
    return _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select distinct on (flyer_id) flyer_id::text as flyer_id, partner, stat_date::text as stat_date, metrics "
                     "from public.flyer_stats_daily where source = 'threads_insights' and flyer_id is not null "
                     "order by flyer_id, stat_date desc, collected_at desc) t")


def _hub_totals(db) -> list:
    """전단지별 hub_events 델타 합(기간 합산 = 일별 합) + 행 수(days)."""
    return _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select flyer_id::text as flyer_id, partner, "
                     "coalesce(sum((metrics->>'hub_views')::int), 0)::int as hub_views, "
                     "coalesce(sum((metrics->>'hub_clicks')::int), 0)::int as hub_clicks, "
                     "count(*)::int as days "
                     "from public.flyer_stats_daily where source = 'hub_events' group by flyer_id, partner) t")


def _manual_rows(db) -> list:
    return _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select flyer_id::text as flyer_id, partner, stat_date::text as stat_date, "
                     "period_start::text as period_start, period_end::text as period_end, "
                     "metrics, collected_at::text as collected_at "
                     "from public.flyer_stats_daily where source = 'manual_console' order by stat_date, collected_at) t")


def build_snapshot(db, now=None, repo_root=None, legacy=None) -> dict:
    """관제실 `payload.partners.flyer` — 못 받은 값은 None(null · 0 아님).
    2026-12-30 FL — 최근 전단지 목록(recent) + 수동 등록 여행 전단지(레거시) 게시 수 합산(중복 0)."""
    now = _as_kst(now)
    posts = _post_totals(db, now)
    insights = _latest_insights(db)
    hub = _hub_totals(db)
    manual = _manual_rows(db)
    legacy_p: dict = {}
    legacy_items: list = []
    try:
        from mw_flyer_recent import legacy_counts, legacy_manual_flyers
        if legacy is None:
            legacy = legacy_manual_flyers(db, now, repo_root=repo_root)
        legacy_items = list(legacy or [])
        legacy_p = legacy_counts(legacy_items, now)
    except Exception as error:  # noqa: BLE001 — 최근 목록 실패가 스냅샷 전체를 막지 않는다
        log("WARN", f"전단지 최근 목록 건너뜀 — 수동 게시 전단지 빼고 계속: {str(error)[:160]}")
        legacy_items, legacy_p = [], {}

    views_p: dict = {}
    for row in insights:
        partner = str(row.get("partner") or "")
        views = _metric_int(row, "views")
        if partner in PARTNERS and views is not None:
            views_p[partner] = int(views_p.get(partner) or 0) + views

    hub_clicks_p: dict = {}
    for row in hub:
        partner = str(row.get("partner") or "")
        if partner in PARTNERS:
            hub_clicks_p[partner] = int(hub_clicks_p.get(partner) or 0) + int(row.get("hub_clicks") or 0)

    manual_p = {p: _manual_totals(manual, p) for p in PARTNERS}

    by_partner: dict = {}
    total_posts = 0
    total_7d = 0
    total_today = 0
    for partner in PARTNERS:
        auto = posts.get(partner) or {}
        leg = legacy_p.get(partner) or {}
        n_posts = int(auto.get("posts") or 0) + int(leg.get("posts") or 0)
        n_7d = int(auto.get("posted_7d") or 0) + int(leg.get("posted_7d") or 0)
        n_today = int(auto.get("posted_today") or 0) + int(leg.get("posted_today") or 0)
        total_posts += n_posts
        total_7d += n_7d
        total_today += n_today
        m = manual_p.get(partner) or {}
        has_any = (n_posts > 0 or partner in views_p or partner in hub_clicks_p
                   or m.get("partner_clicks") is not None or m.get("revenue_krw") is not None
                   or m.get("orders") is not None)
        if not has_any:
            continue
        by_partner[partner] = {
            "posts": n_posts,
            "views": views_p.get(partner),
            "clicks": m.get("partner_clicks"),
            "hub_clicks": hub_clicks_p.get(partner),
            "orders": m.get("orders"),
            "revenue_krw": m.get("revenue_krw"),
        }

    recent: list = []
    try:
        from mw_flyer_recent import recent_flyers
        recent = recent_flyers(db, now, repo_root=repo_root, legacy=legacy_items)
    except Exception as error:  # noqa: BLE001 — 목록 실패해도 숫자 요약은 그대로 기록
        log("WARN", f"전단지 최근 목록 건너뜀 — 숫자 요약만 유지: {str(error)[:160]}")
        recent = []

    return {
        "posts": total_posts,
        "posted_7d": total_7d,
        "posted_today": total_today,
        "views": _sum_known(views_p.get(p) for p in PARTNERS),
        "hub_clicks": _sum_known(hub_clicks_p.get(p) for p in PARTNERS),
        "partner_clicks": _sum_known(manual_p[p].get("partner_clicks") for p in PARTNERS),
        "est_revenue_krw": _sum_known(manual_p[p].get("revenue_krw") for p in PARTNERS),
        "by_partner": by_partner,
        "recent": recent,
        "updated_at": now.isoformat(timespec="seconds"),
        "source": SNAPSHOT_SOURCE,
    }


def snapshot_has_data(flyer: dict) -> bool:
    """관제실 1칸을 보여 줄지 — 게시 0 + 모든 수치 모름 + 최근 목록 0이면 숨김."""
    if not isinstance(flyer, dict):
        return False
    if int(flyer.get("posts") or 0) > 0:
        return True
    if isinstance(flyer.get("recent"), list) and flyer.get("recent"):
        return True
    return any(flyer.get(key) is not None for key in ("views", "hub_clicks", "partner_clicks", "est_revenue_krw"))


def brief_line(flyer: dict) -> str:
    """09:00 브리핑 1줄 — `전단지 N건 · 조회 … · 클릭 … · 수익 …` (모르는 값은 '미확인'). 데이터 없으면 ''."""
    if not snapshot_has_data(flyer):
        return ""

    def fmt(value):
        return "미확인" if value is None else f"{int(value):,}"

    clicks = flyer.get("partner_clicks") if flyer.get("partner_clicks") is not None else flyer.get("hub_clicks")
    revenue = flyer.get("est_revenue_krw")
    return (f"전단지 {int(flyer.get('posts') or 0)}건 · 조회 {fmt(flyer.get('views'))} · 클릭 {fmt(clicks)} · "
            f"수익 {'미확인' if revenue is None else f'{int(revenue):,}원'}")


def _latest_snapshot_id(db) -> str:
    rows = db.q("select id::text as id from public.traffic_snapshots order by created_at desc limit 1")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


def write_snapshot_payload(db, flyer: dict, now=None) -> dict:
    """최신 traffic_snapshots.payload.partners.flyer 교체 + 되읽어 확인(다르면 성공으로 찍지 않는다)."""
    snap_id = _latest_snapshot_id(db)
    if not snap_id:
        return {"ok": False, "reason": "no_snapshot", "kept_previous": True}
    body = _dumps(flyer)
    db.q("update public.traffic_snapshots set payload = jsonb_set("
         "jsonb_set(coalesce(payload, '{}'::jsonb), '{partners}', "
         "case when jsonb_typeof(payload->'partners') = 'object' then payload->'partners' else '{}'::jsonb end, true), "
         "'{partners,flyer}', " + lit(body) + "::jsonb, true) where id = " + lit(snap_id) + "::uuid")
    try:
        back = db.q("select payload->'partners'->'flyer'->>'updated_at' as updated_at "
                    "from public.traffic_snapshots where id = " + lit(snap_id) + "::uuid")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"전단지 성과 — 스냅샷 반영 확인 조회 실패: {str(error)[:120]}")
        back = None
    written = ""
    if isinstance(back, list) and back and isinstance(back[0], dict):
        written = str(back[0].get("updated_at") or "")
    if written != str(flyer.get("updated_at") or ""):
        log("WARN", "전단지 성과 — 스냅샷 반영 확인 실패(updated_at 불일치) — 성공으로 기록하지 않음")
        return {"ok": False, "reason": "update_not_verified", "kept_previous": False}
    return {"ok": True, "snapshot_id": snap_id}


# ================================================================ 5) A/B 집계 (제휴사 축 · 게시 순서 교대)
def ab_report(db, now=None) -> dict:
    """제휴사 A/B 표 — CTR(제휴사 클릭 ÷ 조회) · 수익/1,000조회 · 표본 3건 미만 '경향' · 7일 미만 '집계 중' 제외."""
    now = _as_kst(now)
    cutoff = now - timedelta(days=SETTLE_DAYS)
    flyers = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                       "select id::text as id, partner, status, coalesce(hub_slug,'') as hub_slug, "
                       "posted_at::text as posted_at, created_at::text as created_at "
                       "from public.flyer_items where coalesce(posted_url,'') <> '' "
                       "order by coalesce(posted_at, created_at), created_at) t")
    sequence = [str(r.get("partner") or "") for r in flyers if str(r.get("partner") or "") in PARTNERS]
    expected = [("coupang_travel" if i % 2 == 0 else "adpick") for i in range(len(sequence))]
    alternating = bool(sequence) and sequence == expected

    insights = {str(r.get("flyer_id") or ""): _metric_int(r, "views") for r in _latest_insights(db)}
    hub = {str(r.get("flyer_id") or ""): (int(r.get("hub_clicks") or 0), int(r.get("days") or 0)) for r in _hub_totals(db)}
    manual = _manual_rows(db)
    manual_p = {p: _manual_totals(manual, p) for p in PARTNERS}

    partners_out: dict = {}
    for partner in PARTNERS:
        rows = [r for r in flyers if str(r.get("partner") or "") == partner]
        if not rows:
            continue
        settled = []
        weekday_dist = {d: 0 for d in WEEKDAY_KR}
        for r in rows:
            when = _parse_dt(r.get("posted_at")) or _parse_dt(r.get("created_at"))
            if when:
                weekday_dist[WEEKDAY_KR[when.weekday()]] += 1
            if when and when <= cutoff:
                settled.append(r)
        settled_ids = [str(r.get("id") or "") for r in settled]
        views = _sum_known(insights.get(fid) for fid in settled_ids)
        hub_known = [hub.get(fid) for fid in settled_ids if fid in hub]
        hub_clicks = sum(int(h[0]) for h in hub_known) if hub_known else None
        clicks = manual_p[partner].get("partner_clicks")
        revenue = manual_p[partner].get("revenue_krw")
        ctr = round(clicks / views, 4) if (clicks is not None and views) else None
        rpv = round(revenue / views * 1000.0, 2) if (revenue is not None and views) else None
        sample = len(settled)
        sample_ok = sample >= MIN_SAMPLE
        partners_out[partner] = {
            "label": PARTNER_LABELS.get(partner, partner),
            "posts": len(rows),
            "settled": sample,
            "accumulating": len(rows) - sample,
            "views": views,
            "hub_clicks": hub_clicks,
            "partner_clicks": clicks,
            "orders": manual_p[partner].get("orders"),
            "revenue_krw": revenue,
            "ctr": ctr,
            "revenue_per_1k_views": rpv,
            "sample_ok": sample_ok,
            "verdict_note": "관찰" if sample_ok else f"경향(표본 {sample}건 · {MIN_SAMPLE}건 미만)",
            "weekday_dist": weekday_dist,
        }

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "axis": "partner",
        "metrics": list(AXIS_METRICS),
        "min_sample": MIN_SAMPLE,
        "settle_days": SETTLE_DAYS,
        "sequence": sequence,
        "alternating": alternating,
        "partners": partners_out,
        "note": "표본 3건 미만은 경향으로만 · 7일 미만 게시물은 집계 중 제외 · 제휴사 단위 귀속(건별 가정 없음)",
    }


def save_ab_report(db, report: dict) -> bool:
    """A/B 표 사본 → lab_settings['flyer.ab_report'] (주간 보고용)."""
    return save_setting(db, AB_SETTING_KEY, report)


# ================================================================ 오케스트레이션 — handle_dashboard 1줄 호출
def sync_flyer(db, now=None, fetch=None, repo_root=None) -> dict:
    """전단지 성과 동기화 1회 — 인사이트(D+1/3/7) → 허브 델타(어제·오늘) → 스냅샷 partners.flyer → A/B 사본.
    각 단계는 따로 예외를 삼킨다(관제실 대시보드는 계속 돈다). 실패한 단계는 warnings 에 남긴다.
    2026-12-30 FL — repo_root(기본 저장소 루트)의 hub-partners.json 에서 수동 등록 전단지도 최근 목록에 넣는다."""
    now = _as_kst(now)
    out: dict = {"ok": True, "threads": [], "hub_events": [], "snapshot": {}, "snapshot_write": {},
                 "ab": {}, "warnings": []}
    try:
        out["threads"] = sync_threads_insights(db, now, fetch=fetch)
    except Exception as error:  # noqa: BLE001
        out["ok"] = False
        out["warnings"].append("threads:" + type(error).__name__ + ":" + str(error)[:120])
    try:
        out["hub_events"] = sync_hub_events(db, now)
    except Exception as error:  # noqa: BLE001
        out["ok"] = False
        out["warnings"].append("hub_events:" + type(error).__name__ + ":" + str(error)[:120])
    try:
        payload = build_snapshot(db, now, repo_root=repo_root)
        out["snapshot"] = payload
        write = write_snapshot_payload(db, payload, now)
        out["snapshot_write"] = write
        if not write.get("ok"):
            out["ok"] = False
            out["warnings"].append("snapshot:" + str(write.get("reason") or "write_failed"))
        try:
            save_setting(db, SETTING_KEY, payload)
        except Exception as error:  # noqa: BLE001 — 사본 기록 실패는 동기화 성공을 막지 않는다
            out["warnings"].append("setting:" + type(error).__name__)
    except Exception as error:  # noqa: BLE001
        out["ok"] = False
        out["warnings"].append("snapshot:" + type(error).__name__ + ":" + str(error)[:120])
    try:
        ab = ab_report(db, now)
        save_ab_report(db, ab)
        out["ab"] = {"generated_at": ab.get("generated_at"), "sequence": ab.get("sequence"),
                     "alternating": ab.get("alternating"),
                     "sample": {p: v.get("settled") for p, v in (ab.get("partners") or {}).items()}}
    except Exception as error:  # noqa: BLE001
        out["ok"] = False
        out["warnings"].append("ab:" + type(error).__name__ + ":" + str(error)[:120])
    return out


# ================================================================ 6) 자기정비 tick — 전단지 라이브 갱신 (2026-12-30 LV)
def tick_flyer_live(db, now=None, min_gap_min: float = FLYER_LIVE_MIN, force: bool = False) -> dict:
    """자기정비(10분 주기)에서 부르는 전단지 성과 동기화 tick — 관제실 🧾 전단지 탭이 새로고침 없이 갱신된다.
    최신 스냅샷 payload.partners.flyer.updated_at 이 min_gap_min 분 안이면 건너뛴다(재기동·중복 호출 스로틀).
    force=True 면 간격을 무시하고 지금 동기화한다. 실패해도 예외를 밖으로 던지지 않는다(자기정비 본체 보호)."""
    now = _as_kst(now)
    if not force:
        try:
            rows = db.q("select payload->'partners'->'flyer'->>'updated_at' as updated_at "
                        "from public.traffic_snapshots order by captured_at desc limit 1")
        except Exception:  # noqa: BLE001 — 마지막 동기화 시각을 못 읽으면 이번엔 그대로 동기화한다
            rows = None
        last = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
        when = _parse_dt((last or {}).get("updated_at"))
        if when is not None and (now - when).total_seconds() < float(min_gap_min) * 60.0:
            return {"ok": True, "skipped": True, "reason": "fresh", "updated_at": _iso(when)}
    try:
        out = sync_flyer(db, now)
    except Exception as error:  # noqa: BLE001 — 전단지 갱신 실패가 자기정비를 막지 않는다
        log("WARN", f"전단지 라이브 동기화 실패: {str(error)[:160]}")
        return {"ok": False, "skipped": False, "reason": type(error).__name__, "warnings": [str(error)[:160]]}
    return {"ok": bool(out.get("ok")), "skipped": False,
            "updated_at": (out.get("snapshot") or {}).get("updated_at") or "",
            "warnings": out.get("warnings") or []}


# ---------------------------------------------------------------- CLI
def _make_db():
    import os
    from mw_core import DB, DEFAULT_REF, load_env

    load_env()
    token = str(os.environ.get("SUPABASE_PAT", "") or "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    ref = str(os.environ.get("LAB_REF", DEFAULT_REF) or DEFAULT_REF).strip()
    return DB(ref, token)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else ""
    if cmd == "sync":
        out = sync_flyer(_make_db())
        print(json.dumps({"ok": out.get("ok"), "snapshot": out.get("snapshot"), "warnings": out.get("warnings")},
                         ensure_ascii=False, indent=1))
        return 0 if out.get("ok") else 1
    if cmd == "ab":
        print(json.dumps(ab_report(_make_db()), ensure_ascii=False, indent=1))
        return 0
    if cmd == "manual":
        raw = args[1] if len(args) > 1 else ""
        if not raw:
            print("사용법: python mw_flyer_stats.py manual <entry.json 또는 '{...}'>")
            return 2
        try:
            if raw.strip().startswith("{"):
                entry = json.loads(raw)
            else:
                with open(raw, "r", encoding="utf-8-sig") as handle:
                    entry = json.load(handle)
        except (OSError, ValueError) as error:
            print(json.dumps({"ok": False, "reason": "bad_json", "detail": str(error)[:160]}, ensure_ascii=False))
            return 1
        out = save_manual_console(_make_db(), entry)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0 if out.get("ok") else 1
    print("사용법: python mw_flyer_stats.py sync | ab | manual <entry>")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
