# -*- coding: utf-8 -*-
"""selfcheck_sns_post.py — mw_sns_post.py 자체 검증 (브라우저·네트워크 없이)."""
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sns_post as S  # noqa: E402
import mw_settings as MS  # noqa: E402 · 2026-12-26 CS 게시 스위치 캐시 비우기용

# 2026-12-25 MA — 자체점검은 항상 browser 경로로 고정(서버 .env 에 SNS_PUBLISH_MODE=api 가 있어도 실제 API 를 부르지 않는다)
os.environ.pop("SNS_PUBLISH_MODE", None)
S._meta_tick = lambda db, now: None

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, rows=None, candidate=None, approved=None, settings=None):
        self.rows = rows or []
        self.candidate = candidate
        self.approved = approved
        self.settings = settings
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            return [{"rows": self.settings or []}]
        if "max((evidence->'post'->>'at')" in sql:
            return [{"last_at": None}]
        if "from public.sns_logs" in sql and "topic =" in sql:
            return [{"rows": self.rows}]
        if "from public.sns_logs" in sql and "status='draft'" in sql:
            return [self.candidate] if self.candidate else []
        if "from public.sns_logs" in sql and "status='approved'" in sql:
            return [self.approved] if self.approved else []
        return []


DAILY_BODY = "좋은 내용입니다. 오늘은 원룸 창문 결로에 대해 이야기해볼까요? 겨울철 창문 관리는 어떻게 하시나요?"


def draft_row(**kw):
    row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "slot_key": "", "channel": "comma", "platform": "threads", "kind": "daily",
        "topic": "창문 결로", "body": DAILY_BODY, "link_url": "", "source": "routine",
        "evidence": {"run_date": "2026-12-20", "post_tries": 0},
    }
    row.update(kw)
    return row


def review_ok():
    return {
        "at": "2026-12-20T09:00:00+09:00", "model": S.AI_REVIEW_MODEL,
        "by": "마크·모아 (Gemini flash-lite)", "pass": True,
        "summary": "통과", "issues": [],
    }


try:
    # classify_page 테스트
    check("classify_page login",
          S.classify_page("https://threads.com/login", "로그인 하세요") == "needs_login")
    check("classify_page captcha",
          S.classify_page("https://threads.com/challenge", "보안 확인") == "captcha")
    check("classify_page ok",
          S.classify_page("https://threads.com/post", "게시할 내용") == "ok")

    # validate_draft 테스트
    daily_row = {"kind": "daily", "body": DAILY_BODY, "link_url": ""}
    check("validate_draft daily ok", S.validate_draft(daily_row) == (True, ""))

    daily_row["body"] = "오늘은 창문 결로에 대해 이야기해볼게요. 제가 이 제품 써봤는데 정말 좋았어요. 여러분도 한번 써보시겠어요?"
    check("validate_draft daily 1st person",
          S.validate_draft(daily_row) == (False, "first_person"))

    ad_row = {"kind": "ad", "body": "상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. ※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다. 링크: https://example.com", "link_url": "https://example.com"}
    check("validate_draft ad ok", S.validate_draft(ad_row) == (True, ""))

    ad_row["body"] = "상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. 자세한 내용은 아래 링크에서 확인하세요."
    check("validate_draft ad no disclosure",
          S.validate_draft(ad_row) == (False, "no_disclosure"))

    # 2026-12-25 SHP — ad 해시태그는 3개까지(4개 이상이면 'hashtags') · daily(2개 이하) 규칙과 분리
    ad_hash3 = {"kind": "ad", "body": "상품 소개입니다. 겨울철 창문 결로 방지에 도움을 줍니다. ※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다. https://example.com #무선마우스 #직구템 #UGREEN",
                "link_url": "https://example.com"}
    ad_hash4 = dict(ad_hash3, body=ad_hash3["body"] + " #마우스")
    check("validate_draft ad: 해시태그 3개 ok · 4개는 hashtags 반려",
          S.validate_draft(ad_hash3) == (True, "") and S.validate_draft(ad_hash4) == (False, "hashtags"),
          f"{S.validate_draft(ad_hash3)} / {S.validate_draft(ad_hash4)}")

    # candidate_sql / approved_sql 테스트
    sql = S.candidate_sql("2026-12-20")
    check("candidate_sql run_date", "run_date" in sql and "2026-12-20" in sql)
    check("candidate_sql post_tries", "post_tries" in sql and "< 3" in sql)
    check("candidate_sql status", "status='draft'" in sql)

    asql = S.approved_sql("2026-12-20")
    check("approved_sql status/approved", "status='approved'" in asql)
    check("approved_sql filters", "platform='threads'" in asql and "kind in ('daily','ad')" in asql and "run_date" in asql)
    check("approved_sql order", "order by created_at asc limit 1" in asql)

    # is_duplicate_topic 테스트
    db = FakeDB([{"rows": [1]}])
    check("is_duplicate_topic true", S.is_duplicate_topic(db, "중복", datetime.now()) is True)

    db = FakeDB()
    check("is_duplicate_topic false", S.is_duplicate_topic(db, "중복", datetime.now()) is False)

    # 2026-12-25 AZ — 계정 단위 14일 중복: channel 을 주면 같은 Meta 계정 채널 묶음만 본다
    db = FakeDB([{"rows": [1]}])
    S.is_duplicate_topic(db, "중복", datetime.now(), "commafinds")
    check("is_duplicate_topic commafinds 계정 범위",
          len(db.sqls) == 1 and "channel in ('commafinds')" in db.sqls[0] and "status = 'posted'" in db.sqls[0])
    db = FakeDB()
    S.is_duplicate_topic(db, "중복", datetime.now(), "comma")
    check("is_duplicate_topic comma 계정 범위(comma·gakkeum)",
          len(db.sqls) == 1 and "channel in ('comma', 'gakkeum')" in db.sqls[0])
    db = FakeDB()
    S.is_duplicate_topic(db, "중복", datetime.now())
    check("is_duplicate_topic 채널 없으면 기존 전체 범위", len(db.sqls) == 1 and "channel in" not in db.sqls[0])
    check("is_duplicate_topic platform='threads' 만 — Instagram 릴스 기록은 중복 검사에서 제외 (2026-12-26 IR)",
          len(db.sqls) == 1 and "platform = 'threads'" in db.sqls[0])
    check("post_pending_sns 중복 검사에 channel 전달",
          S.__dict__["is_duplicate_topic"].__code__.co_varnames[:4] == ("db", "topic", "now", "channel")
          and __import__("inspect").getsource(S.post_pending_sns).count(
              'is_duplicate_topic(db, row.get("topic"), now, row.get("channel"))') == 2)

    # 상수 검증
    check("threads_handle comma", S._threads_handle("comma") == "comma.seat")
    check("MIN_GAP_MIN", S.MIN_GAP_MIN == 5)
    check("MAX_TRIES", S.MAX_TRIES == 3)
    check("PROFILE_DIR", S.PROFILE_DIR == r"D:\LabStudio\chrome-sns-profile")

    src = inspect.getsource(S)
    check("approval gate env", "LAB_SNS_APPROVAL_GATE" in src and "APPROVAL_GATE" in src)
    check("gate sql strings", "status='pending'" in src and "status='approved'" in src)

    # video_has_audio — ffprobe 없음/오류 False
    orig_run = S.subprocess.run
    try:
        def _missing(*a, **k):
            raise FileNotFoundError("ffprobe")
        S.subprocess.run = _missing
        check("video_has_audio ffprobe unavailable", S.video_has_audio("x.mp4") is False)

        class _Out:
            returncode = 0
            stdout = "audio\n"
        S.subprocess.run = lambda *a, **k: _Out()
        check("video_has_audio stream", S.video_has_audio("x.mp4") is True)

        class _Err:
            returncode = 1
            stdout = ""
        S.subprocess.run = lambda *a, **k: _Err()
        check("video_has_audio probe error", S.video_has_audio("x.mp4") is False)
    finally:
        S.subprocess.run = orig_run

    # ai_review_draft — pass True / pass False(코드펜스) / 파싱 실패 None / 호출 오류 None
    orig_gemini = S.call_gemini
    try:
        S.call_gemini = lambda model, persona, user: json.dumps(
            {"pass": True, "summary": "게시 가능", "issues": []}, ensure_ascii=False)
        r = S.ai_review_draft(draft_row())
        check("ai_review_draft pass True",
              bool(r) and r.get("pass") is True and r.get("summary") == "게시 가능"
              and r.get("model") == S.AI_REVIEW_MODEL and "at" in r and "by" in r)

        # 2026-12-25 SHP — 실측 반려(UGREEN eaf791bd): ad 초안에 daily 해시태그 기준(≤2)이 오적용 · 알리 상품에 쿠팡 파트너스 문구
        texts = []
        S.call_gemini = lambda model, persona, user: (texts.append(user) or json.dumps(
            {"pass": True, "summary": "게시 가능", "issues": []}, ensure_ascii=False))
        S.ai_review_draft(draft_row(kind="ad", body="상품 소개입니다. ※ 알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다. https://example.com #UGREEN #무선마우스 #직구템", link_url="https://example.com"))
        ask = texts[-1] if texts else ""
        check("ai_review_draft 프롬프트: 해시태그 기준을 kind 별로 나눔 — daily 2개 · ad 3개 상한 · 'daily 기준을 ad 에 적용하지 않는다' 명시",
              "(e) 해시태그 개수: 초안 kind 에 맞는 상한(daily 2개 · ad 3개)만 적용한다" in ask
              and "daily 기준을 ad 에 적용하지 않는다" in ask and "(e) 해시태그 daily ≤2" not in ask,
              ask[:200])
        check("ai_review_draft 프롬프트: ad 대가성 문구 판매처 일치 점검(알리=알리익스프레스 어필리에이트 · 쿠팡=쿠팡 파트너스)",
              "(g) ad 대가성 문구 판매처 일치:" in ask and "알리익스프레스 어필리에이트" in ask and "쿠팡 파트너스" in ask)

        S.call_gemini = lambda model, persona, user: (
            "```json\n{\"pass\": false, \"summary\": \"과장\", \"issues\": [\"과장\"]}\n```")
        r = S.ai_review_draft(draft_row())
        check("ai_review_draft pass False",
              bool(r) and r.get("pass") is False and r.get("issues") == ["과장"])

        S.call_gemini = lambda model, persona, user: "JSON 아님"
        check("ai_review_draft parse fail None", S.ai_review_draft(draft_row()) is None)

        def _boom(*a, **k):
            raise RuntimeError("gemini down")
        S.call_gemini = _boom
        check("ai_review_draft call error None", S.ai_review_draft(draft_row()) is None)
    finally:
        S.call_gemini = orig_gemini

    # APPROVAL_GATE True: draft → AI pass → status='pending' update
    orig_gate = S.APPROVAL_GATE
    orig_ai = S.ai_review_draft
    orig_reply = S.insert_reply
    orig_post = S.post_to_threads
    orig_audio = S.video_has_audio
    posted_calls = []
    replies = []
    try:
        S.APPROVAL_GATE = True
        S.ai_review_draft = lambda row: review_ok()
        S.insert_reply = lambda db, who, text, tid=None: replies.append(text)
        S.post_to_threads = lambda body, channel="comma": (posted_calls.append(body) or {"ok": True, "url": "https://threads.com/p/1"})

        db = FakeDB(candidate=draft_row())
        n = S.post_pending_sns(db, "2026-12-20", datetime.now())
        check("gate True pending return 1", n == 1)
        check("gate True pending update sql",
              any("status='pending'" in s and "pending_at" in s and "review" in s for s in db.sqls))
        check("gate True pending no direct post", len(posted_calls) == 0)

        # AI 반려 → skipped_ai_review + 메신저 알림
        S.ai_review_draft = lambda row: dict(review_ok(), **{"pass": False, "summary": "과장", "issues": ["과장"]})
        db_rej = FakeDB(candidate=draft_row())
        n = S.post_pending_sns(db_rej, "2026-12-20", datetime.now())
        check("gate True ai reject return 1", n == 1)
        check("gate True ai reject skipped sql",
              any("status='skipped'" in s and "skipped_ai_review" in s and "review" in s for s in db_rej.sqls))
        check("gate True ai reject notify", any("1차 검수 반려" in t for t in replies))

        # AI 파싱/호출 실패 → None → 상태 변경 없이 0, 3회째 review_error
        S.ai_review_draft = lambda row: None
        db_err = FakeDB(candidate=draft_row())
        n = S.post_pending_sns(db_err, "2026-12-20", datetime.now())
        check("gate True ai None return 0", n == 0)
        check("gate True ai None status unchanged",
              not any("status='skipped'" in s or "status='pending'" in s or "status='posted'" in s for s in db_err.sqls))
        check("gate True ai None review_error_tries",
              any("review_error_tries" in s for s in db_err.sqls))

        row3 = draft_row(evidence={"run_date": "2026-12-20", "post_tries": 0, "review_error_tries": 2})
        db_err3 = FakeDB(candidate=row3)
        n = S.post_pending_sns(db_err3, "2026-12-20", datetime.now())
        check("gate True ai 3rd failure review_error",
              n == 0 and any('"review_error":' in s for s in db_err3.sqls))

        # 영상 kind + 오디오 없음 → skipped_no_audio
        S.ai_review_draft = lambda row: review_ok()
        S.video_has_audio = lambda p: False
        vrow = draft_row(kind="video", video_path="D:/tmp/x.mp4", body=DAILY_BODY)
        db_aud = FakeDB(candidate=vrow)
        n = S.post_pending_sns(db_aud, "2026-12-20", datetime.now())
        check("gate True video no audio skipped",
              n == 1 and any("skipped_no_audio" in s for s in db_aud.sqls))

        # APPROVAL_GATE True: approved 후보 → 게시 → status='posted'
        S.ai_review_draft = lambda row: review_ok()
        posted_calls.clear()
        db_app = FakeDB(approved=draft_row(status="approved"))
        n = S.post_pending_sns(db_app, "2026-12-20", datetime.now())
        check("gate True approved posts", n == 1 and len(posted_calls) == 1)
        check("gate True approved posted sql",
              any("status='posted'" in s for s in db_app.sqls))

        # APPROVAL_GATE False: AI pass 후 즉시 post_to_threads
        S.APPROVAL_GATE = False
        posted_calls.clear()
        db_off = FakeDB(candidate=draft_row())
        n = S.post_pending_sns(db_off, "2026-12-20", datetime.now())
        check("gate False immediate post", n == 1 and len(posted_calls) == 1)
        check("gate False posted sql", any("status='posted'" in s for s in db_off.sqls))

        # 2026-12-25 MA — SNS_PUBLISH_MODE=api: 브라우저 대신 Meta 공식 API(Threads) 로 게시
        import mw_meta_api as MA
        orig_mode, orig_api = MA.publish_mode, MA.publish_threads_text
        api_calls = []
        try:
            S.APPROVAL_GATE = True
            MA.publish_mode = lambda: "api"
            MA.publish_threads_text = lambda channel, body: (api_calls.append((channel, body)) or {
                "ok": True, "url": "https://www.threads.com/@comma.seat/post/API1", "media_id": "m1",
                "container_id": "c1", "method": "meta_api", "verified": "media_id"})
            posted_calls.clear()
            db_api = FakeDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_api, "2026-12-20", datetime.now())
            check("api mode posts via Meta API", n == 1 and len(api_calls) == 1 and len(posted_calls) == 0)
            check("api mode evidence method", any("status='posted'" in s and "meta_api" in s and "m1" in s for s in db_api.sqls))

            MA.publish_threads_text = lambda channel, body: {
                "ok": False, "blocked": "missing_token", "error": "THREADS_TOKEN_COMMA_SEAT",
                "manual": ["집 서버 .env 에 THREADS_TOKEN_COMMA_SEAT 추가 필요"],
                "alert": "[홍보] SNS API 게시 막힘 — 토큰 없음(THREADS_TOKEN_COMMA_SEAT). 집 서버 .env 확인이 필요합니다."}
            replies.clear()
            db_blk = FakeDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_blk, "2026-12-20", datetime.now())
            check("api mode missing token blocked", n == 1 and any("토큰 없음" in t for t in replies)
                  and any("status='blocked'" in s and "missing_token" in s for s in db_blk.sqls))
        finally:
            MA.publish_mode, MA.publish_threads_text = orig_mode, orig_api

        # 2026-12-26 CS — SNS 게시 스위치(post.switches.sns): OFF 면 승인 글 게시 보류 · AI 검수는 계속 · 못 읽으면 막는 쪽
        S.APPROVAL_GATE = True
        S.ai_review_draft = lambda row: review_ok()
        posted_calls.clear()
        tick_calls = []
        orig_meta_tick = S._meta_tick
        S._meta_tick = lambda db_, now_: tick_calls.append(1)
        try:
            MS.clear_cache()
            db_sw_off = FakeDB(approved=draft_row(status="approved"),
                               settings=[{"key": "post.switches", "value": {"video": True, "sns": False}}])
            n = S.post_pending_sns(db_sw_off, "2026-12-20", datetime.now())
            check("cs switch off: approved post held (no post)", n == 0 and len(posted_calls) == 0,
                  f"n={n} calls={len(posted_calls)}")
            check("cs switch off: approved not posted (no status='posted' sql)",
                  not any("status='posted'" in s for s in db_sw_off.sqls))
            check("cs switch off: cardnews carousel tick skipped", len(tick_calls) == 0, str(len(tick_calls)))

            MS.clear_cache()
            tick_calls.clear()
            db_sw_off_ai = FakeDB(candidate=draft_row(),
                                  settings=[{"key": "post.switches", "value": {"sns": False}}])
            n = S.post_pending_sns(db_sw_off_ai, "2026-12-20", datetime.now())
            check("cs switch off: AI review still runs (pending)", n == 1
                  and any("status='pending'" in s for s in db_sw_off_ai.sqls) and len(posted_calls) == 0)
            check("cs switch off: AI review path also skips carousel tick", len(tick_calls) == 0)

            MS.clear_cache()
            class _BoomDB(FakeDB):
                def q(self, sql):
                    if "from public.lab_settings" in sql:
                        self.sqls.append(sql)
                        raise RuntimeError("lab_settings down")
                    return FakeDB.q(self, sql)
            db_sw_err = _BoomDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_sw_err, "2026-12-20", datetime.now())
            check("cs switch read error: fail-closed (no post)", n == 0 and len(posted_calls) == 0, f"n={n}")

            MS.clear_cache()
            S.APPROVAL_GATE = False
            db_sw_off0 = FakeDB(candidate=draft_row(),
                                settings=[{"key": "post.switches", "value": {"sns": False}}])
            n = S.post_pending_sns(db_sw_off0, "2026-12-20", datetime.now())
            check("cs switch off + gate False: no immediate post", n == 0 and len(posted_calls) == 0, f"n={n}")

            MS.clear_cache()
            tick_calls.clear()
            S.APPROVAL_GATE = True
            db_sw_on = FakeDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_sw_on, "2026-12-20", datetime.now())
            check("cs switch on(default): posts + carousel tick runs", n == 1 and len(posted_calls) == 1 and len(tick_calls) == 1,
                  f"n={n} posts={len(posted_calls)} tick={len(tick_calls)}")
        finally:
            MS.clear_cache()
            S._meta_tick = orig_meta_tick
            S.APPROVAL_GATE = True
    finally:
        S.APPROVAL_GATE = orig_gate
        S.ai_review_draft = orig_ai
        S.insert_reply = orig_reply
        S.post_to_threads = orig_post
        S.video_has_audio = orig_audio

except Exception as e:
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {total[0] - len(fails)}/{total[0]}")
sys.exit(0)
