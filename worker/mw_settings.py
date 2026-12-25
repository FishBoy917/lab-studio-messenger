# -*- coding: utf-8 -*-
"""mw_settings.py — 관제실 세팅값(public.lab_settings) 읽기 전용 로더 (2026-12-20)

· public.lab_settings(key text primary key, value jsonb, updated_at timestamptz, updated_by text)
  테이블이 아직 없거나(SELECT 실패) 행이 없으면 호출자가 준 default 를 그대로 돌려준다.
· 60초 TTL 캐시 — 워커 루틴 tick 안에서 만료 시 1회만 조회한다(재기동 불필요).
· 비밀값(API 키·토큰)은 이 테이블에 넣지 않는다.
· 2026-12-26 CS: 게시 스위치 post.switches — post_switch() 는 읽지 못하면 막는 쪽(fail-closed).

연결: mw_routine_handlers.handle_news(news.channels · news.max_per_run)
      mw_sourcing_agent / mw_routine_handlers.handle_pre_source(sourcing.categories)
      mw_a1_followup(영상 게시 스위치) · mw_sns_post(SNS 게시 스위치)
"""
import json
import time

from mw_core import log

CACHE_TTL_S = 60
POST_SWITCH_KEY = "post.switches"
_cache = {"at": 0.0, "items": {}, "ok": False}


def _load_all(db) -> dict:
    now = time.time()
    if db is not None and (now - float(_cache.get("at") or 0.0)) < CACHE_TTL_S:
        return _cache.get("items") or {}
    items = {}
    ok = False
    if db is not None:
        try:
            rows = db.q("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows "
                        "from (select key, value from public.lab_settings) x")
            data = rows[0].get("rows") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, list):
                ok = True
                for row in data:
                    if isinstance(row, dict) and row.get("key"):
                        items[str(row["key"])] = row.get("value")
        except Exception as error:  # noqa: BLE001 - 테이블 없음·권한 오류 등은 기본값 사용
            log("INFO", f"lab_settings 읽기 생략(코드 기본값 사용): {str(error)[:100]}")
            items = {}
            ok = False
    _cache["at"] = now
    _cache["items"] = items
    _cache["ok"] = ok
    return items


def get_setting(db, key: str, default=None):
    """세팅값 1개 — 없으면 default. 60초 캐시."""
    items = _load_all(db)
    value = items.get(key)
    return default if value is None else value


def post_switch_state(db, name: str) -> str:
    """게시 스위치(post.switches[name]) 상태 — 'on' | 'off' | 'unknown'.

    · 읽기 성공 + 키·값 없음 → 'on' (지금처럼 게시 — 현행 유지 기본값)
    · 읽기 성공 + 값 true → 'on' · false → 'off' · true/false 외의 이상한 값·깨진 값 → 'off'
    · 읽지 못함(DB 오류·응답 이상·db 없음) → 'unknown' (호출자가 fail-closed 로 판단)
    """
    _load_all(db)
    if not _cache.get("ok"):
        return "unknown"
    raw = (_cache.get("items") or {}).get(POST_SWITCH_KEY)
    if raw is None:
        return "on"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001 - 깨진 값 → 꺼짐
            return "off"
    if not isinstance(raw, dict):
        return "off"
    value = raw.get(name)
    if value is None:
        return "on"
    return "on" if value is True else "off"


def post_switch(db, name: str) -> bool:
    """게시 스위치 켜짐 여부 — 'on' 만 True. 'off'·'unknown'(못 읽음) 은 False(fail-closed).

    새 업로드·SNS 게시·고정댓글처럼 막아도 돌이키기 쉬운(안 한 것) 게시를 막는 쪽에 쓴다.
    이미 건 예약 공개 보류·재개는 post_switch_state() 로 'off'/'on' 일 때만 손대고, 'unknown' 이면 건드리지 않는다.
    """
    return post_switch_state(db, name) == "on"


def clear_cache() -> None:
    """테스트·강제 갱신용 캐시 비우기."""
    _cache["at"] = 0.0
    _cache["items"] = {}
    _cache["ok"] = False
