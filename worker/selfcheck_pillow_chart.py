# -*- coding: utf-8 -*-
"""selfcheck_pillow_chart.py — 눈깜빡 체감형 Pillow 착시 도표 생성기 자체 점검 (DB·네트워크 없음, Pillow 필요).
활성 15종 전부 3컷(1컷 훅 1.0배 = 2컷과 같은 전체 응시 도표 · 2컷 응시 도표 · 3컷 결과 확인 화면) 실제 이미지 생성 +
크기(1080×1920 JPEG) · 빈 화면 아님 · 정중앙 응시점(540,960) · 하단 자막 안전 여백(≤1300) · pick_chart 힌트/제외.
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_pillow_chart as C  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


OUT = Path(tempfile.mkdtemp(prefix="pillow_chart_"))
EXPECTED_TYPES = ["afterimage", "motion_aftereffect", "cafe_wall",
                  "hering", "muller_lyer", "ebbinghaus", "checker_shadow", "ponzo",
                  "hermann_grid", "scintillating_grid", "zollner", "poggendorff",
                  "kanizsa_triangle", "jastrow", "troxler_fading"]
TYPES = C.chart_types()
check("15 active templates", list(TYPES) == EXPECTED_TYPES, str(TYPES))
# 2027-01-02 OP — 트록슬러 페이딩 저대비 기본값(응시 화면 15~20% 부드럽게 + 블러 강화) · 결과 컷 흰 테두리 선명
_tp = C.CHARTS["troxler_fading"]["defaults"]
check("troxler_fading low-contrast defaults", _tp.get("desat") == 0.18 and _tp.get("alpha") == 164 and _tp.get("blur") == 32
      and "outline=(255, 255, 255)" in __import__("inspect").getsource(C._draw_result_troxler_fading))
check("weak charts excluded", all(C.generate_chart(k, OUT / f"off_{k}.jpg")["type"] == "afterimage"
      for k in ("frazer_spiral", "necker_cube", "penrose_triangle")))

from PIL import Image  # noqa: E402


def _content_ratio(im):
    """가장자리 배경색과 뚜렷이 다른 픽셀 비율(%) — 빈 화면(단색) 감지용."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    bg = px[0, h - 1]
    diff = 0
    total = 0
    for yy in range(0, h, 4):
        for xx in range(0, w, 4):
            c = px[xx, yy]
            total += 1
            if abs(c[0] - bg[0]) + abs(c[1] - bg[1]) + abs(c[2] - bg[2]) > 24:
                diff += 1
    return diff * 100.0 / max(1, total)


def _close(c1, c2, tol=28):
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(c1, c2))


def _lowest_content_row(path):
    with Image.open(path) as im0:
        im0 = im0.convert("RGB")
        w0, h0 = im0.size
        bg0 = im0.getpixel((0, h0 - 1))
        for yy in range(h0 - 1, -1, -1):
            for xx in range(0, w0, 4):
                px = im0.getpixel((xx, yy))
                if abs(px[0] - bg0[0]) + abs(px[1] - bg0[1]) + abs(px[2] - bg0[2]) > 24:
                    return yy
    return 0


result_shas = {}
for key in TYPES:
    p1 = OUT / f"{key}_1_hook.jpg"
    p2 = OUT / f"{key}_2_stare.jpg"
    p3 = OUT / f"{key}_3_result.jpg"
    ev1 = C.generate_chart_zoom(key, p1, seed=7, cut=1)
    ev2 = C.generate_chart(key, p2, seed=7)
    ev3 = C.generate_chart_zoom(key, p3, seed=7, cut=2)
    for tag, ev, p in (("hook", ev1, p1), ("stare", ev2, p2), ("result", ev3, p3)):
        probs = C.validate_evidence(ev, str(p))
        check(f"{key} {tag} evidence", not probs, ",".join(probs))
        check(f"{key} {tag} type", ev.get("type") == key, str(ev.get("type")))
        try:
            with Image.open(p) as im:
                check(f"{key} {tag} 1080x1920 jpeg", im.size == (1080, 1920) and im.format == "JPEG", f"{im.size} {im.format}")
                ratio = _content_ratio(im)
                need = 0.05 if tag == "result" else 1.0
                check(f"{key} {tag} not blank", ratio >= need, f"content={ratio:.2f}%")
                center_px = im.convert("RGB").getpixel((540, 960))
                if tag == "result":
                    corner = im.convert("RGB").getpixel((0, 1919))
                    check(f"{key} result center cross/dot", sum(abs(a - b) for a, b in zip(center_px, corner)) > 24,
                          f"center={center_px} corner={corner}")
                else:
                    check(f"{key} {tag} red fixation at center", _close(center_px, (232, 28, 28), 40), str(center_px))
        except Exception as e:  # noqa: BLE001
            check(f"{key} {tag} open", False, str(e))
    check(f"{key} 1·2컷 같은 응시 도표 · 3컷 결과와 다름", ev1["sha256"] == ev2["sha256"] and ev2["sha256"] != ev3["sha256"])
    check(f"{key} hook zoom 1.0", ev1["parameters"].get("zoom") == 1.0 and ev1["parameters"].get("fit") == "full")
    check(f"{key} result stage", ev3["parameters"].get("stage") == "result" and ev3["parameters"].get("cut") == 2)
    check(f"{key} fixation center", ev2["parameters"].get("fix_x") == 540 and ev2["parameters"].get("fix_y") == 960)
    check(f"{key} has result screen", callable((C.CHARTS.get(key) or {}).get("result")))
    ev4 = C.generate_chart_zoom(key, OUT / f"{key}_4_legacy.jpg", seed=7, cut=3)
    check(f"{key} legacy cut3 0.82", ev4["parameters"].get("zoom") == 0.82)
    result_shas[key] = ev3["sha256"]
    check(f"{key} bottom safe margin", _lowest_content_row(p2) <= 1300, f"lowest={_lowest_content_row(p2)}")
    check(f"{key} hook bottom safe margin", _lowest_content_row(p1) <= 1300, f"lowest={_lowest_content_row(p1)}")

check("15 result screens distinct", len(set(result_shas.values())) == len(TYPES), str(result_shas))

# 같은 seed → 같은 그림 / 다른 도형 → 다른 그림
a = C.generate_chart("afterimage", OUT / "same1.jpg", seed=5)
b = C.generate_chart("afterimage", OUT / "same2.jpg", seed=5)
c = C.generate_chart("motion_aftereffect", OUT / "diff.jpg", seed=5)
check("deterministic same seed", a["sha256"] == b["sha256"])
check("different template different sha", a["sha256"] != c["sha256"])

# pick_chart — 주제 힌트 8종 전부 · seed 폴백 · 최근 제외
check("pick hint afterimage", C.pick_chart("보색 잔상 착시 — 하트") == "afterimage")
check("pick hint motion", C.pick_chart("회전 소용돌이 움직임 착시") == "motion_aftereffect")
check("pick hint cafe wall", C.pick_chart("카페 월 벽돌 줄눈") == "cafe_wall")
check("pick hint hering", C.pick_chart("헤링 방사선 착시") == "hering")
check("pick hint muller lyer", C.pick_chart("뮐러 라이어 화살 깃 착시") == "muller_lyer")
check("pick hint ebbinghaus", C.pick_chart("에빙하우스 원 크기 착시") == "ebbinghaus")
check("pick hint checker shadow", C.pick_chart("체커 그림자 명도 착시") == "checker_shadow")
check("pick hint ponzo", C.pick_chart("폰조 기찻길 원근 착시") == "ponzo")
check("pick hint hermann", C.pick_chart("허먼 격자 착시") == "hermann_grid")
check("pick hint scintillating", C.pick_chart("섬광 격자 착시") == "scintillating_grid")
check("pick hint zollner", C.pick_chart("촐너 빗금 착시") == "zollner")
check("pick hint poggendorff", C.pick_chart("포겐도르프 착시") == "poggendorff")
check("pick hint kanizsa", C.pick_chart("카니자 삼각형 착시") == "kanizsa_triangle")
check("pick hint jastrow", C.pick_chart("야스트로우 착시") == "jastrow")
check("pick hint troxler", C.pick_chart("트록슬러 페이딩 착시") == "troxler_fading")
check("pick empty returns active", C.pick_chart("", "") in EXPECTED_TYPES)
check("pick deterministic same seed", C.pick_chart("", "", seed=7) == C.pick_chart("", "", seed=7))
# seed 균등 난수 — 1,400개 seed 가 15종에 고르게 퍼진다(편중 해소)
_picks = [C.pick_chart("", "", seed=s) for s in range(1400)]
check("pick covers all 15", set(_picks) == set(EXPECTED_TYPES), str(sorted(set(_picks))))
_cnt = {k: _picks.count(k) for k in EXPECTED_TYPES}
check("pick uniform (all >= 60 of 1400)", min(_cnt.values()) >= 60, str(min(_cnt.values())))
_recent5 = list(EXPECTED_TYPES[:5])
_picked = [C.pick_chart("", "", seed=s, exclude=_recent5) for s in range(10)]
check("pick exclude recent 5", all(x in EXPECTED_TYPES[5:] for x in _picked) and len(set(_picked)) >= 5, str(_picked))
check("pick all-used LRU", C.pick_chart("", "", seed=0, exclude=list(EXPECTED_TYPES)) == EXPECTED_TYPES[-1],
      str(C.pick_chart("", "", seed=0, exclude=list(EXPECTED_TYPES))))
check("unknown type falls back", C.generate_chart("no_such_chart", OUT / "fb.jpg")["type"] == "afterimage")

# validate_evidence — 깨진 evidence 를 잡아낸다
check("validate catches bad", len(C.validate_evidence({"type": "afterimage"})) >= 2)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
