# -*- coding: utf-8 -*-
"""selfcheck_qm_tone.py — 채널별 QM 톤(qm_tone)·마크 검수 구도/톤 항목 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_qm_tone.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_channel_config as C  # noqa: E402
import mw_a1_producer as P  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


CH = ["comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak"]
for ch in CH:
    t = str((C.CHANNEL_CONFIG.get(ch) or {}).get("qm_tone") or "").strip()
    check(f"qm_tone {ch}", len(t) >= 20, f"len={len(t)}")
for token in ("{qm_tone}", "⑩", "⑪", "item10_framing", "item11_channel_tone", "9:16 세로 화면"):
    check(f"audit_prompt token {token}", token in P.AUDIT_PROMPT)
check("audit_prompt rule", "①~⑪ 모두 pass" in P.AUDIT_PROMPT)

job = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
script = {"title": "제목", "scenes": [
    {"text": "t1", "tts": "tts1", "image_prompt": "ip1"},
    {"text": "t2", "tts": "tts2", "image_prompt": "ip2"}]}
for ch in CH:
    conf = P._channel(ch)
    try:
        prompt = P._audit_prompt(job, conf, script, job["images_meta"])
    except Exception as e:  # noqa: BLE001
        prompt = f"ERROR {type(e).__name__}: {e}"
    check(f"prompt qm_tone {ch}", bool(conf.get("qm_tone")) and conf["qm_tone"] in prompt)
    check(f"prompt framing {ch}", "9:16 세로 화면" in prompt)
    check(f"prompt channel {ch}", conf["name"] in prompt)

check("validate_script ko", P._validate_script({"title": "테스트", "scenes": [
    {"text": "3,000원", "tts": "3,000원입니다.", "image_query": "home"},
    {"text": "구독해 주세요", "tts": "어떠셨나요? 구독해 주세요.", "image_query": "home"}]}) is True)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
