# -*- coding: utf-8 -*-
"""selfcheck_comma_dedup.py — 쉼표 2채널 ① 위·아래 중복 문구·흐린 상단 sub 제거 + ② 3컷 '진짜 단점 1줄' 프롬프트 자체점검 (2027-01-02 · 대표님 확정 ①·② · 마크 자문 · 뮤즈 TASK-578 조건부 합의 반영).

DB·네트워크 없음. `python selfcheck_comma_dedup.py` → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. head_repeats_caption — 1컷(0.93)·2컷(동일)·3컷(정확히 0.60 경계) 중복 True · 새 말(0.40) False · 짧은 겹침(0.67) True · 빈 값 False
  B. 렌더 캡처(ImageDraw.text 가로채기) — head 중복 장면 head 미출력·새 말 head 출력 · head 뺀 컷은 pill 이 head 자리(PILL_Y_HEAD 413)로 올라감 · pill↔자막 중복이면 pill 미출력 · 배지 sub 미출력
  C. draw_badge 시그니처(img,label,emoji,font_path)·호출부 전수 검색(다른 렌더러 없음)·배지 캡슐 아래 흐린 sub 픽셀 0
  D. layout_check — 세이프존 150~1770 · sub_bottom 없음 · pill_y_head 413
  E. ② 대본 프롬프트 — 일반 안내문 금지·사실 근거만·지어내기 금지·예시 복사 금지·구성품 단정 조건·head 새 말 규칙
  F. _comma_weak_generic — '사이즈 꼭 확인'·'구매 전 확인'·'설치 전 사이즈 확인'·'사용 전 확인' 적발 · 진짜 단점('커튼봉 필요' 등) 통과
"""
import inspect
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path[:0] = [str(HERE), str(REPO / "scripts")]

import comma_shorts_layout as L  # noqa: E402
import shorts_assembler as A  # noqa: E402
import mw_a1_producer as P  # noqa: E402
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

# ====================================================================== A. head_repeats_caption
_C1 = ["겨울 햇살은 들이고", "시선은 막으려면 끝"]          # 122022c4 1컷 실측 자막
_C2 = ["봉집형으로 끼우고", "부드러운 폴리 100%"]
_C3 = ["딱 하나 아쉬움", "설치 전 사이즈 확인"]
check("A1 1컷 실측 head(겨울 햇살은 들이고 시선은 막으려면) → 중복 True",
      L.head_repeats_caption("겨울 햇살은 들이고 시선은 막으려면", _C1) is True)
check("A2 2컷 실측 head(부드러운 폴리 100%) == 자막 2줄 → 중복 True",
      L.head_repeats_caption("부드러운 폴리 100%", _C2) is True)
_k3 = L._cmp_key("사이즈 꼭 확인")
_b3 = L._bigrams(_k3)
_cap3 = set().union(*[L._bigrams(L._cmp_key(x)) for x in _C3])
_r3 = len(_b3 & _cap3) / len(_b3)
check("A3 3컷 실측 head(사이즈 꼭 확인) → 2음절 비율 정확히 0.60 경계 → 중복 True",
      abs(_r3 - 0.60) < 1e-9 and L.head_repeats_caption("사이즈 꼭 확인", _C3) is True, f"ratio={_r3}")
check("A4 새 말 head(겨울 시선 차단) — 핵심어 2음절(겨울·시선)만 겹침 0.40 → 중복 False(그린다)",
      abs((len(L._bigrams(L._cmp_key("겨울 시선 차단")) & set().union(*[L._bigrams(L._cmp_key(x)) for x in _C1]))
           / len(L._bigrams(L._cmp_key("겨울 시선 차단")))) - 0.40) < 1e-9
      and L.head_repeats_caption("겨울 시선 차단", _C1) is False)
check("A5 짧은 head(겨울 시선) — 2/3=0.67 로 경계 위 → 중복 True(지운다 · 의도된 보수적 경계)",
      L.head_repeats_caption("겨울 시선", _C1) is True)
check("A6 진짜 단점 head(커튼봉 필요) vs 자막(커튼봉 별도 구매 필요) → 0.75 중복 True",
      L.head_repeats_caption("커튼봉 필요", ["딱 하나 아쉬움", "커튼봉 별도 구매 필요"]) is True)
check("A7 한쪽이 다른 쪽을 담으면 중복 — head 가 자막 1줄 그대로",
      L.head_repeats_caption("부드러운 폴리", _C2) is True and L.head_repeats_caption("봉집형", _C2) is True)
check("A8 빈 head·빈 자막 → False", L.head_repeats_caption("", _C1) is False
      and L.head_repeats_caption("겨울 시선 차단", []) is False
      and L.head_repeats_caption("   ", _C1) is False and L.head_repeats_caption(None, None) is False)
check("A9 공백·문장부호 무시 — '겨울, 햇살은! 들이고' == '겨울 햇살은 들이고'",
      L.head_repeats_caption("겨울, 햇살은! 들이고", _C1) is True)


def _capture(fn):
    """ImageDraw.text 로 실제 그린 글자 목록을 가로챈다."""
    drawn = []
    orig = ImageDraw.ImageDraw.text

    def fake(self, xy, text, *a, **k):
        drawn.append(str(text))
        return orig(self, xy, text, *a, **k)

    ImageDraw.ImageDraw.text = fake
    try:
        fn()
    finally:
        ImageDraw.ImageDraw.text = orig
    return drawn


def _capture_pill_xy(fn):
    """_draw_pill 이 받은 (x, y) 를 기록."""
    pos = []
    orig = L._draw_pill

    def fake(img, text, xy, font_path, kind="tag", size=30):
        pos.append((text, tuple(xy)))
        return orig(img, text, xy, font_path, kind=kind, size=size)

    L._draw_pill = fake
    try:
        fn()
    finally:
        L._draw_pill = orig
    return pos


# ====================================================================== B. 실제 렌더 캡처
_S1 = {"text": "겨울 햇살은 들이고\n시선은 막으려면 끝", "badge": "쉬폰커튼", "sub": "비침없는 차르르",
       "head": "겨울 햇살은 들이고 시선은 막으려면", "deal": "비침없는 차르르"}
_FT = {"source": "정보: 쿠팡 상품 페이지 [2027.01.02 확인]", "channel": "쉼표의자리 · 원룸 살림꿀템"}
_CT = {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"}

if FONT:
    with tempfile.TemporaryDirectory() as _td:
        _p = Path(_td) / "shot.png"
        Image.new("RGB", (1080, 1920), (180, 184, 190)).save(str(_p))

        def _run1():
            L.comma_frame(str(_p), 0, _S1, _FT, _CT, FONT)

        _d1 = _capture(_run1)
        check("B1 1컷 head 중복 → head 문구를 그리지 않는다",
              "겨울 햇살은 들이고 시선은 막으려면" not in _d1, str(_d1[:8]))
        check("B2 1컷 deal pill 은 그린다(자막과 다른 말) · 배지 라벨·자막·푸터는 그대로",
              _d1.count("비침없는 차르르") == 1 and "쉬폰커튼" in _d1
              and "겨울 햇살은 들이고" in _d1 and "시선은 막으려면 끝" in _d1
              and any("쿠팡 상품 페이지" in x for x in _d1), str(_d1[:10]))
        _pxy_empty = _capture_pill_xy(_run1)
        check("B3 head 를 뺀 1컷 — pill 이 head 자리(PILL_Y_HEAD 413)로 올라간다",
              _pxy_empty and _pxy_empty[0][1] == (L.PILL_X, L.PILL_Y_HEAD) == (44, 413), str(_pxy_empty))

        _S1b = dict(_S1, head="겨울 시선 차단")
        _d1b = _capture(lambda: L.comma_frame(str(_p), 0, _S1b, _FT, _CT, FONT))
        _pxy_head = _capture_pill_xy(lambda: L.comma_frame(str(_p), 0, _S1b, _FT, _CT, FONT))
        check("B4 새 말 head(겨울 시선 차단) → 그린다 · pill 은 제자리(PILL_Y 512)",
              "겨울 시선 차단" in _d1b and _pxy_head and _pxy_head[0][1] == (44, 512),
              f"drawn={_d1b[:6]} pill={_pxy_head}")

        _S3 = {"text": "딱 하나 아쉬움\n커튼봉 필요", "sub": "커튼봉 필요", "head": "커튼봉 필요"}
        _d3 = _capture(lambda: L.comma_frame(str(_p), 2, _S3, _FT, _CT, FONT))
        _pxy3 = _capture_pill_xy(lambda: L.comma_frame(str(_p), 2, _S3, _FT, _CT, FONT))
        check("B5 3컷 — sub·head 가 자막과 같은 말이면 warn pill·head 둘 다 그리지 않는다(자막·배지·푸터만)",
              not _pxy3 and "커튼봉 필요" in _d3 and not any(x.startswith("!") for x in _d3)
              and "딱 하나 아쉬운 점" in _d3 and _d3.count("커튼봉 필요") >= 1, f"pill={_pxy3} d={_d3[:8]}")

        _S3b = {"text": "딱 하나 아쉬움\n커튼봉 필요", "sub": "설치 방식", "head": "커튼봉 필요"}
        _pxy3b = _capture_pill_xy(lambda: L.comma_frame(str(_p), 2, _S3b, _FT, _CT, FONT))
        check("B6 3컷 — pill 이 자막과 다른 말이면 warn pill(! 표식·빨간)을 head 자리로 올려 그린다",
              bool(_pxy3b) and _pxy3b[0][0].startswith("! 설치 방식") and _pxy3b[0][1] == (44, 413),
              str(_pxy3b))

        _S4 = {"text": "1개 14,300원\n거실 창문 가렸나요?"}
        _d4 = _capture(lambda: L.comma_frame(str(_p), 3, _S4, _FT, _CT, FONT))
        check("B7 4컷 — 배지·칩·자막 그대로(회귀 0) · '허브' 작은 sub 없음",
              "프로필 링크" in _d4 and "프로필 링크 허브" in _d4 and "허브" not in _d4
              and "1개 14,300원" in _d4, str(_d4[:8]))

        _S0b = {"text": "겨울 햇살은 들이고\n시선은 막으려면 끝", "badge": "쉬폰커튼", "sub": "숨은서브", "deal": "차르르"}
        _db = _capture(lambda: L.comma_frame(str(_p), 0, _S0b, _FT, _CT, FONT))
        check("B8 1컷 상단 배지 sub 를 그리지 않는다(장면 sub 는 데이터로만 남음)", "숨은서브" not in _db, str(_db[:8]))

        # 2027-01-02(v1.1) — 비교 대상에 상단 배지 라벨·④ CTA 칩까지 포함(실전 38404abc 4컷 head '프로필 링크 허브' == 칩 중복 차단)
        _S4b = {"text": "1개 14,300원\n거실 창문 가렸나요?", "head": "프로필 링크 허브"}
        _d4b = _capture(lambda: L.comma_frame(str(_p), 3, _S4b, _FT, _CT, FONT))
        check("B9 4컷 head '프로필 링크 허브' == CTA 칩·배지 '프로필 링크' → head 를 그리지 않는다(위·아래 중복 0)",
              _d4b.count("프로필 링크 허브") == 1 and "프로필 링크" in _d4b, str(_d4b[:8]))
        _S4c = {"text": "1개 14,300원\n거실 창문 가렸나요?", "head": "가성비 인테리어"}
        _d4c = _capture(lambda: L.comma_frame(str(_p), 3, _S4c, _FT, _CT, FONT))
        check("B10 4컷 head 가 칩·배지와 다른 말이면 그린다", "가성비 인테리어" in _d4c, str(_d4c[:8]))
        _S0c = {"text": "겨울 햇살은 들이고\n시선은 막으려면 끝", "badge": "쉬폰커튼", "head": "쉬폰커튼"}
        _d0c = _capture(lambda: L.comma_frame(str(_p), 0, _S0c, _FT, _CT, FONT))
        check("B11 1컷 head == 배지 라벨 → head 를 그리지 않는다", _d0c.count("쉬폰커튼") == 1, str(_d0c[:8]))
else:
    for _n in ("B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8"):
        check(f"{_n} 폰트 없음 skip", False, "pick_font 실패")

# ====================================================================== C. draw_badge 시그니처·호출부 전수·sub 픽셀
check("C1 draw_badge 시그니처 = (img, label, emoji, font_path) — sub 인자 삭제",
      list(inspect.signature(L.draw_badge).parameters) == ["img", "label", "emoji", "font_path"],
      str(list(inspect.signature(L.draw_badge).parameters)))
_hits = []
for _base in (HERE, REPO / "scripts"):
    for _f in sorted(_base.glob("*.py")):
        if _f.name == "selfcheck_comma_dedup.py":
            continue
        try:
            _txt = _f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "draw_badge(" in _txt:
            _hits.append(_f.name)
check("C2 draw_badge 호출부 전수 검색 — 레이아웃 렌더러는 comma_shorts_layout 하나뿐(다른 채널 렌더러 0) · selfcheck 2개",
      sorted(_hits) == sorted(["comma_shorts_layout.py", "selfcheck_comma_autofit.py", "selfcheck_text_frame.py"]),
      str(_hits))
if FONT:
    _b = Image.new("RGBA", (1080, 1920))
    _bd = _capture(lambda: L.draw_badge(_b, "쉬폰커튼", "⚠️", FONT))
    check("C3 draw_badge 는 라벨·이모지만 그린다(서브 텍스트 0)", "쉬폰커튼" in _bd and all(x in ("⚠️", "쉬폰커튼") for x in _bd), str(_bd))
    _sub_px = sum(1 for y in range(L.BADGE_Y + L.BADGE_H + 4, L.BADGE_Y + L.BADGE_H + 60)
                  for x in range(0, 1080, 2) if _b.getpixel((x, y))[3] > 0)
    check("C4 배지 캡슐 아래(274~334) 흐린 sub 글씨 픽셀 0", _sub_px == 0, f"{_sub_px}px")
else:
    check("C3 폰트 없음 skip", False, "pick_font 실패")
    check("C4 폰트 없음 skip", False, "pick_font 실패")

# ====================================================================== D. layout_check
_lc = L.layout_check()
check("D1 layout_check — 세이프존 150~1770 · badge_bottom 274 · sub_bottom 키 없음 · pill_y_head 413",
      _lc.get("grid_safe_top") == 150 and _lc.get("grid_safe_bottom") == 1770
      and _lc.get("badge_y") == 170 and _lc.get("badge_bottom") == 274 and "sub_bottom" not in _lc
      and _lc.get("pill_y_head") == 413 and _lc.get("pill_y") == 512 and _lc.get("head_y") == 436
      and _lc.get("cap_bottom") == 1700 and _lc.get("footer") == 1716 and _lc.get("photo_w") == 1080
      and _lc.get("photo_h") == 1620, str(_lc))
check("D2 pill_y_head 가 배지 캡슐(274) 아래·head 중심(436)에 맞고 CTA 칩(1392) 과 겹치지 않는다",
      L.PILL_Y_HEAD == L.HEAD_Y - 23 and L.BADGE_Y + L.BADGE_H < L.PILL_Y_HEAD
      and L.PILL_Y_HEAD + 46 < L.CHIP_Y)

# ====================================================================== E. ② 대본 프롬프트
_conf = P._channel("comma")
_rules = P.comma_script_rules_text({"topic": "사라하우스 쉬폰 커튼", "price": 14300}, _conf)
_need = ("일반 안내문·당부는 금지다", "사이즈 꼭 확인", "구매 전 확인", "설치 전 사이즈 확인",
         "커튼봉 필요", "햇빛 없는 그늘에선 충전이 멈춤", "건전지 필요", "1개 구성",
         "예시 문구를 다른 상품에 그대로 복사하지 말고", "확인되지 않으면",
         "지어내지 마라", "사용 전 확인", "옵션 표기(예: '옵션 검정색')는 단점이 아니므로",
         "head·sub 도 단점 문장을 그대로 반복하지 말고",
         "자막 text 두 줄에 없는 새 말로만 쓴다", "자막·tts 의 말을 그대로 옮기거나 비슷하게 바꿔 반복하면 안 된다")
_miss = [x for x in _need if x not in _rules]
check("E1 ② 프롬프트 — 일반 안내문 금지·진짜 제약 예시·예시 복사 금지·구성품 단정 조건·지어내기 금지·head 새 말 규칙", not _miss, str(_miss))
check("E2 ② 프롬프트에서 기존 '주의사항이 없으면 사용 전 확인처럼~' 문구는 사라졌다",
      "주의사항이 없으면 '사용 전 확인'처럼" not in _rules and "상품 사실에서 제약을 뽑을 수 없을 때만" in _rules)
check("E3 표시 필드 규칙 — badge·sub·deal 규칙 유지(회귀 0)", all(x in _rules for x in ("\"badge\"", "\"sub\"", "\"deal\"")))
_rules_f = P.comma_script_rules_text({"topic": "사라하우스 쉬폰 커튼", "price": 14300}, P._channel("commafinds"))
check("E4 직구템(commafinds)에도 같은 ② 규칙 적용", "일반 안내문·당부는 금지다" in _rules_f and "커튼봉 필요" in _rules_f)

# ====================================================================== F. _comma_weak_generic (결정적 가드)
def _sc3(weak, head="", sub="", tts=""):
    return {"title": "겨울 햇살은 들이고 시선은 막으면 끝", "scenes": [
        {"text": "겨울 햇살은 들이고\n시선은 막으려면 끝", "tts": "겨울 햇살을 들이고 시선은 막아요.", "badge": "쉬폰커튼", "sub": "차르르", "head": "겨울 시선 차단", "deal": "차르르"},
        {"text": "봉집형으로 끼우고\n부드러운 폴리 100%", "tts": "봉집형이라 끼우기만 해요.", "badge": "소재·스펙", "sub": "130x230cm", "head": "봉집형"},
        {"text": f"딱 하나 아쉬움\n{weak}", "tts": tts or f"딱 하나 아쉬운 점은 {weak} 쪽이에요.", "head": head or weak, "sub": sub or weak},
        {"text": "1개 14,300원\n거실 창문 가렸나요?", "tts": "1개 14,300원이에요. 거실 창문 가렸나요? 구독과 좋아요 부탁드립니다."},
    ]}


check("F1 일반 안내문 적발 — 사이즈 꼭 확인 · 구매 전 확인 · 설치 전 사이즈 확인 · 사용 전 확인",
      all(P._comma_weak_generic(_sc3(w)) is True for w in ("사이즈 꼭 확인", "구매 전 확인", "설치 전 사이즈 확인", "사용 전 확인", "사이즈 확인", "설치 전 꼭 확인", "주문 전 체크")),
      str({w: P._comma_weak_generic(_sc3(w)) for w in ("사이즈 꼭 확인", "구매 전 확인", "설치 전 사이즈 확인", "사용 전 확인")}))
check("F2 head·sub·tts 중 하나만 일반 안내문이어도 적발",
      P._comma_weak_generic(_sc3("커튼봉 필요", head="사이즈 꼭 확인")) is True
      and P._comma_weak_generic(_sc3("커튼봉 필요", sub="구매 전 확인")) is True
      and P._comma_weak_generic(_sc3("커튼봉 필요", tts="설치 전에 사이즈 확인하세요. 커튼봉도 필요해요.")) is True)
check("F3 진짜 단점은 통과 — 커튼봉 필요 · 1개 구성 · 햇빛 없는 그늘에선 멈춤 · 건전지 필요",
      all(P._comma_weak_generic(_sc3(w)) is False for w in ("커튼봉 필요", "1개 구성", "햇빛 없는 그늘에선 멈춤", "건전지 필요", "2개는 따로 구매")),
      str({w: P._comma_weak_generic(_sc3(w)) for w in ("커튼봉 필요", "1개 구성", "햇빛 없는 그늘에선 멈춤", "건전지 필요")}))
check("F4 None·빈 대본·장면 3개 미만 → False(예외 없음)",
      P._comma_weak_generic(None) is False and P._comma_weak_generic({}) is False
      and P._comma_weak_generic({"scenes": [{}]}) is False)
check("F5 적발 대상 대본도 구조검증(_comma_validate)은 통과한다 — 가드가 아니라면 그대로 쓰였을 대본",
      P._comma_validate(_sc3("사이즈 꼭 확인"), _conf) is True and P._comma_weak_generic(_sc3("사이즈 꼭 확인")) is True)
_csrc = inspect.getsource(P.compose_script)
check("F6 compose_script — 사진(비전)·텍스트·groq 세 경로 모두에서 _comma_weak_generic 으로 반려",
      _csrc.count("_comma_weak_generic(") == 3 and "_comma_weak_generic(dv)" in _csrc
      and "_comma_weak_generic(data)" in _csrc, str(_csrc.count("_comma_weak_generic(")))
_wsrc = inspect.getsource(P._comma_weak_generic)
check("F7 _comma_weak_generic 은 text 둘째 줄·head·sub·tts 4곳을 본다",
      all(k in _wsrc for k in ('sc.get("text")', 'sc.get("head")', 'sc.get("sub")', 'sc.get("tts")')))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(checked)}/{len(checked)}")

