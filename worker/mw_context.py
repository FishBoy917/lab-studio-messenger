# -*- coding: utf-8 -*-
"""mw_context.py — 답장 직전에 읽는 실시간 현황(tasks·agents·dev-status).

연결: mw_handle(handle) · mw_broadcast(handle_broadcast)

2026-12-19 개편 (대표님 지시 #56594):
  - 전역 합계 통계(전체 N건·완료 N건)·담당 전체 건수·완료된 과거 건 목록·제휴 카운트를
    답장 컨텍스트에서 뺐다 — 모델이 일반 질문에도 "메신저 지시 208건 중 완료 184건…"
    "모아 담당 72건 중 완료된 #27ed0080…" 같은 쓸데없는 문구를 붙이던 원인이었다.
  - 현황 블록은 답장에 꼭 필요한 값만 담는다: 담당 미완료(pending/in_progress) 건과
    사유가 있는 보류 건, 직원 상태 한 줄. 로기 작업지시서(dev-status.json)는 로기 답장에만.
  - 현황 질문(진행·대기·지시·순위·현황 등)일 때만 조회한다 — needs_live_context().
"""
from __future__ import annotations

import json
import re

from mw_core import DB, DEV_STATUS_PATH, KST, lit, log, parse_ts
from mw_config import AGENTS

# ---------------------------------------------------------------- 실시간 현황
# 답장 직전에 읽는 값 — 필요한 것만 추린다(전체 건수·완료 목록·카운트 없음).
LIVE_CONTEXT_SQL_TMPL = """
select json_build_object(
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
      limit 3) h),
  'agents', (select coalesce(json_agg(row_to_json(a) order by a.agent_key), '[]'::json) from (
      select agent_key, display_name, status, coalesce(status_note, '') as status_note
      from public.agents where enabled) a)
) as ctx
"""

# 현황 질문 판별 — 진행·대기·지시·순위·업무 흐름처럼 '지금 현황'을 묻는 글에만 컨텍스트를 읽는다.
LIVE_CONTEXT_RE = re.compile(
    r"현황|진행|대기|지시|순위|작업\s*지시|업무\s*흐름|흐름|상태|보고|접수|어디까지|"
    r"뭐\s*하고|뭐하는|무엇을\s*하고|몇\s*건|몇\s*개|건수|목록|계획|일정|과제|태스크|task|관제실|"
    r"dev[-_\s]?status|확인\s*(?:했|해\s*줘|해\s*주|해\s*봐|좀)|확인해\s*봐|진행\s*상황",
    re.I,
)


def needs_live_context(body: str) -> bool:
    """이 글의 답장에 '지금 실제 현황' 블록이 필요한가(현황 질문일 때만)."""
    return bool(LIVE_CONTEXT_RE.search(body or ""))


def fetch_live_context(db: DB, agent_key: str = "") -> dict:
    """public.tasks(담당 미완료·보류) · agents 를 한 번에 읽는다(실패해도 답장은 계속)."""
    who = AGENTS.get(agent_key, {}).get("name", "") if agent_key else ""
    ctx = {"ok": False, "error": "", "open": [], "held": [], "agents": [], "assignee": who}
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
    """프롬프트에 넣을 '지금 실제 현황' 블록 — 담당 미완료 건만, 통계·과거 완료 목록 없이."""
    who = ctx.get("assignee") or AGENTS.get(agent_key, {}).get("name", "")
    lines = ["[지금 실제 현황 — 답장 직전에 프로그램이 직접 읽은 값]"]
    if not ctx.get("ok"):
        lines.append("- 이번에는 현황 조회에 실패했다. 진행을 물으면 '지금 조회가 안 돼 확인 후 알려드리겠다'고 답한다.")
        return "\n".join(lines)
    open_rows = ctx.get("open") or []
    if open_rows:
        lines.append(f"- {who} 담당 미완료 건:")
        for row in open_rows:
            lines.append(f"  · #{row.get('code')} [{STATUS_KR.get(row.get('status'), row.get('status'))}] "
                         f"{row.get('title')}")
    else:
        lines.append(f"- {who} 담당 미완료 건: 없음")
    held_rows = ctx.get("held") or []
    if held_rows:
        lines.append("- 보류(자동개발이 멈춘 건) — 이유는 프로그램이 기록한 마지막 사유다:")
        for row in held_rows:
            lines.append(f"  · #{row.get('code')} {row.get('title')} — 이유: {row.get('reason') or '사유 미기록'}")
    agents = ctx.get("agents") or []
    if agents:
        bits = []
        for row in agents:
            st = {"working": "작업중", "always": "가동", "offline": "대기(중단)", "idle": "대기"}
            note = (row.get("status_note") or "").strip()
            bits.append(f"{row.get('display_name')}={st.get(row.get('status'), row.get('status'))}"
                        + (f"({note[:60]})" if note else ""))
        lines.append("- 직원 상태: " + " · ".join(bits))
    if agent_key == "rogi" and dev.get("ok"):
        # 로기의 공식 작업지시서 = 이 대기 목록. 순위는 파일 순서 그대로다(회사·수익화 먼저, 개인 뒤).
        lines.append(f"- 로기 공식 작업지시서(dev-status.json, 갱신 {dev.get('updated', '')}) 대기 목록 "
                     f"(위에서부터 우선순위, 상위 10건):")
        for idx, item in enumerate(dev.get("pending", []), start=1):
            lines.append(f"  {idx}. {item.get('code')} {str(item.get('name') or '')[:60]}")
        lines.append("  (이 목록이 로기의 공식 작업지시서다. 경로는 "
                     "D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json — "
                     "'작업지시서 확인했나요?'에는 경로·번호를 되묻지 말고 위 대기 1~3순위 코드·이름으로 답한다.)")
    lines.append("- 이 블록에 있는 것만 '기록에 있다'고 말한다. 없는 일은 '지금 목록에서는 확인되지 않는다'고 말한다.")
    lines.append("- 노션 문서 본문·상태창 내용은 이 워커가 읽지 못한다(위 목록이 전부다).")
    return "\n".join(lines)
