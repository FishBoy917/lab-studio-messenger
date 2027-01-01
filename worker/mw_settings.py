# -*- coding: utf-8 -*-
"""mw_settings.py — 관제실 세팅값(public.lab_settings) 읽기 전용 로더 (2026-12-20)

· public.lab_settings(key text primary key, value jsonb, updated_at timestamptz, updated_by text)
  테이블이 아직 없거나(SELECT 실패) 행이 없으면 호출자가 준 default 를 그대로 돌려준다.
· 60초 TTL 캐시 — 워커 루틴 tick 안에서 만료 시 1회만 조회한다(재기동 불필요).
· 비밀값(API 키·토큰)은 이 테이블에 넣지 않는다.
· 2026-12-26 P2: 게시 스위치 post.switches — '수동 승인(off·기본) ↔ 자동 승인(on)' 전환 스위치. 값 모양 {"v": 2, "video": bool, "sns": bool} (v 없음·1단계 값 → 수동).
· 2026-12-30 PPAUSE: 일반 상품 제휴 Threads 게시 일시 중지 스위치 sns.product_pause — {"v": 1, "paused": true} 이면
  일반 상품(내수·직구)의 Threads 상품 광고·[홍보 후속] 초안을 막는다(전단지·일상·정보·유튜브는 그대로).
  2027-01-01 PRA: 쇼핑 2채널 Instagram 릴스는 이 스위치와 무관하게 계속 게시한다(tick_instagram_reels 는 스위치를 보지 않는다).
  되돌리기 = lab_settings 값만 {"v": 1, "paused": false} 로 바꾸면 된다(코드 변경 0 · 최대 60초 캐시 뒤 적용).

연결: mw_routine_handlers.handle_news(news.channels · news.max_per_run)
      mw_sourcing_agent / mw_routine_handlers.handle_pre_source(sourcing.categories)
      mw_a1_followup(영상 게시 스위치) · mw_sns_post(SNS 게시 스위치 · 상품 제휴 일시 중지 스위치)
      mw_sns(run_promo · process_promo_followups) — 상품 제휴 일시 중지 스위치(Threads 전용 · Instagram 릴스는 2027-01-01 PRA 로 분리)
"""

import json
import time

from mw_core import log

CACHE_TTL_S = 60
POST_SWITCH_KEY = "post.switches"
POST_SWITCH_V = 2          # 2026-12-26 P2 — 스위치 값 버전(2 = 수동↔자동 전환 스위치 · 없으면 수동으로 읽는다)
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
    """게시 스위치(post.switches[name]) 상태 — 'on'(자동) | 'off'(수동) | 'unknown'(못 읽음).

    2026-12-26 P2(2단계) — 이 스위치는 '멈춤'이 아니라 '수동 승인(off·기본) ↔ 자동 승인(on)' 전환 스위치다.
    · 읽기 성공 + 키·값 없음(기본) → 'off' (수동 승인 — 대표님이 승인한 것만 업로드·게시)
    · 읽기 성공 + {"v": 2, name: true} → 'on' (자동 — 검수 PASS·게이트 통과 pending 을 대표 승인 없이 승인·게시)
    · false·이름 누락·v 없음(1단계 CS 값)·이상한 값·깨진 값 → 'off' (수동 · fail-safe)
    · 읽지 못함(DB 오류·응답 이상·db 없음) → 'unknown' (호출자는 수동과 같게 본다 — 자동 승인 안 함)
    """
    _load_all(db)
    if not _cache.get("ok"):
        return "unknown"
    raw = (_cache.get("items") or {}).get(POST_SWITCH_KEY)
    if raw is None:
        return "off"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001 - 깨진 값 → 수동
            return "off"
    if not isinstance(raw, dict) or raw.get("v") != POST_SWITCH_V:
        return "off"                       # 1단계(CS) 값·모르는 모양 → 수동으로 읽는다(자동으로 튀지 않게)
    return "on" if raw.get(name) is True else "off"


def post_switch(db, name: str) -> bool:
    """자동 게시 스위치가 켜졌는가(자동 모드) — 'on' 만 True. 'off'(수동)·'unknown'(못 읽음) 은 False.

    True 일 때만 워커가 검수 PASS·게이트 통과 pending 건을 대표 승인 없이 자동 승인한다.
    대표가 직접 승인한 건의 업로드·게시는 이 값과 무관하게(수동 모드에서도) 그대로 진행한다.
    """
    return post_switch_state(db, name) == "on"


# ---------------------------------------------------------------- 2026-12-30 PPAUSE — 일반 상품 제휴 Threads 게시 일시 중지 스위치
PRODUCT_PAUSE_KEY = "sns.product_pause"   # lab_settings — {"v":1,"paused":true} 일 때만 일반 상품 제휴 Threads 게시 중지(Instagram 릴스는 2027-01-01 PRA 로 무관)
PRODUCT_PAUSE_V = 1


def product_sns_pause_state(db) -> str:
    """일반 상품 제휴(내수·직구 유튜브 상품 promo) Threads 게시 중지 스위치 상태 — 'paused' | 'active' | 'unknown'.
    (2027-01-01 PRA — Threads 경로 mw_sns·mw_sns_post 만 본다 · Instagram 릴스는 이 스위치와 무관하게 계속 게시)

    2026-12-30 PPAUSE — 대표님 지시("상품 제휴건은 일단 sns 게시하지 않고 전단지만 게시"):
    · 읽기 성공 + 키·행 없음(기본) → 'active' (기존처럼 게시)
    · 읽기 성공 + {"v": 1, "paused": true} → 'paused' (일반 상품 제휴 Threads 게시 중지)
    · 읽기 성공 + {"v": 1, "paused": false} → 'active' (재개 — 1줄로 되돌리기)
    · 읽지 못함(DB 오류·응답 이상·db 없음) → 'unknown' · 깨진 값·모르는 모양(v 없음 등)·paused 비bool 이상값 → 'unknown'
      (호출자는 'unknown' 도 중지로 본다 — fail-closed: 스위치를 확인 못 하면 상품 광고를 올리지 않는다)
    """
    _load_all(db)
    if not _cache.get("ok"):
        return "unknown"
    raw = (_cache.get("items") or {}).get(PRODUCT_PAUSE_KEY)
    if raw is None:
        return "active"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001 - 깨진 값 → 확인 못 함(중지 쪽으로)
            return "unknown"
    if not isinstance(raw, dict) or raw.get("v") != PRODUCT_PAUSE_V:
        return "unknown"
    paused = raw.get("paused")
    if paused is True:
        return "paused"
    if paused is False:
        return "active"
    return "unknown"      # 2026-12-30 v1.1 — 비bool 이상값(문자열 'true'·1 등) = 확인 못 함 → 중지 쪽(fail-closed)


def product_sns_paused(db) -> bool:
    """일반 상품 제휴 Threads 게시가 지금 중지 상태인가 — 'active' 만 False(게시) · 'paused'·'unknown' 은 True(중지 · fail-closed)."""
    return product_sns_pause_state(db) != "active"


def clear_cache() -> None:
    """테스트·강제 갱신용 캐시 비우기."""
    _cache["at"] = 0.0
    _cache["items"] = {}
    _cache["ok"] = False
