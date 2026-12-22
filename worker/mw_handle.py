# -*- coding: utf-8 -*-
"""mw_handle.py — 대표 글 1건 처리(라우팅 → 프롬프트 → 답장 저장 → 지시 등록 → 릴레이).

연결: messenger_worker.poll_once(handle) · mw_broadcast · mw_relay · mw_directive · mw_prompts

2026-12-19 개편 (대표님 지시 #56594 — 응답 속도):
  - 답장 선점(claim)을 모델 호출 '앞'으로 옮기고, 조회 2종(히스토리·현황)과 병렬로 돌린다.
  - claim + 직원상태(working), 답장 INSERT + 직원상태(idle) 를 각각 SQL 1회(CTE)로 합친다
    (Management API 왕복 4회 → 2회, 답장 후 저장 지연 3~4초 → 1초 안팎).
  - 현황 블록은 needs_live_context(body) 가 참일 때만 조회한다(일반 질문·Gems 대화는 생략).
  - 릴레이(run_relay)는 답장을 저장한 뒤 백그라운드 스레드로 넘겨 다음 대표 글 폴링을 막지 않는다.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from mw_broadcast import handle_broadcast
from mw_config import AGENTS, TASK_MARKER_RE
from mw_context import fetch_live_context, format_live_context, needs_live_context, read_dev_status
from mw_core import DB, KST, log, now_iso, parse_ts
from mw_directive import (
    complete_task, gem_tag, is_broadcast, is_directive, is_status_check, pick_agent, register_task,
)
from mw_gemini import MARK_COOLDOWN_MIN, QUOTA_NOTE, QuotaBlocked
from mw_messages import claim_and_touch, fetch_history, insert_reply_and_touch, release_claim
from mw_prompts import build_prompt, generate, generate_mark
from mw_relay import launch_relay
from mw_youtube import extract_youtube_urls, find_previous_analysis, format_prev_reply
from mw_websearch import (
    contextual_query, format_search_context, needs_web_lookup, query_from_text, search_and_fetch,
)
from mw_gdrive import list_files, DriveError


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


def _host_name() -> str:
    if os.environ.get("COMPUTERNAME"):
        return os.environ["COMPUTERNAME"]
    if hasattr(os, "uname"):
        return os.uname().nodename
    return "unknown"


def handle(db: DB, message: dict, state: dict, dry_run: bool) -> bool:
    body = (message.get("body") or "").strip()
    if not body:
        return True
    if is_broadcast(body):  # 전 직원 호출 — 네 명이 각자 상태만 답한다(지시 등록·릴레이 없음)
        return handle_broadcast(db, message, state, dry_run)
    agent_key, reason = pick_agent(body)
    log("INFO", f"새 글 {message['id'][:8]} → {AGENTS[agent_key]['name']} ({reason}): {body[:60]!r}")
    gem = gem_tag(body)
    # 현황 블록은 현황 질문(진행·대기·지시·순위 등)일 때만 읽는다 — Gems 개인 대화에는 넣지 않는다.
    use_live = (not gem) and needs_live_context(body)
    
    # 마크·모아에게 드라이브 조사 요청이 있으면 파일 목록 조회
    drive_files = []
    if agent_key in ("mark", "moa") and ("[드라이브 조사]" in body or "구글 드라이브" in body or "드라이브 조사" in body):
        try:
            drive_files = list_files(limit=30)
        except Exception as error:
            log("WARN", f"Drive 목록 조회 실패: {error}")

    def _load_history():
        # 2026-12-22: 같은 방(task_id 일치, 없으면 전체 채널 · Gems 는 같은 머리표끼리)의 직전 대화만.
        if message.get("_no_history"):
            return []
        return fetch_history(db, message["created_at"], task_id=message.get("task_id"), gem=gem)

    def _load_ctx():
        if not use_live:
            return {}, {}
        return fetch_live_context(db, agent_key), read_dev_status()

    if dry_run:
        history = _load_history()
        ctx, dev = _load_ctx()
    else:
        # 조회 2종(히스토리·현황)과 답장 선점(claim)을 병렬로 — 모델 호출 전에 선점해서
        # 이미 다른 워커가 답한 글이면 모델 호출 자체를 하지 않는다(중복 LLM 호출 방지).
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_history = pool.submit(_load_history)
            fut_ctx = pool.submit(_load_ctx)
            claimed = claim_and_touch(db, message["id"], agent_key, _host_name(),
                                      f"메신저 답장 작성 — {datetime.now(KST):%H:%M}")
        history = fut_history.result()
        ctx, dev = fut_ctx.result()
        if not claimed:
            log("INFO", f"이미 다른 워커가 답한 글 — 건너뜀 {message['id'][:8]}")
            return True
    live = format_live_context(ctx, dev, agent_key) if use_live else ""
    video_urls = extract_youtube_urls(body) if agent_key == "mark" else []
    # 이미 분석·정리한 영상이면 Gemini 영상 입력을 또 쓰지 않는다(중복 호출 방지)
    prev_analysis = find_previous_analysis(db, video_urls) if video_urls else None
    # 2026-12-22 G-6: 사실·조사 질문이면 실제 웹 검색 결과를 프롬프트에 붙인다(추측 차단)
    web_ctx = ""
    context_topic = ""
    if (not gem and agent_key in ("moa", "mark", "grok") and not video_urls and not prev_analysis
            and needs_web_lookup(body)):
        try:
            # 2026-12-22: '이건·그거·방금·위 내용' 처럼 직전 대화를 가리키거나 주제어가 없으면
            # 같은 방의 직전 대표님 글에서 검색어를 이어받는다(보이스탭 → '이건 …' 후속 글 버그).
            wq = contextual_query(body, history)
            if wq != query_from_text(body):
                context_topic = wq
            wres, wpages = search_and_fetch(wq, max_results=5, fetch_top=1, max_chars=1500)
            web_ctx = format_search_context(wq, wres, wpages)
            log("INFO", f"메신저 웹 검색 {agent_key}: {wq!r} → {len(wres)}건"
                        + (f" (직전 대화 주제 '{context_topic}' 이어받음)" if context_topic else ""))
        except Exception as error:  # noqa: BLE001
            log("WARN", f"메신저 웹 검색 실패 {agent_key}: {str(error)[:120]}")
    # 드라이브 파일 목록·웹 검색 결과가 있으면 프롬프트에 추가
    extra = {}
    if drive_files:
        extra["drive_files"] = drive_files
    if web_ctx:
        extra["web_search"] = web_ctx
    if context_topic:
        extra["context_topic"] = context_topic
    extra = extra or None
    try:
        prompt = build_prompt(agent_key, message, history, live, video_urls or None, extra)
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
        if not dry_run:
            release_claim(db, message["id"])  # 선점을 풀어 다음 주기에 다시 시도한다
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
                  and not message.get("task_id") and not prev_analysis and not gem)
    if dry_run:
        shown = reply
        if wants_task:
            shown += "\n\n[지시 등록: #(dry-run)]"
        print(json.dumps({"agent": agent_key, "model": model, "directive": wants_task,
                          "live_used": use_live, "live_ok": ctx.get("ok") if use_live else None,
                          "live_error": ctx.get("error", ""), "dev_ok": dev.get("ok"),
                          "open_tasks": len(ctx.get("open") or []),
                          "video": video_urls, "reply": shown}, ensure_ascii=False, indent=1))
        return True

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
        reply_id = insert_reply_and_touch(
            db, agent_key, reply, message.get("task_id"), gem,
            f"메신저 답장 완료 — {datetime.now(KST):%H:%M} ({model})")
    except Exception as error:
        log("ERROR", f"답장 INSERT 실패 {message['id'][:8]}: {error}")
        release_claim(db, message["id"])  # 다음 주기에 다시 시도할 수 있게 잡아 둔 표시를 푼다
        state.setdefault("retry", {})[message["id"]] = {
            "attempts": state.get("retry", {}).get(message["id"], {}).get("attempts", 0) + 1,
            "at": now_iso(),
        }
        return False
    log("INFO", f"답장 저장 완료 {reply_id[:8] if reply_id else '(id 없음)'}")
    # 영상 분석 지시는 이 답장으로 끝났으니 tasks 에서도 바로 닫는다(중복·미완료 대기로 남기지 않는다)
    if new_task_id and agent_key == "mark" and video_urls:
        try:
            complete_task(db, new_task_id, message["id"], reply_id)
            log("INFO", f"영상 분석 지시 완료 처리 #{new_task_id[:8]}")
        except Exception as error:
            log("WARN", f"영상 분석 완료 처리 실패 #{new_task_id[:8]}: {error}")
    # 단계 표시([조사 완료] 등)가 있으면 다음 직원이 이어받는다(영상 링크는 마크→모아 2단계).
    # 답장 저장 뒤이므로 백그라운드 스레드로 넘긴다 — 릴레이가 다음 대표 글 폴링을 막지 않는다.
    if not prev_analysis and not model.startswith("gemini:quota"):
        try:
            launch_relay(db, message, agent_key, reply, state, video_urls or None)
        except Exception as error:
            log("WARN", f"릴레이 시작 실패(답장은 저장됨): {error}")
    retry = state.get("retry", {})
    retry.pop(message["id"], None)
    if retry:
        state["retry"] = retry
    else:
        state.pop("retry", None)
    return True
