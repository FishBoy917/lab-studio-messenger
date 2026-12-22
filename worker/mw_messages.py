# -*- coding: utf-8 -*-
"""mw_messages.py — public.messages 읽기/쓰기·답장 중복 방지(worker_claims)·직원 상태 갱신.

연결: mw_handle · mw_relay · mw_broadcast · mw_tasks · mw_task_report
"""
from __future__ import annotations

from mw_core import HISTORY_MESSAGES, DB, lit, log

_TOUCH_LAST: dict = {}  # 상태·메모 중복 생략을 위한 마지막 값 캐시

import re

def clean_status_note(note: str) -> str:
    """직원 상태 문구 정리 — 모델명·해시·토큰·시각 제거 후 앞 20자만 남김.
    ① 괄호 안 gemini·opencode·groq·aider·프리랜서·deepseek 모델명 제거
    ② #해시 6~10자리 제거
    ③ 7~8자리 영문·숫자 커밋 해시 제거
    ④ 영문 토큰 제거
    ⑤ HH:MM 시각 제거
    ⑥ 공백·기호 정리 후 앞 20자만 남기고 비면 '대기 중' 반환
    """
    if not note:
        return "대기 중"
    s = str(note)
    # ① 모델명 제거
    for _ in range(3):
        s = re.sub(r'\s*\([^()]*(gemini|opencode|groq|aider|프리랜서|deepseek)[^()]*\)', '', s)
    # ② #해시 제거
    s = re.sub(r'#[a-f0-9]{6,10}', '', s)
    # ③ 커밋 해시 제거
    s = re.sub(r'\b[a-f0-9]{7,8}\b', '', s)
    # ④ 영문 토큰 제거
    s = re.sub(r'\b[a-z]{20,}\b', '', s)
    # ⑤ 시각 제거
    s = re.sub(r'\d{1,2}:\d{2}', '', s)
    # ⑥ 공백·기호 정리
    s = re.sub(r'\s+', ' ', s)
    s = re.sub(r'[^\w\s가-힣]', '', s).strip()
    return s[:20] or "대기 중"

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


def fetch_history(db: DB, before: str, limit: int = HISTORY_MESSAGES,
                  task_id: str | None = None, gem: str = "") -> list[dict]:
    """같은 방의 직전 대화를 시간순으로 — 답장 프롬프트의 [사내 메신저 최근 대화].

    2026-12-22 방 필터 누락 보완: 예전에는 방 구분 없이 전체 최근 8건을 읽어서, 바쁜 시간에는
    다른 지시 방·Gems 메시지가 밀려 들어와 직전 대화가 잘렸다(보이스탭 1차 질문 → '이건 …' 후속 글).
      · task_id 있음  → 그 지시 방(task_id 일치)만
      · task_id 없음  → 전체 채널(task_id is null)만, 💎 Gems 문답은 제외
      · gem(💎 이름표) → 같은 Gems 문답(같은 머리표)만
    """
    if gem:
        room = f"and msg.task_id is null and msg.body like {lit(gem + '%')}"
    elif task_id:
        room = f"and msg.task_id = {lit(task_id)}::uuid"
    else:
        room = "and msg.task_id is null and msg.body !~ '^\\s*\\[💎'"
    sql = f"""
    select coalesce(json_agg(row_to_json(m) order by m.created_at), '[]'::json) as rows from (
      select msg.sender_type, left(msg.body, 400) as body,
             coalesce(ag.display_name, '') as sender_name, msg.created_at::text as created_at
      from public.messages as msg
      left join public.agents as ag on ag.id = msg.sender_id
      where msg.created_at < {lit(before)}::timestamptz
        {room}
      order by msg.created_at desc, msg.id desc
      limit {int(limit)}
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
    note = clean_status_note(note)
    sig = (str(status), note[:200])
    if _TOUCH_LAST.get(agent_key) == sig:   # 현재 상태·메모가 같으면 쓰기 생략
        return
    sql = (
        "update public.agents set "
        f"status = {lit(status)}, status_note = {lit(note[:200])}, "
        f"status_at = now(), last_seen_at = now() where agent_key = {lit(agent_key)}"
    )
    try:
        db.q(sql)
        _TOUCH_LAST[agent_key] = sig
    except Exception as error:
        log("WARN", f"직원 상태 갱신 실패 {agent_key}: {error}")


def release_claim(db: DB, message_id: str) -> None:
    """답장을 끝내지 못했을 때 선점(worker_claims)을 풀어 다음 주기에 다시 시도하게 한다."""
    try:
        db.q(f"delete from public.worker_claims where message_id = {lit(message_id)}::uuid")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"claim 해제 실패 {message_id[:8]}: {str(error)[:120]}")


def claim_and_touch(db: DB, message_id: str, agent_key: str, host: str, note: str = "") -> bool:
    """답장 선점 + 직원 상태(working) 를 SQL 1회(CTE)로 — Management API 왕복 절감."""
    note = clean_status_note(note) if note else note
    sql = f"""
    with ins as (
      insert into public.worker_claims (message_id, agent_key, host)
      values ({lit(message_id)}::uuid, {lit(agent_key)}, {lit(host)})
      on conflict (message_id) do nothing
      returning message_id
    ), upd as (
      update public.agents set status = 'working', status_note = {lit(note[:200])},
             status_at = now(), last_seen_at = now()
      where agent_key = {lit(agent_key)} and exists (select 1 from ins)
    )
    select message_id::text as id from ins
    """
    try:
        rows = db.q(sql)
    except Exception as error:
        log("WARN", f"claim 실패(이번엔 답하지 않음) {message_id[:8]}: {error}")
        return False
    return bool(isinstance(rows, list) and rows)


def insert_reply_and_touch(db: DB, agent_key: str, body: str, task_id, gem: str = "",
                           note: str = "") -> str:
    """답장 INSERT + 직원 상태(idle) 를 SQL 1회(CTE)로. 답장 id 를 돌려준다."""
    note = clean_status_note(note) if note else note
    if gem:  # 💎 Gems 답장 — 질문과 같은 머리표를 붙여야 일반 메신저 피드에서 걸러진다
        body = f"{gem} {body}"
    sql = f"""
    with ins as (
      insert into public.messages (task_id, sender_type, sender_id, body)
      values ({lit(task_id) + '::uuid' if task_id else 'null'}, 'agent',
              (select id from public.agents where agent_key = {lit(agent_key)}),
              {lit(body)})
      returning id
    ), upd as (
      update public.agents set status = 'idle', status_note = {lit(note[:200])},
             status_at = now(), last_seen_at = now()
      where agent_key = {lit(agent_key)} and exists (select 1 from ins)
    )
    select id::text as id from ins
    """
    rows = db.q(sql)
    if isinstance(rows, list) and rows:
        return rows[0].get("id", "")
    return ""
