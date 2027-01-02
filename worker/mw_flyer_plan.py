# -*- coding: utf-8 -*-
"""mw_flyer_plan.py — 전단지 캐비넷 v1.1: 하루 배분 큐(flyer_plan · 07:55)

설계: reports/2026-12-30-전단지-캐비넷-자동화4종-설계서-v1.1.md §6-1 · §6-2 · §9 (FC-3)
연결: mw_routine_handlers.handle_flyer_plan → run_plan(db, now=ctx["now"])
      · mw_flyer_store(assign·unassign·mark_expired·stock_summary·DELIVER_THREADS) · flyer_items(deliver_channel·assigned_on)

하는 일 (하루 1회 · 07:55 · 외부 게시 0)
  1) 지난 assigned_on 정리(재배정) — assigned_on < 오늘 이고 미게시(draft·ready·queued)인 행:
       · valid_until < 오늘+2 (또는 상시 아님) → expired(stock_too_soon 폐기)
       · 아니면 배정 해제 → 오늘 재고로 복귀(draft) → 아래에서 다시 배정 (assigned_on 지난 draft 잔류 0)
  2) 오늘 배분표(v1.4 · 2027-01-02 STAB-2 · 항상 8건):
       Threads A 2 · Threads B 2 · 티스토리 4 (월·수·금은 티스토리 1건을 네이버 1건으로 대체 → Threads 4 + 티스토리 3 + 네이버 1)
       · Pinterest 는 8건 배분에서 제외(기존 pinterest 배정 행·feed.xml 은 그대로 — pinterest_eligible 함수 유지)
  3) 배정 규칙: valid_until 임박 순 → created_at · 같은 날 같은 제휴사(축) 최대 2건 · 같은 mall 최대 1건 ·
       pinterest 자격(ongoing 아님 · valid_until >= 오늘+4 · 골드박스 제외) · threads_b 는 생활 축(오늘의집·텐핑) 우선
       · 2026-12-31 DF — 시작일 전(valid_from > 오늘) 상품은 재고 자격 없음(배정 0 · 폐기 아님)
  3-1) 배정 전 7:3 자리 미리 열기(2026-12-31 DF) — 계정별 최근 10건 광고가 3건 이상이면 부족분만큼
       일상 글 초안을 지금 만든다(mw_sns.run_daily_fill_shortage · 스위치 sns.daily_fill ON 일 때만 · 무료 LLM)
  4) 기록: deliver_channel · assigned_on (+ threads_a→account 'commafinds' · threads_b→'comma')
  · 외부 게시 0 · 새 표 0.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from mw_core import KST, log

import mw_flyer_store as STORE

ACCOUNTS = STORE.ACCOUNTS                        # ("commafinds", "comma")
DELIVER_THREADS = STORE.DELIVER_THREADS          # ("threads_a", "threads_b")

# 하루 배분표 — v1.4 (2027-01-02 STAB-2): 항상 8건 = Threads 4(threads_a 2 + threads_b 2) + 티스토리 4
#   · 월·수·금(NAVER_WEEKDAYS)은 티스토리 1건을 네이버 1건으로 대체(총 8 유지 · 전단지 데이 수요일 = Threads 4 + 티스토리 3 + 네이버 1)
#   · Pinterest 는 8건 배분에서 제외(v1.4 §15-2) — 기존 pinterest 배정 행·feed 는 유지, 신규 배정 0
BASE_SLOTS = ("threads_a", "threads_a", "threads_b", "threads_b", "tistory", "tistory", "tistory", "tistory")
NAVER_WEEKDAYS = (1, 3, 5)                        # 월·수·금 — 티스토리 1건 대신 네이버 1건(주 3회 이하)
NAVER_SLOT = "naver"
PINTEREST_LEAD_DAYS = 4                           # Pinterest 배정 자격 — valid_until >= 오늘+4 (RSS 반영 24~48h)
PARTNER_DAY_CAP = 2                               # 같은 날 같은 제휴사(축) 최대 2건
THREADS_B_PREFERRED = ("ohou", "tenping")         # @comma.seat(생활 계정) 우선 축
GOLDBOX_TOKEN = "골드박스"                         # 당일 특가 — Pinterest 배정 제외
STOCK_MIN_LEAD_DAYS = STORE.DRAFT_LEAD_DAYS       # 2 — 재고 게이트 마감선 D-2 (G-06)


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _plus(days: str, n: int) -> str:
    return (date.fromisoformat(str(days)[:10]) + timedelta(days=int(n))).isoformat()


def _weekday(today: str) -> int:
    return date.fromisoformat(str(today)[:10]).isoweekday()     # 월=1 … 일=7


def slots_for_day(today: str) -> list:
    """오늘 배분 슬롯 목록(순서 고정 · 항상 8건) — Threads A 2 · Threads B 2 · 티스토리 4.
    2027-01-02 STAB-2(v1.4 4+4): 월·수·금은 티스토리 1건을 네이버 1건으로 대체한다(Threads 4 + 티스토리 3 + 네이버 1 = 8).
    Pinterest 슬롯은 없다(8건 제외 · pinterest_eligible 함수는 기존 행·feed 호환용으로 유지)."""
    slots = list(BASE_SLOTS)
    if _weekday(today) in NAVER_WEEKDAYS and "tistory" in slots:
        slots[slots.index("tistory")] = NAVER_SLOT
    return slots


def pinterest_eligible(item: dict, today: str) -> bool:
    """Pinterest 배정 자격(뮤즈 필수 보완 ③) — ⑴ ongoing 아님 ⑵ valid_until >= 오늘+4 ⑶ 제목·raw 에 '골드박스' 없음."""
    item = item if isinstance(item, dict) else {}
    if item.get("ongoing") is True:
        return False
    vu = str(item.get("valid_until") or "")[:10]
    if not vu or vu < _plus(today, PINTEREST_LEAD_DAYS):
        return False
    if GOLDBOX_TOKEN in str(item.get("title") or ""):
        return False
    raw = item.get("raw")
    if isinstance(raw, dict) and GOLDBOX_TOKEN in json.dumps(raw, ensure_ascii=False):
        return False
    return True


def _not_started(item: dict, today: str) -> bool:
    """아직 시작일 전(valid_from > 오늘 · 2026-12-31 DF) — 재고 자격 없음 · 폐기(expired) 대상은 아니다."""
    item = item if isinstance(item, dict) else {}
    vf = str(item.get("valid_from") or "")[:10]
    return bool(vf) and vf > str(today)[:10]


def stock_eligible(item: dict, today: str) -> bool:
    """재고로 배정할 수 있는가 — 시작일 전(valid_from > 오늘) 아님 · ongoing 이거나 valid_until >= 오늘+2 (G-06 마감선 · D-2)."""
    item = item if isinstance(item, dict) else {}
    if _not_started(item, today):
        return False
    if item.get("ongoing") is True:
        return True
    vu = str(item.get("valid_until") or "")[:10]
    return bool(vu) and vu >= _plus(today, STOCK_MIN_LEAD_DAYS)


def _order_key(item: dict):
    return (str(item.get("valid_until") or "9999-12-31"), str(item.get("created_at") or ""), str(item.get("id") or ""))


def _pick(pool: list, channel: str, used_ids: set, partner_used: dict, mall_used: dict, today: str) -> dict | None:
    """후보 1건 고르기 — 제휴사 상한 2 · mall 상한 1 · pinterest 자격 · threads_b 생활 축 우선."""
    prefs = [THREADS_B_PREFERRED, None] if channel == "threads_b" else [None]
    for pref in prefs:
        for item in sorted(pool, key=_order_key):
            fid = str(item.get("id") or "")
            if not fid or fid in used_ids:
                continue
            partner = str(item.get("partner") or "")
            if pref is not None and partner not in pref:
                continue
            if int(partner_used.get(partner, 0)) >= PARTNER_DAY_CAP:
                continue
            mall = str(item.get("mall") or "").strip()
            if mall and int(mall_used.get(mall, 0)) >= 1:
                continue
            if channel == "pinterest" and not pinterest_eligible(item, today):
                continue
            return item
    return None


# ---------------------------------------------------------------- 하루 1회 배정
def run_plan(db, *, now=None) -> dict:
    """flyer-plan — 지난 assigned_on 정리 → 오늘 슬롯 배정 → 결과 반환. 외부 게시 0."""
    now = _as_kst(now)
    today = now.date().isoformat()
    ev = {"date": today, "reassigned": [], "expired": [], "assigned": [], "skipped": []}

    drafts = STORE.list_by_status(db, "draft", limit=200)
    others = STORE.list_by_status(db, "ready", limit=100) + STORE.list_by_status(db, "queued", limit=100)

    # 1) 지난 assigned_on 정리 — 미게시 행은 배정 해제(ready/queued 는 draft 로 복귀) · 기한 지나면 폐기
    for row in list(drafts) + list(others):
        assigned_on = str(row.get("assigned_on") or "")[:10]
        if not assigned_on or assigned_on >= today:
            continue
        fid = row.get("id")
        if not stock_eligible(row, today) and not _not_started(row, today):
            if STORE.mark_expired(db, fid):
                ev["expired"].append(str(row.get("hub_slug") or fid))
            continue
        # 시작일 전(valid_from > 오늘)이면 폐기하지 않고 배정만 해제 → draft 재고로 남긴다(시작일 전 배정 0)
        if str(row.get("status") or "") in ("ready", "queued"):
            ok = STORE.transition(db, fid, "draft", from_statuses=("ready", "queued"),
                                  fields={"deliver_channel": "", "assigned_on": None, "queue_reason": "",
                                          "blocked_reason": "", "last_error": "reassigned_next_day"})
        else:
            ok = STORE.unassign(db, fid)
        if ok:
            ev["reassigned"].append(str(row.get("hub_slug") or fid))

    # 오늘 재고(초안) 다시 읽기 — 재배정 해제분 포함 · 오늘 이미 배정된 행은 슬롯으로 계산
    drafts = STORE.list_by_status(db, "draft", limit=200)
    today_rows = [r for r in drafts if str(r.get("assigned_on") or "")[:10] == today
                  and str(r.get("deliver_channel") or "")]
    assigned_today = {}
    partner_used, mall_used, used_ids = {}, {}, set()
    for r in today_rows:
        ch = str(r.get("deliver_channel") or "")
        assigned_today[ch] = assigned_today.get(ch, 0) + 1
        partner_used[str(r.get("partner") or "")] = partner_used.get(str(r.get("partner") or ""), 0) + 1
        mall = str(r.get("mall") or "").strip()
        if mall:
            mall_used[mall] = mall_used.get(mall, 0) + 1
        used_ids.add(str(r.get("id") or ""))

    pool = [r for r in drafts if str(r.get("id") or "") not in used_ids
            and not str(r.get("assigned_on") or "")[:10]
            and stock_eligible(r, today)]

    # 1.5) 2026-12-31 DF — 배정 전 7:3 자리 미리 열기: 계정별 최근 10건 광고가 3건 이상이면 부족분만큼
    #      일상 글 초안을 지금 만든다(sns.daily_fill ON 일 때만 · 07:40 배정 → 5분 간격 게시 → 10:30 7_3_wait 0)
    try:
        from mw_sns import run_daily_fill_shortage
        ev["daily_fill"] = run_daily_fill_shortage(db, now)
    except Exception as error:  # noqa: BLE001 - 사전 보충 실패가 배정을 막지 않는다
        ev["daily_fill"] = {"error": str(error)[:120]}
        log("WARN", f"[전단지 배정] 일상 글 사전 보충 실패: {str(error)[:120]}")

    # 2) 슬롯 채우기 — 오늘 배분표(8/7건)까지 부족분만
    slots = slots_for_day(today)
    need = {}
    for ch in slots:
        need[ch] = need.get(ch, 0) + 1
    for ch in list(need.keys()):
        remain = need[ch] - int(assigned_today.get(ch, 0))
        for _ in range(max(0, remain)):
            item = _pick(pool, ch, used_ids, partner_used, mall_used, today)
            if item is None:
                ev["skipped"].append({"channel": ch, "reason": "no_candidate"})
                break
            fid = str(item.get("id") or "")
            acct = STORE.CHANNEL_ACCOUNT.get(ch)
            if STORE.assign(db, fid, ch, today, account=acct):
                used_ids.add(fid)
                partner_used[str(item.get("partner") or "")] = partner_used.get(str(item.get("partner") or ""), 0) + 1
                mall = str(item.get("mall") or "").strip()
                if mall:
                    mall_used[mall] = mall_used.get(mall, 0) + 1
                ev["assigned"].append({"flyer_id": fid, "slug": item.get("hub_slug") or "", "channel": ch,
                                       "account": acct or (item.get("account") or ""), "partner": item.get("partner") or ""})
            else:
                ev["skipped"].append({"channel": ch, "flyer_id": fid, "reason": "assign_failed"})

    try:
        stock = STORE.stock_summary(db)
    except Exception:  # noqa: BLE001 - 요약 실패가 배정을 막지 않는다
        stock = {"total": len(drafts), "by_partner": {}}
    ev["stock"] = stock
    cnt = {}
    for a in ev["assigned"]:
        cnt[a["channel"]] = cnt.get(a["channel"], 0) + 1
    parts = [f"배정 {len(ev['assigned'])}건"]
    if cnt:
        parts.append(" · ".join(f"{k} {v}" for k, v in cnt.items()))
    parts.append(f"재배정 {len(ev['reassigned'])} · 폐기 {len(ev['expired'])} · 재고 {stock.get('total', 0)}건")
    note = "전단지 배정 — " + " · ".join(parts)
    log("INFO", note[:200])
    return {"status": "done", "note": note[:1500], "link": "", "evidence": ev}
