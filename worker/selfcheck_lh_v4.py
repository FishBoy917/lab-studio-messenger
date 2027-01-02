# -*- coding: utf-8 -*-
"""selfcheck_lh_v4.py — 2027-01-02 LH v4 (등대지기 새 포맷 파일럿) 자체점검 · DB/네트워크 없음

① 스위치 기본값 — LH_NEWS_FORMAT=card(기본) | v4 · LH_SUB_STYLE=bar_line(기본) | two_tier
② v4 이미지 — 1컷 공고문 실물 + 빨간 박스(공고 편) / 2~4컷 인물(사진 풀 우선 · Pollinations 편당 최대 2장)
   · 공고문 없으면 1컷도 인물 · 카드(generate_news_infographic) 미호출 · 기본 card 모드는 그대로(카드 유지)
③ 뮤즈 결과 검증(mw_news_handoff) — v4 는 1컷 official(실물 있을 때)/2~4컷 person · 기본 card 는 불변
④ 2단 자막(two_tier) — 상단 헤드라인 y180~320·18자 1줄 / 하단 자막 y1380~1620·72~84px·12자×2줄·노란 키워드 1개
   · 기본 bar_line 은 그대로
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
os.chdir(HERE)

import mw_a1_images as I  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_moa_trigger as T  # noqa: E402
import mw_news_handoff as M  # noqa: E402
import shorts_assembler as SA  # noqa: E402
from PIL import Image  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ====================================================================== ① 스위치 기본값
os.environ.pop("LH_NEWS_FORMAT", None)
os.environ.pop("LH_SUB_STYLE", None)
os.environ.pop("NEWS_VISUAL_MODE", None)
check("① LH_NEWS_FORMAT 기본(미설정) = card", C.lh_news_format() == "card", C.lh_news_format())
check("① LH_SUB_STYLE 기본(미설정) = bar_line", C.lh_sub_style() == "bar_line", C.lh_sub_style())
with mock.patch.dict(os.environ, {"LH_NEWS_FORMAT": "v4"}):
    check("① LH_NEWS_FORMAT=v4 → v4", C.lh_news_format() == "v4", C.lh_news_format())
with mock.patch.dict(os.environ, {"LH_NEWS_FORMAT": "bogus"}):
    check("① LH_NEWS_FORMAT 이상값 → card", C.lh_news_format() == "card", C.lh_news_format())
with mock.patch.dict(os.environ, {"LH_SUB_STYLE": "two_tier"}):
    check("① LH_SUB_STYLE=two_tier → two_tier", C.lh_sub_style() == "two_tier", C.lh_sub_style())
with mock.patch.dict(os.environ, {"LH_SUB_STYLE": "bogus"}):
    check("① LH_SUB_STYLE 이상값 → bar_line", C.lh_sub_style() == "bar_line", C.lh_sub_style())

# ====================================================================== ② v4 이미지
_TMP = Path(tempfile.mkdtemp(prefix="lh_v4_sc_"))
_ORIG = (I.ASSET_ROOT, I._pool_apply, I._official_image_download, I._news_card_image, I._from_pollinations)
try:
    I.ASSET_ROOT = _TMP
    _conf = C.get_channel("lighthouse")
    _card_calls, _pool_calls, _pol_calls = [], [], []

    def _fake_card(script, conf, sc, out, src_name, src_date, card_facts, index, total, log_fn=None):
        _card_calls.append(str(out))
        Image.new("RGB", (108, 192), (240, 240, 240)).save(out, "JPEG")
        return {"path": str(out), "source": "chart", "match": "verified"}

    def _fake_pool(channel, wanted, out, used, log_fn=None, force=False):
        _pool_calls.append({"ch": channel, "force": force})
        Image.new("RGB", (108, 192), (10, 120, 200)).save(out, "JPEG")
        return {"path": str(out), "source": "pool", "match": "verified", "pool_verified": True, "pool_tag": "lh_t"}

    def _fake_dl(url, out, timeout=20):
        Image.new("RGB", (540, 960), (250, 250, 250)).save(out, "JPEG")
        return True

    def _fake_pol(prompt, seed, out):
        _pol_calls.append(str(out))
        Image.new("RGB", (108, 192), (30, 60, 90)).save(out, "JPEG")
        return True

    I._news_card_image = _fake_card
    I._pool_apply = _fake_pool
    I._official_image_download = _fake_dl
    I._from_pollinations = _fake_pol

    def _script(official_url=""):
        return {
            "title": "기초연금 인상",
            "scenes": [{"text": f"장면{i + 1}", "tts": f"장면{i + 1}"} for i in range(4)],
            "scene_shots": [{"shot": "official" if official_url else "person", "image_url": official_url}]
                           + [{"shot": "person", "image_url": ""} for _ in range(3)],
            "news_source": {"name": "보건복지부", "date": "2026-12-23"},
        }

    def _run(script, vid, env):
        _card_calls.clear(); _pool_calls.clear(); _pol_calls.clear()
        outdir = I.ASSET_ROOT / vid
        outdir.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, env, clear=False):
            res = I._ensure_news_scene_images(script, _conf, vid, "기초연금", outdir, outdir / "images.json")
        return res

    # ②-1 공고문 실물 있음 → 1컷 official + 빨간 박스, 2~4컷 인물(pool)
    _res = _run(_script("https://example.com/notice.jpg"), "v4a", {"LH_NEWS_FORMAT": "v4", "NEWS_VISUAL_MODE": "card_only"})
    check("② v4 1컷 = 공고문 실물(official · shot official)",
          len(_res) == 4 and _res[0].get("source") == "official" and _res[0].get("shot") == "official"
          and Path(str(_res[0].get("path") or "")).exists(), str(_res[0])[:200])
    _im = Image.open(_res[0]["path"]).convert("RGB")
    _ipx = _im.load()
    _red = sum(1 for yy in range(0, _im.size[1], 2) for xx in range(0, _im.size[0], 2)
               if _ipx[xx, yy][0] > 170 and _ipx[xx, yy][1] < 90 and _ipx[xx, yy][2] < 90)
    check("② v4 1컷 빨간 강조 박스 그려짐(빨간 픽셀)", _red > 1000, str(_red))
    check("② v4 2~4컷 = 인물(person · 사진 풀 force=True)",
          [r.get("shot") for r in _res[1:]] == ["person"] * 3
          and all(r.get("source") == "pool" for r in _res[1:])
          and len(_pool_calls) == 3 and all(c["force"] for c in _pool_calls), str(_pool_calls))
    check("② v4 카드(generate_news_infographic) 미호출", len(_card_calls) == 0, str(_card_calls))

    # ②-2 공고문 실물 없음 → 1컷도 인물
    _res2 = _run(_script(""), "v4b", {"LH_NEWS_FORMAT": "v4"})
    check("② v4 공고문 없으면 1컷도 인물(person · 4컷 모두 pool)",
          len(_res2) == 4 and [r.get("shot") for r in _res2] == ["person"] * 4
          and all(r.get("source") == "pool" for r in _res2) and len(_card_calls) == 0, str(_res2[0])[:160])

    # ②-3 공고문 내려받기 실패 → 1컷도 인물(카드 아님)
    I._official_image_download = lambda url, out, timeout=20: False
    _res3 = _run(_script("https://example.com/bad.jpg"), "v4c", {"LH_NEWS_FORMAT": "v4"})
    check("② v4 공고문 내려받기 실패 → 1컷도 인물 · 카드 0",
          _res3[0].get("shot") == "person" and _res3[0].get("source") == "pool" and len(_card_calls) == 0, str(_res3[0])[:160])
    I._official_image_download = _fake_dl

    # ②-4 사진 풀 0 → Pollinations 편당 최대 2장 → 나머지는 pool_empty(카드 대체 금지 · 파일럿 보류)
    I._pool_apply = lambda *a, **k: None
    _res4 = _run(_script(""), "v4d", {"LH_NEWS_FORMAT": "v4"})
    check("② v4 사진 풀 0 → Pollinations 최대 2장 + 나머지 pool_empty(카드 0)",
          len(_pol_calls) == 2 and _res4[0].get("source") == "pollinations" and _res4[1].get("source") == "pollinations"
          and _res4[2].get("match") == "pool_empty" and _res4[3].get("match") == "pool_empty"
          and len(_card_calls) == 0, f"pol={len(_pol_calls)} src={[r.get('source') for r in _res4]}")
    I._pool_apply = _fake_pool

    # ②-5 기본 card 모드(스위치 미설정) → 기존처럼 카드 4장(카드 코드 유지)
    _res5 = _run(_script(""), "carddef", {})
    check("② 기본 card 모드(LH_NEWS_FORMAT 미설정) → 카드 4장 그대로(현행 불변)",
          len(_card_calls) == 4 and all(r.get("source") == "chart" for r in _res5), str([r.get("source") for r in _res5]))
finally:
    I.ASSET_ROOT, I._pool_apply, I._official_image_download, I._news_card_image, I._from_pollinations = _ORIG
    shutil.rmtree(_TMP, ignore_errors=True)

# ====================================================================== ③ 뮤즈 결과 검증 (mw_news_handoff)
_ex = T._NEWS_EXAMPLE_LIGHTHOUSE_CARD
_p0 = json.loads(_ex)
_h = {k: _p0.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}
with mock.patch.dict(os.environ, {"LH_NEWS_FORMAT": "v4", "NEWS_VISUAL_MODE": "card_only"}):
    _v, _out = M.validate_and_fix(json.loads(_ex), {"key": "lighthouse"}, None, _h)
check("③ v4 검증 — 공고문 실물 없으면 4컷 모두 person(card 장면 없음)",
      _v == "ok" and [s.get("shot") for s in _out["scenes"]] == ["person"] * 4, f"{_v} {str(_out)[:120]}")
_p1 = json.loads(_ex)
_p1["source"]["official_image_url"] = "https://example.com/notice.jpg"
_h1 = dict(_h); _h1["source"] = _p1["source"]
with mock.patch.dict(os.environ, {"LH_NEWS_FORMAT": "v4", "NEWS_VISUAL_MODE": "card_only"}):
    _v1, _out1 = M.validate_and_fix(json.loads(json.dumps(_p1)), {"key": "lighthouse"}, None, _h1)
check("③ v4 검증 — 공고문 실물 있으면 1컷 official(image_url 채움) · 2~4컷 person",
      _v1 == "ok" and [s.get("shot") for s in _out1["scenes"]] == ["official", "person", "person", "person"]
      and _out1["scenes"][0].get("image_url") == "https://example.com/notice.jpg", f"{_v1} {str(_out1)[:160]}")
with mock.patch.dict(os.environ, {"NEWS_VISUAL_MODE": "card_only"}) and mock.patch.dict(os.environ, {}, clear=False):
    os.environ.pop("LH_NEWS_FORMAT", None)
    _v2, _out2 = M.validate_and_fix(json.loads(_ex), {"key": "lighthouse"}, None, _h)
check("③ 기본 card 검증은 그대로 — 4컷 모두 card(현행 불변)",
      _v2 == "ok" and [s.get("shot") for s in _out2["scenes"]] == ["card"] * 4, f"{_v2} {str(_out2)[:120]}")

# ====================================================================== ④ 2단 자막 (two_tier · 옵션)
_FONTS = (str(HERE.parent / "assets" / "fonts" / "Pretendard-Bold.otf"), r"C:\Windows\Fonts\Pretendard-Bold.otf",
          r"C:\Windows\Fonts\malgunbd.ttf", "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf")
_FONT = next((p for p in _FONTS if Path(p).is_file()), "")
check("④ 한글 폰트 확보(2단 자막 렌더 시험용)", bool(_FONT), str(_FONTS))
if _FONT:
    _BG = (20, 20, 20, 255)

    def _nonbg(px, box=None):
        n = 0
        for yy in range(box[1], box[3]):
            for xx in range(box[0], box[2]):
                if px[xx, yy][:3] != _BG[:3]:
                    n += 1
        return n

    check("④ two_tier_keyword — 금액 숫자 1개 추출", SA.two_tier_keyword("기초연금 월 34만 원 받아요") == "34만 원",
          SA.two_tier_keyword("기초연금 월 34만 원 받아요"))
    check("④ two_tier_keyword — 숫자 없으면 빈 문자열", SA.two_tier_keyword("신청 방법을 확인하세요") == "")

    _im = Image.new("RGBA", (1080, 1920), _BG)
    _ok = SA.draw_text_block_two_tier(_im, "기초연금 월 34만 원", _FONT, (150, 72, 50))
    check("④ two_tier 하단 자막 12자×2줄 규격 안 → True", _ok is True)
    _rgb = _im.convert("RGB")
    _px = _rgb.load()
    _yel = sum(1 for y in range(1920) for x in range(1080)
               if _px[x, y][0] >= 235 and 190 <= _px[x, y][1] <= 235 and _px[x, y][2] <= 40)
    check("④ 노란 키워드(#FFD400) 픽셀 존재", _yel > 200, str(_yel))
    check("④ 하단 자막은 y 1380~1620 밴드(+배경 패딩 24px) 안",
          _nonbg(_px, (0, 0, 1080, 1320)) == 0 and _nonbg(_px, (0, 1660, 1080, 1920)) == 0
          and _nonbg(_px, (0, 1320, 1080, 1660)) > 500)

    _im2 = Image.new("RGBA", (1080, 1920), _BG)
    _ok2 = SA.draw_text_block_two_tier(_im2, "기초연금 월 34만 원", _FONT, (150, 72, 50), head="난방비 지원 26만 원")
    _px2 = _im2.convert("RGB").load()
    check("④ 상단 헤드라인(18자 이내) — y 180~320 밴드에 그려짐",
          _ok2 is True and _nonbg(_px2, (0, 120, 1080, 340)) > 300 and _nonbg(_px2, (0, 400, 1080, 1300)) == 0)
    check("④ 헤드라인 19자(18자 초과) → False", SA.draw_text_block_two_tier(Image.new("RGBA", (1080, 1920), _BG),
                                                                       "짧은 자막", _FONT, (150, 72, 50), head="가" * 19) is False)
    check("④ 자막 3줄 초과(12자×3줄) → False", SA.draw_text_block_two_tier(Image.new("RGBA", (1080, 1920), _BG),
                                                                     "가" * 30, _FONT, (150, 72, 50)) is False)
    _im3 = Image.new("RGBA", (1080, 1920), _BG)
    _ok3 = SA.draw_text_block_two_tier(_im3, "신청 방법을 확인하세요", _FONT, (150, 72, 50))
    _px3 = _im3.convert("RGB").load()
    _yel3 = sum(1 for y in range(1920) for x in range(1080)
                if _px3[x, y][0] >= 235 and 190 <= _px3[x, y][1] <= 235 and _px3[x, y][2] <= 40)
    check("④ 숫자 없는 자막 → 노란 키워드 0 · 그래도 True", _ok3 is True and _yel3 == 0, str(_yel3))

check("④ Project.sub_style 기본 = bar_line", SA.Project().sub_style == "bar_line")
_pa = Path(SA.__file__).read_text(encoding="utf-8")
_pp = Path(HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
check("④ producer — LH_SUB_STYLE=two_tier 일 때만 script_json.sub_style 설정",
      'if lh_sub_style() == "two_tier":' in _pp and 'script_json["sub_style"] = "two_tier"' in _pp)
check("④ 조립기 — p.sub_style == two_tier 분기 존재(기본 경로 불변)",
      'if p.sub_style == "two_tier":' in _pa and "draw_text_block_two_tier(" in _pa)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")

