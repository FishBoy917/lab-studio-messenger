# -*- coding: utf-8 -*-
"""mw_channel_guidance.py — 채널별 제작 지침 버전 관리 (2026-12-23 · 퇴출 영상 뮤즈 평가 반영 G2).

무엇을 하나
- public.channel_guidance(채널별 지침 버전) 읽기·주입 텍스트(hint)·뮤즈 결과 JSON 검증·새 버전/롤백 호출·CLI.
- 새 버전과 롤백은 DB 함수(public.channel_guidance_new_version · public.channel_guidance_rollback)를
  한 번 호출한다 — 한 트랜잭션 + 채널별 advisory lock + version=max+1 함수 내부 계산(파이썬에서 미리 계산하지 않음).
- 스위치 EVICT_FEEDBACK_ENABLED(.env, 기본 0) 가 꺼져 있으면 active()=None · hint()="" (주입 0).

연결
- mw_evict_meeting.enqueue_evict_eval (G3) → enabled() · active()
- mw_moa_trigger (G4) → parse_result_text() · apply_muse_result() · InvalidResult
- mw_routine_handlers.handle_news (G5) · mw_a1_producer.produce_video (G6) ·
  mw_a1_meeting.run_production_meeting (G7) · mw_sourcing_agent.run_sourcing_task (G8) → hint()
- CLI: python worker/mw_channel_guidance.py list [--channel ch] | active <ch> | rollback --channel ch --to N --reason "…"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime

from mw_core import DB, KST, lit, load_env, log

CHANNELS = ("comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak")
CHANNEL_NAMES = {
    "comma": "쉼표의자리", "commafinds": "쉼표 직구템", "vector": "벡터 라이더 랩",
    "lighthouse": "등대지기", "gakkeum": "가끔,상추", "nyunkkambbak": "눈깜빡",
}
SCOPES = ("topic", "script", "meeting")
SCOPE_LABELS = {"topic": "주제", "script": "대본", "meeting": "회의"}
HINT_MAX = 240              # 주입 텍스트(머리말 포함) 총 길이 상한
ACTION_MAX = 120            # 지침 action 최대 길이 (8~120)
WHY_MAX = 120               # why_new·evidence 초과분 절단 상한
EVIDENCE_MAX = 120
MAX_NEW_PER_CHANNEL = 3     # 채널당 신규 지침 최대 3개
MAX_ITEMS = 5               # 활성 스냅샷 최대 5개 (넘으면 가장 오래된 항목부터 제외)
CACHE_TTL_S = 60            # active() 캐시 TTL(초)

# 편집 수치 어휘 — 강한 어휘는 숫자 없이도, 약한 어휘는 숫자 조합일 때만 edit 후보로 본다.
_EDIT_STRONG_RE = re.compile(r"줌인|줌|zoom|배율|컷\s*편집|컷\s*속도|배속|장면\s*전환|전환\s*속도", re.I)
_EDIT_WEAK_RE = re.compile(r"전환|확대|프레임|컷")
_NUM_RE = re.compile(r"\d")

# 채널 하드 규칙을 뒤집는 명백한 문구 — 지침으로 쌓지 않는다(하드 검증은 코드가 따로 한다).
CONFLICT_PATTERNS = (
    "길이 늘려", "길이 줄여", "길이 늘리", "길이 줄이",
    "35초", "58초", "30초", "40초", "60초",
    "구독 안내 빼", "구독 안내 제거", "구독 빼", "구독 안내 금지",
    "숫자 빼", "숫자 제거", "숫자를 빼", "금지 무시", "규칙 무시",
)

_cache = {"at": 0.0, "items": {}}


class InvalidResult(ValueError):
    """뮤즈 결과 payload 전체가 무효(invalid_result) — 새 버전 0. 항목 단위 drop과 구분한다."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or str(code or "invalid"))
        self.code = str(code or "invalid")


def enabled() -> bool:
    """스위치 EVICT_FEEDBACK_ENABLED — 1/true/yes/on 이면 켜짐(기본 0)."""
    return str(os.environ.get("EVICT_FEEDBACK_ENABLED", "0") or "").strip().lower() in ("1", "true", "yes", "on")


def clear_cache() -> None:
    """지침 캐시 비우기 — 쓰기 직후·테스트용."""
    _cache["at"] = 0.0
    _cache["items"] = {}


def _rows(data):
    """db.q 결과 → 행 목록(json_agg rows 래퍼와 직접 목록 모두 허용)."""
    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if not isinstance(data, list):
        return []
    if data and isinstance(data[0], dict) and "rows" in data[0] and set(data[0].keys()) <= {"rows"}:
        val = data[0].get("rows")
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except ValueError:
                val = []
        return val if isinstance(val, list) else []
    return data


def _fetch_active(db, channel: str):
    """DB에서 활성 지침 1행(캐시 없이) — 없으면 None."""
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select id::text as id, channel, version, items, evidence, active, "
           "applied_at::text as applied_at, superseded_at::text as superseded_at, "
           "rolled_back_at::text as rolled_back_at, note, created_by, created_at::text as created_at "
           "from public.channel_guidance where channel = " + lit(channel) + " and active limit 1) x")
    try:
        rows = _rows(db.q(sql))
    except Exception as error:  # noqa: BLE001
        log("WARN", f"채널 지침 조회 실패({channel}): {str(error)[:120]}")
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else None


def active(db, channel: str):
    """채널의 현재 활성 지침 행(dict) — 없으면 None. 스위치 OFF면 항상 None. 60초 TTL 캐시."""
    ch = str(channel or "").strip()
    if not ch or not enabled():
        return None
    now_ts = time.time()
    if (now_ts - float(_cache.get("at") or 0.0)) >= CACHE_TTL_S:
        _cache["at"] = now_ts
        _cache["items"] = {}
    cache = _cache["items"]
    if ch in cache:
        return cache[ch]
    row = _fetch_active(db, ch)
    cache[ch] = row
    return row


def hint(db, channel: str, scopes=("topic", "script", "meeting")) -> str:
    """활성 지침 중 scopes 항목의 action만 — 최신 항목 우선(역순) · 머리말 포함 HINT_MAX(240)자 상한.

    - 스위치 OFF·활성 없음·해당 scope 없음 → "" (프롬프트 원문이 한 글자도 바뀌지 않는다).
    - 상한을 넘는 항목은 건너뛰고 남은 오래된 항목 수만 `… 외 N개`로 표기(문장 중간 절단 금지).
    """
    if not enabled():
        return ""
    row = active(db, channel)
    if not isinstance(row, dict):
        return ""
    scope_set = set(str(s) for s in (scopes or ()))
    items = row.get("items") if isinstance(row.get("items"), list) else []
    picked = [it for it in items if isinstance(it, dict)
              and str(it.get("scope") or "") in scope_set and str(it.get("action") or "").strip()]
    if not picked:
        return ""
    version = int(row.get("version") or 0)
    applied = str(row.get("applied_at") or "")[:10]
    head = f"[채널 지침 v{version} · {applied} 적용]"
    chosen, skipped = [], 0
    total_len = len(head)
    for it in reversed(picked):            # 최신 항목부터(역순) — 표시 순서도 최신순
        label = SCOPE_LABELS.get(str(it.get("scope") or ""), str(it.get("scope") or ""))
        piece = f" · ({label}) {str(it.get('action') or '').strip()}"
        if total_len + len(piece) <= HINT_MAX:
            chosen.append(piece)
            total_len += len(piece)
        else:
            skipped += 1
    if not chosen:
        return ""
    text = head + "".join(chosen)
    if skipped:
        suffix = f" … 외 {skipped}개"
        while chosen and len(text) + len(suffix) > HINT_MAX:
            chosen.pop()
            skipped += 1
            suffix = f" … 외 {skipped}개"
            text = head + "".join(chosen)
        if len(text) + len(suffix) <= HINT_MAX:
            text += suffix
    return text


def _banned_actions():
    """mw_evict_meeting.BANNED_ACTIONS — 함수 안 지연 import(모듈 부하 없음)."""
    try:
        from mw_evict_meeting import BANNED_ACTIONS
        return tuple(str(x) for x in BANNED_ACTIONS)
    except Exception:  # noqa: BLE001
        return ()


def _is_edit_like(text: str) -> bool:
    """편집 수치 어휘 판정 — 강한 어휘는 숫자 없이도, 약한 어휘는 숫자 조합일 때만. '전환율'은 예외."""
    t = str(text or "")
    t = re.sub(r"전환\s*율", "", t)        # '전환율'은 편집 어휘로 보지 않는다(예: 클릭 전환율 2배)
    if _EDIT_STRONG_RE.search(t):
        return True
    if _EDIT_WEAK_RE.search(t) and _NUM_RE.search(t):
        return True
    return False


def _text(value, limit=None) -> str:
    s = str(value if value is not None else "").strip()
    if limit is not None and len(s) > limit:
        s = s[:limit]
    return s


def validate_result(payload, evicted_channels, evicted_video_ids, current_items_by_channel,
                    expected_task_id: str = "", expected_run_date: str = "") -> dict:
    """뮤즈 결과 JSON 검증 — payload 전체 invalid 와 항목 단위 drop 을 구분해 돌려준다.

    반환 {invalid, error, channels:{ch:{guidance,diagnosis,edit,already_applied_skipped}}, dropped:[{action,reason}]}
    """
    out = {"invalid": False, "error": "", "channels": {}, "dropped": []}
    if not isinstance(payload, dict):
        out["invalid"] = True
        out["error"] = "bad_payload"
        return out
    if expected_task_id and str(payload.get("task_id") or "") != str(expected_task_id):
        out["invalid"] = True
        out["error"] = "task_id_mismatch"
        return out
    if expected_run_date and str(payload.get("run_date") or "") != str(expected_run_date):
        out["invalid"] = True
        out["error"] = "run_date_mismatch"
        return out
    channels_obj = payload.get("channels")
    if not isinstance(channels_obj, dict):
        out["invalid"] = True
        out["error"] = "channels_not_object"
        return out

    known_channels = set(CHANNELS)
    ev_channels = set(str(x) for x in (evicted_channels or []) if str(x or "").strip())
    ev_videos = set(str(x) for x in (evicted_video_ids or []) if str(x or "").strip())
    cur_map = current_items_by_channel if isinstance(current_items_by_channel, dict) else {}
    banned = _banned_actions()
    dropped = out["dropped"]

    for ch_raw, ch_obj in channels_obj.items():
        ch = str(ch_raw or "").strip()
        if ch not in known_channels:
            dropped.append({"action": ch[:80] or "(빈 채널)", "reason": "unknown_channel"})
            continue
        if ch not in ev_channels:
            dropped.append({"action": ch[:80] or "(빈 채널)", "reason": "bad_channel"})
            continue
        item_obj = ch_obj if isinstance(ch_obj, dict) else {}
        slot = out["channels"].setdefault(ch, {"guidance": [], "diagnosis": [], "edit": [], "already_applied_skipped": []})

        for d in (item_obj.get("diagnosis") or []):
            if not isinstance(d, dict):
                continue
            vid = str(d.get("video_id") or "").strip()
            diagnosis = _text(d.get("diagnosis"), 400)
            if not vid or vid not in ev_videos:
                dropped.append({"action": (vid or diagnosis or "(진단)")[:80], "reason": "bad_video_id"})
                continue
            if diagnosis:
                slot["diagnosis"].append({"video_id": vid, "diagnosis": diagnosis})

        for x in (item_obj.get("already_applied_skipped") or [])[:10]:
            t = _text(x, 120)
            if t:
                slot["already_applied_skipped"].append(t)

        for e in (item_obj.get("edit") or []):
            if not isinstance(e, dict):
                continue
            act = _text(e.get("action"), 200)
            if act:
                slot["edit"].append({"channel": ch, "action": act,
                                     "why_new": _text(e.get("why_new"), WHY_MAX),
                                     "evidence": _text(e.get("evidence"), EVIDENCE_MAX)})

        cur_actions = [str(it.get("action") or "") for it in (cur_map.get(ch) or []) if isinstance(it, dict)]
        for g in (item_obj.get("guidance") or []):
            if not isinstance(g, dict):
                continue
            action = _text(g.get("action"))
            scope = str(g.get("scope") or "").strip().lower()
            vid = str(g.get("video_id") or "").strip()
            short = action[:80] or "(빈 항목)"
            if scope == "edit" or _is_edit_like(action):
                if action:
                    slot["edit"].append({"channel": ch, "action": action[:200],
                                         "why_new": _text(g.get("why_new"), WHY_MAX),
                                         "evidence": _text(g.get("evidence"), EVIDENCE_MAX)})
                dropped.append({"action": short, "reason": "edit_route"})
                continue
            if scope not in SCOPES:
                dropped.append({"action": short, "reason": "bad_scope"})
                continue
            if vid and vid not in ev_videos:
                dropped.append({"action": short, "reason": "bad_video_id"})
                continue
            if not action or len(action) < 8:
                dropped.append({"action": short, "reason": "too_short"})
                continue
            if len(action) > ACTION_MAX:
                dropped.append({"action": short, "reason": "too_long"})
                continue
            if any(w and w in action for w in banned):
                dropped.append({"action": short, "reason": "banned"})
                continue
            if any(p and p in action for p in CONFLICT_PATTERNS):
                dropped.append({"action": short, "reason": "conflict"})
                continue
            dup = any(action == a or action in a or a in action for a in cur_actions if a)
            dup = dup or any(action == x["action"] or action in x["action"] or x["action"] in action
                             for x in slot["guidance"])
            if dup:
                dropped.append({"action": short, "reason": "duplicate"})
                continue
            if len(slot["guidance"]) >= MAX_NEW_PER_CHANNEL:
                dropped.append({"action": short, "reason": "over_limit"})
                continue
            slot["guidance"].append({"scope": scope, "action": action,
                                     "why_new": _text(g.get("why_new"), WHY_MAX),
                                     "evidence": _text(g.get("evidence"), EVIDENCE_MAX),
                                     "video_id": vid or None})

    out["channels"] = {k: v for k, v in out["channels"].items()
                       if v["guidance"] or v["diagnosis"] or v["edit"] or v["already_applied_skipped"]}
    return out
