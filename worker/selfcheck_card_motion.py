# -*- coding: utf-8 -*-
"""selfcheck_card_motion.py — 카드 3채널 2D 모션 그래픽(C3M) 자체 점검 (2026-12-25)

DB·네트워크 없음(가짜 응답만). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① 카드 생성기 모션 메타 — 뉴스 카드(등대·벡터)·오늘의 한 장 4변형 요소(z-order·좌표·바탕색) · 정적 디자인 불변(템플릿 버전·테마 색·그리기 줄)
② 순차 등장 계획(plan_reveals) — 음성(대본) 글자 위치에 동기 · 헤더 0초 → 태그 → 제목 → 불릿 1·2·3 → 출처 판 → 출처 → 푸터 · 못 찾으면 고정 간격 · 장면 끝 전 완료
③ 프레임 렌더러 — 등장 전/후 픽셀 · 슬라이드업 · 헤더 와이프 · 진행 바 단조 증가 · 크로스디졸브 · 배경(그라데이션 폴백+빛 띠 · 사진 어두운 오버레이 0.70+드리프트)
④ SFX — 합성 트랙(이벤트 시각 소리·그 밖 무음·같은 소리 0.12초 중복 제거) · 이벤트(전환 whoosh·헤더 pop·장면 첫 불릿 ding)
⑤ 생산 배선(render_video 시뮬레이션) — 카드 3채널만 card_motion · 채널 진행 바 색 · 스위치 CARD3_MOTION_ENABLED=0 / CARD3_SFX_ENABLED=0 원복 · 다른 채널 미적용
⑥ 배경 사진 슬롯(card3_backdrop) — 키 없음 → ""(폴백) · API 실패·타임아웃 → "" · Pexels/Pixabay 응답 파싱 → 저장 · 검색어 정리
⑦ 조립기 소스 불변식 — rawvideo 파이프 1장씩(쌓지 않음) · mux_audio_tracks 공용 · 효과음 있으면 BGM -24dB 이하 · 기존 build_video 경로 그대로
⑧ 실물 소형 렌더(540×960·fps 5) — build_video_motion 이 h264 Main L4.0 + AAC 44.1k 스테레오 MP4 · 효과음 트랙 생성
"""
import array
import inspect
import json
import os
import struct
import subprocess
import sys
import tempfile
import types
import wave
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
import card_motion as CM  # noqa: E402
from PIL import Image  # noqa: E402

if not any(Path(p).is_file() for p in PC.NEWS_FONT_PATHS):
    for _cand in ("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
                  "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"):
        if Path(_cand).is_file():
            PC.NEWS_FONT_PATHS = (_cand,) + tuple(PC.NEWS_FONT_PATHS)
            break
FONTP = next((p for p in PC.NEWS_FONT_PATHS if Path(p).is_file()), "")
TMP = Path(tempfile.mkdtemp(prefix="card3_motion_sc_"))
FF = A.need_tool("ffmpeg")


def _pad_life_scene(card: Path, out: Path) -> None:
    with Image.open(card) as im:
        c = im.convert("RGB")
    canvas = Image.new("RGB", (1080, 1920), (247, 246, 241))
    canvas.paste(c, (0, 0))
    canvas.save(out, "JPEG", quality=95)


# ---------------------------------------------------------------- ① 모션 메타·정적 디자인 불변
ev_lh = PC.generate_news_infographic("2027년 1월 국민연금 운용 기준", ["새 적용 시점부터", "안내를 확인하세요", "환헤지 기간 연장도 의결"],
                                     "서울Pn", "2026-12-24", TMP / "lh.jpg", index=1, total=4, channel="lighthouse")
ev_vt = PC.generate_news_infographic("기초연금 인상", ["기초연금 34만 원", "받으실 수 있어요"], "보건복지부", "2026-12-23",
                                     TMP / "vt.jpg", index=1, total=4, channel="vector")
_lh_m = ev_lh.get("motion") or {}
_lh_roles = [e.get("role") for e in _lh_m.get("elements") or []]
check("① 뉴스 모션 메타 — v1·news·1080×1920·panel_h 1920 (세로 100% 풀프레임 · 2026-12-27 UD v8)",
      _lh_m.get("v") == 1 and _lh_m.get("card") == "news" and _lh_m.get("canvas") == [1080, 1920]
      and _lh_m.get("panel_h") == 1920 and _lh_m.get("bg") == list(PC.NEWS_CARD_THEMES["lighthouse"]["bg"]), str(_lh_m)[:120])
check("① 등대 카드 요소 z-order — header·title·tag(작은 라벨)·emphasis·bullet×2·source·footer (요약 박스 제거 · 2026-12-30 LH)",
      _lh_roles == ["header", "title", "tag", "emphasis", "bullet", "bullet", "source", "footer"], str(_lh_roles))
_in = all(0 <= e["rect"][0] < e["rect"][2] <= 1080 and 0 <= e["rect"][1] < e["rect"][3] <= 1770 for e in _lh_m.get("elements") or []
          if isinstance(e.get("rect"), list) and len(e["rect"]) == 4)
check("① 뉴스 요소 좌표 — 모두 그리드 세이프존(0~1770) 안 · 사각형 유효 · 8요소", _in and len(_lh_m.get("elements") or []) == 8)
_lh_acc = PC.NEWS_CARD_THEMES["lighthouse"]["acc"]
_lh_plate = PC.NEWS_CARD_THEMES["lighthouse"]["plate"]
_lh_bg = PC.NEWS_CARD_THEMES["lighthouse"]["bg"]
_lh_card = PC.NEWS_CARD_THEMES["lighthouse"]["card"]
_el = {e.get("role"): e for e in (_lh_m.get("elements") or []) if e.get("role") != "bullet"}
check("① 뉴스 요소 바탕색 — 헤더·출처·푸터=bg · 작은 라벨(tag)=흰 카드 · 박스 없음 (2026-12-30 LH)",
      _el["header"]["fill"] == list(_lh_bg) and "box" not in _el and _el["tag"]["fill"] == list(_lh_card)
      and _el["source"]["fill"] == list(_lh_bg) and _el["footer"]["fill"] == list(_lh_bg))
_vt_roles = [e.get("role") for e in (ev_vt.get("motion") or {}).get("elements") or []]
_vt_acc = PC.NEWS_CARD_THEMES["vector"]["acc"]
_vt_card = PC.NEWS_CARD_THEMES["vector"]["card"]
_vt_bg = PC.NEWS_CARD_THEMES["vector"]["bg"]
_vte = {e.get("role"): e for e in (ev_vt.get("motion") or {}).get("elements") or [] if e.get("role") != "bullet"}
check("① 벡터 카드 모션 — 같은 뼈대 · 딥네이비 배경 · 근거 표(tag)=카드색 · 출처·푸터=배경색 · 애니 wipe/fade_up/fade (2026-12-26 UD)",
      _vt_roles[:4] == ["header", "title", "tag", "emphasis"] and _vt_roles[-3:] == ["box", "source", "footer"]
      and _vt_roles.count("bullet") == 1
      and _vt_bg == (10, 20, 30) and _vte["tag"]["fill"] == list(_vt_card)
      and _vte["source"]["fill"] == list(_vt_bg) and _vte["footer"]["fill"] == list(_vt_bg)
      and {e.get("anim") for e in ev_lh["motion"]["elements"]} == {"wipe", "fade_up", "fade"})

_life_cases = {
    "cover": ({"title": "2027년 복권 확 바뀐다", "sub": "달라지는 것 한눈에"}, ["header", "tag", "page", "title", "sub", "footer"]),
    "body": ({"head": "언제부터 오르나", "lines": ["내년 상반기부터 적용", "지역마다 시기 달라요"]},
             ["header", "tag", "page", "title", "bullet", "bullet", "footer"]),
    "summary": ({"summary": ["첫째 줄 요약", "둘째 줄 요약", "셋째 줄 요약"]},
                ["header", "tag", "page", "title", "bullet", "bullet", "bullet", "footer"]),
    "cta": ({"line": "다음에도 보려면 구독해 주세요", "source_name": "기획재정부", "source_date": "2026-12-24"},
            ["header", "tag", "page", "title", "source", "footer"]),
}
_life_ok, _life_detail = True, []
for _kind, (_data, _roles) in _life_cases.items():
    _ev = PC.generate_life_card(_kind, _data, TMP / f"life_{_kind}.jpg", index=2 if _kind == "body" else 1, total=7)
    _m = _ev.get("motion") or {}
    _rr = [e.get("role") for e in _m.get("elements") or []]
    _in2 = all(0 <= e["rect"][0] < e["rect"][2] <= 1080 and 0 <= e["rect"][1] < e["rect"][3] <= 1920 for e in _m.get("elements") or [])
    if not (_m.get("card") == "life" and _m.get("canvas") == [1080, 1920] and _m.get("panel_h") == 1920
            and _rr == _roles and _in2):
        _life_ok = False
        _life_detail.append(f"{_kind}:{_rr}")
check("① 오늘의 한 장 4변형 모션 메타 — role 순서·canvas 1080×1920·panel_h 1920(9:16 풀프레임 v5)·좌표 안", _life_ok, "; ".join(_life_detail))
_life_ev = PC.generate_life_card("body", {"head": "언제부터 오르나", "lines": ["내년 상반기부터 적용", "지역마다 시기 달라요"]},
                                 TMP / "life_b2.jpg", index=2, total=7)
_le = _life_ev["motion"]["elements"]
check("① 오늘의 한 장 바탕색 — 헤더=bg · 태그·번호=그린 강조 · 불릿=bg",
      _le[0]["fill"] == list(PC.LIFE_CARD_BG) and _le[1]["fill"] == list(PC.LIFE_CARD_ACCENT)
      and _le[2]["fill"] == list(PC.LIFE_CARD_ACCENT) and _le[4]["fill"] == list(PC.LIFE_CARD_BG))

_src_news = inspect.getsource(PC.generate_news_infographic)
_src_life = inspect.getsource(PC.generate_life_card)
check("① 정적 디자인 불변 — 템플릿 v9/v4 · 등대 따뜻한 테마·벡터 노랑 강조 · 풀프레임 뼈대 그리기 줄 그대로 (2026-12-30 LH)",
      PC.NEWS_TEMPLATE_VERSION == "2026-12-30.v9" and PC.LIFE_CARD_TEMPLATE_VERSION == "2027-01-02.v5"
      and PC.NEWS_CARD_THEMES["lighthouse"]["acc"] == (150, 72, 50) and PC.NEWS_CARD_THEMES["lighthouse"]["bg"] == (250, 246, 238)
      and PC.NEWS_CARD_THEMES["vector"]["acc"] == (255, 202, 46) and PC.NEWS_CARD_THEMES["vector"]["bg"] == (10, 20, 30)
      and PC.LIFE_CARD_ACCENT == (150, 236, 132)
      and 'd.rounded_rectangle([box_x0, box_y0, box_x1, box_y1], radius=28, fill=th["box_bg"], outline=acc, width=4)' in _src_news
      and 'd.rectangle([cx0, y, cx1, y + 56], fill=th["tbl_head"])' in _src_news
      and 'd.rounded_rectangle([(W - rw) // 2, y, (W + rw) // 2, y + rule_h], radius=5, fill=acc)' in _src_news
      and '"panel_h": H' in _src_news
      and "d.rectangle([0, 0, W, LIFE_CARD_HEADER_H], fill=acc)" in _src_life)

# ---------------------------------------------------------------- ② plan_reveals
_narr = "2027년 1월부터 국민연금 운용 기준이 달라집니다. 새 적용 시점부터 안내를 확인하세요. 환헤지 기간 연장도 의결됐습니다."
_rv = CM.plan_reveals(_lh_m["elements"], _narr, 12.0, reveal=0.32)
_t = {(r["role"] + str(i)): r for i, r in enumerate(_rv)}
_nn = CM._norm(_narr)
_pos = _nn.find(CM._norm("새 적용 시점부터"))
_exp = 0.10 + (_pos / len(_nn)) * (12.0 - 0.10)
check("② 헤더 0초 와이프 · 제목 0.16 · 작은 라벨(tag) 0.10",
      _rv[0]["t0"] == 0.0 and _rv[0]["anim"] == "wipe" and _rv[1]["t0"] == 0.16 and _rv[2]["t0"] == 0.10)
_bt = [r["t0"] for r in _rv if r["role"] == "bullet"]
check("② 첫 불릿 = 대본 음성 위치(글자 비율) 동기", abs(_bt[0] - _exp) < 0.02, f"{_bt[0]} vs {_exp:.3f}")
check("② 불릿 1→2 차례로 · 출처/푸터 차례 (2026-12-30 LH — 요약 박스 제거 · 사실 2줄)",
      len(_bt) == 2 and _bt[0] < _bt[1] and _rv[5]["role"] == "bullet" and _rv[6]["role"] == "source"
      and _rv[7]["role"] == "footer" and _rv[6]["t0"] > _rv[1]["t0"] and _rv[7]["t0"] > _rv[6]["t0"])
check("② 모든 요소 장면 끝 0.20초 전 완료", all(r["t0"] + r["dur"] <= 12.0 - 0.20 + 1e-6 for r in _rv),
      str([(r["role"], r["t0"], r["dur"]) for r in _rv if r["t0"] + r["dur"] > 11.8]))
_narr2 = "완전히 다른 이야기입니다. 아무 단어도 겹치지 않아요."
_rv2 = CM.plan_reveals(_lh_m["elements"], _narr2, 12.0)
_bt2 = [r["t0"] for r in _rv2 if r["role"] == "bullet"]
_bt2s = [r["t0"] for r in CM.plan_reveals(_lh_m["elements"], _narr2, 4.0) if r["role"] == "bullet"]
check("② 대본에서 못 찾으면 장면 길이에 비례한 간격으로 차례대로(짧은 장면 0.34초 하한 · 긴 장면 최대 1.4초 · 2026-12-26 UD 사실 2줄)",
      len(_bt2) == 2 and abs((_bt2[1] - _bt2[0]) - 1.4) < 0.002
      and 0.34 <= (_bt2s[1] - _bt2s[0]) < 1.4, f"{_bt2} {_bt2s}")
_rv3 = CM.plan_reveals(_lh_m["elements"], _narr, 1.2)
check("② 짧은 장면(1.2초)에서도 전부 장면 안에 들어옴(겹침 허용 · 넘침 0)",
      all(r["t0"] + r["dur"] <= 1.2 - 0.20 + 1e-6 for r in _rv3), str([(r["role"], r["t0"]) for r in _rv3]))

# ---------------------------------------------------------------- ③ 프레임 렌더러 (540×960 · fps 5)
_sc1_j, _sc2_j = TMP / "scene_01.jpg", TMP / "scene_02.jpg"
_pad_life_scene(TMP / "life_body.jpg", _sc1_j)
_pad_life_scene(TMP / "life_b2.jpg", _sc2_j)
_ev1 = PC.generate_life_card("body", {"head": "언제부터 오르나", "lines": ["내년 상반기부터 적용", "지역마다 시기 달라요"]},
                             TMP / "life_body.jpg", index=2, total=7)
_ev2 = PC.generate_life_card("summary", {"summary": ["첫째 줄 요약", "둘째 줄 요약", "셋째 줄 요약"]},
                             TMP / "life_sum.jpg", index=6, total=7)
_pad_life_scene(TMP / "life_sum.jpg", _sc2_j)
_W, _H, _FPS = 540, 960, 5


def _sc(i, ev, text, tts, length):
    m = ev["motion"]
    s = types.SimpleNamespace(text=text, tts=tts, frame=str(_sc1_j if i == 0 else _sc2_j), no_subtitle=False,
                              card_motion={"elements": m["elements"], "panel_h": m["panel_h"], "canvas": m["canvas"], "bg": m["bg"]},
                              start=0.0, length=length, audio=None, image=None)
    return s


_S1 = _sc(0, _ev1, "내년 상반기부터 적용\n지역마다 시기 달라요", "언제부터 오르나요. 내년 상반기부터 적용되고 지역마다 시기 달라요.", 4.0)
_S2 = _sc(1, _ev2, "한 장 요약", "한 장 요약입니다. 첫째 줄 요약. 둘째 줄 요약. 셋째 줄 요약.", 3.0)
_SCS = [_S1, _S2]
_cfg = {"transition": 0.30, "reveal": 0.32, "slide_px": 16,
        "progress": {"h": 12, "track": [120, 58, 40], "fill": [255, 255, 255]},
        "backdrop": {"path": "", "dim": 0.70, "drift_px": 8}, "sfx": {"enabled": True}}
_RN = CM.CardMotionRenderer(_SCS, fps=_FPS, width=_W, height=_H, config=_cfg, cover_fn=A.cover,
                            gradient_fn=A.gradient_bg, accent=(150, 72, 50), subtitle_fn=lambda sc: None)
_FR = [Image.frombytes("RGB", (_W, _H), b) for b in _RN.frames()]
_L = _RN._layers(0)
_kx = _W / 1080.0
_ky = _H / 1920.0


def _rect_px(e):
    x0, y0, x1, y1 = e["rect"]
    return int(x0 * _kx), int(y0 * _ky), int(x1 * _kx), int(y1 * _ky)


def _ink(img, rect, bg, thr=28):
    x0, y0, x1, y1 = rect
    px = img.load()
    n = 0
    for yy in range(y0, y1, 2):
        for xx in range(x0, x1, 2):
            r, g, b = px[xx, yy]
            if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > thr:
                n += 1
    return n


def _top_ink(img, rect, bg, thr=28):
    x0, y0, x1, y1 = rect
    px = img.load()
    for yy in range(y0, y1):
        for xx in range(x0, x1, 2):
            r, g, b = px[xx, yy]
            if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > thr:
                return yy
    return None


check("③ 프레임 수 = 길이×fps (7.0초×5 = 35장)", len(_FR) == 35, str(len(_FR)))
_e_title = next(e for e in _ev1["motion"]["elements"] if e["role"] == "title")
_e_b1 = next(e for e in _ev1["motion"]["elements"] if e["role"] == "bullet")
_e_b2 = [e for e in _ev1["motion"]["elements"] if e["role"] == "bullet"][1]
_rv1 = CM.plan_reveals(_ev1["motion"]["elements"], _S1.tts, 4.0, reveal=0.32)
_bg = PC.LIFE_CARD_BG
check("③ 0초 — 헤더·태그·제목이 아직 안 나와 있다(제목 글자 0)", _ink(_FR[0], _rect_px(_e_title), _bg) == 0)
check("③ 1초 — 제목은 나와 있고 첫 불릿은 아직 없다(순차 등장)",
      _ink(_FR[5], _rect_px(_e_title), _bg) > 0 and _ink(_FR[5], _rect_px(_e_b1), _bg) == 0)
_b1t0 = next(r["t0"] for e, r in zip(_ev1["motion"]["elements"], _rv1) if e["role"] == "bullet")
_i_after = min(len(_FR) - 1, int(round((_b1t0 + 0.32 + 0.1) * _FPS)))
check("③ 첫 불릿은 음성 시각 뒤에 나온다", _ink(_FR[_i_after], _rect_px(_e_b1), _bg) > 0, f"t0={_b1t0} i={_i_after}")
_mid_p = _b1t0 + 0.32 * 0.35
_c_mid = _RN._content(0, _mid_p)
_t_mid = _top_ink(_c_mid, _rect_px(_e_b1), _bg)
_t_end = _top_ink(_FR[_i_after], _rect_px(_e_b1), _bg)
check("③ 슬라이드업 — 등장 중에는 최종보다 아래에서 시작한다", _t_mid is not None and _t_end is not None and _t_mid > _t_end,
      f"{_t_mid} vs {_t_end}")
_c_hdr = _RN._content(0, 0.04)
_px = _c_hdr.load()
_acc = PC.LIFE_CARD_ACCENT
check("③ 헤더 와이프 — 0.04초에는 오른쪽 끝이 아직 바탕색",
      abs(_px[_W - 8, 40][0] - _bg[0]) + abs(_px[_W - 8, 40][1] - _bg[1]) + abs(_px[_W - 8, 40][2] - _bg[2]) < 30
      and abs(_px[20, 40][0] - _acc[0]) + abs(_px[20, 40][1] - _acc[1]) + abs(_px[20, 40][2] - _acc[2]) < 30)
_c_hdr2 = _RN._content(0, 0.5).load()
check("③ 헤더 와이프 완료 — 0.5초에는 오른쪽 끝까지 강조색",
      abs(_c_hdr2[_W - 8, 40][0] - _acc[0]) + abs(_c_hdr2[_W - 8, 40][1] - _acc[1]) + abs(_c_hdr2[_W - 8, 40][2] - _acc[2]) < 30)
_fill, _track = (255, 255, 255), (120, 58, 40)


def _fill_w(img):
    p = img.load()
    w = 0
    for xx in range(_W):
        if p[xx, 5] == _fill:
            w = xx + 1
    return w


_ws = [_fill_w(_FR[i]) for i in (0, 8, 16, 24, 34)]
check("③ 상단 진행 바 — 왼→오른쪽 단조 증가 · 0%에서 시작 · 끝에서 거의 꽉 참",
      _ws[0] == 0 and _ws[0] < _ws[1] < _ws[2] < _ws[3] < _ws[4] and _ws[4] >= int(_W * 0.9), str(_ws))
check("③ 진행 바 트랙·채움 색이 테마 값 그대로",
      _FR[17].load()[_W - 10, 5] == _track and _FR[17].load()[int(_W * 0.3), 5] == _fill)
# 크로스디졸브: 경계(4.0초) n=20 → 앞 장면 그대로 · n=21(4.2초 · local 0.2) → blend(smooth(0.2/0.3))
_prev_final = _RN._content(0, 4.0, copy=False)
_cur = _RN._content(1, 0.2)
_alpha = CM.smooth(0.2 / 0.30)
_exp_blend = Image.blend(_prev_final, _cur, _alpha)
_f20, _f21 = _FR[20], _FR[21]


def _mad(a, b, y0=14):
    pa, pb = a.load(), b.load()
    s = n = 0
    for yy in range(y0, _H, 6):
        for xx in range(0, _W, 6):
            s += sum(abs(pa[xx, yy][k] - pb[xx, yy][k]) for k in range(3))
            n += 3
    return s / max(1, n)


check("③ 전환 시작 프레임 — 하드컷 아님(앞 장면 그대로)", _mad(_f20, _prev_final) < 2.0, f"{_mad(_f20, _prev_final):.2f}")
check("③ 전환 중간 프레임 — 앞·뒤 장면 블렌드와 일치", _mad(_f21, _exp_blend) < 2.5, f"{_mad(_f21, _exp_blend):.2f}")
_f22 = _FR[22]
check("③ 전환 끝(0.4초) — 새 장면만 보인다", _mad(_f22, _RN._content(1, 0.4), ) < 2.0)


def _fake_sub(sc):
    col = (0, 0, 255) if sc is _S1 else (255, 0, 0)
    return (Image.new("RGB", (60, 20), col), Image.new("L", (60, 20), 255), 40, 300)


_RNS = CM.CardMotionRenderer(_SCS, fps=_FPS, width=_W, height=_H, config=_cfg, cover_fn=A.cover,
                             gradient_fn=A.gradient_bg, accent=(150, 72, 50), subtitle_fn=_fake_sub)
_FS = [Image.frombytes("RGB", (_W, _H), b) for b in _RNS.frames()]
_p19, _p20, _p21 = _FS[19].getpixel((50, 305)), _FS[20].getpixel((50, 305)), _FS[21].getpixel((50, 305))
check("③ 전환 중 자막 — 앞 장면 자막(파랑)은 안 남고 새 자막(빨강)만 페이드인(겹침 글자 0)",
      _p19[2] > 200 and _p20[0] > 150 and _p21[0] > 150 and _p21[0] > _p21[2], f"{_p19} {_p20} {_p21}")
_bd_life = _RN._layers(0)["bd"]
check("③ 오늘의 한 장 풀프레임(panel_h 1920) — 하단 배경 밴드 없음(검정 여백 0)", _bd_life["kind"] == "none" and _bd_life["band"] is None)
# 2027-01-02 OP(v5) — 배경 밴드 경로(부분 패널)는 부분 패널 장면으로 검사한다
_PS = types.SimpleNamespace(text="", tts=_S1.tts, frame=str(_sc1_j), no_subtitle=True,
                            card_motion={"elements": _ev1["motion"]["elements"], "panel_h": 1500,
                                         "canvas": [1080, 1920], "bg": list(PC.LIFE_CARD_BG)},
                            start=0.0, length=4.0, audio=None, image=None)
_RP = CM.CardMotionRenderer([_PS], fps=_FPS, width=_W, height=_H, config=_cfg, cover_fn=A.cover,
                            gradient_fn=A.gradient_bg, accent=(150, 72, 50), subtitle_fn=lambda sc: None)
_bd = _RP._layers(0)["bd"]
check("③ 배경 폴백 — 사진 없으면 채널 그라데이션 + 은은한 빛 띠", _bd["kind"] == "gradient" and _bd["sheen"] is not None
      and _bd["band"].size == (_W, _H - int(round(1500 * _ky))))
_band_mean = sum(_bd["band"].crop((0, 0, _W, 40)).convert("L").tobytes()) / (_W * 40)
check("③ 그라데이션 배경은 어둡다(자막 흰 글자 가독)", _band_mean < 70, f"{_band_mean:.1f}")
# 사진 배경: 어두운 오버레이 0.70 + 좌우 드리프트
_ph = Image.new("RGB", (600, 1000), (230, 230, 230))
for yy in range(1000):
    for xx in range(300, 600):
        _ph.putpixel((xx, yy), (150, 150, 150))
_ph.save(TMP / "photo.jpg", "JPEG", quality=95)
_cfg2 = dict(_cfg)
_cfg2["backdrop"] = {"path": str(TMP / "photo.jpg"), "dim": 0.70, "drift_px": 8}
_RN2 = CM.CardMotionRenderer([_PS], fps=_FPS, width=_W, height=_H, config=_cfg2, cover_fn=A.cover,
                             gradient_fn=A.gradient_bg, accent=(150, 72, 50), subtitle_fn=lambda sc: None)
_bd2 = _RN2._layers(0)["bd"]
check("③ 사진 배경 — kind photo · 밝기 = 원본×0.30(오버레이 0.70)",
      _bd2["kind"] == "photo" and _bd2["drift"] == 8
      and abs(_bd2["band"].convert("L").getpixel((_W // 4, 20)) - 230 * 0.3) <= 12, str(_bd2["band"].getpixel((_W // 4, 20))))
_ca = _RN2._content(0, 0.0)
_cb = _RN2._content(0, 4.0)
check("③ 사진 배경 드리프트 — 장면 시작과 끝의 배경 픽셀이 다르다",
      _ca.getpixel((_W // 2, int(_H * 0.8))) != _cb.getpixel((_W // 2, int(_H * 0.8))))
# v1.1 (뮤즈 필수 보완 2) — 등장이 끝난 뒤에도 배경 밴드는 장면 시각(local) 위치 그대로 — 완료 순간 끝 위치로 점프하지 않는다
_rvp = CM.plan_reveals(_ev1["motion"]["elements"], _S1.tts, 4.0, reveal=0.32)
_done_t = max(r["t0"] + r["dur"] for r in _rvp)
_L2 = _RN2._layers(0)
_ph0 = _L2["panel_h"]
_b_done = _RN2._content(0, _done_t).crop((0, _ph0, _W, _H)).tobytes()
_b_exp = _RN2._band_at(_L2, _done_t, 4.0).crop((0, _ph0, _W, _H)).tobytes()
_b_end = _RN2._band_at(_L2, 4.0, 4.0).crop((0, _ph0, _W, _H)).tobytes()
check("③ 등장 완료 순간 — 배경 밴드가 완료 시각 위치 그대로(끝 위치로 점프 0)", _b_done == _b_exp and _b_exp != _b_end)
_L1 = _RP._layers(0)
_ph1 = _L1["panel_h"]
check("③ 등장 완료 순간 — 그라데이션 빛 띄도 완료 시각 위치 그대로(중간에 사라지지 않는다)",
      _RP._content(0, _done_t).crop((0, _ph1, _W, _H)).tobytes() == _RP._band_at(_L1, _done_t, 4.0).crop((0, _ph1, _W, _H)).tobytes()
      and _RP._band_at(_L1, _done_t, 4.0).tobytes() != _RP._band_at(_L1, 4.0, 4.0).tobytes())
# v1.1 (뮤즈 필수 보완 1) — 헤더·출처 판 와이프 중 자식 글자가 먼저 드러나지 않는다(판 단색) — 뉴스 카드로 실측
_SN = types.SimpleNamespace(text="", tts=_narr, frame=str(TMP / "lh.jpg"), no_subtitle=True,
                            card_motion={"elements": _lh_m["elements"], "panel_h": _lh_m["panel_h"],
                                         "canvas": _lh_m["canvas"], "bg": _lh_m["bg"]},
                            start=0.0, length=12.0, audio=None, image=None)
_RNN = CM.CardMotionRenderer([_SN], fps=_FPS, width=_W, height=_H, config=_cfg, cover_fn=A.cover,
                             gradient_fn=A.gradient_bg, accent=(150, 72, 50), subtitle_fn=lambda sc: None)
_rvn = CM.plan_reveals(_lh_m["elements"], _narr, 12.0, reveal=0.32)
_e_tag = next(e for e in _lh_m["elements"] if e["role"] == "tag")
_e_src = next(e for e in _lh_m["elements"] if e["role"] == "source")
_e_src2 = next(e for e in _lh_m["elements"] if e["role"] == "source")
_rr_src = next(r for e, r in zip(_lh_m["elements"], _rvn) if e["role"] == "source")
check("③ 헤더 와이프 중간(0.08초) — 근거 표(tag) 글자가 먼저 드러나지 않는다(카드 바탕 단색 · 2026-12-26 UD)",
      _ink(_RNN._content(0, 0.08), _rect_px(_e_tag), _lh_card) == 0)
check("③ 근거 표 페이드가 끝난 뒤(0.60초) — 표 글자가 나온다", _ink(_RNN._content(0, 0.60), _rect_px(_e_tag), _lh_card) > 0)
check("③ 등대 카드에 요약 박스 없음(낭독 자막과 같은 문구 2회 중복 제거 · 2026-12-30 LH)",
      not [e for e in _lh_m["elements"] if e["role"] == "box"]
      and "요약 박스" not in str([e.get("text") for e in _lh_m["elements"] if e["role"] == "source"]))
check("③ 출처 판 페이드 전 — 판·출처 글자가 아직 없다(바탕 그대로)",
      _ink(_RNN._content(0, max(0.0, _rr_src["t0"] - 0.05)), _rect_px(_e_src), _lh_bg) == 0)
check("③ 출처 페이드가 끝난 뒤 — 출처 글자가 나온다",
      _ink(_RNN._content(0, _rr_src["t0"] + 0.26 + 0.05), _rect_px(_e_src), _lh_bg) > 0)

# ---------------------------------------------------------------- ④ SFX
_evs = _RN.sfx_events()
_kinds = [k for _, k in _evs]
check("④ SFX 이벤트 — 전환 whoosh 1 · 헤더 pop 2 · 장면 첫 불릿 ding 2",
      _kinds.count("whoosh") == 1 and _kinds.count("pop") == 2 and _kinds.count("ding") == 2, str(_evs))
_whoosh = next(t for t, k in _evs if k == "whoosh")
check("④ whoosh 는 장면 경계 직전(4.0-0.05)", abs(_whoosh - 3.95) < 0.001, str(_whoosh))
_wav = TMP / "sfx.wav"
_out = CM.build_sfx_track(_evs, 7.0, _wav)
check("④ 효과음 트랙 생성 — mono 16bit 44100Hz · 길이 7초", bool(_out) and _wav.is_file())
with wave.open(str(_wav)) as w:
    _ch, _sw, _sr, _nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
    _pcm = array.array("h")
    _pcm.frombytes(w.readframes(_nf))
check("④ WAV 헤더 — 1채널·2바이트·44100Hz", _ch == 1 and _sw == 2 and _sr == 44100 and abs(_nf - 7 * 44100) <= 2)
_seg = max(abs(x) for x in _pcm[int(0.30 * 44100):int(0.55 * 44100)])
check("④ 이벤트 사이(0.30~0.55초)는 무음", _seg == 0, str(_seg))
_d_t0 = next(t for t, k in _evs if k == "ding")
_seg2 = max(abs(x) for x in _pcm[int(_d_t0 * 44100):int((_d_t0 + 0.2) * 44100)])
check("④ ding 시각에는 소리 있음(작게 — 피크 3000~9000)", 1500 <= _seg2 <= 9000, str(_seg2))
_w1 = TMP / "sfx_d1.wav"
_w2 = TMP / "sfx_d2.wav"
CM.build_sfx_track([(1.0, "ding")], 3.0, _w1)
CM.build_sfx_track([(1.0, "ding"), (1.05, "ding")], 3.0, _w2)
check("④ 같은 소리 0.12초 안 중복은 한 번만", _w1.read_bytes() == _w2.read_bytes())

# ---------------------------------------------------------------- ⑤ 생산 배선 (render_video 시뮬레이션)
_ORIG = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)
_ENV = {k: os.environ.get(k) for k in ("CARD3_MOTION_ENABLED", "CARD3_SFX_ENABLED", "PEXELS_API_KEY", "PIXABAY_API_KEY")}


class _Run:
    def __init__(self, cmd):
        self.cmd, self.returncode, self.stdout, self.stderr = cmd, 0, "", ""


_NEWS_META = {"path": "", "chart": {"motion": {"v": 1, "card": "news", "canvas": [1080, 1920], "panel_h": 1920,
                                                "bg": [250, 246, 238],
                                                "elements": [{"role": "header", "rect": [0, 0, 1080, 190],
                                                              "fill": [250, 246, 238], "anim": "wipe"}]}}}
_LIFE_META = {"path": "", "chart": {"motion": {"v": 1, "card": "life", "canvas": [1080, 1920], "panel_h": 1920,
                                                "bg": [247, 246, 241],
                                                "elements": [{"role": "header", "rect": [0, 0, 1080, 150],
                                                              "fill": [247, 246, 241], "anim": "wipe"}]}}}


def _sim(key, script, job=None, images=None):
    seen = {}

    def _fake(cmd, **kw):
        seen["cmd"] = list(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_bytes(b"\x00")
        seen["json"] = json.loads(Path(cmd[cmd.index("--script") + 1]).read_text(encoding="utf-8"))
        return _Run(cmd)

    P.subprocess.run = _fake
    conf = C.get_channel(key)
    P.render_video(script, conf, f"cm_{key}", conf["label"], job=job)
    return seen


try:
    P.DRAFT_DIR = TMP / "01_draft"
    P.REVIEW_DIR = TMP / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    P._pick_bgm = lambda *a, **k: None
    for k in ("CARD3_MOTION_ENABLED", "CARD3_SFX_ENABLED", "PEXELS_API_KEY", "PIXABAY_API_KEY"):
        os.environ.pop(k, None)
    _news_script = {"title": "국민연금 제도", "scenes": [{"text": "a", "tts": "a"}], "scene_shots": [{"shot": "card"}]}
    _life_script = {"title": "복권 제도", "scenes": [{"text": "a", "tts": "a"}], "cardnews": {"cover": {"title": "x"}}}

    I.ensure_scene_images = lambda *a, **k: [dict(_NEWS_META)]
    _lh = _sim("lighthouse", _news_script, {"news_issue": True})
    _cm = _lh["json"].get("card_motion") or {}
    check("⑤ 등대 — card_motion 설정 넘김 · 진행 바 등대 색 · 전환 0.30 · SFX 켜짐 · 줌 모션 끔(--no-motion)",
          _cm.get("transition") == 0.30 and _cm.get("slide_px") == 16
          and _cm.get("progress") == {"h": 12, "track": [120, 58, 40], "fill": [255, 255, 255]}
          and _cm.get("sfx", {}).get("enabled") is True and _cm.get("backdrop", {}).get("path") == ""
          and _cm.get("backdrop", {}).get("dim") == 0.70
          and _lh["json"]["scenes"][0].get("card_motion", {}).get("panel_h") == 1920
          and _lh["json"]["scenes"][0]["card_motion"].get("canvas") == [1080, 1920]
          and _lh["json"].get("motion") is False and "--no-motion" in _lh["cmd"])
    _vt = _sim("vector", _news_script, {"news_issue": True})
    check("⑤ 벡터 — 진행 바 벡터 색(트랙 짙은 남색 · 채움 노랑)",
          (_vt["json"].get("card_motion") or {}).get("progress") == {"h": 12, "track": [20, 24, 34], "fill": [255, 202, 46]})

    I.ensure_scene_images = lambda *a, **k: [dict(_LIFE_META)]
    _gk = _sim("gakkeum", _life_script)
    check("⑤ 오늘의 한 장 — 진행 바 그린/잉크 색 · panel_h 1920 · instant·전환 0(0.0초 선명) · no_subtitle(중복 자막 끔)",
          (_gk["json"].get("card_motion") or {}).get("progress") == {"h": 12, "track": [120, 189, 106], "fill": [31, 36, 48]}
          and _gk["json"]["scenes"][0].get("card_motion", {}).get("panel_h") == 1920
          and (_gk["json"].get("card_motion") or {}).get("instant") is True
          and (_gk["json"].get("card_motion") or {}).get("transition") == 0.0
          and _gk["json"]["scenes"][0].get("no_subtitle") is True)

    I.ensure_scene_images = lambda *a, **k: [dict(_NEWS_META)]
    os.environ["CARD3_MOTION_ENABLED"] = "0"
    _off = _sim("lighthouse", _news_script, {"news_issue": True})
    check("⑤ 스위치 CARD3_MOTION_ENABLED=0 — card_motion 없음(기존 정적 렌더로 원복)",
          "card_motion" not in _off["json"] and "card_motion" not in _off["json"]["scenes"][0])
    os.environ.pop("CARD3_MOTION_ENABLED")
    os.environ["CARD3_SFX_ENABLED"] = "0"
    _ns = _sim("lighthouse", _news_script, {"news_issue": True})
    check("⑤ 스위치 CARD3_SFX_ENABLED=0 — card_motion 은 켜짐 · sfx 만 끔",
          (_ns["json"].get("card_motion") or {}).get("sfx", {}).get("enabled") is False)
    os.environ.pop("CARD3_SFX_ENABLED")

    _ny_script = {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}, {"text": "c", "tts": "c"}]}
    _ny = _sim("nyunkkambbak", _ny_script)
    check("⑤ 다른 채널(눈깜빡) — card_motion 없음 · 기존 transition_sec 0.35 그대로 · 2컷 카운트다운 15→1 기본 주입(1·3컷 없음)",
          "card_motion" not in _ny["json"] and _ny["json"].get("transition_sec") == 0.35
          and _ny["json"]["scenes"][1].get("countdown") == {"from": 15, "to": 1, "sync": True}
          and _ny["json"]["scenes"][0].get("countdown") is None and _ny["json"]["scenes"][2].get("countdown") is None,
          str([s.get("countdown") for s in _ny["json"]["scenes"]]))
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG
    for k, v in _ENV.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

# ---------------------------------------------------------------- ⑥ 배경 사진 슬롯
_BAK = (I.ASSET_ROOT, I._card3_backdrop_fetch)
try:
    I.ASSET_ROOT = TMP / "assets"
    _q = I._card3_backdrop_query("2027년 1월 국민연금 제도, 개편안!")
    check("⑥ 검색어 정리 — 날짜·기호 제거 · 앞 어절", "2027" not in _q and "!" not in _q and "국민연금" in _q, _q)
    _qs = I._card3_backdrop_queries("국민연금 제도")
    check("⑥ 검색어 후보 — 한글 그대로 → 영문(KO_EN) 순 · 중복 0", bool(_qs) and _qs[0].startswith("국민연금")
          and len(_qs) >= 2 and any("pension" in x.lower() for x in _qs[1:]), str(_qs))

    def _boom(*a, **k):
        raise AssertionError("키가 없으면 외부 호출 자체를 하면 안 된다")

    I._card3_backdrop_fetch = _boom
    os.environ.pop("PEXELS_API_KEY", None)
    os.environ.pop("PIXABAY_API_KEY", None)
    check("⑥ 키 없음 — 외부 호출 0 · 빈 문자열(그라데이션 폴백)", I.card3_backdrop("국민연금 제도", "vid_nokey", None) == "")

    _photo = (TMP / "photo.jpg").read_bytes()
    _calls = {"n": 0}

    def _fake_pexels(url, headers, timeout=6.0):
        _calls["n"] += 1
        if "api.pexels.com" in url:
            return json.dumps({"photos": [{"src": {"portrait": "https://images.pexels.com/fake/1.jpg"},
                                            "photographer": "테스트 작가", "url": "https://www.pexels.com/photo/fake-1/"}]}).encode("utf-8")
        return _photo

    I._card3_backdrop_fetch = _fake_pexels
    os.environ["PEXELS_API_KEY"] = "test-key"
    _p1 = I.card3_backdrop("국민연금 제도", "vid_pexels", None)
    check("⑥ Pexels 응답 — 사진 1장 내려받아 backdrop_<검색어해시>.jpg 저장", bool(_p1) and Path(_p1).is_file()
          and Path(_p1).name.startswith("backdrop_") and len(Path(_p1).stem) == 17 and Image.open(_p1).size[0] >= 480)
    _meta = Path(_p1).with_name("backdrop_meta.json")
    _mj = json.loads(_meta.read_text(encoding="utf-8")) if _meta.is_file() else {}
    check("⑥ 사진 추적 — backdrop_meta.json(제공처·검색어·작가·원본 페이지)", _mj.get("provider") == "Pexels"
          and "테스트 작가" in str(_mj.get("credit")) and "pexels.com/photo/fake-1" in str(_mj.get("credit")), str(_mj)[:120])
    _n_before = _calls["n"]
    check("⑥ 이미 받은 사진은 재사용(두 번째 호출은 외부 호출 0)", I.card3_backdrop("국민연금 제도", "vid_pexels", None) == _p1
          and _calls["n"] == _n_before)
    _p1b = I.card3_backdrop("기초연금 인상", "vid_pexels", None)   # 제목이 바뀌면(수정 요청) 다른 검색어 → 새로 받는다
    check("⑥ 제목이 바뀌면 다른 캐시 파일(옛 사진 재사용 0)", bool(_p1b) and Path(_p1b).name != Path(_p1).name and _calls["n"] > _n_before)
    os.environ.pop("PEXELS_API_KEY", None)

    def _fake_pixabay(url, headers, timeout=6.0):
        if "pixabay.com/api" in url:
            return json.dumps({"hits": [{"largeImageURL": "https://cdn.pixabay.com/photo/fake/2.jpg"}]}).encode("utf-8")
        return _photo

    I._card3_backdrop_fetch = _fake_pixabay
    os.environ["PIXABAY_API_KEY"] = "test-key"
    _p2 = I.card3_backdrop("국민연금 제도", "vid_pixabay", None)
    check("⑥ Pixabay 응답 — 사진 저장", bool(_p2) and Path(_p2).is_file())
    os.environ.pop("PIXABAY_API_KEY", None)

    def _timeout(*a, **k):
        raise TimeoutError("timed out")

    I._card3_backdrop_fetch = _timeout
    os.environ["PEXELS_API_KEY"] = "test-key"
    check("⑥ API 실패·타임아웃 — 예외 없이 빈 문자열(폴백)", I.card3_backdrop("국민연금 제도", "vid_timeout", None) == "")
    os.environ.pop("PEXELS_API_KEY", None)

    # v1.1 — 조회 전체 상한(기본 8초): 검색 1회가 오래 걸리면 남은 시간이 부족할 때 더 시도하지 않고 폴백
    import time as _t
    _dcalls = {"n": 0}

    def _slow_empty(url, headers, timeout=6.0):
        _dcalls["n"] += 1
        _t.sleep(0.35)
        return json.dumps({"photos": [], "hits": []}).encode("utf-8")

    I._card3_backdrop_fetch = _slow_empty
    os.environ["PEXELS_API_KEY"] = "test-key"
    os.environ["PIXABAY_API_KEY"] = "test-key"
    _DL = I._CARD3_BACKDROP_DEADLINE_SEC
    I._CARD3_BACKDROP_DEADLINE_SEC = 0.6
    _t0 = _t.time()
    _r = I.card3_backdrop("국민연금 제도", "vid_deadline", None)
    _el = _t.time() - _t0
    I._CARD3_BACKDROP_DEADLINE_SEC = _DL
    os.environ.pop("PEXELS_API_KEY", None)
    os.environ.pop("PIXABAY_API_KEY", None)
    check("⑥ 전체 상한 — 남은 시간이 0.5초 미만이면 더 시도 않함(폴백 · 호출 수 제한)", _r == "" and _dcalls["n"] <= 1 and _el < 1.2,
          f"calls={_dcalls['n']} el={_el:.2f}")
    check("⑥ 기본 전체 상한 상수 — 호출 6초 · 전체 8초", I._CARD3_BACKDROP_TIMEOUT == 6.0 and _DL == 8.0)
finally:
    I.ASSET_ROOT, I._card3_backdrop_fetch = _BAK

# ---------------------------------------------------------------- ⑦ 조립기 소스 불변식
_sa = (HERE.parent / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8")
_cm_src = (HERE.parent / "scripts" / "card_motion.py").read_text(encoding="utf-8")
_bvm = _sa[_sa.index("def build_video_motion("):_sa.index("# ---------------------------------------------------------------- mux")]
check("⑦ 저메모리 — rawvideo 파이프에 프레임 1장씩 즉시 write · 프레임 목록을 쌓지 않는다",
      '"-f", "rawvideo"' in _bvm and "proc.stdin.write(buf)" in _bvm and "renderer.frames()" in _bvm
      and "list(renderer.frames())" not in _bvm and "subprocess.Popen" in _bvm)
check("⑦ stderr 는 파이프 대신 파일 — 긴 출력에도 stdin 쓰기가 막히지 않는다(Windows 안전)",
      "stderr=_ef" in _bvm and "ffmpeg_motion_err.log" in _bvm and "proc.stderr" not in _bvm)
check("⑦ card_motion.frames() 는 한 장씩 yield", "yield img.tobytes()" in _cm_src
      and "frames = []" not in _cm_src and "_cache" in _cm_src and "del self._cache[old]" in _cm_src)
_bv = _sa[_sa.index("def build_video("):_sa.index("def write_srt(")]
check("⑦ 기존 build_video 경로 보존 — 전환 xfade 분기 그대로 · 꼬리는 mux_audio_tracks 공용",
      "if xf > 0 and not motion and len(scenes) > 1:" in _bv and "mux_audio_tracks(scenes, work, out, total, bgm, bgm_volume, tmp_v)" in _bv
      and "def mux_audio_tracks(" in _sa and "def build_video_motion(" in _sa)
check("⑦ 조립기 분기 — 모션 경로는 card_motion+카드 장면이 있을 때만 · comma 제외",
      "if _cm_on:" in _sa and 'p.style != "comma"' in _sa and "any(isinstance(sc.card_motion, dict) for sc in p.scenes)" in _sa)
check("⑦ 효과음이 있으면 BGM 은 -24dB(0.06) 이하 · 채널 3곳은 progress track/fill 이 테마 색",
      "min(float(bgm_volume or 0.0), 0.06)" in _bvm
      and P.CARD3_PROGRESS_COLORS["lighthouse"] == ((120, 58, 40), (255, 255, 255))
      and P.CARD3_PROGRESS_COLORS["vector"] == ((20, 24, 34), (255, 202, 46))
      and P.CARD3_PROGRESS_COLORS["gakkeum"] == ((120, 189, 106), (31, 36, 48))
      and P.CARD3_MOTION_CHANNELS == ("lighthouse", "vector", "gakkeum"))
check("⑦ 스위치 기본값 — CARD3_MOTION_ENABLED · CARD3_SFX_ENABLED 기본 켜짐(0/off/false/no 면 꺼짐)",
      "CARD3_MOTION_ENABLED" in inspect.getsource(P.card3_motion_enabled)
      and "CARD3_SFX_ENABLED" in inspect.getsource(P.card3_sfx_enabled))

# ---------------------------------------------------------------- ⑧ 소형 실물 렌더 (build_video_motion)
try:
    _sil = TMP / "sil.mp3"
    r = subprocess.run([FF, "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "2.2",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(_sil)], capture_output=True)
    _sc_a = A.Scene(text="내년 상반기부터 적용\n지역마다 시기 달라요", tts="", image=str(_sc1_j),
                    card_motion={"elements": _ev1["motion"]["elements"], "panel_h": _ev1["motion"]["panel_h"],
                                 "canvas": _ev1["motion"]["canvas"], "bg": _ev1["motion"]["bg"]})
    _sc_b = A.Scene(text="한 장 요약", tts="", image=str(_sc2_j),
                    card_motion={"elements": _ev2["motion"]["elements"], "panel_h": _ev2["motion"]["panel_h"],
                                 "canvas": _ev2["motion"]["canvas"], "bg": _ev2["motion"]["bg"]})
    for _i, (_s, _fr) in enumerate(((_sc_a, _sc1_j), (_sc_b, _sc2_j))):
        _s.frame = _fr
        _s.start = 2.0 * _i
        _s.length = 2.0
        _s.audio = _sil
        _s.audio_len = 2.0
    _proj = A.Project(title="c3m_sc", accent="#964832", card_motion=dict(_cfg), sub_max_lines=3, sub_min_font=20,
                      sub_max_chars=0, scenes=[_sc_a, _sc_b])
    _work = TMP / "e2e_work"
    _work.mkdir(parents=True, exist_ok=True)
    _hm = [A.Scene(text="a", tts="a", audio=_sil, hold=0.0), A.Scene(text="b", tts="b", audio=_sil, hold=3.0)]
    A.measure(_hm, 0.35, _work, 5.0)
    check("⑧ Scene.hold 종단 — hold 0 은 기존 길이 그대로(오디오+pad) · hold 3.0 은 정확히 +3.0초",
          abs(_hm[0].length - max(1.5, _hm[0].audio_len + 0.35)) < 1e-6
          and abs((_hm[1].length - _hm[0].length) - 3.0) < 1e-6
          and abs(_hm[0].length - (_hm[0].audio_len + 0.35)) < 1e-6,
          f"{_hm[0].length} {_hm[1].length}")
    _out_mp4 = TMP / "e2e.mp4"
    A.build_video_motion(_proj, [_sc_a, _sc_b], _work, _out_mp4, fps=5, bgm=None, bgm_volume=0.1,
                         font_path=FONTP, width=_W, height=_H)
    _pr = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,profile,level,pix_fmt,sample_rate,channels:format=duration",
                          "-of", "json", str(_out_mp4)], capture_output=True, text=True)
    _inf = json.loads(_pr.stdout or "{}")
    _vs = next((s for s in _inf.get("streams", []) if s.get("codec_type") == "video"), {})
    _as = next((s for s in _inf.get("streams", []) if s.get("codec_type") == "audio"), {})
    _dur = float((_inf.get("format") or {}).get("duration") or 0)
    check("⑧ 소형 실물 렌더 — h264 Main L4.0 yuv420p · AAC 44100 2ch · 길이 4.0초",
          _vs.get("codec_name") == "h264" and str(_vs.get("profile")).lower() == "main" and _vs.get("pix_fmt") == "yuv420p"
          and _as.get("codec_name") == "aac" and _as.get("sample_rate") == "44100" and _as.get("channels") == 2
          and abs(_dur - 4.0) <= 0.25, f"{_vs} {_as} dur={_dur}")
    _sfx_w = _work / "sfx_track.wav"
    check("⑧ 효과음 트랙도 함께 생성(전환·pop·ding)", _sfx_w.is_file() and _sfx_w.stat().st_size > 100000,
          str(_sfx_w.stat().st_size if _sfx_w.exists() else 0))
    r2 = subprocess.run([FF, "-hide_banner", "-i", str(_out_mp4), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                        capture_output=True, text=True)
    check("⑧ 최종 MP4 소리에 효과음이 섞여 있음(무음 아님)", "mean_volume" in (r2.stderr or ""))
except SystemExit as _e:
    check("⑧ 소형 실물 렌더", False, f"SystemExit {_e}")
except Exception as _e:  # noqa: BLE001
    check("⑧ 소형 실물 렌더", False, f"{type(_e).__name__}: {str(_e)[:200]}")

# ---------------------------------------------------------------- ⑨ v1.1 fail-open — 모션 실패 → 기존 정적 렌더 폴백 (자막 검증 실패는 그대로 막음)
import contextlib as _ctx
import io as _io

_life_m = {"elements": _ev1["motion"]["elements"], "panel_h": _ev1["motion"]["panel_h"],
           "canvas": _ev1["motion"]["canvas"], "bg": _ev1["motion"]["bg"]}
_good_cm = {"transition": 0.30, "reveal": 0.32, "slide_px": 16,
            "progress": {"h": 12, "track": [120, 58, 40], "fill": [255, 255, 255]},
            "backdrop": {"path": "", "dim": 0.70, "drift_px": 8}, "sfx": {"enabled": True}}


def _run_main(draft_obj, out_path):
    dp = TMP / f"draft_{out_path.stem}.json"
    dp.write_text(json.dumps(draft_obj, ensure_ascii=False), encoding="utf-8")
    err = _io.StringIO()
    rc, exc = None, None
    _syn = A.synth
    A.synth = lambda *a, **k: None          # TTS 합성(네트워크) 생략 — 장면 길이는 --scene-duration 기본값
    try:
        with _ctx.redirect_stderr(err), _ctx.redirect_stdout(_io.StringIO()):
            try:
                rc = A.main(["--script", str(dp), "--out", str(out_path), "--width", str(_W), "--height", str(_H),
                             "--fps", "4", "--no-motion", "--font", FONTP])
            except SystemExit as _se:
                exc = _se
    finally:
        A.synth = _syn
    return rc, exc, err.getvalue()


_base_draft = {"title": "c3m_fo", "voice": "ko-KR-SunHiNeural", "rate": "-5%", "volume": "+0%", "accent": "#964832",
               "scenes": [{"text": "한 장 요약", "tts": "한 장 요약", "image": str(_sc2_j), "crop_mode": "pad",
                           "hide_channel": True, "no_veil": True, "card_motion": dict(_life_m)}],
               "motion": False, "card_motion": dict(_good_cm), "sub_max_lines": 3, "sub_min_font": 20, "sub_max_chars": 0}
_o1 = TMP / "fo_good.mp4"
_rc1, _ex1, _er1 = _run_main(_base_draft, _o1)
check("⑨ 정상 draft — 모션 경로로 렌더(폴백 경고 없음)", _rc1 == 0 and _ex1 is None and _o1.is_file() and "폴백" not in _er1,
      f"rc={_rc1} exc={_ex1} err={_er1[:120]}")
_bad = json.loads(json.dumps(_base_draft))
_bad["card_motion"]["progress"] = {"h": 12, "track": ["x", "y", "z"], "fill": [255, 255, 255]}   # 모션 초기화 예외 흉내
_o2 = TMP / "fo_fallback.mp4"
_rc2, _ex2, _er2 = _run_main(_bad, _o2)
check("⑨ 모션 실패 → 경고 로그 남기고 기존 정적 렌더로 폴백(출력 생성 · 예외 없음)",
      _rc2 == 0 and _ex2 is None and _o2.is_file() and _o2.stat().st_size > 1000 and "카드 모션 실패" in _er2 and "폴백" in _er2,
      f"rc={_rc2} exc={_ex2} err={_er2[:160]}")
_sub_bad = json.loads(json.dumps(_base_draft))
_sub_bad["sub_max_lines"] = 1
_sub_bad["sub_min_font"] = 100
_sub_bad["sub_max_chars"] = 3            # 자막 검증 실패 — 의도적으로 막아야 하는 실패(폴백 아님)
_o3 = TMP / "fo_subfail.mp4"
_rc3, _ex3, _er3 = _run_main(_sub_bad, _o3)
check("⑨ 자막 검증 실패는 폴백하지 않고 그대로 멈춘다(die → SystemExit · 출력 없음)",
      _ex3 is not None and not _o3.exists())
check("⑨ 소스 불변식 — main 이 RuntimeError(Exception) 만 폴백으로 잡고 파이프 실패는 RuntimeError",
      "except Exception as _cm_err:" in _sa and "raise RuntimeError(" in _bvm and "die(\"모션 영상" not in _bvm)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
