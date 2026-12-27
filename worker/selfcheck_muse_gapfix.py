# -*- coding: utf-8 -*-
"""selfcheck_muse_gapfix.py — 2026-12-28 뮤즈 연결 구멍 3종 수정 회귀 점검 (GAP-1~3)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: GAP-1 mw_tasks.fetch_pending_task 제외 5종([CABINET_RESTOCK]·[MUSE_EVICT] 추가) ·
      GAP-2 _cell_rich UTF-16 여유 한도(1,900유닛)·이모지(서로게이트 쌍) 안전 분할 ·
      GAP-3 뉴스 인계 직전 _news_queued_duplicate — 최근 7일 queued 주제 유사 대조(12-27 기초연금 실사례)
"""
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_moa_trigger as T  # noqa: E402
import mw_tasks as MT  # noqa: E402
import mw_routine_handlers as R  # noqa: E402


def u16(s):
    return len(s.encode("utf-16-le")) // 2


# ================================================================ GAP-1 — 일반 폴러 가로채기 차단
class _Db:
    def __init__(self):
        self.sql = []

    def q(self, sql):
        self.sql.append(sql)
        return [{"rows": []}]


_db = _Db()
MT.fetch_pending_task(_db)
_sql = _db.sql[0] if _db.sql else ""
_flat = re.sub(r"\s+", " ", _sql)
check("GAP-1 fetch_pending_task SQL 조회함", bool(_sql))
check("GAP-1 [CABINET_RESTOCK] 제외 추가", "not like '%[CABINET_RESTOCK]%'" in _sql)
check("GAP-1 [MUSE_EVICT] 제외 추가", "not like '%[MUSE_EVICT]%'" in _sql)
check("GAP-1 기존 3종 유지([MUSE_REVIEW]·[MOA_REVIEW]·[MUSE_NEWS])",
      "not like '%[MUSE_REVIEW]%'" in _sql and "not like '%[MOA_REVIEW]%'" in _sql
      and "not like '%[MUSE_NEWS]%'" in _sql)
check("GAP-1 제외 5종 모두 description 조건 · AND 결합(or 없음)",
      _flat.count("not like") == 5 and _flat.count("coalesce(t.description, '') not like") == 5
      and " or " not in _flat.lower())
check("GAP-1 pending·모아·마크·그록 조회 조건 유지",
      "t.status = 'pending'" in _flat and "t.assignee in ('모아', '마크', '그록')" in _flat)
check("GAP-1 제외 조건이 where~order by 안(AND 결합)",
      "not like '%[CABINET_RESTOCK]%'" in _flat.split("order by")[0].split("where")[-1])

# ================================================================ GAP-2 — Notion 2,000 UTF-16 유닛 초과 방지
check("GAP-2 여유 한도 상수 = 1,900유닛", getattr(T, "_CELL_UTF16_LIMIT", None) == 1900,
      str(getattr(T, "_CELL_UTF16_LIMIT", None)))
check("GAP-2 _utf16_len: 영문 1 · 한글 1 · 이모지 2유닛",
      T._utf16_len("a") == 1 and T._utf16_len("가") == 1 and T._utf16_len("🗄") == 2)

# 12-28 01:25 실사례 재현: 청크[1] 안 이모지 🗄(1,470)·📥(1,941) 위치 · 청크[1] = UTF-16 2,002유닛 → 옛 2,000자 슬라이스가 거절됨
_buf = list("가" * 4092)
_buf[2000 + 1469] = "🗄"
_buf[2000 + 1940] = "📥"
_case = "".join(_buf)
check("GAP-2 실사례 재현: 옛 슬라이스 청크[1] 이 UTF-16 2,002유닛(>2,000)",
      u16(_case[2000:4000]) == 2002, str(u16(_case[2000:4000])))
_rc = T._cell_rich(_case)
_lens = [u16(c["text"]["content"]) for c in _rc]
check("GAP-2 이모지 포함 4,092자 → 모든 청크 UTF-16 ≤1,900유닛(≤2,000)",
      len(_rc) >= 3 and all(n <= 1900 for n in _lens) and all(n <= 2000 for n in _lens), str(_lens))
check("GAP-2 분할 후 원문 그대로 이어붙음", "".join(c["text"]["content"] for c in _rc) == _case)
check("GAP-2 서로게이트 절단 0(단독 코드포인트 없음 · 이모지 2개 보존)",
      all(all(not (0xD800 <= ord(x) <= 0xDFFF) for x in c["text"]["content"]) for c in _rc)
      and sum(c["text"]["content"].count("🗄") + c["text"]["content"].count("📥") for c in _rc) == 2)
check("GAP-2 청크 content 모두 비어 있지 않음", all(c["text"]["content"] for c in _rc))

_plain = T._cell_rich("a" * 1900)
check("GAP-2 경계: 1,900유닛은 1청크", len(_plain) == 1 and u16(_plain[0]["text"]["content"]) == 1900)
_plain2 = T._cell_rich("a" * 1901)
check("GAP-2 경계: 1,901유닛은 2청크", len(_plain2) == 2 and [u16(c["text"]["content"]) for c in _plain2] == [1900, 1])
_em1 = T._cell_rich("🗄" * 950)
check("GAP-2 경계: 이모지 950자(=1,900유닛)는 1청크", len(_em1) == 1 and u16(_em1[0]["text"]["content"]) == 1900)
_em2 = T._cell_rich("🗄" * 951)
check("GAP-2 경계: 이모지 951자(=1,902유닛)는 2청크(950+1)",
      len(_em2) == 2 and u16(_em2[0]["text"]["content"]) == 1900 and u16(_em2[1]["text"]["content"]) == 2)
_a2100 = T._cell_rich("a" * 2100)
check("GAP-2 기존 selfcheck_moa_trigger 정합: 'a'*2100 → 2청크·각 ≤2,000",
      len(_a2100) == 2 and all(len(c["text"]["content"]) <= 2000 for c in _a2100))
check("GAP-2 빈 문자열 → []", T._cell_rich("") == [] and T._cell_rich(None) == [])
_list_in = [{"type": "text", "text": {"content": "already"}}]
check("GAP-2 리스트 입력은 그대로 반환", T._cell_rich(_list_in) is _list_in)
_cells = T._cells_payload(["TASK-001", "Title", "Status", "Deadline", _case, ""])
check("GAP-2 _cells_payload 6칸 · 5번째 칸 모든 조각 UTF-16 ≤1,900",
      len(_cells) == 6 and all(u16(c["text"]["content"]) <= 1900 for c in _cells[4]))

# ================================================================ GAP-3 — 뉴스 인계 직전 유사 중복 차단
_t1 = "기초연금 하위 30% 월 38만원 인상 및 부부 감액 완화 개정안 본회의 추진"
_t2 = "기초연금 소득 하위 30% 월 38만원 인상 및 부부 감액 완화 개정안 본회의 추진"
_state = {"version": 1, "topics": [
    {"channel": "lighthouse", "title": _t1, "date": "2026-12-27", "status": "queued", "strikes": 0},
], "blacklist": []}
_hit = R._news_queued_duplicate(_state, _t2, "lighthouse")
check("GAP-3 12-27 기초연금 실사례: '기초연금'↔'기초연금 소득' 같은 사건 차단",
      isinstance(_hit, dict) and _hit.get("title") == _t1)
check("GAP-3 다른 주제는 통과(오토바이·배달로봇)",
      R._news_queued_duplicate(_state, "오토바이 출입 금지 청담동 아파트 배달로봇 도입 무산으로 갈등 지속", "lighthouse") is None)
check("GAP-3 queued 아닌 상태(blocked·done)는 차단 대상 아님",
      R._news_queued_duplicate({"topics": [{"channel": "lighthouse", "title": _t1, "status": "blocked"}]}, _t2, "lighthouse") is None
      and R._news_queued_duplicate({"topics": [{"channel": "lighthouse", "title": _t1, "status": "done"}]}, _t2, "lighthouse") is None)
check("GAP-3 다른 채널 주제는 차단하지 않음(등대 queued ↔ 벡터)",
      R._news_queued_duplicate(_state, _t2, "vector") is None)
check("GAP-3 common 주제는 모든 채널 차단",
      R._news_queued_duplicate({"topics": [{"channel": "common", "title": _t1, "status": "queued"}]}, _t2, "vector") is not None)
check("GAP-3 topics 비어 있으면 None",
      R._news_queued_duplicate({}, _t2, "lighthouse") is None
      and R._news_queued_duplicate({"topics": []}, _t2, "lighthouse") is None)

_src = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
_h = _src[_src.index("def handle_news(ctx: dict)"):]
check("GAP-3 handle_news 소스: 인계 직전 _news_queued_duplicate 호출",
      "dup_similar = _news_queued_duplicate(topic_state, selected[\"topic\"], selected[\"channel\"])" in _h)
check("GAP-3 handle_news 소스: handoff_dup_similar 분기",
      "used_fallback = \"handoff_dup_similar\"" in _h and "elif dup_similar is not None:" in _h)
check("GAP-3 호출 위치: [MUSE_NEWS] 태스크 insert 전",
      _h.index("dup_similar = _news_queued_duplicate") < _h.index("insert into public.tasks"))
check("GAP-3 기존 완전 일치 handoff_dup 분기 보존",
      "used_fallback = \"handoff_dup\"" in _h and "and title = \" + lit(title) + \" limit 1\"" in _h)

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
