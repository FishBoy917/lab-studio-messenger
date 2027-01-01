# -*- coding: utf-8 -*-
"""mw_moa_trigger.py — 모아 트리거(노션 TASK 등록 · moa-queue 푸시/원복 · 완료 회수).
구조: env/HTTP 헬퍼 → Notion 표/페이지 → GitHub moa-queue → SQL 감지 → process_once → 루프/CLI.
표준 라이브러리 + mw_core 만 사용한다(mw_routines import 금지).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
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

from mw_core import DB, KST, LOG_PATH, STATE_DIR, lit, load_env, log, proc_flags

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
# 2027-01-01 R-12 — [버그] 예전 `order by created_at limit 20` 은 '오래된 순 20건' 이라 24h 창 pending 이 20건을 넘으면
#   뒤에 쌓인 최신 긴급 재입고 요청이 잘렸다. 최신순(desc)으로 바꾸고 + 채널별(comma/commafinds) 최신 1건은
#   전역 20건에 밀려도 반드시 포함한다(window row_number). 같은 규칙을 fetch_restock_tasks 의 select_restock_rows 가 한 번 더 보장한다.
_RESTOCK_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at from ("
    " select t.id,t.title,t.description,t.status,t.created_at,"
    "   row_number() over (order by t.created_at desc) as rn_all,"
    "   row_number() over (partition by (case when t.title like '%직구%' or t.description like '%\"channel\": \"commafinds\"%' then 'commafinds'"
    "     when t.title like '%국내%' or t.title like '%쉼표의자리%' or t.description like '%\"channel\": \"comma\"%' then 'comma'"
    "     else 'other' end) order by t.created_at desc) as rn_ch"
    " from public.tasks t where t.assignee='모아' and t.status in ('pending','in_progress') "
    " and t.description like '%[CABINET_RESTOCK]%' and t.created_at>now()-interval '24 hours'"
    ") x where rn_all <= 20 or rn_ch = 1 order by created_at desc limit 24"
)
RESTOCK_LIST_LIMIT = 20
RESTOCK_CHANNELS = ("comma", "commafinds")

_EVICT_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and description like '%[MUSE_EVICT]%' and created_at>now()-interval '180 minutes' "
    "order by created_at limit 20"
)

# 2026-12-24 N5a — 뉴스 전용 인계([MUSE_NEWS]) 감지 창 120분(60분 TTL + 늦은 답 기록 여유). 15분 창이면 60분 시점에 timeout 을 못 본다.
_NEWS_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and description like '%[MUSE_NEWS]%' and created_at>now()-interval '120 minutes' "
    "order by created_at limit 20"
)


# 2026-12-22 대표님 확정 단일 기준 — 뮤즈는 '판매 가능성'만 평가하고 고정 카테고리·사입 불가 8분류·실측 완비는 집 서버가 1차 필터링한다.
_SOURCING_CRITERIA = (
    "[판정 기준 — 집 서버 1차 필터 완료]\n"
    "판정 기준: 고정 카테고리 제한 없음(트렌드·조회수 우선). "
    "사입 불가 8분류·실측 완비(이미지 4장↑·스펙 3↑·원가·배송·원산지)는 집 서버가 이미 1차 필터링했으므로 재검사하지 마세요.\n"
    "뮤즈는 실제 판매 가능 여부(실수요·트렌드·가격 경쟁력·과장/불만/가품 리스크·쇼츠 매력도)만 평가해 합격/불합격을 판정해 주세요."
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


def _rich_href(item):
    """Notion rich_text 항목의 링크 URL — href 우선, 없으면 text.link.url."""
    if not isinstance(item, dict):
        return ""
    href = item.get("href")
    if href:
        return str(href).strip()
    link = (item.get("text") or {}).get("link")
    if isinstance(link, dict):
        return str(link.get("url") or "").strip()
    return ""


def _rich_plain_linked(rich):
    """링크 텍스트에 URL(href)을 함께 남긴다 — '[결과 페이지](https://…)' 모양에서도 URL 을 꺼낼 수 있게."""
    out = []
    for item in rich or []:
        if not isinstance(item, dict):
            continue
        text = item.get("plain_text")
        if text is None:
            text = (item.get("text") or {}).get("content") or ""
        text = str(text)
        href = _rich_href(item)
        if href and href not in text:
            text = (text.rstrip() + " " + href) if text.strip() else href
        out.append(text)
    return "".join(out)


# 2026-12-28 GAP-2: Notion rich_text text.content 상한은 UTF-16 2,000 코드 유닛(이모지 1자 = 2유닛).
# 파이썬 len()(코드 포인트) 기준으로 2,000자씩 자르면 이모지가 홀수로 든 청크가 2,002유닛이 돼
# 400 validation_error 로 거절됐다(12-28 01:25 재입고 요청 🗄·📥 포함 청크). 여유 한도 1,900유닛으로
# UTF-16 안전 분할하고, 코드 포인트 단위로 돌기 때문에 서로게이트 쌍(이모지)을 절대 쪼개지 않는다.
_CELL_UTF16_LIMIT = 1900


def _utf16_len(text):
    """UTF-16 코드 유닛 수 — Notion 글자 수 제한 기준(이모지 1자 = 2유닛)."""
    return len(str(text).encode("utf-16-le")) // 2


def _cell_rich(value):
    if isinstance(value, list):
        return value
    text = "" if value is None else str(value)
    if not text:
        return []
    limit = _CELL_UTF16_LIMIT
    chunks, buf, used = [], [], 0
    for ch in text:
        width = 2 if ord(ch) > 0xFFFF else 1
        if buf and used + width > limit:
            chunks.append("".join(buf))
            buf, used = [], 0
        buf.append(ch)
        used += width
    if buf:
        chunks.append("".join(buf))
    return [{"type": "text", "text": {"content": chunk}} for chunk in chunks]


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
        return _rich_plain_linked(cell)
    if isinstance(cell, dict):
        rich = cell.get("rich_text")
        if isinstance(rich, list):
            return _rich_plain_linked(rich)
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
            cells = [_rich_plain_linked(c) for c in (payload.get("cells") or [])]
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


def fetch_page_markdown(url, max_blocks=2000):
    """노션 결과 페이지 전체 본문 — 페이지네이션 전체 블록을 이어 붙여 끝까지 읽는다(요약 상한으로 JSON 이 잘리지 않게)."""
    page_id = page_id_from_url(url)
    if not page_id:
        return ""
    chunks = []
    cursor = None
    for _ in range(int(max_blocks)):
        path = f"/blocks/{page_id}/children?page_size=100"
        if cursor:
            path += "&start_cursor=" + urllib.parse.quote(str(cursor))
        try:
            data = _notion_call("GET", path)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"노션 결과 페이지 읽기 실패: {str(err)[:120]}")
            break
        for block in (data or {}).get("results") or []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type") or ""
            payload = block.get(kind) if kind else {}
            if not isinstance(payload, dict):
                payload = {}
            text = _rich_plain(payload.get("rich_text") or payload.get("title") or []).strip()
            if not text and kind == "table_row":
                text = " | ".join(_rich_plain(cell) for cell in (payload.get("cells") or [])).strip()
            if kind == "code" and text:
                chunks.append("```" + str(payload.get("language") or "") + "\n" + text + "\n```")
            elif text:
                chunks.append(text)
            if block.get("has_children"):
                try:
                    cdata = _notion_call("GET", f"/blocks/{block.get('id')}/children?page_size=100")
                    for cb in (cdata or {}).get("results") or []:
                        ckind = (cb or {}).get("type") or ""
                        cpayload = cb.get(ckind) or {}
                        ctext = _rich_plain(cpayload.get("rich_text") or cpayload.get("title") or []).strip() if isinstance(cpayload, dict) else ""
                        if ctext:
                            chunks.append(ctext)
                except Exception:  # noqa: BLE001
                    pass
        if not (data or {}).get("has_more"):
            break
        cursor = (data or {}).get("next_cursor")
        if not cursor:
            break
    return "\n".join(chunks)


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


def restock_channel_of(row) -> str:
    """[CABINET_RESTOCK] 행의 채널 — 제목 우선('직구'/'국내'/'쉼표의자리') → 본문 JSON "channel" → 모르면 ''. """
    row = row if isinstance(row, dict) else {}
    title = str(row.get("title") or "")
    if "직구" in title:
        return "commafinds"
    if "국내" in title or "쉼표의자리" in title:
        return "comma"
    desc = str(row.get("description") or "")
    m = re.search(r'"channel"\s*:\s*"(comma|commafinds)"', desc)
    if m:
        return m.group(1)
    if "직구" in desc:
        return "commafinds"
    if "국내" in desc:
        return "comma"
    return ""


def select_restock_rows(rows, limit: int = RESTOCK_LIST_LIMIT, channels=RESTOCK_CHANNELS) -> list:
    """R-12 — 최신순 limit 20 + 채널별 최신 1건 보장(뮤즈 TASK-547 필수 ①).

    전역 20건에 밀려도 채널(comma/commafinds) 한 곳의 again 폭주가 다른 채널의 최신 긴급을 지우지 못한다.
    """
    ordered = sorted([r for r in (rows or []) if isinstance(r, dict)],
                     key=lambda r: str(r.get("created_at") or ""), reverse=True)
    picked = list(ordered[:max(0, int(limit or 0))])
    have = {str(r.get("id") or "") for r in picked}
    for ch in (channels or ()):
        top = next((r for r in ordered if restock_channel_of(r) == ch), None)
        if top is not None and str(top.get("id") or "") not in have:
            picked.append(top)
            have.add(str(top.get("id") or ""))
    picked.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return picked


def cleanup_restock_pending(db, now=None, keep_recent_min: int = 120) -> dict:
    """R-12 — 중복·오래된 [CABINET_RESTOCK] pending 행 자동 on_hold(한 문장 규칙 · 뮤즈 TASK-547 ①).

    "같은 채널 직전 중복 pending 1건은 연령 무관 on_hold, 그 외 오래된 중복은 24시간 초과만 on_hold,
     in_progress·최근 편집 행은 보존."
    반환: {"held": [task_id...], "kept": n, "by_channel": {ch: held_count}}
    """
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    sql = ("select id::text as id,title,created_at::text as created_at,updated_at::text as updated_at "
           "from public.tasks where assignee='모아' and status='pending' "
           "and description like '%[CABINET_RESTOCK]%' order by created_at desc limit 200")
    rows = _q_rows(db, sql)
    groups: dict = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ch = restock_channel_of(row) or "other"
        groups.setdefault(ch, []).append(row)
    held: list = []
    by_channel: dict = {}
    for ch, items in groups.items():
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        for idx, row in enumerate(items):
            if idx == 0:
                continue                       # 채널 최신 1건은 항상 보존
            edited = _minutes_between(row.get("created_at"), row.get("updated_at")) > 5
            if edited and _minutes_between(row.get("updated_at"), now.isoformat(timespec="seconds")) <= keep_recent_min:
                continue                       # 뮤즈가 최근에 손댄 행(진행 중) 보존
            age_min = _minutes_between(row.get("created_at"), now.isoformat(timespec="seconds"))
            if idx == 1 or age_min > 24 * 60:
                held.append(str(row.get("id") or ""))
                by_channel[ch] = int(by_channel.get(ch) or 0) + 1
    held = [h for h in held if h]
    if held:
        db.q("update public.tasks set status='on_hold', updated_at=now() where status='pending' and id in ("
             + ", ".join(lit(h) + "::uuid" for h in held) + ")")
    return {"held": held, "kept": max(0, len(rows or []) - len(held)), "by_channel": by_channel}


def _minutes_between(a, b) -> float:
    """두 시각 문자열의 차이(분, b − a). 파싱 실패면 0."""
    try:
        da = datetime.fromisoformat(str(a or "").replace("Z", "+00:00"))
        db_ = datetime.fromisoformat(str(b or "").replace("Z", "+00:00"))
        if da.tzinfo is None:
            da = da.replace(tzinfo=KST)
        if db_.tzinfo is None:
            db_ = db_.replace(tzinfo=KST)
        return (db_.astimezone(KST) - da.astimezone(KST)).total_seconds() / 60.0
    except (ValueError, TypeError):
        return 0.0


def fetch_restock_tasks(db):
    return select_restock_rows(_q_rows(db, _RESTOCK_SQL))


def fetch_evict_tasks(db):
    return _q_rows(db, _EVICT_SQL)


def fetch_news_tasks(db):
    return _q_rows(db, _NEWS_SQL)


def _on_evict():
    return _env("EVICT_FEEDBACK_ENABLED", "0").lower() in ("1", "true", "yes", "on")


def _on_news():
    """[MUSE_NEWS] 뉴스 자료 인계 — CABINET_MODE·소싱 게이트와 무관하게 상시 감지(기본 켜짐)."""
    return _env("MOA_TRIGGER_ON_NEWS", "1").lower() not in ("0", "false", "no", "off")


# ---------------------------------------------------------------- 상태 파일
def _state_path():
    return Path(STATE_DIR) / STATE_NAME


def _load_state():
    path = _state_path()
    for cand in (path, path.with_name(path.name + ".bak")):
        if cand.exists():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                continue
    return {}


def _trim_seen(state):
    seen = state.get("seen")
    if isinstance(seen, dict) and len(seen) > 200:
        state["seen"] = dict(list(seen.items())[-200:])


def _save_state(state):
    """상태 파일 원자적 쓰기 — .tmp → flush·fsync → os.replace, 직전본은 .bak 으로 보존(손상 시 복구)."""
    _trim_seen(state)
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fp:
            fp.write(json.dumps(state, ensure_ascii=False, indent=1))
            fp.flush()
            try:
                os.fsync(fp.fileno())
            except OSError:
                pass
        if path.exists():
            try:
                path.with_name(path.name + ".bak").write_bytes(path.read_bytes())
            except OSError:
                pass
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
    try:
        from mw_cabinet import cabinet_mode
        if cabinet_mode():
            return False
    except Exception:
        pass
    return _env("MOA_TRIGGER_ON_SOURCING", "1").lower() not in ("0", "false", "no", "off")


def _on_review():
    return _env("MOA_TRIGGER_ON_REVIEW", "1").lower() not in ("0", "false", "no", "off")


def _on_restock():
    """[CABINET_RESTOCK] 캐비넷 재입고 요청 — CABINET_MODE 여부와 무관하게 env 플래그로만 켜고 끈다(기본 켜짐)."""
    return _env("MOA_TRIGGER_ON_RESTOCK", "1").lower() not in ("0", "false", "no", "off")


# ---------------------------------------------------------------- 증거 첨부 (2026-12-22)
# [MUSE_REVIEW] → 커밋 stat·diff + 검증 요약 / [SOURCING_TASK] → 실측 원자료
_COMMIT_HASH_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{7,40}(?![0-9A-Za-z])")
_CHANNEL_LABELS = {"comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
_PLACEHOLDER_TEXT = ("확인 필요", "해당사항 없음", "해당 없음", "AI에 의해", "면책")
_HUB_IMAGE_BASE = "https://fishboy917.github.io/lab-studio-messenger/"


def _cap_text(text, limit):
    text = str(text or "").strip()
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 1500
    if len(text) <= limit:
        return text
    cut = max(0, limit - 12)
    piece = text[:cut]
    nl = piece.rfind("\n")
    if nl >= int(cut * 0.6):
        piece = piece[:nl]
    return piece.rstrip() + "\n… (생략)"


# ---------------- [MUSE_REVIEW] 코드 근거 (git show --stat + diff 요약)
def _repo_root():
    return _env("MOA_TRIGGER_REPO_DIR") or str(Path(__file__).resolve().parent.parent)


def _git(args, timeout=5):
    """git 명령 1회 — 실패·시간초과는 빈 문자열(의뢰서는 그대로 나간다)."""
    try:
        proc = subprocess.run(
            ["git", "-C", _repo_root(), "--no-pager"] + [str(a) for a in args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, **proc_flags())
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception as err:  # noqa: BLE001
        log("INFO", f"뮤즈 검토 git 조회 생략: {str(err)[:120]}")
    return ""


def _review_commit_hashes(desc):
    """description 에 적힌 커밋 해시 중 실제 저장소에 있는 것만(최대 4개)."""
    found = []
    for match in _COMMIT_HASH_RE.finditer(str(desc or "")):
        sha = match.group(0)
        if sha.isdigit() or sha.lower() in [x.lower() for x in found]:
            continue
        if not any(ch.isdigit() for ch in sha) or not any(ch.isalpha() for ch in sha):
            continue
        if _git(["rev-parse", "--verify", sha + "^{commit}"]):
            found.append(sha)
        if len(found) >= 4:
            break
    return found


def _review_diff_block(desc, max_len=None):
    """git show --stat + 핵심 diff 요약 — max_len(기본 1500자) 제한, 실패 시 빈 문자열."""
    try:
        limit = max(200, int(max_len or _env_int("MOA_TRIGGER_REVIEW_DIFF_MAX", 1500)))
    except (TypeError, ValueError):
        limit = 1500
    shas = _review_commit_hashes(desc)
    if not shas:
        if not _git(["rev-parse", "--verify", "HEAD^{commit}"]):
            return ""
        shas = ["HEAD"]
    stat_lines, diff_chunks = [], []
    head_budget = max(120, limit // 2)
    count = min(len(shas), 3)
    per_stat = max(100, (head_budget - 44 * count) // max(1, count))
    for sha in shas[:3]:
        info = _git(["show", "-s", "--format=%h %s", sha])
        stat = _git(["show", "--stat", "--format=", sha])
        patch = _git(["show", "--format=", "--unified=2", "--no-color", sha])
        head = (info or sha)[:160]
        if sha == "HEAD":
            head = "최근 1커밋 — " + head
        stat_lines.append("■ " + head)
        if stat:
            stat_lines.append(_cap_text(stat, per_stat))
        if patch:
            cleaned = []
            for line in patch.splitlines():
                if line.startswith("index "):
                    continue
                cleaned.append(line[:140])
            diff_chunks.append(f"--- {sha} diff ---\n" + "\n".join(cleaned))
    if len(shas) > 3:
        stat_lines.append(f"… 외 {len(shas) - 3}개 커밋 생략")
    if not stat_lines:
        return ""
    head_txt = _cap_text("\n".join(stat_lines), head_budget)
    remain = max(0, limit - len(head_txt) - 30)
    block = "[코드 근거 — git]\n" + head_txt
    if diff_chunks and remain > 60:
        block += "\n[diff 요약]\n" + _cap_text("\n".join(diff_chunks), remain)
    return _cap_text(block, limit)


def _recent_selfcheck_line():
    """worker.log 최근 꼬리에서 마지막 SELFCHECK OK/FAIL 줄 1개(있을 때만)."""
    try:
        path = Path(LOG_PATH)
        if not path.exists():
            return ""
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 65536))
            tail = fh.read().decode("utf-8", "replace")
        hits = re.findall(r"SELFCHECK\s+(?:OK|FAIL)[^\"\\\r\n]{0,60}", tail)
        return ("최근 selfcheck 로그: " + hits[-1].strip())[:200] if hits else ""
    except Exception:  # noqa: BLE001
        return ""


def _verification_block(desc, limit=None):
    """description 에 있는 검증·selfcheck 줄(없으면 최근 로그 1줄) — 최대 limit 자."""
    try:
        limit = max(120, int(limit or _env_int("MOA_TRIGGER_VERIFY_MAX", 600)))
    except (TypeError, ValueError):
        limit = 600
    picks = []
    for raw in str(desc or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if ("SELFCHECK" in upper or "PY_COMPILE" in upper or "테스트 통과" in line
                or line.startswith("검증") or line.startswith("[검증") or line.startswith("- 검증")
                or line.startswith("실측:") or line.startswith("실측 ")):
            if line not in picks:
                picks.append(line)
    if picks:
        return "[검증 요약]\n" + _cap_text("\n".join(picks[:6]), limit)
    recent = _recent_selfcheck_line()
    if recent:
        return "[검증 요약]\n" + _cap_text(recent, limit)
    return ""


def _review_evidence(desc):
    """[MUSE_REVIEW]/[MOA_REVIEW] 노션 본문에 붙일 코드·검증 근거 — 실패해도 예외 없이."""
    blocks = []
    try:
        diff_block = _review_diff_block(desc)
        if diff_block:
            blocks.append(diff_block)
    except Exception as err:  # noqa: BLE001
        log("INFO", f"뮤즈 검토 diff 첨부 생략: {str(err)[:120]}")
    try:
        verify = _verification_block(desc)
        if verify:
            blocks.append(verify)
    except Exception as err:  # noqa: BLE001
        log("INFO", f"뮤즈 검토 검증요약 첨부 생략: {str(err)[:120]}")
    return "\n\n".join(blocks)


# ---------------- [SOURCING_TASK] 실측 원자료 (commerce_products · 로컬 캐시 · 설명 포함)
def _clean_text(value, limit=200):
    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    for marker in _PLACEHOLDER_TEXT:
        if marker in text:
            return ""
    return text[:limit]


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return parsed
            except ValueError:
                pass
        return [text] if text else []
    return []


def _num_won(value, zero_ok=False):
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return ""
    if n < 0 or (n == 0 and not zero_ok):
        return ""
    return f"{n:,}원"


def _image_urls(images, limit=4):
    out = []
    for item in _as_list(images):
        text = str(item or "").strip().replace("\\", "/")
        if not text:
            continue
        if text.startswith("http://") or text.startswith("https://"):
            url = text
        elif len(text) > 1 and text[1] == ":":
            url = text  # 로컬 절대경로는 URL 을 만들지 않고 경로 그대로
        else:
            url = _HUB_IMAGE_BASE + text.lstrip("/")
        if url not in out:
            out.append(url)
        if len(out) >= limit:
            break
    return out


def _parse_sourcing_marker(desc, title=""):
    """[SOURCING_TASK] JSON 또는 제목·본문에서 대상 채널을 읽는다(못 읽으면 쇼핑 2채널)."""
    marker = {}
    text = str(desc or "")
    if "[SOURCING_TASK]" in text:
        tail = text.split("[SOURCING_TASK]")[-1].strip()
        try:
            parsed = json.loads(tail)
            if isinstance(parsed, dict):
                marker = parsed
        except ValueError:
            brace = tail.find("{")
            if brace >= 0:
                try:
                    parsed = json.loads(tail[brace:])
                    if isinstance(parsed, dict):
                        marker = parsed
                except ValueError:
                    marker = {}
    raw = marker.get("channel") or marker.get("channels") or []
    channels = [raw] if isinstance(raw, str) else list(raw or [])
    channels = [str(c).strip() for c in channels if str(c).strip() in _CHANNEL_LABELS]
    if not channels:
        blob = (str(title or "") + " " + text).lower()
        if "commafinds" in blob or "직구" in blob:
            channels.append("commafinds")
        if "comma" in blob or "쉼표의자리" in blob or "쉼표" in blob:
            channels.append("comma")
        channels = list(dict.fromkeys(channels))
    return channels or list(_CHANNEL_LABELS), marker


def _desc_has_raw_sourcing(desc):
    text = str(desc or "")
    if "실측 원자료" in text:
        return True
    return bool(re.search(r'"(?:price|cost|shipping_fee|origin|images)"\s*:', text))


def _sourcing_db_rows(db, channels, limit=6):
    if db is None:
        return []
    chs = ", ".join(lit(c) for c in channels) or "'comma', 'commafinds'"
    sql = (
        "select slug, channel, title, price, cost, shipping_fee, shipping_days, origin, specs, images, "
        "detail_status, active, updated_at::text as updated_at from public.commerce_products "
        "where channel in (" + chs + ") and active = true "
        "order by (case when active then 0 else 1 end), "
        "(case when detail_status = 'full' then 0 else 1 end), updated_at desc nulls last limit "
        + str(int(limit))
    )
    return _q_rows(db, sql)


def _local_sourcing_rows(channels):
    base = Path(os.environ.get("LAB_WORKSPACE_DIR") or r"D:\LabStudio\workspace")
    paths = [
        Path(STATE_DIR) / "sourcing_cache.json",
        Path(STATE_DIR) / "sourcing_cabinet.json",
        base / "routines" / "sourcing_cabinet.json",
        base / "sourcing_cabinet.json",
    ]
    rows = []
    for path in paths:
        try:
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = (data.get("items") or data.get("entries")
                        or data.get("products") or data.get("data") or [])
            for item in (data if isinstance(data, list) else []):
                if not isinstance(item, dict):
                    continue
                ch = str(item.get("channel") or "").strip()
                if ch and channels and ch not in channels:
                    continue
                if any(k in item for k in ("price", "cost", "origin", "images")):
                    rows.append(item)
        except Exception:  # noqa: BLE001 - 캐시 없음·형식 오류는 무시
            continue
    return rows


def _format_product_raw(row, idx):
    title = _clean_text(row.get("title"), 80) or str(row.get("title") or "").strip()[:80]
    if not title:
        return ""
    slug = str(row.get("slug") or "").strip()
    lines = [f"{idx}) {title}" + (f" (slug: {slug})" if slug else "")]
    price = _num_won(row.get("price"))
    cost = _num_won(row.get("cost"))
    ship_txt = _num_won(row.get("shipping_fee"), zero_ok=True)
    days = _clean_text(row.get("shipping_days"), 60)
    origin = _clean_text(row.get("origin"), 60)
    pairs = [f"{label} {val}" for label, val in (
        ("가격", price), ("원가", cost), ("배송비", ship_txt), ("배송기간", days), ("원산지", origin)) if val]
    if pairs:
        lines.append("  · " + " / ".join(pairs))
    specs = [s for s in (_clean_text(x, 100) for x in _as_list(row.get("specs"))) if s][:6]
    if specs:
        lines.append("  · 스펙: " + " / ".join(specs))
    imgs = _image_urls(row.get("images"), 4)
    if imgs:
        lines.append("  · 이미지 URL(최대 4장): " + " | ".join(imgs))
    missing = [name for name, ok in (("가격", price), ("원가", cost), ("배송비", ship_txt),
                                      ("배송기간", days), ("원산지", origin), ("스펙", specs), ("이미지", imgs)) if not ok]
    if missing:
        lines.append("  · 미수집 항목: " + ", ".join(missing))
    meta = []
    if row.get("detail_status"):
        meta.append("detail_status=" + str(row.get("detail_status")))
    if row.get("active") is not None:
        meta.append("active=" + ("true" if row.get("active") else "false"))
    if row.get("updated_at"):
        meta.append("갱신 " + str(row.get("updated_at"))[:16])
    if meta:
        lines.append("  · 상태: " + " · ".join(meta))
    return "\n".join(lines)


def _sourcing_raw_block(desc, title="", db=None):
    """[실측 원자료] 섹션 문자열 — 설명에 이미 있으면 그대로, 없으면 DB·로컬 캐시 읽기 전용 조회."""
    limit = max(300, _env_int("MOA_TRIGGER_SOURCING_RAW_MAX", 6000))
    if _desc_has_raw_sourcing(desc):
        return "[실측 원자료]\n위 태스크 설명에 포함된 실측 원자료를 그대로 사용하세요(추측·보완 금지)."
    channels, _marker = _parse_sourcing_marker(desc, title)
    rows, note = [], "commerce_products 조회(읽기 전용)"
    try:
        rows = _sourcing_db_rows(db, channels)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"소싱 실측 원자료 조회 실패: {str(err)[:120]}")
    if not rows:
        try:
            rows = _local_sourcing_rows(channels)
        except Exception:  # noqa: BLE001
            rows = []
        note = "로컬 소싱 캐시 조회(읽기 전용)"
    blocks = []
    for row in rows[:6]:
        block = _format_product_raw(row, len(blocks) + 1)
        if block:
            blocks.append(block)
    if not blocks:
        label = "/".join(_CHANNEL_LABELS.get(c, c) for c in channels) or "전체"
        return ("[실측 원자료]\n아직 집 서버 실측 수집 전 — 수집 완료 후 재의뢰 필요 "
                f"(채널 {label} · commerce_products 실측 기록 없음 — 가격·원가·배송비·원산지·이미지 URL을 추측하지 말 것)")
    label = "/".join(_CHANNEL_LABELS.get(c, c) for c in channels) or "전체"
    header = (f"[실측 원자료 — {note} · 채널 {label}]\n"
              "아래는 집 서버가 실제로 수집해 둔 값만 적었습니다. 비어 있는 값은 추측하지 말고 미확인으로 적으세요.")
    return _cap_text(header + "\n" + "\n".join(blocks), limit)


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


def _src_payload(row, now, db=None):
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    key = "task:" + task_id
    origin = str(row.get("title") or "").strip()
    desc = str(row.get("description") or "")
    title = f"[소싱 보완] {origin[:80]}"
    has_raw = False
    try:
        has_raw = _desc_has_raw_sourcing(desc)
    except Exception:  # noqa: BLE001
        has_raw = False
    desc_max = max(1500, _env_int("MOA_TRIGGER_SOURCING_DESC_MAX", 3500)) if has_raw else 1500
    raw_block = ""
    try:
        raw_block = _sourcing_raw_block(desc, origin, db)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"소싱 실측 원자료 첨부 생략: {str(err)[:120]}")
    parts = [f"{origin}\n{desc[:desc_max]}".rstrip()]
    if raw_block:
        parts.append(raw_block)
    parts.append(_SOURCING_CRITERIA)
    parts.append(
        "결과 페이지를 만들고 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요.\n"
        "실측 원자료에 없는 가격·원가·배송비·원산지·이미지는 지어내지 말고, 있는 값만 근거로 판정해 주세요.\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)"
    )
    instruction = "\n\n".join(parts)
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
    evidence = ""
    try:
        evidence = _review_evidence(desc)
    except Exception as err:  # noqa: BLE001
        log("INFO", f"뮤즈 검토 근거 첨부 생략: {str(err)[:120]}")
    parts = [
        "[자동 트리거 — 뮤즈 개발 검토] 집 서버 워커가 등록한 지시입니다.\n"
        f"원 태스크: {origin}\n{desc[:1500]}".rstrip(),
    ]
    if evidence:
        parts.append(evidence)
    parts.append(
        "요청: 위 내용(개발 스펙 합의·완료 교차검수·기술 제안)을 기술적인 관점에서 검토해 주세요. "
        "판정(통과/수정 필요)과 근거, 빠진 부분·부작용·보완안을 적어 주세요.\n"
        "'📥 모아 자료 수집함' 아래에 결과 페이지를 만들고, 이 행의 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요.\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)"
    )
    instruction = "\n\n".join(parts)
    return {"kind": "review", "key": key, "slot_key": "", "title": title, "deadline": "즉시",
            "instruction": instruction, "slot_start": None, "source_title": origin, "task_id": task_id}


def _restock_payload(row, now):
    """[CABINET_RESTOCK] 모아 태스크 → 뮤즈 캐비넷 재입고(대체품 소싱) 요청."""
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    key = "restock:" + task_id
    origin = re.sub(r"^\[캐비넷 재입고[^\]]*\]\s*", "", str(row.get("title") or "").strip())
    desc = str(row.get("description") or "")
    title = f"[뮤즈 캐비넷 재입고] {origin[:80]}"
    # [CABINET_RESTOCK] JSON 줄은 절대 자르지 않는다(앞쪽에 그대로 두고, 사람용 본문만 1600자로 줄인다)
    try:  # 2026-12-24 CF: 기준 문구 분기용 — 이 모듈은 mw_core 외 최상위 import 를 두지 않는다(지연 import)
        from mw_channel_config import commerce_mode
        _mode = commerce_mode()
    except Exception:  # noqa: BLE001
        _mode = "resale"
    marker_at = desc.rfind("[CABINET_RESTOCK]")
    if marker_at >= 0:
        payload_line = desc[marker_at:].splitlines()[0].strip()
        head = _cap_text(desc[:marker_at].strip(), 1600)
        body_text = (head + "\n\n" + payload_line).strip()
    else:
        body_text = _cap_text(desc, 2200)
    parts = [
        "[자동 트리거 — 뮤즈 캐비넷 재입고 요청] 집 서버 워커가 등록한 지시입니다.\n"
        f"원 태스크: {str(row.get('title') or '').strip()}\n{body_text}".rstrip(),
        "요청: 위 탈락 내역과 현재 대기 재고를 확인해, 🗄️ 뮤즈 상품 캐비넷에 대체품을 "
        + ("지금 적용 중인 제휴(affiliate) 기준(제휴 링크 발급 확인된 상품만, 판매처 주소=제휴 링크 또는 발급 확인된 판매 페이지, "
           "원가 칸=배송비 포함 실제 구매가, 마진율 칸=제휴 수수료율, 상세 정보에 수수료율·근거, 사입 불가 8분류는 제휴에서도 제외)으로 "
           if _mode == "affiliate"
           else "같은 통합 소싱 기준(사입: 도매꾹 원가·마진 25~30%·사입 불가 8분류 제외)으로 ")
        + "소싱해 상태 '대기'로 입고해 주세요. 가격 변동·품절·이미지 불량·옵션 혼입 등 입고·출고 단계에서 탈락한 상품은 사유를 고쳐 "
        "다시 넣어도 됩니다. 이미 사용완료(영상 제작·게시)된 상품과 같은 제목·판매처 주소만 30일 중복 규칙으로 "
        "다시 넣지 마세요.\n"
        "시작할 때 캐비넷의 대기 재고를 직접 다시 세어 주세요. 세는 기준(usable)은 상태 '대기' & 유효기간 오늘 이상 & "
        "최근 30일 중복(같은 제목·판매처 주소) 아닌 행입니다 — 5건 이상이면 입고 없이 그 사실만 결과 페이지에 적고 완료, "
        "부족하면 부족분만 입고해 주세요.\n"
        "'📥 모아 자료 수집함' 아래에 결과 페이지를 만들고, 이 행의 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요.\n"
        f"※ 자동 키: moa-trigger:{key} (행 재사용 판별용 — 지우지 마세요)",
    ]
    instruction = "\n\n".join(parts)
    return {"kind": "restock", "key": key, "slot_key": "", "title": title, "deadline": "즉시",
            "instruction": instruction, "slot_start": None, "source_title": origin, "task_id": task_id}


# ---------------------------------------------------------------- 퇴출 영상 뮤즈 평가 (kind=evict, 2026-12-23 G4)
_EVICT_MARKER = "[MUSE_EVICT]"
_EVICT_TTL_MIN = 60
_EVICT_RECALL_MIN = 20
_EVICT_SWEEP_MIN = 180
_EVICT_MAX_FAIL = 3
_EVICT_SCOPE_LABELS = {"topic": "주제", "script": "대본", "meeting": "회의"}


def _evict_json_from_desc(desc):
    """[MUSE_EVICT] 뒤 JSON 객체 1개 추출 — 실패 시 None."""
    text = str(desc or "")
    pos = text.find(_EVICT_MARKER)
    if pos < 0:
        return None
    rest = text[pos + len(_EVICT_MARKER):]
    start = rest.find("{")
    if start < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(rest[start:])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _extract_json_block(text):
    """결과 페이지 본문 → JSON 텍스트. ```json 코드블록 우선, 없으면 첫 { ~ 마지막 }."""
    t = str(text or "")
    m = re.search(r"```json\s*(.*?)```", t, re.S | re.I)
    if m and m.group(1).strip():
        return m.group(1).strip()
    m = re.search(r"```[^\n]*\n\s*(\{.*?\})\s*```", t, re.S)
    if m:
        return m.group(1).strip()
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        return t[start:end + 1]
    return ""


def _notion_comment(block_id, text):
    """노션 블록에 댓글 1개 (POST /v1/comments, parent.block_id)."""
    block_id = str(block_id or "").strip()
    if not block_id:
        return None
    body = {"parent": {"block_id": block_id},
            "rich_text": [{"text": {"content": str(text or "")[:1900]}}]}
    return _notion_call("POST", "/comments", body)


def _evict_deadline(now):
    return now + timedelta(minutes=_EVICT_TTL_MIN)


def _evict_deadline_text(dt):
    return dt.strftime("%Y-%m-%d %H:%M KST")


def _evict_cell_text(dt):
    return f"즉시 ({dt.strftime('%Y-%m-%d')} KST · 마감 {dt.strftime('%H:%M')} KST)"


def _evict_channel_names(evicted):
    names = []
    for e in evicted or []:
        e = e if isinstance(e, dict) else {}
        nm = str(e.get("channel_name") or e.get("channel") or "").strip()
        if nm and nm not in names:
            names.append(nm)
    return "/".join(names[:3])


def _evict_instruction(payload, deadline_dt):
    """뮤즈 퇴출 평가 지시문 — [마감] 시각(=등록+60분)을 미리 적는다."""
    run_date = str(payload.get("run_date") or "")
    evicted = payload.get("evicted") or []
    candidates = payload.get("candidates") or []
    active = payload.get("active_guidance") or {}
    lines = [
        "[자동 트리거 — 뮤즈 퇴출 영상 평가] 집 서버 워커가 등록한 지시입니다.",
        "",
        f"[run_date] {run_date} (KST) · [결과 JSON task_id] evict-{run_date}",
        f"[마감] {_evict_deadline_text(deadline_dt)} (등록 시각 + 60분) — 마감 뒤에 도착한 답은 기록만 되고 이번 퇴출은 지침에 반영되지 않습니다.",
        "",
        "[평가 대상 — D+3 자동 퇴출 (실측)]",
    ]
    for e in evicted:
        e = e if isinstance(e, dict) else {}
        name = e.get("channel_name") or e.get("channel") or ""
        lines.append(f"- [{name}] 「{str(e.get('title') or '')[:80]}」 ({e.get('video_id') or ''})")
        state = "비공개 전환 완료" if e.get("evicted_ok") else "비공개 전환 실패·제외"
        lines.append(f"  {e.get('views', 0)}회 · {e.get('duration_sec', 0)}초 · 게시 {e.get('published') or '-'} · D+3 {e.get('d3') or '-'} · {state}")
        joined = e.get("joined") if isinstance(e.get("joined"), dict) else {}
        if joined:
            bits = []
            for key, label in (("topic", "주제"), ("memo", "메모"), ("script", "대본"),
                               ("mark_summary", "마크 검수 요약"), ("link", "링크")):
                val = str(joined.get(key) or "").strip()
                if val:
                    bits.append(f"{label}: {val[:160]}")
            lines.append("  조인 자료(업로드 기록): " + (" · ".join(bits) if bits else "자료 없음"))
        else:
            lines.append("  조인 자료(업로드 기록): 자료 없음")
        diag = e.get("diagnosis") if isinstance(e.get("diagnosis"), dict) else {}
        lines.append(f"  로컬 진단(모아): {str(diag.get('moa') or '로컬 진단 없음')[:240]} / 로컬 진단(마크): {str(diag.get('mark') or '로컬 진단 없음')[:240]}")
        lines.append("  로컬 후보 액션(초안): " + json.dumps(candidates, ensure_ascii=False)[:400])
    lines.append("")
    lines.append("[이미 적용된 채널 지침 — 같은 지침을 또 내지 마세요]")
    if active:
        for ch, info in active.items():
            info = info if isinstance(info, dict) else {}
            ver = int(info.get("version") or 0)
            if not ver:
                lines.append(f"- {ch}: 아직 적용된 지침 없음")
                continue
            applied = str(info.get("applied_at") or "")[:10]
            items_txt = " / ".join(
                f"({_EVICT_SCOPE_LABELS.get(str(it.get('scope') or ''), str(it.get('scope') or ''))}) {str(it.get('action') or '')[:120]}"
                for it in (info.get("items") or []) if isinstance(it, dict))
            lines.append(f"- {ch} v{ver}({applied} 적용): {items_txt[:600]}")
    else:
        lines.append("- 없음")
    lines += [
        "",
        "[요청]",
        "1) 위 실측·조인 자료만 근거로 영상별 진단을 확정해 주세요(자료 없으면 \"자료 없음\", 추정 금지). 진단의 video_id는 위 퇴출 영상 id만 쓰세요.",
        "2) 다음 영상 제작에 반영할 **채널 지침**을 채널당 0~3개 제시해 주세요. scope 는 topic | script | meeting 중 하나.",
        "   - 이미 적용된 지침·이미 반영된 항목(첫 3초 훅, 태그·제목, BGM, 구체 수치, 실물 이미지 등)은 빼고 already_applied_skipped 에 적어 주세요.",
        "   - 채널 하드 규칙(영상 길이, 첫 2초 숫자 훅, 마지막 질문·구독, 이미지 규칙 등)과 충돌하는 지침은 금지입니다.",
        "   - 각 지침에 선택 필드 video_id(근거가 된 퇴출 영상 id)를 넣어 주세요.",
        "3) 줌 배율·전환 속도·컷 길이·배속 같은 **편집 수치**는 scope=\"edit\" 로 따로 적어 주세요(이번 단계에서는 자동 반영하지 않고 후보로만 보관합니다).",
        "4) 결과 페이지를 '📥 모아 자료 수집함' 아래에 만들고, **페이지 맨 위에 아래 JSON 스키마대로 ```json 코드블록 하나를 먼저** 적은 뒤(그 아래에 자유 설명), 이 행의 결과 링크를 채우고 상태를 '완료'로 바꿔 주세요.",
        "",
        "[결과 JSON 스키마 — 이 필드 그대로]",
        '{"task_id":"evict-' + run_date + '","run_date":"' + run_date + '","channels":{"<채널키>":{"diagnosis":[{"video_id":"","diagnosis":""}],"guidance":[{"scope":"topic|script|meeting","action":"","why_new":"","evidence":"","video_id":""}],"edit":[{"action":"","why_new":"","evidence":""}],"already_applied_skipped":[""]}}}',
        f"※ 자동 키: moa-trigger:evict:{payload.get('task_id') or ''} (행 재사용 판별용 — 지우지 마세요)",
    ]
    return "\n".join(lines)


def _evict_payload(row, now):
    """[MUSE_EVICT] 태스크 행 → kind=evict 후보. description JSON 파싱 실패 시 None + WARN."""
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    data = _evict_json_from_desc(row.get("description"))
    if not data:
        log("WARN", f"퇴출 평가 지시문 파싱 실패(description JSON 없음): {task_id[:8]}")
        return None
    run_date = str(data.get("run_date") or "").strip()
    if not run_date:
        return None
    key = "evict:" + task_id
    evicted = data.get("evicted") if isinstance(data.get("evicted"), list) else []
    deadline_dt = _evict_deadline(now)
    names = _evict_channel_names(evicted) or "퇴출"
    title = f"[뮤즈 퇴출 평가] {run_date} — {names} {len(evicted)}편"[:120]
    payload = {"task_id": task_id, "run_date": run_date, "evicted": evicted,
               "candidates": data.get("candidates") if isinstance(data.get("candidates"), list) else [],
               "active_guidance": data.get("active_guidance") if isinstance(data.get("active_guidance"), dict) else {}}
    instruction = _evict_instruction(payload, deadline_dt)
    return {"kind": "evict", "key": key, "slot_key": "", "title": title,
            "deadline": _evict_cell_text(deadline_dt), "instruction": instruction,
            "slot_start": None, "source_title": str(row.get("title") or title),
            "task_id": task_id, "run_date": run_date, "deadline_at": _iso(deadline_dt),
            "evicted": evicted}


def _deadline_passed(entry, now):
    """evict 전용 60분 마감(deadline_at) 경과 — 기존 3종 _is_timeout 과 분리한다."""
    deadline = _parse_dt(entry.get("deadline_at"))
    if not deadline:
        sent = _parse_dt(entry.get("sent_at"))
        if sent:
            deadline = sent + timedelta(minutes=_EVICT_TTL_MIN)
    return bool(deadline and now >= deadline)


def _evict_recall_due(entry, now):
    """20분 무응답 1회 재호출 시점."""
    sent = _parse_dt(entry.get("sent_at"))
    return bool(sent and now >= sent + timedelta(minutes=_EVICT_RECALL_MIN))


def _complete_evict_task(db, task_uuid, details):
    """원 public.tasks 행을 completed 로 + task_events 기록(한 SQL, pending/in_progress 만)."""
    if not task_uuid:
        return None
    sql = (
        "with before as (select id, status from public.tasks where id = " + lit(task_uuid) + "::uuid "
        "and status in ('pending','in_progress'))"
        ", upd as (update public.tasks set status = 'completed', updated_at = now() "
        "where id in (select id from before) returning id)"
        ", ev as (insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, actor_id, details) "
        "select b.id, 'status_changed', b.status, 'completed', 'agent', "
        "(select id from public.agents where agent_key = 'moa'), "
        + lit(json.dumps(details, ensure_ascii=False)) + "::jsonb "
        "from before b join upd u on u.id = b.id returning task_id"
        ") select task_id::text as id from ev"
    )
    try:
        return db.q(sql)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 평가 태스크 완료 기록 실패 {str(task_uuid)[:8]}: {str(err)[:140]}")
        return None


def _patch_ledger_evidence(db, run_date, muse):
    """schedule_runs(night-ledger-0400) evidence.evict_muse 기록 — 없으면 0행(조용히 넘어감)."""
    rd = str(run_date or "").strip()
    if not rd:
        return None
    patch = json.dumps({"evict_muse": muse}, ensure_ascii=False)
    sql = ("update public.schedule_runs set evidence = coalesce(evidence,'{}'::jsonb) || "
           + lit(patch) + "::jsonb where slot_key='night-ledger-0400' and run_date=" + lit(rd) + "::date and attempt=1")
    try:
        return db.q(sql)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 평가 evidence 기록 실패: {str(err)[:140]}")
        return None


def _patch_ledger_evidence_late(db, run_date, url, now):
    """타임아웃 뒤 늦은 답 — evidence.evict_muse.late 에만 기록(새 버전 0 · 알림 0)."""
    rd = str(run_date or "").strip()
    if not rd:
        return None
    late = json.dumps({"result_url": str(url or ""), "at": _iso(now)}, ensure_ascii=False)
    sql = ("update public.schedule_runs set evidence = coalesce(evidence,'{}'::jsonb) || jsonb_build_object("
           "'evict_muse', coalesce(evidence->'evict_muse','{}'::jsonb) || jsonb_build_object('late', "
           + lit(late) + "::jsonb)) where slot_key='night-ledger-0400' and run_date=" + lit(rd) + "::date and attempt=1")
    try:
        return db.q(sql)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 평가 늦은 답 기록 실패: {str(err)[:140]}")
        return None


def _evict_success_muse(entry, applied, url, now):
    """apply_muse_result 반환 → evidence.evict_muse 요약 dict."""
    applied = applied if isinstance(applied, dict) else {}
    versions = {}
    for ch, info in (applied.get("channels") or {}).items():
        if isinstance(info, dict) and int(info.get("version") or 0) > 0:
            versions[str(ch)] = int(info.get("version") or 0)
    verdict = "ok" if versions else "no_change"
    return {
        "verdict": verdict,
        "task_id": str(entry.get("task_id") or ""),
        "task_no": str(entry.get("task_no") or ""),
        "run_date": str(entry.get("run_date") or ""),
        "result_url": str(url or ""),
        "at": _iso(now),
        "version_applied": versions,
        "no_change": list(applied.get("no_change") or []),
        "channels": applied.get("channels") or {},
        "edit_candidates": list(applied.get("edit_candidates") or []),
        "dropped": list(applied.get("dropped") or []),
        "muse_diagnosis": list(applied.get("muse_diagnosis") or []),
    }


def _handle_evict_completion(db, key, entry, url, now, result, dry):
    """kind=evict 완료 회수 — 결과 페이지 전체(20,000자) 읽기 → JSON → apply_muse_result.

    실패 단위 구분: 읽기·파싱·검증(invalid) = evict_fail, DB 적용 예외 = apply_fail (각 최대 3회 → 마감).
    """
    if dry:
        result["completed"].append(key)
        result["actions"].append({"type": "complete_plan", "key": key, "url": url})
        return
    import mw_channel_guidance as G
    task_uuid = str(entry.get("task_id") or key.split(":", 1)[-1])
    run_date = str(entry.get("run_date") or "")
    text = ""
    try:
        text = notion_page_summary(url, limit=20000) if url else ""
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뮤즈 퇴출 결과 페이지 읽기 실패: {str(err)[:120]}")
        text = ""
    evicted = []
    try:
        rows = db.q("select coalesce(description,'') as description from public.tasks where id = "
                    + lit(task_uuid) + "::uuid limit 1")
        desc = str((rows[0].get("description") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else "") or "")
        original = _evict_json_from_desc(desc) or {}
        evicted = original.get("evicted") if isinstance(original.get("evicted"), list) else []
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 원 태스크 원문 조회 실패 {task_uuid[:8]}: {str(err)[:120]}")
    payload = None
    invalid_err = ""
    try:
        payload = G.parse_result_text(text)
    except Exception as err:  # noqa: BLE001 - InvalidResult(파싱·스키마) 등
        invalid_err = f"{type(err).__name__}: {str(err)[:160]}"
    applied = None
    if payload is not None:
        try:
            applied = G.apply_muse_result(db, payload, run_date=run_date, task_id=task_uuid, evicted=evicted,
                                          task_no=str(entry.get("task_no") or ""), result_url=url)
        except G.InvalidResult as err:  # payload 전체 무효 → evict_fail (새 버전 0)
            invalid_err = f"invalid({getattr(err, 'code', '')}): {str(err)[:160]}"
            payload = None
        except Exception as err:  # noqa: BLE001 - DB 적용 오류 → apply_fail 별도 카운터
            entry["apply_fail"] = int(entry.get("apply_fail") or 0) + 1
            entry["last_error"] = f"apply_error: {type(err).__name__}: {str(err)[:160]}"
            log("WARN", f"뮤즈 퇴출 결과 DB 적용 실패 {entry['apply_fail']}/{_EVICT_MAX_FAIL} {entry.get('task_no')}: {type(err).__name__}: {str(err)[:140]}")
            result["actions"].append({"type": "evict_apply_retry", "key": key, "fail": entry["apply_fail"]})
            if entry["apply_fail"] >= _EVICT_MAX_FAIL:
                _finish_evict(db, entry, key, "apply_error", "apply_error", now, result,
                              url=url, err=str(err)[:200])
            return

    if invalid_err:
        entry["evict_fail"] = int(entry.get("evict_fail") or 0) + 1
        entry["last_error"] = invalid_err[:240]
        log("WARN", f"뮤즈 퇴출 결과 읽기·검증 실패 {entry['evict_fail']}/{_EVICT_MAX_FAIL} {entry.get('task_no')}: {invalid_err[:160]}")
        result["actions"].append({"type": "evict_retry", "key": key, "fail": entry["evict_fail"], "error": invalid_err[:160]})
        if entry["evict_fail"] >= _EVICT_MAX_FAIL:
            _finish_evict(db, entry, key, "invalid_result", "invalid", now, result, url="", err=invalid_err[:200])
        return

    muse = _evict_success_muse(entry, applied, url, now)
    versions = muse["version_applied"]
    details = {"source": "moa_trigger", "mode": "muse_evict", "notion_task_no": str(entry.get("task_no") or ""),
               "result_url": str(url or ""), "applied": versions, "edit": len(muse["edit_candidates"]),
               "dropped": len(muse["dropped"]), "verdict": muse["verdict"], "at": _iso(now)}
    _complete_evict_task(db, task_uuid, details)
    if not entry.get("notified"):
        body = f"✅ [뮤즈 퇴출 평가 완료] {entry.get('task_no')} · {entry.get('title')}"
        if versions:
            body += " · 지침 " + ", ".join(f"{ch} v{v}" for ch, v in versions.items())
        else:
            body += " · 새 지침 없음(no_change)"
        if muse["edit_candidates"]:
            body += f" · 편집 후보 {len(muse['edit_candidates'])}건"
        if url:
            body += f" · 결과: {url}"
        insert_reply(db, "ruda", body, task_uuid or None)
        entry["notified"] = True
    _patch_ledger_evidence(db, run_date, muse)
    entry["state"] = "done"
    entry["verdict"] = muse["verdict"]
    entry["done_at"] = _iso(now)
    entry["result_url"] = str(url or "")
    result["completed"].append(key)
    result["evict_completed"].append(key)
    result["actions"].append({"type": "complete", "key": key, "url": url, "kind": "evict", "verdict": muse["verdict"]})


def _finish_evict(db, entry, key, state_name, verdict, now, result, *, url="", err=""):
    """evict 마감 처리 — invalid_result / apply_error / timeout 공통(알림 1회 · 새 버전 0 · evidence 기록)."""
    task_uuid = str(entry.get("task_id") or key.split(":", 1)[-1])
    run_date = str(entry.get("run_date") or "")
    details = {"source": "moa_trigger", "mode": "muse_evict", "result": state_name,
               "notion_task_no": str(entry.get("task_no") or ""), "result_url": str(url or ""),
               "error": str(err or "")[:300], "at": _iso(now)}
    _complete_evict_task(db, task_uuid, details)
    muse = {"verdict": verdict, "task_id": task_uuid, "task_no": str(entry.get("task_no") or ""),
            "run_date": run_date, "result_url": str(url or ""), "at": _iso(now),
            "error": str(err or "")[:300], "version_applied": {}, "no_change": [],
            "edit_candidates": [], "dropped": []}
    _patch_ledger_evidence(db, run_date, muse)
    if not entry.get("notified"):
        if verdict == "timeout":
            body = (f"⏰ [뮤즈 퇴출 평가 지연] {entry.get('task_no')} · {entry.get('title')} — "
                    f"{_EVICT_TTL_MIN}분 마감 안에 완료되지 않아 이번 퇴출은 지침에 반영하지 않습니다(새 버전 0).")
        elif verdict == "apply_error":
            body = (f"⚠️ [뮤즈 퇴출 평가 반영 실패] {entry.get('task_no')} · {entry.get('title')} — "
                    f"뮤즈 결과는 정상이었지만 DB 적용에 {_EVICT_MAX_FAIL}회 실패했습니다(새 버전 0): {str(err or '')[:160]}")
        else:
            body = (f"⚠️ [뮤즈 퇴출 평가 결과 무효] {entry.get('task_no')} · {entry.get('title')} — "
                    "결과 JSON을 읽을 수 없어 이번 퇴출은 지침에 반영하지 않습니다(새 버전 0).")
        insert_reply(db, "ruda", body, task_uuid or None)
    entry["notified"] = True
    entry["state"] = state_name
    entry["verdict"] = verdict
    entry["finished_at"] = _iso(now)
    entry["result_url"] = str(url or "")
    entry["error"] = str(err or "")[:300]
    result["actions"].append({"type": state_name, "key": key, "verdict": verdict})
    if verdict == "timeout":
        result["timeouts"].append(key)
        result["evict_timeout"].append(key)
    elif verdict == "apply_error":
        result["evict_apply_error"].append(key)
    else:
        result["evict_invalid"].append(key)


def _evict_open_tick(db, key, entry, now, result, dry):
    """evict 미완료 엔트리 1건 — 20분 재호출(댓글 1회 + 큐 0일 때만 1) → 60분 마감 타임아웃."""
    if not entry.get("recalled") and _evict_recall_due(entry, now):
        if dry:
            result["actions"].append({"type": "evict_recall_plan", "key": key})
        else:
            try:
                _notion_comment(entry.get("block_id"),
                                f"⏰ 리마인드 — {entry.get('task_no')} 아직 대기 중입니다. 60분 마감까지 40분 남았습니다.")
            except Exception as err:  # noqa: BLE001
                log("WARN", f"퇴출 평가 리마인드 댓글 실패: {str(err)[:120]}")
            try:
                if github_get_queue() == "0":          # 1이면 no-op — 1→0→1 토글 금지
                    github_put_queue("1")
            except Exception as err:  # noqa: BLE001
                log("WARN", f"퇴출 평가 리마인드 큐 푸시 실패: {str(err)[:120]}")
            entry["recalled"] = True
            result["evict_recalled"].append(key)
            result["actions"].append({"type": "evict_recall", "key": key})
    if _deadline_passed(entry, now):
        if dry:
            result["timeouts"].append(key)
            result["actions"].append({"type": "timeout_plan", "key": key})
        else:
            _finish_evict(db, entry, key, "timeout", "timeout", now, result)


def _check_evict_late_replies(db, seen, now, result):
    """타임아웃 마감된 evict 엔트리의 늦은 완료 — 기록만(late) · 새 버전 0 · 알림 0."""
    pending = [(k, v) for k, v in (seen or {}).items()
               if isinstance(v, dict) and v.get("kind") == "evict"
               and v.get("state") == "timeout" and not v.get("late_recorded")]
    if not pending:
        return
    try:
        table_rows = notion_list_rows()
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 평가 늦은 답 표 조회 실패: {str(err)[:120]}")
        return
    for key, entry in pending:
        row = None
        block_id = str(entry.get("block_id") or "")
        if block_id:
            row = next((c for c in table_rows if _row_id(c) == block_id), None)
        if row is None:
            row = find_row_by_key(table_rows, key)
        if row is None:
            continue
        texts = _row_texts(row)
        status = texts[2].strip() if len(texts) > 2 else ""
        if status != "완료":
            continue
        url = _extract_url(texts[5].strip() if len(texts) > 5 else "")
        _patch_ledger_evidence_late(db, str(entry.get("run_date") or ""), url, now)
        entry["late_recorded"] = True
        entry["late_url"] = url
        entry["late_at"] = _iso(now)
        result["evict_late"].append(key)
        result["actions"].append({"type": "evict_late_reply", "key": key, "url": url})


def sweep_evict_undetected(db, now):
    """180분 넘긴 미감지 [MUSE_EVICT] 행 정리 — completed(undetected_expired) + 알림 1회."""
    now = _now_kst(now)
    cutoff = now - timedelta(minutes=_EVICT_SWEEP_MIN)
    try:
        rows = _q_rows(db, "select id::text as id,title,coalesce(description,'') as description,status,"
                           "created_at::text as created_at from public.tasks where assignee='모아' "
                           "and status in ('pending','in_progress') and description like '%[MUSE_EVICT]%' "
                           "order by created_at limit 20")
    except Exception as err:  # noqa: BLE001
        log("WARN", f"퇴출 미감지 sweep 조회 실패: {str(err)[:120]}")
        return []
    swept = []
    for row in rows or []:
        created = _parse_dt(row.get("created_at"))
        if created and created > cutoff:
            continue
        task_uuid = str(row.get("id") or "").strip()
        if not task_uuid:
            continue
        details = {"source": "moa_trigger", "mode": "muse_evict", "result": "undetected_expired", "at": _iso(now)}
        _complete_evict_task(db, task_uuid, details)
        insert_reply(db, "ruda",
                     f"⌛ [뮤즈 퇴출 평가 미감지] {str(row.get('title') or '')[:100]} — 등록 후 {_EVICT_SWEEP_MIN}분이 지나도록 "
                     "트리거가 감지하지 못해 태스크를 종료 처리했습니다(새 버전 0).", task_uuid)
        swept.append(task_uuid)
    if swept:
        log("INFO", f"퇴출 평가 미감지 sweep {len(swept)}건 정리")
    return swept


# ---------------------------------------------------------------- 비쇼핑 뉴스 2채널 뮤즈 인계 (kind=news, 2026-12-24 N5a)
_NEWS_MARKER = "[MUSE_NEWS]"
_NEWS_TTL_MIN = 60
_NEWS_RECALL_MIN = 20
_NEWS_SWEEP_MIN = 120
_NEWS_CHANNEL_LABELS = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩", "gakkeum": "오늘의 한 장"}

_NEWS_RULES_LIGHTHOUSE = (
    "· 4장면 고정: ① person(인물 실사) → ② card(자체 요약 카드 — 공식 이미지 주소가 있을 때만 official) → ③ person → ④ person\n"
    "· 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 쓰고, 제3자 기사 전달체·뉴스 요약체('정부가 ~를 발표했습니다')로 끝내지 않는다\n"
    "· 첫·마지막 장면은 50~70대 시니어 인물 실사 사진. ③·④ 는 ①(1번 장면)을 reuse_of 로 재사용 — 고유 인물 이미지는 최대 2장\n"
    "· 낭독(tts) 공백 제외 142~200자(30~45초), 장면당 30~60자 가이드. 해요체·짧은 단문\n"
    "· ① 첫 3초 손익 훅: 시청자 상황·손익을 찌르는 1문장(통계·제목형 금지) + 첫 장면에 핵심 숫자 1개\n"
    "· 🔥 제목·첫 2초 엔진: 제목(title)과 첫 장면의 첫 2초 자막(text)·낭독(tts)에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 함께 담는다. 과장·거짓·허위 클릭베이트 금지 — facts·topic 안의 사실과 숫자만 쓰고, 숫자 ≤2·title ≤40자·첫 장면 핵심 숫자 1개 규칙은 그대로 지킨다\n"
    "· ② 핵심 숫자·대상 → ③ \"오늘 내가 뭘 확인하면 되나\" 실익·행동 1줄(자막 text 에 보이게) → ④ 질문 + 구독 안내\n"
    "· 영상 전체 서로 다른 숫자 ≤2개(날짜·기간 제외 — YYYY-MM-DD·N년/YYYY년·M월/M월 D일·N일·N개월/N주)\n"
    "· 자막(text)은 줄바꿈 포함 2줄 이하, 한 줄 최대 16자(상한). title 최대 40자\n"
    "· card 장면 ≥1, card_facts 는 장면 수와 같은 4줄·각 28자 이하 (서로 다른 사실 1줄 · 의견·행동 문구 금지)\n"
    "· 쉬운 말: 어려운 금융·경제·행정 용어는 시니어가 바로 알아듣는 생활 단어로 바꿔 쓴다(예: 환헤지 → 환율 방어). 제목·자막(text)·card_facts 에 꼭 써야 하면 괄호로 짧게 풀어 쓰고(예: 환헤지(환율 변동 대비)), 낭독(tts)은 괄호를 읽지 않으니 쉬운 말로 바꾸거나 말로 풀어 쓴다(예: 환헤지, 즉 환율 변동에 대비하는 조치). 제목·자막·card_facts·낭독 어디에도 풀지 않은 전문용어를 그대로 두지 않는다. 국민연금·기초연금 같은 제도·기관 이름은 그대로 쓴다\n"
)
_NEWS_RULES_VECTOR = (
    "· 3~4장면. 첫 장면은 반드시 person(검은 헬멧 라이더·한국 도시 거리·9:16 실사, 그림체 금지)\n"
    "· 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')으로 쓴다\n"
    "· track 은 A(수익·생존) / B(뉴스·이슈) / C(공감·썰) 중 하나\n"
    "· 낭독(tts) 공백 제외 108~124자(20~25초). 동료 말투(짧고 직설, 공감 먼저)\n"
    "· ① 현장 불편·문제 1문장 → ② 달라진 점 → ③ 실전 대응·꿀팁 1줄(자막 text 에 보이게 — 3장면이면 ③ 첫 줄 · 4장면이면 ③) → ④ 질문·구독\n"
    "· 🔥 제목·첫 2초 엔진: 제목(title)과 첫 장면의 첫 2초 자막(text)·낭독(tts)에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 함께 담는다. 과장·거짓·허위 클릭베이트 금지 — facts·topic 안의 사실과 숫자만 쓰고, 숫자 ≤2·title ≤40자 규칙은 그대로 지킨다\n"
    "· 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외) 뉴스면 ① 현장 라이더 입장의 현실적 우려 1줄(rider_concern) + ② 대응·확인 포인트 1줄(action_point)을 반드시 넣는다 — rider_concern 은 첫 장면(①) 자막(text) 한 줄(18자 안팎)과 낭독(tts)에, action_point 는 ③ 장면 자막(text) 첫 줄과 낭독(tts)에 넣는다. 전체 낭독 108~124자 안에 우려 1줄(약 18~22자)·대응 1줄(약 15~20자)이 함께 들어가게 ② 달라진 점을 짧게 배분한다. 출처 없이 '라이더들은 ~라고 우려한다'처럼 집단 발언으로 귀속하지 말고 채널이 라이더 입장에서 던지는 우려·질문 형태로 쓴다. 사실 기반·현장 체감 우려만, 허위 사실·단정적 비방·명예훼손 표현 금지\n"
    "· 영상 전체 서로 다른 숫자 ≤2개(날짜·기간 제외 — 등대지기와 같은 목록)\n"
    "· card_facts 는 장면 수와 같은 3~4줄·각 28자 이하 (서로 다른 사실 1줄 · 의견·행동 문구 금지)\n"
    "· 쉬운 말: 수수료·정산·배달료 같은 현장 용어는 그대로 쓰고, 현장에서 안 쓰는 어려운 금융·법률 용어는 쉬운 말로 바꾸거나 풀어 쓴다(예: 환헤지 → 환율 방어 · 제목·자막·카드 불릿은 괄호 풀이 허용 · 낭독(tts)은 말로 풀어 쓰기)\n"
    "· 자막(text)은 줄바꿈 포함 2줄 이하, 한 줄 최대 18자(상한). title 최대 40자\n"
    "· 마지막 장면은 질문 + 구독 안내"
)

# 2026-12-24 N3 — card_only 모드(기본) 규칙: 인물 실사 없이 전 장면 자체 뉴스 카드·인포그래픽 (모바일 액션 1줄·3초 훅·숫자 ≤2)
_NEWS_RULES_LIGHTHOUSE_CARD = (
    "· 4장면 고정. 모든 장면은 shot=\"card\"(자체 뉴스 카드·인포그래픽) — 인물 실사(person) 금지\n"
    "· 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 쓰고, 제3자 기사 전달체·뉴스 요약체('정부가 ~를 발표했습니다')로 끝내지 않는다\n"
    "· 공식 이미지 주소(official_image_url)가 인계에 있을 때만 그 장면(②)을 shot=\"official\" 허용 — 없으면 card. 장면 image_url 은 서버가 채우니 복사하지 마세요\n"
    "· card_facts 필수: 장면 수와 같은 4줄·각 28자 이하 · 서로 다른 사실 1줄(그 장면 주제와 꼭 같지 않아도 됨 · 의견·행동 문구 금지). 카드 불릿은 장면 text 줄 + card_facts[i] 이고 카드 간 교차 중복은 0\n"
    "· 쉬운 말: 어려운 금융·경제·행정 용어는 시니어가 바로 알아듣는 생활 단어로 바꿔 쓴다(예: 환헤지 → 환율 방어). 제목·자막(text)·card_facts 에 꼭 써야 하면 괄호로 짧게 풀어 쓰고(예: 환헤지(환율 변동 대비)), 낭독(tts)은 괄호를 읽지 않으니 쉬운 말로 바꾸거나 말로 풀어 쓴다(예: 환헤지, 즉 환율 변동에 대비하는 조치). 제목·자막·card_facts·낭독 어디에도 풀지 않은 전문용어를 그대로 두지 않는다. 국민연금·기초연금 같은 제도·기관 이름은 그대로 쓴다\n"
    "· 낭독(tts) 공백 제외 142~200자(30~45초), 장면당 30~60자 가이드. 해요체·짧은 단문\n"
    "· ① 첫 3초 손익 훅: 시청자 상황·손익을 찌르는 1문장(통계·제목형 금지) + 첫 장면에 핵심 숫자 1개. ② 핵심 숫자·대상. ③ \"오늘 내가 뭘 확인하면 되나\" 실익·행동 1줄(자막 text 에 보이게). ④ 질문 + 구독 안내\n"
    "· 🔥 제목·첫 2초 엔진: 제목(title)과 첫 장면의 첫 2초 자막(text)·낭독(tts)에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 함께 담는다. 과장·거짓·허위 클릭베이트 금지 — facts·topic 안의 사실과 숫자만 쓰고, 숫자 ≤2·title ≤40자·첫 장면 핵심 숫자 1개 규칙은 그대로 지킨다\n"
    "· 영상 전체 서로 다른 숫자 ≤2개(날짜·기간 제외 — YYYY-MM-DD·N년/YYYY년·M월/M월 D일·N일·N개월/N주 · 한글 수사 제외 · 출처 표기 제외)\n"
    "· 자막(text)은 줄바꿈 포함 2줄 이하, 한 줄 최대 16자(상한). title 최대 40자\n"
)
_NEWS_RULES_VECTOR_CARD = (
    "· 3~4장면. 모든 장면은 shot=\"card\"(자체 뉴스 카드·인포그래픽) — 인물 실사(person) 금지\n"
    "· 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')으로 쓴다\n"
    "· track 은 A(수익·생존) / B(뉴스·이슈) / C(공감·썰) 중 하나\n"
    "· card_facts 필수: 장면 수와 같은 3~4줄·각 28자 이하 · 서로 다른 사실 1줄(의견·행동 문구 금지). 카드 불릿은 장면 text 줄 + card_facts[i] 이고 카드 간 교차 중복은 0\n"
    "· 쉬운 말: 수수료·정산·배달료 같은 현장 용어는 그대로 쓰고, 현장에서 안 쓰는 어려운 금융·법률 용어는 쉬운 말로 바꾸거나 풀어 쓴다(예: 환헤지 → 환율 방어 · 제목·자막·카드 불릿은 괄호 풀이 허용 · 낭독(tts)은 말로 풀어 쓰기)\n"
    "· 낭독(tts) 공백 제외 108~124자(20~25초). 동료 말투(짧고 직설, 공감 먼저)\n"
    "· ① 현장 불편·문제 1문장(기사 요약·헤드라인 금지) → ② 달라진 점 → ③ 실전 대응·꿀팁 1줄(자막 text 에 보이게 — 3장면이면 ③ 첫 줄 대응·둘째 줄 질문, 구독은 text 또는 tts · 4장면이면 ③ 대응 · ④ 질문·구독)\n"
    "· 🔥 제목·첫 2초 엔진: 제목(title)과 첫 장면의 첫 2초 자막(text)·낭독(tts)에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 함께 담는다. 과장·거짓·허위 클릭베이트 금지 — facts·topic 안의 사실과 숫자만 쓰고, 숫자 ≤2·title ≤40자 규칙은 그대로 지킨다\n"
    "· 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외) 뉴스면 ① 현장 라이더 입장의 현실적 우려 1줄(rider_concern) + ② 대응·확인 포인트 1줄(action_point)을 반드시 넣는다 — rider_concern 은 첫 장면(①) 자막(text) 한 줄(18자 안팎)과 낭독(tts)에, action_point 는 ③ 장면 자막(text) 첫 줄과 낭독(tts)에 넣는다. 전체 낭독 108~124자 안에 우려 1줄(약 18~22자)·대응 1줄(약 15~20자)이 함께 들어가게 ② 달라진 점을 짧게 배분한다. 출처 없이 '라이더들은 ~라고 우려한다'처럼 집단 발언으로 귀속하지 말고 채널이 라이더 입장에서 던지는 우려·질문 형태로 쓴다. 사실 기반·현장 체감 우려만, 허위 사실·단정적 비방·명예훼손 표현 금지\n"
    "· 영상 전체 서로 다른 숫자 ≤2개(날짜·기간 제외 — 등대지기와 같은 목록)\n"
    "· 자막(text)은 줄바꿈 포함 2줄 이하, 한 줄 최대 18자(상한). title 최대 40자\n"
    "· 마지막 장면은 질문 + 구독 안내\n"
)
_NEWS_EXAMPLE_LIGHTHOUSE_CARD = r'''{
  "version": 5,
  "status": "ok",
  "reject_reason": "",
  "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
  "slot_key": "news-0900",
  "run_date": "2026-12-23",
  "channel": "lighthouse",
  "track": "",
  "topic": "기초연금 인상 — 월 최대 34만 원",
  "keywords": ["기초연금", "인상", "2026"],
  "facts": ["2026년 기초연금은 만 65세 이상 어르신에게 월 최대 34만 원까지 지급된다.", "부부 두 분이 함께 받으면 합산 월 최대 54만 4천 원이다.", "신청은 주소지 읍·면·동 주민센터나 국민연금공단 지사에서 할 수 있다.", "소득인정액이 기준 중위소득의 32% 이하인 단독가구가 대상이다."],
  "source": {"name": "보건복지부", "date": "2026-12-23", "time": "09:10", "url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_image_url": ""},
  "title": "65세라면 꼭 챙길 기초연금 34만 원",
  "card_facts": ["만 65세 이상이면 대상", "부부 합산도 받아요", "국민연금공단서도 신청", "소득인정액이 낮아야 대상"],
  "scenes": [
    {"text": "내가 65세라면\n받을 돈이 있어요", "tts": "내가 올해 65세가 됐다면, 꼭 챙겨야 할 돈이 있어요. 신청하지 않으면 한 푼도 못 받으니 지금 바로 확인해 보세요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "첫 3초 손익 훅", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "내 기초연금\n월 최대 34만 원", "tts": "내 기초연금은 만 65세 이상이면 소득 수준에 따라 월 최대 34만 원까지 받으실 수 있어요. 부부가 함께 받으면 더 받을 수 있어요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "핵심 숫자·대상", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "오늘 내가 신청할 곳\n주민센터예요", "tts": "오늘 하루만 시간 내서 주소지 주민센터나 국민연금공단에 가서 신청하면 돼요. 어렵지 않으니까 꼭 챙겨 보세요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "실익·행동 1줄", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "내 부모님도 받고 계신가요?\n구독도 눌러 주세요", "tts": "우리 부모님도 지금 받고 계신가요? 주변에도 알려 주시고, 도움이 되셨다면 구독과 좋아요도 꼭 부탁드려요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "질문·구독", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""}
  ],
  "notes": ""
}'''
_NEWS_EXAMPLE_VECTOR_CARD = r'''{
  "version": 5,
  "status": "ok",
  "reject_reason": "",
  "task_id": "3c9e5b1a-7d2f-4a8c-b6e0-9f1d3a5c7e2b",
  "slot_key": "news-1300",
  "run_date": "2026-12-23",
  "channel": "vector",
  "track": "B",
  "topic": "배달 수수료 인상 — 라이더 정산 변화",
  "keywords": ["배달", "수수료", "정산"],
  "facts": ["배달 앱 수수료가 내년 1월부터 건당 100원 인상된다.", "라이더 정산 주기가 주 단위에서 격주 단위로 바뀐다.", "배달의민족과 쿠팡이츠 모두 같은 기준을 적용한다."],
  "source": {"name": "한국경제", "date": "2026-12-23", "time": "11:40", "url": "https://www.hankyung.com/article/2026122312345", "official_url": "", "official_image_url": ""},
  "title": "배달 수수료 인상 — 라이더 정산 달라진다",
  "card_facts": ["건당 100원 인상", "주 단위에서 격주로 변경", "배민·쿠팡이츠도 같은 기준"],
  "scenes": [
    {"text": "수수료 또 올랐대\n내 단가 줄까 걱정", "tts": "수수료가 또 올랐대. 내년 1월부터 건당 100원이 더 빠진다는데, 내 단가가 줄까 걱정이야. 이거 모르고 일하면 손해 봐.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "현장 우려·문제 훅", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "내 정산 주기가\n격주로 바뀐대", "tts": "내 정산 주기가 주 단위에서 격주로 바뀐대. 배민도 쿠팡이츠도 같대.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "달라진 점", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "내 정산표부터 챙겨 봐\n너네 회사는 어때?", "tts": "내 정산표에서 빠진 금액부터 확인하고, 너네 회사는 어때? 댓글로 알려 줘. 구독도 눌러 줘.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "실전 대응·질문", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""}
  ],
  "rider_concern": "수수료 오르면 내 단가 줄까 걱정",
  "action_point": "내 정산표에서 빠진 금액부터 확인",
  "notes": ""
}'''
_NEWS_EXAMPLE_LIGHTHOUSE = r'''{
  "version": 5,
  "status": "ok",
  "reject_reason": "",
  "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
  "slot_key": "news-0900",
  "run_date": "2026-12-23",
  "channel": "lighthouse",
  "track": "",
  "topic": "기초연금 인상 — 월 최대 34만 원",
  "keywords": ["기초연금", "인상", "2026"],
  "facts": ["2026년 기초연금은 만 65세 이상 어르신에게 월 최대 34만 원까지 지급된다.", "부부 두 분이 함께 받으면 합산 월 최대 54만 4천 원이다.", "신청은 주소지 읍·면·동 주민센터나 국민연금공단 지사에서 할 수 있다.", "소득인정액이 기준 중위소득의 32% 이하인 단독가구가 대상이다."],
  "source": {"name": "보건복지부", "date": "2026-12-23", "time": "09:10", "url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_image_url": ""},
  "title": "65세라면 꼭 챙길 기초연금 34만 원",
  "card_facts": ["만 65세 이상이면 대상", "부부 합산도 받아요", "국민연금공단서도 신청", "소득인정액이 낮아야 대상"],
  "scenes": [
    {"text": "내가 65세라면\n받을 돈이 있어요", "tts": "내가 올해 65세가 됐다면, 꼭 챙겨야 할 돈이 있어요. 신청하지 않으면 한 푼도 못 받으니 지금 바로 확인해 보세요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "70대 한국 여성, 밝은 집 거실", "must_not_show": "글자·간판·로고·번호판", "image_query": "senior Korean woman smiling at home", "image_prompt": "realistic photo of a Korean woman in her 70s sitting in a bright living room, no text"},
    {"text": "내 기초연금\n월 최대 34만 원", "tts": "내 기초연금은 만 65세 이상이면 소득 수준에 따라 월 최대 34만 원까지 받으실 수 있어요. 부부가 함께 받으면 더 받을 수 있어요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "대상·금액", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "오늘 내가 신청할 곳\n주민센터예요", "tts": "오늘 하루만 시간 내서 주소지 주민센터나 국민연금공단에 가서 신청하면 돼요. 어렵지 않으니까 꼭 챙겨 보세요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 인물·공간", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""},
    {"text": "내 부모님도 받고 계신가요?\n구독도 눌러 주세요", "tts": "우리 부모님도 지금 받고 계신가요? 주변에도 알려 주시고, 도움이 되셨다면 구독과 좋아요도 꼭 부탁드려요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 인물·공간", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""}
  ],
  "notes": ""
}'''
_NEWS_EXAMPLE_VECTOR = r'''{
  "version": 5,
  "status": "ok",
  "reject_reason": "",
  "task_id": "3c9e5b1a-7d2f-4a8c-b6e0-9f1d3a5c7e2b",
  "slot_key": "news-1300",
  "run_date": "2026-12-23",
  "channel": "vector",
  "track": "B",
  "topic": "배달 수수료 인상 — 라이더 정산 변화",
  "keywords": ["배달", "수수료", "정산"],
  "facts": ["배달 앱 수수료가 내년 1월부터 건당 100원 인상된다.", "라이더 정산 주기가 주 단위에서 격주 단위로 바뀐다.", "배달의민족과 쿠팡이츠 모두 같은 기준을 적용한다."],
  "source": {"name": "한국경제", "date": "2026-12-23", "time": "11:40", "url": "https://www.hankyung.com/article/2026122312345", "official_url": "", "official_image_url": ""},
  "title": "배달 수수료 인상 — 라이더 정산 달라진다",
  "card_facts": ["건당 100원 인상", "주 단위에서 격주로 변경", "배민·쿠팡이츠도 같은 기준"],
  "scenes": [
    {"text": "수수료 100원 인상\n내 단가 줄까 걱정", "tts": "수수료가 또 올랐대. 내년 1월부터 건당 100원 인상이라는데, 내 단가 또 줄까 걱정이야.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "검은 헬멧 라이더, 한국 도시 거리", "must_not_show": "그림체·글자·번호판", "image_query": "Korean delivery rider black helmet city street", "image_prompt": "realistic photo of a delivery rider in a black helmet on a Korean city street, no text"},
    {"text": "내 정산 주기도\n격주로 바뀐대", "tts": "주 단위이던 내 정산이 격주 단위로 바뀐대. 배달의민족도 쿠팡이츠도 같은 기준이라니까.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "검은 헬멧 라이더, 한국 도시 거리", "must_not_show": "그림체·글자·번호판", "image_query": "delivery rider scooter Korean street", "image_prompt": "realistic photo of a delivery scooter on a Korean street, no text"},
    {"text": "내 정산표부터 챙겨 봐\n너네 회사는 어때?", "tts": "내 정산표에서 빠진 금액부터 확인하고, 너네 회사는 어때? 댓글로 알려 줘. 구독도 눌러 줘.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 라이더", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""}
  ],
  "rider_concern": "수수료 오르면 내 단가 줄까 걱정",
  "action_point": "내 정산표에서 빠진 금액부터 확인",
  "notes": ""
}'''

# 2026-12-24 N3 — 오늘의 한 장(gakkeum): 7장 카드뉴스 JSON 계약 규칙·완성 예시
_NEWS_RULES_GAKKEUM = (
    "· 오늘의 한 장 — 생활 카드뉴스 7장 고정: 표지 1(cover) + 본문 4(cards) + 한 장 요약(summary) + 마무리(cta_sns)\n"
    "· 모든 장면은 자체 카드뉴스(1080×1350 카드가 1080×1920 세로 화면 중앙에 전체 보이게 배치) — 인물 실사·공식 이미지 없음. shot·scenes 스키마를 쓰지 않는다\n"
    "· cover: title ≤18자 · sub 1줄(≤26자, 비움 금지)\n"
    "· cards 4개: head ≤16자 · lines(불릿) 정확히 2줄 · 한 줄 ≤20자\n"
    "· summary 정확히 3줄 · 한 줄 ≤20자\n"
    "· cta_sns.line: '구독' 정확히 1개('저장' 0개)가 든 1문장(≤20자) — 예: \"다음에도 보려면 구독해 주세요\"\n"
    "· tts 7줄(순서: 표지→본문 1~4→요약→마무리): 공백 제외 92~124자(20~27초), 마지막 줄에 질문 + '구독' 안내\n"
    "· 🔥 제목·첫 2초 엔진: title(유튜브 제목)·cover(표지 제목·부제)와 첫 tts(표지)에는 조건(…면·…부터)·기간(…까지·N개월·N년)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…달라집니다·…하면 끝) 중 최소 2가지를 담는다. 과장·거짓·허위 클릭베이트 금지 — 사실·항목 안의 숫자·기간만 쓰고, 표지 제목 ≤18자·부제 ≤26자·금지어(무료·0원) 규칙은 그대로다\n"
    "· sources 1개 이상(name·date 둘 다 필수 — 인계 [출처] 복사 권장) · 금지어: 무료·단독 0원 · 이모지 금지\n"
    "· 생활·경제·트렌드 소재만 — 등대지기(시니어·연금·복지·금융)·벡터(배달·라이더·현장) 영역과 정치·갈등 소재는 reject\n"
)
_NEWS_EXAMPLE_GAKKEUM = r'''{
  "version": 5,
  "status": "ok",
  "reject_reason": "",
  "task_id": "5b2c7d1e-3a4f-4b6c-8d9e-0f1a2b3c4d5e",
  "slot_key": "news-1800",
  "run_date": "2026-12-24",
  "channel": "gakkeum",
  "topic": "버스요금 인상 — 내년 상반기 10% 오른다",
  "title": "버스요금 10% 인상, 미리 챙길 것",
  "cover": {"title": "버스요금 10% 인상", "sub": "내년부터 이렇게 달라져요"},
  "cards": [
    {"head": "언제부터 오르나", "lines": ["내년 상반기부터 적용", "지역마다 시기 달라요"]},
    {"head": "얼마나 오르나", "lines": ["기본요금 10% 인상", "환승 할인은 그대로"]},
    {"head": "누가 영향 받나", "lines": ["매일 버스 타는 분", "학생과 어르신도 해당"]},
    {"head": "미리 챙길 것은", "lines": ["교통카드 잔액 확인", "정기권 할인 비교해요"]}
  ],
  "summary": ["내년 상반기 인상", "기본요금 10% 오르고", "환승 할인은 유지"],
  "cta_sns": {"line": "다음에도 보려면 구독해 주세요"},
  "tts": [
    "버스요금이 내년부터 10% 오릅니다.",
    "지역마다 시기는 조금씩 달라요.",
    "기본요금이 10% 오르고 환승 할인은 그대로예요.",
    "매일 타는 분과 학생도 해당돼요.",
    "교통카드 잔액을 미리 확인하세요.",
    "정기권 할인도 비교해 보세요.",
    "우리 동네는 언제 오르나요? 구독해 주세요."
  ],
  "sources": [{"name": "서울신문", "date": "2026-12-24"}],
  "caption": {"first": "버스요금이 내년 상반기부터 10% 오릅니다.", "body": "지역별 시기와 인상 폭, 그리고 미리 챙길 것을 7장으로 정리했어요.", "hashtags": ["#오늘의한장", "#카드뉴스", "#버스요금"]}
}'''


def _news_deadline(now):
    return now + timedelta(minutes=_NEWS_TTL_MIN)


def _news_deadline_text(dt):
    return dt.strftime("%Y-%m-%d %H:%M KST")


def _news_cell_text(dt):
    return f"즉시 ({dt.strftime('%Y-%m-%d')} KST · 마감 {dt.strftime('%H:%M')} KST)"


def _news_instruction(handoff, deadline_dt, task_id=""):
    """뮤즈 뉴스 자료 지시문 — 채널 규칙 요약 + 키워드·사실·출처 + 결과 JSON 템플릿 + 채널별 완성 예시 JSON + 마감 시각."""
    ch = str(handoff.get("channel") or "").strip()
    name = str(handoff.get("channel_name") or _NEWS_CHANNEL_LABELS.get(ch, ch))
    src = handoff.get("source") if isinstance(handoff.get("source"), dict) else {}
    try:   # 2026-12-24 A안 — 최상위 import 없이 지연 import(CF-7 규칙과 동일)
        from mw_channel_config import news_visual_mode
        card_only = news_visual_mode() == "card_only"
    except Exception:  # noqa: BLE001
        card_only = True
    if ch == "gakkeum":
        rules = _NEWS_RULES_GAKKEUM
        example = _NEWS_EXAMPLE_GAKKEUM
    elif card_only:
        rules = _NEWS_RULES_LIGHTHOUSE_CARD if ch == "lighthouse" else _NEWS_RULES_VECTOR_CARD
        example = _NEWS_EXAMPLE_LIGHTHOUSE_CARD if ch == "lighthouse" else _NEWS_EXAMPLE_VECTOR_CARD
    else:
        rules = _NEWS_RULES_LIGHTHOUSE if ch == "lighthouse" else _NEWS_RULES_VECTOR
        example = _NEWS_EXAMPLE_LIGHTHOUSE if ch == "lighthouse" else _NEWS_EXAMPLE_VECTOR
    tid = str(handoff.get("task_id") or task_id or "")
    summary_raw = str(handoff.get("article_summary") or "")
    summary_show = summary_raw[:1200] + ("…(요약 잘림 — facts 우선)" if len(summary_raw) > 1200 else "")
    official_img_line = ("[공식 이미지 주소] (해당 없음 — 오늘의 한 장은 자체 카드뉴스 7장)"
                         if ch == "gakkeum" else
                         "[공식 이미지 주소] " + (str(src.get("official_image_url") or "") or "(없음 — official 장면 금지, card 사용)"))
    if ch == "gakkeum":
        template = ('{"version":5,"status":"ok","reject_reason":"","task_id":"' + tid + '","slot_key":"' + str(handoff.get("slot_key") or "") + '","run_date":"' + str(handoff.get("run_date") or "") + '","channel":"gakkeum","topic":"...","title":"...","cover":{"title":"...","sub":"..."},"cards":[{"head":"...","lines":["...","..."]},{"head":"...","lines":["...","..."]},{"head":"...","lines":["...","..."]},{"head":"...","lines":["...","..."]}],"summary":["...","...","..."],"cta_sns":{"line":"... 구독해 주세요"},"tts":["...","...","...","...","...","...","... 구독해 주세요"],"sources":[{"name":"...","date":"YYYY-MM-DD"}],"caption":{"first":"...","body":"...","hashtags":["#오늘의한장"]}}')
        write_rules = [
            "- 주제·사실 범위 안에서만 작성(각도 변경 금지). 주제·facts 에 없는 숫자·날짜·금액 금지",
            "- 7장 고정: cover(표지) · cards 4 · summary 3 · cta_sns(마무리) · tts 7줄 — tts 는 공백 제외 92~124자(20~27초), 마지막 줄에 질문 + '구독'",
            "- cover.title ≤18자 · sub 1줄(≤26자) / cards head ≤16자 · lines 1~3줄(권장 2줄) · 한 줄 ≤20자 / summary 3줄 ≤20자 / cta_sns.line 에 '구독' 1개('저장' 0개)(≤20자)",
            "- sources 1개 이상(인계 [출처]의 name·date 복사 권장) · 금지어: 무료·0원 · 이모지 금지 · caption 은 선택(비워도 됩니다)",
            "- 사실과 다르면 status=reject + reject_reason 을 적어 주세요",
            "- 결과 페이지에 ```json 코드블록 하나로 결과 JSON 을 쓰고(맨 위), 이 행의 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요",
            "- 결과 페이지는 한 번에 완성하고 이후 수정하지 마세요(회수는 본문 해시가 15초 이상 같아야 성공합니다)",
        ]
    else:
        template = ('{"version":5,"status":"ok","reject_reason":"","task_id":"' + tid + '","slot_key":"' + str(handoff.get("slot_key") or "") + '","run_date":"' + str(handoff.get("run_date") or "") + '","channel":"' + ch + '","track":"","topic":"...","keywords":["..."],"facts":["..."],"source":{"name":"...","date":"...","time":"...","url":"...","official_url":"...","official_image_url":""},"title":"...","card_facts":["..."],"scenes":[{"text":"한 줄\\n두 줄","tts":"...","shot":"person|card|official","image_mode":"pool|generate|official|card","pool_tag":"","reuse_of":0,"must_show":"...","must_not_show":"...","image_query":"...","image_prompt":"..."}],"rider_concern":"...","action_point":"...","notes":""}')
        write_rules = [
            "- 주제·사실 범위 안에서만 작성(각도 변경 금지). 주제·facts 에 없는 숫자·날짜·금액 금지",
            ("- 카드 모드: shot 은 전부 \"card\"(공식 이미지 주소가 있을 때만 ② official) · pool_tag 는 비워 두고 reuse_of 는 모두 0"
             if card_only else "- pool_tag 는 비워 두면 서버가 정합니다 / reuse_of 는 1부터 시작하는 앞 장면 번호, 0=새 이미지"),
            "- official 장면은 인계에 official_image_url 이 있을 때만 — 없으면 card 로 쓰세요(장면 image_url 은 서버가 채웁니다)",
            "- 설명란·해시태그·고정댓글은 쓰지 않습니다(서버가 만듭니다)",
            "- 사실과 다르면 status=reject + reject_reason 을 적어 주세요",
            "- 결과 페이지에 ```json 코드블록 하나로 결과 JSON 을 쓰고(맨 위), 이 행의 결과 링크를 채운 뒤 상태를 '완료'로 바꿔 주세요",
            "- 결과 페이지는 한 번에 완성하고 이후 수정하지 마세요(회수는 본문 해시가 15초 이상 같아야 성공합니다)",
            "- 선택 필드(keywords·facts·notes·must_show·must_not_show·image_query·image_prompt·image_mode·pool_tag·reuse_of)는 비워도 됩니다 · 결과 JSON source 는 인계 값 복사 권장",
            "- 숫자는 facts ∪ source ∪ topic 에 있는 것만 쓰세요 — 기사 요약에만 있고 facts 에 없는 숫자는 N6a 에서 skip 됩니다(날짜·기간 표현도 같은 원천 안에 있어야 함)",
            "- 벡터 플랫폼 정책 변경 뉴스(배민·배달의민족·쿠팡이츠·요기요·배달앱 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 — 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외)면 rider_concern(현장 라이더 입장의 현실적 우려 1줄)·action_point(대응·확인 포인트 1줄)를 반드시 채우고 대본(자막·낭독)에도 넣으세요 — 하나라도 비거나 60자를 넘거나 줄바꿈이 있으면 이 회차는 건너뜁니다. 플랫폼 정책 변경 뉴스가 아니면 빈 문자열로 두세요",
            "- 화법: 등대지기 = 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 쓰세요. 벡터 라이더 랩 = 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')으로 쓰세요. 제3자 기사 전달체·뉴스 요약체로만 쓰면 반려됩니다",
        ]
    reject_rule = (
        "[반려(reject) 기준 — 이럴 때만 status=reject + reject_reason]\n"
        "① facts 에 대상·금액·마감 등 핵심 사실이 없어 사실대로 분량(등대 30~45초 · 벡터 20~25초 · 오늘의 한 장 20~27초)을 만들 수 없음 "
        "② 주제가 채널 타깃·범위 밖(지자체 한정·메타 등) "
        "③ 숫자 ≤2 로 대상·금액·마감을 전달할 수 없음(등대·벡터) "
        "④ 기사 사실과 인계 facts 가 서로 모순 — 이럴 때만 쓰고, 그 밖에는 쓰지 마세요"
    )
    lines = [
        "[자동 트리거 — 뮤즈 뉴스 자료 준비] 집 서버 워커가 등록한 지시입니다.",
        "",
        f"[채널] {name} ({ch}) · [주제] {handoff.get('topic') or ''}",
        f"[slot_key] {handoff.get('slot_key') or ''} · [run_date] {handoff.get('run_date') or ''}",
        f"[task_id] {tid}",
        f"[마감] {_news_deadline_text(deadline_dt)} (등록 시각 + 60분) — 60분 안에 완료가 없으면 이번 회차는 건너뜁니다. 늦은 답은 다음 회차로 이어지지 않습니다.",
        "",
        "[키워드] " + ", ".join(str(k) for k in (handoff.get("keywords") or [])),
        "[확인된 사실]",
    ]
    for fact in (handoff.get("facts") or []):
        lines.append("- " + str(fact))
    lines += [
        "[출처] " + " · ".join(str(x) for x in (src.get("name"), src.get("date"), src.get("time"), src.get("url")) if x),
        "[공식 링크] " + (str(src.get("official_url") or "") or "(없음 — 카드 출처는 언론사명)"),
        official_img_line,
        "[기사 요약] " + summary_show,
        "",
    ]
    # 2026-12-29 GL-4: 인계 JSON 의 채널 지침(script)을 지시문에 한 줄로 보여 준다 — 없으면 기존 지시문 그대로
    guidance = str(handoff.get("guidance") or "").strip()
    if guidance:
        lines += [
            "[채널 지침 — 지난 퇴출 영상 평가에서 나온 대본 기준. 아래 채널 규칙과 함께 대본에 반영하세요(글자 수·형식은 아래 채널 규칙을 우선하고, 지침은 내용 기준으로 반영).] " + guidance,
            "",
        ]
    lines += [
        "[채널 규칙 요약]",
        rules,
        "",
        reject_rule,
        "",
        "[작성 규칙]",
        *write_rules,
        "",
        "[결과 JSON 템플릿 — 이 필드 그대로]",
        template,
        "",
        f"[{name} 완성 예시 JSON — 이 형식 그대로 따라 쓰세요]",
        "```json",
        example,
        "```",
        f"※ 자동 키: moa-trigger:news:{tid} (행 재사용 판별용 — 지우지 마세요)",
    ]
    return "\n".join(lines)


def _news_handoff_from_desc(desc):
    """[MUSE_NEWS] description → 인계 JSON dict (실패 시 {})."""
    text = str(desc or "")
    pos = text.find(_NEWS_MARKER)
    if pos < 0:
        return {}
    rest = text[pos + len(_NEWS_MARKER):]
    start = rest.find("{")
    if start < 0:
        return {}
    try:
        obj, _ = json.JSONDecoder().raw_decode(rest[start:])
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _news_payload(row, now):
    """[MUSE_NEWS] 모아 태스크 → kind=news 후보. 인계 JSON 파싱 실패 시 None + WARN."""
    task_id = str(row.get("id") or "").strip()
    if not task_id:
        return None
    handoff = _news_handoff_from_desc(row.get("description"))
    if not handoff:
        log("WARN", f"뉴스 인계 JSON 파싱 실패(description): {task_id[:8]}")
        return None
    handoff.setdefault("task_id", task_id)
    ch = str(handoff.get("channel") or "").strip()
    name = str(handoff.get("channel_name") or _NEWS_CHANNEL_LABELS.get(ch, ch))
    key = "news:task:" + task_id
    deadline_dt = _news_deadline(now)
    title = f"[뮤즈 뉴스 자료] {name} — {str(handoff.get('topic') or '')}"[:120]
    instruction = _news_instruction(handoff, deadline_dt, task_id)
    return {"kind": "news", "key": key, "slot_key": "", "title": title,
            "deadline": _news_cell_text(deadline_dt), "instruction": instruction,
            "slot_start": None, "source_title": str(row.get("title") or title),
            "task_id": task_id, "channel": ch, "topic": str(handoff.get("topic") or ""),
            "run_date": str(handoff.get("run_date") or ""),
            "deadline_at": _iso(deadline_dt), "handoff": handoff}


def sweep_undetected(db, now):
    """120분 넘게 감지되지 못한 [MUSE_NEWS] — skipped 마감(undetected_expired) + 알림 1회 · 채널 차단 해제."""
    now = _now_kst(now)
    cutoff = now - timedelta(minutes=_NEWS_SWEEP_MIN)
    try:
        rows = _q_rows(db, "select id::text as id,title,coalesce(description,'') as description,status,"
                           "created_at::text as created_at from public.tasks where assignee='모아' "
                           "and status in ('pending','in_progress') and description like '%[MUSE_NEWS]%' "
                           "order by created_at limit 20")
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뉴스 미감지 sweep 조회 실패: {str(err)[:120]}")
        return []
    swept = []
    for row in rows or []:
        created = _parse_dt(row.get("created_at"))
        if created and created > cutoff:
            continue
        task_uuid = str(row.get("id") or "").strip()
        if not task_uuid:
            continue
        handoff = _news_handoff_from_desc(row.get("description"))
        entry = {"kind": "news", "key": "news:task:" + task_uuid, "task_id": task_uuid,
                 "task_no": "", "block_id": "", "title": str(row.get("title") or ""),
                 "state": "sent", "notified": False, "channel": str(handoff.get("channel") or ""),
                 "topic": str(handoff.get("topic") or ""), "run_date": str(handoff.get("run_date") or "")}
        try:
            from mw_news_handoff import mark_skipped
            mark_skipped(db, entry, "undetected_expired", now)
            swept.append(task_uuid)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"뉴스 미감지 sweep 마감 실패 {task_uuid[:8]}: {str(err)[:140]}")
    if swept:
        log("INFO", f"뉴스 미감지 sweep {len(swept)}건 정리")
    return swept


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


def _record_review_result(db, entry, url, summary, now, mode="muse_review"):
    """뮤즈가 완료한 검토·재입고 요청 결과를 원 DB 태스크에 기록 — 상태 completed + task_events 결과 요약."""
    task_id = _review_task_id(entry)
    if not task_id:
        return None
    details = {
        "source": "moa_trigger", "mode": mode,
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
        # 2026-12-26 SH — 뮤즈가 실제로 읽는 소싱 TASK 지시서 본문 맨 위에 「## 0. 최근 반복 탈락 자동 경고」 구간을 붙인다
        try:
            if str(candidate.get("kind") or "") in ("restock", "sourcing"):
                from mw_sourcing_selfheal import task_alert_prefix
                _prefix = task_alert_prefix(db)
                if _prefix:
                    cells[4] = _prefix + "\n\n" + str(cells[4] or "")
        except Exception as _error:  # noqa: BLE001 — 접두어 실패가 TASK 등록을 막지 않는다
            log("WARN", f"소싱 지시서 자동 경고 접두어 생략: {type(_error).__name__}: {str(_error)[:120]}")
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
    if candidate.get("deadline_at"):
        entry["deadline_at"] = candidate["deadline_at"]
    if candidate["kind"] == "evict":
        entry["run_date"] = candidate.get("run_date") or ""
        entry["recalled"] = False
        entry["evict_fail"] = 0
        entry["apply_fail"] = 0
    if candidate["kind"] == "news":
        entry["ready_at"] = None
        entry["recalled"] = False
        entry["body_hash"] = ""
        entry["row_status"] = ""
        entry["channel"] = candidate.get("channel") or ""
        entry["topic"] = candidate.get("topic") or ""
        entry["run_date"] = candidate.get("run_date") or ""
        entry["handoff"] = candidate.get("handoff") or {}
    if reused:
        entry["reused"] = True
    if candidate["kind"] == "restock" and candidate.get("task_id"):
        try:  # 2026-12-28 RCW-1 — 노션 업무 지시서 표에 TASK 행 등록이 '실제로 성공'한 뒤에만 재입고 쿨다운을 기록한다
            from mw_restock import mark_registered
            mark_registered(candidate["task_id"], task_no, db=db, now=now)
        except Exception as _error:  # noqa: BLE001 — 기록 실패가 등록을 막지 않는다
            log("WARN", f"재입고 노션 등록 확인 기록 실패: {type(_error).__name__}: {str(_error)[:120]}")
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


def _news_poll_seconds():
    return max(5, _env_int("MOA_TRIGGER_POLL", 60))


def _news_check_stable(entry, now, page_text):
    """결과 페이지 전체 본문 SHA-256 해시 — 직전 폴링과 같은 해시가 15초 이상 유지되면 안정(True)."""
    h = hashlib.sha256(str(page_text or "").encode("utf-8", "replace")).hexdigest()
    prev = str(entry.get("body_hash") or "")
    prev_at = _parse_dt(entry.get("hash_at"))
    if prev and prev == h and prev_at and (now - prev_at).total_seconds() >= 15:
        return True, h
    if prev != h or not prev_at:
        entry["body_hash"] = h
        entry["hash_at"] = _iso(now)
    return False, h


def _news_skip(db, entry, reason, now, result, url=""):
    """뉴스 회차를 skipped 로 마감 — mark_skipped(부수효과·알림 1회·상태) 후 엔트리 상태 기록."""
    try:
        from mw_news_handoff import mark_skipped
        mark_skipped(db, entry, reason, now)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뉴스 skipped 마감 실패 {entry.get('key')}: {str(err)[:140]}")
        return
    entry["state"] = "skipped"
    entry["notified"] = True
    entry["skip_reason"] = str(reason)[:200]
    entry["finished_at"] = _iso(now)
    if url:
        entry["result_url"] = url
    if reason == "timeout":
        result["timeouts"].append(entry.get("key"))
    result["news_skipped"].append(entry.get("key"))
    result["actions"].append({"type": "news_skipped", "key": entry.get("key"), "reason": str(reason)[:120]})


def _news_handle_result(db, key, entry, url, page, now, result, row_status="완료"):
    """결과 페이지 본문 → parse_result → mw_news_handoff.handle_result(검증·보정·슬롯 등록)."""
    try:
        from mw_news_handoff import parse_result, handle_result
    except Exception as err:  # noqa: BLE001
        log("WARN", f"mw_news_handoff 불러오기 실패: {str(err)[:120]}")
        return
    payload = parse_result(page)
    if payload is None:
        if row_status == "완료":
            _news_skip(db, entry, "invalid_result: JSON 없음", now, result, url=url)
        return
    try:
        verdict, out = handle_result(db, entry, payload, url, now)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뉴스 결과 처리 오류 {key}: {str(err)[:160]}")
        return
    if verdict == "ok":
        entry["state"] = "slot"
        entry["news_slot_key"] = str(out or "")
        entry["slot_date"] = now.date().isoformat()
        entry["result_url"] = url
        entry["notified"] = True
        entry["done_at"] = _iso(now)
        result["completed"].append(key)
        result["news_slot"].append(key)
        result["actions"].append({"type": "news_slot", "key": key, "slot_key": out})
        return
    reason = str(out or "")
    if row_status == "완료" or reason.startswith("muse_reject"):
        _news_skip(db, entry, "invalid_result: " + reason[:160], now, result, url=url)
    # 보조(대기·진행 중) 형식 미달 → skip 확정 없이 다음 폴링(마감까지 안 되면 timeout skipped)


def _news_open_tick(db, key, entry, row, now, result, dry):
    """kind=news 미완료 엔트리 1건 — 20분 재호출 1회 · ready_at 마감 경계 · 해시 안정 회수 · 60분 timeout."""
    deadline = _parse_dt(entry.get("deadline_at"))
    if not deadline:
        sent0 = _parse_dt(entry.get("sent_at"))
        deadline = sent0 + timedelta(minutes=_NEWS_TTL_MIN) if sent0 else now + timedelta(minutes=_NEWS_TTL_MIN)
    poll_sec = _news_poll_seconds()
    status, url = "", ""
    if row is not None:
        texts = _row_texts(row)
        status = texts[2].strip() if len(texts) > 2 else ""
        url = _extract_url(texts[5].strip() if len(texts) > 5 else "")
    handoff = entry.get("handoff") if isinstance(entry.get("handoff"), dict) else {}
    src = handoff.get("source") if isinstance(handoff.get("source"), dict) else {}
    bad_links = {str(src.get("url") or "").strip(), str(src.get("official_url") or "").strip()} - {""}

    # ① 20분 무응답 1회 재호출 — 노션 댓글 + (moa-queue 가 0일 때만) 재신호
    sent = _parse_dt(entry.get("sent_at"))
    if not entry.get("recalled") and sent and now >= sent + timedelta(minutes=_NEWS_RECALL_MIN):
        if dry:
            result["actions"].append({"type": "news_recall_plan", "key": key})
        else:
            try:
                _notion_comment(entry.get("block_id"),
                                f"⏰ 리마인드 — {entry.get('task_no')} 아직 대기 중입니다. 60분 마감까지 40분 남았습니다.")
            except Exception as err:  # noqa: BLE001
                log("WARN", f"뉴스 리마인드 댓글 실패: {str(err)[:120]}")
            try:
                if github_get_queue() == "0":     # 1이면 no-op — 1→0→1 토글 금지
                    github_put_queue("1")
            except Exception as err:  # noqa: BLE001
                log("WARN", f"뉴스 리마인드 큐 푸시 실패: {str(err)[:120]}")
            entry["row_status"] = status
            entry["recalled"] = True
            entry["recalled_at"] = _iso(now)
            result["news_recalled"].append(key)
            result["actions"].append({"type": "news_recall", "key": key, "row_status": status})

    # ② 1차 조건 관측 → ready_at 기록 (마감을 넘긴 관측은 deadline_at 뒤 1 tick 이내의 첫 폴링만 인정)
    primary = False
    assist_page = ""
    if status == "완료" and url and url not in bad_links:
        primary = True
    elif status in ("대기", "진행 중") and url and url not in bad_links:
        try:
            assist_page = fetch_page_markdown(url)
        except Exception:  # noqa: BLE001
            assist_page = ""
        try:
            from mw_news_handoff import parse_result
            obj = parse_result(assist_page) or {}
        except Exception:  # noqa: BLE001
            obj = {}
        if str(obj.get("task_id") or "") == str(entry.get("task_id") or ""):
            primary = True
    if primary and not entry.get("ready_at"):
        if now <= deadline + timedelta(seconds=poll_sec):
            entry["ready_at"] = _iso(now)
            result["actions"].append({"type": "news_ready", "key": key, "at": _iso(now)})

    # ③ 회수 — 결과 페이지 전체 본문 해시가 연속 2회 폴링(≥15초) 동일할 때만
    if primary and url:
        try:
            page = assist_page or fetch_page_markdown(url)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"뉴스 결과 페이지 읽기 실패: {str(err)[:120]}")
            page = ""
        if page:
            stable, _h = _news_check_stable(entry, now, page)
            if stable:
                if dry:
                    result["actions"].append({"type": "news_complete_plan", "key": key, "url": url})
                else:
                    _news_handle_result(db, key, entry, url, page, now, result, status)
                return

    # ④ ready_at 없이 마감을 넘김 → timeout skipped
    if not entry.get("ready_at") and now >= deadline:
        if dry:
            result["actions"].append({"type": "news_timeout_plan", "key": key})
        else:
            _news_skip(db, entry, "timeout", now, result, url=url)
        return
    # ⑤ ready_at 이 있는데 해시 안정이 ready_at + 10분까지 확인되지 않음 → invalid_result(unstable_page)
    ready_at = _parse_dt(entry.get("ready_at"))
    if ready_at and now >= ready_at + timedelta(minutes=10):
        if dry:
            result["actions"].append({"type": "news_unstable_plan", "key": key})
        else:
            _news_skip(db, entry, "invalid_result: unstable_page", now, result, url=url)


def _check_news_late_replies(db, seen, now, result):
    """skipped 마감된 뉴스 엔트리의 늦은 완료 — 기록만(late_reply) · 슬롯 0 · 알림 0."""
    pending = [(k, v) for k, v in (seen or {}).items()
               if isinstance(v, dict) and v.get("kind") == "news"
               and v.get("state") in ("skipped", "timeout") and not v.get("late_recorded")]
    if not pending:
        return
    try:
        table_rows = notion_list_rows()
    except Exception as err:  # noqa: BLE001
        log("WARN", f"뉴스 늦은 답 표 조회 실패: {str(err)[:120]}")
        return
    for key, entry in pending:
        row = None
        block_id = str(entry.get("block_id") or "")
        if block_id:
            row = next((c for c in table_rows if _row_id(c) == block_id), None)
        if row is None:
            row = find_row_by_key(table_rows, key)
        if row is None:
            continue
        texts = _row_texts(row)
        status = texts[2].strip() if len(texts) > 2 else ""
        if status != "완료":
            continue
        url = _extract_url(texts[5].strip() if len(texts) > 5 else "")
        try:
            from mw_news_handoff import record_late_reply
            record_late_reply(db, entry, url, now)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"뉴스 늦은 답 기록 실패 {key}: {str(err)[:120]}")
            continue
        entry["late_recorded"] = True
        entry["late_url"] = url
        entry["late_at"] = _iso(now)
        result["news_late"].append(key)
        result["actions"].append({"type": "news_late_reply", "key": key, "url": url})


def _sweep_news_stale_slots(db, seen, now, result):
    """state=="slot" 인데 슬롯 날짜가 지났고 schedule_runs 행이 없으면(개발 모드 등) → skipped(slot_not_run) + 알림 1회."""
    today = now.date().isoformat()
    for key, entry in (seen or {}).items():
        if not (isinstance(entry, dict) and entry.get("kind") == "news" and entry.get("state") == "slot"):
            continue
        if entry.get("slot_settled"):
            continue
        slot_key = str(entry.get("news_slot_key") or "")
        if not slot_key:
            continue
        slot_date = str(entry.get("slot_date") or entry.get("done_at") or "")[:10]
        if not slot_date or slot_date >= today:
            continue
        try:
            rows = _q_rows(db, "select 1 as x from public.schedule_runs where slot_key = " + lit(slot_key)
                           + " and run_date = " + lit(slot_date) + "::date limit 1")
        except Exception as err:  # noqa: BLE001
            log("WARN", f"뉴스 스테일 슬롯 조회 실패 {slot_key}: {str(err)[:120]}")
            continue
        if rows:
            entry["slot_settled"] = True
            continue
        try:
            from mw_news_handoff import mark_skipped
            mark_skipped(db, entry, "slot_not_run", now)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"뉴스 스테일 슬롯 마감 실패 {slot_key}: {str(err)[:120]}")
            continue
        entry["state"] = "skipped"
        entry["slot_settled"] = True
        entry["skip_reason"] = "slot_not_run"
        result["news_skipped"].append(key)
        result["actions"].append({"type": "news_stale_slot", "key": key, "slot_key": slot_key})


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
                item = _src_payload(row, now, db)
                if item:
                    candidates.append(item)
        if _on_news():   # news 는 CABINET_MODE·소싱 게이트와 무관 — 상시 감지
            for row in fetch_news_tasks(db) or []:
                item = _news_payload(row, now)
                if item:
                    candidates.append(item)
        if _on_review():
            for row in fetch_review_tasks(db) or []:
                item = _review_payload(row, now)
                if item:
                    candidates.append(item)
        if _on_restock():
            for row in fetch_restock_tasks(db) or []:
                item = _restock_payload(row, now)
                if item:
                    candidates.append(item)
        if _on_evict():
            for row in fetch_evict_tasks(db) or []:
                item = _evict_payload(row, now)
                if item:
                    candidates.append(item)

        result = {
            "ok": True, "disabled": False, "dry": bool(dry), "baseline": False,
            "detected": [c["key"] for c in candidates], "new": [], "sent": [],
            "completed": [], "timeouts": [], "queue": None,
            "queue_owner": bool(state.get("queue_owner")), "actions": [],
            "evict_completed": [], "evict_timeout": [], "evict_invalid": [],
            "evict_apply_error": [], "evict_late": [], "evict_recalled": [], "evict_swept": [],
            "news_slot": [], "news_skipped": [], "news_late": [], "news_recalled": [], "news_swept": [],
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
                if entry.get("kind") == "news":
                    _news_open_tick(db, key, entry, row, now, result, dry)
                    continue
                if row is not None:
                    texts = _row_texts(row)
                    status = texts[2].strip() if len(texts) > 2 else ""
                    link_text = texts[5].strip() if len(texts) > 5 else ""
                    url = _extract_url(link_text)
                    if status == "완료":
                        if entry.get("kind") == "evict":
                            _handle_evict_completion(db, key, entry, url, now, result, dry)
                            continue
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
                            elif entry.get("kind") == "restock":
                                _record_review_result(db, entry, url, summary, now, mode="muse_restock")
                                body = (f"✅ [뮤즈 캐비넷 재입고 완료] {entry.get('task_no')} · {entry.get('title')} · "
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
                if entry.get("kind") == "evict":
                    _evict_open_tick(db, key, entry, now, result, dry)
                    continue
                if _is_timeout(entry, now, ttl):
                    result["timeouts"].append(key)
                    if dry:
                        result["actions"].append({"type": "timeout_plan", "key": key})
                    else:
                        if entry.get("slot_key"):
                            _update_timeout_detail(db, entry, now)
                        kind = entry.get("kind") or ""
                        is_muse = kind in ("review", "restock")
                        label = ("뮤즈 캐비넷 재입고 지연" if kind == "restock"
                                 else ("뮤즈 개발 검토 지연" if is_muse else "모아 지연"))
                        insert_reply(db, "ruda",
                                     f"⚠️ [{label}] {entry.get('task_no')} · {entry.get('title')} — {ttl}분 안에 완료되지 않았습니다.",
                                     (_review_task_id(entry) or None) if is_muse else None)
                        entry["state"] = "timeout"
                        entry["notified"] = True
                        entry["timeout_at"] = _iso(now)
                        result["actions"].append({"type": "timeout", "key": key})

        if not dry and _on_evict():
            try:
                _check_evict_late_replies(db, seen, now, result)
            except Exception as err:  # noqa: BLE001
                log("WARN", f"퇴출 평가 늦은 답 확인 실패: {str(err)[:120]}")
            try:
                swept = sweep_evict_undetected(db, now)
                if swept:
                    result["evict_swept"] = swept
            except Exception as err:  # noqa: BLE001
                log("WARN", f"퇴출 미감지 sweep 실패: {str(err)[:120]}")
        if not dry and _on_news():
            try:
                _check_news_late_replies(db, seen, now, result)
            except Exception as err:  # noqa: BLE001
                log("WARN", f"뉴스 늦은 답 확인 실패: {str(err)[:120]}")
            try:
                swept = sweep_undetected(db, now)
                if swept:
                    result["news_swept"] = swept
            except Exception as err:  # noqa: BLE001
                log("WARN", f"뉴스 미감지 sweep 실패: {str(err)[:120]}")
            try:
                _sweep_news_stale_slots(db, seen, now, result)
            except Exception as err:  # noqa: BLE001
                log("WARN", f"뉴스 스테일 슬롯 정리 실패: {str(err)[:120]}")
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
