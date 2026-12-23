# -*- coding: utf-8 -*-
"""mw_emergency_source.py — 긴급·추가 편성(detail.emergency) 슬롯 자동 1차 소싱 (2026-12-19 대표님 지시)

· schedule_plan 에 detail.emergency == true 슬롯이 등록되면(또는 memo·link 가 비어 있음이 감지되면)
  워커의 긴급 소싱 루프(mw_routines._emergency_loop)가 start_min 을 기다리지 않고 즉시 감지한다.
· 먼저 기존 캐비넷(commerce_products · mp4_reviews · schedule_plan 소싱 기록 · 로컬 캐비넷 파일)에서
  같은 채널·주제의 자료를 찾아 쓰고, 없을 때만 모아(무료 Gemini 검색 그라운딩 → Gemini → Groq)가 새로 소싱한다.
· 결과는 schedule_plan.detail.memo·link 에 저장한다. 제작 실행(run_production) 시점에도 비어 있으면 한 번 더 채운다.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, lit, log
from mw_gemini import call_gemini_report, call_groq
from mw_channel_config import commerce_mode

SOURCE_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest")
SOURCE_RETRY_MIN = 10          # 소싱 실패 후 같은 슬롯 재시도 간격(분)
SOURCE_POLL_SECONDS = 30       # 긴급 슬롯 감지 주기(초) — mw_routines._emergency_loop
CABINET_MATCH_MIN = 0.5        # 주제 토큰 중 후보 제목에 겹치는 비율이 이 이상이면 같은 소재
CABINET_FILES = ("sourcing_cabinet.json", os.path.join("routines", "sourcing_cabinet.json"))

MOA_PERSONA = ("당신은 Lab Studio의 소싱 담당 '모아'입니다. 긴급 편성 영상의 제작회의 전 1차 소싱으로 "
               "주어진 주제의 최신 뉴스·공식 자료·현장 사례를 찾아 근거를 정리합니다. "
               "추측 금지, 확인된 사실만 쓰고 출처 URL을 붙입니다.")

_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")
STOP_WORDS = {"그리고", "그러나", "그래서", "있는", "있을", "있는지", "하는", "되는", "위한", "대한",
              "수밖에", "없는", "없어", "해요", "합니다", "영상", "쇼츠", "주제"}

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


def _tokens(text: str) -> set:
    return {w for w in _TOKEN_RE.findall(str(text or "").lower()) if len(w) >= 2 and w not in STOP_WORDS}


def match_score(topic: str, candidate: str) -> float:
    """주제 토큰 중 후보 제목에 겹치는 비율(0~1) — 같은 소재 판단용."""
    a, b = _tokens(topic), _tokens(candidate)
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a), 3)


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


# ---------------------------------------------------------------- 1) 캐비넷 먼저
def _local_cabinet_entries() -> list:
    base = os.environ.get("LAB_WORKSPACE_DIR") or r"D:\LabStudio\workspace"
    for rel in CABINET_FILES:
        path = rel if os.path.isabs(rel) else os.path.join(base, rel)
        try:
            if not os.path.exists(path):
                continue
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("items") or data.get("entries") or []
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
        except Exception:  # noqa: BLE001 - 캐비넷 파일 없음·형식 오류는 무시
            continue
    return []


def find_cabinet_source(db, plan: dict) -> dict:
    """기존 DB·로컬 캐비넷에서 같은 채널·주제의 소싱 자료를 먼저 찾는다 — 있으면 {'memo','link','from','ref'}, 없으면 {}."""
    d = plan.get("detail") or {}
    ch = str(d.get("channel") or "").strip()
    topic = str(d.get("topic") or plan.get("title") or "").strip()
    slot_key = str(plan.get("slot_key") or "")
    if not topic:
        return {}
    # 1) schedule_plan — 다른 슬롯의 소싱 기록(detail.memo)
    try:
        sql = ("select slot_key, title, coalesce(detail, '{}'::jsonb) as detail from public.schedule_plan "
               "where slot_key <> " + lit(slot_key) + " and coalesce(detail->>'memo','') <> '' limit 200")
        for row in _q_rows(db, sql):
            dd = row.get("detail") or {}
            if ch and dd.get("channel") and str(dd.get("channel")) != ch:
                continue
            if match_score(topic, str(dd.get("topic") or row.get("title") or "")) >= CABINET_MATCH_MIN:
                return {"memo": str(dd.get("memo")), "link": str(dd.get("link") or ""),
                        "from": "schedule_plan", "ref": str(row.get("slot_key") or "")}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"긴급 소싱 캐비넷 조회(schedule_plan) 실패: {str(error)[:120]}")
    # 2) mp4_reviews — 기존 제작·소싱 기록(meta.memo/topic)
    try:
        sql = ("select id::text as id, channel, title, coalesce(meta, '{}'::jsonb) as meta from public.mp4_reviews "
               + ("where channel = " + lit(ch) + " " if ch else "") + "order by created_at desc limit 80")
        for row in _q_rows(db, sql):
            m = row.get("meta") or {}
            memo = str(m.get("memo") or "").strip()
            if not memo:
                continue
            if match_score(topic, str(m.get("topic") or row.get("title") or "")) >= CABINET_MATCH_MIN:
                return {"memo": memo, "link": str(m.get("link") or ""),
                        "from": "mp4_reviews", "ref": str(row.get("id") or "")}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"긴급 소싱 캐비넷 조회(mp4_reviews) 실패: {str(error)[:120]}")
    # 3) commerce_products — 쇼핑 2채널 상품 소싱
    try:
        sql = ("select slug, channel, title, coalesce(subtitle,'') as subtitle, price, coalesce(specs,'') as specs, "
               "coalesce(selling_points,'') as selling_points, coalesce(cautions,'') as cautions, "
               "coalesce(affiliate_url,'') as affiliate_url from public.commerce_products "
               + ("where channel = " + lit(ch) + " and active " if ch else "where active ") + "limit 100")
        for row in _q_rows(db, sql):
            if match_score(topic, str(row.get("title") or "") + " " + str(row.get("subtitle") or "")) >= CABINET_MATCH_MIN:
                parts = [f"[기존 상품 소싱] {row.get('title') or ''}"]
                for label, key in (("부제", "subtitle"), ("가격", "price"), ("스펙", "specs"),
                                   ("소구점", "selling_points"), ("주의", "cautions")):
                    v = str(row.get(key) or "").strip()
                    if v:
                        parts.append(f"{label}: {v[:300]}")
                return {"memo": " / ".join(parts)[:1500], "link": str(row.get("affiliate_url") or ""),
                        "from": "commerce_products", "ref": str(row.get("slug") or "")}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"긴급 소싱 캐비넷 조회(commerce_products) 실패: {str(error)[:120]}")
    # 4) 로컬 소싱 캐비넷 파일 (있으면)
    for entry in _local_cabinet_entries():
        if ch and entry.get("channel") and str(entry.get("channel")) != ch:
            continue
        if match_score(topic, str(entry.get("topic") or entry.get("title") or "")) >= CABINET_MATCH_MIN:
            return {"memo": str(entry.get("memo") or "")[:1500], "link": str(entry.get("link") or ""),
                    "from": "local_file", "ref": str(entry.get("ref") or "")}
    return {}


# ---------------------------------------------------------------- 2) 없을 때만 모아 새 소싱
def build_source_prompt(plan: dict, today: str = "") -> tuple:
    d = plan.get("detail") or {}
    title = str(plan.get("title") or d.get("topic") or "").strip()
    channel = str(d.get("channel_name") or d.get("channel") or "").strip()
    topic = str(d.get("topic") or title).strip()
    today = today or datetime.now(KST).date().isoformat()
    prompt = (
        f"[긴급 편성 1차 소싱] 오늘 날짜: {today}\n채널: {channel}\n주제: {topic}\n\n"
        "이 주제로 영상을 만들기 전에 확인할 근거를 다음 4가지로 정리해 주세요(한국어, 12줄 이내, 과장·추측 금지):\n"
        "1) 최근 사건·뉴스 사실(날짜·수치·기관명)\n2) 시청자(배달 라이더·생계·현장)에 미치는 영향\n"
        "3) 현장 사례·통계(출처가 확인된 것만)\n4) 영상에서 다룰 핵심 포인트 3개\n"
        "마지막 줄은 '출처: URL1 URL2' 형식으로 실제 확인된 링크만 적으세요. 확인된 링크가 없으면 '출처: 없음'이라고 적으세요."
    )
    return MOA_PERSONA, prompt


def _extract_links(text: str, sources) -> str:
    links: list = []
    for s in sources or []:
        u = str(s or "").strip()
        if u.startswith("http") and u not in links:
            links.append(u)
    for m in re.findall(r"https?://[^\s\]\)\"'<>]+", str(text or "")):
        if m not in links:
            links.append(m)
    return " ".join(links[:3])


def research_topic(plan: dict, today: str = "") -> dict:
    """모아 1차 소싱 — (memo, link, model) 반환. 검색 그라운딩 → Gemini → Groq 순. 실패 시 예외."""
    persona, prompt = build_source_prompt(plan, today)
    errors: list = []
    try:
        text, sources = call_gemini_report(SOURCE_MODELS[0], persona, prompt, search=True)
        return {"memo": text.strip()[:1500], "link": _extract_links(text, sources),
                "model": f"gemini:{SOURCE_MODELS[0]}+search"}
    except Exception as error:  # noqa: BLE001
        errors.append(str(error)[:100])
        log("WARN", f"긴급 소싱 검색 그라운딩 실패: {str(error)[:120]}")
    for model in SOURCE_MODELS:
        try:
            text, _ = call_gemini_report(model, persona, prompt, search=False)
            return {"memo": text.strip()[:1500], "link": _extract_links(text, []), "model": f"gemini:{model}"}
        except Exception as error:  # noqa: BLE001
            errors.append(str(error)[:100])
    try:
        text = call_groq(persona, prompt)
        if text and text.strip():
            return {"memo": text.strip()[:1500], "link": _extract_links(text, []), "model": "groq"}
    except Exception as error:  # noqa: BLE001
        errors.append(str(error)[:100])
    raise RuntimeError("긴급 편성 소싱 실패: " + " | ".join(errors))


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


def _assign_pool_product(db, slot_key: str, plan: dict, ch: str) -> dict:
    """설정 카테고리별 TOP5 풀에서 다음 합격 상품 1건을 골라 긴급 슬롯 detail 에 상품 정보를 배정한다(같은 슬롯 tried 상품 제외)."""
    try:
        from mw_sourcing_agent import top5_pool
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "memo": "", "link": "", "model": "", "reason": "import:" + str(error)[:100]}
    d = _detail(plan)
    tried = [str(x) for x in (d.get("tried_product_ids") or []) if str(x).strip()]
    rows = top5_pool(db, ch, exclude_ids=tried, limit=1) or []
    if not rows:
        return {"ok": False, "memo": "", "link": "", "model": "", "reason": "pool_empty"}
    row = rows[0]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    imgs = [{"src": os.path.join(root, str(x).replace("/", os.sep)), "kind": "product"}
            for x in (row.get("images") or []) if str(x).strip()]
    patch = {
        "topic": str(row.get("title") or ""),
        "memo": str(row.get("subtitle") or row.get("title") or "")[:400],
        "link": str(row.get("affiliate_url") or ""),
        "images": imgs, "image_kind": "product",
        "pre_images": [str(x.get("src")) for x in imgs if x.get("src")],
        "product_info": {"specs": row.get("specs"), "selling_points": row.get("selling_points"),
                         "cautions": row.get("cautions"), "shipping_fee": row.get("shipping_fee"),
                         "delivery_days": row.get("shipping_days"), "origin": row.get("origin"),
                         "cost": row.get("cost")},
        "cost": row.get("cost"), "shipping_fee": row.get("shipping_fee"),
        "delivery_days": row.get("shipping_days"), "origin": row.get("origin"),
        "certification": row.get("certification") or "",
        "product_id": str(row.get("id") or ""), "slug": row.get("slug") or "",
        "assign_source": "top5_pool",
        "assigned_at": datetime.now(KST).isoformat(timespec="seconds"),
        "tried_product_ids": tried + [str(row.get("id") or "")],
    }
    db.q("update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || "
         + lit(json.dumps(patch, ensure_ascii=False)) + "::jsonb, updated_at = now() where slot_key = " + lit(slot_key))
    log("INFO", f"긴급 편성 TOP5 상품 배정 {slot_key} ← {str(row.get('title') or '')[:40]} ({ch}/{row.get('category')})")
    return {"ok": True, "memo": patch["memo"], "link": patch["link"], "model": "top5_pool", "reason": "",
            "product_id": str(row.get("id") or "")}


def _request_moa_sourcing(db, plan: dict, slot_key: str, ch: str, now: datetime) -> dict:
    """긴급 편성 쇼핑 슬롯 — 합격 상품 풀이 비어 있으면 모아에게 소싱 태스크 1건 등록(같은 슬롯 중복 등록 안 함)."""
    from mw_cabinet import cabinet_mode
    if cabinet_mode():
        return {"ok": False, "memo": "", "link": "", "model": "cabinet_mode", "reason": "cabinet_mode"}
    title = ("[" + "소싱] " + ch + " 긴급 편성 풀 보충 — " + slot_key)[:180]
    exists = db.q("select 1 from public.tasks where assignee = '모아' and description like "
                  + lit("%" + slot_key + "%")
                  + " and (status in ('pending','in_progress') or created_at > now() - interval '30 minutes')")
    if not (isinstance(exists, list) and exists):
        marker = "[SOURCING_" + "TASK] "
        desc = ("긴급 편성 슬롯(" + slot_key + ") 상품 풀이 비어 있음 — 합격 상품 1건 이상 소싱해 commerce_products 에 저장해 주세요. "
                "합격 기준: validate_product 통과(full)·active·카테고리 제한 없음(트렌드·조회수 우선)·실물 이미지 2장 이상·specs·selling_points·cautions·원가·배송비·배송 소요일·원산지.\n"
                + marker + json.dumps({"channel": ch, "need": 1, "plan_b_allowed": True, "source": "emergency",
                                       "slot_key": slot_key}, ensure_ascii=False))
        who = ", (select representative_user_id from app_private.settings where singleton))"
        try:
            db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                 + lit(title) + ", " + lit(desc) + ", 'pending', '모아'" + who)
            log("INFO", f"긴급 편성 모아 소싱 요청 {slot_key} ({ch})")
        except Exception as error:  # noqa: BLE001
            log("WARN", "긴급 편성 모아 소싱 요청 실패: " + str(error)[:120])
            return {"ok": False, "memo": "", "link": "", "model": "", "reason": str(error)[:160]}
    return {"ok": False, "memo": "", "link": "", "model": "moa_sourcing", "reason": "sourcing_requested"}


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
    """긴급 슬롯 1건을 소싱해 detail.memo·link 를 채운다 — 캐비넷 먼저, 없으면 모아 새 소싱.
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
    # 2026-12-22: 쇼핑 2채널은 CABINET_MODE=1일 때 노션 캐비넷 출고를 먼저/단독으로 탄다
    from mw_cabinet import cabinet_mode
    ch = str(_detail(plan).get("channel") or "").strip()
    if ch in _SHOP_CHANNELS and cabinet_mode():
        return _assign_cabinet_product(db, slot_key, plan, ch, today)
    cab = find_cabinet_source(db, plan)
    if cab.get("memo"):
        _save_source(db, slot_key, cab["memo"], cab.get("link") or "", "cabinet:" + str(cab.get("from") or ""))
        log("INFO", f"긴급 편성 캐비넷 재사용 {slot_key} — {cab.get('from')} · {str(cab.get('ref') or '')[:40]}")
        return {"ok": True, "memo": cab["memo"], "link": cab.get("link") or "",
                "model": "cabinet:" + str(cab.get("from") or ""), "reason": ""}
    # 2026-12-20 모듈 4: 쇼핑 2채널 긴급 슬롯 — 일반 리서치 대신 합격 상품 TOP5 풀 배정 → 없으면 모아 직접 소싱 요청
    ch = str(_detail(plan).get("channel") or "").strip()
    if ch in _SHOP_CHANNELS:
        pool_res = _assign_pool_product(db, slot_key, plan, ch)
        if pool_res.get("ok"):
            _save_source(db, slot_key, pool_res.get("memo") or "", pool_res.get("link") or "", "top5_pool")
            return pool_res
        req = _request_moa_sourcing(db, plan, slot_key, ch, now)
        _mark_attempt(db, slot_key, "moa_sourcing", req.get("reason") or "")
        log("INFO", f"긴급 편성 쇼핑 슬롯 {slot_key} ({ch}) — 풀 비어 모아 소싱 요청")
        return req
    try:
        res = research_topic(plan, today)
    except Exception as error:  # noqa: BLE001
        _mark_attempt(db, slot_key, "", str(error))
        log("WARN", f"긴급 편성 자동 1차 소싱 실패 {slot_key}: {str(error)[:160]}")
        return {"ok": False, "memo": "", "link": "", "model": "", "reason": str(error)[:200]}
    memo, link, model = res["memo"], res["link"], res["model"]
    _save_source(db, slot_key, memo, link, model)
    log("INFO", f"긴급 편성 자동 1차 소싱 {slot_key} — {model} · memo {len(memo)}자 · link {link[:80] or '-'}")
    return {"ok": True, "memo": memo, "link": link, "model": model, "reason": ""}


def source_pending_emergency(db, plans: list | None = None, now: datetime | None = None, limit: int = 2) -> list:
    """오늘의 긴급 슬롯 중 memo·link 가 빈 것을 찾아 소싱한다(캐비넷 먼저 → 없으면 모아 새 소싱)."""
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
