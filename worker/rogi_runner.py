#!/usr/bin/env python3
"""P1 — 로기 0원 자동개발 실행기 (rogi_runner.py).

미니PC에는 Copilot CLI 가 없다. 그래서 무료 API(Gemini / Groq) + git + gh 만으로
`public.tasks` 의 **로기 새 지시**를 실제 코드 수정 → 구문 검증 → 커밋·푸시까지 이어 간다.

흐름 (한 번에 지시 1건)
  1. `public.tasks` 에서 `assignee='로기'` + `status='pending'` 건을 고른다.
     **순서는 `dev-status.json` 대기 목록(회사·수익화 최우선 1~12번 → 개인 13~19번) 그대로**다.
     목록에 없는새 지시(대표님이 방금 내린 것)는 먼저 처리한다. 활성 시각·`start_after` 차단은 없다.
  2. `in_progress` 로 원자적 전환(update ... where status='pending' returning) → 메신저에 착수 한 줄.
  3. 지시 내용으로 대상 저장소(lab-studio-messenger / rider-manager)를 고르고, 관련 파일 목록·본문을 읽는다.
  4. 무료 API 로 **JSON 수정안**(찾을 원문 → 바꿀 원문)을 만든다.
  5. 메모리에서 먼저 적용해 보고 구문 검증(py_compile / node --check / json.loads)을 통과한 것만 실제 파일에 쓴다.
  6. 이 지시를 가리키는 `dev-status.json` 항목(`task` 앞8자리)이 있으면 **`in_progress` · 90% ·**
     **`note: "개발완료 · 루다 검수대기 (커밋해시)"`** 로 같이 바꿔 넣는다(검수 전에 혼자 닫지 않는다).
  7. `git add` → `git commit` → `git push origin main`.
  8. `public.tasks` 는 `in_progress` + `[검수대기]` 이력으로 남겨 같은 건을 다시 집지 않고,
     다음 점검에서 **다음 순위 pending 건**으로 넘어간다. 최종 완료는 루다 검수 뒤에 닫는다.

실행
  python worker/rogi_runner.py --once                # 새 지시 1건 처리 시도
  python worker/rogi_runner.py --once --dry-run      # 모델·검증까지만, 적용/커밋/푸시/DB 변경 없음
  python worker/rogi_runner.py --once --task 8f2a1c4e   # 특정 지시 하나만 (활성 시각 무시)
  python worker/rogi_runner.py                       # 상시 (기본 30초 간격)

설정 (.env — 코드에 비밀값을 넣지 않는다)
  GEMINI_API_KEY / GROQ_API_KEY   무료 API 키 (messenger_worker.py 와 같은 .env)
  ROGI_INTERVAL       점검 주기(초, 기본 30)
  ROGI_REPO           관제실 저장소 경로 (기본: 이 폴더의 상위 = lab-studio-messenger)
  ROGI_RIDER_REPO     Rider Log 저장소 경로 (기본: 상위의 형제 폴더 rider-manager)
  ROGI_MAX_PER_HOUR   한 시간에 자동 커밋할 최대 건수 (기본 6)
  ROGI_DEV_STATUS     우선순위를 읽을 dev-status.json 경로 (기본: 저장소의 dev-status.json)
  ROGI_BLOCK_DEFERRED 1 이면 `start_after` 가 미래인 지시를 건너뛴다(기본: 건너뛰지 않음)
  ROGI_MAX_FILE_BYTES 파일 하나 최대 바이트 (기본 350,000 · 2026-12-25 RF-1: 200,000 → 350,000)

안전장치
  - `.env`·비밀값·state/log/lock 파일은 수정 대상에서 제외한다. 파일 삭제는 하지 않는다.
  - 수정 파일은 한 번에 4개, 파일당 350KB(ROGI_MAX_FILE_BYTES, 기본 350,000 bytes) 까지. 찾을 원문은 그 파일 안에서 정확히 1번만 나와야 한다.
  - 구문 검증이 하나라도 실패하면 파일을 원래대로 되돌리고 `on_hold` 로 보고한다.
  - 푸시가 실패하면 시작 시점 커밋으로 `git reset --hard` 하고 `on_hold` 로 보고한다.
  - 저장소에 미커밋 변경이 있으면 손대지 않는다(사람이 작업 중인 것으로 본다).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

try:  # messenger_worker 의 DB·로그·모델 호출을 그대로 쓴다(같은 폴더).
    import messenger_worker as mw  # type: ignore
except Exception:  # 단독 실행 사고 대비 — 아래 폴백을 쓴다
    mw = None  # type: ignore

KST = timezone(timedelta(hours=9))
DEFAULT_REF = "odqxvjmllpmpbqgrdeyv"
UA = "lab-studio-rogi-runner/1.0 (+https://fishboy917.github.io/lab-studio-messenger/)"

AGENT_KEY = "rogi"
AGENT_NAME = "로기"
CODY_KEY = "cody"
CODY_NAME = "코디&프리랜서"   # 대표님 요청(2026-12-18): 임시 표기 — 철수 시 "코디"로 복원
TEAM_MEMBERS = {"rogi": "로기", "cody": "코디&프리랜서"}
TEAM_ASSIGNEES_SQL = "('로기', 'rogi', 'Rogi', '코디', '코디&프리랜서', 'cody', 'Cody')"

# 전산팀 코디(프론트·대형파일) 무료 CLI — OpenCode 무료 모델(계정·키 불필요, 제로보존 모델만)
DEFAULT_OPENCODE_MODELS = "opencode/deepseek-v4.1-flash-free,opencode/hy4-flash-free"
# 임시 유료 프리랜서 — Aider + OpenRouter (OPENROUTER_API_KEY 가 .env 에 있을 때만)
# 대표님 결정(2026-12-18 14:47): 1줄 수정만 되던 flash-lite → 중급 코딩 모델로 상향(추가 결제 없이 잔액으로 시험).
#   1순위 deepseek/deepseek-chat-v3-0324 — $0.25/$1.00 per 1M · 163k ctx(SiliconFlow) · aider 호환
#   2순위 deepseek/deepseek-chat(V3.1) — $0.32/$0.89 per 1M · 163k ctx · 모델/공급자 오류일 때만 1회 재시도
#   · google/gemini-2.5-flash 는 OpenRouter 모델 목록에서 내려가 ID 가 없음(2026-12-18 확인) → 제외
#   · claude-sonnet-4.5 처럼 건당 $1 이상 나가는 고가 모델은 기본값으로 두지 않는다.
DEFAULT_FREELANCE_MODEL = "openrouter/deepseek/deepseek-chat-v3-0324"
DEFAULT_FREELANCE_FALLBACK = "openrouter/deepseek/deepseek-chat"

STATE_NAME = "rogi_state.json"
LOG_NAME = "rogi.log"
LOG_MAX_BYTES = 2_000_000

MAX_FILES = 4                 # 한 번에 바꾸는 파일 수


def _env_positive_int(name: str, default: int) -> int:
    """정수 환경변수 — 비었거나 0 이하·숫자가 아니면 기본값."""
    try:
        value = int(str(os.environ.get(name, "")).strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


MAX_FILE_BYTES = _env_positive_int("ROGI_MAX_FILE_BYTES", 350_000)   # 파일 하나 최대 크기 (2026-12-25 RF-1: 200,000 → 350,000)
MAX_CONTEXT_CHARS = 120_000   # 모델에 넣는 코드 전체 길이
MAX_FILE_CHARS = 40_000       # 파일 하나를 모델에 넣을 때 최대 길이
COMPACT_TOTAL_CHARS = 14_000  # Groq(TPM 8,000) 폴백용 축약 컨텍스트
COMPACT_FILE_CHARS = 5_000
MAX_MODEL_ATTEMPTS = 3        # 일시 오류(503·429) 때 다음 점검에서 다시 시도
MAX_FAILS_PER_HOUR = 6        # 한 시간에 '적용 불가/보류'가 이만큼 나오면 쉰다
COOLDOWN_MIN = 10             # 쉬는 시간(분)
MAX_OUTPUT_TOKENS = 4000
DEFAULT_INTERVAL = 10          # 대기 지시가 없을 때만 쉬는 간격(처리한 건이 있으면 바로 다음 건)
DEFAULT_MAX_PER_HOUR = 6
GIT_TIMEOUT = 120

# 0원 안전장치 (2026-12-18 모아·마크 합의)
TRUNCATION_MIN_LINES = 200     # ① 이 줄 수 이상이던 기존 파일만 절단 검사
TRUNCATION_RATIO = 0.5         # ① 새 줄 수가 기존의 이 비율 미만이면 절단 사고(800dabb 재발)
BIG_FILE_LINES = 200           # ② 이 줄 수 이상은 '대형 파일' — Groq 축약 컨텍스트 폴백 금지
EMPTY_COMMIT_PREFIX = "빈 커밋 차단: "   # ② 실제 변경 0줄 커밋 차단 표식
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# 2026-12-23 TASK-067 A안 — 카드 [대상 파일] 힌트 + 신규 파일 1개 생성 카드 지원
NEWFILE_DIRECT_ENV = "ROGI_NEWFILE_DIRECT"   # 0/off 이면 신규 파일 aider 직행 끔(킬스위치, 기본 켜짐)
NEWFILE_RETRY_DELAY = 300                    # 신규 파일 aider 재시도 간격(초) — 기존 300초 쿨다운과 같게
NEWFILE_MAX_RETRIES = 2                      # 신규 파일 aider 재시도 상한(회)


def proc_flags() -> dict:
    """Windows 에서 subprocess 가 콘솔 창을 띄우지 않게 한다(서버 화면 깜빡임 방지)."""
    return {"creationflags": CREATE_NO_WINDOW} if CREATE_NO_WINDOW else {}

ALLOW_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".html", ".json", ".md", ".txt",
             ".yml", ".yaml", ".sql", ".ps1", ".sh", ".csv", ".gradle"}
DEV_STATUS_NAME = "dev-status.json"
BOOKKEEPING_FILES = {DEV_STATUS_NAME}   # 대장 파일만 바뀐 커밋은 '실제 변경 0줄'로 본다
REVIEW_PROGRESS = 90          # 개발완료·검수대기 진행률
DENY_NAMES = {".env", ".env.example", "state.json", "worker.log", "worker.log.1",
              "worker.lock", STATE_NAME, LOG_NAME, "package-lock.json",
              "ops_job.py", "restart_worker.cmd", "restart_worker.ps1"}
DENY_DIRS = {".git", "__pycache__", "node_modules", "backup", ".venv", "venv", "dist", "build"}

REPO_KEYWORDS = re.compile(r"rider|라이더|장부|ledger|배달|일과표|정산")
REPO_HINT_RE = re.compile(r"대상\s*저장소\s*[:：]\s*([A-Za-z0-9_.\-/]+)")
SKIP_TASK_RE = re.compile(r"^\s*\[?(?:P\d|R-\d|A\d|W\d)\]?\s*$")

# 전산팀 자동배분 — UI·대형파일(코디) ↔ Python·SQL·작은 모듈(로기)
UI_STRONG_RE = re.compile(
    r"app\.js|index\.html|관제실\s*UI|UI\s*수정|화면|다크\s?모드|sticky|3D\s*사무실|애니메이션|레이아웃|"
    r"프론트|버튼|모달|(?<!멀티)탭|헤더|차트|렌더링|스타일|테마|반응형|Gems|전광판|시간표|대시보드|아이콘|폰트|배지",
    re.I)
SCRIPT_STRONG_RE = re.compile(
    r"\.py\b|\.sql\b|python|sql|크론|cron|스케줄러|스크립트|마이그레이션|정산|파서|수집|봇|헬퍼|"
    r"자동화\s*모듈|worker/|rogi_runner|messenger_worker|supabase|\bdb\b|테이블|집계", re.I)


def env_flag(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "off", "false", "no")


def opencode_models() -> list[str]:
    raw = os.environ.get("ROGI_OPENCODE_MODELS", DEFAULT_OPENCODE_MODELS)
    return [item.strip() for item in raw.split(",") if item.strip()]


def classify_member(task: dict) -> str:
    """작업 성격으로 전산팀 담당을 고른다 — UI·대형파일 → 코디(cody), Python·SQL·작은 모듈 → 로기(rogi)."""
    text = ((task.get("title") or "") + " " + (task.get("description") or "")).strip()
    assignee = (task.get("assignee") or "").strip().lower()
    if assignee in ("cody", "코디", "코디&프리랜서"):
        return "cody"
    _, repo_name = pick_repo(task)
    if repo_name == "rider-manager":  # Rider Log — 프론트·대형파일
        return "cody"
    ui = len(UI_STRONG_RE.findall(text))
    script = len(SCRIPT_STRONG_RE.findall(text))
    if ui and ui >= script:
        return "cody"
    return "rogi"


def _recently_failed_freelance(state: dict, task_id: str, seconds: int = 300) -> bool:
    """같은 지시를 방금(5분 내) 프리랜서로 시도해 실패했는가 — 곧바로 재과금하지 않게."""
    at = (state.get("freelance_failed") or {}).get(task_id)
    if not at:
        return False
    try:
        ts = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - ts).total_seconds() < seconds


def is_big_file_task(task: dict, hint: dict | None = None, repo: Path | None = None) -> bool:
    """큰 파일(app.js·index.html)·Rider Log·관제실 UI 수정인가 — 프리랜서(유료) 우선 대상.

    TASK-067 필수 4: new_file_hint 가 있거나 힌트 기존 파일이 200줄 미만일 때만 big=False.
    힌트 없는 cody 카드는 기존 판정(classify_member=='cody' → True)을 그대로 유지한다.
    """
    text = ((task.get("title") or "") + " " + (task.get("description") or ""))
    if pick_repo(task)[1] == "rider-manager":
        return True
    if re.search(r"app\.js|index\.html|Rider\s*Log|라이더\s*로그", text, re.I):
        return True
    if hint and hint.get("rel"):
        if hint.get("kind") == "new":
            return False
        if hint.get("kind") == "existing" and repo is not None:
            try:
                lines = _line_count((repo / hint["rel"]).read_text(encoding="utf-8-sig", errors="replace"))
            except OSError:
                lines = None
            if lines is not None and lines < BIG_FILE_LINES:
                return False
    return classify_member(task) == "cody"


# ---------------------------------------------------------------- 설정 / 로그
def load_env() -> None:
    if mw is not None and hasattr(mw, "load_env"):
        mw.load_env()
        return
    for path in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
        if not path.exists():
            continue
        try:
            for raw in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if key.strip() and key.strip() not in os.environ:
                    os.environ[key.strip()] = value.strip().strip('"').strip("'")
        except OSError:
            continue


LOG_PATH = Path(os.environ.get("ROGI_LOG") or (BASE_DIR / LOG_NAME))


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


# ---------------------------------------------------------------- Supabase
class SimpleDB:
    """messenger_worker 를 못 불러올 때만 쓰는 최소 구현."""

    def __init__(self, ref: str, token: str):
        self.url = f"https://api.supabase.com/v1/projects/{ref}/database/query"
        self.token = token

    def q(self, sql: str):
        import urllib.request
        body = json.dumps({"query": sql}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST")
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", UA)
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8") or "null")


def lit(value) -> str:
    if mw is not None:
        return mw.lit(value)
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


def make_db(token: str):
    ref = os.environ.get("LAB_REF", DEFAULT_REF).strip() or DEFAULT_REF
    if mw is not None:
        return mw.DB(ref, token)
    return SimpleDB(ref, token)


# ---------------------------------------------------------------- 모델 호출
def _gemini(model: str, system: str, user: str, max_tokens: int = MAX_OUTPUT_TOKENS) -> str:
    if mw is not None:
        return mw.call_gemini(model, system, user)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    import urllib.request
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens},
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip()


def _groq(system: str, user: str) -> str:
    if mw is not None:
        return mw.call_groq(system, user)
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY 없음")
    import urllib.request
    payload = {
        "model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.2, "max_tokens": MAX_OUTPUT_TOKENS, "reasoning_effort": "low",
    }
    req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions",
                                 data=json.dumps(payload).encode(), method="POST")
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data["choices"][0]["message"]["content"] or "").strip()


# ---------------------------------------------------------------- 엔진 한도 휴식 (429·한도 소진 시 즉시 다른 엔진으로)
class AllEnginesBlocked(RuntimeError):
    """지금 시도할 수 있는 무료 엔진이 모두 한도·차단 휴식 중 → 다른 팀원 엔진으로 인계한다."""


QUOTA_HINT_RE = re.compile(
    r"429|quota|RESOURCE_EXHAUSTED|rate[\s_-]?limit|too many requests|exceeded|"
    r"free usage limit|usage limit|한도|credit", re.I)
TRUST_HINT_RE = re.compile(r"trust(ed)?[\s_-]?(folder|workspace)|I_TRUST_WORKSPACE|trust this directory", re.I)


def _engine_blocks(state: dict) -> dict:
    blocks = state.get("engine_block")
    if not isinstance(blocks, dict):
        blocks = {}
        state["engine_block"] = blocks
    return blocks


def engine_available(state: dict | None, name: str) -> bool:
    """state['engine_block'] 에 이름이 휴식 중이면 False. 시간이 지나면 자동 해제."""
    if state is None:
        return True
    blocks = _engine_blocks(state)
    until = blocks.get(name)
    if not until:
        return True
    if str(until) <= now_iso():
        blocks.pop(name, None)
        return True
    return False


def block_engine(state: dict, name: str, seconds: int, reason: str = "") -> None:
    seconds = max(60, int(seconds))
    until = ((datetime.now(timezone.utc) + timedelta(seconds=seconds))
             .isoformat(timespec="seconds").replace("+00:00", "Z"))
    _engine_blocks(state)[name] = until
    log("WARN", f"엔진 휴식 {name} → {until} ({seconds // 60}분) · {(reason or '')[:120]}")


def quota_cooldown_seconds(error: str, default: int = 3600) -> int:
    """429·한도 오류에서 리셋 시간(예: 'Resets in 162h30m5s')을 뽑아 대기 초를 돌려준다."""
    text = str(error or "")
    m = re.search(r"Resets?\s+in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", text)
    if m and any(m.groups()):
        h, mi, s = (int(x or 0) for x in m.groups())
        sec = h * 3600 + mi * 60 + s
        if sec > 0:
            return sec + 60
    m = re.search(r"(?:retry|try again)[^\d]{0,24}(\d+)\s*(?:s|sec|seconds)", text, re.I)
    if m:
        return int(m.group(1)) + 5
    return default


def note_engine_failure(state: dict, name: str, error: str, default_seconds: int = 3600) -> None:
    """한도 소진·인증 오류면 그 엔진을 잠시 쉬게 해 다음 작업이 곧바로 다른 엔진으로 넘어가게 한다."""
    text = str(error or "")
    if QUOTA_HINT_RE.search(text):
        block_engine(state, name, quota_cooldown_seconds(text, default_seconds), text)
    elif (TRUST_HINT_RE.search(text) or re.search(r"invalid api key", text, re.I)
          or _has_http_status_code(text, ("401", "403"))):
        block_engine(state, name, 6 * 3600, text)


# ---------------------------------------------------------------- ③ OpenRouter 401/budget 오탐 차단
def _has_http_status_code(text: str, codes: tuple[str, ...]) -> bool:
    """실제 HTTP 상태 코드 표기만 잡는다 — 줄 번호·코드 속 '401' 같은 우연한 숫자는 제외."""
    alt = "|".join(codes)
    patterns = (
        rf"\bHTTP(?:/[0-9.]+)?\s+[\"']?(?:{alt})\b",                  # HTTP/1.1 401 Unauthorized
        rf"\bclient\s+error\s+['\"](?:{alt})\b",                        # httpx Client error '401 Unauthorized'
        rf"\berror[\s_-]*code\s*[:=]\s*[\"']?(?:{alt})\b",               # Error code: 401
        rf"\bstatus(?:[\s_-]*code)?[\"']?\s*[:=]\s*[\"']?(?:{alt})\b",   # status_code=401, "status": 402
        rf"[\"']code[\"']\s*:\s*[\"']?(?:{alt})\b",                      # {"code": 401}
    )
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def freelance_block_decision(text: str) -> tuple[str, int, str] | None:
    """프리랜서(OpenRouter) 오류 본문 → 엔진 휴식 판단 (종류, 초, 사유) 또는 None.

    - Retry-After 가 있으면 그 시간만큼만 쉰다(일시 제한).
    - 실제 HTTP 401 / 402 또는 잔액 부족 JSON(insufficient_credits)일 때만 차단한다.
    - 본문에 'budget'·'credit'·'429' 단어나 '401' 숫자가 우연히 스쳐 지나갔다고는 차단하지 않는다.
    """
    raw = str(text or "")
    retry = re.search(r'Retry-After"?\s*[:=]\s*"?(\d+)', raw, re.I)
    if retry:
        return "retry_after", int(retry.group(1)) + 30, "OpenRouter 일시 제한(Retry-After)"
    if _has_http_status_code(raw, ("401",)):
        return "auth", 6 * 3600, "OpenRouter 인증 오류(HTTP 401)"
    if _has_http_status_code(raw, ("402",)) or re.search(r"\binsufficient_credits\b", raw, re.I):
        return "credit", 600, "OpenRouter 크레딧 부족 — 10분 휴식"
    return None


def apply_freelance_block(state: dict, text: str) -> tuple[str, int] | None:
    """프리랜서 오류 본문을 보고 필요할 때만 state['engine_block']['freelance'] 를 채운다."""
    decision = freelance_block_decision(text)
    if not decision:
        return None
    kind, seconds, reason = decision
    block_engine(state, "freelance", seconds, reason)
    return kind, seconds


class GroqFallbackSkipped(RuntimeError):
    """대형 파일은 Groq 축약 컨텍스트로도 0줄 실패만 반복하므로 폴백을 끊는다(②)."""


def ask_model(system: str, user: str, user_compact: str = "",
              state: dict | None = None, allow_groq: bool = True) -> tuple[str, str]:
    """무료 라우트를 순서대로 시도한다. (응답, 모델 라벨)

    Gemini 는 긴 컨텍스트를 그대로, Groq 무료 티어는 분당 토큰 한도(8,000)가 있어
    축약한 컨텍스트(user_compact)로 넘긴다.
    한도·429 로 쉬는 중인 엔진(state['engine_block'])은 건너뛰고 곧바로 다음 엔진으로 넘어간다.
    allow_groq=False 이면 Groq 폴백을 시도하지 않는다(대형 파일 0줄 편집 반복 방지).
    """
    models = [item.strip() for item in
              (os.environ.get("ROGI_GEMINI_MODELS")
               or "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-flash-lite-latest").split(",")
              if item.strip()]
    routes = [(f"gemini:{model}", (lambda m=model: _gemini(m, system, user))) for model in models]
    if allow_groq:
        routes.append((f"groq:{os.environ.get('GROQ_MODEL', 'openai/gpt-oss-120b')}",
                       lambda: _groq(system, user_compact or user)))
    errors = []
    tried = 0
    for label, call in routes:
        engine_key = label.split(":", 1)[0]
        if not engine_available(state, engine_key):
            errors.append(f"{label} → 한도 휴식 중")
            continue
        tried += 1
        try:
            text = call()
            if text and text.strip():
                return text, label
            errors.append(f"{label} → 빈 응답")
        except Exception as error:  # 다음 후보로
            errors.append(f"{label} → {error}")
            log("WARN", f"모델 실패 {label}: {str(error)[:200]}")
            if state is not None:
                note_engine_failure(state, engine_key, str(error), 3600)
    if tried == 0:
        raise AllEnginesBlocked("모든 무료 API 엔진이 한도 휴식 중: " + " | ".join(errors)[:300])
    if not allow_groq:
        raise GroqFallbackSkipped("대형 파일 수정은 Groq 축약 컨텍스트로 불가 — Groq 폴백 생략: "
                                  + " | ".join(errors)[:300])
    raise RuntimeError("모든 모델 실패: " + " | ".join(errors))


def parse_json_object(text: str) -> dict:
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("JSON 객체를 찾지 못했습니다")
    return json.loads(raw[start:end + 1])


# ---------------------------------------------------------------- 상태 파일
def state_path() -> Path:
    base = Path(os.environ.get("WORKER_STATE_DIR") or BASE_DIR)
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = Path("/tmp")
    return base / STATE_NAME


def read_state() -> dict:
    path = state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def write_state(state: dict) -> None:
    path = state_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- DB 조회/기록
def dev_status_paths() -> list[Path]:
    """우선순위를 읽을 dev-status.json 후보(환경변수 → 저장소 → 워커 폴더 상위)."""
    paths: list[Path] = []
    env = os.environ.get("ROGI_DEV_STATUS", "").strip()
    if env:
        paths.append(Path(env))
    for repo in repos_to_check():
        paths.append(repo / DEV_STATUS_NAME)
    paths.append(BASE_DIR.parent / DEV_STATUS_NAME)
    return paths


def dev_status_rank() -> dict[str, int]:
    """dev-status.json 대기 목록 순서 → {task 앞8자리: 순위(0부터)}.

    회사·수익화 상위 → 개인 후순위 순서가 파일 순서 그대로 들어 있다.
    """
    for path in dev_status_paths():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        rank: dict[str, int] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            prefix = str(item.get("task") or "").strip()[:8]
            if not prefix:
                continue
            if str(item.get("status") or "").lower() not in ("pending", ""):
                continue
            rank.setdefault(prefix, len(rank))
        if rank:
            return rank
    return {}


def reset_stale_in_progress(db) -> str:
    """중간에 끊긴 실행이 잡고 놓은(in_progress 이지만 검수대기 아님·10분 이상 경과) 전산팀 지시를 pending 으로 되돌린다."""
    sql = f"""
    select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
      select t.id::text as id, t.title from public.tasks t
      where t.status = 'in_progress' and t.assignee in {TEAM_ASSIGNEES_SQL}
        and t.updated_at < now() - interval '10 minutes'
        and coalesce((select e.details->>'review' from public.task_events e
                      where e.task_id = t.id and e.event_type = 'status_changed'
                      order by e.created_at desc limit 1), '') <> '검수대기'
      order by t.updated_at limit 3) x
    """
    try:
        rows = db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"멈춘 지시 확인 실패: {str(error)[:120]}")
        return ""
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    done = []
    for item in data or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        set_status(db, item["id"], "pending", {"reason": "중단된 실행 복구 — pending 으로 되돌림"},
                   from_status="in_progress")
        log("WARN", f"멈춘 in_progress 지시 {item['id'][:8]} → pending 복구: {(item.get('title') or '')[:40]}")
        done.append(item["id"][:8])
    return ",".join(done)


def select_task(db, task_hint: str = "", limit: int = 60,
                exclude_ids: set[str] | None = None) -> dict | None:
    """로기 pending 지시 1건 — dev-status 대기 목록 순서대로, 목록에 없는새 지시는 먼저."""
    where = [f"t.assignee in {TEAM_ASSIGNEES_SQL}", "t.status = 'pending'"]
    if task_hint:
        where.append(f"t.id::text like {lit(task_hint.lower() + '%')}")
    sql = f"""
    select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
      select t.id::text as id, t.title, coalesce(t.description, '') as description,
             t.status, t.assignee, t.created_at::text as created_at,
             exists(select 1 from public.task_events e
                    where e.task_id = t.id and e.to_status = 'on_hold') as had_hold,
             coalesce((select jsonb_agg(e.details)::text from public.task_events e
                       where e.task_id = t.id and e.event_type = 'created'), '[]') as created_details
      from public.tasks t
      where {' and '.join(where)}
      order by t.created_at
      limit {limit}
    ) as x
    """
    rows = db.q(sql)
    data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    items = [item for item in (data or []) if isinstance(item, dict)]
    if exclude_ids:
        items = [item for item in items if item.get("id") not in exclude_ids]
    if not items:
        return None
    if os.environ.get("ROGI_BLOCK_DEFERRED", "").strip().lower() in ("1", "true", "yes"):
        kept = []
        for item in items:
            if is_deferred(item):
                log("INFO", f"건너뜀(start_after 미래) {item['id'][:8]}: {(item.get('title') or '')[:40]}")
                continue
            kept.append(item)
        items = kept
        if not items:
            return None
    if task_hint:
        return items[0]
    rank = dev_status_rank()
    if not rank:
        return items[0]
    unknown = [item for item in items if item["id"][:8] not in rank]
    known = sorted((item for item in items if item["id"][:8] in rank),
                   key=lambda item: rank[item["id"][:8]])
    if unknown:  # 목록에 없는새 지시(대표님이 방금 내린 것)는 먼저
        return unknown[0]
    picked = known[0]
    log("INFO", f"작업지시서 {rank[picked['id'][:8]] + 1}순위 선택 {picked['id'][:8]}: "
                 f"{(picked.get('title') or '')[:50]}")
    return picked


def is_deferred(task: dict) -> bool:
    """`start_after` 가 미래인 지시(예: 2026-12-22 미니PC 이후)인가.

    대표님이 2026-12-18 에 `12/22` 기준을 전부 빼고 오늘부터 진행하라고 해서 **기본은 막지 않는다.**
    ROGI_BLOCK_DEFERRED=1 을 주었을 때만 쓰는 옛 안전장치다.
    """
    text = (task.get("description") or "") + " " + (task.get("created_details") or "")
    if "start_after" not in text:
        return False
    match = re.search(r"start_after\"?\s*[:\s]\s*\"?(\d{4}-\d{2}-\d{2})", text)
    if not match:
        return True
    try:
        start = datetime.strptime(match.group(1), "%Y-%m-%d").replace(tzinfo=KST)
    except ValueError:
        return True
    return start > datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)


def claim_task(db, task_id: str) -> bool:
    sql = f"""
    update public.tasks set status = 'in_progress', updated_at = now()
    where id = {lit(task_id)}::uuid and status = 'pending'
    returning id::text as id
    """
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def set_status(db, task_id: str, status: str, details: dict, from_status: str = "in_progress",
               agent_key: str = AGENT_KEY) -> None:
    sql = f"""
    with upd as (
      update public.tasks set status = {lit(status)}, updated_at = now()
      where id = {lit(task_id)}::uuid
      returning id
    )
    insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, actor_id, details)
    select upd.id, 'status_changed', {lit(from_status)}, {lit(status)}, 'agent',
           (select id from public.agents where agent_key = {lit(agent_key)}),
           {lit(json.dumps(details, ensure_ascii=False))}::jsonb
    from upd
    returning task_id::text as id
    """
    try:
        db.q(sql)
    except Exception as error:
        log("WARN", f"상태 기록 실패 {task_id[:8]} → {status}: {error}")


def say(db, body: str, task_id: str = "", agent_key: str = AGENT_KEY) -> None:
    """담당 직원(로기/코디) 명의로 메신저에 한 줄 남긴다(사내 메신저 = public.messages)."""
    sql = f"""
    insert into public.messages (task_id, sender_type, sender_id, body)
    values ({lit(task_id) + '::uuid' if task_id else 'null'}, 'agent',
            (select id from public.agents where agent_key = {lit(agent_key)}),
            {lit(body[:2000])})
    returning id::text as id
    """
    try:
        db.q(sql)
    except Exception as error:
        log("WARN", f"메신저 기록 실패: {error}")


def touch_agent(db, status: str, note: str, agent_key: str = AGENT_KEY) -> None:
    if mw is not None:
        mw.touch_agent(db, agent_key, status, note)
        return
    sql = ("update public.agents set "
           f"status = {lit(status)}, status_note = {lit(note[:200])}, status_at = now(), "
           f"last_seen_at = now() where agent_key = {lit(agent_key)}")
    try:
        db.q(sql)
    except Exception:
        pass


# ---------------------------------------------------------------- 3단 동시 중단 (보류·취소·반려)
STOP_STATUSES = ("on_hold", "cancelled", "canceled", "rejected")
_ACTIVE = {"task_id": "", "pids": []}
_STOP_RECORDED: set = set()


def procs_path() -> Path:
    base = BASE_DIR / "state"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return base / "rogi_procs.json"


def write_procs() -> None:
    """실행 중 지시 id 와 자식 PID 목록 — 워커 감시 스레드가 5초마다 읽는다."""
    try:
        if not _ACTIVE.get("task_id"):
            return
        procs_path().write_text(
            json.dumps({"task_id": _ACTIVE["task_id"], "pids": list(_ACTIVE.get("pids") or []),
                        "at": now_iso()}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def clear_procs() -> None:
    try:
        procs_path().unlink()
    except OSError:
        pass


def kill_pid_tree(pid: int) -> None:
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30,
                           **proc_flags())  # 2026-12-26 CNW-5: 숨은 콘솔 창 방지
        else:
            os.kill(int(pid), 9)
    except Exception:  # noqa: BLE001
        pass


def task_status(db, task_id: str) -> str:
    try:
        rows = db.q(f"select status from public.tasks where id = {lit(task_id)}::uuid")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"지시 상태 재확인 실패 {task_id[:8]}: {str(error)[:120]}")
        return ""
    if isinstance(rows, list) and rows:
        return str(rows[0].get("status") or "")
    return ""


def record_abort(db, task_id: str, status: str, source: str = "rogi_runner") -> None:
    """보류·취소·반려 감지 — task_events('aborted') 1건 + agents idle (지시당 한 번만)."""
    if task_id in _STOP_RECORDED:
        return
    _STOP_RECORDED.add(task_id)
    details = {"reason": f"task_status_{status}", "source": source, "status": status}
    sql = ("insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, actor_id, details) "
           f"values ({lit(task_id)}::uuid, 'aborted', 'in_progress', {lit(status)}, 'agent', "
           f"(select id from public.agents where agent_key = {lit(AGENT_KEY)}), "
           f"{lit(json.dumps(details, ensure_ascii=False))}::jsonb)")
    try:
        db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"중단 기록 실패 {task_id[:8]}: {str(error)[:120]}")
    note = f"지시 중단({status}) — {task_id[:8]} 실행 종료"
    touch_agent(db, "idle", note, agent_key=AGENT_KEY)
    try:
        db.q("update public.agents set status = 'idle', status_note = " + lit(note[:200])
             + ", status_at = now() where agent_key = 'cody' and status = 'working'")
    except Exception:  # noqa: BLE001
        pass
    log("INFO", f"지시 중단 {task_id[:8]} — status={status} · 자식 프로세스 종료 · agents idle")


def stopped_or_none(db, task_id: str, source: str = "rogi_runner") -> str | None:
    """보류·취소·반려로 바뀌었으면 종료 조치 후 그 status 를 돌려준다(아니면 None)."""
    status = task_status(db, task_id)
    if status and status not in ("pending", "in_progress"):
        for pid in list(_ACTIVE.get("pids") or []):
            kill_pid_tree(int(pid))
        _ACTIVE["pids"] = []
        record_abort(db, task_id, status, source=source)
        clear_procs()
        return status
    return None


def watchdog_tick(db) -> None:
    """메신저 워커 감시 스레드(5초)가 부른다 — 실행 중 지시가 보류·취소·반려됐으면 자식 종료."""
    task_id = ""
    pids: list = []
    path = procs_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            task_id = str(data.get("task_id") or "")
            pids = [int(x) for x in (data.get("pids") or []) if str(x).isdigit()]
        except (OSError, ValueError):
            pass
    if not task_id:
        return
    status = task_status(db, task_id)
    if status not in STOP_STATUSES:
        return
    for pid in pids:
        kill_pid_tree(pid)
    if _ACTIVE.get("task_id") == task_id:
        _ACTIVE["pids"] = []
    record_abort(db, task_id, status, source="rogi_stop_watchdog")
    clear_procs()
    log("INFO", f"감시 종료 — 지시 {task_id[:8]} status={status}")


def reassign_task(db, task_id: str, member: str) -> None:
    """전산팀 자동배분 결과를 tasks.assignee 에 남긴다(로기 ↔ 코디)."""
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    sql = (f"update public.tasks set assignee = {lit(member_name)}, updated_at = now() "
           f"where id = {lit(task_id)}::uuid returning id::text as id")
    try:
        db.q(sql)
    except Exception as error:
        log("WARN", f"담당 자동배분 저장 실패 {task_id[:8]}: {error}")


# ---------------------------------------------------------------- dev-status 동기화
def mark_dev_status_review(repo: Path, task_id: str) -> tuple[str, str, str] | None:
    """이 지시(task 앞8자리)를 가리키는 dev-status.json 항목을 'in_progress · 90% · 검수대기'로.

    로기는 검수 전에 혼자 완료로 닫지 않는다(대표님 지시 — "개발완료 OR 검수예정 이등 상태만 변경").
    화면(app.js)은 DB tasks 상태를 우선 쓰고 없을 때만 dev-status 상태를 쓰므로,
    DB 상태를 in_progress 로 두고 여기서는 진행률·note 만 채운다(모르는 상태값을 만들지 않는다).
    돌아오는 값: (저장소 안 상대경로, 코드, 새 파일 내용) — 해당 항목이 없으면 None.
    """
    prefix = (task_id or "")[:8]
    if not prefix:
        return None
    target = None
    for path in dev_status_paths():
        try:
            path.resolve().relative_to(repo.resolve())
        except (ValueError, OSError):
            continue
        target = path
        break
    if target is None:
        target = repo / DEV_STATUS_NAME
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        log("WARN", f"dev-status.json 읽기 실패 — 검수대기 기록 건너뜀: {error}")
        return None
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    hit = None
    for item in items:
        if isinstance(item, dict) and str(item.get("task") or "").strip()[:8] == prefix:
            hit = item
            break
    if hit is None:
        return None
    now = datetime.now(KST)
    hit["status"] = "in_progress"
    hit["progress"] = REVIEW_PROGRESS
    hit["period"] = now.strftime("%Y-%m-%d")
    hit["reviewer"] = hit.get("reviewer") or "루다"
    hit.pop("statusOverride", None)
    hit["note"] = "개발완료 · 루다 검수대기"
    data["updated"] = now.isoformat(timespec="seconds")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    rel = str(target.resolve().relative_to(repo.resolve())).replace("\\", "/")
    return rel, str(hit.get("code") or ""), text


# ---------------------------------------------------------------- git
def git(repo: Path, *args: str, timeout: int = GIT_TIMEOUT) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                              timeout=timeout, **proc_flags())
    except (OSError, subprocess.TimeoutExpired) as error:
        return 124, f"git 실행 실패: {error}"
    out = (proc.stdout or b"").decode("utf-8", "replace") + (proc.stderr or b"").decode("utf-8", "replace")
    return proc.returncode, out.strip()


def repo_dirty(repo: Path) -> str:
    """사람이 작업 중인 변경(추적 중인 파일의 수정·스테이징)만 돌려준다.

    새 파일(??)은 배포 백업·산출물 같은 잡동사니일 뿐이라 막지 않는다.
    """
    code, out = git(repo, "status", "--porcelain")
    if code != 0:
        return f"git status 실패: {out[:200]}"
    tracked = [line for line in out.splitlines() if line.strip() and not line.startswith("??")]
    return "\n".join(tracked)


def pick_repo(task: dict) -> tuple[Path, str]:
    text = (task.get("title") or "") + " " + (task.get("description") or "")
    default = Path(os.environ.get("ROGI_REPO") or BASE_DIR.parent).resolve()
    rider = Path(os.environ.get("ROGI_RIDER_REPO") or (BASE_DIR.parent.parent / "rider-manager")).resolve()
    hint = REPO_HINT_RE.search(text)  # 지시문에 `대상 저장소: <이름>` 이 있으면 그 저장소를 먼저 믿는다
    if hint:
        name = hint.group(1).strip().strip("/").rstrip(".").strip()
        target = rider if name == rider.name else default if name == default.name else None
        if target is not None and target.exists():
            return target, target.name
        log("WARN", f"대상 저장소 지정을 적용하지 못했습니다({name}) — 기본 경로로 갑니다")
    # 관제실(lab-studio-messenger) 단서가 뚜렷하면 그쪽 — 본문에 rider-manager 가 스쳐 언급돼도 넘어가지 않는다
    rider_specific = re.search(r"rider\s*log|라이더\s*로그|rider-manager\s*(앱|UI|저장소|화면)|주간\s*목표\s*탭", text, re.I)
    if rider_specific and rider.exists():
        return rider, "rider-manager"
    if re.search(r"lab-studio-messenger|관제실|app\.js|index\.html", text, re.I):
        return default, default.name
    if REPO_KEYWORDS.search(text) and rider.exists():
        return rider, "rider-manager"
    return default, default.name


def repos_to_check() -> list[Path]:
    """점검 대상 저장소(존재하는 .git 만)."""
    default = Path(os.environ.get("ROGI_REPO") or BASE_DIR.parent).resolve()
    rider = Path(os.environ.get("ROGI_RIDER_REPO") or (BASE_DIR.parent.parent / "rider-manager")).resolve()
    return [path for path in (default, rider) if (path / ".git").exists()]


def dirty_repo_note() -> str:
    """미커밋 변경이 있는 저장소 이름·첫 줄. 없으면 빈 문자열.

    사람이 작업 중인 저장소를 건드리지 않기 위해, 지시를 집기 **전에** 점검한다.
    (집은 뒤에 걸리면 30초마다 같은 보류 메시지가 반복되므로 여기서 조용히 건너뛴다.)"""
    for repo in repos_to_check():
        out = repo_dirty(repo)
        if out:
            return f"{repo.name}: {out.splitlines()[0][:80]}"
    return ""


def auto_clean_dirty_repos() -> str:
    """직전 작업이 남긴 미커밋 변경(추적 파일 수정)을 안전하게 stash 해 두고 작업을 계속한다.

    대표님 지시(2026-12-18): 잔여물 때문에 '저장소 미커밋 변경 대기'로 종일 멈추지 않는다.
    유실 방지 — `git stash push -u` 로 보관하므로 나중에 `git stash list` 로 꺼낼 수 있다.
    """
    cleaned = []
    for repo in repos_to_check():
        out = repo_dirty(repo)
        if not out:
            continue
        code, res = git(repo, "stash", "push", "-u", "-m", "auto-clean before task")
        if code == 0 and "No local changes" not in res:
            cleaned.append(repo.name)
            log("WARN", f"미커밋 잔여 변경 stash 보관 — {repo.name}: {(res.splitlines()[0] if res else '')[:100]}")
        else:
            log("WARN", f"미커밋 잔여 stash 실패 — {repo.name}: {res[:160]}")
    return ",".join(cleaned)


def recover_interrupted(db, state: dict) -> str:
    """프로세스가 바뀌었을 때(재기동 등) 앞선 실행이 남긴 변경을 정리한다.

    로기 지시가 in_progress 인데 저장소가 더러우면 그 변경은 중간에 죽은 CLI 엔진의
    산출물로 보고 되돌린 뒤, 지시를 pending 으로 돌려 다시 잡게 한다(무한 대기 방지).
    프로세스당 한 번만 수행해 사람이 작업 중인 변경을 반복해 건드리지 않는다.
    """
    if state.get("recovered_pid") == os.getpid():
        return ""
    state["recovered_pid"] = os.getpid()
    if not dirty_repo_note():
        return ""
    try:
        rows = db.q(f"""
        select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
          select t.id::text as id from public.tasks t
          where t.status = 'in_progress' and t.assignee in {TEAM_ASSIGNEES_SQL}
            and t.updated_at < now() - interval '90 seconds'
            and coalesce((select e.details->>'review' from public.task_events e
                          where e.task_id = t.id and e.event_type = 'status_changed'
                          order by e.created_at desc limit 1), '') <> '검수대기'
          order by t.updated_at limit 2) x
        """)
        data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    except Exception as error:  # noqa: BLE001
        log("WARN", f"중단 실행 복구 조회 실패: {str(error)[:160]}")
        return ""
    ids = [item["id"] for item in (data or []) if isinstance(item, dict)]
    if not ids:
        return ""
    reverted = []
    for repo in repos_to_check():
        out = repo_dirty(repo)
        if not out:
            continue
        files = [parse_porcelain_path(line) for line in out.splitlines() if line.strip()]
        files = [rel for rel in files if rel]
        if files:
            git(repo, "checkout", "--", *files)
            reverted.append(f"{repo.name}:{len(files)}")
            log("WARN", f"중단된 실행의 변경을 되돌림 — {repo.name} {files[:4]}")
    for tid in ids:
        set_status(db, tid, "pending", {"reason": "중단된 실행 복구(변경 되돌림)"}, from_status="in_progress")
        log("WARN", f"중단된 지시 {tid[:8]} 를 pending 으로 되돌림")
    return ", ".join(reverted)


# ---------------------------------------------------------------- 파일 고르기
def safe_relpath(rel: str) -> str | None:
    rel = (rel or "").replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None
    parts = Path(rel).parts
    if any(part in DENY_DIRS or part == ".opencode" or part.startswith(".aider") for part in parts[:-1]):
        return None
    if (Path(rel).name in DENY_NAMES or Path(rel).name.startswith(".env")
            or Path(rel).name.startswith(".aider")):
        return None
    if Path(rel).suffix.lower() not in ALLOW_EXT:
        return None
    return rel


def list_repo_files(repo: Path) -> list[str]:
    code, out = git(repo, "ls-files")
    files = []
    if code == 0:
        for line in out.splitlines():
            rel = safe_relpath(line)
            if rel:
                files.append(rel)
    if not files:  # git 이 없거나 비어 있으면 직접 훑는다
        for path in repo.rglob("*"):
            if path.is_file():
                rel = safe_relpath(str(path.relative_to(repo)))
                if rel:
                    files.append(rel)
    return files


TARGET_HINT_LINE_RE = re.compile(r"^\s*(?:[-*+]\s*)?(?:\*\*)?\[대상 파일\](?:\*\*)?\s*(.*)$")
TARGET_HINT_TOKEN_RE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_./-]*\.[A-Za-z0-9]+")


def _inside_repo(repo: Path, rel: str) -> bool:
    """정규화(resolve) 뒤에도 저장소 안에 있는 상대 경로인가."""
    try:
        (repo / rel).resolve().relative_to(repo.resolve())
    except (ValueError, OSError):
        return False
    return True


def target_file_hint(text: str, repo: Path, files: list[str]) -> dict:
    """카드 본문의 [대상 파일] 줄에서 대상 경로 힌트 1개를 뽑는다(TASK-067 A안).

    - 백틱 유무와 무관하게 줄 시작 앵커(- **[대상 파일]** ...)의 같은 줄에서 worker/xxx.py 꼴 토큰만 모은다.
    - 후보 0개·2개 이상, 또는 화이트리스트(safe_relpath: repo 상대 경로·허용 확장자·
      .env·비밀/설정·..·절대 경로 거부 + 정규화 후 repo 내부 확인) 밖이면 "힌트 없음 + 로그 1줄"로 기존 흐름.
    - 돌려주는 값: {"rel": str|None, "kind": "new"|"existing"|"", "note": str}
    """
    candidates: list[str] = []
    for line in (text or "").splitlines():
        match = TARGET_HINT_LINE_RE.match(line)
        if not match:
            continue
        for token in TARGET_HINT_TOKEN_RE.findall(match.group(1)):
            if "/" in token and token not in candidates:
                candidates.append(token)
    if len(candidates) != 1:
        note = f"대상 파일 힌트 없음 — [대상 파일] 줄 후보 {len(candidates)}개 (기존 흐름)"
        log("INFO", note)
        return {"rel": None, "kind": "", "note": note}
    raw = candidates[0]
    rel = safe_relpath(raw)
    if not rel or not _inside_repo(repo, rel):
        note = f"대상 파일 힌트 없음 — 허용되지 않는 경로({raw[:80]}) (기존 흐름)"
        log("INFO", note)
        return {"rel": None, "kind": "", "note": note}
    kind = "existing" if rel in files else "new"
    note = f"대상 파일 힌트 {kind}: {rel}"
    log("INFO", note)
    return {"rel": rel, "kind": kind, "note": note}


def has_real_content(rel: str, text: str) -> bool:
    """빈 파일·자리표시자만 있는 파일인가(커밋 조건 '파일 비어 있지 않음').

    - 빈 파일(공백뿐)·모듈 docstring 뿐인 파이썬 파일 → False
    - 파이썬: docstring·주석·pass 를 걷어낸 실제 코드가 없고 남은 줄이 2줄 이하인
      자리표시자(예: `# placeholder for ...`) → False
    - JS/TS: 블록·라인 주석을 걷어낸 실제 코드가 없고 남은 줄이 2줄 이하 → False
    """
    if not (text or "").strip():
        return False
    suffix = Path(rel).suffix.lower()
    if suffix == ".py":
        body = (text or "").lstrip()
        m = re.match(r"(?:[rRuUbB]{0,2})(\"\"\"|''')", body)
        if m:
            end = body.find(m.group(1), m.end())
            if end >= 0:
                body = body[end + len(m.group(1)):]
        nonblank = [ln for ln in body.splitlines() if ln.strip()]
        code = [ln for ln in nonblank if not ln.strip().startswith("#") and ln.strip() != "pass"]
        if code:
            return True
        return len(nonblank) > 2
    if suffix in (".js", ".jsx", ".ts", ".tsx"):
        no_block = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        nonblank = [ln for ln in no_block.splitlines() if ln.strip()]
        code = [ln for ln in nonblank if not ln.strip().startswith("//")]
        if code:
            return True
        return len(nonblank) > 2
    return True


def tokens(text: str) -> set[str]:
    words = re.findall(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9_./-]{2,}", text or "")
    return {word.lower() for word in words}


# 한글 지시 낱말 → 저장소 파일 이름 단서(영문). rider-manager(React TS)처럼 파일명이 영문인 저장소에서
# 키워드 점수가 0이 되어 README 만 골라지는 문제를 막는다.
KO_PATH_HINTS = {
    "주간": ["week", "weekly"], "월간": ["month", "monthly"], "연간": ["annual", "year"],
    "목표": ["goal", "target", "performance"], "출금": ["withdraw", "withdrawal"],
    "방어": ["defense", "defend"], "일과": ["schedule", "daymanager", "day"],
    "일과표": ["schedule", "daymanager"], "정산": ["settlement"], "지출": ["expense"],
    "매출": ["revenue", "ledger"], "장부": ["ledger", "revenue"], "설정": ["settings"],
    "요약": ["summary"], "헤더": ["header"], "탭": ["tab", "tabs"], "트래픽": ["traffic"],
    "채널": ["channel"], "결제": ["payment"], "할부": ["installment"], "카드": ["card", "bills"],
    "보험": ["insurance"], "날씨": ["weather"], "안전": ["safety", "riding"], "브리핑": ["brief", "briefing"],
    "주차": ["week", "weekly"], "상단": ["header", "top"], "고정": ["sticky", "fixed"],
    "다크": ["dark", "theme"], "사무실": ["office"], "제휴": ["affiliate"], "링크": ["link", "hub"],
    "차트": ["chart", "traffic"], "스케줄": ["schedule"], "근무": ["schedule", "day"],
    "로그인": ["login", "auth"], "메시지": ["message", "thread"], "하단": ["bottom", "nav"],
    "버튼": ["button", "btn"], "모달": ["modal"], "정산서": ["settlement"], "상환": ["debt"],
    "기상": ["wake", "schedule"], "게이지": ["progress", "gauge"],
    "개발현황": ["dev"], "진행율": ["dev"], "인증": ["auth"], "매직링크": ["auth"],
    "gems": ["gems"], "젬": ["gems"], "메신저": ["chat", "message"], "채팅": ["chat"],
    "스레드": ["chat", "thread"], "릴레이": ["relay"], "전직원": ["broadcast"],
    "하트비트": ["heartbeat", "ops"], "재기동": ["restart", "deploy"], "계절": ["season"],
    "전광판": ["iot"], "시간표": ["schedule"],
}


def score_files(files: list[str], instruction: str, title: str) -> list[str]:
    text = (instruction or "") + " " + (title or "")
    words = tokens(instruction) | tokens(title)
    for ko, ens in KO_PATH_HINTS.items():
        if ko in text:
            words.update(ens)
    scored = []
    for rel in files:
        rel_low = rel.lower()
        hits = sum(1 for word in words if word in rel_low)
        # Only add hits for messenger_worker/rogi_runner if explicitly mentioned in instruction
        if "messenger_worker.py" in instruction or "rogi_runner.py" in instruction:
            if rel.endswith(("worker/messenger_worker.py", "worker/rogi_runner.py")):
                hits += 1
        if hits:
            scored.append((hits, rel))
    scored.sort(key=lambda item: (-item[0], len(item[1])))
    picked = [rel for _hits, rel in scored[:12]]
    if not picked:  # 단서가 없으면 문서·워커부터
        for rel in ("worker/README.md", "README.md"):
            if rel in files:
                picked.append(rel)
        # Exclude rogi_runner.py and messenger_worker.py unless explicitly mentioned
        picked += [rel for rel in files if rel.endswith((".md",)) and 
                  "rogi_runner.py" not in rel and "messenger_worker.py" not in rel][:4]
    return picked[:12]


SELECT_SYSTEM = (
    "너는 저장소에서 고칠 파일을 고르는 개발자다. JSON 하나만 출력한다. 설명·코드펜스 금지.\n"
    "형식: {\"files\": [\"경로\", ...], \"plan\": \"한 문장\"}\n"
    "아래 목록에 있는 경로만 쓴다. 지시를 수행하는 데 꼭 필요한 파일만 최대 4개 고른다."
)

PATCH_SYSTEM = (
    "너는 저장소 코드를 고치는 개발자다. 아래 '지시'를 **최소 변경**으로 수행한다.\n"
    "출력은 JSON 하나만. 설명·코드펜스·머리말 금지.\n"
    "형식: {\"summary\": \"한 문장\", \"changes\": [{\"path\": \"경로\", \"find\": \"바꿀 원문\", "
    "\"replace\": \"새 원문\"}], \"commit_message\": \"영문 70자 이내\"}\n"
    "규칙:\n"
    "1. path 는 아래 '파일' 목록에 있는 경로만 쓴다. 새 파일은 \"new_file\": true 를 함께 쓰고 find 는 \"\" 로 둔다.\n"
    "2. find 는 그 파일 안에서 **정확히 한 번만** 나오는 짧은 원문이다. 공백·들여쓰기·줄바꿈을 그대로 옮긴다.\n"
    "3. 지시에 직접 필요한 변경만 한다. 대규모 리팩터링·주석 추가·파일 삭제·의존성 변경은 하지 않는다.\n"
    "4. 비밀값(.env·토큰·비밀번호)은 읽지도 쓰지도 않는다.\n"
    "5. 지시가 코드 수정이 아니거나 근거가 부족하면 changes 를 빈 배열로 두고 summary 에 이유를 쓴다.\n"
    "6. 기존 동작을 깨뜨릴 수 있는 변경(함수 시그니처 변경, 전역 삭제)은 하지 않는다."
)


def read_text(repo: Path, rel: str, limit: int = MAX_FILE_CHARS) -> str:
    path = repo / rel
    try:
        if path.stat().st_size > MAX_FILE_BYTES * 4:
            return ""
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    if len(text) > limit:
        text = text[:limit] + "\n… (이하 생략)"
    return text


def build_context(files: dict[str, str], per_file: int = MAX_FILE_CHARS,
                  total_limit: int = MAX_CONTEXT_CHARS) -> str:
    chunks = []
    total = 0
    for rel, text in files.items():
        body = text if len(text) <= per_file else text[:per_file] + "\n… (이하 생략)"
        block = f"=== 파일: {rel} ===\n{body}\n"
        if total + len(block) > total_limit:
            break
        chunks.append(block)
        total += len(block)
    return "\n".join(chunks)


# ---------------------------------------------------------------- 수정안
def plan_files(instruction: str, title: str, files: list[str],
               state: dict | None = None, allow_groq: bool = True,
               hint: dict | None = None) -> tuple[list[str], str]:
    hint_rel = (hint or {}).get("rel") or ""
    if hint_rel and (hint or {}).get("kind") == "new":
        return [hint_rel], "대상 파일 힌트(신규)"
    candidates = score_files(files, instruction, title)
    if hint_rel and hint_rel in files:  # 기존 파일 힌트는 후보 1순위로 고정한다
        candidates = [hint_rel] + [rel for rel in candidates if rel != hint_rel]
    if len(candidates) <= 8:
        return candidates, ("대상 파일 힌트+키워드 점수" if hint_rel else "키워드 점수")
    listing = "\n".join(candidates)
    user = f"[지시]\n{title}\n{instruction[:1500]}\n\n[파일 목록]\n{listing}"
    try:
        text, label = ask_model(SELECT_SYSTEM, user, state=state, allow_groq=allow_groq)
        data = parse_json_object(text)
        picked = [safe_relpath(rel) for rel in data.get("files", []) if isinstance(rel, str)]
        picked = [rel for rel in picked if rel and rel in files]
        if picked:
            if hint_rel and hint_rel in files:
                picked = [hint_rel] + [rel for rel in picked if rel != hint_rel]
            log("INFO", f"파일 선택({label}): {picked}")
            return picked[:MAX_FILES], f"모델 선택({label})"
    except Exception as error:
        log("WARN", f"파일 선택 실패 — 키워드 점수로 대체: {error}")
    return candidates[:6], ("대상 파일 힌트+키워드 점수" if hint_rel else "키워드 점수")


def make_patch(instruction: str, title: str, files: dict[str, str], repo: Path,
               state: dict | None = None, allow_groq: bool = True,
               hint: dict | None = None) -> tuple[dict, str]:
    head = f"[지시]\n제목: {title}\n{instruction[:2500]}\n\n[저장소] {repo.name}\n\n"
    system = PATCH_SYSTEM
    if hint and hint.get("rel") and hint.get("kind") == "new":
        rel = hint["rel"]
        head += (f"[신규 파일] {rel} — 아직 없는 파일이다. path=\"{rel}\", \"new_file\": true, "
                 "find=\"\", replace=파일 전체 내용\n\n")
        system = PATCH_SYSTEM + (
            f"\n7. 이 카드는 신규 파일 1개 생성이다: path=\"{rel}\", \"new_file\": true, find=\"\", "
            "replace=파일 전체 내용.")
    tail = "\n\n위 지시를 수행하는 JSON 수정안을 출력해라."
    user = head + "[파일]\n" + build_context(files) + tail
    compact = head + "[파일]\n" + build_context(files, COMPACT_FILE_CHARS, COMPACT_TOTAL_CHARS) + tail
    text, label = ask_model(system, user, compact, state=state, allow_groq=allow_groq)
    data = parse_json_object(text)
    if not isinstance(data.get("changes"), list):
        raise ValueError("changes 배열이 없습니다")
    return data, label


def apply_patch(repo: Path, data: dict, readable: set[str]) -> tuple[dict[str, str], dict[str, str | None], list[str]]:
    """메모리에서 먼저 적용한다. (변경후 내용, 원본, 적용 로그)"""
    originals: dict[str, str | None] = {}
    updated: dict[str, str] = {}
    notes: list[str] = []
    changes = data.get("changes") or []
    if len(changes) > MAX_FILES * 2:
        raise ValueError(f"변경 항목이 너무 많습니다({len(changes)})")
    touched: set[str] = set()
    for change in changes:
        if not isinstance(change, dict):
            continue
        rel = safe_relpath(change.get("path", ""))
        if not rel:
            raise ValueError(f"허용되지 않는 경로: {change.get('path')!r}")
        if rel not in readable and not change.get("new_file"):
            raise ValueError(f"읽지 않은 파일은 고치지 않습니다: {rel}")
        path = repo / rel
        find = change.get("find") or ""
        replace = change.get("replace")
        if not isinstance(replace, str):
            raise ValueError(f"replace 가 문자열이 아닙니다: {rel}")
        if rel not in touched:
            if path.exists():
                originals[rel] = path.read_text(encoding="utf-8-sig", errors="replace")
                updated[rel] = originals[rel]
                touched.add(rel)
                if len(touched) > MAX_FILES:
                    raise ValueError(f"한 번에 {MAX_FILES}개까지만 수정합니다")
            else:
                originals[rel] = None
                updated[rel] = ""
                touched.add(rel)
                if len(touched) > MAX_FILES:
                    raise ValueError(f"한 번에 {MAX_FILES}개까지만 수정합니다")
        current = updated[rel]
        if find:
            count = current.count(find)
            if count != 1:
                raise ValueError(f"{rel}: 찾을 원문이 {count}번 나옵니다(정확히 1번이어야 함)")
            updated[rel] = current.replace(find, replace, 1)
        else:
            if current.strip():
                raise ValueError(f"{rel}: 기존 파일을 통째로 덮어쓰지 않습니다(find 필요)")
            updated[rel] = replace
        if len(updated[rel].encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"{rel}: 결과가 {MAX_FILE_BYTES} bytes 를 넘습니다")
        notes.append(f"{rel} ({len(find)}→{len(replace)}자)")
    if not touched:
        raise ValueError("적용할 변경이 없습니다")
    for rel in updated:
        if updated[rel] == (originals.get(rel) or ""):
            raise ValueError(f"{rel}: 실제로 바뀐 내용이 없습니다")
    return updated, originals, notes


def verify(rel: str, text: str, tmpdir: Path) -> str:
    """구문 검증. 문제 없으면 'ok', 있으면 사유."""
    suffix = Path(rel).suffix.lower()
    if suffix == ".py":
        tmp = tmpdir / (Path(rel).name + ".py")
        tmp.write_text(text, encoding="utf-8")
        proc = subprocess.run([sys.executable, "-m", "py_compile", str(tmp)],
                              capture_output=True, timeout=60, **proc_flags())
        if proc.returncode != 0:
            return (proc.stderr or b"").decode("utf-8", "replace")[-500:]
        return "ok"
    if suffix in (".js", ".jsx", ".ts"):
        node = shutil.which("node")
        if not node:
            return "ok"
        tmp = tmpdir / Path(rel).name
        tmp.write_text(text, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(tmp)], capture_output=True, timeout=60,
                              **proc_flags())
        if proc.returncode != 0:
            return (proc.stderr or b"").decode("utf-8", "replace")[-500:]
        return "ok"
    if suffix == ".json":
        try:
            json.loads(text)
        except ValueError as error:
            return f"JSON 오류: {error}"
        return "ok"
    if suffix == ".html":
        if text.count("<script") != text.count("</script"):
            return "script 태그 짝이 맞지 않습니다"
        return "ok"
    return "ok"


def diff_preview(rel: str, before: str, after: str) -> str:
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(),
                                fromfile=f"a/{rel}", tofile=f"b/{rel}", lineterm="", n=2)
    return "\n".join(list(diff)[:60])


# ---------------------------------------------------------------- 한 건 실행
def _staged_numstat(repo: Path) -> list[tuple[str, int, int]]:
    """스테이징된 파일별 (경로, 추가 줄, 삭제 줄)."""
    code, out = git(repo, "diff", "--cached", "--numstat", "--no-renames")
    rows: list[tuple[str, int, int]] = []
    if code != 0:
        return rows
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        rel = parts[2].strip().strip('"')
        try:
            add, dele = int(parts[0]), int(parts[1])
        except ValueError:
            add, dele = 0, 0  # 바이너리('-') 같은 값
        rows.append((rel, add, dele))
    return rows


def real_change_stats(repo: Path) -> tuple[int, int, list[str]]:
    """스테이징된 '실제 코드 변경' 줄 수 — dev-status.json 같은 대장 파일은 제외."""
    total_add = total_del = 0
    files: list[str] = []
    for rel, add, dele in _staged_numstat(repo):
        if rel in BOOKKEEPING_FILES or Path(rel).name in BOOKKEEPING_FILES:
            continue
        if add + dele > 0:
            total_add += add
            total_del += dele
            files.append(rel)
    return total_add, total_del, files


def commit_and_push(repo: Path, paths: list[str], message: str) -> tuple[bool, str, str]:
    base_code, base_sha = git(repo, "rev-parse", "HEAD")
    if base_code != 0:
        return False, "", f"HEAD 확인 실패: {base_sha[:200]}"
    base_sha = base_sha.strip()
    # ② 빈 커밋 차단 ① — git diff --quiet · git status --porcelain 으로 먼저 본다
    status_code, status_out = git(repo, "status", "--porcelain")
    diff_code, _ = git(repo, "diff", "--quiet")
    if status_code == 0 and diff_code == 0 and not [ln for ln in status_out.splitlines() if ln.strip()]:
        return False, base_sha, EMPTY_COMMIT_PREFIX + "실제 변경 0줄 (git diff --quiet · git status 비어 있음)"
    code, out = git(repo, "add", "--", *paths)
    if code != 0:
        return False, base_sha, f"git add 실패: {out[:300]}"
    # ② 빈 커밋 차단 ② — 스테이징 뒤 실제 코드 변경(대장 파일 제외)이 0줄이면 커밋하지 않는다
    staged_code, _ = git(repo, "diff", "--cached", "--quiet")
    total_add, total_del, _real_files = real_change_stats(repo)
    if staged_code == 0 or total_add + total_del == 0:
        staged = ", ".join(rel for rel, _a, _d in _staged_numstat(repo)) or "(없음)"
        git(repo, "reset", "--quiet", "HEAD", "--", *paths)
        return False, base_sha, (EMPTY_COMMIT_PREFIX
                                 + f"실제 코드 변경 0줄 — 커밋 생략(스테이징: {staged[:160]})")
    identity = []
    _, email = git(repo, "config", "user.email")
    if not email.strip():
        identity = ["-c", "user.name=Lab Studio Rogi", "-c", "user.email=fishboy917@gmail.com"]
    code, out = git(repo, *identity, "commit", "-m", message)
    if code != 0:
        return False, base_sha, f"git commit 실패: {out[:300]}"
    _, sha_out = git(repo, "rev-parse", "--short", "HEAD")
    sha = sha_out.strip()
    _, committed = git(repo, "show", "--name-only", "--pretty=format:", "HEAD")
    committed_files = [line.strip() for line in committed.splitlines() if line.strip()]
    log("INFO", f"커밋 {sha} 에 들어간 파일: {committed_files} (add 대상 {paths})")
    code, out = git(repo, "push", "origin", "HEAD:main")
    if code != 0:
        git(repo, "reset", "--hard", base_sha)
        return False, sha, f"git push 실패: {out[-400:]}"
    return True, sha, out[-200:]


# ---------------------------------------------------------------- CLI 엔진 (Antigravity agy → Gemini CLI)
# 로기 1순위 엔진은 서버에 설치·로그인된 **Antigravity CLI(`agy -p ...`)** 다. 저장소에서 직접 파일을
# 읽고 고치고 스스로 검사한다(무료 Antigravity Starter Quota). agy 가 없거나 변경 0건이면 Gemini CLI,
# 그것도 안 되면 예전 무료 API 패치 방식으로 폴백한다.
CLI_TIMEOUT = int(os.environ.get("ROGI_CLI_TIMEOUT", "240"))
CLI_ENABLED = os.environ.get("ROGI_CLI", "1").strip().lower() not in ("0", "off", "false", "no")
AGY_ENABLED = os.environ.get("ROGI_AGY", "1").strip().lower() not in ("0", "off", "false", "no")
AGY_MODEL = os.environ.get("ROGI_AGY_MODEL", "").strip()


def agy_path() -> str:
    """Antigravity CLI 실행 파일 경로(미니PC 기본: %LOCALAPPDATA%\\agy\\bin\\agy.exe)."""
    for name in ("agy.exe", "agy.cmd", "agy"):
        found = shutil.which(name)
        if found:
            return found
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = [Path(local) / "agy" / "bin" / "agy.exe"] if local else []
    candidates.append(Path.home() / ".local" / "bin" / "agy")
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return ""


def gemini_cli_path() -> str:
    """미니PC에 설치된 Gemini CLI 실행 파일(.cmd) 경로."""
    for name in ("gemini.cmd", "gemini.exe", "gemini"):
        found = shutil.which(name)
        if found:
            return found
    appdata = os.environ.get("APPDATA") or ""
    candidates = [Path(appdata) / "npm" / "gemini.cmd"] if appdata else []
    candidates.append(Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
                      / "nodejs" / "gemini.cmd")
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return ""


def cli_prompt(instruction: str, title: str, repo_name: str, member: str = "rogi") -> str:
    who = TEAM_MEMBERS.get(member, AGENT_NAME)
    if member == "cody":
        role_line = "너는 Lab Studio 전산팀 '코디'(프론트엔드·대형파일 담당)다. "
        new_file_line = ("- 파일을 삭제하지 않는다. 임시·테스트·메모 파일은 만들지 않는다. "
                         "새 파일은 기능별 작은 모듈(3,000~4,000자 이내, 첫 줄에 구조 주석)만 허용한다.\n")
        split_line = ("- index.html·js/ 모듈 같은 파일은 통째로 다시 쓰지 말고, 기능은 새 모듈 파일로 쪼개 "
                      "최소 연결만 고친다.\n")
    else:
        role_line = "너는 Lab Studio 전산팀 '로기'(스크립트·DB 담당)다. "
        new_file_line = ("- 파일을 삭제하지 않는다. **새 파일도 만들지 않는다**(임시·테스트·메모 파일 금지). "
                         "이미 있는 파일만 고친다.\n")
        split_line = "- 기존 코드 스타일과 구조를 유지하고, 요청 범위를 넘는 리팩터링은 하지 않는다.\n"
    return (
        role_line + "아래 작업지시를 지금 이 저장소에서 직접 수행해라.\n"
        f"[작업지시] {title}\n{instruction}\n\n"
        "[지켜야 할 것]\n"
        f"- 작업 디렉토리는 이 저장소({repo_name}) 하나다. 다른 폴더·다른 저장소는 건드리지 않는다.\n"
        "- .env·비밀값·토큰·로그·state 파일, node_modules, .git, backup 폴더는 절대 수정하지 않는다.\n"
        + new_file_line + split_line +
        "- 고친 뒤에는 문법 검사(py_compile / node --check / JSON 파싱)로 스스로 확인한다.\n"
        "- git 명령(커밋·푸시·체크아웃)은 하지 않는다. 그것은 실행기가 한다.\n"
        "- 마지막 줄에 'CHANGED: <바뀐 파일 경로들>' 형식으로 한 줄만 남긴다.\n"
    )


def parse_porcelain_path(line: str) -> str:
    """git status --porcelain 한 줄에서 경로만 뽑는다.

    git() 이 출력 전체에 .strip() 을 걸어 첫 줄의 앞 공백이 사라질 수 있어
    둘 다(" M app.js" / "M app.js") 안전하게 처리한다. (예전엔 첫 수정 파일이 'pp.js' 로 잘렸다.)
    """
    text = (line or "").rstrip("\r\n")
    if not text.strip():
        return ""
    if len(text) > 3 and text[2] == " " and text[:2].strip():
        rel = text[3:]
    else:
        parts = text.strip().split(None, 1)
        rel = parts[1] if len(parts) > 1 else ""
    rel = rel.strip().strip('"')
    if " -> " in rel:  # rename
        rel = rel.split(" -> ")[-1].strip().strip('"')
    return rel.replace("\\", "/")


def cli_changed_files(repo: Path) -> tuple[list[str], list[str]]:
    """CLI 작업 뒤 워킹트리 변경을 (쓸 수 있는 파일, 금지된 파일) 로 나눈다."""
    code, out = git(repo, "status", "--porcelain")
    if code != 0:
        return [], []
    good: list[str] = []
    bad: list[str] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        rel = parse_porcelain_path(line)
        safe = safe_relpath(rel)
        if (not safe or Path(safe).name in DENY_NAMES
                or Path(safe).suffix.lower() not in ALLOW_EXT
                or not (repo / safe).exists()):  # 금지 경로·삭제된 파일은 되돌린다
            bad.append(rel)
            continue
        if safe not in good:
            good.append(safe)
    return good, bad


def revert_tree(repo: Path, paths: list[str]) -> None:
    """CLI 가 만진 파일을 원래대로(추적 중이면 checkout, 새 파일은 삭제).

    추적 파일과 새 파일이 섞여 있을 때 git checkout 이 pathspec 오류로 통째로 멈추지 않도록
    추적 파일만 먼저 checkout 하고, 새 파일은 따로 삭제한다.
    """
    if not paths:
        return
    code, tracked = git(repo, "ls-files", "--", *paths)
    known = {line.strip() for line in tracked.splitlines() if line.strip()} if code == 0 else set()
    tracked_paths = [rel for rel in paths if rel in known]
    if tracked_paths:
        git(repo, "checkout", "--", *tracked_paths)
    for rel in paths:
        if rel not in known:
            try:
                (repo / rel).unlink()
            except OSError:
                pass
    log("INFO", f"워킹트리 되돌림: {', '.join(paths)}")


# ---------------------------------------------------------------- ① 파일 절단 보호 (Truncation Guard)
def _line_count(text: str) -> int:
    return len((text or "").splitlines())


def head_line_count(repo: Path, rel: str) -> int | None:
    """HEAD 에 있는 추적 파일의 줄 수. HEAD 에 없으면 None."""
    try:
        proc = subprocess.run(["git", "-C", str(repo), "show", f"HEAD:{rel}"],
                              capture_output=True, timeout=GIT_TIMEOUT, **proc_flags())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return _line_count((proc.stdout or b"").decode("utf-8", "replace"))


def find_truncated_files(repo: Path) -> list[dict]:
    """커밋 전 검사 — 기존 200줄 이상 추적 파일이 50% 이상 줄었으면 절단 사고로 본다(800dabb 재발 방지)."""
    listed: list[str] = []
    for args in (("diff", "--name-only"), ("diff", "--cached", "--name-only")):
        code, out = git(repo, *args)
        if code != 0:
            continue
        for line in out.splitlines():
            rel = line.strip().strip('"').replace("\\", "/")
            if rel and rel not in listed:
                listed.append(rel)
    hits: list[dict] = []
    for rel in listed:
        old = head_line_count(repo, rel)
        if old is None or old < TRUNCATION_MIN_LINES:
            continue
        path = repo / rel
        new = 0
        if path.exists():
            try:
                new = _line_count(path.read_text(encoding="utf-8-sig", errors="replace"))
            except OSError:
                new = 0
        if new < old * TRUNCATION_RATIO:
            hits.append({"path": rel, "old_lines": old, "new_lines": new})
    return hits


def revert_truncated(repo: Path, changed: list[str], hits: list[dict]) -> None:
    """절단 감지 파일과 이번 실행 변경분을 HEAD 기준으로 즉시 원복한다(checkout / 새 파일 삭제)."""
    paths = sorted({hit["path"] for hit in hits if hit.get("path")} | set(changed))
    revert_tree(repo, paths)


def truncation_summary(hits: list[dict]) -> str:
    parts = []
    for hit in hits:
        old, new = int(hit.get("old_lines") or 0), int(hit.get("new_lines") or 0)
        pct = int(round((1 - new / old) * 100)) if old else 0
        parts.append(f"{hit['path']} {old}줄→{new}줄({pct}% 감소)")
    return ", ".join(parts)


def is_large_context(files: dict[str, str]) -> list[str]:
    """모델에 넣은 파일 중 대형(200줄 이상) 파일 — Groq 축약 컨텍스트(파일당 5,000자)로는 정밀 수정 불가."""
    return [rel for rel, text in files.items() if _line_count(text) >= BIG_FILE_LINES]


def run_gemini_cli(repo: Path, repo_name: str, instruction: str, title: str,
                   member: str = "rogi") -> dict:
    """Gemini CLI 로 저장소를 직접 고친다. 실패해도 예외를 올리지 않고 사유만 돌려준다."""
    result = {"ok": False, "note": "", "files": [], "output": "", "engine": "cli"}
    if not CLI_ENABLED:
        result["note"] = "ROGI_CLI=0"
        return result
    exe = gemini_cli_path()
    if not exe:
        result["note"] = "gemini CLI 미설치"
        return result
    argv = [exe, "-p", cli_prompt(instruction, title, repo_name, member=member),
            "--approval-mode", "yolo", "--skip-trust", "--output-format", "text"]
    model = os.environ.get("ROGI_CLI_MODEL", "").strip()
    if model:
        argv[1:1] = ["-m", model]
    return _run_cli_engine("gemini-cli", argv, repo, repo_name, CLI_TIMEOUT, result)


def worktree_paths(repo: Path) -> set[str]:
    """지금 git status 에 보이는 모든 경로(추적+미추적) — 실행 전후 비교용."""
    code, out = git(repo, "status", "--porcelain")
    if code != 0:
        return set()
    paths = set()
    for line in out.splitlines():
        if not line.strip():
            continue
        rel = parse_porcelain_path(line)
        if rel:
            paths.add(rel)
    return paths


def run_agy_cli(repo: Path, repo_name: str, instruction: str, title: str,
                member: str = "rogi") -> dict:
    """Antigravity CLI(`agy`) 로 저장소를 직접 고친다. 실패해도 예외 없이 사유만 돌려준다."""
    result = {"ok": False, "note": "", "files": [], "output": "", "engine": "agy"}
    if not AGY_ENABLED:
        result["note"] = "ROGI_AGY=0"
        return result
    exe = agy_path()
    if not exe:
        result["note"] = "agy(Antigravity CLI) 미설치"
        return result
    timeout = int(os.environ.get("ROGI_AGY_TIMEOUT", str(CLI_TIMEOUT)))
    argv = [exe, "-p", cli_prompt(instruction, title, repo_name, member=member),
            "--dangerously-skip-permissions",  # headless 는 권한을 물어볼 수 없다(명시 승인)
            "--print-timeout", f"{max(30, timeout - 30)}s",
            "--output-format", "text", "--no-server"]
    if AGY_MODEL:
        argv[1:1] = ["--model", AGY_MODEL]
    return _run_cli_engine("agy", argv, repo, repo_name, timeout, result)


def _cli_engine_env() -> dict:
    env = dict(os.environ)
    env.setdefault("NO_BROWSER", "true")
    env.setdefault("GEMINI_CLI_NO_BROWSER", "true")
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def _run_tree(argv: list[str], cwd: str, timeout: int, env: dict | None = None):
    """subprocess.run 대체 — 시간 초과 시 자식 프로세스 트리까지 taskkill(Windows).
    (.cmd → node 자식이 stdout 파이프를 쥔 채 남아 communicate() 가 영원히 멈추는 것 방지)
    반환: (returncode | None, stdout bytes, stderr bytes, 오류문자열/'timeout'/'')."""
    kwargs = {"cwd": cwd, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
              "stdin": subprocess.DEVNULL, **proc_flags()}
    if env is not None:
        kwargs["env"] = env
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except OSError as error:
        return None, b"", b"", str(error)
    if _ACTIVE.get("task_id"):
        _ACTIVE.setdefault("pids", []).append(proc.pid)
        write_procs()
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out or b"", err or b"", ""
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, timeout=30, **proc_flags())  # 2026-12-26 CNW-5: 숨은 콘솔 창 방지
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            out, err = proc.communicate(timeout=10)
        except Exception:  # noqa: BLE001
            out, err = b"", b""
        return -9, out or b"", err or b"", "timeout"
    finally:
        pids = _ACTIVE.get("pids") or []
        if proc.pid in pids:
            pids.remove(proc.pid)
            write_procs()


def _run_cli_engine(kind: str, argv: list[str], repo: Path, repo_name: str, timeout: int,
                    result: dict) -> dict:
    """CLI 엔진 공통 실행·검증 — 워킹트리 변경만 남기고 금지 경로는 되돌린다."""
    result["engine"] = kind
    log("INFO", f"{kind} 실행 — {repo_name} (timeout {timeout}s)")
    before = worktree_paths(repo)  # 실행 전부터 있던 잔파일은 로기 변경으로 치지 않는다
    rc, out_b, err_b, terr = _run_tree(argv, str(repo), timeout, _cli_engine_env())
    if terr == "timeout":
        result["note"] = f"{kind} 시간 초과({timeout}s)"
        log("WARN", result["note"])
        return result
    if rc is None:
        result["note"] = f"{kind} 실행 실패: {terr}"
        log("WARN", result["note"])
        return result
    out = (out_b.decode("utf-8", "replace") + err_b.decode("utf-8", "replace")).strip()
    result["output"] = out[-4000:]
    good, bad = cli_changed_files(repo)
    if before:
        good = [rel for rel in good if rel not in before]
        bad = [rel for rel in bad if rel not in before]
    if bad:  # 엔진이 금지 경로·장난 파일을 건드렸으면 그것만 되돌리고 정상 변경은 살린다
        revert_tree(repo, sorted(set(bad)))
        log("WARN", f"금지 경로만 되돌림({kind}): {', '.join(bad[:4])}")
        good = [rel for rel in good if rel not in set(bad)]
    if not good:
        result["note"] = f"변경 0건 (rc={rc})" + (f" · 금지경로 {len(bad)}개" if bad else "")
        log("INFO", f"{kind} 쓸 만한 변경 없음 — 다음 엔진으로 폴백 · {out[-200:]}")
        return result
    if len(good) > MAX_FILES + 1:
        revert_tree(repo, good)
        result["note"] = f"변경 파일 과다({len(good)}개) — 되돌림"
        log("WARN", result["note"])
        return result
    result.update(ok=True, files=good)
    return result


def opencode_path() -> str:
    """OpenCode CLI 실행 파일(.cmd) 경로 — 계정·키 없이 무료 모델로 돈다."""
    for name in ("opencode.cmd", "opencode.exe", "opencode"):
        found = shutil.which(name)
        if found:
            return found
    appdata = os.environ.get("APPDATA") or ""
    candidates = [Path(appdata) / "npm" / "opencode.cmd"] if appdata else []
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return ""


def run_opencode_cli(repo: Path, repo_name: str, instruction: str, title: str,
                     model: str, member: str = "cody") -> dict:
    """코디의 무료 프론트 엔진 — OpenCode CLI + 무료(제로보존) 모델."""
    result = {"ok": False, "note": "", "files": [], "output": "", "engine": "opencode", "model": model}
    if not env_flag("ROGI_OPENCODE", True):
        result["note"] = "ROGI_OPENCODE=0"
        return result
    exe = opencode_path()
    if not exe:
        result["note"] = "opencode CLI 미설치"
        return result
    timeout = int(os.environ.get("ROGI_OPENCODE_TIMEOUT", str(CLI_TIMEOUT)))
    prompt = cli_prompt(instruction, title, repo_name, member=member)
    # Windows .cmd(cmd.exe) 는 여러 줄 인자를 자른다 — 한 줄로 펼쳐서 넘긴다(작업지시 본문이 사라지던 원인)
    prompt = " ".join(prompt.splitlines())
    argv = [exe, "run", "--model", model, "--auto", "--dir", str(repo), prompt]
    result = _run_cli_engine("opencode", argv, repo, repo_name, timeout, result)
    result["engine"] = f"opencode:{model.split('/')[-1]}"
    result["model"] = model
    return result


# ---------------------------------------------------------------- 임시 유료 프리랜서 (Aider + OpenRouter)
# 대표님 승인(2026-12-18): OpenRouter $5~$10 종량제 + Aider. 큰 파일·UI 및 2회 실패 건만,
# OPENROUTER_API_KEY 가 .env 에 있을 때만 돈다. 끝나면 무료 직원이 유지보수하도록 작은 모듈로 쪼갠다.
FREELANCE_RULES = (
    "\n[프리랜서 필수 조건 — 무료 직원이 유지보수할 수 있도록]\n"
    "- 완료 후 무료 직원(로기·코디)이 유지보수할 수 있도록 기능별 작은 모듈 파일(3,000~4,000자 이내)로 분리하고 "
    "각 파일 상단에 구조 주석(파일 역할·주요 함수·연결 지점)을 남길 것.\n"
    "- 기존 화면 파일(index.html·js/ 모듈 등)은 통째로 덮어쓰지 말고, 새 모듈을 불러오거나 호출하는 최소 연결만 고칠 것.\n"
    "- .env·비밀값·토큰·로그·state 파일, node_modules, .git, backup 폴더는 절대 수정하지 않는다. 파일을 삭제하지 않는다.\n"
    "- git 명령(커밋·푸시·체크아웃)은 하지 않는다. 고친 뒤 문법 검사(node --check / py_compile / JSON 파싱)로 스스로 확인한다.\n"
)


def freelance_model() -> str:
    return os.environ.get("ROGI_FREELANCE_MODEL", "").strip() or DEFAULT_FREELANCE_MODEL


def freelance_models() -> list[str]:
    """프리랜서 실행 순서(1순위 → 백업). ROGI_FREELANCE_MODELS(쉼표) 로 덮어쓸 수 있다."""
    raw = os.environ.get("ROGI_FREELANCE_MODELS", "").strip()
    if raw:
        items = [item.strip() for item in raw.split(",") if item.strip()]
    else:
        items = [freelance_model(), DEFAULT_FREELANCE_FALLBACK]
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out or [DEFAULT_FREELANCE_MODEL]


# 모델·공급자 쪽 문제(다음 모델로 바꿔 볼 가치가 있는 오류)만 골라낸다.
FREELANCE_MODEL_ERROR_RE = re.compile(
    r"model.{0,60}(not found|not supported|unavailable|does not exist|no endpoints)"
    r"|no endpoints found|invalid model|LLM Provider NOT provided|provider error"
    r"|\b404\b|\b402\b|insufficient (credits|balance)|not a valid model",
    re.I,
)


def freelance_ready() -> bool:
    return bool(os.environ.get("OPENROUTER_API_KEY", "").strip()) and env_flag("ROGI_FREELANCE", True)


def aider_path() -> str:
    for name in ("aider.exe", "aider.cmd", "aider"):
        found = shutil.which(name)
        if found:
            return found
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = []
    if local:
        candidates += [Path(local) / "Programs" / "Python" / "Python312" / "Scripts" / "aider.exe"]
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return ""


def freelance_prompt(instruction: str, title: str, repo_name: str) -> str:
    return (
        "너는 Lab Studio 전산팀의 임시 프리랜서 개발자(유료 OpenRouter 경유)다. "
        "아래 작업지시를 지금 이 저장소에서 직접 수행해라.\n"
        f"[작업지시] {title}\n{instruction}\n\n"
        f"- 작업 디렉토리는 이 저장소({repo_name}) 하나다. 다른 폴더·다른 저장소는 건드리지 않는다.\n"
        + FREELANCE_RULES
    )

# ---------------------------------------------------------------- aider 경량 경로 (2026-12-24)
# 94yDXF3Ld2M 'Claude Code Best Practices' 3원칙 —
#   ① 파일 컨텍스트 최소화: 편집 대상 1개 + 읽기 전용(--read) 참조 최대 2개
#   ② 짧은 핵심 지침: 원문은 6,000자·200줄 이내로 자르고 규칙은 핵심 몇 줄만
#   ③ 과다 컨텍스트·타임아웃·재시도 가드: 빠른 중단 + 명확한 사유 기록
# ROGI_AIDER_SLIM=0 이면 기존 aider 경로 그대로(킬스위치).
AIDER_SLIM_READ_MAX = 2
AIDER_SLIM_PROMPT_CHARS = 6000
AIDER_SLIM_PROMPT_LINES = 200
AIDER_SLIM_CONTEXT_BYTES = MAX_FILE_BYTES      # 파일 1개 상한과 같은 값(편집 1 + 참조 합계) — 2026-12-25 RF-1: MAX_FILE_BYTES 와 함께 350,000
AIDER_SLIM_TIMEOUT = 420                       # 기본 7분 (ROGI_AIDER_SLIM_TIMEOUT)
AIDER_SLIM_FAIL_COOLDOWN = 1800                # 실패 뒤 같은 지시 aider 재시도 간격(초)
AIDER_SLIM_UI_EXTS = (".html", ".js", ".jsx", ".ts", ".tsx", ".css")


def aider_slim_on() -> bool:
    return env_flag("ROGI_AIDER_SLIM", True)


def aider_text_bytes(repo: Path, rel: str) -> int:
    try:
        return len((repo / rel).read_text(encoding="utf-8-sig", errors="replace").encode("utf-8"))
    except OSError:
        return 0


def aider_slim_timeout(base: int) -> int:
    """기존 타임아웃(base)과 경량 상한(기본 420초·ROGI_AIDER_SLIM_TIMEOUT) 중 작은 값."""
    try:
        cap = int(os.environ.get("ROGI_AIDER_SLIM_TIMEOUT", str(AIDER_SLIM_TIMEOUT)))
    except ValueError:
        cap = AIDER_SLIM_TIMEOUT
    return max(30, min(base, cap))


def aider_slim_prompt(instruction: str, title: str, repo_name: str) -> str:
    """aider 에 주는 짧은 핵심 지침 — 지시 원문은 6,000자·200줄 이내로 앞부분만."""
    body = (instruction or "").strip()
    lines = body.splitlines()
    cut = len(body) > AIDER_SLIM_PROMPT_CHARS or len(lines) > AIDER_SLIM_PROMPT_LINES
    if len(lines) > AIDER_SLIM_PROMPT_LINES:
        body = "\n".join(lines[:AIDER_SLIM_PROMPT_LINES])
    if len(body) > AIDER_SLIM_PROMPT_CHARS:
        body = body[:AIDER_SLIM_PROMPT_CHARS]
    return (
        "너는 Lab Studio 전산팀 프리랜서 개발자다. 아래 지시만 이 저장소에서 최소 변경으로 수행한다.\n"
        f"[지시] {title}\n{body}\n"
        + ("… (원문이 길어 앞부분만 — 핵심만 따른다)\n" if cut else "")
        + "- 수정은 편집 파일에만 한다. --read 참조 파일은 읽기 전용이므로 고치지 않는다.\n"
        "- 지시에 필요한 최소 변경만. 파일 삭제·대규모 리팩터링·새 의존성 금지.\n"
        "- .env·비밀값·토큰·로그·state·node_modules·.git·backup 은 건드리지 않는다.\n"
        "- git 명령 금지. 고친 뒤 py_compile / node --check / json.loads 로 확인한다.\n"
        f"- 작업 디렉토리는 이 저장소({repo_name}) 하나다.\n"
    )


def aider_slim_plan(repo: Path, picked: list[str], text_it: str, files: list[str]) -> dict:
    """경량 파일 계획 — 편집은 picked[0](대상 1개), 나머지는 읽기 전용 참조 최대 2개.

    합계가 AIDER_SLIM_CONTEXT_BYTES 를 넘는 참조는 빼고, 대상 혼자 넘으면 건넌다.
    신규 파일 힌트(대상이 아직 없음)는 0 bytes 로 통과한다 — 직후 빈 파일 선배치 후 편집된다.
    돌려주는 값: {"ok": True, "editable": [..], "read": [..], "bytes": N} | {"ok": False, "note": 사유}
    """
    editable = picked[:1]   # picked[0] = [대상 파일] 힌트(_run_aider_once 가 맨 앞으로 옮긴다)
    if not editable:
        return {"ok": False, "note": "aider 에 넘길 파일을 찾지 못했습니다"}
    target = editable[0]
    rest = [rel for rel in picked[1:] if rel != target and (repo / rel).exists()]  # 없는 참조는 버린다
    ui = [rel for rel in ("index.html", "js/main.js", "js/core.js") if rel in files and rel != target]
    if Path(target).suffix.lower() in AIDER_SLIM_UI_EXTS:
        rest = ui + [rel for rel in rest if rel not in ui]
    else:  # cody 자동 추가분(화면 입구)은 UI 대상도 아니고 지시에 언급도 없으면 뺀다
        rest = [rel for rel in rest if rel not in ui or rel in text_it]
    used = aider_text_bytes(repo, target)
    if used > AIDER_SLIM_CONTEXT_BYTES:
        return {"ok": False, "note": f"컨텍스트 과다 — {target} 혼자 {used} bytes(상한 {AIDER_SLIM_CONTEXT_BYTES} bytes), aider 건너뜀"}
    read: list[str] = []
    for rel in rest:
        if len(read) >= AIDER_SLIM_READ_MAX:
            break
        n = aider_text_bytes(repo, rel)
        if used + n > AIDER_SLIM_CONTEXT_BYTES:
            continue
        read.append(rel)
        used += n
    return {"ok": True, "editable": editable, "read": read, "bytes": used}


def aider_argv(exe: str, model: str, message: str, editable: list[str], read: list[str], slim: bool) -> list[str]:
    """aider 실행 인자 — 경량 경로면 repo map 을 끄고(--map-tokens 0) 참조는 --read 로 분리한다."""
    argv = [exe, "--yes", "--no-auto-commits", "--analytics-disable", "--no-check-update",
            "--no-show-model-warnings", "--no-gitignore", "--model", model, "--message", message]
    if slim:
        argv += ["--map-tokens", "0"]
        for rel in read:
            argv += ["--read", rel]
    return argv + editable


def _cleanup_aider_artifacts(repo: Path) -> None:
    for name in (".aider.chat.history.md", ".aider.input.history", ".aider.analytics.log"):
        try:
            (repo / name).unlink()
        except OSError:
            pass
    for path in repo.glob(".aider.tags.cache.v*"):
        try:
            shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def run_aider_freelance(repo: Path, repo_name: str, instruction: str, title: str,
                        member: str, state: dict) -> dict:
    """Aider + OpenRouter 프리랜서 실행. 실패해도 예외 없이 사유만 돌려준다(→ 무료 팀 엔진으로 폴백).

    모델·공급자 쪽 오류로 실패하면 다음 모델(백업)로 한 번 더 시도한다.
    (지시 내용 자체가 어려워 변경 0건이면 다른 모델로 넘겨도 비용만 늘므로 그대로 돌려준다.)
    """
    models = freelance_models()
    result: dict = {"ok": False, "note": "", "files": [], "output": "", "engine": "freelance",
                    "model": models[0], "cost": None}
    if not env_flag("ROGI_FREELANCE", True):
        result["note"] = "ROGI_FREELANCE=0"
        return result
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        result["note"] = "OPENROUTER_API_KEY 없음"
        return result
    exe = aider_path()
    if not exe:
        result["note"] = "aider 미설치"
        return result
    for index, model in enumerate(models):
        result = _run_aider_once(repo, repo_name, instruction, title, member, exe, key, model)
        if result.get("ok") or index + 1 >= len(models):
            break
        text = (result.get("output") or "") + " " + (result.get("note") or "")
        if not FREELANCE_MODEL_ERROR_RE.search(text):
            break  # 모델 문제가 아니면 다음 모델로 넘겨도 비용만 는다
        log("WARN", f"프리랜서 모델 오류 → 다음 모델 시도: {model} ({result.get('note') or ''})"[:200])
    return result


def _cleanup_preplaced(repo: Path, preplaced: str, before: set[str], force: bool = False) -> None:
    """선배치한 빈 신규 파일 정리 — 타임아웃(force)·무변경 시 잔존물을 남기지 않는다."""
    if not preplaced or preplaced in before:
        return
    path = repo / preplaced
    try:
        if not path.exists():
            return
        if force or not path.read_text(encoding="utf-8-sig", errors="replace").strip():
            path.unlink()
            log("INFO", f"선배치 빈 파일 정리: {preplaced}")
    except OSError:
        pass


def _run_aider_once(repo: Path, repo_name: str, instruction: str, title: str,
                    member: str, exe: str, key: str, model: str) -> dict:
    """한 모델로 aider 1회 실행."""
    result = {"ok": False, "note": "", "files": [], "output": "", "engine": "freelance",
              "model": model, "cost": None}
    files = list_repo_files(repo)
    hint = target_file_hint(instruction, repo, files)
    hint_rel = hint.get("rel") or ""
    if hint_rel and hint.get("kind") == "new":
        picked = [hint_rel]  # 신규 파일 힌트 — 점수 계산 없이 이 파일 하나만
    else:
        picked = [rel for rel in score_files(files, instruction, title)[:MAX_FILES + 4] if (repo / rel).exists()]
        if hint_rel and hint_rel in files:
            picked = [hint_rel] + [rel for rel in picked if rel != hint_rel]
    # 워커 본체(약 70k 토큰)는 지시가 워커를 언급할 때만 후보로 — 프리랜서 프롬프트 토큰 절약
    text_it = (instruction or "") + " " + (title or "")
    mentioned = {r for r in files if r in text_it}
    if not re.search(r"워커|rogi_runner|messenger_worker|자동개발|러너", text_it, re.I):
        picked = [rel for rel in picked if rel == hint_rel or rel in mentioned
                  or (rel not in ("worker/rogi_runner.py", "worker/messenger_worker.py")
                      and not rel.startswith("worker/mw_"))]
    if member == "cody":  # 관제실 UI 작업 — 화면 입구(index.html·js/main.js·js/core.js)는 반드시 후보에 넣는다
        for rel in ("index.html", "js/main.js", "js/core.js"):
            if rel in files and rel not in picked and (repo / rel).exists():
                picked.append(rel)
    if hint_rel:
        picked = [hint_rel] + [rel for rel in picked if rel != hint_rel]
    picked = picked[:MAX_FILES + 4]
    if not picked:
        result["note"] = "aider 에 넘길 파일을 찾지 못했습니다"
        return result
    slim = aider_slim_on()
    read_files: list[str] = []
    timeout = int(os.environ.get("ROGI_FREELANCE_TIMEOUT", "600"))
    if slim:
        plan = aider_slim_plan(repo, picked, (instruction or "") + " " + (title or ""), files)
        if not plan.get("ok"):
            result["note"] = plan.get("note") or "aider 경량 경로 건너뜀"
            log("WARN", f"aider 경량 경로 건너뜀 {repo_name} — {result['note']}")
            return result
        picked, read_files = plan["editable"], plan["read"]
        timeout = aider_slim_timeout(timeout)
    before = worktree_paths(repo)
    preplaced = ""
    if (hint_rel and hint.get("kind") == "new" and hint_rel not in before
            and not (repo / hint_rel).exists()):
        try:  # aider 는 저장소에 없는 파일을 파일 목록에 못 넣는다 — 빈 파일을 먼저 만들어 목록에 넘긴다
            (repo / hint_rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / hint_rel).write_text("", encoding="utf-8")
            preplaced = hint_rel
            log("INFO", f"신규 파일 빈 파일 선배치: {hint_rel} (aider 파일 목록에 포함)")
        except OSError as error:
            log("WARN", f"신규 파일 선배치 실패 {hint_rel}: {str(error)[:120]}")
            preplaced = ""
    message = (aider_slim_prompt(instruction, title, repo_name) if slim
               else freelance_prompt(instruction, title, repo_name))
    argv = aider_argv(exe, model, message, picked, read_files, slim)
    env = _cli_engine_env()
    env["OPENROUTER_API_KEY"] = key
    env["PYTHONIOENCODING"] = "utf-8"
    if slim:
        log("INFO", f"프리랜서(aider) 실행 — {repo_name} · {model} · 경량 편집 1개 + 참조 {len(read_files)}개 "
                    f"(timeout {timeout}s · 컨텍스트 {plan['bytes']} bytes · 지시 {len(message)}자)")
    else:
        log("INFO", f"프리랜서(aider) 실행 — {repo_name} · {model} · 파일 {len(picked)}개 (timeout {timeout}s)")
    rc, out_b, err_b, terr = _run_tree(argv, str(repo), timeout, env)
    if terr == "timeout":
        result["note"] = f"aider 시간 초과({timeout}s)"
        log("WARN", result["note"])
        _cleanup_aider_artifacts(repo)
        _cleanup_preplaced(repo, preplaced, before, force=True)
        return result
    if rc is None:
        result["note"] = f"aider 실행 실패: {terr}"
        log("WARN", result["note"])
        _cleanup_preplaced(repo, preplaced, before, force=True)
        return result
    out = (out_b.decode("utf-8", "replace") + err_b.decode("utf-8", "replace")).strip()
    result["output"] = out[-4000:]
    costs = re.findall(r"Cost:\s*\$([0-9]+(?:\.[0-9]+)?)", out)
    if costs:
        try:
            result["cost"] = float(costs[-1])
        except ValueError:
            pass
    _cleanup_aider_artifacts(repo)
    good, bad = cli_changed_files(repo)
    good = [rel for rel in good if not Path(rel).name.startswith(".aider")]
    if preplaced and preplaced in good:
        try:
            pre_txt = (repo / preplaced).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            pre_txt = ""
        if not has_real_content(preplaced, pre_txt):
            good = [rel for rel in good if rel != preplaced]
            _cleanup_preplaced(repo, preplaced, before)
            log("INFO", f"신규 파일이 빈 파일 그대로 — aider 변경 0건으로 처리({preplaced})")
    if not good:  # 실패 원인 파악용 — aider 출력 앞부분도 남긴다
        log("INFO", f"프리랜서 출력(앞) · {out[:500]}")
    if before:
        good = [rel for rel in good if rel not in before]
        bad = [rel for rel in bad if rel not in before]
    if bad:
        revert_tree(repo, sorted(set(bad)))
        log("WARN", f"금지 경로만 되돌림(aider): {', '.join(bad[:4])}")
        good = [rel for rel in good if rel not in set(bad)]
    if not good:
        result["note"] = f"변경 0건 (rc={rc})"
        log("INFO", f"프리랜서 쓸 만한 변경 없음 — 무료 팀 엔진으로 폴백 · {out[-200:]}")
        return result
    if len(good) > MAX_FILES + 2:
        revert_tree(repo, good)
        result["note"] = f"변경 파일 과다({len(good)}개) — 되돌림"
        log("WARN", result["note"])
        return result
    result.update(ok=True, files=good)
    return result


def finish_cli_changes(db, task: dict, member: str, engine_label: str, changed: list[str],
                       repo: Path, repo_name: str, state: dict, dry_run: bool,
                       extra_note: str = "") -> str:
    """CLI·프리랜서가 남긴 변경 → 구문 검증 → dev-status 검수대기 → 커밋·푸시 → DB·메신저."""
    task_id = task["id"]
    title = (task.get("title") or "").strip()[:120]
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    stopped = stopped_or_none(db, task_id)
    if stopped:
        revert_tree(repo, list(changed))
        return "stopped"
    hint_info = target_file_hint(task.get("description") or task.get("title") or "", repo, list_repo_files(repo))
    hint_rel = hint_info.get("rel") or ""
    if hint_rel:  # TASK-067 필수 3 — 변경 범위 가드: 커밋 전에 힌트 1개 파일만 바뀌었는지 확인
        real = [rel for rel in changed if Path(rel).name not in BOOKKEEPING_FILES]
        if set(real) != {hint_rel}:
            extra = [rel for rel in real if rel != hint_rel]
            revert_tree(repo, list(changed))
            reason = (f"[안전장치] 변경 범위 가드 — 힌트 {hint_rel} 외 파일 변경"
                      + (f": {', '.join(extra)[:200]}" if extra else " (힌트 파일 변경 없음)"))
            log("ERROR", f"{reason} ({task_id[:8]})")
            set_status(db, task_id, "on_hold",
                       {"reason": reason[:400], "safety": "hint_scope_guard", "hint": hint_rel,
                        "files": list(changed), "model": engine_label, "repo": repo_name},
                       from_status="in_progress", agent_key=member)
            say(db, f"[안전장치] 변경 범위 가드로 커밋 차단 — {reason[:160]} · 원복 완료 · "
                    f"[{member_name}] {engine_label}", task_id, agent_key=member)
            return "on_hold"
    tmpdir = Path(os.environ.get("TEMP") or "/tmp") / f"rogi_{task_id[:8]}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    problems = []
    for rel in changed:
        try:
            text = (repo / rel).read_text(encoding="utf-8-sig")
        except OSError as error:
            problems.append(f"{rel}: 읽기 실패 {error}")
            continue
        check = verify(rel, text, tmpdir)
        if check != "ok":
            problems.append(f"{rel}: {check}")
    if problems:
        revert_tree(repo, changed)
        reason = f"{engine_label} 수정이 구문 검증 실패 — " + " | ".join(problems)[:400]
        log("WARN", reason)
        set_status(db, task_id, "on_hold", {"reason": reason, "model": engine_label, "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] {engine_label} 수정본이 구문 검증을 통과하지 못해 되돌렸습니다. "
                f"{problems[0][:120]}", task_id, agent_key=member)
        return "on_hold"
    ds_note = ""
    marked = mark_dev_status_review(repo, task_id)
    if marked:
        ds_rel, ds_code, ds_text = marked
        (repo / ds_rel).write_text(ds_text, encoding="utf-8", newline="")
        if ds_rel not in changed:
            changed.append(ds_rel)
        ds_note = f" · {ds_code} 검수대기"
    # ① 파일 절단 보호 — 커밋 전에 기존 대형 파일이 50% 이상 줄었는지 검사한다(800dabb 재발 방지)
    hits = find_truncated_files(repo)
    if hits:
        detail = truncation_summary(hits)
        revert_truncated(repo, changed, hits)
        reason = f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail}"
        log("ERROR", f"{reason} ({task_id[:8]})")
        set_status(db, task_id, "on_hold",
                   {"reason": reason[:400], "safety": "truncation_guard", "lines": hits,
                    "files": [hit["path"] for hit in hits], "model": engine_label, "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        say(db, f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail} · 원복 완료 · "
                f"[{member_name}] {engine_label}", task_id, agent_key=member)
        return "on_hold"
    # ①-2 빈 파일·자리표시자만 있는 변경은 성공으로 보지 않는다(커밋 조건: 파일 비어 있지 않음 + py_compile rc=0)
    empty = []
    for rel in changed:
        if Path(rel).name in BOOKKEEPING_FILES:
            continue
        try:
            body = (repo / rel).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            body = ""
        if not has_real_content(rel, body):
            empty.append(rel)
    if empty:
        revert_tree(repo, list(changed))
        reason = "[안전장치] 빈 파일·자리표시자만 있어 커밋 차단 — " + ", ".join(empty)[:200]
        log("ERROR", f"{reason} ({task_id[:8]})")
        set_status(db, task_id, "on_hold",
                   {"reason": reason[:400], "safety": "empty_file_guard", "files": empty,
                    "model": engine_label, "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        say(db, f"[안전장치] 빈 파일·자리표시자만 있어 커밋 차단 — {', '.join(empty)[:120]} · 원복 완료 · "
                f"[{member_name}] {engine_label}", task_id, agent_key=member)
        return "on_hold"
    message = (f"{member}({engine_label}): {title[:100]}"
               f"\n\n{engine_label} 자동 반영 · task #{task_id[:8]}")
    ok, sha, detail = commit_and_push(repo, changed, message)
    if not ok:
        revert_tree(repo, changed)
        if detail.startswith(EMPTY_COMMIT_PREFIX):
            reason = f"[안전장치] 빈 커밋 차단 — {detail[len(EMPTY_COMMIT_PREFIX):]}"
            log("ERROR", f"빈 커밋 차단 {task_id[:8]}: {detail}")
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "empty_commit_guard",
                                                "model": engine_label, "repo": repo_name, "files": changed},
                       from_status="in_progress", agent_key=member)
            say(db, f"[안전장치] 빈 커밋 감지로 커밋 차단 — 실제 변경 0줄이라 커밋하지 않았습니다. "
                    f"[{member_name}] {engine_label}", task_id, agent_key=member)
            return "on_hold"
        log("ERROR", f"커밋·푸시 실패 {task_id[:8]}: {detail}")
        set_status(db, task_id, "on_hold", {"reason": detail[:400], "model": engine_label,
                                            "repo": repo_name, "files": changed},
                   from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] 수정은 됐지만 커밋·푸시에서 막혔습니다 — "
                f"{detail[:140]}. 파일은 원래대로 되돌렸습니다.", task_id, agent_key=member)
        return "on_hold"
    set_status(db, task_id, "in_progress", {"review": "검수대기", "commit": sha, "model": engine_label,
                                            "repo": repo_name, "files": changed,
                                            "summary": f"{engine_label} 직접 수정"},
               from_status="in_progress", agent_key=member)
    say(db, f"[{member_name}{extra_note}] 개발완료({engine_label}) — {title[:60]} · 커밋 {sha} · "
            f"{', '.join(changed)}{ds_note} | 루다 검수대기(전산팀은 다음 순위로 넘어감)",
        task_id, agent_key=member)
    touch_agent(db, "idle", "개발 완료 · 검수 대기", agent_key=member)
    state["last_commit"] = {"commit": sha, "files": changed, "at": now_iso(), "engine": engine_label}
    log("INFO", f"개발완료·검수대기({engine_label}) {task_id[:8]} → 커밋 {sha} ({', '.join(changed)})")
    return "review"


# ---------------------------------------------------------------- ⚡ Fast Path (exact-patch · 신규 파일 전문)
# 2026-12-24 — 마크·뮤즈 합의가 끝난 카드에 들어 있는 [찾기 N]/[바꾸기 N] 블록(각각 정확히 1번 일치)
# 또는 [새 파일 전체 내용]/[신규 파일 전문] 코드블록을 LLM(aider) 없이 Python 이 그대로 반영한다.
# 진입 조건이 하나라도 어긋나면 변경 0건으로 기존 aider 경로에 넘긴다(fail-closed · ROGI_FASTPATH=0 킬스위치).
FASTPATH_LABEL = "exact-patch"
FASTPATH_MAX_PAIRS = 20
FP_FIND_RE = re.compile(r"^\s*(?:\*\*)?\[찾기\s*(\d+)\](?:\*\*)?\s*$")
FP_REPL_RE = re.compile(r"^\s*(?:\*\*)?\[바꾸기\s*(\d+)\](?:\*\*)?\s*$")
FP_NEW_RE = re.compile(r"^\s*(?:\*\*)?\[(?:새 파일 전체 내용|신규 파일 전문)[^\]]*\]\s*$")
FP_FENCE_RE = re.compile(r"^\s*(`{3,})[A-Za-z0-9_+.\-]*\s*$")
FP_MARK_HEADS = ("[찾기", "[바꾸기", "[새 파일 전체 내용", "[신규 파일 전문")


def _fp_block(lines: list[str], start: int) -> tuple[str, int] | None:
    """start 다음 줄부터 코드펜스 블록 하나를 꺼낸다 — (내용, 다음 줄 인덱스), 없으면 None.

    여는 펜스의 백틱 개수 N(3 이상)을 세고, 닫는 펜스는 백틱 N개 이상인 줄만 인정한다.
    내용에 ``` 줄이 들어 있으면 카드가 ```` 4개 펜스로 감싸면 그대로 보존된다.
    """
    i = start
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines):
        return None
    match = FP_FENCE_RE.match(lines[i])
    if not match:
        return None
    close_re = re.compile(r"^\s*`{%d,}\s*$" % len(match.group(1)))
    i += 1
    body: list[str] = []
    while i < len(lines):
        if close_re.match(lines[i]):
            return "\n".join(body), i + 1
        body.append(lines[i])
        i += 1
    return None


def parse_fastpath(instruction: str) -> dict:
    """카드 본문의 Fast Path 블록을 읽는다 → {"mode": "patch"|"new"|"", "pairs": [(찾기, 바꾸기)], "content", "reason"}."""
    lines = (instruction or "").splitlines()
    items: list[tuple[str, int, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        fam, ram, nam = FP_FIND_RE.match(line), FP_REPL_RE.match(line), FP_NEW_RE.match(line)
        if fam or ram or nam:
            kind = "find" if fam else "repl" if ram else "new"
            num = int((fam or ram).group(1)) if (fam or ram) else 0
            got = _fp_block(lines, i + 1)
            if not got:
                return {"mode": "", "reason": f"[{kind} {num}] 코드블록 없음"}
            items.append((kind, num, got[0]))
            i = got[1]
            continue
        if FP_FENCE_RE.match(line):  # 마커가 아닌 설명용 코드블록 — 안의 마커처럼 보이는 줄은 무시하고 건너뛴다
            got = _fp_block(lines, i)
            i = got[1] if got else i + 1
            continue
        bare = line.strip().strip("*").strip()
        if bare.startswith(FP_MARK_HEADS):
            return {"mode": "", "reason": f"마커 형식 불명확: {bare[:40]}"}
        i += 1
    if not items:
        return {"mode": "", "reason": "블록 없음"}
    if any(kind == "new" for kind, _num, _c in items):
        if len(items) != 1 or not items[0][2].strip():
            return {"mode": "", "reason": "신규 파일 마커 혼재 또는 빈 블록"}
        return {"mode": "new", "pairs": [], "content": items[0][2], "reason": ""}
    if len(items) % 2:
        return {"mode": "", "reason": "찾기/바꾸기 짝 불일치"}
    if len(items) // 2 > FASTPATH_MAX_PAIRS:
        return {"mode": "", "reason": f"찾기/바꾸기 {FASTPATH_MAX_PAIRS}쌍 초과"}
    pairs: list[tuple[str, str]] = []
    for k in range(0, len(items), 2):
        (fk, fn, fc), (rk, rn, rc) = items[k], items[k + 1]
        if fk != "find" or rk != "repl" or fn != k // 2 + 1 or rn != fn or not fc or fc == rc:
            return {"mode": "", "reason": f"찾기/바꾸기 짝 불일치 ({fn})"}
        pairs.append((fc, rc))
    return {"mode": "patch", "pairs": pairs, "content": "", "reason": ""}


def fp_apply(text: str, plan: dict) -> str:
    """메모리에서 정확 치환 — [찾기 N]이 순서대로 정확히 1번씩 일치해야 한다(아니면 ValueError)."""
    if plan.get("mode") == "new":
        return plan["content"] + "\n"
    out = text or ""
    for n, (find, repl) in enumerate(plan.get("pairs") or [], 1):
        count = out.count(find)
        if count != 1:
            raise ValueError(f"[찾기 {n}] {count}번 일치(정확히 1번이어야 함)")
        out = out.replace(find, repl, 1)
    return out


def fastpath_plan(instruction: str, repo: Path, hint: dict) -> dict:
    """Fast Path 진입 판정 — 통과면 {"ok": True, ...}, 아니면 {"ok": False, "reason"}."""
    if not env_flag("ROGI_FASTPATH", True):
        return {"ok": False, "reason": "ROGI_FASTPATH=0"}
    rel = (hint or {}).get("rel") or ""
    kind = (hint or {}).get("kind") or ""
    target_lines = [ln for ln in (instruction or "").splitlines() if TARGET_HINT_LINE_RE.match(ln)]
    if not rel or kind not in ("existing", "new") or len(target_lines) != 1:
        return {"ok": False, "reason": "대상 파일 1개 확정 불가"}
    if safe_relpath(rel) != rel or not _inside_repo(repo, rel):
        return {"ok": False, "reason": f"허용되지 않는 경로: {rel[:60]}"}
    parsed = parse_fastpath(instruction)
    if not parsed.get("mode"):
        return {"ok": False, "reason": parsed.get("reason") or "블록 없음"}
    path = repo / rel
    if parsed["mode"] == "new":
        if kind != "new" or path.exists():
            return {"ok": False, "reason": "신규 파일 상태 불일치(이미 있음)"}
    elif kind != "existing" or not path.exists():
        return {"ok": False, "reason": "기존 파일 상태 불일치(없음)"}
    plan = dict(parsed)
    plan.update(ok=True, rel=rel, kind=kind)
    return plan


def _fp_restore(repo: Path, rel: str, bak: Path, original: str | None) -> bool:
    """Fast Path 쓰기 전 상태로 원복 — 신규 파일은 삭제, 기존 파일은 원본 바이트 복원 + git checkout. 성공 여부."""
    target = repo / rel
    try:
        if original is None:
            if target.exists():
                target.unlink()
        elif bak.exists():
            target.write_bytes(bak.read_bytes())
    except OSError as error:
        log("ERROR", f"Fast Path 원복 실패 {rel}: {str(error)[:160]}")
    if original is not None:
        git(repo, "checkout", "--", rel)
    try:
        ok = (not target.exists()) if original is None else (
            target.exists() and target.read_text(encoding="utf-8-sig", errors="replace") == original)
    except OSError:
        ok = False
    log("INFO", f"Fast Path 원복 {'완료' if ok else '실패 — 백업 보존'} — {rel}")
    return ok


def run_exact_patch(db, task: dict, member: str, repo: Path, repo_name: str,
                    instruction: str, title: str, state: dict) -> str | None:
    """⚡ Fast Path 실행 — 진입 조건이 어긋나면 None(변경 0건 · 기존 aider 경로), 반영하면 결과 상태."""
    task_id = task["id"]
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    t0 = time.time()
    hint = target_file_hint(instruction, repo, list_repo_files(repo))
    plan = fastpath_plan(instruction, repo, hint)
    if not plan.get("ok"):
        log("INFO", f"Fast Path 미진입 {task_id[:8]} — {plan.get('reason')} → 기존 경로")
        return None
    rel = plan["rel"]
    path = repo / rel
    original = path.read_text(encoding="utf-8-sig") if path.exists() else None
    try:
        if original is not None and len(original.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"파일이 {MAX_FILE_BYTES} bytes 초과")
        updated = fp_apply(original or "", plan)
    except ValueError as error:
        log("INFO", f"Fast Path 미진입 {task_id[:8]} — {error} → 기존 경로")
        return None
    if updated == (original or "") or len(updated.encode("utf-8")) > MAX_FILE_BYTES:
        log("INFO", f"Fast Path 미진입 {task_id[:8]} — 변경 0줄 또는 크기 초과 → 기존 경로")
        return None
    stopped = stopped_or_none(db, task_id)
    if stopped:
        return "stopped"
    # 임시 백업(원본 바이트) → 쓰기 → 구문 검증 통과 필수 → 커밋·푸시. 실패하면 즉시 원복 + on_hold.
    bak_dir = procs_path().parent / "fastpath_backup"
    bak = bak_dir / f"{task_id[:8]}_{Path(rel).name}.bak"
    try:
        bak_dir.mkdir(parents=True, exist_ok=True)
        if original is not None:
            bak.write_bytes(path.read_bytes())
    except OSError as error:
        log("WARN", f"Fast Path 백업 실패({task_id[:8]}) — {str(error)[:120]} → 기존 경로")
        return None
    tmpdir = Path(os.environ.get("TEMP") or "/tmp") / f"rogi_{task_id[:8]}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    changed = [rel]
    settled = False    # True = 커밋·푸시 완료 또는 원복 성공 → 백업 파일 삭제
    committed = False  # True = 커밋·푸시 완료 — 뒤에서 예외가 나도 작업트리를 되돌리지 않는다
    sha = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8", newline="")
        log("INFO", f"Fast Path 파일 씀 {rel} ({len(updated)}자 · {plan['mode']} · 쌍 {len(plan.get('pairs') or [])}개)")
        problems = []
        if not has_real_content(rel, updated):
            problems.append(f"{rel}: 비어 있음(자리표시자만)")
        check = verify(rel, updated, tmpdir)
        if check != "ok":
            problems.append(f"{rel}: {check}")
        if problems:
            reason = "[Fast Path] 구문 검증 실패 — " + " | ".join(problems)[:300]
            settled = _fp_restore(repo, rel, bak, original)
            reason += "" if settled else f" · 원복 실패 — 백업 보존: {bak}"
            log("ERROR", f"{reason} ({task_id[:8]})")
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "fastpath_verify_failed",
                                                "model": FASTPATH_LABEL, "repo": repo_name, "files": [rel],
                                                "restored": settled}, from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] Fast Path({FASTPATH_LABEL}) 구문 검증을 통과하지 못해 되돌렸습니다 — "
                    f"{problems[0][:120]}", task_id, agent_key=member)
            return "on_hold"
        ds_note = ""
        marked = mark_dev_status_review(repo, task_id)
        if marked:
            ds_rel, ds_code, ds_text = marked
            changed.append(ds_rel)
            json.loads(ds_text)  # dev-status.json 도 JSON 검증 (실패하면 아래 except 가 원복·on_hold)
            (repo / ds_rel).write_text(ds_text, encoding="utf-8", newline="")
            ds_note = f" · {ds_code} 검수대기"
        hits = find_truncated_files(repo)
        if hits:
            detail = truncation_summary(hits)
            revert_truncated(repo, changed, hits)
            settled = _fp_restore(repo, rel, bak, original)
            reason = f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail}"
            reason += "" if settled else f" · 원복 실패 — 백업 보존: {bak}"
            log("ERROR", f"{reason} ({task_id[:8]})")
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "truncation_guard",
                                                "lines": hits, "files": [hit["path"] for hit in hits],
                                                "model": FASTPATH_LABEL, "repo": repo_name, "restored": settled},
                       from_status="in_progress", agent_key=member)
            say(db, f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail} · 원복 완료 · [{member_name}] {FASTPATH_LABEL}",
                task_id, agent_key=member)
            return "on_hold"
        if stopped_or_none(db, task_id):
            revert_tree(repo, changed)
            settled = _fp_restore(repo, rel, bak, original)
            return "stopped"
        message = (f"{member}({FASTPATH_LABEL}): {title[:100]}"
                   f"\n\n{FASTPATH_LABEL} 자동 반영 · task #{task_id[:8]}")
        ok, sha, detail = commit_and_push(repo, changed, message)
        if not ok:
            settled = _fp_restore(repo, rel, bak, original)
            for extra in changed[1:]:
                git(repo, "checkout", "--", extra)
            reason = (f"[안전장치] 빈 커밋 차단 — {detail[len(EMPTY_COMMIT_PREFIX):]}"
                      if detail.startswith(EMPTY_COMMIT_PREFIX) else detail[:300])
            reason += "" if settled else f" · 원복 실패 — 백업 보존: {bak}"
            log("ERROR", f"Fast Path 커밋·푸시 실패 {task_id[:8]}: {detail[:200]}")
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "fastpath_commit_failed",
                                                "model": FASTPATH_LABEL, "repo": repo_name, "files": changed,
                                                "restored": settled}, from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] Fast Path({FASTPATH_LABEL}) 커밋·푸시에서 막혔습니다 — {detail[:140]}. "
                    f"파일은 원래대로 되돌렸습니다.", task_id, agent_key=member)
            return "on_hold"
        committed = True
        settled = True
        summary = (f"{FASTPATH_LABEL} 정확 치환 {len(plan['pairs'])}쌍" if plan["mode"] == "patch"
                   else f"{FASTPATH_LABEL} 신규 파일 전문")
        set_status(db, task_id, "in_progress", {"review": "검수대기", "commit": sha, "model": FASTPATH_LABEL,
                                                "repo": repo_name, "files": changed, "summary": summary},
                   from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] 개발완료({FASTPATH_LABEL}) — {title[:60]} · 커밋 {sha} · "
                f"{', '.join(changed)}{ds_note} | 루다 검수대기(전산팀은 다음 순위로 넘어감)",
            task_id, agent_key=member)
        touch_agent(db, "idle", "개발 완료 · 검수 대기", agent_key=member)
        state["last_commit"] = {"commit": sha, "files": changed, "at": now_iso(), "engine": FASTPATH_LABEL}
        elapsed = round(time.time() - t0, 1)
        state["last_fastpath"] = {"task": task_id[:8], "mode": plan["mode"],
                                  "pairs": len(plan.get("pairs") or []), "sec": elapsed, "at": now_iso()}
        log("INFO", f"개발완료·검수대기({FASTPATH_LABEL}) {task_id[:8]} → 커밋 {sha} ({', '.join(changed)}) · {elapsed}s")
        return "review"
    except Exception as error:  # noqa: BLE001 — 예외가 나도 쓰기 전 상태로 되돌린다(커밋 뒤에는 되돌리지 않는다)
        if committed:
            log("ERROR", f"Fast Path 커밋 뒤 기록 실패 {task_id[:8]}: {type(error).__name__}: {str(error)[:200]}")
            try:
                set_status(db, task_id, "on_hold",
                           {"reason": f"커밋·푸시 완료({sha}) 뒤 상태 기록 실패: {type(error).__name__}: {str(error)[:160]}",
                            "safety": "fastpath_post_commit_error", "commit": sha,
                            "model": FASTPATH_LABEL, "repo": repo_name, "files": changed},
                           from_status="in_progress", agent_key=member)
                say(db, f"[{member_name}] Fast Path({FASTPATH_LABEL}) 커밋({sha})·푸시는 끝났지만 상태 기록 중 오류 — "
                        f"{str(error)[:120]}", task_id, agent_key=member)
            except Exception:  # noqa: BLE001
                pass
            return "on_hold"
        log("ERROR", f"Fast Path 예외 {task_id[:8]}: {type(error).__name__}: {str(error)[:200]}")
        settled = _fp_restore(repo, rel, bak, original)
        for extra in changed[1:]:
            git(repo, "checkout", "--", extra)
        reason = f"Fast Path 예외: {type(error).__name__}: {str(error)[:200]}"
        reason += "" if settled else f" · 원복 실패 — 백업 보존: {bak}"
        set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "fastpath_exception",
                                            "model": FASTPATH_LABEL, "repo": repo_name, "files": changed,
                                            "restored": settled},
                   from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] Fast Path({FASTPATH_LABEL}) 처리 중 오류로 되돌렸습니다 — {str(error)[:120]}",
            task_id, agent_key=member)
        return "on_hold"
    finally:
        if settled:
            try:
                bak.unlink()
            except OSError:
                pass
        elif original is not None:
            log("WARN", f"Fast Path 원복 실패 — 백업 보존: {bak}")


def cli_engine_specs() -> list[tuple[str, str]]:
    """무료 CLI 엔진 순서 — 코디(프론트) OpenCode 무료 모델 → agy → gemini-cli."""
    specs: list[tuple[str, str]] = [("opencode", model) for model in opencode_models()]
    specs.append(("agy", ""))
    specs.append(("gemini-cli", ""))
    return specs


def cli_engine_key(kind: str, model: str) -> str:
    return f"opencode:{model}" if kind == "opencode" else kind


def try_free_cli_chain(db, task, member, repo, repo_name, instruction, title, state, dry_run):
    """무료 CLI 엔진을 순서대로 시도한다. 하나라도 성공하면 결과 상태를, 모두 안 되면 None."""
    for kind, model in cli_engine_specs():
        key = cli_engine_key(kind, model)
        if not engine_available(state, key):
            log("INFO", f"CLI 엔진 {key} 한도·차단 휴식 중 — 건너뜀")
            continue
        if kind == "opencode":
            cli = run_opencode_cli(repo, repo_name, instruction, title, model, member=member)
        elif kind == "agy":
            cli = run_agy_cli(repo, repo_name, instruction, title, member=member)
        else:
            cli = run_gemini_cli(repo, repo_name, instruction, title, member=member)
        stopped = stopped_or_none(db, task["id"])
        if stopped:
            revert_tree(repo, list(cli.get("files") or []))
            return "stopped"
        if not cli.get("ok"):
            log("INFO", f"{key} 경로 미사용 — {cli.get('note') or '사유 없음'} → 다음 엔진")
            note_engine_failure(state, key, (cli.get("output") or "") + " " + (cli.get("note") or ""), 1800)
            write_state(state)
            continue
        changed = list(cli.get("files") or [])
        log("INFO", f"{key} 변경 {len(changed)}개: {', '.join(changed)}")
        return finish_cli_changes(db, task, member, str(cli.get("engine") or key), changed,
                                  repo, repo_name, state, dry_run)
    return None


def hold_big_file_groq_skip(db, task, member, repo_name, state, dry_run, files, why="") -> str:
    """② 대형 파일 0줄 편집 — Groq 축약 컨텍스트 폴백을 끊고 명확한 실패 사유를 남긴다(on_hold)."""
    task_id = task["id"]
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    reason = "대형 파일 편집 0줄 — Groq 폴백 생략" + (f" ({why})" if why else "")
    log("WARN", f"수정안 생성 중단 {task_id[:8]}: {reason}"
                + (f" · 대상 {', '.join(files)[:120]}" if files else ""))
    if not dry_run:
        state.get("retry", {}).pop(task_id, None)
        set_status(db, task_id, "on_hold",
                   {"reason": reason[:400], "safety": "big_file_groq_skip", "groq_fallback": False,
                    "files": files[:6], "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] 대형 파일({', '.join(files)[:80] or '대형'}) — {why or '한도 휴식'}이라 "
                f"Groq 재시도 없이 중단했습니다. 한도 회복 후 다시 지시해 주시면 바로 재시도하겠습니다.",
            task_id, agent_key=member)
    return "on_hold"


def newfile_retry_wait(state: dict, task: dict) -> str:
    """신규 파일 aider 재시도 예약 시각(UTC ISO)이 아직 안 왔으면 그 시각을 돌려준다 — 30초 점검마다 중복 픽업 방지."""
    entry = (state.get("newfile_retry") or {}).get(str((task or {}).get("id") or ""))
    if not isinstance(entry, dict):
        return ""
    next_at = str(entry.get("next_at") or "")
    return next_at if next_at and next_at > now_iso() else ""


def schedule_newfile_retry(db, task, member: str, repo_name: str, state: dict,
                           hint_rel: str, why: str, failed: bool = True) -> str:
    """신규 파일 카드 aider 실패 → Gemini JSON 경로로 내리지 않고 상한 내에서 300초 뒤 재시도(pending).

    - 실패 1회당 재시도 횟수 +1(상한 NEWFILE_MAX_RETRIES=2), 300초 이상 간격(NEWFILE_RETRY_DELAY=300).
    - 반환값 "retry" 는 check_once 에서 task_fails[task]+=1 로 집계되고, 상한 소진 "on_hold" 는
      task_fails+=1 + fails_count+=1(MAX_FAILS_PER_HOUR=6 이면 10분 휴식)로 기존과 똑같이 집계된다.
    - failed=False(엔진 휴식·쿨다운으로 시도 자체를 못함)는 재시도 횟수를 소모하지 않는다.
    """
    task_id = task["id"]
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    table = state.setdefault("newfile_retry", {})
    entry = table.get(task_id) if isinstance(table.get(task_id), dict) else {}
    tries = int(entry.get("tries") or 0) + (1 if failed else 0)
    if tries <= NEWFILE_MAX_RETRIES:
        delay = AIDER_SLIM_FAIL_COOLDOWN if aider_slim_on() else NEWFILE_RETRY_DELAY
        next_at = ((datetime.now(timezone.utc) + timedelta(seconds=delay))
                   .isoformat(timespec="seconds").replace("+00:00", "Z"))
        table[task_id] = {"tries": tries, "next_at": next_at, "at": now_iso(), "hint": hint_rel}
        set_status(db, task_id, "pending",
                   {"reason": f"new-file aider 재시도 예약 {tries}/{NEWFILE_MAX_RETRIES} — {delay}초 뒤 다시: {why[:160]}",
                    "hint": hint_rel, "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        touch_agent(db, "working", f"신규 파일 aider 재시도 대기 {tries}/{NEWFILE_MAX_RETRIES}", agent_key=member)
        log("WARN", f"신규 파일 aider 재시도 예약 {task_id[:8]} {tries}/{NEWFILE_MAX_RETRIES} → {next_at} UTC · {why[:120]}")
        return "retry"
    table.pop(task_id, None)
    reason = f"new-file aider 재시도 소진({NEWFILE_MAX_RETRIES}회) — {why[:200]}"
    log("WARN", f"{reason} ({task_id[:8]})")
    set_status(db, task_id, "on_hold",
               {"reason": reason[:400], "safety": "newfile_aider_retry_exhausted", "hint": hint_rel,
                "repo": repo_name},
               from_status="in_progress", agent_key=member)
    say(db, f"[{member_name}] 신규 파일({hint_rel}) 프리랜서 재시도 상한({NEWFILE_MAX_RETRIES}회) 소진 — "
            f"{why[:120]}. 다른 방법이 필요합니다.", task_id, agent_key=member)
    return "on_hold"


def run_api_patch(db, task, member, repo, repo_name, instruction, title, state, dry_run):
    """무료 API(Gemini API → Groq) 패치 경로. 시도할 API 엔진이 하나도 없으면 None(다른 엔진으로 인계)."""
    task_id = task["id"]
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    files = list_repo_files(repo)
    if not files:
        reason = "저장소 파일 목록을 읽지 못했습니다"
        if not dry_run:
            set_status(db, task_id, "on_hold", {"reason": reason}, from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] {reason}. 저장소 상태 확인이 필요합니다.", task_id, agent_key=member)
        return "on_hold"
    hint_info = target_file_hint(instruction, repo, files)
    hint_rel = hint_info.get("rel") or ""
    big_task = is_big_file_task(task, hint_info, repo)
    if not any(engine_available(state, key) for key in ("gemini", "groq")):
        log("INFO", "무료 API 엔진(gemini·groq) 모두 한도 휴식 중 — 다른 엔진으로 인계")
        return None
    if big_task and not engine_available(state, "gemini"):
        # ② 대형 파일은 Groq 축약 컨텍스트로 수정해도 0줄 실패만 반복한다 → Groq 폴백 생략, 사유 남기고 중단
        return hold_big_file_groq_skip(db, task, member, repo_name, state, dry_run, [],
                                       "Gemini 무료 한도 휴식 중")

    picked, pick_reason = plan_files(instruction, title, files, state, allow_groq=not big_task,
                                     hint=hint_info)
    contents = {rel: read_text(repo, rel) for rel in picked}
    if hint_rel and hint_info.get("kind") == "new":
        contents = {hint_rel: contents.get(hint_rel, "")}   # 신규 파일은 빈 내용으로라도 컨텍스트에 넘긴다
    else:
        contents = {rel: text for rel, text in contents.items() if text}
    log("INFO", f"대상 파일 {len(contents)}개 ({pick_reason}): {', '.join(contents) or '(없음)'}")
    large_files = is_large_context(contents)
    allow_groq = not (big_task or large_files)
    if not allow_groq and not engine_available(state, "gemini"):
        return hold_big_file_groq_skip(db, task, member, repo_name, state, dry_run, large_files or picked,
                                       "Gemini 무료 한도 휴식 중")

    stopped = stopped_or_none(db, task_id)
    if stopped:
        return "stopped"
    try:
        data, model = make_patch(instruction, title, contents, repo, state, allow_groq=allow_groq,
                                 hint=hint_info)
    except AllEnginesBlocked as error:
        log("WARN", f"무료 API 엔진 모두 한도 휴식 중({task_id[:8]}) — 다른 엔진으로 인계: {str(error)[:120]}")
        return None
    except GroqFallbackSkipped as error:
        # ② 대형 파일 편집이 0줄로 실패한 뒤 Groq 로 넘겨도 같은 실패만 반복 → 루프를 끊고 사유를 남긴다
        log("WARN", f"Groq 폴백 생략 {task_id[:8]}: {str(error)[:200]}")
        return hold_big_file_groq_skip(db, task, member, repo_name, state, dry_run,
                                       large_files or picked, "Gemini 모델 호출 실패")
    except Exception as error:
        attempts = int(state.get("retry", {}).get(task_id, 0)) + 1
        if not dry_run and attempts < MAX_MODEL_ATTEMPTS:
            # 503·429 같은 일시 오류는 지시를 pending 으로 돌려 다음 점검에서 다시 시도한다
            state.setdefault("retry", {})[task_id] = attempts
            set_status(db, task_id, "pending",
                       {"reason": f"model error {attempts}/{MAX_MODEL_ATTEMPTS}: {str(error)[:200]}",
                        "repo": repo_name}, from_status="in_progress", agent_key=member)
            touch_agent(db, "working", f"모델 응답 지연 — {attempts}/{MAX_MODEL_ATTEMPTS} 재시도 대기",
                        agent_key=member)
            log("WARN", f"수정안 생성 일시 실패({attempts}/{MAX_MODEL_ATTEMPTS}) — 다음 점검에서 재시도: {str(error)[:160]}")
            return "retry"
        reason = f"수정안 생성 실패: {error}"
        log("ERROR", reason)
        if not dry_run:
            state.get("retry", {}).pop(task_id, None)
            set_status(db, task_id, "on_hold", {"reason": reason[:500], "repo": repo_name},
                       from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] 지시를 코드로 옮기지 못했습니다({str(error)[:120]}). "
                    f"저장소를 더 좁혀 다시 지시해 주시면 바로 재시도하겠습니다.", task_id, agent_key=member)
        return "on_hold"

    stopped = stopped_or_none(db, task_id)
    if stopped:
        return "stopped"
    summary = str(data.get("summary") or "").strip()[:300]
    try:
        updated, originals, notes = apply_patch(repo, data, set(contents))
    except Exception as error:
        reason = str(error)
        if large_files and ("적용할 변경이 없습니다" in reason or "찾을 원문이" in reason
                            or "실제로 바뀐 내용이 없습니다" in reason):
            reason = f"대형 파일({', '.join(large_files)}) 편집 0줄 — Groq 폴백 생략: {reason}"
        log("WARN", f"수정안 적용 불가 {task_id[:8]}: {reason}")
        if not dry_run:
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "summary": summary,
                                                "model": model, "repo": repo_name},
                       from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] 수정안을 적용할 수 없었습니다 — {reason[:150]}", task_id, agent_key=member)
        return "on_hold"

    tmpdir = Path(os.environ.get("TEMP") or "/tmp") / f"rogi_{task_id[:8]}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    if hint_rel:  # TASK-067 필수 3 — 변경 범위 가드: 힌트 1개 파일만 바뀌었는지(아직 파일에 쓰기 전)
        real = [rel for rel in updated if Path(rel).name not in BOOKKEEPING_FILES]
        if set(real) != {hint_rel}:
            extra = [rel for rel in real if rel != hint_rel]
            reason = (f"[안전장치] 변경 범위 가드 — 힌트 {hint_rel} 외 파일 변경"
                      + (f": {', '.join(extra)[:200]}" if extra else " (힌트 파일 변경 없음)"))
            log("WARN", f"변경 범위 가드 {task_id[:8]}: {reason}")
            if not dry_run:
                set_status(db, task_id, "on_hold",
                           {"reason": reason[:400], "safety": "hint_scope_guard", "hint": hint_rel,
                            "files": list(updated), "model": model, "repo": repo_name},
                           from_status="in_progress", agent_key=member)
                say(db, f"[안전장치] 변경 범위 가드로 커밋 차단 — {reason[:160]} · "
                        f"[{member_name}] {model}", task_id, agent_key=member)
            return "on_hold"
    problems = []
    for rel, text in updated.items():
        if Path(rel).name not in BOOKKEEPING_FILES and not has_real_content(rel, text):
            problems.append(f"{rel}: 비어 있음(자리표시자만)")
            continue
        result = verify(rel, text, tmpdir)
        if result != "ok":
            problems.append(f"{rel}: {result}")
    if problems:
        reason = "구문 검증 실패 — " + " | ".join(problems)[:400]
        log("WARN", f"{reason}")
        if not dry_run:
            set_status(db, task_id, "on_hold", {"reason": reason, "model": model, "repo": repo_name},
                       from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] 수정안이 구문 검증을 통과하지 못해 적용하지 않았습니다(롤백 완료). "
                    f"{problems[0][:120]}", task_id, agent_key=member)
        return "on_hold"

    # dev-status.json 대기 목록에 이 지시가 있으면 '개발완료 · 검수대기(90%)'를 같은 커밋에 담는다
    ds_note = ""
    if not dry_run:
        marked = mark_dev_status_review(repo, task_id)
        if not marked:
            log("WARN", f"dev-status.json 에 이 지시({task_id[:8]}) 항목이 없어 검수대기 표기를 건너뜀")
        if marked:
            ds_rel, ds_code, ds_text = marked
            if ds_rel in updated:
                updated[ds_rel] = ds_text
            elif len(updated) < MAX_FILES:
                try:
                    originals[ds_rel] = (repo / ds_rel).read_text(encoding="utf-8-sig")
                except OSError:
                    originals[ds_rel] = None
                updated[ds_rel] = ds_text
            if ds_rel in updated:
                notes.append(f"{ds_rel} ({ds_code} 개발완료·검수대기)")
                ds_note = f" · {ds_code} 검수대기"
                log("INFO", f"dev-status {ds_code} → 진행 90% · 루다 검수대기로 기록")

    preview = "\n".join(diff_preview(rel, originals.get(rel) or "", text) for rel, text in updated.items())

    if dry_run:
        print(json.dumps({
            "task": task_id[:8], "title": title, "repo": repo_name, "model": model,
            "summary": summary, "files": notes, "problems": problems,
            "commit_message": data.get("commit_message", ""),
            "diff": preview[:4000],
        }, ensure_ascii=False, indent=1))
        return "dry-run"

    for rel, text in updated.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        log("INFO", f"파일 씀 {rel} ({len(text)}자)")

    # ① 파일 절단 보호 — 커밋 전에 기존 대형 파일이 50% 이상 줄었는지 검사한다(800dabb 재발 방지)
    hits = find_truncated_files(repo)
    if hits:
        detail = truncation_summary(hits)
        revert_truncated(repo, list(updated), hits)
        reason = f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail}"
        log("ERROR", f"{reason} ({task_id[:8]})")
        set_status(db, task_id, "on_hold",
                   {"reason": reason[:400], "safety": "truncation_guard", "lines": hits,
                    "files": [hit["path"] for hit in hits], "model": model, "repo": repo_name},
                   from_status="in_progress", agent_key=member)
        say(db, f"[안전장치] 파일 절단 감지로 커밋 차단 — {detail} · 원복 완료 · "
                f"[{member_name}] {model}", task_id, agent_key=member)
        return "on_hold"

    message = str(data.get("commit_message") or "").strip()
    if not message:
        message = f"rogi: {title} (task #{task_id[:8]})"
    message = f"{message[:120]}\n\nrogi_runner 자동 반영 · task #{task_id[:8]}"

    ok, sha, detail = commit_and_push(repo, list(updated), message)
    if not ok:
        for rel, original in originals.items():
            path = repo / rel
            if original is None:
                try:
                    path.unlink()
                except OSError:
                    pass
            else:
                path.write_text(original, encoding="utf-8", newline="")
        if detail.startswith(EMPTY_COMMIT_PREFIX):
            reason = f"[안전장치] 빈 커밋 차단 — {detail[len(EMPTY_COMMIT_PREFIX):]}"
            log("ERROR", f"빈 커밋 차단 {task_id[:8]}: {detail}")
            set_status(db, task_id, "on_hold", {"reason": reason[:400], "safety": "empty_commit_guard",
                                                "model": model, "repo": repo_name, "files": list(updated)},
                       from_status="in_progress", agent_key=member)
            say(db, f"[안전장치] 빈 커밋 감지로 커밋 차단 — 실제 변경 0줄이라 커밋하지 않았습니다. "
                    f"[{member_name}] {model}", task_id, agent_key=member)
            return "on_hold"
        log("ERROR", f"커밋·푸시 실패 {task_id[:8]}: {detail}")
        set_status(db, task_id, "on_hold", {"reason": detail[:400], "model": model, "repo": repo_name,
                                            "files": list(updated)}, from_status="in_progress", agent_key=member)
        say(db, f"[{member_name}] 수정은 만들었지만 커밋·푸시에서 막혔습니다 — {detail[:140]}. "
                f"파일은 원래대로 되돌렸습니다.", task_id, agent_key=member)
        return "on_hold"

    set_status(db, task_id, "in_progress", {"review": "검수대기", "commit": sha, "model": model,
                                             "repo": repo_name, "files": list(updated),
                                             "summary": summary}, from_status="in_progress", agent_key=member)
    say(db, f"[{member_name}] 개발완료 — {title[:60]} · 커밋 {sha} · {', '.join(updated)}{ds_note} "
            f"| 루다 검수대기(전산팀은 다음 순위로 넘어감)", task_id, agent_key=member)
    touch_agent(db, "idle", "개발 완료 · 검수 대기", agent_key=member)
    state["last_commit"] = {"commit": sha, "files": list(updated), "at": now_iso()}
    log("INFO", f"개발완료·검수대기 {task_id[:8]} → 커밋 {sha} ({', '.join(updated)})")
    return "review"


def run_task(db, task: dict, dry_run: bool, state: dict) -> str:
    """지시 1건 처리. 돌려주는 값은 결과 상태(review/on_hold/retry/blocked/skipped/dry-run)."""
    task_id = task["id"]
    title = (task.get("title") or "").strip()[:120]
    instruction = (task.get("description") or task.get("title") or "").strip()
    member = classify_member(task)
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    kind_note = "UI·대형파일" if member == "cody" else "Python·SQL·작은 모듈"
    log("INFO", f"지시 시작 {task_id[:8]}: {title} [담당 {member_name} · {kind_note}]")
    _ACTIVE["task_id"] = task_id
    _ACTIVE["pids"] = []
    write_procs()

    repo, repo_name = pick_repo(task)
    if not (repo / ".git").exists():
        reason = f"저장소를 찾지 못했습니다: {repo}"
        log("ERROR", reason)
        if not dry_run:
            set_status(db, task_id, "on_hold", {"reason": reason, "repo": str(repo)},
                       from_status="in_progress", agent_key=member)
            say(db, f"[{member_name}] 착수하려 했지만 {repo_name} 저장소 경로를 찾지 못했습니다({repo}). "
                    f"확인 부탁드립니다.", task_id, agent_key=member)
        return "on_hold"

    dirty = repo_dirty(repo)
    if dirty:
        log("WARN", f"{repo_name} 미커밋 변경이 있어 이번엔 손대지 않습니다: {dirty.splitlines()[0][:80]}")
        if not dry_run:
            # 보류 메시지는 점검 시작 시 이미 한 번 걸러지므로 여기서는 기록만 한다(30초 반복 방지)
            set_status(db, task_id, "pending", {"reason": "repo dirty", "repo": str(repo)},
                       from_status="in_progress", agent_key=member)
        return "skipped"

    # 전산팀 자동배분 — 작업 성격과 맞지 않게 적힌 담당(로기↔코디)을 바로잡는다
    prev_assignee = (task.get("assignee") or "").strip()
    if not dry_run and prev_assignee != member_name:
        reassign_task(db, task_id, member)
        say(db, f"[전산팀 자동배분] {prev_assignee or '미지정'} → {member_name} ({kind_note}) — {title[:60]}",
            task_id, agent_key=member)
        log("INFO", f"전산팀 자동배분 {prev_assignee or '-'} → {member_name} ({kind_note}) {task_id[:8]}")
        task["assignee"] = member_name

    fails = int((state.get("task_fails") or {}).get(task_id, 0))
    had_failure = fails >= 1 or bool(task.get("had_hold"))
    big = is_big_file_task(task)

    if dry_run:
        return run_api_patch(db, task, member, repo, repo_name, instruction, title, state, True) or "dry-run"

    hint_info = target_file_hint(instruction, repo, list_repo_files(repo))
    newfile_hint = hint_info.get("rel") if hint_info.get("kind") == "new" else ""
    direct_newfile = bool(newfile_hint and env_flag(NEWFILE_DIRECT_ENV, True) and freelance_ready())
    if direct_newfile:
        log("INFO", f"신규 파일 카드 OpenRouter aider 직행 {task_id[:8]} — {newfile_hint} "
                    f"({NEWFILE_DIRECT_ENV}=1·실패 시 Gemini JSON 경로로 내리지 않고 {NEWFILE_RETRY_DELAY}초 간격 재시도 {NEWFILE_MAX_RETRIES}회)")

    # ⚡ Fast Path — 합의된 [찾기 N]/[바꾸기 N]·신규 파일 전문 카드는 LLM(aider) 없이 즉시 반영한다.
    #    조건이 하나라도 어긋나면 None 을 돌려주고(변경 0건) 아래 기존 aider 경로가 그대로 이어간다.
    fp_result = run_exact_patch(db, task, member, repo, repo_name, instruction, title, state)
    if fp_result:
        return fp_result

    # ① 임시 유료 프리랜서(Aider + OpenRouter) — 대표님 지시(2026-12-18):
    #    UI·대형파일(app.js·index.html·Rider Log) 및 기존 실패 이력이 있는 건은
    #    무료 모델에서 재시도하며 시간 끌지 말고 **즉시 프리랜서로 직행**한다.
    #    (OPENROUTER_API_KEY 가 .env 에 있을 때만)
    fr_can_run = (freelance_ready() and engine_available(state, "freelance")
                  and not _recently_failed_freelance(
                      state, task_id, AIDER_SLIM_FAIL_COOLDOWN if aider_slim_on() else 300))
    if fr_can_run:
        stopped = stopped_or_none(db, task_id)
        if stopped:
            return "stopped"
        fr = run_aider_freelance(repo, repo_name, instruction, title, member, state)
        stopped = stopped_or_none(db, task_id)
        if stopped:
            revert_tree(repo, list(fr.get("files") or []))
            return "stopped"
        if fr.get("ok"):
            cost = fr.get("cost")
            note = f" · ${cost:.4f}" if cost is not None else ""
            return finish_cli_changes(db, task, member, f"프리랜서(aider · {freelance_model().split('/')[-1]})",
                                      list(fr.get("files") or []), repo, repo_name, state, dry_run,
                                      extra_note=note)
        log("WARN", f"프리랜서 경로 미사용 — {fr.get('note')} → 무료 팀 엔진으로 인계")
        state.setdefault("freelance_failed", {})[task_id] = now_iso()
        fr_text = (fr.get("output") or "") + " " + (fr.get("note") or "")
        # ③ 실제 HTTP 401/402 또는 잔액 부족 JSON일 때만 차단한다 — '401'·'budget' 우연한 단어로 6시간 차단 금지
        apply_freelance_block(state, fr_text)
        write_state(state)
        if direct_newfile:  # TASK-067 A안: 신규 파일 카드는 Gemini JSON 으로 내려가지 않고 aider 재시도
            return schedule_newfile_retry(db, task, member, repo_name, state, newfile_hint,
                                          str(fr.get("note") or "aider 실패"), failed=True)
    elif direct_newfile:  # aider 가 휴식·쿨다운 중 — Gemini 로 내려가지 않고 다음 시각에 다시
        return schedule_newfile_retry(db, task, member, repo_name, state, newfile_hint,
                                      "프리랜서 엔진 휴식/쿨다운 중", failed=False)

    # ② 무료 팀 엔진 — 한쪽이 한도(429)면 대기 없이 곧바로 다음 엔진으로 인계(폴백)
    #    코디(UI·대형파일): OpenCode 무료 CLI → agy → gemini-cli → (폴백) Gemini API → Groq API
    #    로기(Python·SQL): Gemini API → Groq API → (폴백) OpenCode 무료 CLI → agy → gemini-cli
    stopped = stopped_or_none(db, task_id)
    if stopped:
        return "stopped"
    res = run_api_patch(db, task, member, repo, repo_name, instruction, title, state, dry_run)
    if res:
        return res

    set_status(db, task_id, "pending",
               {"reason": "무료 엔진 모두 한도 휴식 중 — 대기 없이 다음 점검에서 재시도", "repo": repo_name},
               from_status="in_progress", agent_key=member)
    log("INFO", f"무료 엔진 모두 한도 휴식 중 {task_id[:8]} — pending 으로 되돌림(대기 없음)")
    return "blocked"

def recent_runs(state: dict) -> list[str]:
    """최근 1시간 자동 커밋 시각 목록(UTC ISO 로 저장되므로 시간대를 맞춰 비교한다)."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    out: list[str] = []
    for item in state.get("runs", []) or []:
        try:
            ts = datetime.fromisoformat(str(item).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts > cutoff:
                out.append(str(item))
        except ValueError:
            continue
    return out


def note_status(db, state: dict, text: str, status: str = "idle") -> None:
    """로기 상태 문구를 바꾼다(같은 문구면 다시 쓰지 않는다 — DB 부하 방지)."""
    if state.get("last_note") == text:
        return
    state["last_note"] = text
    touch_agent(db, status, text)


def check_once(db=None, dry_run: bool = False, task_hint: str = "") -> str:
    """새 로기 지시 1건 처리. 'none' / 'review' / 'completed' / 'on_hold' / 'skipped' / 'dry-run'."""
    load_env()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if db is None:
        if not token:
            log("ERROR", "SUPABASE_PAT 가 없습니다 (.env 확인)")
            return "none"
        db = make_db(token)

    state = read_state()
    if state.pop("since", None) is not None:  # 옛 '활성 시각' 차단값은 지운다(이제 막지 않는다)
        write_state(state)
        log("INFO", "옛 활성 시각(since) 차단 해제 — 오늘부터 12/22 대기 건도 자동 진행된다")

    pause_until = state.get("pause_until") or ""
    if pause_until and pause_until > now_iso():
        note_status(db, state, f"자동개발 잠시 쉼 — {pause_until[11:16]}(UTC) 까지 (연속 보류 {state.get('fails_count', 0)}건)")
        state["last_check"] = now_iso()
        write_state(state)
        return "none"

    runs = recent_runs(state)
    state["runs"] = runs
    limit = int(os.environ.get("ROGI_MAX_PER_HOUR", DEFAULT_MAX_PER_HOUR))
    if not dry_run and len(runs) >= limit:
        log("INFO", f"한 시간 자동 커밋 한도({limit}건)에 닿아 이번 점검은 건너뜁니다")
        note_status(db, state, f"시간당 커밋 한도({limit}건) 대기")
        return "none"

    if not dry_run:  # 중단된 실행이 남긴 변경을 먼저 정리한다(재기동 직후 1회)
        try:
            fixed = recover_interrupted(db, state)
            if fixed:
                write_state(state)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"중단 실행 복구 실패: {str(error)[:160]}")

    if not dry_run:  # 끊긴 실행이 잡고 놓은 지시(in_progress)를 pending 으로 되돌린다
        try:
            reset_stale_in_progress(db)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"멈춘 지시 복구 실패: {str(error)[:160]}")

    if not dry_run:  # 대표님 지시(2026-12-18): 잔여 미커밋 변경은 stash 로 치워 두고 즉시 다음 pending 으로 진행
        note = dirty_repo_note()
        if note:
            log("INFO", f"저장소에 미커밋 변경 감지 — stash 후 진행 시도: {note}")
            cleaned = auto_clean_dirty_repos()
            note = dirty_repo_note()
            if note:  # stash 로도 안 풀리는 경우(잠금·충돌 등)만 대기
                log("INFO", f"stash 후에도 미커밋 변경이 남아 이번 점검은 건너뜁니다 — {note}")
                note_status(db, state, f"저장소 미커밋 변경 대기 — {note[:80]}")
                state["last_check"] = now_iso()
                write_state(state)
                return "none"
            log("INFO", f"미커밋 잔여 stash 완료({cleaned or '정리됨'}) — 바로 다음 지시로 진행")

    task = select_task(db, task_hint)
    if task and not task_hint:
        wait_until = newfile_retry_wait(state, task)
        if wait_until:  # 신규 파일 aider 재시도 예약 시각 전 — 30초마다 같은 건을 다시 집지 않는다
            log("INFO", f"신규 파일 aider 재시도 대기 {task['id'][:8]} — 다음 {wait_until} UTC (중복 픽업 방지)")
            task = select_task(db, task_hint, exclude_ids={task["id"]})
            if not task:
                note_status(db, state, f"신규 파일 재시도 대기 — {wait_until[11:19]}(UTC)")
                state["last_check"] = now_iso()
                write_state(state)
                return "none"
    if not task:
        note_status(db, state, "대기 지시 없음 — 다음 점검에서 다시 본다")
        state["last_check"] = now_iso()
        write_state(state)
        return "none"

    log("INFO", f"새 지시 발견 {task['id'][:8]}: {(task.get('title') or '')[:60]}")
    if dry_run:
        return run_task(db, task, True, state)

    if not claim_task(db, task["id"]):
        log("INFO", f"다른 워커가 먼저 잡았습니다 {task['id'][:8]}")
        return "skipped"
    member = classify_member(task)
    member_name = TEAM_MEMBERS.get(member, AGENT_NAME)
    kind_note = "UI·대형파일" if member == "cody" else "Python·SQL·작은 모듈"
    prev_assignee = (task.get("assignee") or "").strip()
    dispatch = (f" · 자동배분 {prev_assignee}→{member_name}({kind_note})"
                if prev_assignee and prev_assignee != member_name else f" · {kind_note}")
    started = state.get("started", [])
    if task["id"] not in started:
        touch_agent(db, "working", "개발 작업 시작", agent_key=member)
        say(db, f"[{member_name}] 착수{dispatch} — {(task.get('title') or '')[:80]}", task["id"],
            agent_key=member)
        started = (started + [task["id"]])[-200:]
        state["started"] = started
    result = run_task(db, task, False, state)
    _ACTIVE["task_id"] = ""
    _ACTIVE["pids"] = []
    clear_procs()
    task_fails = state.setdefault("task_fails", {})
    if result in ("completed", "review"):
        runs.append(now_iso())
        state["runs"] = runs
        state["fails_count"] = 0
        state.pop("pause_until", None)
        state.get("retry", {}).pop(task["id"], None)
        task_fails.pop(task["id"], None)
        state.get("freelance_failed", {}).pop(task["id"], None)
        if isinstance(state.get("newfile_retry"), dict):
            state["newfile_retry"].pop(task["id"], None)
    elif result == "retry":
        task_fails[task["id"]] = int(task_fails.get(task["id"], 0)) + 1
    elif result == "on_hold":
        task_fails[task["id"]] = int(task_fails.get(task["id"], 0)) + 1
        # 모델이 고칠 곳을 못 찾는 식으로 계속 보류만 쌓이면, 메신저 도배·무료 한도 낭비를 막고 쉰다
        state["fails_count"] = int(state.get("fails_count", 0)) + 1
        if state["fails_count"] >= MAX_FAILS_PER_HOUR:
            until = (datetime.now(KST) + timedelta(minutes=COOLDOWN_MIN)).astimezone(timezone.utc)
            state["pause_until"] = until.isoformat(timespec="seconds").replace("+00:00", "Z")
            state["fails_count"] = 0
            log("WARN", f"보류가 {MAX_FAILS_PER_HOUR}건 이어져 {COOLDOWN_MIN}분 쉽니다 (다음 {state['pause_until']})")
            say(db, f"[{AGENT_NAME}] 고칠 곳을 못 찾는 건이 {MAX_FAILS_PER_HOUR}건 이어져 {COOLDOWN_MIN}분 쉬었다가 "
                    f"다음 순위로 다시 시작하겠습니다. 지시를 조금 더 좁혀 주시면 바로 잡겠습니다.")
    state["last_task"] = {"id": task["id"], "title": (task.get("title") or "")[:80],
                          "result": result, "at": now_iso(),
                          "commit": state.get("last_commit") or {}}
    state["last_check"] = now_iso()
    write_state(state)
    return result


def start_loop(db, interval: int) -> None:
    """messenger_worker 상시 루프에서 부르는 백그라운드 스레드."""
    import threading

    def worker() -> None:
        time.sleep(2)  # 워커 기동 직후 첫 점검
        while True:
            result = "error"
            try:
                result = check_once(db=db)
            except Exception as error:
                log("ERROR", f"점검 실패: {error}")
                log("ERROR", traceback.format_exc(limit=2))
            # 대기열 연속 처리 — 한 건을 처리했으면 쉬지 않고 바로 다음 pending 건으로 넘어간다
            if result in ("review", "on_hold", "retry", "blocked", "dry-run"):
                time.sleep(1)
                continue
            time.sleep(max(3, interval))

    thread = threading.Thread(target=worker, name="rogi_runner", daemon=True)
    thread.start()
    log("INFO", f"로기 자동개발 실행기 스레드 시작 — {interval}s 간격")
    return thread


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="로기 0원 자동개발 실행기")
    parser.add_argument("--once", action="store_true", help="한 번만 점검")
    parser.add_argument("--dry-run", action="store_true", help="모델·검증까지만, 적용/커밋/푸시/DB 변경 없음")
    parser.add_argument("--task", default="", help="지시 id 앞자리 (활성 시각 무시)")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("ROGI_INTERVAL", DEFAULT_INTERVAL)))
    args = parser.parse_args()

    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    db = make_db(token)

    if args.once or args.dry_run:
        result = check_once(db=db, dry_run=args.dry_run, task_hint=args.task)
        log("INFO", f"한 번 점검 완료 — {result}")
        return

    log("INFO", f"자동개발 실행기 시작 — {args.interval}s 간격")
    while True:
        try:
            check_once(db=db, task_hint=args.task)
        except Exception as error:
            log("ERROR", f"점검 실패: {error}")
            log("ERROR", traceback.format_exc(limit=2))
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    main()
