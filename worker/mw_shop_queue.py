# -*- coding: utf-8 -*-
"""mw_shop_queue.py — 쇼핑 2채널 01:00~05:00 순차 직렬 큐 (2026-12-26 정상 운영).

대표님 확정(2026-12-26 10:55 KST): "쇼핑은 입/출고 문제의 소지도 있으니 1시부터 5시 사이에
순차적으로 생성이 완료되면 다음 편 생성하는 방식이 어떨까" → 병렬 제작(동시 출고 · CPU/RAM 과부하 ·
입출고 경쟁) 금지. 한 번에 제작 슬롯은 1편만 돌고, 그 편이 끝나면 다음 편을 하나 만든다.

흐름
  ① 01:00  반복 슬롯 `shop-serial-0100`(handler shop_queue) → arm(): 오늘 목표(채널당 2편=최대 4편) 중
     미달분을 보고 큐 상태(lab_settings['shop_queue.state'])를 켜고 첫 편 1회성 제작 슬롯(`shopq-YYYYMMDD-01`)을 만든다.
  ② 매 tick(mw_routines.tick → mw_shop_queue.tick): 방금 편이 끝났으면(done/partial/skipped/failed)
     다음 채널의 1회성 제작 슬롯(`shopq-YYYYMMDD-NN`)을 하나 더 만든다 — '1편 완료 → 다음 편' 직렬.
     · 앞 편이 미시작·running·retry 면 아무것도 만들지 않는다(직렬 보장)
     · 미달(생성+진행 중) > 0 이고 재고 usable > 0 인 채널만 · 채널은 라운드로빈(comma → commafinds)
     · 재고 0 이면 재입고 요청(mw_restock, 중복 방지는 기존 규칙) 후 20분 뒤 재확인(05:00 까지)
     · 05:00(cutoff_min) 넘으면 새 편을 만들지 않고 안전 중단 → 남은 편수를 shop-serial-0100
       실행 기록(schedule_runs)의 status(partial)·note·evidence 에 남긴다(다음 회차 01:00 재계산).
  ③ 큐 상태는 lab_settings['shop_queue.state'] JSON 하나 — 날짜가 바뀌면 그날 01:00 arm 이 덮어쓴다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from mw_core import KST, lit, log
from mw_daily_target import CHANNEL_NAMES, SHOP_CHANNELS, shop_shortfall as shortfall   # 2026-12-29 SD — 당일 publishAt 상한(전날 지연분) 차감
from mw_daily_target import shop_targets, shop_targets_info, target_for   # 2027-01-02 STAB-1 쇼핑 1+1 목표 동기화

STATE_KEY = "shop_queue.state"
SHOP_ORDER = ("comma", "commafinds")
CUTOFF_MIN = 300          # 05:00 — 이 시각부터 새 편을 만들지 않는다(v2: 야간 직렬 창 종료 · 종료 아님 → 낮 대기)
WAIT_MINUTES = 20         # 재고 0 → 재입고 요청 후 재확인 간격(분) · 실패·건너뜀 뒤 재시도 냉각도 같다
# 2027-01-02 P5 — WQ-1/WQ-2 개정: 실패 냉각은 SHOP_COOLDOWN_SCOPE=channel 이면 채널별(channel_wait),
#   기본 global 은 현행 그대로 큐 전체 wait_until. 429·쿼터·DB 장애 증거는 scope 무관하게 항상 전역 냉각.
WAIT_MINUTES_DAY = 30     # 2027-01-01 R-5 — 낮(05:00 이후 캐치업) 대기 간격(분)
MAX_SLOTS_PER_CHANNEL_DAY = 4  # 2027-01-01 R-6 — 채널별 하루 슬롯(=열차·대체 포함) 상한: 목표 2 + 대체 2
MAX_ATTEMPTS_PER_CHANNEL = 3   # 구(v1) 상한 — v2 부터는 MAX_SLOTS_PER_CHANNEL_DAY(4) 를 쓴다(호환 유지)
BLINK_YIELD_START_MIN = 210    # 03:30 — 눈깜빡 오전 슬롯(blink-daily-0330) 이 아직 안 끝났으면 새 쇼핑 편을 만들지 않고 양보
BLINK_YIELD_MAX_MIN = 10       # 2027-01-01 R-6/3-3 — 눈깜빡 양보 상한(분) — 양보가 대체 루프를 굶기지 않게
STATE_VERSION = 2              # 2027-01-01 R-7 — 대체 루프·열차 상태 개편 버전
# 2027-01-01 R-5 — 공개 열차 4개(채널별 2편 · 공개 시각 = mw_publish.SHOP_PUBLISH_SLOTS · 마감 = 공개 − 60분)
TRAIN_SPECS = (
    {"no": 1, "channel": "comma", "publish_at": "09:30", "deadline": "08:30"},
    {"no": 2, "channel": "commafinds", "publish_at": "11:30", "deadline": "10:30"},
    {"no": 3, "channel": "comma", "publish_at": "18:30", "deadline": "17:30"},
    {"no": 4, "channel": "commafinds", "publish_at": "20:00", "deadline": "19:00"},
)
RUN_SLOT_KEY = "shop-serial-0100"
_PREFIX = "shopq-"
# 2026-12-28 WQ-1 (대표님 05:45 "출고 되는 상품이 없는데 제작회의 난 작업 슬롯이 배정" — 출고 0건 스킵):
#   슬롯을 만들기 전에 실제 출고(cabinet checkout)를 먼저 시도한다 — 유효 상품 0건이면 슬롯 생성·제작회의 진입 자체를 하지 않는다.
#   출고 0건으로 끝난 채널은 CHECKOUT_EMPTY_KEY 쿨다운(WAIT_MINUTES) 동안 재고 0으로 본다.
CHECKOUT_EMPTY_KEY = "checkout_empty_until"
CHECKOUT_LAST_KEY = "checkout_empty_last"
# 2027-01-02 P5 — 쇼핑 큐 냉각 범위 스위치(기본 global=현행) · 채널별 냉각 키 · 전역 원인(429·쿼터·DB 장애) 표시
CHANNEL_WAIT_KEY = "channel_wait"
_GLOBAL_CAUSE_MARKERS = ("429", "quota", "쿼터", "rate limit", "ratelimit", "too many requests",
                         "db 장애", "database", "supabase", "connection refused", "connection reset")
CABINET_FIELDS = ("topic", "memo", "link", "price", "cost", "hook", "valid_until", "cabinet_page_id",
                  "shorts_type", "commerce_mode", "shipping_fee", "delivery_days", "origin",
                  "product_info", "pre_images", "images", "image_kind", "sourcing_evidence", "margin_rate")


def _default_checkout(channel: str, day: str) -> dict:
    """실제 캐비넷 출고 — mw_cabinet.checkout 위임(무작위 실패 시 캐비넷 자체 _notify_restock 이 재입고 요청을 맡는다)."""
    from mw_cabinet import checkout
    return checkout(channel, today=day) or {}


def _day8(day: str) -> str:
    return str(day or "")[:10].replace("-", "")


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


def load_state(db) -> dict:
    try:
        rows = db.q("select value from public.lab_settings where key = " + lit(STATE_KEY) + " limit 1")
    except Exception as error:  # noqa: BLE001 — 상태 조회 실패는 큐 중단(기존 동작 유지)
        log("WARN", f"쇼핑 직렬 큐 상태 조회 실패: {str(error)[:120]}")
        return {}
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        if isinstance(value, dict):
            return value
    return {}


def save_state(db, state: dict) -> None:
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(STATE_KEY) + ", " + lit(json.dumps(state, ensure_ascii=False)) + "::jsonb, now(), 'shop_queue') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


def _minute(now) -> int:
    return int(now.hour) * 60 + int(now.minute)


def cooldown_scope() -> str:
    """2027-01-02 P5 — 실패·건너뜀(transient) 뒤 냉각 범위: global(기본·현행 = 큐 전체) | channel(그 채널만).

    기존엔 어느 채널이든 transient 실패면 큐 전체 wait_until(20분)이었다 → channel 이면 그 채널만
    channel_wait(WAIT_MINUTES) 동안 건너뛰고 다른 채널은 같은 tick 에서 계속 간다.
    429·쿼터·DB 장애(전역 원인) 증거가 있으면 scope 와 무관하게 기존 전역 wait_until 을 유지한다.
    """
    v = str(os.environ.get("SHOP_COOLDOWN_SCOPE", "global") or "global").strip().lower()
    return "channel" if v == "channel" else "global"


def _global_failure_evidence(ev: dict) -> str:
    """P5 — evidence 안에 429·쿼터·DB 장애 같은 '전역 원인' 문구가 있으면 그 문구, 없으면 ''."""
    try:
        blob = json.dumps(ev or {}, ensure_ascii=False).lower()
    except (TypeError, ValueError):
        blob = str(ev or "").lower()
    for marker in _GLOBAL_CAUSE_MARKERS:
        if marker in blob:
            return marker
    return ""


def _channel_wait_active(state: dict, channel: str, now) -> bool:
    """P5 — channel_wait[채널] 시각이 아직 지나지 않았으면 True(그 채널만 건너뛴다)."""
    m = state.get(CHANNEL_WAIT_KEY) if isinstance(state, dict) else None
    until = str((m or {}).get(channel) or "") if isinstance(m, dict) else ""
    if not until:
        return False
    try:
        u = datetime.fromisoformat(until)
    except ValueError:
        return False
    if u.tzinfo is None:
        u = u.replace(tzinfo=KST)
    return now < u.astimezone(KST)


def _mark_channel_wait(state: dict, channel: str, now) -> None:
    """P5 — 채널별 냉각 표시(channel_wait[채널] = now + WAIT_MINUTES)."""
    m = state.get(CHANNEL_WAIT_KEY) if isinstance(state.get(CHANNEL_WAIT_KEY), dict) else {}
    m[channel] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
    state[CHANNEL_WAIT_KEY] = m


def _stock_usable(today: str, state: dict | None = None, now=None) -> dict:
    """캐비넷 대기 usable — 조회 실패하면 빈 dict(출고 시도는 기존 checkout 이 판단).
    2026-12-28 WQ-1: 최근 출고(체크아웃)가 '유효 상품 0건'으로 끝난 채널은 쿨다운(checkout_empty_until) 동안 재고 0으로 본다."""
    try:
        from mw_cabinet import stock_counts
        chs = (stock_counts(today) or {}).get("channels") or {}
        out = {ch: int((chs.get(ch) or {}).get("usable") or 0) for ch in SHOP_ORDER}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"쇼핑 직렬 큐 재고 확인 실패: {type(error).__name__}: {str(error)[:120]}")
        return {}
    if isinstance(state, dict) and now is not None:
        until_map = state.get(CHECKOUT_EMPTY_KEY) if isinstance(state.get(CHECKOUT_EMPTY_KEY), dict) else {}
        for ch, until in until_map.items():
            if ch not in out:
                continue
            try:
                u = datetime.fromisoformat(str(until))
                if u.tzinfo is None:
                    u = u.replace(tzinfo=KST)
            except ValueError:
                continue
            if now < u.astimezone(KST):
                out[ch] = 0
    return out


def _request_restock(channel: str, today: str, now, urgent: bool = False, deadline: str = "") -> dict:
    """재고 0 채널 — 기존 재입고 요청(mw_restock: 같은 날 같은 채널 1회 · 하루 2건 상한)에 맡긴다.
    2027-01-01 R-4: urgent=True — 대체 소진·재고 0 긴급 입고(채널당 하루 2회 · 조용 시간 무시 · pending 이 있으면 again 합침)."""
    try:
        from mw_restock import request_restock
        return request_restock(channel, source="shop_queue", today=today, now=now,
                               urgent=bool(urgent), deadline=str(deadline or "")) or {}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"쇼핑 직렬 큐 재입고 요청 실패 {channel}: {str(error)[:120]}")
        return {}


def _spawned(db, day: str) -> list:
    """오늘 큐가 만든 1회성 슬롯(shopq-YYYYMMDD-*) — seq 순 · 각 실행 상태(run_status) 포함."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                     " select p.slot_key, coalesce(p.detail->>'queue_seq','0')::int as seq,"
                     "   coalesce(p.detail->>'channel','') as channel,"
                     "   coalesce(r.status,'') as run_status, coalesce(r.note,'') as note,"
                     "   coalesce(r.evidence,'{}'::jsonb) as evidence"
                     " from public.schedule_plan p"
                     " left join public.schedule_runs r on r.slot_key = p.slot_key"
                     "   and r.run_date = " + lit(day) + "::date and r.attempt = 1"
                     " where p.once_date = " + lit(day) + "::date"
                     "   and p.slot_key like " + lit(_PREFIX + _day8(day) + "-%")
                     + " order by seq) x")
    pre = _PREFIX + _day8(day) + "-"
    return [r for r in (rows or []) if isinstance(r, dict) and str(r.get("slot_key") or "").startswith(pre)]


def _pick_channel(db, day: str, last_channel: str, attempts=None, stock: dict | None = None):
    """다음 채널 — 미달(생성+진행 중) > 0 · 재고 usable > 0 · 채널별 시도 상한 미만인 채널 중 라운드로빈.
    반환 (channel, need, stock); 후보가 없으면 channel ''."""
    need = shortfall(db, day, SHOP_CHANNELS)
    if stock is None:
        stock = _stock_usable(day)
    att = attempts if isinstance(attempts, dict) else {}
    cands = [ch for ch in SHOP_ORDER if int(need.get(ch) or 0) > 0 and int(stock.get(ch) or 0) > 0
             and int(att.get(ch) or 0) < MAX_ATTEMPTS_PER_CHANNEL]
    if not cands:
        return "", need, stock
    start = (SHOP_ORDER.index(last_channel) + 1) % len(SHOP_ORDER) if last_channel in SHOP_ORDER else 0
    for i in range(len(SHOP_ORDER)):
        ch = SHOP_ORDER[(start + i) % len(SHOP_ORDER)]
        if ch in cands:
            return ch, need, stock
    return "", need, stock


def _mark_checkout_empty(state: dict, channel: str, now) -> None:
    """2026-12-28 WQ-1: 출고(체크아웃) 유효 상품 0건 채널 — 쿨다운(WAIT_MINUTES) 동안 재고 0으로 본다."""
    m = state.get(CHECKOUT_EMPTY_KEY) if isinstance(state.get(CHECKOUT_EMPTY_KEY), dict) else {}
    m[channel] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
    state[CHECKOUT_EMPTY_KEY] = m


def _pick_and_checkout(db, day: str, last_channel: str, attempts, state: dict, now, checkout_fn=None, cap: int | None = None):
    """2026-12-28 WQ-1: 라운드로빈 후보 채널을 돌며 '실제 출고(체크아웃)'가 성공한 유효 상품 1건을 잡는다.
    · 출고 성공 → (channel, fields, need, stock, tried) — 이 상품 필드를 담아 그때 슬롯을 만든다.
    · 출고 유효 상품 0건(또는 일시 오류) → 그 채널은 슬롯을 만들지 않고 쿨다운(checkout_empty_until), 다음 후보로 넘어간다.
    · 후보 없음/전부 실패 → channel ''.
    """
    need = shortfall(db, day, SHOP_CHANNELS)
    att = attempts if isinstance(attempts, dict) else {}
    stock = _stock_usable(day, state, now)
    n = len(SHOP_ORDER)
    start = (SHOP_ORDER.index(last_channel) + 1) % n if last_channel in SHOP_ORDER else 0
    tried: list = []
    for i in range(n):
        ch = SHOP_ORDER[(start + i) % n]
        if int(need.get(ch) or 0) <= 0 or int(att.get(ch) or 0) >= int(cap or MAX_ATTEMPTS_PER_CHANNEL):
            continue
        if _channel_wait_active(state, ch, now):     # 2027-01-02 P5 — 채널별 냉각 중인 채널은 건너뛰고 다른 채널로
            continue
        if int(stock.get(ch) or 0) <= 0:
            continue
        try:
            res = (checkout_fn or _default_checkout)(ch, day) or {}
        except Exception as error:  # noqa: BLE001 — 일시 오류 → 그 채널 쿨다운(다음 후보 시도)
            res = {"ok": False, "reason": "transient", "detail": str(error)[:140]}
        if res.get("ok"):
            return ch, (res.get("fields") or {}), need, stock, tried
        reason = str(res.get("reason") or "cabinet_empty")
        tried.append({"channel": ch, "reason": reason})
        _mark_checkout_empty(state, ch, now)
        stock[ch] = 0
        log("INFO", f"쇼핑 직렬 큐 출고 유효 상품 0건 — {ch} 슬롯 미생성 ({reason}) · {WAIT_MINUTES}분 쿨다운")
    return "", {}, need, stock, tried


def _spawn_slot(db, now, day: str, seq: int, channel: str, fields: dict | None = None) -> str:
    """다음 편 1회성 제작 슬롯 1개 — 채널 1개·count 1 (완료되면 tick 이 다음 편을 만든다).
    2026-12-28 WQ-1: fields(슬롯 생성 전에 실제 출고한 상품 필드)가 있으면 detail 에 담는다 → 제작 단계는 재출고 없이
    이 상품으로 제작회의로 간다('cabinet_precheckout' · 'assign_source'='cabinet')."""
    slot_key = f"{_PREFIX}{_day8(day)}-{int(seq):02d}"
    minute = _minute(now)
    end_min = min(minute + 60, 1439)
    title = f"[쇼핑직렬] {CHANNEL_NAMES.get(channel, channel)}"
    detail = {"runner": "server", "handler": "produce",
              "targets": [{"channel": channel, "count": 1}], "channel": channel,
              "serial_queue": True, "queue_date": day, "queue_seq": int(seq),
              "daily_target_guard": True,
              "note": "쇼핑 01:00~05:00 직렬 큐 — 1편 완료 → 다음 편 (05:00 상한)"}
    if isinstance(fields, dict) and fields:
        # 2026-12-28 WQ-1: 슬롯 생성 전 실제 출고(체크아웃) 성공한 상품 — 제작 단계 재출고 금지 표시
        detail["cabinet_precheckout"] = True
        detail["assign_source"] = "cabinet"
        detail["assigned_at"] = now.isoformat(timespec="seconds")
        for _k in CABINET_FIELDS:
            if _k in fields and fields.get(_k) is not None:
                detail[_k] = fields.get(_k)
    db.q("insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
         "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
         + lit(slot_key) + ", 'slot', 'work', '{" + str(now.isoweekday()) + "}', " + str(minute) + ", "
         + str(end_min) + ", " + lit(title[:120]) + ", " + lit(json.dumps(detail, ensure_ascii=False)) + "::jsonb, "
         "'제작', '루다', '', 60, true, " + str(1015 + int(seq)) + ", true, " + lit(day) + "::date, '{}') "
         "on conflict (slot_key) do nothing")
    return slot_key


def arm(db, now, slot=None, checkout_fn=None) -> dict:
    """01:00 `shop-serial-0100` 핸들러 — 큐를 켜고 첫 편을 만든다(다음 편은 tick 이 잇는다).
    2026-12-28 WQ-1: 첫 편도 실제 출고(체크아웃) 성공 시에만 슬롯을 만든다 — 출고 유효 상품 0건이면 슬롯 미생성·대기."""
    day = now.date().isoformat()
    minute = _minute(now)
    detail = (slot or {}).get("detail") or {}
    cutoff = int(detail.get("cutoff_min") or CUTOFF_MIN)
    tinfo = shop_targets_info(db, slot)   # 2027-01-02 STAB-1 — schedule_plan detail.targets(내수 1 + 직구 1)를 실제로 읽는다
    targets = tinfo.get("targets") or {}
    prev = load_state(db)
    if isinstance(prev, dict) and prev.get("date") == day and prev.get("active"):
        # 멱등 — 오늘 큐가 이미 살아 있으면(01:00 슬롯 재시도 등) 상태를 덮어쓰지 않는다
        return {"status": "done",
                "note": f"쇼핑 직렬 큐 이미 진행 중 — seq {int(prev.get('seq') or 0)} · 상태 유지(멱등)",
                "link": "", "evidence": {"queue": "already_active", "seq": int(prev.get("seq") or 0)}}
    if minute >= cutoff:
        return {"status": "skipped", "note": f"쇼핑 직렬 큐 — 이미 {cutoff // 60:02d}:00 상한 지남 · 다음 회차",
                "link": "", "evidence": {"queue": "late_skip", "minute": minute}}
    if not tinfo.get("ok"):
        # 2027-01-02 STAB-1 (뮤즈 필수 보완 1) — 목표 미확인(fail-closed): 기본 2 로 조용히 생성하지 않고 보류 + 재시도
        log("WARN", f"쇼핑 직렬 큐 목표 미확인({tinfo.get('source')}) — 생성 보류(fail-closed) · 재시도 대기")
        return {"status": "partial", "note": "쇼핑 직렬 큐 — 목표(detail.targets) 미확인 · 생성 보류(fail-closed)",
                "link": "", "evidence": {"queue": "targets_unverified", "source": tinfo.get("source"),
                                         "failure_class": "transient"}}
    need = shortfall(db, day, SHOP_CHANNELS)
    if all(int(need.get(ch) or 0) <= 0 for ch in SHOP_ORDER):
        return {"status": "skipped", "note": "쇼핑 직렬 큐 — 오늘 목표(내수 " + str(targets.get("comma", 2))
                + " + 직구 " + str(targets.get("commafinds", 2)) + "편) 이미 달성 · 만들 편 없음",
                "link": "", "evidence": {"queue": "already_met", "need": need, "targets": targets}}
    state = {"date": day, "active": True, "seq": 0, "last_channel": "", "wait_until": "",
             "cutoff_min": cutoff, "started_at": now.isoformat(timespec="seconds"),
             "stop_reason": "", "need_at_arm": {}, "stock_at_arm": {}, "attempts": {},
             "targets": targets, "targets_source": tinfo.get("source"), "targets_ok": True}
    if _loop_v2(db):
        state.update({"v": STATE_VERSION, "phase": "night", "trains": trains_for_day(targets),
                      "rejects": [], "urgent": {}})
        v2 = True
    else:
        state.update({"v": 1})
        v2 = False
    channel, fields, need, stock, tried = _pick_and_checkout(db, day, "", None, state, now, checkout_fn)
    state["need_at_arm"] = need
    state["stock_at_arm"] = stock
    if not channel:
        # 01:00 시점 재고 부족 — 재입고 요청(뮤즈 수시 요청) 후 20분 간격 재시도(05:00 까지)
        asked = [ch for ch in SHOP_ORDER if int(need.get(ch) or 0) > 0]
        stock_known = bool(stock)
        for ch in asked:
            if v2 and not stock_known:
                continue              # 재고 미확인(조회 실패) — 재고 0 단정 · 긴급 요청 안 함
            res = _request_restock(ch, day, now, urgent=v2, deadline=_channel_deadline(state, ch, now) if v2 else "")
            if v2 and res.get("reason") == "urgent_requested":
                urg = state.get("urgent") if isinstance(state.get("urgent"), dict) else {}
                urg[ch] = {"at": now.isoformat(timespec="seconds"), "task_id": str(res.get("task_id") or ""),
                           "reason": str(res.get("reason") or ""), "seq": 0}
                state["urgent"] = urg
        state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
        if tried:
            state[CHECKOUT_LAST_KEY] = {"at": now.isoformat(timespec="seconds"), "tried": tried}
        save_state(db, state)
        if tried:
            # 2026-12-28 WQ-1: 실제 출고(체크아웃) 유효 상품 0건 — 슬롯 생성·제작회의 진입 자체를 하지 않는다
            why = ", ".join(f"{CHANNEL_NAMES.get(t['channel'], t['channel'])} {t['reason']}" for t in tried)
            return {"status": "done",
                    "note": "쇼핑 직렬 큐 켜짐 — 출고 유효 상품 0건(" + why + ") · 슬롯 미생성 · 재입고 요청 후 "
                            + f"{WAIT_MINUTES}분 간격 재시도",
                    "link": "", "evidence": {"queue": "waiting_stock", "need": need, "stock": stock, "tried": tried}}
        if v2 and not stock_known:
            return {"status": "done",
                    "note": "쇼핑 직렬 큐 켜짐 — 재고 미확인(조회 실패) · 재고 0 단정 안 함 · "
                            + f"{WAIT_MINUTES}분 간격 재확인",
                    "link": "", "evidence": {"queue": "waiting_stock", "stock_unknown": True, "need": need, "stock": stock}}
        return {"status": "done",
                "note": "쇼핑 직렬 큐 켜짐 — 재고 0(" + ", ".join(CHANNEL_NAMES.get(c, c) for c in asked)
                        + f") · 재입고 요청 후 {WAIT_MINUTES}분 간격 재시도",
                "link": "", "evidence": {"queue": "waiting_stock", "need": need, "stock": stock}}
    key = _spawn_slot(db, now, day, 1, channel, fields=fields)
    state.update({"seq": 1, "last_channel": channel, "attempts": {channel: 1}})
    save_state(db, state)
    log("INFO", f"쇼핑 직렬 큐 시작 {day} — 1편 {channel} ({key}) · 미달 {need} · 재고 {stock}")
    return {"status": "done",
            "note": "쇼핑 직렬 큐 시작 — 미달 " + str(sum(int(v or 0) for v in need.values())) + "편 · 1편 "
                    + str(CHANNEL_NAMES.get(channel, channel)) + f" ({key})",
            "link": "", "evidence": {"queue": "started", "need": need, "stock": stock, "first_slot": key}}


def _attempt_counts(spawned: list) -> dict:
    """오늘 만든 shopq 슬롯 수로 채널별 시도 횟수를 센다(상태 복구·재동기화용)."""
    out: dict = {}
    for r in spawned or []:
        ch = str(r.get("channel") or "")
        if ch:
            out[ch] = int(out.get(ch) or 0) + 1
    return out


def _defer_for_blink(db, day: str, minute: int) -> bool:
    """03:30~05:00 사이에 오늘 `blink-daily-0330`(눈깜빡 오전 1편)이 아직 안 끝났으면 True — 쇼핑 큐가 양보한다.

    단일 스레드 tick 이라: 03:30 이 지났는데 blink 이 아직이면 plan 루프가 blink 를 먼저 돌리고(shopq 는 produce 대기),
    그 사이 큐가 새 편을 만들지 않게 막는다. blink 이 done/partial/skipped/failed/missed 로 끝났거나
    슬롯이 꺼져 있으면(또는 blink 슬롯 없음·조회 실패) 양보하지 않는다(큐가 멈추지 않게).
    """
    if minute < BLINK_YIELD_START_MIN or minute >= CUTOFF_MIN:
        return False
    try:
        rows = _rows(db, "select coalesce((select status from public.schedule_runs where slot_key = 'blink-daily-0330'"
                         " and run_date = " + lit(day) + "::date and attempt = 1), '') as status,"
                         " coalesce((select enabled from public.schedule_plan where slot_key = 'blink-daily-0330'), false) as enabled")
    except Exception as error:  # noqa: BLE001 — 조회 실패면 양보하지 않는다
        log("WARN", f"쇼핑 직렬 큐 눈깜빡 양보 확인 실패: {str(error)[:120]}")
        return False
    if not rows or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    if not row.get("enabled"):
        return False
    return str(row.get("status") or "") not in ("done", "partial", "skipped", "failed", "missed")


def _loop_v2(db) -> bool:
    """스위치 `shop.loop_v2` — 없으면 ON(대체 루프 v2 기본 · 2027-01-01 R-10). on:false 1줄로 기존 동작 복귀."""
    try:
        rows = db.q("select value from public.lab_settings where key = 'shop.loop_v2' limit 1")
    except Exception:  # noqa: BLE001 — 조회 실패면 기본(ON)
        return True
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        if isinstance(value, dict) and "on" in value:
            return bool(value.get("on"))
    return True


def trains_for_day(targets=None) -> list:
    """R-5/R-7 — 오늘의 공개 열차(공개 시각표 = mw_publish.SHOP_PUBLISH_SLOTS · 마감 = 공개 − 60분).
    2027-01-02 STAB-1: targets(채널별 목표 dict · schedule_plan.detail.targets 1+1)를 주면 채널별 목표 수만큼
    앞 열차부터 만든다(목표 1 → comma 09:30 · commafinds 11:30 2열차). targets=None 이면 target_for(ch)(2) → 4열차(기존 호환)."""
    want: dict = {}
    for ch in SHOP_ORDER:
        n = 0
        if isinstance(targets, dict):
            try:
                n = int(targets.get(ch) or 0)
            except (TypeError, ValueError):
                n = 0
        if n <= 0:
            n = int(target_for(ch))
        want[ch] = max(1, n)
    out: list = []
    for spec in TRAIN_SPECS:
        ch = str(spec.get("channel") or "")
        if sum(1 for t in out if t.get("channel") == ch) >= int(want.get(ch, 1)):
            continue
        out.append(dict(spec, status="waiting", tried=0))
    return out


def _deadline_dt(day: str, hhmm: str) -> datetime:
    hh, mm = str(hhmm or "00:00").split(":")
    y, m, d = (int(x) for x in str(day)[:10].split("-"))
    return datetime(y, m, d, int(hh), int(mm), tzinfo=KST)


def deadline_passed(deadline_hhmm: str, now, day: str | None = None) -> bool:
    """R-8 ⑬ — 열차 마감(KST hh:mm)이 지났는가. now 는 KST 기준(naive 면 KST 로 본다 · UTC 오판 0)."""
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    now = now.astimezone(KST)
    day = day or now.date().isoformat()
    return now >= _deadline_dt(day, deadline_hhmm)


def sync_trains(state: dict, need: dict, now) -> list:
    """열차 상태 동기화 — 채널별 달성 편수(2 − 미달)만큼 앞 열차를 done, 마감 지난 미달 열차는 deadline_missed."""
    trains = state.get("trains")
    if not isinstance(trains, list) or not trains:
        return []
    missed = []
    for ch in SHOP_ORDER:
        ch_trains = [t for t in (trains or []) if t.get("channel") == ch]
        goal = len(ch_trains)   # 2027-01-02 STAB-1 — 그 채널의 오늘 목표 = 그 채널 열차 수(목표 1이면 열차 1개)
        done_want = max(0, min(len(ch_trains), goal - int((need or {}).get(ch) or 0)))
        for i, t in enumerate(ch_trains):
            if t.get("status") == "done":
                continue
            if i < done_want:
                t["status"] = "done"
            elif t.get("status") != "deadline_missed" and deadline_passed(t.get("deadline") or "23:59", now):
                t["status"] = "deadline_missed"
                missed.append({"no": t.get("no"), "channel": ch, "deadline": t.get("deadline")})
    return missed


def _wait_minutes(now) -> int:
    """대기 간격 — 야간 20분 · 낮(05:00 이후 캐치업) 30분 (R-5)."""
    return WAIT_MINUTES if _minute(now) < CUTOFF_MIN else WAIT_MINUTES_DAY


def _channel_deadline(state: dict, channel: str, now) -> str:
    """그 채널에서 아직 못 채운 가장 이른 열차의 마감 hh:mm — 없으면 ''."""
    for t in (state.get("trains") or []):
        if t.get("channel") == channel and t.get("status") == "waiting" and not deadline_passed(t.get("deadline") or "23:59", now):
            return str(t.get("deadline") or "")
    return ""


def _is_transient_result(ev: dict) -> bool:
    """슬롯 실행 결과가 일시(transient) 실패인가 — 그때만 20분 냉각한다(결정적 불합격은 냉각 0)."""
    ev = ev if isinstance(ev, dict) else {}
    # 2027-01-02 FLOW — AI 클립 대기(flow_await_clip · failure_class=pending)는 실패가 아니라 '대기'다
    #   → transient 냉각으로 세지 않고 바로 다음 편으로 넘어간다(같은 job_id 멱등 · 도착 시 poll 이 자동 조립)
    if (str(ev.get("fail_cause") or "") == "flow_await_clip"
            or str(ev.get("reason") or "") == "flow_await_clip"
            or bool(ev.get("flow_await_clip"))
            or str(ev.get("failure_class") or "") == "pending"):
        return False
    if str(ev.get("failure_class") or "") == "transient":
        return True
    for item in (ev.get("skipped") or []):
        if isinstance(item, dict) and str(item.get("failure_class") or "") == "transient":
            return True
    return False


def _handle_substitute_exhausted(db, state: dict, channel: str, ev: dict, now, day: str) -> dict:
    """R-3/R-4 — 대체 소진 슬롯 결과 → 긴급 입고 요청(채널당 하루 2회) + 대기. 반환: 재입고 요청 결과."""
    if channel:
        state["wait_until"] = (now + timedelta(minutes=_wait_minutes(now))).isoformat(timespec="seconds")
    rejects = state.get("rejects") if isinstance(state.get("rejects"), list) else []
    for item in ((ev or {}).get("tried") or [])[:8]:
        if isinstance(item, dict):
            rejects.append({"topic": str(item.get("topic") or "")[:80], "cause": str(item.get("cause") or ""),
                            "code": str(item.get("code") or ""), "at": now.isoformat(timespec="seconds")})
    state["rejects"] = rejects[-40:]
    res = {}
    if channel:
        deadline = _channel_deadline(state, channel, now)
        res = _request_restock(channel, day, now, urgent=True, deadline=deadline)
        urg = state.get("urgent") if isinstance(state.get("urgent"), dict) else {}
        urg[channel] = {"at": now.isoformat(timespec="seconds"), "deadline": deadline,
                        "task_id": str(res.get("task_id") or ""), "reason": str(res.get("reason") or ""),
                        "seq": int(state.get("seq") or 0)}
        state["urgent"] = urg
    save_state(db, state)
    return res or {}


def tick(db, now=None, checkout_fn=None) -> int:
    """매 tick 호출(mw_routines.tick) — 앞 편이 끝났으면 다음 편 하나만 만든다. 만든 편 수를 돌려준다.

    2027-01-01 R-1~R-7 v2 (상태 `v:2` · 스위치 `shop.loop_v2`):
      ⑴ 05:00 상한은 '야간 직렬 창 종료' — 종료가 아니라 낮 대기(phase=day)로 전환해 캐치업 슬롯이 이어 간다.
      ⑵ 열차(T1~T4) 마감(공개−60분)까지 못 채운 열차는 deadline_missed — 남은 열차가 없으면 _finish(deadline_missed)+비상 1회.
      ⑶ 결정적(deterministic) 불합격은 냉각 0분 — 바로 다음 편을 만든다(transient 만 20분 냉각).
      ⑷ 재고 0 → urgent 긴급 입고 요청(채널당 하루 2회) + 20분(낮 30분) 뒤 재시도 · active:true 유지(종료 0).
      ⑸ 재고 조회 실패(미확인)는 '재고 0'으로 단정하지 않는다 — 요청 없이 대기만.
      ⑹ 채널별 슬롯 상한 MAX_SLOTS_PER_CHANNEL_DAY(4) 소진 → _finish(substitute_exhausted) + 긴급.
    """
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    now = now.astimezone(KST)
    day = now.date().isoformat()
    minute = _minute(now)
    state = load_state(db)
    if isinstance(state, dict) and state.get("date") == day and state.get("active") is False:
        return 0                                  # 오늘 정상 종료(목표 달성·열차 마감·대체 소진) — 더 안 만든다
    active = isinstance(state, dict) and state.get("date") == day and bool(state.get("active"))
    spawned = _spawned(db, day)
    if not active and not spawned:
        return 0
    # 2027-01-02 STAB-1 — 목표(1+1) 확인. tick 조회 실패 시 arm 때 검증된 state.targets 로 대체,
    #   둘 다 없으면 목표 미확인(fail-closed) — 새 편 생성·phase=day 캐치업을 보류한다(뮤즈 필수 보완 1).
    tinfo = shop_targets_info(db)
    t_ok = bool(tinfo.get("ok"))
    if not t_ok and isinstance(state, dict) and state.get("targets_ok") is True and isinstance(state.get("targets"), dict):
        targets = state["targets"]
        t_ok = True
    else:
        targets = tinfo.get("targets") or {}
    if not active:
        # 상태 유실·손상 복구 — 오늘 큐가 만든 슬롯이 남아 있으면 마지막 편 기준으로 상태를 되살린다(멱등)
        last0 = sorted(spawned, key=lambda r: int(r.get("seq") or 0))[-1]
        state = {"date": day, "active": True, "seq": int(last0.get("seq") or 0),
                 "last_channel": str(last0.get("channel") or ""), "wait_until": "",
                 "cutoff_min": CUTOFF_MIN, "started_at": now.isoformat(timespec="seconds"),
                 "stop_reason": "", "attempts": _attempt_counts(spawned),
                 "v": STATE_VERSION, "phase": "night" if minute < CUTOFF_MIN else "day",
                 "targets": targets, "targets_ok": bool(t_ok), "trains": trains_for_day(targets),
                 "rejects": [], "urgent": {},
                 "recovered_at": now.isoformat(timespec="seconds")}
        save_state(db, state)
        log("WARN", f"쇼핑 직렬 큐 상태 유실 — 오늘 슬롯 {len(spawned)}개로 상태 복구(seq {state['seq']})")
    v2 = int(state.get("v") or 0) >= STATE_VERSION
    cutoff = int(state.get("cutoff_min") or CUTOFF_MIN)
    seq = int(state.get("seq") or 0)
    attempts = state.get("attempts") if isinstance(state.get("attempts"), dict) else {}
    if v2 and not t_ok:
        state["wait_until"] = (now + timedelta(minutes=_wait_minutes(now))).isoformat(timespec="seconds")
        save_state(db, state)
        log("WARN", f"쇼핑 직렬 큐 목표 미확인({tinfo.get('source')}) — fail-closed · 생성 보류 · {_wait_minutes(now)}분 뒤 재확인")
        return 0
    if v2 and not isinstance(state.get("trains"), list):
        state["trains"] = trains_for_day(targets)
    if v2 and "phase" not in state:
        state["phase"] = "night" if minute < cutoff else "day"

    # ⑴ 상태 저장 실패 등으로 DB 에 더 뒤 편 슬롯이 이미 있으면 그 기준으로 맞춘다(상태→DB 재동기화)
    max_seq = max([int(r.get("seq") or 0) for r in spawned] or [0])
    if max_seq > seq:
        lastr = sorted(spawned, key=lambda r: int(r.get("seq") or 0))[-1]
        seq = max_seq
        state["seq"] = seq
        state["last_channel"] = str(lastr.get("channel") or state.get("last_channel") or "")
        attempts = _attempt_counts(spawned)
        state["attempts"] = attempts
        save_state(db, state)
        log("WARN", f"쇼핑 직렬 큐 seq 재동기화 — DB 최대 seq {seq}")
    elif not attempts and spawned:
        attempts = _attempt_counts(spawned)
        state["attempts"] = attempts

    # ⑵ 05:00 — v2: 종료가 아니라 낮 대기(phase=day) 전환(캐치업 슬롯이 이어 간다) · v1: 기존 cutoff 종료
    if minute >= cutoff:
        if not v2:
            _finish(db, now, state, "cutoff", spawned)
            return 0
        if state.get("phase") != "day":
            state["phase"] = "day"
            state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES_DAY)).isoformat(timespec="seconds")
            state["cutoff_at"] = now.isoformat(timespec="seconds")
            save_state(db, state)
            log("INFO", f"쇼핑 직렬 큐 야간 창 종료(05:00) — 종료 아님 · 낮 대기 전환(캐치업이 이어 간다 · seq {seq})")
            return 0

    # ⑶ 앞 편이 남아 있으면 기다린다 — 한 번에 제작 1편(직렬)
    if seq >= 1:
        last = next((r for r in spawned if int(r.get("seq") or 0) == seq), None)
        st = str((last or {}).get("run_status") or "")
        if last is None:
            _finish(db, now, state, "slot_missing", spawned)
            return 0
        if st in ("", "running", "retry"):
            return 0
        if st in ("failed", "skipped") and str(state.get("last_result_seq") or "") != str(seq):
            ev = last.get("evidence") if isinstance(last.get("evidence"), dict) else {}
            state["last_result_seq"] = seq
            ch_last = str(last.get("channel") or "")
            if v2 and ev.get("substitute_exhausted"):
                res = _handle_substitute_exhausted(db, state, ch_last, ev, now, day)
                log("INFO", f"쇼핑 직렬 큐 대체 소진 {seq}편({ch_last}) — 긴급 입고 요청 {res.get('reason') or '?'} · "
                            f"{_wait_minutes(now)}분 뒤 재시도")
                return 0
            if v2 and not _is_transient_result(ev) and not ev.get("blocked"):
                # 결정적 불합격은 냉각 0분 — 같은 tick 에서 바로 다음 편을 만든다(아래 계속)
                save_state(db, state)
                log("INFO", f"쇼핑 직렬 큐 {seq}편 {st}(결정적) — 냉각 0분 · 바로 다음 편")
            else:
                # 실패·건너뜀(transient) 뒤 같은 자리에서 바로 다시 만들지 않는다 — 20분 냉각
                # 2027-01-02 P5 — SHOP_COOLDOWN_SCOPE=channel 이면 그 채널만 냉각(다른 채널은 같은 tick 에서 계속).
                #   429·쿼터·DB 장애 같은 전역 원인 증거·blocked 는 scope 무관하게 기존 전역 냉각 유지.
                _gmark = _global_failure_evidence(ev) if cooldown_scope() == "channel" else ""
                if cooldown_scope() == "channel" and ch_last and not _gmark and not ev.get("blocked"):
                    _mark_channel_wait(state, ch_last, now)
                    save_state(db, state)
                    log("INFO", f"쇼핑 직렬 큐 채널 냉각 — {seq}편 {ch_last} {st} · {WAIT_MINUTES}분 뒤 재시도(다른 채널 계속)")
                else:
                    state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
                    save_state(db, state)
                    log("INFO", f"쇼핑 직렬 큐 냉각 — {seq}편 {st} · {WAIT_MINUTES}분 뒤 재시도"
                                + (f" (전역 원인 증거: {_gmark})" if _gmark else ""))
                    return 0
    # ⑷ v2 열차 동기화 · 목표 달성/열차 마감 확인
    if v2:
        try:
            need_now = shortfall(db, day, SHOP_CHANNELS)
        except Exception as error:  # noqa: BLE001 — 집계 실패면 이번 tick 은 만들지 않는다
            log("WARN", f"쇼핑 직렬 큐 열차 확인 실패: {str(error)[:120]}")
            return 0
        before = json.dumps(state.get("trains"), sort_keys=True, ensure_ascii=False)
        missed = sync_trains(state, need_now, now)
        if json.dumps(state.get("trains"), sort_keys=True, ensure_ascii=False) != before or missed:
            save_state(db, state)
        pending_ch = [ch for ch in SHOP_ORDER if int(need_now.get(ch) or 0) > 0]
        inflight = [str(r.get("slot_key") or "") for r in spawned
                    if str(r.get("run_status") or "") in ("", "running", "retry")]
        if missed and not pending_ch and not inflight:
            _finish(db, now, state, "done", spawned)
            return 0
        if pending_ch and not inflight:
            waiting_left = [t for t in (state.get("trains") or [])
                            if t.get("channel") in pending_ch and t.get("status") == "waiting"]
            if not waiting_left:
                _finish(db, now, state, "deadline_missed", spawned)
                return 0

    # ⑸ 대기(재고 0 · 냉각) 중이면 아무 것도 안 함
    wait_until = str(state.get("wait_until") or "")
    if wait_until:
        try:
            wu = datetime.fromisoformat(wait_until)
            if wu.tzinfo is None:
                wu = wu.replace(tzinfo=KST)
            if now < wu.astimezone(KST):
                return 0
        except ValueError:
            pass

    # ⑹ 눈깜빡 오전 슬롯(03:30) 우선 양보 — v2 는 양보 상한 BLINK_YIELD_MAX_MIN(10분)
    if _defer_for_blink(db, day, minute):
        yielded_at = str(state.get("yield_blink_at") or "")
        capped = False
        if v2 and yielded_at:
            try:
                y_at = datetime.fromisoformat(yielded_at)
                if y_at.tzinfo is None:
                    y_at = y_at.replace(tzinfo=KST)
                capped = (now - y_at.astimezone(KST)).total_seconds() >= BLINK_YIELD_MAX_MIN * 60
            except ValueError:
                capped = False
        if not capped:
            if str(state.get("yield_blink") or "") != day:
                state["yield_blink"] = day
                state["yield_blink_at"] = now.isoformat(timespec="seconds")
                save_state(db, state)
                log("INFO", "쇼핑 직렬 큐 양보 — 눈깜빡 오전 슬롯(03:30) 끝날 때까지 다음 편 보류")
            return 0

    channel, fields, need, stock, tried = _pick_and_checkout(
        db, day, str(state.get("last_channel") or ""), attempts, state, now, checkout_fn,
        cap=MAX_SLOTS_PER_CHANNEL_DAY if v2 else MAX_ATTEMPTS_PER_CHANNEL)
    if not channel:
        if tried:
            # 2026-12-28 WQ-1: 실제 출고(체크아웃) 유효 상품 0건 — 빈 껍데기 슬롯을 만들지 않고 쿨다운 뒤 다시 본다
            state["wait_until"] = (now + timedelta(minutes=_wait_minutes(now) if v2 else WAIT_MINUTES)).isoformat(timespec="seconds")
            state[CHECKOUT_LAST_KEY] = {"at": now.isoformat(timespec="seconds"), "tried": tried}
            save_state(db, state)
            log("INFO", f"쇼핑 직렬 큐 대기 — 출고 유효 상품 0건("
                        + ", ".join(f"{t['channel']} {t['reason']}" for t in tried)
                        + f") · 슬롯 미생성 · {_wait_minutes(now) if v2 else WAIT_MINUTES}분 뒤 재시도")
            return 0
        pending_need = [ch for ch in SHOP_ORDER if int(need.get(ch) or 0) > 0]
        if not pending_need:
            _finish(db, now, state, "done", spawned)
            return 0
        _cap = MAX_SLOTS_PER_CHANNEL_DAY if v2 else MAX_ATTEMPTS_PER_CHANNEL
        left = [ch for ch in pending_need if int(attempts.get(ch) or 0) < _cap]
        if left:
            stock_known = bool(stock)
            for ch in left:            # 재고 부족 → (v2) 긴급 입고 요청 + 20/30분 뒤 재시도
                if v2 and not stock_known:
                    continue           # ⑸ 재고 '미확인'(조회 실패) — 재고 0 으로 단정하지 않는다
                _request_restock(ch, day, now, urgent=v2, deadline=_channel_deadline(state, ch, now) if v2 else "")
            state["wait_until"] = (now + timedelta(minutes=_wait_minutes(now) if v2 else WAIT_MINUTES)).isoformat(timespec="seconds")
            save_state(db, state)
            if v2 and not stock_known:
                log("INFO", "쇼핑 직렬 큐 대기 — 재고 미확인(조회 실패) · 재고 0 단정 안 함 · "
                            f"{_wait_minutes(now)}분 뒤 재확인")
            else:
                log("INFO", f"쇼핑 직렬 큐 대기 — 재고 0 · {'긴급 입고 요청' if v2 else '재입고 요청'} · "
                            f"{_wait_minutes(now) if v2 else WAIT_MINUTES}분 뒤 재시도 (need={need}, stock={stock})")
            return 0
        _finish(db, now, state, "substitute_exhausted" if v2 else "attempt_cap", spawned)   # 채널별 슬롯 상한 소진
        return 0

    seq += 1
    key = _spawn_slot(db, now, day, seq, channel, fields=fields)
    attempts[channel] = int(attempts.get(channel) or 0) + 1
    state.update({"seq": seq, "last_channel": channel, "wait_until": "", "attempts": attempts})
    save_state(db, state)
    log("INFO", f"쇼핑 직렬 큐 다음 편 {seq} — {channel} ({key})")
    return 1


def _finish(db, now, state: dict, reason: str, spawned: list) -> None:
    """큐 종료 — 상태를 끄고 `shop-serial-0100` 실행 기록(schedule_runs)을 최종 결과로 갱신한다.

    2027-01-01 R-3/R-7: "안전 중단" 문구 폐지 — 미달은 대체 소진/열차 마감 미달 + 비상 알림 1회로 기록한다.
    """
    day = str(state.get("date") or now.date().isoformat())
    counts_failed = False
    try:
        counts = shortfall(db, day, SHOP_CHANNELS)
    except Exception as error:  # noqa: BLE001 — 집계 실패를 '미달 0'으로 읽어 done 이라 찍지 않는다(partial 로 기록)
        log("WARN", f"쇼핑 직렬 큐 종료 집계 실패: {str(error)[:120]}")
        counts = {}
        counts_failed = True
    remaining = {ch: int(v) for ch, v in counts.items() if int(v or 0) > 0}
    produced = sum(1 for r in (spawned or []) if str(r.get("run_status") or "") in ("done", "partial"))
    # 진행 중(미시작·running·retry) 편이 하나라도 남으면 목표 달성으로 찍지 않는다
    inflight = [str(r.get("slot_key") or "") for r in (spawned or [])
                if str(r.get("run_status") or "") in ("", "running", "retry")]
    rem_txt = ("남은 " + str(sum(remaining.values())) + "편("
               + ", ".join(f"{CHANNEL_NAMES.get(c, c)} {n}" for c, n in remaining.items()) + ")") if remaining else ""
    if counts_failed:
        status = "partial"
        tail = "종료 집계 실패 — 목표 달성 확인 못 함(partial 로 기록)"
    elif not remaining and not inflight:
        status, tail = "done", "오늘 목표 달성"
    else:
        status = "partial"
        if remaining:
            if reason == "cutoff":
                tail = "05:00 야간 창 종료 — " + rem_txt + " · 다음 회차 01:00 재계산"
            elif reason == "attempt_cap":
                tail = f"채널별 시도 상한({MAX_ATTEMPTS_PER_CHANNEL}회) 소진 — " + rem_txt
            elif reason == "substitute_exhausted":
                tail = (f"채널별 슬롯 상한({MAX_SLOTS_PER_CHANNEL_DAY}회) 소진 · 대체 소진 — " + rem_txt
                        + " · 뮤즈 긴급 입고 요청 · 비상 알림 1회")
            elif reason == "deadline_missed":
                tail = "열차 마감 미달 — " + rem_txt + " · 대체 소진/재고 0 · 비상 알림 1회"
            elif reason == "slot_missing":
                tail = "직렬 슬롯 행 없음 — " + rem_txt
            else:
                tail = rem_txt
        else:
            tail = "진행 중 " + str(len(inflight)) + "편 결과 대기(" + ", ".join(inflight) + ")"
            if reason == "cutoff":
                tail = "05:00 야간 창 종료 — " + tail
    note = f"쇼핑 직렬 큐 종료({reason}) — 생성 시도 {len(spawned or [])}편(완료 {produced}) · {tail}"
    ev = {"queue_finished": reason, "queue_remaining": remaining, "queue_inflight": inflight,
          "queue_counts_failed": bool(counts_failed),
          "queue_spawned": [str(r.get("slot_key") or "") for r in (spawned or [])],
          "queue_rejects": (state.get("rejects") or [])[-12:]}
    try:
        db.q("update public.schedule_runs set status = " + lit(status) + ", finished_at = now(), note = "
             + lit(note[:2000]) + ", updated_at = now(), evidence = coalesce(evidence, '{}'::jsonb) || "
             + lit(json.dumps(ev, ensure_ascii=False)) + "::jsonb where slot_key = " + lit(RUN_SLOT_KEY)
             + " and run_date = " + lit(day) + "::date and attempt = 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"쇼핑 직렬 큐 종료 기록 실패: {str(error)[:140]}")
    if reason == "deadline_missed" and remaining and not state.get("alerted_at"):
        # P-3 비상 — 열차 마감까지 성공 0 (대체 소진 + 입고 요청 뒤에도) → 채팅 1회(07:00 이전은 조용히 → 09:00 브리핑)
        state["alerted_at"] = now.isoformat(timespec="seconds")
        try:
            from mw_messages import insert_reply
            insert_reply(db, "ruda",
                         f"🚨 [쇼핑 열차 마감 미달] {day} — {rem_txt} · 대체 소진/재고 0 · 남은 열차 0 → 비상 확인", None)
        except Exception as error:  # noqa: BLE001 — 알림 실패가 종료 기록을 막지 않는다
            log("WARN", f"쇼핑 직렬 큐 비상 알림 실패: {str(error)[:140]}")
    state.update({"active": False, "finished_at": now.isoformat(timespec="seconds"),
                  "stop_reason": reason, "remaining": remaining})
    save_state(db, state)
    log("INFO", f"쇼핑 직렬 큐 종료 — reason={reason} · 남은 {remaining}")
