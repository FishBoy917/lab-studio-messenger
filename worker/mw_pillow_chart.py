# -*- coding: utf-8 -*-
"""mw_pillow_chart.py — 눈깜빡 체감형 착시 도표 생성기 (Pillow 직접 드로잉, 2026-12-22 v3)

· 체감형 템플릿 15종(15초 응시 → 잔상/착시 체험 → 결과 확인 · 2027-01-02 troxler_fading 추가): afterimage(보색 잔상) · motion_aftereffect(움직임 잔상) ·
  cafe_wall(카페 월) · hering(헤링) · muller_lyer(뮐러-라이어) · ebbinghaus(에빙하우스) · checker_shadow(체커 그림자) · ponzo(폰조) ·
  hermann_grid(허먼 격자) · scintillating_grid(섬광 격자) · zollner(촐너) · poggendorff(포겐도르프) · kanizsa_triangle(카니자 삼각형) · jastrow(야스트로우)
  (약한 도형 frazer_spiral·necker_cube·penrose_triangle 은 CHARTS 레거시로만 남기고 활성 풀에서 제외)
· 3컷 구성: generate_chart = 2컷 응시 도표(전체·정중앙 응시점) · generate_chart_zoom(cut=1) = 1컷 훅 도표(응시 도표와 같은 1.0배 전체 크기)
  · generate_chart_zoom(cut=2) = 3컷 결과 확인 화면(템플릿별 결과 화면 + 십자·점) · cut=3 = 0.82배(레거시)
· 1080×1920 세로 JPEG. 응시점은 화면 정중앙(x=540, y=960) 고정.
· 생성 수치(템플릿 · 파라미터 · 정답 · prompt_hint · seed · sha256)를 evidence 로 남긴다 → 마크 Vision 검수(QM)가 화면과 이 기록을 대조한다.
· 도표 안에는 정답 문구를 그리지 않는다(글자 자체를 넣지 않음). 정답은 대본·자막·evidence 로만.
· 같은 seed → 같은 그림(재현 가능).
"""
import hashlib
import json
import math
import random
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

W, H = 1080, 1920
BG = (242, 239, 232)
INK = (28, 30, 36)
ACCENT = (226, 120, 40)
ACCENT2 = (58, 116, 196)
LIGHT = (248, 248, 248)
TEMPLATE_VERSION = "2026-12-24.v4"


def _lum(rgb, alpha):
    """밝은 RGB 에 검은 그림자 alpha(0~255) 합성 결과 RGB(정수)."""
    a = alpha / 255.0
    return tuple(int(round(c * (1 - a))) for c in rgb)


# ============================================================ 템플릿별 그리기

def _new_canvas(color=BG):
    img = Image.new("RGB", (W, H), color)
    return img, ImageDraw.Draw(img)


def _draw_ebbinghaus(rng, p):
    """에빙하우스 원 크기 착시 — 가운데 두 원(같은 반지름)이 주변 원 크기에 따라 달라 보인다."""
    img, d = _new_canvas()
    cy = H // 2
    cx_l, cx_r = 350, 730
    for i in range(p["left_surround_count"]):
        a = 2 * math.pi * i / p["left_surround_count"]
        x = cx_l + p["left_surround_dist"] * math.cos(a)
        y = cy + p["left_surround_dist"] * math.sin(a)
        r = p["left_surround_radius"]
        d.ellipse((x - r, y - r, x + r, y + r), outline=ACCENT2, width=5)
    for i in range(p["right_surround_count"]):
        a = 2 * math.pi * i / p["right_surround_count"]
        x = cx_r + p["right_surround_dist"] * math.cos(a)
        y = cy + p["right_surround_dist"] * math.sin(a)
        r = p["right_surround_radius"]
        d.ellipse((x - r, y - r, x + r, y + r), outline=ACCENT, width=5)
    for cx in (cx_l, cx_r):
        r = p["center_radius"]
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=LIGHT, outline=INK, width=7)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_muller_lyer(rng, p):
    """뮐러-라이어 선분 착시 — 깃(화살촉) 방향이 달라 두 가로선이 다르게 보인다(실제 길이 같음)."""
    img, d = _new_canvas()
    cx = W // 2
    half = p["shaft_length"] / 2
    f = p["fin_length"]
    ang = math.radians(p["fin_angle_deg"])
    dx, dy = f * math.cos(ang), f * math.sin(ang)
    for y, outward in ((p["y_top"], True), (p["y_bottom"], False)):
        d.line((cx - half, y, cx + half, y), fill=INK, width=11)
        for sx in (-1, 1):
            x0 = cx + sx * half
            fx = sx * (dx if outward else -dx)
            d.line((x0, y, x0 + fx, y - dy), fill=ACCENT2, width=8)
            d.line((x0, y, x0 + fx, y + dy), fill=ACCENT2, width=8)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_hering(rng, p):
    """헤링 착시 — 방사선 배경 위의 두 세로선은 실제로 곧은 평행선이다(가운데 응시점 15초 응시).
    방사선은 중앙 패널(panel=[x0,y0,x1,y1]) 안으로 잘라 그려 자막 안전 여백을 지킨다."""
    img, d = _new_canvas()
    cx, cy = FIX_X, FIX_Y
    x0, y0, x1, y1 = p["panel"]
    for i in range(p["radial_count"]):
        a = math.pi * i / p["radial_count"]
        dx, dy = math.cos(a), math.sin(a)
        tx = (x1 - cx) / dx if dx > 1e-9 else ((cx - x0) / -dx if dx < -1e-9 else float("inf"))
        ty = (y1 - cy) / dy if dy > 1e-9 else ((cy - y0) / -dy if dy < -1e-9 else float("inf"))
        t = min(tx, ty)
        d.line((cx - dx * t, cy - dy * t, cx + dx * t, cy + dy * t), fill=(170, 174, 184), width=4)
    half = p["line_length"] / 2
    for x in p["line_x"]:
        d.line((x, cy - half, x, cy + half), fill=INK, width=14)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_ponzo(rng, p):
    """폰조 착시 — 수렴하는 기찻길 위 같은 길이의 두 막대가 위쪽이 더 길어 보인다."""
    img, d = _new_canvas()
    cx = FIX_X
    vy, by = p["vanishing_y"], p["rail_bottom_y"]
    xl = p["rail_bottom_x"]
    half_rail = cx - xl

    def rail_x(side, y):    # y 높이에서 왼(-1)/오른(+1) 레일의 x
        return cx + side * half_rail * (y - vy) / (by - vy)

    for sy in p["sleepers"]:    # 가로 침목 — 원근감 강화
        d.line((rail_x(-1, sy), sy, rail_x(1, sy), sy), fill=(198, 200, 208), width=6)
    d.line((cx, vy, xl, by), fill=(150, 152, 160), width=10)
    d.line((cx, vy, 2 * cx - xl, by), fill=(150, 152, 160), width=10)
    half = p["bar_length"] / 2
    hh = p["bar_half_height"]
    for y in (p["bar_y_top"], p["bar_y_bottom"]):
        d.rectangle((cx - half, y - hh, cx + half, y + hh), fill=ACCENT2, outline=INK, width=4)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_frazer_spiral(rng, p):
    """프레이저 나선 착시 — 동심원(나선 아님)이 나선으로 보인다."""
    img, d = _new_canvas()
    cx, cy = W // 2, H // 2
    for i in range(p["ring_count"]):
        r = p["max_radius"] - i * p["ring_gap"]
        if r < 34:
            break
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=INK, width=4)
        n = max(12, int(2 * math.pi * r / 34))
        for j in range(n):
            a = 2 * math.pi * j / n + i * 0.09
            x, y = cx + r * math.cos(a), cy + r * math.sin(a)
            rr = 8
            d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=BG, outline=(92, 94, 100), width=2)
    return img


def _draw_checker_shadow(rng, p):
    """체커 그림자 착시 — 그림자 밖 어두운 칸 A 와 그림자 안 밝은 칸 B 는 같은 회색이다."""
    img, d = _new_canvas((235, 235, 235))
    sq = int(p["square_px"])
    cols = rows = int(p["grid"])
    x0 = (W - sq * cols) // 2
    y0 = (H - sq * rows) // 2 - 80
    dark_rgb = (120, 120, 122)
    light_rgb = (235, 235, 235)
    for r in range(rows):
        for c in range(cols):
            fill = dark_rgb if (r + c) % 2 == 0 else light_rgb
            d.rectangle((x0 + c * sq, y0 + r * sq, x0 + (c + 1) * sq - 1, y0 + (r + 1) * sq - 1), fill=fill)
    ar, ac = int(p["a_index"][0]), int(p["a_index"][1])
    br, bc = int(p["b_index"][0]), int(p["b_index"][1])
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    sx0 = x0 + (bc - 1) * sq
    sy0 = y0 + (br - 1) * sq
    od.ellipse((sx0, sy0, sx0 + sq * 3.2, sy0 + sq * 3.2), fill=(0, 0, 0, int(p["shadow_alpha"])))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    for (rr, cc), col in (((ar, ac), ACCENT2), ((br, bc), ACCENT)):
        bx, by = x0 + cc * sq, y0 + rr * sq
        d.rectangle((bx, by, bx + sq - 1, by + sq - 1), outline=col, width=6)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_necker_cube(rng, p):
    """네커 정육면체 — 앞뒤 어느 면이 앞인지 뒤집혀 보이는 선화."""
    img, d = _new_canvas()
    cx, cy = W // 2, H // 2 - 40
    e = p["edge"]
    ox, oy = p["offset"]
    front = [(cx - e, cy - e), (cx + e, cy - e), (cx + e, cy + e), (cx - e, cy + e)]
    back = [(x + ox, y - oy) for x, y in front]
    for pts in (front, back):
        d.line(pts + [pts[0]], fill=INK, width=p["line_width"])
    for (x1, y1), (x2, y2) in zip(front, back):
        d.line((x1, y1, x2, y2), fill=INK, width=p["line_width"])
    return img


def _draw_penrose_triangle(rng, p):
    """펜로즈 불가능 삼각형 — 세 막대가 순환하며 이어져 불가능한 입체로 보인다."""
    img, d = _new_canvas()

    def bar(a, b, width, start, end, fill=INK):
        x1, y1 = a
        x2, y2 = b
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        ax, ay = x1 + dx * start, y1 + dy * start
        bx, by = x1 + dx * end, y1 + dy * end
        h = width / 2.0
        poly = [(ax + nx * h, ay + ny * h), (bx + nx * h, by + ny * h),
                (bx - nx * h, by - ny * h), (ax - nx * h, ay - ny * h)]
        d.polygon(poly, fill=fill, outline=BG)
        d.line(poly + [poly[0]], fill=INK, width=6)

    a = (540, 520)
    b = (190, 1360)
    c = (890, 1360)
    width = p["bar_width"]
    bar(a, b, width, 0.0, 0.90, fill=INK)
    bar(b, c, width, 0.0, 0.93, fill=(70, 74, 82))
    bar(c, a, width, 0.0, 0.78, fill=(150, 154, 162))
    # 안쪽 삼각형 구멍
    cx, cy = 540, 1065
    hole = [(cx, cy - p["hole_radius"]), (cx - p["hole_radius"] * 0.9, cy + p["hole_radius"] * 0.65),
            (cx + p["hole_radius"] * 0.9, cy + p["hole_radius"] * 0.65)]
    d.polygon(hole, fill=BG)
    return img


# ============================================================ 체감형 착시 8종 (2026-12-22 v3 · 15초 응시 → 착시 체험 → 결과 확인)
FIX_X, FIX_Y = W // 2, H // 2


def _fixation(d, r=22, ring=56):
    """화면 정중앙 응시점 — 흰 원 + 빨간 점. 어두운/밝은 배경 모두에서 또렷하다."""
    x, y = FIX_X, FIX_Y
    d.ellipse((x - ring - 6, y - ring - 6, x + ring + 6, y + ring + 6), fill=(0, 0, 0))
    d.ellipse((x - ring, y - ring, x + ring, y + ring), fill=(255, 255, 255))
    d.ellipse((x - r, y - r, x + r, y + r), fill=(232, 28, 28))


def _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24), dot_r=11):
    """결과 화면용 작은 십자 + 가운데 점 — 잔상이 보이는 동안 시선을 잡아 준다."""
    x, y = FIX_X, FIX_Y
    d.line((x - arm, y, x + arm, y), fill=color, width=width)
    d.line((x, y - arm, x, y + arm), fill=color, width=width)
    d.ellipse((x - dot_r, y - dot_r, x + dot_r, y + dot_r), fill=dot)


def _heart_points(cx, cy, size, n=240):
    """하트 곡선(x=16sin^3 t, y=13cos t-5cos2t-2cos3t-cos4t) → 중심(cx,cy)·너비 size 픽셀 꼭짓점."""
    raw = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        raw.append((x, -y))
    xs = [p[0] for p in raw]
    ys = [p[1] for p in raw]
    mx = (min(xs) + max(xs)) / 2
    my = (min(ys) + max(ys)) / 2
    sc = size / (max(xs) - min(xs))
    return [(cx + (px - mx) * sc, cy + (py - my) * sc) for px, py in raw]


def _draw_afterimage(rng, p):
    """보색 잔상 — 까만 배경 위 고대비 보색 하트(청록+마젠타) 가운데 빨간 응시점.
    15초 응시 뒤 흰 화면을 보면 반대색(빨강·초록) 잔상이 떠오른다."""
    img, d = _new_canvas((10, 11, 16))
    cx, cy = FIX_X, FIX_Y
    d.polygon(_heart_points(cx, cy, p["heart_size"]), fill=(0, 228, 190))
    d.polygon(_heart_points(cx, cy, p["inner_size"]), fill=(255, 40, 150))
    _fixation(d, r=p["fix_r"])
    return img


def _spiral_band(d, cx, cy, r_start, r_plus, thickness, start_turn, end_turn, color, steps_per_turn=72):
    pts_in, pts_out = [], []
    steps = max(8, int((end_turn - start_turn) * steps_per_turn))
    for i in range(steps + 1):
        frac = start_turn + (end_turn - start_turn) * i / steps
        th = 2 * math.pi * frac
        r = r_start + r_plus * frac
        pts_in.append((cx + r * math.cos(th), cy + r * math.sin(th)))
        ro = r + thickness
        pts_out.append((cx + ro * math.cos(th), cy + ro * math.sin(th)))
    d.polygon(pts_in + pts_out[::-1], fill=color)


def _draw_motion_aftereffect(rng, p):
    """움직임 잔상 — 검은·흰 고대비 소용돌이 + 중앙 응시점. 15초 응시 뒤 정지 화면이 계속 움직여 보인다."""
    img, d = _new_canvas((236, 236, 236))
    cx, cy = FIX_X, FIX_Y
    turns = int(p["turns"])
    gap = p["gap_per_turn"]
    band = p["band"]
    for k in range(turns):
        _spiral_band(d, cx, cy, p["r_start"] + k * gap, gap, band, 0.0, float(turns - k), (16, 16, 20))
    _fixation(d, r=p["fix_r"])
    return img


def _draw_cafe_wall(rng, p):
    """카페 월 착시 — 검은·흰 벽돌이 반 칸씩 어긋난 8줄 + 회색 줄눈(가로줄이 기울어 보인다)."""
    img, d = _new_canvas((128, 128, 128))
    rows = int(p["rows"])
    pitch = p["pitch"]
    bh = p["brick_h"]
    bw = p["brick_w"]
    g = p["mortar"]
    y0 = FIX_Y - (rows // 2) * pitch - bh - (pitch - bh) // 2
    for r in range(rows):
        top = y0 + r * pitch
        off = (bw // 2) if r % 2 else 0
        for c in range(-1, (W // bw) + 2):
            bx = off + c * bw
            fill = (250, 250, 250) if (c + r) % 2 == 0 else (18, 18, 22)
            d.rectangle((bx, top, bx + bw - g, top + bh), fill=fill)
    _fixation(d, r=p["fix_r"])
    return img


def _draw_result_afterimage(params):
    """3컷 결과 화면(보색 잔상) — 완전 흰 화면 + 가운데 작은 십자·점."""
    img, d = _new_canvas((255, 255, 255))
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_result_motion(params):
    """3컷 결과 화면(움직임 잔상) — 정지한 회색 화면 + 가운데 십자·점."""
    img, d = _new_canvas((128, 128, 128))
    _cross(d, arm=58, width=9, color=(250, 250, 250), dot=(255, 255, 255))
    return img


def _draw_result_cafe_wall(params):
    """3컷 결과 화면(카페 월) — 정렬 확인용 곧은 평행선 두 줄 + 가운데 십자·점."""
    img, d = _new_canvas(BG)
    for yy in (FIX_Y - 170, FIX_Y + 170):
        d.line((120, yy, W - 120, yy), fill=(120, 120, 128), width=12)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_result_hering(params):
    """3컷 결과 화면(헤링) — 방사선을 걷어낸 곧은 세로선 두 개 + 가운데 십자·점."""
    img, d = _new_canvas(BG)
    half = params["line_length"] / 2
    for x in params["line_x"]:
        d.line((x, FIX_Y - half, x, FIX_Y + half), fill=INK, width=14)
    for y in (FIX_Y - half, FIX_Y + half):   # 위·아래 끝을 가로로 이어 같은 길이임을 보여 준다
        d.line((min(params["line_x"]) - 70, y, max(params["line_x"]) + 70, y), fill=(160, 164, 174), width=4)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_result_muller_lyer(params):
    """3컷 결과 화면(뮐러-라이어) — 깃을 뗀 두 가로선을 나란히, 양 끝 정렬선으로 같은 길이 확인."""
    img, d = _new_canvas(BG)
    half = params["shaft_length"] / 2
    for y in (FIX_Y - 120, FIX_Y + 120):
        d.line((FIX_X - half, y, FIX_X + half, y), fill=INK, width=12)
    for x in (FIX_X - half, FIX_X + half):
        d.line((x, FIX_Y - 170, x, FIX_Y + 170), fill=ACCENT2, width=5)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_result_ebbinghaus(params):
    """3컷 결과 화면(에빙하우스) — 주변 원을 걷어낸 같은 크기 두 원 + 위아래 정렬선."""
    img, d = _new_canvas(BG)
    r = params["center_radius"]
    for cx in (350, 730):
        d.ellipse((cx - r, FIX_Y - r, cx + r, FIX_Y + r), fill=LIGHT, outline=INK, width=7)
    for y in (FIX_Y - r, FIX_Y + r):
        d.line((220, y, 860, y), fill=(160, 164, 174), width=4)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_result_checker_shadow(params):
    """3컷 결과 화면(체커 그림자) — A·B 가 같은 회색임을 같은 색 연결 띠로 보여 준다."""
    img, d = _new_canvas(BG)
    gray = (120, 120, 122)
    ys, ye = FIX_Y - 110, FIX_Y + 110
    d.rectangle((190, ys, 410, ye), fill=gray)
    d.rectangle((670, ys, 890, ye), fill=gray)
    d.rectangle((410, FIX_Y - 50, 670, FIX_Y + 50), fill=gray)
    d.rectangle((190, ys, 410, ye), outline=ACCENT2, width=6)
    d.rectangle((670, ys, 890, ye), outline=ACCENT, width=6)
    _cross(d, arm=58, width=9, color=(250, 250, 250), dot=(250, 250, 250))
    return img


def _draw_result_ponzo(params):
    """3컷 결과 화면(폰조) — 철로를 걷어낸 같은 길이 두 막대 + 양 끝 정렬선."""
    img, d = _new_canvas(BG)
    half = params["bar_length"] / 2
    hh = params["bar_half_height"]
    for y in (FIX_Y - 110, FIX_Y + 110):
        d.rectangle((FIX_X - half, y - hh, FIX_X + half, y + hh), fill=ACCENT2, outline=INK, width=4)
    for x in (FIX_X - half, FIX_X + half):
        d.line((x, FIX_Y - 160, x, FIX_Y + 160), fill=(160, 164, 174), width=5)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


# ============================================================ 체감형 착시 신규 6종 (2026-12-24 v4 · 8→14종)

PUBLISHED_LEGACY_CHARTS = ("ebbinghaus", "checker_shadow", "cafe_wall")
"""mp4_reviews 에 기록이 없는 12-19 이전 공개 이력 — EP.01 ebbinghaus(MxfnqSFkvKM · 12-13) ·
EP.03 checker_shadow(TlqcZ75bPo4 · 12-16) · EP.05 cafe_wall(1BrMGG3UYiM · 12-17).
(EP.02 MWm6ans7eGM 은 숫자 찾기라 도표 아님 · EP.04 frazer_spiral=VPTFT9imBFw 는 비활성 레거시.)
항상 '이미 쓴 종류'로 취급하고, LRU 순환에서는 가장 오래 쓴 것(맨 앞 순번)으로 본다."""


def _draw_hermann_grid(rng, p):
    """허먼 격자 — 검은 사각형 사이 흰 길이 교차하는 곳에 회색 점이 떠 보인다(실제로는 없는 착시)."""
    img, d = _new_canvas((16, 16, 20))
    s = int(p["square"]); gap = int(p["gap"]); cols = int(p["cols"]); rows = int(p["rows"])
    gw = cols * s + (cols + 1) * gap
    gh = rows * s + (rows + 1) * gap
    x0 = (W - gw) // 2
    y0 = int(p["top_y"])
    d.rectangle((x0, y0, x0 + gw, y0 + gh), fill=LIGHT)
    for r in range(rows):
        for c in range(cols):
            bx = x0 + gap + c * (s + gap)
            by = y0 + gap + r * (s + gap)
            d.rectangle((bx, by, bx + s - 1, by + s - 1), fill=(16, 16, 20))
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_result_hermann_grid(params):
    """3컷 결과 화면(허먼 격자) — 교차점 하나를 확대한 흰 십자뿐, 회색 점은 없다."""
    img, d = _new_canvas((0, 0, 0))
    w = int(params["gap"]) * 3
    d.rectangle((FIX_X - 460, FIX_Y - w // 2, FIX_X + 460, FIX_Y + w // 2), fill=LIGHT)
    d.rectangle((FIX_X - w // 2, FIX_Y - 460, FIX_X + w // 2, FIX_Y + 460), fill=LIGHT)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_scintillating_grid(rng, p):
    """섬광 격자 — 검은 사각형·회색 선·교차점마다 흰 점. 교차점에 까만 점이 반짝이는 듯 보인다."""
    img, d = _new_canvas((18, 18, 22))
    s = int(p["square"]); lw = int(p["line_w"]); cols = int(p["cols"]); rows = int(p["rows"])
    gw = cols * s + (cols + 1) * lw
    gh = rows * s + (rows + 1) * lw
    x0 = (W - gw) // 2
    y0 = int(p["top_y"])
    d.rectangle((x0, y0, x0 + gw, y0 + gh), fill=(120, 124, 134))
    for r in range(rows):
        for c in range(cols):
            bx = x0 + lw + c * (s + lw)
            by = y0 + lw + r * (s + lw)
            d.rectangle((bx, by, bx + s - 1, by + s - 1), fill=(14, 14, 18))
    dr = int(p["dot_r"])
    for r in range(rows + 1):
        cyy = y0 + lw // 2 + r * (s + lw)
        for c in range(cols + 1):
            cxx = x0 + lw // 2 + c * (s + lw)
            d.ellipse((cxx - dr, cyy - dr, cxx + dr, cyy + dr), fill=(250, 250, 250))
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_result_scintillating_grid(params):
    """3컷 결과 화면(섬광 격자) — 교차점 하나를 확대: 흰 점은 처음부터 흰 점이었다."""
    img, d = _new_canvas(BG)
    gray = (120, 124, 134)
    d.rectangle((150, FIX_Y - 70, W - 150, FIX_Y + 70), fill=gray)
    d.rectangle((FIX_X - 70, FIX_Y - 430, FIX_X + 70, FIX_Y + 430), fill=gray)
    rr = int(params["dot_r"]) * 4
    d.ellipse((FIX_X - rr, FIX_Y - rr, FIX_X + rr, FIX_Y + rr), fill=(250, 250, 250))
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_zollner(rng, p):
    """촐너 착시 — 빗금 방향이 행마다 번갈아 다는 가로선들(실제로는 모두 수평 평행선)."""
    img, d = _new_canvas()
    rows = int(p["rows"]); x0 = int(p["x0"]); x1 = int(p["x1"])
    gapx = int(p["hatch_gap"]); hl = p["hatch_len"] / 2.0
    ang = math.radians(p["hatch_angle_deg"])
    dx, dy = hl * math.cos(ang), hl * math.sin(ang)
    for r in range(rows):
        y = int(p["top_y"]) + r * int(p["row_gap"])
        d.line((x0, y, x1, y), fill=INK, width=int(p["line_w"]))
        sign = 1 if r % 2 == 0 else -1
        for x in range(x0 + 20, x1 - 10, gapx):
            d.line((x - dx * sign, y - dy, x + dx * sign, y + dy), fill=ACCENT2, width=6)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_result_zollner(params):
    """3컷 결과 화면(촐너) — 빗금을 걷어 낸 곧은 평행 가로선들 + 양 끝 세로 정렬선."""
    img, d = _new_canvas(BG)
    x0, x1 = int(params["x0"]), int(params["x1"])
    top = int(params["top_y"])
    bottom = top + (int(params["rows"]) - 1) * int(params["row_gap"])
    for r in range(int(params["rows"])):
        y = top + r * int(params["row_gap"])
        d.line((x0, y, x1, y), fill=INK, width=int(params["line_w"]))
    for x in (x0, x1):
        d.line((x, top - 40, x, bottom + 40), fill=(160, 164, 174), width=5)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _draw_poggendorff(rng, p):
    """포겐도르프 착시 — 세로 막대에 가린 사선 두 토막(실제로는 똑바로 이어진 한 직선)."""
    img, d = _new_canvas()
    bx0, bx1, by0, by1 = p["band_x0"], p["band_x1"], p["band_y0"], p["band_y1"]
    lx0, ly0, lx1, ly1 = p["line_x0"], p["line_y0"], p["line_x1"], p["line_y1"]
    slope = (ly1 - ly0) / float(lx1 - lx0)
    y_at = lambda x: ly0 + slope * (x - lx0)
    d.rectangle((bx0, by0, bx1, by1), fill=(92, 96, 110), outline=INK, width=6)
    d.line((lx0, ly0, bx0, y_at(bx0)), fill=INK, width=int(p["line_w"]))
    d.line((bx1, y_at(bx1), lx1, ly1), fill=INK, width=int(p["line_w"]))
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_result_poggendorff(params):
    """3컷 결과 화면(포겐도르프) — 막대 위를 지나 한 줄로 곧게 이어진 직선."""
    img, d = _new_canvas(BG)
    bx0, bx1, by0, by1 = params["band_x0"], params["band_x1"], params["band_y0"], params["band_y1"]
    d.rectangle((bx0, by0, bx1, by1), fill=LIGHT, outline=(160, 164, 174), width=6)
    d.line((params["line_x0"], params["line_y0"], params["line_x1"], params["line_y1"]),
           fill=INK, width=int(params["line_w"]))
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _kanizsa_verts(p):
    return [tuple(p["top"]), tuple(p["left"]), tuple(p["right"])]


def _draw_kanizsa_triangle(rng, p):
    """카니자 삼각형 — 60도씩 잘린 검은 원 세 개. 그려지지 않은 밝은 삼각형이 떠 보인다."""
    img, d = _new_canvas()
    r = int(p["disc_r"]); half = float(p["cut_half_deg"])
    verts = _kanizsa_verts(p)
    cx = sum(v[0] for v in verts) / 3.0
    cy = sum(v[1] for v in verts) / 3.0
    for vx, vy in verts:
        ang = math.degrees(math.atan2(cy - vy, cx - vx))   # 잘린 입구가 무게중심을 향한다
        d.pieslice((vx - r, vy - r, vx + r, vy + r), start=ang + half, end=ang + 360.0 - half, fill=INK)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _dashed_line(d, a, b, fill, width=5, dash=22, gap=16):
    x1, y1 = a; x2, y2 = b
    length = math.hypot(x2 - x1, y2 - y1)
    if length <= 0:
        return
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    pos = 0.0
    while pos < length:
        end = min(length, pos + dash)
        d.line((x1 + ux * pos, y1 + uy * pos, x1 + ux * end, y1 + uy * end), fill=fill, width=width)
        pos = end + gap


def _draw_result_kanizsa_triangle(params):
    """3컷 결과 화면(카니자) — 잘린 원 세 개의 테두리와 점선 삼각형만, 그려진 삼각형은 없다."""
    img, d = _new_canvas(BG)
    r = int(params["disc_r"]); half = float(params["cut_half_deg"])
    verts = _kanizsa_verts(params)
    cx = sum(v[0] for v in verts) / 3.0
    cy = sum(v[1] for v in verts) / 3.0
    mouths = []
    for vx, vy in verts:
        ang = math.degrees(math.atan2(cy - vy, cx - vx))
        mouths.append((vx + r * 0.45 * math.cos(math.radians(ang)), vy + r * 0.45 * math.sin(math.radians(ang))))
    for i in range(3):
        _dashed_line(d, mouths[i], mouths[(i + 1) % 3], ACCENT2, width=5)
    for vx, vy in verts:
        ang = math.degrees(math.atan2(cy - vy, cx - vx))
        d.arc((vx - r, vy - r, vx + r, vy + r), start=ang + half, end=ang + 360.0 - half, fill=INK, width=10)
        for a in (ang + half, ang - half):
            d.line((vx, vy, vx + r * math.cos(math.radians(a)), vy + r * math.sin(math.radians(a))),
                   fill=INK, width=10)
    _cross(d, arm=58, width=9, color=(70, 70, 70), dot=(24, 24, 24))
    return img


def _sector_points(cx, cy, r_in, r_out, span_deg, n=40):
    """위가 둥글고 아래(무게중심 쪽)가 벌어진 고리 조각 다각형 꼭짓점 — 세로축 대칭."""
    a0 = 90.0 - span_deg / 2.0
    outer, inner = [], []
    for i in range(n + 1):
        th = math.radians(a0 + span_deg * i / n)
        outer.append((cx + r_out * math.cos(th), cy + r_out * math.sin(th)))
    for i in range(n, -1, -1):
        th = math.radians(a0 + span_deg * i / n)
        inner.append((cx + r_in * math.cos(th), cy + r_in * math.sin(th)))
    return outer + inner


def _draw_jastrow(rng, p):
    """야스트로우 착시 — 같은 크기의 곡면 조각 두 개를 위아래로 이었다. 아래 조각이 더 커 보인다."""
    img, d = _new_canvas()
    r_in = int(p["r_in"]); r_out = int(p["r_out"]); span = float(p["span_deg"])
    y1 = int(p["center_y_top"]); y2 = y1 + r_out + int(p["gap"])
    for cy in (y1, y2):
        d.polygon(_sector_points(FIX_X, cy, r_in, r_out, span), fill=INK)
    _fixation(d, r=p.get("fix_r", 22))
    return img


def _draw_result_jastrow(params):
    """3컷 결과 화면(야스트로우) — 두 조각을 같은 자리에 겹쳐 크기가 같음을 보여 준다."""
    img, d = _new_canvas(BG)
    r_in = int(params["r_in"]); r_out = int(params["r_out"]); span = float(params["span_deg"])
    cy = FIX_Y - r_out // 2
    pts = _sector_points(FIX_X, cy, r_in, r_out, span)
    d.polygon(pts, fill=INK)
    d.line(pts + [pts[0]], fill=ACCENT, width=8)
    _cross(d, arm=58, width=9, color=(250, 250, 250), dot=(255, 255, 255))
    return img


# 2027-01-02 신규(15번째 활성 도표) — 트록슬러 페이딩(Troxler's Fading).
# 기존 활성 14종은 전부 공개 이력이 있어(전 이력 대조) 재탕 금지 원칙상 새 착시로 추가한다.

def _draw_troxler_fading(rng, p):
    """트록슬러 페이딩 — 회색 배경 가장자리의 흐릿한 색 원 다섯 + 정중앙 응시점.
    15초 동안 응시점을 계속 보면 시야 가장자리의 색 원들이 흐려지며 사라진다(실제로는 그대로 있다).
    2027-01-02 v2(대표님 A+ 수정): 응시 도표만 채도·불투명도 15~20% 더 연하게 —
    desat 0.18(회색 쪽으로 18% 탈색) · alpha 205→164(-20%) · blur 22→32(가우시안 소폭 강화).
    결과 확인 화면(_draw_result_troxler_fading)은 params['colors'] 원본을 그대로 써서 선명한 색 원 + 흰 테두리 유지."""
    base = int(p.get("base_gray", 128))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    alpha = int(p.get("alpha", 205))
    desat = max(0.0, min(1.0, float(p.get("desat", 0.0))))
    for (cx, cy, r), col in zip(p["circles"], p["colors"]):
        g = 0.299 * col[0] + 0.587 * col[1] + 0.114 * col[2]
        soft = tuple(int(round(c + (g - c) * desat)) for c in col)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=soft + (alpha,))
    layer = layer.filter(ImageFilter.GaussianBlur(float(p.get("blur", 22))))
    img = Image.alpha_composite(Image.new("RGBA", (W, H), (base, base, base, 255)), layer).convert("RGB")
    d2 = ImageDraw.Draw(img)
    _fixation(d2, r=int(p.get("fix_r", 22)))
    return img


def _draw_result_troxler_fading(params):
    """3컷 결과 화면(트록슬러) — 같은 자리의 색 원 다섯이 또렷한 흰 테두리와 함께 그대로 있음 + 십자·점."""
    base = int(params.get("base_gray", 128))
    img, d = _new_canvas((base, base, base))
    for (cx, cy, r), col in zip(params["circles"], params["colors"]):
        d.ellipse((cx - r - 10, cy - r - 10, cx + r + 10, cy + r + 10), outline=(255, 255, 255), width=10)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=tuple(col))
    _cross(d, arm=58, width=9, color=(250, 250, 250), dot=(255, 255, 255))
    return img


CHARTS = {
    "ebbinghaus": {
        "defaults": {"center_radius": 90, "left_surround_radius": 100, "left_surround_count": 6,
                     "left_surround_dist": 195, "right_surround_radius": 45, "right_surround_count": 8,
                     "right_surround_dist": 150, "fix_r": 22},
        "draw": _draw_ebbinghaus, "result": _draw_result_ebbinghaus,
        "answer": "두 가운데 원은 같은 크기(반지름 90px)입니다.",
        "prompt_hint": "ebbinghaus illusion, two equal center circles surrounded by large left circles and small right circles, clean infographic",
    },
    "muller_lyer": {
        "defaults": {"shaft_length": 520, "fin_length": 120, "fin_angle_deg": 35, "y_top": 780, "y_bottom": 1140,
                     "fix_r": 22},
        "draw": _draw_muller_lyer, "result": _draw_result_muller_lyer,
        "answer": "두 가로선은 같은 길이(520px)입니다.",
        "prompt_hint": "muller lyer illusion, two horizontal lines of equal length, fins pointing outward on top and inward on bottom",
    },
    "hering": {
        "defaults": {"line_x": [430, 650], "line_length": 640, "radial_count": 26,
                     "panel": [70, 610, 1010, 1296], "fix_r": 22},
        "draw": _draw_hering, "result": _draw_result_hering,
        "answer": "두 세로선은 평행한 직선입니다.",
        "prompt_hint": "hering illusion, two straight parallel vertical lines on a radial line background",
    },
    "ponzo": {
        "defaults": {"bar_length": 360, "bar_half_height": 22, "bar_y_top": 760, "bar_y_bottom": 1140,
                     "vanishing_y": 400, "rail_bottom_y": 1296, "rail_bottom_x": 120,
                     "sleepers": [620, 1060, 1240], "fix_r": 22},
        "draw": _draw_ponzo, "result": _draw_result_ponzo,
        "answer": "두 막대는 같은 길이(360px)입니다.",
        "prompt_hint": "ponzo illusion, two equal horizontal bars over converging railway perspective lines",
    },
    "frazer_spiral": {
        "defaults": {"ring_count": 14, "max_radius": 430, "ring_gap": 30},
        "draw": _draw_frazer_spiral,
        "answer": "동심원입니다 — 나선이 아닙니다.",
        "prompt_hint": "frazer spiral illusion, concentric circles with small ring texture that look like a spiral",
    },
    "checker_shadow": {
        "defaults": {"square_px": 120, "grid": 6, "a_index": [2, 2], "b_index": [4, 5], "shadow_alpha": 125,
                     "fix_r": 22},
        "draw": _draw_checker_shadow, "result": _draw_result_checker_shadow,
        "answer": "A와 B 사각형은 같은 회색(RGB 120,120,122)입니다.",
        "prompt_hint": "checker shadow illusion, checkerboard with a soft circular shadow, marked squares A and B are the same gray",
    },
    "necker_cube": {
        "defaults": {"edge": 280, "offset": [150, 120], "line_width": 9},
        "draw": _draw_necker_cube,
        "answer": "앞뒤가 뒤집혀 보이는 네커 정육면체 선화입니다.",
        "prompt_hint": "necker cube wireframe line drawing on plain background, ambiguous depth",
    },
    "penrose_triangle": {
        "defaults": {"bar_width": 92, "hole_radius": 150},
        "draw": _draw_penrose_triangle,
        "answer": "실제로는 만들 수 없는 펜로즈 불가능 삼각형입니다.",
        "prompt_hint": "penrose impossible triangle, three connected beams, clean geometric infographic",
    },
}

# 2026-12-22 v3(대표님): 활성 도표를 3종→8종으로 — 잔상·움직임 3종(afterimage·motion_aftereffect·cafe_wall)에
# 체감형 기하·명도 착시 5종(hering·muller_lyer·ebbinghaus·checker_shadow·ponzo)을 더한다.
# 약한 레거시(frazer_spiral·necker_cube·penrose_triangle)는 CHARTS 에만 남기고 활성 풀에서 제외.
CHARTS.update({
    "afterimage": {
        "defaults": {"fix_r": 22, "heart_size": 560, "inner_size": 300},
        "draw": _draw_afterimage, "result": _draw_result_afterimage,
        "answer": "흰 화면에 보색(반대색) 잔상이 떠오릅니다 — 빨간 응시점 15초 응시 뒤 확인.",
        "prompt_hint": "complementary color afterimage, bright cyan and magenta heart on black with red center fixation dot, eye test",
    },
    "motion_aftereffect": {
        "defaults": {"fix_r": 22, "turns": 5, "band": 30, "gap_per_turn": 56, "r_start": 24},
        "draw": _draw_motion_aftereffect, "result": _draw_result_motion,
        "answer": "정지한 회색 화면(또는 손등)이 계속 움직이는 것처럼 보입니다(움직임 잔상).",
        "prompt_hint": "black and white hypnotic spiral motion aftereffect with center fixation dot, optical illusion",
    },
    "cafe_wall": {
        "defaults": {"fix_r": 22, "rows": 8, "pitch": 84, "brick_h": 74, "brick_w": 216, "mortar": 10},
        "draw": _draw_cafe_wall, "result": _draw_result_cafe_wall,
        "answer": "회색 가로줄눈은 모두 곧은 평행선입니다 — 기울어 보이는 것은 착시.",
        "prompt_hint": "cafe wall illusion, offset rows of black and white bricks with gray mortar lines that look slanted",
    },
})
# 2026-12-24 v4(대표님 「2편 폐기 + 전체 이력 제외·도표 확장(8→14종) 의뢰」): 신규 6종을 더해 활성 도표를 14종으로.
# 신규 6종 = hermann_grid(허먼 격자) · scintillating_grid(섬광 격자) · zollner(촐너) ·
#            poggendorff(포겐도르프) · kanizsa_triangle(카니자 삼각형) · jastrow(야스트로우)
CHARTS.update({
    "hermann_grid": {
        "defaults": {"cols": 5, "rows": 5, "square": 132, "gap": 48, "top_y": 330, "fix_r": 22},
        "draw": _draw_hermann_grid, "result": _draw_result_hermann_grid,
        "answer": "교차점의 회색 점은 실제로 없습니다 — 흰 길이 십자로 만날 뿐입니다.",
        "prompt_hint": "hermann grid illusion, black squares separated by white crossroads, faint gray dots appear at intersections",
    },
    "scintillating_grid": {
        "defaults": {"cols": 5, "rows": 5, "square": 132, "line_w": 30, "dot_r": 15, "top_y": 330, "fix_r": 22},
        "draw": _draw_scintillating_grid, "result": _draw_result_scintillating_grid,
        "answer": "교차점의 점은 계속 흰색입니다 — 까맣게 반짝이는 점은 착시입니다.",
        "prompt_hint": "scintillating grid illusion, dark squares with gray lines and white dots at intersections where dark flashes appear",
    },
    "zollner": {
        "defaults": {"rows": 5, "row_gap": 135, "top_y": 520, "x0": 150, "x1": 930, "line_w": 12,
                     "hatch_len": 50, "hatch_gap": 62, "hatch_angle_deg": 45, "fix_r": 22},
        "draw": _draw_zollner, "result": _draw_result_zollner,
        "answer": "빗금을 걷어 내면 가로선 다섯은 모두 평행한 직선입니다.",
        "prompt_hint": "zollner illusion, parallel horizontal lines with alternating diagonal hatch marks that appear tilted",
    },
    "poggendorff": {
        "defaults": {"band_x0": 480, "band_x1": 600, "band_y0": 430, "band_y1": 1250,
                     "line_x0": 120, "line_y0": 1150, "line_x1": 960, "line_y1": 530, "line_w": 12, "fix_r": 22},
        "draw": _draw_poggendorff, "result": _draw_result_poggendorff,
        "answer": "막대 뒤로 이어진 두 사선은 하나의 곧은 직선입니다.",
        "prompt_hint": "poggendorff illusion, a diagonal line interrupted by a vertical band, the two segments look misaligned",
    },
    "kanizsa_triangle": {
        "defaults": {"disc_r": 105, "cut_half_deg": 30, "top": [540, 570], "left": [285, 1110],
                     "right": [795, 1110], "fix_r": 22},
        "draw": _draw_kanizsa_triangle, "result": _draw_result_kanizsa_triangle,
        "answer": "밝은 삼각형은 그려지지 않았습니다 — 잘린 검은 원 세 개가 만든 착시입니다.",
        "prompt_hint": "kanizsa triangle illusion, three black pac-man discs with wedge cuts pointing inward forming an illusory bright triangle",
    },
    "jastrow": {
        "defaults": {"r_in": 120, "r_out": 300, "span_deg": 120, "center_y_top": 500, "gap": 0, "fix_r": 22},
        "draw": _draw_jastrow, "result": _draw_result_jastrow,
        "answer": "위아래 두 곡면 조각은 같은 크기(안쪽 120px·바깥 300px·각도 120도)입니다.",
        "prompt_hint": "jastrow illusion, two identical curved ring sectors stacked one above the other, the lower one looks bigger",
    },
    "troxler_fading": {
        "defaults": {"base_gray": 128, "blur": 32, "alpha": 164, "desat": 0.18, "fix_r": 22,
                     "circles": [[540, 505, 96], [303, 640, 70], [777, 640, 70], [172, 1024, 84], [908, 1024, 84]],
                     "colors": [[206, 232, 84], [246, 176, 84], [150, 132, 238], [84, 206, 232], [236, 120, 208]]},
        "draw": _draw_troxler_fading, "result": _draw_result_troxler_fading,
        "answer": "가장자리의 색 원 다섯은 사라진 것이 아닙니다 — 응시점을 계속 볼 때 변하지 않는 자극을 뇌가 지워 버린 것(트록슬러 페이딩)입니다.",
        "prompt_hint": "troxler fading illusion, five soft blurred pastel color circles around a sharp red center fixation dot on mid gray background, eye fatigue test",
    },
})

ACTIVE_CHARTS = ("afterimage", "motion_aftereffect", "cafe_wall",
                  "hering", "muller_lyer", "ebbinghaus", "checker_shadow", "ponzo",
                  "hermann_grid", "scintillating_grid", "zollner", "poggendorff",
                  "kanizsa_triangle", "jastrow", "troxler_fading")

CHART_HINTS = (
    ("afterimage", ("afterimage", "after-image", "after image", "잔상", "보색", "flag", "heart", "깃발", "하트")),
    ("motion_aftereffect", ("motion aftereffect", "motion", "spiral", "rotat", "snake", "움직임", "회전", "소용돌이", "나선")),
    ("cafe_wall", ("cafe wall", "café wall", "cafe", "카페", "벽돌", "줄눈", "기울", "parallel")),
    ("hering", ("hering", "헤링", "방사선", "radial", "bowed", "휘어")),
    ("muller_lyer", ("muller", "müller", "뮐러", "뮬러", "라이어", "lyer", "화살", "깃")),
    ("ebbinghaus", ("ebbinghaus", "에빙하우스", "surround", "원 크기", "둘레 원")),
    ("checker_shadow", ("checker shadow", "checkerboard", "checker", "체커", "체크무늬", "그림자", "shadow", "same gray", "같은 회색")),
    ("ponzo", ("ponzo", "폰조", "railway", "기찻길", "철로", "perspective", "원근")),
    ("hermann_grid", ("hermann", "허먼 격자", "허만 격자")),
    ("scintillating_grid", ("scintillating", "섬광 격자", "섬광격자")),
    ("zollner", ("zollner", "촐너", "쫄너", "빗금")),
    ("poggendorff", ("poggendorff", "포겐도르프", "포겐돌프")),
    ("kanizsa_triangle", ("kanizsa", "카니자", "팩맨")),
    ("jastrow", ("jastrow", "야스트로")),
    ("troxler_fading", ("troxler", "트록슬러", "트록슬", "fading", "fade", "vanish", "disappear", "사라", "페이딩")),
)


def chart_types() -> list:
    return list(ACTIVE_CHARTS)


def pick_chart(topic: str = "", memo: str = "", seed: int = 0, exclude=()) -> str:
    """주제·메모에서 체감형 도표 종류를 고른다 — 활성 15종만.
    2026-12-24: exclude 는 '전체 공개 이력에서 이미 쓴 종류'를 최신 사용 순(맨 앞=가장 최근)으로 넘긴다.
      · 아직 안 쓴 종류가 있으면 그 안에서만 고른다 — seed 로 `random.Random(seed).randrange` 균등 선택
        (기존 `pool[seed % len(pool)]` 은 해시 seed 가 0, 1, 2… 로 몰리면 늘 맨 앞만 뽑혀 편중됐다).
      · 전 종을 다 썼으면 LRU — exclude 의 맨 뒤(가장 오래 안 쓴 종류)부터 순환한다.
      · 힌트(topic·memo 키워드)는 아직 안 쓴 종류일 때만 쓴다.
    """
    skip = {str(x) for x in (exclude or ()) if str(x) in ACTIVE_CHARTS}
    text = (str(topic or "") + " " + str(memo or "")).lower()
    for key, words in CHART_HINTS:
        if key in ACTIVE_CHARTS and key not in skip and any(w in text for w in words):
            return key
    pool = [k for k in ACTIVE_CHARTS if k not in skip]
    if pool:
        return pool[random.Random(int(seed or 0)).randrange(len(pool))]
    lru = [str(x) for x in reversed(list(exclude or ())) if str(x) in ACTIVE_CHARTS]
    if lru:
        return lru[0]
    return ACTIVE_CHARTS[0]


# 2026-12-21: 체감형 도표는 화면 정중앙(응시점 540,960) 좌표로 직접 그린다 — 상단 이동(_shift_up) 제거


def _render(chart_type: str, seed: int = 0):
    key = chart_type if chart_type in ACTIVE_CHARTS else "afterimage"
    params = dict(CHARTS[key]["defaults"])
    params["seed"] = int(seed or 0)
    params["fix_x"] = FIX_X
    params["fix_y"] = FIX_Y
    rng = random.Random(int(seed or 0) + sum(ord(c) for c in key))
    img = CHARTS[key]["draw"](rng, params).convert("RGB")
    return key, params, img


def _evidence(key, params, answer_hint, img_path, extra=None):
    raw = img_path.read_bytes()
    ev = {"type": key, "parameters": params, "answer": CHARTS[key]["answer"],
          "prompt_hint": CHARTS[key]["prompt_hint"], "width": W, "height": H,
          "template_version": TEMPLATE_VERSION, "seed": int(params.get("seed") or 0),
          "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "path": str(img_path)}
    if extra:
        ev["parameters"] = dict(params, **extra)
    return ev


def generate_chart(chart_type: str, out_path, seed: int = 0) -> dict:
    """2컷 응시 도표(전체·응시점 포함, 1080×1920 JPEG) 생성 → evidence dict 반환."""
    key, params, img = _render(chart_type, seed)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=95)
    return _evidence(key, params, CHART_HINTS, out)


def generate_chart_zoom(chart_type: str, out_path, seed: int = 0, cut: int = 1) -> dict:
    """1·3컷 — cut=1: 1컷 훅 도표(2컷 응시 도표와 같은 1.0배 전체 크기 — 컷 1→2 전환 때 도형·배경이 튀지 않게 통일)
    cut=2: 3컷 결과 확인 화면(템플릿별 흰 화면·회색 화면·정렬 확인선)
    cut=3: 0.82배(레거시)."""
    key, params, img = _render(chart_type, seed)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if int(cut) == 2:
        CHARTS[key]["result"](params).save(out, "JPEG", quality=95)
        return _evidence(key, params, CHART_HINTS, out, extra={"cut": 2, "stage": "result"})
    if int(cut) == 1:
        # 2026-12-25 CT — 1컷 훅 도표도 2컷 응시 도표와 같은 전체(1.0배) 크기로 그린다(배율 차이로 생기던 컷 1→2 좌표·밝기 튐 제거)
        img.save(out, "JPEG", quality=95)
        return _evidence(key, params, CHART_HINTS, out, extra={"zoom": 1.0, "cut": 1, "fit": "full", "scale": 1.0})
    scale = 0.82
    nw, nh = int(round(W * scale)), int(round(H * scale))
    small = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), img.getpixel((0, 0)))
    canvas.paste(small, ((W - nw) // 2, (H - nh) // 2))
    canvas.save(out, "JPEG", quality=95)
    return _evidence(key, params, CHART_HINTS, out, extra={"zoom": scale, "cut": int(cut), "fit": "full", "scale": scale})


def validate_evidence(ev: dict, path: str = "") -> list:
    """자동 코드 검증 — 문제 목록(빈 목록이면 통과). OCR 없이 스키마·수치만 본다."""
    problems = []
    if not isinstance(ev, dict):
        return ["evidence 없음"]
    key = str(ev.get("type") or "")
    if key not in ACTIVE_CHARTS:
        problems.append("type")
    if ev.get("template_version") != TEMPLATE_VERSION:
        problems.append("template_version")
    if not str(ev.get("answer") or "").strip():
        problems.append("answer")
    params = ev.get("parameters")
    if not isinstance(params, dict) or not params:
        problems.append("parameters")
    else:
        for k in (CHARTS.get(key) or {}).get("defaults") or {}:
            if k not in params:
                problems.append("param:" + k)
    p = Path(path or ev.get("path") or "")
    if not p.is_file() or p.stat().st_size < 4000:
        problems.append("file")
    return problems


# ============================================================ 등대지기·벡터 뉴스 인포그래픽 (2026-12-21 · 2026-12-26 UD 통일 디자인)
# 2026-12-25 FN — 카드 3채널 글꼴 교체(맑은 고딕 → Pretendard): 저장소 동봉 Pretendard 최우선 · 없으면 시스템 Pretendard → 맑은 고딕 폴백
# 2026-12-26 UD — 등대·벡터 카드 디자인 통일: 공통 뼈대(맨 위 채널 표시 → 근거 표 → 큰 핵심 숫자 → 짧은 사실 2줄 → 테두리 요약 박스 → 출처·푸터)
#   · 벡터 = 딥네이비 배경 + 노란 핵심 숫자 + 골드 테두리(3번째 스타일) · 등대 = 따뜻한 크림 배경 + 갈색 + 흰 코어 카드(4번째 구조 · 1·2 색·글꼴 통합)
CARD_FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
NEWS_FONT_PATHS = (str(CARD_FONT_DIR / "Pretendard-Bold.otf"), r"C:\Windows\Fonts\Pretendard-Bold.otf", r"C:\Windows\Fonts\malgunbd.ttf", r"C:\Windows\Fonts\malgun.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
NEWS_TEMPLATE_VERSION = "2026-12-30.v9"   # 2026-12-30 LH v9 — 등대 5번 구조 그리드 세이프존(150~1770) · 상단 노치·카드 262 · 하단 요약 박스 제거(낭독 자막 중복) · 출처·푸터 1622·1664 · 벡터 v8 그대로
NEWS_CARD_THEMES = {
    "lighthouse": {"tag": "등대지기", "label": "등대지기", "acc": (150, 72, 50), "header_txt": (255, 255, 255),
                   "bg": (250, 246, 238), "plate": (238, 232, 220), "card": (255, 253, 248),
                   "ink": (33, 37, 45), "muted": (104, 94, 84), "metric": (150, 72, 50), "line": (214, 198, 178),
                   "tbl_head": (238, 232, 220), "tbl_head_txt": (110, 58, 40), "tbl_row": (255, 252, 246), "tbl_txt": (33, 37, 45),
                   "box_bg": (255, 253, 248), "box_txt": (33, 37, 45), "box_hi": (150, 72, 50),
                   "source": (52, 48, 44), "footer": (100, 94, 86)},
    "vector": {"tag": "Vector Rider Lab", "label": "벡터 라이더 랩", "acc": (255, 202, 46), "header_txt": (255, 202, 46),
               "bg": (10, 20, 30), "plate": (22, 34, 50), "card": (17, 27, 40),
               "ink": (240, 244, 250), "muted": (156, 170, 188), "metric": (255, 202, 46), "line": (46, 62, 82),
               "tbl_head": (36, 50, 68), "tbl_head_txt": (216, 226, 238), "tbl_row": (28, 40, 56), "tbl_txt": (246, 249, 252),
               "box_bg": (16, 26, 40), "box_txt": (246, 249, 252), "box_hi": (255, 202, 46),
               "source": (163, 176, 192), "footer": (128, 142, 160)},
}
NEWS_METRIC_UNITS = (
    ("조\\s*원", 10 ** 12, "amount"), ("억\\s*원", 10 ** 8, "amount"), ("만\\s*원", 10 ** 4, "amount"), ("천\\s*원", 10 ** 3, "amount"),
    ("만\\s*명", 10 ** 4, "count"), ("만\\s*건", 10 ** 4, "count"), ("만\\s*개", 10 ** 4, "count"), ("만\\s*곳", 10 ** 4, "count"), ("만\\s*회", 10 ** 4, "count"),
    ("개국", 1, "count"), ("곳", 1, "count"), ("명", 1, "count"), ("건", 1, "count"), ("개(?!월)", 1, "count"), ("배", 1, "count"), ("회", 1, "count"),
    ("층", 1, "count"), ("위(?!해|원|한)", 1, "count"), ("등", 1, "count"), ("세(?!대|계|트)", 1, "count"),
    ("시간", 3600, "measure"), ("분(?!야|기|석)", 60, "measure"), ("초(?!등|고|기)", 1, "measure"), ("km", 1000, "measure"),
    ("m(?![A-Za-z])", 1, "measure"), ("℃", 1, "measure"), ("원", 1, "amount"), ("달러", 1, "amount"),
    ("%p", 1, "percent"), ("%\\s*포인트", 1, "percent"), ("%", 1, "percent"), ("조(?!각|류|정|치|사|합)", 10 ** 12, "amount"), ("억(?!지|압|울)", 10 ** 8, "amount"),
)
NEWS_DATE_TOKEN_RE = re.compile(r"^(?:\d{4}년|\d{1,2}월|\d{1,2}일|\d{4}-\d{1,2}-\d{1,2})$")
NEWS_UNIT_ALT = "|".join(pat for pat, _m, _f in NEWS_METRIC_UNITS)
NEWS_UNIT_INFO = {pat.split("(?")[0].replace("\\s*", "").replace("\\", ""): (mul, fam) for pat, mul, fam in NEWS_METRIC_UNITS}
NEWS_NUM_PAT = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
NEWS_METRIC_RE = re.compile(r"(?<![\d,])([-−]?)(" + NEWS_NUM_PAT + r")\s*(" + NEWS_UNIT_ALT + ")")
NEWS_NUM_GRP = "(?:" + NEWS_NUM_PAT + ")"
NEWS_RANGE_RE = re.compile(r"(?<![\d,])([-−]?" + NEWS_NUM_GRP + r")\s*(?:만|천|억|조)?\s*[~∼～–]\s*([-−]?" + NEWS_NUM_GRP + r")\s*(" + NEWS_UNIT_ALT + ")")
NEWS_RANGE2_RE = re.compile(r"(?<![\d,])([-−]?" + NEWS_NUM_GRP + r")\s*(" + NEWS_UNIT_ALT + r")\s*[~∼～–]\s*([-−]?" + NEWS_NUM_GRP + r")\s*(" + NEWS_UNIT_ALT + r")")
NEWS_COMBO_JO_RE = re.compile(r"(?<![\d,])(\d+(?:\.\d+)?)\s*조\s*(\d[\d,]*(?:\.\d+)?)\s*억\s*원?")
NEWS_COMBO_HOUR_RE = re.compile(r"(?<![\d,])(\d+)\s*시간\s*(\d+)\s*분")
NEWS_COMBO_MAN_RE = re.compile(r"(?<![\d,])(\d+)\s*만\s*(\d[\d,]*)\s*원")
NEWS_FAMILY_RANK = {"amount": 0, "percent": 1, "count": 2, "measure": 3}
NEWS_LABEL_STOP = {"약", "최대", "최소", "이상", "이하", "정도", "가량", "내외", "꼴", "월", "일", "년", "매", "당", "연", "총", "기준", "부터", "까지", "오전", "오후", "단", "한", "만"}


def _news_norm_span(s: str) -> str:
    return " ".join(str(s or "").replace("−", "-").split()).replace("% 포인트", "%포인트")


def _news_unit_info(unit: str) -> tuple:
    key = re.sub(r"\s+", "", str(unit or ""))
    return NEWS_UNIT_INFO.get(key, (1, "count"))


def _news_scan_metrics(text: str, src: str) -> list:
    """한 텍스트(제목 또는 사실 한 줄)에서 핵심 숫자 후보를 모두 뽑는다.
    합성 표현(1조 2,000억원 · 1시간 30분 · 1만 2000원)과 범위(10~20만 원 · 10만 원~20만 원)를 먼저 잡고,
    그 안에 겹치는 낱개 숫자는 건너뛴다. 음수 부호(-)는 그대로 표시·비교에 쓴다."""
    t = str(text or "")
    out, spans = [], []

    def _used(pos, end):
        return any(a < end and pos < b for a, b in spans)

    for m in NEWS_COMBO_JO_RE.finditer(t):
        val = float(m.group(1)) * 10 ** 12 + float(m.group(2).replace(",", "")) * 10 ** 8
        out.append({"text": _news_norm_span(m.group(0)), "value": val, "family": "amount", "src": src, "pos": m.start()})
        spans.append((m.start(), m.end()))
    for m in NEWS_COMBO_HOUR_RE.finditer(t):
        if _used(m.start(), m.end()):
            continue
        val = int(m.group(1)) * 3600 + int(m.group(2)) * 60
        out.append({"text": _news_norm_span(m.group(0)), "value": val, "family": "measure", "src": src, "pos": m.start()})
        spans.append((m.start(), m.end()))
    for m in NEWS_COMBO_MAN_RE.finditer(t):
        if _used(m.start(), m.end()):
            continue
        val = int(m.group(1)) * 10 ** 4 + int(m.group(2).replace(",", ""))
        out.append({"text": _news_norm_span(m.group(0)), "value": val, "family": "amount", "src": src, "pos": m.start()})
        spans.append((m.start(), m.end()))
    for rx, gi_unit, gi_hi in ((NEWS_RANGE_RE, 3, 2), (NEWS_RANGE2_RE, 4, 3)):
        for m in rx.finditer(t):
            if _used(m.start(), m.end()):
                continue
            mul, fam = _news_unit_info(m.group(gi_unit))
            val = float(m.group(gi_hi).replace(",", "").replace("−", "-")) * mul
            out.append({"text": _news_norm_span(m.group(0)), "value": val, "family": fam, "src": src, "pos": m.start()})
            spans.append((m.start(), m.end()))
    for m in NEWS_METRIC_RE.finditer(t):
        if _used(m.start(), m.end()):
            continue
        sign = m.group(1)
        raw = sign + m.group(2)
        num = float(raw.replace(",", "").replace("−", "-"))
        mul, fam = _news_unit_info(m.group(3))
        out.append({"text": _news_norm_span(m.group(0)), "value": num * mul, "family": fam, "src": src, "pos": m.start()})
    return out


def _news_label(pre_text: str) -> str:
    """숫자 앞말(라벨) — 마지막 낱말 하나. '약·최대·이상·월' 같은 수식어·시간 단위는 건너뛴다."""
    toks = [t for t in re.split(r"[\s,·()\[\]]+", str(pre_text or "").strip()) if t]
    while toks:
        w = re.sub(r"[^\w가-힣]", "", toks[-1])
        if not w or w in NEWS_LABEL_STOP or any(ch.isdigit() for ch in w):
            toks.pop()
            continue
        return w[:10]
    return ""


def _news_metric_pick(title: str, facts: list) -> tuple:
    """뉴스 카드 한가운데 큰 '핵심 숫자·키워드' 1개 → (표시 글자, 앞말, 출처 'title'|'facts'|'keyword', 사실 줄 번호).
    제목과 사실 줄 **전체**에서 숫자 후보를 모아 ⑴ 단위 패밀리 우선순위(금액 → % → 수량 → 시간·길이) ⑵ 같은 패밀리 안 값 환산 최댓값
    ⑶ 같으면 제목 우선 ⑷ 먼저 나온 자리 순으로 하나를 고른다. 숫자가 어디에도 없으면 제목 키워드(— 앞부분 · 날짜 토큰 제외)."""
    cands = _news_scan_metrics(title, "title")
    for i, f in enumerate(facts or []):
        cands += _news_scan_metrics(f, f"facts:{i}")
    if cands:
        best = sorted(cands, key=lambda c: (NEWS_FAMILY_RANK.get(c["family"], 9), -c["value"],
                                             0 if c["src"] == "title" else 1, c["pos"]))[0]
        if best["src"] == "title":
            label = _news_label(title[:best["pos"]])
            return best["text"], label, "title", -1
        idx = int(best["src"].split(":")[1])
        label = _news_label(str(facts[idx])[:best["pos"]])
        return best["text"], label, "facts", idx
    kw = re.split(r"\s*[—–\-:]\s*", str(title or ""))[0].strip() or " ".join(str(title or "").split())
    kw = " ".join(t for t in kw.split() if not NEWS_DATE_TOKEN_RE.match(t)).strip() or kw
    return kw[:14], "", "keyword", -1


def generate_news_infographic(title: str, facts: list, source_name: str, source_date: str, out_path,
                              index: int = 1, total: int = 1, tag: str = "",
                              channel: str = "lighthouse") -> dict:
    """기사 사실 기반 1080×1920 뉴스 인포그래픽 카드 — 2026-12-27 UD v8 '세로 100% 풀프레임'.
    · 공통: 세로 1080×1920 전체를 배경으로 채우고, y 1320~1690 은 하단 낭독 자막 자리로 비워 둔다(card_motion 이 자막을 그린다).
    · 벡터(4번 구조): 딥네이비 + 골드 테두리 · 상단 근거 표(출처·기사일자·핵심 수치 3열) · 초대형 노란 핵심 숫자/키워드 ·
      사실 2줄 · 하단 골드 테두리 요약 박스(제목+핵심) · 출처·푸터.
    · 등대지기(5번 구조 + 1번 바탕색/글꼴): 따뜻한 크림 바탕 · 둥근 흰 카드 안에 작은 라벨 → 초대형 핵심어/수치 → 가로선 →
      설명 → 강조 수치 → 부연 설명(근거 표 없음) · 하단 요약 박스(실제 핵심 요약 문장) · 출처·푸터.
    """
    from PIL import Image, ImageDraw, ImageFont
    import sys as _sys
    _scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    if _scripts not in _sys.path:
        _sys.path.insert(0, _scripts)
    from shorts_assembler import clean_text, dedupe_lines, wrap_words
    font_path = next((fp for fp in NEWS_FONT_PATHS if Path(fp).is_file()), "")
    F = lambda sz: ImageFont.truetype(font_path, sz) if font_path else ImageFont.load_default()
    ch = str(channel or "lighthouse")
    th = NEWS_CARD_THEMES.get(ch, NEWS_CARD_THEMES["lighthouse"])
    is_vec = ch == "vector"
    tag = clean_text(str(tag or "").strip() or th["tag"])
    title = clean_text(str(title or ""))
    src_name = clean_text(str(source_name or "").strip() or "언론사 미상")
    src_date = clean_text(str(source_date or "").strip() or "기사일자 미상")
    items = dedupe_lines([clean_text(x) for x in (facts or [])], 3)
    if not title:
        title = items[0] if items else "카드 요약"
    if not items:
        items = [title]
    metric, label, metric_src, metric_idx = _news_metric_pick(title, items)
    if not str(metric or "").strip():
        metric, label, metric_src, metric_idx = (title or "요약")[:10], "", "keyword", -1
    if metric_src == "facts" and 0 <= metric_idx < len(items):
        items = [x for j, x in enumerate(items) if j != metric_idx] or items
    bullets = [x for x in items if x and x != title and x != metric][:2]
    summary_hi = (label + " " + metric).strip() if (label and metric_src != "keyword") else (bullets[0] if bullets else metric)

    img = Image.new("RGB", (W, H), th["bg"])
    d = ImageDraw.Draw(img)
    acc, bg, card = th["acc"], th["bg"], th["card"]
    ink, muted = th["ink"], th["muted"]
    mel = []

    def _fit(text, hi, lo, max_w, step=4):
        s = int(hi)
        while s - step >= lo and d.textlength(text, font=F(s)) > max_w:
            s -= step
        return s

    def _ell(text, size, max_w):
        """한 줄에 안 들어가면 글자 끝을 줄여 '…' 를 붙인다(무음 잘림 금지)."""
        t = str(text or "")
        while t and d.textlength(t + "…", font=F(size)) > max_w:
            t = t[:-1].rstrip()
        return (t + "…") if t else "…"

    def _wrap_n(text, size, max_w, max_lines=2):
        lines = wrap_words(text, F(size), max_w, d)
        if len(lines) > max_lines:
            lines = lines[:max_lines - 1] + [_ell(" ".join(lines[max_lines - 1:]), size, max_w)]
        return lines

    def _fit_wrap(text, hi, lo, max_w, max_lines=2, step=4):
        s = int(hi)
        while s - step >= lo and len(wrap_words(text, F(s), max_w, d)) > max_lines:
            s -= step
        return s, _wrap_n(text, s, max_w, max_lines)

    def _one_line(text, hi, lo, max_w, step=4):
        s = _fit(text, hi, lo, max_w, step)
        return (text if d.textlength(text, font=F(s)) <= max_w else _ell(text, s, max_w)), s

    def _ct(y, text, size, fill):
        tw = d.textlength(text, font=F(size))
        d.text(((W - tw) / 2, y), text, font=F(size), fill=fill)
        return y

    # ---- 1) 바깥 노치 + 맨 위 채널 표시 (header)
    # 2026-12-30 LH — 등대지기만 Shorts 그리드 2:3 중앙 크롭 세이프존(y 150~1770) 안으로: 노치·eyebrow 12→168(상단 잘림 0). 벡터는 그대로.
    _hdr = 12 if is_vec else 168
    d.rounded_rectangle([486, _hdr, 594, _hdr + 34], radius=16, outline=(th["line"] if is_vec else acc), width=3, fill=bg)
    d.rounded_rectangle([510, _hdr + 12, 570, _hdr + 19], radius=4, fill=acc)
    _eyebrow = f"{tag} · {index}/{total}"
    _ct(_hdr + 42, _eyebrow, _fit(_eyebrow, 34, 24, 820), acc)
    mel.append({"role": "header", "rect": [0, 0, W, _hdr + 100], "fill": list(bg), "anim": "wipe", "text": _eyebrow})

    if is_vec:
        # ============================================================ 벡터 라이더 랩 — 4번(79.4%) 구조 · 세로 100% 풀프레임
        d.rounded_rectangle([36, 44, 1044, 1892], radius=44, outline=th["line"], width=3)      # 세로 전체 골드 테두리
        card_top, card_bot = 122, 1010
        d.rounded_rectangle([72, card_top, 1008, card_bot], radius=34, fill=card, outline=th["line"], width=2)
        cx0, cx1 = 120, 960
        cw = cx1 - cx0
        # 2-a) 제목 — 근거 표 위 머리말 (1~2줄)
        t_sz, t_lines = _fit_wrap(title, 50, 30, cw, 2)
        t_step = int(t_sz * 1.26)
        y = card_top + 26
        tb = None
        for ln in t_lines:
            tw = d.textlength(ln, font=F(t_sz))
            lb = d.textbbox(((W - tw) / 2, y), ln, font=F(t_sz))
            tb = [min(tb[0], lb[0]), min(tb[1], lb[1]), max(tb[2], lb[2]), max(tb[3], lb[3])] if tb else list(lb)
            d.text(((W - tw) / 2, y), ln, font=F(t_sz), fill=th["ink"])
            y += t_step
        mel.append({"role": "title", "rect": [max(74, int(tb[0]) - 8), int(tb[1]) - 8, min(1006, int(tb[2]) + 8), int(tb[3]) + 8],
                    "fill": list(card), "anim": "fade_up", "text": " ".join(t_lines)})
        y += 12
        # 2-b) 근거 표 (짧은 3열) — 출처·기사일자·핵심 수치
        tbl_top = y
        cap = "근거 자료"
        d.text(((W - d.textlength(cap, font=F(28))) / 2, y), cap, font=F(28), fill=muted)
        y += 42
        cols = [cx0, cx0 + 300, cx0 + 540, cx1]
        heads = ["출처", "기사일자", "핵심 수치·키워드"]
        vals = [src_name[:12], src_date[:12], metric]
        d.rectangle([cx0, y, cx1, y + 56], fill=th["tbl_head"])
        for i, htxt in enumerate(heads):
            hsz = _fit(htxt, 32, 22, cols[i + 1] - cols[i] - 20)
            tw = d.textlength(htxt, font=F(hsz))
            d.text(((cols[i] + cols[i + 1] - tw) / 2, y + (56 - hsz) // 2 - 2), htxt, font=F(hsz), fill=th["tbl_head_txt"])
        y += 62
        d.rounded_rectangle([cx0, y, cx1, y + 70], radius=12, fill=th["tbl_row"], outline=acc, width=3)
        for i, vtxt in enumerate(vals):
            vsz = _fit(vtxt, 40, 22, cols[i + 1] - cols[i] - 24)
            tw = d.textlength(vtxt, font=F(vsz))
            d.text(((cols[i] + cols[i + 1] - tw) / 2, y + (70 - vsz) // 2 - 4), vtxt, font=F(vsz), fill=th["tbl_txt"])
        tbl_bot = y + 70
        mel.append({"role": "tag", "rect": [cx0 - 10, tbl_top - 4, cx1 + 10, tbl_bot + 8], "fill": list(card),
                    "anim": "fade_up", "text": cap + " " + " ".join(vals)})
        # 2-c) 짧은 사실 2줄 — 카드 하단에 붙인다
        bl_plan = []
        for btxt in bullets:
            bsz = _fit(btxt, 46, 30, cw, 2)
            bln = _wrap_n(btxt, bsz, cw, 2)
            bl_plan.append((btxt, bsz, bln))
        bul_h = sum(int(bsz * 1.24) * len(bln) + 10 for _t, bsz, bln in bl_plan)
        y_bul = card_bot - 26 - bul_h
        # 2-d) 초대형 노란 핵심 숫자/키워드 — 표와 사실 줄 사이 남은 높이에 맞춰 최대 크기
        m_top, m_max_h = tbl_bot + 30, max(120, y_bul - 14 - (tbl_bot + 30))
        m_sz = 220
        while m_sz > 72:
            ml = wrap_words(metric, F(m_sz), cw, d)
            if len(ml) <= 2 and int(m_sz * 1.16) * len(ml) <= m_max_h:
                break
            m_sz -= 8
        m_lines = _wrap_n(metric, m_sz, cw, 2)
        m_step = int(m_sz * 1.16)
        y = m_top + max(0, (m_max_h - m_step * len(m_lines)) // 2)
        mb = None
        for ln in m_lines:
            tw = d.textlength(ln, font=F(m_sz))
            lb = d.textbbox(((W - tw) / 2, y), ln, font=F(m_sz))
            mb = [min(mb[0], lb[0]), min(mb[1], lb[1]), max(mb[2], lb[2]), max(mb[3], lb[3])] if mb else list(lb)
            d.text(((W - tw) / 2, y), ln, font=F(m_sz), fill=th["metric"])
            y += m_step
        mel.append({"role": "emphasis", "rect": [max(90, int(mb[0]) - 12), int(mb[1]) - 12, min(990, int(mb[2]) + 12), min(card_bot, int(mb[3]) + 12)],
                    "fill": list(card), "anim": "fade_up", "text": metric})
        y = y_bul
        for btxt, bsz, bln in bl_plan:
            bb = None
            for ln in bln:
                tw = d.textlength(ln, font=F(bsz))
                lb = d.textbbox(((W - tw) / 2, y), ln, font=F(bsz))
                bb = [min(bb[0], lb[0]), min(bb[1], lb[1]), max(bb[2], lb[2]), max(bb[3], lb[3])] if bb else list(lb)
                d.text(((W - tw) / 2, y), ln, font=F(bsz), fill=th["ink"])
                y += int(bsz * 1.24)
            mel.append({"role": "bullet", "rect": [max(80, int(bb[0]) - 8), int(bb[1]) - 6, min(1000, int(bb[2]) + 8), min(card_bot, int(bb[3]) + 6)],
                        "fill": list(card), "anim": "fade_up", "text": btxt})
            y += 10
        # ---- 3) 하단 꽉 찬 골드 테두리 요약 박스 (제목 + 핵심 숫자)
        box_x0, box_x1 = 92, 988
        box_y0, box_y1 = 1026, 1206
        d.rounded_rectangle([box_x0, box_y0, box_x1, box_y1], radius=28, fill=th["box_bg"], outline=acc, width=4)
        b_in_w = box_x1 - box_x0 - 56
        s1_ln, s1 = _one_line(title, 52, 30, b_in_w)
        tw = d.textlength(s1_ln, font=F(s1))
        d.text(((W - tw) / 2, box_y0 + 26), s1_ln, font=F(s1), fill=th["box_txt"])
        s2_ln, s2 = _one_line(summary_hi, 52, 30, b_in_w)
        tw2 = d.textlength(s2_ln, font=F(s2))
        d.text(((W - tw2) / 2, box_y0 + 98), s2_ln, font=F(s2), fill=th["box_hi"])
        mel.append({"role": "box", "rect": [box_x0 - 8, box_y0 - 8, box_x1 + 8, box_y1 + 8], "fill": list(bg),
                    "anim": "wipe", "text": s1_ln + " " + s2_ln})
        # ---- 4) 출처·푸터 (자막 자리 1320 위로)
        src_line = clean_text("출처: " + src_name + " · " + src_date)
        ft_line = f"자체 인포그래픽 · {th['label']} {index}/{total}"
        ssz = _fit(src_line, 32, 24, 880)
        tw = d.textlength(src_line, font=F(ssz))
        sb = d.textbbox(((W - tw) / 2, 1222), src_line, font=F(ssz))
        d.text(((W - tw) / 2, 1222), src_line, font=F(ssz), fill=th["source"])
        fsz = _fit(ft_line, 28, 22, 880)
        tw = d.textlength(ft_line, font=F(fsz))
        fb = d.textbbox(((W - tw) / 2, 1264), ft_line, font=F(fsz))
        d.text(((W - tw) / 2, 1264), ft_line, font=F(fsz), fill=th["footer"])
        mel.append({"role": "source", "rect": [int(sb[0]) - 8, int(sb[1]) - 8, int(sb[2]) + 8, int(sb[3]) + 8],
                    "fill": list(bg), "anim": "fade_up", "text": src_line})
        mel.append({"role": "footer", "rect": [int(fb[0]) - 8, int(fb[1]) - 8, int(fb[2]) + 8, int(fb[3]) + 8],
                    "fill": list(bg), "anim": "fade", "text": ft_line})
    else:
        # ============================================================ 등대지기 — 5번 구조 + 1번 바탕색/글꼴 · 세로 100% 풀프레임
        # 2026-12-30 LH — 그리드 2:3 크롭 세이프존(y 150~1770) 대응: 카드 100→262(상단 잘림 0) · 하단 요약 박스 제거
        #   (바로 아래 검정 낭독 자막 띠와 같은 문구가 2번 중복되던 것 → 낭독 자막 1회만) · 출처·푸터는 낭독 자막 띠 아래로.
        card_top, card_bot = 262, 1220
        d.rounded_rectangle([64, card_top, 1016, card_bot], radius=40, fill=card, outline=th["line"], width=2)
        cx0, cx1 = 110, 970
        cw = cx1 - cx0
        desc_txt = bullets[0] if len(bullets) >= 1 else ""
        hi_txt = bullets[1] if len(bullets) >= 2 else ""
        label_txt = (label or "").strip() or "오늘의 핵심"      # 5번 구조 작은 라벨 — 숫자 앞말이 없으면 기본 라벨
        # 블록 크기 먼저 계산 → 카드 안 세로 가운데 정렬
        t_sz, t_lines = _fit_wrap(title, 50, 30, cw, 2)
        t_h = int(t_sz * 1.26) * len(t_lines)
        l_sz = _fit(label_txt, 46, 30, cw) if label_txt else 0
        l_h = int(l_sz * 1.30) if label_txt else 0
        m_sz = 210
        while m_sz > 96:
            ml = wrap_words(metric, F(m_sz), cw, d)
            if len(ml) <= 2:
                break
            m_sz -= 8
        m_lines = _wrap_n(metric, m_sz, cw, 2)
        m_h = int(m_sz * 1.14) * len(m_lines)
        d_sz, d_lines = (_fit_wrap(desc_txt, 54, 34, cw, 2) if desc_txt else (0, []))
        d_h = int(d_sz * 1.26) * len(d_lines)
        h_sz, h_lines = (_fit_wrap(hi_txt, 70, 40, cw, 2) if hi_txt else (0, []))
        h_h = int(h_sz * 1.24) * len(h_lines)
        rule_h = 10
        gaps = [16, 6, 18, rule_h + 18, 20, 22]
        total_h = t_h + l_h + m_h + d_h + h_h + sum(gaps)
        y = card_top + 34 + max(0, (card_bot - 30 - (card_top + 34) - total_h) // 2)
        # 2-a) 제목 — 카드 맨 위 머리말
        tb = None
        for ln in t_lines:
            tw = d.textlength(ln, font=F(t_sz))
            lb = d.textbbox(((W - tw) / 2, y), ln, font=F(t_sz))
            tb = [min(tb[0], lb[0]), min(tb[1], lb[1]), max(tb[2], lb[2]), max(tb[3], lb[3])] if tb else list(lb)
            d.text(((W - tw) / 2, y), ln, font=F(t_sz), fill=th["ink"])
            y += int(t_sz * 1.26)
        mel.append({"role": "title", "rect": [max(70, int(tb[0]) - 8), int(tb[1]) - 8, min(1010, int(tb[2]) + 8), int(tb[3]) + 8],
                    "fill": list(card), "anim": "fade_up", "text": " ".join(t_lines)})
        y += gaps[0]
        # 2-b) 작은 라벨 (예: '기초연금') — 5번 구조 첫 줄
        if label_txt:
            lb_ = None
            tw = d.textlength(label_txt, font=F(l_sz))
            lb_ = d.textbbox(((W - tw) / 2, y), label_txt, font=F(l_sz))
            d.text(((W - tw) / 2, y), label_txt, font=F(l_sz), fill=muted)
            mel.append({"role": "tag", "rect": [max(70, int(lb_[0]) - 8), int(lb_[1]) - 8, min(1010, int(lb_[2]) + 8), int(lb_[3]) + 8],
                        "fill": list(card), "anim": "fade_up", "text": label_txt})
            y += l_h + gaps[1]
        # 2-c) 초대형 핵심어/수치 + 가로선 (emphasis 하나로 함께 등장)
        mb = None
        for ln in m_lines:
            tw = d.textlength(ln, font=F(m_sz))
            lb = d.textbbox(((W - tw) / 2, y), ln, font=F(m_sz))
            mb = [min(mb[0], lb[0]), min(mb[1], lb[1]), max(mb[2], lb[2]), max(mb[3], lb[3])] if mb else list(lb)
            d.text(((W - tw) / 2, y), ln, font=F(m_sz), fill=th["metric"])
            y += int(m_sz * 1.14)
        y += gaps[2]
        rw = min(300, cw // 3)
        d.rounded_rectangle([(W - rw) // 2, y, (W + rw) // 2, y + rule_h], radius=5, fill=acc)
        rule_top, rule_bot = y, y + rule_h
        mel.append({"role": "emphasis",
                    "rect": [max(90, min(int(mb[0]) - 12, (W - rw) // 2 - 8)), int(mb[1]) - 12,
                             min(990, max(int(mb[2]) + 12, (W + rw) // 2 + 8)), min(card_bot, rule_bot + 10)],
                    "fill": list(card), "anim": "fade_up", "text": metric})
        y = rule_bot + gaps[3]
        # 2-d) 설명 → 강조 수치 (→ 부연 설명)
        if desc_txt:
            db_ = None
            for ln in d_lines:
                tw = d.textlength(ln, font=F(d_sz))
                lb = d.textbbox(((W - tw) / 2, y), ln, font=F(d_sz))
                db_ = [min(db_[0], lb[0]), min(db_[1], lb[1]), max(db_[2], lb[2]), max(db_[3], lb[3])] if db_ else list(lb)
                d.text(((W - tw) / 2, y), ln, font=F(d_sz), fill=th["ink"])
                y += int(d_sz * 1.26)
            mel.append({"role": "bullet", "rect": [max(76, int(db_[0]) - 8), int(db_[1]) - 6, min(1004, int(db_[2]) + 8), min(card_bot, int(db_[3]) + 6)],
                        "fill": list(card), "anim": "fade_up", "text": desc_txt})
            y += gaps[4]
        if hi_txt:
            hb_ = None
            for ln in h_lines:
                tw = d.textlength(ln, font=F(h_sz))
                lb = d.textbbox(((W - tw) / 2, y), ln, font=F(h_sz))
                hb_ = [min(hb_[0], lb[0]), min(hb_[1], lb[1]), max(hb_[2], lb[2]), max(hb_[3], lb[3])] if hb_ else list(lb)
                d.text(((W - tw) / 2, y), ln, font=F(h_sz), fill=th["metric"])
                y += int(h_sz * 1.24)
            mel.append({"role": "bullet", "rect": [max(76, int(hb_[0]) - 8), int(hb_[1]) - 6, min(1004, int(hb_[2]) + 8), min(card_bot, int(hb_[3]) + 6)],
                        "fill": list(card), "anim": "fade_up", "text": hi_txt})
        # ---- 3) 2026-12-30 LH: 하단 요약 박스 제거 — 바로 아래 검정 낭독 자막 띠와 같은 문구가 2번 보이던 중복 정리(낭독 자막 1회만)
        # ---- 4) 출처·푸터 — 낭독 자막 띠(하단 1560 · 그라데이션 판 ~1610) 아래 y 1622·1664 로 내려 하단 세이프존(1770)까지 채운다
        src_line = clean_text("출처: " + src_name + " · " + src_date)
        ft_line = f"자체 인포그래픽 · {th['label']} {index}/{total}"
        ssz = _fit(src_line, 34, 24, 880)
        tw = d.textlength(src_line, font=F(ssz))
        sb = d.textbbox(((W - tw) / 2, 1622), src_line, font=F(ssz))
        d.text(((W - tw) / 2, 1622), src_line, font=F(ssz), fill=th["source"])
        fsz = _fit(ft_line, 30, 22, 880)
        tw = d.textlength(ft_line, font=F(fsz))
        fb = d.textbbox(((W - tw) / 2, 1664), ft_line, font=F(fsz))
        d.text(((W - tw) / 2, 1664), ft_line, font=F(fsz), fill=th["footer"])
        mel.append({"role": "source", "rect": [int(sb[0]) - 8, int(sb[1]) - 8, int(sb[2]) + 8, int(sb[3]) + 8],
                    "fill": list(bg), "anim": "fade_up", "text": src_line})
        mel.append({"role": "footer", "rect": [int(fb[0]) - 8, int(fb[1]) - 8, int(fb[2]) + 8, int(fb[3]) + 8],
                    "fill": list(bg), "anim": "fade", "text": ft_line})

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=95)
    raw = out.read_bytes()
    return {"type": "news_infographic", "parameters": {"seed": 0, "index": int(index), "total": int(total),
            "source_name": str(source_name or ""), "source_date": str(source_date or ""),
            "channel": str(channel or "lighthouse")},
            "answer": str(title or "")[:100], "prompt_hint": "article facts infographic with source footer",
            "width": W, "height": H, "template_version": NEWS_TEMPLATE_VERSION, "seed": 0,
            "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "path": str(out),
            "motion": {"v": 1, "card": "news", "canvas": [W, H], "panel_h": H, "bg": list(th["bg"]), "elements": mel}}


# ============================================================ 오늘의 한 장 — 생활 카드뉴스 1080×1920 (2027-01-02 OP v5 · 9:16 풀프레임)
LIFE_CARD_W, LIFE_CARD_H = 1080, 1920          # 2027-01-02 OP(v5) — 4:5(1080×1350)+검정 여백 → 9:16 전체 풀 배경
LIFE_CARD_TOTAL = 7
LIFE_CARD_TEMPLATE_VERSION = "2027-01-02.v5"   # 2027-01-02 OP — 9:16 풀프레임(검정 여백 0) · 글자 25~35% 확대 · 줄·항목 간격 확보
LIFE_CARD_HEADER_H = 150                  # 2026-12-25 CT(v2) — 상단 채널 고유 그린 헤더 바 높이
LIFE_CARD_BG = (247, 246, 241)        # #F7F6F1 (글자 대비 14.34:1)
LIFE_CARD_INK = (31, 36, 48)          # #1F2430
LIFE_CARD_ACCENT = (150, 236, 132)    # #96EC84 (기존 가끔 강조색 · 위 글자는 #1F2430 만)
LIFE_CARD_MUTED = (96, 100, 110)       # 2026-12-24 CN(v1.2) — 보조 글자 대비 #F7F6F1 대비 5.47:1 (옛 (110,114,124) 4.45:1 < 4.5 미달)
LIFE_CARD_MARGIN = 48                  # 2027-01-02 OP(v5) — 좌우 여백 60→48(가용 폭 984 · 최소 40 이상)
# 2027-01-02 OP(v5) — 글자 한도 기존 대비 25~35% 확대(하한 포함): 128→164 · 92→120 · 56→72 · 64→84
LIFE_CARD_LIMITS = {"cover_title": (88, 164), "cover_sub": (36, 62), "head": (72, 120),
                    "bullet": (56, 72), "summary": (56, 72), "cta": (48, 84)}
LIFE_CARD_TAG = "오늘의 한 장"
LIFE_CARD_FOOTER = "자체 제작 카드뉴스 · 오늘의 한 장"
LIFE_CARD_BANNED = ("무료", "0원")
LIFE_CARD_TAG_SIZE = 64                # 2027-01-02 OP(v5) — 헤더 태그 54→64
LIFE_CARD_PAGE_SIZE = 56               # 2027-01-02 OP(v5) — 쪽번호 46→56
LIFE_CARD_FOOTER_SIZE = 38             # 2027-01-02 OP(v5) — 푸터 32→38


def _life_card_banned(text: str) -> str:
    """금지어 — '무료' 와 단독 '0원'(150원 오탐 금지 · CN-6/N3-2 경계 검사와 같은 규칙: 숫자·점 뒤에 바로 붙은 0 은 금액이라 제외)."""
    import re as _re
    s = str(text or "")
    if "무료" in s:
        return "무료"
    if _re.search(r"(?<![\d.,])0\s*원", s):
        return "0원"
    return ""


def _life_title_wrap(draw, text: str, font, max_w: int, max_chars: int = 0) -> list[str]:
    """표지 제목 어절 줄바꿈 — 2줄이면 어절 경계에서 앞뒤 균형이 가장 고른 지점으로 나눈다(예: '2027년 복권' / '확 바뀐다')."""
    from shorts_assembler import wrap_words
    lines = wrap_words(text, font, max_w, draw, max_chars)
    words = str(text or "").replace("\n", " ").split()
    if len(lines) == 2 and len(words) >= 2:
        best = None
        for k in range(1, len(words)):
            a, b = " ".join(words[:k]), " ".join(words[k:])
            if draw.textlength(a, font=font) > max_w or draw.textlength(b, font=font) > max_w:
                continue
            if max_chars and (len(a) > max_chars or len(b) > max_chars):
                continue
            gap = abs(draw.textlength(a, font=font) - draw.textlength(b, font=font))
            if best is None or gap < best[0]:
                best = (gap, [a, b])
        if best:
            return best[1]
    return lines


def _life_fit(draw, text: str, font_fn, max_w: int, high: int, low: int, max_lines: int, max_chars: int = 0,
              balanced: bool = False):
    """카드 글자 맞춤 — high→low 로 4px씩 자동 축소, 하한에서도 max_lines 를 넘으면 ValueError(반려)."""
    from shorts_assembler import wrap_words
    size = int(high)
    while size >= int(low):
        if balanced:
            lines = _life_title_wrap(draw, text, font_fn(size), max_w, max_chars)
        else:
            lines = wrap_words(text, font_fn(size), max_w, draw, max_chars)
        if 0 < len(lines) <= max_lines:
            return size, lines
        size -= 4
    raise ValueError(f"card_overflow — {max_lines}줄 상한({low}px): {str(text)[:40]!r}")


def generate_life_card(kind: str, data: dict, out_path, *, index: int = 1, total: int = LIFE_CARD_TOTAL) -> dict:
    """오늘의 한 장 카드뉴스 — 1080×1920 카드 1장(kind: cover|body|summary|cta)을 그려 JPEG 로 저장한다.

    글자는 shorts_assembler 공통 글자 틀(clean_text·wrap_words)만 쓴다(□ 금지·어절 개행).
    2026-12-24 CN(v1.3): 중복 불릿·요약은 확정 규격표(§2-7)가 허용하므로 dedupe_lines 로 줄이지 않는다 — 검증을 통과한 입력은 렌더에서 변형되지 않는다.
    2026-12-25 CT(v2): 상단 채널 고유 그린 헤더 바(오늘의 한 장 · n/7) · 본문 가운데 정렬 + 세로 중앙 배치 · 푸터 가운데 정렬.
    2027-01-02 OP(v5): 4:5 카드 + 검정 여백을 없애고 9:16 전체(1080×1920)를 연한 아이보리로 채운다 · 글자 25~35% 확대 · 줄·항목 간격 확보.
    색: 배경 #F7F6F1 · 글자 #1F2430 · 강조 #96EC84(강조 위 글자는 #1F2430 만 — 흰 글자 금지).
    자동 축소는 하한까지만 — 하한에서도 줄 수를 넘거나 금지어(무료·0원)가 있으면 ValueError(반려).
    """
    from PIL import Image, ImageDraw, ImageFont
    import sys as _sys
    _scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    if _scripts not in _sys.path:
        _sys.path.insert(0, _scripts)
    from shorts_assembler import clean_text, wrap_words
    kind = str(kind or "").strip().lower()
    if kind not in ("cover", "body", "summary", "cta"):
        raise ValueError("life_card kind 는 cover|body|summary|cta")
    data = data if isinstance(data, dict) else {}
    font_path = next((fp for fp in NEWS_FONT_PATHS if Path(fp).is_file()), "")
    if not font_path:
        raise ValueError("폰트 없음 — 카드 렌더 불가")
    F = lambda sz: ImageFont.truetype(font_path, sz)
    W, H, M = LIFE_CARD_W, LIFE_CARD_H, LIFE_CARD_MARGIN
    usable = W - 2 * M
    bg, ink, acc, muted = LIFE_CARD_BG, LIFE_CARD_INK, LIFE_CARD_ACCENT, LIFE_CARD_MUTED
    img = Image.new("RGB", (W, H), bg)          # 2027-01-02 OP(v5) — 9:16 전체를 연한 아이보리로 채운다(검정 여백 0)
    d = ImageDraw.Draw(img)
    mel = []      # 2026-12-25 C3M — 2D 모션 요소(그리기 순서 = z-order · rect 는 최종 그림의 글자·판 좌표 그대로 · 그림 자체는 변경 없음)

    def _mb(x, y_, t_, f_, pad: int = 6):
        b = d.textbbox((x, y_), str(t_), font=f_)
        return [int(b[0]) - pad, int(b[1]) - pad, int(b[2]) + pad, int(b[3]) + pad]

    def _lines_bb(lines, y0: int, step: int, font):
        bb = None
        for j, ln in enumerate(lines):
            b = d.textbbox(((W - d.textlength(ln, font=font)) / 2, y0 + j * step), ln, font=font)
            bb = [min(bb[0], b[0]), min(bb[1], b[1]), max(bb[2], b[2]), max(bb[3], b[3])] if bb else list(b)
        return bb if bb else [0, 0, 1, 1]

    def _check_banned(*texts):
        blob = " ".join(str(x or "") for x in texts)
        bad = _life_card_banned(blob)
        if bad:
            raise ValueError("life_card 금지어: " + bad)

    def _center(txt: str, y: int, font, fill) -> None:      # 2026-12-25 CT(v2) — 가운데 정렬
        d.text(((W - d.textlength(txt, font=font)) / 2, y), txt, font=font, fill=fill)

    # 2026-12-25 CT(v2) — 상단 채널 고유 그린 헤더 바(등대지기·벡터처럼 채널명 노출) · 페이지 번호는 헤더 오른쪽
    # 2027-01-02 OP(v5) — 헤더 글자 확대(태그 54→64 · 쪽번호 46→56)
    d.rectangle([0, 0, W, LIFE_CARD_HEADER_H], fill=acc)
    _tf, _pf = F(LIFE_CARD_TAG_SIZE), F(LIFE_CARD_PAGE_SIZE)
    _ty = (LIFE_CARD_HEADER_H - LIFE_CARD_TAG_SIZE) // 2
    d.text((M, _ty), LIFE_CARD_TAG, font=_tf, fill=ink)
    _pg = f"{int(index)}/{int(total)}"
    _pgx = W - M - d.textlength(_pg, font=_pf)
    _pgy = (LIFE_CARD_HEADER_H - LIFE_CARD_PAGE_SIZE) // 2
    d.text((_pgx, _pgy), _pg, font=_pf, fill=ink)
    mel.append({"role": "header", "rect": [0, 0, W, LIFE_CARD_HEADER_H], "fill": list(bg), "anim": "wipe"})
    mel.append({"role": "tag", "rect": _mb(M, _ty, LIFE_CARD_TAG, _tf), "fill": list(acc), "anim": "fade_up"})
    mel.append({"role": "page", "rect": _mb(_pgx, _pgy, _pg, _pf), "fill": list(acc), "anim": "fade_up"})

    FOOTER_SIZE = LIFE_CARD_FOOTER_SIZE
    FOOTER_Y = H - LIFE_CARD_MARGIN - FOOTER_SIZE - 14      # 하단 푸터
    AREA_TOP = LIFE_CARD_HEADER_H + 44
    AREA_BOTTOM = FOOTER_Y - 44                             # 하단 푸터 위
    AVAIL_H = AREA_BOTTOM - AREA_TOP

    if kind == "cover":
        title = clean_text(str(data.get("title") or ""))
        sub = clean_text(str(data.get("sub") or ""))
        _check_banned(title, sub)
        if not title:
            raise ValueError("cover title 없음")
        if len(title) > 18:
            raise ValueError("cover title 18자 초과: " + title[:24])
        lo, hi = LIFE_CARD_LIMITS["cover_title"]
        tsize, tlines = _life_fit(d, title, F, usable, hi, lo, 2, 12, balanced=True)
        tstep = int(tsize * 1.30)               # v5 — 줄간 1.24→1.30
        gap_ts = 72                             # v5 — 제목↔부제 50→72
        ssize, slines = 0, []
        if sub:
            lo2, hi2 = LIFE_CARD_LIMITS["cover_sub"]
            ssize, slines = _life_fit(d, sub, F, usable, hi2, lo2, 1, 26)
        block_h = tstep * len(tlines) + gap_ts + (ssize if slines else 0)
        if block_h > AVAIL_H:
            raise ValueError(f"card_overflow — 세로 영역 초과: {block_h}px")
        y = AREA_TOP + max(0, (AVAIL_H - block_h) // 2)
        _tb = _lines_bb(tlines, y, tstep, F(tsize))
        for ln in tlines:
            _center(ln, y, F(tsize), ink)
            y += tstep
        mel.append({"role": "title", "rect": [int(_tb[0]) - 6, int(_tb[1]) - 6, int(_tb[2]) + 6, int(_tb[3]) + 6],
                    "fill": list(bg), "anim": "fade_up", "text": " ".join(tlines)})
        y += gap_ts
        if slines:
            _center(slines[0], y, F(ssize), muted)
            mel.append({"role": "sub", "rect": _mb((W - d.textlength(slines[0], font=F(ssize))) / 2, y, slines[0], F(ssize)),
                        "fill": list(bg), "anim": "fade_up", "text": slines[0]})
        answer = title

    elif kind == "body":
        head = clean_text(str(data.get("head") or ""))
        lines = [clean_text(x) for x in (data.get("lines") or [])]     # 2026-12-24 CN(v1.3) — dedupe 제거(검증 '불릿 정확히 2줄' = 렌더 2줄)
        _check_banned(head, *lines)
        if not head or not lines:
            raise ValueError("body head/lines 없음")
        if len(head) > 16:
            raise ValueError("body head 16자 초과: " + head[:24])
        lo, hi = LIFE_CARD_LIMITS["head"]
        hsize, hlines = _life_fit(d, head, F, usable, hi, lo, 2, 12)
        blo, bhi = LIFE_CARD_LIMITS["bullet"]
        bsize = bhi
        while True:
            f = F(bsize)
            wrapped = [wrap_words(x, f, usable - 60, d, 20) for x in lines]
            total_lines = sum(len(w) for w in wrapped)
            if total_lines <= 4:
                break
            if bsize <= blo:
                raise ValueError(f"card_overflow — 불릿 4줄 초과({blo}px): {lines[0][:20]!r}")
            bsize -= 4
        hstep, bstep = int(hsize * 1.26), int(bsize * 1.48)      # v5 — 줄간 확대(1.22→1.26 · 1.42→1.48)
        gap_hb, gap_bb = 84, 48                                  # v5 — 제목↔불릿 56→84 · 불릿 사이 30→48
        block_h = hstep * len(hlines) + gap_hb + sum(len(w) * bstep + gap_bb for w in wrapped) - gap_bb
        if block_h > AVAIL_H:
            raise ValueError(f"card_overflow — 세로 영역 초과: {block_h}px")
        y = AREA_TOP + max(0, (AVAIL_H - block_h) // 2)
        _tb = _lines_bb(hlines, y, hstep, F(hsize))
        for ln in hlines:
            _center(ln, y, F(hsize), ink)
            y += hstep
        mel.append({"role": "title", "rect": [int(_tb[0]) - 6, int(_tb[1]) - 6, int(_tb[2]) + 6, int(_tb[3]) + 6],
                    "fill": list(bg), "anim": "fade_up", "text": " ".join(hlines)})
        y += gap_hb
        f = F(bsize)
        _dot = max(22, int(bsize * 0.44))                        # v5 — 점 크기 글자에 비례(72px → 32px)
        _ddy = int(bsize * 0.26)
        for wi in wrapped:
            tx = int((W - max(d.textlength(ln, font=f) for ln in wi)) / 2)      # 2026-12-25 CT(v2) — 불릿 줄 가운데 정렬 · 점은 왼쪽에
            _b_top = y
            d.ellipse([tx - 36 - _dot, y + _ddy, tx - 36, y + _ddy + _dot], fill=acc)
            _bb = None
            for ln in wi:
                _lb = d.textbbox((tx, y), ln, font=f)
                _bb = [min(_bb[0], _lb[0]), min(_bb[1], _lb[1]), max(_bb[2], _lb[2]), max(_bb[3], _lb[3])] if _bb else list(_lb)
                d.text((tx, y), ln, font=f, fill=ink)
                y += bstep
            mel.append({"role": "bullet", "rect": [tx - 42 - _dot, _b_top + _ddy - 6, int(_bb[2]) + 8, max(int(_bb[3]), _b_top + _ddy + _dot) + 6],
                        "fill": list(bg), "anim": "fade_up", "text": " ".join(wi)})
            y += gap_bb
        answer = head

    elif kind == "summary":
        items = [clean_text(x) for x in (data.get("summary") or [])]   # 2026-12-24 CN(v1.3) — dedupe 제거(검증 3줄 = 렌더 3줄)
        _check_banned(*items)
        if len(items) != 3:
            raise ValueError("summary 3줄 필요")
        hsize = 108                              # v5 — 요약 머리 84→108
        head = "한 장 요약"
        lo, hi = LIFE_CARD_LIMITS["summary"]
        size = hi
        while True:
            f = F(size)
            wrapped = [wrap_words(x, f, usable - 90, d, 20) for x in items]
            # 2026-12-24 CN(v1.2) — 확정 규격표(요약 3줄 × 줄당 ≤20자)를 통과한 입력을 렌더에서 반려하지 않도록 정렬:
            # ① 먼저 항목당 1줄(총 3줄)로 들어가는 크기까지 축소(하한) ② 하한에서도 1줄이 안 되면 항목당 2줄·총 6줄까지 허용. 그 밖은 기존처럼 반려(card_overflow).
            _tl = sum(len(w) for w in wrapped)
            if _tl <= 3:
                break
            if size <= lo:
                if _tl <= 6 and all(len(w) <= 2 for w in wrapped):
                    break
                raise ValueError(f"card_overflow — 요약 6줄 초과({lo}px): {items[0][:20]!r}")
            size -= 4
        hstep, istep = int(hsize * 1.26), int(size * 1.48)       # v5 — 줄간 확대
        gap_hi, gap_ii = 84, 52                                   # v5 — 머리↔항목 56→84 · 항목 사이 34→52
        block_h = hstep + gap_hi + sum(len(w) * istep + gap_ii for w in wrapped) - gap_ii
        if block_h > AVAIL_H:
            raise ValueError(f"card_overflow — 세로 영역 초과: {block_h}px")
        y = AREA_TOP + max(0, (AVAIL_H - block_h) // 2)
        _hb = _lines_bb([head], y, hstep, F(hsize))
        _center(head, y, F(hsize), ink)
        mel.append({"role": "title", "rect": [int(_hb[0]) - 6, int(_hb[1]) - 6, int(_hb[2]) + 6, int(_hb[3]) + 6],
                    "fill": list(bg), "anim": "fade_up", "text": head})
        y += hstep + gap_hi
        f = F(size)
        _cd = max(56, int(size * 1.0))          # v5 — 번호 원 지름 56→72
        _nsz = int(_cd * 0.66)                   # v5 — 번호 글자 38→~48
        _nf = F(_nsz)
        for n, wi in enumerate(wrapped, 1):
            tx = int((W - max(d.textlength(ln, font=f) for ln in wi)) / 2)      # 2026-12-25 CT(v2) — 가운데 정렬 · 번호 원은 왼쪽에
            _b_top = y
            _cx0, _cy0 = tx - 34 - _cd, y + 10
            d.ellipse([_cx0, _cy0, _cx0 + _cd, _cy0 + _cd], fill=acc)
            num = str(n)
            d.text((_cx0 + _cd / 2, _cy0 + _cd / 2), num, font=_nf, fill=ink, anchor="mm")
            _bb = None
            for ln in wi:
                _lb = d.textbbox((tx, y), ln, font=f)
                _bb = [min(_bb[0], _lb[0]), min(_bb[1], _lb[1]), max(_bb[2], _lb[2]), max(_bb[3], _lb[3])] if _bb else list(_lb)
                d.text((tx, y), ln, font=f, fill=ink)
                y += istep
            mel.append({"role": "bullet", "rect": [tx - 40 - _cd, _b_top + 4, int(_bb[2]) + 8, max(int(_bb[3]), _b_top + 10 + _cd) + 6],
                        "fill": list(bg), "anim": "fade_up", "text": " ".join(wi)})
            y += gap_ii
        answer = items[0]

    else:  # cta
        line = clean_text(str(data.get("line") or ""))
        src_name = clean_text(str(data.get("source_name") or ""))
        src_date = clean_text(str(data.get("source_date") or ""))
        _check_banned(line)   # 2026-12-24 CN(v1.3) — 금지어는 CTA 문장만(§2-7 금지어 검사와 같은 범위: sources 는 검증 대상 아님) → 렌더에서만 반려하는 간극 제거
        if not line:
            raise ValueError("cta line 없음")
        if "구독" not in line or "저장" in line:
            raise ValueError("cta line 에 '구독' 필요('저장' 금지)")
        if not src_name:
            raise ValueError("cta source_name 없음(출처 필수)")
        lo, hi = LIFE_CARD_LIMITS["cta"]
        csize, clines = _life_fit(d, line, F, usable, hi, lo, 1, 20)   # 2026-12-24 CN(v1.2) — 마무리 CTA 는 1줄(확정 규격표 '구독' 1개·1줄 ≤20자)
        src = "출처: " + src_name + (" (" + src_date + ")" if src_date else "")
        # 2026-12-24 CN(v1.3) — 출처를 2줄에서 조용히 자르지 않는다(뮤즈 TASK-161): 줄 수만큼 다 그리고, 푸터 자리를 넘으면 반려
        SRC_SIZE, SRC_STEP = 44, 58               # v5 — 출처 36→44 · 줄칸 46→58
        _src_lines = wrap_words(src, F(SRC_SIZE), usable, d)
        cstep = int(csize * 1.34)                 # v5 — CTA 줄간 확대
        gap_cs = 104                              # v5 — CTA↔출처 80→104
        block_h = len(clines) * cstep + gap_cs + len(_src_lines) * SRC_STEP
        if block_h > AVAIL_H:
            raise ValueError(f"card_overflow — 세로 영역 초과: {block_h}px")
        y = AREA_TOP + max(0, (AVAIL_H - block_h) // 2)
        _tb = _lines_bb(clines, y, cstep, F(csize))
        for ln in clines:
            _center(ln, y, F(csize), ink)
            y += cstep
        mel.append({"role": "title", "rect": [int(_tb[0]) - 6, int(_tb[1]) - 6, int(_tb[2]) + 6, int(_tb[3]) + 6],
                    "fill": list(bg), "anim": "fade_up", "text": " ".join(clines)})
        y += gap_cs
        _src_slot = max(0, (AREA_BOTTOM - y) // SRC_STEP)
        if len(_src_lines) > _src_slot:
            raise ValueError(f"card_overflow — 출처 {_src_slot}줄 초과: {src[:30]!r}")
        _sb = None
        for k, ln in enumerate(_src_lines):
            _lb = d.textbbox(((W - d.textlength(ln, font=F(SRC_SIZE))) / 2, y + k * SRC_STEP), ln, font=F(SRC_SIZE))
            _sb = [min(_sb[0], _lb[0]), min(_sb[1], _lb[1]), max(_sb[2], _lb[2]), max(_sb[3], _lb[3])] if _sb else list(_lb)
            _center(ln, y + k * SRC_STEP, F(SRC_SIZE), muted)
        if _sb:
            mel.append({"role": "source", "rect": [int(_sb[0]) - 6, int(_sb[1]) - 6, int(_sb[2]) + 6, int(_sb[3]) + 6],
                        "fill": list(bg), "anim": "fade_up", "text": src})
        answer = line

    # 2026-12-25 CT(v2) — 하단 푸터 가운데 정렬(모든 카드 공통) · 2027-01-02 OP(v5) 32→38
    _fx = (W - d.textlength(LIFE_CARD_FOOTER, font=F(FOOTER_SIZE))) / 2
    _fb = d.textbbox((_fx, FOOTER_Y), LIFE_CARD_FOOTER, font=F(FOOTER_SIZE))
    d.text((_fx, FOOTER_Y), LIFE_CARD_FOOTER, font=F(FOOTER_SIZE), fill=muted)
    mel.append({"role": "footer", "rect": [int(_fb[0]) - 6, int(_fb[1]) - 6, int(_fb[2]) + 6, min(H, int(_fb[3]) + 6)],
                "fill": list(bg), "anim": "fade"})

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=95)
    raw = out.read_bytes()
    return {"type": "life_card", "parameters": {"seed": 0, "kind": kind, "index": int(index), "total": int(total),
                                                 "source_name": str(data.get("source_name") or ""),
                                                 "source_date": str(data.get("source_date") or "")},
            "answer": str(answer or "")[:100], "prompt_hint": "life cardnews " + kind,
            "width": W, "height": H, "template_version": LIFE_CARD_TEMPLATE_VERSION, "seed": 0,
            "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "path": str(out),
            "motion": {"v": 1, "card": "life", "canvas": [W, H], "panel_h": H, "bg": list(bg), "elements": mel}}
