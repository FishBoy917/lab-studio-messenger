# -*- coding: utf-8 -*-
"""mw_context.py — 답장 직전에 읽는 실시간 현황(tasks·channel_counts·agents·dev-status).

연결: mw_handle(handle) · mw_broadcast(handle_broadcast)
"""
from __future__ import annotations

import json

from mw_core import DB, DEV_STATUS_PATH, KST, lit, log, parse_ts
from mw_config import AGENTS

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
