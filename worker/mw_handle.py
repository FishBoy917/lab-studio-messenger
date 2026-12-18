# -*- coding: utf-8 -*-
"""mw_handle.py — 대표 글 1건 처리(라우팅 → 프롬프트 → 답장 저장 → 지시 등록 → 릴레이).

연결: messenger_worker.poll_once(handle) · mw_broadcast · mw_relay · mw_directive · mw_prompts
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from mw_broadcast import handle_broadcast
from mw_config import AGENTS, TASK_MARKER_RE
from mw_context import fetch_live_context, format_live_context, read_dev_status
from mw_core import DB, KST, lit, log, now_iso, parse_ts
from mw_directive import (
    complete_task, gem_tag, is_broadcast, is_directive, is_status_check, pick_agent, register_task,
)
from mw_gemini import MARK_COOLDOWN_MIN, QUOTA_NOTE, QuotaBlocked
from mw_messages import claim_message, fetch_history, insert_reply, touch_agent
from mw_prompts import build_prompt, generate, generate_mark
from mw_relay import run_relay
from mw_youtube import extract_youtube_urls, find_previous_analysis, format_prev_reply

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
    # 답장 직전 실시간 현황 주입 — Gems 개인 대화에는 사무실 DB/IoT 현황을 넣지 않는다
    if gem_tag(body):
        live = ""
        ctx, dev = {}, {}  # Gems 대화에는 사무실 DB/IoT 현황을 넣지 않는다
    else:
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
                  and not message.get("task_id") and not prev_analysis and not gem_tag(body))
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
