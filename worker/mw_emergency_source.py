# -*- coding: utf-8 -*-
"""mw_emergency_source.py — 긴급·추가 편성(detail.emergency) 슬롯 캐비넷 출고 배정 (2026-12-19 · 2026-12-24 DS 개편)

· schedule_plan 에 detail.emergency == true 슬롯이 등록되면(또는 memo·link 가 비어 있음이 감지되면)
  워커의 긴급 배정 루프(mw_routines._emergency_loop)가 start_min 을 기다리지 않고 즉시 감지한다.
· 2026-12-24 DS(대표님 — 소싱은 뮤즈 전담): 집 서버 자체 소싱(모아 페르소나 LLM 검색 그라운딩 · TOP5 풀 배정 ·
  모아 소싱 태스크 요청 · 기존 기록 재사용 탐색)을 제거했다. 남는 것은 쇼핑 2채널·CABINET_MODE 의
  노션 뮤즈 캐비넷 출고 배정(_assign_cabinet_product) 하나뿐이다.
· 결과는 schedule_plan.detail.memo·link 에 저장한다. 제작 실행(run_production) 시점에도 비어 있으면 한 번 더 채운다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from mw_core import KST, lit, log
from mw_channel_config import commerce_mode

SOURCE_RETRY_MIN = 10          # 캐비넷 출고 실패 후 같은 슬롯 재시도 간격(분)
SOURCE_POLL_SECONDS = 30       # 긴급 슬롯 감지 주기(초) — mw_routines._emergency_loop

_PENDING_SQL = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                " select slot_key, title, weekdays, start_min, end_min, detail from public.schedule_plan"
                " where enabled and coalesce(detail->>'emergency', 'false') = 'true'"
                " order by start_min nulls last) x")


# ---------------------------------------------------------------- 작은 도우미
def _q_rows(db, sql: str) -> list:
    """db.q 결과를 행 목록으로 — 보통 select 결과(list[dict]) 또는 json_agg 한 행({'rows': ...}) 모두 지원."""
    data = db.q(sql)
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "rows" in first and set(first.keys()) <= {"rows"}:
            value = first.get("rows")
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    value = []
            return value or []
        return data
    return []


def _detail(value) -> dict:
    """행(dict) 또는 detail(dict) 모두에서 detail dict 를 꺼낸다."""
    if not isinstance(value, dict):
        return {}
    if isinstance(value.get("detail"), dict):
        return value.get("detail") or {}
    return value


def has_pre_images(detail: dict) -> bool:
    d = detail or {}
    for key in ("pre_images", "images", "image", "source_images", "photos", "poster", "poster_url",
                "official_image", "official_image_url"):
        if d.get(key) not in (None, "", []):
            return True
    return False


def needs_source(value) -> bool:
    """긴급·추가 편성인데 소싱 근거가 비어 있는가 — memo·link 가 모두 비어 있고 pre_images 도 없을 때만."""
    d = _detail(value)
    if not d.get("emergency"):
        return False
    if str(d.get("memo") or "").strip() or str(d.get("link") or "").strip():
        return False
    return not has_pre_images(d)


def _recent_attempt(detail: dict, now: datetime) -> bool:
    raw = str((detail or {}).get("source_attempt_at") or "").strip()
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return (now - dt.astimezone(KST)) < timedelta(minutes=SOURCE_RETRY_MIN)


def _is_today(plan: dict, today: str, weekday: int) -> bool:
    d = plan.get("detail") or {}
    date = str(d.get("date") or "").strip()[:10]
    if date:
        return date == today
    wd = plan.get("weekdays")
    if isinstance(wd, str):
        try:
            wd = json.loads(wd)
        except ValueError:
            wd = []
    try:
        return weekday in [int(x) for x in (wd or [])]
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- 3) 저장·감지
def _save_source(db, slot_key: str, memo: str, link: str, model: str) -> None:
    now_iso = datetime.now(KST).isoformat(timespec="seconds")
    sql = ("update public.schedule_plan set detail = jsonb_set(jsonb_set(jsonb_set("
           "coalesce(detail, '{}'::jsonb), '{memo}', to_jsonb(" + lit(memo) + "::text)), "
           "'{link}', to_jsonb(" + lit(link) + "::text)), "
           "'{source_model}', to_jsonb(" + lit(str(model or "")[:80]) + "::text)) || "
           + lit(json.dumps({"sourced_at": now_iso, "source_attempt_at": "", "source_attempt_error": ""},
                            ensure_ascii=False)) + "::jsonb, updated_at = now() "
           "where slot_key = " + lit(slot_key))
    db.q(sql)


def _mark_attempt(db, slot_key: str, model: str, reason: str = "") -> None:
    ev = {"source_attempt_at": datetime.now(KST).isoformat(timespec="seconds"),
          "source_attempt_model": str(model or "")[:80], "source_attempt_error": str(reason or "")[:200]}
    db.q("update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || "
         + lit(json.dumps(ev, ensure_ascii=False)) + "::jsonb, updated_at = now() "
         "where slot_key = " + lit(slot_key))


_SHOP_CHANNELS = ("comma", "commafinds")


def _assign_cabinet_product(db, slot_key: str, plan: dict, ch: str, today: str) -> dict:
    """노션 뮤즈 캐비넷에서 상품 1건을 출고해 긴급 슬롯 detail 에 배정한다(CABINET_MODE=1 쇼핑 2채널 전용)."""
    try:
        from mw_cabinet import checkout
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "memo": "", "link": "", "model": "cabinet", "reason": "import:" + str(error)[:100],
                "failure_class": "deterministic"}
    exclude: list = []
    try:
        rows = db.q("select distinct coalesce(detail->>'cabinet_page_id','') as page_id "
                    "from public.schedule_plan "
                    "where slot_key <> " + lit(slot_key) + " and coalesce(detail->>'cabinet_page_id','') <> '' "
                    "and (once_date is null or once_date = " + lit(today) + "::date "
                    "or detail->>'date' = " + lit(today) + ")")
        if isinstance(rows, list):
            exclude = [str(r.get("page_id") or "").strip() for r in rows
                       if isinstance(r, dict) and str(r.get("page_id") or "").strip()]
    except Exception as error:  # noqa: BLE001
        log("WARN", f"캐비넷 같은 날 배정 상품 조회 실패 {slot_key}: {str(error)[:120]}")
    res = checkout(ch, today=today, exclude_page_ids=exclude) or {}
    if res.get("ok"):
        fields = res.get("fields") or {}
        patch = {
            "topic": fields.get("topic") or "",
            "memo": fields.get("memo") or "",
            "link": fields.get("link") or "",
            "images": fields.get("images") or [],
            "image_kind": fields.get("image_kind") or "product",
            "pre_images": fields.get("pre_images") or [],
            "product_info": fields.get("product_info") or {},
            "cost": fields.get("cost"),
            "price": fields.get("price"),
            "hook": fields.get("hook") or "",
            "valid_until": fields.get("valid_until") or "",
            "shipping_fee": fields.get("shipping_fee"),
            "delivery_days": fields.get("delivery_days") or "",
            "origin": fields.get("origin") or "",
            "cabinet_page_id": fields.get("cabinet_page_id") or "",
            "shorts_type": fields.get("shorts_type") or "sale",
            "sourcing_evidence": fields.get("sourcing_evidence") or "",
            "margin_rate": fields.get("margin_rate"),
            "commerce_mode": fields.get("commerce_mode") or commerce_mode(),   # 2026-12-24 CF: 출고 시점 기준 스냅샷
            "assign_source": "cabinet",
            "assigned_at": datetime.now(KST).isoformat(timespec="seconds"),
        }
        db.q("update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || "
             + lit(json.dumps(patch, ensure_ascii=False)) + "::jsonb, updated_at = now() where slot_key = "
             + lit(slot_key))
        _save_source(db, slot_key, patch["memo"], patch["link"], "cabinet")
        log("INFO", f"긴급 편성 캐비넷 상품 배정 {slot_key} ← {str(patch['topic'])[:40]} ({ch})")
        return {"ok": True, "memo": patch["memo"], "link": patch["link"], "model": "cabinet", "reason": "",
                "fields": patch}
    reason = str(res.get("reason") or "cabinet_empty")
    _mark_attempt(db, slot_key, "cabinet", reason)
    log("INFO", f"긴급 편성 캐비넷 출고 실패 {slot_key} ({ch}) — {reason}")
    return {"ok": False, "memo": "", "link": "", "model": "cabinet", "reason": reason,
            "failure_class": res.get("failure_class") or ("transient" if reason == "transient" else "deterministic")}


def ensure_sourced(db, plan: dict, today: str = "", now: datetime | None = None) -> dict:
    """긴급 슬롯 1건의 빈 detail.memo·link 를 채운다 — 쇼핑 2채널·CABINET_MODE 의 뮤즈 캐비넷 출고만(2026-12-24 DS).
    반환 {'ok': bool, 'memo': str, 'link': str, 'model': str, 'reason': str}"""
    now = now or datetime.now(KST)
    today = today or now.date().isoformat()
    if not needs_source(plan):
        d = _detail(plan)
        return {"ok": True, "memo": str(d.get("memo") or ""), "link": str(d.get("link") or ""),
                "model": "", "reason": "already"}
    
    d = _detail(plan)
    tr = d.get("moa_trigger") or {}
    slot_key = str(plan.get("slot_key") or "")
    if isinstance(tr, dict) and tr.get("state") in ("sent", "done"):
        log("INFO", f"긴급 편성 소싱 생략 — 모아 트리거 대기/완료 {slot_key}")
        return {"ok": False, "memo": "", "link": "", "model": "moa_trigger", "reason": "moa_triggered"}
    if not slot_key:
        return {"ok": False, "memo": "", "link": "", "model": "", "reason": "no slot_key"}
    # 2026-12-22: 쇼핑 2채널은 CABINET_MODE=1일 때 노션 캐비넷 출고를 단독으로 탄다
    from mw_cabinet import cabinet_mode
    ch = str(_detail(plan).get("channel") or "").strip()
    if ch in _SHOP_CHANNELS and cabinet_mode():
        return _assign_cabinet_product(db, slot_key, plan, ch, today)
    # 2026-12-24 DS(대표님 — 소싱은 뮤즈 전담): 집 서버 자체 소싱 제거 — LLM 1차 리서치·TOP5 풀 배정·모아 소싱 요청·기존 기록 재사용 탐색.
    #   캐비넷 출고(쇼핑 2채널·CABINET_MODE)만 남긴다. 나머지 채널의 빈 긴급 슬롯은 서버가 소싱하지 않는다(뮤즈 인계로만 채운다).
    _mark_attempt(db, slot_key, "", "self_sourcing_removed")   # 10분 간격 억제 마커(기존 실패 경로와 동일) — 쓰기는 이 1건뿐
    return {"ok": False, "memo": "", "link": "", "model": "", "reason": "self_sourcing_removed"}


def source_pending_emergency(db, plans: list | None = None, now: datetime | None = None, limit: int = 2) -> list:
    """오늘의 긴급 슬롯 중 memo·link 가 빈 것을 찾아 캐비넷 출고를 배정한다(2026-12-24 DS — 자체 소싱 제거)."""
    now = now or datetime.now(KST)
    today = now.date().isoformat()
    weekday = now.isoweekday()
    if plans is None:
        plans = _q_rows(db, _PENDING_SQL)
    done: list = []
    for plan in plans or []:
        if len(done) >= limit:
            break
        d = plan.get("detail") or {}
        if not d.get("emergency") or not _is_today(plan, today, weekday) or not needs_source(d):
            continue
        if _recent_attempt(d, now):
            continue
        res = ensure_sourced(db, plan, today, now)
        done.append({"slot_key": plan.get("slot_key"), **res})
    return done
