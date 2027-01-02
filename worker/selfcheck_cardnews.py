# -*- coding: utf-8 -*-
"""selfcheck_cardnews.py — 오늘의 한 장(가끔) 생활 카드뉴스 자체점검 (2026-12-24 CN · v1.2).

확인: 채널 설정(오늘의 한 장·20~27초·이미지 소싱 0) · 카드 대비(본문·강조·보조 4.5:1) · generate_life_card 4변형(1080×1920 9:16 풀프레임 v5)
      · 자동 축소 하한 반려·금지어(무료/단독 0원 경계) · 뮤즈 대본 검증(확정 규격표 §2-7 · 7장·92~124자·출처 name/date)
      · 7장면 매핑 + _validate_script(news=True) 통과 · 1080×1920 패드 · 카드뉴스 이미지 7장 생성 · 카드 렌더 실패 deterministic 차단
      · Scene.no_veil · mw_sns 14일 창·32주제·회당 1건
"""
import inspect, json, re, sys, tempfile
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H.parent / "scripts")]
import shorts_assembler as A
import mw_channel_config as C
import mw_pillow_chart as PC
import mw_a1_producer as P
import mw_a1_images as I
import mw_sns as S
from PIL import Image
from PIL import ImageDraw, ImageFont

# 2026-12-25 CT — 로컬(비 Windows) 사본에서도 카드 렌더 검사를 돌릴 수 있게 한글 폰트 대체 경로를 붙인다(서버 Windows 는 malgunbd 우선 그대로)
if not any(Path(p).is_file() for p in PC.NEWS_FONT_PATHS):
    for _cand in ("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
                  "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"):
        if Path(_cand).is_file():
            PC.NEWS_FONT_PATHS = (_cand,) + tuple(PC.NEWS_FONT_PATHS)
            break

F, N = [], 0


def ck(n, ok, detail=""):
    global N
    N += 1
    if not ok:
        F.append(f"{n} {detail}".strip())


def _lum(rgb):
    def ch(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _cr(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ① 채널 설정 — 오늘의 한 장 · 이미지 정책(이미지 소싱 0) · 수경재배 문구 제거
_gk = C.CHANNEL_CONFIG["gakkeum"]
_img_blob = json.dumps(_gk.get("image") or {}, ensure_ascii=False).lower()
ck("1", _gk["name"] == "오늘의 한 장" and _gk["label"] == "오늘의 한 장"
   and _gk["min_s"] == 20 and _gk["max_s"] == 27
   and C.channel_key("오늘의 한 장") == "gakkeum" and C.channel_key("가끔상추") == "gakkeum"
   and C.short_name("gakkeum") == "한장"
   and "생활 카드뉴스" in _gk["qm"]["items"]["item9"]
   and "#오늘의한장" in _gk["hashtags"]
   and (_gk.get("image_policy") or {}).get("allow_pollinations") is False
   and C.image_policy("gakkeum").get("allow_pollinations") is False
   and "lettuce" not in _img_blob and "hydroponic" not in _img_blob and "상추" not in _img_blob
   and bool(((_gk.get("image") or {}).get("queries") or []))     # 회의 시각자료 게이트(_auto_scene_available)용 자리 유지
   , _img_blob[:120])

# ② 카드 대비 — 배경/글자·강조·보조(muted) 4.5:1 이상 · 강조 위 흰 글자 금지
ck("2", _cr(PC.LIFE_CARD_BG, PC.LIFE_CARD_INK) >= 4.5 and _cr(PC.LIFE_CARD_ACCENT, PC.LIFE_CARD_INK) >= 4.5
   and _cr(PC.LIFE_CARD_ACCENT, (255, 255, 255)) < 4.5 and _cr(PC.LIFE_CARD_MUTED, PC.LIFE_CARD_BG) >= 4.5,
   f"muted {_cr(PC.LIFE_CARD_MUTED, PC.LIFE_CARD_BG):.2f}")

SAMPLE = {
    "title": "겨울 결로, 순서만 바꿔도 덜 생깁니다",
    "cover": {"title": "겨울 결로, 순서가 달라요", "sub": "아침 5분 습관 4가지"},
    "cards": [
        {"head": "환기부터", "lines": ["기상 직후 3분 창문 열기", "찬 공기로 습기를 먼저 뺀다"]},
        {"head": "닦을 때는 따뜻한 물", "lines": ["헝겊은 따뜻한 물에 적신다", "창틀 물기는 위에서 아래로"]},
        {"head": "히터보다 환기 먼저", "lines": ["난방 켠 채 환기하면 손해", "외출 직전 5분이 좋다"]},
        {"head": "커튼은 걷어 두세요", "lines": ["커튼 틈에 습기가 갇힌다", "아침에는 커튼을 활짝"]},
    ],
    "summary": ["환기는 기상 직후", "닦기는 따뜻한 물 헝겊", "커튼은 걷어 두기"],
    "cta_sns": {"line": "다음 겨울에 보려면 구독해 주세요"},
    "tts": [
        "겨울 결로, 순서만 바꿔도 덜 생깁니다.",
        "먼저 기상 직후 3분 환기입니다.",
        "닦을 땐 따뜻한 물 헝겊으로 위에서 아래로.",
        "난방 켠 채 환기는 열이 빠집니다. 외출 전 5분.",
        "커튼 틈엔 습기가 갇힙니다. 아침엔 활짝.",
        "환기 먼저, 따뜻한 헝겊, 커튼 걷기.",
        "우리 집은 창문을 언제 여시나요? 구독해 주세요.",
    ],
    "caption": {"first": "결로는 닦는 순서보다 환기 순서가 먼저입니다.", "body": "겨울 원룸 결로 습관 4가지.", "hashtags": ["#오늘의한장", "#카드뉴스"]},
    "sources": [{"name": "기상청", "date": "2026-12"}],
}

# ③ 대본 검증 — 확정 규격표(§2-7) 정상 1건 통과 + 위반 케이스 + 경계(통과) 케이스
V = P._cardnews_validate
cta20 = "다음에도 보려면 꼭 구독해 두세요".ljust(20, "요")
ck("3", V(SAMPLE) is True and P._cardnews_tts_chars(SAMPLE) == 124
   and not V({**SAMPLE, "tts": SAMPLE["tts"][:6]})
   and not V({**SAMPLE, "cards": SAMPLE["cards"][:3]})
   and not V({**SAMPLE, "cta_sns": {"line": "다음에 또 보세요"}})
   and not V({**SAMPLE, "sources": []})
   and not V({**SAMPLE, "cover": {"title": "무료로 하는 겨울 결로 정리", "sub": "x"}})
   and not V({**SAMPLE, "tts": SAMPLE["tts"][:6] + ["많이 구독 바랍니다"]})
   and not V({**SAMPLE, "cover": {"title": "열여덟 글자를 넘기는 아주 긴 결로 제목", "sub": "x"}})
   # v1.2 정렬 규격 위반 5종 — 표지 부제 27자 · 불릿 3줄 · '구독' 2개 · cta 21자 · sources 날짜 없음
   and not V({**SAMPLE, "cover": {"title": SAMPLE["cover"]["title"], "sub": "가" * 27}})
   and not V({**SAMPLE, "cards": [{**SAMPLE["cards"][0], "lines": SAMPLE["cards"][0]["lines"] + ["셋째 줄"]}] + SAMPLE["cards"][1:]})
   and not V({**SAMPLE, "cta_sns": {"line": "구독하고 구독해 두세요"}})
   and not V({**SAMPLE, "cta_sns": {"line": "다음에도 보려면 꼭 구독해 두세요 여러분"}})
   and not V({**SAMPLE, "cta_sns": {"line": "저장하고 구독해 주세요"}})
   and not V({**SAMPLE, "sources": [{"name": "기상청"}]})
   # v1.3 — sources 가 여럿일 때 name·date 둘 다 있는 항목이 1개 이상이면 통과(N3-2 와 같은 기준 · CN-7 은 그 항목을 고른다)
   and V({**SAMPLE, "sources": [{"name": "기상청"}, {"name": "환경부", "date": "2026-12"}]}) is True
   # 경계(통과) — 부제 26자 · 불릿 2줄 · '구독' 1개 · cta 20자 · name+date
   and V({**SAMPLE, "cover": {"title": SAMPLE["cover"]["title"], "sub": "가" * 26}}) is True
   and V({**SAMPLE, "cta_sns": {"line": cta20}}) is True and len(cta20) == 20 and cta20.count("구독") == 1
   # 금지어 경계 — '150원' 금액은 오탐 아님(통과) · 단독 '0원' 은 반려
   and V({**SAMPLE, "cover": {"title": SAMPLE["cover"]["title"], "sub": "150원 아끼는 법"}}) is True
   and not V({**SAMPLE, "cover": {"title": SAMPLE["cover"]["title"], "sub": "단독 0원 이벤트"}}),
   "validate")

# ④ 7장면 매핑 + _validate_script — 마지막 장면 text 는 cta_sns.line('구독'), 질문·구독은 마지막 tts 줄
_gk_conf = C.CHANNEL_CONFIG["gakkeum"]
_job = {"topic": SAMPLE["title"], "channel_name": "오늘의 한 장",
        "news_source_name": "기상청", "news_source_date": "2026-12"}
sc = P._cardnews_scenes(SAMPLE)
ck("4", len(sc) == 7 and sc[0]["text"] == SAMPLE["cover"]["title"] and sc[1]["text"] == "환기부터"
   and sc[6]["tts"] == SAMPLE["tts"][6] and all(s.get("image_query") for s in sc)
   and P._validate_script(P._cardnews_muse_script(_job, SAMPLE), conf=_gk_conf, news=True) is True
   and "구독" in sc[6]["text"]
   and P._validate_script(P._cardnews_muse_script(_job, SAMPLE), conf=_gk_conf) is True)

# ⑤ generate_life_card — 4변형 1080×1920(9:16 풀프레임 v5) · 하한 반려 · 금지어 경계 · 규격 상한(요약 20자×3 · cta 20자) 렌더
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    ev1 = PC.generate_life_card("cover", SAMPLE["cover"], td / "c1.jpg", index=1)
    ev2 = PC.generate_life_card("body", SAMPLE["cards"][0], td / "c2.jpg", index=2)
    ev3 = PC.generate_life_card("summary", {"summary": SAMPLE["summary"]}, td / "c6.jpg", index=6)
    ev4 = PC.generate_life_card("cta", {"line": SAMPLE["cta_sns"]["line"], "source_name": "기상청", "source_date": "2026-12"}, td / "c7.jpg", index=7)
    # 검증을 통과하는 규격 경계 입력이 렌더에서 반려되지 않는가 — 요약 20자×3 · cta 20자 · 금액 '150원'
    ev5 = PC.generate_life_card("summary", {"summary": ["가나다라마바사아자차카타파하가나다라마바",
                                                         "나다라마바사아자차카타파하가나다라마바가",
                                                         "다라마바사아자차카타파하가나다라마바가나"]}, td / "c8.jpg", index=6)
    ev6 = PC.generate_life_card("cta", {"line": cta20, "source_name": "기상청", "source_date": "2026-12"}, td / "c9.jpg", index=7)
    ev7 = PC.generate_life_card("body", {"head": "요금 아끼기", "lines": ["150원 아끼는 방법", "찬 공기로 습기를 뺀다"]}, td / "c10.jpg", index=2)
    # v1.3 — 검증을 통과한 입력은 렌더에서 변형되지 않는다: 중복 불릿 2줄 그대로 · 중복 요약 3줄 그대로 · 긴 출처 안 자르고 다 그림 · 출처명 '무료' 는 반려 아님(§2-7 금지어 범위)
    ev8 = PC.generate_life_card("body", {"head": "요금 아끼기", "lines": ["같은 줄 그대로", "같은 줄 그대로"]}, td / "c11.jpg", index=2)
    ev9 = PC.generate_life_card("summary", {"summary": ["같은 요약 줄", "같은 요약 줄", "다른 요약 줄"]}, td / "c12.jpg", index=6)
    ev10 = PC.generate_life_card("cta", {"line": "다음에도 보면 구독해 주세요", "source_name": "기후에너지환경연구원 정책보고서 부록 아주 긴 출처 이름", "source_date": "2026-12"}, td / "c13.jpg", index=7)
    ev11 = PC.generate_life_card("cta", {"line": "다음에도 보면 구독해 주세요", "source_name": "무료 기관", "source_date": "2026-12"}, td / "c14.jpg", index=7)
    sizes = set()
    for f in (td / "c1.jpg", td / "c2.jpg", td / "c6.jpg", td / "c7.jpg"):
        with Image.open(f) as im:
            sizes.add(im.size)
    bad = 0
    for kind, data in (("body", {"head": "가" * 30, "lines": ["나" * 30]}),
                       ("body", {"head": "", "lines": []}),
                       ("summary", {"summary": ["하나", "둘"]}),
                       ("cta", {"line": "0원에 구독해 주세요", "source_name": "기상청", "source_date": "2026-12"}),
                       ("cta", {"line": "저장하고 구독해 주세요", "source_name": "기상청", "source_date": "2026-12"}),
                       ("body", {"head": "요금", "lines": ["단독 0원 이벤트", "아무 내용"]})):
        try:
            PC.generate_life_card(kind, data, td / "x.jpg", index=1)
        except ValueError:
            bad += 1
    ck("5", all(e.get("type") == "life_card" and e.get("width") == 1080 and e.get("height") == 1920 for e in (ev1, ev2, ev3, ev4, ev5, ev6, ev7, ev8, ev9, ev10, ev11))
       and sizes == {(1080, 1920)} and bad == 6, f"bad {bad}")

    # ⑥ 1080×1920 패드 · 카드뉴스 이미지 7장
    recs = I._ensure_life_card_images({"title": SAMPLE["title"], "cardnews": SAMPLE,
                                       "news_source": {"name": "기상청", "date": "2026-12"}},
                                      C.CHANNEL_CONFIG["gakkeum"], "vid-test-0001", SAMPLE["title"],
                                      td / "assets", td / "assets" / "images.json")
    with Image.open(recs[0]["path"]) as im0:
        pad_size = im0.size
    src_life = inspect.getsource(I._ensure_life_card_images)
    # v1.3 — 출처 선택이 검증과 같은 기준: name 만 있는 첫 항목을 건너뛰고 name·date 둘 다 있는 항목을 출처로 쓴다
    recs2 = I._ensure_life_card_images({"title": SAMPLE["title"], "cardnews": {**SAMPLE, "sources": [{"name": "기상청"}, {"name": "환경부", "date": "2026-12"}]},
                                        "news_source": {"name": "기상청", "date": "2026-12"}},
                                       C.CHANNEL_CONFIG["gakkeum"], "vid-test-0002", SAMPLE["title"],
                                       td / "assets2", td / "assets2" / "images.json")
    _p2 = (recs2[6].get("chart") or {}).get("parameters") or {}
    ck("6", len(recs) == 7 and all(r.get("match") == "verified" and Path(r["path"]).is_file() for r in recs)
       and pad_size == (1080, 1920) and all(r.get("chart", {}).get("type") == "life_card" for r in recs)
       and "_from_pollinations" not in src_life and "_from_commons" not in src_life and "_from_pool" not in src_life
       and _p2.get("source_name") == "환경부" and _p2.get("source_date") == "2026-12")

# ⑦ Scene.no_veil · 렌더 플래그 · 카드 렌더 실패 deterministic 차단(대체 소싱 없음)
srcP, srcA = inspect.getsource(P), inspect.getsource(A)
_rb = P._cardnews_render_blocked({"topic": "t", "channel": "gakkeum"},
                                 [{"scene": 1, "match": "none"}])
ck("7", "no_veil: bool = False" in srcA and 'no_veil=bool(s.get("no_veil"))' in srcA
   and "if not sc.no_veil:" in srcA
   and 'item["no_veil"] = True' in srcP and 'script_json["motion"] = False' in srcP
   and "cardnews_prepared" in srcP and "_cardnews_compose_blocked" in srcP
   and _rb.get("reason") == "cardnews_render_failed" and _rb.get("failure_class") == "deterministic"
   and _rb.get("fail_cause") == "cardnews_render_failed"
   and _rb.get("verdict", {}).get("overall") == "fail"
   and 'if str(conf.get("key") or "") == "gakkeum" and isinstance(script.get("cardnews"), dict):' in srcP
   and "return {**_cardnews_render_blocked(job, bad or pre_images or [])" in srcP)
srcPC = inspect.getsource(PC.generate_life_card)
# v1.3 — 렌더 변형·조용한 잘림 제거: 카드뉴스 렌더에 dedupe_lines 없음 · 출처 [:2] 자르기 없음 · 금지어는 CTA 문장만
ck("7b", "dedupe_lines(" not in srcPC and "wrap_words(src, F(36), usable, d)[:2]" not in srcPC
   and "wrap_words(src, F(SRC_SIZE), usable, d)" in srcPC and "_check_banned(line)" in srcPC
   and "_check_banned(line, src_name, src_date)" not in srcPC)

# ⑧ 뮤즈 대본 경계 — 서버 LLM 대본 생성 금지(가끔은 compose_script 분기 없음) · 마지막 장 검증은 news=True
ck("8", 'elif conf["key"] == "gakkeum":' in srcP and 'script_src = "muse-cardnews"' in srcP
   and "_cardnews_validate(script.get(\"cardnews\"))" in srcP
   and "_validate_script(script, conf=conf, news=True)" in srcP
   and 'job.get("cardnews_prepared")' in srcP and 'job.get("muse_prepared")' not in srcP.split('conf["key"] == "gakkeum"')[1].split("def ")[0])

# ⑨ mw_sns — 32주제 · 14일 창 · 회당 일상 1건
srcS = inspect.getsource(S)
ck("9", len(S.TOPIC_POOL) == 32 and "interval '14 days'" in srcS and "generate_daily_drafts(db, 1, ch)" in srcS)

# ⑩ 2026-12-25 CT(v2) — 상단 그린 헤더 바(#96EC84 + 잠은 글자 #1F2430) · 가운데 정렬·세로 중앙 배치 · 표지 제목 어절 군형 · 1080×1920 상단(0) 패드 · 자막 켜기
srcLC = inspect.getsource(PC.generate_life_card)
_srcP_cn = srcP.split('if script.get("cardnews"):')[1].split("scenes_out.append(item)")[0] if 'if script.get("cardnews"):' in srcP else ""
with tempfile.TemporaryDirectory() as td10:
    td10 = Path(td10)
    _fdir = next(p for p in PC.NEWS_FONT_PATHS if Path(p).is_file())
    evc = PC.generate_life_card("cover", SAMPLE["cover"], td10 / "cv.jpg", index=1)
    with Image.open(td10 / "cv.jpg") as _im0:
        _im0 = _im0.convert("RGB")
        _hpx, _bpx = _im0.getpixel((8, 8)), _im0.getpixel((8, _im0.height - 8))
    _dr = []
    _ot = ImageDraw.ImageDraw.text
    ImageDraw.ImageDraw.text = lambda s, xy, t, *a, **k: (_dr.append((str(t), xy[0], xy[1])), _ot(s, xy, t, *a, **k))[1]
    try:
        PC.generate_life_card("body", SAMPLE["cards"][0], td10 / "bd.jpg", index=2)
    finally:
        ImageDraw.ImageDraw.text = _ot
    _hd = [x for x in _dr if x[0] == SAMPLE["cards"][0]["head"]][0]
    _hdw = ImageDraw.Draw(Image.new("RGB", (10, 10))).textlength(_hd[0], font=ImageFont.truetype(_fdir, PC.LIFE_CARD_LIMITS["head"][1]))
    _head_center_x = _hd[1] + _hdw / 2
    _tw = PC._life_title_wrap(ImageDraw.Draw(Image.new("RGB", (10, 10))), "2027년 복권 확 바뀐다",
                              ImageFont.truetype(_fdir, PC.LIFE_CARD_LIMITS["cover_title"][1]), 984, 12)
    _pc = I._life_card_pad(td10 / "cv.jpg", td10 / "pad.jpg")
    with Image.open(td10 / "pad.jpg") as _im1:
        _im1 = _im1.convert("RGB")
        _ppx, _rpx = _im1.getpixel((8, 8)), _im1.getpixel((8, 1800))
    ck("10", evc.get("template_version") == "2027-01-02.v5"
       and all(abs(a - b) <= 3 for a, b in zip(_hpx, PC.LIFE_CARD_ACCENT)) and _bpx == PC.LIFE_CARD_BG
       and abs(_head_center_x - 540) < 1 and 150 < _hd[2] < 1000 and _tw == ["2027년 복권", "확 바뀐다"]
       and _pc and all(abs(a - b) <= 3 for a, b in zip(_ppx, PC.LIFE_CARD_ACCENT)) and _rpx == PC.LIFE_CARD_BG
       and "d.rectangle([0, 0, W, LIFE_CARD_HEADER_H], fill=acc)" in srcLC and "fill=(255, 255, 255)" not in srcLC
       and 'item["no_subtitle"] = True' in _srcP_cn,
       f"head={_hpx} body={_bpx} cx={_head_center_x:.1f} hy={_hd[2]} tw={_tw} pad={_ppx}/{_rpx}")

if F:
    print("FAIL")
    for x in F:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {N}/{N}")
