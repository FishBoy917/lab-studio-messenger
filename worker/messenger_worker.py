#!/usr/bin/env python3
"""P1 — 사내 메신저 상시 워커 (Lab Studio 직원 방).

대표님이 관제실 사내 메신저(public.messages, sender_type='representative')에 남긴 글을
2초마다 폴링해서, 내용에 맞는 담당 직원(모아·로기·그록·마크·토리)이 **프로그램에서 직접**
답장을 남긴다. 루다(피클)가 대신 답하지 않는다.

같은 프로세스가 15초마다 Supabase `public.lab_deploy` 를 확인해 **최신 코드를 스스로 내려받아
교체·검증·재기동**한다(자동 배포 동기화). 이제 원격에서 PowerShell 을 길게 칠 필요가 없다.
직원 답장에 단계 표시(`[조사 완료]` 등)가 있으면 다음 직원에게 **한 단계씩 자동 릴레이**한다.

동작
  1. 새 대표 메시지를 읽는다 (마지막 처리 시각은 state.json에 저장 → 중복 응답 방지).
  2. 내용으로 담당 직원을 고른다 (이름 언급 우선, 유튜브 링크는 마크, 없으면 주제 키워드).
  3. 답장 직전에 **실시간 현황**(public.tasks·public.channel_counts·agents 상태·dev-status.json
     대기 순위)을 읽어 프롬프트에 넣는다 — "조회 불가/못 받았다" 답을 없앤다.
  4. 그 직원의 페르소나로 Gemini / Groq를 호출해 답장을 만든다 (실패하면 다른 제공자로 폴백).
     유튜브 링크는 마크가 Gemini에 영상(file_data file_uri)을 직접 넘겨 요약한다.
     단, 11자리 영상 ID가 `moa-to-ruda-brief.md`나 최근 기록에 이미 있으면 Gemini를 다시 부르지 않고
     "이미 [날짜]에 분석·정리된 영상입니다"와 그때 요약만 답하고 릴레이를 열지 않는다.
  5. public.messages에 sender_type='agent', sender_id=<직원> 로 INSERT 한다.
  6. 직원 상태(agents.status / status_note / last_seen_at)도 함께 갱신한다.
  7. 답장에 릴레이 표시가 있으면 다음 직원이 이어받아 답한다(최대 6단계, 메시지당 1회씩).
     `모아 [조사 완료] → 마크 [조사 검증 완료]/[조사 반려] → 로기 [조립 완료] →
      마크 [검수 통과]/[수정 요청] → 로기 [업로드 완료] → 모아 [홍보 완료]`
     유튜브 링크는 `마크 1차 분석 → 모아 적용안` **2단계에서 끝난다** — 모아가 채널·소싱 적용안을
     최종 정리해 사내 기록으로 남기는 것이 마지막이고, 그 뒤로는 어떤 단계 표시가 붙어도 이어받지 않는다.
     그 정리는 `D:\\LabStudio\\workspace\\moa-to-ruda-brief.md` 에 날짜·영상ID와 함께 누적된다(루다 참고용).
  8. 15초마다 `public.lab_deploy` 를 확인해 최신 파일을 자동 반영한다(해시 비교 → 구문 검증 →
     git commit·push → 필요하면 프로세스 재기동). 테이블이 없으면 조용히 넘어간다.
  9. 실시간 현황은 **그 직원 담당 건만** 요약해 넣는다(전체 100여 건 나열 없음).

실행
  python messenger_worker.py                 # 상시 (5초 폴링)
  python messenger_worker.py --once          # 한 번만 폴링
  python messenger_worker.py --once --dry-run    # 답장 문구만 보고 INSERT는 하지 않음
  python messenger_worker.py --once --message-id <uuid>   # 특정 글 하나만 (커서 무시)
  python messenger_worker.py --once --since 2026-12-17T12:00:00Z   # 이 시각 이후 글
  python messenger_worker.py --no-rogi        # 로기 자동개발 실행기 없이 (답장만)
  python messenger_worker.py --rogi-once      # --once 와 함께: 로기 지시 1건만 점검

설정 (.env — 코드에 비밀값을 넣지 않는다)
  SUPABASE_PAT        Supabase Management API 토큰 (scripts/api.py와 같은 방식)
  GEMINI_API_KEY      Google AI Studio 키
  GROQ_API_KEY        Groq 키 (없으면 Gemini만으로 동작)
  LAB_REF             Supabase 프로젝트 ref (기본 odqxvjmllpmpbqgrdeyv)
  WORKER_INTERVAL     폴링 주기(초, 기본 2)
  ROGI_INTERVAL       로기 자동개발 점검 주기(초, 기본 30 — rogi_runner.py)
  DEPLOY_SYNC_INTERVAL  자동 배포 확인 주기(초, 기본 15)
  WORKER_DEPLOY_SYNC 0 이면 자동 배포를 끈다(기본 켜짐)
  WORKER_TASK_NAME    작업 스케줄러 이름(기본 LabStudio_P1_MessengerWorker)
  WORKER_RESTART_TASK 재기동 도우미 작업 이름(기본 LabStudio_P1_WorkerRestart)

표준 라이브러리만 사용한다 (pythonw로 창 없이 실행 가능).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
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
DEFAULT_INTERVAL = 2
DEFAULT_ROGI_INTERVAL = 30
DEFAULT_DEPLOY_SYNC = 15
KST = timezone(timedelta(hours=9))
UA = "lab-studio-messenger-worker/1.0 (+https://fishboy917.github.io/lab-studio-messenger/)"
MAX_BODY = 900          # 모델에 넘길 대표 글 길이
HISTORY_MESSAGES = 8    # 함께 보여 줄 최근 대화 수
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


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------- Supabase SQL
class DB:
    def __init__(self, ref: str, token: str):
        self.url = f"https://api.supabase.com/v1/projects/{ref}/database/query"
        self.token = token

    def q(self, sql: str):
        body = json.dumps({"query": sql}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", UA)
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read()
        return json.loads(raw.decode("utf-8") or "null")


def lit(value) -> str:
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


# ---------------------------------------------------------------- 모델 호출
def http_json(url: str, payload: dict, headers: dict, timeout: int = 60, retries: int = 3):
    data = json.dumps(payload).encode()
    last = None
    for attempt in range(max(1, retries)):
        req = urllib.request.Request(url, data=data, method="POST")
        for key, value in headers.items():
            req.add_header(key, value)
        req.add_header("User-Agent", UA)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read(400).decode("utf-8", "replace")
            last = f"HTTP {error.code}: {detail}"
            if error.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(last) from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last = f"network: {error}"
            time