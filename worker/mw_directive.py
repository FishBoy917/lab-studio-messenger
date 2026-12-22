# -*- coding: utf-8 -*-
"""mw_directive.py — 담당 직원 라우팅(pick_agent)·지시/단순확인 판단·tasks 등록/완료.

연결: mw_handle(라우팅·판단) · mw_broadcast · mw_relay · register_task/complete_task
"""
from __future__ import annotations

import re

from mw_core import DB, lit
from mw_config import AGENTS, KEYWORDS, TORI_HINT_RE, TASK_MARKER_RE
from mw_youtube import extract_youtube_urls

# 2026-12-22 G-4: 조사 의도 메시지 → 모아 우선 라우팅(개발 실행동사가 없을 때만)
RESEARCH_INTENT_RE = re.compile(
    r"조사|리서치|검색|알아\s*봐|알아봐|찾아\s*봐|찾아봐|무엇인지|무엇인가|무엇이고|"
    r"무슨\s*(?:제품|물건|기능|서비스|회사|앱)|어디에\s*(?:쓰|사용|쓸)|어떻게\s*(?:쓰|사용)|"
    r"용도|정체|뭐(?:야|인지|임|하는)|뭔지"
)
DEV_ACTION_RE = re.compile(
    r"수정|고쳐|고치|구현|개발해|개발하|커밋|배포|리팩터|디버그|버그|오류|에러|만들어|만들"
)


def pick_agent(body: str) -> tuple[str, str]:
    text = body.lower()
    urls = extract_youtube_urls(body)
    for key, agent in (("모아", "moa"), ("로기", "rogi"), ("코디", "cody"), ("그록", "grok"), ("토리", "tori"), ("마크", "mark")):
        if key in body:
            return agent, f"이름 언급({key})"
    if urls:  # 링크만 있으면 영상 분석 담당(마크)으로 — 모아는 영상을 볼 수 없다
        return "mark", f"유튜브 링크 {len(urls)}건"
    # 2026-12-22 G-4: 조사 의도 우선 — '조사·리서치·무엇인지·어디에 쓰는지·알아봐·검색' 질문은
    # '탭/배달/프로그램' 같은 부수 단어가 있어도 개발(로기)이 아니라 조사 담당(모아)으로 보낸다.
    # 개발 실행동사(수정·고쳐·구현·커밋·배포·버그·오류 등)가 함께 있으면 기존 점수 라우팅을 쓴다.
    research = RESEARCH_INTENT_RE.search(text)
    if research and not DEV_ACTION_RE.search(text):
        return "moa", f"조사 의도({research.group(0)[:20]}) → 조사 담당 우선"
    scores = []
    for agent, pattern in KEYWORDS:
        hits = len(set(re.findall(pattern, text)))
        if hits:
            scores.append((hits, agent))
    if not scores:
        if TORI_HINT_RE.search(text):  # IoT 얘기만 있으면 토리(대기 상태를 사실대로 알린다)
            return "tori", "IoT 단어(토리, Tuya 쿼터 대기)"
        return "moa", "기본 담당"
    scores.sort(key=lambda item: -item[0])
    best = scores[0][0]
    for _score, agent in scores:
        if _score == best:
            return agent, f"주제 키워드 {best}건({AGENTS[agent]['name']})"
    return "moa", "기본 담당"


# ---------------------------------------------------------------- 지시 판단
# 실행·개발·제작·조사 지시인지 (인사·단순 질문은 제외) — 대표님 글이 tasks 로 이어진다.
DIRECTIVE_RE = re.compile(
    r"해\s*줘|해\s*주세요|해\s*주십|해\s*주기|해라|하라고|하세요|하십시오|"
    r"만들|제작|수정|변경|바꿔|바꾸|고쳐|고치|등록|추가|삭제|지워|정리|"
    r"확인|조사|분석|검토|작성|써\s*줘|써줘|올려|올리|붙여|붙이|설치|보내|발송|"
    r"실행|처리|개발|세팅|셋팅|배치|업로드|다운로드|푸시|커밋|전송|적용|반영|"
    r"계획|짜\s*줘|짜줘|넣어|넣으|담아|알려\s*줘|알려\s*주세요|켜줘|켜\s*줘|꺼줘|시작해|돌려"
)
# 인사·감사·맞장구로 시작하는 글은 지시가 아니다
SKIP_RE = re.compile(
    r"^\s*(안녕|하이|헬로|반가|고마|감사|수고|잘\s*하고|굿|오케이|오키|네|예|응|ㅇㅇ|맞아|그래|알겠|ㅋㅋ)"
)
# 질문형 어미 — 확인 질문(`~나요?`·`~인지?`)은 지시가 아니므로 tasks 에 등록하지 않는다.
QUESTION_TAIL_RE = re.compile(
    r"(나요|까요|가요|는데요|는지|는지요|시나요|신가요|을까요|실까요|을래요|을래|"
    r"어때요|어때|무엇|뭐야|뭔가요|뭔지|누구|언제|얼마|어디|있나|있을까|되나|됐나|"
    r"했나|하나|인가|인지요|인지|이야|냐|죠|지요|"
    r"았나|었나|였나|되었나|됐는지|였는지|았는지|었는지|할까|될까|"
    r"가능한지|가능한가|주시겠|되었는지)[\s?？.!~…]*$"
)
# 이미 끝난 일을 알리는 서술(과거·진행 보고) — 지시가 아니다
DECLARATIVE_TAIL_RE = re.compile(
    r"(했습니다|했음|했어요|했네요|되었습니다|됐습니다|되었음|완료했습니다|완료됨|"
    r"합니다|중입니다|예정입니다|할\s*예정입니다|할\s*계획입니다|"
    r"겠습니다|겠읍니다|겠어요|겠다)[\s.!~]*$"
)
# 의견·소감으로 끝나는 글(부탁·명령 어미가 없을 때) — 지시가 아니다
OPINION_TAIL_RE = re.compile(
    r"(같아요|같아|같은데|같은데요|같습니다|같네요|군요|네요|는데|는데요|는데에요|거든요)[\s.!~…]*$"
)
# 끝에 붙는 꾸밈(따옴표·괄호·이모지 등)은 떼고 어미를 본다
TAIL_TRIM = " \t\r\n.,!?？~…\"'”’)]}>」』】*^ㅋㅎ"
DIRECTIVE_TAIL_RE = re.compile(r"해\s*줘|해\s*주세요|해라|하세요|하십시오|해\s*주기|부탁")
# 💎 Gems 탭 개인 질문의 머리표 `[💎 이름]` — 답장에도 같은 표를 붙여 사내 메신저에서는 가린다.
GEM_TAG_RE = re.compile(r"^\s*(\[💎[^\]]*\])")

# ---------------------------------------------------------------- 전 직원 호출 · 단순 확인
# '전 직원'·'다들'처럼 여러 직원을 한꺼번에 부르는 글은 한 명에게 라우팅하지 않고,
# 모아·마크·그록·로기 네 명이 각자 이름으로 1~2줄 상태만 답한다(지시 등록·릴레이 없음).
BROADCAST_RE = re.compile(
    r"전\s*직원|전직원|모든\s*직원|직원\s*전원|전원\s*(?:응답|대답|출석)|"
    r"들어오신\s*직원|다들|모두\s*(?:대답|답변|응답)|출석\s*체크|출석체크"
)
BROADCAST_ORDER = ("moa", "mark", "grok", "rogi")
BROADCAST_MAX_CHARS = 260
# 글머리에 특정 직원 이름을 부른 글("모아, …")은 그 직원에게만 보낸 글 — 전 직원 호출로 보지 않는다.
ADDRESSED_RE = re.compile(r"^\s*(?:모아|마크|그록|로기|코디|토리)(?:\s*님)?\s*[,，:]?\s*")
# 단순 확인·안부·출석·상태 질문 — 일을 시키는 '지시'가 아니다([지시 등록] 금지).
STATUS_CHECK_RE = re.compile(
    r"안녕하세|안녕하십|반갑|잘\s*있(?:나요|는지|어요|습니까|니|냐)|잘\s*지내|"
    r"(?:대답|답변|응답|답)\s*(?:하세요|해\s*주세요|해\s*줘|해라|해\s*주기|바랍니다)|"
    r"한\s*줄로|한줄로|출석\s*체크|출석체크|"
    r"대기\s*(?:상태|중)|상태\s*(?:확인|점검|알려|보고)|확인\s*중|"
    r"계세요|계신가요|있으신가요|있나요"
)
# 이런 글이라도 **확실한 작업 지시**(작업 동사)가 함께 있으면 지시로 본다(예: '대기 상태 확인해서 고쳐줘').
# 주의: '등록'·'적용' 같은 단어만으로는 지시로 보지 않는다 — '지시등록 안 하기 로직'처럼
# 규칙을 이야기하는 글까지 지시로 잡히면 단순 확인 글에 또 지시가 등록된다.
WORK_VERB_RE = re.compile(
    r"(?:수정|개발|조사|분석|작성|검토|제작|설치|배포|세팅|셋팅|소싱|기획|컴파일|실행|처리|정리|변경|"
    r"삭제|추가|반영|업로드|발송|전송|전달)\s*(?:해|하|하세요|해\s*줘|해\s*주세요)|"
    r"고쳐|고치|만들|올려|바꿔|지워|넣어|써\s*줘|보내\s*줘|보내주"
)
# 직원 상태 메모('(메신저 답장 완료 — 12:30)')를 답장에 그대로 옮기지 않도록 지우는 잡음.
STATUS_NOTE_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:메신저\s*)?(?:답장\s*완료|릴레이|전\s*직원\s*호출\s*응답|지시\s*조사\s*중)[^\)\]]*[\)\]]"
)


def is_broadcast(body: str) -> bool:
    """여러 직원을 한꺼번에 부르는 글인가(전 직원·다들·모두 대답·출석 체크).

    "모아, …"처럼 글머리에 한 직원을 부른 글이면, 본문에 '전 직원'이 언급되더라도
    그 직원에게만 보낸 글로 보고 전 직원 호출로 보지 않는다.
    """
    text = body or ""
    if not BROADCAST_RE.search(text):
        return False
    return not ADDRESSED_RE.match(text)


def is_status_check(body: str) -> bool:
    """안부·출석·단순 상태 확인 글인가 — 이런 글에는 [지시 등록]을 만들지 않는다."""
    text = (body or "").strip()
    if is_broadcast(text):
        return True
    if not STATUS_CHECK_RE.search(text):
        return False
    return not WORK_VERB_RE.search(text)


def gem_tag(text: str) -> str:
    """💎 Gems 질문이면 그 머리표(`[💎 이름]`)를 돌려준다 — 일반 대화면 빈 문자열."""
    match = GEM_TAG_RE.match(text or "")
    return match.group(1) if match else ""


def is_directive(body: str) -> bool:
    """대표님 글을 '일을 시키는 지시'로 볼지 판단한다(보수적으로 — 애매하면 지시 아님).

    '확인 했나요?'·'알고 있나요?' 같은 확인 질문과, '확인 했습니다' 같은 끝난 일 보고는
    지시가 아니므로 tasks 에 등록하지 않는다.
    """
    text = (body or "").strip()
    if len(text) < 6:
        return False
    if SKIP_RE.match(text):
        return False
    # 안부·출석·단순 상태 확인('대답하세요'·'대기 상태인지'·'잘 있나요')은 지시가 아니다.
    if is_status_check(text):
        return False
    if not DIRECTIVE_RE.search(text):
        return False
    tail = text.rstrip(TAIL_TRIM)
    asked = text.rstrip().endswith(("?", "？")) or bool(QUESTION_TAIL_RE.search(tail))
    # '나요?'·'인지?' 같은 확인 질문은 일을 시키는 지시가 아니다(오등록 방지).
    if asked:
        return False
    if DIRECTIVE_TAIL_RE.search(text):
        return True
    if DECLARATIVE_TAIL_RE.search(tail):
        return False
    # '~하겠읍니다/하겠습니다'(대표님의 계획 선언)와 '~같아요/네요'(의견)는 일을 시키는 지시가 아니다.
    if OPINION_TAIL_RE.search(tail):
        return False
    return True


# ---------------------------------------------------------------- 지시 → tasks 등록
def register_task(db: DB, message: dict, agent_key: str) -> str:
    """public.tasks 에 pending 1건 + task_events('created') 1건. 새 task id(앞 8자리용)를 돌려준다."""
    body = (message.get("body") or "").strip()
    first = next((line.strip() for line in body.splitlines() if line.strip()), "")
    title = re.sub(r"\s+", " ", first)[:120] or "메신저 지시"
    sql = f"""
    with created as (
      insert into public.tasks (title, description, status, assignee, created_by)
      values ({lit(title)}, {lit(body[:4000])}, 'pending', {lit(AGENTS[agent_key]['name'])},
              coalesce((select id from auth.users where email = 'fishboy917@gmail.com' limit 1),
                       (select id from auth.users order by created_at limit 1)))
      returning id
    ), event as (
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      select created.id, 'created', null, 'pending', 'system',
             jsonb_build_object('source', 'messenger_worker', 'message_id', {lit(message['id'])},
                                'agent_key', {lit(agent_key)}, 'messenger', 'lab-studio-messenger')
      from created
      returning task_id
    )
    select id::text as id from created
    """
    rows = db.q(sql)
    if isinstance(rows, list) and rows:
        return str(rows[0].get("id") or "")
    return ""


# ---------------------------------------------------------------- 지시 완료 처리
def complete_task(db: DB, task_id: str, message_id: str = "", reply_id: str = "") -> None:
    """그 답장 하나로 일이 끝나는 건(영상 분석 등)을 completed 로 닫는다.

    등록만 해 두고 닫지 않으면 "대기 N건"에 영원히 쌓여, 다음 답장이 지어낸 목록을 만든다.
    """
    sql = f"""
    with prev as (
      select id, status from public.tasks
      where id = {lit(task_id)}::uuid and status in ('pending', 'in_progress')
    ), updated as (
      update public.tasks t set status = 'completed', updated_at = now()
      from prev where t.id = prev.id
      returning t.id, prev.status as old_status
    ), event as (
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      select updated.id, 'status_changed', updated.old_status, 'completed', 'system',
             jsonb_build_object('source', 'messenger_worker', 'reason', 'answered_in_messenger',
                                'message_id', {lit(message_id)}, 'reply_id', {lit(reply_id)})
      from updated
      returning task_id
    )
    select count(*)::int as n from event
    """
    db.q(sql)
