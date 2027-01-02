# -*- coding: utf-8 -*-
"""selfcheck_quality_gate.py — 공통 품질 게이트(mw_quality_gate.py qg-v1) 자체 점검 (2027-01-02).

DB·네트워크 없음 — Gemini 응답은 기록된 실측 골든 응답(오프라인 모의)과 429/503/타임아웃 스텁 transpose 를 쓴다.
(실제 Gemini 호출은 회귀 검증 CLI `python mw_quality_gate.py pre|post ...` 로 별도 수행)

점검 범위
  · 플래그 QUALITY_GATE_ENABLED 기본 0(OFF) — 호출 0·비용 0 (pre=ai_video skip, post=skip, annotate=skip)
  · PRE 판정(코드): 읽히는 글자 1건↑ 또는 person_closeup → motion_only/block · 아니면 ai_video/pass
  · PRE 429·스키마 오류 → motion_only/unavailable(fail-safe) · 모델 체인 3시도·백오프·tokens 기록
  · POST 5장 1회 호출 · pass ⟺ 6종 모두 true & fail_count==0 · 위반 1건↑ fail → replace_clip_motion
  · POST 판정 불가(스키마/429/503/타임아웃/400) → unavailable → action hold(fail-closed)
  · 429 스텁 → PRE=motion_only / POST=hold · 연속 3클립 unavailable → stop+notify
  · 건 단위: 3클립 중 2개↑ 대체 → hold + 알림 · 전부 대체 → zero_motion + 알림
  · motion_fallback_argv: zoompan 식 재사용 · 1080×1920 · 24fps · 8초 · 무음 (ffmpeg 실실행 확인)
  · 전처리(긴 변 ≤1280 JPEG q85) · 5장 구성(9:16 ref + 1·4·7초 720×1280 + 하단 30% 전체 스트립 1440×768)
  · mw_a1_producer.render_video 연결점(ensure_scene_images 직후 annotate_scene_images) · API 키 비노출

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from PIL import Image  # noqa: E402

import mw_quality_gate as Q  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ================================================================ 골든 응답(2027-01-02 실측 기록)
GOLDEN_PRE_BLOCK = json.dumps({  # clip3_src 실측 (2027-01-02 13:2x KST)
    "has_text": True,
    "text_items": [{"str": "SPLAS", "readable": True, "kind": "pool_floor", "bbox": [426, 482, 558, 529]}],
    "person_closeup": False, "notes": "수영장 바닥에 SPLAS 글자",
}, ensure_ascii=False)
GOLDEN_PRE_NESTED_BBOX = json.dumps({  # 실측: 모델이 bbox 를 [[...]] 로 한 겹 더 감쌌던 응답
    "has_text": True,
    "text_items": [{"str": "SPLAS", "readable": True, "kind": "pool_floor", "bbox": [[426, 482, 558, 529]]}],
    "person_closeup": False, "notes": "",
}, ensure_ascii=False)
GOLDEN_PRE_CLIP1_OVERBLOCK = json.dumps({  # clip1_src 실측 (글자 없는 밤 항공샷 — 과차단 허용 범위)
    "has_text": True,
    "text_items": [{"str": "SPLAS", "readable": True, "kind": "pool_floor", "bbox": [566, 650, 617, 705]}],
    "person_closeup": False, "notes": "",
}, ensure_ascii=False)
GOLDEN_PRE_PASS = json.dumps({
    "has_text": False, "text_items": [], "person_closeup": False, "notes": "글자 없음",
}, ensure_ascii=False)

GOLDEN_POST_PASS = json.dumps({  # clip1 실측 — 6종 모두 pass
    "checks": {
        "new_logo": {"pass": True, "evidence": "새로운 로고나 워터마크가 생성되지 않았습니다."},
        "text_damage": {"pass": True, "evidence": "텍스트 손상이나 변형이 없습니다."},
        "structure_change": {"pass": True, "evidence": "건물, 풀, 워터슬라이드 등 주요 시설의 구조가 원본과 일치합니다."},
        "person_deformity": {"pass": True, "evidence": "사람이 등장하지 않아 기형 여부가 없습니다."},
        "crop_cut": {"pass": True, "evidence": "주요 시설이 과도하게 잘리지 않았습니다."},
        "color_jump": {"pass": True, "evidence": "프레임 간 밤 야경의 색감과 밝기가 자연스럽게 유지됩니다."},
    },
    "overall": "pass", "fail_count": 0, "notes": "모든 검수 항목을 통과하였습니다.",
}, ensure_ascii=False)
GOLDEN_POST_FAIL_NEWLOGO = json.dumps({  # clip3(재생성) 실측 — 우하단 새 로고 ssmye
    "checks": {
        "new_logo": {"pass": False, "evidence": "이미지 2, 3, 4 하단 우측에 원본(이미지 1)에 없는 'ssmye' 영문 로고가 생성됨."},
        "text_damage": {"pass": True, "evidence": "워터파크 풀 바닥의 'SPLAS' 글자는 안정적으로 유지됨."},
        "structure_change": {"pass": True, "evidence": "풀, 슬라이드, 주변 시설 등의 주요 구조물은 원본과 일치함."},
        "person_deformity": {"pass": True, "evidence": "수영장 안팎의 인물 형태가 전반적으로 자연스러움."},
        "crop_cut": {"pass": True, "evidence": "주요 시설이 과도하게 잘리지 않고 잘 담김."},
        "color_jump": {"pass": True, "evidence": "프레임 간(1·4·7초) 색감과 밝기 변화가 자연스러움."},
    },
    "overall": "fail", "fail_count": 1,
    "notes": "하단 우측에 원본에 존재하지 않는 새로운 로고가 생성되어 new_logo 항목에서 탈락하였습니다.",
}, ensure_ascii=False)
GOLDEN_POST_FAIL_TEXT = json.dumps({  # clip3 attempt1 실측 — 180° 뒤집힌 바닥 글자
    "checks": {
        "new_logo": {"pass": True, "evidence": "새로운 로고나 워터마크가 생성되지 않았습니다."},
        "text_damage": {"pass": False, "evidence": "수영장 바닥의 글자가 원본과 달리 거울상(좌우반전) 또는 왜곡되어 나타납니다."},
        "structure_change": {"pass": True, "evidence": "주요 시설 구조의 결손이나 생성 없이 일관됩니다."},
        "person_deformity": {"pass": True, "evidence": "사람들의 형태가 전체적으로 자연스럽습니다."},
        "crop_cut": {"pass": True, "evidence": "주요 시설이 과도하게 잘리지 않았습니다."},
        "color_jump": {"pass": True, "evidence": "프레임 간 심각한 색감 단절이나 플리커 현상이 없습니다."},
    },
    "overall": "fail", "fail_count": 1, "notes": "수영장 바닥 글자 손상(좌우반전 왜곡)으로 인한 기준 불합격",
}, ensure_ascii=False)


def env(text, tokens=(111, 22)):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1]}}


class Stub:
    """오프라인 transport — 응답(문자열/Exception)을 순서대로 돌려주고 호출을 기록한다."""

    def __init__(self, responses):
        self.responses = list(responses) if isinstance(responses, list) else [responses]
        self.calls = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict):  # 이미 envelope
            return item
        return env(str(item))

    def images(self, i=0):
        parts = self.calls[i]["payload"]["contents"][0]["parts"]
        return [p["inline_data"]["data"] for p in parts if "inline_data" in p]

    def text(self, i=0):
        parts = self.calls[i]["payload"]["contents"][0]["parts"]
        return "".join(p.get("text", "") for p in parts if "text" in p)


def pol(transport, **kw):
    p = {"enabled": True, "transport": transport, "retry_delays": (0, 0), "sleep": lambda s: None}
    p.update(kw)
    return p


TMP = Path(tempfile.mkdtemp(prefix="qg_selfcheck_"))
FFMPEG = shutil.which("ffmpeg") or ""
FFPROBE = shutil.which("ffprobe") or ""


def make_image(path, size, color=(30, 120, 200)):
    Image.new("RGB", size, color).save(str(path), "JPEG", quality=90)
    return path


def make_clip(path, seconds=1.5):
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=skyblue:size=720x1280:rate=24:duration={seconds}",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, capture_output=True, timeout=90, check=True)
    return path


# ================================================================ 1) 상수·계약
check("Q1 gate_version/prompt_version 상수", Q.GATE_VERSION == "qg-v1" and Q.PRE_PROMPT_VERSION == "pre-v1"
      and Q.POST_PG4_PROMPT_VERSION == "pg4-v1", (Q.GATE_VERSION, Q.PRE_PROMPT_VERSION, Q.POST_PG4_PROMPT_VERSION))
check("Q1 모델 체인 = 3.5 → flash-lite-latest → 3.1",
      Q.GEMINI_MODELS == ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"), Q.GEMINI_MODELS)
check("Q1 POST 검사 6종 키", Q.POST_CHECK_KEYS == ("new_logo", "text_damage", "structure_change", "person_deformity",
                                                   "crop_cut", "color_jump"), Q.POST_CHECK_KEYS)
check("Q1 기본 정책 = temperature 0.1 · maxOutputTokens 900 · 백오프 1.5/3.0s · 프레임 1·4·7",
      Q.DEFAULT_POLICY["temperature"] == 0.1 and Q.DEFAULT_POLICY["max_output_tokens"] == 900
      and tuple(Q.DEFAULT_POLICY["retry_delays"]) == (1.5, 3.0) and tuple(Q.DEFAULT_POLICY["frames"]) == (1.0, 4.0, 7.0))

# ================================================================ 2) 플래그 기본값 0(OFF)
_saved = os.environ.pop("QUALITY_GATE_ENABLED", None)
try:
    check("Q2 QUALITY_GATE_ENABLED 없음 = OFF", Q.gate_enabled() is False)
    _off_pre = Q.pre_img_gate("no-such-file.jpg")
    check("Q2 OFF pre → {decision:ai_video, skipped:true, reason:gate_off} 호출 0",
          _off_pre["decision"] == "ai_video" and _off_pre["skipped"] is True and _off_pre["reason"] == "gate_off"
          and _off_pre["tokens"] == {"in": 0, "out": 0} and _off_pre["model"] == "", _off_pre)
    _off_post = Q.post_pg4_gate("no-such.mp4", "no-such.jpg")
    check("Q2 OFF post → skip(호출 0·hold 아님)", _off_post["skipped"] is True and _off_post["action"] == "ready"
          and _off_post["reason"] == "gate_off", _off_post)
    for _v, _exp in (("1", True), ("true", True), ("ON", True), ("0", False), ("false", False), ("", False), ("no", False)):
        os.environ["QUALITY_GATE_ENABLED"] = _v
        check(f"Q2 QUALITY_GATE_ENABLED={_v!r} → {_exp}", Q.gate_enabled() is _exp)
    os.environ.pop("QUALITY_GATE_ENABLED", None)
    check("Q2 정책 enabled=True 가 환경변수보다 우선", Q.gate_enabled({"enabled": True}) is True
          and Q.gate_enabled({"enabled": False}) is False)
finally:
    os.environ.pop("QUALITY_GATE_ENABLED", None)
    if _saved is not None:
        os.environ["QUALITY_GATE_ENABLED"] = _saved

# ================================================================ 3) PRE-IMG-GATE (골든 응답)
_prev_mark = os.environ.get("GEMINI_API_KEY_MARK")
os.environ["GEMINI_API_KEY_MARK"] = "SECRET-QG-TEST-KEY"
try:
    img_big = make_image(TMP / "src_big.jpg", (2400, 1600))
    st = Stub([GOLDEN_PRE_BLOCK])
    r = Q.pre_img_gate(str(img_big), channel="splas", policy=pol(st))
    check("Q3 PRE 골든 block(clip3) → motion_only/block", r["decision"] == "motion_only" and r["verdict"] == "block"
          and r["reason"].startswith("readable_text: SPLAS"), (r["decision"], r["verdict"], r["reason"]))
    check("Q3 PRE 전사 항목·면적/높이 기록", len(r["text_items"]) == 1 and r["text_items"][0]["str"] == "SPLAS"
          and abs(r["text_area_pct"] - 0.62) < 0.02 and abs(r["max_text_h_pct"] - 4.7) < 0.05,
          (r["text_items"], r["text_area_pct"], r["max_text_h_pct"]))
    check("Q3 PRE 공통 메타(model/tokens/retries/elapsed/sha)",
          r["model"] == "gemini-3.5-flash-lite" and r["tokens"] == {"in": 111, "out": 22} and r["retries"] == 0
          and isinstance(r["elapsed_s"], (int, float)) and len(r["input_sha256"]) == 64, r)
    check("Q3 PRE 1회 호출 · 1장 inline · 키는 헤더에만(결과·URL에 키 없음)",
          len(st.calls) == 1 and len(st.images(0)) == 1 and "SECRET-QG-TEST-KEY" not in st.calls[0]["url"]
          and st.calls[0]["headers"].get("x-goog-api-key") == "SECRET-QG-TEST-KEY"
          and "SECRET-QG-TEST-KEY" not in json.dumps(r, ensure_ascii=False))
    check("Q3 PRE 요청 generationConfig(temperature 0.1 · maxOutputTokens 900 · JSON)",
          st.calls[0]["payload"]["generationConfig"]["temperature"] == 0.1
          and st.calls[0]["payload"]["generationConfig"]["maxOutputTokens"] == 900
          and st.calls[0]["payload"]["generationConfig"]["responseMimeType"] == "application/json")
    _raw_parts = st.calls[0]["payload"]["contents"][0]["parts"]
    _img_bytes = base64.b64decode(_raw_parts[0]["inline_data"]["data"])
    _im = Image.open(io.BytesIO(_img_bytes))
    check("Q3 전처리: 긴 변 ≤1280 축소(2400×1600 → 1280×853) · JPEG",
          max(_im.size) == 1280 and _im.size == (1280, 853) and _im.format == "JPEG", _im.size)
    check("Q3 PRE 프롬프트 전사 스키마(str/readable/kind/bbox·person_closeup)",
          all(tok in st.calls[0]["payload"]["contents"][0]["parts"][-1]["text"]
              for tok in ("\"readable\"", "\"kind\"", "\"bbox\"", "\"person_closeup\"")))
    r2 = Q.pre_img_gate(str(img_big), policy=pol(Stub([GOLDEN_PRE_NESTED_BBOX])))
    check("Q3 PRE bbox [[...]] 한 겹 감싼 응답 정규화 → 면적·높이 계산",
          r2["decision"] == "motion_only" and abs(r2["text_area_pct"] - 0.62) < 0.02
          and abs(r2["max_text_h_pct"] - 4.7) < 0.05, (r2["text_area_pct"], r2["max_text_h_pct"]))
    r3 = Q.pre_img_gate(str(img_big), policy=pol(Stub([GOLDEN_PRE_CLIP1_OVERBLOCK])))
    check("Q3 PRE clip1 과차단(block) 허용 — 같은 규칙(읽히는 글자 있으면 motion_only)",
          r3["decision"] == "motion_only" and r3["verdict"] == "block"
          and abs(r3["text_area_pct"] - 0.281) < 0.01 and abs(r3["max_text_h_pct"] - 5.5) < 0.05,
          (r3["decision"], r3["text_area_pct"], r3["max_text_h_pct"]))
    r4 = Q.pre_img_gate(str(img_big), policy=pol(Stub([GOLDEN_PRE_PASS])))
    check("Q3 PRE 글자 없음 골든 → ai_video/pass", r4["decision"] == "ai_video" and r4["verdict"] == "pass"
          and r4["text_items"] == [] and r4["reason"] == "no_readable_text", r4)
    _unreadable = json.dumps({"has_text": True, "person_closeup": False, "text_items": [
        {"str": "SPLAS", "readable": False, "kind": "sign", "bbox": [1, 2, 3, 4]},
        {"str": "   ", "readable": True, "kind": "logo", "bbox": [1, 2, 3, 4]}]})
    r5 = Q.pre_img_gate(str(img_big), policy=pol(Stub([_unreadable])))
    check("Q3 PRE readable=False·빈 str 항목 제외 → ai_video/pass", r5["decision"] == "ai_video" and r5["verdict"] == "pass", r5)
    _person = json.dumps({"has_text": False, "person_closeup": True, "text_items": []})
    r6 = Q.pre_img_gate(str(img_big), policy=pol(Stub([_person])))
    check("Q3 PRE person_closeup=True → motion_only/block", r6["decision"] == "motion_only" and r6["verdict"] == "block"
          and r6["reason"] == "person_closeup" and r6["person_closeup"] is True, r6)
    _readable_default = json.dumps({"has_text": True, "person_closeup": False,
                                    "text_items": [{"str": "SPLAS", "kind": "sign", "bbox": [0, 0, 10, 10]}]})
    r7 = Q.pre_img_gate(str(img_big), policy=pol(Stub([_readable_default])))
    check("Q3 PRE readable 필드 없음(≠False) → readable 로 취급 → block",
          r7["decision"] == "motion_only" and r7["verdict"] == "block", r7)

    # 스키마 오류 → unavailable/motion_only (재시도 2회 · 모델 체인 3종)
    st_bad = Stub(["{\"has_text\": true}", "{\"text_items\": []}", "not json at all"])
    r8 = Q.pre_img_gate(str(img_big), policy=pol(st_bad))
    check("Q3 PRE 스키마/파싱 오류 → unavailable/fail-safe motion_only",
          r8["verdict"] == "unavailable" and r8["decision"] == "motion_only" and r8["skipped"] is False, r8)
    check("Q3 재시도 2회 = 총 3시도 · 모델 체인 순서",
          r8["retries"] == 2 and len(st_bad.calls) == 3
          and [c["url"].split("/models/")[1].split(":")[0] for c in st_bad.calls] == list(Q.GEMINI_MODELS),
          [c["url"] for c in st_bad.calls])
    # 429 스텁 → PRE motion_only(fail-safe)
    st_429 = Stub([Q.GateHttpError("HTTP 429: quota", 429)])
    r9 = Q.pre_img_gate(str(img_big), policy=pol(st_429))
    check("Q3 PRE 429 스텁 → motion_only/unavailable (3시도)", r9["verdict"] == "unavailable"
          and r9["decision"] == "motion_only" and r9["retries"] == 2 and len(st_429.calls) == 3
          and "429" in r9["reason"], r9)
    # 400 은 재시도 없이 즉시 unavailable
    st_400 = Stub([Q.GateHttpError("HTTP 400: bad", 400)])
    r10 = Q.pre_img_gate(str(img_big), policy=pol(st_400))
    check("Q3 PRE 400(비재시도) → 1시도·unavailable", len(st_400.calls) == 1 and r10["retries"] == 0
          and r10["verdict"] == "unavailable" and r10["decision"] == "motion_only", r10)
    # 429 1회 뒤 다음 모델 성공 → 성공·retries 1
    st_rec = Stub([Q.GateHttpError("HTTP 429: quota", 429), GOLDEN_PRE_BLOCK])
    r11 = Q.pre_img_gate(str(img_big), policy=pol(st_rec))
    check("Q3 PRE 429 후 다음 모델 폴백 성공 → block · retries 1 · model 2순위",
          r11["verdict"] == "block" and r11["retries"] == 1 and r11["model"] == "gemini-flash-lite-latest", r11)

    # ================================================================ 4) POST-PG4-GATE (5장 1회 · 골든)
    if not FFMPEG:
        check("Q4 ffmpeg 존재(프레임 추출)", False, "ffmpeg not found")
    else:
        clip = make_clip(TMP / "clip_test.mp4", seconds=1.5)
        ref = make_image(TMP / "ref_916.jpg", (1080, 1920), (200, 80, 40))
        keep = TMP / "keep_pass"
        st_p = Stub([GOLDEN_POST_PASS])
        p = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_p, keep_dir=str(keep)))
        check("Q4 POST 골든 pass(clip1) → pass/ready/ai · fail_count 0",
              p["verdict"] == "pass" and p["action"] == "ready" and p["gen_type"] == "ai" and p["fail_count"] == 0
              and p["reason"] == "all_6_checks_pass", (p["verdict"], p["action"], p["reason"]))
        check("Q4 POST 5장 1회 호출 = [ref, 1초, 4초, 7초, 하단 스트립] + 프롬프트",
              len(st_p.calls) == 1 and len(st_p.images(0)) == 5 and st_p.text(0) == Q.POST_PROMPT
              and all(k in st_p.text(0) for k in ("이미지 5", "new_logo", "text_damage", "structure_change",
                                                  "person_deformity", "crop_cut", "color_jump")))
        _imgs = [Image.open(io.BytesIO(base64.b64decode(d))) for d in st_p.images(0)]
        check("Q4 프레임 3장 720×1280 원해상도 유지", all(im.size == (720, 1280) for im in _imgs[1:4]),
              [im.size for im in _imgs[1:4]])
        check("Q4 하단 전체 스트립 크롭 = 720×384 → 2배 업스케일 1440×768 (전송본은 긴 변 1280)",
              p["crop_size"] == [1440, 768] and _imgs[4].size == (1280, 683), (p["crop_size"], _imgs[4].size))
        check("Q4 참조 9:16 입력본 전처리 1280×720… 아님 720×1280 유지(오리지널 비율)",
              _imgs[0].size == (720, 1280), _imgs[0].size)
        check("Q4 checks 6종 구조·해시·프레임 시각 기록",
              set(p["checks"].keys()) == set(Q.POST_CHECK_KEYS) and len(p["input_sha256"]) == 64
              and len(p["crop_sha256"]) == 64 and p["frames_s"] == [0.2, 0.7, 1.2]
              and all(Path(x).is_file() for x in p["frames_paths"]) and Path(p["crop_path"]).is_file()
              and p["frames_image_size"] == [720, 1280], p["frames_s"])
        check("Q4 POST 공통 메타(model/tokens/retries/elapsed/ref_image)",
              p["model"] == "gemini-3.5-flash-lite" and p["tokens"] == {"in": 111, "out": 22} and p["retries"] == 0
              and p["ref_image"] == str(ref) and p["prompt_version"] == "pg4-v1" and p["gate_version"] == "qg-v1")

        # 1건 위반(조건부 포함) = FAIL → replace_clip_motion · post_motion_fallback
        st_f1 = Stub([GOLDEN_POST_FAIL_NEWLOGO])
        f1 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_f1, keep_dir=str(TMP / "keep_f1")))
        check("Q4 POST 골든 fail(clip3 new_logo) → fail/replace_clip_motion/post_motion_fallback",
              f1["verdict"] == "fail" and f1["action"] == "replace_clip_motion"
              and f1["gen_type"] == "post_motion_fallback" and f1["fail_count"] == 1
              and f1["checks"]["new_logo"]["pass"] is False and "ssmye" in f1["checks"]["new_logo"]["evidence"]
              and f1["reason"] == "violation: new_logo", (f1["verdict"], f1["action"], f1["reason"]))
        st_f2 = Stub([GOLDEN_POST_FAIL_TEXT])
        f2 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_f2, keep_dir=str(TMP / "keep_f2")))
        check("Q4 POST 골든 fail(attempt1 text_damage) → fail/replace_clip_motion",
              f2["verdict"] == "fail" and f2["action"] == "replace_clip_motion" and f2["fail_count"] == 1
              and f2["checks"]["text_damage"]["pass"] is False, (f2["verdict"], f2["reason"]))

        # 6종 모두 true 이지만 fail_count>0 → pass 아님(fail)
        _inconsistent = json.loads(GOLDEN_POST_PASS)
        _inconsistent["fail_count"] = 1
        _inconsistent["overall"] = "fail"
        f3 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2),
                             policy=pol(Stub([json.dumps(_inconsistent, ensure_ascii=False)]), keep_dir=str(TMP / "keep_f3")))
        check("Q4 POST 6종 true·fail_count=1 불일치 → pass 아님(fail)",
              f3["verdict"] == "fail" and f3["action"] == "replace_clip_motion" and f3["fail_count_mismatch"] is True, f3["verdict"])

        # 필드 누락·boolean 아님 → unavailable / hold (fail-closed)
        _missing = json.loads(GOLDEN_POST_PASS)
        del _missing["checks"]["color_jump"]
        f4 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2),
                             policy=pol(Stub([json.dumps(_missing, ensure_ascii=False)]), keep_dir=str(TMP / "keep_f4")))
        check("Q4 POST 6종 중 하나 누락 → unavailable / action hold",
              f4["verdict"] == "unavailable" and f4["action"] == "hold" and f4["gen_type"] == ""
              and f4["retries"] == 2, (f4["verdict"], f4["action"], f4["retries"]))
        _nonbool = json.loads(GOLDEN_POST_PASS)
        _nonbool["checks"]["crop_cut"]["pass"] = "true"
        f5 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2),
                             policy=pol(Stub([json.dumps(_nonbool, ensure_ascii=False)]), keep_dir=str(TMP / "keep_f5")))
        check("Q4 POST pass 가 boolean 아님 → unavailable / hold",
              f5["verdict"] == "unavailable" and f5["action"] == "hold", (f5["verdict"], f5["action"]))
        _fcmissing = json.loads(GOLDEN_POST_PASS)
        del _fcmissing["fail_count"]
        f6 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2),
                             policy=pol(Stub([json.dumps(_fcmissing, ensure_ascii=False)]), keep_dir=str(TMP / "keep_f6")))
        check("Q4 POST fail_count 누락 → unavailable / hold", f6["verdict"] == "unavailable" and f6["action"] == "hold", f6["verdict"])

        # 429 스텁 → POST hold (fail-closed) · 3시도
        st_p429 = Stub([Q.GateHttpError("HTTP 429: quota", 429)])
        f7 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_p429, keep_dir=str(TMP / "keep_f7")))
        check("Q4 POST 429 스텁 → hold/unavailable · 3시도",
              f7["verdict"] == "unavailable" and f7["action"] == "hold" and f7["retries"] == 2
              and len(st_p429.calls) == 3 and "429" in f7["reason"], (f7["verdict"], f7["action"], f7["retries"]))
        st_p503 = Stub([Q.GateHttpError("HTTP 503: busy", 503)])
        f8 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_p503, keep_dir=str(TMP / "keep_f8")))
        check("Q4 POST 503 스텁 → hold · 3시도", f8["verdict"] == "unavailable" and f8["action"] == "hold"
              and len(st_p503.calls) == 3, f8["reason"])
        st_to = Stub([Q.GateHttpError("network: timed out", 0)])
        f9 = Q.post_pg4_gate(str(clip), str(ref), frames=(0.2, 0.7, 1.2), policy=pol(st_to, keep_dir=str(TMP / "keep_f9")))
        check("Q4 POST 타임아웃 스텁 → hold · 3시도", f9["verdict"] == "unavailable" and f9["action"] == "hold"
              and len(st_to.calls) == 3, f9["reason"])
        st_noclip = Stub([GOLDEN_POST_PASS])
        f10 = Q.post_pg4_gate(str(TMP / "missing.mp4"), str(ref), frames=(0.2, 0.7, 1.2),
                              policy=pol(st_noclip, keep_dir=str(TMP / "keep_f10")))
        check("Q4 클립 없음(입력 오류) → unavailable / hold · API 호출 0",
              f10["verdict"] == "unavailable" and f10["action"] == "hold" and len(st_noclip.calls) == 0
              and "input_error" in f10["reason"], (f10["verdict"], f10["reason"]))
        # POST 4장이 아니라 항상 5장 — 하단 스트립 크롭 파일 해시가 결과에 남는다
        check("Q4 POST 결과에 crop_sha256·frames_paths·ref_image 기록",
              len(p["crop_sha256"]) == 64 and len(p["frames_paths"]) == 3 and p["ref_image"] == str(ref))

# ================================================================ 5) 429 연속 3클립 → 중단 + 알림 / 건 단위
finally:
    if _prev_mark is None:
        os.environ.pop("GEMINI_API_KEY_MARK", None)
    else:
        os.environ["GEMINI_API_KEY_MARK"] = _prev_mark
streak = Q.GateStreak(limit=3)
_s1 = streak.record("unavailable")
_s2 = streak.record("unavailable")
_s3 = streak.record("unavailable")
check("Q5 unavailable 연속 1·2회는 계속", _s1["stop"] is False and _s2["stop"] is False and _s3["consecutive"] == 3)
check("Q5 unavailable 연속 3클립 → stop+notify", _s3["stop"] is True and _s3["notify"] is True, _s3)
streak.record("pass")
_s4 = streak.record("unavailable")
check("Q5 통과 클립이 끼면 연속 카운트 리셋", _s4["consecutive"] == 1 and _s4["stop"] is False, _s4)
check("Q5 unavailable 은 skipped 를 끊지 않는다", streak.record("skipped")["consecutive"] == 1)

_r = lambda action: {"action": action}  # noqa: E731
d0 = Q.clip_set_decision([_r("ready"), _r("ready"), _r("ready")])
check("Q5 3클립 전부 통과 → full(풀영상)", d0["decision"] == "full" and d0["bucket"] == "full_video"
      and d0["hold"] is False and d0["notify"] is False, d0)
d1 = Q.clip_set_decision([_r("replace_clip_motion"), _r("ready"), _r("ready")])
check("Q5 1클립 대체 → partial_replace(부분 대체 · 대체 클립 1)", d1["decision"] == "partial_replace"
      and d1["bucket"] == "partial_replace" and d1["replaced"] == 1 and d1["hold"] is False and d1["notify"] is False, d1)
d2 = Q.clip_set_decision([_r("replace_clip_motion"), _r("replace_clip_motion"), _r("ready")])
check("Q5 3클립 중 2개 대체 → hold + 루다 알림(부분 대체 게시 금지)", d2["decision"] == "hold"
      and d2["hold"] is True and d2["notify"] is True and d2["replaced"] == 2, d2)
d3 = Q.clip_set_decision([_r("replace_clip_motion")] * 3)
check("Q5 3클립 전부 대체 → zero_motion(0원 전환) + 알림", d3["decision"] == "zero_motion"
      and d3["bucket"] == "zero_motion" and d3["notify"] is True and d3["hold"] is False, d3)
d4 = Q.clip_set_decision([_r("ready"), _r("hold"), _r("ready")])
check("Q5 한 클립이라도 unavailable(hold) → 건 hold + 알림", d4["decision"] == "hold"
      and d4["hold"] is True and d4["notify"] is True, d4)
d5 = Q.clip_set_decision([_r("ready"), _r("ready")], total_clips=3)
check("Q5 3클립 중 미집계(생성 중단 등) → hold", d5["decision"] == "hold" and d5["missing"] == 1, d5)

# ================================================================ 6) 0원 모션 대체 argv
_img_m = make_image(TMP / "motion_src.jpg", (1080, 1920), (50, 50, 60))
_argv8 = Q.motion_fallback_argv(_img_m, TMP / "out_motion8.mp4")
_vf = _argv8[_argv8.index("-vf") + 1] if "-vf" in _argv8 else ""
check("Q6 motion_fallback_argv 기본 = 8초 · 1080×1920 · 24fps · 무음(-an)",
      _argv8[0] == "ffmpeg" and "-an" in _argv8 and _argv8[_argv8.index("-t") + 1] == "8.000"
      and "s=1080x1920" in _vf and "fps=24" in _vf and "-r" in _argv8, _argv8)
check("Q6 zoompan 식 = shorts_assembler L813-820 재사용(min(1+0.00035*on,1.10) · 중앙 고정)",
      "zoompan=z='min(1+0.00035*on,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'" in _vf, _vf)
check("Q6 motion_fallback_argv 는 순수 함수 — 파일을 만들지 않는다", not (TMP / "out_motion8.mp4").exists())
if not FFMPEG or not FFPROBE:
    check("Q6 ffmpeg/ffprobe 실실행 검증", False, "ffmpeg/ffprobe not found")
else:
    _out2 = TMP / "out_motion2.mp4"
    _argv2 = Q.motion_fallback_argv(_img_m, _out2, seconds=2)
    _run = subprocess.run(_argv2, capture_output=True, encoding="utf-8", errors="replace", timeout=180)
    _probe = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                             "stream=codec_type,width,height,r_frame_rate:format=duration",
                             "-of", "json", str(_out2)], capture_output=True, text=True)
    try:
        _pj = json.loads(_probe.stdout or "{}")
        _vstreams = [s for s in _pj.get("streams", []) if s.get("codec_type") == "video"]
        _astreams = [s for s in _pj.get("streams", []) if s.get("codec_type") == "audio"]
        _dur = float((_pj.get("format") or {}).get("duration") or 0)
        check("Q6 argv 실실행 → 1080×1920 · 24fps · 2초 · 오디오 0",
              _run.returncode == 0 and _out2.is_file() and len(_vstreams) == 1 and len(_astreams) == 0
              and _vstreams[0].get("width") == 1080 and _vstreams[0].get("height") == 1920
              and _vstreams[0].get("r_frame_rate") == "24/1" and abs(_dur - 2.0) < 0.25,
              (_run.stderr[-200:], _vstreams, _dur))
    except Exception as _err:  # noqa: BLE001
        check("Q6 argv 실실행 → 1080×1920 · 24fps · 2초 · 오디오 0", False, repr(_err)[:200])

# ================================================================ 7) 6채널 연결점 (annotate_scene_images)
_rows = [{"path": str(make_image(TMP / "sceneA.jpg", (300, 400)))},
         {"path": str(make_image(TMP / "sceneB.jpg", (300, 400)))},
         {"path": str(TMP / "missing_scene.jpg")}]
_st_ann_off = Stub([GOLDEN_PRE_BLOCK])
_env_off = os.environ.pop("QUALITY_GATE_ENABLED", None)
try:
    _res_off = Q.annotate_scene_images(_rows, channel="vector", policy={"transport": _st_ann_off})
    check("Q7 기본 OFF annotate → skipped · 호출 0 · images_meta 무변경",
          _res_off["skipped"] is True and len(_st_ann_off.calls) == 0 and all("ai_video_ok" not in r for r in _rows),
          (_res_off, _rows))
finally:
    if _env_off is not None:
        os.environ["QUALITY_GATE_ENABLED"] = _env_off
    else:
        os.environ.pop("QUALITY_GATE_ENABLED", None)
_st_ann = Stub([GOLDEN_PRE_PASS, GOLDEN_PRE_BLOCK])
_res_on = Q.annotate_scene_images(_rows, channel="vector", policy=pol(_st_ann))
check("Q7 ON annotate → 장면별 ai_video_ok 기록(True/False) · 빈 경로는 건너뜀",
      _res_on["checked"] == 2 and _rows[0].get("ai_video_ok") is True and _rows[1].get("ai_video_ok") is False
      and "ai_video_ok" not in _rows[2] and _rows[0]["pre_gate"]["verdict"] == "pass"
      and _rows[1]["pre_gate"]["decision"] == "motion_only", (_res_on, _rows))
_res_again = Q.annotate_scene_images(_rows, channel="vector", policy=pol(_st_ann))
check("Q7 이미 판정된 장면은 재호출하지 않는다(재렌더 시 추가 호출 0)",
      _res_again["checked"] == 0 and len(_st_ann.calls) == 2, (_res_again, len(_st_ann.calls)))
_prod_src = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
_i_ensure = _prod_src.find("images = ensure_scene_images(script, conf, video_id")
_i_annot = _prod_src.find("_qg.annotate_scene_images(images")
check("Q7 mw_a1_producer.render_video — ensure_scene_images 직후에 annotate_scene_images 연결",
      0 < _i_ensure < _i_annot < _i_ensure + 1400, (_i_ensure, _i_annot))
check("Q7 연결은 try/except 로 렌더를 막지 않는다",
      "게이트 오류는 렌더를 막지 않는다" in _prod_src and "A1 품질게이트 PRE 판정 실패" in _prod_src)

# ================================================================ 8) 모듈 의존성·키 비노출
_mod_src = (HERE / "mw_quality_gate.py").read_text(encoding="utf-8")
check("Q8 모듈은 DB·스케줄러를 import 하지 않는다",
      not any(x in _mod_src for x in ("import mw_supabase", "import mw_core", "from mw_core", "import mw_routines",
                                      "import mw_shop", "import mw_flyer", "audit_video")))
check("Q8 키는 mw_gemini.gemini_key(\"mark\") 재사용 · 로그·반환값에 키/base64 없음",
      "gemini_key(\"mark\")" in _mod_src and "api_key" not in json.dumps(r, ensure_ascii=False).lower()
      and "SECRET-QG-TEST-KEY" not in json.dumps(r, ensure_ascii=False))
if _prev_mark is None:
    pass

shutil.rmtree(TMP, ignore_errors=True)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)

