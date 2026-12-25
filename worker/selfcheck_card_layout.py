# -*- coding: utf-8 -*-
"""selfcheck_card_layout.py — 카드 3채널(오늘의 한 장·등대지기·벡터) 디자인·자막 + 눈깜빡 전환 개선(CT) 자체 점검 (2026-12-25)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① 뉴스 카드(등대·벡터) — 제목·불릿·출처·푸터 가운데 정렬 + 본문 세로 중앙 배치 · template 2026-12-25.v4
② 오늘의 한 장 — 대표 그린 강조색 #96EC84(대비 규칙: 위에는 짙은 글자 #1F2430 만) · 상단 헤더 바 · 가운데 정렬·세로 중앙
③ card_only(기본) 카드 장면 하단 낭독 자막 켜짐(no_subtitle 없음) · photo_mixed 카드·공식 이미지 장면은 기존처럼 끔 · cardnews 도 켜짐
④ 눈깜빡 — transition_sec 0.35 + --no-motion 유지 · 조립기 크로스디졸브(xfade) 분기 · 다른 채널은 transition_sec 없음
⑤ 1080×1920 상단(0) 패드 · 카드 본문/푸터와 하단 낭독 자막 자리(SAFE_BOTTOM 1560)가 겹치지 않는다
"""
import json
import inspect
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_pillow_chart as PC  # noqa: E402
import shorts_assembler as A  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

if not any(Path(p).is_file() for p in PC.NEWS_FONT_PATHS):
    for _cand in ("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
                  "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"):
        if Path(_cand).is_file():
            PC.NEWS_FONT_PATHS = (_cand,) + tuple(PC.NEWS_FONT_PATHS)
            break
FONTP = next((p for p in PC.NEWS_FONT_PATHS if Path(p).is_file()), "")
TMP = Path(tempfile.mkdtemp(prefix="card_layout_sc_"))
_draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))


def _lum(rgb):
    def ch(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _cr(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------- ① 뉴스 카드 가운데 정렬 · 세로 중앙
dr = []
_ot = ImageDraw.ImageDraw.text
ImageDraw.ImageDraw.text = lambda s, xy, t, *a, **k: (dr.append((str(t), xy[0], xy[1])), _ot(s, xy, t, *a, **k))[1]
try:
    ev = PC.generate_news_infographic("기초연금 제도 안내", ["기초연금 34만 원", "받으실 수 있어요", "대상: 만 65세 이상"],
                                      "보건복지부", "2026-12-23", TMP / "lh.jpg", index=1, total=4, channel="lighthouse")
finally:
    ImageDraw.ImageDraw.text = _ot
lines = ("기초연금 제도 안내", "기초연금 34만 원", "받으실 수 있어요", "대상: 만 65세 이상",
         "출처: 보건복지부 · 2026-12-23", "자체 인포그래픽 · 등대지기 1/4")
centers = []
for t in lines:
    row = next((r for r in dr if r[0] == t), None)
    if row is None:
        centers.append(None)
        continue
    sz = 78 if t == "기초연금 제도 안내" else (52 if t.startswith("출처") else (40 if t.startswith("자체") else 68))   # 2026-12-25 C3V — 불릿 68px
    centers.append(row[1] + _draw.textlength(t, font=ImageFont.truetype(FONTP, sz)) / 2)
check("① 뉴스 카드 6줄 모두 가운데 정렬(x 중심 540)", all(c is not None and abs(c - 540) < 1 for c in centers), str(centers))
_title_y = next((r[2] for r in dr if r[0] == "기초연금 제도 안내"), 0)
_last = next((r for r in dr if r[0] == "대상: 만 65세 이상"), (0, 0, 0))
check("① 뉴스 카드 본문 세로 중앙 배치(헤더 190~출처 판 1030 안 · 제목 y 300~360)",
      300 <= _title_y <= 360 and _last[2] + 84 <= 1010, f"title_y={_title_y} last={_last[2]}")
check("① 뉴스 템플릿 v5 · 가운데 정렬 코드", ev.get("template_version") == "2026-12-25.v5"
      and "d.text(((W - _tw) / 2, y), ln, font=F(tsize), fill=ink)" in inspect.getsource(PC.generate_news_infographic))

# ---------------------------------------------------------------- ② 오늘의 한 장 색·대비·헤더
check("② 오늘의 한 장 대표 그린 #96EC84 · 대비(짙은 글자 ≥4.5 / 흰 글자 금지)",
      PC.LIFE_CARD_ACCENT == (150, 236, 132) and _cr(PC.LIFE_CARD_ACCENT, PC.LIFE_CARD_INK) >= 4.5
      and _cr(PC.LIFE_CARD_ACCENT, (255, 255, 255)) < 4.5, f"{_cr(PC.LIFE_CARD_ACCENT, PC.LIFE_CARD_INK):.2f}")
check("② 오늘의 한 장 상단 헤더 바 상수·getsource", PC.LIFE_CARD_HEADER_H == 150
      and "d.rectangle([0, 0, W, LIFE_CARD_HEADER_H], fill=acc)" in inspect.getsource(PC.generate_life_card))
check("② 표지 제목 어절 균형 개행(_life_title_wrap)", callable(getattr(PC, "_life_title_wrap", None))
      and "balanced: bool = False" in inspect.getsource(PC._life_fit))

# ---------------------------------------------------------------- ③ 자막 켜기 (render_video 시뮬레이션)
_ORIG = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)


class _Run:
    def __init__(self, cmd):
        self.cmd, self.returncode, self.stdout, self.stderr = cmd, 0, "", ""


def _sim(key, script, job=None):
    seen = {}

    def _fake(cmd, **kw):
        seen["cmd"] = list(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_bytes(b"\x00")
        seen["json"] = json.loads(Path(cmd[cmd.index("--script") + 1]).read_text(encoding="utf-8"))
        return _Run(cmd)

    P.subprocess.run = _fake
    conf = C.get_channel(key)
    P.render_video(script, conf, f"sc_{key}_{len(seen)}", conf["label"], job=job)
    return seen


try:
    P.DRAFT_DIR = TMP / "01_draft"
    P.REVIEW_DIR = TMP / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    I.ensure_scene_images = lambda *a, **k: []
    P._pick_bgm = lambda *a, **k: None
    news_script = {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}],
                   "scene_shots": [{"shot": "card"}, {"shot": "official"}]}
    os.environ.pop("NEWS_VISUAL_MODE", None)
    _co = _sim("lighthouse", news_script, {"news_issue": True})
    check("③ card_only 카드 장면 자막 켜짐(no_subtitle 없음) · 공식 이미지 장면은 끔",
          _co["json"]["scenes"][0].get("no_subtitle") is None and _co["json"]["scenes"][1].get("no_subtitle") is True,
          str([s.get("no_subtitle") for s in _co["json"]["scenes"]]))
    os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
    _pm = _sim("lighthouse", news_script, {"news_issue": True})
    check("③ photo_mixed 카드 장면은 기존처럼 자막 끔", _pm["json"]["scenes"][0].get("no_subtitle") is True)
    os.environ.pop("NEWS_VISUAL_MODE", None)
    _gk = _sim("gakkeum", {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}],
                            "cardnews": {"cover": {"title": "x"}}})
    check("③ 오늘의 한 장 카드뉴스도 자막 켜짐(motion=False 유지)",
          all(s.get("no_subtitle") is None for s in _gk["json"]["scenes"]) and _gk["json"].get("motion") is False)
    _ny = _sim("nyunkkambbak", {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"},
                                                          {"text": "c", "tts": "c"}]})
    check("④ 눈깜빡 transition_sec=0.35 · motion=False · --no-motion",
          _ny["json"].get("transition_sec") == 0.35 and _ny["json"].get("motion") is False and "--no-motion" in _ny["cmd"])
    _vt = _sim("vector", {"title": "t", "scenes": [{"text": "a", "tts": "a"}]})
    check("④ 다른 채널은 transition_sec 없음", _vt["json"].get("transition_sec") is None)
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG

# ---------------------------------------------------------------- ④ 조립기 크로스디졸브 분기
_sa = (HERE.parent / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8")
_bv = _sa[_sa.index("def build_video("):_sa.index("def write_srt(")]
check("④ 조립기 xfade 분기(motion 아닐 때만 · transition_sec 기본 0)", "transition_sec: float = 0.0" in _sa
      and "transition=p.transition_sec" in _sa and "if xf > 0 and not motion and len(scenes) > 1:" in _bv
      and "xfade=transition=fade:duration=" in _bv)

# ---------------------------------------------------------------- ⑤ 자막 안전 영역 (본문과 안 겹침)
def _sub_top(text, max_lines, min_font, max_chars):
    im = Image.new("RGBA", (1080, 1920), (255, 255, 255, 255))
    ok = A.draw_text_block(im, text, FONTP, (150, 72, 50), max_lines, min_font, max_chars)
    if not ok:
        return None
    px = im.convert("RGB")
    for yy in range(1920):
        if px.getpixel((540, yy))[0] < 250:
            return yy
    return None


_lh_top = _sub_top("내 국민연금 운용\n2027년 1월 달라져요", 2, 52, 16)
_gk_top = _sub_top("다음에도 보려면 구독해 주세요", 3, 48, 0)
check("⑤ 등대 자막(2줄)은 출처 판(1270) 아래에서 시작", _lh_top is not None and _lh_top >= 1270, str(_lh_top))
check("⑤ 오늘의 한 장 자막은 카드 푸터(1246~1280) 아래에서 시작", _gk_top is not None and _gk_top >= 1280, str(_gk_top))
check("⑤ 1080×1920 패드 상단(0) 배치", "canvas.paste(card, (max(0, (1080 - card.width) // 2), 0))" in inspect.getsource(I._life_card_pad))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
