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
_RESTOCK_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and description like '%[CABINET_RESTOCK]%' "
    "and created_at>now()-interval '24 hours' "
    "order by created_at limit 20"
)

_EVICT_SQL = (
    "select id::text as id,title,coalesce(description,'') as description,status,created_at::text as created_at "
    "from public.tasks where assignee='모아' and status in ('pending','in_progress') "
    "and description like '%[MUSE_EVICT]%' and created_at>now()-interval '180 minutes' "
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


def fetch_restock_tasks(db):
    return _q_rows(db, _RESTOCK_SQL)


def fetch_evict_tasks(db):
    return _q_rows(db, _EVICT_SQL)


def _on_evict():
    return _env("EVICT_FEEDBACK_ENABLED", "0").lower() in ("1", "true", "yes", "on")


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
    origin = re.sub(r"^\[캐비넷 재입고\]\s*", "", str(row.get("title") or "").strip())
    desc = str(row.get("description") or "")
    title = f"[뮤즈 캐비넷 재입고] {origin[:80]}"
    # [CABINET_RESTOCK] JSON 줄은 절대 자르지 않는다(앞쪽에 그대로 두고, 사람용 본문만 1600자로 줄인다)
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
        "요청: 위 탈락 내역과 현재 대기 재고를 확인해, 🗄️ 뮤즈 상품 캐비넷에 대체품을 같은 통합 소싱 기준으로 "
        "소싱해 상태 '대기'로 입고해 주세요. 이미 탈락한 상품과 같은 상품(같은 제목·판매처 주소)은 30일 중복 규칙으로 "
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
                item = _src_payload(row, now, db)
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
