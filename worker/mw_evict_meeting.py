# -*- coding: utf-8 -*-
"""mw_evict_meeting.py — 퇴출 영상 원인 분석 및 내부 전략 회의 + 고정 보고서 생성.

주요 기능:
- run_evict_review(): 퇴출 영상 분석을 위해 모아(소싱·기획)와 마크(QM·영상분석)에게 독립적으로 LLM 호출
- 고정 보고서 생성(ledger-report-<date>.md)
- 회의 결과 요약 저장(ledger-meeting-<date>.json)

연결 지점:
- mw_routine_handlers.handle_ledger()에서 호출 (퇴출 영상 1건 이상일 때만)
- mw_gemini.call_gemini() 사용 (무료 모델)
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from mw_core import KST, REPO_ROOT, WORKSPACE_DIR, lit, log

ROUTINE_DIR = WORKSPACE_DIR / "routines"
from mw_gemini import call_gemini

GEMINI_MODEL = "gemini-3.5-flash-lite"  # 무료 모델

def _gemini(persona: str, prompt: str) -> dict | None:
    """Gemini 호출 후 JSON 파싱. 실패 시 None 반환."""
    try:
        text = call_gemini(GEMINI_MODEL, persona, prompt)
        if not text:
            return None
        # 첫 { ... 마지막 } 추출
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1:
            return None
        return json.loads(text[start:end+1])
    except Exception:  # noqa: BLE001
        return None

# ---------------------------------------------------------------- 2026-12-21 v2: 원론 금지·영상별 진단·신규 액션
BANNED_ACTIONS = (
    "초반 3초 훅", "3초 훅", "후킹 문구", "첫 3초", "초반 3초", "첫 2~3초", "호기심 훅", "정답 직전 컷",
    "롱테일 키워드", "태그 및 제목", "태그·제목", "제목 재설정", "키워드 재정렬", "대중성 높은", "생활 밀착형 키워드",
    "범용성 높은", "타겟 관심사 제품군", "관심사에 맞는 제품군", "F6", "레고훅", "BGM 톤", "구체 수치", "실물 이미지", "원가", "QM 톤",
)


def _banned_hit(agent_out) -> list:
    """에이전트 출력(new_actions·improvements)에 금지 목록 키워드가 하나라도 겹치면 그 목록(단순 in 검사)."""
    if not isinstance(agent_out, dict):
        return []
    txt = json.dumps(agent_out.get("new_actions") or agent_out.get("improvements") or [], ensure_ascii=False)
    return [w for w in BANNED_ACTIONS if w in txt]


def _join_assets(db, evict: list) -> dict:
    """퇴출 영상별 업로드 기록 조인 — mp4_reviews(업로드 ID 매칭). 없으면 None('자료 없음')."""
    joined = {}
    for v in evict[:20]:
        vid = str(v.get("id") or "")
        got = None
        try:
            rows = db.q("select meta::text as meta from public.mp4_reviews where upload_video_id = " + lit(vid) + " limit 1")
            if isinstance(rows, list) and rows:
                m = json.loads(rows[0].get("meta") or "{}")
                m = m if isinstance(m, dict) else {}
                got = {k: m.get(k) for k in ("topic", "memo", "link", "format_version", "mark_summary", "script") if m.get(k)}
                imgs = [str((i or {}).get("credit") or (i or {}).get("source") or "")[:60]
                        for i in (m.get("images") or [])[:4] if isinstance(i, dict)]
                if imgs:
                    got["images"] = imgs
                got = got or None
        except Exception:  # noqa: BLE001
            got = None
        joined[vid] = got
    return joined


def _ask_evict(db, evict: list, joined: dict, role: str) -> dict:
    """영상별 실측 수치 + 조인 자료로 모아·마크 각각 호출. 금지 목록 겹치면 1회 재생성."""
    lines = []
    for v in evict[:20]:
        lines.append(f"- [{v.get('channel')}] {v.get('title')} ({v.get('id')}) · {v.get('views')}회 · {v.get('duration_sec')}초 · 게시 {v.get('published')} · D+3 {v.get('d3')}")
        ex = joined.get(str(v.get("id") or ""))
        lines.append("  조인 자료: " + (json.dumps(ex, ensure_ascii=False)[:420] if ex else "자료 없음(업로드 기록 미매칭 — 추정 금지)"))
    who = "모아(운영·기획·소싱 관점)" if role == "moa" else "마크(검수·분석·편집 관점)"
    persona = f"당신은 Lab Studio의 퇴출 영상 분석 담당 '{who}'다. 실측 수치와 조인 자료만 근거로 진단과 새 액션만 낸다. 추측하지 않는다."
    prompt = ("퇴출 영상 실측:\n" + "\n".join(lines) + "\n\n"
              "이미 제작·소싱 파이프라인에 반영된 항목(금지 목록 — 개선안에 쓰지 말 것): " + ", ".join(BANNED_ACTIONS[:15]) + " 등\n"
              "요구: 1) per_video: 영상마다 id, title, views, duration_sec, diagnosis(왜 클릭·시청이 안 나왔는지 1~2줄; 조인 자료 없으면 정확히 '자료 없음', 추정 금지)\n"
              "2) new_actions: 금지 목록에 없는 실행 가능한 새 개선 액션 1~2개만 [{channel_or_scope, action, why_new, evidence}]. 없으면 [] (억지로 만들지 않음)\n"
              "3) already_applied_skipped: 금지 목록 때문에 제외한 개선안 이름 배열\n"
              "JSON 하나만 출력: {\"per_video\":[{\"id\":\"\",\"title\":\"\",\"views\":0,\"duration_sec\":0,\"diagnosis\":\"\"}],\"new_actions\":[{\"channel_or_scope\":\"\",\"action\":\"\",\"why_new\":\"\",\"evidence\":\"\"}],\"already_applied_skipped\":[\"\"]}")
    out = _gemini(persona, prompt) or {"error": role + " 분석 실패"}
    hit = _banned_hit(out)
    if hit:
        again = _gemini(persona, prompt + "\n이전 출력에 금지 목록(" + ", ".join(hit[:5]) + ")이 겹쳤다. 금지 목록에 없는 새 액션만 다시 JSON 하나로.")
        if isinstance(again, dict):
            out = again
            out["already_applied_skipped"] = list(dict.fromkeys(list(out.get("already_applied_skipped") or []) + hit))
    return out


def _merge_new_actions(moa: dict, mark: dict) -> list:
    """두 사람의 new_actions 를 공통 개선 목록(문자열)으로 합친다(중복 제거, 최대 3)."""
    merged = []
    for a in (moa or {}, mark or {}):
        for item in (a.get("new_actions") or []):
            text = str((item or {}).get("action") if isinstance(item, dict) else item or "").strip()
            if text and text not in merged and not any(w in text for w in BANNED_ACTIONS):
                merged.append(text)
    return merged[:3]


def run_evict_review(db, now: datetime, run_date: str, *, videos: list, evict: list, 
                    evicted: list, total: int, survive: int, watch: int) -> dict:
    """퇴출 영상 원인 분석 및 내부 전략 회의 실행 + 보고서 생성.
    
    Args:
        db: DB 연결
        now: 현재 시각(KST)
        run_date: 실행 날짜 (YYYY-MM-DD)
        videos: 전체 영상 목록
        evict: 퇴출 판정 영상 목록
        evicted: 비공개 처리 결과 목록
        total: 전체 영상 수
        survive: 생존 영상 수 
        watch: 관찰중 영상 수
    
    Returns:
        {"ok": bool, "report_path": str, "summary": str, "meeting_path": str,
         "moa": dict, "mark": dict, "merged": list}
    """
    # 1. 모아(소싱·기획)와 마크(QM·영상분석)에게 독립적으로 LLM 호출
    evict_list = "\n".join(
        f"- [{v['channel']}] {v['title']} ({v['id']}) · {v['views']}회"
        for v in evict[:20]  # 최대 20건
    )
    
    moa_prompt = f"""퇴출된 영상 목록:
{evict_list}

원인 분류 체계: [소싱 문제 / 훅·대본 문제 / 영상 퀄리티·편집 문제 / 타겟·키워드 미스]
주 원인 1개와 비중(%), 개선 방향 3줄을 JSON으로 출력:
{{
  "causes": [{{"type": "...", "pct": n}}],
  "main_cause": "...",
  "improvements": ["...", "...", "..."]
}}"""
    moa = _gemini(
        "당신은 Lab Studio 쇼핑 소싱·기획 담당 모아다. 퇴출된 영상 목록만 보고 소싱·기획 관점의 원인과 다음 제작 개선 방향을 정한다.",
        moa_prompt
    ) or {"error": "모아 분석 실패"}

    mark_prompt = f"""퇴출된 영상 목록:
{evict_list}

원인 분류 체계: [소싱 문제 / 훅·대본 문제 / 영상 퀄리티·편집 문제 / 타겟·키워드 미스]
주 원인 1개와 비중(%), 개선 방향 3줄을 JSON으로 출력:
{{
  "causes": [{{"type": "...", "pct": n}}],
  "main_cause": "...",
  "improvements": ["...", "...", "..."]
}}"""
    mark = _gemini(
        "당신은 Lab Studio QM·영상분석 담당 마크다. 퇴출된 영상 목록만 보고 훅·대본·영상 퀄리티·편집 관점의 원인과 개선 방향을 정한다.",
        mark_prompt
    ) or {"error": "마크 분석 실패"}

    # 2. 공통 개선점 3줄 생성 (간단히 합침)
    merged = []
    if moa.get("improvements"):
        merged.append(moa["improvements"][0])
    if mark.get("improvements"):    
        merged.append(mark["improvements"][0])
    if len(merged) < 3 and moa.get("improvements") and len(moa["improvements"]) > 1:
        merged.append(moa["improvements"][1])
    if len(merged) < 3 and mark.get("improvements") and len(mark["improvements"]) > 1:
        merged.append(mark["improvements"][1])
    merged = merged[:3]

    # 3. 고정 보고서 생성
    report_path = ROUTINE_DIR / f"ledger-report-{run_date}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(f"# D+3 자동 퇴출 리포트 — {run_date}\n\n")
        f.write("## ① 결과 (수집·비공개 처리 현황)\n")
        f.write(f"- 요약: 공개 {total} · 퇴출 {len(evict)} · 생존 {survive} · 관찰중 {watch} · 비공개 성공 {len([e for e in evicted if e.get('ok')])} · 실패 {len([e for e in evicted if not e.get('ok') and not str(e.get('error') or '').startswith('skip_')])}\n\n")
        f.write("| 채널 | 제목 | 영상ID | 게시일 | 조회수 | 비공개 처리 | 원인 분류 | 개선 방향 |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        
        for v in evict:
            e = next((x for x in evicted if x.get("id") == v["id"]), {})
            status = "✅ 비공개" if e.get("ok") else ("⚠ 실패(" + (e.get("error") or "?") + ")" if not str(e.get("error") or "").startswith("skip_") else "– 제외(" + (e.get("error") or "?") + ")")
            # 기본값 설정 (파이프 문자 이스케이프 처리)
            main_label = str(moa.get("main_cause") or mark.get("main_cause") or "미상").replace("|", "/")[:60]
            improve_label = str((merged[0] if merged else (moa.get("improvements") or mark.get("improvements") or ["미상"])[0])).replace("|", "/")[:80]
            f.write(f"| {v['channel']} | {v['title'][:40].replace('|', '/')} | {v['id']} | {v['published']} | {v['views']} | {status} | {main_label} | {improve_label} |\n")
        
        f.write("\n## ② 원인 — 퇴출 영상 원인 분석 및 내부 전략 회의\n")
        if moa.get("main_cause"):
            f.write(f"- 모아(소싱·기획): {moa['main_cause']} / {' '.join(moa.get('improvements', [])[:2])}\n")
        if mark.get("main_cause"):
            f.write(f"- 마크(QM·영상분석): {mark['main_cause']} / {' '.join(mark.get('improvements', [])[:2])}\n")
        f.write("- 공통 개선점 3줄:\n")
        for i, item in enumerate(merged[:3], 1):
            f.write(f"  {i}. {item}\n")
        
        f.write("\n## ③ 다음 액션\n")
        f.write("- " + "\n- ".join(merged[:3]) + "\n")

    # 4. 회의 결과 저장
    meeting_path = ROUTINE_DIR / f"ledger-meeting-{run_date}.json"
    meeting_data = {
        "at": now.isoformat(),
        "evict": [v["id"] for v in evict],
        "moa": moa,
        "mark": mark,
        "merged": merged
    }
    with open(meeting_path, "w", encoding="utf-8") as f:
        json.dump(meeting_data, f, ensure_ascii=False, indent=2)

    # 5. 요약 생성
    summary = f"퇴출 분석: 모아-{moa.get('main_cause', '?')}, 마크-{mark.get('main_cause', '?')} → {' '.join(merged[:2])}"
    
    return {
        "ok": True,
        "report_path": str(report_path),
        "summary": summary,
        "meeting_path": str(meeting_path),
        "moa": moa,
        "mark": mark,
        "merged": merged
    }
