# -*- coding: utf-8 -*-
"""selfcheck_news_smallfix.py — 뉴스 A안 news_source 유실 + 마크 판독 JSON 코드펜스 파싱 소패치 자체점검 (2026-12-24)

DB·네트워크 없음. `python selfcheck_news_smallfix.py` → SELFCHECK OK n/n · exit 0 / 실패 FAIL · exit 1.
점검 범위
  NF-1  worker/mw_a1_producer.py — 재합성(compose_script 재호출) 메타 보존(_carry_script_meta · scene_shots 제외)
        · produce_video 재합성 4곳 배선 · 등대지기 6~8장면·총 글자수 분량 프롬프트(공통 3~5장면·40자 상한보다 우선)
  NF-2  worker/mw_routine_handlers.py — 마크 판독 JSON 코드펜스/끝 쉼표/제어문자/잡문 관대 파싱
        (_strip_mark_fence · _balanced_json_object · _loads_mark_json · _parse_mark_picks)
        · 한 줄 폴백이 코드펜스 줄(```json / ```)을 판독 줄로 세지 않음
"""
import inspect
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_gemini as G  # noqa: E402
import mw_routine_handlers as H  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ====================================================================== NF-1a _carry_script_meta
_ns = {"name": "JTBC", "date": "2026-12-24", "url": "https://news.jtbc.co.kr/x"}
_old = {"title": "a", "scenes": [{"text": "x"}], "news_source": _ns, "card_required": True,
        "card_facts": ["사실1"], "chart_type": "muller_lyer", "scene_shots": [{"shot": "card"}], "track": "B"}
_new = {"title": "b", "scenes": [{"text": "y"}]}
_out = P._carry_script_meta(_old, _new)
check("1 메타 보존: 새 대본이 같은 dict 로 반환", _out is _new)
check("2 메타 보존: news_source·card_required·card_facts·chart_type·track (scene_shots 는 비보존)",
      _out.get("news_source") == _ns and _out.get("card_required") is True and _out.get("card_facts") == ["사실1"]
      and _out.get("chart_type") == "muller_lyer" and _out.get("track") == "B"
      and "scene_shots" not in _out, str(sorted(_out.keys())))
check("3 메타 보존: SCRIPT_META_KEEP_KEYS 6키 · scene_shots 제외",
      tuple(P.SCRIPT_META_KEEP_KEYS) == ("news_source", "card_required", "card_facts", "chart_type", "track", "product_images"),
      str(P.SCRIPT_META_KEEP_KEYS))
check("4 메타 보존: 새 대본에 이미 있는 값은 덮지 않음",
      P._carry_script_meta({"chart_type": "old"}, {"chart_type": "new"}).get("chart_type") == "new")
check("5 메타 보존: 원본에 없는 키는 만들지 않음",
      "card_required" not in P._carry_script_meta({"news_source": _ns}, {}))
check("6 메타 보존: 방어(원본/새 대본이 dict 가 아니면 새 대본 그대로)",
      P._carry_script_meta(None, _new) is _new and P._carry_script_meta(_old, None) is None)

# ====================================================================== NF-1b produce_video 재합성 4곳 배선
_psrc = inspect.getsource(P.produce_video)
check("7 produce_video 재합성 4곳 모두 _carry_script_meta 배선",
      _psrc.count("_carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))") == 4
      and _psrc.count("_prev_script = script") == 4,
      f"carry={_psrc.count('_carry_script_meta(_prev_script,')} prev={_psrc.count('_prev_script = script')}")
check("8 길이 보정 hint 뒤 carry 배선(길이 보정 재합성)",
      "script, script_src = compose_script(job, conf, extra_hint=hint)" in _psrc
      and "_carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))\n        if conf[\"key\"] == \"nyunkkambbak\"" in _psrc)
check("9 news_issue 경로 compose_script 금지 유지(길이 보정 break)",
      'if job.get("news_issue"):\n            break' in _psrc)
check("10 _carry_script_meta 정의 위치(렌더 섹션 앞)",
      P.__file__.endswith("mw_a1_producer.py") and inspect.getsourcefile(P._carry_script_meta).endswith("mw_a1_producer.py"))

# ====================================================================== NF-1c 등대 분량 프롬프트
_lh = C.get_channel("lighthouse")
_lh_rate = P._char_rate(_lh)
_lh_min = int(round(float(_lh["min_s"]) * _lh_rate))
_lh_max = int(round(float(_lh["max_s"]) * _lh_rate))
_lh_tgt = int(round((float(_lh["min_s"]) + float(_lh["max_s"])) / 2 * _lh_rate))
_lh_script = {
    "title": "노인 소득 10년 새 79% 늘었다, 공적연금이 자녀 용돈을 대신",
    "scenes": [
        {"text": "10년 새 79%, 1,388만 원", "tts": "노인 한 사람의 해마다 버는 돈이 10년 사이에 79퍼센트나 늘었어요. 지금은 한 해에 1,388만 원이 넘는다고 해요.", "image_query": "senior Korea", "image_prompt": "a senior living room photo"},
        {"text": "자녀 용돈은 줄었어요", "tts": "예전에는 자녀와 친척이 주는 돈이 살림에 큰 몫이었는데요. 지금은 그 비중이 20퍼센트에서 12퍼센트로 줄었어요.", "image_query": "elderly home", "image_prompt": "a senior home photo"},
        {"text": "공적연금이 28%로 커졌어요", "tts": "대신 국민연금과 기초연금 같은 공적연금이 차지하는 비중이 커져서 거의 30퍼센트에 이르렀어요.", "image_query": "pension documents", "image_prompt": "pension paper photo"},
        {"text": "주변 어르신께 꼭 알려 주세요", "tts": "국민연금이 늘고 기초연금을 받으시는 분도 많아졌어요. 주변 어르신께 꼭 알려 주세요.", "image_query": "korean village senior", "image_prompt": "a senior walking photo"},
        {"text": "혼자 사시는 분이 많아요", "tts": "혼자 사는 노인 가구도 10년 전보다 많이 늘었어요. 28퍼센트가 넘는다고 해요.", "image_query": "korean senior hands", "image_prompt": "a senior hands photo"},
        {"text": "알고 계셨나요? 구독해 주세요", "tts": "이 내용이 도움이 되셨나요? 궁금한 점은 댓글로 알려 주시고 구독해 주세요.", "image_query": "senior smiling", "image_prompt": "a senior smiling photo"},
    ],
}
_captured = []


def _fake_call(model, persona, prompt, key=None, max_tokens=None, **kw):
    _captured.append(prompt)
    return json.dumps(_lh_script, ensure_ascii=False)


_orig_call = G.call_gemini
G.call_gemini = _fake_call
try:
    _s, _src = P.compose_script({"topic": "노인 소득 10년 새 79% 증가 — 자식 용돈 대신 공적연금", "memo": "JTBC 보도"}, _lh)
finally:
    G.call_gemini = _orig_call
_lp = _captured[0] if _captured else ""
check("11 등대 대본 LLM 호출 성공(모의)", bool(_s.get("scenes")) and str(_src).startswith("gemini:"), str(_src))
check("12 등대 프롬프트: 장면 6~8개·8개 초과 금지", "장면은 6~8개(8개 초과 금지)" in _lp)
check("13 등대 프롬프트: 목표 글자수 범위(최소~최대·목표)",
      f"{_lh_min}~{_lh_max}자(목표 {_lh_tgt}자)" in _lp, f"min={_lh_min} max={_lh_max} tgt={_lh_tgt}")
check("14 등대 프롬프트: 공통 '3~5장면·40자' 상한보다 우선 명시",
      "장면 3~5개·tts 40자 이내'보다 이 분량 기준이 우선한다" in _lp)
check("15 등대 프롬프트: 최소 글자수 미달 시 폐기 경고", f"전체가 {_lh_min}자보다 짧으면 50초에 못 미쳐" in _lp)
check("16 등대 프롬프트: 기존 기준 유지", all(x in _lp for x in ("등대지기 대본·이미지 기준", "다정한 해요체", "기사·공식 발표 본문에 명시된 숫자 외의")))
_vec = C.get_channel("vector")
_vscript = {"title": "배달 수수료 상한제 무산", "scenes": [
    {"text": "6,319억 과징금", "tts": "공정위가 배달앱 두 곳에 모두 6,319억 원의 과징금을 매겼어요. 라이더 현장에도 영향이 큽니다.", "image_query": "rider helmet", "image_prompt": "a rider photo"},
    {"text": "수수료 상한제도 무산", "tts": "수수료 상한제 법안은 국회 문턱을 넘지 못했어요. 내년에도 이 논쟁이 이어질 전망입니다.", "image_query": "seoul street", "image_prompt": "a street photo"},
    {"text": "어떻게 생각하세요? 구독", "tts": "여러분은 어떻게 생각하세요? 궁금하시면 구독해 주세요.", "image_query": "delivery scooter", "image_prompt": "a scooter photo"},
]}
_captured.clear()


def _fake_vec(model, persona, prompt, key=None, max_tokens=None, **kw):
    _captured.append(prompt)
    return json.dumps(_vscript, ensure_ascii=False)


G.call_gemini = _fake_vec
try:
    P.compose_script({"topic": "2026 배달시장 결산"}, _vec)
finally:
    G.call_gemini = _orig_call
check("17 벡터 프롬프트에는 등대 분량 기준이 안 붙음",
      bool(_captured) and "장면은 6~8개(8개 초과 금지)" not in _captured[0])

# ====================================================================== NF-2 코드펜스·관대 JSON 파싱
