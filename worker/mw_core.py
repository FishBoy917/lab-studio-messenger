# -*- coding: utf-8 -*-
"""mw_core.py — 공통 환경·상수·로그·Supabase SQL 헬퍼·상태 파일.

연결: 모든 mw_* 모듈이 가장 먼저 import 한다. (의존성 없음)
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# 미니PC 공유 폴더 — 모아가 정리한 영상 분석 요약을 여기에 누적한다(루다가 읽는다).
WORKSPACE_DIR = Path(os.environ.get("LAB_WORKSPACE_DIR") or r"D:\LabStudio\workspace")
MOA_BRIEF_PATH = WORKSPACE_DIR / "moa-to-ruda-brief.md"
DEV_STATUS_PATH = Path(os.environ.get("DEV_STATUS_PATH") or (BASE_DIR.parent / "dev-status.json"))
# 실행 위치의 쓰기 권한이 없을 수 있다(예: 읽기 전용 마운트에서 도는 크론).
# WORKER_STATE_DIR / WORKER_LOG 로 바꿀 수 있게 둔다.
STATE_DIR = Path(os.environ.get("WORKER_STATE_DIR") or BASE_DIR)
try:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    STATE_DIR = Path("/tmp")
STATE_PATH = STATE_DIR / "state.json"
LOG_PATH = Path(os.environ.get("WORKER_LOG") or (STATE_DIR / "worker.log"))
LOCK_PATH = STATE_DIR / "worker.lock"

DEFAULT_REF = "odqxvjmllpmpbqgrdeyv"
DEFAULT_INTERVAL = 5  # 2026-12-27 A-6: 2 → 5
DEFAULT_ROGI_INTERVAL = 30
DEFAULT_DEPLOY_SYNC = 60  # 2026-12-27 A-6: 15 → 60
KST = timezone(timedelta(hours=9))
UA = "lab-studio-messenger-worker/1.0 (+https://fishboy917.github.io/lab-studio-messenger/)"
MAX_BODY = 900          # 모델에 넘길 대표 글 길이
HISTORY_MESSAGES = 6    # 같은 방에서 함께 보여 줄 최근 대화 수(2026-12-22: 방 필터 기준 4~6줄)
PROCESSED_KEEP = 300    # 중복 방지용 id 보관 개수
LOG_MAX_BYTES = 2_000_000


# ---------------------------------------------------------------- 설정 / 로그
def load_env() -> None:
    """.env 를 읽어 환경변수로 올린다 (이미 있는 값은 건드리지 않는다)."""
    for path in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
        if not path.exists():
            continue
        try:
            for raw in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except OSError:
            continue


def log(level: str, message: str) -> None:
    # 2026-12-30 OPT-2: 멀티라인 메시지(개행 포함)는 첫 줄만 타임스탬프가 있어 검색에서 빠졌다(28%) —
    # 개행을 ' | ' 로 이어 한 줄(머리표시 1개)로 남긴다.
    message = " | ".join(str(message).replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} [{level}] {message}"
    print(line, flush=True)
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX_BYTES:
            LOG_PATH.replace(LOG_PATH.with_name(LOG_PATH.name + ".1"))
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    if level in ("WARN", "ERROR"):  # 2026-12-30 OPT-2: WARN/ERROR 만 DB 요약(worker_log_digest · 5분 주기 flush)
        try:
            import mw_log_digest
            mw_log_digest.record(level, message)
        except Exception:  # noqa: BLE001 — 요약 기록 실패가 로그를 막지 않는다
            pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------- Supabase SQL
_DBQ_429_BACKOFF_S = 2.0       # 2027-01-02 P5 — 429 재시도 백오프(초)


def dbq_429_retry() -> int:
    """2027-01-02 P5 — DB.q() 429 재시도 횟수 스위치. env DBQ_429_RETRY(기본 0=현행) · 최대 2회.
    HTTP 429(요청 과다)일 때만 재시도한다 — DB 장애·인증 오류는 재시도하지 않고 그대로 raise."""
    raw = str(os.environ.get("DBQ_429_RETRY", "") or "").strip()
    if not raw:
        return 0
    try:
        return max(0, min(int(raw), 2))
    except ValueError:
        return 0


class DB:
    def __init__(self, ref: str, token: str):
        self.url = f"https://api.supabase.com/v1/projects/{ref}/database/query"
        self.token = token

    def q(self, sql: str):
        body = json.dumps({"query": sql}).encode()
        retries = dbq_429_retry()
        attempt = 0
        while True:
            req = urllib.request.Request(self.url, data=body, method="POST")
            req.add_header("Authorization", "Bearer " + self.token)
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", UA)
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    raw = resp.read()
                return json.loads(raw.decode("utf-8") or "null")
            except urllib.error.HTTPError as error:
                # 2027-01-02 P5 — HTTP 429(요청 과다)일 때만 백오프 후 재시도(기본 0회 · DBQ_429_RETRY=1)
                if error.code == 429 and attempt < retries:
                    attempt += 1
                    log("WARN", f"DB.q 429 — {_DBQ_429_BACKOFF_S:.0f}초 뒤 재시도({attempt}/{retries})")
                    time.sleep(_DBQ_429_BACKOFF_S)
                    continue
                raise


def lit(value) -> str:
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


# ---------------------------------------------------------------- 상태 파일
def read_state() -> dict:
    if STATE_PATH.exists():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


# state.json 은 메인 폴링 루프와 백그라운드 릴레이 스레드가 함께 쓴다 — 직렬화한다.
STATE_LOCK = threading.RLock()


def write_state(state: dict) -> None:
    with STATE_LOCK:
        tmp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STATE_PATH)


REPO_ROOT = Path(os.environ.get("LAB_REPO_ROOT") or BASE_DIR.parent)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def proc_flags() -> dict:
    """Windows 에서 subprocess 가 콘솔 창을 띄우지 않게 한다(서버 화면 깜빡임 방지)."""
    return {"creationflags": CREATE_NO_WINDOW} if CREATE_NO_WINDOW else {}
