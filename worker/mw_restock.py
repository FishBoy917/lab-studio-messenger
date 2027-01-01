# -*- coding: utf-8 -*-
"""mw_restock.py — 뮤즈 캐비넷 출고 탈락·실패 시 '대체품 재입고 요청'을 뮤즈 TASK 로 연결한다.

흐름: mw_cabinet.checkout() 이 탈락·보류·출고 실패를 내면 → request_restock() 이
중복 폭주 방지(같은 날 같은 채널 1회 · 하루 상한 2건 · 08:00~09:30 조용한 시간 · 대기 5건 미만일 때만)를
확인하고 → public.tasks 에 [캐비넷 재입고] 행(assignee 모아, desc 에 [CABINET_RESTOCK] JSON)을 넣는다.
→ mw_moa_trigger.process_once 가 그 행을 노션 상태창 TASK 로 등록하고 moa-queue.txt=1 로 뮤즈를 깨운다.

2026-12-28 RCW-1 — 쿨다운은 '노션 TASK 등록 성공' 시에만 센다:
  · 요청 직후에는 state['pending'][채널] 에만 남기고(cooldown·count 미기록),
    mw_moa_trigger 가 노션 업무 지시서 표에 TASK 행 등록에 성공하면 mark_registered() 가
    그때 channels[채널]·count 를 기록한다.
  · 등록이 확인되지 않은 요청(pending)은 2시간(RETRY_AFTER_MIN) 안에는 다시 안 보내고,
    2시간이 지나면 같은 날 1회만 재요청(채널당 하루 최대 2회 — 첫 요청 + 재시도 1회)한다.
    12-28 01:24 요청이 노션 400 으로 전달 실패했는데도 당일 1회 제한에 걸려 04:36·04:57 비상 요청이 막힌 일의 수정.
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
RESTOCK_DAILY_CAP = 2         # 하루 전체 요청 상한 (국내 1 + 직구 1) — 노션 TASK 등록이 확인된 건만 센다
RETRY_AFTER_MIN = 120         # 노션 TASK 등록이 확인되지 않은 요청을 다시 보내기까지 기다리는 시간(분)
MAX_ATTEMPTS_PER_DAY = 2      # 같은 날 같은 채널 최대 요청 횟수(첫 요청 + 등록 실패 시 재시도 1회)
AGAIN_MIN_GAP_MIN = 30        # 실수량 체크 루프(again=True)의 다시 요청 최소 간격(분) — 30분 단위 체크
URGENT_DAILY_CAP = 2          # 2027-01-01 R-4 — 채널당 하루 긴급 입고 요청 상한(받는 뮤즈 부담 억제)
TARGET_STOCK_DEFAULT = TARGET_STOCK   # 요청 시 목표 수량 기록용(국내·직구 공통 5건)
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
                    db=None, stock_fn=None, again=False, urgent=False, deadline="") -> dict:
    """탈락·보류가 난 채널의 대체품 입고를 뮤즈에게 요청한다(조건 미달이면 아무 것도 하지 않는다).

    again=False (기본): RCW-1 규칙 — 노션 TASK 등록 성공 시에만 쿨다운·하루 상한에 세고(채널당 하루 1회),
      등록이 안 된 pending 요청은 2시간 뒤 1회만 재요청(채널당 하루 최대 2회).
    again=True (2026-12-28 RCW-1 v1.1 — 실수량 체크 루프의 '다시 요청/독려'): 이미 등록된 채널이라도
      전달 대기(pending) 2시간 · 직전 요청 30분(AGAIN_MIN_GAP_MIN)만 지키고 또 보낸다
      (횟수 상한은 부르는 쪽 = mw_restock_watch 의 '회차당 최대 재요청 횟수'가 맡는다).
    urgent=True (2027-01-01 R-4 — 대체 소진·재고 0 긴급 입고): 같은 날 1회·하루 2건·조용 시간·usable 게이트를
      무시하고 즉시 등록한다. 단 채널당 하루 URGENT_DAILY_CAP(2)회 상한 · 같은 채널에 pending 긴급 행이 있으면
      새 행 대신 again(수량·마감 갱신 · 이전 요청 대체) 1회만 보낸다(한 행 합침).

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
    if not urgent and RESTOCK_QUIET_START <= minute_of_day < RESTOCK_QUIET_END:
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
        pend = (state.get("pending") or {}).get(channel) if same_day else None
        attempts_done = int(pend.get("attempts") or 1) if isinstance(pend, dict) else 0
        waited = RETRY_AFTER_MIN * 60
        if isinstance(pend, dict):
            try:
                asked_at = datetime.fromisoformat(str(pend.get("requested_at") or ""))
                if asked_at.tzinfo is None:
                    asked_at = asked_at.replace(tzinfo=KST)
                waited = (now - asked_at).total_seconds()
            except ValueError:
                waited = RETRY_AFTER_MIN * 60        # 시각이 깨졌으면 재시도 허용
        if urgent:
            # 2027-01-01 R-4 — 긴급은 같은 날 1회·하루 2건·조용 시간·간격 게이트를 모두 무시한다.
            #   단 채널당 하루 URGENT_DAILY_CAP(2)회 상한 · 같은 채널 pending 긴급 행이 있으면 새 행 대신 again(대체) 1회.
            _u = state.get("urgent") if same_day and isinstance(state.get("urgent"), dict) else {}
            _uc = _u.get("counts") if isinstance(_u.get("counts"), dict) else {}
            if isinstance(pend, dict) and pend.get("urgent"):
                again = True
            elif int(_uc.get(channel) or 0) >= URGENT_DAILY_CAP:
                return {"requested": False, "reason": "urgent_daily_cap", "urgent": True}
        elif again:
            # 2026-12-28 RCW-1 v1.1 — 실수량 체크 루프의 '다시 요청/독려': 등록 성공·재시도 상한에 막히지 않는다.
            #   단, 전달 대기 2시간 미만 · 직전 요청 40분 미만 · 같은 날 이 채널 다시 요청 8회 이상이면 막는다.
            #   2027-01-01 R-4 — 긴급(urgent) again 은 이 간격 게이트를 무시한다.
            if not urgent and isinstance(pend, dict) and waited < RETRY_AFTER_MIN * 60:
                return {"requested": False, "reason": "cooldown_pending"}
            last_at = (state.get("last_request_at") or {}).get(channel) if same_day else None
            if not urgent and last_at:
                try:
                    last_dt = datetime.fromisoformat(str(last_at))
                    if last_dt.tzinfo is None:
                        last_dt = last_dt.replace(tzinfo=KST)
                    if (now - last_dt).total_seconds() < AGAIN_MIN_GAP_MIN * 60:
                        return {"requested": False, "reason": "again_too_soon"}
                except ValueError:
                    pass
        else:
            if same_day and channel in (state.get("channels") or {}):
                return {"requested": False, "reason": "cooldown_same_day"}
            if same_day and int(state.get("count") or 0) >= RESTOCK_DAILY_CAP:
                return {"requested": False, "reason": "daily_cap"}
            if isinstance(pend, dict):
                # 2026-12-28 RCW-1: 노션 TASK 등록이 아직 확인되지 않은 요청 — 2시간 안에는 다시 안 보내고,
                #   2시간이 지나면 같은 날 1회만 재요청한다(채널당 하루 최대 2회).
                if attempts_done >= MAX_ATTEMPTS_PER_DAY:
                    return {"requested": False, "reason": "retry_cap"}
                if waited < RETRY_AFTER_MIN * 60:
                    return {"requested": False, "reason": "cooldown_pending"}

        stock = (stock_fn or stock_counts)(today)
        ch_stock = ((stock.get("channels") or {}).get(channel) or {})
        usable = int(ch_stock.get("usable") or 0)
        if not urgent and usable >= TARGET_STOCK:      # 재고 충분(5건 이상) → 08:00 정기 입고에 맡긴다
            return {"requested": False, "reason": "stock_above_threshold", "usable": usable}
        # 2027-01-01 R-4: 긴급은 남은 편 + 예비 1 = 최소 2건을 요청한다
        need = max(2, TARGET_STOCK - usable) if urgent else max(1, TARGET_STOCK - usable)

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
        if urgent:
            lines.insert(1, "긴급 요청 — 오늘 공개 열차가 대체 소진(또는 재고 0)으로 빈칸입니다. 지금 바로 대체품을 입고해 주세요.")
            if deadline:
                lines.insert(2, "응답 마감: " + str(deadline) + " (열차 마감 − 60분 이상 전에 입고 완료)")
        if again:
            # 2026-12-28 RCW-1 v1.3 (뮤즈 TASK-341 필수 보완 2) — 다시 요청은 '이전 요청 대체' 표기 + 중복 행은 한 결과로 닫는 규칙
            # v1.4 (뮤즈 TASK-342 필수 보완 1): '직전 task' 참조는 채널별 기록(last_task_ids[채널]·last_ats[채널])만 인용한다.
            #   다른 채널의 요청을 가리키지 않게, 채널별 기록이 없는 구 상태에서는 참조를 생략한다(틀린 참조 금지).
            _prev_task = (state.get("last_task_ids") or {}).get(channel) if isinstance(state.get("last_task_ids"), dict) else None
            _prev_at = (state.get("last_ats") or {}).get(channel) if isinstance(state.get("last_ats"), dict) else ""
            lines.append("")
            if _prev_task:
                lines.append("※ 재요청(독려) — 실수량 체크에서 대기 수량이 늘지 않아 (직전 task #"
                             + str(_prev_task)[:8] + " · " + str(_prev_at or "") + ") 요청을 대체합니다.")
            else:
                lines.append("※ 재요청(독려) — 실수량 체크에서 대기 수량이 늘지 않아 직전 요청을 대체합니다.")
            lines.append("   같은 채널의 이전 [캐비넷 재입고] 행(대기·진행 중)이 남아 있으면 이 행과 함께 '한 결과 페이지'로 닫고, "
                         "이 행의 결과 링크에 같은 페이지를 적어 주세요. 이미 처리 중이면 진행 상황을 결과 페이지에 적으면 됩니다.")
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

        if urgent:
            title = (f"[캐비넷 재입고·긴급] {name} — 대체 소진 · 대체품 {need}건 (대기 {usable}건"
                     + (f" · 마감 {deadline}" if deadline else "") + ")")[:180]
        elif again:
            title = f"[캐비넷 재입고·재요청] {name} — 대체품 {need}건 (대기 {usable}건 · 이전 요청 대체)"[:180]
        else:
            title = f"[캐비넷 재입고] {name} — 탈락 {len(rej_items)}건·보류 {len(def_items)}건 · 대기 {usable}건"[:180]
        who = ", (select representative_user_id from app_private.settings where singleton))"
        rows = db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                    + lit(title) + ", " + lit(description) + ", 'pending', '모아'" + who
                    + " returning id::text as id")
        task_id = ""
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            task_id = str(rows[0].get("id") or "")
        # 2026-12-28 RCW-1: 요청 직후에는 pending 에만 남긴다 — 노션 TASK 등록이 실제로 성공(mark_registered)해야
        #   channels(당일 1회 쿨다운)·count(하루 상한)에 센다.
        #   v1.2: 요청 시 기준 수량(base_dom/base_ovr)과 목표(target_dom/target_ovr)를 last_request 에 기록한다(실수량 체크 루프가 읽음).
        usable_all = {k: int(((stock.get("channels") or {}).get(k) or {}).get("usable") or 0)
                      for k in ("comma", "commafinds")}
        new_state = {"date": today, "count": (int(state.get("count") or 0) if same_day else 0),
                     "channels": dict(state.get("channels") or {}) if same_day else {},
                     "pending": dict(state.get("pending") or {}) if same_day else {},
                     "last_request_at": dict(state.get("last_request_at") or {}) if same_day else {},
                     "last_task_ids": dict(state.get("last_task_ids") or {}) if same_day else {},
                     "last_ats": dict(state.get("last_ats") or {}) if same_day else {},
                     "last_task_id": task_id, "last_at": requested_at,
                     "last_request": {"at": requested_at, "channel": channel, "again": bool(again),
                                      "base": {"dom": usable_all["comma"], "ovr": usable_all["commafinds"]},
                                      "target": {"dom": TARGET_STOCK, "ovr": TARGET_STOCK},
                                      "need": need}}
        # 2027-01-01 R-4 — 긴급 카운터(채널당 하루 2회) · pending 긴급 행이 있으면 again 로 합친다(새 행 0).
        _urg = state.get("urgent") if same_day and isinstance(state.get("urgent"), dict) else {}
        _urg_counts = dict(_urg.get("counts") or {}) if isinstance(_urg.get("counts"), dict) else {}
        _urg_last = dict(_urg.get("last") or {}) if isinstance(_urg.get("last"), dict) else {}
        _urg_again = bool(urgent and isinstance(pend, dict) and pend.get("urgent"))
        new_state["urgent"] = {"date": today, "counts": _urg_counts, "last": _urg_last}
        if urgent:
            if not _urg_again:
                _urg_counts[channel] = int(_urg_counts.get(channel) or 0) + 1
            _urg_last[channel] = {"task_id": task_id, "at": requested_at, "deadline": str(deadline or ""),
                                  "need": need, "again": _urg_again}
        new_state["pending"][channel] = {"task_id": task_id, "requested_at": requested_at,
                                         "attempts": attempts_done + 1, "again": bool(again),
                                         "urgent": bool(urgent), "deadline": str(deadline or "")}
        new_state["last_request_at"][channel] = requested_at
        new_state["last_task_ids"][channel] = task_id
        new_state["last_ats"][channel] = requested_at
        try:
            _save_state(db, new_state)
        except Exception as error:  # noqa: BLE001 — 상태 저장 실패해도 요청 자체는 유효
            log("WARN", f"재입고 요청 상태 저장 실패: {str(error)[:120]}")
        log("INFO", f"캐비넷 재입고 요청 등록 {name}" + (" [긴급 · 대체 소진]" if urgent else (" [다시 요청/독려 · 이전 요청 대체]" if again else ""))
                    + f" — 탈락 {len(rej_items)}·보류 {len(def_items)} · "
                    f"대기 {usable} → {need}건 요청 (task #{task_id[:8]} · "
                    + ("긴급 상한 " + str(_urg_counts.get(channel) or 0) + "/" + str(URGENT_DAILY_CAP) if urgent
                       else "again 경로 — 시도 상한 무관" if again else f"시도 {attempts_done + 1}/{MAX_ATTEMPTS_PER_DAY}")
                    + ")")
        return {"requested": True, "reason": "urgent_requested" if urgent else "requested", "task_id": task_id,
                "need": need, "usable": usable, "title": title, "urgent": bool(urgent), "again": bool(again)}
    except Exception as error:  # noqa: BLE001 — 재입고 요청 실패가 출고를 막지 않는다
        log("WARN", f"캐비넷 재입고 요청 실패 {channel}: {type(error).__name__}: {str(error)[:140]}")
        return {"requested": False, "reason": "error", "detail": str(error)[:200]}


def mark_registered(task_id, task_no="", now=None, db=None) -> dict:
    """2026-12-28 RCW-1 — [CABINET_RESTOCK] 요청 행이 노션 업무 지시서 표에 TASK 로 등록되면 그때만 쿨다운·하루 상한에 센다.

    mw_moa_trigger._register_new 가 노션 행 등록(append/재사용 확인)에 성공한 뒤 부른다.
    · state['pending'] 에서 그 task_id 를 찾아 channels[채널]=시각 · count+1 로 옮긴다.
    · 등록 확인 전에는 pending 뿐이라 2시간 뒤 1회 재요청(같은 날 최대 2회)이 가능하다.
    · 이미 기록됐거나(중복 호출) 이 날짜 요청이 아니면 아무것도 바꾸지 않는다.
    """
    task_id = str(task_id or "").strip()
    if not task_id:
        return {"updated": False, "reason": "no_task_id"}
    now = now or datetime.now(KST)
    today = now.date().isoformat()
    at = now.isoformat(timespec="seconds")
    try:
        if db is None:
            token = os.environ.get("SUPABASE_PAT", "").strip()
            if not token:
                return {"updated": False, "reason": "no_db_token"}
            db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)
        state = _load_state(db)
        same_day = state.get("date") == today
        pending = dict(state.get("pending") or {}) if same_day else {}
        channel = ""
        for ch, pend in list(pending.items()):
            if isinstance(pend, dict) and str(pend.get("task_id") or "") == task_id:
                channel = ch
                break
        if not channel:
            return {"updated": False, "reason": "not_pending"}
        pending.pop(channel, None)
        channels = dict(state.get("channels") or {}) if same_day else {}
        channels[channel] = at
        new_state = {"date": today, "count": (int(state.get("count") or 0) if same_day else 0) + 1,
                     "channels": channels, "pending": pending,
                     "last_request_at": dict(state.get("last_request_at") or {}) if same_day else {},
                     "last_task_ids": dict(state.get("last_task_ids") or {}) if same_day else {},
                     "last_ats": dict(state.get("last_ats") or {}) if same_day else {},
                     "urgent": state.get("urgent") if same_day and isinstance(state.get("urgent"), dict) else {},
                     "last_request": state.get("last_request") if isinstance(state.get("last_request"), dict) else {},
                     "last_task_id": task_id, "last_at": at}
        if task_no:
            new_state["last_task_no"] = str(task_no)
        _save_state(db, new_state)
        log("INFO", f"캐비넷 재입고 요청 노션 TASK 등록 확인 {CHANNEL_NAMES.get(channel, channel)}"
                    f" — 쿨다운 1회 기록 (task #{task_id[:8]}"
                    + (f" · {task_no}" if task_no else "") + ")")
        return {"updated": True, "channel": channel, "count": new_state["count"]}
    except Exception as error:  # noqa: BLE001 — 기록 실패가 등록을 막지 않는다
        log("WARN", f"재입고 등록 확인 기록 실패: {type(error).__name__}: {str(error)[:140]}")
        return {"updated": False, "reason": "error", "detail": str(error)[:200]}
