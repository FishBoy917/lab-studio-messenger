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
      'if job.get("news_issue"):\n            break' in _psrc
      or 'if job.get("news_issue") or conf["key"] == "gakkeum":\n            break' in _psrc)   # 2026-12-24 N3 — CN-6(gakkeum 분기) 정렬 대비
check("10 _carry_script_meta 정의 위치(렌더 섹션 앞)",
      P.__file__.endswith("mw_a1_producer.py") and inspect.getsourcefile(P._carry_script_meta).endswith("mw_a1_producer.py"))

# ====================================================================== NF-1c 등대 분량 프롬프트
_lh = C.get_channel("lighthouse")
_lh_rate = P._char_rate(_lh)
_lh_min = int(round(float(_lh["min_s"]) * _lh_rate))
_lh_max = int(round(float(_lh["max_s"]) * _lh_rate))
_lh_tgt = int(round(int(round((float(_lh["min_s"]) + float(_lh["max_s"])) / 2)) * _lh_rate))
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
check("12 등대 프롬프트: 장면 5~6개·6개 초과 금지", "장면은 5~6개(6개 초과 금지)" in _lp)
check("13 등대 프롬프트: 목표 글자수 범위(최소~최대·목표)",
      f"{_lh_min}~{_lh_max}자(목표 {_lh_tgt}자)" in _lp, f"min={_lh_min} max={_lh_max} tgt={_lh_tgt}")
check("14 등대 프롬프트: 자동 계산 목표가 가이드보다 우선 명시",
      "자동 계산 목표 글자수(이 범위)가 위 공통 조건의 '장면 3~5개·tts 40자 이내'와 이 가이드보다 우선한다" in _lp)
check("15 등대 프롬프트: 최소 글자수 미달 시 폐기 경고", f"전체가 {_lh_min}자보다 짧으면 {_lh['min_s']}초에 못 미쳐" in _lp)
check("15b 등대 프롬프트: 3초 손익 훅·숫자 ≤2·16자 자막·행동 1줄", all(x in _lp for x in ("첫 3초는 시청자 상황·손익", "숫자는 2개까지", "자막 한 줄 16자 이하", "실익·행동 1줄")))
check("14b 등대 프롬프트: 자동 계산 목표 우선 문구", "자동 계산 목표 글자수(이 범위)가 위 공통 조건의 '장면 3~5개·tts 40자 이내'와 이 가이드보다 우선한다" in _lp)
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
check("18 펜스 제거: ```json 줄바꿈 펜스", H._strip_mark_fence('```json\n{"a":1}\n```') == '{"a":1}')
check("19 펜스 제거: ``` 펜스", H._strip_mark_fence('```\n{"a":1}\n```') == '{"a":1}')
check("20 펜스 제거: ``` json(공백) 펜스", H._strip_mark_fence('``` json\n{"a":1}\n```') == '{"a":1}')
check("21 펜스 제거: 한 줄 펜스", H._strip_mark_fence('```json {"a":1}```') == '{"a":1}')
check("22 펜스 제거: 앞뒤 잡문이 있어도 안쪽만", H._strip_mark_fence('결과입니다.\n```json\n{"a":1}\n```\n끝.') == '{"a":1}')
check("23 펜스 제거: 펜스 없는 원문 유지", H._strip_mark_fence('{"a":1}') == '{"a":1}')

_J = '{"picks":[{"channel":"lighthouse","topic":"기초연금 인상 — 월 최대 34만 원","reason":"복지","urgency":1,"source":{"name":"보건복지부","date":"2026-12-24","url":"https://mohw.go.kr/x"}}]}'
_p1 = H._parse_mark_picks('```json\n' + _J + '\n```')
check("24 펜스 감싼 JSON 파싱", len(_p1) == 1 and _p1[0]["channel"] == "lighthouse"
      and _p1[0]["topic"] == "기초연금 인상 — 월 최대 34만 원" and _p1[0]["source"]["name"] == "보건복지부", str(_p1)[:200])
_pdf = json.dumps(json.loads(_J), ensure_ascii=False, indent=2)
check("25 여러 줄(pretty) 펜스 JSON 파싱", len(H._parse_mark_picks('```json\n' + _pdf + '\n```')) == 1)
_tc = '```json\n{"picks":[{"channel":"vector","topic":"배달 수수료","urgency":2,},],}\n```'
_p2 = H._parse_mark_picks(_tc)
check("26 끝 쉼표 섞인 펜스 JSON 파싱", len(_p2) == 1 and _p2[0]["channel"] == "vector" and _p2[0]["topic"] == "배달 수수료", str(_p2)[:200])
_p3 = H._parse_mark_picks('판독 결과입니다.\n``` json\n{"picks":[{"channel":"등대지기","topic":"주제 A"}]}\n```\n감사합니다.')
check("27 앞뒤 잡문 + ``` json 펜스 + 채널 별칭(등대지기→lighthouse)",
      len(_p3) == 1 and _p3[0]["channel"] == "lighthouse" and _p3[0]["topic"] == "주제 A", str(_p3)[:200])
_p4 = H._parse_mark_picks('{"picks":[{"channel":"vector","topic":"순수 JSON"}]}')
check("28 펜스 없는 순수 JSON 파싱", len(_p4) == 1 and _p4[0]["topic"] == "순수 JSON")
_p5 = H._parse_mark_picks('```json\n{"picks":[{"channel":"lighthouse","topic":"첫줄\n둘째줄 제어문자"}]}\n```')
check("29 문자열 안 제어문자(줄바꿈) 허용 파싱", len(_p5) == 1 and "첫줄" in _p5[0]["topic"], str(_p5)[:200])
_p6 = H._parse_mark_picks('```json\n{"picks":[{"channel":"lighthouse","topic":"{중괄호} 포함 주제","facts":["a}b"]}]}\n```')
check("30 문자열 안 중괄호가 있어도 균형 추출 정상", len(_p6) == 1 and _p6[0]["topic"] == "{중괄호} 포함 주제", str(_p6)[:200])
_p7 = H._parse_mark_picks('```json\n{"picks":[{"channel":"lighthouse","topic":"잘린 응답"')
check("31 잘린(미완결) JSON → 예외 없이 []", _p7 == [])
_p8 = H._parse_mark_picks('```json\n{"picks":[{"channel":"unknown","topic":"버릴 것"},{"channel":"벡터","topic":"남길 것"}]}\n```')
check("32 채널 별칭(벡터→vector)·미지 채널 스킵", len(_p8) == 1 and _p8[0]["channel"] == "vector" and _p8[0]["topic"] == "남길 것")
check("33 잡문이 섞여도 JSON 객체만 추출(raw_decode)",
      len(H._parse_mark_picks('{"picks":[{"channel":"vector","topic":"A"}]} 이상 끝')) == 1)
check("34 빈 응답·펜스만 → []", H._parse_mark_picks("") == [] and H._parse_mark_picks("```json\n```") == [])
check("35 기존 필드 정규화 유지(keywords·facts·source 키)",
      _p1 and set(_p1[0].keys()) >= {"channel", "topic", "reason", "keywords", "facts", "urgency", "source", "source_name", "source_url", "official_link"})
check("36 한 줄 폴백: 코드펜스 줄(```json / ```)은 판독 줄에서 제외",
      bool(H._MARK_FENCE_LINE_RE.fullmatch("```json")) and bool(H._MARK_FENCE_LINE_RE.fullmatch("```"))
      and not H._MARK_FENCE_LINE_RE.fullmatch("일반 판독 줄"))
_hsrc = inspect.getsource(H.handle_news)
check("37 handle_news 폴백 필터에 펜스 줄 제외 배선", "_MARK_FENCE_LINE_RE.fullmatch(line)" in _hsrc)
check("38 장면 수가 바뀐 재합성에도 scene_shots 는 따라오지 않음(옛 장면 배정 차단)",
      "scene_shots" not in P._carry_script_meta({"scene_shots": [{"shot": "card"}], "news_source": _ns},
                                                {"scenes": [{"text": "a"}, {"text": "b"}]}))
check("39 메타 보존: 원본에 있던 scene_shots 는 새 대본에 새로 생기지 않고 news_source 만 보존",
      set(P._carry_script_meta({"scene_shots": [{"shot": "card"}], "news_source": _ns}, {}).keys()) == {"news_source"})
# 2026-12-24 N3 — 오늘의 한 장 카드뉴스 잡이 CN-6 없이 compose_script 로 새지 않게 deterministic 차단
_gk = P._gakkeum_cardnews_blocked({"cardnews_prepared": {"x": 1}, "topic": "t"}, C.get_channel("gakkeum"))
_has_cn6 = "_cardnews_muse_script" in vars(P)
check("40 gakkeum 카드뉴스 가드: CN-6 없으면 deterministic 차단(muse_script_invalid) · 있으면 CN-6 분기로 통과",
      (isinstance(_gk, dict) and _gk.get("reason") == "muse_script_invalid" and _gk.get("failure_class") == "deterministic") if not _has_cn6 else _gk is None)
check("40b gakkeum 카드뉴스 가드: 다른 채널·일반 gakkeum(대본 없음)은 None",
      P._gakkeum_cardnews_blocked({"cardnews_prepared": {"x": 1}}, C.get_channel("lighthouse")) is None
      and P._gakkeum_cardnews_blocked({"topic": "일반"}, C.get_channel("gakkeum")) is None)

print(f"SELFCHECK {'OK' if not fails else 'FAIL'} {len(CHECKED) - len(fails)}/{len(CHECKED)}")
if fails:
    for f in fails:
        print(" -", f)
    sys.exit(1)
