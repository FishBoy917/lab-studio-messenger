# -*- coding: utf-8 -*-
"""selfcheck_nyun_english.py — 눈깜빡 영어 전용 메타데이터·고정댓글 자체 점검 (DB/네트워크 불필요)."""
from __future__ import annotations

import json
import os
import re
import sys
import mw_a1_producer

HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")

def _has_hangul(text) -> bool:
    return bool(HANGUL_RE.search(str(text or "")))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mw_upload
import mw_youtube

HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")


def main() -> int:
    failed: list[str] = []
    
    # Test channel label
    if mw_a1_producer.CHANNELS["nyunkkambbak"].get("label") != "BLINK LAB":
        failed.append("nyunkkambbak channel missing 'BLINK LAB' label")
    if mw_a1_producer._has_hangul(mw_a1_producer.CHANNELS["nyunkkambbak"]["label"]):
        failed.append("BLINK LAB label contains Hangul")
    
    # Test fallback script
    fallback = mw_a1_producer._fallback_script(
        {"topic": "체커 그림자 착시"},
        mw_a1_producer._channel("nyunkkambbak"),
        9
    )
    if mw_a1_producer._has_hangul(fallback["title"]):
        failed.append("fallback script title contains Hangul")
    
    # Test _validate_script with Korean title
    ko_data = {
        "title": "체커 그림자 착시",
        "scenes": [
            {"text": "Did you see it?", "tts": "Did you see it?", "image_query": "optical illusion"},
            {"text": "Did you see it? Subscribe!", "tts": "Did you see it? Subscribe for more!", "image_query": "optical illusion"}
        ]
    }
    if mw_a1_producer._validate_script(ko_data, english=True):
        failed.append("_validate_script(english=True) should reject Korean title")
    
    # Test _validate_script with English title
    en_data = {
        "title": "Checker Shadow Illusion",
        "scenes": ko_data["scenes"]
    }
    if not mw_a1_producer._validate_script(en_data, english=True):
        failed.append("_validate_script(english=True) should accept English title")
    
    # Test channel label
    if mw_a1_producer.CHANNELS["nyunkkambbak"].get("label") != "BLINK LAB":
        failed.append("nyunkkambbak channel missing 'BLINK LAB' label")
    if mw_a1_producer._has_hangul(mw_a1_producer.CHANNELS["nyunkkambbak"]["label"]):
        failed.append("BLINK LAB label contains Hangul")
    
    # Test fallback script
    fallback = mw_a1_producer._fallback_script(
        {"topic": "체커 그림자 착시"},
        mw_a1_producer._channel("nyunkkambbak"),
        9
    )
    if mw_a1_producer._has_hangul(fallback["title"]):
        failed.append("fallback script title contains Hangul")
    failed: list[str] = []
    row = {
        "channel": "nyunkkambbak",
        "title": "Checker Shadow Illusion — Are A And B The Same?",
        "meta": {"images": [{"credit": "Wikimedia Commons — Checker shadow (CC BY-SA 3.0)"}]},
        "status": "approved",
    }
    payload = mw_upload.build_upload_payload(row)
    pin_upload = mw_upload.build_pinned_comment(row)
    pin_youtube = mw_youtube.build_pinned_comment("nyunkkambbak", row["title"], "")

    for name, value in (("upload payload", payload), ("upload pinned", pin_upload),
                        ("youtube pinned", pin_youtube)):
        blob = json.dumps(value, ensure_ascii=False)
        hits = HANGUL_RE.findall(blob)
        if hits:
            failed.append(f"{name}: 한글 잔존 {''.join(hits[:10])}")

    if (payload.get("snippet") or {}).get("defaultLanguage") != "en":
        failed.append("snippet.defaultLanguage != en")

    ko_row = dict(row, title="체커 그림자 착시")
    ko_payload = mw_upload.build_upload_payload(ko_row)
    ko_errors = mw_upload.validate_payload(ko_payload, english=True)
    if len(ko_errors) < 1:
        failed.append("한국어 제목 validate_payload(english=True) 오류 0건")

    if failed:
        for item in failed:
            print("FAIL:", item)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
