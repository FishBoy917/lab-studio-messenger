# -*- coding: utf-8 -*-
"""comma_shorts_layout.py — 쉼표 2채널(쉼표의자리·쉼표 직구템) 원조 포맷 레이아웃 렌더러 (2026-12-23)

역할: scripts/shorts_assembler.py 가 대본 JSON 의 style == "comma" 일 때만 import 해서 장면 프레임(1080×1920)을 그린다.
구성: 다크네이비 배경(골드 글로우·하단 어둡게) + 상단 앰버 배지 캡슐 + 흰 카드 940×940
      (카드 안 pad_full 사진 창 904×904 = contain + 흐린 cover 배경 — 상품 전체 보임·확대 크롭 0)
      + head 스크림 + 구간 오버레이 pill(①deal ②sub ③빨간 ⚠) + ④ CTA 칩 + 노란 테두리 2줄 자막박스 + 고정 푸터 2줄.
주요 함수: comma_bg · split_cues · draw_badge · draw_card · draw_caption_box · draw_footer · comma_frame ·
          layout_check · comma_cues(SRT 2큐 분할)
연결: shorts_assembler.render_frames(style=comma) · write_srt(comma=True) · mw_a1_producer.render_video(script_json)
      — 좌표는 옛 work/cs04/build.py · work/shorts_kit.py 원조 좌표 그대로.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from shorts_assembler import clean_text  # noqa: E402  (2026-12-24 FT — 공통 글자 틀 헬퍼)

W, H = 1080, 1920

CARD = 940
CARD_X = 70
CARD_Y = 270
BADGE_Y = 92
FOOTER_Y = 1256
CAP_BOTTOM = 1570
CAP_L = CARD_X            # 2026-12-24 ALIGN — 자막박스 좌우 = 카드 박스 좌우(같은 폭)
CAP_R = CARD_X + CARD
CAP_SIZE = 84
CAP_MIN = 54
PHOTO_PAD = 18

BG_TOP = (10, 18, 34)
BG_BOTTOM = (3, 5, 14)
GLOW = (64, 52, 24)
CARD_FILL = (250, 250, 252)
AMBER = (226, 138, 18)
AMBER_L = (255, 206, 60)
YELLOW = (255, 219, 62)

EMOJI_FONTS = ("C:/Windows/Fonts/seguiemj.ttf", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")


def comma_bg(w, h):
    """세로 그라데이션(10,18,34 → 3,5,14) + 골드 글로우(64,52,24, glow_y 0.34) + 하단 55%부터 어둡게(최대 150)."""
    bg = Image.new("RGB", (w, h), BG_TOP)
    dr = ImageDraw.Draw(bg)
    for y in range(h):
        t = y / max(h - 1, 1)
        c = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
        dr.line([(0, y), (w, y)], fill=c)
    g = Image.new("RGB", (w, h), GLOW)
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    cx, cy = w // 2, int(h * 0.34)
    r = int(w * 1.0)
    md.ellipse([cx - r, cy - r, cx + r, cy + r], fill=90)
    mask = mask.filter(ImageFilter.GaussianBlur(160))
    bg = Image.composite(g, bg, mask.point(lambda v: int(v * 0.55)))
    grad = Image.new("L", (1, h))
    for y in range(h):
        v = 0 if y < h * 0.55 else int(120 * ((y - h * 0.55) / (h * 0.45)) ** 1.2)
        grad.putpixel((0, y), min(v, 150))
    bg = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), bg, grad.resize((w, h)))
    return bg


def split_cues(text):
    """2줄 자막 text → 줄 목록(공백 줄 제거, 최대 2줄)."""
    return [ln.strip() for ln in str(text or "").split("\n") if ln.strip()][:2]


def comma_cues(scene, start, length):
    """SRT 2큐 분할 — 장면 1개 → [(start+0.02, mid, line1), (mid, end-0.05, line2)], mid = start + length*0.52.
    1줄 text 는 1큐 [(start, start+length, line)]."""
    text = scene.get("text") if isinstance(scene, dict) else getattr(scene, "text", "")
    lines = split_cues(text)
    if not lines:
        return []
    end = float(start) + float(length)
    if len(lines) == 1:
        return [(float(start), end, lines[0])]
    mid = float(start) + float(length) * 0.52
    return [(float(start) + 0.02, mid, lines[0]), (mid, end - 0.05, lines[1])]


def _emoji_path():
    for p in EMOJI_FONTS:
        if os.path.isfile(p):
            return p
    return ""


def _draw_emoji(img, ch, cx, cy, size=56):
    fp = _emoji_path()
    if not fp:
        return False
    try:
        f = ImageFont.truetype(fp, 109)
        tmp = Image.new("RGBA", (190, 190), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((12, 12), ch, font=f, embedded_color=True)
        bbox = tmp.getbbox()
        if not bbox:
            return False
        tmp = tmp.crop(bbox).resize((size, size), Image.LANCZOS)
        img.alpha_composite(tmp, (int(cx), int(cy)))
        return True
    except Exception:
        return False


# ============================================================ 자동 폰트 축소 fit-to-box (2026-12-24 AF)
# 박스 이름 → (기본 글자 크기 px, 최소 하한 px). 이 표 한 곳만 바꾸면 모든 박스에 함께 적용된다.
FIT_BOX = {
    "badge_label": (46, 22),          # 상단 배지 라벨 — 폭 w-120(-이모지 자리 130)
    "badge_sub": (32, 22),            # 상단 배지 sub — 폭 w-80
    "head": (52, 22),                 # 카드 헤더 — 폭 pw-40 (864)
    "pill": (30, 20),                 # 구간 pill · 빨간 아쉬운 점 pill — 우측 여백(1010)까지 - 36
    "chip": (36, 24),                 # ④ CTA 칩 — 폭 CARD-80 (860)
    "caption": (CAP_SIZE, CAP_MIN),   # 노란 테두리 자막박스 — 폭 (CAP_R-CAP_L)-56 · 두 줄 공통 크기
    "footer": (24, 18),               # 고정 푸터 2줄 — 폭 w-120 (960)
}
FIT_STEP = 2


def _fit_cut_words(text, font, max_w, dr):
    """하한에서도 박스 폭을 넘칠 때만 쓰는 어절 경계 절단 — 뒷어절부터 떼고, 한 어절이 통째로 넘치면 그 어절만 글자로 자른다."""
    t = str(text or "").strip()
    if not t or dr.textlength(t, font=font) <= max_w:
        return t
    words = t.split()
    while len(words) > 1 and dr.textlength(" ".join(words), font=font) > max_w:
        words.pop()
    out = " ".join(words)
    if dr.textlength(out, font=font) <= max_w:
        return out
    piece = ""
    for ch in out:
        if piece and dr.textlength(piece + ch, font=font) > max_w:
            break
        piece += ch
    return piece


def fit_to_box(text, max_w, font_path, box, dr=None, start=None):
    """공통 fit-to-box — 모든 박스(배지·헤더·pill·칩·자막박스·푸터)가 이 함수 하나를 거친다.
    ① FIT_BOX[box] 기본 크기(start 로 덮어쓰기 가능)에서 FIT_STEP 씩 하한까지 줄이며 박스 폭(max_w)에 맞춘다.
    ② 하한에서도 넘칠 때만 _fit_cut_words 로 어절 경계 절단(넘침 0 · 단어 중간 잘림 0).
    text 는 str(한 줄) 또는 list[str](여러 줄 — 한 크기를 같이 쓰고 넘치는 줄만 자른다). 반환: (text, size, font)."""
    is_list = isinstance(text, (list, tuple))
    items = [clean_text(str(t or "").strip()) for t in (text if is_list else [text])]
    hi, lo = FIT_BOX[box]
    if start is not None:
        hi = int(start)
    if dr is None:
        dr = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    size = hi
    while size > lo:
        font = ImageFont.truetype(font_path, size)
        if max((dr.textlength(t, font=font) for t in items), default=0) <= max_w:
            break
        size = max(lo, size - FIT_STEP)
    font = ImageFont.truetype(font_path, size)
    fitted = [t if dr.textlength(t, font=font) <= max_w else _fit_cut_words(t, font, max_w, dr) for t in items]
    return (fitted if is_list else fitted[0]), size, font


def draw_badge(img, label, sub, emoji, font_path):
    """상단 앰버 배지 캡슐 — y=92 · 높이 104 · radius 34 · fill (13,24,52,240) · 테두리 #FFCE3C 3px.
    라벨 fit-to-box(FIT_BOX['badge_label'] 46→22px) + (이모지 폰트 있으면) 이모지 56px + sub fit-to-box(32→22px) at y+104+18."""
    w, h = img.size
    dr = ImageDraw.Draw(img)
    label = clean_text(str(label or "").strip())
    sub = clean_text(str(sub or "").strip())
    emoji = str(emoji or "").strip()
    has_emoji = bool(emoji) and bool(_emoji_path())
    label, size, f = fit_to_box(label, w - 120 - ((60 + 56 + 14) if has_emoji else 0), font_path, "badge_label", dr)
    t_w = dr.textlength(label, font=f)
    es = 56 if has_emoji else 0
    gap = 16 if has_emoji else 0
    pad_l, pad_r = 44, 46
    bw = int(pad_l + es + gap + t_w + pad_r)
    bh = 104
    bx = (w - bw) // 2
    by = BADGE_Y
    pill = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(pill).rounded_rectangle([bx, by, bx + bw, by + bh], radius=34,
                                           fill=(13, 24, 52, 240), outline=AMBER_L + (235,), width=3)
    img.alpha_composite(pill)
    if has_emoji:
        _draw_emoji(img, emoji, bx + pad_l, by + (bh - es) // 2, es)
    dr = ImageDraw.Draw(img)
    tx = bx + pad_l + (es + gap if has_emoji else 0)
    dr.text((tx, by + (bh - int(size * 1.36)) // 2), label, font=f, fill=(255, 255, 255))
    if sub:
        sub, ssize, sf = fit_to_box(sub, w - 80, font_path, "badge_sub", dr)
        sw = dr.textlength(sub, font=sf)
        dr.text(((w - sw) / 2, by + bh + 18), sub, font=sf, fill=(198, 210, 232))
    return by + bh


def _photo_window(path, w, h):
    """카드 사진 창 — pad_full 장면 이미지를 창에 'contain' 하고 빈 곳은 같은 이미지 blur 30 cover 로 채운다(확대 크롭 0)."""
    src = Image.open(path).convert("RGB")
    sw, sh = src.size
    scale = max(w / max(sw, 1), h / max(sh, 1))
    bg = src.resize((max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))), Image.LANCZOS)
    left = max(0, (bg.size[0] - w) // 2)
    top = max(0, (bg.size[1] - h) // 2)
    bg = bg.crop((left, top, left + w, top + h)).filter(ImageFilter.GaussianBlur(30))
    cscale = min(w / max(sw, 1), h / max(sh, 1))
    fg = src.resize((max(1, int(round(sw * cscale))), max(1, int(round(sh * cscale)))), Image.LANCZOS)
    out = bg.copy()
    out.paste(fg, ((w - fg.size[0]) // 2, (h - fg.size[1]) // 2))
    return out


def _draw_pill(img, text, xy, font_path, kind="tag", size=30):
    """구간 오버레이 pill — 높이 46 · radius 23 · fit-to-box(FIT_BOX['pill'] 30→20px · size 인자는 시작 크기). kind='warn' 이면 빨간 경고 pill."""
    text = clean_text(text)
    w, h = img.size
    dr = ImageDraw.Draw(img)
    x, y = xy
    max_w = (CARD_X + CARD - 28) - x
    text, size, f = fit_to_box(text, max_w - 36, font_path, "pill", dr, start=size)
    tw = dr.textlength(text, font=f)
    pw = int(tw) + 36
    ph = 46
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(layer)
    if kind == "warn":
        d2.rounded_rectangle([x, y, x + pw, y + ph], radius=23, fill=(96, 20, 20, 220), outline=(206, 66, 60, 235), width=3)
        fg = (255, 240, 240)
    else:
        d2.rounded_rectangle([x, y, x + pw, y + ph], radius=23, fill=(8, 14, 30, 220), outline=AMBER_L + (235,), width=3)
        fg = (255, 255, 255)
    img.alpha_composite(layer)
    dr = ImageDraw.Draw(img)
    dr.text((x + 18, y + (ph - int(size * 1.30)) // 2), text, font=f, fill=fg)
    return x + pw


def draw_card(img, scene_img, idx, scene, cta, font_path):
    """흰 카드 940×940 + 사진 창(904×904, radius 24) + head 스크림(52px) + 구간 pill + ④ CTA 칩.
    구간 판정은 idx(0..3): 0=훅(deal pill) · 1=특징(sub pill) · 2=경고(빨간 ⚠ pill) · 3=CTA(칩)."""
    scene = scene or {}
    cta = cta or {}
    w, h = img.size
    box = [CARD_X, CARD_Y, CARD_X + CARD, CARD_Y + CARD]
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([box[0] - 10, box[1] - 10, box[2] + 10, box[3] + 10], radius=36, fill=(0, 0, 0, 175))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=36, fill=CARD_FILL + (255,), outline=(255, 255, 255, 60), width=4)
    img.alpha_composite(layer)

    px0, py0 = CARD_X + PHOTO_PAD, CARD_Y + PHOTO_PAD
    pw = CARD - PHOTO_PAD * 2
    window = None
    try:
        if scene_img and Path(str(scene_img)).is_file():
            window = _photo_window(str(scene_img), pw, pw)
    except Exception:
        window = None
    if window is None:
        window = Image.new("RGB", (pw, pw), (226, 230, 238))
    mask = Image.new("L", (pw, pw), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, pw - 1, pw - 1], radius=24, fill=255)
    img.paste(window, (px0, py0), mask)

    head = clean_text(str(scene.get("head") or "").strip())
    if head:
        scrim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(scrim).rounded_rectangle([px0, py0, px0 + pw, py0 + 142], radius=24, fill=(6, 12, 28, 185))
        img.alpha_composite(scrim)
        dr = ImageDraw.Draw(img)
        head, _hsize, f = fit_to_box(head, pw - 40, font_path, "head", dr)
        dr.text((px0 + pw // 2, py0 + 71), head, font=f, fill=(255, 255, 255), anchor="mm",
                stroke_width=3, stroke_fill=(0, 0, 0))

    pill_text, pill_kind = "", "tag"
    if idx == 0:
        if str(scene.get("deal") or "").strip():
            pill_text = str(scene.get("deal")).strip()
    elif idx == 1:
        if str(scene.get("sub") or "").strip():
            pill_text = str(scene.get("sub")).strip()
    elif idx == 2:
        lines = split_cues(scene.get("text") or "")
        warn = str(scene.get("sub") or "").strip() or (lines[1] if len(lines) > 1 else "")
        pill_text, pill_kind = "! " + (warn or "딱 하나 아쉬운 점"), "warn"   # 2026-12-24 FT — ⚠ 는 Malgun Gothic 에서 □ 로 깨짐
    if pill_text:
        _draw_pill(img, pill_text, (108, 448), font_path, kind=pill_kind)

    if idx == 3:
        chip = clean_text(str(cta.get("chip") or cta.get("label") or "").strip())
        if chip:
            dr = ImageDraw.Draw(img)
            chip, _csize, f = fit_to_box(chip, CARD - 80, font_path, "chip", dr)
            cw = dr.textlength(chip, font=f) + 56
            cx = (w - cw) / 2
            cy = 1110
            chip_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(chip_layer).rounded_rectangle([cx, cy, cx + cw, cy + 76], radius=38,
                                                         fill=(255, 246, 226, 240), outline=AMBER + (255,), width=3)
            img.alpha_composite(chip_layer)
            dr = ImageDraw.Draw(img)
            dr.text((cx + 28, cy + 16), chip, font=f, fill=(168, 92, 6))
    return img


def draw_caption_box(img, lines, font_path):
    """노란 테두리 자막박스 — x 70~1010(폭 940 · 카드 박스와 같은 좌우 폭) · bottom 1570 · radius 32 · fill (6,12,28,232) · outline (255,219,62,220) 3px.
    2줄: 1줄 흰색 / 2줄 노랑 · fit-to-box(FIT_BOX['caption'] 84→54px · 두 줄 공통 크기) · 줄높이 size*1.22 · 안쪽 여백 44 · 검정 3px 외곽선."""
    lines = [clean_text(str(l).strip()) for l in (lines or []) if str(l).strip()][:2]
    if not lines:
        return 0, 0
    w, h = img.size
    dr = ImageDraw.Draw(img)
    width = CAP_R - CAP_L
    lines, size, f = fit_to_box(lines, width - 56, font_path, "caption", dr)
    lh = int(size * 1.22)
    inner = lh * len(lines) + 44
    box_top = CAP_BOTTOM - inner
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([CAP_L, box_top, CAP_R, CAP_BOTTOM], radius=32,
                                            fill=(6, 12, 28, 232), outline=(255, 219, 62, 220), width=3)
    img.alpha_composite(layer)
    dr = ImageDraw.Draw(img)
    y = box_top + 22
    for i, ln in enumerate(lines):
        col = (255, 255, 255) if i == 0 else YELLOW
        tw = dr.textlength(ln, font=f)
        x = (CAP_L + CAP_R) / 2 - tw / 2
        for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 3)):
            dr.text((x + dx, y + dy), ln, font=f, fill=(0, 0, 0))
        dr.text((x, y), ln, font=f, fill=col)
        y += lh
    return box_top, size


def draw_footer(img, footer, font_path):
    """고정 푸터 2줄 — y=1256 · fit-to-box(FIT_BOX['footer'] 24→18px) · 줄간 32: 정보 출처 (150,162,186) / 채널명 (110,124,150)."""
    w, h = img.size
    dr = ImageDraw.Draw(img)
    footer = footer or {}
    rows = [(clean_text(str(footer.get("source") or "")), (150, 162, 186)),
            (clean_text(str(footer.get("channel") or "")), (110, 124, 150))]
    fitted, _fsize, f = fit_to_box([t for t, _c in rows], w - 120, font_path, "footer", dr)
    for i, ((_t, c), t) in enumerate(zip(rows, fitted)):
        if not t:
            continue
        tw = dr.textlength(t, font=f)
        dr.text(((w - tw) / 2, FOOTER_Y + i * 32), t, font=f, fill=c)


def comma_frame(photo_path, idx, scene, footer, cta, font_path):
    """장면 1개 → 쉼표 전용 프레임(RGB 1080×1920). badge/sub/head/deal 은 scene 에서 읽고 없으면 기본값."""
    scene = scene or {}
    cta = cta or {}
    lines = split_cues(scene.get("text") or "")
    img = comma_bg(W, H).convert("RGBA")
    if idx == 2:
        badge_label, badge_sub, emoji = "딱 하나 아쉬운 점", str(scene.get("sub") or ""), "⚠️"
    elif idx == 3:
        badge_label, badge_sub, emoji = str(cta.get("label") or "프로필 링크"), str(cta.get("sub") or ""), "👇"
    elif idx == 1:
        badge_label, badge_sub, emoji = str(scene.get("badge") or "특징"), str(scene.get("sub") or ""), ""
    else:
        badge_label = str(scene.get("badge") or "가격·개수")
        badge_sub = str(scene.get("sub") or (lines[0] if lines else ""))
        emoji = ""
    draw_badge(img, badge_label, badge_sub, emoji, font_path)
    draw_card(img, photo_path, idx, scene, cta, font_path)
    draw_footer(img, footer, font_path)
    draw_caption_box(img, lines, font_path)
    return img.convert("RGB")


def layout_check():
    """자막·푸터·카드가 안전영역을 지키는지 수치로 확인(겹침 assert)."""
    cap_top_min = CAP_BOTTOM - (int(CAP_SIZE * 1.22) * 2 + 44)
    assert CAP_BOTTOM <= 1600, "자막 하단이 안전영역(1600) 침범"
    assert CAP_L == CARD_X and CAP_R == CARD_X + CARD, "자막박스 좌우가 카드 박스와 다름(같은 폭이어야 함)"
    assert 0 < CAP_L and CAP_R <= W - CARD_X, "자막박스가 화면 여백(70)을 넘음"
    assert cap_top_min > CARD_Y + CARD + 40, "자막이 카드와 겹침"
    assert FOOTER_Y + 60 < cap_top_min, "푸터가 자막과 겹침"
    assert FOOTER_Y > CARD_Y + CARD, "푸터가 카드와 겹침"
    return {"cap_top_min": cap_top_min, "card_bottom": CARD_Y + CARD, "footer": FOOTER_Y,
            "cap_bottom": CAP_BOTTOM, "cap_right": CAP_R, "card": CARD, "card_x": CARD_X, "card_y": CARD_Y,
            "badge_y": BADGE_Y, "cap_l": CAP_L, "cap_size": CAP_SIZE, "cap_min": CAP_MIN, "photo_pad": PHOTO_PAD}
