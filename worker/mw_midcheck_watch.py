# -*- coding: utf-8 -*-
"""mw_midcheck_watch.py — 2026-12-28 MC: 일반 지시·블로그 발행·협업/합의 공통 중간 체크(Watchdog) — 10분 주기.

근거(대표님 2026-12-28):
  05:23 "전체적으로 볼 때 지시/의뢰/협업 등. 상태가 변경 될 때까지 대기하는 것 같은데.. 중간 체크 로직이 필요해 보여요"
  05:24 "소싱은 여러 곳을 검색해야 하니 30분 단위 이지만 그외건은 10분 단위로 해도 될것 같은데"
  05:25 "이 내용은 협업으로 의견 모아서 시간을 정하면 되지 않을까요?"
  → 마크·뮤즈 합의 v1.2 (reports/2026-12-28-공통-중간체크-주기-마크-뮤즈-협업안.md · 2026-12-28 05:56 확정).

확정 규칙(v1.2) — 이 모듈이 옮긴 것
  · 주기: 10분 기본 단일 — mw_routines.tick 이 매 tick(≈20초) 호출하는 tick() 이 간격을 게이트한다.
    문턱은 '연속 횟수'가 아니라 성공한 체크 시각 기준 누적 분으로 센다. 체크 실패 회차는 분·횟수에서 빼고 시계를 멈춘다.
  · 원장(읽기 전용 — 상태창 행을 고치지 않는다):
      ① 노션 「📌 모아 업무 지시서 (상태창)」 표 전체(100행씩 4회 호출 · 약 4.2MB · 약 1.5초)
      ② 노션 「📝 블로그 원자료함」 DB(1회 호출 · 수 KB)
  · 대상 구분(상태 칸 표기로 기계 식별):
      - 대기(아무도 안 집음): 상태 칸이 '대기'
      - 진행 중: 상태 칸이 '진행 중'
      - 제외: '완료'·'보고 완료'·'보류'·'폐기' 로 시작 · '진행 중 (상시)' · '진행 중 (소싱 감시)' · 제목 '[소싱' 으로 시작
      - '대표님 대기 (…)': 감시 제외 — '대표님 확인 대기' 목록(owner_waiting)에만(아침 브리핑 1줄)
      - 블로그 원자료함: '작성 중'·'임시저장' → 진행 중(마감 없음 60/120분) · '원자료 대기' → 대표님 대기(원자료) ·
        '발행 완료'·'보류'·운영 지침 행 제외
  · 무진전 = 행 셀 텍스트(링크 URL 포함) 해시 스냅샷(sha1)이 직전 성공 체크와 같음.
    해시가 무변화인데 행 last_edited_time 만 바뀐 경우는 무진전 시계를 리셋하지 않는다(행 시각은 보조·디버그용).
  · 문턱(성공한 체크 시각 기준 누적 분):
      - 대기: 20분 무응답 → ⏱️ 리마인드 1회 · 40분 무응답 또는 마감 초과 → ⚠️ 경고 1회
      - 진행 중 · 마감 있음: max(마감 30분 전, 마지막 변화 후 60분) 리마인드 1회(둘 다 성립) · 마감 초과 → 경고 1회
        (리마인드 시각이 마감 이후로 계산되면 리마인드 생략 — 마감 초과 경고만)
      - 진행 중 · 마감 없음(마감 칸이 비어 있음): 60분 무변화 리마인드 · 120분 무변화 경고
      - 진행 중 · 마감 파싱 불가(텍스트는 있으나 날짜 없음): 60분 무변화 리마인드만 — 경고 제외(기본 마감 60분 자동 적용 금지)
      - 마감 파싱(v1.1 · 뮤즈 TASK-348 필수 보완 1):
          · 'YYYY-MM-DD HH:MM … 마감 N분' → 그 시각 + N분 = 마감 (예: 즉시 (2026-12-28 06:20 KST · 마감 60분) → 07:20)
          · 'YYYY-MM-DD … 마감 N분'(날짜만) → 과거 날짜면 그날 23:59(경고 유지) · 오늘(또는 미래) 날짜면 파싱 불가(60분 리마인드만·경고 제외)
          · 'YYYY-MM-DD …'(마감 N분 없음) → 그날 23:59 · 시각이 여러 개면 마지막 것('… 전까지' 목표 시각) · 날짜 없으면 파싱 불가
  · 기록(남기는 곳 — 상태창 행 수정 0건):
      - 관제실 메신저: 루다 이름 1줄(insert_reply) — '⏱️ 중간 체크 — TASK-xxx …' / '⚠️ 확인 필요 — TASK-xxx …'
      - lab_settings['midcheck.watch']: 건별 상태(해시·변화 없음 시작 시각·리마인드/경고 여부·발생 시각) + alerts_today + owner_waiting
      - public.tasks: 경고 시에만 루다 확인 행 1개(제목 '[MIDCHECK_WATCH] …' · assignee 루다 · 루프 금지 표기)
  · 금지선: 건당 리마인드 1회 · 경고 1회 · 같은 건 같은 날 최대 2건 · 하루 전체 상한(기본 12건) 초과 시 09:00 브리핑 1줄로 합침
    (overflow_today 로 남김) · 07:00 이전 알림 보류(판정·기록은 그대로 · 발생 시각 기록 → 07:00 이후 첫 전송에 함께) ·
    완료·보고 완료·보류·폐기 재독촉 금지 · 상태창 행 수정 금지(자기참조 리셋 방지) · 경고 확인 행 루프 금지 ·
    마감 파싱 불가 경고 금지 · 경고 직전 1회만 결과 페이지를 조회해 이미 진행 중이면 경고를 리마인드로 낮춘다.
  · 댓글 API(Notion GET /v1/comments?block_id=…)는 워커 NOTION_TOKEN 으로 403 restricted_resource 실측(2026-12-28)
    → '경고 직전 1회 확인'은 결과 페이지(노션 페이지) 조회로 대체한다(_default_probe).
  · 연속 3회 체크 실패 → 감시 자체 장애로 루다 확인 목록 1건(07:00 이후 노출).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
from datetime import datetime, timedelta

from mw_core import KST, lit, log

STATE_KEY = "midcheck.watch"
DEFAULT_INTERVAL_MIN = 10      # 체크 주기(분) — 10분 단일(마크·뮤즈 합의)
WAIT_REMIND_MIN = 20           # 대기: 20분 무응답 → 리마인드
WAIT_WARN_MIN = 40             # 대기: 40분 무응답 → 경고
PROG_REMIND_MIN = 60           # 진행 중: 마지막 변화 후 60분 → 리마인드(마감 있음은 60분 이상 + 마감 30분 전 이후)
PROG_WARN_MIN = 120            # 진행 중(마감 없음): 120분 무변화 → 경고
WARN_BEFORE_MIN = 30           # 진행 중(마감 있음): 마감 30분 전부터 리마인드 가능
DEFAULT_DAILY_CAP = 12         # 하루 전체 알림 상한 — 넘으면 09:00 브리핑 1줄로 합침
QUIET_UNTIL_HOUR = 7           # 07:00 이전 알림 보류(대표님 지침)
WATCH_FAIL_LIMIT = 3           # 연속 체크 실패 3회 → 감시 자체 장애 1건
KEEP_HISTORY = 12
KEEP_ALERTS = 20
EXCLUDED_DONE = ("완료", "보고 완료", "보류", "폐기")
OWNER_PREFIX = "대표님 대기"
EXCLUDED_PROGRESS = ("진행 중 (상시)", "진행 중 (소싱 감시)")
BLOG_WATCH_STATUSES = ("작성 중", "임시저장")
BLOG_OWNER_STATUS = "원자료 대기"
TASK_TITLE_PREFIX = "[MIDCHECK_WATCH]"

_RE_DATETIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})")
_RE_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RE_MIN = re.compile(r"마감\s*(\d+)\s*분")
_RE_NOTION_URL = re.compile(r"https?://(?:[a-z0-9-]+\.)?notion\.(?:so|site)/\S+|https?://(?:www\.)?notion\.com/\S+|https?://app\.notion\.com/\S+", re.I)
_RE_HEX32 = re.compile(r"[0-9a-fA-F]{32}")


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, "")).strip() or default)
    except ValueError:
        return default


def _on() -> bool:
    return os.environ.get("MIDCHECK_WATCH_ENABLED", "1").lower() not in ("0", "false", "no", "off")


def _kst(now=None) -> datetime:
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except ValueError:
        return None


def _iso(dt: datetime) -> str:
    return _kst(dt).isoformat(timespec="seconds")


def _quiet(now: datetime) -> bool:
    """07:00 이전 — 알림만 보류(판정·기록은 그대로)."""
    return _kst(now).hour < QUIET_UNTIL_HOUR


def parse_deadline(text, today=None):
    """마감 칸 자유 텍스트 → (deadline_dt | None, state).
    state: 'ok'(YYYY-MM-DD HH:MM) · 'plus'(기준 시각 + 마감 N분) · 'date'(날짜만 → 그날 23:59) ·
           'none'(빈 칸) · 'unparsable'(날짜 없음 · 오늘 날짜 + 마감 N분형).

    2026-12-28 v1.1 — 뮤즈 TASK-348 필수 보완 1:
      · 'YYYY-MM-DD HH:MM … 마감 N분' → 그 시각 + N분 = 마감 (예: 즉시 (2026-12-28 06:20 KST · 마감 60분) → 07:20)
      · 'YYYY-MM-DD … 마감 N분'(날짜만) → 과거 날짜면 그날 23:59(경고 유지) · 오늘(또는 미래) 날짜면 파싱 불가
        (60분 리마인드만·경고 제외 — 23:59 로 밀려 리마인드가 지연되는 것 방지)
      · 'YYYY-MM-DD …'(마감 N분 없음) → 그날 23:59
      · 시각이 여러 개면 마지막 것(보통 '… 전까지' 목표 시각) — 예: '05:10 KST 요청 · 다음 제작 회차 2026-12-29 01:00 전까지' → 12-29 01:00
    """
    s = str(text or "").strip()
    if not s:
        return None, "none"
    today = str(today or datetime.now(KST).date().isoformat())[:10]
    mmin = _RE_MIN.search(s)
    minutes = int(mmin.group(1)) if mmin else 0
    dts = list(_RE_DATETIME.finditer(s))
    if dts:
        m = dts[0] if minutes else dts[-1]
        try:
            base = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                            int(m.group(4)), int(m.group(5)), tzinfo=KST)
        except ValueError:
            base = None
        if base is not None:
            if minutes:
                return base + timedelta(minutes=minutes), "plus"
            return base, "ok"
    m = _RE_DATE.search(s)
    if m:
        try:
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST).date().isoformat()
        except ValueError:
            day = ""
        if day:
            if minutes and day >= today:
                return None, "unparsable"
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 23, 59, tzinfo=KST), "date"
    return None, "unparsable"


def _classify_status(status: str, title: str) -> str:
    """상태 칸 표기로 기계 식별 — 'owner' | 'waiting' | 'in_progress' | 'skip'."""
    s = str(status or "").strip()
    t = str(title or "").strip()
    if not s:
        return "skip"
    if s.startswith(OWNER_PREFIX):
        return "owner"
    for prefix in EXCLUDED_DONE:
        if s.startswith(prefix):
            return "skip"
    for prefix in EXCLUDED_PROGRESS:
        if s.startswith(prefix):
            return "skip"
    if t.startswith("[소싱"):
        return "skip"
    if s.startswith("대기"):
        return "waiting"
    if s.startswith("진행 중"):
        return "in_progress"
    return "skip"


def _hash_cells(cells) -> str:
    return hashlib.sha1("\x1f".join(str(c or "") for c in cells).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 노션 읽기(읽기 전용)
def _default_status_rows() -> list:
    """노션 「📌 모아 업무 지시서 (상태창)」 표 전체 — 100행씩 4회 호출. GET 만 한다(수정 0건)."""
    from mw_moa_trigger import _notion_call, _table_id, _rich_plain_linked, _pad_cells
    out, cursor = [], None
    while True:
        path = f"/blocks/{_table_id()}/children?page_size=100"
        if cursor:
            path += "&start_cursor=" + urllib.parse.quote(str(cursor))
        data = _notion_call("GET", path) or {}
        for block in (data.get("results") or []):
            if not isinstance(block, dict):
                continue
            if block.get("type") != "table_row" and "table_row" not in block:
                continue
            payload = block.get("table_row") or {}
            cells = _pad_cells([_rich_plain_linked(c) for c in (payload.get("cells") or [])])
            out.append({"id": str(block.get("id") or ""), "cells": cells,
                        "last_edited_time": str(block.get("last_edited_time") or "")})
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not cursor:
            break
    return out


def _default_blog_rows() -> list:
    """노션 「📝 블로그 원자료함」 DB 전체(1회 호출 · 수 KB) — 읽기 전용."""
    from mw_blog_handoff import query_all_rows, is_guide_row
    out = []
    for r in (query_all_rows() or []):
        if r.get("archived") or is_guide_row(r):
            continue
        out.append(r)
    return out


def _status_items(rows, today=None):
    """상태창 표 행 → (감시 항목, 대표님 확인 대기)."""
    items, owners = [], []
    for r in rows or []:
        cells = r.get("cells") or []
        key = str(cells[0] if len(cells) > 0 else "").strip()
        if not key.startswith("TASK-"):
            continue
        title = str(cells[1] if len(cells) > 1 else "").strip()
        status = str(cells[2] if len(cells) > 2 else "").strip()
        deadline_text = str(cells[3] if len(cells) > 3 else "").strip()
        result_text = str(cells[5] if len(cells) > 5 else "").strip()
        cls = _classify_status(status, title)
        if cls == "skip":
            continue
        dl, dl_state = parse_deadline(deadline_text, today)
        item = {"key": key, "kind": "task", "title": title[:150], "status": status[:60],
                "state": "waiting" if cls == "waiting" else "in_progress",
                "hash": _hash_cells(cells), "deadline": _iso(dl) if dl else "", "deadline_state": dl_state,
                "last_edited_time": str(r.get("last_edited_time") or ""), "result": result_text[:400]}
        if cls == "owner":
            item["owner_reason"] = OWNER_PREFIX
            owners.append(item)
        else:
            items.append(item)
    return items, owners


def _blog_items(rows):
    """블로그 원자료함 행 → (감시 항목, 대표님 확인 대기)."""
    items, owners = [], []
    for r in rows or []:
        pid = str(r.get("page_id") or "").strip()
        if not pid:
            continue
        status = str(r.get("status") or "").strip()
        title = str(r.get("title") or "").strip()
        key = "blog:" + pid.replace("-", "")[:8]
        fields = [title, status, str(r.get("kind") or ""), str(r.get("channel") or ""),
                  str(r.get("date") or ""), str(r.get("points") or ""), str(r.get("memo") or "")]
        if status == BLOG_OWNER_STATUS:
            owners.append({"key": key, "kind": "blog", "title": title[:150], "status": status[:60],
                           "state": "owner", "hash": _hash_cells(fields), "deadline": "", "deadline_state": "none",
                           "last_edited_time": "", "result": "", "owner_reason": "대표님 대기 (원자료)"})
            continue
        if status in BLOG_WATCH_STATUSES:
            items.append({"key": key, "kind": "blog", "title": title[:150], "status": status[:60],
                          "state": "in_progress", "hash": _hash_cells(fields), "deadline": "",
                          "deadline_state": "none", "last_edited_time": "", "result": ""})
    return items, owners


# ---------------------------------------------------------------- 기록(메신저·tasks · 상태)
def _load_state(db) -> dict:
    rows = db.q("select value from public.lab_settings where key = " + lit(STATE_KEY) + " limit 1")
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


def _save_state(db, state: dict) -> None:
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(STATE_KEY) + ", " + lit(json.dumps(state, ensure_ascii=False)) + "::jsonb, now(), 'midcheck_watch') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


def _default_alert(db, text: str) -> None:
    from mw_messages import insert_reply
    insert_reply(db, "ruda", text[:3500], None)


def _insert_task(db, title: str, description: str) -> str:
    """경고 시 루다 확인 행 1개(assignee 루다 · pending). 제목 앞 '[MIDCHECK_WATCH]' 는 감시 제외 표기(루프 금지)."""
    who = ", (select representative_user_id from app_private.settings where singleton))"
    sql = ("insert into public.tasks (title, description, status, assignee, created_by) values ("
           + lit(str(title)[:180]) + ", " + lit(str(description)[:8000]) + ", 'pending', '루다'" + who
           + " returning id::text as id")
    rows = db.q(sql)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


# ---------------------------------------------------------------- 경고 직전 1회 확인(결과 페이지 조회)
def _extract_notion_page_id(text: str) -> str:
    """결과 링크 칸 텍스트에서 노션 페이지 URL 을 찾아 32-hex 페이지 id 를 꺼낸다(슬러그가 붙어도 뒤 32-hex)."""
    s = str(text or "")
    m = _RE_NOTION_URL.search(s)
    cand = m.group(0) if m else s
    clean = cand.split("?")[0].split("#")[0].rstrip("/")
    for seg in reversed([x for x in clean.split("/") if x]):
        h = seg.replace("-", "")
        if len(h) >= 32 and re.fullmatch(r"[0-9a-fA-F]{32}", h[-32:]):
            h = h[-32:].lower()
            return h[:8] + "-" + h[8:12] + "-" + h[12:16] + "-" + h[16:20] + "-" + h[20:32]
    return ""


def _default_probe(it: dict, entry: dict, notion_call=None):
    """경고 직전 1회만 — 결과 페이지(노션)를 조회해 '이미 진행 중'이면 경고를 리마인드로 낮춘다.

    댓글 API(GET /v1/comments?block_id=…)는 워커 토큰 권한 403 restricted_resource(2026-12-28 실측)
    → 결과 페이지 조회로 대체: 결과 링크 칸의 노션 페이지 id 로 GET /pages/{id} → last_edited_time 이
    무진전 시작 시각(since)보다 나중이면 '진행 중'으로 본다.
    """
    if str(it.get("kind") or "") != "task":
        return {"result": "no_link", "progress": False}
    page_id = _extract_notion_page_id(str(it.get("result") or ""))
    if not page_id:
        return {"result": "no_link", "progress": False}
    try:
        if notion_call is None:
            from mw_moa_trigger import _notion_call as notion_call
        page = notion_call("GET", f"/pages/{page_id}") or {}
        edited = _parse_dt(page.get("last_edited_time"))
        since = _parse_dt(entry.get("since"))
        if edited is not None and since is not None and edited > since:
            return {"result": "page_edited", "progress": True, "page": page_id[:8],
                    "last_edited_time": str(page.get("last_edited_time") or "")}
        return {"result": "page_unchanged", "progress": False}
    except Exception as error:  # noqa: BLE001 — 확인 실패는 경고를 막지 않는다
        return {"result": "probe_error", "progress": False, "detail": str(error)[:120]}


def _display(key: str, kind: str, title: str) -> str:
    t = str(title or "")[:46]
    if kind == "blog":
        return f"블로그 원자료 · {t}"
    return f"{key} · {t}" if t else str(key)


def _label(it: dict) -> str:
    return _display(it["key"], it["kind"], it["title"])


# ---------------------------------------------------------------- 1사이클
def run_cycle(db, now, state: dict, status_rows_fn=None, blog_rows_fn=None,
              alert_fn=None, task_fn=None, probe_fn=None) -> dict:
    """성공한 체크 1회 — 상태창 표+블로그 원자료함을 읽고 판정·기록한다. 상태창 행 수정 0건."""
    now = _kst(now)
    today = now.date().isoformat()
    status_rows = (status_rows_fn or _default_status_rows)()
    blog_rows = (blog_rows_fn or _default_blog_rows)()
    items, owners = _status_items(status_rows, today)
    bitems, bowners = _blog_items(blog_rows)
    items += bitems
    owners += bowners

    rows_state = state.get("rows") if isinstance(state.get("rows"), dict) else {}
    new_rows: dict = {}
    for it in items:
        k = it["key"]
        prev = rows_state.get(k) if isinstance(rows_state.get(k), dict) else None
        if prev is None or prev.get("hash") != it["hash"]:
            # 새 건이거나 내용이 바뀜(진행 정상) → 스냅샷 갱신 · 무진전 시계 리셋 · 발송 표시 초기화
            new_rows[k] = {"hash": it["hash"], "state": it["state"], "status": it["status"], "title": it["title"],
                           "kind": it["kind"], "since": _iso(now), "reminded": False, "reminded_at": "",
                           "warned": False, "warned_at": "", "task_id": "", "deadline": it["deadline"],
                           "deadline_state": it["deadline_state"], "last_edited_time": it["last_edited_time"],
                           "probed": False, "probe": "", "probe_downgraded_at": "",
                           "change_edit_time": it["last_edited_time"] if prev is not None else ""}
        else:
            e = dict(prev)
            # 해시 무변화 — last_edited_time 만 바뀌어도 since 를 리셋하지 않는다(보조로만 기록)
            e.update({"state": it["state"], "status": it["status"], "title": it["title"],
                      "deadline": it["deadline"], "deadline_state": it["deadline_state"],
                      "last_edited_time": it["last_edited_time"]})
            new_rows[k] = e

    alerts_today = state.get("alerts_today") if isinstance(state.get("alerts_today"), list) else []
    if state.get("alerts_today_date") != today:
        alerts_today = []
    pending = state.get("pending_alerts") if isinstance(state.get("pending_alerts"), list) else []
    overflow = state.get("overflow_today") if isinstance(state.get("overflow_today"), list) else []
    if state.get("overflow_today_date") != today:
        overflow = []
    cap = max(1, _env_int("MIDCHECK_WATCH_DAILY_CAP", DEFAULT_DAILY_CAP))
    sends = []
    alert = alert_fn or _default_alert
    make_task = task_fn or _insert_task
    probe = probe_fn or _default_probe
    quiet = _quiet(now)

    # 07:00 이후 첫 체크 — 이전에 보류된 알림을 발생 시각과 함께 한 번에 보낸다
    if not quiet and pending:
        lines = [f"⏱️ 중간 체크 보류 알림 정리 — {len(pending)}건 (07:00 이전 발생 · 발생 시각 포함)"]
        for rec in pending:
            try:
                at_txt = _parse_dt(rec.get("at"))
                hhmm = at_txt.strftime("%H:%M") if at_txt else "?"
            except Exception:  # noqa: BLE001
                hhmm = "?"
            lines.append(f"· [{hhmm}] {rec.get('message') or ''}")
        try:
            alert(db, "\n".join(lines)[:3500])
            sends.append({"kind": "pending_flush", "count": len(pending), "at": _iso(now)})
            alerts_today.extend(pending)
            pending = []
        except Exception as error:  # noqa: BLE001 — 전송 실패면 다음 체크에 다시
            log("WARN", f"[공통 중간 체크] 보류 알림 전송 실패: {str(error)[:140]}")

    sent_keys = []

    def _emit(level: str, it: dict, e: dict, message: str) -> str:
        """level 'remind' | 'warn' — 반환 'sent' | 'pending'(07:00 이전 보류) | 'overflow'(하루 상한 → 09:00 브리핑 합침) | 'failed'.
        2026-12-28 v1.2 보완: 경고의 기록(public.tasks 확인 행)은 '알림'과 분리해 07:00 이전·상한 초과라도 판정 즉시 남긴다
        (07:00 이전에는 알림만 보류하고 판정·기록은 그대로 — v1.2 5-4)."""
        rec = {"type": level, "key": it["key"], "kind": it["kind"], "at": _iso(now), "message": message}
        if quiet:
            pending.append(rec)
            out = "pending"
        elif len(alerts_today) >= cap:
            overflow.append(rec)
            out = "overflow"
        else:
            try:
                alert(db, message)
            except Exception as error:  # noqa: BLE001 — 전송 실패는 다음 체크에 다시 시도(표시는 아직 안 찍음)
                log("WARN", f"[공통 중간 체크] 알림 저장 실패 {it['key']}: {str(error)[:140]}")
                return "failed"
            alerts_today.append(rec)
            out = "sent"
        if level == "warn":
            try:
                e["task_id"] = make_task(db, f"{TASK_TITLE_PREFIX} {it['key']} — {it['title'][:70]}",
                                         message + "\n\n[MIDCHECK_WATCH] "
                                         + json.dumps({"key": it["key"], "kind": it["kind"], "at": rec["at"],
                                                       "state": e.get("state"), "status": e.get("status"),
                                                       "deadline": e.get("deadline"), "since": e.get("since")},
                                                      ensure_ascii=False))
            except Exception as error:  # noqa: BLE001 — 확인 행 저장 실패가 경고를 되돌리지 않는다
                log("WARN", f"[공통 중간 체크] 확인 행 저장 실패 {it['key']}: {str(error)[:140]}")
        return out

    for it in items:
        k = it["key"]
        e = new_rows[k]
        since = _parse_dt(e.get("since"))
        elapsed = (now - since).total_seconds() / 60 if since else 0.0
        deadline = _parse_dt(e.get("deadline"))
        dls = str(e.get("deadline_state") or "none")
        want_remind, want_warn, why = False, False, ""
        if e.get("state") == "waiting":
            if not e.get("reminded") and elapsed >= WAIT_REMIND_MIN:
                want_remind = True
            if not e.get("warned") and (elapsed >= WAIT_WARN_MIN or (deadline is not None and now >= deadline)):
                want_warn = True
                why = (f"마감 초과 · {int(elapsed)}분째 대기" if (deadline is not None and now >= deadline)
                       else f"{int(elapsed)}분째 무응답")
        else:  # in_progress
            if dls in ("ok", "plus", "date") and deadline is not None:
                remind_at = max(deadline - timedelta(minutes=WARN_BEFORE_MIN),
                                since + timedelta(minutes=PROG_REMIND_MIN)) if since else None
                if (not e.get("reminded") and remind_at is not None and now >= remind_at and now < deadline
                        and remind_at < deadline):
                    want_remind = True
                if not e.get("warned") and now >= deadline:
                    want_warn = True
                    why = f"마감 초과 · {int(elapsed)}분째 무변화"
            elif dls == "none":     # 진행 중 · 마감 없음
                if not e.get("reminded") and elapsed >= PROG_REMIND_MIN:
                    want_remind = True
                if not e.get("warned") and elapsed >= PROG_WARN_MIN:
                    want_warn = True
                    why = f"{int(elapsed)}분째 무변화"
            else:                   # 진행 중 · 마감 파싱 불가 — 리마인드만(경고 제외)
                if not e.get("reminded") and elapsed >= PROG_REMIND_MIN:
                    want_remind = True

        if want_warn and not e.get("probed"):
            # 경고 직전 1회만 결과 페이지 확인 — 이미 진행 중이면 경고를 리마인드로 낮춘다(시계 리셋)
            try:
                pr = probe(it, e) or {}
            except Exception as error:  # noqa: BLE001
                pr = {"result": "probe_error", "progress": False, "detail": str(error)[:120]}
            e["probed"] = True
            e["probe"] = str(pr.get("result") or "")[:40]
            if pr.get("progress"):
                e["since"] = _iso(now)
                e["probe_downgraded_at"] = _iso(now)
                e["probed"] = False
                e["reminded"] = False
                want_warn = False
                want_remind = True
                elapsed = 0.0
                log("INFO", f"[공통 중간 체크] 경고→리마인드 강등 {k} — 결과 페이지에 새 변화({e.get('probe')})")

        if want_warn:
            msg = (f"⚠️ 확인 필요 — {_label(it)} — {why or (str(int(elapsed)) + '분째 변화 없음')}"
                   f" (상태: {e.get('status')})")
            out = _emit("warn", it, e, msg)
            if out != "failed":
                e["warned"] = True
                e["warned_at"] = _iso(now)
                e["reminded"] = True      # 같은 회차에 리마인드가 함께 걸려도 경고 1줄로 대체(건당 1회)
                e["reminded_at"] = e.get("reminded_at") or _iso(now)
                if out == "sent":
                    sent_keys.append(k)
                elif out == "overflow":
                    e["overflow"] = True
        elif want_remind:
            msg = f"⏱️ 중간 체크 — {_label(it)} — {int(elapsed)}분째 변화 없음 (상태: {e.get('status')})"
            out = _emit("remind", it, e, msg)
            if out != "failed":
                e["reminded"] = True
                e["reminded_at"] = _iso(now)
                if out == "sent":
                    sent_keys.append(k)
                elif out == "overflow":
                    e["overflow"] = True

    owner_waiting = [{"key": o["key"], "kind": o["kind"], "title": o["title"], "status": o.get("status"),
                      "owner_reason": o.get("owner_reason") or OWNER_PREFIX} for o in owners]

    state["rows"] = new_rows
    state["alerts_today"] = alerts_today[-KEEP_ALERTS:]
    state["alerts_today_date"] = today
    state["pending_alerts"] = pending[-KEEP_ALERTS:]
    state["overflow_today"] = overflow[-KEEP_ALERTS:]
    state["overflow_today_date"] = today
    state["owner_waiting"] = owner_waiting
    state["last_ok_at"] = _iso(now)
    state["last_check_at"] = _iso(now)
    state["fail_count"] = 0
    state["updated_at"] = _iso(now)
    hist = state.get("history") if isinstance(state.get("history"), list) else []
    hist.append({"at": _iso(now), "items": len(items), "owners": len(owners), "sent": len(sent_keys),
                 "pending": len(pending), "overflow": len(overflow), "alerts_today": len(alerts_today)})
    state["history"] = hist[-KEEP_HISTORY:]
    return {"at": _iso(now), "items": len(items), "owners": len(owners), "sent": sent_keys,
            "alerted": [a.get("key") for a in alerts_today if str(a.get("at")) == _iso(now)],
            "pending": len(pending), "overflow": len(overflow), "alerts_today": len(alerts_today)}


def _report_watch_failure(db, now: datetime, state: dict, error, alert_fn=None, task_fn=None) -> None:
    """연속 체크 실패 3회 이상 — 감시 자체 장애 1건(루다 확인 목록). 07:00 이전엔 알림만 보류."""
    now = _kst(now)
    if int(state.get("fail_count") or 0) < WATCH_FAIL_LIMIT:
        return
    if state.get("watch_failure_reported_at"):
        return
    alert = alert_fn or _default_alert
    make_task = task_fn or _insert_task
    msg = (f"⚠️ 확인 필요 — 공통 중간 체크(Watchdog) 장애 — {int(state.get('fail_count') or 0)}회 연속 체크 실패"
           f" · 마지막 오류: {str(error)[:120]}")
    pending = state.get("pending_alerts") if isinstance(state.get("pending_alerts"), list) else []
    if _quiet(now):
        pending.append({"type": "watch_failure", "key": "WATCH", "kind": "watch", "at": _iso(now), "message": msg})
        state["pending_alerts"] = pending[-KEEP_ALERTS:]
    else:
        try:
            alert(db, msg)
        except Exception as e2:  # noqa: BLE001
            log("WARN", f"[공통 중간 체크] 장애 알림 저장 실패: {str(e2)[:120]}")
            return
        try:
            make_task(db, f"{TASK_TITLE_PREFIX} 감시 장애 — {int(state.get('fail_count') or 0)}회 연속 체크 실패",
                      msg + "\n\n[MIDCHECK_WATCH] " + json.dumps({"at": _iso(now), "fail_count": state.get("fail_count"),
                                                                 "error": str(error)[:200]}, ensure_ascii=False))
        except Exception as e3:  # noqa: BLE001
            log("WARN", f"[공통 중간 체크] 장애 확인 행 저장 실패: {str(e3)[:120]}")
    state["watch_failure_reported_at"] = _iso(now)


def tick(db, now=None, status_rows_fn=None, blog_rows_fn=None, alert_fn=None,
         task_fn=None, probe_fn=None) -> dict:
    """mw_routines.tick 이 매 tick 호출 — 10분 간격 게이트 뒤 run_cycle 1회."""
    if not _on():
        return {"skipped": "disabled"}
    now = _kst(now)
    try:
        state = _load_state(db)
    except Exception as error:  # noqa: BLE001 — 상태 조회 실패는 다음 tick 에 다시 본다
        log("WARN", f"[공통 중간 체크] 상태 조회 실패: {str(error)[:140]}")
        return {"error": "state"}
    interval = max(1, _env_int("MIDCHECK_WATCH_INTERVAL_MIN", DEFAULT_INTERVAL_MIN))
    last_attempt = _parse_dt(state.get("last_attempt_at"))
    if last_attempt is not None and (now - last_attempt).total_seconds() < interval * 60:
        return {"skipped": "interval"}
    state["last_attempt_at"] = _iso(now)
    try:
        res = run_cycle(db, now, state, status_rows_fn=status_rows_fn, blog_rows_fn=blog_rows_fn,
                        alert_fn=alert_fn, task_fn=task_fn, probe_fn=probe_fn)
    except Exception as error:  # noqa: BLE001 — 체크 실패: 분·횟수에서 빼고 시계 정지(스냅샷 유지)
        state["fail_count"] = int(state.get("fail_count") or 0) + 1
        state["last_error"] = f"{type(error).__name__}: {str(error)[:200]}"
        state["last_fail_at"] = _iso(now)
        try:
            _report_watch_failure(db, now, state, error, alert_fn=alert_fn, task_fn=task_fn)
        except Exception as error2:  # noqa: BLE001
            log("WARN", f"[공통 중간 체크] 장애 보고 오류: {str(error2)[:140]}")
        try:
            _save_state(db, state)
        except Exception as error3:  # noqa: BLE001
            log("WARN", f"[공통 중간 체크] 실패 상태 저장 실패: {str(error3)[:140]}")
        log("WARN", f"[공통 중간 체크] 체크 실패 {state['fail_count']}회째 — 시계 정지: {state['last_error']}")
        return {"error": "cycle", "fail_count": state["fail_count"]}
    if state.get("watch_failure_reported_at"):
        state["watch_failure_recovered_at"] = _iso(now)
    try:
        _save_state(db, state)
    except Exception as error:  # noqa: BLE001 — 저장 실패가 이번 판정을 되돌리지 않는다(다음 체크에 다시)
        log("WARN", f"[공통 중간 체크] 상태 저장 실패: {str(error)[:140]}")
    # 2027-01-01 R-13 — shop_guard 자동 감지·복구 고리(10분 간격 · 스위치 shop.guard · 배포 직후 24h shadow 는 기록만)
    try:
        from mw_shop_guard import tick as shop_guard_tick
        sg = shop_guard_tick(db, now)
        if isinstance(sg, dict):
            res["shop_guard"] = sg.get("mode") or sg.get("skipped") or ""
    except Exception as error:  # noqa: BLE001 — 가드 실패가 중간 체크를 막지 않는다
        log("WARN", f"[공통 중간 체크] shop_guard 실패: {type(error).__name__}: {str(error)[:120]}")
    if res.get("sent") or res.get("pending") or res.get("overflow"):
        log("INFO", f"[공통 중간 체크] {res.get('items')}건 감시 · 발송 {res.get('sent')} · 보류 {res.get('pending')} "
                    f"· 합침 {res.get('overflow')} · 오늘 {res.get('alerts_today')}건 · 대표님 확인 대기 {res.get('owners')}건")
    return res
