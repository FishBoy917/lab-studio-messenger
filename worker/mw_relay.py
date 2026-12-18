# -*- coding: utf-8 -*-
"""mw_relay.py — 직원 릴레이 파이프라인(단계 표시 → 다음 직원 이어받기).

연결: mw_handle(run_relay) · mw_broadcast(RELAY_MARKERS_RE) · mw_prompts(generate) · mw_youtube(append_moa_brief)
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime

from mw_core import DB, KST, STATE_LOCK, log, write_state
from mw_config import AGENTS, TASK_MARKER_RE
from mw_directive import gem_tag
from mw_messages import insert_reply, touch_agent
from mw_prompts import generate
from mw_youtube import append_moa_brief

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
        with STATE_LOCK:
            hops_map = dict(state.get("relay") or {})
            hops_map[message["id"]] = given
            state["relay"] = dict(list(hops_map.items())[-200:])
            write_state(state)
    return made


def launch_relay(db: DB, message: dict, agent_key: str, reply: str, state: dict,
                 video_urls: list[str] | None = None) -> threading.Thread:
    """답장 저장 뒤 릴레이를 백그라운드 스레드로 넘긴다 — 다음 대표 글 폴링을 막지 않는다."""
    def _run() -> None:
        try:
            hops = run_relay(db, message, agent_key, reply, state, video_urls or None)
            if hops:
                log("INFO", f"릴레이 {hops}단계 진행 — {message['id'][:8]}")
        except Exception as error:  # noqa: BLE001 - 스레드 밖으로 예외를 흘리지 않는다
            log("WARN", f"릴레이 실패(답장은 저장됨): {error}")

    thread = threading.Thread(target=_run, name=f"relay_{message['id'][:8]}", daemon=True)
    with _relay_lock:
        _relay_threads.append(thread)
    thread.start()
    return thread


_relay_lock = threading.Lock()
_relay_threads: list[threading.Thread] = []


def wait_relays(timeout: float = 15.0) -> None:
    """--once 모드처럼 프로세스가 곧 종료될 때 — 남은 릴레이 스레드를 제한 시간만큼 기다린다."""
    deadline = time.monotonic() + timeout
    with _relay_lock:
        threads = list(_relay_threads)
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)
    with _relay_lock:
        _relay_threads[:] = [t for t in _relay_threads if t.is_alive()]
