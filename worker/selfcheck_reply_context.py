# -*- coding: utf-8 -*-
"""selfcheck_reply_context.py — 사내 메신저 답장 '직전 대화 맥락' 자체 점검 (DB·네트워크 없음).

2026-12-22 실사고(14:20 KST): 대표님 '보이스탭이 무엇인지…' 질문 → 모아 답변 직후
'이건 소싱 대상이 아닌 상품안내용 쇼츠 제작을 위한 사전 조사 의뢰 예요' 후속 글을
워커가 직전 대화 없이 새 한 줄만으로 검색·답장해 "직접 확인 불가 + 쉼표의 자리로 방향 전환" 헛답.

원인과 이번 패치
  1) fetch_history 가 방(task_id) 구분 없이 전체 최근 8건을 읽어, 바쁜 시간에는 다른 방
     (지시 스레드·💎 Gems) 메시지가 밀려 들어와 직전 대화가 잘렸다.
     → 같은 방(task_id 일치 / 없으면 task_id is null 전체 채널, 💎 Gems 제외)의 최근 6건만 읽는다.
  2) 웹 검색어 query_from_text('이건 소싱 …') 가 문맥 없이 문장 조각을 그대로 검색어로 만들었다.
     → contextual_query: '이건·그거·방금·위 내용' 이거나 주제어 없이 업무 단어만이면
       같은 방 직전 대표님 글에서 주제어(보이스탭)를 이어받는다.
  3) 프롬프트가 "'확인된 사실'과 '지금 실제 현황' 밖의 내용은 쓰지 않는다"고 해
     [사내 메신저 최근 대화]를 쓰지 못하게 막았다(웹 검색 결과도 마찬가지).
     → 허용 근거에 '웹 검색 결과'·'사내 메신저 최근 대화'를 넣고, 직전 대화 주제를 명시한다.

통과 → SELFCHECK OK N/N · exit 0 / 실패 → FAIL · exit 1
"""
import contextlib
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mw_handle as H  # noqa: E402
from mw_prompts import build_prompt  # noqa: E402
from mw_websearch import contextual_query, has_own_topic, query_from_text  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


M1 = "보이스탭이 무엇이고 어디에 쓰는 제품인지 조사해줘"
M2 = "이건 소싱 대상이 아닌 상품안내용 쇼츠 제작을 위한 사전 조사 의뢰 예요"
HISTORY = [
    {"sender_type": "representative", "sender_name": "", "body": M1,
     "created_at": "2026-12-22 05:20:00.100+00"},
    {"sender_type": "agent", "sender_name": "모아",
     "body": "보이스탭은 배달·현장 작업자를 위한 음성 안내 기기입니다. (웹 검색 결과 요약)",
     "created_at": "2026-12-22 05:20:07.200+00"},
]

# ---------------------------------------------------------------- 1) 검색어 문맥 이어받기
check("query: 1차 질문은 자기 주제(보이스탭)", query_from_text(M1) == "보이스탭", query_from_text(M1))
check("query: '이건 …' 후속 글은 직전 주제(보이스탭) 이어받음",
      contextual_query(M2, HISTORY) == "보이스탭", contextual_query(M2, HISTORY))
check("query: 직전 주제가 없으면 원래 문장 검색어 유지",
      contextual_query(M2, []) == query_from_text(M2))
check("query: '그거 가격' 지시어 → 직전 주제",
      contextual_query("그거 가격 알려줘", HISTORY) == "보이스탭")
check("query: 주제어 없이 업무 단어만('조사해줘') → 직전 주제",
      contextual_query("조사해줘", HISTORY) == "보이스탭")
HISTORY_OTHER = [
    {"sender_type": "representative", "sender_name": "", "body": "오늘 서울 날씨 조사해줘"},
    {"sender_type": "agent", "sender_name": "모아", "body": "서울은 맑음입니다."},
]
check("query: 자기 주제어가 있으면('방금 보이스탭 찾아봐') 직전 주제를 덮어쓰지 않음",
      contextual_query("방금 보이스탭 찾아봐", HISTORY_OTHER) == "방금 보이스탭",
      contextual_query("방금 보이스탭 찾아봐", HISTORY_OTHER))
check("query: 무관한 새 주제('아이폰 17 출시일 알려줘')는 그대로 자기 검색어",
      contextual_query("아이폰 17 출시일 알려줘", HISTORY) == query_from_text("아이폰 17 출시일 알려줘"))
check("query: '이 주제로 …' 도 직전 주제 이어받음",
      contextual_query("이 주제로 배달 상품안내 쇼츠 만들어줘", HISTORY) == "보이스탭")
check("topic: '보이스탭' True / '이건 소싱 … 사전' False",
      has_own_topic("보이스탭") is True
      and has_own_topic(query_from_text(M2)) is False)


# ---------------------------------------------------------------- 2) fetch_history 방(task_id) 필터
class FakeDB:
    def __init__(self, history_rows=None):
        self.history_rows = history_rows or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "row_to_json(m)" in sql:  # fetch_history
            return [{"rows": self.history_rows}]
        return []


from mw_core import HISTORY_MESSAGES  # noqa: E402
from mw_messages import fetch_history  # noqa: E402

check("history: 최근 대화 수 4~6줄(6건)", 4 <= HISTORY_MESSAGES <= 6, str(HISTORY_MESSAGES))

db_ch = FakeDB(HISTORY)
fetch_history(db_ch, "2026-12-22 05:20:05+00")
sql_ch = db_ch.sqls[-1]
check("history: 전체 채널(task_id 없음)은 task_id is null + Gems 제외",
      "msg.task_id is null" in sql_ch and "!~" in sql_ch and "💎" in sql_ch, sql_ch)
check("history: 전체 채널 SQL 에 다른 방 조건 없음", "msg.task_id = " not in sql_ch)

db_task = FakeDB([])
fetch_history(db_task, "2026-12-22 05:20:05+00", task_id="11111111-2222-3333-4444-555555555555")
sql_task = db_task.sqls[-1]
check("history: task_id 있으면 그 방만",
      "msg.task_id = '11111111-2222-3333-4444-555555555555'::uuid" in sql_task
      and "is null" not in sql_task, sql_task)

db_gem = FakeDB([])
fetch_history(db_gem, "2026-12-22 05:20:05+00", gem="[💎 🎣 낚시]")
sql_gem = db_gem.sqls[-1]
check("history: Gems 는 같은 머리표 문답만", "like '[💎 🎣 낚시]%'" in sql_gem, sql_gem)


# ---------------------------------------------------------------- 3) handle() 모의 시나리오
def run_handle(body, history_rows, task_id=None):
    db = FakeDB(history_rows)
    captured = {}

    def fake_generate(agent_key, prompt):
        captured["agent"] = agent_key
        captured["prompt"] = prompt
        return ("보이스탭 상품안내 쇼츠용 사전 조사를 이어서 진행하겠습니다.", "test:model")

    def fake_search(query, **kwargs):
        captured["search_query"] = query
        return ([{"title": "보이스탭 제품 소개", "url": "https://example.com/voicestab",
                  "snippet": "보이스탭은 음성 안내 기기입니다.", "engine": "test"}], [])

    orig_generate, orig_search = H.generate, H.search_and_fetch
    H.generate, H.search_and_fetch = fake_generate, fake_search
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            msg = {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "task_id": task_id,
                   "sender_type": "representative", "body": body,
                   "created_at": "2026-12-22 05:20:10.000+00"}
            H.handle(db, msg, {}, dry_run=True)
        captured["stdout"] = out.getvalue()
    finally:
        H.generate, H.search_and_fetch = orig_generate, orig_search
    return captured, db


cap, db = run_handle(M2, HISTORY)
prompt = cap.get("prompt", "")
check("handle: 모아가 답한다", cap.get("agent") == "moa", str(cap.get("agent")))
check("handle: 웹 검색어가 직전 주제 '보이스탭'", cap.get("search_query") == "보이스탭",
      str(cap.get("search_query")))
check("handle: fetch_history 가 전체 채널 방(task_id is null)으로 조회",
      any("row_to_json(m)" in s and "msg.task_id is null" in s for s in db.sqls))
check("prompt: 같은 방 직전 대화 블록에 1차 질문·모아 답변이 들어감",
      "[사내 메신저 최근 대화" in prompt
      and f"- 대표님: {M1}" in prompt and "- 모아: 보이스탭은" in prompt)
check("prompt: 직전 대화에서 이어받은 주제 명시", "- 직전 대화에서 이어받은 주제: 보이스탭" in prompt)
check("prompt: 웹 검색 결과 검색어도 보이스탭", "검색어: 보이스탭" in prompt)
check("prompt: 허용 근거에 '사내 메신저 최근 대화'·'웹 검색 결과' 포함",
      "'사내 메신저 최근 대화' 밖의 내용은 쓰지 않는다" in prompt
      and "'웹 검색 결과'" in prompt)
check("prompt: 후속 글 안내 문구", "직전 대화의 주제('보이스탭')를 이어받은 후속 글" in prompt)
check("prompt: 잘못된 옛 검색어('이건 소싱 … 사전')가 검색어로 들어가지 않음",
      "검색어: 이건 소싱" not in prompt)

cap1, _ = run_handle(M1, HISTORY)
p1 = cap1.get("prompt", "")
check("handle: 1차 질문은 그대로 '보이스탭' 검색 + 최근 대화 블록 포함",
      cap1.get("search_query") == "보이스탭" and "[사내 메신저 최근 대화" in p1)
check("prompt: 1차 질문에는 후속 글(context_topic) 안내 없음",
      "이어받은 후속 글" not in p1)

# task_id 가 있는 방 메시지 — 그 방만 history 로 읽는다
cap_t, db_t = run_handle(M2, [], task_id="11111111-2222-3333-4444-555555555555")
check("handle: task_id 방 메시지는 그 방 history 조회",
      any("row_to_json(m)" in s and "msg.task_id = '11111111-2222-3333-4444-555555555555'::uuid" in s
          for s in db_t.sqls))
check("handle: history 없으면 context_topic 없이 원래 검색어",
      cap_t.get("search_query") == query_from_text(M2))

# build_prompt 직접 확인 — history 없을 때 블록 없음
p_none = build_prompt("moa", {"body": M2}, [], "", None, None)
check("prompt: history 없으면 최근 대화 블록 없음", "[사내 메신저 최근 대화" not in p_none)

# dry-run 출력은 JSON 한 줄(기존 동작 보존)
try:
    raw_out = cap["stdout"]
    shown = json.loads(raw_out[raw_out.index("{\n"):])
    check("handle: dry-run 출력 형식 보존", shown.get("agent") == "moa" and "reply" in shown)
except Exception as error:  # noqa: BLE001
    check("handle: dry-run 출력 형식 보존", False, str(error))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
