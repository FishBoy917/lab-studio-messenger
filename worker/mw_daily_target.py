# -*- coding: utf-8 -*-
"""mw_daily_target.py — 채널 일일 목표 편수(2편/일) · 오늘 생성 편수 · 미달 계산 (2026-12-26 정상 운영).

대표님 지시(2026-12-26 10:55·10:59·11:01·11:03 KST) — 정상 운영 주간 시간표 전환:
  · 하루 목표 = 채널당 2편 (하루 업로드 상한 AUTO_CHANNEL_DAILY_MAX 2편과 같은 수)
    ※ 이 2편 목표를 6채널에 균일 적용하는 것은 루다 설계 제안(대표님 승인 요청 · 의뢰서 §1-5).
       대표님 확정은 뉴스 이슈+미달 보충 · 쇼핑 01:00~05:00 순차 · 눈깜빡 오전/오후 2편 · 업로드 간격이다.
  · 뉴스 3채널(등대지기 lighthouse · 벡터 라이더 랩 vector · 오늘의 한 장 gakkeum) ·
    눈깜빡(오전 1 + 오후 1 = 2편) · 쇼핑 2채널(쉼표의자리 comma · 쉼표 직구템 commafinds) 모두 2편/일
  · '오늘 생성 편수' = ⑴ mp4_reviews(run_date=오늘 · status pending/approved · upload_status ≠ skipped)
        + ⑵ 진행 중(in-flight) — 오늘 뮤즈 뉴스 인계([MUSE_NEWS] pending/in_progress) ·
          오늘 만들어진 뉴스 인계·직렬 큐·미달 보충 슬롯 중 아직 리뷰가 없는 것(미시작·running·retry)
  · 미달(shortfall) = max(0, 목표 − (생성 + 진행 중)) — 진행 중을 세어 과다 보충을 막는다.
  · reached() 는 mp4_reviews 생성분만 센다 — 실행 중인 슬롯 스스로를 '진행 중'으로 세지 않기 위함(가드용).

쓰는 곳
  · worker/mw_shop_queue.py — 쇼핑 2채널 01:00~05:00 직렬 큐 (shop_shortfall · SHOP_CHANNELS — 2026-12-29 SD 당일 publishAt 상한 차감)
  · worker/mw_routine_handlers.py — handle_news 일일 목표 가드 · handle_news_backfill (18:30 미달 보충)
  · worker/mw_a1_producer.py — run_production detail.daily_target_guard (제작 직전 목표 도달 확인)
"""
from __future__ import annotations

import json

from mw_core import lit, log

DAILY_TARGET_DEFAULT = 2
DAILY_TARGETS = {"lighthouse": 2, "vector": 2, "gakkeum": 2, "nyunkkambbak": 2, "comma": 2, "commafinds": 2}
NEWS_CHANNELS = ("lighthouse", "vector", "gakkeum")
NONSHOP_CHANNELS = ("lighthouse", "vector", "gakkeum", "nyunkkambbak")
SHOP_CHANNELS = ("comma", "commafinds")
CHANNEL_NAMES = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩", "gakkeum": "오늘의 한 장",
                 "nyunkkambbak": "눈깜빡", "comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
# 오늘 만들어진 1회성 슬롯 중 '아직 리뷰가 없는 것'을 진행 중으로 세는 접두어
INFLIGHT_SLOT_PREFIXES = ("muse-news-", "shopq-", "newsbf-", "blinkbf-")


def target_for(channel: str) -> int:
    """채널 일일 목표 편수 — 기본 2편(업로드 상한 2편과 같은 수)."""
    return int(DAILY_TARGETS.get(str(channel or "").strip(), DAILY_TARGET_DEFAULT))


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        if isinstance(value, list):
            return value
        return data
    return []


def made_counts(db, run_date: str) -> dict:
    """오늘 생성된 편수(채널별) — mp4_reviews run_date=오늘 · pending/approved · upload_status≠skipped.
    폐기(discarded)·업로드 건너뜀(skipped)은 세지 않는다(실제로 만든 유효 편만)."""
    day = str(run_date or "")[:10]
    rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                     " select channel, count(*)::int as n from public.mp4_reviews"
                     " where run_date = " + lit(day) + "::date"
                     " and status in ('pending','approved')"
                     " and coalesce(upload_status,'') <> 'skipped'"
                     " group by channel) x")
    out: dict = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("channel"):
            out[str(r["channel"])] = int(r.get("n") or 0)
    return out


def carried_in_counts(db, run_date: str) -> dict:
    """2026-12-29 SD — 어제 이전 생성분 중 오늘(KST) publishAt 공개로 밀려 있는 편수(채널별).

    대표님 03:38 "리밋 제도가 없으니 3편이 대기하는 문제가 내부적으로 있는것 같네요":
    전날 밤 지연·수동 추가분이 오늘 공개 칸을 차지하면, 새벽 직렬 제작이 그만큼(또는 2편이면 전부) 줄여야
    '대기 3편' 도미노가 안 생긴다.
    기준: mp4_reviews.status in ('pending','approved') · upload_status not in ('failed','skipped')
          · meta.publish_at 의 KST 날짜 == run_date · run_date < 오늘(어제 이전 생성분만 — 오늘 만든 편은 made_counts 가 센다)
    """
    day = str(run_date or "")[:10]
    rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                     " select channel, count(*)::int as n from public.mp4_reviews"
                     " where channel in ('comma','commafinds')"
                     " and status in ('pending','approved')"
                     " and coalesce(upload_status,'') not in ('failed','skipped')"
                     " and coalesce(meta->>'publish_at','') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T'"
                     " and ((meta->>'publish_at')::timestamptz at time zone 'Asia/Seoul')::date = " + lit(day) + "::date"
                     " and run_date < " + lit(day) + "::date"
                     " group by channel) x")
    out: dict = {}
    for r in rows or []:
        if isinstance(r, dict) and r.get("channel"):
            out[str(r["channel"])] = int(r.get("n") or 0)
    return out


def shop_shortfall(db, run_date: str, channels=None, exclude_slot_key: str = "") -> dict:
    """2026-12-29 SD — 쇼핑 2채널 미달 편수(당일 publishAt 공개 상한 반영).

    오늘 공개 칸(정규 2개 = 채널 일일 목표 2편)을 이미 오늘 publishAt 으로 잡힌 전날 지연분
    (carried_in_counts)이 차지하면 그만큼 만들 편수에서 차감한다 → 2편이 이미 차 있으면 0(생성 스킵).
    채널을 주면 그 채널만(순서 유지) 돌려준다(기본 SHOP_CHANNELS)."""
    chans = tuple(channels) if channels else SHOP_CHANNELS
    st = daily_status(db, run_date, chans, exclude_slot_key)
    carried = carried_in_counts(db, run_date)
    out: dict = {}
    for ch in chans:
        base = int((st.get(ch) or {}).get("short") or 0)
        out[ch] = max(0, base - int(carried.get(ch) or 0))
    return out


def inflight_counts(db, run_date: str, exclude_slot_key: str = "") -> dict:
    """진행 중(아직 리뷰 없음) 편수 — 오늘 [MUSE_NEWS] 인계 대기 + 오늘 1회성 제작 슬롯(미시작·running·retry).
    exclude_slot_key: 지금 돌고 있는 슬롯 자신(예: newsbf-...-1)은 진행 중에서 빼기 — 자기 자신을 세어 보충이 막히지 않게."""
    day = str(run_date or "")[:10]
    excl = str(exclude_slot_key or "").strip()
    out: dict = {}

    def _add(ch, n=1):
        ch = str(ch or "").strip()
        if ch:
            out[ch] = out.get(ch, 0) + int(n or 0)

    # ⑴ [MUSE_NEWS] pending/in_progress (오늘 KST 생성분) — description JSON 의 channel
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                         " select description from public.tasks"
                         " where assignee = '모아' and status in ('pending','in_progress')"
                         " and description like '[MUSE_NEWS]%'"
                         " and (created_at at time zone 'Asia/Seoul')::date = " + lit(day) + "::date) x")
        for r in rows or []:
            desc = str((r or {}).get("description") or "")
            body = desc.split("\n", 1)[1] if "\n" in desc else ""
            try:
                ch = str((json.loads(body) or {}).get("channel") or "")
            except ValueError:
                ch = ""
            _add(ch, 1)
    except Exception as error:  # noqa: BLE001 — 집계 실패 시 0(기존 동작 유지 쪽으로)
        log("WARN", f"일일 목표 진행 중 집계(뉴스 인계) 실패: {str(error)[:120]}")

    # ⑵ 오늘 만들어진 1회성 제작 슬롯 중 리뷰가 아직 없는 것 — 종료(done·skipped·failed·missed)는 제외
    prefixes = " or ".join("p.slot_key like " + lit(pre + "%") for pre in INFLIGHT_SLOT_PREFIXES)
    excl_sql = (" and p.slot_key <> " + lit(excl)) if excl else ""
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                         " select p.slot_key, coalesce(p.detail,'{}'::jsonb) as detail,"
                         "   coalesce(r.status,'') as run_status"
                         " from public.schedule_plan p"
                         " left join public.schedule_runs r on r.slot_key = p.slot_key"
                         "   and r.run_date = " + lit(day) + "::date and r.attempt = 1"
                         " where p.once_date = " + lit(day) + "::date"
                         "   and (" + prefixes + ")" + excl_sql +
                         "   and coalesce(r.status,'') in ('', 'running', 'retry')"
                         "   and not exists (select 1 from public.mp4_reviews m where m.slot_key = p.slot_key)"
                         ") x")
        for r in rows or []:
            d = r.get("detail") if isinstance(r.get("detail"), dict) else {}
            ch = str(d.get("channel") or "")
            if not ch and isinstance(d.get("targets"), list) and d["targets"]:
                ch = str((d["targets"][0] or {}).get("channel") or "")
            _add(ch, 1)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"일일 목표 진행 중 집계(제작 슬롯) 실패: {str(error)[:120]}")
    return out


def daily_status(db, run_date: str, channels=None, exclude_slot_key: str = "") -> dict:
    """채널별 {made, inflight, total, target, short} — channels 를 주면 그 채널만(순서 유지).
    exclude_slot_key 를 주면 지금 실행 중인 그 슬롯(예: newsbf-...-1)은 진행 중에서 뺀다(자기 자신 제외)."""
    chans = list(channels if channels is not None else DAILY_TARGETS.keys())
    made = made_counts(db, run_date)
    infl = inflight_counts(db, run_date, exclude_slot_key)
    out: dict = {}
    for ch in chans:
        m = int(made.get(ch) or 0)
        f = int(infl.get(ch) or 0)
        t = target_for(ch)
        out[ch] = {"made": m, "inflight": f, "total": m + f, "target": t, "short": max(0, t - (m + f))}
    return out


def shortfall(db, run_date: str, channels=None, exclude_slot_key: str = "") -> dict:
    """채널별 남은 미달 편수 {channel: short} (0 포함)."""
    return {ch: int(v["short"]) for ch, v in daily_status(db, run_date, channels, exclude_slot_key).items()}


def shortfall_channels(db, run_date: str, channels=None, exclude_slot_key: str = "") -> list:
    """미달이 1편 이상 남은 채널 목록(순서 유지)."""
    st = daily_status(db, run_date, channels, exclude_slot_key)
    return [ch for ch in st if int(st[ch]["short"]) > 0]


def reached(db, channel: str, run_date: str) -> bool:
    """오늘 이미 목표(2편)를 채웠나 — mp4_reviews 생성분만(진행 중 제외 · 실행 중인 슬롯 자신은 세지 않는다)."""
    return int(made_counts(db, run_date).get(str(channel or "").strip(), 0)) >= target_for(channel)
