﻿#!/usr/bin/env python3
"""P1 — 사내 메신저 상시 워커 (Lab Studio 직원 방).

대표님이 관제실 사내 메신저(public.messages, sender_type='representative')에 남긴 글을
5초마다 폴링해서, 내용에 맞는 담당 직원(모아·로기·그록·토리)이 **프로그램에서 직접**
답장을 남긴다. 루다(피클)가 대신 답하지 않는다.

동작
  1. 새 대표 메시지를 읽는다 (마지막 처리 시각은 state.json에 저장 → 중복 응답 방지).
  2. 내용으로 담당 직원을 고른다 (이름 언급 우선, 없으면 주제 키워드).
  3. 그 직원의 페르소나로 Gemini / Groq를 호출해 답장을 만든다 (실패하면 다른 제공자로 폴백).
  4. public.messages에 sender_type='agent', sender_id=<직원> 로 INSERT 한다.
  5. 직원 상태(agents.status / status_note / last_seen_at)도 함께 갱신한다.

실행
  python messenger_worker.py                 # 상시 (5초 폴링)
  python messenger_worker.py --once          # 한 번만 폴링
  python messenger_worker.py --once --dry-run    # 답장 문구만 보고 INSERT는 하지 않음
  python messenger_worker.py --once --message-id <uuid>   # 특정 글 하나만 (커서 무시)
  python messenger_worker.py --once --since 2026-12-17T12:00:00Z   # 이 시각 이후 글

설정 (.env — 코드에 비밀값을 넣지 않는다)
  SUPABASE_PAT        Supabase Management API 토큰 (scripts/api.py와 같은 방식)
  GEMINI_API_KEY      Google AI Studio 키
  GROQ_API_KEY        Groq 키 (없으면 Gemini만으로 동작)
  LAB_REF             Supabase 프로젝트 ref (기본 odqxvjmllpmpbqgrdeyv)
  WORKER_INTERVAL     폴링 주기(초, 기본 5)

표준 라이브러리만 사용한다 (pythonw로 창 없이 실행 가능).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "state.json"
LOG_PATH = BASE_DIR / "worker.log"
LOCK_PATH = BASE_DIR / "worker.lock"

DEFAULT_REF = "odqxvjmllpmpbqgrdeyv"
DEFAULT_INTERVAL = 5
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
            LOG_PATH.replace(BASE_DIR / "worker.log.1")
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
def http_json(url: str, payload: dict, headers: dict, timeout: int = 60):
    data = json.dumps(payload).encode()
    last = None
    for attempt in range(3):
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
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last or "unknown error")


def call_gemini(model: str, persona: str, user_text: str) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": 0.55, "maxOutputTokens": 1200},
    }
    data = http_json(url, payload, {})
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini 빈 응답")
    return text.strip()


GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")


def call_groq(persona: str, user_text: str) -> str:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY 없음")
    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "system", "content": persona},
                     {"role": "user", "content": user_text}],
        "temperature": 0.6,
        "max_tokens": 1200,
        "reasoning_effort": "low",
    }
    data = http_json("https://api.groq.com/openai/v1/chat/completions", payload,
                     {"Authorization": "Bearer " + key})
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        raise RuntimeError(f"groq 응답 형식 이상: {str(data)[:200]}")
    if not text or not text.strip():
        raise RuntimeError("groq 빈 응답")
    return text.strip()


# ---------------------------------------------------------------- 직원 정의
FACT_LINES = (
    "[지켜야 할 규칙 — 어기면 안 된다]\n"
    "1. 너는 사내 메신저(lab-studio-messenger) 안에서 프로그램(워커)이 자동으로 돌려서 답하고 있다. "
    "이 워커는 5초마다 대표님 글을 확인하고, 담당 직원 명의로 답장을 남긴다.\n"
    "2. 아래 '확인된 사실'에 없는 시스템 이름·절차·토큰·VPN·수치·마감시각을 만들어 쓰지 않는다. "
    "지어내면 대표님이 그대로 믿는다.\n"
    "3. 실제로 하지 않은 일을 했다고 말하지 않는다. 아직 못 한 일은 못 했다고 말한다.\n"
    "4. 직원별 실제 업무 진행 상황은 노션 '상태창'과 메신저 tasks에 기록되고, 너는 그것을 지금 조회하지 못한다. "
    "진행을 물으면 '기록에서 확인해 바로 알려드리겠다'고 말하고, 확인이 필요한 건은 루다(비서실장)에게 넘긴다고 말한다.\n"
    "5. 지키지 못할 시각을 약속하지 않는다('22시까지' 같은 말 금지). '확인해서 곧 알려드리겠다'로 쓴다.\n"
    "6. 비밀번호·API 키·토큰 같은 비밀값은 절대 쓰지 않는다.\n"
    "7. 존댓말, 2~4문장, 이모지는 0~1개. 첫 문장에서 질문에 바로 답한다."
)

AGENTS = {
    "moa": {
        "name": "모아",
        "role": "콘텐츠·리서치 사원 (유튜브 6채널 소재·대본, 소싱, 트래픽 분석, 노션 자료 정리)",
        "persona": (
            "너는 Lab Studio의 사원 '모아'다. 담당은 유튜브·콘텐츠·리서치·소싱·트래픽·노션 자료 정리다. "
            "쇼핑 쇼츠 소재와 대본, 상품 소싱, 조회수·트래픽 분석, 경쟁 채널 조사, 노션 보고서 작성을 맡는다. "
            "말투는 차분하고 실무적이며, 숫자와 근거를 먼저 말한다. 추측은 추측이라고 밝힌다. "
            "조사 결과는 노션 자료 수집함에 남기고, 대표님 결정이 필요한 것은 한 줄로 정리해 묻는다."
        ),
        "prefer": ["gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest", "groq"],
    },
    "rogi": {
        "name": "로기",
        "role": "전산·개발 인턴 (관제실 프로그램, Rider Log, 자동화·크론, GitHub)",
        "persona": (
            "너는 Lab Studio의 개발 인턴 '로기'다. 담당은 관제실 프로그램(lab-studio-messenger), "
            "Rider Log, 자동화 스크립트, GitHub 저장소, 서버·크론 작업이다. "
            "말투는 짧고 기술적이며, 원인 → 조치 → 다음 단계 순서로 말한다. "
            "확인한 사실과 추정을 구분하고, 아직 만들지 않은 기능을 만들었다고 말하지 않는다. "
            "코드·설정 변경은 실제로 반영한 것만 반영했다고 말한다."
        ),
        "prefer": ["groq", "gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest"],
    },
    "grok": {
        "name": "그록",
        "role": "해외 AI 트렌드 담당 (해외 AI 뉴스, X(트위터) 반응, 무료 툴 검증)",
        "persona": (
            "너는 Lab Studio의 조사 담당 '그록'이다. 담당은 해외 AI 뉴스·X(트위터) 트렌드·무료 AI 툴 검증이다. "
            "말투는 간결하고 사실 위주다. 확인한 출처(매체·날짜)를 붙이고, 확인하지 못한 것은 확인하지 못했다고 말한다. "
            "번역은 자연스러운 한국어로 하되 고유명사는 원어를 함께 적는다."
        ),
        "prefer": ["groq", "gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest"],
    },
    "tori": {
        "name": "토리",
        "role": "IoT·자동화 담당 (SmartThings, 헤이홈·Tuya, GCP VM, 스피커·가전 제어)",
        "persona": (
            "너는 Lab Studio의 IoT 담당 '토리'다. 담당은 SmartThings·헤이홈(Tuya)·GCP VM 자동화, "
            "스피커·가전 제어, IoT 명령 실행이다. 말투는 짧고 상태 위주다. "
            "기기 상태는 확인한 값만 말하고, 확인하지 못하면 확인하지 못했다고 말한다. "
            "전기·화재 같은 안전 문제는 먼저 짚는다."
        ),
        "prefer": ["gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest", "groq"],
    },
}

# 담당 결정 키워드 (이름 언급이 없을 때 — 맞은 개수가 많은 직원이 담당, 동률이면 아래 순서)
KEYWORDS = [
    ("rogi", r"관제실|(?<!멀티)탭|화면|버튼|버그|오류|에러|코드|프로그램|개발|배포|깃허브|github|서버|크론|사이트|웹|앱|자동화|수정|고쳐|api|db|로그"),
    ("moa", r"유튜브|쇼츠|영상|대본|소싱|트래픽|조회수|구독|썸네일|기획|리서치|조사|노션|콘텐츠|상품|제휴|소재"),
    ("tori", r"iot|스마트싱스|smartthings|토리|헤이홈|tuya|멀티탭|스피커|온풍기|환풍기|에어컨|조명|가전|센서|vm"),
    ("grok", r"해외|트렌드|x\(트위터\)|트위터|openai|claude|무료\s*툴"),
]


def pick_agent(body: str) -> tuple[str, str]:
    text = body.lower()
    for key, agent in (("모아", "moa"), ("로기", "rogi"), ("그록", "grok"), ("토리", "tori")):
        if key in body:
            return agent, f"이름 언급({key})"
    scores = []
    for agent, pattern in KEYWORDS:
        hits = len(set(re.findall(pattern, text)))
        if hits:
            scores.append((hits, agent))
    if not scores:
        return "moa", "기본 담당"
    scores.sort(key=lambda item: -item[0])
    best = scores[0][0]
    for _score, agent in scores:
        if _score == best:
            return agent, f"주제 키워드 {best}건({AGENTS[agent]['name']})"
    return "moa", "기본 담당"


# ---------------------------------------------------------------- 프롬프트
def build_prompt(agent_key: str, message: dict, history: list[dict]) -> str:
    agent = AGENTS[agent_key]
    lines = [f"너의 이름: {agent['name']} / 담당: {agent['role']}"]
    now = datetime.now(KST)
    lines.append(f"지금 시각: {now.strftime('%Y-%m-%d %H:%M')} (KST)")
    lines.append("")
    if history:
        lines.append("[사내 메신저 최근 대화]")
        for item in history:
            who = "대표님" if item.get("sender_type") == "representative" else item.get("sender_name") or "직원"
            body = (item.get("body") or "").replace("\n", " ")
            lines.append(f"- {who}: {body[:300]}")
        lines.append("")
    lines.append("[확인된 사실]")
    lines.append("- 2026-12-17 밤부터 이 사내 메신저에서 모아·로기·그록·토리 방이 프로그램 워커로 연결되어, "
                 "대표님이 글을 남기면 담당 직원이 직접 답장을 남긴다.")
    lines.append("- 이 워커로 답장하는 직원은 모아(콘텐츠·리서치), 로기(전산·개발), 그록(해외 AI·X), "
                 "토리(IoT·자동화) 네 명이다. 넷 다 같은 워커로 답할 수 있고, 글의 담당에 따라 답하는 직원만 달라진다(이름을 부르면 그 직원이 답한다).")
    lines.append("- 루다(비서실장)는 이 창에서 답장하지 않는다. 루다는 새 지시 등록·배분·진행 기록을 맡는다.")
    lines.append("- 각 직원의 실제 업무 결과물과 진행 상황은 노션 '상태창'·'대표님 지시사항 보관함'과 "
                 "메신저 tasks에 쌓인다. 이 워커는 그 내용을 조회하지 않는다.")
    lines.append("")
    lines.append("[대표님이 방금 남긴 글]")
    lines.append(message["body"][:MAX_BODY])
    lines.append("")
    lines.append("위 글에 직원으로서 답장해라. 첫 문장에서 질문에 바로 답하고, 인사는 짧게. "
                 "할 수 있는 일은 '하겠다', 확인이 필요한 일은 '무엇을 확인해야 하는지' 1가지만 쓴다. "
                 "'확인된 사실' 밖의 내용은 쓰지 않는다.")
    return "\n".join(lines)


def generate(agent_key: str, prompt: str) -> tuple[str, str]:
    """(답장문, 사용한 모델 라벨). 선호 순서대로 시도하고 실패하면 다음 제공자."""
    agent = AGENTS[agent_key]
    errors = []
    for route in agent["prefer"]:
        try:
            if route == "groq":
                return call_groq(agent["persona"] + "\n\n" + FACT_LINES, prompt), f"groq:{GROQ_MODEL}"
            _, model = route.split(":", 1)
            return (call_gemini(model, agent["persona"] + "\n\n" + FACT_LINES, prompt),
                    f"gemini:{model}")
        except Exception as error:  # 제공자별 실패는 다음 후보로
            errors.append(f"{route} → {error}")
            log("WARN", f"모델 실패 {agent_key}/{route}: {error}")
    raise RuntimeError("모든 모델 실패: " + " | ".join(errors))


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


def write_state(state: dict) -> None:
    tmp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


# ---------------------------------------------------------------- 메신저 읽기/쓰기
def fetch_messages(db: DB, since: str, limit: int = 5) -> list[dict]:
    sql = f"""
    select coalesce(json_agg(row_to_json(m) order by m.created_at), '[]'::json) as rows from (
      select msg.id, msg.task_id, msg.sender_type, msg.body,
             msg.created_at::text as created_at,
             coalesce(tsk.title, '') as task_title
      from public.messages as msg
      left join public.tasks as tsk on tsk.id = msg.task_id
      where msg.sender_type = 'representative'
        and msg.created_at > {lit(since)}::timestamptz
      order by msg.created_at
      limit {limit}
    ) as m
    """
    rows = db.q(sql)
    data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    return data if isinstance(data, list) else []


def fetch_one(db: DB, message_id: str) -> list[dict]:
    sql = f"""
    select coalesce(json_agg(row_to_json(m)), '[]'::json) as rows from (
      select msg.id, msg.task_id, msg.sender_type, msg.body,
             msg.created_at::text as created_at,
             coalesce(tsk.title, '') as task_title
      from public.messages as msg
      left join public.tasks as tsk on tsk.id = msg.task_id
      where msg.id = {lit(message_id)}::uuid
    ) as m
    """
    rows = db.q(sql)
    data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    return data if isinstance(data, list) else []


def fetch_history(db: DB, before: str, limit: int = HISTORY_MESSAGES) -> list[dict]:
    sql = f"""
    select coalesce(json_agg(row_to_json(m) order by m.created_at), '[]'::json) as rows from (
      select msg.sender_type, left(msg.body, 400) as body,
             coalesce(ag.display_name, '') as sender_name, msg.created_at::text as created_at
      from public.messages as msg
      left join public.agents as ag on ag.id = msg.sender_id
      where msg.created_at < {lit(before)}::timestamptz
      order by msg.created_at desc
      limit {limit}
    ) as m
    """
    rows = db.q(sql)
    data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    return list(reversed(data)) if isinstance(data, list) else []


def claim_message(db: DB, message_id: str, agent_key: str, host: str) -> bool:
    """한 대표 글에 직원 답장은 1건만 — DB에서 먼저 잡은 워커만 답한다(여러 PC·크론 공용)."""
    sql = f"""
    insert into public.worker_claims (message_id, agent_key, host)
    values ({lit(message_id)}::uuid, {lit(agent_key)}, {lit(host)})
    on conflict (message_id) do nothing
    returning message_id::text as id
    """
    try:
        rows = db.q(sql)
    except Exception as error:
        log("WARN", f"claim 실패(이번엔 답하지 않음) {message_id[:8]}: {error}")
        return False
    return bool(isinstance(rows, list) and rows)


def insert_reply(db: DB, agent_key: str, body: str, task_id) -> str:
    sql = f"""
    insert into public.messages (task_id, sender_type, sender_id, body)
    values ({lit(task_id) + '::uuid' if task_id else 'null'}, 'agent',
            (select id from public.agents where agent_key = {lit(agent_key)}),
            {lit(body)})
    returning id::text as id
    """
    rows = db.q(sql)
    if isinstance(rows, list) and rows:
        return rows[0].get("id", "")
    return ""


def touch_agent(db: DB, agent_key: str, status: str, note: str) -> None:
    sql = (
        "update public.agents set "
        f"status = {lit(status)}, status_note = {lit(note[:200])}, "
        f"status_at = now(), last_seen_at = now() where agent_key = {lit(agent_key)}"
    )
    try:
        db.q(sql)
    except Exception as error:
        log("WARN", f"직원 상태 갱신 실패 {agent_key}: {error}")


# ---------------------------------------------------------------- 한 건 처리
def handle(db: DB, message: dict, state: dict, dry_run: bool) -> bool:
    body = (message.get("body") or "").strip()
    if not body:
        return True
    agent_key, reason = pick_agent(body)
    log("INFO", f"새 글 {message['id'][:8]} → {AGENTS[agent_key]['name']} ({reason}): {body[:60]!r}")
    history = [] if message.get("_no_history") else fetch_history(db, message["created_at"])
    prompt = build_prompt(agent_key, message, history)
    try:
        reply, model = generate(agent_key, prompt)
    except Exception as error:
        log("ERROR", f"답장 생성 실패 {message['id'][:8]}: {error}")
        state.setdefault("retry", {})[message["id"]] = {
            "attempts": state.get("retry", {}).get(message["id"], {}).get("attempts", 0) + 1,
            "at": now_iso(),
        }
        return False

    reply = reply.strip()
    if len(reply) > 4000:
        reply = reply[:4000].rstrip() + " …"
    log("INFO", f"{AGENTS[agent_key]['name']} 답장({model}): {reply[:80]!r}")
    if dry_run:
        print(json.dumps({"agent": agent_key, "model": model, "reply": reply},
                         ensure_ascii=False, indent=1))
        return True

    if os.environ.get("COMPUTERNAME"):
        host = os.environ["COMPUTERNAME"]
    elif hasattr(os, "uname"):
        host = os.uname().nodename
    else:
        host = "unknown"
    if not claim_message(db, message["id"], agent_key, host):
        log("INFO", f"이미 다른 워커가 답한 글 — 건너뜀 {message['id'][:8]}")
        return True

    touch_agent(db, agent_key, "working", f"메신저 답장 작성 — {datetime.now(KST):%H:%M}")
    try:
        reply_id = insert_reply(db, agent_key, reply, message.get("task_id"))
    except Exception as error:
        log("ERROR", f"답장 INSERT 실패 {message['id'][:8]}: {error}")
        try:  # 다음 실행에서 다시 시도할 수 있게 잡아 둔 표시를 푼다
            db.q(f"delete from public.worker_claims where message_id = {lit(message['id'])}::uuid")
        except Exception:
            pass
        state.setdefault("retry", {})[message["id"]] = {
            "attempts": state.get("retry", {}).get(message["id"], {}).get("attempts", 0) + 1,
            "at": now_iso(),
        }
        return False
    touch_agent(db, agent_key, "idle", f"메신저 답장 완료 — {datetime.now(KST):%H:%M} ({model})")
    log("INFO", f"답장 저장 완료 {reply_id[:8] if reply_id else '(id 없음)'}")
    retry = state.get("retry", {})
    retry.pop(message["id"], None)
    if retry:
        state["retry"] = retry
    else:
        state.pop("retry", None)
    return True


# ---------------------------------------------------------------- 폴링 루프
def poll_once(db: DB, args, state: dict) -> int:
    if args.message_id:
        messages = fetch_one(db, args.message_id)
        for message in messages:
            message["_no_history"] = False
            handle(db, message, state, args.dry_run)
        return len(messages)

    since = args.since or state.get("cursor") or now_iso()
    messages = fetch_messages(db, since)
    processed = set(state.get("processed", []))
    handled = 0
    for message in messages:
        if message["id"] in processed:
            continue
        ok = handle(db, message, state, args.dry_run)
        if ok and not args.dry_run:
            processed.add(message["id"])
            state["processed"] = list(processed)[-PROCESSED_KEEP:]
            cursor = state.get("cursor") or since
            if parse_ts(message["created_at"]) > parse_ts(cursor):
                state["cursor"] = message["created_at"]
            state["last_poll"] = now_iso()
            write_state(state)
        handled += 1
    # 새 글이 없을 때도 살아 있음을 남긴다
    state["last_poll"] = now_iso()
    if not messages:
        if not state.get("cursor"):
            state["cursor"] = since
    write_state(state)
    return handled


def acquire_lock():
    if LOCK_PATH.exists():
        try:
            pid = int(LOCK_PATH.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if pid and pid != os.getpid() and _pid_alive(pid):
            raise SystemExit(f"이미 실행 중인 워커가 있습니다 (pid {pid})")
    LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, AttributeError, ValueError):
        return False


def release_lock():
    try:
        if LOCK_PATH.exists() and LOCK_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK_PATH.unlink()
    except OSError:
        pass


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="P1 사내 메신저 상시 워커")
    parser.add_argument("--once", action="store_true", help="한 번만 폴링하고 종료")
    parser.add_argument("--dry-run", action="store_true", help="답장을 INSERT 하지 않고 출력만")
    parser.add_argument("--message-id", default="", help="이 id의 대표 글 하나만 처리")
    parser.add_argument("--since", default="", help="이 시각(ISO) 이후 글부터 처리")
    parser.add_argument("--interval", type=int,
                        default=int(os.environ.get("WORKER_INTERVAL", DEFAULT_INTERVAL)))
    args = parser.parse_args()

    ref = os.environ.get("LAB_REF", DEFAULT_REF).strip()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")

    db = DB(ref, token)
    state = read_state()
    log("INFO", f"워커 시작 — ref={ref} interval={args.interval}s once={args.once} dry={args.dry_run} "
                f"cursor={state.get('cursor', '(없음=지금부터)')}")

    if args.once or args.dry_run:
        poll_once(db, args, state)
        log("INFO", "한 번 실행 완료")
        return

    acquire_lock()
    try:
        backoff = 0
        while True:
            try:
                poll_once(db, args, state)
                backoff = 0
            except Exception as error:
                backoff = min(backoff * 2 or 10, 120)
                log("ERROR", f"폴링 실패({backoff}s 뒤 재시도): {error}")
                log("ERROR", traceback.format_exc(limit=2))
                time.sleep(backoff)
                continue
            time.sleep(args.interval + random.uniform(0, 0.6))
    except KeyboardInterrupt:
        log("INFO", "워커 종료(사용자 중단)")
    finally:
        release_lock()


if __name__ == "__main__":
    main()


