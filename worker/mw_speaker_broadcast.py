# -*- coding: utf-8 -*-
"""mw_speaker_broadcast.py — 피클 반복 방송 3종 → 집 서버(K-Auto-Office) 이관 (2026-12-25 SB)

피클 예약 3종을 집 서버 워커가 직접 수행한다(피클 토큰 0 · 피클 대화 없음):
  ① 운영 승인건 재실 방송 (5분) — mp4_reviews pending + 재실(present) → 30분 경과 → 광고 1차 자동 눈 검수
     (Gemini 비전 · MP4 4~5컷) → 통과 시 갤럭시 스피커 볼륨 70 방송 + 사내 메신저 루다 1~2줄
     · 결함이 보이면 방송 없이 즉시 status='discarded' 반려(사유 기록) — 검수 이중 안전망 ②
  ② 날씨 변화·출동 잔소리 방송 (30분 · 08~21시) — Open-Meteo 양촌 날씨 변화 → 볼륨 75 방송
  ③ 점심·저녁 출근 준비 알림 (매일 11:25 · 17:25) — 양촌 날씨·휴무 → 재실이면 음성 + 사내 메신저 1~2줄
  · 안내방송 뒤 자동 정지 (2026-12-29 강병호 님 지시) — 송출 성공 뒤 8~15초 기다렸다가
    playbackStatus == "playing" + 재생 앱이 음악 앱(FLO 등)이면 mediaPlayback.stop 1회
    (거부·미정지면 pause 1회). 볼륨(audioVolume)·음소거(audioMute)는 절대 보내지 않는다.

경계(피클 잔류):
  * 외출 중(presence != present) 승인건 60분 경과 '전화' 는 피클 담당 — 이 모듈은 외출 중에는 승인건을 건드리지 않는다.
  * 승인건 알림 기록은 public.lab_settings key='speaker.notified_ids' 로 피클 외출 전화와 공유(중복 전화 방지).
  * SmartThings 토큰: app_private.settings.smartthings_api_token → worker/.env.SMARTTHINGS_API_TOKEN 자동 반영
    (매일 07:45 피클이 갱신한 토큰을 5분 안에 따라잡는다 — 값은 로그·메신저에 남기지 않고 앞 8자만).
  * 휴무일: public.lab_settings key='rider.off_dates' (["2026-12-26", ...]) · 없으면 운행일로 본다.
  * 재실 판정(WF-1 · 2026-12-25): worker/.env WIFI_PRESENCE_MAC(폴드6 MAC) · WIFI_PRESENCE_IP 가 있으면
    집 공유기 ARP 에서 그 MAC 을 먼저 본다(연속 180초 미확인은 유예 · 확인 불가/미설정이면 기존 SmartThings presence 그대로).
  * 동작 스위치: worker/.env SPEAKER_BROADCAST=1 일 때만 실제 송출(기본 꺼짐 — 커트오버 전 안전).
    tick 마다 .env 를 다시 읽는다 — 한 줄 바꿔 커트오버·즉시 정지(재기동 불필요).
    --dry(판정만) · --test-voice(스피커 1회 시험) · --sync-token 은 스위치와 무관.

실행
  python worker\\mw_speaker_broadcast.py --once --dry      # 판정만(말·기록 없음)
  python worker\\mw_speaker_broadcast.py --test-voice "병호 님, 방송 연결 확인이에요."   # 스피커 1회 시험
  python worker\\mw_speaker_broadcast.py --sync-token      # 토큰 동기화 1회(앞 8자만 출력)
  python worker\\mw_speaker_broadcast.py --wifi-check      # Wi-Fi 재실 확인 1회(설정·ARP·판정 JSON)
  python worker\\mw_speaker_broadcast.py --once            # 한 바퀴(스위치 ON 일 때만 송출)
  python worker\\mw_speaker_broadcast.py                   # 상시(20초 주기)

연결: messenger_worker.main() → start_loop(db)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mw_core import BASE_DIR, DB, DEFAULT_REF, KST, STATE_DIR, lit, log, load_env, proc_flags

# ---------------------------------------------------------------- 상수 (피클 예약 3종과 같은 값)
ST_BASE = "https://api.smartthings.com"
SPEAKER_DEVICE_ID = "8b4b7110-4b07-c532-0435-fa8066cda4f9"     # 갤럭시 스피커
PRESENCE_DEVICE_ID = "762394e1-a2b8-449c-90e0-64d6ac046f7f"     # 대표님 폰 (presenceSensor)
LAT, LON = 37.6153, 126.6733                                     # 양촌
WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
    "&current=temperature_2m,precipitation,rain,snowfall,weather_code,wind_speed_10m"
    "&hourly=precipitation,precipitation_probability,temperature_2m,wind_speed_10m"
    "&timezone=Asia%2FSeoul&forecast_days=1&past_days=1"
)

ENV_KEY = "SMARTTHINGS_API_TOKEN"        # worker/.env
SWITCH_KEY = "SPEAKER_BROADCAST"         # worker/.env — '1' 일 때만 실제 송출
WIFI_MAC_KEY = "WIFI_PRESENCE_MAC"       # worker/.env — 집 공유기 ARP 에서 볼 폴드6 MAC(비면 기존 SmartThings 단독)
WIFI_IP_KEY = "WIFI_PRESENCE_IP"         # worker/.env — ARP 갱신용 폴드6 IP(비어도 MAC 만으로 확인)
WIFI_GRACE_SEC = 180                     # 연속 미확인 유예(초) — 절전·채널 전환 잠깐 끊김 방지
WIFI_CHECK_TTL_SEC = 15                  # 같은 tick 안 중복 확인 방지(캐시)
WIFI_MAC_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{2}(?:[-:][0-9a-f]{2}){5})(?![0-9a-f])", re.I)
NOTIFIED_KEY = "speaker.notified_ids"    # public.lab_settings — 피클 외출 전화와 공유
RIDER_OFF_KEY = "rider.off_dates"        # public.lab_settings — 휴무일 목록 ["YYYY-MM-DD", ...]
NOTIFIED_KEEP = 200

STATE_NAME = "speaker_broadcast_state.json"
POLL_SECONDS = float(os.environ.get("SPEAKER_POLL", "20") or 20)
TOKEN_SYNC_SEC = 300          # 토큰 동기화 주기 5분 (매일 07:45 갱신을 5분 안에 따라잡음)
APPROVAL_BUCKET_MIN = 5       # ① 승인건 점검 5분 격자
APPROVAL_HOME_MIN = 30        # 재실: 등록 30분 경과부터 방송
APPROVAL_AWAY_MIN = 60        # 외출: 60분 경과 전화(피클 담당 — 여기서는 참조만)
WEATHER_BUCKET_MIN = 30       # ② 날씨 30분 격자
WEATHER_START_HOUR = 8
WEATHER_END_HOUR = 21
COMMUTE_SLOTS = ((11, 25, "lunch", "점심"), (17, 25, "dinner", "저녁"))
COMMUTE_GRACE_MIN = 15        # 11:25~11:40 · 17:25~17:40 안에 잡힘
QUIET_START_HOUR = 7          # 07:00 이전 알림 금지
QUIET_END_HOUR = 23           # 23:00 이후 금지
APPROVAL_VOLUME = 70
WEATHER_VOLUME = 75
COMMUTE_VOLUME = 70
MAX_SPEAK_CHARS = 100         # 빅스비 음성 100자 이내
EYE_ATTEMPTS = 3              # 눈 검수 실패 재시도 횟수
EYE_MIN_FRAMES = 4            # 눈 검수에 필요한 최소 컷 수(1~3컷으로는 반려하지 않는다)
EYE_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")

_ENV_LOCK = threading.Lock()  # worker/.env 읽기→쓰기 원자화(같은 프로세스 안)

_loop_state: dict = {"thread": None}


# ---------------------------------------------------------------- 공통 도우미
def _rows(db, sql: str) -> list[dict]:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict) and "rows" in data[0]:
        value = data[0].get("rows")
    else:
        value = data
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = []
    return [r for r in (value or []) if isinstance(r, dict)]


def setting_get(db, key: str):
    """public.lab_settings[key] 값(JSON) — 없으면 None."""
    rows = db.q("select value::text as v from public.lab_settings where key = " + lit(key) + " limit 1")
    if not (isinstance(rows, list) and rows and isinstance(rows[0], dict)):
        return None
    raw = rows[0].get("v")
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def setting_put(db, key: str, value) -> None:
    body = json.dumps(value, ensure_ascii=False)
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(key) + ", " + lit(body) + "::jsonb, now(), 'worker') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = 'worker'")


def switch_on() -> bool:
    """송출 스위치 — worker/.env 의 SPEAKER_BROADCAST 를 **매번 새로** 읽는다.

    실행 중 워커에 .env 한 줄만 바꿔도 커트오버(ON)·즉시 정지(OFF)가 그대로 먹는다(재기동 불필요).
    파일에 없으면 환경변수(os.environ) 값으로 본다.
    """
    raw = read_env_value(SWITCH_KEY).strip().lower()
    if not raw:
        raw = (os.environ.get(SWITCH_KEY) or "").strip().lower()
    return raw in ("1", "true", "on", "yes")


def state_path() -> Path:
    custom = (os.environ.get("SPEAKER_STATE_PATH") or "").strip()
    return Path(custom) if custom else (STATE_DIR / STATE_NAME)


def load_state() -> dict:
    p = state_path()
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def save_state(state: dict) -> None:
    p = state_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as error:
        log("WARN", f"반복 방송 상태 저장 실패: {str(error)[:120]}")


def _bucket(now: datetime, size: int) -> str:
    minute = (now.minute // size) * size
    return now.strftime("%Y-%m-%d %H:") + f"{minute:02d}"


def _weather_bucket(now: datetime) -> str:
    """날씨 격자 — 30분을 :15 / :45 에 맞춘다(잔소리 11:15+·17:15+ 가 11:25 출근 준비보다 먼저 울리게)."""
    return str((now.hour * 60 + now.minute - 15) // 30)


def _chat(db, body: str) -> None:
    """사내 메신저(관제실)에 루다 명의 1~2줄 — 피클 대화방은 집 서버가 쓸 수 없다."""
    try:
        from mw_messages import insert_reply
        insert_reply(db, "ruda", str(body or "")[:1000], None)
    except Exception as error:  # noqa: BLE001 — 메신저 기록 실패가 방송을 되돌리지 않는다
        log("WARN", f"반복 방송 사내 메신저 기록 실패: {str(error)[:120]}")


# ---------------------------------------------------------------- SmartThings (재실 확인·스피커)
def _http_json(url: str, headers: dict | None = None, payload: dict | None = None, timeout: int = 15):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET")
    req.add_header("User-Agent", "lab-studio-speaker-broadcast/1.0")
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw or "null")


def smartthings_token() -> str:
    return (os.environ.get(ENV_KEY) or "").strip()


def token_prefix(token: str) -> str:
    """로그·보고에 남길 앞 8자만 — 비밀값 전체는 절대 남기지 않는다."""
    return (token or "")[:8]


def st_presence(token: str | None = None) -> str:
    """재실 확인 — 실패(401·네트워크 포함)는 예외를 던지지 않고 'unknown' (단계가 무너지지 않게)."""
    token = (token or "").strip() or smartthings_token()
    if not token:
        return "unknown"
    try:
        data = _http_json(f"{ST_BASE}/v1/devices/{PRESENCE_DEVICE_ID}/status", {"Authorization": f"Bearer {token}"})
    except Exception as error:  # noqa: BLE001
        log("WARN", f"SmartThings 재실 확인 실패: {str(error)[:120]}")
        return "unknown"
    node = (((data or {}).get("components") or {}).get("main") or {}).get("presenceSensor") or {}
    return str(((node.get("presence") or {}).get("value") or "unknown"))


def st_speak(text: str, volume: int, token: str | None = None) -> tuple[bool, str]:
    """갤럭시 스피커 볼륨 → speechSynthesis.speak. (성공 여부, 사유) — HTTP 오류도 (False, 사유)로 돌려준다."""
    token = (token or "").strip() or smartthings_token()
    if not token:
        return False, "SMARTTHINGS_API_TOKEN 없음"
    payload = {"commands": [
        {"component": "main", "capability": "audioVolume", "command": "setVolume", "arguments": [int(volume)]},
        {"component": "main", "capability": "speechSynthesis", "command": "speak", "arguments": [text]},
    ]}
    try:
        body = _http_json(f"{ST_BASE}/v1/devices/{SPEAKER_DEVICE_ID}/commands",
                          {"Authorization": f"Bearer {token}"}, payload, timeout=20)
    except Exception as error:  # noqa: BLE001
        return False, f"{type(error).__name__}: {str(error)[:120]}"
    results = (body or {}).get("results") or []
    ok = bool(results) and all(
        str(r.get("status") or "").upper() in ("ACCEPTED", "SUCCESS", "COMPLETED") for r in results)
    detail = "; ".join(str(r.get("status") or r.get("error") or "") for r in results)[:200]
    if ok:
        # 2026-12-29 강병호 님: 안내방송이 끝난 뒤 스피커가 직전 곡(FLO)을 이어 재생하지 않도록 정지 후처리 예약.
        schedule_stop_after_announcement(text, token=token, reason="speaker_broadcast")
    return ok, detail


# ---------------------------------------------------------------- 안내방송 직후 재생 정지 (2026-12-29)
#   강병호 님 지시: "iot 건으로 안내방송 즉후 재생 중단도 걸어줘요"
#   · speechSynthesis.speak 뒤 스피커가 직전 곡을 repeat=one 으로 이어 재생하는 일이 있어,
#     방송이 끝날 만큼(글자 수 비례 8~15초) 기다렸다가 playbackStatus == "playing" 이고
#     재생 앱이 음악 앱(FLO 등)이면 mediaPlayback.stop 1회, 거부·미정지면 pause 1회를 보낸다.
#   · 볼륨(audioVolume)·음소거(audioMute)는 절대 보내지 않는다. 방송 자체를 끊지 않도록 충분히 기다린다.
POST_STOP_MIN_SECONDS = 8.0
POST_STOP_PER_CHAR_SECONDS = 0.18
POST_STOP_EXTRA_SECONDS = 4.0
POST_STOP_MAX_SECONDS = 15.0
POST_STOP_POLL_SECONDS = 2.0
POST_STOP_POLLS = 4
MUSIC_APP_NAMES = (
    "FLO", "MELON", "멜론", "GENIE", "지니", "VIBE", "SPOTIFY", "YOUTUBE",
    "SAMSUNG MUSIC", "APPLE MUSIC", "BUGS", "벅스",
)
_POST_STOP_LOCK = threading.Lock()
_POST_STOP_STATE: dict = {"thread": None, "deadline": 0.0, "text": "", "reason": "", "token": ""}
_POST_STOP_EVENT = threading.Event()


def post_stop_delay(text: str) -> float:
    """안내방송 문장 길이로 예상 발화 시간을 잡아 정지 확인까지의 대기(초)를 정한다 (8~15초)."""
    raw = len(str(text or "")) * POST_STOP_PER_CHAR_SECONDS + POST_STOP_EXTRA_SECONDS
    return max(POST_STOP_MIN_SECONDS, min(POST_STOP_MAX_SECONDS, raw))


def st_playback(token: str | None = None) -> dict:
    """지금 재생 상태와 재생 앱 이름만 읽는다 (볼륨·음소거는 읽지 않는다)."""
    token = (token or "").strip() or smartthings_token()
    if not token:
        return {"ok": False, "error": "SMARTTHINGS_API_TOKEN 없음"}
    try:
        data = _http_json(f"{ST_BASE}/v1/devices/{SPEAKER_DEVICE_ID}/status",
                          {"Authorization": f"Bearer {token}"})
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": f"{type(error).__name__}: {str(error)[:120]}"}
    main = ((data or {}).get("components") or {}).get("main") or {}
    playback = ((main.get("mediaPlayback") or {}).get("playbackStatus") or {}).get("value")
    app = ((main.get("samsungim.networkAudioTrackData") or {}).get("appName") or {}).get("value")
    return {"ok": True, "playback": playback, "app": app}


def _is_music_app(app) -> bool:
    """재생 앱 이름이 음악 앱인지 — 안내방송(빅스비) 중에는 걸리지 않게."""
    name = str(app or "").strip().upper()
    if not name:
        return False
    return any(token in name for token in MUSIC_APP_NAMES)


def st_playback_command(command: str, token: str | None = None) -> tuple[bool, str]:
    """mediaPlayback stop/pause 1회 — 볼륨(audioVolume)·음소거(audioMute)는 절대 보내지 않는다."""
    token = (token or "").strip() or smartthings_token()
    if not token:
        return False, "SMARTTHINGS_API_TOKEN 없음"
    payload = {"commands": [
        {"component": "main", "capability": "mediaPlayback", "command": command, "arguments": []},
    ]}
    try:
        body = _http_json(f"{ST_BASE}/v1/devices/{SPEAKER_DEVICE_ID}/commands",
                          {"Authorization": f"Bearer {token}"}, payload, timeout=20)
    except Exception as error:  # noqa: BLE001
        return False, f"{type(error).__name__}: {str(error)[:120]}"
    results = (body or {}).get("results") or []
    ok = bool(results) and all(
        str(r.get("status") or "").upper() in ("ACCEPTED", "SUCCESS", "COMPLETED") for r in results)
    detail = "; ".join(str(r.get("status") or r.get("error") or "") for r in results)[:200]
    return ok, detail


def stop_after_announcement(text: str = "", wait_seconds: float | None = None,
                            token: str | None = None, reason: str = "") -> dict:
    """안내방송이 끝난 뒤 스피커가 음악을 이어 재생하고 있으면 1회 정지한다 (블로킹 · 볼륨 불변).

    1) 글자 수 비례로 8~15초 기다린다 (방송 자체를 끊지 않는다).
    2) playbackStatus == "playing" 이고 재생 앱이 음악 앱(FLO 등)일 때까지 최대 4번(2초 간격) 확인한다.
    3) 맞으면 mediaPlayback.stop 1회 → 거부·미정지면 pause 1회.
    """
    if wait_seconds is None:
        delay = post_stop_delay(text)
        if delay > 0:
            time.sleep(delay)
    snap: dict = {}
    for index in range(POST_STOP_POLLS):
        if index:
            time.sleep(POST_STOP_POLL_SECONDS)
        snap = st_playback(token)
        if snap.get("ok") and snap.get("playback") == "playing" and _is_music_app(snap.get("app")):
            break
    else:
        log("INFO", "안내방송 직후 정지 — 재생 중인 음악 없음(%s · %s) · 건너뜀"
            % (snap.get("playback") if snap.get("ok") else snap.get("error"), snap.get("app")))
        return {"ok": True, "skipped": True, "reason": "no_music_playing",
                "playback": snap.get("playback") if snap.get("ok") else None,
                "app": snap.get("app") if snap.get("ok") else None, "scope": reason}
    attempts: list[dict] = []
    sent = None
    ok = False
    for command in ("stop", "pause"):
        res_ok, detail = st_playback_command(command, token)
        attempts.append({"command": command, "ok": bool(res_ok), "detail": detail})
        if res_ok:
            ok, sent = True, f"mediaPlayback:{command}"
            break
    after: dict = {}
    if ok:
        time.sleep(2.0)
        after = st_playback(token)
        if after.get("ok") and after.get("playback") == "playing":
            res_ok, detail = st_playback_command("pause", token)
            attempts.append({"command": "pause", "ok": bool(res_ok), "detail": detail})
            if res_ok:
                sent = "mediaPlayback:pause"
            time.sleep(2.0)
            after = st_playback(token)
    if not after:
        after = st_playback(token)
    playback_after = after.get("playback") if after.get("ok") else None
    if ok:
        log("INFO", f"안내방송 직후 정지 완료 — {sent} · 앱 {snap.get('app')} · 재생 상태 {playback_after} ({reason})")
    else:
        log("WARN", f"안내방송 직후 정지 실패 — {attempts} ({reason})")
    return {"ok": ok, "sent": sent, "attempts": attempts, "app_before": snap.get("app"),
            "playback_before": snap.get("playback"), "playback_after": playback_after,
            "app_after": after.get("app") if after.get("ok") else None, "scope": reason}


def _post_stop_loop() -> None:
    """예약된 안내방송 직후 정지 — 예약 시각까지 기다렸다가 1회 실행한다(예약이 밀리면 다시 계산)."""
    while True:
        with _POST_STOP_LOCK:
            deadline = float(_POST_STOP_STATE.get("deadline") or 0.0)
            text = str(_POST_STOP_STATE.get("text") or "")
            reason = str(_POST_STOP_STATE.get("reason") or "")
            token = str(_POST_STOP_STATE.get("token") or "")
        remaining = deadline - time.time()
        if remaining > 0:
            _POST_STOP_EVENT.wait(min(remaining, 1.0))
            _POST_STOP_EVENT.clear()
            continue
        with _POST_STOP_LOCK:
            if float(_POST_STOP_STATE.get("deadline") or 0.0) > time.time() + 0.05:
                continue  # 기다리는 사이 새 예약이 들어왔다 — 그 시각까지 더 기다린다
            _POST_STOP_STATE["thread"] = None
        try:
            stop_after_announcement(text=text, wait_seconds=0.0, token=token, reason=reason)
        except Exception as error:  # noqa: BLE001 — 예약된 정지는 방송을 되돌리지 않는다
            log("WARN", f"안내방송 직후 정지 예외: {str(error)[:160]}")
        return


def schedule_stop_after_announcement(text: str = "", token: str | None = None, reason: str = "") -> bool:
    """안내방송 송출이 끝난 직후 재생 정지 후처리를 백그라운드로 예약한다(호출자는 기다리지 않는다).

    이미 도는 스레드가 있으면 예약 시각만 새 방송 기준으로 미룬다(True=새 스레드 시작 / False=시각 갱신).
    """
    delay = post_stop_delay(text)
    with _POST_STOP_LOCK:
        _POST_STOP_STATE["deadline"] = time.time() + delay
        _POST_STOP_STATE["text"] = str(text or "")
        _POST_STOP_STATE["reason"] = reason
        _POST_STOP_STATE["token"] = str(token or "")
        _POST_STOP_EVENT.set()
        running = _POST_STOP_STATE.get("thread")
        if running is not None and running.is_alive():
            log("INFO", f"안내방송 직후 정지 예약 갱신 — {delay:.1f}초 뒤 ({reason or 'announcement'})")
            return False
        thread = threading.Thread(target=_post_stop_loop, name="speaker-post-stop", daemon=True)
        _POST_STOP_STATE["thread"] = thread
        thread.start()
    log("INFO", f"안내방송 직후 정지 예약 — {delay:.1f}초 뒤 mediaPlayback.stop ({reason or 'announcement'})")
    return True


# ---------------------------------------------------------------- Wi-Fi 재실 보조 판정 (MAC + ARP · 2026-12-25 WF-1)
def normalize_mac(value: str) -> str:
    """'BC-93-07-C8-49-68' · 'bc:93:07:c8:49:68' → 'bc9307c84968' (형식이 아니면 '')."""
    raw = str(value or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{2}(?:[-:.][0-9a-f]{2}){5}|[0-9a-f]{12}", raw):
        return ""
    return re.sub(r"[^0-9a-f]", "", raw)


def _env_lookup(key: str) -> str:
    """worker/.env 에서 key 의 마지막 줄 값(빈 값 포함) — 그 키 줄이 없거나 파일이 없을 때만 환경변수 폴백.

    재기동 없이 켜고 끈다 · 파일 끝에 `KEY=`(빈 값) 줄을 덧붙여도 꺼진다(뒤 줄이 이김 · 일반 .env 관례).
    파일은 있는데 못 읽으면(인코딩 깨짐 UnicodeDecodeError · OSError) 예외 없이 빈 값 → 꺼짐
    (환경변수에 시작 때 load_env 가 남긴 옛 값이 있어도 되켜지지 않는다).
    """
    p = env_path()
    if not p.exists():
        return (os.environ.get(key) or "").strip()
    try:
        lines = p.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError):
        return ""
    value = None
    for raw in lines:
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line and line.split("=", 1)[0].strip() == key:
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
    if value is not None:
        return value
    return (os.environ.get(key) or "").strip()


def wifi_config() -> tuple[str, str]:
    """worker/.env 의 WIFI_PRESENCE_MAC(정규화) · WIFI_PRESENCE_IP — MAC 이 비면 Wi-Fi 판정을 쓰지 않는다."""
    return normalize_mac(_env_lookup(WIFI_MAC_KEY)), _env_lookup(WIFI_IP_KEY)


def parse_arp_for_mac(text: str, mac: str) -> bool:
    """arp -a 출력(윈도우 한글·영문, 리눅스)에서 MAC 이 한 줄에 보이는지 — IP 가 바뀌어도 MAC 으로 찾는다."""
    want = normalize_mac(mac)
    if not want:
        return False
    for line in str(text or "").splitlines():
        for match in WIFI_MAC_RE.finditer(line):
            if normalize_mac(match.group(1)) == want:
                return True
    return False


def _ping_cmd(ip: str) -> list[str]:
    if os.name == "nt":
        return ["ping", "-n", "1", "-w", "500", ip]
    return ["ping", "-c", "1", "-W", "1", ip]


def _run_cmd(args: list[str], timeout: int = 5) -> tuple[int, str]:
    """명령 1회 실행 → (returncode, 출력). 실패·시간 초과는 (1, '') — 예외를 올리지 않는다."""
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout, **proc_flags())
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    raw = proc.stdout or b""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return proc.returncode, text


def wifi_mac_seen(mac: str, ip: str) -> bool | None:
    """지금 ARP 표에 mac 이 보이는가. 없으면 ping 1회로 ARP 캐시를 깨운 뒤 다시 본다.

    True=보임 · False=안 보임 · None=확인 불가(arp 명령 실패 → SmartThings 폴백).
    """
    want = normalize_mac(mac)
    if not want:
        return None
    rc, out = _run_cmd(["arp", "-a"])
    if rc != 0:
        return None
    if parse_arp_for_mac(out, want):
        return True
    ip = str(ip or "").strip()
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip):  # IP 가 없거나 형식이 이상하면 ping 생략(인자 주입 방지)
        return False
    _run_cmd(_ping_cmd(ip))
    rc2, out2 = _run_cmd(["arp", "-a"])
    if rc2 != 0:
        return None
    return parse_arp_for_mac(out2, want)


def _wifi_ts(value) -> float:
    """state 에 저장된 시각 값 → float (형식이 깨졌으면 0.0 — 유예 없음 쪽으로 안전하게)."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def wifi_presence_state(state: dict, now_ts: float | None = None) -> bool | None:
    """Wi-Fi 재실 판정 — True(보임/유예) · False(연속 180초 넘게 안 보임) · None(미설정·확인 불가).

    유예는 `0 <= 지금 - last_seen < 180` — 시계가 뒤로 가거나 last_seen 이 미래 값이면 유예하지 않는다.
    """
    now_ts = time.time() if now_ts is None else float(now_ts)
    mac, ip = wifi_config()
    if not mac:
        return None
    w = state.get("wifi_presence") if isinstance(state.get("wifi_presence"), dict) else {}
    prev = str(w.get("state") or "")
    checked = _wifi_ts(w.get("checked_at"))
    if checked and 0 <= (now_ts - checked) < WIFI_CHECK_TTL_SEC and "value" in w:
        val = w.get("value")
        return None if val is None else bool(val)
    seen = wifi_mac_seen(mac, ip)
    last_seen = _wifi_ts(w.get("last_seen"))
    if seen is True:
        last_seen = now_ts
        value, wstate = True, "present"
    elif seen is False:
        if last_seen and 0 <= (now_ts - last_seen) < WIFI_GRACE_SEC:
            value, wstate = True, "grace"
        else:
            value, wstate = False, "away"
    else:
        value, wstate = None, "unknown"
    state["wifi_presence"] = {"state": wstate, "value": value, "last_seen": last_seen,
                              "checked_at": now_ts,
                              "at": datetime.fromtimestamp(now_ts, KST).strftime("%Y-%m-%d %H:%M:%S")}
    if wstate != prev:
        log("INFO", f"Wi-Fi 재실 판정 {prev or '시작'} → {wstate} (MAC 끝 4자 {mac[-4:]})")
    return value


def presence_now(state: dict, now: datetime | None = None) -> str:
    """재실 통합 판정 — Wi-Fi 우선 · 확인 불가/미설정/오류면 기존 SmartThings 그대로.

    Wi-Fi True → present · Wi-Fi False(180초 넘게 안 보임) → away(지연되는 SmartThings present 오탐 차단)
    · Wi-Fi None(미설정·명령 오류·예외) → st_presence() 값. 두 값 모두 state['presence'] 에 남긴다.
    """
    now = now or datetime.now(KST)
    try:
        wifi = wifi_presence_state(state, now.timestamp())
    except Exception as error:  # noqa: BLE001 — Wi-Fi 판정이 어떤 이유로 실패해도 단계를 죽이지 않고 SmartThings 폴백
        log("WARN", f"Wi-Fi 재실 판정 오류 — SmartThings 폴백: {str(error)[:120]}")
        wifi = None
    st = st_presence()
    value = "present" if wifi is True else ("away" if wifi is False else st)
    state["presence"] = {"value": value, "wifi": wifi, "st": st,
                         "at": now.strftime("%Y-%m-%d %H:%M:%S")}
    return value


# ---------------------------------------------------------------- 토큰 자동 반영 (DB → worker/.env)
def env_path() -> Path:
    custom = (os.environ.get("SPEAKER_ENV_PATH") or "").strip()
    return Path(custom) if custom else (BASE_DIR / ".env")


def read_env_value(key: str, path: Path | None = None) -> str:
    p = path or env_path()
    try:
        for raw in p.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def write_env_value(key: str, value: str, path: Path | None = None) -> bool:
    """worker/.env 의 KEY= 한 줄만 바꾼다(다른 줄·주석 그대로, 없으면 맨 끝에 추가).

    읽기→쓰기를 한 함수 안에서 잠그고(_ENV_LOCK) 임시 파일 교체(os.replace)로 바꾼다 —
    그사이 다른 쪽이 넣은 줄(예: SPEAKER_BROADCAST)을 낡은 스냅샷으로 덮지 않는다.
    """
    p = path or env_path()
    with _ENV_LOCK:
        try:
            text = p.read_text(encoding="utf-8-sig") if p.exists() else ""
        except OSError:
            return False
        out, done = [], False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in line and line.split("=", 1)[0].strip() == key:
                out.append(f"{key}={value}")
                done = True
            else:
                out.append(line)
        if not done:
            out.append(f"{key}={value}")
        try:
            tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
            tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
            os.replace(tmp, p)
            return True
        except OSError as error:
            log("WARN", f"worker/.env 저장 실패: {str(error)[:120]}")
            return False


def sync_token(db, state: dict, now_ts: float | None = None, force: bool = False) -> bool:
    """app_private.settings.smartthings_api_token → worker/.env.SMARTTHINGS_API_TOKEN 자동 반영.

    07:45 피클 토큰 갱신이 DB 칸에 새 토큰을 쓰면 5분 안에 읽어 .env 에 쓴다.
    값은 로그에 남기지 않는다(앞 8자만). 바뀐 게 없으면 False.
    """
    now_ts = time.time() if now_ts is None else now_ts
    last = float(state.get("token_sync_at") or 0)
    if not force and (now_ts - last) < TOKEN_SYNC_SEC:
        return False
    state["token_sync_at"] = now_ts
    try:
        rows = db.q("select coalesce(smartthings_api_token, '') as t from app_private.settings where singleton = true limit 1")
    except Exception as error:  # noqa: BLE001 — SB-1 SQL 전이거나 DB 오류
        msg = str(error)
        if "smartthings_api_token" in msg or "42703" in msg:
            log("WARN", "SmartThings 토큰 칸이 아직 없습니다(SB-1 SQL 미실행?) — 토큰 동기화 건너뜀")
        else:
            log("WARN", f"SmartThings 토큰 조회 실패: {msg[:160]}")
        return False
    token = ""
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        token = str(rows[0].get("t") or "").strip()
    if not token or token == smartthings_token():
        return False
    if not re.fullmatch(r"[A-Za-z0-9_\-]{16,128}", token):  # 개행·공백이 들어오면 .env 줄 주입 위험 — 거부
        log("WARN", "SmartThings 토큰 형식이 이상해 반영하지 않음(공백·개행·길이)")
        return False
    saved = write_env_value(ENV_KEY, token)
    if not saved:  # 저장 실패 — os.environ 도 바꾸지 않고 다음 동기화에서 다시 시도
        log("WARN", "SmartThings 토큰을 받았지만 worker/.env 저장 실패 — 다음 동기화에서 다시 시도")
        return False
    os.environ[ENV_KEY] = token
    state["token_prefix"] = token_prefix(token)
    log("INFO", f"SmartThings 토큰 갱신 반영 — 앞 8자 {token_prefix(token)}… · worker/.env 저장")
    return True


# ---------------------------------------------------------------- ① 승인건 재실 방송
APPROVAL_SQL = (
    "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
    " select id::text as id, channel, coalesce(channel_name, '') as channel_name, coalesce(title, '') as title,"
    " created_at::text as created_at, coalesce(video_url, '') as video_url, coalesce(file_path, '') as file_path,"
    " coalesce(duration_sec, 0) as duration_sec, coalesce(mark_overall, '') as mark_overall,"
    " coalesce(meta->'auto_hold'->>'reason','') as auto_hold_reason"
    " from public.mp4_reviews where status = 'pending' and coalesce(meta->'auto_hold'->>'reason','') = '' order by created_at asc limit 60) r"
)


def parse_age_min(created_at: str, now: datetime) -> float | None:
    """created_at(UTC 문자열) → 지금(KST)까지 경과 분. 못 읽으면 None."""
    text = (created_at or "").strip().replace(" ", "T")
    if text.endswith("+00"):
        text += ":00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return (now - dt.astimezone(KST)).total_seconds() / 60.0
    except TypeError:
        return None


def approval_due(items: list[dict], notified: set, presence: str, now: datetime) -> list[dict]:
    """재실(present)일 때만 — 30분 이상 지난 미알림 pending. 외출 중은 피클(전화) 담당이라 빈 목록."""
    if presence != "present":
        return []
    due = []
    for row in items or []:
        rid = str(row.get("id") or "")
        if not rid or rid in notified:
            continue
        if str(row.get("auto_hold_reason") or "").strip():
            continue  # 2026-12-27 C-1: 자동 승인 보류(auto_hold) 건은 승인 대기 안내에서 제외
        age = parse_age_min(row.get("created_at") or "", now)
        if age is None or age < APPROVAL_HOME_MIN:
            continue
        item = dict(row)
        item["age_min"] = round(age, 1)
        due.append(item)
    return due


def approval_speak_text(count: int) -> str:
    return f"병호 님, 영상 운영 승인 대기 건이 {int(count)}건 올라와 있어요. 편하실 때 관제실에서 확인해 주세요."


EYE_PERSONA = (
    "너는 Lab Studio의 영상 1차 눈 검수자다. 실제 영상에서 뽑은 4~5컷을 보고 "
    "외부에 나가면 안 되는 결함만 냉정하게 찾는다. 추측하지 말고 화면에 보이는 것만 말한다. "
    "반드시 JSON 하나만 답한다."
)
EYE_PROMPT = (
    "다음은 운영 승인 대기 중인 영상(뉴스·쇼핑·도표 모두)에서 4~5컷을 뽑은 것이다. 아래 4가지 중 하나라도 보이면 fail 이다.\n"
    "① 글자·단어가 화면 밖으로 잘렸다 ② 한 상품·한 회차에 다른 옵션(색상·용량·모델) 이미지나 다른 상품·다른 회차 자료가 섞였다 "
    "③ 깨진 글자(□·ㅁ·?)가 보인다 ④ 글자가 틀렸거나(오표기) 흐려 읽기 어렵다\n"
    "결함이 없으면 pass. 출력은 JSON 하나만:\n"
    "{\"verdict\": \"pass\" 또는 \"fail\", \"defect_type\": \"none\" 또는 \"edit\" 또는 \"product\", "
    "\"summary\": \"30자 이내 한 줄 — fail 이면 무엇이 어디에 보이는지\"}\n"
    "편집 결함(잘림·깨진 글자·오표기·흐림)은 edit, 다른 옵션·다른 상품 혼입은 product."
)


def parse_eye_verdict(text: str) -> dict | None:
    raw = (text or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "fail"):
        return None
    dtype = str(data.get("defect_type") or "none").strip().lower()
    if dtype not in ("none", "edit", "product") or (verdict == "fail" and dtype == "none"):
        dtype = "edit" if verdict == "fail" else "none"
    return {"verdict": verdict, "defect_type": dtype, "summary": str(data.get("summary") or "").strip()[:120]}


def eye_discard_comment(verdict: dict) -> str:
    prefix = "상품 문제" if verdict.get("defect_type") == "product" else "편집 문제"
    summary = str(verdict.get("summary") or "자동 눈 검수 결함").strip()
    return f"{prefix}: 1차 자동 눈 검수 / {summary}"[:400]


def extract_frames(mp4: Path, duration_sec: float, out_dir: Path, count: int = 5) -> list[str]:
    """MP4에서 4~5컷 추출(ffmpeg). 실패한 컷은 건너뛴다."""
    ffmpeg = (os.environ.get("FFMPEG_BIN") or "").strip() or "ffmpeg"
    dur = float(duration_sec or 0)
    times = [max(0.3, dur * (i + 0.5) / count) for i in range(count)] if dur > 0 else [0.5, 1.5, 2.5, 3.5, 4.5]
    frames = []
    for i, t in enumerate(times, 1):
        out = out_dir / f"eye_{i}.jpg"
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(mp4),
               "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", str(out)]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=60, **proc_flags())
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and out.is_file() and out.stat().st_size > 1000:
            frames.append(str(out))
    return frames


def eye_check(mp4: Path, duration_sec: float) -> dict:
    """광고 1차 눈 검수(자동) — MP4 4~5컷 → Gemini 비전 → {"verdict","defect_type","summary"}."""
    mp4 = Path(str(mp4 or ""))
    if not str(mp4) or not mp4.is_file():
        raise RuntimeError("mp4 파일이 서버에 없음")
    from mw_gemini import call_gemini_images
    tmpdir = Path(tempfile.mkdtemp(prefix="speaker_eye_"))
    try:
        frames = extract_frames(mp4, duration_sec, tmpdir)
        if len(frames) < EYE_MIN_FRAMES:
            raise RuntimeError(f"컷 추출 부족({len(frames)}/{EYE_MIN_FRAMES}) — 눈 검수 실패로 처리")
        last = "gemini 빈 응답"
        for model in EYE_MODELS:
            try:
                raw = call_gemini_images(model, EYE_PERSONA, EYE_PROMPT, frames, timeout=90)
                verdict = parse_eye_verdict(raw)
                if verdict:
                    return verdict
                last = "응답 해석 실패"
            except Exception as error:  # noqa: BLE001
                last = f"{type(error).__name__}: {str(error)[:120]}"
        raise RuntimeError(last)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def shared_notified(db) -> list[str]:
    """피클 외출 전화와 공유하는 승인건 알림 기록(lab_settings speaker.notified_ids)."""
    value = setting_get(db, NOTIFIED_KEY)
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    return []


def add_shared_notified(db, ids: list, existing: list | None = None) -> list[str]:
    """공유 알림 기록에 ids 를 합친다 — 기존 목록을 부를 때 다시 읽어(저장 직전 재조회) 덮어쓰기(lost update)를 막는다."""
    cur = list(existing) if existing is not None else shared_notified(db)
    add = [str(x) for x in (ids or []) if str(x).strip()]
    merged, seen = [], set()
    for x in cur + add:
        if x not in seen:
            seen.add(x)
            merged.append(x)
    merged = merged[-NOTIFIED_KEEP:]
    setting_put(db, NOTIFIED_KEY, merged)
    return merged


def approval_step(db, state: dict, now: datetime, dry: bool = False) -> int:
    """① 운영 승인건 재실 방송 — 재실 + 30분 경과 pending → 1차 자동 눈 검수 → 스피커 70 + 사내 메신저."""
    if not (QUIET_START_HOUR <= now.hour < QUIET_END_HOUR):
        return 0
    presence = presence_now(state, now)
    if presence != "present":
        return 0  # 외출 중은 피클(전화) 담당
    items = _rows(db, APPROVAL_SQL)
    if not items:
        return 0
    try:
        notified_list = shared_notified(db)
    except Exception as error:  # noqa: BLE001 — 기록을 못 읽으면 중복 방송 위험 → 이번 회차 승인건 단계 중단
        log("WARN", f"승인건 공유 알림 기록 조회 실패 — 이번 회차 승인건 단계 건너뜀: {str(error)[:120]}")
        return 0
    notified = set(notified_list)
    due = approval_due(items, notified, presence, now)
    if not due:
        return 0
    eye_fail = dict(state.get("eye_fail") or {})
    passed: list[dict] = []
    new_ids: list[str] = []
    for row in due:
        rid = str(row.get("id") or "")
        short = rid[:8]
        # 0) 실제 대기 상태 재확인 — 그사이 대표님이 처리했으면 조용히 알림 기록만
        try:
            cur = db.q("select coalesce(status, '') as s, coalesce(meta->'auto_hold'->>'reason','') as h from public.mp4_reviews where id = " + lit(rid) + "::uuid limit 1")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"승인건 상태 재확인 실패 {short}: {str(error)[:120]}")
            continue
        status = str(cur[0].get("s") or "") if isinstance(cur, list) and cur and isinstance(cur[0], dict) else ""
        if status != "pending":
            if not dry:
                new_ids.append(rid)
            continue
        if str((cur[0].get("h") if isinstance(cur, list) and cur and isinstance(cur[0], dict) else "") or "").strip():
            continue  # 2026-12-27 C-1: 그새 auto_hold 가 붙은 건도 안내·방송 안 함
        if dry:
            log("INFO", f"[dry] 승인건 {short} — 눈 검수·방송 예정 ({row.get('channel_name') or row.get('channel')} · {str(row.get('title') or '')[:24]})")
            continue
        # 1) 광고 1차 눈 검수(자동) — 결함이 보이면 방송 없이 즉시 반려
        try:
            verdict = eye_check(Path(str(row.get("file_path") or "")), float(row.get("duration_sec") or 0))
        except Exception as error:  # noqa: BLE001
            fails = int(eye_fail.get(rid) or 0) + 1
            eye_fail[rid] = fails
            log("WARN", f"승인건 {short} 눈 검수 실패 {fails}/{EYE_ATTEMPTS}: {str(error)[:160]}")
            if fails >= EYE_ATTEMPTS:
                eye_fail.pop(rid, None)
                new_ids.append(rid)
                _chat(db, f"⛔ [방송 보류] {row.get('channel_name') or row.get('channel')} · {str(row.get('title') or '')[:30]} — "
                          f"1차 자동 눈 검수를 {EYE_ATTEMPTS}번 실패해 방송하지 않았어요. 관제실 #mp4에서 직접 확인해 주세요.")
            continue
        if verdict["verdict"] == "fail":
            comment = eye_discard_comment(verdict)
            upd = db.q("update public.mp4_reviews set status = 'discarded', reviewed_by = 'speaker_eye_check', "
                       "comment = " + lit(comment) + ", reviewed_at = now(), updated_at = now() "
                       "where id = " + lit(rid) + "::uuid and status = 'pending' returning id::text as id")
            eye_fail.pop(rid, None)
            if isinstance(upd, list) and upd:  # 실제로 바뀐 행이 있을 때만 반려 알림·기록
                new_ids.append(rid)
                _chat(db, f"⛔ [눈 검수 반려] {row.get('channel_name') or row.get('channel')} · {str(row.get('title') or '')[:40]} — "
                          f"{comment[:120]} (자동 반려 · 관제실 #mp4)")
                log("INFO", f"승인건 {short} 자동 눈 검수 반려 — {comment[:120]}")
            else:
                log("INFO", f"승인건 {short} 눈 검수 반려 판정이지만 이미 처리된 건(0행) — 알림·기록 없음")
            continue
        eye_fail.pop(rid, None)
        passed.append(row)

    state["eye_fail"] = eye_fail
    if dry:
        return 0
    sent = 0
    if passed:
        # 방송 직전 상태 재확인 — 눈 검수하는 몇십 초 사이에 대표님이 처리한 건은 빼고 방송한다
        still: list[dict] = []
        for row in passed:
            rid = str(row.get("id") or "")
            try:
                cur2 = db.q("select coalesce(status, '') as s, coalesce(meta->'auto_hold'->>'reason','') as h from public.mp4_reviews where id = " + lit(rid) + "::uuid limit 1")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"승인건 방송 직전 재확인 실패 {rid[:8]} — 이 건은 건너뜀: {str(error)[:120]}")
                continue
            st2 = str(cur2[0].get("s") or "") if isinstance(cur2, list) and cur2 and isinstance(cur2[0], dict) else ""
            h2 = str(cur2[0].get("h") or "") if isinstance(cur2, list) and cur2 and isinstance(cur2[0], dict) else ""
            if st2 == "pending" and not h2.strip():
                still.append(row)
            else:
                new_ids.append(rid)
        passed = still
    if passed:
        text = approval_speak_text(len(passed))
        ok, detail = st_speak(text, APPROVAL_VOLUME)
        if ok:
            names = []
            for r in passed:
                nm = str(r.get("channel_name") or r.get("channel") or "영상").strip()
                names.append((nm + " " + str(r.get("title") or "").strip()[:28]).strip())
            _chat(db, f"🔔 운영 승인 대기 {len(passed)}건 — " + " / ".join(names)[:300]
                      + " · 1차 자동 눈 검수 통과. 관제실 #mp4에서 확인해 주세요.")
            new_ids.extend(str(r.get("id") or "") for r in passed)
            sent = len(passed)
            log("INFO", f"승인건 재실 방송 완료 {len(passed)}건 (볼륨 {APPROVAL_VOLUME})")
        else:
            log("WARN", f"승인건 스피커 방송 실패({detail}) — 다음 5분에 다시 시도")
    if new_ids:
        try:
            add_shared_notified(db, new_ids)  # 저장 직전 재조회해 병합
        except Exception as error:  # noqa: BLE001
            log("WARN", f"승인건 알림 기록 저장 실패: {str(error)[:120]}")
    return sent


# ---------------------------------------------------------------- ② 날씨 변화·출동 잔소리
# 앞으로 WEATHER_LOOKAHEAD_HOURS 시간 안에 비·눈 예보(강수 0.1mm↑ 또는 확률 65%↑)면 외출 잔소리·출근 준비 금지 (wx-20261231)
WEATHER_LOOKAHEAD_HOURS = 3


def fetch_weather(now: datetime | None = None) -> dict:
    """Open-Meteo 양촌 — 현재 + 이번 시간 강수확률 + 직전 2시간 강수 합(노면 젖음 판단).

    필요한 값이 없는 응답이면 예외 — 기본값으로 '운행 가능'을 만들어 내지 않는다(fail-closed).
    """
    data = _http_json(WEATHER_URL.format(lat=LAT, lon=LON), timeout=15)
    cur = (data or {}).get("current") or {}
    hourly = (data or {}).get("hourly") or {}
    for field in ("temperature_2m", "precipitation", "wind_speed_10m", "weather_code"):
        if cur.get(field) is None:
            raise RuntimeError(f"Open-Meteo 응답에 {field} 없음")
    probs = hourly.get("precipitation_probability")
    precs = hourly.get("precipitation")
    if not isinstance(probs, list) or not probs or not isinstance(precs, list):
        raise RuntimeError("Open-Meteo 응답에 시간별 강수 없음")
    kst = now or datetime.now(KST)
    times = list(hourly.get("time") or [])
    hour_key = kst.strftime("%Y-%m-%dT%H:00")
    try:
        idx = times.index(hour_key)
    except ValueError:
        idx = min(24 + kst.hour, len(times) - 1) if times else 0
    prob_now = int(probs[idx] or 0) if 0 <= idx < len(probs) else 0
    prev_precip = sum(float(precs[i] or 0) for i in (idx - 1, idx - 2) if 0 <= i < len(precs))
    # wx-20261231: 지금은 맑음으로 보여도 앞으로 3시간 안에 비·눈 예보가 있으면 알려 준다
    ahead_wet, ahead_hour = False, ""
    for j in range(idx + 1, idx + 1 + WEATHER_LOOKAHEAD_HOURS):
        if j >= len(probs) or j >= len(precs):
            break
        if float(precs[j] or 0) >= 0.1 or int(probs[j] or 0) >= 65:
            ahead_wet = True
            ahead_hour = str(times[j])[11:13] if j < len(times) else ""
            break
    return {
        "temp_c": float(cur.get("temperature_2m")),
        "precip_mm": float(cur.get("precipitation")),
        "wind_kmh": float(cur.get("wind_speed_10m")),
        "weather_code": int(cur.get("weather_code")),
        "precip_prob": prob_now,
        "prev_precip_mm": round(prev_precip, 2),
        "ahead_wet": ahead_wet,
        "ahead_hour": ahead_hour,
    }


def classify_weather(w: dict) -> dict:
    """운행 판정 — 비·눈(강수 0.1mm↑ · WMO 51↑ · 강수확률 65%↑) / 위험(27°C↑ · -5°C↓ · 바람 36km/h↑)."""
    temp = float(w.get("temp_c") or 0)
    precip = float(w.get("precip_mm") or 0)
    code = int(w.get("weather_code") or 0)
    prob = int(w.get("precip_prob") or 0)
    wind = float(w.get("wind_kmh") or 0)
    is_wet = (precip >= 0.1) or (code >= 51) or (prob >= 65)
    is_danger = (temp > 27.0) or (temp <= -5.0) or (wind >= 36.0)
    ahead_wet = bool(w.get("ahead_wet"))
    out = {"is_wet": is_wet, "is_danger": is_danger,
           "ride_ok": (not is_wet) and (not is_danger) and (not ahead_wet)}
    if ahead_wet:  # wx-20261231: 곧 비·눈 예보 — 운행 가능으로 보지 않는다(잔소리·출근 준비 금지)
        out["ahead_wet"] = True
        out["ahead_hour"] = str(w.get("ahead_hour") or "")
    return out


def weather_event(prev: dict, cur: dict, now: datetime, nag_slots: list | None = None) -> tuple:
    """이전 상태와 비교 → (이벤트, 사유, 새 nag 슬롯). 피클 check.sh 와 같은 순서."""
    if not prev:
        return None, "", ""
    if cur.get("is_danger") and not prev.get("is_danger"):
        return "danger_weather", f"기온 {cur.get('temp_c')}°C / 바람 {cur.get('wind_kmh')}km/h 위험 진입", ""
    if cur.get("is_wet") and not prev.get("is_wet"):
        return "rain_start", f"비·눈 시작 (강수확률 {cur.get('precip_prob')}%, {cur.get('precip_mm')}mm)", ""
    if cur.get("ahead_wet") and not cur.get("is_wet") and not prev.get("ahead_wet"):
        return "wet_coming", f"곧 비·눈 예보 ({cur.get('ahead_hour') or '?'}시경)", ""
    if cur.get("ride_ok") and prev.get("is_wet"):
        return "rain_cleared_ride_ok", f"비 그침 · 운행 가능 ({cur.get('temp_c')}°C)", ""
    if cur.get("ride_ok") and ((now.hour == 11 and now.minute >= 15) or (now.hour == 17 and now.minute >= 15)):
        slot = f"{now.strftime('%Y-%m-%d')}-{now.hour}"
        if slot not in list(nag_slots or []):
            return "nag_good_weather", f"피크 직전 운행 가능 날씨 ({cur.get('temp_c')}°C)", slot
    return None, "", ""


def weather_speak_text(event: str, w: dict) -> str:
    temp = round(float(w.get("temp_c") or 0))
    wind = round(float(w.get("wind_kmh") or 0))
    if event == "rain_start":
        return "병호 님, 양촌에 비나 눈이 내리기 시작했어요. 도로가 미끄러우니 오토바이 조심하세요."
    if event == "rain_cleared_ride_ok":
        return "병호 님, 비가 그쳤어요. 오토바이 타기 좋은 날씨예요. 집에 계실 때가 아니라 돈 벌어 오셔야죠!"
    if event == "danger_weather":
        return f"병호 님, 양촌 지금 {temp}도에 바람 {wind}킬로. 오토바이 타기 위험한 날씨예요. 실내에서 쉬세요."
    if event == "wet_coming":
        hour = str(w.get("ahead_hour") or "").strip()
        when = f" {hour}시경" if hour else " 곧"
        return f"병호 님, 양촌에{when} 비나 눈이 온대요. 길이 미끄러우니 무리해서 나가지 마시고 조심하세요."
    return "병호 님, 날씨도 멀쩡해요. 슬슬 헬멧 쓰고 돈 벌어 오시죠!"


def weather_chat_text(event: str, w: dict, reason: str) -> str:
    label = {"rain_start": "비·눈 시작", "rain_cleared_ride_ok": "비 그침", "wet_coming": "비·눈 예보",
             "danger_weather": "위험 날씨", "nag_good_weather": "출동 잔소리"}.get(event, event)
    return (f"🌦️ [날씨 방송·{label}] 양촌 {round(float(w.get('temp_c') or 0))}°C · 바람 "
            f"{round(float(w.get('wind_kmh') or 0))}km/h · 강수확률 {int(w.get('precip_prob') or 0)}% — {reason}")


def _weather_state(cur: dict, now: datetime) -> dict:
    st = {"is_wet": bool(cur.get("is_wet")), "is_danger": bool(cur.get("is_danger")),
          "ride_ok": bool(cur.get("ride_ok")), "date": now.strftime("%Y-%m-%d"),
          "at": now.strftime("%Y-%m-%d %H:%M")}
    if cur.get("ahead_wet"):
        st["ahead_wet"] = True
        st["ahead_hour"] = str(cur.get("ahead_hour") or "")
    return st


def nag_allowed(db, now: datetime) -> tuple[bool, str]:
    """출동 잔소리 상황 게이트 — 개발 모드(dev)이거나 휴무일이면 잔소리하지 않는다."""
    today = now.strftime("%Y-%m-%d")
    try:
        mode = setting_get(db, "system_mode")
        if isinstance(mode, dict) and str(mode.get("mode") or "").lower() == "dev":
            return False, "개발 모드"
        off = setting_get(db, RIDER_OFF_KEY)
        if isinstance(off, list) and today in [str(x) for x in off]:
            return False, "휴무일"
    except Exception as error:  # noqa: BLE001 — 조회가 안 되면 잔소리 쪽은 보수적으로 생략
        log("WARN", f"상황 게이트 조회 실패(잔소리 생략): {str(error)[:120]}")
        return False, "조회 실패"
    return True, ""


def weather_step(db, state: dict, now: datetime, dry: bool = False) -> int:
    """② 날씨 변화·출동 잔소리 방송 — 08~21시 · 재실(present)일 때만. 반환: 보낸 건수.

    날씨 조회 실패(fetch_weather 예외)는 여기서 삼키지 않고 올려 보낸다 — tick 이 잡아 WARN 1줄 후 다음 격자에 다시 본다.
    """
    if not (WEATHER_START_HOUR <= now.hour < WEATHER_END_HOUR):
        return 0
    if presence_now(state, now) != "present":
        return 0
    w = fetch_weather(now)
    cur = classify_weather(w)
    cur["temp_c"] = w.get("temp_c")  # 로그 사유 문자열용(wx-20261231 · 상태 저장 제외)
    prev = state.get("weather") or {}
    if not prev:  # 첫 기준선은 조용히 저장
        if not dry:
            state["weather"] = _weather_state(cur, now)
        return 0
    nag_slots = list(state.get("nag_slots") or [])
    event, reason, slot = weather_event(prev, cur, now, nag_slots)
    if not event:
        if not dry:
            state["weather"] = _weather_state(cur, now)
        return 0
    if event == "nag_good_weather":
        ok, why = nag_allowed(db, now)
        if not ok:
            log("INFO", f"날씨 출동 잔소리 생략 — {why}")
            if not dry:
                state["nag_slots"] = (nag_slots + [slot])[-8:]
                state["weather"] = _weather_state(cur, now)
            return 0
    text = weather_speak_text(event, w)
    if dry:
        log("INFO", f"[dry] 날씨 방송 {event} — {text} ({reason})")
        return 0
    ok, detail = st_speak(text, WEATHER_VOLUME)
    if not ok:
        log("WARN", f"날씨 방송 실패 {event}: {detail}")
        return 0  # 상태를 그대로 두어 다음 30분에 다시 시도
    _chat(db, weather_chat_text(event, w, reason))
    state["weather"] = _weather_state(cur, now)
    if slot:
        state["nag_slots"] = (nag_slots + [slot])[-8:]
    log("INFO", f"날씨 방송 완료 {event} — {reason}")
    return 1


# ---------------------------------------------------------------- ③ 점심·저녁 출근 준비 알림
def commute_due(state: dict, now: datetime) -> list:
    """11:25 점심 · 17:25 저녁 — 오늘 아직 안 보낸 슬롯(유예 15분)."""
    today = now.strftime("%Y-%m-%d")
    done = list((state.get("commute_done") or {}).get(today) or [])
    mins = now.hour * 60 + now.minute
    due = []
    for hour, minute, key, label in COMMUTE_SLOTS:
        start = hour * 60 + minute
        if start <= mins <= start + COMMUTE_GRACE_MIN and key not in done:
            due.append((hour, minute, key, label))
    return due


def commute_texts(slot_key: str, w: dict, off_today: bool | None) -> tuple[str, str]:
    """(스피커 문구 ≤100자, 사내 메신저 1~2줄). 운행 불가·휴무·휴무 미확인이면 '출근'이라는 말을 쓰지 않는다.

    off_today: True=휴무일 · False=운행일 · None=휴무 여부를 확인 못함(보수적으로 '출근' 금지).
    """
    label = "점심" if slot_key == "lunch" else "저녁"
    c = classify_weather(w)
    wet_road = float(w.get("prev_precip_mm") or 0) >= 0.2
    ride_ok = bool(c["ride_ok"]) and not wet_road
    temp = round(float(w.get("temp_c") or 0))
    wind = round(float(w.get("wind_kmh") or 0))
    if not ride_ok:
        if c["is_danger"]:
            why = "강풍" if wind >= 36 else ("한파" if float(w.get("temp_c") or 0) <= -5 else "폭염")
            speak = f"병호 님, 양촌 {temp}도 {why} 소식이에요. {label}은 운행 쉬어가는 게 좋겠어요."
        elif c["is_wet"]:
            why = "비·눈"
            speak = f"병호 님, 양촌 {temp}도에 비·눈이 와요. {label}은 운행 쉬어가는 게 좋겠어요."
        elif c.get("ahead_wet"):  # wx-20261231: 지금은 맑아 보여도 곧 비·눈 예보
            hour = str(c.get("ahead_hour") or "").strip()
            when = f" {hour}시경" if hour else " 곧"
            why = "비·눈 예보"
            speak = f"병호 님, 양촌 {temp}도인데{when} 비나 눈이 온대요. {label}은 무리하지 말고 조심하세요."
        else:
            why = "노면 젖음"
            speak = f"병호 님, 양촌 {temp}도 노면이 아직 젖어 있어요. {label}은 운행 쉬어가는 게 좋겠어요."
        return (speak,
                f"🛵 {label} 운행 쉬어가기 — 양촌 {temp}°C · 바람 {wind}km/h · {why}. "
                f"오늘 {label}은 무리하지 말고 실내에서 쉬어 가세요.")
    if off_today is None:  # 휴무 여부 조회 실패 — '출근' 없는 중립 문구
        return (f"병호 님, {label} 피크 시간이에요. 양촌 {temp}도예요. 오늘 일정 확인하고 준비하세요.",
                f"🛵 {label} 시간 — 양촌 {temp}°C · 바람 {wind}km/h. 휴무 여부를 확인하지 못해 중립 안내로 남겨요.")
    if off_today:
        return (f"병호 님, 오늘은 쉬는 날이에요. {label}은 푹 쉬세요.",
                f"🛵 {label} — 오늘은 휴무일이에요. 푹 쉬세요!")
    return (f"병호 님, {label} 피크 준비 시간이에요. 양촌 {temp}도예요. 장비 챙기고 출근 준비하세요.",
            f"🛵 {label} 출근 준비 — 양촌 {temp}°C · 바람 {wind}km/h · 비 소식 없음. "
            f"복장·장비 챙겨 피크 시간에 맞춰 나가세요.")


def commute_step(db, state: dict, now: datetime, dry: bool = False) -> int:
    """③ 점심·저녁 출근 준비 알림 — 매일 11:25 · 17:25 (재실이면 스피커 음성, 늘 사내 메신저 1~2줄)."""
    due = commute_due(state, now)
    if not due:
        return 0
    today = now.strftime("%Y-%m-%d")
    w = fetch_weather(now)
    off: bool | None = False
    try:
        off_list = setting_get(db, RIDER_OFF_KEY)
        off = isinstance(off_list, list) and today in [str(x) for x in off_list]
    except Exception as error:  # noqa: BLE001 — 확인 못 하면 '출근' 없는 중립 문구(off=None)
        log("WARN", f"휴무일 조회 실패 — '출근' 없는 중립 문구로 보냄: {str(error)[:120]}")
        off = None
    presence = presence_now(state, now)
    done = list((state.get("commute_done") or {}).get(today) or [])
    sent = 0
    for _hour, _minute, key, label in due:
        speak, chat = commute_texts(key, w, off)
        if dry:
            log("INFO", f"[dry] {label} 알림 — {speak}")
            continue
        if presence == "present":
            ok, detail = st_speak(speak, COMMUTE_VOLUME)
            if not ok:
                log("WARN", f"{label} 출근 준비 음성 실패: {detail}")
        _chat(db, chat)
        done.append(key)
        sent += 1
    if not dry and done:
        data = dict(state.get("commute_done") or {})
        data[today] = done
        cut = (now - timedelta(days=7)).strftime("%Y-%m-%d")
        state["commute_done"] = {k: v for k, v in data.items() if k >= cut}
    return sent


# ---------------------------------------------------------------- 한 걸음(tick) · 루프
def tick(db, state: dict, now: datetime | None = None, dry: bool = False) -> dict:
    """20초마다 불리는 한 걸음 — 출근 준비(가벼움·먼저) → 5분 승인건 → 30분(:15/:45) 날씨.

    스위치는 매 tick 다시 읽는다(worker/.env 한 줄로 커트오버·즉시 정지). OFF 여도 토큰 동기화는 돌린다.
    """
    now = now or datetime.now(KST)
    summary = {"approval": 0, "weather": 0, "commute": 0, "skipped": ""}
    if not dry:
        try:
            sync_token(db, state)  # 스위치 OFF 중에도 새 토큰은 따라간다
        except Exception as error:  # noqa: BLE001
            log("WARN", f"토큰 동기화 오류: {str(error)[:120]}")
        on = switch_on()
        if state.get("switch") != on:
            state["switch"] = on
            log("INFO", f"반복 방송 스위치 {'ON — 송출 시작' if on else 'OFF — 송출 안 함'}")
        if not on:
            summary["skipped"] = f"{SWITCH_KEY} 꺼짐"
            save_state(state)
            return summary
    try:  # ③ 출근 준비는 가벼우니 먼저 — 눈 검수가 길어도 11:25·17:25 유예를 놓치지 않게
        summary["commute"] = commute_step(db, state, now, dry=dry)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"출근 준비 알림 점검 실패: {str(error)[:160]}")
    ab = _bucket(now, APPROVAL_BUCKET_MIN)
    if dry or state.get("last_approval_bucket") != ab:
        state["last_approval_bucket"] = ab
        try:
            summary["approval"] = approval_step(db, state, now, dry=dry)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"승인건 방송 점검 실패: {str(error)[:160]}")
    wb = _weather_bucket(now)
    if dry or state.get("last_weather_bucket") != wb:
        state["last_weather_bucket"] = wb
        try:
            summary["weather"] = weather_step(db, state, now, dry=dry)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"날씨 방송 점검 실패: {str(error)[:160]}")
    if not dry:
        save_state(state)
    return summary


def start_loop(db, interval: float | None = None):
    """messenger_worker 같은 프로세스에서 20초 주기로 도는 백그라운드 스레드."""
    wait = float(interval if interval is not None else POLL_SECONDS)

    def _run() -> None:
        while True:
            try:
                tick(db, load_state())
            except Exception as error:  # noqa: BLE001 — 루프는 절대 죽지 않는다
                log("WARN", f"반복 방송 루프 오류: {str(error)[:200]}")
            time.sleep(wait)

    thread = _loop_state.get("thread")
    if thread is not None and thread.is_alive():
        return thread
    thread = threading.Thread(target=_run, name="speaker_broadcast_loop", daemon=True)
    _loop_state["thread"] = thread
    thread.start()
    return thread


def main() -> None:
    parser = argparse.ArgumentParser(description="집 서버 반복 방송 3종(승인건 재실 · 날씨 · 출근 준비)")
    parser.add_argument("--once", action="store_true", help="한 바퀴만")
    parser.add_argument("--dry", action="store_true", help="판정만(말·기록 없음)")
    parser.add_argument("--test-voice", default="", help="스피커 1회 시험 문구")
    parser.add_argument("--sync-token", action="store_true", help="DB→worker/.env 토큰 동기화만(앞 8자만 출력)")
    parser.add_argument("--wifi-check", action="store_true", help="Wi-Fi 재실 확인 1회(설정·ARP·판정만 출력)")
    parser.add_argument("--interval", type=float, default=POLL_SECONDS)
    args = parser.parse_args()
    load_env()
    if args.wifi_check:
        mac, ip = wifi_config()
        state = load_state()
        wstate, val = ("disabled", None) if not mac else ("", None)
        if mac:
            try:
                val = wifi_presence_state(state, time.time())
                w = state.get("wifi_presence") if isinstance(state.get("wifi_presence"), dict) else {}
                wstate = str(w.get("state") or "")
            except Exception as error:  # noqa: BLE001 — 진단 도구가 traceback 대신 JSON 1줄로 끝나게
                log("WARN", f"Wi-Fi 재실 확인 오류: {str(error)[:120]}")
                wstate, val = "error", None
        print(json.dumps({"mac": mac, "ip": ip, "wifi_state": wstate,
                          "wifi_present": val, "st_presence": st_presence()}, ensure_ascii=False))
        return
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)

    if args.test_voice:
        ok, detail = st_speak(args.test_voice.strip()[:MAX_SPEAK_CHARS], APPROVAL_VOLUME)
        print("SPEAK", "OK" if ok else "FAIL", detail)
        return
    if args.sync_token:
        state = load_state()
        changed = sync_token(db, state, force=True)
        save_state(state)
        print("TOKEN_SYNC", "changed" if changed else "unchanged",
              (state.get("token_prefix", "") + "…") if state.get("token_prefix") else "")
        return
    if args.once or args.dry:
        summary = tick(db, load_state(), dry=args.dry)
        print(json.dumps(summary, ensure_ascii=False))
        return
    log("INFO", f"반복 방송(피클 3종 이관) 스레드 시작 — {args.interval:g}s 주기 · 스위치 {'ON' if switch_on() else 'OFF'}")
    while True:
        try:
            tick(db, load_state())
        except Exception as error:  # noqa: BLE001
            log("WARN", f"반복 방송 점검 실패: {str(error)[:200]}")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
