# -*- coding: utf-8 -*-
"""selfcheck_quality_rules.py — 공통 품질 규칙 3종(메타 주제 탈락·등대 구체 수치·1컷 폐기) + B2·B11 자체 점검 (DB·네트워크 없음).
통과 → SELFCHECK OK 12/12 · exit 0 / 실패 → FAIL · exit 1
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_a1_meeting as M  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_routines as R  # noqa: E402
from mw_channel_config import get_channel  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 1) 제작회의 프롬프트에 메타 주제 탈락 기준 ③ 추가
check("meeting prompt meta criterion", "③ meta" in M.MEETING_PROMPT and "메타 주제" in M.MEETING_PROMPT and '"meta":{{"pass":true' in M.MEETING_PROMPT)

# 2) _parse_verdict — meta fail 이면 blocked
v_bad = M._parse_verdict('{"result":"pass","checks":{"timeliness":{"pass":true,"reason":"ok"},"fit":{"pass":true,"reason":"ok"},"meta":{"pass":false,"reason":"유튜브 성장 메타 주제"}},"reasons":[]}')
check("parse meta blocked", bool(v_bad) and v_bad["blocked"] is True and any("메타 주제" in r for r in v_bad["reasons"]))
v_ok = M._parse_verdict('{"result":"pass","checks":{"timeliness":{"pass":true,"reason":"ok"},"fit":{"pass":true,"reason":"ok"},"meta":{"pass":true,"reason":"ok"}},"reasons":[]}')
check("parse meta pass", bool(v_ok) and v_ok["blocked"] is False and v_ok.get("meta", {}).get("pass") is True)
v_old = M._parse_verdict('{"result":"pass","checks":{"timeliness":{"pass":true},"fit":{"pass":true}},"reasons":[]}')
check("parse old verdict compat", bool(v_old) and v_old["blocked"] is False and v_old.get("meta", {}).get("pass") is True)

# 3) 뉴스 이슈(등대지기) 공식 출처 링크 — 있으면 통과, 없으면 차단
conf_l = get_channel("lighthouse")
va_ok = M.check_visual_assets({"channel": "lighthouse", "news_issue": True, "link": "https://www.mohw.go.kr/board/view.do?idx=1"}, conf_l)
va_no = M.check_visual_assets({"channel": "lighthouse", "news_issue": True, "link": "https://news.google.com/rss/articles/CBMi"}, conf_l)
va_plain = M.check_visual_assets({"channel": "lighthouse", "link": "https://news.google.com/rss/articles/CBMi"}, conf_l)
check("news official link pass", va_ok.get("pass") is True and va_ok.get("required_kind") == "official")
check("news official link missing block", va_no.get("pass") is False)
check("non-news lighthouse still needs official image", va_plain.get("pass") is False)

# 4) 등대지기 구체 수치 규칙
check("concrete number ok", P._has_concrete_number({"scenes": [{"text": "기초연금 40만원"}]}) is True)
check("concrete number missing", P._has_concrete_number({"scenes": [{"text": "어느 정도 지원됩니다"}]}) is False)
check("concrete number spaced man-won OK", P._has_concrete_number({"scenes": [{"text": "양도세 기본공제 2,500만 원"}]}) is True)
check("concrete number spaced eok-won OK", P._has_concrete_number({"scenes": [{"text": "집값 30억 원 이하"}]}) is True)
check("concrete number spaced 202 man-won OK", P._has_concrete_number({"scenes": [{"tts": "월 202만 원"}]}) is True)
check("concrete number no-digit sentence FAIL", P._has_concrete_number({"scenes": [{"text": "기본공제가 훌쩍 커져요"}]}) is False)

# 5) 1컷 폐기·구체 수치 차단이 producer 에 연결돼 있는지(소스 확인)
src_p = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
check("empty_cut gate present", '"fail_cause": "empty_cut"' in src_p and "def _empty_cut_reason" in src_p and "품질 폐기" in src_p)
check("concrete number gate present", "QUALITY_CONCRETE_NUMBER_CHANNELS" in src_p and '"fail_cause": "no_concrete_number"' in src_p)
check("B2 parse + B11 excluded present", "if not sep:" in src_p and "AUTO_SOURCE_EXCLUDED" in src_p and "auto_source_excluded" in src_p and "자동 수집 제외 채널" in src_p)

# 6) 루틴 no_material 가드에 auto_source_excluded 예외
src_r = (HERE / "mw_routines.py").read_text(encoding="utf-8")
check("routines auto_source_excluded guard", 'if evidence.get("no_material") and not evidence.get("auto_source_excluded"):' in src_r)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
