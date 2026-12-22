# -*- coding: utf-8 -*-
"""mw_prompts.py — 답장 프롬프트 생성과 모델 선택(generate·generate_mark).

연결: mw_handle · mw_relay · mw_broadcast
"""
from __future__ import annotations

from datetime import datetime

from mw_core import KST, MAX_BODY, log
from mw_config import AGENTS, MOA_LARGE, SYSTEM_RULES
from mw_gemini import GROQ_MODEL, QuotaBlocked, call_gemini, call_gemini_video, call_grok, call_groq, gemini_key, grok_model
from mw_youtube import youtube_meta

# ---------------------------------------------------------------- 프롬프트
def build_prompt(agent_key: str, message: dict, history: list[dict],
                 live: str = "", video_urls: list[str] | None = None,
                 extra: dict | None = None) -> str:
    agent = AGENTS[agent_key]
    lines = [f"너의 이름: {agent['name']} / 담당: {agent['role']}"]
    now = datetime.now(KST)
    lines.append(f"지금 시각: {now.strftime('%Y-%m-%d %H:%M')} (KST)")
    lines.append("")
    if history:
        lines.append("[사내 메신저 최근 대화 — 같은 방의 직전 대화]")
        for item in history:
            who = "대표님" if item.get("sender_type") == "representative" else item.get("sender_name") or "직원"
            body = (item.get("body") or "").replace("\n", " ")
            lines.append(f"- {who}: {body[:300]}")
        lines.append("- 지금 글이 '이건·그거·방금·위 내용'처럼 직전 대화를 가리키면 위 대화의 주제를 그대로 "
                     "이어받아 해석한다. 직전 대화를 무시하고 다른 주제·다른 채널로 받아치지 않는다.")
        topic = (extra or {}).get("context_topic") or ""
        if topic:
            lines.append(f"- 직전 대화에서 이어받은 주제: {topic}")
        lines.append("")
    lines.append("[확인된 사실]")
    lines.append("- 2026-12-17 밤부터 이 사내 메신저에서 모아·로기·그록·토리 방이 프로그램 워커로 연결되어, "
                 "대표님이 글을 남기면 담당 직원이 직접 답장을 남긴다.")
    lines.append("- 지금은 미니PC(K-Auto-Office) 상시 워커가 1~2초마다 새 글을 확인한다. "
                 "그 워커가 멈춘 동안은 5분 감시가 대신 답하므로 그때는 답장이 몇 분 늦을 수 있다. "
                 "응답 속도를 물으면 이대로 솔직하게 답한다.")
    lines.append("- 대표님 글이 실행·개발·제작·조사 지시로 판단되면 워커가 public.tasks에 pending 1건(담당 직원)을 "
                 "자동 등록하고, 답장 끝에 `[지시 등록: #앞8자리]`를 붙인다. 인사·안부·출석·단순 상태 확인"
                 "('대답하세요'·'대기 상태인지'·'잘 있나요'·'전 직원 응답')은 등록하지 않는다. "
                 "이 표시와 번호는 프로그램이 붙이는 것이니 답장 본문에 쓰지 않는다.")
    lines.append("- 여러 직원을 한꺼번에 부르는 글('전 직원'·'다들'·'모두 대답'·'출석 체크')은 모아·마크·그록·로기 "
                 "네 명이 각자 이름으로 1~2줄 상태만 답한다(지시 등록·릴레이 없음).")
    lines.append("- 직원 공통 공유 폴더: D:\\LabStudio\\projects(lab-studio-messenger·rider-manager) · "
                 "D:\\LabStudio\\audio(6채널 BGM) · D:\\LabStudio\\workspace(산출물). "
                 "이 경로는 안내용이고, 실제 파일 작업은 로기가 미니PC에서 한다.")
    lines.append("- 이 워커로 답장하는 직원은 모아(콘텐츠·리서치), 로기(전산·개발), 그록(해외 AI·X), "
                 "마크(영상 검수·유튜브 요약) 네 명이고, 토리는 Tuya 쿼터 회복 전까지 대기다. "
                 "글의 담당에 따라 답하는 직원만 달라진다(이름을 부르면 그 직원이 답한다).")
    lines.append("- 루다(비서실장)는 이 창에서 답장하지 않는다. 루다는 새 지시 등록·배분·진행 기록을 맡는다.")
    lines.append("- 신원: 루다 = Lab Studio 비서실장(대표님을 보좌하는 피클 AI 비서). 'Ruda'·'AI 자동화 도구' 등으로 "
                 "추측하거나 다른 이름으로 부르지 않는다. 대표님 = 강병호 대표님(배달 라이더 겸 Lab Studio 대표). "
                 "직원 = 모아(콘텐츠·리서치), 마크(영상 검수·분석), 로기(전산·개발), 그록(해외 AI·트렌드), "
                 "코디(전산·프론트), 토리(IoT·대기).")
    lines.append("- 각 직원의 실제 업무 결과물과 진행 상황은 노션 '상태창'·'대표님 지시사항 보관함'과 "
                 "메신저 tasks에 쌓인다. 공개 전 시청각 검수는 마크가 맡는다(영상은 Gemini로 직접 본다).")
    lines.append("- 노션 상태창·지시사항 보관함의 본문은 이 워커가 읽지 못한다. "
                 "진행은 '지금 실제 현황' 블록(tasks·dev-status의 실제 값)으로만 말한다.")
    if live:
        lines.append("")
        lines.append(live)
    
    drive_files = (extra or {}).get("drive_files") or []
    if drive_files:
        lines.append("")
        lines.append("[구글 드라이브 최근 파일 목록]")
        for item in drive_files[:30]:
            lines.append("- " + str(item.get("name") or "(이름 없음)") + " (수정 " + str(item.get("modifiedTime") or "")[:10] + ")")
    web_ctx = (extra or {}).get("web_search") or ""
    if web_ctx:  # 2026-12-22 G-5: 메신저 사실·조사 질문 — 실시간 웹 검색 결과 블록
        lines.append("")
        lines.append(web_ctx)
    if video_urls:
        lines.append("")
        lines.append("[영상 분석 지시 — 마크]")
        for idx, url in enumerate(video_urls, start=1):
            lines.append(f"- {idx}번 링크: {url}")
        lines.append("이 링크의 영상을 네가 지금 직접 보고 아래 형식으로만 답한다(인사·서론 없이 첫 줄부터):")
        lines.append("  첫 줄: 제목 — 채널명")
        lines.append("  · 핵심: 영상에서 실제로 말한 내용 2~3줄(숫자·기간은 영상 기준)")
        lines.append("  · 적용(0원): 지금 장비·무료 도구로 바로 할 수 있는 것 1~2개")
        lines.append("  · 유료·장비: 있으면 예상 금액(원)과 함께, 없으면 '없음'")
        lines.append("  '시작했습니다'·'분석하겠습니다' 같은 서론을 붙이지 않고, 영상에 없는 내용은 쓰지 않는다. "
                     "광고·협찬이 있으면 한 줄로 밝힌다. 전체 12줄 이내.")
    lines.append("")
    lines.append("[대표님이 방금 남긴 글]")
    lines.append(message["body"][:MAX_BODY])
    lines.append("")
    lines.append("위 글에 직원으로서 답장해라. 첫 문장에서 질문에 바로 답하고, 인사는 짧게. ")
    if video_urls:
        lines.append("이번 글은 영상 분석이니 바로 위 [영상 분석 지시 — 마크] 형식만 따른다.")
    else:
        lines.append("답장에 숫자·건수·#번호는 대표님이 진행·대기·지시·순위·현황을 물었을 때만 인용한다. "
                     "그 밖의 일반 질문·의견·인사·요청에는 숫자·건수·#번호를 쓰지 않는다. "
                     "'메신저 지시 전체 N건 중 완료 N건', '모아 담당 N건 중', '총 N건 관리 중' 같은 총계·통계 문구는 "
                     "어떤 답장에도 쓰지 않는다. 질문과 무관한 과거 #번호(완료된 건 포함)를 예로 들지 않는다. "
                     "할 수 있는 일은 '하겠다', 확인이 필요한 일은 '무엇을 확인해야 하는지' 1가지만 쓴다. "
                     "진행·지시·대기 건수를 물으면 위 현황 목록의 #번호·제목·순위로 답한다 "
                     "('확인하지 않았다'·'기록에서 확인해 알려드리겠다'·'무엇을 확인해 드릴까요'는 답하지 않는다). "
                     "'확인된 사실'·'지금 실제 현황'·'웹 검색 결과'·'사내 메신저 최근 대화' 밖의 내용은 쓰지 않는다.")
        if not live:
            lines.append("이번 글에는 [지금 실제 현황] 블록이 없다(일반 대화) — 현황 숫자·#번호를 말하지 않는다.")
        if web_ctx:  # 2026-12-22 G-5: 웹 검색 결과가 붙은 사실·조사 질문은 근거 안의 내용만 답하게
            lines.append("이번 글은 사실·조사 질문이다 — 위 [웹 검색 결과]에 실제로 있는 내용만 쓰고, "
                         "거기에 없는 사실·숫자·URL·스펙은 지어내지 말라. 확인하지 못했으면 그 이유와 함께 "
                         "'직접 확인 불가'라고 답한다.")
            ctx_topic = (extra or {}).get("context_topic") or ""
            if ctx_topic:  # 2026-12-22: 후속 글 — 검색어를 직전 대화 주제에서 이어받았다
                lines.append(f"이번 글은 직전 대화의 주제('{ctx_topic}')를 이어받은 후속 글이다 — 위 [웹 검색 결과]도 "
                             "그 주제로 찾은 것이다. 직전 대화와 이어서 답하고, 다른 상품·다른 채널로 방향을 틀지 않는다.")
        if agent_key == "rogi":
            lines.append("로기 답장은 경로·번호를 되묻지 않는다. 작업지시서는 이미 "
                         "D:\\LabStudio\\projects\\lab-studio-messenger\\dev-status.json 으로 정해져 있고, "
                         "현황 블록의 대기 목록이 그 내용이다. '경로를 알려주시면', '번호를 알려주시면' 같은 문장을 쓰지 않고, "
                         "대기 목록의 1~3순위 코드·이름만으로 끝낸다. "
                         "어말로 '점검 중입니다·반영 중입니다·진행하겠습니다'처럼 이미 일이 돌고 있다고 말하지 않는다 — "
                         "실제 실행은 새 지시로 등록됐을 때만 시작된다.")
    return "\n".join(lines)


def system_prompt(agent_key: str) -> str:
    """직원 페르소나 + 공통 규칙(설립 취지·업무 시간표) + 모아 전용 큰 그림."""
    agent = AGENTS[agent_key]
    parts = [agent["persona"]]
    if agent_key == "moa":
        parts.append(MOA_LARGE)
    parts.append(SYSTEM_RULES)
    return "\n\n".join(parts)


def generate(agent_key: str, prompt: str) -> tuple[str, str]:
    """(답장문, 사용한 모델 라벨). 선호 순서대로 시도하고 실패하면 다음 제공자."""
    agent = AGENTS[agent_key]
    system = system_prompt(agent_key)
    errors = []
    for route in agent["prefer"]:
        try:
            if route == "groq":
                return call_groq(system, prompt), f"groq:{GROQ_MODEL}"
            if route == "grok":
                return call_grok(system, prompt), f"openrouter:{grok_model()}"
            _, model = route.split(":", 1)
            return call_gemini(model, system, prompt, key=gemini_key(agent_key)), f"gemini:{model}"
        except Exception as error:  # 제공자별 실패는 다음 후보로
            errors.append(f"{route} → {error}")
            log("WARN", f"모델 실패 {agent_key}/{route}: {error}")
    raise RuntimeError("모든 모델 실패: " + " | ".join(errors))

def generate_mark(prompt: str, video_urls: list[str]) -> tuple[str, str]:
    """마크 — 유튜브 영상을 Gemini에 직접 넘겨 요약한다. 영상 입력이 안 되면 제목으로만 답한다.

    무료 한도(429)에 걸리면 모델을 바꿔가며 재시도하지 않고 QuotaBlocked를 올린다 —
    영상은 입력 토큰을 크게 쓰기 때문에 반복 호출이 다른 직원의 Gemini 사용까지 막는다.
    """
    agent = AGENTS["mark"]
    system = system_prompt("mark")
    errors = []
    for route in agent["prefer"]:
        if route == "groq":
            continue
        _, model = route.split(":", 1)
        try:
            return (call_gemini_video(model, system, prompt, video_urls[0], key=gemini_key("mark")),
                    f"gemini:{model}(영상)")
        except Exception as error:
            errors.append(f"{route} → {error}")
            log("WARN", f"영상 분석 실패 mark/{model}: {str(error)[:160]}")
            if "429" in str(error):  # 한도면 더 두드리지 않는다
                raise QuotaBlocked(" | ".join(errors)) from None
    # 영상 입력 자체가 거절된 경우 → 제목·채널만 근거(사실대로 밝힌다)
    meta = youtube_meta(video_urls[0])
    hint = ("\n\n[중요] 지금 영상을 직접 재생하지 못했다. 볼 수 없다고 먼저 밝히고, "
            f"제목 '{meta['title']}' · 채널 '{meta['author']}'만 근거로 추정해서 답한다. "
            "핵심 요약을 지어내지 말고, 확인하려면 무엇이 필요한지 1줄로 쓴다.")
    try:
        return (call_gemini("gemini-3.5-flash-lite", system, prompt + hint, key=gemini_key("mark")),
                "gemini:gemini-3.5-flash-lite(제목만)")
    except Exception as error:
        if "429" in str(error):
            raise QuotaBlocked(str(error)) from None
        errors.append(f"title-only → {error}")
    raise RuntimeError("마크 영상 분석 실패: " + " | ".join(errors))
