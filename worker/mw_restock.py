# -*- coding: utf-8 -*-
"""mw_restock.py — 뮤즈 캐비넷 출고 탈락·실패 시 '대체품 재입고 요청'을 뮤즈 TASK 로 연결한다.

흐름: mw_cabinet.checkout() 이 탈락·보류·출고 실패를 내면 → request_restock() 이
중복 폭주 방지(같은 날 같은 채널 1회 · 하루 상한 2건 · 08:00~09:30 조용한 시간 · 대기 5건 미만일 때만)를
확인하고 → public.tasks 에 [캐비넷 재입고] 행(assignee 모아, desc 에 [CABINET_RESTOCK] JSON)을 넣는다.
→ mw_moa_trigger.process_once 가 그 행을 노션 상태창 TASK 로 등록하고 moa-queue.txt=1 로 뮤즈를 깨운다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from mw_core import DB, KST, lit, log
from mw_channel_config import commerce_mode

TARGET_STOCK = 5              # 뮤즈 08:00 정기 입고 기준(대기 5건)과 동일 — 이 아래로 떨어졌을 때만 요청
RESTOCK_QUIET_START = 480     # 08:00 KST — 매일 08:00 정기 입고(~09:00)와 겹치지 않게
RESTOCK_QUIET_END = 570       # 09:30 KST — cabinet-check-0930 시작 시각
RESTOCK_DAILY_CAP = 2         # 하루 전체 요청 상한 (국내 1 + 직구 1)
STATE_KEY = "cabinet.restock"
MARKER = "[CABINET_RESTOCK]"
CHANNEL_NAMES = {"comma": "국내(쉼표의자리)", "commafinds": "직구(쉼표 직구템)"}
DEFAULT_REF = "odqxvjmllpmpbqgrdeyv"


def _load_state(db) -> dict:
    """lab_settings['cabinet.restock'] JSON — 조회 실패는 그대로 올려 요청을 중단한다(같은 날 1회 규칙 보호)."""
    rows = db.q("select value from public.lab_settings where key = " + lit(STATE_KEY) + " limit 1")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            value = json.loads(value)
        if isinstance(value, dict):
            return value
    return {}


def _save_state(db, state: dict) -> None:
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(STATE_KEY) + ", " + lit(json.dumps(state, ensure_ascii=False)) + "::jsonb, now(), 'restock') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


def _items(items) -> list:
    """탈락·보류 항목 정리 — 상품명·사유·원인 URL(판매처 주소)·단계만 짧게(최대 8건)."""
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        out.append({"page_id": str(item.get("page_id") or ""), "title": str(item.get("title") or "")[:80],
                    "reason": str(item.get("reason") or "")[:200], "link": str(item.get("link") or "")[:150],
                    "stage": str(item.get("stage") or "")})
    return out[:8]


def request_restock(channel, rejected=None, deferred=None, source="", today=None, now=None,
                    db=None, stock_fn=None) -> dict:
    """탈락·보류가 난 채널의 대체품 입고를 뮤즈에게 요청한다(조건 미달이면 아무 것도 하지 않는다).

    반환: {"requested": bool, "reason": str, "task_id": str, "need": int, "usable": int, "title": str}
    """
    from mw_cabinet import cabinet_mode, stock_counts

    if not cabinet_mode():
        return {"requested": False, "reason": "cabinet_mode_off"}
    if channel not in CHANNEL_NAMES:
        return {"requested": False, "reason": "unknown_channel"}
    now = now or datetime.now(KST)
    today = today or now.date().isoformat()
    minute_of_day = now.hour * 60 + now.minute
    if RESTOCK_QUIET_START <= minute_of_day < RESTOCK_QUIET_END:
        return {"requested": False, "reason": "quiet_0800_0930", "usable": None}

    rejected = rejected or []
    deferred = deferred or []
    try:
        if db is None:
            token = os.environ.get("SUPABASE_PAT", "").strip()
            if not token:
                return {"requested": False, "reason": "no_db_token"}
            db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)
        state = _load_state(db)
        same_day = state.get("date") == today
        if same_day and channel in (state.get("channels") or {}):
            return {"requested": False, "reason": "cooldown_same_day"}
        if same_day and int(state.get("count") or 0) >= RESTOCK_DAILY_CAP:
            return {"requested": False, "reason": "daily_cap"}

        stock = (stock_fn or stock_counts)(today)
        ch_stock = ((stock.get("channels") or {}).get(channel) or {})
        usable = int(ch_stock.get("usable") or 0)
        if usable >= TARGET_STOCK:      # 재고 충분(5건 이상) → 08:00 정기 입고에 맡긴다
            return {"requested": False, "reason": "stock_above_threshold", "usable": usable}
        need = max(1, TARGET_STOCK - usable)

        name = CHANNEL_NAMES[channel]
        rej_all = [it for it in rejected if isinstance(it, dict)]
        def_all = [it for it in deferred if isinstance(it, dict)]
        rej_items = _items(rej_all)
        def_items = _items(def_all)
        requested_at = now.isoformat(timespec="seconds")
        mode = commerce_mode()   # 2026-12-24 CF: 재입고 기준도 지금 상품 기준(사입/제휴)을 따른다
        payload = {
            "channel": channel, "channel_label": name, "date": today, "requested_at": requested_at,
            "stock": {"usable": usable, "ready": int(ch_stock.get("ready") or 0),
                      "duplicate": int(ch_stock.get("duplicate") or 0)},
            "target": TARGET_STOCK, "need": need,
            "rejected": rej_items, "deferred": def_items, "source": str(source or ""),
            "commerce_mode": mode,
        }
        lines = [
            "[뮤즈 캐비넷 재입고 요청] " + name,
            "자동 요청 — 캐비넷 출고 중 탈락·일시 보류가 발생해 대체품 입고를 요청합니다.",
            f"현재 대기 재고: {usable}건 (기준 {TARGET_STOCK}건) → 대체품 {need}건 입고 요청",
            f"요청 시각: {requested_at}" + (f" · 출처: {source}" if source else ""),
        ]
        if rej_items:
            lines.append("")
            lines.append(f"탈락 판정 {len(rej_all)}건 (노션 캐비넷 상태 '탈락' — Notion 처리 실패 행은 다음 출고 때 재시도):")
            for it in rej_items:
                lines.append(f"- {it['title'] or it['page_id']} | 사유: {it['reason']}"
                             + (f" | {it['link']}" if it["link"] else ""))
            if len(rej_all) > len(rej_items):
                lines.append(f"- … 외 {len(rej_all) - len(rej_items)}건 생략(아래 자동 데이터에도 8건까지)")
        if def_items:
            lines.append("")
            lines.append(f"일시 보류 {len(def_all)}건 (상태 '대기' 유지 — 다음 출고에서 자동 재시도):")
            for it in def_items:
                lines.append(f"- {it['title'] or it['page_id']} | 사유: {it['reason']}"
                             + (f" | {it['link']}" if it["link"] else ""))
            if len(def_all) > len(def_items):
                lines.append(f"- … 외 {len(def_all) - len(def_items)}건 생략")
        lines.append("")
        if mode == "affiliate":
            lines.append("기준: 지금은 제휴(affiliate) 기준입니다 — 쿠팡 파트너스·올리브영·네이버 등 제휴 가능 상품, "
                         "제휴 링크 발급이 확인된 상품만(판매처 주소에는 제휴 링크 또는 발급이 확인된 판매 페이지), "
                         "원가(원·배송포함) 칸은 배송비 포함 실제 구매가, 마진율(%) 칸은 확인된 제휴 수수료율을 적고 "
                         "상세 정보에 수수료율과 그 근거를 남겨 주세요. "
                         "사입 전제(도매꾹 원가·최소구매수량·사입 마진 25~30%)는 적용하지 않습니다. "
                         "제외 품목: 사입 불가 8분류는 제휴에서도 그대로 제외합니다(신선·냉동식품, 상온식품·음료, "
                         "반려동물 사료·간식, 의약품·건기식, 주류·담배, 통관금지·위험물, KC인증·전열·유아, 파손·고위험 화장품).")
        else:
            lines.append("기준: 지금은 사입(resale) 기준입니다 — 도매꾹 원가(배송비 포함)·마진율 25~30% 이상·"
                         "사입 불가 8분류 제외를 적용합니다.")
        lines.append("요청: 위 탈락 사유와 현재 대기 재고를 확인해, 캐비넷에 대체품을 지금 적용 중인 상품 기준(위 기준 줄)으로 소싱해 "
                     "상태 '대기'로 입고해 주세요. 가격 변동·품절·이미지 불량·옵션 혼입 등 입고·출고 단계에서 탈락한 상품은 "
                     "사유를 고쳐 다시 넣어도 됩니다. 이미 사용완료(영상 제작·게시)된 상품과 같은 제목·판매처 주소만 "
                     "30일 중복 규칙으로 다시 넣지 마세요.")
        lines.append("")
        lines.append(MARKER + " " + json.dumps(payload, ensure_ascii=False))
        description = "\n".join(lines)

        title = f"[캐비넷 재입고] {name} — 탈락 {len(rej_items)}건·보류 {len(def_items)}건 · 대기 {usable}건"[:180]
        who = ", (select representative_user_id from app_private.settings where singleton))"
        rows = db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                    + lit(title) + ", " + lit(description) + ", 'pending', '모아'" + who
                    + " returning id::text as id")
        task_id = ""
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            task_id = str(rows[0].get("id") or "")
        new_state = {"date": today, "count": (int(state.get("count") or 0) if same_day else 0) + 1,
                     "channels": dict(state.get("channels") or {}) if same_day else {},
                     "last_task_id": task_id, "last_at": requested_at}
        new_state["channels"][channel] = requested_at
        try:
            _save_state(db, new_state)
        except Exception as error:  # noqa: BLE001 — 상태 저장 실패해도 요청 자체는 유효
            log("WARN", f"재입고 요청 상태 저장 실패: {str(error)[:120]}")
        log("INFO", f"캐비넷 재입고 요청 등록 {name} — 탈락 {len(rej_items)}·보류 {len(def_items)} · "
                    f"대기 {usable} → {need}건 요청 (task #{task_id[:8]})")
        return {"requested": True, "reason": "requested", "task_id": task_id, "need": need,
                "usable": usable, "title": title}
    except Exception as error:  # noqa: BLE001 — 재입고 요청 실패가 출고를 막지 않는다
        log("WARN", f"캐비넷 재입고 요청 실패 {channel}: {type(error).__name__}: {str(error)[:140]}")
        return {"requested": False, "reason": "error", "detail": str(error)[:200]}
