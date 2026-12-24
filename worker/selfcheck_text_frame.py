# -*- coding: utf-8 -*-
import inspect, json, re, sys, tempfile
from pathlib import Path
H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H.parent / "scripts")]
import shorts_assembler as A, comma_shorts_layout as L, mw_pillow_chart as PC, mw_a1_producer as P
from PIL import Image, ImageDraw, ImageFont
F, N = [], 0
def ck(n, ok):
    global N; N += 1
    if not ok: F.append(n)
ck("1", A.safe_text("2013–2023") == "2013-2023" and A.safe_text("⚠ 확인") == "! 확인" and A.safe_text("좋아요⚠️🔥") == "좋아요!🔥"
   and A.tofu_risk("좋아요!🔥") == ["🔥"] and all(not A.tofu_risk(x) for x in ("①⑱℃㎡½²★☆→↑",)))
try: A.clean_text("🔥"); r = 0
except ValueError: r = 1
ck("2", r and A.clean_text("2013–2023") == "2013-2023" and "text = clean_text(text)" in inspect.getsource(A.draw_text_block))
ck("3", A.dedupe_lines(["10년 새 79%", "10년 새 79%", "공적연금 효자"]) == ["10년 새 79%", "공적연금 효자"]
   and A.dedupe_lines(["10년 새 79% 1,388만 원", "10년 새 79% 1,388만원"]) == ["10년 새 79% 1,388만 원"]
   and A.dedupe_lines(["소득 증가", "소득 증가율 둔화 우려"]) == ["소득 증가", "소득 증가율 둔화 우려"]
   and A.dedupe_lines(["79% 증가", "179% 증가"]) == ["79% 증가", "179% 증가"])
try: fp = A.pick_font(None)
except SystemExit: fp = ""
d0 = ImageDraw.Draw(Image.new("RGB", (1080, 1920), "white"))
f0 = ImageFont.truetype(fp, 78) if fp else ImageFont.load_default()
_t = "노인 소득 79% 늘었다! 자식 용돈 대신 공적연금 시대"
lns = A.wrap_words(_t, f0, 940, d0)
ck("4", bool(fp) and len(lns) >= 2 and not any(x.endswith("자") or x.endswith("시") for x in lns)
   and " ".join(lns).split() == _t.split() and "".join(A.wrap_words("가나다", f0, 20, d0)) == "가나다")
