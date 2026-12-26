# -*- coding: utf-8 -*-
"""selfcheck_pinned_copy.py — 고정댓글 홍보팀 카피라이터(mw_sns Groq→Gemini)·템플릿 폴백 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_pinned_copy.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import inspect
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sns as S  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_youtube as Y  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


try:
    check("pinned_channel_kind", S.pinned_channel_kind("comma") == "shopping" and S.pinned_channel_kind("vector") == "info"
          and S.pinned_channel_kind("nyunkkambbak") == "english" and S.pinned_channel_kind("vector", True) == "shop23")
    prompt_en = S.build_pinned_prompt({"channel": "nyunkkambbak", "title": "T", "summary": "s"})
    check("prompt english", "English only" in prompt_en and "nyunkkambbak" in prompt_en)
    prompt_shop = S.build_pinned_prompt({"channel": "comma", "title": "T", "summary": "s"})
    check("prompt shopping", "대가성 고지" in prompt_shop)

    orig_gen = S._generate
    try:
        S._generate = lambda persona, prompt: ("📌 제목 한 줄\n· 핵심 요약입니다\n도움이 되셨다면 구독해 주세요.\n어떻게 생각하세요?", "groq:test")
        r1 = S.generate_pinned_comment({"channel": "comma", "title": "T", "link": "https://example.com/x"}, "TEMPLATE")
        check("info→shopping 대가성 누락 fallback", r1.get("ok") is False and r1.get("text") == "TEMPLATE" and r1.get("model") == "template", str(r1)[:160])
        r2 = S.generate_pinned_comment({"channel": "vector", "title": "T", "link": "https://example.com/x"}, "TEMPLATE")
        check("info ok", r2.get("ok") is True and r2.get("model") == "groq:test" and r2.get("text", "").endswith("https://example.com/x"), str(r2)[:200])

        S._generate = lambda persona, prompt: ("📌 제목\n· 요약입니다\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n궁금한 점 댓글로 남겨 주세요.", "groq:test")
        r3 = S.generate_pinned_comment({"channel": "comma", "title": "T", "link": ""}, "TEMPLATE")
        check("shopping with disclosure ok", r3.get("ok") is True and "쿠팡 파트너스" in r3.get("text", ""), str(r3)[:160])

        S._generate = lambda persona, prompt: ("Stare at it again — did your eyes fool you? Tell me in the comments.", "groq:test")
        r4 = S.generate_pinned_comment({"channel": "nyunkkambbak", "title": "T", "link": ""}, "TEMPLATE")
        check("english ok", r4.get("ok") is True and r4.get("text", "").startswith("Stare"), str(r4)[:160])

        S._generate = lambda persona, prompt: ("이 착시는 눈을 속입니다 — 어떻게 보였나요?", "groq:test")
        r5 = S.generate_pinned_comment({"channel": "nyunkkambbak", "title": "T", "link": ""}, "TEMPLATE")
        check("english hangul → fallback", r5.get("ok") is False and r5.get("text") == "TEMPLATE", str(r5)[:160])

        def _raise(persona, prompt):
            raise RuntimeError("no model")

        S._generate = _raise
        r6 = S.generate_pinned_comment({"channel": "vector", "title": "T"}, "TEMPLATE")
        check("generate 예외 → fallback", r6.get("ok") is False and r6.get("text") == "TEMPLATE" and r6.get("model") == "template", str(r6)[:160])
    finally:
        S._generate = orig_gen

    # build_pinned_for_upload — 카피 성공 / 예외 폴백
    row = {"id": "r1", "channel": "gakkeum", "title": "제목", "meta": {"memo": "요약 메모", "link": "https://l.example"}}
    orig_gpc = S.generate_pinned_comment
    try:
        S.generate_pinned_comment = lambda data, template: {"ok": True, "text": "📌 카피 문구입니다\n구독해 주세요.", "model": "groq:test", "fallback": False, "reason": ""}
        t1, m1 = U.build_pinned_for_upload(row)
        check("upload copy", t1.startswith("📌 카피") and m1 == "groq:test", f"{t1[:40]} / {m1}")
        S.generate_pinned_comment = lambda data, template: {"ok": False, "text": template, "model": "template", "fallback": True, "reason": "x"}
        t2, m2 = U.build_pinned_for_upload(row)
        check("upload fallback template", t2 == U.build_pinned_comment(row) and m2 == "template", f"{t2[:40]} / {m2}")

        def _boom(data, template):
            raise RuntimeError("copy down")

        S.generate_pinned_comment = _boom
        t3, m3 = U.build_pinned_for_upload(row)
        check("upload exception template", t3 == U.build_pinned_comment(row) and m3 == "template")
        t4, m4 = Y.draft_pinned_comment("nyunkkambbak", "T", "", summary="s")
        check("youtube exception template", t4 == Y.build_pinned_comment("nyunkkambbak", "T", "") and m4 == "template")
    finally:
        S.generate_pinned_comment = orig_gpc

    # ---- 예약 공개(publishAt) 영상 고정댓글: 공개 전 보류, 공개 시각(+60초) 이후 등록
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz

    class _FakeDB:
        def __init__(self, rows):
            self.rows = rows
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.rows}]
            return []

    future = (_dt.now(_tz.utc) + _td(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past = (_dt.now(_tz.utc) - _td(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    base_row = {"id": "r1", "channel": "gakkeum", "title": "t", "upload_video_id": "vid1",
                "meta": {"pinned_pending": True, "comment_id": "", "publish_at_utc": future}}
    past_row = dict(base_row, meta=dict(base_row["meta"], publish_at_utc=past))
    import mw_youtube_oauth as O
    ocalls = []
    _o = (O.account_for_channel, O.get_access_token, O.insert_comment)
    O.account_for_channel = lambda ch: "acc"
    O.get_access_token = lambda acc, channel="": "tok"
    O.insert_comment = lambda tok, vid, text: (ocalls.append((vid, text)) or "cmt-1")
    orig_gpc2 = S.generate_pinned_comment
    try:
        S.generate_pinned_comment = lambda data, template: {"ok": True, "text": "📌 예약 카피\n구독해 주세요.", "model": "groq:copy", "fallback": False, "reason": ""}
        n0 = U.post_due_pinned_comments(_FakeDB([base_row]))
        check("scheduled not yet due → 보류", n0 == 0 and ocalls == [], str(n0))
        S.generate_pinned_comment = lambda data, template: (_ for _ in ()).throw(AssertionError("공개 전에 카피를 쓰면 안 됨"))
        n0b = U.post_due_pinned_comments(_FakeDB([base_row]))
        check("공개 전에는 카피 작성 안 함", n0b == 0)
        S.generate_pinned_comment = lambda data, template: {"ok": True, "text": "📌 예약 카피\n구독해 주세요.", "model": "groq:copy", "fallback": False, "reason": ""}
        db2 = _FakeDB([past_row])
        n2 = U.post_due_pinned_comments(db2)
        check("due → 카피 작성·댓글 등록", n2 == 1 and ocalls and ocalls[0][0] == "vid1" and "예약 카피" in ocalls[0][1], str(ocalls))
        check("due → meta 갱신", any("update public.mp4_reviews" in s and "comment_id" in s and "pinned_status" in s for s in db2.sqls))
        check("due → sns_logs 기록", any("insert into public.sns_logs" in s and "pinned_comment" in s for s in db2.sqls))
        # 실패 → pinned_status failed + attempts
        O.insert_comment = lambda tok, vid, text: (_ for _ in ()).throw(RuntimeError("403 comments disabled"))
        db3 = _FakeDB([past_row])
        n3 = U.post_due_pinned_comments(db3)
        check("실패 → failed 마커", n3 == 0 and any("update public.mp4_reviews" in s and "pinned_status" in s and "pinned_error" in s for s in db3.sqls))
        O.insert_comment = lambda tok, vid, text: (ocalls.append((vid, text)) or "cmt-1")
        # 3회 초과 시도는 건너뛴다
        g_row = dict(past_row, meta=dict(past_row["meta"], pinned_attempts=3))
        n4 = U.post_due_pinned_comments(_FakeDB([g_row]))
        check("3회 초과 중단", n4 == 0)
    finally:
        O.account_for_channel, O.get_access_token, O.insert_comment = _o
        S.generate_pinned_comment = orig_gpc2
    srcu = inspect.getsource(U.upload_review)
    check("upload_review +1분 예약", "comment_pending = True" in srcu and "pinned_due_at" in srcu and "pinned_pending" in srcu)
    import mw_a1_followup as F
    check("tick_followup 예약 댓글 호출", "post_due_pinned_comments" in inspect.getsource(F.tick_followup))
    src = inspect.getsource(U.promo_followup)
    check("promo_followup 예약 대기 표기", "pinned_pending" in src and "pinned_due_at" in src and "참고 템플릿" in src)
    check("post_due sns_logs pinned_comment", "sns_logs" in inspect.getsource(U.post_due_pinned_comments) and "pinned_comment" in inspect.getsource(U.post_due_pinned_comments))
    src_pd = inspect.getsource(U.post_due_pinned_comments)
    check("post_due uses copy", "build_pinned_for_upload" in src_pd and "pinned_model" in src_pd)
    # 템플릿 함수 불변(골든 selfcheck 가 계속 검사)
    check("template fn intact", U.build_pinned_comment(row) == "📌 제목\n출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요.\nhttps://l.example")

    # ---- 2026-12-26 TY: 대가성 고지 정확 일치 가드 (2026-12-25 UGREEN v2 '알리익스프레이스' 오타 재발 방지)
    import mw_channel_config as C
    orig_gen3 = S._generate
    try:
        typo = ("📌 UGREEN 카드리더기 보관 케이스\n블루투스 5.4 듀얼 연결을 지원합니다.\n"
                "※ 알리익스프레이스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.")
        S._generate = lambda persona, prompt: (typo, "groq:test")
        r_typo = S.generate_pinned_comment({"channel": "commafinds", "title": "UGREEN 카드리더기",
                                            "link": "https://s.click.aliexpress.com/e/_c37zEXPc"}, "TEMPLATE")
        S._generate = lambda persona, prompt: ("📌 제목\n요약입니다.\n※ 쿠팡파트너스 활동에 따라 수수료를 받습니다.", "groq:test")
        r_cp_typo = S.generate_pinned_comment({"channel": "comma", "title": "T",
                                                "link": "https://link.coupang.com/a/jtY3vsKlFY"}, "TEMPLATE")
        S._generate = lambda persona, prompt: ("📌 제목\n요약입니다.\n※ 이 영상에는 제휴 링크가 포함되어 있으며, 구매 시 일정액의 수수료를 받습니다.", "groq:test")
        r_other_ok = S.generate_pinned_comment({"channel": "comma", "title": "T", "link": "https://www.naver.com/x"}, "TEMPLATE")
        S._generate = lambda persona, prompt: ("📌 제목\n원산지: 중국 ※ 알리익스프레이스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.", "groq:test")
        r_inline = S.generate_pinned_comment({"channel": "commafinds", "title": "T", "origin": "중국",
                                              "link": "https://s.click.aliexpress.com/e/_c37zEXPc"}, "TEMPLATE")
        both = ("📌 제목\n요약입니다.\n" + C.KO_COMMENT["disclosure_aliexpress"]
                + "\n※ 알리익스프레이스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.")
        S._generate = lambda persona, prompt: (both, "groq:test")
        r_both = S.generate_pinned_comment({"channel": "commafinds", "title": "T",
                                            "link": "https://s.click.aliexpress.com/e/_c37zEXPc"}, "TEMPLATE")
        shop_prompt = S.build_pinned_prompt({"channel": "vector", "title": "T", "shop23": True})
        S._generate = lambda persona, prompt: ("📌 제목\n요약입니다.\n※ 쿠팡 파트너스·알리익스프레이스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다.", "groq:test")
        r_shop23 = S.generate_pinned_comment({"channel": "vector", "title": "T", "shop23": True,
                                              "link": "https://www.coupang.com/vp/products/1"}, "TEMPLATE")
    finally:
        S._generate = orig_gen3
    check("TY 고정댓글: '알리익스프레이스' 오타 → 정확한 고지 원문으로 교체(재발 방지)",
          r_typo.get("ok") is True and C.KO_COMMENT["disclosure_aliexpress"] in (r_typo.get("text") or "")
          and "알리익스프레이스" not in (r_typo.get("text") or "")
          and "블루투스 5.4 듀얼 연결" in (r_typo.get("text") or ""), str(r_typo)[:200])
    check("TY 고정댓글: 쿠팡 문구 바꿔쓰기도 정확한 원문으로 교체",
          r_cp_typo.get("ok") is True and C.KO_COMMENT["disclosure"] in (r_cp_typo.get("text") or ""), str(r_cp_typo)[:200])
    check("TY 고정댓글: 그 외 링크(플랫폼 불명)는 기존 느슨한 검사 유지",
          r_other_ok.get("ok") is True and C.AFFILIATE_DISCLOSURE["other"] in (r_other_ok.get("text") or ""), str(r_other_ok)[:160])
    check("TY 고정댓글: 한 줄 안에 다른 문장과 붙은 고지도 ※ 앞 문장은 보존하고 고지만 교체",
          r_inline.get("ok") is True and "원산지: 중국" in (r_inline.get("text") or "")
          and C.KO_COMMENT["disclosure_aliexpress"] in (r_inline.get("text") or "")
          and "알리익스프레이스" not in (r_inline.get("text") or ""), str(r_inline)[:200])
    check("TY 고정댓글: 정확한 원문 + 틀린 고지 줄 동시 존재 → 템플릿 폴백(뮤즈 TASK-272 필수 1)",
          r_both.get("ok") is False and r_both.get("text") == "TEMPLATE"
          and "대가성" in (r_both.get("reason") or ""), str(r_both)[:200])
    check("TY 고정댓글: shop23 — 상수 == 프롬프트 원문 · 오타 교체(뮤즈 TASK-272 필수 2)",
          S.SHOP23_PINNED_DISCLOSURE in shop_prompt
          and r_shop23.get("ok") is True and S.SHOP23_PINNED_DISCLOSURE in (r_shop23.get("text") or "")
          and "알리익스프레이스" not in (r_shop23.get("text") or ""), str(r_shop23)[:200])
    orig_gen4 = S._generate
    try:
        S._generate = lambda persona, prompt: ("📌 제목\n요약만 있습니다. 구독해 주세요.", "groq:test")
        r_no_disc = S.generate_pinned_comment({"channel": "commafinds", "title": "T",
                                               "link": "https://s.click.aliexpress.com/e/_c37zEXPc"}, "TEMPLATE")
    finally:
        S._generate = orig_gen4
    check("TY 고정댓글: 고지 줄 없음 → 템플릿 폴백(원문·링크 포함)",
          r_no_disc.get("ok") is False and r_no_disc.get("text") == "TEMPLATE"
          and "대가성" in (r_no_disc.get("reason") or ""), str(r_no_disc)[:160])
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
