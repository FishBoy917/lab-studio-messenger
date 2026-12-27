# -*- coding: utf-8 -*-
"""mw_mini_speaker.py — 🔊 구글 미니 스피커(Google Nest Mini) 로컬 볼륨 워커 (2026-12-18, #829772e2 Step C)

연결: messenger_worker.main() → start_loop(db) · 단독 시험: python worker\\mw_mini_speaker.py --once

흐름
  대표 화면 #mini-spk-* → enqueue_iot_command('mini_speaker_volume', {volume, mute, label})
  이 워커(서버 K-AUTO-OFFICE · 집과 같은 Wi-Fi) → claim_mini_speaker_commands() → pychromecast 실행
  → complete_iot_command() → done / failed

  * GCP VM 워커(claim_iot_commands)는 kind='mini_speaker_volume' 을 가져가지 않는다(Step B SQL).
  * 야간(22:30~07:00 KST)은 화면 · DB enqueue · 이 워커 세 곳에서 막는다.
  * 심야(22:30~07:00 KST)에는 10분마다 볼륨을 다시 읽어 40%를 넘을 때만 40%로 되돌린다(night_volume_guard · 앱 구분 없음 · 음소거/저음량은 그대로 둠).
  * pychromecast 미설치 · 스피커 미탐색 · 연결 실패는 result_text 에 사유를 그대로 남긴다.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime, timedelta

from mw_core import DB, DEFAULT_REF, KST, load_env, lit, log

KIND = "mini_speaker_volume"
POLL_INTERVAL = float(os.environ.get("MINI_SPEAKER_POLL", "15") or 15)  # 2026-12-27 A-8: 기본 5 → 15
DISCOVER_TIMEOUT = float(os.environ.get("MINI_SPEAKER_DISCOVER_TIMEOUT", "10") or 10)
DEVICE_NAME = os.environ.get("MINI_SPEAKER_NAME", "").strip()
CLAIM_LIMIT = 3
NIGHT_TEXT = "야간(22:30~07:00)에는 볼륨을 변경할 수 없습니다."
NIGHT_VOLUME = 40          # 22:30 심야 자동 전환 볼륨(%) · 심야 상한(cap)
NIGHT_SLOT = "mini-night-2230"   # 22:30 심야 전환 슬롯 키(schedule_runs 기록용)
NIGHT_GUARD_INTERVAL = float(os.environ.get("MINI_NIGHT_GUARD_SEC", "600") or 600)   # 심야 볼륨 재확인 주기(초) · 기본 10분

_state: dict = {"thread": None, "night_guard_mono": None}


def night_blocked(now: datetime | None = None) -> bool:
    """KST 22:30~07:00 — 볼륨 변경 잠금(화면 · DB 와 같은 시각)."""
    now = now or datetime.now(KST)
    mins = now.hour * 60 + now.minute
    return mins >= 22 * 60 + 30 or mins < 7 * 60


def _rows(db: DB, sql: str) -> list[dict]:
    result = db.q(sql)
    if isinstance(result, list) and result and isinstance(result[0], dict) and "rows" in result[0]:
        data = result[0]["rows"]
    else:
        data = result
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    return [row for row in (data or []) if isinstance(row, dict)]


CLAIM_SQL = """
select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows
from public.claim_mini_speaker_commands(
  (select iot_push_token_sha256 from app_private.settings where singleton = true), %d) x
"""


def claim_commands(db: DB, limit: int = CLAIM_LIMIT) -> list[dict]:
    return _rows(db, CLAIM_SQL % int(max(1, min(limit, 20))))


def complete_command(db: DB, cmd_id: str, ok: bool, text: str) -> None:
    status = "done" if ok else "failed"
    sql = f"""
    select public.complete_iot_command(
      (select iot_push_token_sha256 from app_private.settings where singleton = true),
      {lit(cmd_id)}::uuid, {lit(status)}, {lit(text[:500])})
    """
    db.q(sql)


def _pick_device(ccs):
    """Google/Nest 기기를 우선 고른다. MINI_SPEAKER_NAME 이 있으면 그 이름을 먼저 찾는다."""
    if DEVICE_NAME:
        named = [c for c in ccs
                 if DEVICE_NAME.lower() in (getattr(c.cast_info, "friendly_name", "") or "").lower()]
        if named:
            return named[0]
    google = [c for c in ccs
              if "google" in ((getattr(c.cast_info, "manufacturer", "") or "") + " "
                              + (getattr(c.cast_info, "model_name", "") or "")).lower()]
    if google:
        return google[0]
    return ccs[0] if ccs else None


def execute_command(cmd: dict) -> tuple[bool, str]:
    """명령 1건 실행 → (성공 여부, 화면·기록에 남길 결과문)."""
    payload = cmd.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = {}
    try:
        volume = max(0, min(100, int(payload.get("volume", 0))))
    except (TypeError, ValueError):
        volume = 0
    mute = bool(payload.get("mute", False))

    if night_blocked():
        return False, NIGHT_TEXT

    try:
        import pychromecast
    except Exception as error:  # noqa: BLE001 - 미설치/로드 실패는 사유를 그대로 남긴다
        return False, f"pychromecast 를 불러오지 못했습니다: {error}"

    try:
        ccs, browser = pychromecast.get_chromecasts(timeout=DISCOVER_TIMEOUT)
    except Exception as error:  # noqa: BLE001
        return False, f"구글 미니 탐색 실패: {error}"
    try:
        if not ccs:
            return False, "같은 Wi-Fi에서 구글 미니 스피커를 찾지 못했습니다(전원·Wi-Fi 확인)."
        cc = _pick_device(ccs)
        name = getattr(cc.cast_info, "friendly_name", "") or "구글 미니"
        try:
            cc.wait(timeout=10)
        except Exception as error:  # noqa: BLE001
            return False, f"{name} 연결 실패: {error}"
        try:
            cc.set_volume(volume / 100.0)
            cc.set_volume_muted(mute)
        except Exception as error:  # noqa: BLE001
            return False, f"{name} 볼륨 변경 실패: {error}"
        time.sleep(1.0)
        try:
            level = getattr(cc.status, "volume_level", None)
        except Exception:  # noqa: BLE001
            level = None
        shown = f"{round(level * 100)}%" if isinstance(level, (int, float)) else f"{volume}%"
        if mute:
            return True, f"{name} 음소거 켬 · 볼륨 {shown}"
        return True, f"{name} 볼륨 {shown} 설정 완료"
    finally:
        try:
            if browser is not None:
                browser.stop_discovery()
        except Exception:  # noqa: BLE001
            pass


def apply_night_volume() -> tuple[bool, str]:
    """22:30 심야 볼륨 자동 전환(내부 자동 경로) — night_blocked 와 무관하게 40% 초과일 때만 40%로 낮춘다. 음소거는 건드리지 않는다."""
    try:
        import pychromecast
    except Exception as error:  # noqa: BLE001
        return False, f"pychromecast 를 불러오지 못했습니다: {error}"
    try:
        ccs, browser = pychromecast.get_chromecasts(timeout=DISCOVER_TIMEOUT)
    except Exception as error:  # noqa: BLE001
        return False, f"구글 미니 탐색 실패: {error}"
    try:
        if not ccs:
            return False, "같은 Wi-Fi에서 구글 미니 스피커를 찾지 못했습니다(전원·Wi-Fi 확인)."
        cc = _pick_device(ccs)
        name = getattr(cc.cast_info, "friendly_name", "") or "구글 미니"
        try:
            cc.wait(timeout=10)
        except Exception as error:  # noqa: BLE001
            return False, f"{name} 연결 실패: {error}"
        try:
            level = getattr(cc.status, "volume_level", None)
        except Exception:  # noqa: BLE001
            level = None
        before = round(level * 100) if isinstance(level, (int, float)) else None
        if before is not None and before <= NIGHT_VOLUME:
            return True, f"{name} 이미 심야 볼륨 이하({before}%) — 그대로 둠"
        try:
            cc.set_volume(NIGHT_VOLUME / 100.0)
        except Exception as error:  # noqa: BLE001
            return False, f"{name} 볼륨 변경 실패: {error}"
        time.sleep(1.0)
        try:
            after = round(getattr(cc.status, "volume_level", NIGHT_VOLUME / 100.0) * 100)
        except Exception:  # noqa: BLE001
            after = NIGHT_VOLUME
        was = f"{before}%" if before is not None else "?"
        return True, f"{name} 심야 볼륨 {was} → {after}% 자동 전환"
    finally:
        try:
            if browser is not None:
                browser.stop_discovery()
        except Exception:  # noqa: BLE001
            pass


def night_volume_guard(now: datetime | None = None) -> str | None:
    """심야(22:30~07:00) 10분마다 현재 볼륨을 다시 읽어 40%를 넘을 때만 40%로 되돌린다(상한 cap).

    - 앱 종류(블루투스 오디오·유튜브 등)를 가리지 않고 기기 전체 볼륨(volume_level)을 본다.
    - 이미 40% 이하·음소거면 아무 명령도 보내지 않는다(apply_night_volume 이 그대로 둠).
    - 낮(07:00~22:30)에는 동작하지 않는다.
    - 22:30 루틴(mini-night-2230)과 겹치지 않게 밤 진입 직후 10분(22:30~22:39)은 기준 시각만 잡고,
      첫 점검은 22:40 에 한다. 밤중 기동(22:40~07:00)은 기다리지 않고 바로 점검한다.
    - 기기 오프라인·타임아웃은 WARN 만 남기고 다음 10분 주기에 다시 시도한다(예외를 내보내지 않는다).
    반환: 이번 호출에서 점검했으면 결과문, 아직 차례가 아니거나 낮이면 None.
    """
    now = now or datetime.now(KST)
    if not night_blocked(now):
        _state["night_guard_mono"] = None
        return None
    mono = time.monotonic()
    last = _state.get("night_guard_mono")
    mins = now.hour * 60 + now.minute
    if last is None:
        if 22 * 60 + 30 <= mins < 22 * 60 + 40:   # 22:30 루틴이 1차 하향을 맡는 10분
            _state["night_guard_mono"] = mono
            return None
    elif mono - float(last) < NIGHT_GUARD_INTERVAL:
        return None
    _state["night_guard_mono"] = mono
    try:
        ok, text = apply_night_volume()
    except Exception as error:  # noqa: BLE001 — 가드 실패가 워커를 죽이지 않는다
        log("WARN", f"심야 볼륨 가드 실패: {str(error)[:160]}")
        return None
    _state["night_guard_text"] = text
    if not ok:
        log("WARN", f"심야 볼륨 가드 실패 — 다음 주기에 다시 시도: {str(text)[:160]}")
        return text
    log("INFO", f"심야 볼륨 가드 {'하향' if '→' in text else '확인'} — {text}")
    return text


def night_catchup(db: DB) -> None:
    """22:30 루틴을 놓친 밤(워커가 23:00 이후 기동 등) 1회 보완 — 밤당 1회만 확인한다."""
    now = datetime.now(KST)
    mins = now.hour * 60 + now.minute
    if not (mins >= 23 * 60 or mins < 7 * 60):
        return
    nd = (now - timedelta(hours=7)).date().isoformat()
    if _state.get("night_checked") == nd:
        return
    _state["night_checked"] = nd
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (select status from public.schedule_runs "
                          f"where slot_key = '{NIGHT_SLOT}' and run_date = '{nd}'::date and attempt = 1 limit 1) x")
        st = str(rows[0].get("status") or "") if rows else ""
        if st in ("done", "partial", "running"):
            return
        ok, text = apply_night_volume()
        log("INFO", f"심야 볼륨 보완 {'완료' if ok else '실패'} — {text}")
        if ok:
            ev = json.dumps({"night_volume": NIGHT_VOLUME, "detail": text}, ensure_ascii=False)
            db.q("insert into public.schedule_runs (slot_key, run_date, attempt, status, finished_at, note, evidence, source, tries, updated_at) values "
                 f"('{NIGHT_SLOT}', '{nd}'::date, 1, 'done', now(), {lit(text[:500])}, {lit(ev)}::jsonb, 'cron', 1, now()) "
                 "on conflict (slot_key, run_date, attempt) do update set status = 'done', finished_at = now(), "
                 "note = excluded.note, evidence = excluded.evidence, updated_at = now()")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"심야 볼륨 보완 점검 실패: {str(error)[:160]}")


def run_once(db: DB) -> int:
    """대기 중인 mini_speaker_volume 명령을 집어 실행하고 결과를 기록한다."""
    night_catchup(db)
    night_volume_guard()
    commands = claim_commands(db)
    for cmd in commands:
        cmd_id = str(cmd.get("id") or "")
        ok, text = execute_command(cmd)
        try:
            complete_command(db, cmd_id, ok, text)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"mini speaker 결과 저장 실패 {cmd_id[:8]}: {str(error)[:160]}")
        log("INFO", f"mini speaker {'완료' if ok else '실패'} {cmd_id[:8]} — {text}")
    return len(commands)


def start_loop(db: DB, interval: float | None = None) -> threading.Thread:
    """messenger_worker 같은 프로세스에서 3초 간격으로 도는 백그라운드 스레드."""
    wait = float(interval if interval is not None else POLL_INTERVAL)

    def _run() -> None:
        while True:
            try:
                run_once(db)
            except Exception as error:  # noqa: BLE001 - 루프는 절대 죽지 않는다
                log("WARN", f"mini speaker 점검 실패: {str(error)[:200]}")
            time.sleep(wait)

    if _state["thread"] is not None and _state["thread"].is_alive():
        return _state["thread"]
    thread = threading.Thread(target=_run, name="mini_speaker_loop", daemon=True)
    _state["thread"] = thread
    thread.start()
    return thread


def main() -> None:
    parser = argparse.ArgumentParser(description="구글 미니 스피커 로컬 볼륨 워커")
    parser.add_argument("--once", action="store_true", help="한 번만 집어 실행하고 종료")
    parser.add_argument("--interval", type=float, default=POLL_INTERVAL, help="폴링 주기(초)")
    args = parser.parse_args()
    load_env()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)
    if args.once:
        count = run_once(db)
        log("INFO", f"mini speaker 한 번 점검 — 명령 {count}건")
        return
    log("INFO", f"mini speaker 워커 시작 — {args.interval:g}s 간격")
    while True:
        try:
            run_once(db)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"mini speaker 점검 실패: {str(error)[:200]}")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
