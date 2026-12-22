# -*- coding: utf-8 -*-
"""mw_moa_trigger.py — 모아 트리거(노션 TASK 등록 · moa-queue 푸시/원복 · 완료 회수).
구조: env/HTTP 헬퍼 → Notion 표/페이지 → GitHub moa-queue → SQL 감지 → process_once → 루프/CLI.
표준 라이브러리 + mw_core 만 사용한다(mw_routines import 금지).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import DB, KST, STATE_DIR, lit, load_env, log, proc_flags

NOTION_VERSION = "2022-06-28"
DEFAULT_TABLE_ID = "432670c1-3c75-8127-88d0-e6efa9473198"
DEFAULT_REPO = "FishBoy917/lab-studio-messenger"
DEFAULT_BRANCH = "main"
STATE_NAME = "moa_trigger_state.json"
UA = "lab-studio-moa-trigger/1.0"
_LOCK = threading.RLock()
_LOOP = {"thread": None}

_EMG_SQL = (
    "select slot_key,title,start_min,end_min,once_date::text as once_date,"
    "coalesce(detail,'{}'::jsonb) as detail from public.schedule_plan "
    "where enabled and coalesce(detail->>'emergency','false')='true' and "
    "(once_date=(now() at time zone 'Asia/Seoul')::date or detail->>'date'=to_char(now() at time zone 'Asia/Seoul','YYYY-MM-DD')) "
    "order by start_min nulls last"
)
_SRC_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and description like '%[SOURCING_TASK]%' and created_at>now()-interval '15 minutes' "
    "order by created_at limit 20"
)
_REVIEW_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and (description like '%[MUSE_REVIEW]%' or description like '%[MOA_REVIEW]%') "
    "and created_at>now()-interval '15 minutes' "
    "order by created_at limit 20"
)


class HttpError(Exception):
    def __init__(self, status, message="", retry_after=None):
        super().__init__(message or f"HTTP {status}")
        self.status = int(status or 0)
        self.retry_after = retry_after


def _env(name, default=""):
    return str(os.environ.get(name, default) or default).strip()


def _env_int(name, default):
    try:
        return int(float(_env(name, str(default)) or default))
    except (TypeError, ValueError):
        return int(default)


def _notion_token():
    return _env("NOTION_TOKEN")


def _table_id():
    return _env("NOTION_MOA_TABLE_ID", DEFAULT_TABLE_ID)


def next_backoff(prev, retry_after=None):
    prev = int(prev or 0)
    base = 30 if prev <= 0 else min(300, max(prev * 2, 30))
    if retry_after:
        try:
            ra = max(1, int(float(retry_after)))
        except (TypeError, ValueError):
            ra = 0
        if ra:
            return max(base, ra)
    return base


def _http_json(url, method="GET", body=None, headers=None, timeout=30):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as err:
        retry_after = None
        try:
            retry_after = err.headers.get("Retry-After")
        except Exception:  # noqa: BLE001
            pass
        try:
            msg = err.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            msg = str(err)
        raise HttpError(err.code, msg, retry_after) from None
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", "replace") or "{}")


# ---------------------------------------------------------------- Notion
def _notion_call(method, path, body=None):
    token = _notion_token()
    if not token:
        raise RuntimeError("NOTION_TOKEN 없음")
    headers = {
        "Authorization": "Bearer " + token,
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
        "User-Agent": UA,
    }
    return _http_json("https://api.notion.com/v1" + path, method, body, headers, 30)


def _rich_plain(rich):
    out = []
    for item in rich or []:
        if not isinstance(item, dict):
            continue
        text = item.get("plain_text")
        if text is None:
            text = (item.get("text") or {}).get("content") or ""
        out.append(str(text))
    return "".join(out)


def _cell_rich(value):
    if isinstance(value, list):
        return value
    text = "" if value is None else str(value)
    if not text:
        return []
    return [{"type": "text", "text": {"content": text[i:i + 2000]}} for i in range(0, len(text), 2000)]


def _pad_cells(cells):
    data = list(cells or [])
    while len(data) < 6:
        data.append("")
    return data[:6]


def _cells_payload(cells):
    return [_cell_rich(c) for c in _pad_cells(cells)]


def _row_id(row):
    if isinstance(row, dict):
        return str(row.get("id") or row.get("block_id") or "")
    return ""


def _row_cells_list(row):
    if isinstance(row, dict):
        cells = row.get("cells")
        if isinstance(cells, list):
            return cells
        return []
    if isinstance(row, (list, tuple)):
        return list(row)
    return []


def _row_str_cell(cell):
    if isinstance(cell, str):
        return cell
    if isinstance(cell, list):
        return _rich_plain(cell)
    if isinstance(cell, dict):
        rich = cell.get("rich_text")
        if isinstance(rich, list):
            return _rich_plain(rich)
        for key in ("plain_text", "text", "content"):
            if cell.get(key) is not None:
                return str(cell.get(key))
    return "" if cell is None else str(cell)


def _row_texts(row):
    return [_row_str_cell(c) for c in _row_cells_list(row)]


def notion_list_rows():
    rows = []
    cursor = None
    while True:
        path = f"/blocks/{_table_id()}/children?page_size=100"
        if cursor:
            path += "&start_cursor=" + urllib.parse.quote(str(cursor))
        data = _notion_call("GET", path)
        for block in (data or {}).get("results") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "table_row" and "table_row" not in block:
                continue
            payload = block.get("table_row") or {}
            cells = [_rich_plain(c) for c in (payload.get("cells") or [])]
            rows.append({"id": str(block.get("id") or ""), "cells": _pad_cells(cells)})
        if not (data or {}).get("has_more"):
            break
        cursor = (data or {}).get("next_cursor")
        if not cursor:
            break
    return rows


def notion_append_row(cells):
    payload = {"children": [{"type": "table_row", "table_row": {"cells": _cells_payload(cells)}}]}
    data = _notion_call("PATCH", f"/blocks/{_table_id()}/children", payload)
    results = (data or {}).get("results") or []
    if not results:
        raise RuntimeError("Notion 행 추가 결과 없음")
    return str(results[0].get("id") or "")


def notion_update_row(row_id, cells):
    payload = {"table_row": {"cells": _cells_payload(cells)}}
    return _notion_call("PATCH", f"/blocks/{row_id}", payload)


def find_row_by_key(rows, key):
    needle = str(key or "").strip()
    if not needle:
        return None
    marker = needle if needle.startswith("moa-trigger:") else "moa-trigger:" + needle
    for row in rows or []:
        if any(marker in text for text in _row_texts(row)):
            return row
    return None


def allocate_task_no(rows, reserved=None):
    nums = []
    for row in rows or []:
        texts = _row_texts(row)
        if not texts:
            continue
        match = re.search(r"^TASK-(\d+)$", texts[0].strip())
        if match:
            nums.append(int(match.group(1)))
    if reserved is None:
        reserved = []
    elif isinstance(reserved, (int, str)):
        reserved = [reserved]
    for item in reserved or []:
        if isinstance(item, int):
            nums.append(item)
            continue
        text = str(item or "").strip()
        match = re.search(r"TASK-(\d+)$", text) or re.fullmatch(r"(\d+)", text)
        if match:
            nums.append(int(match.group(1)))
    return (max(nums) if nums else 0) + 1


_PAGE_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32})"
)


def page_id_from_url(url):
    matches = _PAGE_RE.findall(str(url or ""))
    if not matches:
        return ""
    raw = re.sub(r"[^0-9a-fA-F]", "", matches[-1]).lower()
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:32]}"


def notion_page_summary(url, limit=1000):
    page_id = page_id_from_url(url)
    if not page_id:
        return ""
    try:
        limit = max(1, int(limit or 1000))
    except (TypeError, ValueError):
        limit = 1000
    chunks = []
    total = 0
    cursor = None
    while total < limit:
        path = f"/blocks/{page_id}/children?page_size=100"
        if cursor:
            path += "&start_cursor=" + urllib.parse.quote(str(cursor))
        data = _notion_call("GET", path)
        for block in (data or {}).get("results") or []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type") or ""
            payload = block.get(kind) if kind else {}
            if not isinstance(payload, dict):
                payload = {}
            text = _rich_plain(payload.get("rich_text") or payload.get("title") or [])
            if not text and kind == "table_row":
                for cell in payload.get("cells") or []:
                    text += _rich_plain(cell) + " "
            text = text.strip()
            if text:
                chunks.append(text)
                total += len(text) + 1
                if total >= limit:
                    break
        if total >= limit or not (data or {}).get("has_more"):
            break
        cursor = (data or {}).get("next_cursor")
        if not cursor:
            break
    return "\n".join(chunks)[:limit]


# ---------------------------------------------------------------- GitHub moa-queue
def _gh_repo():
    return _env("GITHUB_SIGNAL_REPO", DEFAULT_REPO)


def _gh_branch():
    return _env("GITHUB_SIGNAL_BRANCH", DEFAULT_BRANCH)


def _gh_url():
    repo = _gh_repo()
    branch = urllib.parse.quote(_gh_branch())
    return f"https://api.github.com/repos/{repo}/contents/moa-queue.txt?ref={branch}"


def _gh_headers():
    headers = {"Accept": "application/vnd.github+json", "User-Agent": UA}
    token = (_env("GITHUB_TOKEN") or _env("GH_TOKEN")).strip()
    if not token:
        try:
            proc = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                                  timeout=15, **proc_flags())
            if proc.returncode == 0:
                token = (proc.stdout or "").strip()
        except Exception:  # noqa: BLE001
            token = ""
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def _github_get_meta():
    try:
        data = _http_json(_gh_url(), "GET", None, _gh_headers(), 20)
    except HttpError as err:
        if err.status == 404:
            return "", ""
        raise
    raw = str((data or {}).get("content") or "")
    try:
        text = base64.b64decode(raw).decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001
        text = ""
    return text, str((data or {}).get("sha") or "")


def github_get_queue():
    return _github_get_meta()[0]


def _github_put_raw(value, sha):
    body = {
        "message": f"moa queue -> {value}",
        "content": base64.b64encode((value + "\n").encode("utf-8")).decode("ascii"),
        "branch": _gh_branch(),
    }
    if sha:
        body["sha"] = sha
    return _http_json(_gh_url(), "PUT", body, _gh_headers(), 20)


def github_put_queue(value):
    value = "1" if str(value).strip() == "1" else "0"
    current, sha = _github_get_meta()
    if current == value:
        return False
    try:
        _github_put_raw(value, sha)
    except HttpError as err:
        if err.status != 409:
            raise
        current, sha = _github_get_meta()
        if current == value:
            return False
        _github_put_raw(value, sha)
    return True


# ---------------------------------------------------------------- SQL 감지
def _q_rows(db, sql):
    data = db.q(sql)
    if (isinstance(data, list) and data and isinstance(data[0], dict)
            and "rows" in data[0] and set(data[0].keys()) <= {"rows"}):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return data if isinstance(data, list) else []


def fetch_emergency_slots(db):
    return _q_rows(db, _EMG_SQL)


def fetch_sourcing_tasks(db):
    return _q_rows(db, _SRC_SQL)


def fetch_review_tasks(db):
    return _q_rows(db, _REVIEW_SQL)


# ---------------------------------------------------------------- 상태 파일
def _state_path():
    return Path(STATE_DIR) / STATE_NAME


def _load_state():
    path = _state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def _trim_seen(state):
    seen = state.get("seen")
    if isinstance(seen, dict) and len(seen) > 200:
        state["seen"] = dict(list(seen.items())[-200:])


def _save_state(state):
    _trim_seen(state)
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as err:
        log("WARN", f"moa_trigger 상태 저장 실패: {str(err)[:120]}")


def _iso(dt):
    return dt.astimezone(KST).isoformat(timespec="seconds")


def _parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _now_kst(now=None):
    if now is None:
        return datetime.now(KST)
    if isinstance(now, str):
        parsed = _parse_dt(now)
        return parsed or datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _detail_dict(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


def _slot_start(now, start_min):
    try:
        minutes = int(start_min)
    except (TypeError, ValueError):
        return None
    base = datetime(now.year, now.month, now.day, tzinfo=KST)
    return base + timedelta(minutes=minutes)


def _on_sourcing():
    return _env("MOA_TRIGGER_ON_SOURCING", "1").lower() not in ("0", "false", "no", "off")


def _on_review():
    return _env("MOA_TRIGGER_ON_REVIEW", "1").lower() not in ("0", "false", "no", "off")


def _emg_payload(row, now, grace):
    slot_key = str(row.get("slot_key") or "").strip()
    if not slot_key:
        return None
    slot_start = _slot_start(now, row.get("start_min"))
    if slot_start is None:
        return None
    if now > slot_start + timedelta(minutes=grace):
        return None
    detail = _detail_dict(row.get("detail"))
    if detail.get("sourced_at") or detail.get("moa_trigger"):
        return None
    key = "emg:" + slot_key
    channel = str(detail.get("channel") or "").strip()
    channel_name = str(detail.get("channel_name") or channel or "").strip()
    topic = str(detail.get("topic") or row.get("title") or "").strip()
    link = str(detail.get("link") or "").strip() or "(없음)"
    memo = str(detail.get("memo") or "").strip() or "(없음)"
    stamp = slot_start.strftime("%Y-%m-%d %H:%M")
    title = f"[긴급 편성] {channel_name} — {topic} ({slot_start.strftime('%m-%d %H:%M')})"[:120]
    instruction = (
        "[자동 트리거 — 추가 편성] 집 서버 워커가 등록한 지시입니다.\n"
        f"채널: {channel_name} ({channel})\n"
        f"주제: {topic}\n"
        f"참고 링크: {link}\n"
        f"메모: {memo}\n"
        f"슬롯 시각: {stamp} KST (slot_key: {slot_key})\n\n"
        "요청: 이 주제로 영상을 만들기 전에 확인할 근거를 조사해 주세요. 1) 최근 사건·뉴스 사실(날짜·수치·기관명) "
        "2) 시청자에게 미치는 영향 3) 현장 사례·통계(출처 확인된 것만) 4) 영상에서 다룰 핵심 포인트 3개. "
        "마지막 줄에 '출처: URL…'. '📥 모아 자료 수집함' 아래에 결과 페이지를 만들고, 이 행의 결과 링크를 채운 뒤 "
        "상태를 '완료'로 바꿔 주세요. (추측·과장 금지, 12줄 이내)\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)"
    )
    return {"kind": "emg", "key": key, "slot_key": slot_key, "title": title, "deadline": stamp,
            "instruction": instruction, "slot_start": slot_start,
            "source_title": str(row.get("title") or topic)}


def _src_payload(row, now):
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    key = "task:" + task_id
    origin = str(row.get("title") or "").strip()
    desc = str(row.get("description") or "")
    title = f"[소싱 보완] {origin[:80]}"
    instruction = (
        f"{origin}\n{desc[:1500]}\n"
        "결과 페이지를 만들고 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요.\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)"
    )
    return {"kind": "sourcing", "key": key, "slot_key": "", "title": title, "deadline": "즉시",
            "instruction": instruction, "slot_start": None, "source_title": origin}


def _review_payload(row, now):
    """[MUSE_REVIEW]/[MOA_REVIEW] 모아 태스크 → 뮤즈 개발 검토(스펙 합의·교차검수·기술 제안)."""
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    key = "review:" + task_id
    origin = str(row.get("title") or "").strip()
    desc = str(row.get("description") or "")
    title = f"[뮤즈 개발 검토] {origin[:80]}"
    instruction = (
        "[자동 트리거 — 뮤즈 개발 검토] 집 서버 워커가 등록한 지시입니다.\n"
        f"원 태스크: {origin}\n{desc[:1500]}\n\n"
        "요청: 위 내용(개발 스펙 합의·완료 교차검수·기술 제안)을 기술적인 관점에서 검토해 주세요. "
        "판정(통과/수정 필요)과 근거, 빠진 부분·부작용·보완안을 적어 주세요.\n"
        "'📥 모아 자료 수집함' 아래에 결과 페이지를 만들고, 이 행의 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요.\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)"
    )
    return {"kind": "review", "key": key, "slot_key": "", "title": title, "deadline": "즉시",
            "instruction": instruction, "slot_start": None, "source_title": origin, "task_id": task_id}


def _task_no(rows, reserved):
    number = allocate_task_no(rows, reserved)
    return number, f"TASK-{number:03d}"


def _duplicate_task_no(rows, task_no):
    count = 0
    for row in rows or []:
        texts = _row_texts(row)
        if texts and texts[0].strip() == task_no:
            count += 1
    return count > 1


def _insert_reply(db, agent_key, body, task_id=None, gem=""):
    if gem:
        body = f"{gem} {body}"
    sql = (
        "insert into public.messages (task_id, sender_type, sender_id, body) values ("
        + (lit(task_id) + "::uuid" if task_id else "null") + ", 'agent', "
        "(select id from public.agents where agent_key = " + lit(agent_key) + "), "
        + lit(body) + ") returning id::text as id"
    )
    rows = db.q(sql)
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    return ""


insert_reply = _insert_reply


def _extract_url(text):
    match = re.search(r"https?://[^\s<>\"']+", str(text or ""))
    if not match:
        return ""
    return match.group(0).rstrip(").,];")


def _update_done_detail(db, entry, url, summary, now):
    slot_key = str(entry.get("slot_key") or "").strip()
    if not slot_key:
        return
    summary = str(summary or "")[:4000]
    patch = {"moa_result_url": url, "moa_result_summary": summary, "moa_result_at": _iso(now)}
    sql = (
        "update public.schedule_plan set detail = "
        "jsonb_set(coalesce(detail,'{}'::jsonb),'{moa_trigger,state}',"
        + lit(json.dumps("done")) + "::jsonb) || "
        + lit(json.dumps(patch, ensure_ascii=False)) + "::jsonb || "
        "(case when coalesce(detail->>'memo','')='' then jsonb_build_object('memo', "
        + lit(summary) + "::text) else '{}'::jsonb end), updated_at = now() "
        "where slot_key = " + lit(slot_key)
    )
    return db.q(sql)


def _update_timeout_detail(db, entry, now):
    slot_key = str(entry.get("slot_key") or "").strip()
    if not slot_key:
        return
    sql = (
        "update public.schedule_plan set detail = jsonb_set(coalesce(detail,'{}'::jsonb),"
        "'{moa_trigger,state}'," + lit(json.dumps("timeout")) + "::jsonb), updated_at = now() "
        "where slot_key = " + lit(slot_key)
    )
    return db.q(sql)


def _review_task_id(entry):
    task_id = str(entry.get("task_id") or "").strip()
    if task_id:
        return task_id
    key = str(entry.get("key") or "")
    if key.startswith("review:"):
        return key.split(":", 1)[1].strip()
    return ""


def _record_review_result(db, entry, url, summary, now):
    """뮤즈가 완료한 개발 검토 결과를 원 DB 태스크에 기록 — 상태 completed + task_events 결과 요약."""
    task_id = _review_task_id(entry)
    if not task_id:
        return None
    details = {
        "source": "moa_trigger", "mode": "muse_review",
        "notion_task_no": str(entry.get("task_no") or ""),
        "block_id": str(entry.get("block_id") or ""),
        "result_url": str(url or ""),
        "summary": str(summary or "")[:4000],
        "reviewed_at": _iso(now),
    }
    sql = (
        "with before as ("
        "select id, status from public.tasks where id = " + lit(task_id) + "::uuid "
        "and status in ('pending','in_progress')"
        "), upd as ("
        "update public.tasks set status = 'completed', updated_at = now() "
        "where id in (select id from before) returning id"
        "), ev as ("
        "insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, actor_id, details) "
        "select b.id, 'status_changed', b.status, 'completed', 'agent', "
        "(select id from public.agents where agent_key = 'moa'), "
        + lit(json.dumps(details, ensure_ascii=False)) + "::jsonb "
        "from before b join upd u on u.id = b.id returning task_id"
        ") select task_id::text as id from ev"
    )
    try:
        return db.q(sql)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뮤즈 검토 결과 기록 실패 {task_id[:8]}: {str(err)[:160]}")
        return None


def _is_timeout(entry, now, ttl):
    sent = _parse_dt(entry.get("sent_at"))
    if sent and now >= sent + timedelta(minutes=ttl):
        return True
    slot_start = _parse_dt(entry.get("slot_start"))
    if slot_start and now >= slot_start + timedelta(minutes=10):
        return True
    return False


def _register_new(db, candidate, now, dry, reserved, seen, result):
    key = candidate["key"]
    rows = notion_list_rows()
    existing = find_row_by_key(rows, key)
    reused = bool(existing)
    block_id = ""
    if existing:
        texts = _row_texts(existing)
        task_no = texts[0].strip() if texts else ""
        block_id = _row_id(existing)
        cells = list(texts)
        while len(cells) < 6:
            cells.append("")
        cells = cells[:6]
        if not task_no:
            _, task_no = _task_no(rows, reserved)
            cells[0] = task_no
            reserved.append(task_no)
            if not dry:
                notion_update_row(block_id, cells)
    else:
        _, task_no = _task_no(rows, reserved)
        cells = [task_no, candidate["title"], "대기", candidate["deadline"], candidate["instruction"], ""]
        if dry:
            result["new"].append(key)
            result["actions"].append({"type": "register_plan", "key": key, "task_no": task_no})
            reserved.append(task_no)
            return None
        block_id = notion_append_row(cells)
        rows2 = notion_list_rows()
        if _duplicate_task_no(rows2, task_no):
            _, new_no = _task_no(rows2, reserved + [task_no])
            task_no = new_no
            cells[0] = task_no
            notion_update_row(block_id, cells)
            result["actions"].append({"type": "patch_duplicate", "block_id": block_id, "task_no": task_no})
        reserved.append(task_no)
    if dry:
        result["new"].append(key)
        result["actions"].append({"type": "register_plan", "key": key, "task_no": task_no, "reused": reused})
        return None
    entry = {
        "kind": candidate["kind"], "key": key, "slot_key": candidate.get("slot_key") or "",
        "task_no": task_no, "block_id": block_id, "title": candidate["title"],
        "state": "sent", "sent_at": _iso(now), "notified": False,
    }
    if candidate.get("task_id"):
        entry["task_id"] = candidate["task_id"]
    if candidate.get("slot_start"):
        entry["slot_start"] = _iso(candidate["slot_start"])
    if reused:
        entry["reused"] = True
    seen[key] = entry
    if candidate["kind"] == "emg" and candidate.get("slot_key"):
        trigger = {"state": "sent", "task_no": task_no, "block_id": block_id, "key": key, "sent_at": _iso(now)}
        patch = {"moa_trigger": trigger}
        sql = (
            "update public.schedule_plan set detail = coalesce(detail,'{}'::jsonb) || "
            + lit(json.dumps(patch, ensure_ascii=False)) + "::jsonb, updated_at = now() "
            "where slot_key = " + lit(candidate["slot_key"])
        )
        db.q(sql)
    result["new"].append(key)
    result["sent"].append(key)
    result["actions"].append({"type": "register", "key": key, "task_no": task_no,
                              "block_id": block_id, "reused": reused})
    return entry


def process_once(db, now=None, dry=False):
    if not _notion_token():
        return {"disabled": True, "dry": bool(dry)}
    now = _now_kst(now)
    with _LOCK:
        state = _load_state()
        if not isinstance(state, dict):
            state = {}
        seen = state.get("seen")
        if not isinstance(seen, dict):
            seen = {}
        state["seen"] = seen
        grace = _env_int("MOA_TRIGGER_SLOT_GRACE_MIN", 15)
        ttl = _env_int("MOA_TRIGGER_TTL_MIN", 90)
        max_batch = max(1, _env_int("MOA_TRIGGER_MAX_BATCH", 5))

        candidates = []
        for row in fetch_emergency_slots(db) or []:
            item = _emg_payload(row, now, grace)
            if item:
                candidates.append(item)
        if _on_sourcing():
            for row in fetch_sourcing_tasks(db) or []:
                item = _src_payload(row, now)
                if item:
                    candidates.append(item)
        if _on_review():
            for row in fetch_review_tasks(db) or []:
                item = _review_payload(row, now)
                if item:
                    candidates.append(item)

        result = {
            "ok": True, "disabled": False, "dry": bool(dry), "baseline": False,
            "detected": [c["key"] for c in candidates], "new": [], "sent": [],
            "completed": [], "timeouts": [], "queue": None,
            "queue_owner": bool(state.get("queue_owner")), "actions": [],
        }

        if not state.get("baseline_done"):
            for item in candidates:
                seen[item["key"]] = {"state": "skipped"}
            state["baseline_done"] = True
            state["baseline_at"] = _iso(now)
            result["baseline"] = True
            result["skipped"] = len(candidates)
            result["actions"].append({"type": "baseline", "count": len(candidates)})
            _trim_seen(state)
            if not dry:
                _save_state(state)
            result["seen"] = len(seen)
            return result

        new_items = [c for c in candidates if c["key"] not in seen][:max_batch]
        reserved = []
        for item in new_items:
            try:
                _register_new(db, item, now, dry, reserved, seen, result)
            except Exception as err:  # noqa: BLE001
                log("WARN", f"모아 트리거 등록 실패 {item.get('key')}: {str(err)[:160]}")
                result["actions"].append({"type": "register_error", "key": item.get("key")})

        if not dry and result.get("new"):
            state["pending_push"] = True
        if not dry and (result.get("new") or state.get("pending_push")):
            try:
                last_push = float(state.get("last_push_at") or 0)
            except (TypeError, ValueError):
                last_push = 0.0
            now_ts = now.timestamp()
            if now_ts - last_push >= 60:
                try:
                    queue_now = github_get_queue()
                    result["queue"] = queue_now
                    if queue_now != "1":
                        github_put_queue("1")
                        state["queue_owner"] = True
                        state["last_push_at"] = now_ts
                        result["queue_owner"] = True
                        result["actions"].append({"type": "queue_push", "value": "1"})
                    state["pending_push"] = False
                except Exception as err:  # noqa: BLE001
                    log("WARN", f"moa-queue 푸시 실패: {str(err)[:160]}")
            else:
                result["actions"].append({"type": "queue_wait", "seconds": round(60 - (now_ts - last_push), 1)})

        open_items = [(k, v) for k, v in seen.items()
                      if isinstance(v, dict) and v.get("state") == "sent" and not v.get("notified")]
        if open_items:
            table_rows = None
            try:
                table_rows = notion_list_rows()
            except Exception as err:  # noqa: BLE001
                log("WARN", f"모아 트리거 노션 표 재조회 실패: {str(err)[:160]}")
            for key, entry in open_items:
                row = None
                if table_rows is not None:
                    block_id = str(entry.get("block_id") or "")
                    if block_id:
                        for candidate in table_rows:
                            if _row_id(candidate) == block_id:
                                row = candidate
                                break
                    if row is None:
                        row = find_row_by_key(table_rows, key)
                        if row and not block_id:
                            entry["block_id"] = _row_id(row)
                if row is not None:
                    texts = _row_texts(row)
                    status = texts[2].strip() if len(texts) > 2 else ""
                    link_text = texts[5].strip() if len(texts) > 5 else ""
                    url = _extract_url(link_text)
                    if status == "완료":
                        summary = ""
                        try:
                            summary = notion_page_summary(url)
                        except Exception as err:  # noqa: BLE001
                            log("WARN", f"모아 결과 페이지 요약 실패: {str(err)[:120]}")
                        result["completed"].append(key)
                        if dry:
                            result["actions"].append({"type": "complete_plan", "key": key, "url": url})
                        else:
                            if entry.get("slot_key"):
                                _update_done_detail(db, entry, url, summary, now)
                            if entry.get("kind") == "review":
                                _record_review_result(db, entry, url, summary, now)
                                body = (f"✅ [뮤즈 개발 검토 완료] {entry.get('task_no')} · {entry.get('title')} · "
                                        f"결과: {url or '(결과 링크 없음)'}")
                                if summary:
                                    body += "\n" + summary[:800]
                                insert_reply(db, "ruda", body, _review_task_id(entry) or None)
                            else:
                                insert_reply(db, "ruda",
                                             f"✅ [모아 완료] {entry.get('task_no')} · {entry.get('title')} · 결과: {url or '(결과 링크 없음)'}",
                                             None)
                            entry["state"] = "done"
                            entry["notified"] = True
                            entry["result_url"] = url
                            entry["result_summary"] = summary
                            entry["done_at"] = _iso(now)
                            result["actions"].append({"type": "complete", "key": key, "url": url,
                                                      "kind": entry.get("kind") or ""})
                        continue
                if _is_timeout(entry, now, ttl):
                    result["timeouts"].append(key)
                    if dry:
                        result["actions"].append({"type": "timeout_plan", "key": key})
                    else:
                        if entry.get("slot_key"):
                            _update_timeout_detail(db, entry, now)
                        is_review = entry.get("kind") == "review"
                        insert_reply(db, "ruda",
                                     f"⚠️ [{'뮤즈 개발 검토 지연' if is_review else '모아 지연'}] {entry.get('task_no')} · {entry.get('title')} — {ttl}분 안에 완료되지 않았습니다.",
                                     (_review_task_id(entry) or None) if is_review else None)
                        entry["state"] = "timeout"
                        entry["notified"] = True
                        entry["timeout_at"] = _iso(now)
                        result["actions"].append({"type": "timeout", "key": key})

        has_sent = any(isinstance(v, dict) and v.get("state") == "sent" for v in seen.values())
        if state.get("queue_owner") and not has_sent:
            if dry:
                result["actions"].append({"type": "queue_plan", "value": "0"})
            else:
                try:
                    github_put_queue("0")
                    state["queue_owner"] = False
                    result["actions"].append({"type": "queue_push", "value": "0"})
                except Exception as err:  # noqa: BLE001
                    log("WARN", f"moa-queue 원복 실패: {str(err)[:160]}")
        result["queue_owner"] = bool(state.get("queue_owner"))
        _trim_seen(state)
        if not dry:
            _save_state(state)
        result["seen"] = len(seen)
        return result


# ---------------------------------------------------------------- 루프 / CLI
def _paused():
    """2026-12-22: 자동 개발 모드에서도 뮤즈 트리거(모아 트리거)는 계속 돈다.

    개발 모드(mw_mode)는 루틴 제작·업로드·일상 자동 실행만 멈춘다 — [MUSE_REVIEW] 감지·
    노션 TASK 등록·moa-queue 푸시/회수는 두 모드 모두 유지해야 한다.
    완전히 멈추려면 MOA_TRIGGER_PAUSED=1 은 명시적으로 쓴다.
    """
    return _env("MOA_TRIGGER_PAUSED", "0").lower() in ("1", "true", "yes", "on")


def _loop(db):
    delay = 0
    while True:
        poll = max(5, _env_int("MOA_TRIGGER_POLL", 60))
        if _paused():
            time.sleep(poll)
            continue
        try:
            process_once(db)
            delay = 0
            time.sleep(poll)
        except Exception as err:  # noqa: BLE001
            delay = next_backoff(delay, getattr(err, "retry_after", None))
            log("WARN", f"모아 트리거 처리 실패 — {delay}초 뒤 재시도: {str(err)[:160]}")
            time.sleep(delay)


def start_loop(db):
    if not _notion_token():
        log("INFO", "모아 트리거 비활성(NOTION_TOKEN 없음)")
        return
    if _LOOP.get("thread") is not None:
        return
    thread = threading.Thread(target=_loop, args=(db,), name="moa_trigger_runner", daemon=True)
    _LOOP["thread"] = thread
    thread.start()


def _main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description="모아 트리거 단독 실행")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args(argv)
    if not args.once:
        print("usage: python worker/mw_moa_trigger.py --once [--dry]")
        return 0
    load_env()
    ref = _env("LAB_REF", "odqxvjmllpmpbqgrdeyv")
    db = DB(ref, _env("SUPABASE_PAT"))
    result = process_once(db, dry=args.dry)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
