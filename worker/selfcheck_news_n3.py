# -*- coding: utf-8 -*-
"""selfcheck_news_n3.py — 2026-12-25 N3 회귀 점검: 카드 규칙 중복 정의 제거 · [MUSE_NEWS] 폴러 가로채기 차단

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: mw_moa_trigger 카드 규칙이 N3(4줄·142~200자)인가(옛 A안 ≤3줄·238~276자 부활 금지) ·
      _news_instruction(card_only 등대·벡터) 지시문에 N3 규칙 · 소스 중복 정의 1회 ·
      mw_tasks.fetch_pending_task SQL 에 [MUSE_NEWS]·[MUSE_REVIEW]·[MOA_REVIEW] 3종 제외
"""
import os
import re
import sys
from datetime import datetime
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

os.environ.pop("NEWS_VISUAL_MODE", None)

# 1) 모듈 상수 — N3 카드 규칙이 살아 있다 (옛 A안 블록이 덮어쓰지 않는다)
lh = T._NEWS_RULES_LIGHTHOUSE_CARD
vt = T._NEWS_RULES_VECTOR_CARD
check("1 등대 카드 규칙 N3: 4장면·card_facts 4줄·tts 142~200자",
      "4장면 고정" in lh and "장면 수와 같은 4줄" in lh and "142~200자" in lh
      and "첫 3초 손익 훅" in lh and "숫자 ≤2개" in lh, lh[:160])
check("1 등대 카드 규칙 옛 A안 부활 금지: ≤3줄·238~276자 없음",
      "≤3줄" not in lh and "238~276자" not in lh and "의미상 부분집합" not in lh)
check("1 벡터 카드 규칙 N3: 3~4줄·tts 200~260자·현장 불편 훅",
      "3~4장면" in vt and "장면 수와 같은 3~4줄" in vt and "200~260자" in vt
      and "현장 불편·문제 1문장(기사 요약·헤드라인 금지)" in vt and "숫자 ≤2개" in vt, vt[:160])
check("1 벡터 카드 규칙 옛 A안 부활 금지: ≤3줄·의미상 부분집합 없음",
      "≤3줄" not in vt and "의미상 부분집합" not in vt)

# 2) 소스 — 카드 규칙 정의가 파일 안에 딱 1번씩만 (중복 정의 회귀 차단)
src = (HERE / "mw_moa_trigger.py").read_text(encoding="utf-8")
for name in ("_NEWS_RULES_LIGHTHOUSE_CARD", "_NEWS_RULES_VECTOR_CARD"):
    n = len(re.findall(rf"^{name}\s*=\s*\(", src, flags=re.M))
    check(f"2 {name} 정의 1회만", n == 1, f"정의 {n}회")
check("2 옛 A안 중복 블록 흔적 없음", "# 2026-12-24 A안 — card_only 모드" not in src and "card_facts 필수: ≤3줄" not in src)

# 3) _news_instruction(card_only) — 등대·벡터 지시문에 N3 규칙이 실제로 실린다
hand = {"channel": "lighthouse", "channel_name": "등대지기", "topic": "기초연금 인상 — 월 최대 34만 원",
        "slot_key": "news-0900", "run_date": "2026-12-23", "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
        "keywords": ["기초연금"], "facts": ["2026년 기초연금은 월 최대 34만 원까지 지급된다."],
        "source": {"name": "보건복지부", "date": "2026-12-23", "url": "https://www.mohw.go.kr/a"},
        "article_summary": "기초연금이 오른다.", "meeting": {"result": "pass"}}
dl = datetime(2026, 12, 24, 1, 30, tzinfo=T.KST)
ins_lh = T._news_instruction(hand, dl, hand["task_id"])
check("3 등대 card_only 지시문: N3 규칙 포함",
      lh in ins_lh and "238~276자" not in ins_lh and "card_facts 필수: ≤3줄" not in ins_lh)
hand_v = {**hand, "channel": "vector", "channel_name": "벡터 라이더 랩"}
ins_vt = T._news_instruction(hand_v, dl, hand["task_id"])
check("3 벡터 card_only 지시문: N3 규칙 포함",
      vt in ins_vt and "card_facts 필수: ≤3줄" not in ins_vt)
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
ins_lh_p = T._news_instruction(hand, dl, hand["task_id"])
check("3 photo_mixed 등대 지시문: 인물 실사 규칙 유지·N3 tts 142~200자",
      "첫·마지막 장면은 50~70대 시니어 인물 실사 사진" in ins_lh_p and "142~200자" in ins_lh_p
      and "238~276자" not in ins_lh_p)
os.environ.pop("NEWS_VISUAL_MODE", None)

# 4) mw_tasks.fetch_pending_task — 5초 폴러가 [MUSE_NEWS] 를 가로채지 않는다
class _Db:
    def __init__(self):
        self.sql = []

    def q(self, sql):
        self.sql.append(sql)
        return [{"rows": []}]


db = _Db()
MT.fetch_pending_task(db)
sql = db.sql[0] if db.sql else ""
flat = re.sub(r"\s+", " ", sql)
check("4 [MUSE_NEWS] 제외 조건 포함", "not like '%[MUSE_NEWS]%'" in sql)
check("4 [MUSE_REVIEW]·[MOA_REVIEW] 제외 유지",
      "not like '%[MUSE_REVIEW]%'" in sql and "not like '%[MOA_REVIEW]%'" in sql)
check("4 제외 3종 모두 description 조건",
      flat.count("not like") == 3 and flat.count("coalesce(t.description, '') not like") == 3)
check("4 pending·모아·마크·그록 조회 유지",
      "t.status = 'pending'" in flat and "t.assignee in ('모아', '마크', '그록')" in flat)
m = re.search(r"where\s+t\.status\s*=\s*'pending'(.*?)order by", flat)
w = m.group(1) if m else ""
check("4 제외 조건 AND 결합(where~order by) · or 없음",
      "not like '%[MUSE_NEWS]%'" in w and "not like '%[MUSE_REVIEW]%'" in w
      and "not like '%[MOA_REVIEW]%'" in w and " or " not in w.lower())

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
