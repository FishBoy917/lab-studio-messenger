# -*- coding: utf-8 -*-
"""selfcheck_option_consistency.py — 마크 QM ⑳ 옵션 혼입 강화 + 렌더 전 옵션 일관성 사전 검수 + 원산지(고시 정보) 체크 포인트 (2026-12-25 SHP).

실측 사고 2건(2026-12-24~25):
  ① SEAMETAL 72L (4785e9c2) — 장면 2 36L · 장면 4 110L 사진 혼입 → 마크 item20_option_match=pass
  ② 카본 플레이트 러닝화 (a38f8541) — 4컷 4색 혼입, item9b 에 '핑크 컬러'·'화이트/퍼플 컬러' 라고 스스로 적고도 pass

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_sns as S  # noqa: E402
import mw_upload as U  # noqa: E402

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 라이브 DB 의 mark_result (카본 플레이트 러닝화 a38f8541) · ⑱~⑳ 은 모두 pass 였다
KARBON = {"overall": "pass", "summary": "4컷 모두 러닝화 실사 컷", "fatal_defects": [],
          "items": {
              "item18_no_tofu": {"pass": True, "evidence": "깨진 글자 없음"},
              "item19_no_truncation": {"pass": True, "evidence": "잘림 없음"},
              "item20_option_match": {"pass": True, "evidence": "제목 및 대본의 상품명과 실제 장면 사진의 상품 및 색상이 일치합니다."},
              "item9b_scene_match": {"pass": True, "evidence": "각 장면의 대본 내용과 화면에 보이는 상품 실사 컷이 일치합니다.",
                                     "scenes": [{"scene": 1, "saw": "카본 플레이트 러닝화 상품 실사 컷"},
                                                {"scene": 2, "saw": "특징을 보여주는 카본 플레이트 러닝화 실사 컷"},
                                                {"scene": 3, "saw": "핑크 컬러의 카본 플레이트 러닝화 실사 컷"},
                                                {"scene": 4, "saw": "화이트/퍼플 컬러의 카본 플레이트 러닝화 실사 컷"}]},
          }}


def test_qm_prompt():
    q = P.QM_FRAME_BLOCK
    ok = all(x in q for x in ("72L", "36L", "110L", "5000mAh", "10000mAh", "핑크", "화이트/퍼플", "무조건 fail",
                              "원산지(고시 정보)", "별도 표기되지 않았습니다", "원산지 미표시"))
    check("QM_FRAME_BLOCK ⑳: 다른 용량·색상 사진 실례(36L·110L·5000mAh·핑크·화이트/퍼플) + '영상 전체에서 무조건 fail' + 원산지 지어내기 금지", ok)

    job = {"topic": "상품", "images_meta": [{"source": "product", "credit": "c", "prompt": "p"}], "cabinet_page_id": "pid-1"}
    script = {"title": "t", "scenes": [{"text": "a", "tts": "a", "image_prompt": "ip"}]}
    pr = P._audit_prompt(job, P._channel("comma"), script, job["images_meta"])
    check("_audit_prompt(쇼핑): 강화된 ⑳·원산지 규칙이 실제 마크 프롬프트에 들어간다",
          "영상 전체에서 **무조건 fail**" in pr and "원산지(고시 정보)" in pr)


def test_backstop():
    v = P._frame_verdict_backstop(json.loads(json.dumps(KARBON)), {"key": "commafinds"})
    check("backstop: 카본 플레이트 실측 판정(⑳ pass + ⑨-b '핑크 컬러'·'화이트/퍼플 컬러') → 쇼핑 2채널은 overall=fail 강제",
          v["overall"] == "fail" and "option_contradiction" in v["fatal_defects"]
          and "핑크" in str(v.get("option_contradiction")), f"{v['overall']}/{v.get('fatal_defects')}")

    v2 = P._frame_verdict_backstop(json.loads(json.dumps(KARBON)), {"key": "vector"})
    check("backstop: 비쇼핑 채널(vector)은 ⑨-b 색상 언급만으로 반려하지 않는다(오탐 방지)", v2["overall"] == "pass")

    cap = {"overall": "pass", "fatal_defects": [], "items": {
        "item18_no_tofu": {"pass": True}, "item19_no_truncation": {"pass": True}, "item20_option_match": {"pass": True},
        "item9b_scene_match": {"pass": True, "scenes": [{"scene": 1, "saw": "72L 대용량 정리함 실사 컷"},
                                                        {"scene": 2, "saw": "36L 보관함 실사 컷"}]}}}
    v3 = P._frame_verdict_backstop(cap, {"key": "commafinds"})
    check("backstop: ⑨-b 에 서로 다른 용량(72L·36L) → option_contradiction 자동 반려",
          v3["overall"] == "fail" and "option_contradiction" in v3["fatal_defects"])

    clean = {"overall": "pass", "fatal_defects": [], "items": {
        "item18_no_tofu": {"pass": True}, "item19_no_truncation": {"pass": True}, "item20_option_match": {"pass": True},
        "item9b_scene_match": {"pass": True, "scenes": [{"scene": 1, "saw": "검정색 스피커 실사 컷"},
                                                        {"scene": 2, "saw": "검정색 스피커 측면 실사 컷"}]}}}
    v4 = P._frame_verdict_backstop(clean, {"key": "comma"})
    v5 = P._frame_verdict_backstop(clean)
    check("backstop: 색상 하나만 나온 정상 판정은 통과 · conf 없이 호출해도 기존 동작 유지", v4["overall"] == "pass" and v5["overall"] == "pass")

    src = inspect.getsource(P.audit_video)
    check("audit_video: _frame_verdict_backstop(verdict, conf) 로 채널 정보 전달",
          "_frame_verdict_backstop(verdict, conf)" in src)

    # ---- v1.1(뮤즈 TASK-189 필수 보완 3): 장면 단위 비교 · 동의어 정규화 · 배경/합산 제외
    def _v(scenes):
        return {"overall": "pass", "fatal_defects": [], "items": {
            "item18_no_tofu": {"pass": True}, "item19_no_truncation": {"pass": True}, "item20_option_match": {"pass": True},
            "item9b_scene_match": {"pass": True, "scenes": [{"scene": i, "saw": s} for i, s in enumerate(scenes, 1)]}}}

    same_cw = P._frame_verdict_backstop(_v(["화이트/퍼플 컬러의 러닝화 실사 컷", "화이트/퍼플 컬러의 러닝화 측면 컷", "화이트/퍼플 컬러 실사 컷"]), {"key": "commafinds"})
    check("backstop v1.1: 전 장면 '화이트/퍼플 컬러' 동일(한 컬러웨이) → 통과(오탐 방지)",
          same_cw["overall"] == "pass", str(same_cw.get("option_contradiction"))[:80])

    kr_black = P._frame_verdict_backstop(_v(["검정 러닝화 실사 컷", "핑크 컬러의 러닝화 실사 컷"]), {"key": "commafinds"})
    check("backstop v1.1: 일상 표기 정규화 — '검정' vs '핑크 컬러' 장면 → option_contradiction 반려",
          kr_black["overall"] == "fail" and "option_contradiction" in kr_black["fatal_defects"]
          and "블랙" in str(kr_black.get("option_contradiction")) and "핑크" in str(kr_black.get("option_contradiction")),
          str(kr_black.get("option_contradiction"))[:100])

    bg = P._frame_verdict_backstop(_v(["검정 스피커 사진, 화이트 배경", "검정색 스피커 실사 컷"]), {"key": "comma"})
    bt = P._frame_verdict_backstop(_v(["블루투스 5.3 스피커 검정색 실사 컷", "검정색 스피커 측면 실사 컷"]), {"key": "comma"})
    check("backstop v1.1: '화이트 배경' 같은 배경색 · '블루투스' 는 색상 옵션이 아니다 → 통과",
          bg["overall"] == "pass" and bt["overall"] == "pass", f"{bg.get('option_contradiction')} / {bt.get('option_contradiction')}")

    calc = P._frame_verdict_backstop(_v(["5000mAh×2=10000mAh 대용량", "10000mAh 배터리 스펙 컷"]), {"key": "commafinds"})
    check("backstop v1.1: '5000mAh×2=10000mAh' 합산 표기는 용량 토큰으로 세지 않는다 → 통과",
          calc["overall"] == "pass", str(calc.get("option_contradiction"))[:80])

    # v1.2(뮤즈 TASK-190 필수 보완 1) — 쉼표 숫자 정규화 · '=' 만으로는 빼지 않는다
    comma_same = P._frame_verdict_backstop(_v(["10,000mAh 대용량 실사 컷", "10000mAh 배터리 스펙 컷"]), {"key": "commafinds"})
    eq_diff = P._frame_verdict_backstop(_v(["용량=10000mAh 대용량 실사 컷", "5000mAh 배터리 스펙 컷"]), {"key": "commafinds"})
    check("backstop v1.2: '10,000mAh'·'10000mAh' 같은 용량으로 정규화 → 통과 · '용량=10000mAh' vs '5000mAh' 는 다른 용량으로 반려('=' 만으로 빠지지 않음)",
          comma_same["overall"] == "pass" and eq_diff["overall"] == "fail" and "option_contradiction" in eq_diff["fatal_defects"],
          f"{comma_same.get('option_contradiction')} / {eq_diff.get('option_contradiction')}")

    # v1.3(뮤즈 TASK-191 필수 보완 1) — '+ 케이스'·'+ 22.5W' 는 구성·스펙 나열(용량으로 센다) · 용량끼리 연산만 합산 표기
    plus_diff = P._frame_verdict_backstop(_v(["10000mAh + 케이스 포함 실사 컷", "5000mAh 배터리 컷"]), {"key": "commafinds"})
    plus_same = P._frame_verdict_backstop(_v(["10000mAh + 22.5W 고속충전 실사 컷", "10000mAh 배터리 컷"]), {"key": "commafinds"})
    x2_cap = P._frame_verdict_backstop(_v(["5000mAh x2 = 10000mAh 대용량", "10000mAh 배터리 컷"]), {"key": "commafinds"})
    check("backstop v1.3: '10000mAh + 케이스' 장면 vs '5000mAh' → 반려 · '10000mAh + 22.5W' 동일 → 통과 · '5000mAh x2 = 10000mAh' 합산 표기 → 통과",
          plus_diff["overall"] == "fail" and "option_contradiction" in plus_diff["fatal_defects"]
          and plus_same["overall"] == "pass" and x2_cap["overall"] == "pass",
          f"{plus_diff.get('option_contradiction')} / {plus_same.get('option_contradiction')} / {x2_cap.get('option_contradiction')}")


def test_precheck():
    # 비쇼핑·사진 2장 미만 → 검수 안 함
    imgs2 = [{"scene": 1, "path": "/x/1.jpg", "custom": True}, {"scene": 2, "path": "/x/2.jpg", "custom": True}]
    r1 = I.check_option_consistency({"title": "t"}, imgs2, {"key": "vector"})
    r2 = I.check_option_consistency({"title": "t"}, imgs2[:1], {"key": "comma"})
    check("check_option_consistency: 비쇼핑 채널·상품 사진 1장 이하는 검수 생략(checked=False · ok=True)",
          r1 == {"checked": False, "ok": True} and r2 == {"checked": False, "ok": True})

    with tempfile.TemporaryDirectory() as td:
        ps = []
        for i in range(1, 5):
            f = Path(td) / f"cab-{i}.jpg"
            f.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 100)
            ps.append({"scene": i, "path": str(f), "custom": True, "source": "pool", "match": "custom_ok"})
        with patch.object(I, "_option_vision_check", return_value={"consistent": False, "reason": "3컷 핑크 · 4컷 화이트/퍼플", "model": "test"}), \
             patch.dict(os.environ, {"GEMINI_API_KEY_MARK": "k"}):
            r3 = I.check_option_consistency({"title": "카본 플레이트 러닝화"}, ps, {"key": "commafinds"})
        with patch.object(I, "_option_vision_check", return_value={"consistent": True, "reason": "", "model": "test"}), \
             patch.dict(os.environ, {"GEMINI_API_KEY_MARK": "k"}):
            r4 = I.check_option_consistency({"title": "로코렌 10000mAh"}, ps, {"key": "commafinds"})
        with patch.dict(os.environ, {"GEMINI_API_KEY_MARK": "", "GEMINI_API_KEY": ""}):
            r5 = I.check_option_consistency({"title": "로코렌"}, ps, {"key": "commafinds"})
    check("check_option_consistency: 비전 판정 불일치 → checked=True·ok=False(사유) · 일치 → ok=True · 키 없음 → 우회(fail-open)",
          r3.get("checked") is True and r3.get("ok") is False and "핑크" in r3.get("reason", "")
          and r4.get("checked") is True and r4.get("ok") is True and r5.get("checked") is False)

    src = inspect.getsource(P.produce_video)
    check("produce_video: render_video 전에 check_option_consistency 호출 · 불일치면 option_mix_images 로 렌더 차단",
          src.count("check_option_consistency(") == 1 and "option_mix_images" in src
          and src.find("check_option_consistency(") < src.find("mp4, draft_json, render_out, bgm_used, images = render_video(script, conf, video_id, conf.get(\"label\") or channel_name,\n                                                                  pre_images=custom_pre or None, job=job)")
          and "failure_class\": \"deterministic" in src)


def test_origin():
    # public_origin: 실제 원산지만 통과 · '상단 미'·'확인 필요' 등은 '' (대본 사실 근거에 쓰지 않는다)
    ok1 = (P.public_origin("중국") == "중국" and P.public_origin("China Mainland") == "China Mainland"
           and P.public_origin("국내산") == "국내산" and P.public_origin("상단 미") == ""
           and P.public_origin("확인 필요") == "" and P.public_origin("") == "" and P.public_origin(None) == ""
           and U.public_origin("상단 미") == "" and U.public_origin("중국") == "중국")
    job = {"price": 29800, "delivery_days": "2~3일", "origin": "상단 미", "product_info": {"origin": "상단 미", "specs": ["패들2"], "selling_points": [], "cautions": []}}
    job2 = dict(job, origin="중국", product_info=dict(job["product_info"], origin="중국"))
    job3 = dict(job, origin="상단 미", product_info=dict(job["product_info"], origin="중국"))   # v1.1 detail 미확인 → product_info 폴백
    f3 = P._cabinet_facts(job3)
    f1, f2 = P._cabinet_facts(job), P._cabinet_facts(job2)
    cf1 = P._comma_facts(job)
    cf2 = P._comma_facts(job2)
    check("public_origin·대본 사실 근거: '상단 미'·'확인 필요' 원산지는 사실 근거에서 빼고('원산지' 문구 없음), 실제 원산지(중국)는 그대로 · detail 미확인이면 product_info 폴백",
          ok1 and "원산지" not in f1 and "원산지 중국" in f2 and "원산지" not in cf1 and "원산지 중국" in cf2
          and "원산지 중국" in f3, f"{f1[:60]} | {cf1[:60]} | {f3[:60]}")

    row_org = {"channel": "comma", "title": "패들 세트", "meta": {"link": "https://link.coupang.com/a/x",
              "cabinet": {"page_id": "p1", "channel": "comma", "detail": {"commerce_mode": "affiliate", "origin": "중국",
                                                                          "product_info": {"origin": "중국"}}}}}
    row_no = {"channel": "comma", "title": "패들 세트", "meta": {"link": "https://link.coupang.com/a/x",
             "cabinet": {"page_id": "p1", "channel": "comma", "detail": {"commerce_mode": "affiliate", "origin": "상단 미",
                                                                         "product_info": {"origin": "상단 미"}}}}}
    with patch.dict(os.environ, {"COMMERCE_MODE": "affiliate"}):
        d_org = U.build_upload_payload(row_org)["snippet"]["description"]
        d_no = U.build_upload_payload(row_no)["snippet"]["description"]
        p_org = U.build_pinned_comment(row_org)
        p_no = U.build_pinned_comment(row_no)
        data = {"channel": "comma", "channel_name": "쉼표의자리", "title": "패들 세트", "shop23": False, "resale": False}
        pr_org = S.build_pinned_prompt(dict(data, origin="중국"))
        pr_no = S.build_pinned_prompt(dict(data, origin=""))
    check("설명란·고정댓글 템플릿: 원산지가 있으면 '원산지: 중국' 그대로 · 비어 있으면(상단 미) 원산지 문구 자체가 없다",
          "원산지: 중국" in d_org and "원산지" not in d_no and "원산지: 중국" in p_org and "원산지" not in p_no,
          f"desc_org={'원산지' in d_org} desc_no={'원산지' in d_no}")
    check("홍보팀 고정댓글 프롬프트: 원산지 있으면 '그 값만 쓰세요' · 없으면 '원산지 언급 금지(별도 표기 문구 금지)' + 페르소나 규칙 8",
          "원산지(고시 정보): 중국" in pr_org and "원산지 정보 없음" in pr_no and "별도 표기되지 않았" in pr_no
          and "8) 원산지는 지시에 준 값만" in S.PINNED_PERSONA and "ORIGIN_MISSING_PHRASES" in dir(S))

    # 생성문 차단: 원산지 없는 상품에 모델이 '원산지는 별도 표기되지 않았습니다' 를 쓰면 템플릿 폴백
    orig_gen = S._generate
    S._generate = lambda persona, prompt: ("📌 패들 세트\n원산지는 별도 표기되지 않았습니다. 좋은 패들입니다!\n※ 쿠팡 파트너스 활동으로 일정액의 수수료를 받습니다.", "test")
    try:
        res2 = S.generate_pinned_comment(dict(data, origin="", link=""), "TEMPLATE")
    finally:
        S._generate = orig_gen
    S._generate = lambda persona, prompt: ("📌 패들 세트\n원산지 중국에서 온 패들 세트입니다. ※ 쿠팡 파트너스 활동으로 일정액의 수수료를 받습니다.", "test")
    try:
        res3 = S.generate_pinned_comment(dict(data, origin="중국", link=""), "TEMPLATE")
    finally:
        S._generate = orig_gen
    check("generate_pinned_comment: 원산지 없는 상품에서 '별도 표기되지 않았' 문구가 나오면 템플릿 폴백(차단) · 원산지 있으면 통과",
          res2.get("ok") is False and res2.get("fallback") is True and "원산지" in res2.get("reason", "")
          and res3.get("ok") is True and res3.get("fallback") is False, f"{res2.get('reason')} / {res3.get('ok')}")


def test_vision_path_unpack():
    """2026-12-25 SHP — 실측 예외: check_option_consistency → _option_vision_check 에 경로 문자열 목록을 넘겨
    'too many values to unpack (expected 2)' 로 검사가 매번 건너뛰어졌다(7cf5992e UGREEN). 실제 함수 경로를 태운다."""
    with tempfile.TemporaryDirectory() as td:
        ps = []
        for i in range(1, 5):
            f = Path(td) / ("cab-%d.jpg" % i)
            f.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 100)
            ps.append({"scene": i, "path": str(f), "custom": True, "source": "pool", "match": "custom_ok"})

        class _Resp:
            def __init__(self, payload): self.payload = payload
            def read(self): return json.dumps(self.payload).encode("utf-8")
            def __enter__(self): return self
            def __exit__(self, *a): return False

        seen = {}

        def fake_urlopen(req, timeout=60):
            body = json.loads(req.data.decode("utf-8"))
            seen["parts"] = len(body["contents"][0]["parts"])
            seen["url"] = req.full_url
            return _Resp({"candidates": [{"content": {"parts": [
                {"text": '{"consistent": false, "reason": "3컷 핑크"}'}]}}]})

        with patch.object(I.urllib.request, "urlopen", fake_urlopen), patch.dict(os.environ, {"GEMINI_API_KEY_MARK": "k"}):
            r = I.check_option_consistency({"title": "카본 플레이트 러닝화"}, ps, {"key": "commafinds"})
    check("check_option_consistency 실경로: 사진 4장 → _option_vision_check 가 장면·경로 쌍으로 받아 Vision 호출 1회(too many values to unpack 예외 없음) · 불일치면 checked=True·ok=False",
          r.get("checked") is True and r.get("ok") is False and "핑크" in r.get("reason", "")
          and r.get("model") == "gemini-3.5-flash-lite" and seen.get("parts") == 9
          and "gemini-3.5-flash-lite" in seen.get("url", ""),
          f"{r} parts={seen.get('parts')}")


test_qm_prompt()
test_backstop()
test_precheck()
test_origin()
test_vision_path_unpack()

if fails:
    print("FAIL (%d건 / %d)" % (len(fails), total))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total}")
