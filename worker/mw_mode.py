# -*- coding: utf-8 -*-
"""mw_mode.py — 전산팀 개발 의뢰 건수 기반 자동 개발/운영 모드 전환 + 상태 노출 (2026-12-22)

대표님 확정안(notes/auto-dev-mode-switch-memo.md):
  · 기준: public.tasks 의 전산팀(로기·코디&프리랜서) **활성(pending/in_progress) 개발 의뢰 수**
    — 담당이 전산팀이거나 제목이 [개발]/[패치] 로 시작하는 태스크.
  · 개발 모드 진입: 활성 개발 의뢰가 1건 이상 → 루틴(제작·업로드·일상 자동 실행·긴급 소싱) 일시 중지.
    단, 사내 메신저 답장(messenger_worker)과 뮤즈 트리거(mw_moa_trigger)는 두 모드 모두 계속 돈다.
  · 운영 모드 복귀: 활성 개발 의뢰 0건이 COOLDOWN(기본 180초) 연속 유지되면 자동 복귀.
  · 수동 오버라이드: .env 의 MODE_OVERRIDE=dev|prod 가 자동 전환보다 우선(auto·빈 값이면 자동).
    (레거시 ROUTINE_PAUSED=1 은 MODE_OVERRIDE 미지정 시 '수동 개발 모드'로 본다.)
  · 무한 재기동 방지: 워커 프로세스 재기동 없이 런타임 플래그(routines_paused())로 즉시 토글.
  · 상태 노출: public.lab_settings(key='system_mode') 에 모드·활성 건수·마지막 전환 시각을
    **값이 바뀔 때만** 기록한다 — 관제실 최상단 3상태 배지가 추가 고부하 폴링 없이 바로 읽는다.
  · DB-CUT: 활성 건수 집계는 COUNT_TTL(기본 30초) 캐시로 1회만 조회하고, 조회 실패 시 직전 값을 유지한다.

연결: messenger_worker.main → mw_routines.start_loop → mw_mode.start_loop(db)
      mw_routines._loop / _emergency_loop → mw_mode.routines_paused()
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime

from mw_core import KST, lit, log

SETTING_KEY = "system_mode"
DEFAULT_COOLDOWN_SECONDS = 180     # 활성 개발 의뢰 0건이 이만큼 연속 유지되면 운영 모드 복귀
DEFAULT_COUNT_TTL_SECONDS = 30     # 활성 건수 집계 최소 간격(DB-CUT)
DEFAULT_LOOP_INTERVAL_SECONDS = 20 # 자동 전환 점검 스레드 주기

# 전산팀 담당 표기(rogi_runner.TEAM_ASSIGNEES_SQL 과 같은 기준) + 제목 [개발]/[패치]
DEV_ASSIGNEES_SQL = "('로기', 'rogi', 'Rogi', '코디', '코디&프리랜서', 'cody', 'Cody')"

ACTIVE_DEV_COUNT_SQL = f"""
select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
  select count(*)::int as n
  from public.tasks t
  where t.status in ('pending', 'in_progress')
    and (
      t.assignee in {DEV_ASSIGNEES_SQL}
      or t.title like '[개발]%'
      or t.title like '[패치]%'
    )
) x
"""

STORED_MODE_SQL = (
    "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
    "select value from public.lab_settings where key = " + lit(SETTING_KEY) + " limit 1) x"
)

_LOCK = threading.RLock()


def _fresh_state() -> dict:
    return {
        "mode": None,           # None(미초기화) | 'dev' | 'prod'
        "active_count": 0,      # 활성 개발 의뢰 건수
        "source": "auto",       # 'auto' | 'manual'
        "override": "auto",     # 'auto' | 'dev' | 'prod'
        "switched_at": "",      # 마지막 모드 전환 시각 (KST ISO)
        "last_from": "",        # 직전 모드 ('dev' | 'prod' | '')
        "zero_since": None,     # 개발 모드에서 활성 0건이 된 첫 시각 (epoch sec)
        "count_at": None,       # 마지막 활성 건수 조회 시각 (epoch sec)
        "written_sig": None,    # 마지막 DB 기록 서명 — 같으면 다시 쓰지 않는다
        "stored_loaded": False, # 재기동 직후 저장된 system_mode 이력 복원 여부
    }


_state: dict = _fresh_state()
_loop_state: dict = {"thread": None}


# ---------------------------------------------------------------- 작은 도우미
def _env_float(name: str, default: float, minimum: float = 1.0) -> float:
    try:
        value = float(str(os.environ.get(name, "") or "").strip() or default)
    except ValueError:
        return float(default)
    return max(minimum, value)


def cooldown_seconds() -> float:
    return _env_float("AUTO_MODE_COOLDOWN", DEFAULT_COOLDOWN_SECONDS, 1.0)


def count_ttl_seconds() -> float:
    return _env_float("AUTO_MODE_COUNT_TTL", DEFAULT_COUNT_TTL_SECONDS, 5.0)


def loop_interval_seconds() -> float:
    return _env_float("AUTO_MODE_POLL", DEFAULT_LOOP_INTERVAL_SECONDS, 5.0)


def _env_override() -> str:
    """수동 오버라이드 — MODE_OVERRIDE=dev|prod 가 최우선, 없으면 레거시 ROUTINE_PAUSED=1 을 수동 개발로 본다."""
    raw = str(os.environ.get("MODE_OVERRIDE", "") or "").strip().lower()
    if raw in ("dev", "prod"):
        return raw
    if str(os.environ.get("ROUTINE_PAUSED", "0") or "0").strip().lower() in ("1", "true", "yes", "on"):
        return "dev"
    return "auto"


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows") if isinstance(data[0], dict) else None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _now_iso(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), KST).isoformat(timespec="seconds")


def _iso_epoch(text) -> float | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _sig(payload: dict) -> str:
    """DB 기록 서명 — 모드·활성 건수·전환 방식·마지막 전환 시각 중 하나라도 바뀔 때만 기록한다."""
    return json.dumps({k: payload.get(k) for k in ("mode", "active_count", "source", "switched_at")},
                      ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------- 활성 개발 의뢰 집계
def count_active_dev(db) -> int:
    """전산팀(로기·코디&프리랜서) 활성(pending·in_progress) 개발 의뢰 건수."""
    rows = _rows(db, ACTIVE_DEV_COUNT_SQL)
    try:
        return max(0, int((rows[0] if rows else {}).get("n") or 0))
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- 저장 상태(재기동 이어받기)
def load_stored_mode(db) -> bool:
    """워커 재기동 직후 — lab_settings['system_mode'] 에 저장된 마지막 모드·전환 시각을 이어받는다."""
    try:
        rows = _rows(db, STORED_MODE_SQL)
    except Exception as error:  # noqa: BLE001 - 테이블 없음·권한 오류 등은 초기화로 진행
        log("INFO", f"system_mode 이력 읽기 생략: {str(error)[:100]}")
        return False
    if not rows:
        return False
    value = rows[0].get("value")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return False
    if not isinstance(value, dict) or value.get("mode") not in ("dev", "prod"):
        return False
    _state["mode"] = value.get("mode")
    try:
        _state["active_count"] = max(0, int(value.get("active_count") or 0))
    except (TypeError, ValueError):
        _state["active_count"] = 0
    _state["source"] = value.get("source") if value.get("source") in ("auto", "manual") else "auto"
    _state["switched_at"] = str(value.get("switched_at") or "")
    _state["last_from"] = str(value.get("last_from") or "")
    zero_epoch = _iso_epoch(value.get("zero_since"))
    _state["zero_since"] = zero_epoch
    _state["written_sig"] = _sig(value)
    return True


# ---------------------------------------------------------------- 상태 노출(lab_settings)
def _payload(now: float, cooldown: float) -> dict:
    zero_since = _state.get("zero_since")
    next_prod_at = None
    if _state["mode"] == "dev" and _state["source"] == "auto" and zero_since is not None:
        next_prod_at = _now_iso(float(zero_since) + cooldown)
    return {
        "mode": _state["mode"],
        "active_count": int(_state.get("active_count") or 0),
        "source": _state["source"],          # auto(자동 전환) | manual(수동 지정)
        "override": _state["override"],      # auto | dev | prod
        "switched_at": _state.get("switched_at") or "",
        "last_from": _state.get("last_from") or "",
        "zero_since": _now_iso(float(zero_since)) if zero_since is not None else None,
        "next_prod_at": next_prod_at,
        "cooldown_seconds": int(cooldown),
        "updated_at": _now_iso(now),
    }


def _persist(db, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False)
    sql = (
        "insert into public.lab_settings (key, value, updated_at, updated_by) values ("
        f"{lit(SETTING_KEY)}, {lit(body)}::jsonb, now(), 'worker') "
        "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = 'worker'"
    )
    db.q(sql)


# ---------------------------------------------------------------- 모드 판단·전환
def tick_mode(db, now: float | None = None, count: int | None = None,
              cooldown_s: float | None = None, persist: bool = True) -> dict:
    """활성 개발 의뢰 건수를 보고 개발/운영 모드를 판단한다 — 바뀔 때만 DB 에 기록.

    count 를 주면 DB 집계 대신 그 값을 쓴다(자체 점검용).
    """
    now = time.time() if now is None else float(now)
    cooldown = cooldown_seconds() if cooldown_s is None else float(cooldown_s)
    with _LOCK:
        if _state["mode"] is None and not _state["stored_loaded"] and db is not None:
            _state["stored_loaded"] = True
            load_stored_mode(db)

        override = _env_override()

        # 1) 활성 개발 의뢰 건수 — COUNT_TTL 캐시(DB-CUT). 조회 실패 시 직전 값 유지
        if count is not None:
            _state["active_count"] = max(0, int(count))
            _state["count_at"] = now
        else:
            last = _state.get("count_at")
            need = last is None or (now - float(last)) >= count_ttl_seconds() or _state["mode"] is None
            if need and db is not None:
                try:
                    _state["active_count"] = count_active_dev(db)
                    _state["count_at"] = now
                except Exception as error:  # noqa: BLE001 - 오류로 모드가 흔들리지 않게 직전 값 유지
                    log("WARN", f"활성 개발 의뢰 건수 조회 실패(직전 값 유지): {str(error)[:140]}")
        active = int(_state.get("active_count") or 0)

        # 2) 모드 판단 — 수동 오버라이드 > 활성 1건 이상(개발) > 0건 3분 쿨다운 뒤 운영
        prev = _state["mode"]
        source = "auto"
        if override in ("dev", "prod"):
            want_dev = (override == "dev")
            source = "manual"
            _state["zero_since"] = None
        elif active >= 1:
            want_dev = True
            _state["zero_since"] = None
        elif prev == "dev":
            if _state.get("zero_since") is None:
                _state["zero_since"] = now
            if (now - float(_state["zero_since"])) >= cooldown:
                want_dev = False
                _state["zero_since"] = None
            else:
                want_dev = True
        else:
            want_dev = False
            _state["zero_since"] = None

        new_mode = "dev" if want_dev else "prod"
        if prev != new_mode:
            _state["last_from"] = prev or ""
            _state["switched_at"] = _now_iso(now)
            label = "개발" if new_mode == "dev" else "운영"
            how = "수동 지정" if source == "manual" else "자동"
            if prev is None:
                log("INFO", f"모드 초기화 — {label} 모드 (활성 개발 의뢰 {active}건 · {how})")
            else:
                prev_label = "개발" if prev == "dev" else "운영"
                log("INFO", f"자동 모드 전환 — {prev_label} → {label} (활성 개발 의뢰 {active}건 · {how})")
        _state["mode"] = new_mode
        _state["source"] = source
        _state["override"] = override

        # 3) 상태 노출 — 서명(모드·건수·방식·전환 시각)이 바뀔 때만 기록
        payload = _payload(now, cooldown)
        sig = _sig(payload)
        if persist and db is not None and sig != _state.get("written_sig"):
            try:
                _persist(db, payload)
                _state["written_sig"] = sig
            except Exception as error:  # noqa: BLE001 - 저장 실패는 다음 tick 에 다시 시도
                log("WARN", f"system_mode 상태 저장 실패(다음 점검 재시도): {str(error)[:140]}")

        out = dict(_state)
        out["paused"] = new_mode == "dev"
        out["next_prod_at"] = payload.get("next_prod_at")
        out["switched"] = prev != new_mode
        return out


# ---------------------------------------------------------------- 런타임 플래그(다른 모듈이 읽는다)
def routines_paused() -> bool:
    """런타임 개발 모드 플래그 — True 면 루틴(제작·업로드·일상 자동 실행·긴급 소싱) 일시 중지."""
    with _LOCK:
        return _state["mode"] == "dev"


def is_dev_mode() -> bool:
    return routines_paused()


def mode_snapshot() -> dict:
    with _LOCK:
        out = dict(_state)
        out["paused"] = _state["mode"] == "dev"
        return out


def reset_state() -> None:
    """자체 점검용 — 런타임 상태 초기화."""
    with _LOCK:
        _state.clear()
        _state.update(_fresh_state())
        _loop_state["thread"] = None


# ---------------------------------------------------------------- 루프
def _loop(db) -> None:
    log("INFO", f"자동 모드 전환 점검 시작 — {loop_interval_seconds():g}s 간격 · "
                f"0건 {cooldown_seconds():g}s 유지 시 운영 복귀")
    while True:
        try:
            tick_mode(db)
        except Exception as error:  # noqa: BLE001 - 루프는 절대 죽지 않는다
            log("WARN", f"자동 모드 전환 점검 오류: {str(error)[:160]}")
        time.sleep(loop_interval_seconds())


def start_loop(db, interval: float | None = None):
    """자동 개발/운영 모드 전환 스레드 — 워커 재기동 없이 런타임 플래그를 토글한다."""
    thread = _loop_state.get("thread")
    if thread is not None and thread.is_alive():
        return thread
    thread = threading.Thread(target=_loop, args=(db,), name="auto_mode_runner", daemon=True)
    _loop_state["thread"] = thread
    thread.start()
    return thread
