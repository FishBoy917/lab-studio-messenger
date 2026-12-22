# -*- coding: utf-8 -*-
"""mw_task_report.py — 지시 1건의 실무 조사 보고서 생성·저장·상태 전환.

연결: mw_tasks(process_claimed_task) · mw_gemini(call_gemini_report) · mw_messages
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime

from mw_config import AGENTS
from mw_core import DB, KST, lit, log
from mw_gemini import TASK_REPORT_MODELS, call_gemini_report, call_grok, call_groq, gemini_key, grok_model
from mw_messages import insert_reply, touch_agent
from mw_websearch import clean_query, format_search_context, query_from_text, search_and_fetch

STANDING_TASK_RE = re.compile(
    r"상시|항상|계속|늘\s|유지\s*해\s*(?:주|보)|유지해|최신의?\s*상태|최신\s*유지|시기나?\s*유행|만료"
)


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
        "규칙: ① 첫 줄에 결론을 한두 문장으로 쓴다. ② 확인한 사실과 추정을 구분한다. "
        "사실·숫자·URL·제품 스펙은 맨 아래 [웹 검색 결과]·[확인한 페이지 본문]에 실제로 있는 내용만 쓰고, "
        "거기에 없는 값은 절대 짐작하거나 지어내지 말고 '이번에 확인하지 못함(이유)'이라고 쓴다. "
        "없는 이름·수치·URL을 지어내지 않는다. "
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
        "유튜브 6채널(벡터 라이더 랩·등대지기·쉼표의자리·쉼표 직구템·가끔,상추·눈깜빡)은 유입로다. "
        "원칙은 0원 또는 최저 비용·최고 효율이다.",
        "- 신원: 대표님 = 강병호 대표님. 루다 = Lab Studio 비서실장(대표님을 보좌하는 피클 AI 비서) — "
        "'Ruda'·'AI 자동화 도구' 등으로 추측하거나 다른 이름으로 적지 않는다. "
        "직원 = 모아(콘텐츠·리서치), 마크(영상 검수·분석), 로기(전산·개발), 그록(해외 AI·트렌드), 코디(전산·프론트), 토리(IoT·대기).",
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
            "마지막 줄: 출처: (위 [웹 검색 결과]에 있는 URL만 적어라. 확인한 출처가 없으면 '출처: 없음(직접 확인 불가)'이라고 적어라)",
        ]
    return system, "\n".join(lines)


def _task_search_queries(task: dict) -> list[str]:
    """조사 지시서 → 웹 검색어 후보(구체 → 단순). 2026-12-22 G-2."""
    title = re.sub(r"^\s*[\[【(][^\]】)]*[\]】)]\s*", "", task.get("title") or "")
    desc_lines = (task.get("description") or "").strip().splitlines()
    desc = desc_lines[0] if desc_lines else ""
    cands = [query_from_text(title, 40), clean_query(title, 60), clean_query(desc, 60), clean_query(title, 24)]
    out: list[str] = []
    for q in cands:
        if q and len(q) >= 2 and q not in out:
            out.append(q)
    return out[:3]


def generate_task_report(task: dict, agent_key: str) -> tuple[str, str, list[str]]:
    """(보고서 본문, 모델 라벨, 출처 URL 목록).
    2026-12-22 G-2: 무료 웹 검색(Naver HTML)으로 실제 근거를 먼저 모아 프롬프트에 넣는다.
    출처는 실제 검색 결과 URL만. 검색 근거가 0건이면 completed 금지(raise → on_hold)."""
    persona, prompt = build_task_report_prompt(task, agent_key)
    if agent_key in ("moa", "mark") and "드라이브" in ((task.get("title") or "") + " " + (task.get("description") or "")):
        try:
            from mw_gdrive import list_files
            files = list_files(limit=30)
            lines = ["", "[구글 드라이브 최근 파일 목록]"]
            for item in files[:30]:
                lines.append("- " + str(item.get("name") or "(이름 없음)") + " (수정 " + str(item.get("modifiedTime") or "")[:10] + ")")
            prompt = prompt + "\n".join(lines)
        except Exception as error:
            log("WARN", f"모아 드라이브 목록 조회 실패: {error}")
    # 1) 무료 웹 검색(Naver HTML) — 쿼리 후보를 차례로 시도(결과 있으면 멈춤)
    results: list[dict] = []
    pages: list[tuple[str, str]] = []
    used_query = ""
    for query in _task_search_queries(task):
        try:
            results, pages = search_and_fetch(query, max_results=6, fetch_top=2, max_chars=2500)
        except Exception as error:  # noqa: BLE001
            results, pages = [], []
            log("WARN", f"지시 조사 웹 검색 오류({agent_key}) {query!r}: {str(error)[:120]}")
        if results:
            used_query = query
            break
    task["_search_meta"] = {"query": used_query, "engine": (results[0].get("engine") if results else ""),
                            "result_count": len(results), "pages_fetched": len(pages)}
    if not results:
        raise RuntimeError("웹 검색 근거 0건 — 직접 확인 불가(검색 결과가 없습니다)")
    sources = [str(r.get("url") or "") for r in results if r.get("url")]
    prompt = prompt + "\n" + format_search_context(used_query, results, pages)
    errors: list[str] = []
    if agent_key == "grok":
        try:
            text = call_grok(persona, prompt)
            if text and text.strip():
                return text.strip(), f"openrouter:{grok_model()}+웹검색", sources
        except Exception as error:  # noqa: BLE001
            errors.append(f"grok → {str(error)[:100]}")
            log("WARN", f"지시 조사 그록 실패 {agent_key}: {str(error)[:120]}")
        try:
            groq_label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
            text = call_groq(persona, prompt)
            if text and text.strip():
                return text.strip(), f"groq:{groq_label}+웹검색", sources
        except Exception as error:  # noqa: BLE001
            errors.append(f"groq → {str(error)[:100]}")
    # 2) Gemini 무료 모델 순차 — 검색 결과를 프롬프트에 넣은 일반 호출(그라운딩 429 경로 제거)
    for model in TASK_REPORT_MODELS:
        try:
            text, _ = call_gemini_report(model, persona, prompt, search=False, key=gemini_key(agent_key))
            return text, f"gemini:{model}+웹검색", sources
        except Exception as error:  # noqa: BLE001
            errors.append(f"{model} → {str(error)[:100]}")
            log("WARN", f"지시 조사 모델 실패 {agent_key}/{model}: {str(error)[:120]}")
    # 3) Groq 마지막 폴백
    if agent_key != "grok":
        try:
            groq_label = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
            text = call_groq(persona, prompt)
            if text and text.strip():
                return text.strip(), f"groq:{groq_label}+웹검색", sources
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
    footer = ""
    budget = 9500 - len(header) - len(footer) - len(src_line) - 8
    if len(body) > budget:
        body = body[:max(200, budget)].rstrip() + " …"
    return header + "\n\n" + body + src_line + footer


def process_claimed_task(db: DB, task: dict, agent_key: str) -> None:
    """이미 in_progress 로 잡은 지시 1건 — 조사 보고서 생성 → 메신저 보고 → completed."""
    if agent_key == "moa":
        from mw_sourcing_agent import is_sourcing_task, run_sourcing_task
        if is_sourcing_task(task):
            from mw_cabinet import cabinet_mode
            if cabinet_mode():
                # 자체 소싱 비활성 — 태스크를 on_hold 로 남기고 조사 보고로 넘기지 않는다
                task_id = str(task.get("id") or "")
                try:
                    set_task_status_event(db, task_id, "on_hold", {
                        "source": "messenger_worker", "mode": "task_poll", "agent_key": agent_key,
                        "reason": "cabinet_mode — 자체 소싱 비활성(캐비넷 출고 사용)"}, agent_key)
                    touch_agent(db, agent_key, "idle", "자체 소싱 비활성(캐비넷 모드)")
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"자체 소싱 비활성 처리 실패 {task_id[:8]}: {str(error)[:140]}")
                return
            return run_sourcing_task(db, task, agent_key)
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
            "search": task.get("_search_meta") or {},
            "model": model, "sources": sources[:5], "summary": first_line,
            "standing": is_standing_task(task), "reply_id": reply_id,
        }, agent_key)
        touch_agent(db, agent_key, "idle", "조사 보고 완료")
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
        touch_agent(db, agent_key, "idle", "조사 실패 — 다시 확인 필요")
