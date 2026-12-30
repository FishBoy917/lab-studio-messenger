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

# 2026-12-24 CF: 이 파일의 B13~B15(사입 문구·분기) 단언은 사입(resale) 기준 전제다 — 서버 env COMMERCE_MODE=affiliate 와 무관하게 고정한다(제휴 검증은 selfcheck_commerce_mode.py).
os.environ["COMMERCE_MODE"] = "resale"

fails = []
total = 0
OTHER_CH = ("vector", "lighthouse", "gakkeum", "nyunkkambbak")


def check(name, ok, detail=""):
    global total
    total += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def _good_script():
    """쉼표 4구간 유효 대본(의뢰서 §3-2 예시) — 2026-12-26 SF 개정본: ① 생활 고충 훅(가격 없음) · ④ 본문 후반 가격."""
    return {"title": "이불 쌓인 옷장 위, 접어 넣으면 끝", "scenes": [
        {"text": "이불 더미 그대로인가요\n접어 넣으면 끝", "tts": "쌓인 이불 더미 그대로 두셨나요? 접어 넣으면 옷장 정리가 끝납니다.",
         "image_query": "q1", "badge": "옷장 정리", "sub": "이불·니트 4단", "head": "이불 더미 끝", "deal": "접어 넣으면 끝"},
        {"text": "앞창으로 확인\n위로 쌓아도 OK", "tts": "접어서 넣고 앞창으로 바로 확인돼요. 위로 쌓아도 안 무너져요.",
         "image_query": "q2", "badge": "앞창으로 확인", "sub": "위로 쌓아도 OK", "head": "넣고 바로 확인"},
        {"text": "딱 하나 아쉬움\n젖은 옷은 금지", "tts": "딱 하나 아쉬운 점은 통풍이에요. 젖은 옷은 넣지 마세요.",
         "image_query": "q3", "head": "젖은 옷 금지"},
        {"text": "2개 12,370원\n옷장 뭐가 쌓였나요", "tts": "2개 12,370원이면 끝나요. 옷장에 뭐가 제일 쌓여 있나요? 구독과 좋아요 부탁드립니다.",
         "image_query": "q4", "head": "2개 12,370원"},
    ]}


# ====================================================================== B1 채널 설정
check("b1 COMMA_FORMAT_CHANNELS", tuple(C.COMMA_FORMAT_CHANNELS) == ("comma", "commafinds"), str(getattr(C, "COMMA_FORMAT_CHANNELS", None)))
_cf = C.comma_format("comma")
# 2026-12-30 SZ — 흰 카드·액자 제거 · 풀블리드 + 그리드 세이프존(2:3 중앙 크롭 150~1770) 좌표
_fmt_expect = {"style": "comma", "scenes": 4, "cues_per_scene": 2, "max_cue_chars": 12, "pad": 0.16, "tail": 0.30,
               "motion_zoom": 1.045, "grid_safe_top": 150, "grid_safe_bottom": 1770, "badge_y": 170, "head_y": 436,
               "pill_x": 44, "pill_y": 512, "chip_y": 1392, "footer_y": 1716, "cap_bottom": 1700, "cap_l": 44,
               "cap_r": 1036, "cap_size": 84, "cap_min": 54}
check("b1 comma_format 값", all(_cf.get(k) == v for k, v in _fmt_expect.items()),
      str({k: _cf.get(k) for k, v in _fmt_expect.items() if _cf.get(k) != v}))
check("b1 footer_channel 2종",
      C.comma_format("comma").get("footer_channel") == "쉼표의자리 · 원룸 살림꿀템"
      and C.comma_format("commafinds").get("footer_channel") == "쉼표 직구템 · 중국 직구 살림템",
      f"{C.comma_format('comma').get('footer_channel')} / {C.comma_format('commafinds').get('footer_channel')}")
check("b1 cta 2종 (제휴/사입)",
      (_cf.get("cta_affiliate") or {}).get("chip") == "프로필 링크 허브"
      and (_cf.get("cta_resale") or {}).get("chip") == "구매 링크는 고정댓글"
      and (_cf.get("cta_affiliate") or {}).get("label") == "프로필 링크"
      and (_cf.get("cta_affiliate") or {}).get("sub") == "허브"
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
_QM_KEYS = ("item12_first2s_pain_hook", "item13_one_weakness", "item14_reviewer_tone",
            "item15_question_subscribe", "item16_comma_layout", "item17_f6_composition")
_QM_MARKS = ("⑫", "⑬", "⑭", "⑮", "⑯", "⑰")
for _ch in ("comma", "commafinds"):
    _t = C.channel_audit_template(_ch)
    check(f"qm ⑫~⑰ {_ch}", all(x in _t for x in _QM_MARKS) and all(k in _t for k in _QM_KEYS),
          f"marks={[x for x in _QM_MARKS if x not in _t]} keys={[k for k in _QM_KEYS if k not in _t]}")
check("qm 비쉼표 4채널엔 쉼표 블록 없음",
      all("쉼표 2채널 전용 항목" not in C.channel_audit_template(ch) for ch in OTHER_CH))
check("qm 템플릿 .format() 안전(중괄호 이중화)",
      "item12_first2s_pain_hook" in C.channel_audit_template("comma").format(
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
_bad = _good_script(); _bad["scenes"][0]["text"] = "2개 12,370원\n옷장 위 정리 끝"; _bad["scenes"][0]["tts"] = "2개, 1만 2,370원. 옷장 위 정리가 이렇게 끝납니다."
check("b2 나쁜 예: ① 첫 2초에 가격(원) 있음", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][3]["text"] = "핵심만 정리\n옷장 뭐가 쌓였나요"; _bad["scenes"][3]["tts"] = "옷장에 뭐가 제일 쌓여 있나요? 구독과 좋아요 부탁드립니다."
check("b2 나쁜 예: ④ 본문 후반에 가격 없음", P._comma_validate(_bad, conf) is False)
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
_bad = _good_script(); _bad["title"] = "#쉼표의자리 이불 정리 끝"
check("b2 나쁜 예: 제목 해시태그", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["title"] = "이불 정리함 2개 12,370원"
check("b2 나쁜 예: 제목에 가격(원)", P._comma_validate(_bad, conf) is False)
_bad = _good_script(); _bad["scenes"][0]["deal"] = "14,800원"
check("b2 나쁜 예: ① 표시 필드(deal)에 가격(원)", P._comma_validate(_bad, conf) is False)
check("b2 제목은 고충 훅 문장(가격 없이)", P._comma_validate(_good_script(), conf) is True)

check("b2 _comma_title_ok", P._comma_title_ok("녹슨 욕실 선반, 못 없이 붙여 교체") is True
      and P._comma_title_ok("무선 청소기 2개 19,900원") is False and P._comma_title_ok("2개 19,900원이면 끝") is False
      and P._comma_title_ok("짧음") is False and P._comma_title_ok("#쉼표의자리 욕실선반") is False)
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
      and P.comma_cta({"cabinet_page_id": "p"}, conf_f)["chip"] == "프로필 링크 허브"
      and P.comma_cta({}, conf)["chip"] == "프로필 링크 허브")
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
      and _good["scenes"][0].get("head") == "이불 더미 끝" and _good["scenes"][0].get("deal") == "접어 넣으면 끝",
      f"ok={_ok} keys={list(_good['scenes'][0].keys())}")
_vec = _good_script()
P._validate_script(_vec, conf=P._channel("vector"))
check("b2 비쉼표에서 표시 필드 미보존", "badge" not in _vec["scenes"][0])

# ====================================================================== B3 compose_script 쉼표 프롬프트·폴백
_rules = P.comma_script_rules_text({"topic": "무선 청소기 2개", "price": 19900, "link": "https://www.coupang.com/x"}, conf)
check("b3 comma_script_rules_text 토큰",
      all(x in _rules for x in ("4구간", "딱 하나", "구독과 좋아요", "프로필 링크 허브", "~아꼈어요", "원가(도매가)", "9자", "deal")),
      str([x for x in ("4구간", "딱 하나", "구독과 좋아요", "프로필 링크 허브", "~아꼈어요", "원가(도매가)", "9자", "deal") if x not in _rules]))
_rules_resale = P.comma_script_rules_text({"topic": "고무패킹 2개", "price": 19900, "cabinet_page_id": "p"}, conf)
check("b3 CTA 칩 문구 사입용 분기", "구매 링크는 고정댓글" in _rules_resale)
_fjob = {"topic": "무선 청소기 2개", "price": 19900, "link": "https://www.coupang.com/x",
         "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"], "cautions": ["배터리 30분"]}}
_fb = P._comma_fallback_script(_fjob, conf)
check("b3 _comma_fallback_script 검증 통과", P._comma_validate(_fb, conf) is True, str(_fb.get("title")))
check("b3 폴백 제목(훅 없으면 상품명)", _fb.get("title") == "무선 청소기 2개", str(_fb.get("title")))
check("b3 폴백 ④구간 가격·질문·구독 / ①구간 고충 훅 자리",
      _fb["scenes"][3]["text"].split("\n")[0] == "2개 19,900원" and _fb["scenes"][3]["text"].split("\n")[1] == "뭐가 궁금하세요?"
      and "구독과 좋아요" in _fb["scenes"][3]["tts"]
      and _fb["scenes"][2]["text"].split("\n")[0] == "딱 하나 아쉬움"
      and _fb["scenes"][0]["text"].split("\n")[0] == "무선 청소기 2개" and "원" not in _fb["scenes"][0]["tts"])
check("b3 폴백 tts 금지 문구(입니다) 없음",
      not any("입니다" in str(s.get("tts") or "") for s in _fb["scenes"]))
check("b3 가격형 캐비넷 훅은 ①·제목에서 제외(폴백 검증 통과)",
      P._comma_validate(P._comma_fallback_script({**_fjob, "hook": "2개 19,900원이면 끝"}, conf), conf) is True
      and P._comma_hook_clean("2개 19,900원이면 끝") == "" and P._comma_hook_clean("욕실 선반 녹슬었나요?") == "욕실 선반 녹슬었나요?")
_csrc = inspect.getsource(P.compose_script)
_vsrc = _csrc + "\n" + inspect.getsource(P._comma_vprompt)
check("b3 compose_script 쉼표 블록 호출",
      "comma_script_rules_text(job, conf)" in _vsrc and "_comma_facts(job)" in _vsrc
      and "elif not english and _is_comma:" in _csrc and "_comma_fallback_script(job, conf)" in _csrc
      and "_comma_vprompt(job, conf, target_sec, _hook, _cust_v, common) if _is_comma else (" in _csrc)

# ====================================================================== B4 순환 배정·render_video script_json
_rsrc = inspect.getsource(P.render_video)
check("b4 render_video 쉼표 script_json 키",
      all(k in _rsrc for k in ("comma_format", 'script_json["pitch"]', 'script_json["style"]',
                               'script_json["footer"]', 'script_json["cta"]', 'script_json["pad"]',
                               'script_json["tail"]', 'script_json["motion_zoom"]'))
      and "job: dict | None = None" in _rsrc)
_psrc = inspect.getsource(P.produce_video)
check("b4 produce_video 순환 배정·job 전달 3곳",
      "_comma_scene_images(custom_pre)" in _psrc and _psrc.count("pre_images=custom_pre or None, job=job)") == 3,
      f"calls={_psrc.count('pre_images=custom_pre or None, job=job)')}")

# ====================================================================== B5 audit 백스톱·meta
_vpass = {"overall": "pass", "items": {k: {"pass": True} for k in P.COMMA_QM_KEYS}}
check("b5 백스톱 ⑫~⑰ 모두 pass 유지", P._comma_verdict_backstop(copy.deepcopy(_vpass), conf).get("overall") == "pass")
_vmiss = {"overall": "pass", "items": {"item12_first2s_pain_hook": {"pass": True}}}
_rm = P._comma_verdict_backstop(copy.deepcopy(_vmiss), conf)
check("b5 백스톱 누락 → fail", _rm.get("overall") == "fail" and len(_rm.get("fatal_defects") or []) == 5, str(_rm.get("fatal_defects")))
_vfalse = {"overall": "pass", "items": {**{k: {"pass": True} for k in P.COMMA_QM_KEYS}, "item13_one_weakness": {"pass": False}}}
check("b5 백스톱 pass false → fail", P._comma_verdict_backstop(copy.deepcopy(_vfalse), conf).get("overall") == "fail")
_aj = {"topic": "상품"}
_asc = {"title": "t", "scenes": [{"text": "a\nb", "tts": "tts", "image_prompt": "ip"}]}
_aim = [{"source": "pool", "prompt": "p"}]
_pc = P._audit_prompt(_aj, conf, _asc, _aim)
_pv = P._audit_prompt(_aj, P._channel("vector"), _asc, _aim)
check("b5 _audit_prompt 쉼표 ⑫~⑰·vector 제외", all(k in _pc for k in _QM_KEYS) and not any(k in _pv for k in _QM_KEYS))
check("b5 _audit_prompt 줄바꿈 → ' / '", "a / b" in _pc)
check("b5 insert_review meta.comma_format", 'meta["comma_format"]' in inspect.getsource(P.insert_review))

# ====================================================================== B6/B7 레이아웃·조립기
_lc = L.layout_check()
check("b6 layout_check 수치 (2026-12-30 SZ — 풀블리드·그리드 세이프존 150~1770)",
      _lc.get("grid_safe_top") == 150 and _lc.get("grid_safe_bottom") == 1770
      and _lc.get("badge_y") == 170 and _lc.get("cap_top_min") == 1496 and _lc.get("cap_bottom") == 1700
      and _lc.get("cap_right") == 1036 and _lc.get("cap_l") == 44 and _lc.get("cap_l") == _lc.get("pill_x")
      and _lc.get("footer") == 1716 and _lc.get("footer_bottom") == 1744
      and _lc.get("photo_w") == 1080 and _lc.get("photo_h") == 1620 and _lc.get("photo_feather") == 44
      and not hasattr(L, "CARD"), str(_lc))
check("b6 split_cues 2줄", L.split_cues("2개 12,370원\n옷장 위 정리 끝") == ["2개 12,370원", "옷장 위 정리 끝"]
      and L.split_cues("한 줄만") == ["한 줄만"])
_cues = L.comma_cues({"text": "2개 12,370원\n옷장 위 정리 끝"}, 0.0, 4.0)
check("b6 comma_cues 52% 분할",
      len(_cues) == 2 and abs(_cues[0][0] - 0.02) < 1e-9 and abs(_cues[0][1] - 2.08) < 1e-9
      and abs(_cues[1][0] - 2.08) < 1e-9 and abs(_cues[1][1] - 3.95) < 1e-9
      and _cues[0][2] == "2개 12,370원" and _cues[1][2] == "옷장 위 정리 끝"
      and L.comma_cues({"text": "한 줄만"}, 1.0, 2.0) == [(1.0, 3.0, "한 줄만")], str(_cues))
try:
    _font = A.pick_font(None)
except SystemExit:
    _font = ""
if _font:
    with tempfile.TemporaryDirectory() as _td:
        _p = Path(_td) / "shot.png"
        from PIL import Image
        Image.new("RGB", (1080, 1920), (180, 184, 190)).save(str(_p))
        _fr = L.comma_frame(str(_p), 2, {"text": "딱 하나 아쉬움\n젖은 옷은 금지", "tts": "", "head": "젖은 옷 금지", "sub": "통풍 없음"},
                            {"source": "정보: 쿠팡 상품 페이지 [2026.12.23 확인]", "channel": "쉼표의자리 · 원룸 살림꿀템"},
                            {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"}, _font)
        _fp = Path(_td) / "frame.png"
        _fr.save(str(_fp), "PNG")
        check("b6 comma_frame 1080×1920 PNG", _fr.size == (1080, 1920) and _fr.mode == "RGB" and _fp.stat().st_size > 4000)
else:
    check("b6 comma_frame 1080×1920 PNG (폰트 없음 skip)", True, "skip")

_amain = inspect.getsource(A.main)
check("b7 --style·--pitch 인자", "--style" in _amain and "--pitch" in _amain)
_p0 = A.Project()
_s0 = A.Scene()
check("b7 Scene·Project 기본값", _p0.style == "" and _p0.pitch == "" and _p0.pad is None and _p0.tail is None
      and _p0.motion_zoom is None and _p0.footer is None and _p0.cta is None
      and _s0.badge == "" and _s0.sub == "" and _s0.head == "" and _s0.deal == "")

with tempfile.TemporaryDirectory() as _td:
    _im = Path(_td) / "a.png"
    from PIL import Image
    Image.new("RGB", (1080, 1920), (180, 184, 190)).save(str(_im))
    _js = {"title": "t", "voice": "ko-KR-SunHiNeural", "rate": "+12%", "style": "comma", "pitch": "+3Hz",
           "pad": 0.16, "tail": 0.30, "motion_zoom": 1.045,
           "footer": {"source": "s", "channel": "c"},
           "cta": {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"},
           "scenes": [{"text": "2개 12,370원\n옷장 위 정리 끝", "tts": "t1", "image": str(_im), "badge": "옷장 정리", "sub": "4단", "head": "이불 더미 끝", "deal": "13,530원 절약 (52%)"},
                      {"text": "a\nb", "tts": "t2", "image": str(_im)},
                      {"text": "c\nd", "tts": "t3", "image": str(_im)},
                      {"text": "e\nf", "tts": "t4", "image": str(_im)}]}
    _jp = Path(_td) / "s.json"
    _jp.write_text(json.dumps(_js, ensure_ascii=False), encoding="utf-8")
    _args = argparse.Namespace(demo=False, script=str(_jp), voice=None, rate="-5%", volume="+0%", accent="#FFD400",
                               bgm=None, bgm_volume=None, style=None, pitch=None)
    _pr = A.load_project(_args)
    check("b7 load_project comma 로드",
          _pr.style == "comma" and _pr.pitch == "+3Hz" and _pr.pad == 0.16 and _pr.tail == 0.30
          and _pr.motion_zoom == 1.045 and (_pr.footer or {}).get("source") == "s"
          and (_pr.cta or {}).get("chip") == "프로필 링크 허브"
          and _pr.scenes[0].badge == "옷장 정리" and _pr.scenes[0].head == "이불 더미 끝" and _pr.scenes[0].deal == "13,530원 절약 (52%)")
    for _i, _sc in enumerate(_pr.scenes):
        _sc.start = _i * 4.0
        _sc.length = 4.0
    _srtp = Path(_td) / "o.srt"
    A.write_srt(_pr.scenes, _srtp, comma=True)
    _srt = _srtp.read_text(encoding="utf-8")
    _spans = [ln for ln in _srt.splitlines() if "-->" in ln]
    check("b7 write_srt comma 8큐(52% 경계)",
          len(_spans) == 8 and "00:00:02,080 --> 00:00:03,950" in _spans[1] and "00:00:04,020 --> 00:00:06,080" in _spans[2],
          f"cues={len(_spans)} {_spans[:3]}")
    _pr2 = A.Project()
    _s1 = A.Scene(text="하나", tts="")
    _s2 = A.Scene(text="둘", tts="")
    _s1.start, _s1.length = 0.0, 2.0
    _s2.start, _s2.length = 2.0, 2.0
    _nsrt = Path(_td) / "n.srt"
    A.write_srt([_s1, _s2], _nsrt)
    check("b7 비쉼표 write_srt 1큐/장면 유지", len([ln for ln in _nsrt.read_text(encoding="utf-8").splitlines() if "-->" in ln]) == 2)
_bv = inspect.getsource(A.build_video)
check("b7 motion_zoom 분기 + 기본식 유지", "motion_zoom" in _bv and "1+0.00035*on" in _bv)

# ====================================================================== B8 SHOP_MEETING_PROMPT
_smp = MT.SHOP_MEETING_PROMPT
check("b8 SHOP_MEETING_PROMPT 쉼표 기준",
      all(x in _smp for x in ("개수", "가격", "4구간", "딱 하나")) and "숫자 강제 없음" not in _smp
      and "순환 배정" in _smp)
try:
    _fmt = _smp.format(channel_name="쉼표의자리", target="t", topic="무선 청소기", hook="h", demand="겨울 현관 미끄럼",
                       photo_desc="1번 …", script="s", now_text="2026-12-29 06:00")
    _okfmt = "4구간" in _fmt and "[수요 근거(소구 이유)] 겨울 현관 미끄럼" in _fmt
except Exception as _e:  # noqa: BLE001
    _okfmt = False
check("b8 SHOP_MEETING_PROMPT.format()", _okfmt)
# 2026-12-29 WC-9(대표님 05:15 "우리 제작회의에도 시즌에 어울리는 내용인지 확인하는 문구도 필요해 보이네요") — 시즌 적합 ④ 1줄
# WC-9 v1.1(뮤즈 TASK-395 필수 확인): 프롬프트에 [지금] 날짜·월 주입 — ④ season_fit 판정 기준
check("b8 SHOP_MEETING_PROMPT 시즌 적합 ④ season_fit 1줄 + [지금] 날짜 주입",
      "④ season_fit — 위 [지금] 날짜의 월·계절에 어울리는 소재·사용 맥락인지 확인한다" in _smp
      and "[지금] {now_text} KST — 이 날짜의 월·계절을 기준으로 판정한다." in _smp
      and "겨울이면 방한·발열·실내 맥락" in _smp and "비시즌 상품을 억지로 연결하지 않는다" in _smp
      and "시즌에 맞지 않으면 result=\"blocked\" 와 reasons" in _smp
      and "①~③ 셋 다 통과이고 ④ 도 맞을 때만 result=\"pass\"" in _smp
      and "now_text=_now_text()" in inspect.getsource(MT.shop_script_fit_check)
      and "[지금] 2026-12-29 06:00 KST" in _fmt)
_pvsrc = inspect.getsource(MT._parse_shop_verdict)
# 2026-12-29 SF-1: season_fit 하드 파싱 게이트 — checks 4키(season_fit 포함)
check("b8 checks 키 4개 — script_flow·hook3s·photo_layout·season_fit",
      all(k in _pvsrc for k in ("script_flow", "hook3s", "photo_layout", "season_fit")))
# 2026-12-30 HK — 첫 3초 스펙 나열 금지 · 소구 이유(수요 근거·영상 훅) 반영을 제작회의 hook3s 하드 게이트로 못 박는다
check("b8 hook3s 하드 게이트 — 스펙 나열 금지·수요 근거 주입·pass is True 만 통과",
      "스펙 나열" in _smp and "[수요 근거(소구 이유)] {demand}" in _smp and "이게 왜 필요한지" in _smp
      and '_hk_ok = bool(_hk) and _hk.get("pass") is True' in _pvsrc
      and "demand=" in inspect.getsource(MT.shop_script_fit_check)
      and "스펙 나열 금지" in P.comma_script_rules_text({"topic": "x", "price": 1}, conf)
      and "이게 왜 필요한지" in P.comma_script_rules_text({"topic": "x", "price": 1}, conf))

# ====================================================================== 회귀 0 (비쉼표 4채널)
check("회귀 channel_audit_template(vector) '쉼표' 없음", "쉼표" not in C.channel_audit_template("vector"))
check("회귀 _audit_prompt(vector) COMMA 키 없음", "item16_comma_layout" not in _pv and "item17_f6_composition" not in _pv)
_vt = C.channel_audit_template("vector")
check("회귀 vector QM ⑩·⑪ 그대로", "item10_framing" in _vt and "item11_channel_tone" in _vt)

# ====================================================================== B13~B15 사입 문구·분기
check("b13 resale 문구 2키", "resale_tail" in C.KO_PINNED and "resale_note" in C.KO_UPLOAD
      and "인포크" not in C.KO_PINNED["resale_tail"] and "life.market" not in C.KO_PINNED["resale_tail"] and "허브" not in C.KO_PINNED["resale_tail"]
      and "인포크" not in C.KO_UPLOAD["resale_note"] and "life.market" not in C.KO_UPLOAD["resale_note"] and "허브" not in C.KO_UPLOAD["resale_note"]
      and C.KO_UPLOAD["shopping_note"] == "상품 링크는 프로필(허브)에 있어요.")
_row_resale = {"channel": "comma", "title": "현관문 고무패킹 6.3M 2개", "meta": {"cabinet": {"price": 19900}, "link": "https://www.domeggook.com/6576597"}}
_row_aff = {"channel": "comma", "title": "이불 정리함 2개", "meta": {"link": "https://www.coupang.com/x"}}
_row_jikgu = {"channel": "commafinds", "title": "직구 텀블러", "meta": {"cabinet": {"price": 9900}, "link": "https://s.click.aliexpress.com/x"}}
check("b14 is_resale_row 판별",
      U.is_resale_row(_row_resale) is True and U.is_resale_row(_row_aff) is False and U.is_resale_row(_row_jikgu) is False)
_pin_resale = U.build_pinned_comment(_row_resale)
check("b14 사입 고정댓글(resale_tail)",
      "판매처" in _pin_resale and "인포크" not in _pin_resale and "life.market" not in _pin_resale and "허브" not in _pin_resale and "쿠팡 파트너스" not in _pin_resale
      and "https://www.domeggook.com/6576597" in _pin_resale, _pin_resale[:160])
check("b14 제휴 고정댓글(shopping_tail) 유지",
      "허브" in U.build_pinned_comment(_row_aff) and "허브" in U.build_pinned_comment(_row_jikgu))
_desc_resale = U.build_upload_payload(_row_resale)["snippet"]["description"]
_desc_aff = U.build_upload_payload(_row_aff)["snippet"]["description"]
check("b14 설명란 사입/제휴 분기",
      "구매 정보는 고정댓글의 판매처 링크에서 확인할 수 있어요." in _desc_resale
      and "인포크" not in _desc_resale and "life.market" not in _desc_resale and "허브" not in _desc_resale
      and "허브" in _desc_aff and "인포크" not in _desc_aff and "life.market" not in _desc_aff)
check("b15 pinned_channel_kind resale 분기",
      S.pinned_channel_kind("comma", resale=True) == "resale" and S.pinned_channel_kind("comma") == "shopping"
      and S.pinned_channel_kind("vector", shop23=True) == "shop23" and S.pinned_channel_kind("commafinds", resale=True) == "resale")
_pp_resale = S.build_pinned_prompt({"channel": "comma", "title": "현관문 고무패킹", "resale": True})
_pp_shop = S.build_pinned_prompt({"channel": "comma", "title": "이불 정리함"})
check("b15 사입 카피 프롬프트 대가성 고지 없음", ("대가성" not in _pp_resale) and ("대가성" in _pp_shop) and ("resale" in _pp_resale))
_orig_gen = S._generate
try:
    S._generate = lambda persona, prompt: ("현관문 찬바람, 이제 끝내세요. 판매처 링크에서 확인하실 수 있어요.", "stub")
    _res = S.generate_pinned_comment({"channel": "comma", "title": "현관문 고무패킹", "resale": True,
                                      "link": "https://www.domeggook.com/6576597"},
                                     "📌 현관문 고무패킹\n영상 속 상품의 판매처는 아래 링크에서 확인할 수 있어요.\nhttps://www.domeggook.com/6576597")
    check("b15 사입 카피(쿠팡 문구 없어도 ok) + 링크 붙음",
          _res.get("ok") is True and "https://www.domeggook.com/6576597" in (_res.get("text") or ""), str(_res)[:200])
    S._generate = lambda persona, prompt: ("이불 정리함, 옷장 위 정리 끝. 링크에서 확인하세요.", "stub")
    _res_shop = S.generate_pinned_comment({"channel": "comma", "title": "이불 정리함", "link": "https://www.coupang.com/x"}, "tpl")
    check("b15 제휴 카피 대가성 고지 검증 유지(문구 없으면 폴백)",
          _res_shop.get("ok") is False and "대가성" in str(_res_shop.get("reason") or ""), str(_res_shop)[:160])
finally:
    S._generate = _orig_gen

# === 추가 점검 (b12b) ===

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"OK ({total}/{total})")
