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
from mw_gemini import call_gemini, gemini_key

GEMINI_MODEL = "gemini-3.5-flash-lite"  # 무료 모델

def _gemini(persona: str, prompt: str, role: str = "moa") -> dict | None:
    """Gemini 호출 후 JSON 파싱. 실패 시 None 반환."""
    try:
        text = call_gemini(GEMINI_MODEL, persona, prompt, key=gemini_key(role))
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
    out = _gemini(persona, prompt, role) or {"error": role + " 분석 실패"}
    hit = _banned_hit(out)
    if hit:
        again = _gemini(persona, prompt + "\n이전 출력에 금지 목록(" + ", ".join(hit[:5]) + ")이 겹쳤다. 금지 목록에 없는 새 액션만 다시 JSON 하나로.", role)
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
    # 1. 업로드 기록 조인 → 모아·마크 독립 호출(금지 목록 겹침 시 1회 재생성)
    joined = _join_assets(db, evict)
    moa = _ask_evict(db, evict, joined, "moa")
    mark = _ask_evict(db, evict, joined, "mark")

    # 2. 공통 신규 액션 합치기(중복 제거·최대 3)
    merged = _merge_new_actions(moa, mark)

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
            pv = next((x for x in (moa.get("per_video") or []) if isinstance(x, dict) and x.get("id") == v.get("id")), None) \
                or next((x for x in (mark.get("per_video") or []) if isinstance(x, dict) and x.get("id") == v.get("id")), {}) or {}
            main_label = str(pv.get("diagnosis") or "자료 없음").replace("|", "/")[:60]
            improve_label = str(merged[0] if merged else "신규 개선안 없음").replace("|", "/")[:80]
            f.write(f"| {v['channel']} | {v['title'][:40].replace('|', '/')} | {v['id']} | {v['published']} | {v['views']} | {status} | {main_label} | {improve_label} |\n")
        
        f.write("\n## ② 영상별 진단 (모아·마크)\n")
        for who_label, a in (("모아(운영·기획)", moa), ("마크(검수·분석)", mark)):
            f.write(f"### {who_label}\n")
            for pv in (a.get("per_video") or []):
                if isinstance(pv, dict):
                    f.write(f"- {str(pv.get('title') or pv.get('id') or '')[:60]} ({pv.get('views')}회·{pv.get('duration_sec')}초): {pv.get('diagnosis') or '자료 없음'}\n")
            acts = [x for x in (a.get("new_actions") or []) if isinstance(x, dict)]
            for na in acts:
                f.write(f"- 신규 개선안 [{na.get('channel_or_scope') or ''}] {na.get('action') or ''} — {na.get('why_new') or ''} (근거: {na.get('evidence') or ''})\n")
            if not acts:
                f.write("- 신규 개선안 없음\n")
            if a.get("already_applied_skipped"):
                f.write("- 제외(이미 반영): " + " / ".join(str(x) for x in (a.get("already_applied_skipped") or []))[:200] + "\n")
        f.write("\n## ③ 공통 신규 액션\n")
        f.write(("- " + "\n- ".join(merged[:3]) + "\n") if merged else "- 신규 개선안 없음\n")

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

    # 5. 요약 생성 — 영상별 진단 + 신규 액션
    per_video = [x for x in ((moa.get("per_video") or []) + (mark.get("per_video") or [])) if isinstance(x, dict)][:20]
    new_actions = [x for x in ((moa.get("new_actions") or []) + (mark.get("new_actions") or [])) if isinstance(x, dict)][:4]
    summary = ("퇴출 진단: " + " / ".join(f"{str(x.get('title') or x.get('id') or '')[:30]}: {str(x.get('diagnosis') or '')[:40]}" for x in per_video[:4])
               + (" → 신규 액션: " + "; ".join(str(a.get("action") or "")[:50] for a in new_actions[:2]) if new_actions else " → 신규 개선안 없음"))
    return {
        "ok": True,
        "report_path": str(report_path),
        "summary": summary[:400],
        "meeting_path": str(meeting_path),
        "moa": moa,
        "mark": mark,
        "merged": merged,
        "per_video": per_video,
        "new_actions": new_actions
    }

# ---------------------------------------------------------------- 2026-12-23: 퇴출 영상 뮤즈 평가 인계 ([MUSE_EVICT])
_EVICT_TASK_TAG = "[MUSE_EVICT]"


def _evict_diag_map(review: dict) -> dict:
    """review(moa·mark per_video) → {video_id: {"moa":..., "mark":...}}."""
    out: dict = {}
    if not isinstance(review, dict):
        return out
    for who in ("moa", "mark"):
        agent = review.get(who) if isinstance(review.get(who), dict) else {}
        for pv in (agent.get("per_video") or []):
            if not isinstance(pv, dict):
                continue
            vid = str(pv.get("id") or pv.get("video_id") or "")
            if not vid:
                continue
            slot = out.setdefault(vid, {"moa": "", "mark": ""})
            slot[who] = str(pv.get("diagnosis") or "")[:300]
    return out


def _evict_ok_map(evicted: list) -> dict:
    out = {}
    for e in evicted or []:
        if isinstance(e, dict) and e.get("id"):
            out[str(e.get("id"))] = bool(e.get("ok"))
    return out


def enqueue_evict_eval(db, now, run_date: str, *, evict: list, evicted: list, review: dict | None = None) -> dict:
    """[MUSE_EVICT] 퇴출 평가 태스크 1행 — 퇴출 ≥1 & EVICT_FEEDBACK_ENABLED=1 · run_date 멱등(상태 무관).

    - 멱등: 같은 run_date 의 [MUSE_EVICT] 행이 이미 있으면(상태와 무관) 다시 넣지 않는다(description 공백 없는 JSON).
    - 실패(DB 오류)는 호출자(handle_ledger)가 try/except 로 잡아 WARN — 정리 흐름은 정상 완료.
    """
    try:
        import mw_channel_guidance as G
    except Exception:  # noqa: BLE001
        G = None
    if G is not None:
        try:
            on = G.enabled()
        except Exception:  # noqa: BLE001
            on = False
    else:
        on = str(os.environ.get("EVICT_FEEDBACK_ENABLED", "0") or "").strip().lower() in ("1", "true", "yes", "on")
    if not on:
        return {"ok": False, "skipped": "disabled"}
    evict = list(evict or [])
    if not evict:
        return {"ok": False, "skipped": "no_evict"}
    rd = str(run_date or "")
    # 멱등 — 상태 조건 없음(pending·in_progress·completed·rejected 전부) · 공백 없는 JSON 검색
    try:
        ex = db.q("select id::text as id from public.tasks where assignee='모아' and description like '%[MUSE_EVICT]%' "
                  "and description like " + lit('%"run_date":"' + rd + '"%') + " limit 1")
    except Exception:  # noqa: BLE001
        ex = []
    if isinstance(ex, list) and ex and isinstance(ex[0], dict) and ex[0].get("id"):
        return {"ok": True, "skipped": "exists", "task_id": str(ex[0]["id"])}

    targets = evict[:5]
    joined = _join_assets(db, targets)
    ok_map = _evict_ok_map(evicted)
    diag = _evict_diag_map(review or {})
    evicted_payload, channels = [], []
    for v in targets:
        vid = str(v.get("id") or "")
        ch_key = str(v.get("channel_key") or v.get("channel") or "")
        ch_name = str(v.get("channel") or v.get("channel_key") or "")
        if ch_key and ch_key not in channels:
            channels.append(ch_key)
        d = diag.get(vid) or {}
        evicted_payload.append({
            "video_id": vid, "channel": ch_key, "channel_name": ch_name,
            "title": str(v.get("title") or "")[:120], "views": int(v.get("views") or 0),
            "duration_sec": int(v.get("duration_sec") or 0),
            "published": str(v.get("published") or ""), "d3": str(v.get("d3") or ""),
            "evicted_ok": bool(ok_map.get(vid)),
            "joined": joined.get(vid) or {},
            "diagnosis": {"moa": str(d.get("moa") or ""), "mark": str(d.get("mark") or "")},
        })
    candidates = [str(x) for x in ((review or {}).get("merged") or [])][:3]
    active_guidance = {}
    for ch_key in channels:
        row = None
        if G is not None:
            try:
                row = G.active(db, ch_key)
            except Exception:  # noqa: BLE001
                row = None
        if isinstance(row, dict) and row:
            active_guidance[ch_key] = {
                "version": int(row.get("version") or 0),
                "applied_at": str(row.get("applied_at") or "")[:10],
                "items": [{"scope": str(it.get("scope") or ""), "action": str(it.get("action") or "")[:120]}
                          for it in (row.get("items") or []) if isinstance(it, dict)],
            }
        else:
            active_guidance[ch_key] = {"version": 0, "items": []}
    payload = {"run_date": rd, "evicted": evicted_payload, "candidates": candidates, "active_guidance": active_guidance}
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))   # 공백 없는 직렬화(멱등 LIKE 의존)
    names = list(dict.fromkeys([e["channel_name"] for e in evicted_payload if e.get("channel_name")]))
    title = f"[퇴출 평가] {rd} — D+3 퇴출 {len(evicted_payload)}편 ({', '.join(names)[:60]})"[:180]
    desc = ("[퇴출 영상 뮤즈 평가 — " + rd + " D+3 자동 정리 (집 서버 워커)]\n"
            "[MUSE_EVICT] " + payload_json)
    rows = db.q(
        "insert into public.tasks (title, description, status, assignee, created_by) values ("
        + lit(title) + ", " + lit(desc) + ", 'pending', '모아', "
        "(select representative_user_id from app_private.settings where singleton)) returning id::text as id")
    task_id = str(rows[0]["id"]) if isinstance(rows, list) and rows and isinstance(rows[0], dict) else ""
    if task_id:
        try:
            db.q("insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details) values ("
                 + lit(task_id) + "::uuid, 'created', null, 'pending', 'system', "
                 + lit(json.dumps({"source": "handle_ledger", "mode": "muse_evict", "run_date": rd},
                                  ensure_ascii=False)) + "::jsonb)")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"퇴출 평가 task_events 기록 실패: {str(error)[:120]}")
    return {"ok": True, "task_id": task_id, "run_date": rd, "channels": channels}
