# -*- coding: utf-8 -*-
"""selfcheck_comma_autofit.py — 쉼표·공통 카드 렌더러 자동 폰트 축소(fit-to-box) + 카드↔자막박스 좌우 정렬 자체점검 (2026-12-24 AF · v1.1)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
⓪ 한글 폰트 확인 — 폰트를 못 찾으면 폰트 의존 점검을 건너뛴 채 OK 가 되지 않도록 FAIL 로 세운다
① FIT_BOX 하한표 — 모든 박스 6곳(배지 라벨·헤더·pill·칩·자막박스·푸터)이 한 표에 있고 값이 FT-2 합의 하한 그대로다
   (2027-01-02: 상단 배지 아래 흐린 sub 줄 제거로 badge_sub 박스 삭제) · 카드 박스↔자막박스 좌우 정렬 상수(CAP_L == CARD_X · CAP_R == CARD_X + CARD)
② fit_to_box — 폭이 남으면 시작 크기 그대로(불필요한 축소 0) · 넘치면 하한까지 줄여 온전히 담는다(문자열 불변)
③ 하한에서도 넘칠 때만 어절 경계로 자른다 — 글자 중간 잘림 0 · 결과 폭 ≤ 박스 폭
④ 공백 없는 한 어절이 통째로 넘치면 그 어절만 글자로 자른다
⑤ 여러 줄(자막박스 2줄)은 한 크기를 같이 쓰고 넘치는 줄만 자른다
⑥ 실제 렌더 — 아주 긴 배지·헤더·자막박스도 화면·상자 밖으로 넘치지 않는다(픽셀 경계) · 자막박스 좌우 끝 = 카드 박스 좌우 끝
⑦ 소스 회귀 — 모든 박스가 fit_to_box 하나를 거치고 박스별 개별 축소 루프가 없다
⑧ 기존 동작 유지 — layout_check 수치(정렬 포함) · 두부(□) 차단 · _draw_pill 시그니처
"""
import inspect
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]

import comma_shorts_layout as L  # noqa: E402
import shorts_assembler as A  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

fails, checked = [], []


def check(name, ok, detail=""):
    checked.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


try:
    FONT = A.pick_font(None)
except SystemExit:
    FONT = ""

# ---------------------------------------------------------------- ⓪ 한글 폰트 확인
check("⓪ 한글 폰트 확인(없으면 FAIL — 폰트 의존 점검을 건너뛰고 OK 가 되지 않는다)", bool(FONT), "pick_font 실패")

DR = ImageDraw.Draw(Image.new("RGB", (1080, 1920), "white"))
CAP_W = (L.CAP_R - L.CAP_L) - 56          # 노란 자막박스 글자 폭 한계(안쪽 여백 56 제외) = 884


def _w(text, font):
    return DR.textlength(text, font=font)


def _boundary_ok(src, out):
    """out 이 src 의 앞부분이고 다음 글자가 공백(어절 경계)이거나 src 와 같으면 True(글자 중간 잘림 0)."""
    return out == src or (bool(out) and src.startswith(out) and len(src) > len(out) and src[len(out)] == " ")


# ---------------------------------------------------------------- ① FIT_BOX 하한표 + 카드↔자막박스 정렬 상수
_need = ("badge_label", "head", "pill", "chip", "caption", "footer")
check("① FIT_BOX 6박스 등록(2027-01-02 badge_sub 삭제)", all(k in L.FIT_BOX for k in _need) and len(L.FIT_BOX) == len(_need)
      and "badge_sub" not in L.FIT_BOX, str(list(L.FIT_BOX)))
check("① 모든 박스 시작>하한>0",
      all(isinstance(v, tuple) and len(v) == 2 and v[0] > v[1] > 0 for v in L.FIT_BOX.values()), str(L.FIT_BOX))
check("① 하한표 값 = FT-2 합의 하한", L.FIT_BOX["badge_label"] == (46, 22)
      and L.FIT_BOX["head"] == (52, 22) and L.FIT_BOX["pill"] == (30, 20) and L.FIT_BOX["chip"] == (36, 24)
      and L.FIT_BOX["caption"] == (L.CAP_SIZE, L.CAP_MIN) == (84, 54) and L.FIT_BOX["footer"] == (24, 18), str(L.FIT_BOX))
check("① 축소 단계 FIT_STEP=2", L.FIT_STEP == 2)
check("① 2026-12-30 SZ 풀블리드·그리드 세이프존 — 자막 좌우 기준선 = pill 좌우 기준선(44~1036 · 폭 992)",
      L.CAP_L == L.PILL_X == 44 and L.CAP_R == L.W - 44 == 1036 and L.CAP_R - L.CAP_L == 992
      and CAP_W == 936 and L.GRID_SAFE_TOP == 150 and L.GRID_SAFE_BOTTOM == 1770
      and L.BADGE_Y >= L.GRID_SAFE_TOP and L.FOOTER_Y + 28 <= L.GRID_SAFE_BOTTOM
      and not hasattr(L, "CARD"), f"{L.CAP_L}~{L.CAP_R} / safe {L.GRID_SAFE_TOP}~{L.GRID_SAFE_BOTTOM}")

# ---------------------------------------------------------------- ② 자동 축소(온전히 담기)
if FONT:
    _t, _s, _f = L.fit_to_box("B4 11,540원", CAP_W, FONT, "caption", DR)
    check("② 짧은 문구는 시작 크기 그대로(불필요한 축소 0)", _t == "B4 11,540원" and _s == 84, f"{_t!r} {_s}px")
    _t, _s, _f = L.fit_to_box("인디고 2027", 864, FONT, "head", DR)
    check("② 헤더 짧은 문구 52px 유지", _t == "인디고 2027" and _s == 52 and _w(_t, _f) <= 864, f"{_s}px")

    _HEAD = "UGREEN 트리플 슬롯 알루미늄 노트북 스탠드"
    _t, _s, _f = L.fit_to_box(_HEAD, 864, FONT, "head", DR)
    check("② 헤더 폭 초과 → 축소해 온전히 담기(문자열 불변)", _t == _HEAD and 22 <= _s < 52 and _w(_t, _f) <= 864,
          f"{_s}px {_w(_t, _f):.0f}/864")
    check("② 축소는 2px 단계", (52 - _s) % L.FIT_STEP == 0, str(_s))

    _B = "UGREEN 트리플 슬롯 알루미늄 노트북 스탠드"
    _t, _s, _f = L.fit_to_box(_B, 830, FONT, "badge_label", DR)
    check("② 배지 라벨 폭 초과 → 축소해 온전히 담기", _t == _B and 22 <= _s < 46 and _w(_t, _f) <= 830, f"{_s}px")

    _C = ["B4 11,540원", "인디고 2027"]
    _t, _s, _f = L.fit_to_box(_C, CAP_W, FONT, "caption", DR)
    check("② 자막박스 두 줄 — 온전히 담기(문자열 불변)", _t == _C and _s >= 54 and all(_w(x, _f) <= CAP_W for x in _t), f"{_s}px")

# ---------------------------------------------------------------- ③ 하한 초과 → 어절 경계 절단
if FONT:
    _LONG = "인디고 2027 기본 대형 B4 탁상 달력 스프링 32페이지 특별 세트"
    _t, _s, _f = L.fit_to_box(_LONG, CAP_W, FONT, "caption", DR)
    check("③ 하한에서도 넘치면 하한 크기 유지", _s == L.CAP_MIN, str(_s))
    check("③ 하한 초과분은 어절 경계로만 자름(글자 중간 잘림 0)", _t != _LONG and _boundary_ok(_LONG, _t) and _w(_t, _f) <= CAP_W,
          f"{_t!r} {_w(_t, _f):.0f}/{CAP_W}")
    check("③ 절단 결과 비어 있지 않음", bool(_t.strip()))
    _t2, _s2, _f2 = L.fit_to_box("가" * 40, 830, FONT, "badge_label", DR)
    check("③ 공백 없는 한 어절은 그 어절만 글자로 자름", _s2 == 22 and 0 < len(_t2) < 40 and ("가" * 40).startswith(_t2)
          and _w(_t2, _f2) <= 830, f"{len(_t2)}자 {_w(_t2, _f2):.0f}/830")
    _MID = "트리플 슬롯 알루미늄 노트북 스탠드 거치대"
    _t3, _s3, _f3 = L.fit_to_box(_MID, 864, FONT, "head", DR)
    check("③ 중간 크기에서 맞으면 절단 없음(fallback 은 하한에서만)", _t3 == _MID and 22 < _s3 < 52 and _w(_t3, _f3) <= 864,
          f"{_s3}px {_t3!r}")

# ---------------------------------------------------------------- ④ 자막박스 두 줄 공통 크기·긴 줄만 절단
if FONT:
    _L2 = "인디고 2027 기본 대형 B4 탁상 달력 스프링 32페이지 특별 세트"
    _t, _s, _f = L.fit_to_box(["B4 11,540원", _L2], CAP_W, FONT, "caption", DR)
    check("④ 여러 줄은 list 로 반환·같은 크기 공유", isinstance(_t, list) and len(_t) == 2 and _s >= 54, f"{_s}px")
    check("④ 짧은 줄은 그대로", _t[0] == "B4 11,540원", _t[0])
    check("④ 넘친 긴 줄만 하한에서 어절 경계로", (_s == L.CAP_MIN and _t[1] != _L2 and _boundary_ok(_L2, _t[1]))
          or (_s > L.CAP_MIN and _t[1] == _L2), f"{_s}px {_t[1]!r}")
    check("④ 두 줄 모두 박스 폭 안", all(_w(x, _f) <= CAP_W for x in _t), str([round(_w(x, _f)) for x in _t]))

# ---------------------------------------------------------------- ⑤ 실제 렌더 픽셀 경계 · 좌우 정렬
if FONT:
    _b = Image.new("RGBA", (1080, 1920))
    L.draw_badge(_b, "가" * 40, "", FONT)
    _xs = [x for x in range(1080) if _b.getpixel((x, L.BADGE_Y + 52))[3] > 0]   # 2026-12-30 SZ — 배지 캡슐 y=170~274
    check("⑤ 아주 긴 배지 라벨도 캡슐이 화면 안(0~1079)", bool(_xs) and _xs[0] >= 0 and _xs[-1] <= 1079,
          f"{_xs[0] if _xs else None}~{_xs[-1] if _xs else None}")
    _sx = [x for y in range(L.BADGE_Y + 112, L.BADGE_Y + 156) for x in range(1080) if _b.getpixel((x, y))[3] > 0]
    check("⑤ 2027-01-02 배지 캡슐 아래 흐린 sub 줄이 없다(캡슐 아래 픽셀 0)", not _sx, f"{len(_sx)}px")
    with tempfile.TemporaryDirectory() as td:
        _p = Path(td) / "shot.png"
        Image.new("RGB", (1080, 1920), (180, 184, 190)).save(str(_p))
        _fr = L.comma_frame(str(_p), 0, {"text": "B4 11,540원\n" + "가" * 30, "head": "가" * 40,
                                         "badge": "가" * 40, "sub": "나" * 40, "deal": "가" * 30},
                            {"source": "정보: " + "가" * 60, "channel": "쉼표의자리 · 원룸 살림꿀템"},
                            {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"}, FONT)
        check("⑤ 아주 긴 문구도 comma_frame 렌더 성공(1080×1920)", _fr.size == (1080, 1920) and _fr.mode == "RGB")
        _px = _fr.load()
        _bx = [x for y in range(1490, 1700, 2) for x in range(1080) if sum(_px[x, y]) > 420]   # 2026-12-30 SZ — 자막대 y 1496~1700
        check("⑤ 자막 글자가 좌우 기준선(44~1036) 안에만 있다", bool(_bx) and min(_bx) >= L.CAP_L and max(_bx) <= L.CAP_R,
              f"{min(_bx) if _bx else None}~{max(_bx) if _bx else None}")
        check("⑤ 흰/크림 자막박스·앰버 테두리 제거 — 옛 자막박스 모서리 자리(70·1010, y1500)가 어둡다",
              sum(_px[70, 1500]) < 300 and sum(_px[1010, 1500]) < 300,
              f"{sum(_px[70, 1500])} / {sum(_px[1010, 1500])}")
        _ws = [x for x in range(1080) if sum(_px[x, 600]) > 700]
        check("⑤ 흰 카드 제거 — 사진 위 y=600 에 흰(>700) 픽셀 0", not _ws, f"{len(_ws)}px")

# ---------------------------------------------------------------- ⑥ 소스 회귀 — 단일 헬퍼·단일 표
_src = inspect.getsource(L)
check("⑥ 축소 루프는 fit_to_box 안 1곳뿐(박스별 개별 루프 0)", _src.count("while size >") == 1
      and "while size > lo:" in inspect.getsource(L.fit_to_box) and "while ssize >" not in _src)
check("⑥ fit_to_box 호출 ≥6곳(정의 포함 ≥7 — 2027-01-02 badge_sub 삭제)", _src.count("fit_to_box(") >= 7, str(_src.count("fit_to_box(")))
check("⑥ 하한표 FIT_BOX 정의 1곳", _src.count("FIT_BOX = {") == 1 and "FIT_BOX[box]" in _src)
for _fn in ("draw_badge", "draw_card", "_draw_pill", "draw_caption_box", "draw_footer"):
    check(f"⑥ {_fn} 이 fit_to_box 를 쓴다", "fit_to_box(" in inspect.getsource(getattr(L, _fn)))
check("⑥ fallback 절단은 fit_to_box 안에서만", "_fit_cut_words(" in inspect.getsource(L.fit_to_box)
      and "_fit_cut_words(" in _src and callable(getattr(L, "_fit_cut_words", None)))

# ---------------------------------------------------------------- ⑦ 기존 동작 유지
_lc = L.layout_check()
check("⑦ layout_check 수치 (2026-12-30 SZ — 그리드 세이프존 150~1770 · 풀블리드 사진 1080×1620)",
      _lc.get("grid_safe_top") == 150 and _lc.get("grid_safe_bottom") == 1770
      and _lc.get("badge_y") == 170 and _lc.get("badge_bottom") == 274 and "sub_bottom" not in _lc
      and _lc.get("head_y") == 436 and _lc.get("pill_x") == 44 and _lc.get("pill_y") == 512
      and _lc.get("pill_y_head") == 413
      and _lc.get("chip_y") == 1392 and _lc.get("chip_bottom") == 1468
      and _lc.get("cap_top_min") == 1496 and _lc.get("cap_bottom") == 1700
      and _lc.get("cap_l") == 44 and _lc.get("cap_right") == 1036 and _lc.get("cap_size") == 84 and _lc.get("cap_min") == 54
      and _lc.get("footer") == 1716 and _lc.get("footer_bottom") == 1744
      and _lc.get("photo_w") == 1080 and _lc.get("photo_h") == 1620 and _lc.get("photo_feather") == 44, str(_lc))
try:
    L.fit_to_box("확인🔥", CAP_W, FONT or "x", "caption", DR); _r = 0
except ValueError:
    _r = 1
check("⑦ 두부(□) 위험 문자는 clean_text 가 막는다", _r == 1)
check("⑦ _draw_pill 시그니처 유지(호환 인자 size 포함)",
      list(inspect.signature(L._draw_pill).parameters) == ["img", "text", "xy", "font_path", "kind", "size"])
if FONT:
    _p = Image.new("RGBA", (1080, 1920))
    _ret = L._draw_pill(_p, "! 모델 호환 확인", (108, 448), FONT, kind="warn")
    check("⑦ _draw_pill 정상 동작", _ret > 108 and _p.getbbox() is not None)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(checked)}/{len(checked)}")
