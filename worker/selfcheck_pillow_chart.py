# -*- coding: utf-8 -*-
"""selfcheck_pillow_chart.py — 눈깜빡 체감형 Pillow 착시 도표 생성기 자체 점검 (DB·네트워크 없음, Pillow 필요).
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
TYPES = C.chart_types()
check("3 active templates", list(TYPES) == ["afterimage", "motion_aftereffect", "cafe_wall"], str(TYPES))
check("weak charts excluded", all(C.generate_chart(k, OUT / f"off_{k}.jpg")["type"] == "afterimage"
      for k in ("ebbinghaus", "penrose_triangle", "frazer_spiral", "checker_shadow", "muller_lyer", "ponzo", "hering", "necker_cube")))

from PIL import Image  # noqa: E402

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
        try:
            with Image.open(p) as im:
                check(f"{key} {tag} 1080x1920 jpeg", im.size == (1080, 1920) and im.format == "JPEG", f"{im.size} {im.format}")
        except Exception as e:  # noqa: BLE001
            check(f"{key} {tag} open", False, str(e))
    check(f"{key} 3 cuts distinct", ev1["sha256"] != ev2["sha256"] and ev2["sha256"] != ev3["sha256"] and ev1["sha256"] != ev3["sha256"])
    check(f"{key} hook zoom 0.94", ev1["parameters"].get("zoom") == 0.94 and ev1["parameters"].get("fit") == "full")
    check(f"{key} result stage", ev3["parameters"].get("stage") == "result" and ev3["parameters"].get("cut") == 2)
    check(f"{key} fixation center", ev2["parameters"].get("fix_x") == 540 and ev2["parameters"].get("fix_y") == 960)
    ev4 = C.generate_chart_zoom(key, OUT / f"{key}_4_legacy.jpg", seed=7, cut=3)
    check(f"{key} legacy cut3 0.82", ev4["parameters"].get("zoom") == 0.82)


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


for key in TYPES:
    for tag, fn in (("stare", f"{key}_2_stare.jpg"), ("hook", f"{key}_1_hook.jpg")):
        low = _lowest_content_row(OUT / fn)
        check(f"{key} {tag} bottom safe margin", low <= 1300, f"lowest={low}")

# 같은 seed → 같은 그림 / 다른 도형 → 다른 그림
a = C.generate_chart("afterimage", OUT / "same1.jpg", seed=5)
b = C.generate_chart("afterimage", OUT / "same2.jpg", seed=5)
c = C.generate_chart("motion_aftereffect", OUT / "diff.jpg", seed=5)
check("deterministic same seed", a["sha256"] == b["sha256"])
check("different template different sha", a["sha256"] != c["sha256"])

# pick_chart — 주제 힌트·seed 폴백
check("pick hint afterimage", C.pick_chart("보색 잔상 착시 — 하트") == "afterimage")
check("pick hint motion", C.pick_chart("회전 소용돌이 움직임 착시") == "motion_aftereffect")
check("pick hint cafe wall", C.pick_chart("카페 월 벽돌 줄눈") == "cafe_wall")
check("pick fallback afterimage", C.pick_chart("", "") == "afterimage")
check("pick seed cycles", [C.pick_chart("", "", seed=s) for s in (1, 2, 3)] == ["motion_aftereffect", "cafe_wall", "afterimage"])
check("unknown type falls back", C.generate_chart("no_such_chart", OUT / "fb.jpg")["type"] == "afterimage")

# validate_evidence — 깨진 evidence 를 잡아낸다
check("validate catches bad", len(C.validate_evidence({"type": "afterimage"})) >= 2)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
