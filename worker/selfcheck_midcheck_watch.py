# -*- coding: utf-8 -*-
"""selfcheck_midcheck_watch.py — MC 공통 중간 체크(Watchdog · mw_midcheck_watch) 자체 점검.

오프라인(모의 DB · status_rows_fn · blog_rows_fn · alert_fn · task_fn · probe_fn 만 사용, 네트워크 0).
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_midcheck_watch as M  # noqa: E402

KST = timezone(timedelta(hours=9))
fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """lab_settings select/insert · public.tasks insert 만 응답하는 모의 DB."""

    def __init__(self, state=None, fail_state=False):
        self.state = state
        self.fail_state = fail_state
        self.sqls = []
        self.tasks = []
        self.saved = 0

    def q(self, sql):
        self.sqls.append(sql)
        s = " ".join(sql.split()).lower()
        if s.startswith("select value from public.lab_settings"):
            if self.fail_state:
                raise RuntimeError("state down")
            return [{"value": self.state}] if self.state is not None else []
        if s.startswith("insert into public.lab_settings"):
            m = re.search(r"values \('midcheck\.watch', '(.*)'::jsonb", sql, re.S)
            if m:
                self.state = json.loads(m.group(1).replace("''", "'"))
                self.saved += 1
            return []
        if s.startswith("insert into public.tasks"):
            self.tasks.append(sql)
            return [{"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}]
        return []


def T(h, m, day=28):
    return datetime(2026, 12, day, h, m, 0, tzinfo=KST)


def SROW(key, title, status, deadline, result="", edited="2026-12-28T00:00:00.000Z"):
    return {"id": "row-" + key, "cells": [key, title, status, deadline, "지시 내용 " + key, result],
            "last_edited_time": edited}


def BROWS(items):
    out = []
    for it in items:
        out.append(dict(it))
    return out


class H:
    """한 시나리오용 하네스 — tick 을 시각별로 돌리며 발송·태스크를 모은다."""

    def __init__(self, rows=None, blogs=None, state=None):
        self.rows = list(rows if rows is not None else [])
        self.blogs = list(blogs if blogs is not None else [])
        self.db = FakeDB(state=state)
        self.alerts = []
        self.tasks = []
        self.raise_rows = False
        self.probe_calls = []
        self.probe_result = {"result": "no_link", "progress": False}

    def status_rows(self):
        if self.raise_rows:
            raise RuntimeError("Notion 502")
        return list(self.rows)

    def blog_rows(self):
        return list(self.blogs)

    def alert(self, db, text):
        self.alerts.append(text)

    def task(self, db, title, desc):
        self.tasks.append({"title": title, "desc": desc})
        return "t-1"

    def probe(self, it, entry):
        self.probe_calls.append(it["key"])
        return dict(self.probe_result)

    def tick(self, now):
        return M.tick(self.db, now, status_rows_fn=self.status_rows, blog_rows_fn=self.blog_rows,
                      alert_fn=self.alert, task_fn=self.task, probe_fn=self.probe)


# ================================================================ 0) 정적
src = (HERE / "mw_midcheck_watch.py").read_text(encoding="utf-8")
routines = (HERE / "mw_routines.py").read_text(encoding="utf-8")
check("STATE_KEY midcheck.watch", M.STATE_KEY == "midcheck.watch")
check("TASK_TITLE_PREFIX [MIDCHECK_WATCH]", M.TASK_TITLE_PREFIX == "[MIDCHECK_WATCH]")
check("기본 주기 10분", M.DEFAULT_INTERVAL_MIN == 10)
check("문턱 상수 20/40/60/120/30", (M.WAIT_REMIND_MIN, M.WAIT_WARN_MIN, M.PROG_REMIND_MIN,
                                   M.PROG_WARN_MIN, M.WARN_BEFORE_MIN) == (20, 40, 60, 120, 30))
check("읽기 전용 — 노션 PATCH/POST 없음",
      '_notion_call("PATCH"' not in src and "_notion_call('PATCH'" not in src
      and '_notion_call("POST"' not in src and "_notion_call('POST'" not in src)
check("상태창 행 수정 함수 없음(update_task 등 호출 0)",
      "update_task236" not in src and "mw_sourcing_selfheal" not in src)
check("mw_routines.tick 에 공통 중간 체크 hook",
      "from mw_midcheck_watch import tick as tick_midcheck" in routines and "tick_midcheck(db, now)" in routines)
check("기본 07:00 이전 보류(QUIET_UNTIL_HOUR=7)", M.QUIET_UNTIL_HOUR == 7)
check("감시 자체 장애 3회", M.WATCH_FAIL_LIMIT == 3)

# ================================================================ 1) 분류·마감 파싱
cl = M._classify_status
check("분류 waiting", cl("대기", "x") == "waiting")
check("분류 in_progress", cl("진행 중", "x") == "in_progress")
check("분류 owner 대표님 대기 (승인)", cl("대표님 대기 (승인)", "x") == "owner")
check("분류 owner 대표님 대기 (원자료)", cl("대표님 대기 (원자료)", "x") == "owner")
check("분류 owner 대표님 대기 (결재)", cl("대표님 대기 (결재)", "x") == "owner")
check("분류 skip 진행 중 (상시)", cl("진행 중 (상시)", "x") == "skip")
check("분류 skip 진행 중 (소싱 감시)", cl("진행 중 (소싱 감시)", "x") == "skip")
check("분류 skip 제목 [소싱…", cl("진행 중", "[소싱 즉시 충원] 직구 5건") == "skip")
check("분류 skip 완료", cl("완료", "x") == "skip")
check("분류 skip 보고 완료", cl("보고 완료", "x") == "skip")
check("분류 skip 보류 (…)·폐기", cl("보류 (대표님 확정 · 2026-12-13)", "x") == "skip" and cl("폐기", "x") == "skip")

dl, st = M.parse_deadline("즉시 (2026-12-28 14:30 KST)", "2026-12-28")
check("마감 YYYY-MM-DD HH:MM → ok", st == "ok" and dl == T(14, 30), f"{st} {dl}")
check("마감 빈 칸 → none", M.parse_deadline("")[1] == "none")
dl, st = M.parse_deadline("주간 (매주 일요일 18:00 정리, 특가 발생 시 즉시)", "2026-12-28")
check("마감 날짜 없음 → unparsable", st == "unparsable" and dl is None)

# 2026-12-28 v1.1 — 뮤즈 TASK-348 필수 보완 1: 표기형별 4형 단언
dl, st = M.parse_deadline("즉시 (2026-12-28 06:20 KST · 마감 60분)", "2026-12-28")
check("필수1-① TASK-348형 YYYY-MM-DD HH:MM + 마감 N분 → 기준 시각+N분(07:20)",
      st == "plus" and dl == T(7, 20), f"{st} {dl}")
dl, st = M.parse_deadline("즉시 (2026-12-27 KST · 마감 60분)", "2026-12-28")
check("필수1-② TASK-317형 날짜만+마감 N분 · 과거 날짜 → 그날 23:59 (경고 유지)",
      st == "date" and dl == datetime(2026, 12, 27, 23, 59, tzinfo=KST), f"{st} {dl}")
dl, st = M.parse_deadline("즉시 (2026-12-28 KST · 마감 60분)", "2026-12-28")
check("필수1-③ 오늘 날짜+마감 N분 → 파싱 불가(60분 리마인드만·경고 제외)",
      st == "unparsable" and dl is None, f"{st} {dl}")
dl, st = M.parse_deadline("즉시 (2026-12-28 KST · 오늘 중 발행 완료 — 임시저장 없이 바로 발행)", "2026-12-28")
check("필수1-④ TASK-335형 날짜만(마감 N분 없음) → 그날 23:59",
      st == "date" and dl == datetime(2026, 12, 28, 23, 59, tzinfo=KST), f"{st} {dl}")
dl, st = M.parse_deadline("즉시 (2026-12-28 05:10 KST 요청 · 다음 제작 회차 2026-12-29 01:00 전까지)", "2026-12-28")
check("필수1-⑤ 시각 여러 개·마감 N분 없음 → 마지막 시각(12-29 01:00)",
      st == "ok" and dl == datetime(2026, 12, 29, 1, 0, tzinfo=KST), f"{st} {dl}")

# v1.1 동작 단언 — TASK-348형(06:20 + 마감 60분 → 07:20) · 오늘 날짜+마감 60분형(파싱 불가 → 60분 리마인드만)
h348 = H(rows=[SROW("TASK-348", "검토 요청", "진행 중", "즉시 (2026-12-28 06:20 KST · 마감 60분)")], blogs=[])
h348.tick(T(6, 20))
h348.tick(T(6, 50))
check("v1.1 TASK-348형 — 06:50 마감 30분 전에 아직 알림 0(06:20 요청 시각 오인 없음)", h348.alerts == [], str(h348.alerts)[:200])
h348.tick(T(7, 20))
check("v1.1 TASK-348형 — 07:20 마감 초과 경고 1줄", len(h348.alerts) == 1 and "⚠️ 확인 필요 — TASK-348" in h348.alerts[0]
      and "마감 초과" in h348.alerts[0], str(h348.alerts)[:200])

h_unk = H(rows=[SROW("TASK-900", "오늘 마감분", "진행 중", "즉시 (2026-12-28 KST · 마감 60분)")], blogs=[])
h_unk.tick(T(10, 0))
h_unk.tick(T(11, 0))
check("v1.1 오늘 날짜+마감 60분형 — 60분 리마인드 1줄", len(h_unk.alerts) == 1 and "⏱️ 중간 체크 — TASK-900" in h_unk.alerts[0],
      str(h_unk.alerts)[:200])
h_unk.tick(T(12, 0))
h_unk.tick(T(13, 0))
check("v1.1 오늘 날짜+마감 60분형 — 120분 지나도 경고 0(23:59 지연 없음)", len(h_unk.alerts) == 1 and len(h_unk.tasks) == 0,
      str(h_unk.alerts)[:200])

# ================================================================ 2) 원장 → 항목 추출
rows = [
    SROW("업무 ID", "업무명", "상태", "마감 시각", "지시 내용", "결과 링크"),
    SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)", "(작업 후 기입)"),
    SROW("TASK-002", "진행 지시", "진행 중", "즉시 (2026-12-28 18:00 KST)", "결과 없음"),
    SROW("TASK-003", "승인 대기", "대표님 대기 (승인)", "즉시 (2026-12-28 KST)", ""),
    SROW("TASK-004", "상시 루틴", "진행 중 (상시)", "주간", ""),
    SROW("TASK-005", "[소싱] 충원", "진행 중", "즉시 (2026-12-28 09:00 KST)", ""),
    SROW("TASK-006", "ended", "완료", "즉시 (2026-12-28 09:00 KST)", "발행 완료"),
    SROW("TASK-007", "소싱감시 루틴", "진행 중 (소싱 감시)", "매일", ""),
]
items, owners = M._status_items(rows)
check("상태창 항목 — 감시 2건(TASK-001·002)", sorted(i["key"] for i in items) == ["TASK-001", "TASK-002"], str([i["key"] for i in items]))
check("상태창 — 대표님 확인 대기 1건(TASK-003)", [o["key"] for o in owners] == ["TASK-003"])
check("상태창 — TASK-001 state waiting", next(i for i in items if i["key"] == "TASK-001")["state"] == "waiting")
check("상태창 — TASK-002 state in_progress", next(i for i in items if i["key"] == "TASK-002")["state"] == "in_progress")

blogs = BROWS([
    {"page_id": "11111111-aaaa-bbbb-cccc-111111111111", "title": "김포 눈 글", "status": "작성 중", "kind": "일상·정보", "channel": "쉼표 직구템", "date": "2026-12-27", "points": "p", "memo": "m"},
    {"page_id": "22222222-aaaa-bbbb-cccc-222222222222", "title": "새 원자료", "status": "원자료 대기", "kind": "일상·정보", "channel": "쉼표의자리", "date": "", "points": "", "memo": ""},
    {"page_id": "33333333-aaaa-bbbb-cccc-333333333333", "title": "끝난 글", "status": "발행 완료", "kind": "일상·정보", "channel": "", "date": "", "points": "", "memo": ""},
])
bitems, bowners = M._blog_items(blogs)
check("블로그 — 작성 중 1건만 감시", [i["key"] for i in bitems] == ["blog:11111111"] and bitems[0]["state"] == "in_progress")
check("블로그 — 원자료 대기 → 대표님 대기", [o["key"] for o in bowners] == ["blog:22222222"] and bowners[0]["owner_reason"] == "대표님 대기 (원자료)")
check("블로그 — 발행 완료 제외", all(i["key"] != "blog:33333333" for i in bitems))

# ================================================================ 3) 첫 사이클 → 스냅샷만, 알림 0
h = H(rows=[SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
r = h.tick(T(10, 0))
check("첫 체크 — 알림 0", h.alerts == [] and len(h.tasks) == 0)
st0 = h.db.state
check("첫 체크 — rows 스냅샷 저장(since=10:00)", st0["rows"]["TASK-001"]["since"] == "2026-12-28T10:00:00+09:00", str(st0["rows"].get("TASK-001")))
check("첫 체크 — last_check_at 기록", st0.get("last_check_at") == "2026-12-28T10:00:00+09:00")
check("첫 체크 — lab_settings 저장 호출", h.db.saved >= 1)

# 간격 게이트 — 5분 뒤 skip · 10분 뒤 실행
check("10분 미만 tick skip", h.tick(T(10, 5)).get("skipped") == "interval")
check("10분 뒤 실행", "skipped" not in h.tick(T(10, 10)))

# ================================================================ 4) 대기 20분 리마인드 · 40분 경고 · 중복 0
h = H(rows=[SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
h.tick(T(10, 0))            # 첫 스냅샷
h.tick(T(10, 10))
h.tick(T(10, 20))           # 20분 → 리마인드
check("대기 20분 — 리마인드 1줄", len(h.alerts) == 1 and "⏱️ 중간 체크 — TASK-001" in h.alerts[0], str(h.alerts)[:200])
check("대기 20분 — 20분째 변화 없음 문구", "20분째 변화 없음" in h.alerts[0], h.alerts[0][:200])
check("대기 20분 — reminded 표시", h.db.state["rows"]["TASK-001"]["reminded"] is True and h.db.state["rows"]["TASK-001"]["warned"] is False)
h.tick(T(10, 30))
check("대기 30분 — 추가 알림 0", len(h.alerts) == 1)
h.tick(T(10, 40))           # 40분 → 경고 + 확인 행
check("대기 40분 — 경고 1줄", len(h.alerts) == 2 and "⚠️ 확인 필요 — TASK-001" in h.alerts[1], str(h.alerts)[-1][:200])
check("대기 40분 — public.tasks 확인 행 1개 · [MIDCHECK_WATCH]", len(h.tasks) == 1 and "[MIDCHECK_WATCH]" in h.tasks[0]["title"])
check("대기 40분 — warned·task_id 기록", h.db.state["rows"]["TASK-001"]["warned"] is True and h.db.state["rows"]["TASK-001"]["task_id"] == "t-1")
h.tick(T(10, 50))
h.tick(T(11, 0))
check("대기 40분 뒤 — 재독촉 0(건당 1회)", len(h.alerts) == 2 and len(h.tasks) == 1)

# ================================================================ 5) 내용 변경 → 시계 리셋 · 다시 리마인드
h.rows[0] = SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)", "진행 시작 메모")
h.tick(T(11, 10))
e = h.db.state["rows"]["TASK-001"]
check("변경 감지 — since 리셋 · 발송 표시 초기화", e["since"] == "2026-12-28T11:10:00+09:00" and e["reminded"] is False and e["warned"] is False)
h.tick(T(11, 30))
check("변경 뒤 20분 → 리마인드 다시 1회", len(h.alerts) == 3 and "⏱️ 중간 체크" in h.alerts[-1])

# hash 무변화인데 last_edited_time 만 바뀜 → 시계 리셋 안 함
h2 = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "")], blogs=[])
h2.tick(T(10, 0))
h2.rows[0] = SROW("TASK-002", "진행 지시", "진행 중", "", edited="2026-12-28T10:05:00.000Z")
h2.tick(T(10, 10))
check("last_edited_time 만 변경 — since 유지", h2.db.state["rows"]["TASK-002"]["since"] == "2026-12-28T10:00:00+09:00",
      str(h2.db.state["rows"]["TASK-002"].get("since")))

# ================================================================ 6) 진행 중 · 마감 없음 60/120
h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "")], blogs=[])
for t in [(10, 0), (10, 30), (10, 50), (11, 0)]:
    h.tick(T(*t))
check("진행 중·마감 없음 60분 — 리마인드 1줄", len(h.alerts) == 1 and "⏱️ 중간 체크 — TASK-002" in h.alerts[0] and "60분째" in h.alerts[0], str(h.alerts)[:200])
h.tick(T(11, 30))
h.tick(T(12, 0))
check("진행 중·마감 없음 120분 — 경고 1줄 + 확인 행", len(h.alerts) == 2 and "⚠️ 확인 필요 — TASK-002" in h.alerts[1] and len(h.tasks) == 1,
      str(h.alerts)[-1][:200])
h.tick(T(12, 30))
check("진행 중·마감 없음 — 120분 뒤 추가 알림 0", len(h.alerts) == 2)

# ================================================================ 7) 진행 중 · 마감 있음
h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
h.tick(T(9, 0))             # since 09:00 · deadline 12:00 → remind_at max(11:30, 10:00)=11:30
h.tick(T(10, 30))
check("마감 있음 — 60분 지났어도 마감 30분 전 전엔 조용", h.alerts == [])
h.tick(T(11, 30))
check("마감 있음 — 마감 30분 전(11:30) 리마인드", len(h.alerts) == 1 and "⏱️ 중간 체크 — TASK-002" in h.alerts[0], str(h.alerts)[:200])
h.tick(T(12, 0))
check("마감 있음 — 마감 초과 12:00 경고", len(h.alerts) == 2 and "⚠️ 확인 필요 — TASK-002" in h.alerts[1] and "마감 초과" in h.alerts[1], str(h.alerts)[-1][:200])

# 짧은 마감 — 리마인드 시각이 마감 이후면 리마인드 생략, 경고만
h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "즉시 (2026-12-28 10:40 KST)")], blogs=[])
h.tick(T(10, 0))            # remind_at = max(10:10, 11:00) = 11:00 ≥ deadline 10:40 → 리마인드 생략
h.tick(T(10, 10))
h.tick(T(10, 30))
check("짧은 마감 — 리마인드 생략(마감 전 알림 0)", h.alerts == [], str(h.alerts)[:200])
h.tick(T(10, 40))
check("짧은 마감 — 마감 초과 경고만 1줄", len(h.alerts) == 1 and "⚠️ 확인 필요" in h.alerts[0], str(h.alerts)[:200])

# ================================================================ 8) 진행 중 · 마감 파싱 불가 → 리마인드만
h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "주간 (매주 일요일 18:00 정리, 특가 발생 시 즉시)")], blogs=[])
h.tick(T(10, 0))
h.tick(T(11, 0))
check("마감 파싱 불가 — 60분 리마인드 1줄", len(h.alerts) == 1 and "⏱️ 중간 체크" in h.alerts[0], str(h.alerts)[:200])
h.tick(T(12, 0))
h.tick(T(13, 0))
check("마감 파싱 불가 — 120분 지나도 경고 0", len(h.alerts) == 1 and len(h.tasks) == 0)

# ================================================================ 9) 대기 마감 초과 → 20분 전이라도 경고
h = H(rows=[SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 10:15 KST)")], blogs=[])
h.tick(T(10, 0))
h.tick(T(10, 10))
h.tick(T(10, 20))
check("대기 마감 초과 — 20분에 경고 1줄(리마인드 대체) · 리마인드 중복 0", len(h.alerts) == 1 and "⚠️ 확인 필요" in h.alerts[0] and h.db.state["rows"]["TASK-001"]["reminded"] is True, str(h.alerts)[:300])

# ================================================================ 10) 07:00 이전 보류 → 07:00 첫 전송(발생 시각)
h = H(rows=[SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
h.tick(T(5, 0))
h.tick(T(5, 10))
h.tick(T(5, 20))
check("07:00 이전 — 알림 보류(발송 0)", h.alerts == [])
e = h.db.state["rows"]["TASK-001"]
check("07:00 이전 — 판정·기록은 그대로(reminded·발생 시각)", e["reminded"] is True and e["reminded_at"] == "2026-12-28T05:20:00+09:00")
check("07:00 이전 — pending_alerts 1건", len(h.db.state["pending_alerts"]) == 1 and h.db.state["pending_alerts"][0]["at"] == "2026-12-28T05:20:00+09:00")
check("07:00 이전 — 리마인드는 기록(확인 행) 없음", len(h.tasks) == 0)
h.tick(T(5, 30))
h.tick(T(5, 40))            # 40분 → 경고도 07:00 이전이라 보류
for t in [(5, 50), (6, 0), (6, 30)]:
    h.tick(T(*t))
check("07:00 이전 계속 — 발송 0 · pending 2건(리마인드 05:20 + 경고 05:40)", h.alerts == [] and len(h.db.state["pending_alerts"]) == 2, str([r["at"] for r in h.db.state.get("pending_alerts", [])]))
h.tick(T(7, 0))
check("07:00 첫 전송 — 보류 알림 1줄(발생 시각 05:20·05:40 포함)", len(h.alerts) == 1 and "[05:20]" in h.alerts[0] and "[05:40]" in h.alerts[0] and "⏱️ 중간 체크" in h.alerts[0], str(h.alerts)[:300])
check("07:00 첫 전송 — pending 비움 · alerts_today 기록", h.db.state["pending_alerts"] == [] and len(h.db.state["alerts_today"]) == 2)
check("07:00 이전 경고 판정 즉시 확인 행 1개(발송은 보류 · 기록은 그대로)", len(h.tasks) == 1 and "[MIDCHECK_WATCH]" in h.tasks[0]["title"]
      and h.db.state["rows"]["TASK-001"]["task_id"] == "t-1")
h.tick(T(7, 10))
check("07:00 이후 — 재전송 0", len(h.alerts) == 1)

# ================================================================ 11) 하루 상한 → overflow(09:00 브리핑 합침)
os.environ["MIDCHECK_WATCH_DAILY_CAP"] = "2"
h = H(rows=[SROW(f"TASK-10{i}", f"대기 {i}", "대기", "즉시 (2026-12-28 12:00 KST)") for i in range(1, 4)], blogs=[])
h.tick(T(10, 0))
h.tick(T(10, 20))
check("하루 상한 2건 — 2줄만 발송", len(h.alerts) == 2, str(len(h.alerts)))
check("하루 상한 초과 — overflow_today 1건(발송 안 함)", len(h.db.state["overflow_today"]) == 1 and h.db.state["overflow_today"][0]["key"] == "TASK-103")
os.environ.pop("MIDCHECK_WATCH_DAILY_CAP", None)

# ================================================================ 12) 경고 직전 1회 확인 — 결과 페이지에 변화 있으면 리마인드로 강등
h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "", result="결과 페이지 https://app.notion.com/p/x-443670c1-3c75-81b3-8e75-fb45e2db9a47")], blogs=[])
h.probe_result = {"result": "page_edited", "progress": True}
h.tick(T(10, 0))
h.tick(T(11, 0))            # 60분 → 리마인드(probe 전)
h.tick(T(12, 0))            # 120분 → 경고 직전 probe → 진행 중 → 리마인드로 강등
check("경고 직전 probe 1회 호출(12:00)", h.probe_calls == ["TASK-002"], str(h.probe_calls))
check("probe 진행 중 → 경고 대신 리마인드(⏱️) · 확인 행 0", len(h.alerts) == 2 and "⏱️ 중간 체크" in h.alerts[-1] and len(h.tasks) == 0, str(h.alerts)[:300])
e = h.db.state["rows"]["TASK-002"]
check("probe 강등 — since 리셋 · warned 아님", e["since"] == "2026-12-28T12:00:00+09:00" and e["warned"] is False and e["probe_downgraded_at"] == "2026-12-28T12:00:00+09:00")

h = H(rows=[SROW("TASK-002", "진행 지시", "진행 중", "", result="결과 페이지 링크 없음")], blogs=[])
h.probe_result = {"result": "no_link", "progress": False}
h.tick(T(10, 0))
h.tick(T(11, 0))
h.tick(T(12, 0))
check("probe 변화 없음 → 경고 그대로", len(h.alerts) == 2 and "⚠️ 확인 필요" in h.alerts[1], str(h.alerts)[:300])
check("probe 는 경고 직전 1회만", h.probe_calls == ["TASK-002"], str(h.probe_calls))
check("_extract_notion_page_id 슬러그 URL",
      M._extract_notion_page_id("결과 https://app.notion.com/p/abc-443670c1-3c75-81b3-8e75-fb45e2db9a47?pvs=4")
      == "443670c1-3c75-81b3-8e75-fb45e2db9a47")
check("_extract_notion_page_id 링크 없음 → ''", M._extract_notion_page_id("결과 페이지 — 초안 완료") == "")

# ================================================================ 13) 체크 실패 → 시계 정지 · 3회 연속 → 감시 장애 1건
h = H(rows=[SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
h.tick(T(10, 0))
since0 = h.db.state["rows"]["TASK-001"]["since"]
h.raise_rows = True
r1 = h.tick(T(10, 10))
check("실패 1회 — error · fail_count 1", r1.get("error") == "cycle" and h.db.state.get("fail_count") == 1 and r1.get("fail_count") == 1)
check("실패 회차 — 스냅샷·시계 그대로(since 유지)", h.db.state["rows"]["TASK-001"]["since"] == since0)
check("실패 회차 — 알림 0", h.alerts == [] and h.tasks == [])
h.tick(T(10, 20))
check("실패 2회 — 아직 장애 보고 없음", h.db.state.get("fail_count") == 2 and h.alerts == [])
h.tick(T(10, 30))
check("실패 3회 — 감시 자체 장애 1줄 + 확인 행 1개", len(h.alerts) == 1 and "Watchdog" in h.alerts[0] and len(h.tasks) == 1, str(h.alerts)[:200])
h.tick(T(10, 40))
check("실패 4회 — 장애 보고 중복 0", len(h.alerts) == 1 and len(h.tasks) == 1)
h.raise_rows = False
h.tick(T(10, 50))
check("복구 성공 — fail_count 0 · 스냅샷 유지 · 시계 그대로(50분 경과 → 경고 1줄)",
      h.db.state.get("fail_count") == 0 and h.db.state["rows"]["TASK-001"]["since"] == since0
      and len(h.alerts) == 2 and "⚠️ 확인 필요" in h.alerts[-1], str(h.alerts[-1:])[:200])

# ================================================================ 14) 완료·제외 건은 알림 0 · 사라진 건 정리
h = H(rows=[SROW("TASK-006", "끝난 일", "완료", "즉시 (2026-12-28 09:00 KST)"),
            SROW("TASK-003", "승인 대기", "대표님 대기 (승인)", "즉시 (2026-12-28 KST)"),
            SROW("TASK-001", "대기 지시", "대기", "즉시 (2026-12-28 12:00 KST)")], blogs=[])
h.tick(T(10, 0))
h.tick(T(10, 20))
h.tick(T(10, 40))
check("완료·대표님 대기 — 알림·태스크 0", len([a for a in h.alerts if "TASK-006" in a or "TASK-003" in a]) == 0)
check("owner_waiting — 대표님 대기 1건", [o["key"] for o in h.db.state.get("owner_waiting", [])] == ["TASK-003"])
h.rows = [SROW("TASK-001", "대기 지시", "완료", "즉시 (2026-12-28 12:00 KST)")]
h.tick(T(10, 50))
check("완료로 바뀐 건 — rows 에서 제거", "TASK-001" not in h.db.state["rows"])

print(("SELFCHECK OK %d/%d" % (passed, total)) if not fails else ("FAIL · %d / %d" % (len(fails), total)))
for f in fails:
    print(" -", f)
sys.exit(0 if not fails else 1)
