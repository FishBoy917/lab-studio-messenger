# -*- coding: utf-8 -*-
"""mw_broadcast.py — '전 직원' 호출 처리(네 명이 각자 1~2줄 상태만 답한다).

연결: mw_handle(handle → handle_broadcast) · mw_context · mw_prompts · mw_relay
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from mw_core import DB, KST, MAX_BODY, log
from mw_config import AGENTS, TASK_MARKER_RE
from mw_context import fetch_live_context, format_live_context, read_dev_status
from mw_directive import BROADCAST_MAX_CHARS, BROADCAST_ORDER, STATUS_NOTE_NOISE_RE, gem_tag
from mw_messages import claim_message, insert_reply, touch_agent
from mw_prompts import generate
from mw_relay import RELAY_MARKERS_RE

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
