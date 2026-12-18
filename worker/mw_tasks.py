# -*- coding: utf-8 -*-
"""mw_tasks.py — 모아·마크·그록 pending 지시 폴러(접수 → 백그라운드 조사 스레드).

연결: 메인 루프(main → poll_pending_tasks / --task-once → run_pending_task_once) · mw_task_report
"""
from __future__ import annotations

import os
import re
import threading
import time

from mw_config import AGENTS
from mw_core import DB, lit, log
from mw_messages import insert_reply, touch_agent
from mw_task_report import process_claimed_task

TASK_ASSIGNEE_TO_AGENT = {"모아": "moa", "마크": "mark", "그록": "grok"}
TASK_ASSIGNEE_LIST_SQL = "('모아', '마크', '그록')"
TASK_POLL_INTERVAL = max(3, int(os.environ.get("TASK_POLL_INTERVAL", "5") or 5))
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
