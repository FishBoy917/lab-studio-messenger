# -*- coding: utf-8 -*-
"""selfcheck_news_n3.py — 2026-12-25 N3 회귀 점검: 카드 규칙 중복 정의 제거 · [MUSE_NEWS] 폴러 가로채기 차단

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: mw_moa_trigger 카드 규칙이 N3(4줄·142~200자)인가(옛 A안 ≤3줄·238~276자 부활 금지) ·
      _news_instruction(card_only 등대·벡터) 지시문에 N3 규칙 · 소스 중복 정의 1회 ·
      mw_tasks.fetch_pending_task SQL 에 [MUSE_NEWS]·[MUSE_REVIEW]·[MOA_REVIEW]·[CABINET_RESTOCK]·[MUSE_EVICT] 5종 제외 ·
      벡터 tts 계약 공백 제외 108~124자(20~25초 · +12% InJoonNeural 실측) · 벡터 완성 예시 2종 범위 안
"""
import json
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
check("1 벡터 카드 규칙 N3: 3~4줄·tts 공백 제외 108~124자·현장 불편 훅",
      "3~4장면" in vt and "장면 수와 같은 3~4줄" in vt and "공백 제외 108~124자" in vt
      and "200~260" not in vt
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
check("4 [CABINET_RESTOCK]·[MUSE_EVICT] 제외 추가(2026-12-28 GAP-1)",
      "not like '%[CABINET_RESTOCK]%'" in sql and "not like '%[MUSE_EVICT]%'" in sql)
check("4 제외 5종 모두 description 조건",
      flat.count("not like") == 5 and flat.count("coalesce(t.description, '') not like") == 5)
check("4 pending·모아·마크·그록 조회 유지",
      "t.status = 'pending'" in flat and "t.assignee in ('모아', '마크', '그록')" in flat)
m = re.search(r"where\s+t\.status\s*=\s*'pending'(.*?)order by", flat)
w = m.group(1) if m else ""
check("4 제외 조건 AND 결합(where~order by) · or 없음",
      "not like '%[MUSE_NEWS]%'" in w and "not like '%[MUSE_REVIEW]%'" in w
      and "not like '%[MOA_REVIEW]%'" in w and "not like '%[CABINET_RESTOCK]%'" in w
      and "not like '%[MUSE_EVICT]%'" in w and " or " not in w.lower())

# 5) 2026-12-25 — 벡터 tts 길이 계약: 공백 제외 108~124자(20~25초 · ko-KR-InJoonNeural +12% 실측 5.4자/초)
import mw_news_handoff as H  # noqa: E402

check("5 벡터 tts 계약 상수: 공백 제외 108~124자", H.VT_TTS_MIN == 108 and H.VT_TTS_MAX == 124,
      f"{H.VT_TTS_MIN}~{H.VT_TTS_MAX}")
check("5 벡터 tts 셈 기준: 공백 제외(_tts_len 등대·벡터 같은 기준)",
      H._tts_len("가 나 다", "vector") == 3 and H._tts_len("가 나 다", "lighthouse") == 3
      and H._tts_len("가 나", "vector") == 2)
check("5 벡터 규칙(photo_mixed)도 공백 제외 108~124자 · 옛 200~260 없음",
      "공백 제외 108~124자" in T._NEWS_RULES_VECTOR and "200~260" not in T._NEWS_RULES_VECTOR)
check("5 벡터 card_only 지시문에 tts 공백 제외 108~124자",
      "공백 제외 108~124자" in ins_vt and "200~260" not in ins_vt)
for _nm, _ex in (("card_only", T._NEWS_EXAMPLE_VECTOR_CARD), ("photo_mixed", T._NEWS_EXAMPLE_VECTOR)):
    _p = json.loads(_ex)
    _tot = sum(H._tts_len(s.get("tts"), "vector") for s in _p["scenes"])
    check(f"5 벡터 {_nm} 완성 예시 tts 공백 제외 {_tot}자(108~124 안)", 108 <= _tot <= 124, str(_tot))


def _fit_vt_tts(p, total):
    """벡터 tts 총량을 정확히 total 자(공백 제외)로 맞춘 검증용 대본 — 0·1번은 숫자 없는 문장, 마지막은 질문·구독."""
    sc = p["scenes"]
    tail = "너네 회사는 어때? 구독도 눌러 줘."
    remain = int(total) - len("".join(tail.split()))
    for idx in (0, 1):
        n = remain // 2 + (1 if idx < remain % 2 else 0)
        sc[idx]["tts"] = ("확인하세요." * 40)[:n]
    sc[2]["tts"] = tail
    return p


def _vt_handoff(ex):
    p = json.loads(ex)
    return {k: p.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}


_v, _o = H.validate_and_fix(_fit_vt_tts(json.loads(T._NEWS_EXAMPLE_VECTOR_CARD), 108), {"key": "vector"}, None, _vt_handoff(T._NEWS_EXAMPLE_VECTOR_CARD))
check("5 벡터 tts 108자 경계 → ok", _v == "ok", str(_o)[:80])
_v, _o = H.validate_and_fix(_fit_vt_tts(json.loads(T._NEWS_EXAMPLE_VECTOR_CARD), 107), {"key": "vector"}, None, _vt_handoff(T._NEWS_EXAMPLE_VECTOR_CARD))
check("5 벡터 tts 107자 미달 → skip", _v == "skip" and "108~124" in str(_o), str(_o)[:80])
_v, _o = H.validate_and_fix(_fit_vt_tts(json.loads(T._NEWS_EXAMPLE_VECTOR_CARD), 124), {"key": "vector"}, None, _vt_handoff(T._NEWS_EXAMPLE_VECTOR_CARD))
check("5 벡터 tts 124자 경계 → ok", _v == "ok", str(_o)[:80])
_v, _o = H.validate_and_fix(_fit_vt_tts(json.loads(T._NEWS_EXAMPLE_VECTOR_CARD), 125), {"key": "vector"}, None, _vt_handoff(T._NEWS_EXAMPLE_VECTOR_CARD))
check("5 벡터 tts 125자 초과 → skip", _v == "skip" and "108~124" in str(_o), str(_o)[:80])
_psrc = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
check("5 producer 벡터 분량 사전차단 108~124 · 공백 제외",
      '_vt_chars = sum(len(re.sub(r"\\s", "", str(s.get("tts") or s.get("text") or "")))' in _psrc
      and "_vt_chars < 108 or _vt_chars > 124" in _psrc and "_vt_chars < 200 or _vt_chars > 260" not in _psrc)
for _fn in ("mw_news_handoff.py", "mw_moa_trigger.py", "mw_a1_producer.py", "mw_a1_meeting.py", "mw_channel_config.py"):
    check(f"5 {_fn} 옛 벡터 계약 200~260 잔재 없음", "200~260" not in (HERE / _fn).read_text(encoding="utf-8"))

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
