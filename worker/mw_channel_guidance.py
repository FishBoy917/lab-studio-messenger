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
    "lighthouse": "등대지기", "gakkeum": "오늘의 한 장", "nyunkkambbak": "눈깜빡",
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
def _json_arg(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False))


def _current_items_map(db, channels) -> dict:
    out = {}
    for ch in dict.fromkeys(str(c or "").strip() for c in (channels or []) if str(c or "").strip()):
        row = _fetch_active(db, ch)
        items = row.get("items") if isinstance(row, dict) else None
        out[ch] = list(items) if isinstance(items, list) else []
    return out


def apply_muse_result(db, payload, *, run_date: str, task_id: str, evicted: list,
                      task_no: str = "", result_url: str = "") -> dict:
    """뮤즈 결과 JSON → 채널별 검증 → 새 버전(DB 함수 1회 호출) · edit 후보 보관 · evidence.

    - payload 전체 무효(task_id/run_date 불일치·channels 비객체 등) → InvalidResult(새 버전 0).
    - 항목 단위 위반은 dropped로 남기고 나머지 정상 지침만 새 버전으로. 통과 0개면 no_change.
    - DB 오류는 잡지 않고 그대로 올린다(호출자 apply_fail 로 구분).
    """
    rd = str(run_date or "").strip()
    ev_list = [e for e in (evicted or []) if isinstance(e, dict)]
    ev_channels = list(dict.fromkeys(str(e.get("channel") or "").strip() for e in ev_list if str(e.get("channel") or "").strip()))
    ev_videos = [str(e.get("video_id") or "").strip() for e in ev_list if str(e.get("video_id") or "").strip()]
    cur_map = _current_items_map(db, ev_channels)
    validated = validate_result(payload, ev_channels, ev_videos, cur_map,
                                expected_task_id="evict-" + rd, expected_run_date=rd)
    if validated.get("invalid"):
        err = str(validated.get("error") or "invalid")
        raise InvalidResult(err, "invalid muse payload: " + err)

    vch = validated.get("channels") or {}
    dropped = list(validated.get("dropped") or [])
    channels_result, edit_candidates, muse_diagnosis, no_change = {}, [], [], []
    evicted_brief = [{"video_id": e.get("video_id"), "channel": e.get("channel"), "title": e.get("title"),
                      "views": e.get("views"), "duration_sec": e.get("duration_sec"), "d3": e.get("d3")}
                     for e in ev_list]

    for ch in ev_channels:
        slot = vch.get(ch) or {"guidance": [], "diagnosis": [], "edit": [], "already_applied_skipped": []}
        for ed in (slot.get("edit") or []):
            edit_candidates.append(ed)
        for d in (slot.get("diagnosis") or []):
            muse_diagnosis.append({"channel": ch, **d})
        new_items = slot.get("guidance") or []
        if not new_items:
            no_change.append(ch)
            continue
        merged = [it for it in (cur_map.get(ch) or []) if isinstance(it, dict)] + list(new_items)
        evicted_items = []
        while len(merged) > MAX_ITEMS:
            evicted_items.append(merged.pop(0))       # 가장 오래된 항목부터 제외
        for old in evicted_items:
            dropped.append({"action": str(old.get("action") or "")[:80], "reason": "max_items_evicted"})
        evidence_obj = {
            "run_date": rd, "task_id": str(task_id or ""), "task_no": str(task_no or ""),
            "result_url": str(result_url or ""), "evicted": evicted_brief,
            "muse_diagnosis": slot.get("diagnosis") or [], "edit_candidates": slot.get("edit") or [],
            "dropped": list(dropped), "applied_by": "muse_evict",
            "applied_at": datetime.now(KST).isoformat(timespec="seconds"),
        }
        sql = ("select * from public.channel_guidance_new_version(" + lit(ch) + ", " + _json_arg(merged)
               + "::jsonb, " + _json_arg(evidence_obj) + "::jsonb, " + lit("muse_evict") + ", " + lit("") + ")")
        rows = _rows(db.q(sql))
        ver = 0
        if rows and isinstance(rows[0], dict):
            ver = int(rows[0].get("version") or 0)
        channels_result[ch] = {"version": ver, "applied": len(new_items),
                               "dropped": len(evicted_items), "edit": len(slot.get("edit") or [])}
    if channels_result:
        clear_cache()
    return {"channels": channels_result, "no_change": no_change, "dropped": dropped,
            "edit_candidates": edit_candidates, "muse_diagnosis": muse_diagnosis, "evicted": evicted_brief}


def rollback(db, channel: str, to_version, reason: str = "") -> dict:
    """롤백 — DB 함수 public.channel_guidance_rollback 한 번 호출(한 트랜잭션). 행은 지우지 않는다.

    반환 {ok, noop?, from_version?, active_version?} / {ok:false, error:'version_not_found'}.
    """
    ch = str(channel or "").strip()
    try:
        to_ver = int(to_version)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_version", "channel": ch, "to_version": to_version}
    sql = ("select public.channel_guidance_rollback(" + lit(ch) + ", " + str(to_ver) + ", "
           + lit(str(reason or "")) + ") as result")
    rows = _rows(db.q(sql))
    out = {}
    if rows and isinstance(rows[0], dict):
        res = rows[0].get("result")
        if isinstance(res, str):
            try:
                res = json.loads(res)
            except ValueError:
                res = {}
        out = res if isinstance(res, dict) else {}
    clear_cache()
    return out or {"ok": False, "error": "no_result", "channel": ch, "to_version": to_ver}


_JSON_FENCE_RE = re.compile(r"```json\s*(.*?)```", re.S | re.I)
_FENCE_RE = re.compile(r"```[^\n]*\n\s*(\{.*?\})\s*```", re.S)


def parse_result_text(text) -> dict:
    """뮤즈 결과 페이지 본문 → JSON object. ```json 코드블록 우선, 없으면 첫 { ~ 마지막 }.

    코드블록 없음/파싱 실패/비객체 → InvalidResult (payload 전체 invalid_result).
    """
    t = str(text or "")
    raw = ""
    m = _JSON_FENCE_RE.search(t)
    if m and m.group(1).strip():
        raw = m.group(1).strip()
    if not raw:
        m = _FENCE_RE.search(t)
        if m:
            raw = m.group(1).strip()
    if not raw:
        start, end = t.find("{"), t.rfind("}")
        if start >= 0 and end > start:
            raw = t[start:end + 1]
    if not raw:
        raise InvalidResult("no_json", "JSON 코드블록 없음")
    try:
        obj = json.loads(raw)
    except ValueError as error:
        raise InvalidResult("parse_error", f"JSON 파싱 실패: {str(error)[:120]}") from None
    if not isinstance(obj, dict):
        raise InvalidResult("bad_payload", "JSON 최상위가 객체가 아님")
    return obj


def list_versions(db, channel: str = "") -> list:
    """버전 목록 요약 — CLI list 용."""
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select channel, version, active, applied_at::text as applied_at, "
           "coalesce(jsonb_array_length(items), 0) as items_count, note, created_by "
           "from public.channel_guidance " + (("where channel = " + lit(channel) + " ") if channel else "")
           + "order by channel, version) x")
    rows = _rows(db.q(sql))
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append({"channel": r.get("channel"), "version": int(r.get("version") or 0),
                        "active": bool(r.get("active")), "applied_at": str(r.get("applied_at") or "")[:10],
                        "items_count": r.get("items_count") or 0, "note": r.get("note") or "",
                        "created_by": r.get("created_by") or ""})
    return out


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default) or default).strip()


def _main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description="채널 지침 버전 관리 (public.channel_guidance)")
    sub = parser.add_subparsers(dest="cmd")
    p_list = sub.add_parser("list")
    p_list.add_argument("--channel", default="")
    p_act = sub.add_parser("active")
    p_act.add_argument("channel")
    p_rb = sub.add_parser("rollback")
    p_rb.add_argument("--channel", required=True)
    p_rb.add_argument("--to", type=int, required=True)
    p_rb.add_argument("--reason", default="")
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0
    load_env()
    db = DB(_env("LAB_REF", "odqxvjmllpmpbqgrdeyv"), _env("SUPABASE_PAT", ""))
    if args.cmd == "list":
        print(json.dumps(list_versions(db, args.channel), ensure_ascii=False))
        return 0
    if args.cmd == "active":
        row = _fetch_active(db, args.channel)
        version = int((row or {}).get("version") or 0)
        print(json.dumps({"channel": args.channel, "version": version, "active": row}, ensure_ascii=False, default=str))
        return 0
    if args.cmd == "rollback":
        print(json.dumps(rollback(db, args.channel, args.to, args.reason), ensure_ascii=False))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(_main())
