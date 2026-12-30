# -*- coding: utf-8 -*-
"""mw_flyer_card.py — 전단지 제휴 2차: 1080×1350 공용 전단지 카드 렌더러 (2026-12-29 FH-1)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §5-1 · §4-2-1 · §3-6
연결: 입력 = flyer_items 1행(dict) + 공식 대표 이미지 파일(로컬 경로).
      출력 = hub-img/affiliate/<hub_slug>-info-card.png (1080×1350 PNG) + 공식 원본 사본 <hub_slug>-official-1.(jpg|mp4)
      호출자 = mw_flyer_hub.stage_assets() · 3차 mw_flyer_publish()

원칙
  · 문구·숫자는 전부 flyer_items 에서 가져온다 — 상품 제목·가격·사실·유효기간·고지 정본 A 를 이 파일에
    하드코딩하지 않는다(고지 정본 A = mw_flyer_gate.disclosure_a(partner) · 제휴사 라벨 = platform_label).
  · 공식 소재 원본 컷만: 이미지는 자르지 않고(crop 0) 원본 비율 그대로 상자 안에 맞춘다. 리뷰(상품평) 사진·글 0.
  · 영상 1순위 상품(official_media_type='video')은 카드(허브 썸네일)용 공식 대표 이미지(poster)가 있어야만 카드를
    만든다 — 없으면 {ok:False, reason:'official_poster_missing'} (설계서 §4-2-1).
  · 렌더 뒤 자체 검사: 1080×1350 · PNG · 최대 4MB · 고지 띠 == 정본 A · 글자 넘침 0 · 이미지 비율 유지.
  · 네트워크·DB 0 (순수 렌더) — 파일 읽기/쓰기만 한다.
"""
from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import mw_flyer_gate as G
from mw_core import REPO_ROOT

W, H = 1080, 1350
MAX_CARD_BYTES = 4 * 1024 * 1024
MARGIN = 64
CARD_SUFFIX = "-info-card.png"
OFFICIAL_SUFFIX = "-official-1"
HUB_IMG_DIR = "hub-img/affiliate"
IMAGE_RATIO_TOL = 0.01

SERIES_PREFIX = "쉼표 여행 전단지"
AD_LABEL = "광고"
CTA_TEXT = "자세한 정보·링크는 본문 링크 · 프로필 허브에서 →"
BASIS_SUFFIX = " 기준, 가격·재고 변동 가능"
FOOTER_H = 76

# ---------------------------------------------------------------- 글꼴 (Pretendard · 저장소 동봉 우선 → 시스템 폴백)
WEIGHTS = ("Regular", "Medium", "SemiBold", "Bold", "ExtraBold", "Black")
FONT_FILES = {
    "Regular": "Pretendard-Regular.otf", "Medium": "Pretendard-Medium.otf", "SemiBold": "Pretendard-SemiBold.otf",
    "Bold": "Pretendard-Bold.otf", "ExtraBold": "Pretendard-ExtraBold.otf", "Black": "Pretendard-Black.otf",
}
# 굵기 파일이 없으면 가까운 굵기로 내려간다(서버 assets/fonts 에는 Bold 하나만 있다).
WEIGHT_FALLBACK = {
    "Black": ("Black", "ExtraBold", "Bold", "SemiBold", "Medium", "Regular"),
    "ExtraBold": ("ExtraBold", "Black", "Bold", "SemiBold", "Medium", "Regular"),
    "Bold": ("Bold", "SemiBold", "ExtraBold", "Medium", "Regular"),
    "SemiBold": ("SemiBold", "Bold", "Medium", "Regular"),
    "Medium": ("Medium", "Regular", "Bold"),
    "Regular": ("Regular", "Medium", "Bold"),
}
SYSTEM_FONT_FILES = ("malgunbd.ttf", "malgun.ttf", "NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc")

_FONT_DIR_OVERRIDE = None


def _font_dirs():
    out = []
    if _FONT_DIR_OVERRIDE:
        out.append(Path(_FONT_DIR_OVERRIDE))
    env = os.environ.get("FLYER_FONT_DIR", "").strip()
    if env:
        out.append(Path(env))
    out.append(Path(REPO_ROOT) / "assets" / "fonts")
    out.append(Path(r"C:\Windows\Fonts"))
    out.append(Path("/usr/share/fonts/opentype/noto"))
    return out


@lru_cache(maxsize=None)
def font_path(weight="Bold"):
    """굵기 이름 → 실제 폰트 파일 경로(없으면 빈 문자열)."""
    for name in WEIGHT_FALLBACK.get(weight, ("Bold", "Regular")):
        fname = FONT_FILES[name]
        for d in _font_dirs():
            p = d / fname
            if p.is_file():
                return str(p)
    for d in _font_dirs():
        for fname in SYSTEM_FONT_FILES:
            p = d / fname
            if p.is_file():
                return str(p)
    return ""


_FONT_CACHE: dict = {}


def F(size, weight="Bold"):
    path = font_path(weight)
    if not path:
        raise RuntimeError("no font available — Pretendard(assets/fonts) 또는 시스템 글꼴 필요")
    key = (path, int(size))
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(path, int(size))
    return _FONT_CACHE[key]


# ---------------------------------------------------------------- 제휴사 색 톤 (상수 · 설계서 §5-1)
_TONE_COMMON = {
    "card": (255, 253, 248), "white": (255, 255, 255), "ad_red": (215, 38, 61),
    "green": (11, 110, 79), "gold": (255, 201, 60), "muted": (108, 117, 133),
}
TEMPLATE_TONES = {
    "coupang_travel": {"bg": (246, 239, 226), "ink": (20, 33, 61), "ink_soft": (68, 80, 102),
                       "accent": (215, 38, 61), **_TONE_COMMON},
    "adpick": {"bg": (240, 244, 248), "ink": (18, 36, 61), "ink_soft": (66, 82, 104),
               "accent": (12, 88, 148), **_TONE_COMMON},
    "ohou": {"bg": (240, 247, 250), "ink": (24, 34, 46), "ink_soft": (70, 84, 98),
             "accent": (0, 122, 170), **_TONE_COMMON},
    "tenping": {"bg": (250, 243, 246), "ink": (32, 24, 42), "ink_soft": (78, 68, 88),
                "accent": (186, 46, 96), **_TONE_COMMON},
}
TONE_KEYS = ("bg", "card", "ink", "ink_soft", "accent", "green", "gold", "muted", "white", "ad_red")


# ---------------------------------------------------------------- 경로 · 문구 도우미 (값은 전부 item 에서)
def card_rel(hub_slug) -> str:
    """허브 카드 PNG 경로(저장소 기준 상대경로)."""
    return f"{HUB_IMG_DIR}/{str(hub_slug or '').strip()}{CARD_SUFFIX}"


def media_ext(item) -> str:
    return ".mp4" if str((item or {}).get("official_media_type") or "").strip() == "video" else ".jpg"


def official_rel(hub_slug, item=None) -> str:
    """공식 원본 사본 경로(저장소 기준 상대경로) — 이미지 .jpg / 영상 .mp4."""
    return f"{HUB_IMG_DIR}/{str(hub_slug or '').strip()}{OFFICIAL_SUFFIX}{media_ext(item)}"


def _dot_date(value) -> str:
    text = str(value or "").strip()[:10]
    return text.replace("-", ".")

def season_label(item) -> str:
    """season_tags[0] → '겨울호' (계절 태그가 없으면 빈 문자열)."""
    tags = item.get("season_tags")
    if isinstance(tags, str):
        tags = [tags]
    for tag in (tags or []):
        kr = G.SEASON_KR.get(str(tag))
        if kr:
            return kr + "호"
    return ""


def region_theme(item) -> str:
    """지역·테마 한 줄 — raw.region_theme 우선, 없으면 season_reason."""
    raw = item.get("raw")
    if isinstance(raw, dict):
        theme = str(raw.get("region_theme") or "").strip()
        if theme:
            return theme
    return str(item.get("season_reason") or "").strip()


def validity_text(item) -> str:
    """유효기간 한 줄 — 기한 상품은 '유효기간 YYYY.MM.DD ~ YYYY.MM.DD' · 상시 상품은 재검증일."""
    if item.get("ongoing") is True:
        return "상시 상품 · 재검증 " + _dot_date(item.get("revalidate_at"))
    return "유효기간 " + _dot_date(item.get("valid_from")) + " ~ " + _dot_date(item.get("valid_until"))


def basis_text(item) -> str:
    """기준일 한 줄 — as_of 그대로."""
    return _dot_date(item.get("as_of")) + BASIS_SUFFIX


# ---------------------------------------------------------------- 그리기 도우미
def _tw(draw, text, font) -> float:
    return draw.textlength(str(text), font=font)


def _fit_font(draw, text, max_w, size, weight, min_size=16):
    """max_w 에 맞을 때까지 글자 크기를 줄인 폰트."""
    while size > min_size and _tw(draw, text, F(size, weight)) > max_w:
        size -= 1
    return F(size, weight)


def _text_center(ctx, draw, y, text, size, weight, fill, max_w=None):
    max_w = W - MARGIN * 2 if max_w is None else max_w
    ft = _fit_font(draw, text, max_w, size, weight, min_size=min(16, size))
    w = _tw(draw, text, ft)
    if w > max_w + 0.5:
        ctx["overflow"].append(str(text)[:40])
    draw.text(((W - w) / 2, y), text, font=ft, fill=fill)
    return ft.size


def _pill(draw, x, y, text, font, fg, bg, pad_x=22, pad_y=12, outline=None, outline_w=3, radius=None):
    w = _tw(draw, text, font)
    h = font.size
    box_w = int(w + pad_x * 2)
    box_h = int(h + pad_y * 2)
    r = box_h // 2 if radius is None else radius
    draw.rounded_rectangle([x, y, x + box_w, y + box_h], radius=r, fill=bg, outline=outline, width=outline_w)
    draw.text((x + pad_x, y + pad_y - 1), text, font=font, fill=fg)
    return box_w, box_h


def _right_pills(draw, right_x, y, items, font, pad_x=20, pad_y=12, gap=12):
    total = 0
    sizes = []
    for text, fg, bg, outline in items:
        bw = int(_tw(draw, text, font) + pad_x * 2)
        sizes.append(bw)
        total += bw
    total += gap * (len(items) - 1)
    x = right_x - total
    for (text, fg, bg, outline), bw in zip(items, sizes):
        _pill(draw, x, y, text, font, fg, bg, pad_x=pad_x, pad_y=pad_y, outline=outline, outline_w=3)
        x += bw + gap
    return total


def _strike(ctx, draw, x, y, text, font, fill, lw=3):
    draw.text((x, y), text, font=font, fill=fill)
    w = _tw(draw, text, font)
    yy = y + int(font.size * 0.58)
    draw.line([(x - 2, yy), (x + w + 2, yy)], fill=fill, width=lw)
    return w


def _wrap_lines(draw, text, font, max_w):
    """단어 경계 우선 줄바꿈 · 한 단어가 max_w 보다 길면 글자 단위로 자른다."""
    words = str(text or "").split()
    lines, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if _tw(draw, trial, font) <= max_w:
            cur = trial
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if _tw(draw, word, font) <= max_w:
            cur = word
        else:
            buf = ""
            for ch in word:
                if _tw(draw, buf + ch, font) <= max_w:
                    buf += ch
                else:
                    lines.append(buf)
                    buf = ch
            cur = buf
    if cur:
        lines.append(cur)
    return lines


def _fit_title(ctx, draw, text, max_w, max_lines=2, size=84, min_size=40):
    for sz in range(size, min_size - 1, -2):
        ft = F(sz, "Black")
        lines = _wrap_lines(draw, text, ft, max_w)
        if len(lines) <= max_lines:
            return lines, ft
    ft = F(min_size, "Black")
    lines = _wrap_lines(draw, text, ft, max_w)
    ctx["overflow"].append("title:" + str(text)[:30])
    return lines[:max_lines], ft


def _fit_image(canvas, draw, photo_path, box_x, box_y, box_w, box_h, outline, radius=26):
    """공식 대표 이미지를 자르지 않고 원본 비율 그대로 상자 안에 맞춘다(crop 0)."""
    with Image.open(photo_path) as src:
        ph = src.convert("RGB")
    pw, ph_h = ph.size
    scale = min(box_w / float(pw), box_h / float(ph_h))
    dw = max(1, min(box_w, int(round(pw * scale))))
    dh = max(1, min(box_h, int(round(ph_h * scale))))
    resized = ph.resize((dw, dh), Image.LANCZOS)
    x0 = box_x + (box_w - dw) // 2
    y0 = box_y + (box_h - dh) // 2
    mask = Image.new("L", (dw, dh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, dw - 1, dh - 1], radius=radius, fill=255)
    canvas.paste(resized, (x0, y0), mask)
    draw.rounded_rectangle([x0, y0, x0 + dw - 1, y0 + dh - 1], radius=radius, outline=outline, width=4)
    ratio = pw / float(ph_h)
    ratio_err = abs((dw / float(dh)) - ratio) / ratio
    return {"x": x0, "y": y0, "w": dw, "h": dh, "orig_w": pw, "orig_h": ph_h, "ratio_err": round(ratio_err, 5)}


def _footer(ctx, draw, text, ink):
    y0 = H - FOOTER_H
    draw.rectangle([0, y0, W, H], fill=ink)
    size = 27
    while size > 16 and _tw(draw, text, F(size, "Medium")) > W - 44:
        size -= 1
    ft = F(size, "Medium")
    w = _tw(draw, text, ft)
    if w > W - 44 + 0.5:
        ctx["overflow"].append("disclosure")
    draw.text(((W - w) / 2, y0 + (FOOTER_H - size) / 2 - 1), text, font=ft, fill=(255, 255, 255))


def _price_box(ctx, draw, item, tone):
    py0, py1 = 972, 1136
    draw.rounded_rectangle([MARGIN, py0, W - MARGIN, py1], radius=24, fill=tone["card"], outline=tone["ink"], width=3)
    price_text = str(item.get("price_text") or "").strip()
    orig_text = str(item.get("orig_text") or "").strip()
    off_text = str(item.get("off_text") or "").strip()
    orig_price = item.get("orig_price")
    has_orig = bool(orig_text) and isinstance(orig_price, (int, float)) and not isinstance(orig_price, bool) and orig_price > 0
    has_off = bool(off_text) and has_orig
    lcol = MARGIN + 28
    left_w = (W // 2 + 8 - lcol) if has_off else (W - MARGIN - 28 - lcol)
    if has_orig:
        label = "정가"
        draw.text((lcol, py0 + 18), label, font=F(26, "Bold"), fill=tone["ink_soft"])
        lw = _tw(draw, label, F(26, "Bold"))
        _strike(ctx, draw, lcol + lw + 14, py0 + 20, orig_text, F(26, "Medium"), tone["muted"], lw=3)
        py = py0 + 62
    else:
        label = "판매가"
        draw.text((lcol, py0 + 18), label, font=F(26, "Bold"), fill=tone["ink_soft"])
        py = py0 + 56
    ft = _fit_font(draw, price_text, left_w, 74, "Black", min_size=28)
    if _tw(draw, price_text, ft) > left_w + 0.5:
        ctx["overflow"].append("price")
    draw.text((lcol, py), price_text, font=ft, fill=tone["accent"])
    if has_off:
        draw.line([(W // 2 + 8, py0 + 20), (W // 2 + 8, py1 - 20)], fill=(220, 214, 200), width=3)
        rx0, rx1 = W // 2 + 28, W - MARGIN - 24
        draw.rounded_rectangle([rx0 + 10, py0 + 18, rx1 - 10, py1 - 18], radius=20, fill=tone["accent"])
        inner = (rx1 - 10) - (rx0 + 10) - 24
        ft2 = _fit_font(draw, off_text, inner, 62, "Black", min_size=24)
        if _tw(draw, off_text, ft2) > inner + 0.5:
            ctx["overflow"].append("off_text")
        tw2 = _tw(draw, off_text, ft2)
        cx = (rx0 + 10 + rx1 - 10) / 2.0
        draw.text((cx - tw2 / 2.0, py0 + 22), off_text, font=ft2, fill=tone["white"])
        lab = "할인"
        lf = F(26, "Bold")
        draw.text((cx - _tw(draw, lab, lf) / 2.0, py1 - 54), lab, font=lf, fill=tone["white"])


def _fact_lines(item):
    facts = item.get("body_facts")
    if isinstance(facts, str):
        facts = [facts]
    if not isinstance(facts, (list, tuple)):
        return []
    return [str(x).strip() for x in facts if str(x).strip()][:2]


# ---------------------------------------------------------------- 카드 렌더
def render_card(item, official_image_path, out_path, *, font_dir=None) -> dict:
    """flyer_items 1행 → 1080×1350 PNG 카드. 반환 {ok, path, width, height, bytes, sha256, disclosure, checks, …}."""
    global _FONT_DIR_OVERRIDE
    item = item if isinstance(item, dict) else {}
    partner = str(item.get("partner") or "").strip()
    tone = TEMPLATE_TONES.get(partner)
    if tone is None:
        return {"ok": False, "reason": "unknown_partner"}
    title = str(item.get("title") or "").strip()
    if not title:
        return {"ok": False, "reason": "missing_title"}
    media_type = str(item.get("official_media_type") or "").strip()
    img_path = str(official_image_path or "").strip()
    if media_type == "video" and (not img_path or not Path(img_path).is_file()):
        return {"ok": False, "reason": "official_poster_missing"}
    if not img_path or not Path(img_path).is_file():
        return {"ok": False, "reason": "official_image_missing"}
    disclosure = G.disclosure_a(partner)
    if not disclosure:
        return {"ok": False, "reason": "disclosure_missing"}

    ctx = {"overflow": []}
    prev = _FONT_DIR_OVERRIDE
    if font_dir:
        _FONT_DIR_OVERRIDE = str(font_dir)
    try:
        img = Image.new("RGB", (W, H), tone["bg"])
        draw = ImageDraw.Draw(img)
        # 상단 얇은 브랜드 띠
        draw.rectangle([0, 0, W, 12], fill=tone["accent"])

        # ── 상단 배지: 시리즈 · 계절 / 광고 · 제휴사
        slabel = season_label(item)
        series = (SERIES_PREFIX + " · " + slabel) if slabel else SERIES_PREFIX
        _pill(draw, MARGIN, 44, series, F(30, "Bold"), tone["white"], tone["ink"], pad_x=24, pad_y=14)
        platform_label = str(item.get("platform_label") or "").strip() or str(partner)
        _right_pills(draw, W - MARGIN, 44, [
            (AD_LABEL, tone["white"], tone["ad_red"], None),
            (platform_label, tone["ink"], tone["card"], tone["ink"]),
        ], F(30, "Bold"), pad_x=20, pad_y=14, gap=12)

        # ── 지역·테마 한 줄
        theme = region_theme(item)
        if theme:
            _text_center(ctx, draw, 128, theme, 40, "Bold", tone["accent"])

        # ── 제목 (fit_font · 최대 2줄)
        lines, tfont = _fit_title(ctx, draw, title, W - MARGIN * 2, max_lines=2, size=84, min_size=40)
        ty = 186
        line_h = int(tfont.size * 1.18)
        for line in lines:
            lw = _tw(draw, line, tfont)
            draw.text(((W - lw) / 2.0, ty), line, font=tfont, fill=tone["ink"])
            ty += line_h
        ul_w = 300
        draw.rounded_rectangle([W // 2 - ul_w // 2, ty - 8, W // 2 + ul_w // 2, ty + 4], radius=6, fill=tone["gold"])
        title_bottom = ty + 14

        # ── 공식 대표 이미지 (1컷 · 원본 비율 그대로)
        img_top = title_bottom + 26
        band_h = 880 - img_top
        box_h = min(470, band_h)
        box_y = img_top + max(0, (band_h - box_h) // 2)
        image_info = _fit_image(img, draw, img_path, MARGIN, box_y, W - MARGIN * 2, box_h, tone["ink"])
        draw = ImageDraw.Draw(img)

        # ── body_facts 2줄
        facts = _fact_lines(item)
        fy = 890
        for i, fact in enumerate(facts):
            _text_center(ctx, draw, fy, fact, 30, "Bold", tone["green"] if i == 0 else tone["ink_soft"])
            fy += 40

        # ── 특가가/정가/할인율 박스
        _price_box(ctx, draw, item, tone)

        # ── CTA · 유효기간 · 기준일
        _text_center(ctx, draw, 1150, CTA_TEXT, 30, "Black", tone["accent"])
        _text_center(ctx, draw, 1192, validity_text(item), 24, "Medium", tone["muted"])
        _text_center(ctx, draw, 1224, basis_text(item), 21, "Medium", tone["muted"])

        # ── 하단 대가성 고지 띠 (전폭 · 정본 A 원문)
        footer_text = disclosure
        _footer(ctx, draw, footer_text, tone["ink"])

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, "PNG", optimize=True)
    finally:
        _FONT_DIR_OVERRIDE = prev

    probe = inspect_card(out)
    checks = {
        "size_ok": probe.get("width") == W and probe.get("height") == H,
        "format_ok": probe.get("format") == "PNG",
        "bytes_ok": 0 < int(probe.get("bytes") or 0) <= MAX_CARD_BYTES,
        "disclosure_match": footer_text == disclosure,
        "overflow_zero": len(ctx["overflow"]) == 0,
        "image_ratio_ok": bool(image_info) and float(image_info.get("ratio_err") or 0) <= IMAGE_RATIO_TOL,
    }
    failed = [k for k, v in checks.items() if not v]
    ok = not failed
    return {
        "ok": ok, "reason": "" if ok else failed[0],
        "path": str(out), "width": probe.get("width"), "height": probe.get("height"), "format": probe.get("format"),
        "bytes": probe.get("bytes"), "sha256": probe.get("sha256"),
        "disclosure": disclosure, "footer_text": footer_text,
        "checks": checks, "overflow": list(ctx["overflow"]),
        "image": image_info, "title_lines": lines, "font": os.path.basename(font_path("Bold")),
    }


def inspect_card(path) -> dict:
    """저장된 카드 PNG 실물 검사 — 크기 1080×1350 · PNG · 4MB 이하."""
    p = Path(str(path))
    if not p.is_file():
        return {"ok": False, "reason": "missing_file", "format": "", "width": 0, "height": 0, "bytes": 0, "sha256": ""}
    with Image.open(p) as im:
        fmt = str(im.format or "")
        width, height = im.size
    data = p.read_bytes()
    size = len(data)
    ok = fmt == "PNG" and (width, height) == (W, H) and 0 < size <= MAX_CARD_BYTES
    return {"ok": ok, "format": fmt, "width": width, "height": height, "bytes": size,
            "sha256": hashlib.sha256(data).hexdigest()}


# ---------------------------------------------------------------- 공식 원본 사본 · 자산 파일 배치
def copy_official_media(src_path, dest_path, expected_sha256="") -> dict:
    """공식 원본을 자르지 않고 그대로 사본(바이트 동일)으로 옮긴다 — 해시가 다르면 쓰지 않는다."""
    src = Path(str(src_path))
    dst = Path(str(dest_path))
    if not src.is_file():
        return {"ok": False, "reason": "official_media_missing"}
    data = src.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if expected_sha256 and sha.lower() != str(expected_sha256).lower():
        return {"ok": False, "reason": "media_sha256_mismatch", "sha256": sha}
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return {"ok": True, "dest": str(dst), "bytes": len(data), "sha256": sha}


def stage_assets(repo_root, item, official_image_path, *, official_media_path=None, font_dir=None) -> dict:
    """카드 PNG 렌더 + 공식 원본 사본을 repo_root/hub-img/affiliate/ 에 쓴다(커밋은 mw_flyer_hub.commit_assets).
    official_image_path = 공식 대표 이미지(포스터) · official_media_path = 원본 파일(영상이면 .mp4 · 없으면 이미지와 같음)."""
    item = item if isinstance(item, dict) else {}
    slug = str(item.get("hub_slug") or "").strip()
    if not slug:
        return {"ok": False, "reason": "missing_field:hub_slug"}
    root = Path(str(repo_root))
    c_rel = card_rel(slug)
    m_rel = official_rel(slug, item)
    c_abs = root / c_rel
    m_abs = root / m_rel
    rendered = render_card(item, official_image_path, c_abs, font_dir=font_dir)
    if not rendered.get("ok"):
        return {"ok": False, "reason": rendered.get("reason") or "render_failed",
                "checks": rendered.get("checks"), "overflow": rendered.get("overflow")}
    copied = copy_official_media(official_media_path or official_image_path, m_abs, str(item.get("media_sha256") or ""))
    if not copied.get("ok"):
        return {"ok": False, "reason": copied.get("reason") or "official_copy_failed"}
    return {"ok": True, "card_rel": c_rel, "media_rel": m_rel, "card_abs": str(c_abs), "media_abs": str(m_abs),
            "card_bytes": rendered["bytes"], "card_sha256": rendered["sha256"],
            "media_bytes": copied["bytes"], "media_sha256": copied["sha256"],
            "width": rendered["width"], "height": rendered["height"], "checks": rendered["checks"]}
