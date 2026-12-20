# -*- coding: utf-8 -*-
"""mw_settings.py — 관제실 세팅값(public.lab_settings) 읽기 전용 로더 (2026-12-20)

· public.lab_settings(key text primary key, value jsonb, updated_at timestamptz, updated_by text)
  테이블이 아직 없거나(SELECT 실패) 행이 없으면 호출자가 준 default 를 그대로 돌려준다.
· 60초 TTL 캐시 — 워커 루틴 tick 안에서 만료 시 1회만 조회한다(재기동 불필요).
· 비밀값(API 키·토큰)은 이 테이블에 넣지 않는다.

연결: mw_routine_handlers.handle_news(news.channels · news.max_per_run)
      mw_sourcing_agent / mw_routine_handlers.handle_pre_source(sourcing.categories)
"""
import json
import time

from mw_core import log

CACHE_TTL_S = 60
_cache = {"at": 0.0, "items": {}}


def _load_all(db) -> dict:
    now = time.time()
    if db is not None and (now - float(_cache.get("at") or 0.0)) < CACHE_TTL_S:
        return _cache.get("items") or {}
    items = {}
    if db is not None:
        try:
            rows = db.q("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows "
                        "from (select key, value from public.lab_settings) x")
            if isinstance(rows, list) and rows:
                data = rows[0].get("rows")
                if isinstance(data, str):
                    data = json.loads(data)
                for row in data or []:
                    if isinstance(row, dict) and row.get("key"):
                        items[str(row["key"])] = row.get("value")
        except Exception as error:  # noqa: BLE001 - 테이블 없음·권한 오류 등은 기본값 사용
            log("INFO", f"lab_settings 읽기 생략(코드 기본값 사용): {str(error)[:100]}")
            items = {}
    _cache["at"] = now
    _cache["items"] = items
    return items


def get_setting(db, key: str, default=None):
    """세팅값 1개 — 없으면 default. 60초 캐시."""
    items = _load_all(db)
    value = items.get(key)
    return default if value is None else value


def clear_cache() -> None:
    """테스트·강제 갱신용 캐시 비우기."""
    _cache["at"] = 0.0
    _cache["items"] = {}
