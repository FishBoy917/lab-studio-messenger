# -*- coding: utf-8 -*-
"""selfcheck_comma_fallback.py — 쉼표 2채널 템플릿 폴백 대본 안전장치 자체점검 (2026-12-24 CB · v1.2)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① _cut_words 는 어절 경계에서 자르고 단어 중간을 자르지 않는다
② COMMA_NUM_UNIT_RE 가 규격 단위(W·V·mAh·Hz·인치·p·P·종이 규격 A4/B4)를 개수/규격 수치로 인식하고, 단위 뒤 영문자(3pack·40Watt)는 오인식하지 않는다
③ 템플릿 폴백의 '딱 하나 아쉬운 점'은 cautions 에서만 고른다(스펙·옵션 값 '옵션 검정색'을 단점으로 쓰지 않는다) · 공개 스펙 필터가 내부 표기(제휴용·사입용·직구용·옵션 …)와 검수 메모를 뺀다 · LLM 규칙에 옵션 표기 금지 문장
④ 템플릿 폴백 첫 컷 표시 필드(badge·sub·head·자막 2줄)에 단어 중간 잘림이 없다(+ 소스 회귀 first[:12] 금지)
⑤ 규격 수치(40W)·긴 규격(10000mAh 19,900원)·종이 규격(B4 11,540원) 상품의 폴백 대본이 _comma_validate(개수/규격+가격·한 줄 12자·딱 하나)를 통과한다
⑥ 기존 동작 유지(2026-12-26 SF 개정): cautions 첫 항목이 단점, ① 첫 2초 고충 훅(가격 없음), ④ 본문 후반 규격+가격·질문 문구
"""
import inspect
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_a1_producer as P  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def boundary_ok(src, out, limit):
    """out 이 src 의 앞부분이고 src 의 다음 글자가 공백(어절 경계)이면 True(전체와 같으면 당연히 True)."""
    return out == src or (0 < len(out) <= limit and src.startswith(out) and len(src) > len(out) and src[len(out)] == " ")


CONF = P._channel("commafinds")
CONF_DOM = P._channel("comma")
ORTH = "Ortizan 블루투스 스피커 40W IP7 검정색"
ORT = {
    "topic": ORTH, "price": 32696,
    "product_info": {"specs": ["옵션 검정색", "40W", "블루투스"], "selling_points": ["IP7 방수"],
                     "cautions": [], "delivery_days": "12월 28일~30일", "shipping_fee": 0},
    "hook": "물에 빠져도 울리는 40W 스피커",
}

# ---------------------------------------------------------------- ① _cut_words 어절 경계
check("① _cut_words 경계에서 끝나면 그대로(12자)", P._cut_words(ORTH, 12) == "Ortizan 블루투스", P._cut_words(ORTH, 12))
check("① _cut_words 단어 중간이면 앞 어절까지(10자)", P._cut_words(ORTH, 10) == "Ortizan", P._cut_words(ORTH, 10))
check("① _cut_words 공백 포함 경계(8자)", P._cut_words(ORTH, 8) == "Ortizan", P._cut_words(ORTH, 8))
check("① _cut_words 기존 예(8자)", P._cut_words("가나다 라마바 사아자차", 8) == "가나다 라마바")
check("① _cut_words 상한 이하면 그대로", P._cut_words("IP7 방수", 12) == "IP7 방수")
for _lim in (8, 10, 12, 14):
    _s = P._cut_words(ORTH, _lim)
    check(f"① _cut_words({_lim}) 어절 중간 잘림 0", boundary_ok(ORTH, _s, _lim), _s)

# ---------------------------------------------------------------- ② 규격 단위
for _u in ("Ortizan 블루투스 스피커 40W IP7 검정색", "보조배터리 10000mAh", "USB 5V", "진동 5000Hz", "24인치 모니터", "필터 3p", "필터 3P"):
    check(f"② 규격 단위 인식: {_u[:18]}", bool(P.COMMA_NUM_UNIT_RE.search(_u)))
check("② 단위 없는 상품명은 오인식 없음", not P.COMMA_NUM_UNIT_RE.search("브리타 정수기 필터 막스트라"))
check("② 단위 뒤 영문자 경계: 3pack 오인식 없음", not P.COMMA_NUM_UNIT_RE.search("필터 3pack"))
check("② 단위 뒤 영문자 경계: 40Watt 오인식 없음", not P.COMMA_NUM_UNIT_RE.search("40Watt"))
check("② 종이 규격 인식: B4(인디고 달력 상품명)", bool(P.COMMA_NUM_UNIT_RE.search("인디고 2027 기본 대형 B4 탁상 달력")))
check("② 종이 규격 인식: A4", bool(P.COMMA_NUM_UNIT_RE.search("A4 용지")))
check("② 종이 규격 경계: AB4·B44 미인식", not P.COMMA_NUM_UNIT_RE.search("AB4 케이블") and not P.COMMA_NUM_UNIT_RE.search("B44 박스"))
# 2026-12-25 CM-1/CM-2: 마우스 규격 토큰(DPI·버튼·2.4G) — UGREEN 직구 1편 실전에서 빠져 있던 단위
for _u in ("케이블 없이 5000DPI, 22,925원이면 끝", "UGREEN 블루투스 5.4 무선 마우스 2.4G", "무선 마우스 6버튼"):
    check(f"② 규격 단위 인식(마우스): {_u[:18]}", bool(P.COMMA_NUM_UNIT_RE.search(_u)))
check("② 마우스 단위 경계: 5000DPIx·2.4Ghz 미인식", not P.COMMA_NUM_UNIT_RE.search("5000DPIx")
      and not P.COMMA_NUM_UNIT_RE.search("2.4Ghz"))
check("② 가격 포함 제목은 _comma_title_ok 거부(제목=고충 훅)",
      P._comma_title_ok("케이블 없이 5000DPI, 22,925원이면 끝") is False and P._comma_title_ok("5000DPI 22,925원") is False
      and P._comma_title_ok("케이블 없이 5000DPI 무선 마우스") is True)

# ---------------------------------------------------------------- ③④⑤ Ortizan 폴백
_fb = P._comma_fallback_script(ORT, CONF)
_c0, _c1, _c2, _c3 = _fb["scenes"]
check("⑤ 폴백 대본 _comma_validate 통과(40W·32,696원)", P._comma_validate(_fb, CONF) is True, str(_fb.get("title")))
check("⑤ 폴백 제목 _comma_title_ok", P._comma_title_ok(_fb["title"]) is True, str(_fb.get("title")))
check("⑤ 첫 컷 첫 줄은 생활 고충 훅(가격 없음)", _c0["text"].split("\n")[0] == "물에 빠져도 울리는"
      and "원" not in _c0["text"] + _c0["tts"], _c0["text"])
check("⑤ ④컷 첫 줄 규격+가격", _c3["text"].split("\n")[0] == "40W 32,696원", _c3["text"].split("\n")[0])
check("⑤ 첫 컷 sub 규격 수치", _c0.get("sub") == "40W", str(_c0.get("sub")))
check("③ 단점은 옵션·스펙이 아니라 안내 문구", _c2["text"].split("\n")[1] == "사용 전 확인", _c2["text"])
check("③ 단점 head·sub·tts 에 '옵션' 없음", "옵션" not in (_c2.get("head", "") + _c2.get("sub", "") + _c2.get("tts", "")))
check("④ 첫 컷 자막 둘째 줄 어절 경계", _c0["text"].split("\n")[1] == "Ortizan", _c0["text"])
check("④ 첫 컷 head 어절 경계(훅)", _c0.get("head") == "물에 빠져도 울리는", str(_c0.get("head")))
check("④ 첫 컷 badge 어절 경계", _c0.get("badge") == "Ortizan", str(_c0.get("badge")))
_lines = [ln for sc in _fb["scenes"] for ln in sc["text"].split("\n")]
check("④ 폴백 자막 모든 줄 1~12자", all(0 < len(ln) <= 12 for ln in _lines), str([ln for ln in _lines if not (0 < len(ln) <= 12)]))
check("④ 'Ortizan 블루' 같은 단어 잘림 없음", all(ln != "Ortizan 블루" for ln in _lines))

# ---------------------------------------------------------------- ⑥ 기존 동작 유지
_FJ = {"topic": "무선 청소기 2개", "price": 19900,
       "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"], "cautions": ["배터리 30분"]}}
_fb2 = P._comma_fallback_script(_FJ, CONF_DOM)
check("⑥ cautions 첫 항목이 단점", _fb2["scenes"][2]["text"].split("\n")[1] == "배터리 30분", _fb2["scenes"][2]["text"])
check("⑥ 훅 없으면 제목=상품명", _fb2["title"] == "무선 청소기 2개", _fb2["title"])
check("⑥ 폴백 ④구간 질문 문구", _fb2["scenes"][3]["text"].split("\n")[1] == "뭐가 궁금하세요?")
check("⑥ 폴백 ④컷 첫 줄 개수+가격 · ①컷엔 가격 없음", _fb2["scenes"][3]["text"].split("\n")[0] == "2개 19,900원"
      and "원" not in _fb2["scenes"][0]["text"] + _fb2["scenes"][0]["tts"])
check("⑥ 폴백 검증 통과", P._comma_validate(_fb2, CONF_DOM) is True)

# 옵션 스펙만 있는 상품 — 특징·단점 어디에도 '옵션' 표기를 쓰지 않는다
_fb3 = P._comma_fallback_script({"topic": "무선 청소기 2개", "price": 19900,
        "product_info": {"specs": ["옵션 화이트"], "selling_points": [], "cautions": []}}, CONF_DOM)
check("③ 옵션 스펙은 특징 후보에서 제외", "옵션" not in _fb3["scenes"][1]["text"], _fb3["scenes"][1]["text"])
check("③ 옵션만 있어도 폴백 검증 통과", P._comma_validate(_fb3, CONF_DOM) is True, str(_fb3.get("title")))

# ---------------------------------------------------------------- ⑤ 가격형 캐비넷 훅 — ①·제목 재료에서 제외(2026-12-26 SF v1.2)
_PHOOK = {"topic": "무선 청소기 2개", "price": 19900, "hook": "2개 19,900원이면 끝",
          "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"], "cautions": []}}
_fb6 = P._comma_fallback_script(_PHOOK, CONF_DOM)
check("⑤ 가격형 훅은 ① 재료로 쓰지 않는다(폴백 validate 통과·①·제목 가격 없음)",
      P._comma_validate(_fb6, CONF_DOM) is True and "원" not in _fb6["scenes"][0]["text"] + _fb6["scenes"][0]["tts"]
      and "원" not in _fb6["title"] and P._comma_title_ok(_fb6["title"]) is True,
      str(_fb6.get("title")) + " / " + str(_fb6["scenes"][0]["text"]))
check("⑤ _comma_hook_clean — 가격형 훅은 빈 문자열, 고충 훅은 그대로",
      P._comma_hook_clean("2개 19,900원이면 끝") == "" and P._comma_hook_clean("물에 빠져도 울리는 40W 스피커") == "물에 빠져도 울리는 40W 스피커")

# ---------------------------------------------------------------- ⑤ 긴 규격(10000mAh) 폴백 — 자막 두 줄(규격/가격)
_LONG = {"topic": "보조배터리 10000mAh 화이트", "price": 19900,
         "product_info": {"specs": ["10000mAh", "USB-C"], "selling_points": ["대용량"], "cautions": []}}
_fb4 = P._comma_fallback_script(_LONG, CONF)
_l4 = _fb4["scenes"][3]["text"].split("\n")
check("⑤ 긴 규격 ④컷 자막 두 줄(규격/질문)", _l4 == ["10000mAh", "뭐가 궁금하세요?"], str(_l4))
check("⑤ 긴 규격 가격 온전·원 표기 유지(낭독)", "19,900원" in _fb4["scenes"][3]["tts"] and "10000mAh" in _fb4["scenes"][3]["text"], _fb4["scenes"][3]["tts"])
check("⑤ 긴 규격 폴백 _comma_validate 통과", P._comma_validate(_fb4, CONF) is True, str(_fb4.get("title")))
check("⑤ 긴 규격 제목 _comma_title_ok", P._comma_title_ok(_fb4["title"]) is True, str(_fb4.get("title")))

# ---------------------------------------------------------------- ③ 공개 스펙 필터(내부 표기 제외) · B4 달력 폴백
_IND = {"topic": "인디고 2027 기본 대형 B4 탁상 달력", "price": 11540,
        "product_info": {"specs": ["제휴용", "B4 대형", "스프링 32페이지", "평점4.95 리뷰448",
                                   "이미지 200(86,796/111,549/187,289/96,230B)"],
                         "selling_points": [], "cautions": ["책상 공간 필요"], "origin": "상단 미", "shipping_fee": 0}}
_specs_ind = P._comma_public_specs(_IND["product_info"])
check("③ 공개 스펙 필터: 내부 표기·검수 메모 제외", _specs_ind == ["B4 대형", "스프링 32페이지"], str(_specs_ind))
check("③ 공개 스펙 필터: 제휴용·사입용·직구용·옵션 제외",
      P._comma_public_specs({"specs": ["옵션 검정색", "사입용", "직구용", "도매용", "40W", "블루투스"]}) == ["40W", "블루투스"])
check("③ 공개 스펙 필터: 가격·배송 표기 제외",
      P._comma_public_specs({"specs": ["900원", "무료배송", "원가 11,900원", "알루미늄 합금"]}) == ["알루미늄 합금"])
_ind_facts = P._comma_facts(_IND)
check("③ _comma_facts 에 내부 표기 없음·공개 스펙 있음",
      "스펙: B4 대형 / 스프링 32페이지" in _ind_facts and "제휴용" not in _ind_facts and "이미지" not in _ind_facts, _ind_facts[:200])
_fb5 = P._comma_fallback_script(_IND, CONF_DOM)
check("③ 달력 폴백 2컷 특징에 '제휴용' 없음(공개 스펙 'B4 대형')",
      _fb5["scenes"][1]["text"] == "특징 하나\nB4 대형" and _fb5["scenes"][1].get("head") == "B4 대형", str(_fb5["scenes"][1]))
check("⑤ 달력 폴백 ④컷 B4 규격+가격", _fb5["scenes"][3]["text"].split("\n") == ["B4 11,540원", "뭐가 궁금하세요?"] and _fb5["scenes"][0].get("sub") == "B4", _fb5["scenes"][3]["text"])
check("⑤ 달력 폴백 _comma_validate 통과", P._comma_validate(_fb5, CONF_DOM) is True, str(_fb5.get("title")))
check("⑤ 달력 폴백 제목 _comma_title_ok", P._comma_title_ok(_fb5["title"]) is True, str(_fb5.get("title")))
check("③ 달력 폴백 단점은 cautions", _fb5["scenes"][2]["text"].split("\n")[1] == "책상 공간 필요", _fb5["scenes"][2]["text"])
_all5 = _fb5["title"] + " " + " ".join(sc["text"] + sc.get("head", "") + sc.get("badge", "") + sc.get("sub", "") + sc.get("tts", "") for sc in _fb5["scenes"])
check("③ 달력 폴백 어디에도 '제휴용'·'이미지' 없음", "제휴용" not in _all5 and "이미지" not in _all5)

# LLM 대본 규칙 문장(옵션 표기 금지) 존재
_rules = P.comma_script_rules_text({"topic": "x", "price": 1}, CONF_DOM)
check("③ LLM 규칙에 옵션 표기 금지 문장", "옵션 표기(예: '옵션 검정색')는 단점이 아니므로" in _rules and "사용 전 확인" in _rules)

# 폴백 원문이 어절 경계 헬퍼와 cautions 전용 단점 헬퍼를 쓰는지(소스 회귀)
_fsrc = inspect.getsource(P._comma_fallback_script)
check("④ 폴백 소스가 _cut_words 사용", _fsrc.count("_cut_words(") >= 6 and "topic[:10]" not in _fsrc and "weak[:12]" not in _fsrc and "first[:12]" not in _fsrc,
      f"count={_fsrc.count('_cut_words(')}")
check("③ 폴백 소스가 _comma_weak_text 사용", "_comma_weak_text(pi)" in _fsrc and "cautions or specs" not in _fsrc)
check("③ 폴백 소스가 _comma_public_specs 사용", "_comma_public_specs(pi)" in _fsrc)
_cfacts_src = inspect.getsource(P._comma_facts)
check("③ _comma_facts 소스가 _comma_public_specs 사용", "_comma_public_specs(pi)" in _cfacts_src)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
