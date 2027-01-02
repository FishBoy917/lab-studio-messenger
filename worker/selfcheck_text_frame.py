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
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    b = Image.new("RGBA", (1080, 1920))
    L.draw_badge(b, "W" * 26, "", fp or "x")   # 2027-01-02 — 상단 흐린 sub 인자 삭제(배지 캡슐만)
    xs = [x for x in range(1080) if b.getpixel((x, L.BADGE_Y + 52))[3] > 0]   # 2026-12-30 SZ — 배지 캡슐 y=170~274
    cap = []; _o = L._draw_pill
    L._draw_pill = lambda img, text, xy, f, kind="tag", size=30: (cap.append(text), _o(img, text, xy, f, kind, size))[1]
    try:
        L.draw_card(Image.new("RGBA", (1080, 1920)), None, 2, {"text": "딱 하나 아쉬움\n소재 표기 혼재", "sub": "혼재 주의"}, {}, fp or "x")   # 2027-01-02 — sub 가 자막과 같은 말이면 warn pill 을 안 그치는 가드(pill↔자막 중복 제거)에 걸리지 않는 장면
    finally: L._draw_pill = _o
    ck("5", bool(fp) and bool(xs) and xs[0] >= 0 and xs[-1] <= 1079 and bool(cap) and cap[0].startswith("! ") and "⚠" not in cap[0])
    dr = []; _ot = ImageDraw.ImageDraw.text
    ImageDraw.ImageDraw.text = lambda s, xy, t, *a, **k: (dr.append(str(t)), _ot(s, xy, t, *a, **k))[1]
    try:
        PC.generate_news_infographic(_t, ["10년 새 79%", "10년 새 79%", "공적연금 효자"], "JTBC", "2026-12-24", td / "c.jpg", 1, 4)
    finally: ImageDraw.ImageDraw.text = _ot
    # 2026-12-30 LH — 등대 카드 하단 요약 박스 제거(바로 아래 낭독 자막과 같은 문구 중복) → 카드 본문 각 1회
    ck("6", dr.count("10년 새 79%") == 1 and dr.count("공적연금 효자") == 1 and (td / "c.jpg").stat().st_size > 4000)
    s1, s2 = A.Scene(text="자막 확인", hide_channel=True), A.Scene(text="자막 확인")
    A.render_frames(A.Project(title="t"), [s1], td, fp or "x", 1080, 1920, "등대지기"); b1 = s1.frame.read_bytes()
    A.render_frames(A.Project(title="t"), [s2], td, fp or "x", 1080, 1920, "등대지기")
    ck("7", b1 != s2.frame.read_bytes())
_j = {"topic": "상품", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
pr = P._audit_prompt(_j, P._channel("comma"), {"title": "t", "scenes": [{"text": "a", "tts": "a", "image_prompt": "ip"}]}, _j["images_meta"])
ck("8", all(k in pr for k in P.FRAME_QM_KEYS) and all(m in pr for m in ("⑱", "⑲", "⑳")))
ok = {"overall": "pass", "items": {k: {"pass": True} for k in P.FRAME_QM_KEYS}}
bad = P._frame_verdict_backstop({"overall": "pass", "fatal_defects": "strfail",
    "items": {"item18_no_tofu": {"pass": False}, "item19_no_truncation": {"pass": True}, "item20_option_match": {"pass": True}}})
miss = P._frame_verdict_backstop({"overall": "pass", "items": {}})
ck("9", P._frame_verdict_backstop(ok)["overall"] == "pass" and bad["overall"] == "fail" and "item18_no_tofu" in bad["fatal_defects"]
   and "strfail" in bad["fatal_defects"] and miss["overall"] == "fail" and len(miss["fatal_defects"]) == 3
   and P._fatal_list({"fatal_defects": "abc"}) == ["abc"])
_t9 = json.dumps(ok)
ck("9b", P._frame_verdict_backstop(json.loads(re.search(r"\{.*\}", _t9, re.S).group(0)))["overall"] == "pass" and "item18_no_tofu" in _t9)
Ps = inspect.getsource(P)
ck("10", P._cut_words("가나다 라마바 사아자차", 8) == "가나다 라마바"
   and "_frame_verdict_backstop(verdict, conf)" in inspect.getsource(P.audit_video) and Ps.count("_fatal_list(verdict)") >= 2
   and 'item["hide_channel"] = True' in inspect.getsource(P.render_video)
   and "단어 중간에서 자르지 마라" in P.comma_script_rules_text({"topic": "x", "price": 1}, P._channel("comma"))
   and "hide_channel: bool = False" in inspect.getsource(A) and inspect.getsource(L).count("fit_to_box(") >= 7
   and "FIT_BOX = {" in inspect.getsource(L) and "while size > 22:" not in inspect.getsource(L))
if F:
    print("FAIL", F); sys.exit(1)
print(f"OK ({N}/{N})")
