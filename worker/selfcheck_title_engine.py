# -*- coding: utf-8 -*-
"""selfcheck_title_engine.py — 2027-01-01 TE: 6채널 제목·첫 2초 엔진 규칙(조건·기간·반전·결과 약속 중 최소 2가지) 프롬프트 반영 자체점검.

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. 쉼표의자리·쉼표 직구템 — comma_script_rules_text 에 엔진 1줄(제목 + ① 첫 2초) · 기존 스펙 나열 금지·가격 금지 유지
  B. 눈깜빡 — compose_script 영어 프롬프트 ENGINE RULE 1줄(제목 + 첫 2초 · at least 2 of 4) · 영어 15초 유지
  C. 등대지기·벡터 라이더 랩 — compose_script 비뉴스 블록 2곳 + _NEWS_RULES_* 4종(카드·혼합)에 엔진 1줄
  D. 오늘의 한 장 — _NEWS_RULES_GAKKEUM + _news_instruction(gakkeum)
  E. 6채널 전수 커버리지 · 과장·허위 금지 문구 동반 · 새 하드 게이트 없음(프롬프트 전용)
"""
import inspect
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


import mw_a1_producer as P  # noqa: E402
import mw_moa_trigger as T  # noqa: E402

KO_TERMS = ("조건(", "기간(", "반전(", "결과 약속(")
KO_BAN = "허위 클릭베이트 금지"

# ====================================================================== A. 쉼표의자리·쉼표 직구템
_rules_c = P.comma_script_rules_text({"topic": "무선 청소기", "price": 19900}, P._channel("comma"))
_rules_f = P.comma_script_rules_text({"topic": "무선 청소기", "price": 19900}, P._channel("commafinds"))
check("A1 쉼표의자리 — 제목·첫 2초 엔진(하드) 1줄(제목 + ① 첫 2초 자막·낭독)",
      "제목·첫 2초 엔진(하드)" in _rules_c and "제목과 ① 첫 장면의 첫 2초 자막(text)·낭독(tts)" in _rules_c
      and "최소 2가지를 반드시 넣는다" in _rules_c, _rules_c[:120])
check("A2 쉼표의자리 — 4요소(조건·기간·반전·결과 약속) 전부 명시 + 허위 클릭베이트 금지",
      all(t in _rules_c for t in KO_TERMS) and KO_BAN in _rules_c and "구체 숫자·비교·기간" in _rules_c)
check("A3 쉼표 직구템 — 같은 엔진 1줄 포함",
      "제목·첫 2초 엔진(하드)" in _rules_f and all(t in _rules_f for t in KO_TERMS) and KO_BAN in _rules_f)
check("A4 쉼표 — 기존 규칙 유지(첫 3초 스펙 나열 금지·가격('원') 금지·제목 가격 금지)",
      "스펙 나열 금지(하드 규칙)" in _rules_c and "가격('원')" in _rules_c
      and "가격('원')은 제목에 넣지 마라" in _rules_c)
_appeal = P._comma_appeal_line({"sourcing_evidence": "겨울 현관 미끄럼 방지 수요", "hook": "현관 미끄럼 끝"})
check("A5 쉼표 — 소구 이유 1줄(내부 수치 인용 금지) 그대로",
      "수요 근거: 겨울 현관 미끄럼 방지 수요" in _appeal and "내부 수치(검색량·경쟁강도·판매량·원가·마진)" in _appeal
      and "인용하지 말고" in _appeal)

# ====================================================================== B. 눈깜빡(영어)
_cs = inspect.getsource(P.compose_script)
_en = "\n".join([ln for ln in _cs.split("\n") if "ENGINE RULE" in ln])
check("B1 눈깜빡 — compose_script 영어 프롬프트 ENGINE RULE 1줄",
      "ENGINE RULE (title + first 2 seconds — hard)" in _cs and "at least 2 of" in _en
      and "CONDITION" in _en and "DURATION (15 seconds)" in _en and "TWIST" in _en and "RESULT PROMISE" in _en)
check("B2 눈깜빡 — 제목과 첫 2초(scene 1 text+tts) 둘 다 + 허위 클릭베이트 금지",
      "the title AND the first 2 seconds of scene 1 (text + tts)" in _cs
      and "No false or exaggerated clickbait" in _cs and "real 15-second stare" in _cs)
check("B3 눈깜빡 — 기존 규격 유지(첫 컷 24자·숫자 15·영어 제목)",
      "stays ≤24 chars with the number 15" in _cs and "title in English" in _cs
      and "text 는 영어 24자 이내에 숫자 15 포함" in _cs)

# ====================================================================== C. 등대지기·벡터 라이더 랩
_news_names = ("_NEWS_RULES_LIGHTHOUSE", "_NEWS_RULES_LIGHTHOUSE_CARD",
               "_NEWS_RULES_VECTOR", "_NEWS_RULES_VECTOR_CARD")
for _n in _news_names:
    _v = getattr(T, _n)
    check(f"C {_n} — 제목(title)·첫 2초 엔진 1줄 + 4요소 + 허위 금지",
          "🔥 제목·첫 2초 엔진" in _v and "제목(title)과 첫 장면의 첫 2초 자막(text)·낭독(tts)" in _v
          and all(t in _v for t in KO_TERMS) and "최소 2가지" in _v and KO_BAN in _v, _v[:120])
check("C5 등대·벡터 규칙 — 숫자 ≤2·title ≤40자 유지 문구 동반",
      "숫자 ≤2·title ≤40자" in T._NEWS_RULES_LIGHTHOUSE_CARD and "숫자 ≤2·title ≤40자" in T._NEWS_RULES_VECTOR_CARD
      and "숫자 ≤2·title ≤40자" in T._NEWS_RULES_LIGHTHOUSE and "숫자 ≤2·title ≤40자" in T._NEWS_RULES_VECTOR)
check("C6 등대·벡터 — 기존 첫 3초 훅 규칙 유지",
      "첫 3초 손익 훅" in T._NEWS_RULES_LIGHTHOUSE_CARD and "첫 3초 손익 훅" in T._NEWS_RULES_LIGHTHOUSE
      and "현장 불편·문제 1문장(기사 요약·헤드라인 금지)" in T._NEWS_RULES_VECTOR_CARD
      and "① 현장 불편·문제 1문장 →" in T._NEWS_RULES_VECTOR)
_msrc = (HERE / "mw_moa_trigger.py").read_text(encoding="utf-8")
check("C7 mw_moa_trigger.py — 뉴스 규칙 엔진 1줄 5곳(등대 2·벡터 2·한 장 1) 정확히",
      _msrc.count("🔥 제목·첫 2초 엔진") == 5, f"count={_msrc.count('🔥 제목·첫 2초 엔진')}")
check("C8 compose_script 비뉴스 블록 2곳(등대·벡터)에 엔진 1줄",
      _cs.count("제목·첫 2초 엔진(하드)") == 2, f"count={_cs.count('제목·첫 2초 엔진(하드)')}")

# ====================================================================== D. 오늘의 한 장(gakkeum)
_g = T._NEWS_RULES_GAKKEUM
check("D1 _NEWS_RULES_GAKKEUM — 제목·표지·첫 tts 엔진 1줄 + 4요소 + 허위 금지",
      "🔥 제목·첫 2초 엔진" in _g and "title(유튜브 제목)·cover(표지 제목·부제)와 첫 tts(표지)" in _g
      and all(t in _g for t in KO_TERMS) and "최소 2가지" in _g and KO_BAN in _g, _g[:120])
check("D2 오늘의 한 장 — 기존 표지 규격 유지 문구 동반(18자·26자·금지어)",
      "표지 제목 ≤18자·부제 ≤26자·금지어(무료·0원)" in _g and "cover: title ≤18자 · sub 1줄(≤26자" in _g)

os.environ.pop("NEWS_VISUAL_MODE", None)
hand = {"channel": "lighthouse", "channel_name": "등대지기", "topic": "기초연금 인상 — 월 최대 34만 원",
        "slot_key": "news-0900", "run_date": "2026-12-23", "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
        "keywords": ["기초연금"], "facts": ["2026년 기초연금은 월 최대 34만 원까지 지급된다."],
        "source": {"name": "보건복지부", "date": "2026-12-23", "url": "https://www.mohw.go.kr/a"},
        "article_summary": "기초연금이 오른다.", "meeting": {"result": "pass"}}
dl = datetime(2026, 12, 24, 1, 30, tzinfo=T.KST)
ins_lh = T._news_instruction(hand, dl, hand["task_id"])
ins_vt = T._news_instruction({**hand, "channel": "vector", "channel_name": "벡터 라이더 랩"}, dl, hand["task_id"])
ins_g = T._news_instruction({**hand, "channel": "gakkeum", "channel_name": "오늘의 한 장",
                             "topic": "버스요금 인상 — 내년 상반기 10% 오른다"}, dl, hand["task_id"])
check("D3 card_only 지시문 3종(등대·벡터·한 장)에 엔진 규칙 실제 포함",
      all("🔥 제목·첫 2초 엔진" in x and "최소 2가지" in x for x in (ins_lh, ins_vt, ins_g)))
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
ins_lh_p = T._news_instruction(hand, dl, hand["task_id"])
ins_vt_p = T._news_instruction({**hand, "channel": "vector", "channel_name": "벡터 라이더 랩"}, dl, hand["task_id"])
os.environ.pop("NEWS_VISUAL_MODE", None)
check("D4 photo_mixed 지시문 2종(등대·벡터)에도 엔진 규칙 포함",
      "🔥 제목·첫 2초 엔진" in ins_lh_p and "🔥 제목·첫 2초 엔진" in ins_vt_p)

# ====================================================================== E. 6채널 전수 커버리지 · 프롬프트 전용
_cov = {
    "쉼표의자리": "제목·첫 2초 엔진(하드)" in _rules_c,
    "쉼표 직구템": "제목·첫 2초 엔진(하드)" in _rules_f,
    "벡터 라이더 랩": ("🔥 제목·첫 2초 엔진" in (T._NEWS_RULES_VECTOR_CARD + T._NEWS_RULES_VECTOR)
                    and "제목·첫 2초 엔진(하드)" in _cs),
    "등대지기": ("🔥 제목·첫 2초 엔진" in (T._NEWS_RULES_LIGHTHOUSE_CARD + T._NEWS_RULES_LIGHTHOUSE)
               and "제목·첫 2초 엔진(하드)" in _cs),
    "오늘의 한 장": "🔥 제목·첫 2초 엔진" in _g,
    "눈깜빡": "ENGINE RULE (title + first 2 seconds — hard)" in _cs,
}
check("E1 6채널 전수 커버리지 — 모든 채널 생성 프롬프트에 엔진 규칙 존재",
      len(_cov) == 6 and all(_cov.values()), json.dumps(_cov, ensure_ascii=False))
_psrc = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
check("E2 producer — 엔진 1줄 4곳(쉼표 규칙 1[2채널 공용] + 영어 1 + 등대 1 + 벡터 1) 정확히",
      _psrc.count("제목·첫 2초 엔진(하드)") == 3
      and _psrc.count("ENGINE RULE (title + first 2 seconds — hard)") == 1,
      f"ko={_psrc.count('제목·첫 2초 엔진(하드)')} en={_psrc.count('ENGINE RULE (title + first 2 seconds — hard)')}")
check("E3 프롬프트 전용(새 하드 게이트 없음) — _comma_title_ok·검증 함수 시그니처 그대로",
      P._comma_title_ok("녹슨 욕실 선반, 못 없이 붙여 교체") is True
      and P._comma_title_ok("무선 청소기 2개 19,900원") is False
      and "def _validate_script(data: dict, english: bool = False, conf: dict | None = None, news: bool = False) -> bool:" in _psrc
      and "def _comma_title_ok(title: str) -> bool:" in _psrc)
if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")

