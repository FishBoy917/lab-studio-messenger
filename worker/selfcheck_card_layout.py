# -*- coding: utf-8 -*-
"""selfcheck_card_layout.py — 카드 3채널(오늘의 한 장·등대지기·벡터) 디자인·자막 + 눈깜빡 전환 개선(CT) 자체 점검 (2026-12-25)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① 뉴스 카드(등대·벡터) — 제목·불릿·출처·푸터 가운데 정렬 + 본문 세로 중앙 배치 · template 2026-12-25.v6
② 오늘의 한 장 — 대표 그린 강조색 #96EC84(대비 규칙: 위에는 짙은 글자 #1F2430 만) · 상단 헤더 바 · 가운데 정렬·세로 중앙
③ card_only(기본) 카드·공식 장면 하단 낭독 자막 복원(2026-12-27 UD v8) · photo_mixed 도 켜짐 · cardnews 는 켜짐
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


# ---------------------------------------------------------------- ① 뉴스 카드 통일 뼈대(2026-12-26 UD) — 가운데 정렬 · 근거 표 · 핵심 숫자 · 사실 2줄
dr = []
_ot = ImageDraw.ImageDraw.text
ImageDraw.ImageDraw.text = lambda s, xy, t, *a, **k: (dr.append((str(t), xy[0], xy[1], k.get("font"))), _ot(s, xy, t, *a, **k))[1]
try:
    ev = PC.generate_news_infographic("기초연금 제도 안내", ["기초연금 34만 원", "받으실 수 있어요", "대상: 만 65세 이상"],
                                      "보건복지부", "2026-12-23", TMP / "lh.jpg", index=1, total=4, channel="lighthouse")
finally:
    ImageDraw.ImageDraw.text = _ot


def _ctr(t, pick="first"):
    rows = [r for r in dr if r[0] == t and r[3] is not None]
    if not rows:
        return None
    row = max(rows, key=lambda r: r[3].size) if pick == "max" else rows[0]
    return row[1] + _draw.textlength(t, font=row[3]) / 2


centers = [_ctr(t, p) for t, p in (("기초연금 제도 안내", "first"), ("34만 원", "max"), ("받으실 수 있어요", "first"),
                                   ("대상: 만 65세 이상", "first"), ("출처: 보건복지부 · 2026-12-23", "first"),
                                   ("자체 인포그래픽 · 등대지기 1/4", "first"))]
check("① 뉴스 카드 핵심 줄 6종 모두 가운데 정렬(x 중심 540)", all(c is not None and abs(c - 540) < 1 for c in centers), str(centers))
_roles = [e.get("role") for e in (ev.get("motion") or {}).get("elements") or []]
_dr_t = [r[0] for r in dr]
check("① 등대 카드 5번 구조 뼈대 — header·title·tag(작은 라벨)·emphasis(초대형 핵심)·bullet×2·source·footer (요약 박스 없음 · 2026-12-30 LH) · 근거 표 3열 없음",
      _roles == ["header", "title", "tag", "emphasis", "bullet", "bullet", "source", "footer"]
      and "근거 자료" not in _dr_t and "기사일자" not in _dr_t and "핵심 수치·키워드" not in _dr_t
      and "기초연금" in _dr_t and "34만 원" in _dr_t, f"{_roles} {_dr_t[:14]}")
_mmax = max((r for r in dr if r[3] is not None and r[0] == "34만 원"), key=lambda r: r[3].size, default=None)
_el_box = [e for e in (ev.get("motion") or {}).get("elements") or [] if e.get("role") == "box"]
_el_sf = {e.get("role"): e for e in (ev.get("motion") or {}).get("elements") or [] if e.get("role") in ("source", "footer")}
check("① 초대형 핵심 수치 = 카드에서 가장 큰 글자(≥100px) · 설명·강조 수치 2줄 · 하단 요약 박스 제거(낭독 자막과 같은 문구 중복 → 1회만)",
      _mmax is not None and _mmax[3].size >= 100 and _roles.count("bullet") == 2 and len(_el_box) == 0
      and set(_el_sf) == {"source", "footer"}
      and _el_sf["source"]["rect"][1] >= 1610 and _el_sf["footer"]["rect"][3] <= 1770,
      str(_mmax[3].size if _mmax is not None else None) + " " + str(_el_sf))
_src_news_v8 = inspect.getsource(PC.generate_news_infographic)
check("① 뉴스 템플릿 v9 (2026-12-30 LH) · 그리기 코드(가로선·벡터 요약 박스 유지) · 세로 100% panel_h=1920 · 등대 요소는 세이프존(150~1770) 안",
      ev.get("template_version") == "2026-12-30.v9" and PC.NEWS_TEMPLATE_VERSION == "2026-12-30.v9"
      and (ev.get("motion") or {}).get("panel_h") == 1920
      and 'd.rounded_rectangle([box_x0, box_y0, box_x1, box_y1], radius=28, fill=th["box_bg"], outline=acc, width=4)' in _src_news_v8
      and 'd.rounded_rectangle([(W - rw) // 2, y, (W + rw) // 2, y + rule_h], radius=5, fill=acc)' in _src_news_v8
      and all(e["rect"][3] <= 1770 for e in ev["motion"]["elements"])
      and all(e["rect"][1] >= 150 for e in ev["motion"]["elements"] if e["role"] != "header"),
      str([(e["role"], e["rect"][1], e["rect"][3]) for e in ev["motion"]["elements"]]))

# ①-b 핵심 숫자 규칙(2026-12-26 UD v1.1) — 음수·범위 보존 · 조/만 단위 · 사실 줄 전체 스캔 · 패밀리 우선순위 · 라벨 수식어 제외
_mp = PC._news_metric_pick
check("①-b 핵심 숫자 — 음수 부호 보존", _mp("물가 -0.5% 상승", ["체감 물가 하락"])[:1] == ("-0.5%",), str(_mp("물가 -0.5% 상승", ["체감 물가 하락"])))
check("①-b 핵심 숫자 — 범위 보존(10~20만 원 · 10만 원~20만 원 · 10만~20만 원 · 음수 범위 -10~-5만 원)",
      _mp("월 10~20만 원 지원", ["신청하세요"])[:1] == ("10~20만 원",)
      and _mp("배달 10만 원~20만 원", ["기사"])[:1] == ("10만 원~20만 원",)
      and _mp("10만~20만 원 지원", ["기사"])[:1] == ("10만~20만 원",)
      and _mp("지원금 -10~-5만 원", ["기사"])[:1] == ("-10~-5만 원",),
      str(_mp("10만~20만 원 지원", ["기사"])) + " " + str(_mp("지원금 -10~-5만 원", ["기사"])))
check("①-b 핵심 숫자 — 큰 단위(1조원 · 3조 · 2억 · 3만 명 · 1조 2,000억원 · 1시간 30분 · 1만 2000원)",
      _mp("1조원 규모 지원", ["대상은 중소기업"])[:1] == ("1조원",)
      and _mp("예산 3조 투입", ["기사"])[:1] == ("3조",)
      and _mp("2억 확보", ["기사"])[:1] == ("2억",)
      and _mp("3만 명에게 지급", ["신청은 온라인으로"])[:1] == ("3만 명",)
      and _mp("1조 2,000억원 투입", ["예산 확대"])[:1] == ("1조 2,000억원",)
      and _mp("배달 1시간 30분 걸렸다", ["기사 내용"])[:1] == ("1시간 30분",)
      and _mp("최저임금 1만 2000원으로", ["기사"])[:1] == ("1만 2000원",))
check("①-b 핵심 숫자 — %p·%포인트는 %와 다른 단위로 그대로 보존(0.5%p · 0.5%포인트)",
      _mp("금리 0.5%p 인상", ["기사"])[:2] == ("0.5%p", "금리")
      and _mp("0.5%포인트 인상", ["기사"])[:1] == ("0.5%포인트",),
      str(_mp("금리 0.5%p 인상", ["기사"])) + " " + str(_mp("0.5%포인트 인상", ["기사"])))
check("①-b 핵심 숫자 — 쉼표 숫자 · 사실 줄 전체 스캔 · 제목의 사소한 숫자보다 금액 우선",
      _mp("2027년 최저임금 시간당 12,000원 확정", ["1만 2000원으로 인상"])[:2] == ("12,000원", "시간당")
      and _mp("기초연금 인상", ["올해는 주 단위에서 바뀜", "건당 100원 인상"])[:3] == ("100원", "건당", "facts")
      and _mp("3회 신청하세요", ["기초연금 34만 원", "받으실 수 있어요"])[:2] == ("34만 원", "기초연금")
      and _mp("수수료 100원 인상·건수 3배 증가", ["기사 내용"])[:2] == ("100원", "수수료"))
check("①-b 핵심 숫자 — 라벨에 '최대·약·이상·만' 같은 수식어를 쓰지 않는다",
      _mp("에너지바우처 최대 70만 원, 31일 마감", ["기초생활수급 가구"])[:2] == ("70만 원", "에너지바우처")
      and _mp("월 최대 34만 원 지급", ["신청하세요"])[:2] == ("34만 원", "")
      and _mp("만 65세 이상 34만 원", ["기사"])[:2] == ("34만 원", ""))
# ①-c 긴 입력 · 빈 입력(2026-12-26 UD v1.1) — 상한(제목 40자 · 사실 56자) 안에서는 말줄임 0, 넘으면 '…' 로 표시
dr.clear()
ImageDraw.ImageDraw.text = lambda s, xy, t, *a, **k: (dr.append((str(t), xy[0], xy[1], k.get("font"))), _ot(s, xy, t, *a, **k))[1]
try:
    _lt = ("가나다라마바사아자차카타파하 " * 3)[:40]
    _lf = ("가나다라마바사아자차카타파하 " * 4)[:56]
    PC.generate_news_infographic(_lt, [_lf, "받으실 수 있어요"], "보건복지부", "2026-12-23", TMP / "long.jpg", index=1, total=4, channel="lighthouse")
    _long_dr = [r[0] for r in dr]
    dr.clear()
    PC.generate_news_infographic(("가나다라마바사아자차카타파하 " * 8).strip(), ["짧은 사실"], "보건복지부", "2026-12-23", TMP / "over.jpg", index=1, total=4, channel="lighthouse")
    _over_dr = [r[0] for r in dr]
    dr.clear()
    _empty_ev = PC.generate_news_infographic("", [], "", "", TMP / "empty.jpg", index=1, total=1, channel="vector")
finally:
    ImageDraw.ImageDraw.text = _ot
_lt_hit = [t for t in _long_dr if t.startswith("가나다") and len(t) >= 14][:2]
_lt_ns, _lf_ns = _lt.replace(" ", ""), _lf.replace(" ", "")
check("①-c 제목 40자(상한)는 2줄로 줄지어 말줄임 없이 다 그린다",
      len(_lt_hit) == 2 and not any(t.endswith("…") for t in _lt_hit)
      and "".join(t.replace(" ", "") for t in _lt_hit) == _lt_ns,
      f"{_lt_hit} vs {_lt_ns}")
check("①-c 상한을 넘는 제목은 무음 잘림 대신 '…' 를 붙인다", any(t.endswith("…") for t in _over_dr), str(_over_dr[:8]))
check("①-c 빈 입력(제목·사실·출처 모두 빈 값) — 예외 0 · 제목 '카드 요약' 폴백 · 사실 0줄",
      _empty_ev.get("type") == "news_infographic" and (TMP / "empty.jpg").exists()
      and [e["role"] for e in _empty_ev["motion"]["elements"]].count("bullet") == 0
      and any(e.get("role") == "title" and e.get("text") == "카드 요약" for e in _empty_ev["motion"]["elements"]),
      str([e.get("text") for e in _empty_ev["motion"]["elements"]]))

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
    check("③ card_only 카드·공식 장면 하단 낭독 자막 복원(no_subtitle 없음 · 2026-12-27 UD v8)",
          _co["json"]["scenes"][0].get("no_subtitle") is None and _co["json"]["scenes"][1].get("no_subtitle") is None,
          str([s.get("no_subtitle") for s in _co["json"]["scenes"]]))
    _cv = _sim("vector", {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}],
                          "scene_shots": [{"shot": "card"}, {"shot": "card"}]}, {"news_issue": True})
    check("③ 벡터 카드 장면도 자막 복원(no_subtitle 없음)", all(s.get("no_subtitle") is None for s in _cv["json"]["scenes"]),
          str([s.get("no_subtitle") for s in _cv["json"]["scenes"]]))
    _cv4 = _sim("vector", {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}, {"text": "c", "tts": "c"}, {"text": "d", "tts": "d"}],
                           "scene_shots": [{"shot": "card"}] * 4}, {"news_issue": True})
    check("③ 벡터 3·4장면 hold 3.0 — 장면 JSON 에 실려 shorts_assembler 로 전달(앞 1·2장면·등대·2장면 벡터는 없음)",
          [s.get("hold") for s in _cv4["json"]["scenes"]] == [None, None, 3.0, 3.0]
          and all(s.get("hold") is None for s in _co["json"]["scenes"])
          and all(s.get("hold") is None for s in _cv["json"]["scenes"]),
          str([s.get("hold") for s in _cv4["json"]["scenes"]]))
    _psm = inspect.getsource(P.make_thumbnail)
    _psrc = inspect.getsource(P)
    check("③ 썸네일 — 등대·벡터만 4~5초 캡처(다른 채널 1초 그대로) · 1장면 짧으면 SRT 첫 큐 끝−0.3초로 당김 · 호출부가 채널 전달",
          'in ("lighthouse", "vector")' in _psm and '"1", "0"' in _psm and "_first_scene_end(mp4)" in _psm
          and 'make_thumbnail(mp4, str(conf.get("key") or ""))' in _psrc)
    os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
    _pm = _sim("lighthouse", news_script, {"news_issue": True})
    check("③ photo_mixed 카드 장면도 자막 복원(no_subtitle 없음)", _pm["json"]["scenes"][0].get("no_subtitle") is None)
    os.environ.pop("NEWS_VISUAL_MODE", None)
    _gk = _sim("gakkeum", {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}],
                            "cardnews": {"cover": {"title": "x"}}})
    check("③ 오늘의 한 장 카드뉴스 — 중복 자막 끔(no_subtitle True) · motion=False",
          all(s.get("no_subtitle") is True for s in _gk["json"]["scenes"]) and _gk["json"].get("motion") is False,
          str([s.get("no_subtitle") for s in _gk["json"]["scenes"]]))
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
check("⑤ 등대 자막(2줄)은 카드·출처(1320) 아래에서 시작", _lh_top is not None and _lh_top >= 1320, str(_lh_top))
check("⑤ 오늘의 한 장 자막은 카드 푸터(1246~1280) 아래에서 시작", _gk_top is not None and _gk_top >= 1280, str(_gk_top))
check("⑤ 1080×1920 패드 상단(0) 배치", "canvas.paste(card, (max(0, (1080 - card.width) // 2), 0))" in inspect.getsource(I._life_card_pad))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
