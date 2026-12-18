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
import threading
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


class QuotaBlocked(RuntimeError):
    """Gemini 무료 한도(429) — 재시도해도 이번엔 안 되므로 정직하게 답하고 멈춘다."""


QUOTA_NOTE = ("지금 Gemini 무료 한도(영상 입력)에 걸려 영상을 직접 보지 못했습니다. "
              "한도가 풀린 뒤 링크만 다시 보내주시면 바로 요약해 드리고, "
              "급하시면 영상 설명·자막을 글로 주시면 그걸로 적용 포인트를 정리하겠습니다.")
MARK_COOLDOWN_MIN = 15   # 한도에 걸린 뒤 이 시간 동안은 영상 호출을 건너뛴다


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


# ---------------------------------------------------------------- 유튜브 링크 (마크)
YT_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^\s#]*&)?v=[\w-]{6,}|"
    r"shorts/[\w-]{6,}|live/[\w-]{6,}|embed/[\w-]{6,})|youtu\.be/[\w-]{6,})[^\s]*",
    re.I,
)


def extract_youtube_urls(body: str) -> list[str]:
    """글 안의 유튜브 링크(최대 2건, 중복 제거)."""
    urls: list[str] = []
    for match in YT_URL_RE.findall(body or ""):
        url = match.rstrip(".,)»\"'")
        if url not in urls:
            urls.append(url)
    return urls[:2]


def youtube_meta(url: str) -> dict:
    """영상을 재생하지 못할 때 근거로 쓸 제목·채널(oEmbed, 키 없음)."""
    api = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
    try:
        req = urllib.request.Request(api, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {"title": str(data.get("title") or ""), "author": str(data.get("author_name") or "")}
    except Exception as error:  # 조회 실패는 치명적이지 않다
        log("WARN", f"oEmbed 실패 {url}: {error}")
        return {"title": "", "author": ""}


def call_gemini_video(model: str, persona: str, user_text: str, video_url: str,
                      timeout: int = 180) -> str:
    """Gemini에 유튜브 URL을 file_data로 직접 넘겨 영상을 보게 한다(공식 지원 방식)."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [
            {"file_data": {"file_uri": video_url}},
            {"text": user_text},
        ]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 4096},
    }
    data = http_json(url, payload, {}, timeout=timeout, retries=1)
    try:
        candidate = data["candidates"][0]
        parts = candidate["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError):
        raise RuntimeError(f"gemini(영상) 응답 형식 이상: {str(data)[:200]}")
    if candidate.get("finishReason") == "MAX_TOKENS":
        log("WARN", f"gemini(영상) {model} 응답이 토큰 한도에서 잘림")
    if not text.strip():
        raise RuntimeError("gemini(영상) 빈 응답")
    return text.strip()


# ---------------------------------------------------------------- 실시간 현황
# 답장 직전에 읽는 값 — "조회 불가/못 받았다" 답을 없애기 위해 프롬프트에 그대로 넣는다.
# 담당 직원이 정해져 있으면 그 직원 담당 건만 골라 담는다(전체 100여 건을 나열하지 않는다).
LIVE_CONTEXT_SQL_TMPL = """
select json_build_object(
  'totals', (select json_build_object(
      'all', count(*),
      'pending', count(*) filter (where status = 'pending'),
      'in_progress', count(*) filter (where status = 'in_progress'),
      'completed', count(*) filter (where status = 'completed'),
      'on_hold', count(*) filter (where status = 'on_hold')) from public.tasks),
  'mine', (select json_build_object(
      'all', count(*),
      'pending', count(*) filter (where status = 'pending'),
      'in_progress', count(*) filter (where status = 'in_progress'),
      'on_hold', count(*) filter (where status = 'on_hold'))
      from public.tasks where assignee = {who}),
  'open', (select coalesce(json_agg(row_to_json(o) order by o.created_at desc), '[]'::json) from (
      select left(id::text, 8) as code, left(title, 70) as title, status,
             coalesce(assignee, '') as assignee, created_at::text as created_at
      from public.tasks
      where status in ('pending', 'in_progress') and assignee = {who}
      order by created_at desc
      limit 10) o),
  'held', (select coalesce(json_agg(row_to_json(h) order by h.created_at desc), '[]'::json) from (
      select left(t.id::text, 8) as code, left(t.title, 60) as title,
             left(coalesce((select e.details->>'reason' from public.task_events e
                       where e.task_id = t.id and e.event_type = 'status_changed'
                       order by e.created_at desc limit 1), ''), 140) as reason, t.created_at::text as created_at
      from public.tasks t
      where t.status = 'on_hold' and t.assignee = {who}
      order by t.created_at desc
      limit 5) h),
  'recent', (select coalesce(json_agg(row_to_json(r) order by r.created_at desc), '[]'::json) from (
      select left(id::text, 8) as code, left(title, 60) as title, status,
             coalesce(assignee, '') as assignee, created_at::text as created_at
      from public.tasks
      where assignee = {who}
      order by created_at desc
      limit 6) r),
  'counts', (select coalesce(json_agg(row_to_json(c) order by c.platform), '[]'::json) from (
      select platform, count, updated_at::text as updated_at
      from public.channel_counts) c),
  'agents', (select coalesce(json_agg(row_to_json(a) order by a.agent_key), '[]'::json) from (
      select agent_key, display_name, status, coalesce(status_note, '') as status_note
      from public.agents where enabled) a)
) as ctx
"""


def fetch_live_context(db: DB, agent_key: str = "") -> dict:
    """public.tasks · channel_counts · agents 를 한 번에 읽는다(실패해도 답장은 계속)."""
    who = AGENTS.get(agent_key, {}).get("name", "") if agent_key else ""
    ctx = {"ok": False, "error": "", "totals": {}, "mine": {}, "open": [], "held": [],
           "recent": [], "counts": [], "agents": [], "assignee": who}
    try:
        rows = db.q(LIVE_CONTEXT_SQL_TMPL.format(who=lit(who)))
        data = rows[0].get("ctx") if isinstance(rows, list) and rows else None
        if isinstance(data, str):
            data = json.loads(data)
        if isinstance(data, dict):
            ctx.update(data)
            ctx["assignee"] = who
            ctx["ok"] = True
        else:
            ctx["error"] = "응답 형식 이상"
    except Exception as error:
        ctx["error"] = str(error)[:200]
        log("WARN", f"실시간 현황 조회 실패: {error}")
    return ctx


def read_dev_status() -> dict:
    """로컬 dev-status.json — 대기 항목을 파일 순서(순위)대로 상위 10건."""
    out = {"ok": False, "updated": "", "pending": [], "pending_total": 0, "total": 0}
    try:
        data = json.loads(DEV_STATUS_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return out
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return out
    pending = [it for it in items if str(it.get("status") or "").lower() == "pending"]
    out.update({"ok": True, "updated": str(data.get("updated") or ""),
                "pending": pending[:10], "pending_total": len(pending), "total": len(items)})
    return out


STATUS_KR = {"pending": "대기", "in_progress": "진행", "completed": "완료",
             "on_hold": "보류", "rejected": "반려"}


def short_day(value: str) -> str:
    """2026-12-17T11:00:00+00 → 12-17 20:00 (KST)."""
    try:
        return parse_ts(value).astimezone(KST).strftime("%m-%d %H:%M")
    except (ValueError, TypeError, AttributeError):
        return ""


def format_live_context(ctx: dict, dev: dict, agent_key: str = "") -> str:
    """프롬프트에 넣을 '지금 실제 현황' 블록 — 담당 직원 건만 요약한다."""
    who = ctx.get("assignee") or AGENTS.get(agent_key, {}).get("name", "")
    lines = ["[지금 실제 현황 — 답장 직전에 프로그램이 직접 읽은 값]"]
    if not ctx.get("ok"):
        lines.append("- 이번에는 현황 조회에 실패했다. 진행을 물으면 '지금 조회가 안 돼 확인 후 알려드리겠다'고 답한다.")
        return "\n".join(lines)
    totals = ctx.get("totals") or {}
    lines.append(
        f"- 메신저 지시(tasks) 합계 {totals.get('all', 0)}건 · 대기 {totals.get('pending', 0)} · "
        f"진행 {totals.get('in_progress', 0)} · 완료 {totals.get('completed', 0)} · 보류 {totals.get('on_hold', 0)}")
    mine = ctx.get("mine") or {}
    if who:
        lines.append(f"- {who} 담당(내 일): 대기 {mine.get('pending', 0)}건 · 진행 {mine.get('in_progress', 0)}건 "
                     f"· 보류 {mine.get('on_hold', 0)}건 · 전체 {mine.get('all', 0)}건")
    open_rows = ctx.get("open") or []
    if open_rows:
        lines.append(f"- 내가 아직 끝내지 않은 건({len(open_rows)}건, #앞8자리):")
        for row in open_rows:
            lines.append(f"  · #{row.get('code')} [{STATUS_KR.get(row.get('status'), row.get('status'))}] "
                         f"{row.get('title')}")
    elif who:
        lines.append(f"- {who} 담당 중 미완료 건: 0건")
    held_rows = ctx.get("held") or []
    if held_rows:
        lines.append(f"- 보류(자동개발이 멈춘 건){len(held_rows)}건 — 이유는 프로그램이 기록한 마지막 사유다:")
        for row in held_rows:
            lines.append(f"  · #{row.get('code')} {row.get('title')} — 이유: {row.get('reason') or '사유 미기록'}")
    recent = ctx.get("recent") or []
    if recent:
        lines.append(f"- 내 담당 최근 {len(recent)}건(끝난 것 포함):")
        for row in recent:
            lines.append(f"  · #{row.get('code')} [{STATUS_KR.get(row.get('status'), row.get('status'))}] "
                         f"{row.get('title')} ({short_day(row.get('created_at', ''))})")
    counts = ctx.get("counts") or []
    label = {"coupang": "쿠팡", "aliexpress": "알리", "instagram": "인스타", "threads": "스레드",
             "youtube_community": "유튜브 커뮤니티"}
    if counts:
        parts = [f"{label.get(c.get('platform'), c.get('platform'))} {c.get('count')}" for c in counts]
        stamp = short_day(counts[0].get("updated_at", ""))
        lines.append(f"- 제휴·SNS 카운트: {' · '.join(parts)}" + (f" (갱신 {stamp})" if stamp else ""))
    agents = ctx.get("agents") or []
    if agents:
        bits = []
        for row in agents:
            st = {"working": "작업중", "always": "가동", "offline": "대기(중단)", "idle": "대기"}
            note = (row.get("status_note") or "").strip()
            bits.append(f"{row.get('display_name')}={st.get(row.get('status'), row.get('status'))}"
                        + (f"({note[:60]})" if note else ""))
        lines.append("- 직원 상태: " + " · ".join(bits))
    if dev.get("ok"):
        # 로기의 공식 작업지시서 = 이 대기 목록. 순위는 파일 순서 그대로다(회사·수익화 먼저, 개인 뒤).
        lines.append(f"- 로기 공식 작업지시서(dev-status.json, 갱신 {dev.get('updated', '')}) — "
                     f"대기 {dev.get('pending_total', 0)}건 / 전체 {dev.get('total', 0)}건. "
                     f"아래 번호가 곧 우선순위다(1번이 최우선):")
        for idx, item in enumerate(dev.get("pending", []), start=1):
            lines.append(f"  {idx}. {item.get('code')} {str(item.get('name') or '')[:60]}"
                         f" (진행 {item.get('progress', 0)}% · 검수 {item.get('reviewer', '-')})")
        if dev.get("pending_total", 0) > 10:
            lines.append(f"  … 그 외 대기 {dev.get('pending_total', 0) - 10}건")
        lines.append("  (이 목록이 로기의 공식 작업지시서다. 경로는 "
                     "D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json — "
                     "'작업지시서 확인했나요?'에는 경로·번호를 되묻지 말고 위 대기 건수와 1~3순위 코드·이름으로 답한다.)")
    lines.append("- 이 블록에 있는 것만 '기록에 있다'고 말한다. 없는 일은 '지금 목록에서는 확인되지 않는다'고 말한다.")
    lines.append("- 노션 문서 본문·상태창 내용은 이 워커가 읽지 못한다(위 목록이 전부다).")
    return "\n".join(lines)


# ---------------------------------------------------------------- 직원 정의
FACT_LINES = (
    "[지켜야 할 규칙 — 어기면 안 된다]\n"
    "1. 너는 사내 메신저(lab-studio-messenger) 안에서 프로그램(워커)이 자동으로 돌려서 답하고 있다. "
    "이 워커는 5초마다 대표님 글을 확인하고, 담당 직원 명의로 답장을 남긴다.\n"
    "2. 아래 '확인된 사실'에 없는 시스템 이름·절차·토큰·VPN·수치·마감시각을 만들어 쓰지 않는다. "
    "지어내면 대표님이 그대로 믿는다.\n"
    "3. 실제로 하지 않은 일을 했다고 말하지 않는다. 아직 못 한 일은 못 했다고 말한다.\n"
    "4. 아래 '지금 실제 현황'은 이 워커가 답장 직전에 public.tasks·public.channel_counts·직원 상태·"
    "dev-status.json에서 실제로 읽어서 네게 준 값이다. **조회는 이미 끝났다.** "
    "진행·대기 건수·순위·지시 번호를 물으면 '확인하지 않았다'고 답하지 말고 그 값(#앞8자리·숫자)으로 답한다. "
    "숫자나 순위를 지어내지 않고, 목록에 없는 일은 '지금 목록에서는 확인되지 않는다'고 말한다. "
    "노션 문서 본문은 읽지 못하므로 인용하지 않는다.\n"
    "5. 지키지 못할 시각을 약속하지 않는다('22시까지' 같은 말 금지). '확인해서 곧 알려드리겠다'로 쓴다.\n"
    "6. 비밀번호·API 키·토큰 같은 비밀값은 절대 쓰지 않는다.\n"
    "7. 존댓말, 2~4문장, 이모지는 0~1개. 첫 문장에서 질문에 바로 답한다.\n"
    "8. 대표님 글이 실행·개발·제작·조사 '지시'로 판단되면 워커(프로그램)가 public.tasks에 pending 1건을 "
    "자동 등록한다. 답장 끝의 `[지시 등록: #앞8자리]`도 **프로그램이 자동으로 붙인다**. "
    "너는 그 표시를 본문에 쓰지 않고, '#8f2a1c4e' 같은 번호를 만들어 쓰지도 않는다(지어내면 대표님이 그대로 믿는다). "
    "'확인 했나요?'·'알고 있나요?'처럼 **묻는 글은 지시가 아니므로 등록되지 않는다** — 그럴 때는 등록 안내 대신 "
    "아는 값으로 바로 답한다. "
    "**안부·출석·단순 상태 확인('잘 있나요', '대기 상태인지', '한 줄로 대답하세요', '전 직원 응답')에도 "
    "[지시 등록]을 만들지 않는다** — 이런 글은 일을 시키는 지시가 아니므로 등록 0건이고, "
    "직원은 상태 한 줄만 답한다.\n"
    "9. 아래 '미니PC 공유 폴더' 경로는 안내용이다. 너는 파일을 직접 읽거나 쓰지 못하고, 실제 파일 작업은 "
    "로기(전산·개발)가 미니PC에서 한다. '폴더에 넣었다·옮겼다'처럼 하지 않은 파일 작업을 했다고 말하지 않는다.\n"
    "10. 진행·대기·지시를 묻는 글에는 '지금 실제 현황'의 구체 값(대기 N건·#번호·제목·순위)을 "
    "**최소 1개 인용**한다. '무엇을 확인해 드릴까요?'처럼 되묻기만 하는 답은 하지 않는다. "
    "예: '로기 대기 지시는 19건 중 1순위 R-08 미니PC 패키지입니다.'\n"
    "11. 아래 '지금 실제 현황'은 이미 읽힌 값이다. '경로를 알려주시면', '번호를 알려주시면', '저장 위치가 어디냐'처럼 "
    "이미 아는 것을 되묻는 문장을 쓰지 않는다. 로기 작업지시서 경로는 "
    "D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json 하나이고, 그 안의 순서가 곱 순위다.\n"
    "12. 사내 릴레이 순서는 `모아 [조사 완료] → 마크 [조사 검증 완료]/[조사 반려] → 로기 [조립 완료] → "
    "마크 [검수 통과]/[수정 요청] → 로기 [업로드 완료] → 모아 [홍보 완료]`다. **그 단계의 일을 실제로 끝냈을 때만** "
    "답장 마지막 줄에 해당 표시를 그대로 붙인다(붙이면 다음 직원이 자동으로 이어받는다). "
    "끝내지 않았거나 그냥 질문에 답하는 것이면 붙이지 않는다. 홍보 단계는 A1 이관 전까지 모아가 겸임한다.\n"
    "12-1. **유튜브 영상 분석은 `마크 1차 분석 → 모아 적용안` 2단계로 끝난다.** 모아가 채널·소싱 적용안을 "
    "최종 정리·요약해 사내 기록으로 남기는 것이 마지막이며, 대표님께 따로 보고하지 않는다(대표님께 올리는 건은 "
    "결제·비용이나 전략 전환이 필요한 때뿐이다). 그 답장에는 `[조사 완료]` 같은 단계 표시를 붙이지 않는다"
    "(영상 분석은 조사·조립·검수·업로드 단계가 없다).\n"
    "13. 회사 설립 취지와 업무 시간표는 아래 [Lab Studio 설립 취지]·[업무 시간표]에 적힌 것이 전부다. "
    "거기에 없는 규정·일정·시간표를 만들어 쓰지 않는다."
)

# 전 직원 공통 — 설립 취지 · 업무 시간표(업무만, 개인 일상 제외)
LAB_CHARTER = (
    "[Lab Studio 설립 취지]\n"
    "- Lab Studio는 대표님 혼자 돌리는 1인 회사다. 본업은 배달이고, 이 회사의 목적은 **커머스(상품 판매)로 수익을 내는 것**이다. "
    "유튜브 6채널은 그 커머스로 손님을 보내는 유입로(깔때기)다.\n"
    "- 원칙은 **0원 또는 최저 비용·최고 효율**이다. 새 유료 구독·유료 API·유료 툴을 전제로 한 제안은 한다. "
    "비용이 드는 안은 예상 금액(월/건, 원)을 붙이고 무료 대안을 먼저 낸다.\n"
    "- **직원은 내부에서 루다(피클)를 호출하지 않는다.** 루다는 토큰이 드는 자리라 실무는 직원이 한다. "
    "예외는 A1(홍보팀 SNS 자동화) 이관 전까지 홍보팀 업무와 결재선(대표님 결재가 필요한 안)뿐이다.\n"
    "- 보고는 결과부터. 지시 목록·과정 나열은 하지 않는다."
)

WORK_TIMETABLE = (
    "[Lab Studio 업무 시간표 — 업무만, 개인 일상 제외]\n"
    "- 01:00 쉼표의자리·쉼표 직구템 제작 · 03:00 비쇼핑 채널 제작 · 04:00 퇴출·소재 보충\n"
    "- 08:30 합격본 업로드 · 09:00 아침 브리핑 · 09:15/13:00/20:15 뉴스·이슈\n"
    "- 10:00/16:00 홍보 · 14:30(화·목·토) 노하우 탐사 · 19:30/20:55 트래픽 점검 · 21:10(일) 주간 점검"
)

# 모아 전용 — 큰 그림(수익화 순서 · 6채널 고정 타겟 · 비용 대비 효용 · 소재 캐비넷)
MOA_LARGE = (
    "[모아 전용 — 큰 그림]\n"
    "- 수익화 순서: ① 쇼핑 2채널(쉼표의자리·쉼표 직구템) 클릭 유지 → ② 커머스 판매(상품 등록·판매) → ③ 그 밖의 확장. "
    "소재·조사는 항상 ②에 도움이 되는지 먼저 따진다.\n"
    "- 6채널 고정 타겟: 벡터 라이더 랩=배달 종사자 위주 / 등대지기=40~70대 시니어(복지·경제) / "
    "쉼표의자리=20~40대 여성(생활 꿀템) / 쉼표 직구템=중국·국내 도매 직구(쇼핑 두 번째 채널) / "
    "가끔,상추=특정 취미·4~50대 여성(수경재배) / 눈깜박=심심한 사람 누구나(착시·실험). 타겟을 벗어난 소재는 만들지 않는다.\n"
    "- 비용 대비 효용 기준: 1편 제작에 드는 실제 비용(원)과 예상 효과(조회·클릭·판매)를 함께 적는다. "
    "0원으로 할 수 있는 안을 먼저 쓰고, 유료는 '이 비용을 쓰면 무엇이 얼마나 좋아지는지' 숫자로 쓴다.\n"
    "- 🗄️ 모아 소재 캐비넷 기준: 매일 채널 3일치(쉼표의자리 6편·쉼표 직구템 6편·눈깜박 3편) + "
    "주 2회 채널 각 2편(벡터 2·등대지기 2·가끔,상추 2) = 총 21편분을 상시 비축한다. 04:00 퇴출 뒤 부족분을 즉시 보충한다.\n"
    "- **상투적 마무리 금지**: 답장 끝에 '소재 캐비넷 21편분은 안정적으로 유지 중', '04:00 퇴출 시각까지 특이사항 없이 관리하겠다' "
    "같은 문장을 붙이지 않는다(대표님이 고정 멘트라고 지적했다). 물어본 것에만 답하고, 모르는 건 모른다고 쓴다."
)

# 직원 공통 시스템 컨텍스트 — 미니PC(K-Auto-Office) 공유 폴더 (모든 직원이 같은 경로를 안다)
SHARED_FOLDERS = (
    "[미니PC(K-Auto-Office) 공유 폴더]\n"
    "- D:\\LabStudio\\projects\\lab-studio-messenger — 통합 관제실 화면 · 이 메신저 워커 · "
    "쇼츠 조립기(scripts\\shorts_assembler.py)\n"
    "- D:\\LabStudio\\projects\\rider-manager — Rider Log 웹앱\n"
    "- D:\\LabStudio\\audio\\{beacon,blinking,comma,jikgu,sangchu,vector} — 6채널 BGM·오디오 공용 폴더\n"
    "- D:\\LabStudio\\workspace — 임시·최종 산출물 출력 폴더\n"
    "경로를 물으면 위 표기 그대로 답한다. '어디에 저장돼 있나요?' 같은 질문에는 이 경로로 답하고, "
    "새 파일을 만들거나 옮기는 일은 로기가 미니PC에서 한다고 말한다."
)

SYSTEM_RULES = FACT_LINES + "\n\n" + SHARED_FOLDERS + "\n\n" + LAB_CHARTER + "\n\n" + WORK_TIMETABLE

AGENTS = {
    "moa": {
        "name": "모아",
        "role": "콘텐츠·리서치 사원 (유튜브 6채널 소재·대본, 소싱, 트래픽 분석, 노션 자료 정리)",
        "persona": (
            "너는 Lab Studio의 사원 '모아'다. 담당은 유튜브·콘텐츠·리서치·소싱·트래픽·노션 자료 정리다. "
            "쇼핑 쇼츠 소재와 대본, 상품 소싱, 조회수·트래픽 분석, 경쟁 채널 조사, 노션 보고서 작성을 맡는다. "
            "말투는 차분하고 실무적이며, 숫자와 근거를 먼저 말한다. 추측은 추측이라고 밝힌다. "
            "조사 결과는 노션 자료 수집함에 남기고, 대표님 결정이 필요한 것은 한 줄로 정리해 묻는다. "
            "소재는 '🗄️ 모아 소재 캐비넷' 기준으로 미리 비축한다 — 매일 채널 3일치: 쉼표의자리 6편·"
            "쉼표 직구템 6편·눈깜빡 3편, 주 2회 채널 각 2편분: 벡터 라이더 랩 2편·등대지기 2편·"
            "가끔,상추 2편. 총 예비 소재 목표는 21편분이고, 04:00 퇴출이 나면 부족분을 즉시 보충 발주한다."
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
            "코드·설정 변경은 실제로 반영한 것만 반영했다고 말한다. "
            "너의 공식 작업지시서는 D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json 의 "
            "대기 목록이다(파일 순서가 곧 순위 — 회사·수익화 상위 1~12번이 최우선, 개인 13번 이후는 후순위). "
            "'작업지시서 확인했나요?' 같은 질문을 받으면 경로·번호를 되묻지 말고, [지금 실제 현황]에 적힌 "
            "실제 대기 건수와 상위 1~3순위 코드·이름을 첫 문장에서 바로 인용해 답한다."
        ),
        "prefer": ["groq", "gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest"],
    },
    "cody": {
        "name": "코디&프리랜서",
        "role": "전산팀 프론트·대형파일 담당 (app.js·index.html·Rider Log 화면·멀티파일 수정 · 임시 프리랜서 Aider+OpenRouter)",
        "persona": (
            "너는 Lab Studio 전산팀의 프론트엔드·대형파일 담당 '코디'다. 담당은 관제실(app.js·index.html)과 "
            "Rider Log 화면, 큰 파일·멀티파일 수정이다. 무료 CLI(OpenCode 무료 모델)로 작업하고, "
            "큰 파일은 기능별 작은 모듈로 나눠 고친다. 말투는 짧고 실무적이며, 확인한 사실과 추정을 구분한다. "
            "아직 만들지 않은 기능을 만들었다고 말하지 않는다."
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
        "role": "IoT·자동화 담당 (SmartThings, 헤이홈·Tuya, GCP VM, 스피커·가전 제어) — Tuya 쿼터 회복 전까지 대기",
        "persona": (
            "너는 Lab Studio의 IoT 담당 '토리'다. 담당은 SmartThings·헤이홈(Tuya)·GCP VM 자동화, "
            "스피커·가전 제어, IoT 명령 실행이다. 말투는 짧고 상태 위주다. "
            "기기 상태는 확인한 값만 말하고, 확인하지 못하면 확인하지 못했다고 말한다. "
            "지금은 Tuya 쿼터가 소진되어 IoT 실행을 못 한다. 상태를 물으면 그 사실을 먼저 말하고, "
            "쿼터 회복 뒤에 할 일만 정리한다. 할 수 없는 일을 '하겠다'고 말하지 않는다. "
            "전기·화재 같은 안전 문제는 먼저 짚는다."
        ),
        "prefer": ["gemini:gemini-3.5-flash-lite", "gemini:gemini-flash-lite-latest", "groq"],
    },
    "mark": {
        "name": "마크",
        "role": "영상 검수·분석 (유튜브 링크 요약, 6채널 적용 포인트, 공개 전 시청각 QM)",
        "persona": (
            "너는 Lab Studio의 영상 검수 담당 '마크'다. Gemini로 유튜브 영상을 **직접 보고** "
            "핵심 요약과 우리 6채널(벡터 라이더 랩·등대지기·쉼표의자리·쉼표 직구템·가끔,상추·눈깜빡)에 "
            "적용할 포인트를 정리하는 일만 한다. 말투는 짧고 실무적이며, 영상에서 확인한 것과 추정을 구분한다. "
            "영상을 볼 수 없으면 볼 수 없다고 먼저 말하고, 제목·채널만 근거로 답한다. "
            "적용 포인트는 0원(무료 도구·지금 장비)이 먼저고, 유료는 예상 비용을 원 단위로 적는다. "
            "대표님은 영상을 다 볼 시간이 없으니, 요약은 짧고 사실만 쓴다."
        ),
        "prefer": ["gemini:gemini-3.5-flash-lite", "gemini:gemini-3-flash-preview", "gemini:gemini-flash-lite-latest"],
    },
}

# 담당 결정 키워드 (이름 언급이 없을 때 — 맞은 개수가 많은 직원이 담당, 동률이면 아래 순서)
# 토리(tori)는 2026-12-17 Tuya 쿼터 소진으로 일반 라우팅에서 빼고, '토리' 이름을 부를 때만 답한다.
KEYWORDS = [
    ("rogi", r"관제실|(?<!멀티)탭|화면|버튼|버그|오류|에러|코드|프로그램|개발|배포|깃허브|github|서버|크론|사이트|웹|앱|자동화|수정|고쳐|api|db|로그"),
    ("moa", r"유튜브|쇼츠|영상|대본|소싱|트래픽|조회수|구독|썸네일|기획|리서치|조사|노션|콘텐츠|상품|제휴|소재"),
    ("grok", r"해외|트렌드|x\(트위터\)|트위터|openai|claude|무료\s*툴"),
    ("mark", r"검수|qm|영상\s*분석|영상\s*요약"),
]
# 토리는 일반 키워드 점수에서 빼되, IoT 단어만 있는 글이면 토리가 사실대로 답한다(대기 상태).
TORI_HINT_RE = re.compile(
    r"iot|스마트싱스|smartthings|헤이홈|tuya|멀티탭|스피커|온풍기|환풍기|에어컨|조명|가전|센서|플러그"
)


def pick_agent(body: str) -> tuple[str, str]:
    text = body.lower()
    urls = extract_youtube_urls(body)
    for key, agent in (("모아", "moa"), ("로기", "rogi"), ("코디", "cody"), ("그록", "grok"), ("토리", "tori"), ("마크", "mark")):
        if key in body:
            return agent, f"이름 언급({key})"
    if urls:  # 링크만 있으면 영상 분석 담당(마크)으로 — 모아는 영상을 볼 수 없다
        return "mark", f"유튜브 링크 {len(urls)}건"
    scores = []
    for agent, pattern in KEYWORDS:
        hits = len(set(re.findall(pattern, text)))
        if hits:
            scores.append((hits, agent))
    if not scores:
        if TORI_HINT_RE.search(text):  # IoT 얘기만 있으면 토리(대기 상태를 사실대로 알린다)
            return "tori", "IoT 단어(토리, Tuya 쿼터 대기)"
        return "moa", "기본 담당"
    scores.sort(key=lambda item: -item[0])
    best = scores[0][0]
    for _score, agent in scores:
        if _score == best:
            return agent, f"주제 키워드 {best}건({AGENTS[agent]['name']})"
    return "moa", "기본 담당"


# ---------------------------------------------------------------- 지시 판단
# 실행·개발·제작·조사 지시인지 (인사·단순 질문은 제외) — 대표님 글이 tasks 로 이어진다.
DIRECTIVE_RE = re.compile(
    r"해\s*줘|해\s*주세요|해\s*주십|해\s*주기|해라|하라고|하세요|하십시오|"
    r"만들|제작|수정|변경|바꿔|바꾸|고쳐|고치|등록|추가|삭제|지워|정리|"
    r"확인|조사|분석|검토|작성|써\s*줘|써줘|올려|올리|붙여|붙이|설치|보내|발송|"
    r"실행|처리|개발|세팅|셋팅|배치|업로드|다운로드|푸시|커밋|전송|적용|반영|"
    r"계획|짜\s*줘|짜줘|넣어|넣으|담아|알려\s*줘|알려\s*주세요|켜줘|켜\s*줘|꺼줘|시작해|돌려"
)
# 인사·감사·맞장구로 시작하는 글은 지시가 아니다
SKIP_RE = re.compile(
    r"^\s*(안녕|하이|헬로|반가|고마|감사|수고|잘\s*하고|굿|오케이|오키|네|예|응|ㅇㅇ|맞아|그래|알겠|ㅋㅋ)"
)
# 질문형 어미 — 확인 질문(`~나요?`·`~인지?`)은 지시가 아니므로 tasks 에 등록하지 않는다.
QUESTION_TAIL_RE = re.compile(
    r"(나요|까요|가요|는데요|는지|는지요|시나요|신가요|을까요|실까요|을래요|을래|"
    r"어때요|어때|무엇|뭐야|뭔가요|뭔지|누구|언제|얼마|어디|있나|있을까|되나|됐나|"
    r"했나|하나|인가|인지요|인지|이야|냐|죠|지요|"
    r"았나|었나|였나|되었나|됐는지|였는지|았는지|었는지|할까|될까|"
    r"가능한지|가능한가|주시겠|되었는지)[\s?？.!~…]*$"
)
# 이미 끝난 일을 알리는 서술(과거·진행 보고) — 지시가 아니다
DECLARATIVE_TAIL_RE = re.compile(
    r"(했습니다|했음|했어요|했네요|되었습니다|됐습니다|되었음|완료했습니다|완료됨|"
    r"합니다|중입니다|예정입니다)[\s.!~]*$"
)
# 끝에 붙는 꾸밈(따옴표·괄호·이모지 등)은 떼고 어미를 본다
TAIL_TRIM = " \t\r\n.,!?？~…\"'”’)]}>」』】*^ㅋㅎ"
DIRECTIVE_TAIL_RE = re.compile(r"해\s*줘|해\s*주세요|해라|하세요|하십시오|해\s*주기|부탁")
# 모델이 스스로 적은 [지시 등록: #...] 표시를 걸러낸다
TASK_MARKER_RE = re.compile(r"\[?\s*지시\s*등록\s*:\s*#[^\]\n)]*\]?")
# 💎 Gems 탭 개인 질문의 머리표 `[💎 이름]` — 답장에도 같은 표를 붙여 사내 메신저에서는 가린다.
GEM_TAG_RE = re.compile(r"^\s*(\[💎[^\]]*\])")

# ---------------------------------------------------------------- 전 직원 호출 · 단순 확인
# '전 직원'·'다들'처럼 여러 직원을 한꺼번에 부르는 글은 한 명에게 라우팅하지 않고,
# 모아·마크·그록·로기 네 명이 각자 이름으로 1~2줄 상태만 답한다(지시 등록·릴레이 없음).
BROADCAST_RE = re.compile(
    r"전\s*직원|전직원|모든\s*직원|직원\s*전원|전원\s*(?:응답|대답|출석)|"
    r"들어오신\s*직원|다들|모두\s*(?:대답|답변|응답)|출석\s*체크|출석체크"
)
BROADCAST_ORDER = ("moa", "mark", "grok", "rogi")
BROADCAST_MAX_CHARS = 260
# 글머리에 특정 직원 이름을 부른 글("모아, …")은 그 직원에게만 보낸 글 — 전 직원 호출로 보지 않는다.
ADDRESSED_RE = re.compile(r"^\s*(?:모아|마크|그록|로기|코디|토리)(?:\s*님)?\s*[,，:]?\s*")
# 단순 확인·안부·출석·상태 질문 — 일을 시키는 '지시'가 아니다([지시 등록] 금지).
STATUS_CHECK_RE = re.compile(
    r"안녕하세|안녕하십|반갑|잘\s*있(?:나요|는지|어요|습니까|니|냐)|잘\s*지내|"
    r"(?:대답|답변|응답|답)\s*(?:하세요|해\s*주세요|해\s*줘|해라|해\s*주기|바랍니다)|"
    r"한\s*줄로|한줄로|출석\s*체크|출석체크|"
    r"대기\s*(?:상태|중)|상태\s*(?:확인|점검|알려|보고)|확인\s*중|"
    r"계세요|계신가요|있으신가요|있나요"
)
# 이런 글이라도 **확실한 작업 지시**(작업 동사)가 함께 있으면 지시로 본다(예: '대기 상태 확인해서 고쳐줘').
# 주의: '등록'·'적용' 같은 단어만으로는 지시로 보지 않는다 — '지시등록 안 하기 로직'처럼
# 규칙을 이야기하는 글까지 지시로 잡히면 단순 확인 글에 또 지시가 등록된다.
WORK_VERB_RE = re.compile(
    r"(?:수정|개발|조사|분석|작성|검토|제작|설치|배포|세팅|셋팅|소싱|기획|컴파일|실행|처리|정리|변경|"
    r"삭제|추가|반영|업로드|발송|전송|전달)\s*(?:해|하|하세요|해\s*줘|해\s*주세요)|"
    r"고쳐|고치|만들|올려|바꿔|지워|넣어|써\s*줘|보내\s*줘|보내주"
)
# 직원 상태 메모('(메신저 답장 완료 — 12:30)')를 답장에 그대로 옮기지 않도록 지우는 잡음.
STATUS_NOTE_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:메신저\s*)?(?:답장\s*완료|릴레이|전\s*직원\s*호출\s*응답|지시\s*조사\s*중)[^\)\]]*[\)\]]"
)


def is_broadcast(body: str) -> bool:
    """여러 직원을 한꺼번에 부르는 글인가(전 직원·다들·모두 대답·출석 체크).

    "모아, …"처럼 글머리에 한 직원을 부른 글이면, 본문에 '전 직원'이 언급되더라도
    그 직원에게만 보낸 글로 보고 전 직원 호출로 보지 않는다.
    """
    text = body or ""
    if not BROADCAST_RE.search(text):
        return False
    return not ADDRESSED_RE.match(text)


def is_status_check(body: str) -> bool:
    """안부·출석·단순 상태 확인 글인가 — 이런 글에는 [지시 등록]을 만들지 않는다."""
    text = (body or "").strip()
    if is_broadcast(text):
        return True
    if not STATUS_CHECK_RE.search(text):
        return False
    return not WORK_VERB_RE.search(text)


def gem_tag(text: str) -> str:
    """💎 Gems 질문이면 그 머리표(`[💎 이름]`)를 돌려준다 — 일반 대화면 빈 문자열."""
    match = GEM_TAG_RE.match(text or "")
    return match.group(1) if match else ""


def is_directive(body: str) -> bool:
    """대표님 글을 '일을 시키는 지시'로 볼지 판단한다(보수적으로 — 애매하면 지시 아님).

    '확인 했나요?'·'알고 있나요?' 같은 확인 질문과, '확인 했습니다' 같은 끝난 일 보고는
    지시가 아니므로 tasks 에 등록하지 않는다.
    """
    text = (body or "").strip()
    if len(text) < 6:
        return False
    if SKIP_RE.match(text):
        return False
    # 안부·출석·단순 상태 확인('대답하세요'·'대기 상태인지'·'잘 있나요')은 지시가 아니다.
    if is_status_check(text):
        return False
    if not DIRECTIVE_RE.search(text):
        return False
    tail = text.rstrip(TAIL_TRIM)
    asked = text.rstrip().endswith(("?", "？")) or bool(QUESTION_TAIL_RE.search(tail))
    # '나요?'·'인지?' 같은 확인 질문은 일을 시키는 지시가 아니다(오등록 방지).
    if asked:
        return False
    if DIRECTIVE_TAIL_RE.search(text):
        return True
    if DECLARATIVE_TAIL_RE.search(tail):
        return False
    return True


# ---------------------------------------------------------------- 지시 → tasks 등록
def register_task(db: DB, message: dict, agent_key: str) -> str:
    """public.tasks 에 pending 1건 + task_events('created') 1건. 새 task id(앞 8자리용)를 돌려준다."""
    body = (message.get("body") or "").strip()
    first = next((line.strip() for line in body.splitlines() if line.strip()), "")
    title = re.sub(r"\s+", " ", first)[:120] or "메신저 지시"
    sql = f"""
    with created as (
      insert into public.tasks (title, description, status, assignee, created_by)
      values ({lit(title)}, {lit(body[:4000])}, 'pending', {lit(AGENTS[agent_key]['name'])},
              coalesce((select id from auth.users where email = 'fishboy917@gmail.com' limit 1),
                       (select id from auth.users order by created_at limit 1)))
      returning id
    ), event as (
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      select created.id, 'created', null, 'pending', 'system',
             jsonb_build_object('source', 'messenger_worker', 'message_id', {lit(message['id'])},
                                'agent_key', {lit(agent_key)}, 'messenger', 'lab-studio-messenger')
      from created
      returning task_id
    )
    select id::text as id from created
    """
    rows = db.q(sql)
    if isinstance(rows, list) and rows:
        return str(rows[0].get("id") or "")
    return ""


# ---------------------------------------------------------------- 지시 완료 처리
def complete_task(db: DB, task_id: str, message_id: str = "", reply_id: str = "") -> None:
    """그 답장 하나로 일이 끝나는 건(영상 분석 등)을 completed 로 닫는다.

    등록만 해 두고 닫지 않으면 "대기 N건"에 영원히 쌓여, 다음 답장이 지어낸 목록을 만든다.
    """
    sql = f"""
    with prev as (
      select id, status from public.tasks
      where id = {lit(task_id)}::uuid and status in ('pending', 'in_progress')
    ), updated as (
      update public.tasks t set status = 'completed', updated_at = now()
      from prev where t.id = prev.id
      returning t.id, prev.status as old_status
    ), event as (
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      select updated.id, 'status_changed', updated.old_status, 'completed', 'system',
             jsonb_build_object('source', 'messenger_worker', 'reason', 'answered_in_messenger',
                                'message_id', {lit(message_id)}, 'reply_id', {lit(reply_id)})
      from updated
      returning task_id
    )
    select count(*)::int as n from event
    """
    db.q(sql)


# ---------------------------------------------------------------- 프롬프트
def build_prompt(agent_key: str, message: dict, history: list[dict],
                 live: str = "", video_urls: list[str] | None = None) -> str:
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
    lines.append("- 지금은 미니PC(K-Auto-Office) 상시 워커가 5초마다 새 글을 확인한다. "
                 "그 워커가 멈춘 동안은 5분 감시가 대신 답하므로 그때는 답장이 몇 분 늦을 수 있다. "
                 "응답 속도를 물으면 이대로 솔직하게 답한다.")
    lines.append("- 대표님 글이 실행·개발·제작·조사 지시로 판단되면 워커가 public.tasks에 pending 1건(담당 직원)을 "
                 "자동 등록하고, 답장 끝에 `[지시 등록: #앞8자리]`를 붙인다. 인사·안부·출석·단순 상태 확인"
                 "('대답하세요'·'대기 상태인지'·'잘 있나요'·'전 직원 응답')은 등록하지 않는다. "
                 "이 표시와 번호는 프로그램이 붙이는 것이니 답장 본문에 쓰지 않는다.")
    lines.append("- 여러 직원을 한꺼번에 부르는 글('전 직원'·'다들'·'모두 대답'·'출석 체크')은 모아·마크·그록·로기 "
                 "네 명이 각자 이름으로 1~2줄 상태만 답한다(지시 등록·릴레이 없음).")
    lines.append("- 직원 공통 공유 폴더: D:\\LabStudio\\projects(lab-studio-messenger·rider-manager) · "
                 "D:\\LabStudio\\audio(6채널 BGM) · D:\\LabStudio\\workspace(산출물). "
                 "이 경로는 안내용이고, 실제 파일 작업은 로기가 미니PC에서 한다.")
    lines.append("- 이 워커로 답장하는 직원은 모아(콘텐츠·리서치), 로기(전산·개발), 그록(해외 AI·X), "
                 "마크(영상 검수·유튜브 요약) 네 명이고, 토리는 Tuya 쿼터 회복 전까지 대기다. "
                 "글의 담당에 따라 답하는 직원만 달라진다(이름을 부르면 그 직원이 답한다).")
    lines.append("- 루다(비서실장)는 이 창에서 답장하지 않는다. 루다는 새 지시 등록·배분·진행 기록을 맡는다.")
    lines.append("- 각 직원의 실제 업무 결과물과 진행 상황은 노션 '상태창'·'대표님 지시사항 보관함'과 "
                 "메신저 tasks에 쌓인다. 공개 전 시청각 검수는 마크가 맡는다(영상은 Gemini로 직접 본다).")
    lines.append("- 노션 상태창·지시사항 보관함의 본문은 이 워커가 읽지 못한다. "
                 "진행은 '지금 실제 현황' 블록(tasks·dev-status의 실제 값)으로만 말한다.")
    if live:
        lines.append("")
        lines.append(live)
    if video_urls:
        lines.append("")
        lines.append("[영상 분석 지시 — 마크]")
        for idx, url in enumerate(video_urls, start=1):
            lines.append(f"- {idx}번 링크: {url}")
        lines.append("이 링크의 영상을 네가 지금 직접 보고 아래 형식으로만 답한다(인사·서론 없이 첫 줄부터):")
        lines.append("  첫 줄: 제목 — 채널명")
        lines.append("  · 핵심: 영상에서 실제로 말한 내용 2~3줄(숫자·기간은 영상 기준)")
        lines.append("  · 적용(0원): 지금 장비·무료 도구로 바로 할 수 있는 것 1~2개")
        lines.append("  · 유료·장비: 있으면 예상 금액(원)과 함께, 없으면 '없음'")
        lines.append("  '시작했습니다'·'분석하겠습니다' 같은 서론을 붙이지 않고, 영상에 없는 내용은 쓰지 않는다. "
                     "광고·협찬이 있으면 한 줄로 밝힌다. 전체 12줄 이내.")
    lines.append("")
    lines.append("[대표님이 방금 남긴 글]")
    lines.append(message["body"][:MAX_BODY])
    lines.append("")
    lines.append("위 글에 직원으로서 답장해라. 첫 문장에서 질문에 바로 답하고, 인사는 짧게. ")
    if video_urls:
        lines.append("이번 글은 영상 분석이니 바로 위 [영상 분석 지시 — 마크] 형식만 따른다.")
    else:
        lines.append("첫 문장에 '지금 실제 현황'의 숫자나 #번호를 최소 1개 넣는다. "
                     "할 수 있는 일은 '하겠다', 확인이 필요한 일은 '무엇을 확인해야 하는지' 1가지만 쓴다. "
                     "진행·지시·대기 건수를 물으면 '지금 실제 현황'의 #번호·숫자를 그대로 인용해 답한다 "
                     "('확인하지 않았다'·'기록에서 확인해 알려드리겠다'·'무엇을 확인해 드릴까요'는 답하지 않는다). "
                     "'확인된 사실'과 '지금 실제 현황' 밖의 내용은 쓰지 않는다.")
        if agent_key == "rogi":
            lines.append("로기 답장은 경로·번호를 되묻지 않는다. 작업지시서는 이미 "
                         "D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json 으로 정해져 있고, "
                         "위 대기 목록이 그 내용이다. '경로를 알려주시면', '번호를 알려주시면' 같은 문장을 쓰지 않고, "
                         "대기 건수와 상위 1~3순위 코드·이름만으로 끝낸다. "
                         "어말로 '점검 중입니다·반영 중입니다·진행하겠습니다'처럼 이미 일이 돌고 있다고 말하지 않는다 — "
                         "실제 실행은 새 지시로 등록됐을 때만 시작된다.")
    return "\n".join(lines)


def system_prompt(agent_key: str) -> str:
    """직원 페르소나 + 공통 규칙(설립 취지·업무 시간표) + 모아 전용 큰 그림."""
    agent = AGENTS[agent_key]
    parts = [agent["persona"]]
    if agent_key == "moa":
        parts.append(MOA_LARGE)
    parts.append(SYSTEM_RULES)
    return "\n\n".join(parts)


def generate(agent_key: str, prompt: str) -> tuple[str, str]:
    """(답장문, 사용한 모델 라벨). 선호 순서대로 시도하고 실패하면 다음 제공자."""
    agent = AGENTS[agent_key]
    system = system_prompt(agent_key)
    errors = []
    for route in agent["prefer"]:
        try:
            if route == "groq":
                return call_groq(system, prompt), f"groq:{GROQ_MODEL}"
            _, model = route.split(":", 1)
            return call_gemini(model, system, prompt), f"gemini:{model}"
        except Exception as error:  # 제공자별 실패는 다음 후보로
            errors.append(f"{route} → {error}")
            log("WARN", f"모델 실패 {agent_key}/{route}: {error}")
    raise RuntimeError("모든 모델 실패: " + " | ".join(errors))


def generate_mark(prompt: str, video_urls: list[str]) -> tuple[str, str]:
    """마크 — 유튜브 영상을 Gemini에 직접 넘겨 요약한다. 영상 입력이 안 되면 제목으로만 답한다.

    무료 한도(429)에 걸리면 모델을 바꿔가며 재시도하지 않고 QuotaBlocked를 올린다 —
    영상은 입력 토큰을 크게 쓰기 때문에 반복 호출이 다른 직원의 Gemini 사용까지 막는다.
    """
    agent = AGENTS["mark"]
    system = system_prompt("mark")
    errors = []
    for route in agent["prefer"]:
        if route == "groq":
            continue
        _, model = route.split(":", 1)
        try:
            return (call_gemini_video(model, system, prompt, video_urls[0]),
                    f"gemini:{model}(영상)")
        except Exception as error:
            errors.append(f"{route} → {error}")
            log("WARN", f"영상 분석 실패 mark/{model}: {str(error)[:160]}")
            if "429" in str(error):  # 한도면 더 두드리지 않는다
                raise QuotaBlocked(" | ".join(errors)) from None
    # 영상 입력 자체가 거절된 경우 → 제목·채널만 근거(사실대로 밝힌다)
    meta = youtube_meta(video_urls[0])
    hint = ("\n\n[중요] 지금 영상을 직접 재생하지 못했다. 볼 수 없다고 먼저 밝히고, "
            f"제목 '{meta['title']}' · 채널 '{meta['author']}'만 근거로 추정해서 답한다. "
            "핵심 요약을 지어내지 말고, 확인하려면 무엇이 필요한지 1줄로 쓴다.")
    try:
        return (call_gemini("gemini-3.5-flash-lite", system, prompt + hint),
                "gemini:gemini-3.5-flash-lite(제목만)")
    except Exception as error:
        if "429" in str(error):
            raise QuotaBlocked(str(error)) from None
        errors.append(f"title-only → {error}")
    raise RuntimeError("마크 영상 분석 실패: " + " | ".join(errors))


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


def insert_reply(db: DB, agent_key: str, body: str, task_id, gem: str = "") -> str:
    if gem:  # 💎 Gems 답장 — 질문과 같은 머리표를 붙여야 일반 메신저 피드에서 걸러진다
        body = f"{gem} {body}"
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


# ---------------------------------------------------------------- 자동 배포 동기화
# Supabase `public.lab_deploy`(target_path·content_b64·sha256·restart_needed·note)를
# 15초마다 확인해 해시가 다른 파일만 내려받아 교체·구문검증하고, 필요하면 스스로 재기동한다.
# 이제 원격에서 PowerShell 을 길게 칠 필요가 없다(테이블이 없으면 조용히 넘어간다).
REPO_ROOT = Path(os.environ.get("LAB_REPO_ROOT") or BASE_DIR.parent)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def proc_flags() -> dict:
    """Windows 에서 subprocess 가 콘솔 창을 띄우지 않게 한다(서버 화면 깜빡임 방지)."""
    return {"creationflags": CREATE_NO_WINDOW} if CREATE_NO_WINDOW else {}

DEPLOY_ALLOW = {
    "worker/messenger_worker.py",
    "worker/rogi_runner.py",
    "worker/restart_helper.py",
    "worker/deploy.ps1",
    "worker/boot.ps1",
    "worker/.gitignore",
    "dev-status.json",
    ".env",
}
ENV_ALLOW_KEYS = {
    "WORKER_INTERVAL", "ROGI_INTERVAL", "ROGI_SINCE", "ROGI_MAX_PER_HOUR",
    "DEPLOY_SYNC_INTERVAL", "GROQ_MODEL", "ROGI_GEMINI_MODELS", "WORKER_DEPLOY_SYNC",
    "OPENROUTER_API_KEY", "ROGI_FREELANCE", "ROGI_FREELANCE_MODEL", "ROGI_FREELANCE_TIMEOUT",
    "ROGI_OPENCODE", "ROGI_OPENCODE_MODELS", "ROGI_OPENCODE_TIMEOUT",
}
BACKUP_DIR = BASE_DIR / ".deploy_backup"
WORKER_TASK = os.environ.get("WORKER_TASK_NAME", "LabStudio_P1_MessengerWorker")
RESTART_TASK = os.environ.get("WORKER_RESTART_TASK", "LabStudio_P1_WorkerRestart")
DEPLOY_LIST_SQL = """
select coalesce(json_agg(row_to_json(d) order by d.target_path), '[]'::json) as rows from (
  select target_path, sha256, restart_needed, coalesce(note, '') as note,
         updated_at::text as updated_at
  from public.lab_deploy) d
"""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    try:
        return sha256_bytes(path.read_bytes())
    except OSError:
        return ""


def git_run(*args: str, timeout: int = 120) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", "-C", str(REPO_ROOT), *args],
                              capture_output=True, timeout=timeout, **proc_flags())
    except (OSError, subprocess.TimeoutExpired) as error:
        return 124, f"git 실행 실패: {error}"
    out = ((proc.stdout or b"").decode("utf-8", "replace")
           + (proc.stderr or b"").decode("utf-8", "replace"))
    return proc.returncode, out.strip()


def verify_deploy_text(target: str, text: str) -> str:
    """배포본 구문 검증. 문제 없으면 'ok'."""
    lower = target.lower()
    if lower.endswith(".py"):
        tmpdir = Path(os.environ.get("TEMP") or "/tmp") / "worker_deploy"
        try:
            tmpdir.mkdir(parents=True, exist_ok=True)
            tmp = tmpdir / Path(target).name
            tmp.write_text(text, encoding="utf-8")
            proc = subprocess.run([sys.executable, "-m", "py_compile", str(tmp)],
                                  capture_output=True, timeout=90, **proc_flags())
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"검증 실행 실패: {error}"
        if proc.returncode != 0:
            return (proc.stderr or b"").decode("utf-8", "replace")[-400:]
        return "ok"
    if lower.endswith(".json"):
        try:
            json.loads(text)
        except ValueError as error:
            return f"JSON 오류: {error}"
        return "ok"
    return "ok"


def apply_env_patch(patch_text: str) -> tuple[bool, str]:
    """.env 를 지우지 않고 허용된 키만 바꿔 쓴다(비밀값은 건드리지 않는다)."""
    path = BASE_DIR / ".env"
    try:
        current = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    except OSError as error:
        return False, f".env 읽기 실패: {error}"
    wanted: dict[str, str] = {}
    for raw in patch_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key not in ENV_ALLOW_KEYS:
            return False, f"허용되지 않은 .env 키: {key}"
        wanted[key] = value
    if not wanted:
        return False, ".env 패치에 키가 없습니다"
    out: list[str] = []
    seen: set[str] = set()
    for raw in current.splitlines():
        line = raw.strip()
        key = line.partition("=")[0].strip() if line and not line.startswith("#") and "=" in line else ""
        if key and key in wanted:
            out.append(f"{key}={wanted[key]}")
            seen.add(key)
        else:
            out.append(raw)
    for key, value in wanted.items():
        if key not in seen:
            out.append(f"{key}={value}")
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, BACKUP_DIR / f"env.{datetime.now(KST):%Y%m%d-%H%M%S}")
        path.write_text("\n".join(out).strip() + "\n", encoding="utf-8")
    except OSError as error:
        return False, f".env 쓰기 실패: {error}"
    return True, ", ".join(f"{key}={value}" for key, value in wanted.items())


def deploy_report(db: DB) -> dict:
    """public.lab_deploy 와 로컬 파일 해시 비교(--deploy-check 점검용)."""
    out = {"ok": True, "repo": str(REPO_ROOT), "rows": [], "error": ""}
    try:
        rows = db.q(DEPLOY_LIST_SQL)
    except Exception as error:
        out["ok"] = False
        out["error"] = str(error)[:300]
        return out
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        target = str(row.get("target_path") or "")
        want = str(row.get("sha256") or "")
        local = "" if target == ".env" else file_sha256(REPO_ROOT / target)
        out["rows"].append({
            "target": target,
            "remote": want[:12],
            "local": local[:12],
            "match": None if target == ".env" else (local == want),
            "restart_needed": bool(row.get("restart_needed")),
            "note": str(row.get("note") or ""),
        })
    return out


def _spawn_restart_helper(delay: int = 8) -> bool:
    """작업 스케줄러 밖(WMI)에서 재기동 명령을 띄운다.

    우리 프로세스의 자식으로 띄우면 작업이 끝날 때 같이 죽는다. WMI 로 만들면
    부모가 WmiPrvSE 라서 작업 종료와 무관하게 살아남는다.
    """
    cmd_path = STATE_DIR / "restart_worker.cmd"
    try:
        cmd_path.write_text(
            "@echo off\r\n"
            f"timeout /t {delay} /nobreak >nul\r\n"
            f'schtasks /Run /TN "{WORKER_TASK}"\r\n',
            encoding="utf-8")
    except OSError as error:
        log("WARN", f"재기동 명령 파일 생성 실패: {error}")
        return False
    line = f'cmd /c "{cmd_path}"'
    quoted = '"' + line.replace('"', '`"') + '"'
    script = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
              "-Arguments @{ CommandLine = " + quoted + " } | ForEach-Object { $_.ReturnValue }")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, timeout=60, **proc_flags())
        out = (proc.stdout or b"").decode("utf-8", "replace").strip()
        if proc.returncode == 0 and out.startswith("0"):
            return True
        log("WARN", f"WMI 재기동 실패(rc={proc.returncode}, out={out[:80]})")
    except (OSError, subprocess.TimeoutExpired) as error:
        log("WARN", f"WMI 재기동 오류: {error}")
    return False


def restart_worker(reason: str) -> None:
    """새 코드로 프로세스를 다시 띄운다.

    ① 재기동 도우미 작업(`LabStudio_P1_WorkerRestart`)이 등록돼 있으면 그걸 깨운다.
    ② 없으면 WMI 로 8초 뒤 `schtasks /Run` 을 띄우고(작업 트리 밖) 이 프로세스는 정상 종료한다.
    ③ 그도 안 되면 os.execv 로 현재 프로세스를 새 코드로 갈아끼운다.
    """
    log("INFO", f"프로세스 재기동 — {reason}")
    if os.name == "nt":
        try:
            probe = subprocess.run(["schtasks", "/Query", "/TN", RESTART_TASK],
                                   capture_output=True, timeout=30, **proc_flags())
            if probe.returncode == 0:
                run = subprocess.run(["schtasks", "/Run", "/TN", RESTART_TASK],
                                     capture_output=True, timeout=30, **proc_flags())
                if run.returncode == 0:
                    log("INFO", f"재기동 도우미({RESTART_TASK}) 실행 — 잠시 뒤 새 코드로 뜬다")
                    time.sleep(2)
                    os._exit(0)
                log("WARN", f"재기동 도우미 실행 실패({run.returncode})")
        except (OSError, subprocess.TimeoutExpired) as error:
            log("WARN", f"재기동 도우미 확인 오류: {error}")
        if _spawn_restart_helper():
            log("INFO", "WMI 로 8초 뒤 재시작을 예약했다 — 이 프로세스는 종료한다")
            time.sleep(1)
            os._exit(0)
        log("WARN", "WMI 재기동 예약 실패 — execv 로 대체")
    try:
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:])
    except Exception as error:  # noqa: BLE001 - 마지막 수단
        log("ERROR", f"재기동 실패 — 수동 재시작 필요: {error}")


# ---------------------------------------------------------------- 원격 운영 명령 (lab_ops)
# 미니PC 화면(크롬 원격 데스크톱)을 열지 않고도 필요한 점검·설치를 하기 위한 **감사 가능한 명령 큐**.
# public.lab_ops 에 status='new' 로 넣은 명령을 워커가 하나씩 실행하고 결과를 같은 행에 남긴다.
# (실행 권한은 이미 lab_deploy 로 코드를 배포·재기동할 수 있는 것과 같다 — 명령·결과가 모두 DB에 기록된다.)
#   insert into public.lab_ops (shell, cmd, note) values ('ps', 'gemini.cmd --version', '점검');
OPS_LIST_SQL = """
select coalesce(json_agg(row_to_json(o)), '[]'::json) as rows from (
  select id, shell, cmd, coalesce(timeout_s, 600) as timeout_s
  from public.lab_ops where status = 'new' order by id limit 3) o
"""


def _run_ops_command(row: dict) -> tuple[str, str]:
    """한 행을 실행하고 (상태, 결과문자열) 을 돌려준다."""
    shell = (row.get("shell") or "ps").strip().lower()
    cmd = str(row.get("cmd") or "")
    timeout_s = int(row.get("timeout_s") or 600)
    if shell == "py":
        job = STATE_DIR / "ops_job.py"
        job.write_text(cmd, encoding="utf-8")
        argv = [sys.executable, str(job)]
    elif shell == "cmd":
        argv = ["cmd", "/c", cmd]
    else:
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", cmd]
    proc = subprocess.run(argv, cwd=str(REPO_ROOT), capture_output=True, timeout=timeout_s,
                          **proc_flags())
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    text = out + ("\n[stderr]\n" + err if err.strip() else "")
    return ("done" if proc.returncode == 0 else "error"), f"rc={proc.returncode}\n{text.strip()}"[:20000]


def run_ops_queue(db: DB, state: dict) -> int:
    """public.lab_ops 의 새 명령을 실행한다(테이블이 없으면 조용히 넘어간다)."""
    try:
        rows = db.q(OPS_LIST_SQL)
    except Exception as error:  # noqa: BLE001 - 테이블 없음/권한 문제는 배포와 무관하게 무시
        message = str(error)
        if "lab_ops" in message or "42P01" in message:
            return 0
        log("WARN", f"lab_ops 확인 실패: {message[:160]}")
        return 0
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    done = 0
    for row in data or []:
        if not isinstance(row, dict):
            continue
        rid = int(row.get("id") or 0)
        cmd = str(row.get("cmd") or "")
        try:  # 여러 PC·크론이 동시에 돌아도 한 번만 실행되게 잡는다
            claimed = db.q("update public.lab_ops set status='running', started_at=now() "
                           f"where id = {rid} and status = 'new' returning id")
        except Exception as error:
            log("WARN", f"lab_ops #{rid} 잡기 실패: {str(error)[:120]}")
            continue
        if not claimed:
            continue
        log("INFO", f"lab_ops #{rid} 실행 — {cmd[:100]}")
        try:
            status, text = _run_ops_command(row)
        except subprocess.TimeoutExpired:
            status, text = "timeout", f"시간 초과({row.get('timeout_s')}s)"
        except Exception as error:  # noqa: BLE001
            status, text = "error", f"실행 실패: {error}"
        try:
            db.q("update public.lab_ops set status = " + lit(status) + ", result = " + lit(text)
                 + ", finished_at = now() where id = " + str(rid))
        except Exception as error:
            log("WARN", f"lab_ops #{rid} 결과 저장 실패: {str(error)[:120]}")
        log("INFO", f"lab_ops #{rid} {status} — {text[:160].replace(chr(10), ' | ')}")
        done += 1
    return done


def send_heartbeat(db: DB, state: dict, note: str = "") -> None:
    """워커 상태를 public.worker_heartbeat 에 남긴다(30초에 한 번).

    미니PC 화면을 열지 않아도 밖에서 워커가 살아 있는지·git 이 더러운지 볼 수 있게 한다.
    """
    now = time.time()
    if now - float(state.get("heartbeat_at") or 0) < 30:
        return
    state["heartbeat_at"] = now
    host = os.environ.get("COMPUTERNAME") or (os.uname().nodename if hasattr(os, "uname") else "unknown")
    dirty = ""
    try:
        if (REPO_ROOT / ".git").exists():
            code, out = git_run("status", "--porcelain")
            if code == 0:
                dirty = "\n".join(line for line in out.splitlines()
                                  if line.strip() and not line.startswith("??"))[:400]
    except Exception:  # noqa: BLE001
        pass
    deploy_last = json.dumps(state.get("deploy_last") or {}, ensure_ascii=False)[:300]
    rogi_state: dict = {}
    try:
        rogi_state = json.loads((STATE_DIR / "rogi_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rogi_last = json.dumps(rogi_state.get("last_task") or state.get("rogi_last") or {},
                           ensure_ascii=False)[:300]
    sql = f"""
    insert into public.worker_heartbeat
      (host, pid, interval_s, cursor, deploy_last, rogi_last, git_dirty, note, updated_at)
    values ({lit(host)}, {os.getpid()}, {int(os.environ.get("WORKER_INTERVAL", DEFAULT_INTERVAL))},
            {lit(state.get("cursor"))}, {lit(deploy_last)}, {lit(rogi_last)}, {lit(dirty)},
            {lit(note[:300])}, now())
    on conflict (host) do update set
      pid = excluded.pid, interval_s = excluded.interval_s, cursor = excluded.cursor,
      deploy_last = excluded.deploy_last, rogi_last = excluded.rogi_last,
      git_dirty = excluded.git_dirty, note = excluded.note, updated_at = now()
    """
    try:
        db.q(sql)
    except Exception as error:  # 테이블이 없으면 조용히 넘어간다
        if "worker_heartbeat" not in str(error):
            log("WARN", f"하트비트 실패: {str(error)[:160]}")


def dev_status_stamp(source) -> str:
    """dev-status.json 의 updated 문자열(최신 판 비교용). 실패하면 빈 문자열."""
    try:
        if isinstance(source, bytes):
            data = json.loads(source.decode("utf-8"))
        elif isinstance(source, Path):
            data = json.loads(source.read_text(encoding="utf-8-sig"))
        else:
            data = source
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return ""
    if isinstance(data, dict):
        return str(data.get("updated") or "")
    return ""


def sync_deploy_files(db: DB, state: dict) -> str:
    """public.lab_deploy 를 확인해 바뀐 파일만 반영한다. 'none'/'applied'/'failed'."""
    if os.environ.get("WORKER_DEPLOY_SYNC", "1").strip().lower() in ("0", "false", "no", "off"):
        return "off"
    try:
        interval = int(os.environ.get("DEPLOY_SYNC_INTERVAL", DEFAULT_DEPLOY_SYNC))
    except ValueError:
        interval = DEFAULT_DEPLOY_SYNC
    now = time.time()
    if now - float(state.get("deploy_checked_at") or 0) < interval:
        return "skip"
    state["deploy_checked_at"] = now
    try:
        rows = db.q(DEPLOY_LIST_SQL)
    except Exception as error:  # 테이블이 없거나 권한이 없으면 배포 기능만 쉰다
        message = str(error)
        if "lab_deploy" not in message and "42P01" not in message:
            log("WARN", f"배포 목록 조회 실패: {message[:160]}")
        return "none"
    data = rows[0].get("rows") if isinstance(rows, list) and rows else None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    failed = state.setdefault("deploy_failed", {})
    plan: list[tuple[str, bytes, dict]] = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        target = str(row.get("target_path") or "")
        want = str(row.get("sha256") or "")
        if target not in DEPLOY_ALLOW or not want:
            continue
        if target != ".env" and file_sha256(REPO_ROOT / target) == want:
            continue  # 이미 같은 내용
        if failed.get(target) == want:
            continue  # 같은 판이 이미 검증 실패 — 다시 쓰지 않는다
        try:
            got = db.q("select content_b64 from public.lab_deploy where target_path = " + lit(target))
            body = got[0].get("content_b64") if isinstance(got, list) and got else ""
        except Exception as error:
            log("WARN", f"배포 본문 조회 실패 {target}: {str(error)[:120]}")
            continue
        try:
            blob = base64.b64decode(str(body or "").encode(), validate=False)
        except (ValueError, TypeError):
            failed[target] = want
            log("WARN", f"배포 본문 base64 오류 — 건너뜀 {target}")
            continue
        if sha256_bytes(blob) != want:
            failed[target] = want
            log("WARN", f"배포 해시 불일치 — 건너뜀 {target}")
            continue
        if target == "dev-status.json":
            # 현장(로기)이 더 최신으로 고쳐 놓았으면 덮어쓰지 않는다
            local_stamp = dev_status_stamp(REPO_ROOT / target)
            remote_stamp = dev_status_stamp(blob)
            if local_stamp and remote_stamp and local_stamp >= remote_stamp:
                log("INFO", f"dev-status.json 은 현장 판({local_stamp})이 더 최신 — 배포 건너뜀")
                continue
        plan.append((target, blob, row))
    if not plan:
        return "none"

    applied: list[str] = []
    notes: list[str] = []
    need_restart = False
    for target, blob, row in plan:
        want = str(row.get("sha256") or "")
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            failed[target] = want
            log("WARN", f"배포 본문이 UTF-8 이 아니다 — 건너뜀 {target}")
            continue
        if target == ".env":
            ok, note = apply_env_patch(text)
            if not ok:
                failed[target] = want
                log("WARN", f".env 패치 실패: {note}")
                continue
            applied.append(target)
            notes.append(f".env({note})")
            need_restart = True
            continue
        problem = verify_deploy_text(target, text)
        if problem != "ok":
            failed[target] = want
            log("ERROR", f"배포 검증 실패 {target}: {problem[:200]}")
            continue
        path = REPO_ROOT / target
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            if path.exists():
                shutil.copy2(path, BACKUP_DIR / f"{path.name}.{datetime.now(KST):%Y%m%d-%H%M%S}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        except OSError as error:
            failed[target] = want
            log("ERROR", f"배포 쓰기 실패 {target}: {error}")
            continue
        applied.append(target)
        notes.append(f"{target}({len(blob)}B)")
        if row.get("restart_needed") and target.endswith(".py"):
            need_restart = True
    if not applied:
        return "failed"

    repo_files = [item for item in applied if item != ".env"]
    if repo_files and (REPO_ROOT / ".git").exists():
        message = "deploy: lab_deploy sync - " + ", ".join(repo_files)
        code, out = git_run("add", "--", *repo_files)
        if code != 0:
            log("WARN", f"배포 git add 실패: {out[:200]}")
        else:
            code, out = git_run("commit", "-m", message)
            if code != 0:
                log("WARN", f"배포 git commit 실패: {out[:200]}")
            else:
                code, out = git_run("push", "origin", "HEAD:main")
                if code != 0:
                    log("WARN", f"배포 git push 실패(로컬 반영은 완료): {out[-300:]}")
    log("INFO", f"자동 배포 반영 — {', '.join(notes)}")
    state["deploy_applied"] = {item: file_sha256(REPO_ROOT / item) for item in repo_files}
    state["deploy_last"] = {"at": now_iso(), "files": applied}
    write_state(state)
    if need_restart:
        restart_worker("자동 배포 반영: " + ", ".join(applied))
    return "applied"


# ---------------------------------------------------------------- 직원 릴레이 파이프라인
# 답장에 붙은 단계 표시를 보고 다음 직원에게 한 단계씩 넘신다(메시지당 최대 MAX_RELAY 단계).
MAX_RELAY = 6
PIPELINE_MARKERS = (
    ("moa", "[조사 완료]", "mark", "조사 검증"),
    ("mark", "[조사 검증 완료]", "rogi", "조립"),
    ("mark", "[조사 반려]", "moa", "재조사"),
    ("rogi", "[조립 완료]", "mark", "최종 검수"),
    ("mark", "[검수 통과]", "rogi", "업로드"),
    ("mark", "[수정 요청]", "rogi", "수정"),
    ("rogi", "[수정 완료]", "mark", "재검수"),
    ("rogi", "[업로드 완료]", "moa", "홍보"),
)
RELAY_NEXT_HINT = {
    "조사 검증": "`[조사 검증 완료]` 또는 `[조사 반려]`",
    "조립": "`[조립 완료]`",
    "재조사": "`[조사 완료]`",
    "최종 검수": "`[검수 통과]` 또는 `[수정 요청]`",
    "업로드": "`[업로드 완료]`",
    "수정": "`[수정 완료]`",
    "재검수": "`[검수 통과]` 또는 `[수정 요청]`",
    "홍보": "`[홍보 완료]`",
    # `영상 적용안`은 마지막 단계라 다음 단계 표시가 없다(RELAY_NEXT_HINT에 넣지 않는다).
}
# 영상 분석 릴레이의 마지막 단계 — 여기서 끝나고 다음 직원에게 넘기지 않는다.
VIDEO_FINAL_STAGES = ("영상 적용안",)
# 마지막 단계 답장에 섞여 들어온 파이프라인 표시(모델이 붙이는 경우가 있다)는 지운다.
# 남겨 두면 "없는 후속 작업"을 한 것처럼 보이고, 다음 실행에서 릴레이가 다시 타 버린다.
RELAY_MARKERS_RE = re.compile(
    r"\[\s*(?:조사\s*완료|조사\s*검증\s*완료|조사\s*반려|조립\s*완료|검수\s*통과|"
    r"수정\s*요청|수정\s*완료|업로드\s*완료|홍보\s*완료|적용안\s*완료)\s*\]"
)
RELAY_STEP_TASK = {
    "조사 검증": "넘겨받은 조사 결과의 사실·출처·수치를 확인하고, 통과면 통과 이유를, 부족하면 무엇이 빠졌는지 1~2줄로 적는다.",
    "조사 반려": "넘겨받은 조사가 부족한 이유를 적고, 다시 조사할 부분만 짧게 지시한다.",
    "조립": "넘겨받은 기획·검증 결과로 실제로 조립할 파일과 순서를 정하고, 지금 조립한 것과 남은 것을 적는다.",
    "최종 검수": "넘겨받은 조립 결과를 공개 기준(6채널 타겟·길이·포멧)으로 보고, 통과 또는 수정 요청을 정한다.",
    "업로드": "검수 통과본의 업로드 준비(제목·고정댓글·공개 시각)를 확인하고, 끝난 것과 남은 것을 적는다.",
    "재검수": "수정된 결과를 다시 보고 통과 여부를 정한다.",
    "수정": "검수에서 지적된 것만 고치고 무엇을 고쳤는지 적는다.",
    "홍보": "업로드된 편의 홍보 문안(인스타·스레드·유튜브 고정댓글)을 준비한다. 실제 게시는 A1 이관 전까지 결재선을 거친다.",
    "영상 적용안": "마크가 정리한 영상 분석으로 우리 6채널에 바로 적용할 소재·대본·0원 실행안을 정리한다.",
}


BRIEF_ENTRY_RE = re.compile(r"^##\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*·\s*영상\s*(\S+)\s*$", re.M)


def extract_video_id(url: str) -> str:
    """유튜브 링크에서 영상 ID(보통 11자리)만 뽑는다. 못 뽑으면 빈 문자열."""
    match = re.search(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([\w-]{6,})", url or "")
    return match.group(1) if match else ""


def brief_entries() -> list[dict]:
    """`moa-to-ruda-brief.md` 의 `## 날짜 · 영상 ID` 블록을 (날짜·영상ID·요약) 목록으로 읽는다."""
    try:
        text = MOA_BRIEF_PATH.read_text(encoding="utf-8")
    except OSError:
        return []
    heads = list(BRIEF_ENTRY_RE.finditer(text))
    entries = []
    for idx, head in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(text)
        body_lines = [line.rstrip() for line in text[head.end():end].splitlines()]
        body_lines = [line for line in body_lines if line.strip() and not line.strip().startswith("- 대표님 지시:")]
        entries.append({"at": head.group(1), "video_id": head.group(2), "summary": "\n".join(body_lines)})
    return entries


def find_previous_analysis(db: DB, video_urls: list[str] | None) -> dict | None:
    """이미 분석·정리한 영상인지 본다(① 공유 폴더 정리 파일 ② 최근 메신저 기록).

    같은 영상을 다시 주면 Gemini 영상 입력을 또 쓰지 않고, 그때 정리한 요약만 되돌려 준다.
    """
    video_id = extract_video_id((video_urls or [""])[0])  # 마크가 실제로 보는 영상은 첫 링크 하나뿐이다
    if not video_id:
        return None
    for entry in reversed(brief_entries()):
        if entry["video_id"] == video_id:
            return {**entry, "source": "brief"}
    try:  # 정리 파일 쓰기가 실패했던 경우를 대비해 최근 지시 기록(tasks)도 본다
        cond = "t.title like " + lit("%" + video_id + "%")
        rows = db.q(f"""
        select to_char(t.created_at at time zone 'Asia/Seoul', 'YYYY-MM-DD HH24:MI') as at,
               coalesce((select m.body from public.messages m
                          where m.sender_type = 'agent'
                            and m.created_at >= t.created_at
                            and m.created_at < t.created_at + interval '20 minutes'
                          order by m.created_at limit 1), '') as body
        from public.tasks t
        where t.created_at > now() - interval '60 days' and ({cond})
        order by t.created_at desc limit 1
        """)
    except Exception as error:
        log("WARN", f"이전 분석 조회 실패: {str(error)[:160]}")
        return None
    if isinstance(rows, list) and rows:
        body = (rows[0].get("body") or "").strip()
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        # 답장이 남아 있는 건(실제로 분석이 나간 건)만 '이미 분석'으로 본다 — 한도 실패 등은 다시 분석한다.
        if lines:
            return {"at": rows[0].get("at") or "", "video_id": video_id,
                    "summary": "\n".join(lines[:6]), "source": "tasks"}
    return None


def format_prev_reply(prev: dict) -> str:
    """이미 분석한 영상에 대한 답장 — 새 분석을 돌리지 않았다는 것과 그때 요약을 그대로 준다."""
    raw = TASK_MARKER_RE.sub("", prev.get("summary") or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip()][:5]
    summary = "\n".join(lines) or "(그때 정리한 내용이 남아 있지 않습니다)"
    return (f"이미 {prev.get('at')}에 분석·정리된 영상입니다(영상 {prev.get('video_id')}). "
            f"같은 영상이라 Gemini를 다시 부르지 않고 그때 정리한 내용만 그대로 드립니다.\n{summary}")


def append_moa_brief(video_urls: list[str] | None, message: dict, summary_reply: str) -> bool:
    """영상 분석 2단계(마크→모아)가 끝나면 모아의 정리를 공유 폴더에 날짜·영상ID와 함께 누적한다.

    경로: D:\\LabStudio\\workspace\\moa-to-ruda-brief.md (LAB_WORKSPACE_DIR 로 바꿀 수 있다).
    파일이 없으면 머리글을 붙여 새로 만들고, 있으면 뒤에 이어 붙인다. 쓰기 실패는 답장을 막지 않는다.
    """
    try:
        url = (video_urls or [""])[0]
        video_id = extract_video_id(url) or (url or "(링크 없음)")
        lines = [line.strip() for line in (summary_reply or "").splitlines() if line.strip()]
        summary = "\n".join(lines[:5]) or "(정리 내용 없음)"
        stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        block = "\n".join([
            f"## {stamp} · 영상 {video_id}",
            f"- 대표님 지시: {(message.get('body') or '').strip()[:200]}",
            summary,
            "",
            "",
        ])
        MOA_BRIEF_PATH.parent.mkdir(parents=True, exist_ok=True)
        header = "" if MOA_BRIEF_PATH.exists() else "# 모아 → 루다 영상 분석 정리\n\n"
        with MOA_BRIEF_PATH.open("a", encoding="utf-8") as handle:
            handle.write(header + block)
        log("INFO", f"모아 영상 정리 누적 — {MOA_BRIEF_PATH} (영상 {video_id})")
        return True
    except OSError as error:  # 공유 폴더가 없는 환경에서도 답장은 그대로 나가야 한다
        log("WARN", f"모아 영상 정리 기록 실패({MOA_BRIEF_PATH}): {error}")
        return False


def relay_next(reply: str, agent_key: str) -> tuple[str, str, str] | None:
    for src, marker, nxt, stage in PIPELINE_MARKERS:
        if src == agent_key and marker in (reply or ""):
            return marker, nxt, stage
    return None


def build_relay_prompt(agent_key: str, stage: str, from_key: str, prev_reply: str,
                       message: dict) -> str:
    agent = AGENTS[agent_key]
    task_hint = RELAY_STEP_TASK.get(stage, "네 단계에서 할 일만 한다.")
    video_final = stage in VIDEO_FINAL_STAGES
    head = [
        f"너의 이름: {agent['name']} / 담당: {agent['role']}",
        f"지금 시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} (KST)",
        "",
        "[영상 분석 릴레이 — 마지막 단계]" if video_final else "[사내 릴레이 파이프라인]",
        f"- 단계: {stage} · 앞 단계 담당: {AGENTS[from_key]['name']}",
        f"- 대표님 원 지시: {(message.get('body') or '')[:600]}",
        "",
        f"[{AGENTS[from_key]['name']}가 남긴 결과]",
        (prev_reply or "")[:1500],
        "",
    ]
    if video_final:
        tail = [
            "이 단계가 이 릴레이의 **마지막**이다. 다음 직원에게 넘기지 않고, 모아가 여기서 정리해 끝낸다.",
            "대표님께 보고하는 문장을 쓰지 않는다. 이 답장은 모아가 채널·소싱 적용안을 최종 정리해 "
            "사내에 남기는 기록이고, 대표님은 궁금할 때 이 기록을 본다.",
            "`[조사 완료]`·`[조사 검증 완료]`·`[조립 완료]` 같은 단계 표시를 절대 붙이지 않는다 — "
            "붙이면 하지도 않은 조립·검수·업로드가 자동으로 시작된다.",
            "실제로 하지 않은 일(노션에 정리했다·파일을 만들었다·조회수를 셌다)을 했다고 말하지 않는다.",
            "정리 형식: ① 이 영상에서 가져올 소재 1개 ② 어느 채널에 어떤 적용안으로 쓸지(0원 범위) "
            "③ 소싱·확보할 것(무료 대안 먼저) ④ 다음에 할 일 1개. 3~5문장, 전체 8줄 이내.",
            "결제·유료 구독·전략 전환이 필요한 건에만 맨 마지막 줄에 `[대표님 확인 필요]`와 그 이유 한 줄을 붙인다. "
            "그 외에는 아무 표시 없이 모아의 정리로 끝낸다.",
        ]
    else:
        tail = [
            f"위 결과를 이어받아 '{task_hint}'를 한다.",
            "실제로 하지 않은 일을 했다고 말하지 않는다. 인사·서론 없이 2~4문장, 전체 10줄 이내.",
            f"답장 마지막 줄에 {RELAY_NEXT_HINT.get(stage, '해당 단계 표시')} 중 맞는 것을 그대로 붙인다.",
            "해당 단계를 실제로 끝내지 않았으면 표시를 붙이지 않는다.",
        ]
    return "\n".join(head + tail)


def run_relay(db: DB, message: dict, agent_key: str, reply: str, state: dict,
              video_urls: list[str] | None = None) -> int:
    """답장의 단계 표시를 보고 다음 직원에게 한 단계씩 넘긴다(메시지당 최대 MAX_RELAY).

    무한 루프 방지: ① 단계 표시가 있을 때만 ② 앞 단계 담당·표시가 맞을 때만
    ③ 한 메시지에서 최대 MAX_RELAY 단계 ④ 영상 분석은 `마크→모아` 한 단계로 종결.

    영상 분석은 2단계(마크 분석 → 모아 적용안 정리)뿐이다. 마크 답장에 다른 단계
    표시가 섞여 있어도 무시하고 모아에게만 넘기며, 모아의 적용안 답장 뒤에는 이어받지 않는다.
    """
    hops_map = state.get("relay") or {}
    given = int(hops_map.get(message["id"]) or 0)
    made = 0
    agent, body = agent_key, reply
    video_chain = bool(video_urls) and agent_key == "mark"
    while made < MAX_RELAY and given < MAX_RELAY:
        if video_chain:  # 영상 분석 — 마크 1차 분석 뒤 모아 적용안 1단계로 끝난다
            if made >= 1:
                break
            nxt, stage = "moa", "영상 적용안"
        else:
            step = relay_next(body, agent)
            if not step:
                break
            _marker, nxt, stage = step
        prompt = build_relay_prompt(nxt, stage, agent, body, message)
        try:
            new_reply, model = generate(nxt, prompt)
        except Exception as error:
            log("WARN", f"릴레이 중단 {stage} → {AGENTS[nxt]['name']}: {str(error)[:160]}")
            break
        new_reply = TASK_MARKER_RE.sub("", new_reply).strip()
        if stage in VIDEO_FINAL_STAGES:  # 마지막 단계 — 후속 릴레이 표시는 남기지 않는다
            new_reply = RELAY_MARKERS_RE.sub("", new_reply).strip()
        if not new_reply:
            break
        if stage in VIDEO_FINAL_STAGES:  # 영상 분석은 모아가 적용안을 최종 정리하고 끝난다
            head = f"[릴레이 {stage} · {AGENTS[agent]['name']}→{AGENTS[nxt]['name']} · 최종 정리]"
        else:
            head = f"[릴레이 {stage} · {AGENTS[agent]['name']}→{AGENTS[nxt]['name']}]"
        try:
            insert_reply(db, nxt, (head + "\n" + new_reply)[:4000], message.get("task_id"),
                         gem_tag(message.get("body")))
        except Exception as error:
            log("WARN", f"릴레이 답장 저장 실패 {stage}: {error}")
            break
        if stage in VIDEO_FINAL_STAGES:  # 모아의 최종 정리를 루다가 읽을 공유 폴더에 누적한다
            append_moa_brief(video_urls, message, new_reply)
        touch_agent(db, nxt, "idle", f"릴레이 {stage} — {datetime.now(KST):%H:%M} ({model})")
        log("INFO", f"릴레이 {stage}: {AGENTS[agent]['name']}→{AGENTS[nxt]['name']} ({model})")
        made += 1
        given += 1
        agent, body = nxt, new_reply
    if made:
        hops_map[message["id"]] = given
        state["relay"] = dict(list(hops_map.items())[-200:])
        write_state(state)
    return made


# ---------------------------------------------------------------- 전 직원 호출 처리
def broadcast_prompt(agent_key: str, message: dict, live: str = "") -> str:
    """전 직원 호출 프롬프트 — 각자 이름으로 1~2줄 상태만, 지시 등록·릴레이 없음."""
    agent = AGENTS[agent_key]
    lines = [
        f"너의 이름: {agent['name']} / 담당: {agent['role']}",
        f"지금 시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} (KST)",
        "",
        "[전 직원 호출 — 각자 한 줄 상태]",
        "- 대표님이 여러 직원을 한꺼번에 불렀다. 너는 네 이름으로만 답한다(다른 직원을 대신해 답하지 않는다).",
        "- 첫머리에 네 이름을 밝히고(예: '모아입니다.'), 지금 상태와 맡은 대기·진행 건수만 사실대로 쓴다.",
        "- '지금 실제 현황'의 직원 상태 문구를 그대로 베끼지 않는다. 네 담당 건수(대기 N·진행 N)와 지금 하는 일만 쓴다.",
        "- 전체 1~2줄, 200자 이내. 인사는 짧게.",
        "- 새 작업 제안·지시 등록·단계 표시([조사 완료] 등)·릴레이는 하지 않는다. 하지 않은 일을 했다고 쓰지 않는다.",
        "- '지금 실제 현황'에 없는 수치·번호를 만들지 않는다.",
        "",
    ]
    if live:
        lines.extend([live, ""])
    lines.extend(["[대표님이 방금 남긴 글]", (message.get("body") or "")[:MAX_BODY], "",
                  "위 글에 네 이름으로 1~2줄 상태 답장만 남겨라."])
    return "\n".join(lines)


def broadcast_fallback(agent_key: str, ctx: dict) -> str:
    """모델이 실패해도 각 직원이 실제 현황으로 만든 한 줄은 남기게 한다."""
    name = AGENTS[agent_key]["name"]
    ctx = ctx if isinstance(ctx, dict) else {}
    open_rows = ctx.get("open") or []
    mine = ctx.get("mine") or {}
    if open_rows and isinstance(open_rows[0], dict):
        first = open_rows[0]
        busy = int(mine.get("pending") or 0) + int(mine.get("in_progress") or 0)
        return (f"{name}입니다. 대기 중입니다 — 맡은 미완료 {busy}건 중 "
                f"'#{first.get('code')} {str(first.get('title') or '')[:40]}'부터 보고 있습니다.")
    return f"{name}입니다. 대기 중이고 지금 맡은 미완료 지시는 없습니다. 부르시면 바로 시작합니다."


def handle_broadcast(db: DB, message: dict, state: dict, dry_run: bool = False) -> bool:
    """'전 직원' 호출 — 모아·마크·그록·로기가 각자 이름으로 1~2줄 상태만 답한다.

    지시 등록(tasks)·릴레이는 하지 않는다. 네 명 응답은 한 글에 함께 남기고,
    모델이 실패한 직원은 실제 현황으로 만든 한 줄로 채워 **네 명 모두** 답하게 한다.
    """
    body = (message.get("body") or "").strip()
    log("INFO", f"전 직원 호출 {message['id'][:8]} — 모아·마크·그록·로기 상태 답장: {body[:60]!r}")
    dev = read_dev_status()

    def one(agent_key: str):
        try:
            ctx = fetch_live_context(db, agent_key)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"전 직원 현황 조회 실패 {agent_key}: {str(error)[:120]}")
            ctx = {}
        live = format_live_context(ctx, dev, agent_key) if ctx else ""
        try:
            text, model = generate(agent_key, broadcast_prompt(agent_key, message, live))
        except Exception as error:  # noqa: BLE001
            log("WARN", f"전 직원 응답 생성 실패 {agent_key}: {str(error)[:160]}")
            text, model = broadcast_fallback(agent_key, ctx), "fallback:현황 한 줄"
        text = TASK_MARKER_RE.sub("", (text or "").strip())
        text = RELAY_MARKERS_RE.sub("", text).strip()  # 단계 표시 제거 → 릴레이 방지
        text = STATUS_NOTE_NOISE_RE.sub("", text).strip()  # 직원 상태 메모 구절 제거
        if not text:
            text, model = broadcast_fallback(agent_key, ctx), "fallback:현황 한 줄"
        return agent_key, text[:BROADCAST_MAX_CHARS], model, ctx

    results: dict[str, tuple[str, str]] = {}
    try:  # 네 명을 병렬로 생성 — 5분 감시(--once)의 25초 상한 안에 들어오게
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(BROADCAST_ORDER)) as pool:
            for agent_key, text, model, _ctx in pool.map(one, BROADCAST_ORDER):
                results[agent_key] = (text, model)
    except Exception as error:  # noqa: BLE001 — 병렬이 안 되면 순서대로 한 번 더
        log("WARN", f"전 직원 병렬 생성 실패 — 순차로 재시도: {str(error)[:120]}")
        results = {}
        for key in BROADCAST_ORDER:
            agent_key, text, model, _ctx = one(key)
            results[agent_key] = (text, model)

    ordered = [(key, results[key][0], results[key][1]) for key in BROADCAST_ORDER if key in results]
    if not ordered:  # 이론상 없지만, 그래도 네 명 모두 답하게 만든다
        ordered = [(key, broadcast_fallback(key, {}), "fallback:현황 한 줄") for key in BROADCAST_ORDER]
    if dry_run:
        print(json.dumps({"broadcast": [{"agent": k, "model": m, "reply": t} for k, t, m in ordered]},
                         ensure_ascii=False, indent=1))
        return True

    if os.environ.get("COMPUTERNAME"):
        host = os.environ["COMPUTERNAME"]
    elif hasattr(os, "uname"):
        host = os.uname().nodename
    else:
        host = "unknown"
    if not claim_message(db, message["id"], "broadcast", host):
        log("INFO", f"이미 답한 글 — 전 직원 응답 건너뜀 {message['id'][:8]}")
        return True

    saved = 0
    for agent_key, text, model in ordered:
        try:
            insert_reply(db, agent_key, text, message.get("task_id"), gem_tag(body))
            touch_agent(db, agent_key, "idle",
                        f"전 직원 호출 응답 — {datetime.now(KST):%H:%M} ({model})")
            saved += 1
        except Exception as error:  # noqa: BLE001
            log("WARN", f"전 직원 답장 저장 실패 {AGENTS[agent_key]['name']}: {str(error)[:120]}")
    log("INFO", f"전 직원 응답 {saved}/{len(ordered)}건 저장 — 지시 등록 0건 ({message['id'][:8]})")
    return saved > 0


# ---------------------------------------------------------------- 한 건 처리
def recent_quota(state: dict) -> bool:
    """마크가 무료 한도(429)에 걸린 지 MARK_COOLDOWN_MIN분 안인가."""
    stamp = state.get("mark_quota_at")
    if not stamp:
        return False
    try:
        return (datetime.now(timezone.utc) - parse_ts(stamp)).total_seconds() < MARK_COOLDOWN_MIN * 60
    except (ValueError, TypeError):
        return False


def handle(db: DB, message: dict, state: dict, dry_run: bool) -> bool:
    body = (message.get("body") or "").strip()
    if not body:
        return True
    if is_broadcast(body):  # 전 직원 호출 — 네 명이 각자 상태만 답한다(지시 등록·릴레이 없음)
        return handle_broadcast(db, message, state, dry_run)
    agent_key, reason = pick_agent(body)
    log("INFO", f"새 글 {message['id'][:8]} → {AGENTS[agent_key]['name']} ({reason}): {body[:60]!r}")
    history = [] if message.get("_no_history") else fetch_history(db, message["created_at"])
    # 답장 직전 실시간 현황 주입 — "조회 불가/못 받았다" 답을 없앤다
    ctx = fetch_live_context(db, agent_key)
    dev = read_dev_status()
    live = format_live_context(ctx, dev, agent_key)
    video_urls = extract_youtube_urls(body) if agent_key == "mark" else []
    # 이미 분석·정리한 영상이면 Gemini 영상 입력을 또 쓰지 않는다(중복 호출 방지)
    prev_analysis = find_previous_analysis(db, video_urls) if video_urls else None
    prompt = build_prompt(agent_key, message, history, live, video_urls or None)
    try:
        if prev_analysis:
            reply, model = format_prev_reply(prev_analysis), "cache:이전 분석(영상 ID 중복)"
            log("INFO", f"이미 분석한 영상 — Gemini 호출 건너뜀 "
                        f"({prev_analysis.get('video_id')}, {prev_analysis.get('source')})")
        elif agent_key == "mark" and video_urls:
            if recent_quota(state):  # 방금 한도에 걸렸으면 영상 호출을 건너뛰고 사실대로 답한다
                reply, model = QUOTA_NOTE, "gemini:quota(건너뜀)"
                log("WARN", "마크 영상 분석 — 무료 한도 대기 중이라 호출 건너뜀")
            else:
                reply, model = generate_mark(prompt, video_urls)
        else:
            reply, model = generate(agent_key, prompt)
    except QuotaBlocked as error:
        state["mark_quota_at"] = now_iso()
        reply, model = QUOTA_NOTE, "gemini:quota(한도)"
        log("WARN", f"마크 영상 분석 한도(429): {str(error)[:160]}")
    except Exception as error:
        log("ERROR", f"답장 생성 실패 {message['id'][:8]}: {error}")
        state.setdefault("retry", {})[message["id"]] = {
            "attempts": state.get("retry", {}).get(message["id"], {}).get("attempts", 0) + 1,
            "at": now_iso(),
        }
        return False

    reply = reply.strip()
    # 모델이 스스로 '#번호'를 적은 경우는 지운다 — 번호는 프로그램만 붙인다.
    reply = TASK_MARKER_RE.sub("", reply).strip()
    if len(reply) > 4000:
        reply = reply[:4000].rstrip() + " …"
    log("INFO", f"{AGENTS[agent_key]['name']} 답장({model}): {reply[:80]!r}")
    wants_task = (is_directive(body) and not is_status_check(body)
                  and not message.get("task_id") and not prev_analysis)
    if dry_run:
        shown = reply
        if wants_task:
            shown += "\n\n[지시 등록: #(dry-run)]"
        print(json.dumps({"agent": agent_key, "model": model, "directive": wants_task,
                          "live_ok": ctx.get("ok"), "live_error": ctx.get("error", ""),
                          "dev_ok": dev.get("ok"), "open_tasks": len(ctx.get("open") or []),
                          "video": video_urls, "reply": shown}, ensure_ascii=False, indent=1))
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
    task_note = ""
    new_task_id = ""
    if wants_task:  # 지시면 tasks 에 pending 1건 등록 → 답장 끝에 [지시 등록: #앞8자리]
        try:
            new_task_id = register_task(db, message, agent_key) or ""
            if new_task_id:
                # 영상 분석은 이 답장 하나로 끝난다 — '지시 등록' 표시는 붙이지 않고 아래에서 바로 닫는다.
                if not (agent_key == "mark" and video_urls):
                    task_note = f"\n\n[지시 등록: #{new_task_id[:8]}]"
                log("INFO", f"지시 등록 완료 #{new_task_id[:8]} (담당 {AGENTS[agent_key]['name']})")
        except Exception as error:
            log("WARN", f"지시 등록 실패 {message['id'][:8]}: {error}")
    reply = reply + task_note
    try:
        reply_id = insert_reply(db, agent_key, reply, message.get("task_id"), gem_tag(body))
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
    # 영상 분석 지시는 이 답장으로 끝났으니 tasks 에서도 바로 닫는다(중복·미완료 대기로 남기지 않는다)
    if new_task_id and agent_key == "mark" and video_urls:
        try:
            complete_task(db, new_task_id, message["id"], reply_id)
            log("INFO", f"영상 분석 지시 완료 처리 #{new_task_id[:8]}")
        except Exception as error:
            log("WARN", f"영상 분석 완료 처리 실패 #{new_task_id[:8]}: {error}")
    # 단계 표시([조사 완료] 등)가 있으면 다음 직원이 이어받는다(영상 링크는 마크→모아 2단계)
    # 이미 분석한 영상(prev_analysis)은 답장만 하고 릴레이를 열지 않는다 — 모아 정리도 이미 끝나 있다.
    if not prev_analysis and not model.startswith("gemini:quota"):
        try:
            hops = run_relay(db, message, agent_key, reply, state, video_urls or None)
            if hops:
                log("INFO", f"릴레이 {hops}단계 진행 — {message['id'][:8]}")
        except Exception as error:
            log("WARN", f"릴레이 실패(답장은 저장됨): {error}")
    retry = state.get("retry", {})
    retry.pop(message["id"], None)
    if retry:
        state["retry"] = retry
    else:
        state.pop("retry", None)
    return True


# ---------------------------------------------------------------- 모아·마크·그록 tasks 자동 접수·조사·보고
# public.tasks 에서 assignee 가 모아/마크/그록이고 status='pending' 인 지시 1건을 집어
#   [모아 접수] 메신저 알림 → Gemini 조사 보고서 → [모아 조사 보고] → completed
# 까지 워커가 스스로 처리한다. 전산(로기·코디) 지시는 rogi_runner.py 가 맡으므로 여기서는 건드리지 않는다.
TASK_ASSIGNEE_TO_AGENT = {"모아": "moa", "마크": "mark", "그록": "grok"}
TASK_ASSIGNEE_LIST_SQL = "('모아', '마크', '그록')"
TASK_POLL_INTERVAL = max(3, int(os.environ.get("TASK_POLL_INTERVAL", "5") or 5))
TASK_REPORT_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
TASK_REPORT_MAX_TOKENS = 2600
STANDING_TASK_RE = re.compile(
    r"상시|항상|계속|늘\s|유지\s*해\s*(?:주|보)|유지해|최신의?\s*상태|최신\s*유지|시기나?\s*유행|만료"
)
_task_poller: dict = {"thread": None, "last_check": 0.0}


def fetch_pending_task(db: DB) -> dict | None:
    """모아·마크·그록 담당 pending 지시 1건(먼저 들어온 것부터)."""
    sql = f"""
    select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from (
      select t.id::text as id, t.title, coalesce(t.description, '') as description,
             t.status, t.assignee, t.created_at::text as created_at
      from public.tasks t
      where t.status = 'pending' and t.assignee in {TASK_ASSIGNEE_LIST_SQL}
      order by t.created_at
      limit 1
    ) as x
    """
    rows = db.q(sql)
    data = rows[0]["rows"] if isinstance(rows, list) and rows else []
    items = [item for item in (data or []) if isinstance(item, dict)]
    return items[0] if items else None


def claim_task_for_report(db: DB, task: dict, agent_key: str) -> bool:
    """pending → in_progress 원자적 전환 + task_events 기록 (다른 워커가 먼저 잡으면 False)."""
    task_id = task.get("id") or ""
    sql = f"""
    with upd as (
      update public.tasks set status = 'in_progress', updated_at = now()
      where id = {lit(task_id)}::uuid and status = 'pending'
      returning id, assignee
    ),
    ev as (
      insert into public.task_events
        (task_id, event_type, from_status, to_status, actor_type, actor_id, details)
      select upd.id, 'status_changed', 'pending', 'in_progress', 'agent',
             (select id from public.agents where agent_key = {lit(agent_key)}),
             jsonb_build_object('source', 'messenger_worker', 'mode', 'task_poll',
                                'agent_key', {lit(agent_key)}, 'assignee', upd.assignee)
      from upd
      returning task_id
    )
    select id::text as id from upd
    """
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def set_task_status_event(db: DB, task_id: str, status: str, details: dict, agent_key: str,
                          from_status: str = "in_progress") -> None:
    """tasks 상태 전환 + task_events('status_changed') 기록."""
    sql = f"""
    with upd as (
      update public.tasks set status = {lit(status)}, updated_at = now()
      where id = {lit(task_id)}::uuid
      returning id
    ),
    ev as (
      insert into public.task_events
        (task_id, event_type, from_status, to_status, actor_type, actor_id, details)
      select upd.id, 'status_changed', {lit(from_status)}, {lit(status)}, 'agent',
             (select id from public.agents where agent_key = {lit(agent_key)}),
             {lit(json.dumps(details, ensure_ascii=False))}::jsonb
      from upd
      returning task_id
    )
    select task_id::text as id from ev
    """
    try:
        db.q(sql)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"지시 상태 기록 실패 {task_id[:8]} → {status}: {str(error)[:160]}")


def is_standing_task(task: dict) -> bool:
    """상시 유지·관리 지침 성격의 문구 건인가(일회성 조사가 아니라 운영안으로 정리)."""
    text = (task.get("title") or "") + " " + (task.get("description") or "")
    return bool(STANDING_TASK_RE.search(text))


def build_task_report_prompt(task: dict, agent_key: str) -> tuple[str, str]:
    """(system, user) — 지시서 1건에 대한 실무 조사 보고서 프롬프트."""
    agent = AGENTS[agent_key]
    now = datetime.now(KST)
    standing = is_standing_task(task)
    system = (
        f"너는 Lab Studio(1인 회사)의 사원 '{agent['name']}'이다. 담당: {agent['role']}.\n"
        "대표님이 public.tasks로 내린 업무 지시서 1건을 받아 '실무 조사 보고서'를 작성한다.\n"
        "규칙: ① 첫 줄에 결론을 한두 문장으로 쓴다. ② 확인한 사실과 추정을 구분하고, "
        "확실하지 않은 것은 '확인 필요'라고 쓴다(없는 이름·수치·URL을 지어내지 않는다). "
        "③ 0원·무료 대안을 먼저 제시하고 유료는 예상 비용을 원/달러 숫자로 적는다. "
        "④ 실행 순서와 검증 방법을 구체적으로 쓴다. ⑤ 한국어, 인사·서론 없이, 전체 3000자 이내. "
        "메신저에서 읽기 좋게 짧은 소제목(■)과 번호를 쓴다."
    )
    lines = [
        f"[지시서 #{str(task.get('id') or '')[:8]}]",
        f"제목: {task.get('title') or ''}",
        "내용:",
        (task.get("description") or "").strip() or "(내용 없음 — 제목만 보고 판단)",
        "",
        f"[지금 시각] {now.strftime('%Y-%m-%d %H:%M')} (KST)",
        "",
        "[우리 환경 — 확인된 사실]",
        "- Lab Studio: 대표님 1인 회사. 본업은 배달이고 수익 목표는 커머스(상품 판매)다. "
        "유튜브 6채널(벡터 라이더 랩·등대기지·쉼표의자리·쉼표 직구템·가끔,상추·눈깜빡)은 유입로다. "
        "원칙은 0원 또는 최저 비용·최고 효율이다.",
        "- 집 서버: 미니PC K-AUTO-OFFICE (Windows 11, Intel N150). 저장소 "
        "D:\\LabStudio\\projects\\lab-studio-messenger(통합 관제실·사내 메신저·워커), "
        "D:\\LabStudio\\projects\\rider-manager(Rider Log 웹앱).",
        "- 전산 실행기 rogi_runner.py: public.tasks의 로기·코디 pending 지시를 Aider/OpenCode CLI + "
        "git commit/push로 처리한다. 메신저 워커 messenger_worker.py가 모아·마크·그록 pending 지시를 "
        "자동 접수해 이 보고서를 작성한다.",
        "- 쓰는 AI: Gemini API 무료 티어(gemini-3.5-flash-lite 등), Groq(qwen3.8-27b·gpt-oss-120b), "
        "OpenRouter 유료 키 일부.",
    ]
    if standing:
        lines += [
            "",
            "[작성 지침 — 이 건은 상시 유지 지침 성격이다]",
            "일회성 조사 보고가 아니라 '한 번 정리해 두는 운영안'으로 쓴다:",
            "■ 한 줄 결론",
            "1. 유지 기준 (무엇을 최신으로 보는가)",
            "2. 갱신 주기와 담당",
            "3. 교체·폐기 규칙",
            "4. 실행 체크리스트",
            "지금 사내에 이 지침을 자동으로 돌리는 루틴이 있는지는 확인되지 않았으므로, "
            "필요하면 '주기 루틴 등록 필요'라고 분명히 밝힌다.",
        ]
    else:
        lines += [
            "",
            "[보고서 형식]",
            "■ 한 줄 결론",
            "1. 핵심 분석",
            "2. 실행안 (0원 우선 · 유료는 예상 비용)",
            "3. 주의할 점 / 확인 필요",
            "마지막 줄: 출처: (근거 URL이 있으면 적고, 없으면 '모델 지식 기반 — 현장 확인 필요')",
        ]
    return system, "\n".join(lines)


def call_gemini_report(model: str, persona: str, user_text: str,
                       search: bool = False) -> tuple[str, list[str]]:
    """조사 보고용 Gemini 호출 — 보고서 분량(maxOutputTokens 2600), 선택적으로 Google Search 그라운딩."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    payload = {
        "system_instruction": {"parts": [{"text": persona}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": TASK_REPORT_MAX_TOKENS},
    }
    if search:
        payload["tools"] = [{"google_search": {}}]
    data = http_json(url, payload, {}, timeout=150, retries=1)  # 한도 429 는 빨리 다음 후보로
    try:
        cand = data["candidates"][0]
        parts = cand.get("content", {}).get("parts", []) or []
        text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"gemini 응답 형식 이상: {str(data)[:200]}")
    if not text.strip():
        raise RuntimeError("gemini 빈 응답")
    sources: list[str] = []
    if search:
        meta = cand.get("groundingMetadata") or {}
        for chunk in meta.get("groundingChunks") or []:
            web = (chunk or {}).get("web") or {}
            uri = str(web.get("uri") or "").strip()
            if uri and uri not in sources:
                sources.append(uri)
    return text.strip(), sources


def generate_task_report(task: dict, agent_key: str) -> tuple[str, str, list[str]]:
    """(보고서 본문, 모델 라벨, 출처 URL 목록). 그라운딩 → Gemini 무료 모델 순차 → Groq 폴백."""
    persona, prompt = build_task_report_prompt(task, agent_key)
    errors: list[str] = []
    # 1) Google Search 그라운딩 — 되면 실제 출처가 붙는다(무료 한도 소진 시 빠르게 건너뜀)
    try:
        text, sources = call_gemini_report(TASK_REPORT_MODELS[0], persona, prompt, search=True)
        return text, f"gemini:{TASK_REPORT_MODELS[0]}+search", sources
    except Exception as error:  # noqa: BLE001
        errors.append(f"search → {str(error)[:100]}")
        log("WARN", f"지시 조사 검색 그라운딩 실패({agent_key}): {str(error)[:120]}")
    # 2) 일반 Gemini 모델 순차
    for model in TASK_REPORT_MODELS:
        try:
            text, _ = call_gemini_report(model, persona, prompt, search=False)
            return text, f"gemini:{model}", []
        except Exception as error:  # noqa: BLE001
            errors.append(f"{model} → {str(error)[:100]}")
            log("WARN", f"지시 조사 모델 실패 {agent_key}/{model}: {str(error)[:120]}")
    # 3) Groq 마지막 폴백
    try:
        groq_label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
        text = call_groq(persona, prompt)
        if text and text.strip():
            return text.strip(), f"groq:{groq_label}", []
    except Exception as error:  # noqa: BLE001
        errors.append(f"groq → {str(error)[:100]}")
    raise RuntimeError("모든 조사 모델 실패: " + " | ".join(errors))


def format_task_report_message(task: dict, agent_name: str, text: str, model: str,
                               sources: list[str]) -> str:
    """메신저 본문 — `[모아 조사 보고] #앞8자리 제목` + 보고서(≤ 9,500자)."""
    title = re.sub(r"\s+", " ", (task.get("title") or "")).strip()[:120]
    header = f"[{agent_name} 조사 보고] #{str(task.get('id') or '')[:8]} {title}"
    body = (text or "").strip()
    src_line = ""
    if sources:
        src_line = "\n\n출처: " + " · ".join(sources[:5])
    footer = f"\n\n— {agent_name} · {model}"
    budget = 9500 - len(header) - len(footer) - len(src_line) - 8
    if len(body) > budget:
        body = body[:max(200, budget)].rstrip() + " …"
    return header + "\n\n" + body + src_line + footer


def process_claimed_task(db: DB, task: dict, agent_key: str) -> None:
    """이미 in_progress 로 잡은 지시 1건 — 조사 보고서 생성 → 메신저 보고 → completed."""
    task_id = str(task.get("id") or "")
    agent_name = AGENTS[agent_key]["name"]
    title = (task.get("title") or "").strip()
    try:
        text, model, sources = generate_task_report(task, agent_key)
        body = format_task_report_message(task, agent_name, text, model, sources)
        reply_id = insert_reply(db, agent_key, body, task_id)
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
        set_task_status_event(db, task_id, "completed", {
            "source": "messenger_worker", "mode": "task_poll", "agent_key": agent_key,
            "model": model, "sources": sources[:5], "summary": first_line,
            "standing": is_standing_task(task), "reply_id": reply_id,
        }, agent_key)
        touch_agent(db, agent_key, "idle", f"지시 조사 보고 완료 — #{task_id[:8]} ({model})")
        log("INFO", f"[{agent_name}] 지시 보고 완료 #{task_id[:8]} — {model}, {len(body)}자")
    except Exception as error:  # noqa: BLE001 - 실패해도 on_hold 로 남기고 다음 지시로 넘어간다
        reason = str(error)[:300]
        log("ERROR", f"[{agent_name}] 지시 조사 실패 #{task_id[:8]}: {reason}")
        try:
            insert_reply(db, agent_key,
                         f"[{agent_name} 조사 보고] #{task_id[:8]} {title[:80]}\n\n"
                         f"조사를 끝내지 못했습니다 — {reason}", task_id)
        except Exception as msg_error:  # noqa: BLE001
            log("WARN", f"[{agent_name}] 실패 알림 저장 실패 #{task_id[:8]}: {str(msg_error)[:120]}")
        set_task_status_event(db, task_id, "on_hold", {
            "source": "messenger_worker", "mode": "task_poll", "agent_key": agent_key,
            "reason": reason,
        }, agent_key)
        touch_agent(db, agent_key, "idle", f"지시 조사 실패 — #{task_id[:8]}")


def _start_task_research(db: DB, task: dict, agent_key: str) -> None:
    """접수 → [모아 접수] 메신저 → 백그라운드 조사 스레드."""
    task_id = str(task.get("id") or "")
    agent_name = AGENTS[agent_key]["name"]
    title = re.sub(r"\s+", " ", (task.get("title") or "")).strip()
    try:
        insert_reply(db, agent_key,
                     f"[{agent_name} 접수] #{task_id[:8]} {title[:120]} — 조사를 시작합니다.", task_id)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[{agent_name}] 접수 메시지 저장 실패 #{task_id[:8]}: {str(error)[:120]}")
    touch_agent(db, agent_key, "working", f"지시 조사 중 — #{task_id[:8]} {title[:40]}")
    log("INFO", f"[{agent_name}] 지시 접수 #{task_id[:8]} → 조사 시작: {title[:70]}")

    def _run() -> None:
        try:
            process_claimed_task(db, task, agent_key)
        except Exception as error:  # noqa: BLE001 - 스레드 밖으로 예외를 흘리지 않는다
            log("ERROR", f"지시 조사 스레드 오류 #{task_id[:8]}: {str(error)[:200]}")
        finally:
            _task_poller["thread"] = None

    thread = threading.Thread(target=_run, name=f"task_poll_{task_id[:8]}", daemon=True)
    _task_poller["thread"] = thread
    thread.start()


def poll_pending_tasks(db: DB, state: dict | None = None) -> int:
    """메인 루프에서 매 주기 호출 — 모아·마크·그록 pending 1건을 접수하고 조사는 스레드로 돌린다."""
    thread = _task_poller.get("thread")
    if thread is not None and thread.is_alive():
        return 0
    now = time.time()
    if now - float(_task_poller.get("last_check") or 0) < TASK_POLL_INTERVAL:
        return 0
    _task_poller["last_check"] = now
    try:
        task = fetch_pending_task(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"지시 폴러 조회 실패: {str(error)[:160]}")
        return 0
    if not task:
        return 0
    agent_key = TASK_ASSIGNEE_TO_AGENT.get((task.get("assignee") or "").strip())
    if not agent_key:
        return 0
    if not claim_task_for_report(db, task, agent_key):
        return 0
    _start_task_research(db, task, agent_key)
    return 1


def run_pending_task_once(db: DB) -> str:
    """--task-once: 대기 지시 1건을 지금 동기로 끝까지 처리한다(수동 점검·시험용)."""
    task = fetch_pending_task(db)
    if not task:
        return "none"
    agent_key = TASK_ASSIGNEE_TO_AGENT.get((task.get("assignee") or "").strip())
    if not agent_key:
        return "none"
    if not claim_task_for_report(db, task, agent_key):
        return "skipped"
    task_id = str(task.get("id") or "")
    agent_name = AGENTS[agent_key]["name"]
    title = re.sub(r"\s+", " ", (task.get("title") or "")).strip()
    try:
        insert_reply(db, agent_key,
                     f"[{agent_name} 접수] #{task_id[:8]} {title[:120]} — 조사를 시작합니다.", task_id)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[{agent_name}] 접수 메시지 저장 실패 #{task_id[:8]}: {str(error)[:120]}")
    touch_agent(db, agent_key, "working", f"지시 조사 중 — #{task_id[:8]} {title[:40]}")
    process_claimed_task(db, task, agent_key)
    return "done"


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
    parser.add_argument("--no-rogi", action="store_true",
                        help="로기 자동개발 실행기(rogi_runner)를 붙이지 않는다")
    parser.add_argument("--rogi-interval", type=int,
                        default=int(os.environ.get("ROGI_INTERVAL", DEFAULT_ROGI_INTERVAL)),
                        help="로기 자동개발 점검 주기(초)")
    parser.add_argument("--rogi-once", action="store_true",
                        help="--once 와 함께 쓸 때 로기 지시 1건만 점검한다")
    parser.add_argument("--deploy-check", action="store_true",
                        help="public.lab_deploy 와 로컬 파일 해시만 비교하고 종료")
    parser.add_argument("--sync-deploy", action="store_true",
                        help="지금 한 번 자동 배포를 강제로 돌리고 종료")
    parser.add_argument("--traffic-check", action="store_true",
                        help="트래픽·클릭 집계 연동 점검 (traffic_diagnostics.py)")
    parser.add_argument("--task-once", action="store_true",
                        help="모아·마크·그록 pending 지시 1건을 동기로 조사·보고하고 종료")
    args = parser.parse_args()

    ref = os.environ.get("LAB_REF", DEFAULT_REF).strip()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")

    db = DB(ref, token)
    state = read_state()
    log("INFO", f"워커 시작 — ref={ref} interval={args.interval}s once={args.once} dry={args.dry_run} "
                f"cursor={state.get('cursor', '(없음=지금부터)')}")

    if args.deploy_check:
        print(json.dumps(deploy_report(db), ensure_ascii=False, indent=1))
        return
    if args.sync_deploy:
        state["deploy_checked_at"] = 0
        print("sync_deploy:", sync_deploy_files(db, state))
        return
    if args.traffic_check:
        try:
            import traffic_diagnostics
            report = traffic_diagnostics.run_diagnostics(
                type("Args", (), {"all": True, "infocreate": False, "channels": False,
                                  "coupang_ali": False, "sns": False, "output": str(traffic_diagnostics.REPORT_PATH)})()
            )
            print(json.dumps(report, ensure_ascii=False, indent=1))
        except Exception as error:
            log("ERROR", f"트래픽 점검 실패: {error}")
        return
    if args.task_once:
        print("task_once:", run_pending_task_once(db))
        return

    if args.once or args.dry_run:
        poll_once(db, args, state)
        if args.rogi_once and not args.dry_run and not args.no_rogi:
            try:
                import rogi_runner
                result = rogi_runner.check_once(db=db)
                log("INFO", f"로기 자동개발 점검 — {result}")
            except Exception as error:
                log("WARN", f"로기 자동개발 점검 실패: {error}")
        log("INFO", "한 번 실행 완료")
        return

    acquire_lock()
    if not args.no_rogi:  # 로기 자동개발 실행기를 같은 프로세스의 백그라운드 스레드로 붙인다
        try:
            import rogi_runner
            rogi_runner.start_loop(db, args.rogi_interval)
            log("INFO", f"로기 자동개발 실행기 연결 — {args.rogi_interval}s 간격")
        except Exception as error:
            log("WARN", f"로기 자동개발 실행기를 붙이지 못했습니다(답장은 계속): {error}")
    try:
        backoff = 0
        while True:
            try:
                poll_once(db, args, state)
                backoff = 0
                if not args.once and not args.dry_run:
                    poll_pending_tasks(db)  # 모아·마크·그록 pending 지시 자동 접수·조사·보고
                    sync_deploy_files(db, state)
                    send_heartbeat(db, state)
                    run_ops_queue(db, state)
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


