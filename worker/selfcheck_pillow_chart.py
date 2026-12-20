# -*- coding: utf-8 -*-
"""selfcheck_pillow_chart.py — 눈깜빡 Pillow 착시 도표 생성기 자체 점검 (DB·네트워크 없음, Pillow 필요).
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
check("4 active templates", list(TYPES) == ["ebbinghaus", "frazer_spiral", "checker_shadow", "penrose_triangle"], str(TYPES))
check("weak charts excluded", all(C.generate_chart(k, OUT / f"off_{k}.jpg")["type"] == "ebbinghaus"
      for k in ("muller_lyer", "ponzo", "hering", "necker_cube")))

from PIL import Image  # noqa: E402

for key in TYPES:
    p1 = OUT / f"{key}_1.jpg"
    ev1 = C.generate_chart(key, p1, seed=7)
    probs = C.validate_evidence(ev1, str(p1))
    check(f"{key} full evidence", not probs, ",".join(probs))
    try:
        with Image.open(p1) as im:
            check(f"{key} 1080x1920 jpeg", im.size == (1080, 1920) and im.format == "JPEG", f"{im.size} {im.format}")
    except Exception as e:  # noqa: BLE001
        check(f"{key} open", False, str(e))
    p2 = OUT / f"{key}_2.jpg"
    p3 = OUT / f"{key}_3.jpg"
    ev2 = C.generate_chart_zoom(key, p2, seed=7, cut=1)
    ev3 = C.generate_chart_zoom(key, p3, seed=7, cut=2)
    check(f"{key} zoom cuts distinct", ev1["sha256"] != ev2["sha256"] and ev2["sha256"] != ev3["sha256"]
          and ev2["parameters"].get("zoom") == 0.94 and ev3["parameters"].get("zoom") == 0.88
          and float(ev2["parameters"].get("zoom") or 9) <= 1.0 and float(ev3["parameters"].get("zoom") or 9) <= 1.0
          and ev2["parameters"].get("fit") == "full" and ev3["parameters"].get("fit") == "full")

# 2026-12-20(대표님): 활성 4종 실제 그림이 자막 안전선(1300px) 위에서 끝나는지 픽셀 검사 + 3컷 0.82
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
    low = _lowest_content_row(OUT / f"{key}_1.jpg")
    check(f"{key} bottom safe margin", low <= 1300, f"lowest={low}")
    ev4 = C.generate_chart_zoom(key, OUT / f"{key}_4.jpg", seed=7, cut=3)
    check(f"{key} zoom cut3 0.82", ev4["parameters"].get("zoom") == 0.82)

# 같은 seed → 같은 그림 / 다른 seed → 다른 그림
a = C.generate_chart("ebbinghaus", OUT / "same1.jpg", seed=5)
b = C.generate_chart("ebbinghaus", OUT / "same2.jpg", seed=5)
c = C.generate_chart("frazer_spiral", OUT / "diff.jpg", seed=5)
check("deterministic same seed", a["sha256"] == b["sha256"])
check("different template different sha", a["sha256"] != c["sha256"])

# pick_chart — 주제 힌트·기본 폴백
check("pick hint checker", C.pick_chart("체커 그림자 착시 — 두 회색 사각형") == "checker_shadow")
check("pick fallback ebbinghaus", C.pick_chart("", "") == "ebbinghaus")
check("unknown type falls back", C.generate_chart("no_such_chart", OUT / "fb.jpg")["type"] == "ebbinghaus")

# validate_evidence — 깨진 evidence 를 잡아낸다
check("validate catches bad", len(C.validate_evidence({"type": "ebbinghaus"})) >= 2)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
