# -*- coding: utf-8 -*-
"""selfcheck_news_card_mode.py — 비쇼핑 뉴스 2채널 A안(뉴스 카드·인포그래픽 · NEWS_VISUAL_MODE) 자체 점검 (2026-12-24)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: 모드 기본값(card_only) · QM 문구 모드 전환(등대·벡터 카드 기준 / photo_mixed 기존 기준 / 다른 4채널 무변경) ·
      뮤즈 지시문(card_only 규칙·완성 예시) · card_only 예시 validate_and_fix 통과 · 카드 장면별 불릿(_news_scene_card_facts) ·
      뉴스 카드 채널 테마(등대지기·벡터) · _ensure_news_scene_images card_only 4장면 전부 카드 · _pool_apply 차단 ·
      check_visual_assets card_only 통과(shop23 제외) · script_from_muse scene_shots
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_a1_images as I  # noqa: E402
import mw_a1_meeting as M  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_news_handoff as H  # noqa: E402
import mw_pillow_chart as PC  # noqa: E402
import mw_moa_trigger as T  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="news_card_sc_"))

# 1) 모드 기본값 — NEWS_VISUAL_MODE 미설정 = card_only
os.environ.pop("NEWS_VISUAL_MODE", None)
check("1 기본값 NEWS_VISUAL_MODE 미설정 → card_only", C.news_visual_mode() == "card_only")
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
check("1 NEWS_VISUAL_MODE=photo_mixed", C.news_visual_mode() == "photo_mixed")
os.environ["NEWS_VISUAL_MODE"] = "bogus"
check("1 모르는 값 → card_only 폴백", C.news_visual_mode() == "card_only")
os.environ.pop("NEWS_VISUAL_MODE", None)


# 2) QM 문구 — 모드별(모듈 import 시점 적용이므로 서브프로세스로 확인)
def _tmpl(mode, ch):
    env = {**os.environ}
    env["NEWS_VISUAL_MODE"] = mode
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    code = ("import sys; sys.path.insert(0, %r); import mw_channel_config as C; "
            "print(C.channel_audit_template(%r)); print('|||TONE|||'); print(C.CHANNEL_CONFIG[%r]['qm_tone'])" % (str(HERE), ch, ch))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=90)
    return r.stdout


lh_card = _tmpl("card_only", "lighthouse")
lh_photo = _tmpl("photo_mixed", "lighthouse")
vt_card = _tmpl("card_only", "vector")
vt_photo = _tmpl("photo_mixed", "vector")
check("2 등대 card_only QM: 카드 기준·인물 실사 필수 해제",
      "뉴스 카드·인포그래픽" in lh_card and "인물 실사 사진은 요구하지 않는다" in lh_card
      and "첫 컷·마지막 컷에 50~70대 시니어 인물이 보여야 한다" not in lh_card, lh_card[:200])
check("2 등대 photo_mixed QM: 기존 인물 기준 유지",
      "첫 컷과 마지막 컷에 50~70대 시니어 인물이 보이지 않으면 fail" in lh_photo
      and "인물 실사 사진은 요구하지 않는다" not in lh_photo)
check("2 벡터 card_only QM: 카드 기준·인물 실사 필수 해제",
      "뉴스 카드·인포그래픽" in vt_card and "인물 실사 사진은 요구하지 않는다" in vt_card
      and "첫 컷(첫 이미지)에 인물(헬멧 쓴 라이더)이 없으면 fail" not in vt_card)
check("2 벡터 photo_mixed QM: 기존 인물 기준 유지",
      "첫 컷(첫 이미지)에 인물(헬멧 쓴 라이더)이 없으면 fail" in vt_photo
      and "인물 실사 사진은 요구하지 않는다" not in vt_photo)
lh_tone = lh_card.split("|||TONE|||")[-1]
vt_tone = vt_card.split("|||TONE|||")[-1]
check("2 등대 card_only qm_tone: 이미지 구성 문장 교체",
      "장면마다 자체 뉴스 카드" in lh_tone and "[앞: 인물 이미지]" not in lh_tone, lh_tone[-120:])
check("2 벡터 card_only qm_tone: 이미지 문장 교체",
      "자체 뉴스 카드(인포그래픽·출처 표기)" in vt_tone and "헬멧 쓴 라이더·한글 간판" not in vt_tone, vt_tone[-120:])
check("2 photo_mixed qm_tone: 등대 기존 이미지 문장 유지",
      "[앞: 인물 이미지]" in lh_photo.split("|||TONE|||")[-1])
check("2 card_only QM: 카드·공식 장면 하단 낭독 자막 복원 안내(2026-12-27 UD v8 · 등대 2026-12-30 LH 띠 문구)",
      "하단에 낭독 자막 띠가 표시된다" in lh_card and "하단에 흰 낭독 자막 박스가 표시된다" in vt_card
      and "요약 박스 없이" in lh_card and "하단 낭독 자막 없이" not in lh_card and "하단 낭독 자막 없이" not in vt_card)
for ch in ("comma", "commafinds", "gakkeum", "nyunkkambbak"):
    check(f"2 {ch} QM 두 모드 동일(무변경)", _tmpl("card_only", ch) == _tmpl("photo_mixed", ch))

# 3) 뮤즈 지시문 — card_only 규칙·완성 예시 / photo_mixed 기존 규칙
os.environ.pop("NEWS_VISUAL_MODE", None)
hand = {"channel": "lighthouse", "channel_name": "등대지기", "topic": "기초연금 인상 — 월 최대 34만 원",
        "slot_key": "news-0900", "run_date": "2026-12-23", "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
        "keywords": ["기초연금"], "facts": ["2026년 기초연금은 월 최대 34만 원까지 지급된다."],
        "source": {"name": "보건복지부", "date": "2026-12-23", "url": "https://www.mohw.go.kr/a"},
        "article_summary": "기초연금이 오른다.", "meeting": {"result": "pass"}}
dl = datetime(2026, 12, 24, 1, 30, tzinfo=T.KST)
ins_lh = T._news_instruction(hand, dl, hand["task_id"])
check("3 card_only 등대 지시문: 전 장면 card·card_facts 필수",
      '모든 장면은 shot="card"' in ins_lh and "card_facts 필수" in ins_lh
      and "첫·마지막 장면은 50~70대 시니어 인물 실사 사진" not in ins_lh)
check("3 card_only 등대 지시문: card_only 완성 예시 포함",
      '"shot": "card", "image_mode": "card"' in ins_lh and '"card_facts": ["만 65세 이상이면 대상"' in ins_lh)
hand_v = {**hand, "channel": "vector", "channel_name": "벡터 라이더 랩"}
ins_vt = T._news_instruction(hand_v, dl, hand["task_id"])
check("3 card_only 벡터 지시문: 전 장면 card·card_facts 필수",
      '모든 장면은 shot="card"' in ins_vt and "card_facts 필수" in ins_vt and "첫 장면은 반드시 person" not in ins_vt)
hand_g = {**hand, "channel": "gakkeum", "channel_name": "오늘의 한 장", "topic": "버스요금 인상 — 내년 상반기 10% 오른다"}
ins_g = T._news_instruction(hand_g, dl, hand["task_id"])
check("3 gakkeum 지시문: 카드뉴스 7장 규칙·완성 예시·템플릿",
      "오늘의 한 장" in ins_g and "카드뉴스 7장" in ins_g and '"channel":"gakkeum"' in ins_g
      and T._NEWS_EXAMPLE_GAKKEUM in ins_g and "tts 7줄" in ins_g, ins_g[:200])
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
ins_lh_p = T._news_instruction(hand, dl, hand["task_id"])
check("3 photo_mixed 등대 지시문: 기존 인물 규칙 유지",
      "첫·마지막 장면은 50~70대 시니어 인물 실사 사진" in ins_lh_p and '모든 장면은 shot="card"' not in ins_lh_p)
os.environ.pop("NEWS_VISUAL_MODE", None)

# 4) card_only 완성 예시 2종이 validate_and_fix 를 통과한다
for name, ex, ch in (("등대", T._NEWS_EXAMPLE_LIGHTHOUSE_CARD, "lighthouse"),
                     ("벡터", T._NEWS_EXAMPLE_VECTOR_CARD, "vector")):
    p = json.loads(ex)
    hh = {k: p.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}
    v, out = H.validate_and_fix(p, {"key": ch}, None, hh)
    check(f"4 card_only {name} 완성 예시 validate ok", v == "ok" and all(s["shot"] == "card" for s in (out or {}).get("scenes", [])), str(out)[:120])
    check(f"4 card_only {name} 예시 card_facts 유지", v == "ok" and len(out.get("card_facts") or []) >= 1)

# 5) 카드 장면별 불릿 — 대본 2줄 + card_facts[장면 번호] · 카드 간 교차 중복 0 · 최대 3불릿
cf = ["만 65세 이상이면 대상", "부부 합산도 받아요", "국민연금공단서도 신청", "소득인정액이 낮아야 대상"]
f1 = I._news_scene_card_facts({"text": "65세 되셨다면\n받을 돈이 있어요"}, cf, 0)
f2 = I._news_scene_card_facts({"text": "월 최대 34만 원\n기초연금 대상"}, cf, 1)
f3 = I._news_scene_card_facts({"text": "주민센터 가서\n오늘 신청하세요"}, cf, 2)
f4 = I._news_scene_card_facts({"text": "부모님도 받고 계신가요?\n구독도 눌러 주세요"}, cf, 3)
check("5 카드 불릿 1번: 대본 2줄 + card_facts[0]", f1 == ["65세 되셨다면", "받을 돈이 있어요", "만 65세 이상이면 대상"], str(f1))
check("5 카드 불릿 2번: card_facts[1]", f2 == ["월 최대 34만 원", "기초연금 대상", "부부 합산도 받아요"], str(f2))
check("5 카드 불릿 3번: card_facts[2]", f3 == ["주민센터 가서", "오늘 신청하세요", "국민연금공단서도 신청"], str(f3))
check("5 카드 불릿 4번: card_facts[3]", f4 == ["부모님도 받고 계신가요?", "구독도 눌러 주세요", "소득인정액이 낮아야 대상"], str(f4))
check("5 카드 불릿 최대 3개·56자", all(len(x) <= 56 for x in f1 + f2 + f3 + f4) and max(len(f1), len(f2), len(f3), len(f4)) == 3)
check("5 card_facts 없으면 대본 줄만", I._news_scene_card_facts({"text": "제목만"}, [], 0) == ["제목만"])
_used = set()
g1 = I._news_scene_card_facts({"text": "65세 되셨다면\n받을 돈이 있어요"}, cf, 0, _used)
g2 = I._news_scene_card_facts({"text": "65세 되셨다면\n다른 줄"}, cf, 1, _used)
check("5 교차 중복 0 — 앞 카드에서 쓴 줄은 건너뛴다", g1 == ["65세 되셨다면", "받을 돈이 있어요", "만 65세 이상이면 대상"]
      and g2 == ["다른 줄", "부부 합산도 받아요", "국민연금공단서도 신청"], str(g2))

# 6) 뉴스 카드 채널 테마 — 등대지기(기본) · 벡터(다크헤더+노랑)
if not any(Path(p).is_file() for p in PC.NEWS_FONT_PATHS):
    for cand in ("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
                 "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"):
        if Path(cand).is_file():
            PC.NEWS_FONT_PATHS = (cand,) + tuple(PC.NEWS_FONT_PATHS)
            break
lh_out = TMP / "lh.jpg"
vt_out = TMP / "vt.jpg"
ev_lh = PC.generate_news_infographic("기초연금 34만 원", ["기초연금 34만 원", "받으실 수 있어요", "대상: 만 65세 이상"],
                                      "보건복지부", "2026-12-23", lh_out, index=1, total=4)
ev_vt = PC.generate_news_infographic("기초연금 34만 원", ["기초연금 34만 원", "받으실 수 있어요", "대상: 만 65세 이상"],
                                      "보건복지부", "2026-12-23", vt_out, index=1, total=4, channel="vector")
check("6 등대 카드: news_infographic·1080×1920·파일", ev_lh["type"] == "news_infographic" and lh_out.exists()
      and ev_lh.get("width") == 1080 and ev_lh.get("height") == 1920 and lh_out.stat().st_size >= 4000)
check("6 등대 카드: parameters.channel lighthouse·template v9 (2026-12-30 LH)",
      ev_lh["parameters"].get("channel") == "lighthouse" and ev_lh.get("template_version") == "2026-12-30.v9")
check("6 벡터 카드: parameters.channel vector·파일", ev_vt["parameters"].get("channel") == "vector"
      and vt_out.exists() and vt_out.stat().st_size >= 4000)
check("6 같은 내용도 채널 테마로 그림이 다르다", ev_vt["sha256"] != ev_lh["sha256"])
check("6 채널 태그 문구(2026-12-25 C3V — '뉴스' 제거·벡터 영문)", PC.NEWS_CARD_THEMES["lighthouse"]["tag"] == "등대지기"
      and PC.NEWS_CARD_THEMES["vector"]["tag"] == "Vector Rider Lab")

# 7) _ensure_news_scene_images — card_only 면 4장면(등대)·3장면(벡터) 전부 뉴스 카드
os.environ.pop("NEWS_VISUAL_MODE", None)
p_lh = json.loads(T._NEWS_EXAMPLE_LIGHTHOUSE_CARD)
script_lh = {"title": p_lh["title"],
             "scenes": [{"text": s["text"], "tts": s["tts"], "image_query": s.get("must_show"), "image_prompt": ""} for s in p_lh["scenes"]],
             "scene_shots": [{"shot": "card", "reuse_of": 0, "pool_tag": ""} for _ in p_lh["scenes"]],
             "news_source": {"name": p_lh["source"]["name"], "date": p_lh["source"]["date"]}, "card_facts": p_lh["card_facts"]}
od1 = TMP / "vid1"
res = I._ensure_news_scene_images(script_lh, C.get_channel("lighthouse"), "cardonly1234", p_lh["topic"], od1, od1 / "images.json", log_fn=None)
check("7 card_only 등대 4장면 → 카드 4장 verified", len(res) == 4 and all(
    r.get("source") == "chart" and r.get("match") == "verified" and r.get("path") for r in res),
    str([(r.get("source"), r.get("match")) for r in res]))
check("7 카드 index/total = 장면번호/전체 장면 수",
      [r["chart"]["parameters"]["index"] for r in res] == [1, 2, 3, 4]
      and all(r["chart"]["parameters"]["total"] == 4 for r in res))
check("7 장면별 card_facts 기록", res[0].get("card_facts") == ["내가 65세라면", "받을 돈이 있어요", "만 65세 이상이면 대상"]
      and res[1].get("card_facts")[:2] == ["내 기초연금", "월 최대 34만 원"])
check("7 카드 4장 불릿 교차 중복 0", len({b for r in res for b in (r.get("card_facts") or [])}) == 12, str([r.get("card_facts") for r in res]))
check("7 카드 4장 서로 다른 파일", len({Path(r["path"]).read_bytes() for r in res}) == 4)
p_vt = json.loads(T._NEWS_EXAMPLE_VECTOR_CARD)
script_vt = {"title": p_vt["title"],
             "scenes": [{"text": s["text"], "tts": s["tts"], "image_query": s.get("must_show"), "image_prompt": ""} for s in p_vt["scenes"]],
             "scene_shots": [{"shot": "card", "reuse_of": 0, "pool_tag": ""} for _ in p_vt["scenes"]],
             "news_source": {"name": p_vt["source"]["name"], "date": p_vt["source"]["date"]}, "card_facts": p_vt["card_facts"]}
od2 = TMP / "vid2"
res_v = I._ensure_news_scene_images(script_vt, C.get_channel("vector"), "cardonlyvt12", p_vt["topic"], od2, od2 / "images.json", log_fn=None)
check("7 card_only 벡터 3장면 → 카드 3장(channel vector)", len(res_v) == 3 and all(
    r.get("source") == "chart" and r["chart"]["parameters"].get("channel") == "vector" for r in res_v),
    str([(r.get("source"), r.get("match")) for r in res_v]))

# 8) card_only 에서는 인물 사진 풀을 쓰지 않는다
check("8 card_only: _pool_apply 즉시 None", I._pool_apply("lighthouse", "", TMP / "x.jpg", set()) is None)

# 9) check_visual_assets — card_only 통과(등대·벡터), shop23 제외, photo_mixed 는 기존 유지
conf_l = C.get_channel("lighthouse")
va_l = M.check_visual_assets({"channel": "lighthouse", "news_issue": True, "topic": "기초연금 인상",
                              "news_source_name": "보건복지부", "news_source_date": "2026-12-23",
                              "link": "https://www.mohw.go.kr/board/view.do?idx=1"}, conf_l)
check("9 card_only 등대: 뉴스 시각 게이트 통과 + card_only",
      va_l.get("pass") is True and va_l.get("card_only") is True and va_l.get("card_required") is True)
va_v = M.check_visual_assets({"channel": "vector", "news_issue": True, "topic": "수수료 인상"}, C.get_channel("vector"))
check("9 card_only 벡터: 뉴스 시각 게이트 통과 + card_only", va_v.get("pass") is True and va_v.get("card_only") is True)
va_shop = M.check_visual_assets({"channel": "lighthouse", "publish_track": "shop23", "topic": "상품"}, conf_l)
va_shop_v = M.check_visual_assets({"channel": "vector", "publish_track": "shop23", "topic": "상품"}, C.get_channel("vector"))
check("9 shop23 상품(실물 요건)은 card_only 제외", not va_shop.get("card_only") and va_shop.get("required_kind") == "product"
      and not va_shop_v.get("card_only") and va_shop_v.get("required_kind") == "product")
# shop23(또는 scene_shots·news_source 없는 일반 스크립트)는 card_only 여도 카드 분기로 안 간다(제네릭 경로 유지)
_orig_root = I.ASSET_ROOT
_orig_fn = (I._from_commons, I._from_pollinations, I._from_pool)
try:
    I.ASSET_ROOT = TMP / "assets"
    I._from_commons = lambda *a, **k: None
    I._from_pollinations = lambda *a, **k: False
    I._from_pool = lambda *a, **k: None
    generic = I.ensure_scene_images({"title": "상품", "scenes": [{"text": "상품 컷", "tts": "상품 컷"}]},
                                     conf_l, "shop23test001", "상품")
finally:
    I.ASSET_ROOT = _orig_root
    I._from_commons, I._from_pollinations, I._from_pool = _orig_fn
check("9 scene_shots 없는 일반(shop23 포함) 스크립트는 card_only 카드 분기로 안 감",
      len(generic) == 1 and all(r.get("source") != "chart" for r in generic), str(generic)[:120])
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"
va_lp = M.check_visual_assets({"channel": "lighthouse", "news_issue": True, "topic": "기초연금 인상",
                               "news_source_name": "보건복지부", "news_source_date": "2026-12-23",
                               "link": "https://www.mohw.go.kr/board/view.do?idx=1"}, conf_l)
check("9 photo_mixed: card_only 플래그 없음(기존 유지)", not va_lp.get("card_only") and va_lp.get("pass") is True)
os.environ.pop("NEWS_VISUAL_MODE", None)

# 10) script_from_muse(_news_muse_script) — card_only 페이로드 → scene_shots 전부 card·card_required True
try:
    import mw_a1_producer as P
    hh = {k: p_lh.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}
    vv, oo = H.validate_and_fix(json.loads(T._NEWS_EXAMPLE_LIGHTHOUSE_CARD), {"key": "lighthouse"}, None, hh)
    sc = P._news_muse_script({"news_source_name": p_lh["source"]["name"], "news_source_date": p_lh["source"]["date"],
                              "run_date": p_lh["run_date"], "article_url": ""}, oo) if vv == "ok" else {}
    check("10 _news_muse_script: scene_shots 전부 card·card_required True",
          vv == "ok" and [s["shot"] for s in sc.get("scene_shots", [])] == ["card"] * 4 and sc.get("card_required") is True,
          str(sc.get("scene_shots"))[:120])
except Exception as err:  # noqa: BLE001
    check("10 mw_a1_producer import/_news_muse_script", False, str(err)[:160])

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
