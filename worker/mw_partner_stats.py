# -*- coding: utf-8 -*-
"""mw_partner_stats.py — 관제실 상단 ③ 알리 제휴 카드 실적 자동 동기화 (2026-12-26 TOP4).

하는 일
  알리익스프레스 어필리에이트 주문 조회(`aliexpress.affiliate.order.list`)를 읽어
  **주문 건수 · 예상 수익(USD) · 정산 완료 금액(USD)** 을 계산하고,
  최신 트래픽 스냅샷의 `payload.partners.aliexpress` 를 바꿔 끼운다.
  → 카드 ③ 이 `$16.14 (12-13 수동값)` 대신 `$16.97 · 6건 · 정산 전` 처럼 실제 값을 보여 준다.

언제 도나
  `mw_routine_handlers.handle_dashboard` (dash-0900 · dash-1400 · dash-2000) 끝에서 하루 3번.
  호출 4~5건(상태 4종 × 1쪽) · 비용 0 · 시간 5초 안쪽.

조회 규칙
  · status 4종을 각각 조회해 합친다 — Completed Settlement · Buyer Confirmed Receipt · Payment Completed · Invalid.
  · 한 주문(서브주문 `sub_order_id`)이 두 status 에 겹쳐 오면 **높은 단계**(정산 완료 > 구매 확정 > 결제 완료 > 무효) 하나만 남긴다(중복 합산 0).
  · `Invalid`(무효)는 건수·금액에서 뺀다.
  · 예상 수익 = 유효 주문 `estimated_paid_commission`(USD 센트) 합 ÷ 100.
  · 정산 완료 금액 = status 가 `Completed Settlement` 인 주문 `estimated_finished_commission` 합 ÷ 100.
  · 기간 창은 **179일 고정**(API 최대 180일 — 180일 넘으면 resp_code 400 "The time span beyond 180 days").
  · 시간은 미국 서부(PST/PDT — 서머타임 반영) 기준 `YYYY-MM-DD HH:MM:SS`.

fail-safe (대표님 지시 2026-12-26)
  · 네트워크 오류 · 타임아웃 · error_response · resp_code 200/405 외 · 환경변수 없음 → **아무것도 쓰지 않는다**(기존 값 유지).
  · resp_code 405 "The result is empty" 는 그 status 에 주문이 없다는 정상 응답 → 0건으로 본다.
  · 4종 중 하나라도 비정상 응답이면 **부분 합계로 덮어쓰지 않고** 전체를 건너뛴다.

저장 위치
  · `public.traffic_snapshots` 최신 1행 `payload.partners.aliexpress` (jsonb_set)
      {"est_usd": 16.97, "orders": 6, "settled_usd": 0.0, "note": "정산 전",
       "updated_at": "2026-12-26T14:00:05+09:00", "source": "aliexpress.affiliate.order.list"}
    → 다음 스냅샷(yt_finish_batch)은 직전 스냅샷의 partners 를 그대로 이어받으므로, 한 번 끼워 넣은 값이
      새 스냅샷에도 계속 따라간다(스냅샷이 바뀌어도 카드가 옛 값으로 돌아가지 않는다).
  · `public.lab_settings` key `traffic.ali_summary` — 마지막 동기화 결과 사본(관측·디버그용).

하지 않는 것
  · 외부 클릭(클릭 수) 수집 — 알리 어필리에이트 API 에 그런 통계 API 가 없다(포털 리포트 전용). 그래서 옛 수동값을 지우고 표시하지 않는다.
  · 주문 생성·링크 발급 등 쓰기 API — 조회만 한다.
  · 환경변수: ALIEXPRESS_APP_KEY · ALIEXPRESS_APP_SECRET (mw_affiliate_link 와 같은 키 · 서명 함수 ali_sign 재사용).
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from mw_core import KST, lit, log
except Exception:  # noqa: BLE001 — 단독 실행에서도 동작하도록
    KST = timezone(timedelta(hours=9))

    def lit(value) -> str:
        if value is None:
            return "null"
        return "'" + str(value).replace("'", "''") + "'"

    def log(level, message):
        print(f"[{level}] {message}", flush=True)

try:
    from mw_affiliate_link import ALIEXPRESS_API_URL, ali_sign
except Exception:  # noqa: BLE001
    ALIEXPRESS_API_URL = "https://api-sg.aliexpress.com/sync"

    def ali_sign(params: dict, secret: str) -> str:
        import hashlib
        parts = sorted((str(k), str(v)) for k, v in (params or {}).items()
                       if k != "sign" and v is not None and str(v) != "")
        joined = "".join(k + v for k, v in parts)
        return hashlib.md5((str(secret) + joined + str(secret)).encode("utf-8")).hexdigest().upper()

METHOD = "aliexpress.affiliate.order.list"
ALI_STATUSES = ("Completed Settlement", "Buyer Confirmed Receipt", "Payment Completed", "Invalid")
STATUS_RANK = {"Invalid": 0, "Payment Completed": 1, "Buyer Confirmed Receipt": 2, "Completed Settlement": 3}
WINDOW_DAYS = 179          # API 최대 180일 — 180일을 넘기면 400 "The time span beyond 180 days"
PAGE_SIZE = 50             # API 최대 50
MAX_PAGES = 20             # 쪽 무한 루프 방지(주문 1000건 상한)
TIMEOUT_S = 25
SETTING_KEY = "traffic.ali_summary"
UA = "lab-studio-partner-stats/1.0"

_EPOCH = datetime(1970, 1, 1)


def _env(name: str) -> str:
    return str(os.environ.get(name, "") or "").strip()


# ---------------------------------------------------------------- 미국 서부 시간(PST/PDT)
def _nth_sunday(year: int, month: int, nth: int) -> int:
    """그 달 n번째 일요일의 날짜(1~31)."""
    first = datetime(year, month, 1)
    first_sun = 1 + (6 - first.weekday()) % 7      # weekday(): 월=0 … 일=6
    return first_sun + 7 * (nth - 1)


def _us_dst(utc_dt: datetime) -> bool:
    """미국 서머타임 여부 — 3월 둘째 일요일 02:00 PST(10:00 UTC) ~ 11월 첫째 일요일 02:00 PDT(09:00 UTC)."""
    y = int(utc_dt.year)
    start = datetime(y, 3, _nth_sunday(y, 3, 2), 10, 0, tzinfo=timezone.utc)
    end = datetime(y, 11, _nth_sunday(y, 11, 1), 9, 0, tzinfo=timezone.utc)
    return start <= utc_dt < end


def pst_now(now=None) -> datetime:
    """KST 시각(또는 없으면 지금) → 미국 서부 현지 시각(naive datetime). 12월은 PST(-8), 여름은 PDT(-7)."""
    t = now or datetime.now(KST)
    if t.tzinfo is None:
        t = t.replace(tzinfo=KST)
    utc = t.astimezone(timezone.utc)
    offset = -7 if _us_dst(utc) else -8
    return (utc + timedelta(hours=offset)).replace(tzinfo=None)


def window(now=None) -> tuple[str, str]:
    """API 조회 기간(start_time, end_time) — 미국 서부 시각 문자열 'YYYY-MM-DD HH:MM:SS' · 179일 창."""
    end = pst_now(now)
    start = end - timedelta(days=WINDOW_DAYS)
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 응답 해석
def _orders_of(result) -> list:
    """resp_result.result 안의 주문 배열 — orders.order[] 또는 orders[] 둘 다 받는다."""
    if not isinstance(result, dict):
        return []
    orders = result.get("orders")
    if isinstance(orders, dict):
        orders = orders.get("order")
    if isinstance(orders, list):
        return [o for o in orders if isinstance(o, dict)]
    return []


def _status_of(order) -> str:
    return str((order or {}).get("order_status") or "").strip()


def _rank(order) -> int:
    return int(STATUS_RANK.get(_status_of(order), 0))


def _cents(value) -> int:
    """USD 센트 값(정수·문자열·None) → 정수 센트. 못 읽으면 0."""
    try:
        if value is None or str(value).strip() == "":
            return 0
        return int(round(float(str(value).strip())))
    except (TypeError, ValueError):
        return 0


def merge_orders(rows) -> list:
    """여러 status·쪽에서 모은 주문 → sub_order_id 로 중복 제거(높은 단계 우선). 순서는 처음 본 순서."""
    merged: dict = {}
    order_keys: list = []
    for o in rows or []:
        if not isinstance(o, dict):
            continue
        sid = str(o.get("sub_order_id") or o.get("order_id") or "").strip()
        if not sid:
            continue
        prev = merged.get(sid)
        if prev is None:
            merged[sid] = o
            order_keys.append(sid)
        elif _rank(o) > _rank(prev):
            merged[sid] = o
    return [merged[k] for k in order_keys]


def summarize(orders) -> dict:
    """주문 목록 → {orders: 유효 건수, est_usd, settled_usd, settled_orders, invalid}."""
    rows = merge_orders(orders)
    valid = [o for o in rows if _status_of(o) != "Invalid"]
    est_cents = sum(max(0, _cents(o.get("estimated_paid_commission"))) for o in valid)
    settled = [o for o in valid if _status_of(o) == "Completed Settlement"]
    settled_cents = sum(
        max(0, _cents(o.get("estimated_finished_commission")) or _cents(o.get("estimated_paid_commission")))
        for o in settled)
    return {
        "orders": len(valid),
        "est_usd": round(est_cents / 100.0, 2),
        "settled_usd": round(settled_cents / 100.0, 2),
        "settled_orders": len(settled),
        "invalid": len(rows) - len(valid),
    }


def build_payload(summary: dict, now=None) -> dict:
    """카드가 읽는 알리 제휴 요약(스냅샷 payload.partners.aliexpress 에 넣을 모양)."""
    t = now or datetime.now(KST)
    if t.tzinfo is None:
        t = t.replace(tzinfo=KST)
    est = round(float((summary or {}).get("est_usd") or 0.0), 2)
    settled = round(float((summary or {}).get("settled_usd") or 0.0), 2)
    return {
        "est_usd": est,
        "orders": int((summary or {}).get("orders") or 0),
        "settled_usd": settled,
        "note": "정산 전" if settled <= 0 else f"정산 완료 ${settled:.2f}",
        "updated_at": t.astimezone(KST).isoformat(timespec="seconds"),
        "source": METHOD,
    }


# ---------------------------------------------------------------- API 호출
def _ali_params(method: str, extra: dict, app_key: str, timestamp_ms: int) -> dict:
    """TOP 공통 파라미터 + 조회 조건(빈 값은 뺀다). 서명은 호출부에서 ali_sign 으로."""
    params = {"method": str(method), "app_key": str(app_key), "timestamp": str(int(timestamp_ms)),
              "sign_method": "md5", "v": "2.0", "format": "json"}
    for k, v in (extra or {}).items():
        if v is None or str(v) == "":
            continue
        params[str(k)] = str(v)
    return params


def _classify(data):
    """알리 TOP 응답 → {"ok", "empty", "resp_code", "msg", "result"} 또는 {"ok": False, "error"}."""
    if not isinstance(data, dict):
        return {"ok": False, "error": "bad_response"}
    if data.get("error_response"):
        er = data.get("error_response") or {}
        code = er.get("code") or er.get("error_code") or ""
        msg = er.get("msg") or er.get("error_message") or er.get("sub_msg") or ""
        return {"ok": False, "error": f"error_response:{code}:{str(msg)[:80]}".strip(":")[:160],
                "resp_code": code}
    key = next((k for k in data.keys() if isinstance(k, str) and k.endswith("_response")), None)
    if not key:
        return {"ok": False, "error": "no_response_key"}
    node = data.get(key) or {}
    rr = node.get("resp_result") if isinstance(node, dict) else None
    if not isinstance(rr, dict):
        return {"ok": False, "error": "no_resp_result"}
    try:
        code = int(rr.get("resp_code"))
    except (TypeError, ValueError):
        code = None
    msg = str(rr.get("resp_msg") or "")[:120]
    if code == 200:
        return {"ok": True, "empty": False, "resp_code": code, "msg": msg, "result": rr.get("result") or {}}
    if code == 405:      # "The result is empty" — 그 status 에 주문 0건(정상)
        return {"ok": True, "empty": True, "resp_code": code, "msg": msg, "result": {}}
    return {"ok": False, "error": f"resp_code:{code}:{msg}"[:160], "resp_code": code}


def _ali_call(method: str, extra: dict, timeout: int = TIMEOUT_S) -> dict:
    """알리 API POST 호출 1회 → _classify 결과. 예외는 {"ok": False, "error": ...} 로 돌려준다."""
    app_key = _env("ALIEXPRESS_APP_KEY")
    secret = _env("ALIEXPRESS_APP_SECRET")
    if not app_key or not secret:
        return {"ok": False, "error": "api_not_configured"}
    params = _ali_params(method, extra, app_key, int(time.time() * 1000))
    params["sign"] = ali_sign(params, secret)
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        ALIEXPRESS_API_URL, data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except Exception as error:  # noqa: BLE001 — 타임아웃·HTTP 오류·네트워크 오류 모두 실패로 본다
        return {"ok": False, "error": ("http_error:" + type(error).__name__)[:120]}
    try:
        data = json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "bad_json"}
    return _classify(data)


def fetch_orders(now=None, call=None) -> dict:
    """status 4종 × 쪽 넘김 → {"ok": True, "orders": [...], "pages": n, "status_counts": {...}}
    또는 {"ok": False, "error": ...}(하나라도 비정상이면 전체 실패 — 부분 합계로 덮어쓰지 않는다)."""
    call = call or _ali_call
    start_time, end_time = window(now)
    rows: list = []
    pages = 0
    counts: dict = {}
    for status in ALI_STATUSES:
        page_no = 1
        got = 0
        while True:
            extra = {"start_time": start_time, "end_time": end_time, "status": status,
                     "page_no": page_no, "page_size": PAGE_SIZE, "locale_site": "global"}
            res = call(METHOD, extra)
            if not isinstance(res, dict) or not res.get("ok"):
                return {"ok": False, "error": str((res or {}).get("error") or "call_failed")[:160],
                        "status": status, "page_no": page_no}
            if res.get("empty"):
                break
            pages += 1
            result = res.get("result") or {}
            lst = _orders_of(result)
            rows.extend(lst)
            got += len(lst)
            # 쪽 수를 확정할 수 없거나 상한(MAX_PAGES)을 넘으면 남은 쪽을 버린 부분 합계가 되므로 전체 실패(fail-safe).
            raw_total = result.get("total_page_no")
            try:
                total_page = int(str(raw_total).strip()) if raw_total is not None and str(raw_total).strip() != "" else 0
            except (TypeError, ValueError):
                total_page = 0
            if total_page < 1:
                return {"ok": False, "error": ("bad_total_page_no:" + str(raw_total)[:40])[:160],
                        "status": status, "page_no": page_no}
            if total_page > MAX_PAGES:
                return {"ok": False, "error": ("too_many_pages:" + str(total_page))[:160],
                        "status": status, "page_no": page_no}
            if not lst:
                if page_no < total_page:
                    return {"ok": False, "error": f"empty_page_before_last:{page_no}/{total_page}",
                            "status": status, "page_no": page_no}
                break
            if page_no >= total_page:
                break
            page_no += 1
        counts[status] = got
    return {"ok": True, "orders": merge_orders(rows), "pages": pages, "status_counts": counts}


# ---------------------------------------------------------------- DB 반영
def _latest_snapshot_id(db) -> str:
    rows = db.q("select id::text as id from public.traffic_snapshots order by created_at desc limit 1")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


def sync_aliexpress(db, now=None, call=None) -> dict:
    """알리 주문 조회 → 요약 → 최신 스냅샷 payload.partners.aliexpress 교체(+ lab_settings 사본).
    실패하면 아무것도 쓰지 않고 {"ok": False, "kept_previous": True} 를 돌려준다."""
    now = now or datetime.now(KST)
    fetched = fetch_orders(now=now, call=call)
    if not fetched.get("ok"):
        reason = str(fetched.get("error") or "error")[:160]
        log("WARN", f"알리 주문 동기화 실패 — 기존 값 유지: {reason}")
        return {"ok": False, "reason": reason, "kept_previous": True}
    summary = summarize(fetched.get("orders"))
    ali = build_payload(summary, now)
    snap_id = _latest_snapshot_id(db)
    if not snap_id:
        log("WARN", "알리 주문 동기화 — 최신 트래픽 스냅샷이 없어 기존 값 유지")
        return {"ok": False, "reason": "no_snapshot", "kept_previous": True}
    body = json.dumps(ali, ensure_ascii=False)
    # partners 키가 없는 스냅샷이어도 값이 실제로 들어가게 — 바깥 jsonb_set 으로 partners 객체를 먼저 보장한다
    # (jsonb_set 은 중간 경로가 없으면 아무것도 하지 않는다).
    db.q("update public.traffic_snapshots set payload = jsonb_set("
         "jsonb_set(coalesce(payload, '{}'::jsonb), '{partners}', "
         "case when jsonb_typeof(payload->'partners') = 'object' then payload->'partners' else '{}'::jsonb end, true), "
         "'{partners,aliexpress}', " + lit(body) + "::jsonb, true) where id = " + lit(snap_id) + "::uuid")
    # 쓴 값이 정말 들어갔는지 되읽어 확인 — 다르면 성공(ok=True)으로 찍지 않는다.
    try:
        back = db.q("select payload->'partners'->'aliexpress'->>'updated_at' as updated_at "
                    "from public.traffic_snapshots where id = " + lit(snap_id) + "::uuid")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"알리 동기화 — 스냅샷 반영 확인 조회 실패: {str(error)[:120]}")
        back = None
    written = ""
    if isinstance(back, list) and back and isinstance(back[0], dict):
        written = str(back[0].get("updated_at") or "")
    if written != str(ali["updated_at"]):
        log("WARN", "알리 동기화 — 스냅샷 반영 확인 실패(updated_at 불일치) — 성공으로 기록하지 않음")
        return {"ok": False, "reason": "update_not_verified", "kept_previous": False}
    try:
        db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
             + lit(SETTING_KEY) + ", " + lit(body) + "::jsonb, now(), 'dashboard') "
             "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")
    except Exception as error:  # noqa: BLE001 — 관측용 사본 기록 실패는 동기화 성공을 막지 않는다
        log("WARN", f"알리 요약 사본 기록 실패: {str(error)[:120]}")
    return {"ok": True, "aliexpress": ali, "snapshot_id": snap_id, "pages": int(fetched.get("pages") or 0),
            "status_counts": fetched.get("status_counts") or {}, "invalid": int(summary.get("invalid") or 0)}
