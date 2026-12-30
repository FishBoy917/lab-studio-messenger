# -*- coding: utf-8 -*-
"""selfcheck_card_font.py — 카드 3채널 폰트(Pretendard) · 등대지기 쉬운 말 게이트 자체점검 (2026-12-25 FN)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① 폰트 후보: 저장소 동봉 assets/fonts/Pretendard-Bold.otf 최우선 → 시스템 Pretendard → 맑은 고딕 폴백
② 글꼴 실측: Pretendard '헤' ㅎ·ㅔ 분리(연결 요소 4개 ≥) · '환헤지 기간 연장도 의결' 68px 한 줄 폭 860 이내
③ 카드 템플릿 버전: 뉴스 v6 · 오늘의 한 장 v4
④ 하단 자막 글꼴: 카드 3채널만 --font Pretendard · 다른 채널은 미전달
⑤ 뮤즈 지시문(등대 card_only·photo_mixed): 쉬운 말 규칙(환헤지 → 환율 방어)
⑥ 마크 QM ㉔(쉬운 말): 프롬프트 반영 · NEWS_QM_KEYS 포함 · 빠지면 auto fail(백스톱) · qm_tone·note ⑧
⑦ 자막 개행 보존: 대본 text 의 \n 을 자막 줄 경계로 (draw_text_block)
"""
import inspect
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_moa_trigger as T  # noqa: E402
import mw_pillow_chart as PC  # noqa: E402
import shorts_assembler as A  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# ---------------------------------------------------------------- ① 폰트 후보
CAND = tuple(PC.NEWS_FONT_PATHS)
check("① 후보 1번 = 저장소 동봉 assets/fonts/Pretendard-Bold.otf",
      str(CAND[0]).replace("\\", "/").endswith("/assets/fonts/Pretendard-Bold.otf")
      and Path(CAND[0]) == (Path(getattr(PC, "CARD_FONT_DIR", "/nonexistent")) / "Pretendard-Bold.otf")
      and (HERE.parent / "assets" / "fonts" / "Pretendard-Bold.otf") == Path(CAND[0]), str(CAND[0]))
check("① 저장소 동봉 Pretendard-Bold.otf 설치 확인(OFL · 1MB 이상)",
      Path(CAND[0]).is_file() and Path(CAND[0]).stat().st_size > 1_000_000,
      "파일 없음 — assets/fonts/Pretendard-Bold.otf 설치 필요")
check("① 시스템 Pretendard 후보(2번) → 맑은 고딕 폴백 유지",
      str(CAND[1]).replace("\\", "/").lower().endswith("/pretendard-bold.otf")
      and any(str(p).lower().endswith("malgunbd.ttf") for p in CAND)
      and len(CAND) >= 5)
_font = next((p for p in CAND if Path(p).is_file()), "")
check("① 실제로 집히는 폰트 = Pretendard Bold", _font == CAND[0]
      and _font and ImageFont.truetype(_font, 68).getname() == ("Pretendard", "Bold"), _font)
check("① OFL 라이선스 파일 동봉(assets/fonts/LICENSE.txt)", (HERE.parent / "assets" / "fonts" / "LICENSE.txt").is_file()
      and "Open Font License" in (HERE.parent / "assets" / "fonts" / "LICENSE.txt").read_text(encoding="utf-8", errors="replace"))

# ---------------------------------------------------------------- ② 글꼴 실측 — '헤' ㅎ·ㅔ 분리


def _components(font_path: str, size: int, ch: str) -> int:
    f = ImageFont.truetype(font_path, size)
    im = Image.new("L", (size * 2 + 20, size + 40), 0)
    ImageDraw.Draw(im).text((10, 10), ch, font=f, fill=255)
    px = im.load()
    W, H = im.size
    seen = [[False] * W for _ in range(H)]
    n = 0
    for y in range(H):
        for x in range(W):
            if px[x, y] > 128 and not seen[y][x]:
                st = [(x, y)]
                seen[y][x] = True
                cnt = 0
                while st:
                    cx, cy = st.pop()
                    cnt += 1
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < W and 0 <= ny < H and not seen[ny][nx] and px[nx, ny] > 128:
                            seen[ny][nx] = True
                            st.append((nx, ny))
                if cnt > 12:
                    n += 1
    return n


if _font:
    _c68 = _components(_font, 68, "헤")
    check("② Pretendard '헤' 68px — ㅎ·ㅔ 분리(연결 요소 ≥4)", _c68 >= 4, f"components={_c68}")
    _c78 = _components(_font, 78, "헤")
    check("② Pretendard '헤' 78px 도 분리(≥4)", _c78 >= 4, f"components={_c78}")
    _dr = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    _w = _dr.textlength("환헤지 기간 연장도 의결", font=ImageFont.truetype(_font, 68))
    check("② '환헤지 기간 연장도 의결' 68px 한 줄 폭 ≤ 860(뉴스 카드 불릿 폭)", _w <= 860, f"width={_w:.0f}")
    _w2 = _dr.textlength("2027년 1월 국민연금 운용", font=ImageFont.truetype(_font, 78))
    check("② 카드 제목(78px) 16자 한 줄 폭 ≤ 940", _w2 <= 940, f"width={_w2:.0f}")
else:
    check("② Pretendard 글꼴 실측(폰트 없음)", False)

# ---------------------------------------------------------------- ③ 카드 템플릿 버전
check("③ 뉴스 카드 템플릿 v9 (2026-12-30 LH — 등대 그리드 세이프존·요약 박스 제거)", PC.NEWS_TEMPLATE_VERSION == "2026-12-30.v9", PC.NEWS_TEMPLATE_VERSION)
check("③ 오늘의 한 장 템플릿 v4", PC.LIFE_CARD_TEMPLATE_VERSION == "2026-12-25.v4", PC.LIFE_CARD_TEMPLATE_VERSION)

# ---------------------------------------------------------------- ④ 하단 자막 글꼴 — 카드 3채널만
_cfc = tuple(getattr(P, "CARD_FONT_CHANNELS", ()))
_cfp = Path(getattr(P, "CARD_FONT_PATH", "/nonexistent"))
check("④ CARD_FONT_CHANNELS = lighthouse·vector·gakkeum", _cfc == ("lighthouse", "vector", "gakkeum"), str(_cfc))
check("④ CARD_FONT_PATH = REPO_ROOT/assets/fonts/Pretendard-Bold.otf",
      _cfp == (P.REPO_ROOT / "assets" / "fonts" / "Pretendard-Bold.otf"), str(_cfp))

_TMP = Path(tempfile.mkdtemp(prefix="card_font_sc_"))
_ORIG = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)


class _Run:
    def __init__(self, cmd):
        self.cmd, self.returncode, self.stdout, self.stderr = cmd, 0, "", ""


def _sim(key, script, job=None):
    seen = {}

    def _fake(cmd, **kw):
        seen["cmd"] = list(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_bytes(b"\x00")
        seen["json"] = json.loads(Path(cmd[cmd.index("--script") + 1]).read_text(encoding="utf-8"))
        return _Run(cmd)

    P.subprocess.run = _fake
    conf = C.get_channel(key)
    P.render_video(script, conf, f"sc_{key}", conf["label"], job=job)
    return seen


def _font_arg(cmd):
    return cmd[cmd.index("--font") + 1] if "--font" in cmd else ""


try:
    P.DRAFT_DIR = _TMP / "01_draft"
    P.REVIEW_DIR = _TMP / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    I.ensure_scene_images = lambda *a, **k: []
    P._pick_bgm = lambda *a, **k: None
    os.environ.pop("NEWS_VISUAL_MODE", None)
    _news_script = {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}
    for _k in ("lighthouse", "vector"):
        _s = _sim(_k, _news_script, {"news_issue": True})
        check(f"④ {_k} — --font Pretendard 전달",
              _font_arg(_s["cmd"]) == str(_cfp) and Path(_font_arg(_s["cmd"])).is_file(), str(_font_arg(_s["cmd"])))
    _g = _sim("gakkeum", {"title": "t", "scenes": [{"text": "a", "tts": "a"}], "cardnews": {"cover": {"title": "x"}}})
    check("④ gakkeum — --font Pretendard 전달", _font_arg(_g["cmd"]) == str(_cfp), str(_font_arg(_g["cmd"])))
    _c = _sim("comma", {"title": "t", "scenes": [{"text": "a", "tts": "a"}]})
    check("④ comma — 기존 폰트 유지(--font 없음)", "--font" not in _c["cmd"], str(_c["cmd"])[:200])
    _n = _sim("nyunkkambbak", {"title": "t", "scenes": [{"text": "a", "tts": "a"}]})
    check("④ nyunkkambbak — 기존 폰트 유지(--font 없음)", "--font" not in _n["cmd"], str(_n["cmd"])[:200])
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG

# ---------------------------------------------------------------- ⑤ 뮤즈 지시문 — 쉬운 말 규칙
_lh_card = T._NEWS_RULES_LIGHTHOUSE_CARD
_lh_mix = T._NEWS_RULES_LIGHTHOUSE
check("⑤ 등대 card_only 규칙 — 쉬운 말(환헤지 → 환율 방어 · 괄호 풀이 · 낭독(tts)은 말로 풀이)",
      "쉬운 말" in _lh_card and "환헤지 → 환율 방어" in _lh_card and "괄호로 짧게 풀어" in _lh_card
      and "낭독(tts)" in _lh_card and "말로 풀어 쓴다" in _lh_card)
check("⑤ 등대 photo_mixed 규칙 — 쉬운 말 규칙(낭독 포함)", "쉬운 말" in _lh_mix and "환헤지 → 환율 방어" in _lh_mix
      and "낭독(tts)" in _lh_mix)
_hand = {"channel": "lighthouse", "channel_name": "등대지기", "topic": "국민연금 운용 기준",
         "slot_key": "news-0900", "run_date": "2026-12-25", "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
         "keywords": ["국민연금"], "facts": ["2027년 1월부터 국민연금 운용 기준이 달라진다."],
         "source": {"name": "서울Pn", "date": "2026-12-24", "url": "https://example.com/a"},
         "article_summary": "국민연금 운용 기준 변경.", "meeting": {"result": "pass"}}
_dl = datetime(2026, 12, 25, 1, 30, tzinfo=T.KST)
_ins = T._news_instruction(_hand, _dl, _hand["task_id"])
check("⑤ 실제 뮤즈 지시문에 쉬운 말 규칙 실림(등대 · 낭독 포함)",
      "쉬운 말" in _ins and "환헤지 → 환율 방어" in _ins and "낭독(tts)" in _ins)
check("⑤ 벡터 규칙에도 쉬운 말 규칙(현장 용어는 그대로 · 어려운 금융·법률 용어만)",
      "쉬운 말" in T._NEWS_RULES_VECTOR_CARD and "현장 용어는 그대로" in T._NEWS_RULES_VECTOR_CARD
      and "쉬운 말" in T._NEWS_RULES_VECTOR and "현장 용어는 그대로" in T._NEWS_RULES_VECTOR)
_ins_v = T._news_instruction({**_hand, "channel": "vector", "channel_name": "벡터 라이더 랩"}, _dl, _hand["task_id"])
check("⑤ 벡터 실제 뮤즈 지시문에 쉬운 말 규칙 실림", "현장 용어는 그대로" in _ins_v)

# ---------------------------------------------------------------- ⑥ 마크 QM ㉔ — 쉬운 말
check("⑥ NEWS_QM_KEYS 에 item24_easy_words", "item24_easy_words" in P.NEWS_QM_KEYS, str(P.NEWS_QM_KEYS))
check("⑥ QM_NEWS_BLOCK — ㉔ 쉬운 말 문구·키(낭독(tts) 포함)",
      "㉔ 쉬운 말(easy_words)" in P.QM_NEWS_BLOCK and "item24_easy_words" in P.QM_NEWS_BLOCK
      and "환헤지" in P.QM_NEWS_BLOCK and "환율 방어" in P.QM_NEWS_BLOCK and "㉑~㉔" in P.QM_NEWS_BLOCK
      and "낭독(tts)" in P.QM_NEWS_BLOCK and "말로 풀어" in P.QM_NEWS_BLOCK)
_conf_lh = C.get_channel("lighthouse")
_prompt = P._audit_prompt({"news_issue": True, "recent_chart_types": []}, _conf_lh,
                          {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}, [])
check("⑥ 마크 검수 프롬프트(news_issue)에 ㉔·item24_easy_words", "㉔ 쉬운 말(easy_words)" in _prompt
      and "item24_easy_words" in _prompt and "환율 방어" in _prompt)
_v_ok = {"overall": "pass", "items": {k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS}}
check("⑥ 백스톱: ㉑~㉔ 모두 pass → overall pass", P._news_verdict_backstop(dict(_v_ok)).get("overall") == "pass")
_v_no24 = {"overall": "pass", "items": {k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS if k != "item24_easy_words"}}
_vr = P._news_verdict_backstop(dict(_v_no24))
check("⑥ 백스톱: item24 빠지면 강제 fail", _vr.get("overall") == "fail" and "item24_easy_words" in (P._fatal_list(_vr) or []))
_v_24f = {"overall": "pass", "items": {**{k: {"pass": True, "evidence": "x"} for k in P.NEWS_QM_KEYS},
                                       "item24_easy_words": {"pass": False, "evidence": "환헤지 그대로"}}}
check("⑥ 백스톱: item24 fail 이면 강제 fail", P._news_verdict_backstop(dict(_v_24f)).get("overall") == "fail")
_tone = str(C.CHANNEL_CONFIG["lighthouse"].get("qm_tone") or "")
check("⑥ 등대 qm_tone — 어려운 금융·경제 용어(예: 환헤지) 바꾸기/괄호 풀이 · 낭독은 말로",
      "환헤지" in _tone and "괄호로 짧게 풀어 쓴다" in _tone and "어려운 행정·금융 용어" in _tone
      and "낭독은 괄호를 읽지 않으니" in _tone)
_notes = [str(x) for x in (C.CHANNEL_CONFIG["lighthouse"]["qm"].get("notes") or [])]
check("⑥ 등대 QM note ⑧ — 쉬운 말 예시(환헤지 → 환율 방어 · 낭독(tts) 포함)",
      any(("환헤지" in n and "환율 방어" in n and "수탁자 책임활동" in n and "낭독(tts)" in n) for n in _notes), str(_notes)[:200])
check("⑥ 등대 마크 프롬프트에 note ⑧ 쉬운 말 실림", "환율 방어" in C.channel_audit_template("lighthouse"))
check("⑥ QM ⑱ — 획 맞닿음 예외는 맑은 고딕 채널만(카드 3채널 Pretendard 는 예외 없음)",
      "맑은 고딕을 쓰는 채널의 고유 획 맞닿음" in P.QM_FRAME_BLOCK
      and "Pretendard 글꼴이라 이 예외가 적용되지 않는다" in P.QM_FRAME_BLOCK)

# ---------------------------------------------------------------- ⑦ 자막 개행 보존
_sa_draw = inspect.getsource(A.draw_text_block)
check("⑦ draw_text_block — 대본 text 개행(\\n)을 문단으로 나눠 wrap",
      'str(text).split("\\n")' in _sa_draw and "wrap_text(_p, font, max_w, draw)" in _sa_draw)
if _font:
    _im = Image.new("RGB", (1080, 1920), (255, 255, 255))
    _okd = A.draw_text_block(_im, "새 적용 시점부터\n안내를 확인하세요", _font, (150, 72, 50), 2, 52, 16)
    _g = _im.convert("L").load()
    _bands = []
    _cur = None
    for _y in range(1920):                        # 자막은 어두운 판 위 흰 글자 — 판이 어두운 줄에서 밝은 픽셀(>220)로 줄 밴드를 찾는다
        _c = sum(1 for _x in range(100, 980) if _g[_x, _y] > 220) if _g[5, _y] < 200 else 0
        if _c > 10:
            _cur = [_y, _y] if _cur is None else [_cur[0], _y]
        elif _cur is not None:
            _bands.append(tuple(_cur))
            _cur = None
    if _cur is not None:
        _bands.append(tuple(_cur))
    _x1 = [x for x in range(100, 980) if any(_g[x, y] > 220 for y in range(_bands[0][0], _bands[0][1] + 1))] if _bands else []
    _w1 = (max(_x1) - min(_x1) + 1) if _x1 else 0
    _exp = ImageDraw.Draw(Image.new("RGB", (10, 10))).textlength("새 적용 시점부터", font=ImageFont.truetype(_font, 84))
    check("⑦ 2줄 자막이 대본 줄 그대로(1줄 폭 = '새 적용 시점부터' 폭)", _okd and len(_bands) == 2
          and abs(_w1 - _exp) <= 24, f"bands={len(_bands)} w1={_w1} exp={_exp:.0f}")
    # v1.1 — 상한 초과 동작: 문단(줄바꿈)을 지키면 max_lines 를 넘을 때 → 개행을 합쳐 접는 폴백(기존 동작)
    _im3 = Image.new("RGB", (1080, 1920), (255, 255, 255))
    _ok3 = A.draw_text_block(_im3, "한 줄\n두 줄\n세 줄", _font, (150, 72, 50), 2, 52, 16)
    check("⑦ 3문단·2줄 상한 — 문단 유지 실패 → 개행 합쳐 접기 폴백으로 통과", _ok3 is True)
    check("⑦ 폴백 소스 — 문단 유지 실패 뒤 wrap_text(text) 합침 경로", "if not fits:" in _sa_draw and "_m = wrap_text(text, font, max_w, draw)" in _sa_draw)
    # 한 문단이 최소 폰트(52px)에서도 2줄·16자를 넘으면 False(기존과 동일한 반려)
    _im4 = Image.new("RGB", (1080, 1920), (255, 255, 255))
    _ok4 = A.draw_text_block(_im4, "가나다라마바사아자차카타파하" * 4, _font, (150, 72, 50), 2, 52, 16)
    check("⑦ 최소 폰트에서도 2줄·16자 초과 → False(기존과 동일)", _ok4 is False)
    # 빈 밴드 가드 — bands 가 비어도 예외 없이 FAIL 보고(크래시 금지)
    check("⑦ 빈 밴드 가드 — _bands 비어도 _bands[0] 인덱스 예외 없음", "if _bands else []" in inspect.getsource(sys.modules[__name__]))

# ---------------------------------------------------------------- ⑧ 하단 푸터 대비(최소 범위)
def _lum(rgb):
    def _c(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])


def _cr(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


_ftc = (100, 94, 86)
_fbg = {"lighthouse": PC.NEWS_CARD_THEMES["lighthouse"]["bg"], "vector": PC.NEWS_CARD_THEMES["vector"]["bg"]}
check("⑧ 하단 푸터 글자 대비 ≥4.5 (등대=따뜻한 크림 바탕 · 벡터=딥네이비 배경) · 테마 footer 색 (2026-12-27 UD v8)",
      PC.NEWS_CARD_THEMES["lighthouse"]["footer"] == _ftc
      and all(_cr(PC.NEWS_CARD_THEMES[k]["footer"], _fbg[k]) >= 4.5 for k in ("lighthouse", "vector")),
      str({k: round(_cr(PC.NEWS_CARD_THEMES[k]["footer"], _fbg[k]), 2) for k in ("lighthouse", "vector")}))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
