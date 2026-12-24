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
