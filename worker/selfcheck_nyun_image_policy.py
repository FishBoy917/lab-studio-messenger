# -*- coding: utf-8 -*-
"""selfcheck_nyun_image_policy.py — 눈깜빡 이미지 정책(①-A) 자체 점검 (2026-12-19)

DB·네트워크·외부패키지 없이(로컬 Pillow 만 사용) `python selfcheck_nyun_image_policy.py` 로 실행.
- 채널별 image_policy(allow_svg·allow_pollinations·reuse_zoom_ok)·bgm_volume·script_rules 값
- 나머지 5채널(vector·lighthouse·comma·commafinds·gakkeum)은 현행과 100% 동일(정책·볼륨·규칙)
- SVG 후보 허용/최소 크기(thumbwidth·thumbheight 기준)·iiurlwidth(1080/1920)·재사용(used_titles) 예외
- ensure_scene_images: 눈깜빡 3컷 zoom_mode("", "center", "periphery") + Pollinations 미호출 / 5채널 동작 불변
통과 → OK · exit 0, 실패 → 실패 항목 출력 · exit 1
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_channel_config as C  # noqa: E402
import mw_a1_images as I  # noqa: E402

try:
    from PIL import Image  # noqa: E402
except Exception:  # pragma: no cover
    Image = None

fails: list[str] = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


CH = ["comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak"]
NY = "nyunkkambbak"

# ① 채널별 정책 값 — 눈깜빡만 예외, 나머지 5채널은 현행 그대로
for ch in CH:
    conf = C.CHANNEL_CONFIG.get(ch) or {}
    pol = conf.get("image_policy") or {}
    is_ny = (ch == NY)
    _no_pol = is_ny or ch == "gakkeum"     # 2026-12-24 CN(v1.2) — 오늘의 한 장: 자체 카드뉴스(이미지 소싱 0)
    check(f"policy {ch}", pol == {"allow_svg": is_ny, "allow_pollinations": (not _no_pol), "reuse_zoom_ok": is_ny,
                                  "crop_mode": ("pad_full" if ch in ("comma", "commafinds") else "pad")})
    check(f"bgm_volume {ch}", abs(float(conf.get("bgm_volume")) - 0.10) < 1e-9)
    sr = conf.get("script_rules") or {}
    if is_ny:
        check(f"script_rules {ch}", sr.get("forbid_hangul") is True and sr.get("subscribe_keywords") == ["subscribe"]
              and sr.get("question_markers") == ["?"])
    else:
        check(f"script_rules {ch}", sr.get("forbid_hangul") is False and sr.get("subscribe_keywords") == ["구독"]
              and sr.get("question_markers") == ["?", "요?", "까?", "나요", "세요"])
check("IMAGE_POLICY const", C.IMAGE_POLICY == {ch: C.CHANNEL_CONFIG[ch]["image_policy"] for ch in CH})
check("BGM_VOLUMES const", C.BGM_VOLUMES == {ch: 0.10 for ch in CH} and C.DEFAULT_BGM_VOLUME == 0.10)
check("helpers", C.image_policy("눈깜빡") == {"allow_svg": True, "allow_pollinations": False, "reuse_zoom_ok": True, "crop_mode": "pad"}
      and C.image_policy("") == {"allow_svg": False, "allow_pollinations": True, "reuse_zoom_ok": False, "crop_mode": "pad"}
      and C.script_rules("가끔,상추").get("subscribe_keywords") == ["구독"]
      and C.script_rules("nyunkkambbak").get("forbid_hangul") is True)

# ② 확장자·최소 크기·썸네일 폭
check("title jpg", I._title_allowed("File:Ebbinghaus_Illusion.jpg", False) is True)
check("title png", I._title_allowed("File:X.PNG", False) is True)
check("title svg off", I._title_allowed("File:Ebbinghaus_Illusion.svg", False) is False)
check("title svg on", I._title_allowed("File:Ebbinghaus_Illusion.svg", True) is True)
check("title gif blocked", I._title_allowed("File:X.gif", True) is False)
check("title webp blocked", I._title_allowed("File:X.webp", True) is False)

svg_info = {"width": 155, "height": 225, "thumbwidth": 1080, "thumbheight": 1568}
check("size svg thumb ok", I._size_ok(svg_info, "File:Ebbinghaus_Illusion.svg", True) is True)
check("size svg no thumb", I._size_ok({"width": 155, "height": 225}, "File:Ebbinghaus_Illusion.svg", True) is False)
check("size svg allow off", I._size_ok(svg_info, "File:Ebbinghaus_Illusion.svg", False) is False)
check("size svg small thumb", I._size_ok({"width": 400, "height": 200, "thumbwidth": 1080, "thumbheight": 540},
                                         "File:Ebbinghaus-Groessenkontrasttaeuschung.svg", True) is False)
check("size jpg small", I._size_ok({"width": 485, "height": 330, "thumbwidth": 1080, "thumbheight": 735},
                                   "File:Ebbinghaus_Illusion.jpg", True) is False)
check("size jpg big", I._size_ok({"width": 4032, "height": 1960, "thumbwidth": 1080, "thumbheight": 525},
                                 "File:Ebbinghaus_illusion_2021.jpg", True) is True)
check("iiurlwidth on", I._commons_iiurlwidth(True) == "1080")
check("iiurlwidth off", I._commons_iiurlwidth(False) == "1920")

# ③ 재사용·불일치 차단
check("skip new", I._skip_decision("File:A.svg", set(), set(), True) == (False, False))
check("skip used no-reuse", I._skip_decision("File:A.svg", {"File:A.svg"}, set(), False) == (True, False))
check("skip used reuse-ok", I._skip_decision("File:A.svg", {"File:A.svg"}, set(), True) == (False, True))
check("skip mismatch always", I._skip_decision("File:A.svg", {"File:A.svg"}, {"File:A.svg"}, True) == (True, False))

# ④ ensure_scene_images 동작(몽키패치 — 네트워크 없음)
if Image is None:
    check("PIL", False, "Pillow 없음")
else:
    tmp_root = Path(tempfile.mkdtemp(prefix="nyun_policy_"))
    orig_root = I.ASSET_ROOT
    orig_commons, orig_poll, orig_pool = I._from_commons, I._from_pollinations, I._from_pool
    try:
        I.ASSET_ROOT = tmp_root
        calls = []

        def fake_commons(queries, out, skip=None, scene=None, topic="", allow_svg=False, reuse_ok=False, zoom_mode="", alt=False):
            calls.append({"queries": list(queries), "allow_svg": allow_svg, "reuse_ok": reuse_ok, "zoom_mode": zoom_mode})
            Image.new("RGB", (108, 192), (200, 90, 20)).save(out, "JPEG")
            reused = len(calls) > 1
            return {"source": "wikimedia", "credit": "Wikimedia Commons — File:Ebbinghaus_Illusion.svg (CC0)",
                    "desc": "Ebbinghaus illusion", "match": "verified", "reused": reused,
                    "zoom": zoom_mode if reused else ""}

        def fake_poll(prompt, seed, out):
            calls.append({"pollinations": True})
            Image.new("RGB", (108, 192), (30, 120, 200)).save(out, "JPEG")
            return True

        script = {"title": "Ebbinghaus Illusion",
                  "scenes": [
                      {"text": "Two orange circles look different in size.", "tts": "Look at the two orange circles. They are the same size.",
                       "image_query": "Ebbinghaus illusion", "image_prompt": "Ebbinghaus illusion diagram"},
                      {"text": "Zoom in on the center circle.", "tts": "Zoom in on the center circle.",
                       "image_query": "Ebbinghaus illusion", "image_prompt": "center circle close up"},
                      {"text": "Compare the surrounding circles.", "tts": "Now compare the surrounding circles.",
                       "image_query": "Ebbinghaus illusion", "image_prompt": "surrounding circles comparison"},
                  ]}
        I._from_commons, I._from_pollinations, I._from_pool = fake_commons, fake_poll, lambda *a, **k: None
        res = I.ensure_scene_images(script, C.get_channel(NY), "vid-nyun-1", "Ebbinghaus Illusion")
        check("nyun scenes3", len(res) == 3 and all(r.get("path") and Path(r["path"]).exists() for r in res))
        check("nyun allow_svg", all(c.get("allow_svg") is True for c in calls))
        check("nyun reuse_ok", all(c.get("reuse_ok") is True for c in calls))
        check("nyun zoom_modes", [c.get("zoom_mode") for c in calls] == ["", "center", "periphery"], str(calls))
        check("nyun no pollinations", not any(c.get("pollinations") for c in calls), str(calls))
        check("nyun reused flag", res[0].get("reused") is False and res[1].get("reused") is True)
        check("nyun query zoom hint", any("close up detail" in q for q in calls[1]["queries"]) and any("comparison view" in q for q in calls[2]["queries"]), str(calls[1]["queries"]))
        # 다른 채널(vector): allow_svg False · reuse False · zoom 없음 · Commons 실패 시 Pollinations 폴백 호출(현행 유지)
        calls.clear()

        def fake_commons_none(queries, out, skip=None, scene=None, topic="", allow_svg=False, reuse_ok=False, zoom_mode="", alt=False):
            calls.append({"queries": list(queries), "allow_svg": allow_svg, "reuse_ok": reuse_ok, "zoom_mode": zoom_mode})
            return None

        I._from_commons = fake_commons_none
        res2 = I.ensure_scene_images(script, C.get_channel("vector"), "vid-vector-1", "Delivery rider")
        ccalls = [c for c in calls if "allow_svg" in c]
        check("vector allow_svg off", len(ccalls) == 3 and all(c.get("allow_svg") is False for c in ccalls))
        check("vector reuse off", all(c.get("reuse_ok") is False for c in ccalls))
        check("vector zoom empty", [c.get("zoom_mode") for c in ccalls] == ["", "", ""], str(ccalls))
        check("vector pollinations kept", [c for c in calls if c.get("pollinations")].__len__() == 3
              and all(r.get("source") == "pollinations" for r in res2))
    finally:
        I.ASSET_ROOT = orig_root
        I._from_commons, I._from_pollinations, I._from_pool = orig_commons, orig_poll, orig_pool
        shutil.rmtree(tmp_root, ignore_errors=True)

# ⑤ 대본 검증·마크 검수 프롬프트·BGM·회의 시각자료 — ①-B (채널 config 조회 정리)
import inspect  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_a1_meeting as M  # noqa: E402

ko_script = {"title": "테스트", "scenes": [
    {"text": "3,000원", "tts": "3,000원입니다.", "image_query": "home"},
    {"text": "구독해 주세요", "tts": "어떠셨나요? 구독해 주세요.", "image_query": "home"}]}
check("validate ko default", P._validate_script(ko_script) is True)
check("validate ko conf", P._validate_script(ko_script, conf=C.get_channel("vector")) is True)
en_script = {"title": "Checker Shadow Illusion", "scenes": [
    {"text": "Look closely", "tts": "Look closely.", "image_query": "optical illusion"},
    {"text": "Did you see it? Subscribe!", "tts": "Did you see it? Subscribe for more!", "image_query": "optical illusion"}]}
check("validate en conf", P._validate_script(en_script, conf=C.get_channel(NY)) is True)
check("validate en rejects hangul", P._validate_script({**en_script, "title": "체커 그림자 착시"}, conf=C.get_channel(NY)) is False)
check("validate en legacy flag", P._validate_script(en_script, english=True) is True
      and P._validate_script({**en_script, "title": "체커 그림자 착시"}, english=True) is False)
check("validate ko rejects no subscribe", P._validate_script({**ko_script, "scenes": [
    {"text": "3,000원", "tts": "3,000원입니다.", "image_query": "home"},
    {"text": "다음에 봐요", "tts": "어떠셨나요?", "image_query": "home"}]}) is False)

job = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
audit_script = {"title": "제목", "scenes": [
    {"text": "t1", "tts": "tts1", "image_prompt": "ip1"},
    {"text": "t2", "tts": "tts2", "image_prompt": "ip2"}]}
p_en = P._audit_prompt(job, C.get_channel(NY), audit_script, job["images_meta"])
p_ko = P._audit_prompt(job, C.get_channel("vector"), audit_script, job["images_meta"])
check("audit subscribe label en", "⑥ 마지막 2초: 시청자 질문과 Subscribe 안내" in p_en, p_en[:400])
check("audit subscribe label ko", "⑥ 마지막 2초: 시청자 질문과 구독 안내" in p_ko)
check("audit zoom match note", "확대·비교 컷" in p_en and "확대·비교 컷" in p_ko)
src_render = inspect.getsource(P.render_video)
check("render bgm per-channel", 'conf.get("bgm_volume")' in src_render
      and "BGM_VOLUME" not in src_render.replace("DEFAULT_BGM_VOLUME", ""))
check("producer default bgm", abs(float(P.DEFAULT_BGM_VOLUME) - 0.10) < 1e-9)
check("meeting visual nyun scene", M.check_visual_assets({"topic": "x"}, C.get_channel(NY)).get("pass") is True)
check("meeting visual comma product", M.check_visual_assets({"topic": "x"}, C.get_channel("comma")).get("pass") is False)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
