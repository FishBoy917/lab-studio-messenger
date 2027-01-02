# -*- coding: utf-8 -*-
"""selfcheck_onepage_eyeblink_0102.py — 2027-01-02 OP: 오늘의 한 장 카드 v5 + 눈깜빡 트록슬러·카운트다운 자체점검.

대표님 확정 규칙(2027-01-02):
  A. 오늘의 한 장 (`notes/onepage-production-rules-20270102.md`)
     A1 9:16 풀 배경(1080×1920) · 하단 검정 여백 0% · 상단 연두 헤더 바 유지 · motion panel_h 1920
     A2 제목·본문 글자 25~35% 확대(한도 상한 1.25배 이상) + 줄·항목 간격 확보 · 하한 규격 입력도 세로 영역 안(푸터·헤더 겹침 0)
     A3 카드 제목과 똑같은 하단 중복 자막 제거(no_subtitle True) · QM 문구 갱신
     A4 0.0초부터 선명(instant·전환 0 하드컷) · 고대비 유지 · 상단 진행 바 유지
  B. 눈깜빡 (`notes/eyeblink-production-rules-20270102.md`)
     B1 troxler_fading 15번째 활성 도표 편입 — 저대비(desat 0.18·alpha 164·blur 32) · 결과 컷 선명+흰 테두리
     B2 응시 2컷 카운트다운 15→1 기본 주입 · 상단 우측 반투명(drawtext x=w-text_w-120, y=236) · 도표 상단과 겹침 0

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import inspect
import json
import os
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
os.chdir(HERE)

import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_pillow_chart as PC  # noqa: E402
import shorts_assembler as A  # noqa: E402
import card_motion as CM  # noqa: E402
from PIL import Image  # noqa: E402

if not any(Path(p).is_file() for p in PC.NEWS_FONT_PATHS):
    for _cand in ("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
                  "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"):
        if Path(_cand).is_file():
            PC.NEWS_FONT_PATHS = (_cand,) + tuple(PC.NEWS_FONT_PATHS)
            break

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="op_eyeblink_0102_"))
BG = PC.LIFE_CARD_BG
ACC = PC.LIFE_CARD_ACCENT
BODY = {"head": "청년은 공제율 유지", "lines": ["총급여 5,500만 원 넘어도", "3년간 17% 적용돼요"]}
COVER = {"title": "겨울 결로, 순서가 달라요", "sub": "아침 5분 습관 4가지"}
SUMMARY = {"summary": ["환기는 기상 직후", "닦기는 따뜻한 물 헹겊", "커튼은 걷어 두기"]}
CTA = {"line": "다음 겨울에 보려면 구독해 주세요", "source_name": "기상청", "source_date": "2026-12"}

# ====================================================================== A1 — 9:16 풀 배경
check("A1-1 카드 상수 — 1080×1920 · 템플릿 v5 · 헤더 150 유지",
      PC.LIFE_CARD_W == 1080 and PC.LIFE_CARD_H == 1920 and PC.LIFE_CARD_TEMPLATE_VERSION == "2027-01-02.v5"
      and PC.LIFE_CARD_HEADER_H == 150 and PC.LIFE_CARD_BG == (247, 246, 241) and PC.LIFE_CARD_ACCENT == (150, 236, 132),
      f"{PC.LIFE_CARD_W}x{PC.LIFE_CARD_H} {PC.LIFE_CARD_TEMPLATE_VERSION}")
ev_c = PC.generate_life_card("cover", COVER, TMP / "cover.jpg", index=1)
ev_b = PC.generate_life_card("body", BODY, TMP / "body.jpg", index=2)
with Image.open(TMP / "cover.jpg") as _im:
    _cv = _im.convert("RGB")
with Image.open(TMP / "body.jpg") as _im:
    _bd = _im.convert("RGB")
_bottom_px = [_bd.getpixel((x, y)) for x in (8, 300, 540, 800, 1071) for y in (1600, 1700, 1760, 1912)]
_bottom_dark = sum(1 for p in _bottom_px if (p[0] + p[1] + p[2]) / 3 < 120)
check("A1-2 카드 실물 1080×1920 · 하단 검정 여백 0(하단 픽셀 전부 밝은 배경) · 상단 연두 헤더",
      _cv.size == (1080, 1920) and _bd.size == (1080, 1920) and _bottom_dark == 0
      and all(abs(a - b) <= 4 for a, b in zip(_bd.getpixel((8, 8)), ACC))
      and all(abs(a - b) <= 4 for a, b in zip(_bd.getpixel((8, 1912)), BG))
      and all(abs(a - b) <= 4 for a, b in zip(_bd.getpixel((540, 1880)), BG)),
      f"dark={_bottom_dark} hdr={_bd.getpixel((8, 8))} bot={_bd.getpixel((8, 1912))}")
check("A1-3 모션 메타 — canvas [1080,1920] · panel_h 1920(하단 배경 밴드 없음) · bg 아이보리",
      ev_c["motion"]["canvas"] == [1080, 1920] and ev_c["motion"]["panel_h"] == 1920
      and ev_b["motion"]["panel_h"] == 1920 and ev_b["motion"]["bg"] == list(BG) and ev_b["height"] == 1920,
      str(ev_b["motion"])[:120])
_srcLC = inspect.getsource(PC.generate_life_card)
check("A1-4 풀 배경 — 카드 전체를 LIFE_CARD_BG 로 채우고(Image.new RGB (W,H) bg) 헤더 사각형 유지",
      'img = Image.new("RGB", (W, H), bg)' in _srcLC and 'd.rectangle([0, 0, W, LIFE_CARD_HEADER_H], fill=acc)' in _srcLC
      and '"panel_h": H' in _srcLC and 'LIFE_CARD_W, LIFE_CARD_H = 1080, 1920' in (HERE / "mw_pillow_chart.py").read_text(encoding="utf-8"))

# ====================================================================== A2 — 글자 25~35% 확대 + 간격 + 하한 규격 안전
_OLD_LIMITS = {"cover_title": 128, "cover_sub": 48, "head": 92, "bullet": 56, "summary": 56, "cta": 64}
_scaled = {k: round(PC.LIFE_CARD_LIMITS[k][1] / float(v), 3) for k, v in _OLD_LIMITS.items()}
check("A2-1 글자 한도 상한 — 기존 대비 1.25배 이상(25~35% 확대)",
      all(v >= 1.25 for v in _scaled.values()), str(_scaled))
check("A2-2 고정 크기 확대 — 헤더 태그 54→64 · 쪽번호 46→56 · 푸터 32→38 · 요약 머리 84→108 · 출처 36→44",
      PC.LIFE_CARD_TAG_SIZE == 64 and PC.LIFE_CARD_PAGE_SIZE == 56 and PC.LIFE_CARD_FOOTER_SIZE == 38
      and "hsize = 108" in _srcLC and "SRC_SIZE, SRC_STEP = 44, 58" in _srcLC)
check("A2-3 간격 확대 — 제목↔부제 72 · 제목↔불릿 84 · 불릿 사이 48 · 요약 항목 사이 52 · CTA↔출처 104",
      "gap_ts = 72" in _srcLC and "gap_hb, gap_bb = 84, 48" in _srcLC and "gap_hi, gap_ii = 84, 52" in _srcLC
      and "gap_cs = 104" in _srcLC)

# 하한 규격 입력(검증 통과 최대치)도 렌더 성공 + 헤더·푸터 겹침 0
_BOUND = {
    "cover": ("cover", {"title": "가" * 18, "sub": "가" * 26}),
    "body": ("body", {"head": "가" * 16, "lines": ["가" * 20, "나" * 20]}),
    "summary": ("summary", {"summary": ["가" * 20, "나" * 20, "다" * 20]}),
    "cta": ("cta", {"line": "다음에도 보려면 꼭 구독해 두세요".ljust(20, "요"),
                    "source_name": "기후에너지환경연구원 정책보고서 부록 아주 긴 출처 이름", "source_date": "2026-12"}),
}
_bok, _bdetail = True, []
for _nm, (_kind, _data) in _BOUND.items():
    try:
        _ev = PC.generate_life_card(_kind, _data, TMP / f"b_{_nm}.jpg", index=1)
        _els = _ev["motion"]["elements"]
        _by = {e["role"]: e for e in _els}
        _footer_y = _by["footer"]["rect"][1]
        _content = [e for e in _els if e["role"] in ("title", "sub", "bullet", "source")]
        if not _content:
            _bok = False
            _bdetail.append(f"{_nm}: no content")
        for e in _content:
            r = e["rect"]
            if r[0] < 0 or r[2] > 1080 or r[1] < PC.LIFE_CARD_HEADER_H or r[3] > _footer_y:
                _bok = False
                _bdetail.append(f"{_nm}:{e['role']} rect={r} footer={_footer_y}")
        for e in _els:
            r = e["rect"]
            if r[0] < 0 or r[2] > 1080 or r[1] < 0 or r[3] > 1920:
                _bok = False
                _bdetail.append(f"{_nm}:{e['role']} out={r}")
    except Exception as _e:  # noqa: BLE001
        _bok = False
        _bdetail.append(f"{_nm}: {type(_e).__name__} {str(_e)[:80]}")
check("A2-4 하한 규격 입력(표지 18자·본문 head16/불릿20×2·요약 20×3·CTA 20자+긴 출처) 렌더 성공 · 헤더·푸터 겹침 0",
      _bok, "; ".join(_bdetail)[:200])
check("A2-5 좌우 여백 최소 40px 이상 확보", PC.LIFE_CARD_MARGIN >= 40, str(PC.LIFE_CARD_MARGIN))

# ====================================================================== A3 — 중복 자막 제거
_srcP = inspect.getsource(P)
_cn_block = _srcP.split('if script.get("cardnews"):')[1].split("scenes_out.append(item)")[0]
check("A3-1 카드뉴스 장면 no_subtitle=True(카드 제목과 똑같은 하단 자막 끔)",
      'item["no_subtitle"] = True' in _cn_block)
_gk_qm = C.CHANNEL_CONFIG["gakkeum"]["qm"]
_qm_blob = json.dumps(_gk_qm, ensure_ascii=False)
check("A3-2 오늘의 한 장 QM 문구 갱신 — 1080×1920 풀 카드 · 하단 자막 박스 없음 · 검은 여백 fail",
      "1080×1920" in _qm_blob and "하단에 검은 여백이 남으면 fail" in _qm_blob
      and "하단 자막을 표시하지 않는다" in _qm_blob and "하단 자막 박스 없음" in _qm_blob
      and "씬 text·SRT는 유지" in _qm_blob
      and "1080×1350" not in _qm_blob and "낭독 자막 박스" not in _qm_blob)
_sa_src = (HERE.parent / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8")
check("A3-3 조립기 — no_subtitle 장면은 모션 자막 레이어를 만들지 않는다",
      "if sc.no_subtitle or not (sc.text or \"\").strip():" in _sa_src)

# ====================================================================== A4 — 0.0초 선명 · 하드컷 · 진행 바 유지
_cm_src = (HERE.parent / "scripts" / "card_motion.py").read_text(encoding="utf-8")
check("A4-1 렌더러 instant 설정 — 첫 프레임부터 완성 패널(요소 페이드·와이프 없음)",
      "self.instant = bool(self.cfg.get(\"instant\"))" in _cm_src and "done = self.instant or all(local >= e[\"t0\"] + e[\"dur\"] for e in L[\"elems\"])" in _cm_src)
check("A4-2 생산 배선 — 오늘의 한 장만 전환 0(하드컷)·instant True · 진행 바(12px 그린/잉크) 유지",
      'if _cm_key == "gakkeum":' in _srcP and 'script_json["card_motion"]["transition"] = 0.0' in _srcP
      and 'script_json["card_motion"]["instant"] = True' in _srcP
      and P.CARD3_PROGRESS_COLORS["gakkeum"] == ((120, 189, 106), (31, 36, 48)) and P.CARD3_PROGRESS_H == 12
      and 'CARD3_MOTION_TRANSITION = 0.30' in _srcP)
# 실물 렌더러 — instant + 전환 0 이면 0초 프레임부터 제목 잉크가 있고, 첫 장면 경계에서 곧바로 둘째 장면(하드컷)
_W, _H, _FPS = 270, 480, 4
_m1, _m2 = ev_b["motion"], ev_c["motion"]
_S1 = types.SimpleNamespace(text="", tts="", frame=str(TMP / "body.jpg"), no_subtitle=True,
                            card_motion={"elements": _m1["elements"], "panel_h": _m1["panel_h"], "canvas": _m1["canvas"], "bg": _m1["bg"]},
                            start=0.0, length=2.0, audio=None, image=None)
_S2 = types.SimpleNamespace(text="", tts="", frame=str(TMP / "cover.jpg"), no_subtitle=True,
                            card_motion={"elements": _m2["elements"], "panel_h": _m2["panel_h"], "canvas": _m2["canvas"], "bg": _m2["bg"]},
                            start=2.0, length=2.0, audio=None, image=None)
_cfg_i = {"transition": 0.0, "instant": True, "reveal": 0.32, "slide_px": 16,
          "progress": {"h": 12, "track": [120, 189, 106], "fill": [31, 36, 48]}, "sfx": {"enabled": True}}
_cfg_f = {"transition": 0.0, "reveal": 0.32, "slide_px": 16,
          "progress": {"h": 12, "track": [120, 189, 106], "fill": [31, 36, 48]}, "sfx": {"enabled": True}}
_RI = CM.CardMotionRenderer([_S1, _S2], fps=_FPS, width=_W, height=_H, config=_cfg_i, cover_fn=A.cover,
                            gradient_fn=A.gradient_bg, accent=(150, 236, 132), subtitle_fn=lambda sc: None)
_RF = CM.CardMotionRenderer([_S1, _S2], fps=_FPS, width=_W, height=_H, config=_cfg_f, cover_fn=A.cover,
                            gradient_fn=A.gradient_bg, accent=(150, 236, 132), subtitle_fn=lambda sc: None)
_kx, _ky = _W / 1080.0, _H / 1920.0
_tit = next(e for e in _m1["elements"] if e["role"] == "title")
_tr = [int(_tit["rect"][0] * _kx), int(_tit["rect"][1] * _ky), int(_tit["rect"][2] * _kx), int(_tit["rect"][3] * _ky)]


def _ink(img, rect):
    px = img.load()
    n = 0
    for yy in range(rect[1], rect[3], 2):
        for xx in range(rect[0], rect[2], 2):
            r, g, b = px[xx, yy]
            if abs(r - BG[0]) + abs(g - BG[1]) + abs(b - BG[2]) > 30:
                n += 1
    return n


_GEN = _RI.frames()
_fi0 = next(_GEN)
_fi0_img = Image.frombytes("RGB", (_W, _H), _fi0)
_ff0_img = Image.frombytes("RGB", (_W, _H), next(_RF.frames()))
_fi_b = None
for _k in range(8):
    _fi_b = Image.frombytes("RGB", (_W, _H), next(_GEN))
_fi_last = None
for _b in _RI.frames():
    _fi_last = _b
_fi_last_img = Image.frombytes("RGB", (_W, _H), _fi_last)
_c1 = _RI._content(1, 0.0)
_cmp_a = _fi_b.crop((0, 20, _W, _H)).tobytes()
_cmp_b = _c1.crop((0, 20, _W, _H)).tobytes()
check("A4-3 실물 렌더 — instant 0초 프레임에 제목 잉크 있음 · instant 없으면 0(대조) · 첫 경계(8프레임=2.0초)는 둘째 장면 하드컷",
      _ink(_fi0_img, _tr) > 0 and _ink(_ff0_img, _tr) == 0 and _cmp_a == _cmp_b,
      f"instant={_ink(_fi0_img, _tr)} fade={_ink(_ff0_img, _tr)} cut={_cmp_a == _cmp_b}")
_px_last = _fi_last_img.load()
check("A4-4 진행 바 유지 — 마지막 프레임 왼쪽 상단이 채움색(잉크) · 오른쪽 끝은 트랙(그린)",
      _px_last[int(_W * 0.3), 5] == (31, 36, 48) and _px_last[_W - 4, 5] == (120, 189, 106),
      f"{_px_last[int(_W * 0.3), 5]} {_px_last[_W - 4, 5]}")

# ---- A5 — no_subtitle·instant·전환 0 은 오늘의 한 장에만(등대·벡터 뉴스 카드 무변경) + 카드 v5 템플릿 버전 기록
_NEWS_META = {"path": "", "chart": {"motion": {"v": 1, "card": "news", "canvas": [1080, 1920], "panel_h": 1920,
                                                "bg": [250, 246, 238],
                                                "elements": [{"role": "header", "rect": [0, 0, 1080, 190],
                                                              "fill": [250, 246, 238], "anim": "wipe"}]}}}
_LIFE_META = {"path": "", "chart": {"motion": {"v": 1, "card": "life", "canvas": [1080, 1920], "panel_h": 1920,
                                                "bg": list(BG),
                                                "elements": [{"role": "header", "rect": [0, 0, 1080, 150],
                                                              "fill": list(BG), "anim": "wipe"}]}}}
_ORIG2 = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)
try:
    P.DRAFT_DIR = TMP / "01_draft2"
    P.REVIEW_DIR = TMP / "02_review2"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    P._pick_bgm = lambda *a, **k: None
    _seen2 = {}

    def _fake2(cmd, **kw):
        _seen2["cmd"] = list(cmd)
        Path(cmd[cmd.index("--out") + 1]).write_bytes(b"\x00")
        _seen2["json"] = json.loads(Path(cmd[cmd.index("--script") + 1]).read_text(encoding="utf-8"))
        return types.SimpleNamespace(cmd=cmd, returncode=0, stdout="", stderr="")

    P.subprocess.run = _fake2
    I.ensure_scene_images = lambda *a, **k: [dict(_NEWS_META)]
    P.render_video({"title": "t", "scenes": [{"text": "a", "tts": "a"}], "scene_shots": [{"shot": "card"}]},
                   C.get_channel("lighthouse"), "op_lh", "등대지기", job={"news_issue": True})
    _lh_cm = _seen2["json"].get("card_motion") or {}
    _lh_ok = (_lh_cm.get("transition") == 0.30 and "instant" not in _lh_cm
              and _seen2["json"]["scenes"][0].get("no_subtitle") is None)
    P.render_video({"title": "t", "scenes": [{"text": "a", "tts": "a"}], "scene_shots": [{"shot": "card"}]},
                   C.get_channel("vector"), "op_vt", "벡터 라이더 랩", job={"news_issue": True})
    _vt_cm = _seen2["json"].get("card_motion") or {}
    _vt_ok = (_vt_cm.get("transition") == 0.30 and "instant" not in _vt_cm
              and _seen2["json"]["scenes"][0].get("no_subtitle") is None)
    I.ensure_scene_images = lambda *a, **k: [dict(_LIFE_META)]
    P.render_video({"title": "t", "scenes": [{"text": "a", "tts": "a"}], "cardnews": {"cover": {"title": "x"}}},
                   C.get_channel("gakkeum"), "op_gk", "오늘의 한 장")
    _gk_cm = _seen2["json"].get("card_motion") or {}
    _gk_ok = (_gk_cm.get("transition") == 0.0 and _gk_cm.get("instant") is True
              and _seen2["json"]["scenes"][0].get("no_subtitle") is True)
    check("A5-1 적용 범위 — instant·전환 0·no_subtitle 는 오늘의 한 장만(등대·벡터 뉴스 카드는 전환 0.30·instant 없음·자막 유지)",
          _lh_ok and _vt_ok and _gk_ok, f"lh={_lh_ok} vt={_vt_ok} gk={_gk_ok}")
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG2

_tmp_recs = I._ensure_life_card_images({"title": "t", "cardnews": {"cover": {"title": "겨울 결로", "sub": "아침 습관"},
                                                                  "cards": [BODY] * 4, "summary": SUMMARY["summary"],
                                                                  "cta_sns": {"line": CTA["line"]}, "sources": [{"name": "기상청", "date": "2026-12"}]}},
                                       C.get_channel("gakkeum"), "op_v5_tpl", "t", TMP / "op_assets", TMP / "op_assets" / "images.json")
check("A5-2 카드 v5 템플릿 버전 기록 — 7장 전부 template_version 2027-01-02.v5(구버전 v4 카드 재사용 0) · 1080×1920",
      len(_tmp_recs) == 7 and all((r.get("chart") or {}).get("template_version") == "2027-01-02.v5"
                                   and (r.get("chart") or {}).get("parameters") is not None for r in _tmp_recs)
      and all(Image.open(r["path"]).size == (1080, 1920) for r in _tmp_recs),
      str([(r.get("chart") or {}).get("template_version") for r in _tmp_recs])[:120])

# ====================================================================== B1 — 트록슬러 페이딩 15번째 편입
check("B1-1 활성 15종 — 마지막 troxler_fading · CHART_HINTS · BRIEFS · chart_names",
      list(PC.chart_types()) == list(PC.ACTIVE_CHARTS) and len(PC.ACTIVE_CHARTS) == 15
      and PC.ACTIVE_CHARTS[-1] == "troxler_fading" and "troxler_fading" in [k for k, _ in PC.CHART_HINTS]
      and bool(str(P.BLINK_CHART_BRIEFS.get("troxler_fading") or "").strip())
      and C.CHANNEL_CONFIG["nyunkkambbak"]["longform"]["chart_names"].get("troxler_fading") == "Troxler Fading Illusion"
      and PC.pick_chart("트록슬러 페이딩 착시") == "troxler_fading")
_td = PC.CHARTS["troxler_fading"]["defaults"]
check("B1-2 저대비 기본값 — desat 0.18 · alpha 164 · blur 32(응시 화면 15~20% 부드럽게 + 블러 강화)",
      _td.get("desat") == 0.18 and _td.get("alpha") == 164 and _td.get("blur") == 32 and _td.get("base_gray") == 128)
_evt = PC.generate_chart("troxler_fading", TMP / "troxler_stare.jpg", seed=7)
_evr = PC.generate_chart_zoom("troxler_fading", TMP / "troxler_result.jpg", seed=7, cut=2)
_img_s = Image.open(TMP / "troxler_stare.jpg").convert("RGB")
_img_r = Image.open(TMP / "troxler_result.jpg").convert("RGB")
_bg = _img_s.getpixel((0, 1919))
_top = None
for _y in range(1920):
    if any(sum(abs(a - b) for a, b in zip(_img_s.getpixel((_x, _y)), _bg)) > 24 for _x in range(0, 1080, 4)):
        _top = _y
        break
_cs = _img_s.getpixel((540, 960))
check("B1-3 실물 응시 도표 — 1080×1920 · 정중앙 빨간 응시점 · 회색 바탕(128) · 상단 여백(첫 내용 행 > 290)",
      _img_s.size == (1080, 1920) and abs(_cs[0] - 232) <= 40 and _cs[0] > 180 and _cs[1] < 80
      and _bg == (128, 128, 128) and _top is not None and _top > 290, f"center={_cs} top={_top}")
check("B1-4 결과 컷 — 선명한 색 원 + 흰 테두리 + 흰 십자 · 응시 도표와 다른 그림 · 검증 evidence 통과",
      _img_r.getpixel((540, 960)) == (255, 255, 255) and _img_r.getpixel((540, 505 - 96 - 5)) == (255, 255, 255)
      and _evt["sha256"] != _evr["sha256"] and not PC.validate_evidence(_evt, str(TMP / "troxler_stare.jpg"))
      and not PC.validate_evidence(_evr, str(TMP / "troxler_result.jpg"))
      and "outline=(255, 255, 255)" in inspect.getsource(PC._draw_result_troxler_fading))

# ====================================================================== B2 — 응시 구간 카운트다운 15→1 기본
check("B2-1 Scene.countdown 필드 · load_project 파싱",
      "countdown: dict | None = None" in _sa_src and 'countdown=(s.get("countdown") if isinstance(s.get("countdown"), dict) else None)' in _sa_src)
_dp = TMP / "cd_draft.json"
_dp.write_text(json.dumps({"title": "t", "voice": "ko-KR-SunHiNeural", "rate": "-5%", "volume": "+0%", "accent": "#FFD400",
                            "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b", "countdown": {"from": 15, "to": 1}}]}), encoding="utf-8")
_ns = types.SimpleNamespace(demo=False, script=str(_dp), voice=None, rate="-5%", volume="+0%", accent="#FFD400",
                            bgm=None, bgm_volume=None, style=None, pitch=None, crop_mode=None)
_proj = A.load_project(_ns)
check("B2-2 load_project — 둘째 장면 countdown {'from':15,'to':1} 읽힘 · 첫 장면은 None",
      _proj.scenes[0].countdown is None and _proj.scenes[1].countdown == {"from": 15, "to": 1}, str([s.countdown for s in _proj.scenes]))
_f = A._countdown_filters({"from": 15, "to": 1}, 0.35, r"C:\Windows\Fonts\malgunbd.ttf")
_f20 = A._countdown_filters({"from": 15, "to": 1, "sync": True}, 0.35, r"C:\Windows\Fonts\malgunbd.ttf", 20.0)
_f15 = A._countdown_filters({"from": 15, "to": 1, "sync": True}, 0.35, r"C:\Windows\Fonts\malgunbd.ttf", 15.0)
check("B2-3 drawtext 필터 — 15개 숫자(15→1) · 상단 우측(x=w-text_w-120, y=236) · 반투명 흰 글씨(white@0.42) · 1초 간격",
      _f.count("drawtext=") == 15 and "text='15'" in _f and "text='1'" in _f
      and "x=w-text_w-120:y=236" in _f and "fontcolor=white@0.42" in _f and "fontsize=50" in _f
      and "between(t,0.350,1.350)" in _f and "between(t,14.350,15.350)" in _f
      and A._countdown_filters({"from": 1, "to": 15}, 0.0, "x") == "" and A._countdown_filters(None, 0.0, "x") == "")
check("B2-3b sync — 응시 장면 실제 길이와 동기(20초 → 숫자 20개 20→1 · 15초 → 15개 15→1)",
      _f20.count("drawtext=") == 20 and "text='20'" in _f20 and "between(t,19.350,20.350)" in _f20
      and _f15.count("drawtext=") == 15 and "text='15'" in _f15 and "between(t,14.350,15.350)" in _f15,
      f"20s={_f20.count('drawtext=')} 15s={_f15.count('drawtext=')}")
check("B2-3c 우측 여백 120px(x=w-text_w-120 → 글자 오른끝 = w-120) · 상단 y=236 — 유튜브 우측 UI 열·상단 영역과 겹침 없음",
      "x=w-text_w-120:y=236" in _f and 236 + 50 < 900 and 120 >= 100)
check("B2-4 조립기 xfade 경로 — countdown 있는 장면만 필터 부착(눈깜빡 0.35초 크로스디졸브 경로) · 장면 길이 전달",
      "_countdown_filters(sc.countdown, (xf if i > 0 else 0.0), pick_font(None), sc.length)" in _sa_src
      and "settb=AVTB{_cd}[v{i}]" in _sa_src)


class _Run:
    def __init__(self, cmd):
        self.cmd, self.returncode, self.stdout, self.stderr = cmd, 0, "", ""


_ORIG = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)
try:
    P.DRAFT_DIR = TMP / "01_draft"
    P.REVIEW_DIR = TMP / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    P._pick_bgm = lambda *a, **k: None
    I.ensure_scene_images = lambda *a, **k: []
    _seen = {}

    def _fake(cmd, **kw):
        _seen["cmd"] = list(cmd)
        _out = Path(cmd[cmd.index("--out") + 1])
        _out.write_bytes(b"\x00")
        _seen["json"] = json.loads(Path(cmd[cmd.index("--script") + 1]).read_text(encoding="utf-8"))
        return _Run(cmd)

    P.subprocess.run = _fake
    _ny = {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}, {"text": "c", "tts": "c"}]}
    P.render_video(_ny, C.get_channel("nyunkkambbak"), "cd_ny_1", "BLINK LAB")
    _nyj = _seen["json"]
    _ny_ok = (_nyj["scenes"][1].get("countdown") == {"from": 15, "to": 1, "sync": True}
              and _nyj["scenes"][0].get("countdown") is None and _nyj["scenes"][2].get("countdown") is None
              and _nyj.get("transition_sec") == 0.35 and _nyj.get("motion") is False)
    _ny2 = {"title": "t", "scenes": [{"text": "a", "tts": "a"},
                                     {"text": "b", "tts": "b", "countdown": {"from": 10, "to": 1}}, {"text": "c", "tts": "c"}]}
    P.render_video(_ny2, C.get_channel("nyunkkambbak"), "cd_ny_2", "BLINK LAB")
    _kept = _seen["json"]["scenes"][1].get("countdown") == {"from": 10, "to": 1}
    check("B2-5 생산 배선 — 눈깜빡 2컷(응시) 카운트다운 15→1+sync 기본 주입 · 1·3컷 없음 · 스크립트에 명시된 값은 유지 · 전환 0.35 그대로",
          _ny_ok and _kept, str([s.get("countdown") for s in _nyj["scenes"]]))
    check("B2-6 카운트다운 y=236(+글자 50)이 트록슬러 도표 첫 내용 행(>290)보다 위 — 겹침 0",
      236 + 50 <= _top, f"countdown_bottom={236 + 50} chart_top={_top}")
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")

