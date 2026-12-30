# -*- coding: utf-8 -*-
"""selfcheck_comma_safezone.py — 쉼표 2채널 풀블리드·그리드 세이프존 + 첫 3초 훅 하드 규칙 자체점검 (2026-12-30 SZ·HK).

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. 그리드 세이프존 — YouTube Shorts 그리드(2:3 중앙 크롭 = 1080×1620 · 상·하 150px 잘림) · layout_check 수치
  B. 실제 렌더(정사각 단색 실사 사진) — ⑴ 배지 잘림 0(크롭선 150 아래) ⑵ 사진 풀블리드(좌우 0·1079 꽉 · 흰 카드 0)
     ⑶ 자막박스·앰버 테두리 제거(그라데이션 음영) ⑷ 자막 2줄(흰색→앰버)이 좌우 기준선 44~1036 안 ⑸ 푸터 1줄이 세이프존 1770 안
  C. 첫 3초 훅 하드 규칙 — 스펙 나열 금지 문구 · 뮤즈 캐비넷 수요 근거(소구 이유) 프롬프트 주입 · 제작회의 hook3s 하드 게이트
"""
import json
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]

import mw_a1_meeting as MT  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_gemini as GM  # noqa: E402
import comma_shorts_layout as L  # noqa: E402
import shorts_assembler as A  # noqa: E402
from PIL import Image  # noqa: E402

fails, checked = [], []


def check(name, ok, detail=""):
    checked.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


try:
    FONT = A.pick_font(None)
except SystemExit:
    FONT = ""

# ====================================================================== A. 그리드 세이프존
check("⓪ 한글 폰트 확인", bool(FONT), "pick_font 실패")
_lc = L.layout_check()
check("A1 Shorts 그리드 2:3 중앙 크롭 = 1080×1620 · 상·하 150px 잘림",
      (L.H - L.W * 3 // 2) // 2 == L.GRID_SAFE_TOP == 150 and L.GRID_SAFE_BOTTOM == 1770 == L.H - 150
      and L.GRID_SAFE_BOTTOM - L.GRID_SAFE_TOP == 1620)
check("A2 layout_check — 배지·자막·푸터 모두 세이프존(150~1770) 안",
      _lc.get("badge_y") == 170 and _lc.get("badge_y") >= _lc.get("grid_safe_top")
      and _lc.get("cap_bottom") == 1700 and _lc.get("cap_bottom") < _lc.get("footer") == 1716
      and _lc.get("footer_bottom") == 1744 <= _lc.get("grid_safe_bottom"), str(_lc))
check("A3 layout_check — 흰 카드·액자 상수 제거(풀블리드)",
      not hasattr(L, "CARD") and not hasattr(L, "CARD_X") and not hasattr(L, "PHOTO_PAD")
      and _lc.get("photo_w") == 1080 and _lc.get("photo_h") == 1620)

# ====================================================================== B. 실제 렌더 픽셀 검증
PHOTO = (60, 120, 180)
if FONT:
    import tempfile
    with tempfile.TemporaryDirectory() as _td:
        _p = Path(_td) / "square600.jpg"
        Image.new("RGB", (600, 600), PHOTO).save(str(_p), "JPEG", quality=98)
        _sc = {"text": "이불 더미 그대로인가요\n접어 넣으면 끝", "badge": "옷장 정리", "sub": "이불·니트 4단",
               "head": "이불 더미 끝", "deal": "접어 넣으면 끝"}
        _ft = {"source": "정보: 쿠팡 상품 페이지 [2026.12.30 확인]", "channel": "쉼표의자리 · 원룸 살림꿀템"}
        _ct = {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"}
        _fr = L.comma_frame(str(_p), 0, _sc, _ft, _ct, FONT)
        _px = _fr.load()
        # ⑴ 배지 잘림 0 — 앰버 테두리(#FFCE3C 계열)의 가장 위 픽셀이 크롭선 150 아래(배지 y=170)
        _amber_y = [y for y in range(0, 320) for x in range(0, 1080, 2)
                    if _px[x, y][0] > 200 and _px[x, y][1] > 150 and _px[x, y][2] < 120]
        check("B1 배지 잘림 0 — 앰버 배지 테두리 최상단 y 가 세이프존(150) 안",
              bool(_amber_y) and min(_amber_y) >= L.GRID_SAFE_TOP and min(_amber_y) <= 200,
              f"min_y={min(_amber_y) if _amber_y else None}")
        check("B2 상단 잘림선(0~149)에 배지·글자 없음 — 잘린 픽셀 0",
              not [y for y in range(0, L.GRID_SAFE_TOP) for x in range(0, 1080, 4)
                   if _px[x, y][0] > 120 and _px[x, y][1] > 90 and _px[x, y][2] < 120])
        # ⑵ 사진 풀블리드 — 정사각 600×600 → 1080×1080(y 420~1500) · 좌우 0·1079 꽉(흰 카드·70px 여백 0)
        check("B3 사진 풀블리드 — 좌우 끝(0·1079)까지 사진이 꽉 찬다(측면 여백·흰 카드 0)",
              _px[0, 960] == PHOTO and _px[1079, 960] == PHOTO and _px[70, 600] == PHOTO and _px[1010, 600] == PHOTO,
              f"{_px[0, 960]} {_px[1079, 960]} {_px[70, 600]} {_px[1010, 600]}")
        check("B4 사진이 세이프존 안 contain 최대(확대 크롭 0) — 정사각 600 → y 420~1500",
              _px[100, 500] == PHOTO and _px[100, 900] == PHOTO
              and _px[100, 1410] == (35, 69, 104)       # 사진이 1500 까지 이어지고 하단 그라데이션(α108)만 덮음
              and _px[100, 300] != PHOTO,                # 사진 위(300)는 블러 배경
              f"{_px[100, 500]} {_px[100, 1410]} {_px[100, 300]}")
        # ⑶ 자막박스 제거 — 옛 자막박스 자리(70·1010, y1500)가 어둡고 크림색(253,252,248) 픽셀 0
        _cream = sum(1 for y in range(0, 1920, 3) for x in range(0, 1080, 3) if _px[x, y] == (253, 252, 248))
        check("B5 흰/크림 자막박스·앰버 테두리 제거 — 옛 박스 자리가 어둡다(그라데이션 음영)",
              sum(_px[70, 1500]) < 300 and sum(_px[1010, 1500]) < 300 and _cream == 0,
              f"{sum(_px[70, 1500])} {sum(_px[1010, 1500])} cream={_cream}")
        # ⑷ 자막 2줄 — 1줄 흰색 · 2줄 앰버(#FFDB3E 계열) · 좌우 기준선 44~1036 안
        _w_x = [x for y in range(1490, 1590) for x in range(1080) if _px[x, y] == (255, 255, 255)]
        _y_x = [x for y in range(1590, 1700) for x in range(1080)
                if _px[x, y][0] > 240 and 190 < _px[x, y][1] < 240 and _px[x, y][2] < 110]
        check("B6 자막 1줄 흰색·2줄 앰버가 좌우 기준선(44~1036) 안에 또렷하게 있다",
              len(_w_x) > 500 and len(_y_x) > 500 and min(_w_x) >= L.CAP_L and max(_w_x) <= L.CAP_R
              and min(_y_x) >= L.CAP_L and max(_y_x) <= L.CAP_R,
              f"w={len(_w_x)} y={len(_y_x)}")
        # ⑸ 푸터 1줄 — y 1716~1744 · 세이프존 1770 안 · 그 아래(1771~1920) 글자 0
        _ft_y = [y for y in range(1700, 1920) for x in range(1080) if _px[x, y] == (236, 240, 248)]
        check("B7 고정 푸터 1줄이 세이프존(1770) 안에 있다",
              len(_ft_y) > 100 and max(_ft_y) <= L.GRID_SAFE_BOTTOM and min(_ft_y) >= L.CAP_BOTTOM,
              f"{min(_ft_y) if _ft_y else None}~{max(_ft_y) if _ft_y else None}")
        check("B8 잘림선 아래(1771~1919)에 글자·그림 없음(세이프존 밖 빈 배경)",
              max(sum(_px[x, y]) for y in range(1771, 1920, 4) for x in range(0, 1080, 8)) < 150)

# ====================================================================== C. 첫 3초 훅 하드 규칙
_conf = P._channel("comma")
_rules = P.comma_script_rules_text({"topic": "무선 청소기", "price": 19900}, _conf)
check("C1 대본 규칙 — 첫 3초 스펙 나열 금지 · 계절/생활 불편 + 왜 필요한지 공감 1문장",
      "스펙 나열 금지(하드 규칙)" in _rules and "이게 왜 필요한지" in _rules
      and "계절" in _rules and "결과물 선공개" in _rules)
_appeal = P._comma_appeal_line({"sourcing_evidence": "겨울 현관 미끄럼 방지 수요", "hook": "현관 미끄럼 끝"})
check("C2 소구 이유 1줄 — 수요 근거·영상 훅을 그대로 주입 · 내부 수치 인용 금지",
      "수요 근거: 겨울 현관 미끄럼 방지 수요" in _appeal and "영상 훅: 현관 미끄럼 끝" in _appeal
      and "스펙" in _appeal and "내부 수치" in _appeal and "인용하지 말고" in _appeal, _appeal[:120])
_job = {"topic": "무선 청소기", "price": 19900, "hook": "현관 미끄럼 끝", "sourcing_evidence": "겨울 현관 미끄럼 방지 수요",
        "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"]}, "pre_images": ["/tmp/a.jpg"]}
_vp = P._comma_vprompt(_job, _conf, 18, "현관 미끄럼 끝", ["/tmp/a.jpg"], "공통\n")
check("C3 _comma_vprompt 에 소구 이유(수요 근거·영상 훅) 주입",
      "수요 근거: 겨울 현관 미끄럼 방지 수요" in _vp and "스펙" in _vp)
import inspect
_cs = inspect.getsource(P.compose_script)
check("C4 compose_script — 수요 근거(sourcing_evidence)를 extra_hint 로 주입 + 텍스트 경로에도 내부 수치 인용 금지",
      'job.get("sourcing_evidence")' in _cs and "소구 이유(뮤즈 캐비넷 수요 근거" in _cs
      and "내부 수치(검색량·경쟁강도·판매량·원가·마진)는 화면·음성에 인용하지 말고" in _cs)
_smp = MT.SHOP_MEETING_PROMPT
check("C5 제작회의 프롬프트 — [수요 근거(소구 이유)] {demand} + 첫 3초 스펙 나열 금지·소구 이유 반영",
      "[수요 근거(소구 이유)] {demand}" in _smp and "스펙 나열" in _smp and "이게 왜 필요한지" in _smp
      and "반영됐는가" in _smp)
check("C5-b 제작회의 hook3s — 수요 근거 내부 수치 인용은 fail · (없음) 항목 제외·둘 다 없으면 공감 훅/스펙 금지로만 판정",
      "수요 근거의 내부 수치(검색량·경쟁강도·판매량·원가·마진)를 대본·자막에 인용하면 fail" in _smp
      and "(없음)인 항목은 반영 요구에서 제외하고 있는 항목만 반영 여부를 보며, 둘 다 없으면 계절·생활 불편 공감 1문장과 스펙 나열 금지로만 판정한다" in _smp)
_vp2 = P._comma_vprompt({"topic": "무선 청소기", "price": 19900, "hook": "현관 미끄럼 끝",
                         "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"]},
                         "pre_images": ["/tmp/a.jpg"]}, _conf, 18, "현관 미끄럼 끝", ["/tmp/a.jpg"], "공통\n")
check("C5-c _comma_vprompt 첫 장면 표기 '첫 3초' 통일 · 수요 근거 없으면 수요 근거 줄은 생략(예외 0)",
      "첫 장면(첫 3초)은 다음 생활 고충 훅으로 시작하라" in _vp2 and "수요 근거:" not in _vp2
      and "영상 훅: 현관 미끄럼 끝" in _vp2)


def _v(hook, sf=True, extra=None):
    checks = {"script_flow": {"pass": True, "reason": "ok"}, "photo_layout": {"pass": True, "reason": "ok"},
              "season_fit": {"pass": sf, "reason": "겨울 방한 적합"}}
    if hook is not None:
        checks["hook3s"] = hook
    if extra:
        checks.update(extra)
    return MT._parse_shop_verdict(json.dumps({"result": "pass", "checks": checks, "reasons": []}, ensure_ascii=False))


_okv = _v({"pass": True, "reason": "공감 훅"})
check("C6 hook3s 모두 통과 → pass · checks 4키",
      _okv is not None and _okv["result"] == "pass" and set(_okv["checks"]) == {"script_flow", "hook3s", "photo_layout", "season_fit"})
_miss = _v(None)
check("C7 hook3s 키 누락 → 무조건 blocked + hook3s 사유",
      _miss is not None and _miss["result"] == "blocked" and _miss["checks"]["hook3s"]["pass"] is False
      and any(r.startswith("hook3s:") for r in _miss["reasons"]), str(_miss)[:200])
_false = _v({"pass": False, "reason": "첫 3초 스펙 나열"})
check("C8 hook3s false → blocked + 사유",
      _false is not None and _false["result"] == "blocked" and _false["checks"]["hook3s"]["pass"] is False
      and any("스펙 나열" in r for r in _false["reasons"]), str(_false)[:200])
_strv = _v({"pass": "true"})
check("C9 hook3s pass 문자열 'true' → true 만 인정 · blocked",
      _strv is not None and _strv["result"] == "blocked" and _strv["checks"]["hook3s"]["pass"] is False)

_CAP = []


def _fake_gemini(model, persona, prompt):
    _CAP.append(prompt)
    return json.dumps({"result": "pass", "reasons": [], "checks": {
        "script_flow": {"pass": True, "reason": "ok"}, "hook3s": {"pass": True, "reason": "ok"},
        "photo_layout": {"pass": True, "reason": "ok"}, "season_fit": {"pass": True, "reason": "ok"}}}, ensure_ascii=False)


_J2 = {"channel": "comma", "topic": "무선 청소기", "slot_key": "shopq-20261230-01",
       "sourcing_evidence": "겨울 현관 미끄럼 방지 수요"}
with patch.object(GM, "call_gemini", side_effect=_fake_gemini), patch.object(GM, "call_groq", side_effect=_fake_gemini):
    _fit = MT.shop_script_fit_check(_J2, {"key": "comma", "name": "쉼표의자리", "target": "20~30대"},
                                    {"scenes": [{"text": "현관 미끄럼", "tts": "현관 미끄럼"}]}, ["/tmp/a.jpg"], "현관 미끄럼 끝")
check("C10 shop_script_fit_check — 수요 근거를 제작회의 프롬프트 [수요 근거] 줄에 넘긴다",
      _fit.get("result") == "pass" and bool(_CAP) and "[수요 근거(소구 이유)] 겨울 현관 미끄럼 방지 수요" in _CAP[0],
      _CAP[0][:200] if _CAP else "no call")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(checked)}/{len(checked)}")

