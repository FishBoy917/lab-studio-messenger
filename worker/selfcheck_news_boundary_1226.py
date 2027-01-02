# -*- coding: utf-8 -*-
"""selfcheck_news_boundary_1226.py — 3뉴스 채널 소재 경계·타겟 강화 + 벡터 플랫폼 정책 우려 1줄 소패치 자체점검 (2026-12-26 v1.2 · NB-9~13 1인칭 화법 102점)

DB·네트워크 없음. `python selfcheck_news_boundary_1226.py` → SELFCHECK OK n/n · exit 0 / 실패 FAIL · exit 1.
점검 범위
  NB-1  worker/mw_channel_config.py      — 등대·벡터·오늘의 한 장 target·tone·qm_tone·qm notes·NEWS_TARGET_FILTER(exclude+unless)·FALLBACK_TOPICS
  NB-2  worker/mw_routine_handlers.py    — 뉴스 RSS 쿼리·키워드·판독(마크) 프롬프트 + 1차 필터 예외(_news_target_drop)
  NB-3  worker/mw_a1_meeting.py          — 제작회의 판독 기준(등대·벡터) + 벡터 플랫폼 정책 우려 1줄
  NB-4  worker/mw_moa_trigger.py         — 뮤즈 뉴스 지시문 규칙·완성 예시(대본에 우려·대응 1줄 포함)·결과 JSON 템플릿
  NB-5  worker/mw_news_handoff.py        — is_vector_platform_policy + 벡터 플랫폼 정책 뉴스 우려·대응 1줄 필수 게이트
  NB-6  worker/mw_a1_producer.py         — 마크 QM ㉓(벡터 현장 우려 1줄)·벡터 대본 3트랙 범위
  NB-7  worker/selfcheck_channel_config.py — GOLD meeting_fit_block 동기
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_channel_config as C  # noqa: E402
import mw_moa_trigger as T  # noqa: E402
import mw_news_handoff as H  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_routine_handlers as R  # noqa: E402

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def _slen(t):
    return len("".join(str(t or "").split()))


RH = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
MT_SRC = (HERE / "mw_a1_meeting.py").read_text(encoding="utf-8")
PR = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")

_D = "배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외)"
_FLH = "시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지'"
_FVT = "1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')"

# ====================================================================== A. 채널 설정 — 소재 경계·타겟 (NB-1)
_lh = C.CHANNEL_CONFIG["lighthouse"]
_vt = C.CHANNEL_CONFIG["vector"]
_gk = C.CHANNEL_CONFIG["gakkeum"]

check("1 등대지기 target: 복지·지원금·연금·생활 경제·세금·공과금",
      all(x in _lh["target"] for x in ("복지", "지원금", "연금", "생활 경제", "세금", "공과금", "40~70대 시니어")), _lh["target"])
check("2 등대지기 tone: 40~70대 시니어 전용 6범위(복지·지원금·연금·일자리·생활 경제·세금·공과금) + 단순 건강·운동·식단 탈락",
      "40~70대 시니어 전용" in _lh["tone"] and "단순 건강·운동·식단·다이어트" in _lh["tone"]
      and "탈락" in _lh["tone"] and "① 복지" in _lh["tone"] and "④ 일자리" in _lh["tone"] and "⑥ 세금·공과금" in _lh["tone"], _lh["tone"][:90])
check("3 등대지기 tone: 옛 건강·감성·국뽕 범위 제거",
      "① 건강(당뇨·치매 등)" not in _lh["tone"] and "K-방산" not in _lh["tone"] and "감성(인생 이야기)" not in _lh["tone"])
check("4 벡터 target·tone: 배달 플랫폼(정산·등급·보험·의무화 포함) + 라이더 안전·현장 수익 / 일반 노동·제도 탈락",
      all(x in _vt["target"] for x in ("배달 플랫폼", "정책", "수수료", "배차", "약관", "단가", "라이더 안전", "현장 수익"))
      and "배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경" in _vt["tone"]
      and "일반 노동·제도 뉴스" in _vt["tone"] and "탈락" in _vt["tone"], _vt["tone"][:100])
check("5 오늘의 한 장 tone: 전국민 생활·제도·일반 시사·경제·건강 + 산재 처리·식단·건강 배정",
      all(x in _gk["tone"] for x in ("전국민", "생활·제도", "일반 시사", "경제", "건강", "산재 처리", "식단", "배정")), _gk["tone"][:100])
check("6 등대 qm_tone: 복지·지원금·연금·일자리·복지주택·생활 경제·세금·공과금 정보를",
      "복지·지원금·연금·일자리·복지주택·생활 경제·세금·공과금 정보를" in _lh["qm_tone"] and "복지·제도·건강·경제 정보를" not in _lh["qm_tone"])
check("7 등대 QM note ④-2 소재 경계 추가", any("④-2 소재 경계" in str(n) and "단순 건강·운동·식단" in str(n) for n in _lh["qm"]["notes"]))
check("8 벡터 QM note ⑥-2 플랫폼 정책 변경 우려·대응 1줄(정의 통일 · 집단 발언 귀속 금지)",
      any("⑥-2 플랫폼 정책 변경 우려·대응 1줄" in str(n) and "정산·등급·보험·의무화" in str(n)
          and "소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외" in str(n) and "집단 발언으로 귀속" in str(n)
          and "명예훼손" in str(n) for n in _vt["qm"]["notes"]))
check("9 오늘의 한 장 QM note ⑧ 소재 경계 추가",
      any("⑧ 소재 경계" in str(n) and "전국민 생활·제도·일반 시사·경제·건강 전용" in str(n) and "산재 처리·식단·건강" in str(n)
          for n in _gk["qm"]["notes"]))
check("10 벡터 QM note ⑧ 3트랙 B 범위: 플랫폼 정책·일반 노동 제도 fail",
      any(str(n).startswith("⑧ 주제 3트랙") and "배달 플랫폼" in str(n) and "정산·등급·보험·의무화" in str(n)
          and "일반 노동·제도 뉴스" in str(n) for n in _vt["qm"]["notes"]))
check("11 NEWS_TARGET_FILTER: lighthouse·vector 에 unless(예외어) 목록 존재 · gakkeum 은 없음",
      bool(C.NEWS_TARGET_FILTER["lighthouse"].get("unless")) and "지원" in C.NEWS_TARGET_FILTER["lighthouse"]["unless"]
      and bool(C.NEWS_TARGET_FILTER["vector"].get("unless")) and "라이더" in C.NEWS_TARGET_FILTER["vector"]["unless"]
      and not C.NEWS_TARGET_FILTER["gakkeum"].get("unless"))

# ====================================================================== B. 1차 필터 — 실제 실패 제목 + 오탐 제목 (unless 예외)
EX_F1 = "지중해식 식단에 운동·절식 결합하자 당뇨 발병 위험 31% 감소"
EX_F2 = "근로복지공단 산재 처리 120일 단축 및 사회보험 사각지대 해소 추진단 가동"
check("12 등대지기 1차 필터: '식단·당뇨 위험' 기사 → 제외어 일치·예외어 없음 → dropped",
      R._news_target_drop("lighthouse", EX_F1)[0] and not R._news_target_drop("lighthouse", EX_F1)[1], str(R._news_target_drop("lighthouse", EX_F1)))
check("13 등대지기 exclude: 치매·당뇨 단독어는 넣지 않는다(복지 제도 기사 보호)",
      "치매" not in C.NEWS_TARGET_FILTER["lighthouse"]["exclude"] and "당뇨" not in C.NEWS_TARGET_FILTER["lighthouse"]["exclude"])
LUNLESS = ["어르신 예방접종 무료 지원", "어르신 운동 지원금 신청", "혈압약 본인부담 경감"]
check("14 등대지기 unless 예외: 제도·지원 단어가 붙은 제목 3건은 통과(오탐 0)",
      all(R._news_target_drop("lighthouse", t)[0] and R._news_target_drop("lighthouse", t)[1] for t in LUNLESS),
      str([R._news_target_drop("lighthouse", t) for t in LUNLESS]))
check("15 벡터 1차 필터: '근로복지공단 산재 처리' 기사 → 제외어 일치·예외어 없음 → dropped",
      R._news_target_drop("vector", EX_F2)[0] and not R._news_target_drop("vector", EX_F2)[1], str(R._news_target_drop("vector", EX_F2)))
VUNLESS = ["배민 라이더 복지 정책 변경", "고용노동부, 배달 라이더 산재보험료 지원 정책", "플랫폼 라이더 건강보험료 지원 확대"]
check("16 벡터 unless 예외: 라이더·플랫폼 단어가 붙은 제목 3건은 통과(오탐 0)",
      all(R._news_target_drop("vector", t)[0] and R._news_target_drop("vector", t)[1] for t in VUNLESS),
      str([R._news_target_drop("vector", t) for t in VUNLESS]))
check("16b 하드 제외어(지자체 등)는 soft+unless 가 함께 있어도 무조건 탈락(결합 제목 포함)",
      R._news_target_drop("lighthouse", "서울시 기초연금 추가 지원 신청 안내") == ("서울시", "")
      and R._news_target_drop("lighthouse", "서울시 어르신 운동 지원금 신청 안내") == ("서울시", "")
      and R._news_target_drop("lighthouse", "경기도 예방접종 무료 지원") == ("경기도", "")
      and R._news_target_drop("gakkeum", "서울시 배달 수수료 안내")[1] == "")
check("17 벡터 exclude: '배달 라이더 산재보험 확대'·'배달 수수료 조정'·'이륜차 안전 정책'은 제외어 자체 없음",
      not R._news_target_drop("vector", "배달 라이더 산재보험 확대 02탄 - 테스트뉴스")[0]
      and not R._news_target_drop("vector", "배달 수수료 조정 논의 01탄 - 테스트뉴스")[0]
      and not R._news_target_drop("vector", "이륜차 안전 정책 발표 03탄 - 테스트뉴스")[0])
check("18 오늘의 한 장 1차 필터: 산재 처리·식단 건강 기사 통과(전에는 산재·건강검진·치매·당뇨로 막힘)",
      not R._news_target_drop("gakkeum", EX_F1)[0] and not R._news_target_drop("gakkeum", EX_F2)[0],
      str((R._news_target_drop("gakkeum", EX_F1), R._news_target_drop("gakkeum", EX_F2))))
check("19 오늘의 한 장 exclude: 배달·라이더·연금·지원금 등 전용 영역은 계속 제외",
      all(w in C.NEWS_TARGET_FILTER["gakkeum"]["exclude"] for w in ("배달", "라이더", "연금", "지원금", "정치", "갈등"))
      and bool(R._news_target_drop("gakkeum", "배달 수수료 조정 논의 01탄")[0])
      and bool(R._news_target_drop("gakkeum", "국민연금 인상 논의")[0]))
check("20 FALLBACK_TOPICS 등대: 건강·국뽕·인생이야기 제거 → 복지·연금·세금 주제",
      all(x not in "".join(C.FALLBACK_TOPICS["lighthouse"]) for x in ("당뇨", "치매", "K-방산", "인생 이야기"))
      and any("연말정산" in x for x in C.FALLBACK_TOPICS["lighthouse"]))

# ====================================================================== C. 쿼리·키워드·판독 프롬프트 (NB-2)
_lh_q = [q for g, q in R.NEWS_QUERIES if g == "등대지기"]
_vt_q = [q for g, q in R.NEWS_QUERIES if g == "벡터"]
_gk_q = [q for g, q in R.NEWS_QUERIES if g == "오늘의 한 장"]
check("21 등대 쿼리: 당뇨·치매·어르신 건강검진·K-방산·한국 세계 최초 제거",
      all(x not in " ".join(_lh_q) for x in ("당뇨", "치매", "어르신 건강검진", "K-방산", "한국 세계 최초")))
check("22 등대 쿼리: 생활경제·세금·공과금 쿼리 추가",
      all(any(k in q for q in _lh_q) for k in ("전기요금", "통신비 감면", "건강보험료", "연말정산", "에너지바우처")), " / ".join(_lh_q))
check("23 오늘의 한 장 쿼리: 건강 식단·산재 제도·노동 제도·내년 제도 4개 추가",
      all(any(k in q for q in _gk_q) for k in ("건강 식단", "산재 제도", "노동 제도 시행", "내년부터 달라지는 제도")), " / ".join(_gk_q))
check("24 벡터 쿼리 유지(12개) + 세무 축 4개 + 장비 축 4개 추가(세금·원천징수·소득세·프리랜서·헬멧·방한·블랙박스·거치대 → 20개)",
      len(_vt_q) == 20 and any("배달 수수료" in q for q in _vt_q) and any("배달의민족 쿠팡이츠" in q for q in _vt_q)
      and all(any(k in q for q in _vt_q) for k in ("세금", "원천징수", "소득세", "프리랜서", "헬멧", "방한", "블랙박스", "거치대")), str(len(_vt_q)))
_kw = R.NEWS_KEYWORDS
check("25 NEWS_KEYWORDS: 등대 복지·세금 키워드 추가·건강/방산/산재 단독어 제거",
      all(k in _kw for k in ("재산세", "자동차세", "공과금", "환급"))
      and all(k not in _kw for k in ("당뇨", "치매", "방산", "누리호", "산재", "교통안전", "도로")))
check("26 NEWS_KEYWORDS: 벡터 플랫폼 키워드(배달의민족·요기요·배달앱·배차·약관·정산) + 세무 키워드(세금·원천징수·소득세·프리랜서) 추가",
      all(k in _kw for k in ("배달의민족", "요기요", "배달앱", "배차", "약관", "정산"))
      and all(k in _kw for k in ("세금", "원천징수", "소득세", "프리랜서")))
_gkw = R.NEWS_KEYWORDS_GAKKEUM
check("27 NEWS_KEYWORDS_GAKKEUM: 건강·식단·산재·노동·제도 키워드 추가 + 등대 전용 세금·환급·은퇴는 제외",
      all(k in _gkw for k in ("건강", "식단", "산재", "노동", "제도", "정책", "공공요금"))
      and all(k not in _gkw for k in ("세금", "환급", "은퇴")), str([k for k in ("세금", "환급", "은퇴") if k in _gkw]))
check("28 판독 프롬프트: 등대지기 줄 — 크게 복지(일자리·복지주택 포함) + 1인칭 기준 + 단순 건강·운동·식단 제외",
      "등대지기(lighthouse)(40~70대 시니어 전용 — 크게 복지: 복지·지원금·연금·일자리·복지주택·생활 경제·세금/공과금 등 시니어 본인 실익" in RH
      and _FLH in RH and "단순 건강·운동·식단·다이어트 기사는 고르지 말 것" in RH)
check("29 판독 프롬프트: 벡터 줄 — 배달 플랫폼(정산·등급·보험·의무화 포함) + 일반 노동·제도 뉴스 제외",
      "배달 플랫폼 배민·배달의민족·쿠팡이츠·요기요·배달앱 등의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 + 라이더 안전·현장 수익 직결만" in RH
      and "일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 고르지 말 것" in RH)
check("30 판독 프롬프트: 오늘의 한 장 줄 — 전국민 생활·제도·일반 시사·경제·건강 + 산재 처리·식단·건강은 이 채널로",
      "③ 오늘의 한 장(gakkeum)(전국민 — 생활·제도·일반 시사·경제·건강 뉴스" in RH
      and "산재 처리·식단·건강 같은 일반 이슈는 이 채널로" in RH)
check("31 판독 프롬프트: 우선순위(시니어 제도·세금은 등대지기) + 1차 필터 예외 안내 + 벡터 정책 정의 통일",
      "오늘의 한 장은 전국민 일반 제도만 — 시니어 대상 복지·지원금·연금·일자리·복지주택·세금/공과금 소재는 등대지기로 보낸다" in RH
      and "제도·지원·플랫폼·라이더 단어가 함께 있으면 통과(예외)" in RH
      and "소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외" in RH and "집단 발언 귀속 금지" in RH)
check("32 판독 프롬프트: 기존 스키마 유지", '"channel":"lighthouse|vector|gakkeum"' in RH)
check("33 1차 필터 코드: _news_target_drop 헬퍼 + 'if ex and not keep:' 사용",
      "def _news_target_drop(" in RH and "if ex and not keep:" in RH and "ex, keep = _news_target_drop(ch, it[\"title\"])" in RH)

# ====================================================================== D. 제작회의 판독 기준 (NB-3)
check("34 제작회의 등대 판독 기준: 40~70대 시니어 전용 5범위 + 단순 건강·운동·식단 blocked",
      "[등대지기 판독 기준] 40~70대 시니어 전용" in MT_SRC and "단순 건강·운동·식단·다이어트 일반 기사" in MT_SRC
      and "blocked" in MT_SRC)
check("35 제작회의 옛 등대 범위(건강·감성·국뽕) 제거",
      "① 건강(당뇨·치매 등) ② 경제(연금·상속 등" not in MT_SRC and "K-방산·누리호" not in MT_SRC)
check("36 제작회의 벡터 판독 기준: 플랫폼 정책(정산·등급·보험·의무화) + 일반 노동·제도 뉴스 blocked",
      "B. 뉴스·이슈(배달 플랫폼 배민·배달의민족·쿠팡이츠·요기요·배달앱 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경과 라이더 안전·현장 수익 직결 이슈만)" in MT_SRC
      and "배달·라이더와 직결되지 않는 일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 blocked" in MT_SRC)
check("37 제작회의 벡터 기준: 플랫폼 정책 변경 뉴스면 현장 라이더 우려 1줄 요구 + 집단 발언 귀속 금지",
      "현장 라이더 입장의 현실적 우려 1줄" in MT_SRC and "실전 대응·확인 포인트 1줄" in MT_SRC and "출처 없는 집단 발언 귀속 금지" in MT_SRC)

# ====================================================================== E. 뮤즈 지시문 (NB-4)
check("38 _NEWS_RULES_VECTOR_CARD: 플랫폼 정책 정의 통일 + 우려/대응 1줄(rider_concern·action_point) 필수 + 배치·길이 배분",
      _D in T._NEWS_RULES_VECTOR_CARD and "rider_concern" in T._NEWS_RULES_VECTOR_CARD
      and "action_point" in T._NEWS_RULES_VECTOR_CARD and "정산·등급·보험·의무화" in T._NEWS_RULES_VECTOR_CARD
      and "첫 장면(①) 자막(text)" in T._NEWS_RULES_VECTOR_CARD and "108~124자 안에" in T._NEWS_RULES_VECTOR_CARD
      and "집단 발언으로 귀속하지 말고" in T._NEWS_RULES_VECTOR_CARD and "명예훼손" in T._NEWS_RULES_VECTOR_CARD)
check("39 _NEWS_RULES_VECTOR(photo_mixed)도 같은 규칙 포함",
      _D in T._NEWS_RULES_VECTOR and "rider_concern" in T._NEWS_RULES_VECTOR
      and "action_point" in T._NEWS_RULES_VECTOR and "집단 발언으로 귀속하지 말고" in T._NEWS_RULES_VECTOR)
_vtc = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD)
_vtm = json.loads(T._NEWS_EXAMPLE_VECTOR)
check("40 벡터 완성 예시 2종: rider_concern·action_point 포함(60자 이하)",
      all(isinstance(e.get("rider_concern"), str) and e.get("rider_concern").strip() and len(e["rider_concern"]) <= 60
          and isinstance(e.get("action_point"), str) and e.get("action_point").strip() and len(e["action_point"]) <= 60
          for e in (_vtc, _vtm)))
check("41 벡터 완성 예시 2종: 현장 우려 1줄이 1번 장면 자막·낭독에, 대응 1줄이 3번 장면 자막·낭독에 실제로 들어 있다",
      all("걱정" in e["scenes"][0]["text"] and "걱정" in e["scenes"][0]["tts"] for e in (_vtc, _vtm))
      and all(e["scenes"][2]["text"].split("\n")[0] == "내 정산표부터 챙겨 봐" and "정산표에서 빠진 금액부터 확인" in e["scenes"][2]["tts"] for e in (_vtc, _vtm))
      and all(_slen(s["tts"]) <= 60 for e in (_vtc, _vtm) for s in e["scenes"]))
check("42 벡터 완성 예시 2종 tts 공백 제외 합계 108~124자 (우려 1줄 포함하고도 계약 유지)",
      all(108 <= sum(_slen(s["tts"]) for s in e["scenes"]) <= 124 for e in (_vtc, _vtm)),
      str([sum(_slen(s["tts"]) for s in e["scenes"]) for e in (_vtc, _vtm)]))
check("43 벡터 완성 예시 2종 자막 줄 길이 상한(18자)·2줄 이하",
      all(len(e["scenes"][i]["text"].split("\n")) <= 2 and all(len(ln) <= 18 for ln in e["scenes"][i]["text"].split("\n")) for e in (_vtc, _vtm) for i in range(3)))
_hand = {"channel": "vector", "channel_name": "벡터 라이더 랩", "topic": "배달 수수료 인상 — 라이더 정산 변화",
         "slot_key": "news-1300", "run_date": "2026-12-23", "task_id": "3c9e5b1a-7d2f-4a8c-b6e0-9f1d3a5c7e2b",
         "keywords": ["배달", "수수료"], "facts": ["배달 앱 수수료가 인상된다."],
         "source": {"name": "한국경제", "date": "2026-12-23", "url": "https://example.com/a"},
         "article_summary": "수수료 인상", "meeting": {"result": "pass"}}
_dl = datetime(2026, 12, 26, 13, 30, tzinfo=T.KST)
_ins = T._news_instruction(_hand, _dl, _hand["task_id"])
check("44 벡터 뉴스 지시문: 규칙·예시·템플릿에 rider_concern·action_point",
      "rider_concern" in _ins and "action_point" in _ins and "현장 라이더 입장의 현실적 우려 1줄" in _ins
      and '"rider_concern":"..."' in _ins and '"action_point":"..."' in _ins)
check("45 벡터 뉴스 지시문: 대응·확인 포인트·60자·개행 금지·비정책은 빈 문자열 안내",
      "대응·확인 포인트 1줄" in _ins and "60자를 넘거나 줄바꿈이 있으면" in _ins and "빈 문자열로 두세요" in _ins)

# ====================================================================== F. 결과 JSON 게이트 (NB-5)
_TP = ["배달 수수료 인상 — 라이더 정산 변화", "배민·쿠팡이츠 배차 정책 변경", "배민 정산 방식 바뀐다",
       "쿠팡이츠 라이더 등급제 신설", "배민 라이더 보험 의무화", "배달 라이더 안전 정책 발표",
       "배민 라이더 정산 기준 공개", "배민 라이더 수수료 변경, 소비자 부담 논란",
       "배민 정산 개편…실적 개선 기대", "플랫폼 라이더 보험 의무화, 소비자 반발"]
_FP = [EX_F2, "라이더 하루 공감 이야기", "배달 라이더 안전 수칙", "배달 음식값 인상",
       "플랫폼 기업 주가 조정", "배달앱 소비자 요금 변경", "OTT 플랫폼 요금 인상", "플랫폼 노동자 정책 발표"]
check("46 is_vector_platform_policy: 정책 변경 표제어 10건(제외어 결합 3건 포함) → True (미탐 0)",
      all(H.is_vector_platform_policy(t) is True for t in _TP), str([t for t in _TP if not H.is_vector_platform_policy(t)]))
check("47 is_vector_platform_policy: 일반 노동·공감·소비자 가격·주가·OTT·플랫폼 노동자 8건 → False (오탐 0)",
      all(H.is_vector_platform_policy(t) is False for t in _FP), str([t for t in _FP if H.is_vector_platform_policy(t)]))


def _vh(ex):
    p = json.loads(ex) if isinstance(ex, str) else ex
    return p, {k: p.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}


_p, _h = _vh(T._NEWS_EXAMPLE_VECTOR_CARD)
_v, _o = H.validate_and_fix(dict(_p), {"key": "vector"}, None, _h)
check("48 플랫폼 정책 예시(우려·대응 필드 포함) → ok", _v == "ok", str(_o)[:120])
_p2 = dict(_p); _p2.pop("rider_concern")
_v, _o = H.validate_and_fix(_p2, {"key": "vector"}, None, _h)
check("49 rider_concern 없음 → skip(사유에 현장 우려·rider_concern)", _v == "skip" and "현장 우려" in str(_o) and "rider_concern" in str(_o), str(_o)[:120])
_p3 = dict(_p); _p3["action_point"] = "  "
_v, _o = H.validate_and_fix(_p3, {"key": "vector"}, None, _h)
check("50 action_point 공백 → skip", _v == "skip" and "action_point" in str(_o), str(_o)[:120])
_p4 = dict(_p); _p4["rider_concern"] = "가" * 61
_v, _o = H.validate_and_fix(_p4, {"key": "vector"}, None, _h)
check("51 rider_concern 61자 → skip(60자 이하)", _v == "skip" and "60자" in str(_o), str(_o)[:120])
_p5 = dict(_p); _p5["rider_concern"] = "가" * 60; _p5["action_point"] = "나" * 60
_v, _o = H.validate_and_fix(_p5, {"key": "vector"}, None, _h)
check("52 60자 경계 → ok", _v == "ok", str(_o)[:120])
_p6 = dict(_p); _p6["rider_concern"] = 123
_v, _o = H.validate_and_fix(_p6, {"key": "vector"}, None, _h)
check("53 rider_concern 이 문자열이 아님 → skip", _v == "skip" and "문자열" in str(_o), str(_o)[:120])
_p7 = dict(_p); _p7["rider_concern"] = "수수료 걱정\n두 줄"
_v, _o = H.validate_and_fix(_p7, {"key": "vector"}, None, _h)
check("54 rider_concern 에 개행 → skip(한 줄)", _v == "skip" and "개행" in str(_o), str(_o)[:120])
_p8 = dict(_p); _p8["rider_concern"] = "수수료 999원 인상 걱정"
_v, _o = H.validate_and_fix(_p8, {"key": "vector"}, None, _h)
check("55 우려 문장에 facts 밖 숫자 토큰(999) → skip", _v == "skip" and "facts 밖 숫자" in str(_o) and "999" in str(_o), str(_o)[:120])
_p9 = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD)
_p9["topic"] = "라이더 하루 공감 이야기"; _p9.pop("rider_concern"); _p9.pop("action_point")
_h9 = dict(_h); _h9["topic"] = "라이더 하루 공감 이야기"
_v, _o = H.validate_and_fix(_p9, {"key": "vector"}, None, _h9)
check("56 비정책 벡터 주제(공감)는 우려 필드 없이도 ok", _v == "ok", str(_o)[:120])
_p10 = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD)
_p10["topic"] = "배민 정산 방식 바뀐다"; _p10.pop("rider_concern"); _p10.pop("action_point")
_h10 = dict(_h); _h10["topic"] = ""
_v, _o = H.validate_and_fix(_p10, {"key": "vector"}, None, _h10)
check("57 handoff topic 이 비어도 payload topic 이 정책 변경이면 게이트 적용 → skip", _v == "skip" and "현장 우려" in str(_o), str(_o)[:120])
_p11 = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD)
_p11["topic"] = ""; _p11.pop("rider_concern"); _p11.pop("action_point")
_h11 = dict(_h); _h11["topic"] = ""
_v, _o = H.validate_and_fix(_p11, {"key": "vector"}, None, _h11)
check("58 topic 둘 다 비면 skip(정책 여부 판정 불가)", _v == "skip" and "topic 없음" in str(_o), str(_o)[:120])
_h12 = dict(_h); _h12["facts"] = ["배달 앱 수수료가 인상된다."]; _h12["source"] = {"name": "한국경제", "date": "", "url": ""}
_p12 = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD); _p12["rider_concern"] = "수수료 999원 인상 걱정"; _p12["action_point"] = "정산표 확인"
_v, _o = H.validate_and_fix(_p12, {"key": "vector"}, None, _h12)
check("58b facts·source·topic 에 숫자가 하나도 없어도 우려 문장의 임의 숫자(999) → skip",
      _v == "skip" and "facts 밖 숫자" in str(_o) and "999" in str(_o), str(_o)[:120])
_lhx = json.loads(T._NEWS_EXAMPLE_LIGHTHOUSE_CARD)
_lv, _lo = H.validate_and_fix(dict(_lhx), {"key": "lighthouse"}, None, _vh(T._NEWS_EXAMPLE_LIGHTHOUSE_CARD)[1])
check("59 등대지기 검증은 영향 0(골든 예시 ok)", _lv == "ok", str(_lo)[:120])

# ====================================================================== G. 마크 QM (NB-6)
check("60 QM ㉓: 벡터 플랫폼 정책 변경 뉴스면 현장 라이더 우려 1줄 요구(정의 통일) + 집단 발언 귀속·허위·비방 fail",
      _D in P.QM_NEWS_BLOCK and "현장 라이더 입장의 현실적 우려 1줄" in P.QM_NEWS_BLOCK
      and "실전 대응·확인 포인트 1줄" in P.QM_NEWS_BLOCK and "정산·등급·보험·의무화" in P.QM_NEWS_BLOCK
      and "집단 발언으로 귀속" in P.QM_NEWS_BLOCK and "명예훼손" in P.QM_NEWS_BLOCK)
check("61 NEWS_QM_KEYS 는 5키(㉑~㉕ · NB-13 item25_first_person 추가)",
      tuple(P.NEWS_QM_KEYS) == ("item21_news_hook", "item22_number_cap", "item23_action_line", "item24_easy_words", "item25_first_person"))
check("62 QM_NEWS_BLOCK 머리말 ㉑~㉔ 유지 + 벡터 백스톱 동작",
      "㉑~㉔" in P.QM_NEWS_BLOCK
      and P._news_verdict_backstop({"overall": "pass", "items": {k: {"pass": True} for k in P.NEWS_QM_KEYS}})["overall"] == "pass"
      and P._news_verdict_backstop({"overall": "pass", "items": {k: {"pass": True} for k in P.NEWS_QM_KEYS if k != "item23_action_line"}})["overall"] == "fail")
check("63 compose_script 벡터 3트랙 B 범위(정산·등급·보험·의무화 포함)",
      "B. 뉴스·이슈(배달 플랫폼 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 + 라이더 안전·현장 수익 직결만)" in PR)

# ====================================================================== H. QM·카드 조립 런타임 확인 + GOLD 동기 (NB-7)
_t_lh = C.channel_audit_template("lighthouse")
_t_vt = C.channel_audit_template("vector")
_t_gk = C.channel_audit_template("gakkeum")
check("64 QM 프롬프트 런타임 조립: card_only 기본에서 등대 ④-2·벡터 ⑥-2·오늘의 한 장 ⑧ 소재 경계가 실제로 들어간다",
      "④-2 소재 경계" in _t_lh and "⑥-2 플랫폼 정책 변경 우려·대응 1줄" in _t_vt and "⑧ 소재 경계" in _t_gk)
check("64b 정책 정의 문구가 NB-1 ⑥-2·NB-2 판독 줄·NB-4 규칙 2종·NB-6 QM ㉓ 에 문자 그대로 같다",
      any(_D in str(n) for n in C.CHANNEL_CONFIG["vector"]["qm"]["notes"]) and _D in RH
      and _D in T._NEWS_RULES_VECTOR_CARD and _D in T._NEWS_RULES_VECTOR and _D in P.QM_NEWS_BLOCK)
_fit = C.fit_criteria_text()
check("65 fit_criteria_text: 새 등대·벡터·오늘의 한 장 tone 반영",
      "40~70대 시니어 전용" in _fit and "배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱)" in _fit and "전국민 생활·제도" in _fit)
_gold_src = (HERE / "selfcheck_channel_config.py").read_text(encoding="utf-8")
check("66 selfcheck_channel_config GOLD meeting_fit_block 이 새 fit_criteria_text 와 동기",
      ("GOLD[\"misc\"][\"meeting_fit_block\"] = " + json.dumps(_fit, ensure_ascii=False)) in _gold_src)

# ====================================================================== I. 1인칭 화법 보강 (NB-9 ~ NB-13 · 2026-12-26 17:42·17:44 대표님 지시)
check("67 등대지기 tone: 크게 복지 + 일자리·복지주택 + 1인칭 기준 문구",
      "크게 복지" in _lh["tone"] and "복지주택" in _lh["tone"] and "④ 일자리" in _lh["tone"]
      and _FLH in _lh["tone"] and "시점으로 전달한다" in _lh["tone"])
check("68 등대지기 tone·qm_tone: 자부심·국뽕·감성 기준 없음",
      all(x not in (_lh["tone"] + _lh["qm_tone"]) for x in ("국뽕", "자부심", "K-방산", "누리호", "감성")))
check("69 등대지기 target: 복지(연금·지원금·일자리·복지주택) 반영",
      all(x in _lh["target"] for x in ("일자리", "복지주택", "연금", "지원금", "40~70대 시니어")))
check("70 등대지기 qm_tone: 1인칭 기준 문구 + 제3자 기사 전달체 금지",
      _FLH in _lh["qm_tone"] and "제3자 기사 전달체·뉴스 요약체로 끝내지 않는다" in _lh["qm_tone"])
check("71 등대지기 QM note ④-3 1인칭 기준 + ④-2 일자리·복지주택",
      any("④-3 1인칭 기준" in str(n) and _FLH in str(n) and "fail" in str(n) for n in _lh["qm"]["notes"])
      and any("④-2 소재 경계" in str(n) and "일자리·복지주택" in str(n) for n in _lh["qm"]["notes"]))
check("72 벡터 tone: 1인칭 시점 직접 전달 문구",
      _FVT in _vt["tone"] and "이어야 pass" in _vt["tone"])
check("73 벡터 qm_tone: 1인칭 시점 직접 전달 문구", _FVT in _vt["qm_tone"])
check("74 벡터 QM note ⑥-3 1인칭 시점",
      any("⑥-3 1인칭 시점" in str(n) and _FVT in str(n) and "fail" in str(n) for n in _vt["qm"]["notes"]))
check("75 FALLBACK_TOPICS 등대: 일자리·복지주택 2개 추가",
      any("노인 일자리" in x for x in C.FALLBACK_TOPICS["lighthouse"]) and any("복지주택" in x for x in C.FALLBACK_TOPICS["lighthouse"]))
check("76 등대 쿼리: 노인 일자리·복지주택 공공임대 2개 추가",
      any("노인 일자리" in q for q in _lh_q) and any("복지주택" in q for q in _lh_q))
check("77 NEWS_KEYWORDS: 등대 일자리·복지주택·공공임대 추가(기존 제외 단어 없음)",
      all(k in _kw for k in ("노인일자리", "복지주택", "공공임대")) and all(k not in _kw for k in ("당뇨", "치매", "방산", "산재")))
check("78 판독 프롬프트: 등대 1인칭 기준 + 크게 복지(일자리·복지주택)",
      _FLH in RH and "크게 복지: 복지·지원금·연금·일자리·복지주택·생활 경제·세금/공과금" in RH)
check("79 판독 프롬프트: 벡터 1인칭 시점 직접 전달",
      _FVT in RH and "고르지 말 것. 화법은 1인칭 시점 직접 전달" in RH)
check("80 판독 프롬프트 facts 줄: 등대 소재별 항목(연금·지원금 / 일자리·복지주택) + 출처 없는 자격·소득 기준 금지 + 벡터 내 콜·내 단가",
      "연금·지원금 소재는 내 연금·지원금이 어떻게 바뀌는지·대상·신청 기간·마감·금액을" in RH
      and "일자리·복지주택 소재는 대상·자격·신청 기간·마감·내가 뭘 챙겨야 하는지를 포함한다" in RH
      and "출처에 없는 자격·소득 기준·금액은 지어내지 않는다" in RH and "내 콜·내 단가에 미치는 영향" in RH)
check("81 제작회의 등대 기준: 주제 축 크게 복지 + 일자리·복지주택 + 1인칭 기준",
      "주제 축은 크게 복지" in MT_SRC and "④ 일자리" in MT_SRC and "복지주택·공공임대" in MT_SRC and _FLH in MT_SRC)
check("82 제작회의 벡터 기준: 1인칭 시점 직접 전달", _FVT in MT_SRC and "현장 라이더 본인이 직접 말하고 전하는 느낌" in MT_SRC)
check("83 _NEWS_RULES_LIGHTHOUSE(_CARD): 1인칭 기준 화법 규칙 포함",
      _FLH in T._NEWS_RULES_LIGHTHOUSE and _FLH in T._NEWS_RULES_LIGHTHOUSE_CARD
      and "제3자 기사 전달체·뉴스 요약체" in T._NEWS_RULES_LIGHTHOUSE_CARD)
check("84 _NEWS_RULES_VECTOR(_CARD): 1인칭 시점 화법 규칙 포함",
      _FVT in T._NEWS_RULES_VECTOR and _FVT in T._NEWS_RULES_VECTOR_CARD)
_lhc2 = json.loads(T._NEWS_EXAMPLE_LIGHTHOUSE_CARD)
_lhm2 = json.loads(T._NEWS_EXAMPLE_LIGHTHOUSE)
check("85 등대 완성 예시 2종: 1인칭 기준 화법(내가·내) 반영",
      all(("내가" in e["scenes"][0]["text"] and "내가" in e["scenes"][0]["tts"] and "내" in e["scenes"][1]["text"]
           and "오늘 내가" in e["scenes"][2]["text"] and "내 부모님도" in e["scenes"][3]["text"]) for e in (_lhc2, _lhm2)))
check("86 등대 완성 예시 2종 tts 합계 142~200자",
      all(142 <= sum(_slen(s["tts"]) for s in e["scenes"]) <= 200 for e in (_lhc2, _lhm2)),
      str([sum(_slen(s["tts"]) for s in e["scenes"]) for e in (_lhc2, _lhm2)]))
check("87 등대 완성 예시 2종 자막 줄 ≤16자·2줄 이하",
      all(len(e["scenes"][i]["text"].split("\n")) <= 2 and all(len(ln) <= 16 for ln in e["scenes"][i]["text"].split("\n"))
          for e in (_lhc2, _lhm2) for i in range(4)))
check("88 벡터 완성 예시 2종: 1인칭 시점(내 단가·내 정산) 반영",
      all("내 단가" in e["scenes"][0]["text"] and "내 단가" in e["scenes"][0]["tts"]
          and "내 정산" in e["scenes"][1]["text"] and "내 정산표" in e["scenes"][2]["text"] for e in (_vtc, _vtm)))
check("89 벡터 완성 예시 2종 rider_concern·action_point 1인칭",
      all(e["rider_concern"] == "수수료 오르면 내 단가 줄까 걱정" and e["action_point"] == "내 정산표에서 빠진 금액부터 확인" for e in (_vtc, _vtm)))
check("90 뮤즈 지시문 작성 규칙: 1인칭 화법 줄(등대·벡터) 실림",
      "화법: 등대지기 = " + _FLH in _ins and "벡터 라이더 랩 = " + _FVT in _ins
      and "제3자 기사 전달체·뉴스 요약체로만 쓰면 반려됩니다" in _ins)
_h_ins_lh = T._news_instruction({**_hand, "channel": "lighthouse", "channel_name": "등대지기"}, _dl, _hand["task_id"])
check("90b 등대 뮤즈 지시문에도 1인칭 규칙·1인칭 예시 실림", _FLH in _h_ins_lh and "내가 65세라면" in _h_ins_lh)
check("91 QM ㉕ 1인칭 화법(first_person) 문구 + 등대·벡터 정의",
      "㉕ 1인칭 화법(first_person)" in P.QM_NEWS_BLOCK and "item25_first_person" in P.QM_NEWS_BLOCK
      and _FLH in P.QM_NEWS_BLOCK and _FVT in P.QM_NEWS_BLOCK)
check("91b NEWS_QM_KEYS 에 item25_first_person 포함", "item25_first_person" in P.NEWS_QM_KEYS and len(P.NEWS_QM_KEYS) == 5)
_v25ok = {"overall": "pass", "items": {k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS}}
_v25miss = {"overall": "pass", "items": {k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS if k != "item25_first_person"}}
_v25fail = {"overall": "pass", "items": {**{k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS}, "item25_first_person": {"pass": False, "evidence": "기사 요약체"}}}
check("92 QM 백스톱: ㉕ 모두 pass→pass · item25 빠지면 fail · false 면 fail",
      P._news_verdict_backstop(dict(_v25ok)).get("overall") == "pass"
      and P._news_verdict_backstop(dict(_v25miss)).get("overall") == "fail"
      and "item25_first_person" in (P._fatal_list(P._news_verdict_backstop(dict(_v25miss))) or [])
      and P._news_verdict_backstop(dict(_v25fail)).get("overall") == "fail")
_p_prompt = P._audit_prompt({"news_issue": True, "recent_chart_types": []}, C.get_channel("lighthouse"),
                            {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}, [])
check("93 마크 QM 프롬프트(news_issue)에 ㉕·item25_first_person 포함 + 머리말 ㉑~㉔ 호환 유지",
      "㉕ 1인칭 화법(first_person)" in _p_prompt and "item25_first_person" in _p_prompt and "㉑~㉔" in P.QM_NEWS_BLOCK)
check("94 채널 QM 프롬프트 런타임: 등대 ④-3 · 벡터 ⑥-3 1인칭 화법 실림",
      "④-3 1인칭 기준" in _t_lh and _FLH in _t_lh and "⑥-3 1인칭 시점" in _t_vt and _FVT in _t_vt)
check("95 오늘의 한 장 1인칭 화법·형식 변경 0: gakkeum tone·qm_tone·규칙·예시에 1인칭 화법 없음",
      "1인칭" not in _gk["tone"] and "1인칭" not in _gk["qm_tone"] and "1인칭" not in T._NEWS_RULES_GAKKEUM
      and "1인칭" not in T._NEWS_EXAMPLE_GAKKEUM and "내 콜" not in _gk["tone"])
check("96 fit_criteria_text: 등대 새 tone(크게 복지·일자리·복지주택·1인칭) + 벡터 1인칭",
      _FLH in _fit and "④ 일자리" in _fit and _FVT in _fit)
check("97 오늘의 한 장 경계(등대 전용)에 일자리·복지주택 반영 — tone·QM note ⑧·판독 프롬프트 2줄",
      "등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)" in _gk["tone"]
      and any("⑧ 소재 경계" in str(n) and "일자리·복지주택" in str(n) for n in _gk["qm"]["notes"])
      and "등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)·벡터 전용(배달 플랫폼·라이더) 영역과 정치·갈등은 제외" in RH
      and "시니어 대상 복지·지원금·연금·일자리·복지주택·세금/공과금 소재는 등대지기로 보낸다" in RH)

if fails:
    print("FAIL ·", len(fails), "/", total)
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total} · exit 0")
