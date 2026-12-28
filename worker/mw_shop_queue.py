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
from datetime import datetime, timedelta

from mw_core import KST, lit, log
from mw_daily_target import CHANNEL_NAMES, SHOP_CHANNELS, shop_shortfall as shortfall   # 2026-12-29 SD — 당일 publishAt 상한(전날 지연분) 차감

STATE_KEY = "shop_queue.state"
SHOP_ORDER = ("comma", "commafinds")
CUTOFF_MIN = 300          # 05:00 — 이 시각부터 새 편을 만들지 않는다
WAIT_MINUTES = 20         # 재고 0 → 재입고 요청 후 재확인 간격(분) · 실패·건너뜀 뒤 재시도 냉각도 같다
MAX_ATTEMPTS_PER_CHANNEL = 3   # 채널별 하루 시도(슬롯 생성) 상한 — 재고를 안 쓰는 skipped 반복으로 05:00 까지 도는 것을 막는다
BLINK_YIELD_START_MIN = 210    # 03:30 — 눈깜빡 오전 슬롯(blink-daily-0330) 이 아직 안 끝났으면 새 쇼핑 편을 만들지 않고 양보
RUN_SLOT_KEY = "shop-serial-0100"
_PREFIX = "shopq-"
# 2026-12-28 WQ-1 (대표님 05:45 "출고 되는 상품이 없는데 제작회의 난 작업 슬롯이 배정" — 출고 0건 스킵):
#   슬롯을 만들기 전에 실제 출고(cabinet checkout)를 먼저 시도한다 — 유효 상품 0건이면 슬롯 생성·제작회의 진입 자체를 하지 않는다.
#   출고 0건으로 끝난 채널은 CHECKOUT_EMPTY_KEY 쿨다운(WAIT_MINUTES) 동안 재고 0으로 본다.
CHECKOUT_EMPTY_KEY = "checkout_empty_until"
CHECKOUT_LAST_KEY = "checkout_empty_last"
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


def _request_restock(channel: str, today: str, now) -> dict:
    """재고 0 채널 — 기존 재입고 요청(mw_restock: 같은 날 같은 채널 1회 · 하루 2건 상한)에 맡긴다."""
    try:
        from mw_restock import request_restock
        return request_restock(channel, source="shop_queue", today=today, now=now) or {}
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


def _pick_and_checkout(db, day: str, last_channel: str, attempts, state: dict, now, checkout_fn=None):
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
        if int(need.get(ch) or 0) <= 0 or int(att.get(ch) or 0) >= MAX_ATTEMPTS_PER_CHANNEL:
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
    prev = load_state(db)
    if isinstance(prev, dict) and prev.get("date") == day and prev.get("active"):
        # 멱등 — 오늘 큐가 이미 살아 있으면(01:00 슬롯 재시도 등) 상태를 덮어쓰지 않는다
        return {"status": "done",
                "note": f"쇼핑 직렬 큐 이미 진행 중 — seq {int(prev.get('seq') or 0)} · 상태 유지(멱등)",
                "link": "", "evidence": {"queue": "already_active", "seq": int(prev.get("seq") or 0)}}
    if minute >= cutoff:
        return {"status": "skipped", "note": f"쇼핑 직렬 큐 — 이미 {cutoff // 60:02d}:00 상한 지남 · 다음 회차",
                "link": "", "evidence": {"queue": "late_skip", "minute": minute}}
    need = shortfall(db, day, SHOP_CHANNELS)
    if all(int(need.get(ch) or 0) <= 0 for ch in SHOP_ORDER):
        return {"status": "skipped", "note": "쇼핑 직렬 큐 — 오늘 목표(채널당 2편) 이미 달성 · 만들 편 없음",
                "link": "", "evidence": {"queue": "already_met", "need": need}}
    state = {"date": day, "active": True, "seq": 0, "last_channel": "", "wait_until": "",
             "cutoff_min": cutoff, "started_at": now.isoformat(timespec="seconds"),
             "stop_reason": "", "need_at_arm": {}, "stock_at_arm": {}, "attempts": {}}
    channel, fields, need, stock, tried = _pick_and_checkout(db, day, "", None, state, now, checkout_fn)
    state["need_at_arm"] = need
    state["stock_at_arm"] = stock
    if not channel:
        # 01:00 시점 재고 부족 — 재입고 요청(뮤즈 수시 요청) 후 20분 간격 재시도(05:00 까지)
        asked = [ch for ch in SHOP_ORDER if int(need.get(ch) or 0) > 0]
        for ch in asked:
            _request_restock(ch, day, now)
        state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
        if tried:
            state[CHECKOUT_LAST_KEY] = {"at": now.isoformat(timespec="seconds"), "tried": tried}
        save_state(db, state)
        if tried:
            # 2026-12-28 WQ-1: 실제 출고(체크아웃) 유효 상품 0건 — 슬롯 생성·제작회의 진입 자체를 하지 않는다
            why = ", ".join(f"{CHANNEL_NAMES.get(t['channel'], t['channel'])} {t['reason']}" for t in tried)
            return {"status": "done",
                    "note": "쇼핑 직렬 큐 켜짐 — 출고 유효 상품 0건(" + why + ") · 슬롯 미생성 · 재입고 요청 후 "
                            + f"{WAIT_MINUTES}분 간격 재시도(05:00 상한)",
                    "link": "", "evidence": {"queue": "waiting_stock", "need": need, "stock": stock, "tried": tried}}
        return {"status": "done",
                "note": "쇼핑 직렬 큐 켜짐 — 재고 0(" + ", ".join(CHANNEL_NAMES.get(c, c) for c in asked)
                        + f") · 재입고 요청 후 {WAIT_MINUTES}분 간격 재시도(05:00 상한)",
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


def tick(db, now=None, checkout_fn=None) -> int:
    """매 tick 호출(mw_routines.tick) — 앞 편이 끝났으면 다음 편 하나만 만든다. 만든 편 수를 돌려준다.

    ⑴ 05:00 상한은 앞 편이 running 이어도 그 시각에 바로 종료 기록하고 새 편은 만들지 않는다.
    ⑵ 상태(lab_settings)가 유실·손상돼도 오늘 shopq-* 슬롯이 남아 있으면 DB 에서 상태를 다시 세워 이어 간다.
    ⑶ 앞 편이 failed/skipped 면 같은 자리에서 20분 냉각 뒤 재시도(채널별 시도 상한 MAX_ATTEMPTS_PER_CHANNEL 회).
    """
    now = now or datetime.now(KST)
    day = now.date().isoformat()
    minute = _minute(now)
    state = load_state(db)
    if isinstance(state, dict) and state.get("date") == day and state.get("active") is False:
        return 0                                  # 오늘 정상 종료(목표 달성·상한·시도 상한) — 더 안 만든다
    active = isinstance(state, dict) and state.get("date") == day and bool(state.get("active"))
    spawned = _spawned(db, day)
    if not active:
        if not spawned:
            return 0
        # 상태 유실·손상 복구 — 오늘 큐가 만든 슬롯이 남아 있으면 마지막 편 기준으로 상태를 되살린다(멱등)
        last0 = sorted(spawned, key=lambda r: int(r.get("seq") or 0))[-1]
        state = {"date": day, "active": True, "seq": int(last0.get("seq") or 0),
                 "last_channel": str(last0.get("channel") or ""), "wait_until": "",
                 "cutoff_min": CUTOFF_MIN, "started_at": now.isoformat(timespec="seconds"),
                 "stop_reason": "", "attempts": _attempt_counts(spawned),
                 "recovered_at": now.isoformat(timespec="seconds")}
        save_state(db, state)
        log("WARN", f"쇼핑 직렬 큐 상태 유실 — 오늘 슬롯 {len(spawned)}개로 상태 복구(seq {state['seq']})")
    cutoff = int(state.get("cutoff_min") or CUTOFF_MIN)
    seq = int(state.get("seq") or 0)
    attempts = state.get("attempts") if isinstance(state.get("attempts"), dict) else {}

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

    # ⑵ 05:00 상한 — 새 편을 만들지 않고 안전 중단 + 남은 편수 기록(앞 편이 running 이어도 기록)
    if minute >= cutoff:
        _finish(db, now, state, "cutoff", spawned)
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
            # 실패·건너뜀 뒤 같은 자리에서 바로 다시 만들지 않는다 — 20분 냉각(시도 상한과 함께)
            state["last_result_seq"] = seq
            state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
            save_state(db, state)
            log("INFO", f"쇼핑 직렬 큐 냉각 — {seq}편 {st} · {WAIT_MINUTES}분 뒤 재시도")
            return 0

    # ⑷ 대기(재고 0 · 냉각) 중이면 아무 것도 안 함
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

    # ⑸ 눈깜빡 오전 슬롯(03:30) 우선 양보 — 03:30~05:00 사이에 오늘 blink-daily-0330 이 아직 안 끝났으면
    #    다음 shopq 편을 만들지 않는다(단일 스레드 tick — plan 루프가 blink 를 먼저 돌린다 · 하루 한 번만 로그)
    if _defer_for_blink(db, day, minute):
        if str(state.get("yield_blink") or "") != day:
            state["yield_blink"] = day
            save_state(db, state)
            log("INFO", "쇼핑 직렬 큐 양보 — 눈깜빡 오전 슬롯(03:30) 끝날 때까지 다음 편 보류")
        return 0

    channel, fields, need, stock, tried = _pick_and_checkout(
        db, day, str(state.get("last_channel") or ""), attempts, state, now, checkout_fn)
    if not channel:
        if tried:
            # 2026-12-28 WQ-1: 실제 출고(체크아웃) 유효 상품 0건 — 빈 껍데기 슬롯을 만들지 않고 쿨다운 뒤 다시 본다
            state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
            state[CHECKOUT_LAST_KEY] = {"at": now.isoformat(timespec="seconds"), "tried": tried}
            save_state(db, state)
            log("INFO", f"쇼핑 직렬 큐 대기 — 출고 유효 상품 0건("
                        + ", ".join(f"{t['channel']} {t['reason']}" for t in tried)
                        + f") · 슬롯 미생성 · {WAIT_MINUTES}분 뒤 재시도")
            return 0
        pending_need = [ch for ch in SHOP_ORDER if int(need.get(ch) or 0) > 0]
        if not pending_need:
            _finish(db, now, state, "done", spawned)
            return 0
        left = [ch for ch in pending_need if int(attempts.get(ch) or 0) < MAX_ATTEMPTS_PER_CHANNEL]
        if left:
            for ch in left:            # 재고 부족 → 재입고 요청(중복 방지는 mw_restock) + 20분 뒤 재시도
                _request_restock(ch, day, now)
            state["wait_until"] = (now + timedelta(minutes=WAIT_MINUTES)).isoformat(timespec="seconds")
            save_state(db, state)
            log("INFO", f"쇼핑 직렬 큐 대기 — 재고 0 · {WAIT_MINUTES}분 뒤 재시도 (need={need}, stock={stock})")
            return 0
        _finish(db, now, state, "attempt_cap", spawned)   # 채널별 시도 상한 소진 — 남은 편수 기록
        return 0

    seq += 1
    key = _spawn_slot(db, now, day, seq, channel, fields=fields)
    attempts[channel] = int(attempts.get(channel) or 0) + 1
    state.update({"seq": seq, "last_channel": channel, "wait_until": "", "attempts": attempts})
    save_state(db, state)
    log("INFO", f"쇼핑 직렬 큐 다음 편 {seq} — {channel} ({key})")
    return 1


def _finish(db, now, state: dict, reason: str, spawned: list) -> None:
    """큐 종료 — 상태를 끄고 `shop-serial-0100` 실행 기록(schedule_runs)을 최종 결과로 갱신한다."""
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
    # 진행 중(미시작·running·retry) 편이 하나라도 남으면 목표 달성으로 찍지 않는다 — 결과가 failed·skipped 여도
    #   큐는 이미 끝나 재시도가 없으므로 "오늘 목표 달성" 은 미달 0 + 진행 중 0 둘 다일 때만(v1.3 · 뮤즈 276 필수 2).
    inflight = [str(r.get("slot_key") or "") for r in (spawned or [])
                if str(r.get("run_status") or "") in ("", "running", "retry")]
    if counts_failed:
        status = "partial"
        tail = "종료 집계 실패 — 목표 달성 확인 못 함(partial 로 기록) · 다음 회차 01:00 재계산"
    elif not remaining and not inflight:
        status, tail = "done", "오늘 목표 달성"
    else:
        status = "partial"
        if remaining:
            rem_txt = ("남은 " + str(sum(remaining.values())) + "편 안전 중단("
                       + ", ".join(f"{CHANNEL_NAMES.get(c, c)} {n}" for c, n in remaining.items()) + ")")
            if reason == "cutoff":
                tail = "05:00 상한 도달 — " + rem_txt + " · 다음 회차 01:00 재계산"
            elif reason == "attempt_cap":
                tail = (f"채널별 시도 상한({MAX_ATTEMPTS_PER_CHANNEL}회) 소진 — " + rem_txt
                        + " · 다음 회차 01:00 재계산")
            elif reason == "slot_missing":
                tail = "직렬 슬롯 행 없음 — " + rem_txt + " · 다음 회차 01:00 재계산"
            else:
                tail = rem_txt + " · 다음 회차 01:00 재계산"
        else:
            tail = ("진행 중 " + str(len(inflight)) + "편 결과 대기(" + ", ".join(inflight) + ")"
                    " — 실패해도 이어 만들지 않음 · 다음 회차 01:00 재계산")
            if reason == "cutoff":
                tail = "05:00 상한 도달 — " + tail
    note = f"쇼핑 직렬 큐 종료({reason}) — 생성 시도 {len(spawned or [])}편(완료 {produced}) · {tail}"
    ev = {"queue_finished": reason, "queue_remaining": remaining, "queue_inflight": inflight,
          "queue_counts_failed": bool(counts_failed),
          "queue_spawned": [str(r.get("slot_key") or "") for r in (spawned or [])]}
    try:
        db.q("update public.schedule_runs set status = " + lit(status) + ", finished_at = now(), note = "
             + lit(note[:2000]) + ", updated_at = now(), evidence = coalesce(evidence, '{}'::jsonb) || "
             + lit(json.dumps(ev, ensure_ascii=False)) + "::jsonb where slot_key = " + lit(RUN_SLOT_KEY)
             + " and run_date = " + lit(day) + "::date and attempt = 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"쇼핑 직렬 큐 종료 기록 실패: {str(error)[:140]}")
    state.update({"active": False, "finished_at": now.isoformat(timespec="seconds"),
                  "stop_reason": reason, "remaining": remaining})
    save_state(db, state)
    log("INFO", f"쇼핑 직렬 큐 종료 — reason={reason} · 남은 {remaining}")
