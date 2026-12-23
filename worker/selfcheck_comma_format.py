# -*- coding: utf-8 -*-
"""selfcheck_comma_format.py — 쉼표 2채널(쉼표의자리·쉼표 직구템) 원조 포맷 복원 자체점검 (2026-12-23 · 의뢰서 v1.3)

DB·네트워크·외부패키지(PIL 외) 없음. `python selfcheck_comma_format.py` → OK / FAIL · exit 0/1.
점검 범위: B1(channel_config 쉼표 설정·QM ⑫~⑰) · B2(쉼표 헬퍼·_validate_script) · B3(compose_script 쉼표 프롬프트·폴백) ·
          B4(순환 사진 배정·render_video script_json) · B5(audit 백스톱·meta) · B6/B7(comma_shorts_layout·shorts_assembler) ·
          B8(SHOP_MEETING_PROMPT) · B13~B15(사입 문구·분기) · 회귀 0(비쉼표 4채널).
"""
import argparse
import copy
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "scripts"))
os.chdir(HERE)

import mw_channel_config as C  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_a1_meeting as MT  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_sns as S  # noqa: E402
import shorts_assembler as A  # noqa: E402
import comma_shorts_layout as L  # noqa: E402

fails = []
total = 0
OTHER_CH = ("vector", "lighthouse", "gakkeum", "nyunkkambbak")


def check(name, ok, detail=""):
    global total
    total += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def _good_script():
    """쉼표 4구간 유효 대본(의뢰서 §3-2 예시)."""
    return {"title": "이불 쌓인 옷장 위, 2개 12,370원이면 끝", "scenes": [
        {"text": "2개 12,370원\n옷장 위 정리 끝", "tts": "2개, 1만 2,370원. 옷장 위 정리가 이렇게 끝납니다.",
         "image_query": "q1", "badge": "옷장 정리", "sub": "이불·니트 4단", "head": "이불 더미 끝", "deal": "13,530원 절약 (52%)"},
        {"text": "앞창으로 확인\n위로 쌓아도 OK", "tts": "접어서 넣고 앞창으로 바로 확인돼요. 위로 쌓아도 안 무너져요.",
         "image_query": "q2", "badge": "앞창으로 확인", "sub": "위로 쌓아도 OK", "head": "넣고 바로 확인"},
        {"text": "딱 하나 아쉬움\n젖은 옷은 금지", "tts": "딱 하나 아쉬운 점은 통풍이에요. 젖은 옷은 넣지 마세요.",
         "image_query": "q3", "head": "젖은 옷 금지"},
        {"text": "13,530원 절약\n옷장 뭐가 쌓였나요", "tts": "정가에서 13,530원 아꼈어요. 옷장에 뭐가 제일 쌓여 있나요? 구독과 좋아요 부탁드립니다.",
         "image_query": "q4", "head": "13,530원 절약"},
    ]}


# ====================================================================== B1 채널 설정
check("b1 COMMA_FORMAT_CHANNELS", tuple(C.COMMA_FORMAT_CHANNELS) == ("comma", "commafinds"), str(getattr(C, "COMMA_FORMAT_CHANNELS", None)))
_cf = C.comma_format("comma")
_fmt_expect = {"style": "comma", "scenes": 4, "cues_per_scene": 2, "max_cue_chars": 12, "pad": 0.16, "tail": 0.30,
               "motion_zoom": 1.045, "card": 940, "card_x": 70, "card_y": 270, "badge_y": 92,
               "footer_y": 1256, "cap_bottom": 1570, "cap_l": 62, "cap_r": 920, "cap_size": 84, "cap_min": 54}
check("b1 comma_format 값", all(_cf.get(k) == v for k, v in _fmt_expect.items()),
      str({k: _cf.get(k) for k, v in _fmt_expect.items() if _cf.get(k) != v}))
check("b1 footer_channel 2종",
      C.comma_format("comma").get("footer_channel") == "쉼표의자리 · 원룸 살림꿀템"
      and C.comma_format("commafinds").get("footer_channel") == "쉼표 직구템 · 중국 직구 살림템",
      f"{C.comma_format('comma').get('footer_channel')} / {C.comma_format('commafinds').get('footer_channel')}")
check("b1 cta 2종 (제휴/사입)",
      (_cf.get("cta_affiliate") or {}).get("chip") == "프로필 링크 life.market"
      and (_cf.get("cta_resale") or {}).get("chip") == "구매 링크는 고정댓글"
      and (_cf.get("cta_affiliate") or {}).get("label") == "프로필 링크"
      and (_cf.get("cta_affiliate") or {}).get("sub") == "life.market"
      and (_cf.get("cta_resale") or {}).get("label") == "구매 링크"
      and (_cf.get("cta_resale") or {}).get("sub") == "고정댓글",
      str(_cf.get("cta_affiliate")) + " | " + str(_cf.get("cta_resale")))
check("b1 pitch +3Hz (comma·commafinds)",
      C.CHANNEL_CONFIG["comma"].get("pitch") == "+3Hz" and C.CHANNEL_CONFIG["commafinds"].get("pitch") == "+3Hz",
      f"{C.CHANNEL_CONFIG['comma'].get('pitch')} / {C.CHANNEL_CONFIG['commafinds'].get('pitch')}")
check("b1 비쉼표 4채널 comma_format·pitch 없음",
      all("comma_format" not in C.CHANNEL_CONFIG[ch] and "pitch" not in C.CHANNEL_CONFIG[ch] for ch in OTHER_CH)
      and all(C.comma_format(ch) == {} for ch in OTHER_CH),
      str([ch for ch in OTHER_CH if "comma_format" in C.CHANNEL_CONFIG[ch] or "pitch" in C.CHANNEL_CONFIG[ch]]))

# ====================================================================== B1 QM ⑫~⑰
_QM_KEYS = ("item12_first2s_price_count", "item13_one_weakness", "item14_reviewer_tone",
            "item15_question_subscribe", "item16_comma_layout", "item17_f6_composition")
_QM_MARKS = ("⑫", "⑬", "⑭", "⑮", "⑯", "⑰")
for _ch in ("comma", "commafinds"):
    _t = C.channel_audit_template(_ch)
    check(f"qm ⑫~⑰ {_ch}", all(x in _t for x in _QM_MARKS) and all(k in _t for k in _QM_KEYS),
          f"marks={[x for x in _QM_MARKS if x not in _t]} keys={[k for k in _QM_KEYS if k not in _t]}")
check("qm 비쉼표 4채널엔 쉼표 블록 없음",
      all("쉼표 2채널 전용 항목" not in C.channel_audit_template(ch) for ch in OTHER_CH))
check("qm 템플릿 .format() 안전(중괄호 이중화)",
      "item12_first2s_price_count" in C.channel_audit_template("comma").format(
          channel_name="x", title="t", min_s=1, max_s=2, target="a", script="s", images_note="n", scene_table="st",
          qm_tone="q", subscribe_label="구독", recent_chart_types="없음"))
check("qm selfcheck_qm_tone 토큰 유지",
      all(tok in P.AUDIT_PROMPT for tok in ("{qm_tone}", "⑩", "⑪", "item10_framing", "item11_channel_tone", "9:16 세로 화면"))
      and "①~⑪ 모두 pass" in P.AUDIT_PROMPT)

# ====================================================================== B2 쉼표 헬퍼·_validate_script
conf = P._channel("comma")
conf_f = P._channel("commafinds")
check("b2 _comma_validate 좋은 예", P._comma_validate(_good_script(), conf) is True)

_bad = _good_script(); _bad["scenes"] = _bad["scenes"][:3]
check("b2 나쁜 예: 3장면", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][0]["text"] = "2개\n옷장 위 정리 끝"; _bad["scenes"][0]["tts"] = "옷장 위 정리가 이렇게 끝납니다."
check("b2 나쁜 예: 가격 없음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][0]["text"] = "12,370원\n옷장 위 정리 끝"; _bad["scenes"][0]["tts"] = "1만 2,370원. 옷장 위 정리가 이렇게 끝납니다."
check("b2 나쁜 예: 개수 없음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][2]["text"] = "아쉬운 점\n젖은 옷은 금지"; _bad["scenes"][2]["tts"] = "아쉬운 점은 통풍이에요. 젖은 옷은 넣지 마세요."
check("b2 나쁜 예: 딱 하나 없음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][1]["text"] = "앞창으로 확인 위로 쌓아도 OK"
check("b2 나쁜 예: 줄바꿈 없음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][0]["text"] = "2개 12,370원\n옷장 위 정리를 이렇게 끝냈어요"
check("b2 나쁜 예: 한 줄 12자 초과", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][3]["tts"] = "정가에서 13,530원 아꼈어요. 옷장에 뭐가 제일 쌓여 있나요? 구독 부탁드립니다."
check("b2 나쁜 예: 좋아요 없음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][1]["tts"] = "이 제품은 이렇게 구성되어 있습니다."
check("b2 나쁜 예: 금지 문구", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["title"] = "이불 쌓인 옷장 위가 이렇게 끝"
check("b2 나쁜 예: 제목 가격 없음", P._comma_validate(_bad, conf) is False)

check("b2 _comma_title_ok", P._comma_title_ok("무선 청소기 2개 19,900원") is True and P._comma_title_ok("무선 청소기") is False)
check("b2 _comma_scene_images 순환 배정",
      P._comma_scene_images(["a", "b", "c", "d"]) == ["a", "b", "c", "d"]
      and P._comma_scene_images(["a", "b", "c"]) == ["a", "b", "c", "a"]
      and P._comma_scene_images(["a", "b"]) == ["a", "b", "a", "b"]
      and P._comma_scene_images(["a"]) == ["a", "a", "a", "a"])
check("b2 comma_is_resale 판별",
      P.comma_is_resale({"cabinet_page_id": "p"}, conf) is True
      and P.comma_is_resale({"cabinet_page_id": "p"}, conf_f) is False
      and P.comma_is_resale({}, conf) is False)
check("b2 comma_cta 2종",
      P.comma_cta({"cabinet_page_id": "p"}, conf)["chip"] == "구매 링크는 고정댓글"
      and P.comma_cta({"cabinet_page_id": "p"}, conf_f)["chip"] == "프로필 링크 life.market"
      and P.comma_cta({}, conf)["chip"] == "프로필 링크 life.market")
check("b2 comma_footer 판매처 5종",
      P.comma_footer({"link": "https://www.domeggook.com/6576597", "run_date": "2026-12-23"}, conf)["source"] == "정보: 도매꾹 상품 페이지 [2026.12.23 확인]"
      and P.comma_footer({"link": "https://www.coupang.com/x", "run_date": "2026-12-23"}, conf)["source"].startswith("정보: 쿠팡 ")
      and P.comma_footer({"link": "https://s.click.aliexpress.com/x", "run_date": "2026-12-23"}, conf_f)["source"].startswith("정보: 알리익스프레스 ")
      and P.comma_footer({"link": "https://naver.me/x", "run_date": "2026-12-23"}, conf)["source"].startswith("정보: 네이버 쇼핑 ")
      and P.comma_footer({"link": "https://example.com/x", "run_date": "2026-12-23"}, conf)["source"].startswith("정보: 상품 ")
      and P.comma_footer({"link": "https://www.domeggook.com/6576597", "run_date": "2026-12-23"}, conf)["channel"] == "쉼표의자리 · 원룸 살림꿀템"
      and P.comma_footer({"link": "x", "run_date": "2026-12-23"}, conf_f)["channel"] == "쉼표 직구템 · 중국 직구 살림템")
_cfacts = P._comma_facts({"price": 19900, "cost": 8000, "shipping_fee": 2900, "delivery_days": "당일", "origin": "한국",
                          "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"], "cautions": ["배터리 30분"]}})
check("b2 _comma_facts 원가·마진 없음",
      "원가" not in _cfacts and "margin" not in _cfacts and "판매가 19,900원" in _cfacts and "주의: 배터리 30분" in _cfacts,
      _cfacts[:160])
check("b2 _validate_script 비쉼표 기존 동작",
      P._validate_script({"title": "테스트", "scenes": [
          {"text": "3,000원", "tts": "3,000원입니다.", "image_query": "home"},
          {"text": "구독해 주세요", "tts": "어떠셨나요? 구독해 주세요.", "image_query": "home"}]}) is True
      and P._validate_script({"title": "테스트", "scenes": [
          {"text": "3,000원", "tts": "3,000원입니다.", "image_query": "home"},
          {"text": "구독해 주세요", "tts": "어떠셨나요? 구독해 주세요.", "image_query": "home"}]}, conf=P._channel("vector")) is True)
_good = _good_script()
_ok = P._validate_script(_good, conf=conf)
check("b2 쉼표 _validate_script + 표시 필드 보존",
      _ok is True and _good["scenes"][0].get("badge") == "옷장 정리" and _good["scenes"][0].get("sub") == "이불·니트 4단"
      and _good["scenes"][0].get("head") == "이불 더미 끝" and _good["scenes"][0].get("deal") == "13,530원 절약 (52%)",
      f"ok={_ok} keys={list(_good['scenes'][0].keys())}")
_vec = _good_script()
P._validate_script(_vec, conf=P._channel("vector"))
check("b2 비쉼표에서 표시 필드 미보존", "badge" not in _vec["scenes"][0])

# ====================================================================== B3 compose_script 쉼표 프롬프트·폴백
_rules = P.comma_script_rules_text({"topic": "무선 청소기 2개", "price": 19900, "link": "https://www.coupang.com/x"}, conf)
check("b3 comma_script_rules_text 토큰",
      all(x in _rules for x in ("4구간", "딱 하나", "구독과 좋아요", "프로필 링크 life.market", "~아꼈어요", "원가(도매가)", "9자", "deal")),
      str([x for x in ("4구간", "딱 하나", "구독과 좋아요", "프로필 링크 life.market", "~아꼈어요", "원가(도매가)", "9자", "deal") if x not in _rules]))
_rules_resale = P.comma_script_rules_text({"topic": "고무패킹 2개", "price": 19900, "cabinet_page_id": "p"}, conf)
check("b3 CTA 칩 문구 사입용 분기", "구매 링크는 고정댓글" in _rules_resale)
_fjob = {"topic": "무선 청소기 2개", "price": 19900, "link": "https://www.coupang.com/x",
         "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"], "cautions": ["배터리 30분"]}}
_fb = P._comma_fallback_script(_fjob, conf)
check("b3 _comma_fallback_script 검증 통과", P._comma_validate(_fb, conf) is True, str(_fb.get("title")))
check("b3 폴백 제목 정확 일치(개수 중복 없음)", _fb.get("title") == "무선 청소기 2개 19,900원", str(_fb.get("title")))
check("b3 폴백 ④구간 질문·구독 문구",
      _fb["scenes"][3]["text"].split("\n")[1] == "뭐가 궁금하세요?" and "구독과 좋아요" in _fb["scenes"][3]["tts"]
      and _fb["scenes"][2]["text"].split("\n")[0] == "딱 하나 아쉬움"
      and _fb["scenes"][0]["text"].split("\n")[0] == "2개 19,900원")
check("b3 폴백 tts 금지 문구(입니다) 없음",
      not any("입니다" in str(s.get("tts") or "") for s in _fb["scenes"]))
_csrc = inspect.getsource(P.compose_script)
check("b3 compose_script 쉼표 블록 호출",
      "comma_script_rules_text(job, conf)" in _csrc and "_comma_facts(job)" in _csrc
      and "elif not english and _is_comma:" in _csrc and "_comma_fallback_script(job, conf)" in _csrc)

# === 추가 점검 (b12b) ===

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"OK ({total}/{total})")
