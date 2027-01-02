# -*- coding: utf-8 -*-
"""selfcheck_stab4_0102.py — 2027-01-02 남은 코드 안정화 4종(S-1~S-4) 자체 점검.

S-1 쇼핑 1+1 목표 동기화 — mw_daily_target(shop_targets·target_map·target_for·daily_status·reached)
    · mw_shop_queue(trains_for_day·sync_trains·arm·phase=day 캐치업) · mw_a1_producer(daily_target_guard)
S-2 전단지 4+4 배분 — mw_flyer_plan(BASE_SLOTS·slots_for_day)
S-3 공개 시간표 09/13/18 — mw_channel_config(PUBLISH_SCHEDULE) · mw_publish(next_publish_at·NO_REGULAR_SCHEDULE)
S-4 429 완화 — mw_routines.POLL_SECONDS 기본 60 (env ROUTINE_POLL 없을 때)

DB·네트워크·외부패키지 없이 `python selfcheck_stab4_0102.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import copy
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_cabinet  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_daily_target as DT  # noqa: E402
import mw_flyer_plan as FP  # noqa: E402
import mw_publish as P  # noqa: E402
import mw_routines as R  # noqa: E402
import mw_shop_queue as Q  # noqa: E402
import mw_upload as U  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


DAY = "2027-01-05"      # 화요일 (쇼핑 실행일)
TARGETS_11 = [{"count": 1, "channel": "comma"}, {"count": 1, "channel": "commafinds"}]


# ====================================================================== S-1) 목표 파싱·조회
check("S1 targets_from_detail list → dict",
      DT.targets_from_detail({"targets": TARGETS_11}) == {"comma": 1, "commafinds": 1},
      DT.targets_from_detail({"targets": TARGETS_11}))
check("S1 targets_from_detail JSON str",
      DT.targets_from_detail({"targets": json.dumps(TARGETS_11)}) == {"comma": 1, "commafinds": 1})
check("S1 targets_from_detail 0·음수·오타 무시",
      DT.targets_from_detail({"targets": [{"channel": "comma", "count": 0}, {"channel": "commafinds", "count": -1},
                                          {"count": 2}, "x", None, {"channel": "", "count": 3}]}) == {})
check("S1 targets_from_detail 형식 밖 → {}",
      DT.targets_from_detail(None) == {} and DT.targets_from_detail({"targets": "not-json"}) == {}
      and DT.targets_from_detail({"targets": 5}) == {})


class DetailDB:
    """schedule_plan shop-serial-0100 detail.targets 조회만 흉내낸다."""

    def __init__(self, detail=None, boom=False):
        self.detail = detail
        self.boom = boom
        self.calls = 0

    def q(self, sql):
        if "schedule_plan" in sql and "shop-serial-0100" in sql:
            self.calls += 1
            if self.boom:
                raise RuntimeError("HTTP 429 Too Many Requests")
            if self.detail is None:
                return [{"rows": []}]
            return [{"rows": [{"detail": self.detail}]}]
        return []


db = DetailDB({"targets": TARGETS_11})
check("S1 shop_targets — slot.detail.targets 우선(DB 조회 0)",
      DT.shop_targets(db, {"detail": {"targets": TARGETS_11}}) == {"comma": 1, "commafinds": 1}
      and db.calls == 0, (DT.shop_targets(db, {"detail": {"targets": TARGETS_11}}), db.calls))
check("S1 shop_targets — slot 에 없으면 DB schedule_plan detail.targets",
      DT.shop_targets(db, {"detail": {"cutoff_min": 150}}) == {"comma": 1, "commafinds": 1} and db.calls == 1)
_i_db = DT.shop_targets_info(db, {"detail": {"cutoff_min": 150}})
check("S1 shop_targets_info — DB 출처 ok True · source db",
      _i_db.get("ok") is True and _i_db.get("source") == "db" and _i_db.get("targets") == {"comma": 1, "commafinds": 1}, str(_i_db))
_i_slot = DT.shop_targets_info(None, {"detail": {"targets": TARGETS_11}})
check("S1 shop_targets_info — slot 출처 ok True · DB 없어도 동작",
      _i_slot.get("ok") is True and _i_slot.get("source") == "slot", str(_i_slot))
_i_miss = DT.shop_targets_info(DetailDB(None), None)
check("S1 shop_targets_info — 행 없음 → ok False(source missing) · 값은 기본 2",
      _i_miss.get("ok") is False and _i_miss.get("source") == "missing"
      and _i_miss.get("targets") == {"comma": 2, "commafinds": 2}, str(_i_miss))
_i_err = DT.shop_targets_info(DetailDB(None, boom=True), None)
check("S1 shop_targets_info — 조회 실패 → ok False(source error) · 예외 안 올림(뮤즈 필수 보완 1 fail-closed)",
      _i_err.get("ok") is False and _i_err.get("source") == "error", str(_i_err))
_i_bad = DT.shop_targets_info(DetailDB({"targets": "broken"}), None)
check("S1 shop_targets_info — detail.targets 형식 오류 → ok False",
      _i_bad.get("ok") is False and _i_bad.get("targets") == {"comma": 2, "commafinds": 2}, str(_i_bad))
check("S1 target_map — 쇼핑 1+1 · 비쇼핑 4채널 2 유지",
      DT.target_map(DetailDB({"targets": TARGETS_11})) == {
          "lighthouse": 2, "vector": 2, "gakkeum": 2, "nyunkkambbak": 2, "comma": 1, "commafinds": 1},
      DT.target_map(DetailDB({"targets": TARGETS_11})))
check("S1 target_for 인자 없음 → 기존 2 (호환)",
      DT.target_for("comma") == 2 and DT.target_for("unknown") == 2
      and DT.target_for("comma", {"comma": 1}) == 1 and DT.target_for("comma", {"comma": 0}) == 2)


class DailyDB:
    """made_counts(mp4_reviews group by channel) · inflight(0) · targets(schedule_plan) 를 흉내낸다."""

    def __init__(self, made=None, detail=None):
        self.made = made or []
        self.detail = detail

    def q(self, sql):
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": self.made}]
        if "from public.tasks" in sql:
            return [{"rows": []}]
        if "from public.schedule_plan p" in sql:
            return [{"rows": []}]
        if "schedule_plan" in sql and "shop-serial-0100" in sql:
            return [{"rows": ([{"detail": self.detail}] if self.detail else [])}]
        return []


ddb = DailyDB(made=[{"channel": "comma", "n": 1}], detail={"targets": TARGETS_11})
st = DT.daily_status(ddb, DAY, ("comma", "commafinds"))
check("S1 daily_status — 목표 1+1 · comma made1 → short 0 (기존 2라면 1)",
      st["comma"] == {"made": 1, "inflight": 0, "total": 1, "target": 1, "short": 0}, str(st["comma"]))
check("S1 daily_status — commafinds made0 → short 1",
      st["commafinds"] == {"made": 0, "inflight": 0, "total": 0, "target": 1, "short": 1}, str(st["commafinds"]))
check("S1 shop_shortfall — 1+1 반영", DT.shop_shortfall(ddb, DAY) == {"comma": 0, "commafinds": 1},
      str(DT.shop_shortfall(ddb, DAY)))
check("S1 reached — comma made1 → True (목표 1)", DT.reached(ddb, "comma", DAY) is True)
check("S1 reached — commafinds made0 → False", DT.reached(ddb, "commafinds", DAY) is False)
_nd = DailyDB(made=[{"channel": "comma", "n": 1}], detail=None)
check("S1 daily_status — 목표 행 없음(기본 2)이면 comma made1 → short 1 (기존 동작)",
      DT.daily_status(_nd, DAY, ("comma",))["comma"]["short"] == 1, str(DT.daily_status(_nd, DAY, ("comma",))))
check("S1 daily_status — 비쇼핑 채널은 기존 2 그대로(목표 조회 안 함)",
      DT.daily_status(DailyDB(made=[], detail={"targets": TARGETS_11}), DAY, ("vector",))["vector"]["target"] == 2)


# ====================================================================== S-1) 열차·arm·캐치업
t4 = Q.trains_for_day()
t2 = Q.trains_for_day({"comma": 1, "commafinds": 1})
check("S1 trains_for_day() 인자 없음 → 4열차(기존 호환)",
      len(t4) == 4 and sum(1 for t in t4 if t["channel"] == "comma") == 2
      and sum(1 for t in t4 if t["channel"] == "commafinds") == 2, str(t4)[:200])
check("S1 trains_for_day(1+1) → 2열차 (comma 09:30 · commafinds 11:30)",
      len(t2) == 2 and t2[0]["channel"] == "comma" and t2[0]["publish_at"] == "09:30" and t2[0]["deadline"] == "08:30"
      and t2[1]["channel"] == "commafinds" and t2[1]["publish_at"] == "11:30" and t2[1]["deadline"] == "10:30",
      str(t2))
_st = {"trains": copy.deepcopy(t2)}
Q.sync_trains(_st, {"comma": 0, "commafinds": 1}, datetime(2027, 1, 5, 6, 0, tzinfo=KST))
check("S1 sync_trains — 목표 1(열차 1개) · comma need0 → done · commafinds need1 → waiting",
      _st["trains"][0]["status"] == "done" and _st["trains"][1]["status"] == "waiting", str(_st["trains"]))
Q.sync_trains(_st, {"comma": 0, "commafinds": 0}, datetime(2027, 1, 5, 6, 5, tzinfo=KST))
check("S1 sync_trains — 둘 다 need0 → 모두 done", all(t["status"] == "done" for t in _st["trains"]), str(_st["trains"]))


class QueueDB:
    """lab_settings(shop_queue.state) · shopq 슬롯 목록 · schedule_plan insert · detail.targets 조회를 흉내낸다."""

    def __init__(self, state=None, spawned=None, detail=None):
        self.state = state
        self.spawned = list(spawned or [])
        self.detail = detail
        self.sqls = []
        self.plan_inserts = []
        self.runs_updates = []

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if "schedule_plan" in s and "shop-serial-0100" in s:
            return [{"rows": ([{"detail": self.detail}] if self.detail else [])}]
        if "blink-daily-0330" in s and " as status" in s:
            return [{"rows": []}]
        if s.startswith("select value from public.lab_settings"):
            return [{"value": self.state}] if self.state else []
        if s.startswith("insert into public.lab_settings"):
            m = re.search(r"values \('shop_queue\.state', '(.*)'::jsonb", sql)
            if m:
                self.state = json.loads(m.group(1))
            return []
        if "p.slot_key like 'shopq-" in s:
            return [{"rows": list(self.spawned)}]
        if s.startswith("insert into public.schedule_plan"):
            self.plan_inserts.append(sql)
            key = re.search(r"values \('(shopq-[^']+)'", sql).group(1)
            seq = int(re.search(r'"queue_seq": (\d+)', sql).group(1))
            ch = re.search(r'"channel": "([a-z]+)", "serial_queue"', sql)
            self.spawned.append({"slot_key": key, "seq": seq, "channel": ch.group(1) if ch else "",
                                 "run_status": "", "note": "", "evidence": {}})
            return []
        if s.startswith("update public.schedule_runs"):
            self.runs_updates.append(sql)
            return []
        return []


_NEED = {"comma": 1, "commafinds": 1}
Q.shortfall = lambda db, day, channels=None: dict(_NEED)
mw_cabinet.stock_counts = lambda today=None: {"date": today, "channels": {
    "comma": {"usable": 3}, "commafinds": {"usable": 3}}}
mw_cabinet.checkout = lambda channel, today=None, **k: {
    "ok": True, "fields": {"channel": channel, "topic": "테스트 " + channel, "link": "https://shop.example/" + channel}}
T0 = datetime(2027, 1, 5, 1, 0, tzinfo=KST)
db_arm = QueueDB(detail={"targets": TARGETS_11, "cutoff_min": 150})
res_arm = Q.arm(db_arm, T0, {"detail": {"cutoff_min": 150, "targets": TARGETS_11}})
check("S1 arm — detail.targets(1+1) 실제 독취 · state.targets 저장",
      res_arm["status"] == "done" and (db_arm.state or {}).get("targets") == {"comma": 1, "commafinds": 1},
      str(db_arm.state)[:200])
check("S1 arm — trains 2열차(목표 1+1)", len((db_arm.state or {}).get("trains") or []) == 2
      and [t["channel"] for t in db_arm.state["trains"]] == ["comma", "commafinds"],
      str((db_arm.state or {}).get("trains"))[:200])
check("S1 arm — 첫 편 슬롯 1개(comma)", res_arm.get("evidence", {}).get("first_slot") == "shopq-20270105-01"
      and len(db_arm.plan_inserts) == 1, str(res_arm.get("evidence")))
check("S1 arm — state.targets_ok True · targets_source slot",
      (db_arm.state or {}).get("targets_ok") is True and (db_arm.state or {}).get("targets_source") == "slot",
      str((db_arm.state or {}).get("targets_source")))

# 2027-01-02 STAB-1 (뮤즈 필수 보완 1) — 목표 미확인(fail-closed): 기본값 2 로 생성하지 않고 보류 + transient
Q.shortfall = lambda db, day, channels=None: {"comma": 2, "commafinds": 2}
db_nf = QueueDB(detail=None)
res_nf = Q.arm(db_nf, T0, {"detail": {"cutoff_min": 150}})
check("S1 arm — 목표 미확인 시 생성 보류(fail-closed) · partial · transient · 슬롯 0",
      res_nf.get("status") == "partial" and res_nf.get("evidence", {}).get("queue") == "targets_unverified"
      and res_nf.get("evidence", {}).get("failure_class") == "transient" and len(db_nf.plan_inserts) == 0,
      str(res_nf)[:240])

_state_nf = {"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
             "cutoff_min": 150, "attempts": {"comma": 1}, "v": 2, "phase": "day",
             "trains": copy.deepcopy(t4), "rejects": [], "urgent": {}}
_sp_nf = [{"slot_key": "shopq-20270105-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}}]
db_nf2 = QueueDB(copy.deepcopy(_state_nf), copy.deepcopy(_sp_nf), detail=None)
Q.shortfall = lambda db, day, channels=None: {"comma": 1, "commafinds": 1}
made_nf2 = Q.tick(db_nf2, datetime(2027, 1, 5, 9, 41, tzinfo=KST))
check("S1 tick — 목표 미확인 fallback 이면 phase=day 캐치업 금지(생성 0 · 재확인 대기)",
      made_nf2 == 0 and len(db_nf2.plan_inserts) == 0 and (db_nf2.state or {}).get("active") is True
      and bool((db_nf2.state or {}).get("wait_until")), f"made={made_nf2} st={str(db_nf2.state)[:200]}")
Q.shortfall = lambda db, day, channels=None: dict(_NEED)


def _done_spawned(day8):
    return [{"slot_key": "shopq-%s-01" % day8, "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}},
            {"slot_key": "shopq-%s-02" % day8, "seq": 2, "channel": "commafinds", "run_status": "done", "note": "",
             "evidence": {}}]


# phase=day 캐치업 — 1+1 달성(need 0+0) 이면 추가 생성 0 · done 종료
_state_day = {"date": DAY, "active": True, "seq": 2, "last_channel": "commafinds", "wait_until": "",
              "cutoff_min": 150, "attempts": {"comma": 1, "commafinds": 1}, "v": 2, "phase": "day",
              "targets": {"comma": 1, "commafinds": 1}, "trains": copy.deepcopy(t2), "rejects": [], "urgent": {}}
db_done = QueueDB(copy.deepcopy(_state_day), _done_spawned("20270105"), detail={"targets": TARGETS_11})
_NEED = {"comma": 0, "commafinds": 0}
made_done = Q.tick(db_done, datetime(2027, 1, 5, 9, 41, tzinfo=KST))
check("S1 phase=day 캐치업 — 목표 1+1 달성 후 추가 생성 0 · done 종료",
      made_done == 0 and len(db_done.plan_inserts) == 0 and db_done.state.get("active") is False
      and db_done.state.get("stop_reason") == "done", f"made={made_done} st={db_done.state}")

# phase=day 라도 진짜 미달이면 캐치업 생성(05:30 · 마감 전)
_state_day2 = {"date": DAY, "active": True, "seq": 1, "last_channel": "comma", "wait_until": "",
               "cutoff_min": 150, "attempts": {"comma": 1}, "v": 2, "phase": "day",
               "targets": {"comma": 1, "commafinds": 1}, "trains": copy.deepcopy(t2), "rejects": [], "urgent": {}}
_sp1 = [{"slot_key": "shopq-20270105-01", "seq": 1, "channel": "comma", "run_status": "done", "note": "", "evidence": {}}]
db_up = QueueDB(copy.deepcopy(_state_day2), copy.deepcopy(_sp1), detail={"targets": TARGETS_11})
_NEED = {"comma": 0, "commafinds": 1}
made_up = Q.tick(db_up, datetime(2027, 1, 5, 5, 30, tzinfo=KST))
check("S1 phase=day 캐치업 — 미달 1편이면 그 1편만 생성",
      made_up == 1 and db_up.spawned[-1]["channel"] == "commafinds" and len(db_up.plan_inserts) == 1,
      f"made={made_up} {db_up.spawned[-1:]}")

# mw_a1_producer 일일 목표 가드 — 목표 1 이면 made 1 에서 이미 reached
import mw_a1_producer as PR  # noqa: E402


class GuardDB:
    def q(self, sql):
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": [{"channel": "comma", "n": 1}]}]
        if "schedule_plan" in sql and "shop-serial-0100" in sql:
            return [{"rows": [{"detail": {"targets": TARGETS_11}}]}]
        return []


g_res = PR.run_production(GuardDB(), {"detail": {"daily_target_guard": True, "channel": "comma"}},
                          "shopq-20270105-01", DAY)
check("S1 producer daily_target_guard — 목표 1 이면 made 1 에서 skipped · target 1 · note '1편'",
      g_res.get("status") == "skipped" and g_res.get("evidence", {}).get("daily_target_reached") is True
      and g_res.get("evidence", {}).get("target") == 1 and "1편" in g_res.get("note", ""),
      str(g_res)[:240])


# ====================================================================== S-2) 전단지 4+4 배분
def _counts(slots):
    return {k: slots.count(k) for k in ("threads_a", "threads_b", "tistory", "naver", "pinterest")}


_wed = FP.slots_for_day("2027-01-06")       # 수요일 — 전단지 데이
_sun = FP.slots_for_day("2027-01-03")       # 일요일 — 전단지 데이
_mon = FP.slots_for_day("2027-01-04")       # 월요일
check("S2 BASE_SLOTS = Threads 4 + 티스토리 4 (8) · pinterest 없음",
      len(FP.BASE_SLOTS) == 8 and FP.BASE_SLOTS.count("threads_a") == 2 and FP.BASE_SLOTS.count("threads_b") == 2
      and FP.BASE_SLOTS.count("tistory") == 4 and "pinterest" not in FP.BASE_SLOTS, str(FP.BASE_SLOTS))
check("S2 수요일 = Threads 4 + 티스토리 3 + 네이버 1 (총 8)",
      len(_wed) == 8 and _counts(_wed) == {"threads_a": 2, "threads_b": 2, "tistory": 3, "naver": 1, "pinterest": 0},
      str(_wed))
check("S2 일요일 = Threads 4 + 티스토리 4 (총 8 · 네이버 0)",
      len(_sun) == 8 and _counts(_sun) == {"threads_a": 2, "threads_b": 2, "tistory": 4, "naver": 0, "pinterest": 0},
      str(_sun))
check("S2 월요일 = Threads 4 + 티스토리 3 + 네이버 1 (총 8)",
      len(_mon) == 8 and _counts(_mon) == {"threads_a": 2, "threads_b": 2, "tistory": 3, "naver": 1, "pinterest": 0},
      str(_mon))
check("S2 모든 요일 8건 고정 (2027-01-03~01-09)",
      all(len(FP.slots_for_day("2027-01-%02d" % d)) == 8 for d in range(3, 10))
      and all(FP.slots_for_day("2027-01-%02d" % d).count("pinterest") == 0 for d in range(3, 10)))
check("S2 pinterest_eligible 함수는 유지(기존 행·feed 호환)",
      callable(getattr(FP, "pinterest_eligible", None)))


# ====================================================================== S-3) 공개 시간표 09/13/18
_ps = C.PUBLISH_SCHEDULE
check("S3 PUBLISH_SCHEDULE gakkeum 09:00 매일",
      tuple(_ps["gakkeum"]["times"]) == ("09:00",) and tuple(_ps["gakkeum"]["weekdays"]) == (1, 2, 3, 4, 5, 6, 7),
      str(_ps.get("gakkeum")))
check("S3 PUBLISH_SCHEDULE vector 13:00 매일",
      tuple(_ps["vector"]["times"]) == ("13:00",) and tuple(_ps["vector"]["weekdays"]) == (1, 2, 3, 4, 5, 6, 7),
      str(_ps.get("vector")))
check("S3 PUBLISH_SCHEDULE lighthouse 18:00 매일",
      tuple(_ps["lighthouse"]["times"]) == ("18:00",) and tuple(_ps["lighthouse"]["weekdays"]) == (1, 2, 3, 4, 5, 6, 7),
      str(_ps.get("lighthouse")))
check("S3 비뉴스 채널 공개 시각표 무변경 (nyun 12:00 · comma 10:00 · commafinds 16:00)",
      tuple(_ps["nyunkkambbak"]["times"]) == ("12:00",) and tuple(_ps["comma"]["times"]) == ("10:00",)
      and tuple(_ps["commafinds"]["times"]) == ("16:00",))
check("S3 NO_REGULAR_SCHEDULE 빈 튜플", tuple(P.NO_REGULAR_SCHEDULE) == (), str(P.NO_REGULAR_SCHEDULE))
_w = datetime(2027, 1, 2, 8, 0, tzinfo=KST)
check("S3 next_publish_at gakkeum → 같은 날 09:00",
      P.next_publish_at("gakkeum", now=_w) == datetime(2027, 1, 2, 9, 0, tzinfo=KST), str(P.next_publish_at("gakkeum", now=_w)))
check("S3 next_publish_at vector → 같은 날 13:00",
      P.next_publish_at("vector", now=datetime(2027, 1, 2, 12, 0, tzinfo=KST)) == datetime(2027, 1,2,13,0,tzinfo=KST),
      str(P.next_publish_at("vector", now=datetime(2027, 1, 2, 12, 0, tzinfo=KST))))
check("S3 next_publish_at lighthouse → 같은 날 18:00",
      P.next_publish_at("lighthouse", now=datetime(2027, 1, 2, 17, 0, tzinfo=KST)) == datetime(2027, 1,2,18,0,tzinfo=KST),
      str(P.next_publish_at("lighthouse", now=datetime(2027, 1, 2, 17, 0, tzinfo=KST))))
_pslots = {s["channel"]: s["time"] for s in C.PUBLISH_SLOTS}
check("S3 PUBLISH_SLOTS 에 vector 13:00 · lighthouse 18:00 반영",
      _pslots.get("vector") == "13:00" and _pslots.get("lighthouse") == "18:00", str(_pslots))


class _NoDB:
    def q(self, sql):
        return []


_pt = U.publish_target_at(_NoDB(), {"channel": "gakkeum", "slot_key": "", "meta": {}},
                          now=datetime(2027, 1, 2, 9, 10, tzinfo=KST))
check("S3 publish_target_at gakkeum — 업로드 +30분 유지(엄격 next_publish_at 미적용)",
      _pt == datetime(2027, 1, 2, 9, 40, tzinfo=KST), str(_pt))


# ====================================================================== S-4) POLL_SECONDS 60
_src = (HERE / "mw_routines.py").read_text(encoding="utf-8")
check("S4 mw_routines 기본 POLL_SECONDS 60 (env 없을 때)",
      'os.environ.get("ROUTINE_POLL", "60") or 60' in _src)
_env = dict(os.environ)
_env.pop("ROUTINE_POLL", None)
_probe = subprocess.run([sys.executable, "-c", "import mw_routines as R; print(R.POLL_SECONDS)"],
                        cwd=str(HERE), env=_env, capture_output=True, text=True)
check("S4 ROUTINE_POLL 없는 환경에서 POLL_SECONDS == 60",
      _probe.stdout.strip().splitlines()[-1:] == ["60"], (_probe.stdout[-200:], _probe.stderr[-200:]))
check("S4 env ROUTINE_POLL 우선(max 5) 규칙 유지", R.POLL_SECONDS == max(5, int(os.environ.get("ROUTINE_POLL", "60") or 60)),
      str(R.POLL_SECONDS))

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)

