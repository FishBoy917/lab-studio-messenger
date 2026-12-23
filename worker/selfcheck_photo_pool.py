# -*- coding: utf-8 -*-
"""selfcheck_photo_pool.py — 비쇼핑 뉴스 2채널 인물 사진 풀(mw_photo_pool) 자체 점검 (2026-12-24 N12)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: 557×1057 생성분 → 상단 크롭·1080×1920 업스케일 → Vision 통과 적재 · 불합격 폐기 · 원본 550×1000 미만 폐기 ·
      회전(LRU) · 402 대기 · 하루 생성/ Vision 예산 · 마크 키 한도 부족 시 쉼 · PHOTO_POOL_PAUSED · 풀 0 → None(pool_empty)
"""
import io
import json
import os
import sys
import tempfile
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"   # 사진 풀 동작 점검은 photo_mixed 모드로

from PIL import Image  # noqa: E402

import mw_photo_pool as P  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="photo_pool_sc_"))
P.POOL_DIR = TMP / "pool"
P.STATE_DIR = TMP / "state"
P.STATE_DIR.mkdir(parents=True, exist_ok=True)
P.POLL_SECONDS = 60


def _jpeg(w, h):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (180, 160, 140)).save(buf, "JPEG", quality=88)
    return buf.getvalue()


_RAW_SMALL = _jpeg(557, 1057)     # 실측 크기 생성분
_RAW_TINY = _jpeg(500, 900)       # 원본 기준(550×1000) 미만
_CALLS = {"fetch": 0}


def _fake_fetch(prompt, seed, timeout=90):
    _CALLS["fetch"] += 1
    return _RAW_SMALL


_VISION = {"ok": True, "quality": "good", "answers": {"real_photo": True, "person_ok": True, "no_text": True, "no_deformity": True}}
_ORIG_VISION = P.vision_check
P.vision_check = lambda path, channel, log_fn=None: dict(_VISION)
P._fetch_pollinations = _fake_fetch

# 1) 557×1057 생성분 → 크롭·1080×1920 업스케일 → Vision 통과 적재
item = P.generate_one("lighthouse")
check("1 생성·적재: item 반환", isinstance(item, dict) and item.get("tag"), str(item)[:120])
if item:
    p = Path(item["path"])
    with Image.open(p) as im:
        check("1 최종 파일 1080×1920", im.size == (1080, 1920), str(im.size))
    check("1 원본 크기 기록 557×1057", item.get("src_w") == 557 and item.get("src_h") == 1057, f"{item.get('src_w')}x{item.get('src_h')}")
    check("1 credit 'AI 생성 이미지(가상 인물) · <tag>'", item.get("credit") == f"AI 생성 이미지(가상 인물) · {item.get('tag')}", str(item.get("credit")))
    pool = P.load_pool("lighthouse")
    check("1 pool.json 적재 · vision.ok", len(pool.get("items") or []) == 1 and pool["items"][0]["vision"].get("ok") is True)
    check("1 temp 원본 폐기", not (P.pool_dir("lighthouse") / "_tmp" / f"{item['tag']}_raw.jpg").exists())

# 2) 두 번째 생성 → 태그 b · 풀 2장(MIN 2)
item2 = P.generate_one("lighthouse")
check("2 두 번째 태그 b", isinstance(item2, dict) and str(item2.get("tag")).endswith("_b"), str(item2)[:80])
check("2 usable 2장 ≥ PHOTO_POOL_MIN", len(P.usable("lighthouse")) >= P.PHOTO_POOL_MIN["lighthouse"])

# 3) 회전(LRU) — used_count 최소 → last_used_at 오래된 순
first = P.pick("lighthouse")
P.mark_used("lighthouse", first["tag"])
second = P.pick("lighthouse")
check("3 mark_used 뒤 pick 은 다른 사진(LRU 회전)", second["tag"] != first["tag"], f"{first['tag']} → {second['tag']}")
check("3 wanted_tag 지정 시 그 사진", P.pick("lighthouse", wanted_tag=first["tag"])["tag"] == first["tag"])
check("3 없는 wanted_tag → None", P.pick("lighthouse", wanted_tag="no_such_tag") is None)

# 4) Vision 불합격 → 폐기(풀 수 그대로)
_BAD = {"ok": False, "quality": "blurry", "answers": {"real_photo": True, "person_ok": True, "no_text": False, "no_deformity": True}}
P.vision_check = lambda path, channel, log_fn=None: dict(_BAD)
before_n = len(P.load_pool("lighthouse")["items"])
bad = P.generate_one("lighthouse")
check("4 Vision 4문항 불합격 → None · 폐기(적재 0)", bad is None and len(P.load_pool("lighthouse")["items"]) == before_n)
check("4 불합격 temp 파일 폐기", not any((P.pool_dir("lighthouse") / "_tmp").glob("*_final.jpg")))

# 5) 원본 550×1000 미만 → Vision 호출 전 폐기
P.vision_check = lambda path, channel, log_fn=None: dict(_VISION)
P._fetch_pollinations = lambda prompt, seed, timeout=90: _RAW_TINY
n_vision = len(P.load_pool("lighthouse")["items"])
tiny = P.generate_one("lighthouse")
check("5 원본 500×900 → 폐기(None)", tiny is None and len(P.load_pool("lighthouse")["items"]) == n_vision)
P._fetch_pollinations = _fake_fetch

# 6) 402 → 쿨다운 설정 후 다음 호출은 생성 시도 0
_orig_fetch = P._fetch_pollinations


def _fetch_402(prompt, seed, timeout=90):
    raise urllib.error.HTTPError("https://image.pollinations.ai", 402, "Payment Required", {}, None)


P._fetch_pollinations = _fetch_402
c1 = P.generate_one("vector")
st = P._load_state()
check("6 402 → None + cooldown_until 기록", c1 is None and bool(st.get("cooldown_until")), str(st.get("cooldown_until")))
P._fetch_pollinations = _orig_fetch
calls_before = _CALLS["fetch"]
c2 = P.generate_one("vector")
check("6 쿨다운 중 생성 시도 0", c2 is None and _CALLS["fetch"] == calls_before)
st = P._load_state()
st["cooldown_until"] = ""
P._save_state(st)

# 7) 마크 키 한도(429) → vision_paused → 그날 생성 쉼
P.vision_check = _ORIG_VISION
import mw_gemini as G  # noqa: E402


class _QuotaErr(Exception):
    pass


def _fake_images(*a, **k):
    raise RuntimeError("HTTP 429: quota")


_orig_ci = G.call_gemini_images
G.call_gemini_images = _fake_images
v = P.vision_check(Path("x.jpg"), "lighthouse")
check("7 Vision 429 → ok False · vision_paused 기록", v.get("ok") is False and P._load_state().get("vision_paused") is True)
G.call_gemini_images = _orig_ci
P.vision_check = lambda path, channel, log_fn=None: dict(_VISION)
check("7 vision_paused 면 generate_one → None", P.generate_one("vector") is None)
st = P._load_state()
st["vision_paused"] = False
P._save_state(st)

# 8) 하루 생성 상한 — 채널당 6회
st = P._load_state()
st["gen"] = {"date": st.get("date"), "lighthouse": P.DAILY_GEN_MAX, "vector": 0}
P._save_state(st)
calls_before = _CALLS["fetch"]
check("8 하루 생성 상한 초과 → None(시도 0)", P.generate_one("lighthouse") is None and _CALLS["fetch"] == calls_before)

# 9) PHOTO_POOL_PAUSED 기본 0(켜짐) · 1이면 쉼
os.environ.pop("PHOTO_POOL_PAUSED", None)
check("9 PHOTO_POOL_PAUSED 기본 0 → _paused() False", P._paused() is False)
os.environ["PHOTO_POOL_PAUSED"] = "1"
check("9 PHOTO_POOL_PAUSED=1 → _paused() True · step paused", P._paused() is True and P.step(None) == "paused")
os.environ.pop("PHOTO_POOL_PAUSED", None)
# 9-b) 2026-12-24 A안 — NEWS_VISUAL_MODE=card_only(기본)면 사진 풀 쉼
os.environ["NEWS_VISUAL_MODE"] = "card_only"
check("9b NEWS_VISUAL_MODE=card_only → _paused() True · step paused", P._paused() is True and P.step(None) == "paused")
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"

# 10) 풀 0 → pick None (N8a 인라인 보충 → 실패면 pool_empty)
check("10 빈 채널(vector) 풀 0 → pick None", P.pick("vector") is None)

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
