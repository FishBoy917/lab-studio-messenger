# -*- coding: utf-8 -*-
"""comma_shorts_layout.py — 쉼표 2채널(쉼표의자리·쉼표 직구템) 풀블리드 레이아웃 렌더러 (2026-12-30 SZ)

역할: scripts/shorts_assembler.py 가 대본 JSON 의 style == "comma" 일 때만 import 해서 장면 프레임(1080×1920)을 그린다.
구성(2026-12-30 SZ — 대표님 "상단이 잘리고 하단의 공백이 너무 많은데" · "여백 없이 꽉 채우는게 상품 노출에 더 도움이" · "하단의 박스가 필요해요?"):
  · 배경 = 상품 사진을 화면 가장자리까지 꽉 채워 흐리게 깐 풀블리드 앰비언트(흰 카드·70px 액자·측면 여백 없음)
  · 상품 사진 = YouTube Shorts 그리드(2:3 중앙 크롭 = 1080×1620 · 상·하 150px 잘림) 세이프존(y 150~1770) 안
    'contain' 최대 크기(가로 1080 꽉 · 상품 전체 보임 · 확대 크롭 0) — 위/아래 44px 페더로 블러 배경에 이음
  · 상단 앰버 배지 캡슐 y=170(그리드 잘림선 150 아래 → 그리드에서 잘림 0) — 2027-01-02: 캡슐 아래 흐린 작은 sub 줄 제거(배지 캡슐만)
  · 사진 위 오버레이 — head(흰 글씨·검정 외곽선) y=436 · 구간 pill(①deal·②sub·③빨간 경고) (44, 512) · ④ CTA 칩 y=1392
    (2027-01-02: head 가 그 장면 자막과 같은 말을 반복하면 head 를 그리지 않고 pill 을 head 자리 y=413 으로 올린다 — head_repeats_caption)
  · 하단 = 얇은 반투명 검정 그라데이션 음영 위 큰 2줄 자막(1줄 흰색 · 2줄 앰버 #FFDB3E · 검정 외곽선 + 그림자) — 흰/크림 자막박스 제거
  · 최하단 고정 푸터 1줄(정보 출처 · 채널명) y=1716 — 그리드 세이프존(1770) 안
주요 함수: comma_bg · split_cues · head_repeats_caption · draw_badge · draw_card · draw_caption_box · draw_footer · comma_frame ·
          layout_check · comma_cues(SRT 2큐 분할)
연결: shorts_assembler.render_frames(style=comma) · write_srt(comma=True) · mw_a1_producer.render_video(script_json)
      — 좌표의 뿌리는 옛 work/cs04/build.py · work/shorts_kit.py 원조 좌표(배지·pill·칩·푸터 2줄)이고,
        2026-12-30 SZ 에서 흰 카드·자막박스·푸터 밴드를 걷어 내고 풀블리드 + 그리드 세이프존으로 옮겼다.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from shorts_assembler import clean_text  # noqa: E402  (2026-12-24 FT — 공통 글자 틀 헬퍼)

W, H = 1080, 1920

# 2026-12-30 SZ — YouTube Shorts 그리드(2:3 중앙 크롭) 세이프존: 9:16 프레임(1080×1920)을 가운데 2:3(1080×1620)으로
# 자르면 위·아래 150px 씩 잘린다. 배지·자막·푸터는 모두 이 안(y 150~1770)에 둔다.
GRID_SAFE_TOP = 150
GRID_SAFE_BOTTOM = 1770
BADGE_Y = 170             # 상단 앰버 배지 캡슐 상단 — 세이프존 150 아래(그리드 잘림 0) · 높이 104
BADGE_H = 104
HEAD_Y = 436              # 사진 위 head 문구 중심(anchor mm)
PILL_X = 44               # 구간 pill 좌측 — 자막 좌우 기준선(CAP_L)과 같은 44
PILL_Y = 512
PILL_Y_HEAD = HEAD_Y - 23  # 2027-01-02 — head 를 빼는 컷에서 구간 pill 을 올리는 y(413 · pill 높이 46 의 절반 23 을 빼 head 중심 436 에 맞춤)
CHIP_Y = 1392             # ④ CTA 칩 상단 · 높이 76
CAP_BOTTOM = 1700         # 2줄 자막 하단 기준선 — 그리드 세이프존(1770) 안
CAP_L = 44
CAP_R = W - 44            # 1036
CAP_SIZE = 84
CAP_MIN = 54
FOOTER_Y = 1716           # 고정 푸터 1줄 상단 — 세이프존(1770) 안
PHOTO_FEATHER = 44        # 풀블리드 사진 위·아래 페더(px) — 흐린 배경에 자연스럽게 이음

BG_TOP = (10, 18, 34)
BG_BOTTOM = (3, 5, 14)
GLOW = (64, 52, 24)
AMBER = (226, 138, 18)
AMBER_L = (255, 206, 60)
YELLOW = (255, 219, 62)

EMOJI_FONTS = ("C:/Windows/Fonts/seguiemj.ttf", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")


def _grad(img, stops):
    """세로 가독 음영(검정 반투명) — stops=[(y, alpha), ...] (y 오름차순 · alpha 0~255). 2026-12-30 SZ."""
    w, h = img.size
    col = Image.new("L", (1, h), 0)
    px = col.load()
    si = 0
    last = len(stops) - 1
    for y in range(h):
        while si < last - 1 and y > stops[si + 1][0]:
            si += 1
        y0, a0 = stops[si]
        y1, a1 = stops[min(si + 1, last)]
        if y <= y0:
            a = a0
        elif y >= y1:
            a = a1
        else:
            a = int(round(a0 + (a1 - a0) * (y - y0) / max(1, y1 - y0)))
        px[0, y] = max(0, min(255, a))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.putalpha(col.resize((w, h)))
    img.alpha_composite(layer)


def comma_bg(w, h, photo_path=None):
    """풀블리드 배경 — 2026-12-30 SZ: 상품 사진을 화면 가장자리까지 꽉 채워(cover) 크게 흐리게 깐 앰비언트 배경.
    카드·액자·측면 여백 없음(전체 1080×1920) · 어둡게 블렌드 0.30(밝은 상품 사진도 글자 대비 확보).
    사진이 없거나 실패하면 기존 다크네이비 그라데이션(10,18,34 → 3,5,14) + 골드 글로우(glow_y 0.34) + 하단 55%부터 어둡게(최대 150)."""
    if photo_path:
        try:
            src = Image.open(str(photo_path)).convert("RGB")
            sw, sh = src.size
            if sw > 0 and sh > 0:
                qw, qh = max(1, w // 4), max(1, h // 4)          # 1/4 크기에서 흐리게 → 가볍고 고른 블러
                sc = max(qw / sw, qh / sh)
                bgp = src.resize((max(qw, int(round(sw * sc))), max(qh, int(round(sh * sc)))), Image.LANCZOS)
                left = max(0, (bgp.size[0] - qw) // 2)
                top = max(0, (bgp.size[1] - qh) // 2)
                bgp = bgp.crop((left, top, left + qw, top + qh)).filter(ImageFilter.GaussianBlur(14)).resize((w, h), Image.LANCZOS)
                return Image.blend(bgp, Image.new("RGB", (w, h), BG_TOP), 0.30)
        except Exception:
            pass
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


def _cmp_key(text):
    """중복 비교 키 — 한글·영숫자만 남기고 소문자(공백·문장부호·기호 무시). 2027-01-02."""
    return re.sub(r"[^0-9a-z가-힣]", "", str(text or "").lower())


def _bigrams(key):
    """두 글자 묶음 집합 — 짧은 문구의 비슷한 정도를 잴 때 쓴다."""
    return {key[i:i + 2] for i in range(len(key) - 1)} if len(key) > 1 else set()


HEAD_DUP_RATIO = 0.60     # head 두 글자 묶음이 자막 두 글자 묶음에 이미 있는 비율이 이 이상이면 같은 말을 반복한 것으로 본다


def head_repeats_caption(head, lines):
    """head 가 그 장면 자막(lines)의 말을 그대로·비슷하게 반복하면 True — 위·아래 같은 문구를 두 번 그리지 않는다(2027-01-02).
    ① 공백·문장부호를 뺀 키가 같거나 한쪽이 다른 쪽을 담으면 중복 ② 아니면 head 두 글자 묶음 중 자막 두 줄의 두 글자 묶음 합집합에
    이미 있는 비율이 HEAD_DUP_RATIO(0.60) 이상이면 중복. 자막이 비었으면 False(비교 대상 없음)."""
    hk = _cmp_key(head)
    if not hk:
        return False
    keys = [_cmp_key(x) for x in (lines or []) if _cmp_key(x)]
    if not keys:
        return False
    for k in keys:
        if hk == k or hk in k or k in hk:
            return True
    hb = _bigrams(hk)
    if not hb:
        return False
    cap = set()
    for k in keys:
        cap |= _bigrams(k)
    return (len(hb & cap) / len(hb)) >= HEAD_DUP_RATIO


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
    "head": (52, 22),                 # 사진 위 head — 폭 w-120 (960)
    "pill": (30, 20),                 # 구간 pill · 빨간 아쉬운 점 pill — 우측 여백(1036)까지 - 36
    "chip": (36, 24),                 # ④ CTA 칩 — 폭 w-160 (920)
    "caption": (CAP_SIZE, CAP_MIN),   # 하단 큰 자막 — 폭 (CAP_R-CAP_L)-56 (936) · 두 줄 공통 크기
    "footer": (24, 18),               # 고정 푸터 1줄 — 폭 w-100 (980)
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
    """공통 fit-to-box — 모든 박스(배지·head·pill·칩·자막·푸터)가 이 함수 하나를 거친다.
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


def draw_badge(img, label, emoji, font_path):
    """상단 앰버 배지 캡슐 — y=170(그리드 잘림선 150 아래 → 잘림 0) · 높이 104 · radius 34 · fill (13,24,52,240) · 테두리 #FFCE3C 3px.
    라벨 fit-to-box(FIT_BOX['badge_label'] 46→22px) + (이모지 폰트 있으면) 이모지 56px.
    2027-01-02: 캡슐 아래 흐린 작은 sub 줄(32px 연회색·밝은 사진 위 가독 0·pill 과 중복) 제거 — sub 인자 삭제."""
    w, h = img.size
    dr = ImageDraw.Draw(img)
    label = clean_text(str(label or "").strip())
    emoji = str(emoji or "").strip()
    has_emoji = bool(emoji) and bool(_emoji_path())
    label, size, f = fit_to_box(label, w - 120 - ((60 + 56 + 14) if has_emoji else 0), font_path, "badge_label", dr)
    t_w = dr.textlength(label, font=f)
    es = 56 if has_emoji else 0
    gap = 16 if has_emoji else 0
    pad_l, pad_r = 44, 46
    bw = int(pad_l + es + gap + t_w + pad_r)
    bh = BADGE_H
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
    return by + bh


def _photo_window(path, w, h):
    """풀블리드 상품 사진 — 그리드 세이프존(0,150)~(1080,1770) 안 'contain' 최대 크기(가로 1080 꽉 · 상품 전체 보임 · 확대 크롭 0).
    위/아래 PHOTO_FEATHER(44px) 페더로 흐린 배경에 자연스럽게 이음. 반환: 전체 크기 RGBA 레이어."""
    src = Image.open(path).convert("RGB")
    sw, sh = src.size
    bw, bh = w, GRID_SAFE_BOTTOM - GRID_SAFE_TOP
    sc = min(bw / max(sw, 1), bh / max(sh, 1))
    dw, dh = max(1, int(round(sw * sc))), max(1, int(round(sh * sc)))
    x = (w - dw) // 2
    y = GRID_SAFE_TOP + (bh - dh) // 2
    fg = src.resize((dw, dh), Image.LANCZOS)
    feather = min(PHOTO_FEATHER, max(8, dh // 12))
    mask = Image.new("L", (dw, dh), 255)
    md = ImageDraw.Draw(mask)
    for i in range(feather):
        a = int(255 * (i + 1) / (feather + 1))
        md.line([(0, i), (dw, i)], fill=a)
        md.line([(0, dh - 1 - i), (dw, dh - 1 - i)], fill=a)
    fg.putalpha(mask)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.paste(fg, (x, y))
    return layer


def _draw_pill(img, text, xy, font_path, kind="tag", size=30):
    """구간 오버레이 pill — 높이 46 · radius 23 · fit-to-box(FIT_BOX['pill'] 30→20px · size 인자는 시작 크기). kind='warn' 이면 빨간 경고 pill."""
    text = clean_text(text)
    w, h = img.size
    dr = ImageDraw.Draw(img)
    x, y = xy
    max_w = CAP_R - x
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


def _badge_of(idx, scene, cta):
    """구간별 상단 배지 (label, emoji) — comma_frame·comma_overlay 공용(2027-01-02 FLOW)."""
    scene = scene or {}
    cta = cta or {}
    if idx == 2:
        return "딱 하나 아쉬운 점", "⚠️"
    if idx == 3:
        return str(cta.get("label") or "프로필 링크"), "👇"
    if idx == 1:
        return str(scene.get("badge") or "특징"), ""
    return str(scene.get("badge") or "가격·개수"), ""


def draw_card(img, scene_img, idx, scene, cta, font_path, badge_label=""):
    """풀블리드 상품 사진 + 가독 그라데이션 + 오버레이(head·구간 pill·④ CTA 칩) — 2026-12-30 SZ.
    흰 카드(940×996)·그림자·라운드 액자 제거: 사진은 그리드 세이프존 안 contain 최대 크기(가로 1080 꽉 · 상품 전체 보임 · 확대 크롭 0).
    위·아래 얇은 반투명 검정 그라데이션(배지·head / 자막·푸터 자리만) · head 흰 글씨·검정 외곽선 (540, 436) 중앙 ·
    pill (44, 512) · ④ CTA 칩 y=1392 중앙. 구간 판정은 idx(0..3): 0=훅(deal pill) · 1=특징(sub pill) · 2=경고(빨간 ! pill) · 3=CTA(칩).
    2027-01-02: head 가 그 장면 자막과 같은 말을 반복하면(head_repeats_caption) head 를 그리지 않고 구간 pill 을 head 자리(PILL_Y_HEAD 413)로 올린다.
    2027-01-02(v1.1): 비교 대상을 자막 두 줄 + 상단 배지 라벨 + ④ CTA 칩까지 늘린다 — 4컷 head '프로필 링크 허브' == 칩 같은 위·아래 중복 차단."""
    scene = scene or {}
    cta = cta or {}
    w, h = img.size
    window = None
    try:
        if scene_img and Path(str(scene_img)).is_file():
            window = _photo_window(str(scene_img), w, h)
    except Exception:
        window = None
    if window is not None:
        img.alpha_composite(window)
    return _draw_overlays(img, idx, scene, cta, font_path, badge_label)


def _draw_overlays(img, idx, scene, cta, font_path, badge_label=""):
    """사진 없이 그리는 오버레이 — 가독 그라데이션 + head·구간 pill·④ CTA 칩(투명 캔버스 위에도 그대로 그린다 · 2027-01-02 FLOW 클립 씬)."""
    scene = scene or {}
    cta = cta or {}
    w, h = img.size
    # 얇은 가독 음영 — 위(배지·head)는 옅게, 아래(자막·푸터)는 진하게. 사진·클립은 그대로 보인다.
    _grad(img, [(0, 110), (GRID_SAFE_TOP, 85), (430, 0), (1180, 0), (1500, 150), (1700, 222), (h, 232)])

    lines = split_cues(scene.get("text") or "")
    # 2027-01-02(v1.1) — 위 문구(head·pill)의 중복 비교 대상 = 자막 두 줄 + 상단 배지 라벨 + ④ CTA 칩(4컷 head '프로필 링크 허브' == 칩 차단)
    chip_ref = clean_text(str(cta.get("chip") or cta.get("label") or "").strip()) if idx == 3 else ""
    dup_refs = list(lines) + [x for x in (badge_label, chip_ref) if str(x or "").strip()]
    head = clean_text(str(scene.get("head") or "").strip())
    head_shown = bool(head) and not head_repeats_caption(head, dup_refs)   # 2027-01-02 — 자막·배지·칩과 같은 말이면 head 를 그리지 않는다
    if head_shown:
        dr = ImageDraw.Draw(img)
        head, _hsize, f = fit_to_box(head, w - 120, font_path, "head", dr)
        dr.text((w // 2, HEAD_Y), head, font=f, fill=(255, 255, 255), anchor="mm",
                stroke_width=4, stroke_fill=(0, 0, 0))

    pill_text, pill_kind = "", "tag"
    if idx == 0:
        if str(scene.get("deal") or "").strip():
            pill_text = str(scene.get("deal")).strip()
    elif idx == 1:
        if str(scene.get("sub") or "").strip():
            pill_text = str(scene.get("sub")).strip()
    elif idx == 2:
        warn = str(scene.get("sub") or "").strip() or (lines[1] if len(lines) > 1 else "")
        pill_text, pill_kind = "! " + (warn or "딱 하나 아쉬운 점"), "warn"   # 2026-12-24 FT — ⚠ 는 Malgun Gothic 에서 □ 로 깨짐
    # 2027-01-02 — 구간 pill 도 자막과 같은 말이면 그리지 않는다(예 ③컷 warn pill == 자막 2줄). 붙은 "! " 표식은 뺀 본문으로 비교
    pill_shown = bool(pill_text) and not head_repeats_caption(pill_text[1:].strip() if pill_text.startswith("!") else pill_text, dup_refs)
    if pill_shown:
        # head 를 뺐으면 빈 head 자리가 허전하지 않게 구간 pill 을 head 자리(PILL_Y_HEAD)로 올린다
        _draw_pill(img, pill_text, (PILL_X, PILL_Y if head_shown else PILL_Y_HEAD), font_path, kind=pill_kind)

    if idx == 3:
        chip = chip_ref
        if chip:
            dr = ImageDraw.Draw(img)
            chip, _csize, f = fit_to_box(chip, w - 160, font_path, "chip", dr)
            cw = dr.textlength(chip, font=f) + 56
            cx = (w - cw) / 2
            cy = CHIP_Y
            chip_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(chip_layer).rounded_rectangle([cx, cy, cx + cw, cy + 76], radius=38,
                                                         fill=(255, 246, 226, 240), outline=AMBER + (255,), width=3)
            img.alpha_composite(chip_layer)
            dr = ImageDraw.Draw(img)
            dr.text((cx + 28, cy + 16), chip, font=f, fill=(168, 92, 6))
    return img


def draw_caption_box(img, lines, font_path):
    """하단 큰 자막 — 2026-12-30 SZ: 흰/크림 자막박스 제거 → 얇은 반투명 음영 위 또렷한 2줄 자막.
    1줄 흰색 (255,255,255) · 2줄 앰버 #FFDB3E (255,219,62) · 검정 외곽선 8px + 그림자 ·
    fit-to-box(FIT_BOX['caption'] 84→54px · 두 줄 공통 크기) · 좌우 CAP_L 44 ~ CAP_R 1036(폭 992 · 글자 한계 936) ·
    하단 기준선 CAP_BOTTOM 1700(그리드 세이프존 1770 안) · 줄높이 size*1.22 · 가운데 정렬. 반환 (상단 y, 글자 크기)."""
    lines = [clean_text(str(l).strip()) for l in (lines or []) if str(l).strip()][:2]
    if not lines:
        return 0, 0
    dr = ImageDraw.Draw(img)
    width = CAP_R - CAP_L
    lines, size, f = fit_to_box(lines, width - 56, font_path, "caption", dr)
    lh = int(size * 1.22)
    top = CAP_BOTTOM - lh * len(lines)
    stroke = max(4, int(round(size * 0.10)))            # 84px → 8px
    y = top
    for i, ln in enumerate(lines):
        col = (255, 255, 255) if i == 0 else YELLOW
        tw = dr.textlength(ln, font=f)
        x = (CAP_L + CAP_R) / 2 - tw / 2
        dr.text((x, y + 5), ln, font=f, fill=(0, 0, 0), stroke_width=stroke + 3, stroke_fill=(0, 0, 0))   # 그림자
        dr.text((x, y), ln, font=f, fill=col, stroke_width=stroke, stroke_fill=(0, 0, 0))
        y += lh
    return top, size


def draw_footer(img, footer, font_path):
    """고정 푸터 1줄 — y=1716(그리드 세이프존 1770 안) · 밝은 회백 글씨 (236,240,248) + 검정 외곽선 2px · 밴드 없음.
    문구 = "정보 출처 · 채널명" · fit-to-box(FIT_BOX['footer'] 24→18px) · 폭 w-100(980) 가운데 정렬."""
    w, h = img.size
    dr = ImageDraw.Draw(img)
    footer = footer or {}
    rows = [clean_text(str(footer.get("source") or "")).strip(),
            clean_text(str(footer.get("channel") or "")).strip()]
    text = " · ".join(t for t in rows if t)
    if not text:
        return
    text, _fsize, f = fit_to_box(text, w - 100, font_path, "footer", dr)
    tw = dr.textlength(text, font=f)
    dr.text(((w - tw) / 2, FOOTER_Y), text, font=f, fill=(236, 240, 248), stroke_width=2, stroke_fill=(0, 0, 0))


def comma_frame(photo_path, idx, scene, footer, cta, font_path):
    """장면 1개 → 쉼표 전용 프레임(RGB 1080×1920). 풀블리드 사진 → 오버레이 → 배지 → 자막 → 푸터 순서로 그린다.
    badge/head/deal 은 scene 에서 읽고 없으면 기본값. 2027-01-02: 배지 캡슐 아래 흐린 sub 줄 제거(draw_badge 인자에서 sub 뺌)."""
    scene = scene or {}
    cta = cta or {}
    lines = split_cues(scene.get("text") or "")
    img = comma_bg(W, H, photo_path).convert("RGBA")
    badge_label, emoji = _badge_of(idx, scene, cta)
    draw_card(img, photo_path, idx, scene, cta, font_path, badge_label)
    draw_badge(img, badge_label, emoji, font_path)
    draw_caption_box(img, lines, font_path)
    draw_footer(img, footer, font_path)
    return img.convert("RGB")


def comma_overlay(idx, scene, footer, cta, font_path):
    """클립 씬용 투명 오버레이 PNG(RGBA 1080×1920) — 2027-01-02 FLOW.
    클립 영상 위에 얹을 글자·필·그라데이션만: 가독 그라데이션 + head·구간 pill·④ CTA 칩 + 배지 + 2줄 자막 + 푸터.
    사진 배경·풀블리드 앰비언트·상품 창은 그리지 않는다(클립이 그 자리를 대신한다). 기본 동작(comma_frame)은 그대로."""
    scene = scene or {}
    cta = cta or {}
    lines = split_cues(scene.get("text") or "")
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    badge_label, emoji = _badge_of(idx, scene, cta)
    _draw_overlays(img, idx, scene, cta, font_path, badge_label)
    draw_badge(img, badge_label, emoji, font_path)
    draw_caption_box(img, lines, font_path)
    draw_footer(img, footer, font_path)
    return img


def layout_check():
    """그리드 세이프존(2:3 중앙 크롭 y 150~1770) 안 배치를 수치로 확인(겹침 assert) — 2026-12-30 SZ.
    2027-01-02: 배지 캡슐 아래 sub 줄 제거 → sub_bottom 키 없음 · head 자리로 올린 pill(PILL_Y_HEAD) 겹침 assert 추가."""
    badge_bottom = BADGE_Y + BADGE_H
    head_top, head_bottom = HEAD_Y - 36, HEAD_Y + 36
    pill_bottom = PILL_Y + 46
    pill_head_bottom = PILL_Y_HEAD + 46
    chip_bottom = CHIP_Y + 76
    cap_top_min = CAP_BOTTOM - (int(CAP_SIZE * 1.22) * 2)
    footer_bottom = FOOTER_Y + 28
    assert GRID_SAFE_TOP == 150 and GRID_SAFE_BOTTOM == 1770, "그리드 세이프존(2:3 중앙 크롭) 좌표"
    assert BADGE_Y >= GRID_SAFE_TOP, "배지가 그리드 상단 잘림선(150) 위 — 그리드에서 상단 잘림"
    assert badge_bottom < head_top, "배지 캡슐이 head 와 겹침"
    assert badge_bottom < PILL_Y_HEAD and pill_head_bottom < CHIP_Y, "head 자리로 올린 pill 이 배지·CTA 칩과 겹침"
    assert head_bottom < PILL_Y, "head 가 pill 과 겹침"
    assert pill_bottom < CHIP_Y, "pill 이 CTA 칩과 겹침"
    assert chip_bottom < cap_top_min, "CTA 칩이 자막과 겹침"
    assert cap_top_min > GRID_SAFE_TOP + 40, "자막이 배지·head 를 침범"
    assert CAP_BOTTOM < FOOTER_Y, "자막과 푸터가 겹침"
    assert footer_bottom <= GRID_SAFE_BOTTOM, "푸터가 그리드 하단 잘림선(1770) 침범"
    assert 0 < CAP_L and CAP_R <= W - CAP_L, "자막 좌우가 화면 여백(44)을 넘음"
    assert CAP_L == PILL_X, "pill 좌우 기준선이 자막 좌우(CAP_L)와 다름"
    return {"grid_safe_top": GRID_SAFE_TOP, "grid_safe_bottom": GRID_SAFE_BOTTOM, "badge_y": BADGE_Y,
            "badge_bottom": badge_bottom, "head_y": HEAD_Y,
            "pill_y": PILL_Y, "pill_y_head": PILL_Y_HEAD, "pill_x": PILL_X, "chip_y": CHIP_Y, "chip_bottom": chip_bottom,
            "cap_top_min": cap_top_min, "cap_bottom": CAP_BOTTOM, "cap_l": CAP_L, "cap_right": CAP_R,
            "cap_size": CAP_SIZE, "cap_min": CAP_MIN, "footer": FOOTER_Y, "footer_bottom": footer_bottom,
            "photo_feather": PHOTO_FEATHER, "photo_w": W, "photo_h": GRID_SAFE_BOTTOM - GRID_SAFE_TOP}
