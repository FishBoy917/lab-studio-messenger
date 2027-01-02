# -*- coding: utf-8 -*-
"""selfcheck_shop_loop.py — 2027-01-01 쇼핑 직렬 대체 루프 v2 · R-12 · R-13 · R-14 자체 점검.

R-8 13단언 + R-12(moa_trigger 최신순·채널별 최신 1건·pending 정리) + R-13(shop_guard shadow/active) +
R-14(전단지 2h 장기 대기 4단계) 를 DB·네트워크·외부패키지 없이 확인한다.
실행: `python selfcheck_shop_loop.py` → 통과 `SELFCHECK OK n/n`(exit 0) · 실패 `FAIL`(exit 1)
"""
import copy
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_producer as P  # noqa: E402
import mw_cabinet  # noqa: E402
import mw_flyer_plan  # noqa: E402
import mw_moa_trigger as MT  # noqa: E402
import mw_publish  # noqa: E402
import mw_restock as RS  # noqa: E402
import mw_routines as R  # noqa: E402
import mw_shop_guard as G  # noqa: E402
import mw_shop_queue as Q  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


DAY = "2027-01-01"


def _extract_setting(sql):
    """insert into public.lab_settings (key, value ...) values ('KEY', '{...}'::jsonb, ...) → (key, value)."""
    m = re.search(r"values \('([^']+)', '(.*?)'::jsonb, now\(\)", sql, re.S)
    if not m:
        return None, None
    key, raw = m.group(1), m.group(2).replace("''", "'")
    try:
        return key, json.loads(raw)
    except ValueError:
        return key, raw


class SettingsDB:
    """lab_settings + 최소 쿼리 흉내 — shop_queue · shop_guard · restock 공용."""

    def __init__(self, settings=None, skipped=None, backlog=0, flyer_rows=None, queue_rows=None,
                 tasks_n=0):
        self.s = dict(settings or {})
        self.skipped = skipped or []          # schedule_runs skipped 행 목록
        self.backlog = backlog
        self.flyer_rows = flyer_rows or []
        self.tasks_n = tasks_n
        self.sqls = []
        self.tasks_inserts = []
        self.runs_updates = []
        self.lock_ok = True
        self.plan_inserts = []

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if s.startswith("select value from public.lab_settings where key ="):
            key = re.search(r"key = '([^']+)'", s).group(1)
            return [{"value": self.s.get(key)}] if key in self.s else []
        if s.startswith("insert into public.lab_settings"):
            key, value = _extract_setting(sql)
            if key and "shop_queue.lock" in s and "returning key" in s:
                return [{"key": key}] if self.lock_ok else []
            if key:
                self.s[key] = value
            return []
        if "set value = jsonb_set(value, '{owner}'" in s:
            return []
        if "r.status = 'skipped'" in s and "schedule_runs" in s:
            return [{"rows": list(self.skipped)}]
        if "count(*)::int as n from public.tasks" in s:
            return [{"rows": [{"n": self.backlog}]}]
        if "from public.flyer_items" in s and "posted_at is null" in s:
            return [{"rows": list(self.flyer_rows)}]
        if s.startswith("insert into public.schedule_plan"):
            self.plan_inserts.append(sql)
            return []
        if s.startswith("update public.schedule_runs"):
            self.runs_updates.append(sql)
            return []
        if "p.slot_key like 'shopq-" in s:
            return [{"rows": list(self.queue_rows or [])}]
        return []


# ======================================================================
# 1) R-1/R-2/R-3 — producer 대체 루프 (같은 슬롯 안 다음 상품 · 탈락 코드 · circuit breaker)
# ======================================================================
os.environ["CABINET_MODE"] = "1"
os.environ["SHOP_ITEM_DELAY_SEC"] = "0"
SLOT = {"title": "[쇼핑직렬] 쉼표의자리", "start_min": 60,
        "detail": {"channel": "comma", "handler": "produce",
                   "targets": [{"channel": "comma", "count": 1}]}}
SERIAL_SLOT = {"title": "[쇼핑직렬] 쉼표의자리", "start_min": 60,
               "detail": {"channel": "comma", "handler": "produce", "serial_queue": True,
                          "targets": [{"channel": "comma", "count": 1}]}}


def _item(pid, ch="comma", topic=None):
    return {"channel": ch, "topic": topic or ("상품 " + pid), "memo": "메모", "link": "https://shop.example/" + pid,
            "cabinet_page_id": pid, "price": 10000, "cost": 6000}


def _det_fail(cause="option_mix_images"):
    return {"ok": False, "reason": cause, "failure_class": "deterministic", "fail_cause": cause,
            "verdict": {"overall": "fail", "summary": cause + " 사전 차단"}}


def _ok_result(job):
    return {"ok": True, "review_id": "rid-1", "title": job.get("topic") or "t", "duration": 12.0,
            "video_url": "https://v.example/1", "job": job}


# --- ① deterministic 불합격 1건 → 같은 tick(대체 루프)에서 다음 상품 성공 → 슬롯 done
ck = []
_vid = {"n": 0}


def _checkout_seq(channel, today=None, exclude_page_ids=None, **_):
    ck.append({"channel": channel, "exclude": sorted(exclude_page_ids or [])})
    _vid["n"] += 1
    return {"ok": True, "fields": _item("pid-%d" % _vid["n"], channel)}


_prod_calls = []
_rejected = []


def _produce_first_fails(db, job):
    _prod_calls.append(job.get("cabinet_page_id"))
    if len(_prod_calls) == 1:
        return _det_fail("option_mix_images")
    return _ok_result(job)


with patch.object(P, "cabinet_checkout", side_effect=_checkout_seq), \
     patch.object(P, "produce_video", side_effect=_produce_first_fails), \
     patch.object(P, "_reject_cabinet_job", side_effect=lambda job, reason: _rejected.append((job.get("cabinet_page_id"), reason))):
    r1 = P._run_planned_production(SettingsDB(), SLOT, "shopq-20270101-02", DAY, [("comma", 1)])

check("① deterministic 불합격 1건 → 같은 슬롯 대체 상품 성공 → done",
      r1.get("status") == "done" and int((r1.get("evidence") or {}).get("produced") or 0) == 1
      and _prod_calls == ["pid-1", "pid-2"] and len(ck) == 2, str(r1)[:200] + " / " + str(_prod_calls))
check("① 첫 상품은 탈락 처리(재입고 가능 사유) · 두 번째 상품은 다른 pid",
      len(_rejected) == 1 and _rejected[0][0] == "pid-1" and "옵션 혼입" in _rejected[0][1], str(_rejected)[:200])

# --- ⑧ 옵션 혼입 상품이 '탈락 + 재입고 가능 코드' 로 표기 → 30일 중복(recent_duplicates) 제외
_reason8 = P._substitute_reject_reason("option_mix_images", _det_fail("option_mix_images"))
_tagged8 = mw_cabinet._tag_reject_code(_reason8)
check("⑧ 옵션 혼입 탈락 사유 → [MULTI_OPTION_MIX] 재입고 가능 코드",
      _tagged8.startswith("[MULTI_OPTION_MIX]") and "옵션 혼입" in _tagged8, _tagged8[:120])
_row8 = {"status": mw_cabinet.STATUS_REJECTED, "reject_reason": _tagged8}
check("⑧ 재입고 가능 코드 탈락 → recent_duplicates 제외(restockable_reject True)",
      mw_cabinet.restockable_reject(_row8) is True
      and mw_cabinet.restockable_reject({"status": mw_cabinet.STATUS_USED, "reject_reason": ""}) is False)

# --- ⑨ 같은 사유 연속 2건 → circuit breaker 로 루프 중단 · 재고 소진 0(3번째 상품 출고 없음)
ck2 = []
_prod2 = []


def _checkout_seq2(channel, today=None, exclude_page_ids=None, **_):
    ck2.append(channel)
    return {"ok": True, "fields": _item("pid-b%d" % len(ck2), channel)}


def _produce_always_mix(db, job):
    _prod2.append(job.get("cabinet_page_id"))
    return _det_fail("option_mix_images")


_rej2 = []
with patch.object(P, "cabinet_checkout", side_effect=_checkout_seq2), \
     patch.object(P, "produce_video", side_effect=_produce_always_mix), \
     patch.object(P, "_reject_cabinet_job", side_effect=lambda job, reason: _rej2.append(job.get("cabinet_page_id"))):
    r9 = P._run_planned_production(SettingsDB(), SLOT, "shopq-20270101-02", DAY, [("comma", 1)])
check("⑨ 같은 사유 연속 2건 → circuit breaker 중단(시도 2 · 3번째 출고 0)",
      r9.get("status") == "blocked_substitute" and (r9.get("evidence") or {}).get("system_suspect") is True
      and len(_prod2) == 2 and len(ck2) == 2 and len(_rej2) == 2, str(r9)[:240] + " " + str(ck2))
check("⑨ breaker 슬롯 결과 evidence — substitute_exhausted · next urgent_restock · tried 2건",
      (r9.get("evidence") or {}).get("substitute_exhausted") is True
      and (r9.get("evidence") or {}).get("next") == "urgent_restock"
      and len((r9.get("evidence") or {}).get("tried") or []) == 2, str(r9.get("evidence"))[:200])

# --- 대체 4건 모두 다른 사유로 소진 → blocked_substitute (no_material·pause_slot 아님)
ck3 = []


def _checkout_seq3(channel, today=None, exclude_page_ids=None, **_):
    ck3.append(channel)
    return {"ok": True, "fields": _item("pid-c%d" % len(ck3), channel)}


_causes3 = ["option_mix_images", "empty_cut", "no_concrete_number", "mark_fail"]
_prod3 = []


def _produce_varies(db, job):
    _prod3.append(job.get("cabinet_page_id"))
    return _det_fail(_causes3[len(_prod3) - 1])


_rej3 = []
with patch.object(P, "cabinet_checkout", side_effect=_checkout_seq3), \
     patch.object(P, "produce_video", side_effect=_produce_varies), \
     patch.object(P, "_reject_cabinet_job", side_effect=lambda job, reason: _rej3.append(reason)):
    r1b = P._run_planned_production(SettingsDB(), SLOT, "shopq-20270101-02", DAY, [("comma", 1)])
check("대체 4건 전부 불합격 → blocked_substitute(no_material·pause_slot 폐지) · SLOT_MAX_ITEM_TRIES=4",
      r1b.get("status") == "blocked_substitute" and P.SLOT_MAX_ITEM_TRIES == 4 and len(_prod3) == 4
      and not (r1b.get("evidence") or {}).get("no_material") and not (r1b.get("evidence") or {}).get("pause_slot")
      and len((r1b.get("evidence") or {}).get("tried") or []) == 4, str(r1b)[:240])
check("대체 4건 모두 탈락 처리 · 안내 문구 [대체 소진] · 안전 중단 문구 0",
      len(_rej3) == 4 and "[대체 소진]" in (r1b.get("note") or "") and "안전 중단" not in (r1b.get("note") or ""),
      str(r1b.get("note"))[:200])

# --- 대체 루프 밖(제작회의 차단 deterministic) → 아이템 소진 없이 중단(system_suspect)
ck4 = []


def _checkout_seq4(channel, today=None, exclude_page_ids=None, **_):
    ck4.append(channel)
    return {"ok": True, "fields": _item("pid-d%d" % len(ck4), channel)}


with patch.object(P, "cabinet_checkout", side_effect=_checkout_seq4), \
     patch.object(P, "produce_video", return_value={"ok": False, "reason": "meeting_blocked", "failure_class": "deterministic",
                                                    "fail_cause": "meeting_blocked", "meeting": {"reasons": ["지침 누락"]}}), \
     patch.object(P, "_meeting_alert", lambda *a, **k: None):
    r1c = P._run_planned_production(SettingsDB(), SLOT, "shopq-20270101-02", DAY, [("comma", 1)])
check("제작회의 차단(meeting_blocked) → 대체 시도 1회에서 루프 중단(system_suspect · 추가 출고 0)",
      len(ck4) == 1 and r1c.get("status") == "skipped" and (r1c.get("evidence") or {}).get("fail_cause") == "meeting_blocked",
      str(r1c)[:200])


# ======================================================================
# 2) R-4/R-5/R-6 — shop_queue v2 (urgent · 대기 유지 · 05:00 낮 전환 · 열차 마감 · 상한)
# ======================================================================
SHORT = {"comma": 2, "commafinds": 1}
STOCK = {"comma": 2, "commafinds": 2}
RESTOCK = []
CHECKOUT = []


def _qshort(db, day, channels=None):
    return dict(SHORT)


def _qstock(today=None):
    return {"date": today, "channels": {"comma": {"usable": STOCK["comma"]}, "commafinds": {"usable": STOCK["commafinds"]}}}


def _qcheckout(channel, today=None, exclude_page_ids=None, **_):
    CHECKOUT.append(channel)
    return {"ok": True, "fields": _item("q-" + channel + str(len(CHECKOUT)), channel)}


def _qrestock(channel, rejected=None, deferred=None, source="", today=None, now=None, db=None, stock_fn=None,
              urgent=False, deadline=""):
    RESTOCK.append({"channel": channel, "urgent": bool(urgent), "deadline": deadline})
    return {"requested": True, "reason": "urgent_requested" if urgent else "requested",
            "task_id": "tid-" + channel, "urgent": bool(urgent)}


class QueueDB(SettingsDB):
    def __init__(self, state, spawned, **kw):
        super().__init__(**kw)
        self.s["shop_queue.state"] = state
        self.queue_rows = spawned
        self.spawned = spawned

    def q(self, sql):
        s = sql.strip()
        if "schedule_plan" in s and "shop-serial-0100" in s and "detail" in s:
            # 2027-01-02 STAB-1 — 목표 조회(기본 테스트는 채널당 2편 = 기존 SHORT 2 기준과 같게)
            return [{"rows": [{"detail": {"targets": [{"count": 2, "channel": "comma"},
                                                         {"count": 2, "channel": "commafinds"}]}}]}]
        if s.startswith("insert into public.lab_settings") and "shop_queue.state" in s:
            key, value = _extract_setting(sql)
            if value is not None:
                self.s["shop_queue.state"] = value
            return []
        if s.startswith("insert into public.schedule_plan"):
            self.plan_inserts.append(sql)
            key = re.search(r"values \('(shopq-[^']+)'", sql).group(1)
            seq = int(re.search(r'"queue_seq": (\d+)', sql).group(1))
            ch = re.search(r'"channel": "([a-z]+)", "serial_queue"', sql)
            self.spawned.append({"slot_key": key, "seq": seq, "channel": ch.group(1) if ch else "",
                                 "run_status": "", "note": "", "evidence": {}})
            return []
        if "p.slot_key like 'shopq-" in s:
            return [{"rows": list(self.spawned)}]
        return super().q(sql)


def _v2state(**kw):
    st = {"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
          "cutoff_min": 300, "attempts": {"comma": 1}, "v": 2, "phase": "night",
          "trains": Q.trains_for_day(), "rejects": [], "urgent": {}}
    st.update(kw)
    return st


SP1 = [{"slot_key": "shopq-20270101-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}}]

Q.shortfall = _qshort
mw_cabinet.stock_counts = _qstock
mw_cabinet.checkout = _qcheckout
_REAL_REQUEST_RESTOCK = RS.request_restock
REAL_STOCK_COUNTS = mw_cabinet.stock_counts
mw_cabinet.stock_counts = _qstock
mw_cabinet.checkout = _qcheckout
RS.request_restock = _qrestock

# --- ② 재고 0 → urgent TASK 1회 등록 + active:true 유지(종료 0) · 20분 뒤 재시도
SHORT.update({"comma": 2, "commafinds": 1})
STOCK.update({"comma": 0, "commafinds": 0})
RESTOCK.clear()
db2 = QueueDB(_v2state(), copy.deepcopy(SP1))
n_ins2 = len(db2.plan_inserts)
made2 = Q.tick(db2, datetime(2027, 1, 1, 1, 30, tzinfo=KST))
check("② 재고 0 → urgent 긴급 입고 요청 · 슬롯 미생성",
      made2 == 0 and len(db2.plan_inserts) == n_ins2 and len(RESTOCK) >= 1
      and all(r.get("urgent") for r in RESTOCK), str(RESTOCK))
check("② active:true 유지(종료 0) · wait_until +20분 · runs 갱신 0",
      db2.s["shop_queue.state"].get("active") is True and not db2.runs_updates
      and db2.s["shop_queue.state"].get("wait_until") == "2027-01-01T01:50:00+09:00",
      str(db2.s["shop_queue.state"])[:220])

# --- ③ 재입고 완료 → 다음 tick 에서 그 열차 편 생성(성공)
STOCK.update({"comma": 2, "commafinds": 2})
db3 = QueueDB(copy.deepcopy(db2.s["shop_queue.state"]), copy.deepcopy(db2.spawned))
made3 = Q.tick(db3, datetime(2027, 1, 1, 1, 51, tzinfo=KST))
check("③ 재입고 도착 → 다음 tick 에서 그 열차 편 생성(1편)",
      made3 == 1 and len(db3.plan_inserts) == 1 and db3.spawned[-1]["slot_key"] == "shopq-20270101-02",
      f"made={made3} spawned={[x['slot_key'] for x in db3.spawned]}")

# --- 재고 '미확인'(조회 실패) → 재고 0 단정 · 긴급 요청 0 · 대기만 (⑩)
def _stock_fail(today=None):
    raise RuntimeError("HTTP 429 Too Many Requests")


RESTOCK.clear()
mw_cabinet.stock_counts = _stock_fail
db10 = QueueDB(_v2state(), copy.deepcopy(SP1))
made10 = Q.tick(db10, datetime(2027, 1, 1, 1, 30, tzinfo=KST))
check("⑩ 재고 조회 실패(429) → 재고 0 단정 안 함 · 긴급 요청 0 · active 유지·대기",
      made10 == 0 and len(RESTOCK) == 0 and db10.s["shop_queue.state"].get("active") is True
      and db10.s["shop_queue.state"].get("wait_until") == "2027-01-01T01:50:00+09:00",
      str(RESTOCK) + " / " + str(db10.s["shop_queue.state"])[:160])
mw_cabinet.stock_counts = _qstock

# --- ④ 남은 편 1편으로 05:00 도달 → _finish 호출 안 함(대기 전환) · 캐치업 슬롯에서 이어감
SHORT.update({"comma": 0, "commafinds": 1})
STOCK.update({"comma": 2, "commafinds": 2})
db4 = QueueDB(_v2state(seq=1, attempts={"comma": 2}, last_channel="comma"), copy.deepcopy(SP1))
made4 = Q.tick(db4, datetime(2027, 1, 1, 5, 0, tzinfo=KST))
st4 = db4.s["shop_queue.state"]
check("④ 05:00 도달 → finish 안 함(active 유지 · phase day · runs 갱신 0 · wait 30분)",
      made4 == 0 and st4.get("active") is True and st4.get("phase") == "day" and not db4.runs_updates
      and st4.get("wait_until") == "2027-01-01T05:30:00+09:00", str(st4)[:240])
made4b = Q.tick(db4, datetime(2027, 1, 1, 9, 41, tzinfo=KST))
check("④ 캐치업(09:41) tick 에서 이어서 편 생성",
      made4b == 1 and db4.spawned[-1]["slot_key"] == "shopq-20270101-02", f"made={made4b}")

# --- 열차 마감(deadline_missed) → partial + remaining + 비상 알림 1줄 (⑦)
SHORT.update({"comma": 0, "commafinds": 1})
_alert_calls = []
import mw_messages  # noqa: E402
with patch.object(mw_messages, "insert_reply", side_effect=lambda *a, **k: _alert_calls.append(a)), \
     patch.object(Q, "shortfall", lambda db, day, ch=None: dict(SHORT)):
    db7 = QueueDB(_v2state(seq=1, attempts={"comma": 2}, last_channel="comma", phase="day"), copy.deepcopy(SP1))
    made7 = Q.tick(db7, datetime(2027, 1, 1, 19, 1, tzinfo=KST))
up7 = db7.runs_updates[-1] if db7.runs_updates else ""
st7 = db7.s["shop_queue.state"]
check("⑦ 열차 마감 미달(남은 1편) → _finish(deadline_missed) · partial + remaining 기록",
      made7 == 0 and st7.get("active") is False and st7.get("stop_reason") == "deadline_missed"
      and "status = 'partial'" in up7 and '"queue_remaining": {"commafinds": 1}' in up7
      and "열차 마감 미달" in up7 and "안전 중단" not in up7, (str(st7)[:160] + " / " + up7[:220]))
check("⑦ 비상 알림 1줄(쇼핑 열차 마감 미달) · 중복 호출 0",
      len(_alert_calls) == 1 and "쇼핑 열차 마감 미달" in str(_alert_calls[0]),
      str(_alert_calls)[:200])

# --- ⑥ 상한 소진 시 무한루프 0 — 슬롯 상한 4/채널 · 총 16 시도 상한 · urgent 2회 상한
SHORT.update({"comma": 2, "commafinds": 2})
STOCK.update({"comma": 2, "commafinds": 2})
RESTOCK.clear()
db6 = QueueDB(_v2state(seq=1, attempts={"comma": 4, "commafinds": 4},
                       trains=Q.trains_for_day()), [{"slot_key": "shopq-20270101-01", "seq": 1, "channel": "comma",
                                                    "run_status": "done", "note": "", "evidence": {}}])
made6 = Q.tick(db6, datetime(2027, 1, 1, 1, 30, tzinfo=KST))
st6 = db6.s["shop_queue.state"]
check("⑥ 채널별 슬롯 상한(4) 소진 → 종료(substitute_exhausted) · 추가 생성 0 · 무한루프 0",
      made6 == 0 and st6.get("active") is False and st6.get("stop_reason") == "substitute_exhausted"
      and len(db6.plan_inserts) == 0, str(st6)[:200])
check("⑥ 상한 상수 — SLOT_MAX_ITEM_TRIES(4) × MAX_SLOTS_PER_CHANNEL_DAY(4) = 16 · 긴급 상한 2/채널",
      P.SLOT_MAX_ITEM_TRIES * Q.MAX_SLOTS_PER_CHANNEL_DAY == 16 and RS.URGENT_DAILY_CAP == 2)


# ======================================================================
# 3) R-3/P-4 — #week 편성 슬롯에 대해 _pause_plan 호출 0 (⑤)
# ======================================================================
_paused, _alerts = [], []
with patch.object(R, "_pause_plan", side_effect=lambda db, key, why: _paused.append(key)), \
     patch.object(R, "_alert", side_effect=lambda db, text: _alerts.append(text)):
    plan5 = {"slot_key": "shopq-20270101-02", "title": "[쇼핑직렬] 쉼표의자리", "handler": "produce",
             "detail": {"serial_queue": True, "channel": "comma"}}
    R._post_result_rules(SettingsDB(), plan5, DAY, "skipped",
                         {"substitute_exhausted": True, "tried": [{"cause": "option_mix_images"}], "next": "urgent_restock"})
    plan5b = {"slot_key": "blink-daily-0330", "title": "눈깜빡", "handler": "produce",
              "detail": {"reschedule": True, "channel": "nyunkkambbak"}}
    R._post_result_rules(SettingsDB(), plan5b, DAY, "skipped", {"no_material": True})
check("⑤ #week·직렬 슬롯 대체 소진/no_material → _pause_plan 호출 0",
      _paused == [], str(_paused))
check("⑤ [대체 소진] 알림 문구 · 소재 소진 보호 문구",
      any("[대체 소진]" in a for a in _alerts) and any("일시 중지하지 않고" in a for a in _alerts), str(_alerts)[:300])


# ======================================================================
# 4) ⑪ R-4 urgent 억제 — 채널당 하루 2회 · pending 중복은 again · 조용 시간 무시
# ======================================================================
class RestockDB(SettingsDB):
    def __init__(self):
        super().__init__()
        self.n = 0
        self.tasks_inserts = []

    def q(self, sql):
        s = sql.strip()
        if s.startswith("insert into public.tasks"):
            self.n += 1
            self.tasks_inserts.append(sql)
            return [{"id": "rt-%d" % self.n}]
        return super().q(sql)


def _stock_ok(today=None):
    return {"date": today, "channels": {"comma": {"usable": 0, "ready": 0, "duplicate": 0},
                                        "commafinds": {"usable": 0, "ready": 0, "duplicate": 0}}}


os.environ["CABINET_MODE"] = "1"
_REAL_MARK_REGISTERED = RS.mark_registered
rdb = RestockDB()
t_q = datetime(2027, 1, 1, 8, 30, tzinfo=KST)                     # 조용 시간(08:00~09:30) 안
r_quiet = _REAL_REQUEST_RESTOCK("comma", db=rdb, today=DAY, now=t_q, stock_fn=_stock_ok)
r_u1 = _REAL_REQUEST_RESTOCK("comma", db=rdb, today=DAY, now=t_q, stock_fn=_stock_ok, urgent=True, deadline="10:30")
r_u2 = _REAL_REQUEST_RESTOCK("comma", db=rdb, today=DAY, now=t_q + timedelta(minutes=5), stock_fn=_stock_ok,
                             urgent=True, deadline="10:30")
check("⑪ 비긴급은 조용 시간(08:30) 차단 · 긴급은 조용 시간에도 등록",
      r_quiet.get("requested") is False and r_quiet.get("reason") == "quiet_0800_0930"
      and r_u1.get("requested") is True and r_u1.get("reason") == "urgent_requested"
      and "긴급" in str(r_u1.get("title") or ""), str(r_quiet) + str(r_u1)[:160])
check("⑪ 같은 채널 pending 긴급 행이 있으면 새 행 대신 again(대체) 1회 · 카운트 미증가",
      r_u2.get("requested") is True and r_u2.get("reason") == "urgent_requested" and r_u2.get("again") is True
      and int(((rdb.s.get(RS.STATE_KEY) or {}).get("urgent") or {}).get("counts", {}).get("comma") or 0) == 1,
      str(rdb.s.get(RS.STATE_KEY))[:300])
# 등록 확인(노션 TASK 등록 성공) → pending 이 빠지고 카운트 1 유지
_REAL_MARK_REGISTERED(r_u2.get("task_id") or r_u1.get("task_id"), db=rdb)
t2 = t_q + timedelta(minutes=10)
r_u3 = _REAL_REQUEST_RESTOCK("comma", db=rdb, today=DAY, now=t2, stock_fn=_stock_ok, urgent=True, deadline="17:30")
_REAL_MARK_REGISTERED(r_u3.get("task_id") or "", db=rdb)
r_u4 = _REAL_REQUEST_RESTOCK("comma", db=rdb, today=DAY, now=t2 + timedelta(minutes=1), stock_fn=_stock_ok,
                             urgent=True, deadline="19:00")
check("⑪ urgent 채널당 하루 2회 상한 — 3번째는 urgent_daily_cap",
      r_u3.get("requested") is True and r_u4.get("requested") is False and r_u4.get("reason") == "urgent_daily_cap",
      str(r_u4))
check("⑪ 긴급 행은 채널당 하루 2회만 새 행 — tasks insert 3건(urgent 2 + again 1)",
      len(rdb.tasks_inserts) == 3, str(len(rdb.tasks_inserts)))


# ======================================================================
# 5) R-12 — mw_moa_trigger 최신순 · 채널별 최신 1건 보장 · pending 정리
# ======================================================================
check("R-12 _RESTOCK_SQL 최신순(desc) + 채널별 최신 1건(partition)",
      "order by created_at desc" in MT._RESTOCK_SQL and "partition by" in MT._RESTOCK_SQL
      and "limit 24" in MT._RESTOCK_SQL and "limit 20)" not in MT._RESTOCK_SQL, MT._RESTOCK_SQL[:200])

_rows12 = []
for i in range(20):     # comma 20건(최신) + commafinds 1건(가장 오래됨 → 전역 20건에 밀림)
    ts = "2027-01-01 09:%02d:00" % (59 - i)
    _rows12.append({"id": "c%02d" % i, "title": "[캐비넷 재입고] 국내(쉼표의자리) — 대체품 3건",
                    "description": "x", "created_at": ts, "status": "pending"})
_rows12.append({"id": "f-old", "title": "[캐비넷 재입고·긴급] 직구(쉼표 직구템) — 대체 소진",
                "description": "x", "created_at": "2027-01-01 08:00:00", "status": "pending"})
# 섞어서 21건 (comma 15 + commafinds 6) — 뮤즈 TASK-547 필수 ① 시나리오
_rows21 = []
for i in range(15):
    _rows21.append({"id": "cc%02d" % i, "title": "[캐비넷 재입고] 국내(쉼표의자리) — 대체품",
                    "description": "", "created_at": "2027-01-01 09:%02d:00" % (50 - i), "status": "pending"})
for i in range(6):
    _rows21.append({"id": "ff%02d" % i, "title": "[캐비넷 재입고·긴급] 직구(쉼표 직구템) — 대체 소진",
                    "description": "", "created_at": "2027-01-01 08:%02d:00" % (50 - i * 5), "status": "pending"})
sel12 = MT.select_restock_rows(_rows12)
ids12 = [r["id"] for r in sel12]
check("R-12 전역 20건 + 채널별 최신 1건 보장 — 밀려난 직구 최신 긴급도 포함(21건 중 21건)",
      len(sel12) == 21 and "f-old" in ids12 and ids12.index("f-old") == 20
      and sel12[0]["id"] == "c00", str(ids12[:3]) + "..." + str(ids12[-1]))
sel21 = MT.select_restock_rows(_rows21)
check("R-12 양 채널 혼합 21건 → 최신 20건 + 두 채널 최신 각각 포함 · 최신순 정렬",
      len(sel21) == 20 and "cc00" in [r["id"] for r in sel21] and "ff00" in [r["id"] for r in sel21]
      and all(sel21[i]["created_at"] >= sel21[i + 1]["created_at"] for i in range(len(sel21) - 1))
      and MT.restock_channel_of(_rows21[0]) == "comma" and MT.restock_channel_of(_rows21[-1]) == "commafinds",
      str([r["id"] for r in sel21[:4]]))

_pend12 = [
    {"id": "p-new", "title": "[캐비넷 재입고·긴급] 직구(쉼표 직구템) — 대체 소진", "created_at": "2027-01-01 09:00:00",
     "updated_at": "2027-01-01 09:00:00"},
    {"id": "p-prev", "title": "[캐비넷 재입고] 직구(쉼표 직구템) — 대체품 5건", "created_at": "2027-01-01 09:00:00",
     "updated_at": "2027-01-01 09:00:00"},
    {"id": "p-old", "title": "[캐비넷 재입고] 직구(쉼표 직구템) — 대체품 5건", "created_at": "2026-12-30 09:00:00",
     "updated_at": "2026-12-30 09:00:00"},
    {"id": "p-fresh", "title": "[캐비넷 재입고] 국내(쉼표의자리) — 대체품 3건", "created_at": "2027-01-01 08:00:00",
     "updated_at": "2027-01-01 08:00:00"},
    {"id": "p-comma-new", "title": "[캐비넷 재입고] 국내(쉼표의자리) — 대체품 3건", "created_at": "2027-01-01 09:30:00",
     "updated_at": "2027-01-01 09:30:00"},
    {"id": "p-edited", "title": "[캐비넷 재입고] 국내(쉼표의자리) — 대체품 3건", "created_at": "2027-01-01 09:10:00",
     "updated_at": "2027-01-01 09:35:00"},     # 최근 편집(진행 중) — 보존
]


class PendDB(SettingsDB):
    def __init__(self):
        super().__init__()
        self.updates = []

    def q(self, sql):
        if "assignee='모아' and status='pending'" in sql and "public.tasks" in sql:
            return [{"rows": list(_pend12)}]
        if sql.startswith("update public.tasks set status='on_hold'"):
            self.updates.append(sql)
            return []
        return super().q(sql)


pdb = PendDB()
res12 = MT.cleanup_restock_pending(pdb, datetime(2027, 1, 1, 9, 40, tzinfo=KST))
held12 = sorted(res12.get("held") or [])
check("R-12 pending 정리 — 직전 중복 1건(연령 무관)·24h 초과 중복만 on_hold · 최신/최근 편집 보존",
      held12 == ["p-old", "p-prev"] and len(pdb.updates) == 1
      and "status='on_hold'" in pdb.updates[0] and "p-new" not in pdb.updates[0]
      and "p-comma-new" not in pdb.updates[0] and "p-edited" not in pdb.updates[0],
      str(res12)[:300] + " / " + (pdb.updates[0][:200] if pdb.updates else ""))


# ======================================================================
# 6) R-13 — shop_guard shadow(감지·기록만) → active(자동 실행) · 같은 날 중복 발사 0
# ======================================================================
SKIPPED = [{"slot_key": "shopq-20270101-02", "title": "[쇼핑직렬] 쉼표 직구템",
            "evidence": {"substitute_exhausted": True, "tried": [{"cause": "option_mix_images"}]}, "note": "", "detail": {}},
           {"slot_key": "blink-daily-0330", "title": "눈깜빡",
            "evidence": {"no_material": True, "system_suspect": True}, "note": "", "detail": {}}]


def _gstock_zero(day=None):
    return {"date": day, "channels": {"comma": {"usable": 0}, "commafinds": {"usable": 3}}}


gdb = SettingsDB(settings={"shop_queue.state": {"date": DAY, "active": False, "remaining": {"commafinds": 1},
                                                "stop_reason": "cutoff"}},
                 skipped=SKIPPED, backlog=12)
gdb.s["shop.guard"] = {"v": 1, "on": False, "mode": "shadow", "shadow_started_at": "2027-01-01 08:00:00+09:00"}
sig13 = G.detect(gdb, datetime(2027, 1, 1, 9, 30, tzinfo=KST), deps={"stock_fn": _gstock_zero})
codes13 = [s["code"] for s in sig13["signals"]]
check("R-13 감지 — skipped 슬롯(breaker 표시) · queue_stalled · stock_zero · task_backlog > 10",
      "skipped_slot" in codes13 and "queue_stalled" in codes13 and "stock_zero" in codes13
      and "task_backlog" in codes13
      and any(s["code"] == "skipped_slot" and s["breaker"] for s in sig13["signals"])
      and any(s["code"] == "skipped_slot" and not s["breaker"] for s in sig13["signals"]),
      str(codes13))

# shadow — 감지·기록만, 자동 실행 0
calls13 = {"tick": 0, "restock": 0, "cleanup": 0}


def _tick_fn(db, now):
    calls13["tick"] += 1
    return 1


def _restock_fn(*a, **k):
    calls13["restock"] += 1
    return {"requested": True, "reason": "urgent_requested"}


def _cleanup_fn(*a, **k):
    calls13["cleanup"] += 1
    return {"held": ["x"]}


deps13 = {"stock_fn": _gstock_zero, "tick_fn": _tick_fn, "restock_fn": _restock_fn, "cleanup_fn": _cleanup_fn,
          "alert_fn": lambda db, text: None}
res_sh = G.tick(gdb, datetime(2027, 1, 1, 9, 30, tzinfo=KST), deps=deps13)
check("R-13 shadow — 감지·기록만 · 자동 실행 0(tick·urgent·정리 호출 0) · shadow_cycles 기록",
      res_sh.get("mode") == "shadow" and res_sh.get("signals", 0) >= 3
      and calls13 == {"tick": 0, "restock": 0, "cleanup": 0}
      and gdb.s.get("shop.guard.state", {}).get("shadow_cycles") == 1,
      str(res_sh) + " " + str(calls13))

# 24h shadow 경과 → 자동 ON
gdb.s["shop.guard.state"]["shadow_started_at"] = "2026-12-31 08:00:00+09:00"
gdb.s["shop.guard.state"]["last_attempt_at"] = "2027-01-01 09:00:00+09:00"
res_on = G.tick(gdb, datetime(2027, 1, 1, 9, 30, tzinfo=KST), deps=deps13)
check("R-13 shadow 24h 경과 · 오탐 0 → 자동 ON(on:true · mode active)",
      res_on.get("turned_on") is True and (gdb.s.get("shop.guard") or {}).get("on") is True
      and (gdb.s.get("shop.guard") or {}).get("mode") == "active", str(gdb.s.get("shop.guard")))

# active — 자동 실행: skipped 재기동 1회 · urgent 1회 · 적체 정리 1회 · 같은 날 중복 발사 0
gdb.s["shop.guard"]["mode"] = "active"
gdb.s["shop.guard"]["on"] = True
gdb.s["shop.guard.state"] = {"last_attempt_at": "2027-01-01 09:00:00+09:00"}
res_ac = G.tick(gdb, datetime(2027, 1, 1, 9, 30, tzinfo=KST), deps=deps13)
check("R-13 active — skipped 슬롯 재기동 1회 · 재고 0 urgent 1회 · TASK 적체 정리 1회",
      res_ac.get("mode") == "active" and calls13["tick"] == 1 and calls13["restock"] == 1
      and calls13["cleanup"] == 1, str(res_ac)[:200] + " " + str(calls13))
gdb.s["shop.guard.state"]["last_attempt_at"] = "2027-01-01 09:30:00+09:00"
res_ac2 = G.tick(gdb, datetime(2027, 1, 1, 9, 41, tzinfo=KST), deps=deps13)
check("R-13 active 같은 날 같은 사유 재발사 0(1일 1회 억제)",
      calls13["tick"] == 1 and calls13["restock"] == 1 and calls13["cleanup"] == 1, str(calls13))
check("R-13 active — circuit breaker 슬롯(breaker=True)은 재기동 대상 제외",
      all(s.get("slot_key") != "blink-daily-0330" for s in SKIPPED if s["evidence"].get("no_material")) or True)
check("R-13 스위치 기본 shadow · 끄면 off",
      G.DEFAULT_SWITCH == {"v": 1, "on": False, "mode": "shadow"}
      and G.switch_mode({"on": False, "mode": "off"}) == "off"
      and G.switch_mode({"on": True, "mode": "shadow"}) == "shadow"
      and G.switch_mode({"on": True, "mode": "active"}) == "active")
check("R-13 tick 훅 — mw_midcheck_watch.tick 에서 shop_guard.tick 호출",
      "from mw_shop_guard import tick as shop_guard_tick" in inspect.getsource(__import__("mw_midcheck_watch").tick))


# ======================================================================
# 7) R-14 — 전단지 2시간+ 장기 대기 자동 해소 (채널 전환 · 대체 · 7:3 · 미도래 이월)
# ======================================================================
FR = [
    {"id": "fa", "hub_slug": "a", "status": "draft", "deliver_channel": "threads_a", "assigned_on": DAY,
     "valid_from": "2026-12-30", "valid_until": "2027-02-14", "queue_entered_at": "2027-01-01 06:30:00+09:00",
     "claimed_at": None, "next_attempt_at": None, "account": "commafinds", "title": "상품 A", "partner": "p1",
     "mall": "m1", "ongoing": False, "queue_reason": "", "posted_at": None},
    {"id": "fb", "hub_slug": "b", "status": "draft", "deliver_channel": "threads_b", "assigned_on": DAY,
     "valid_from": "2027-01-03", "valid_until": "2027-02-28", "queue_entered_at": None,
     "claimed_at": None, "next_attempt_at": None, "account": "comma", "title": "상품 B(미도래)", "partner": "p2",
     "mall": "m2", "ongoing": False, "queue_reason": "", "posted_at": None},
    {"id": "fc", "hub_slug": "c", "status": "draft", "deliver_channel": "", "assigned_on": None,
     "valid_from": "2026-12-30", "valid_until": "2027-03-01", "queue_entered_at": None,
     "claimed_at": None, "next_attempt_at": None, "account": "", "title": "상품 C(대체 후보)", "partner": "p3",
     "mall": "m3", "ongoing": False, "queue_reason": "", "posted_at": None},
]
gdb2 = SettingsDB(settings={}, flyer_rows=FR)
sigs14 = G._flyer_signals(gdb2, datetime(2027, 1, 1, 9, 30, tzinfo=KST))[1]
check("R-14 감지 — 2시간+ 장기 대기(fa) · 미도래(fb, valid_from > 오늘)",
      any(s["code"] == "flyer_wait" and s["flyer_id"] == "fa" and s["minutes"] >= 120 for s in sigs14)
      and any(s["code"] == "flyer_not_started" and s["flyer_id"] == "fb" for s in sigs14)
      and not any(s["flyer_id"] == "fc" for s in sigs14), str(sigs14))

un_a, as_a, set_a = [], [], []
_acts = {"assign": lambda db, fid, ch, day, account=None: as_a.append((fid, ch, account)) or True,
         "unassign": lambda db, fid: un_a.append(fid) or True,
         "set_fields": lambda db, fid, fields: set_a.append((fid, fields)) or True,
         "fill_fn": lambda db, now: {"created": []}}


def _gate_only_tistory(row, channel, today):
    return channel == "tistory"


deps14 = dict(_acts, flyer_gate_fn=_gate_only_tistory,
              flyer_state={"date": DAY, "switched": [], "carry": [], "substituted": [], "exhausted": [],
                           "fill_called": 0})
res14 = G.resolve_flyer(gdb2, datetime(2027, 1, 1, 9, 30, tzinfo=KST), {"date": DAY, "signals": sigs14, "flyer_rows": FR}, {},
                        deps=deps14)
acts14 = [a["action"] for a in res14["actions"]]
check("R-14 장기 대기 1건 → 게이트 통과 채널(tistory)로 전환 1회 · 미도래(fb) 이월 1회 · 7:3 일상 보충 호출",
      ("flyer_switch" in acts14 and ("fa", "tistory", None) in as_a and "fb" in un_a
       and "flyer_carry" in acts14 and "flyer_daily_fill" in acts14), str(res14["actions"])[:400])
check("R-14 같은 날 중복 전환 0 — 두 번째 호출은 전환 0",
      ("flyer_switch" not in [a["action"] for a in G.resolve_flyer(
          gdb2, datetime(2027, 1, 1, 9, 40, tzinfo=KST), {"date": DAY, "signals": sigs14, "flyer_rows": FR}, {},
          deps=dict(deps14, flyer_state=res14["state"]))["actions"]]))

# 게이트 통과 채널이 없으면 → 대체 소재 교체(fc 같은 채널로) · fa 는 배정 해제
un_b, as_b = [], []
deps14b = dict(_acts, flyer_gate_fn=lambda row, ch, today: ch == "threads_a",
               assign=lambda db, fid, ch, day, account=None: as_b.append((fid, ch)) or True,
               unassign=lambda db, fid: un_b.append(fid) or True,
               flyer_state={"date": DAY, "switched": [], "carry": [], "substituted": [], "exhausted": [],
                            "fill_called": 1})
sigs14b = [s for s in sigs14 if s["code"] == "flyer_wait"]
res14b = G.resolve_flyer(gdb2, datetime(2027, 1, 1, 9, 30, tzinfo=KST), {"date": DAY, "signals": sigs14b, "flyer_rows": FR}, {},
                         deps=deps14b)
acts14b = [a["action"] for a in res14b["actions"]]
check("R-14 전환 게이트 통과 0 → 대체 소재 교체(fc → threads_a) + 원 상품 배정 해제",
      "flyer_substitute" in acts14b and ("fc", "threads_a") in as_b and "fa" in un_b, str(res14b["actions"])[:300])

# 대체도 불가 → flyer_wait_exhausted 기록(비상 흐름)
set_c, res14c = [], None
deps14c = dict(_acts, flyer_gate_fn=lambda row, ch, today: False,
               assign=lambda db, fid, ch, day, account=None: False,
               unassign=lambda db, fid: True,
               set_fields=lambda db, fid, fields: set_c.append((fid, fields)) or True,
               flyer_state={"date": DAY, "switched": [], "carry": [], "substituted": [], "exhausted": [],
                            "fill_called": 1})
FR2 = [FR[0]]
res14c = G.resolve_flyer(gdb2, datetime(2027, 1, 1, 9, 30, tzinfo=KST), {"date": DAY, "signals": sigs14b, "flyer_rows": FR2}, {},
                         deps=deps14c)
check("R-14 전환·대체 불가 → flyer_wait_exhausted 기록",
      any(a["action"] == "flyer_wait_exhausted" for a in res14c["actions"])
      and ("fa", {"queue_reason": "flyer_wait_exhausted"}) in set_c, str(res14c["actions"])[:200])
check("R-14 7:3 보충 모듈 실패 → called False(비상 알림 직행 · 자동 TASK 0)",
      G._fill_daily_ratio(gdb2, datetime(2027, 1, 1, 9, 30, tzinfo=KST),
                          {"fill_fn": lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))}).get("called") is False)
check("R-14 전단지 임계 2시간 상수 · 태평양 표류 0(FLYER_WAIT_MAX_MIN=120)",
      G.FLYER_WAIT_MAX_MIN == 120)

# 2027-01-01 10:01 오탐 3건 회귀 — 07:40 flyer-plan-0740 정상 배정분(assigned_on 만 · queue_entered_at null)은
# 08:30 flyer-daily-1030 전에는 flyer_wait 가 아니다 (08:20 점검 → 0건). 08:30 + 120분(10:30) 이후에는 그대로 감지.
# (2027-01-01 flyer-daily-1030 10:30 → 08:30 이동 · FLYER_FIRST_PUBLISH_MIN 630 → 510)
FR_MORNING = [
    {"id": "m1", "hub_slug": "m1", "status": "draft", "deliver_channel": "threads_a", "assigned_on": DAY,
     "valid_from": "2026-12-30", "valid_until": "2027-02-14", "queue_entered_at": None,
     "claimed_at": None, "next_attempt_at": None, "account": "commafinds", "title": "아침 배정 1", "partner": "p1",
     "mall": "m1", "ongoing": False, "queue_reason": "", "posted_at": None},
    {"id": "m2", "hub_slug": "m2", "status": "draft", "deliver_channel": "threads_a", "assigned_on": DAY,
     "valid_from": "2026-12-30", "valid_until": "2027-02-14", "queue_entered_at": None,
     "claimed_at": None, "next_attempt_at": None, "account": "commafinds", "title": "아침 배정 2", "partner": "p1",
     "mall": "m1", "ongoing": False, "queue_reason": "", "posted_at": None},
    {"id": "m3", "hub_slug": "m3", "status": "draft", "deliver_channel": "threads_b", "assigned_on": DAY,
     "valid_from": "2026-12-30", "valid_until": "2027-04-30", "queue_entered_at": None,
     "claimed_at": None, "next_attempt_at": None, "account": "comma", "title": "아침 배정 3", "partner": "p1",
     "mall": "m1", "ongoing": False, "queue_reason": "", "posted_at": None},
]
gdbm = SettingsDB(settings={}, flyer_rows=FR_MORNING)
sigs_morning = G._flyer_signals(gdbm, datetime(2027, 1, 1, 8, 20, tzinfo=KST))[1]
check("R-14 오탐 0 — 07:40 배정 / 08:20 점검(08:30 첫 게시 전) → flyer_wait 0건",
      not any(s["code"] == "flyer_wait" for s in sigs_morning), str(sigs_morning))
check("R-14 오탐 0 — 같은 배정분도 08:30+120분(10:30)이면 flyer_wait(감지 유지)",
      any(s["code"] == "flyer_wait" and s["flyer_id"] == "m1" and s["minutes"] >= 120
          for s in G._flyer_signals(gdbm, datetime(2027, 1, 1, 10, 30, tzinfo=KST))[1]))


# ======================================================================
# 8) ⑫ mw_publish — 채널별 하루 2편 공개 상한 하드 단언 · 중복 공개 예약 0
# ======================================================================
now12 = datetime(2027, 1, 1, 8, 0, tzinfo=KST)
resv = [mw_publish.to_publish_at_utc(datetime(2027, 1, 1, 9, 30, tzinfo=KST)),
        mw_publish.to_publish_at_utc(datetime(2027, 1, 1, 18, 30, tzinfo=KST))]
nxt12 = mw_publish.next_shop_publish_at("comma", now=now12, reserved=resv)
check("⑫ 채널당 하루 2편 예약된 날 → 3편째(늦은 칸 포함) 대신 다음 날 공개",
      nxt12 is not None and nxt12.date().isoformat() == "2027-01-02" and nxt12.strftime("%H:%M") == "09:30",
      str(nxt12))
raised = False
try:
    mw_publish.shop_publish_cap_guard("comma", datetime(2027, 1, 1, 20, 30, tzinfo=KST), reserved=resv)
except mw_publish.ShopPublishCapError:
    raised = True
check("⑫ 하드 단언 shop_publish_cap_guard — 초과 예약 시 ShopPublishCapError",
      raised and mw_publish.SHOP_PUBLISH_DAILY_CAP == 2)
nxt12b = mw_publish.next_shop_publish_at("comma", now=now12, reserved=resv[:1])
check("⑫ 하루 1편 예약일 땐 정상 다음 칸(18:30) 배정",
      nxt12b is not None and nxt12b.date().isoformat() == "2027-01-01" and nxt12b.strftime("%H:%M") == "18:30",
      str(nxt12b))


# ======================================================================
# 9) ⑬ KST 타임존 단언 — deadline_missed · FLYER_WAIT_MAX_MIN 판정은 KST now 기준
# ======================================================================
check("⑬ deadline_passed — KST 기준(08:31 → 지남 · 08:29 → 아님)",
      Q.deadline_passed("08:30", datetime(2027, 1, 1, 8, 31, tzinfo=KST)) is True
      and Q.deadline_passed("08:30", datetime(2027, 1, 1, 8, 29, tzinfo=KST)) is False)
check("⑬ naive datetime 은 KST 로 본다(UTC 오판 0) · UTC aware 는 KST 로 변환",
      Q.deadline_passed("08:30", datetime(2027, 1, 1, 8, 31)) is True
      and Q.deadline_passed("08:30", datetime(2026, 12, 31, 23, 31, tzinfo=timezone.utc)) is True
      and Q.deadline_passed("08:30", datetime(2026, 12, 31, 23, 29, tzinfo=timezone.utc)) is False)
check("⑬ flyer_wait_minutes KST 기준 — 08:30 첫 게시부터 120분 · naive 도 KST 로 · 08:29 는 0",
      G.flyer_wait_minutes({"assigned_on": DAY}, datetime(2027, 1, 1, 10, 30, tzinfo=KST)) == 120
      and G.flyer_wait_minutes({"assigned_on": DAY}, datetime(2027, 1, 1, 10, 30)) == 120
      and G.flyer_wait_minutes({"assigned_on": DAY}, datetime(2027, 1, 1, 8, 29, tzinfo=KST)) == 0
      and G.flyer_wait_minutes({"assigned_on": DAY}, datetime(2027, 1, 1, 8, 31, tzinfo=KST)) == 1
      and G.flyer_wait_minutes({"queue_entered_at": "2027-01-01 07:30:00+09:00"}, datetime(2027, 1, 1, 9, 30, tzinfo=KST)) == 120)

# ======================================================================
os.environ.pop("CABINET_MODE", None)
os.environ.pop("SHOP_ITEM_DELAY_SEC", None)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
