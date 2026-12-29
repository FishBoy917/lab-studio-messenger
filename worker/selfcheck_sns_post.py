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
    def __init__(self, rows=None, candidate=None, approved=None, settings=None, pending=None,
                 lease_busy=False, lease_token="lease-tok-1"):
        self.rows = rows or []
        self.candidate = candidate
        self.approved = approved
        self.settings = settings
        self.pending = pending
        self.sqls = []
        self.lease_busy = lease_busy       # 2026-12-29 FP — 광고 7:3 lease(flyer_ad_slot) 사용 중 시험
        self.lease_token = lease_token

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            return [{"rows": self.settings or []}]
        if "public.flyer_ad_slot" in sql:
            if "insert into public.flyer_ad_slot" in sql:
                return [] if self.lease_busy else [{"token": self.lease_token}]
            if sql.startswith("delete from public.flyer_ad_slot"):
                return []
        if "max((evidence->'post'->>'at')" in sql:
            return [{"last_at": None}]
        if "from public.sns_logs" in sql and "topic =" in sql:
            return [{"rows": self.rows}]
        if "from public.sns_logs" in sql and "status='draft'" in sql:
            return [self.candidate] if self.candidate else []
        if "from public.sns_logs" in sql and "status='pending'" in sql:
            return [self.pending] if self.pending else []
        if "from public.sns_logs" in sql and "status='approved'" in sql:
            return [self.approved] if self.approved else []
        if sql.startswith("update public.sns_logs") and "set status='approved'" in sql and "auto_approved" in sql:
            rid = (self.pending or {}).get("id", "")
            m = re.search(r"where id='([^']+)'", sql)
            return [{"id": rid}] if rid and (not m or m.group(1) == rid) else []
        return []

DAILY_BODY = "좋은 내용입니다. 오늘은 원룸 창문 결로에 대해 이야기해볼까요? 겨울철 창문 관리는 어떻게 하시나요?"


def draft_row(**kw):
    row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "slot_key": "", "channel": "comma", "platform": "threads", "kind": "daily",
        "topic": "창문 결로", "body": DAILY_BODY, "first_comment": "", "link_url": "", "source": "routine",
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

    # 2026-12-29 TF — ad: 대가성 고지 첫 줄(더보기 전) + 본문 링크 0 / 첫 번째 자기 댓글(first_comment)에 링크 + 대가성 고지
    AD_LINK = "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma"
    AD_FC = "👉 " + AD_LINK + "\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고"
    DISC = "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다."
    ad_row = {"kind": "ad", "body": DISC + "\n\n상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다.",
              "first_comment": AD_FC, "link_url": AD_LINK}
    check("validate_draft ad ok (고지 첫 줄 + 본문 링크 0 + first_comment 링크·대가성)", S.validate_draft(ad_row) == (True, ""),
          str(S.validate_draft(ad_row)))

    ad_row_link = dict(ad_row, body=ad_row["body"] + " " + AD_LINK)
    check("validate_draft ad 본문 링크 → body_link",
          S.validate_draft(ad_row_link) == (False, "body_link"), str(S.validate_draft(ad_row_link)))

    ad_row_tail = dict(ad_row, body="상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. " + DISC)
    check("validate_draft ad 고지가 맨 끝 → disclosure_not_first",
          S.validate_draft(ad_row_tail) == (False, "disclosure_not_first"), str(S.validate_draft(ad_row_tail)))

    ad_row["body"] = "상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. 자세한 내용은 확인하세요."
    check("validate_draft ad no disclosure",
          S.validate_draft(ad_row) == (False, "no_disclosure"))
    ad_row["body"] = DISC + "\n\n상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다."

    check("validate_draft ad first_comment 없음 → no_first_comment",
          S.validate_draft(dict(ad_row, first_comment="")) == (False, "no_first_comment"))
    check("validate_draft ad first_comment 에 link_url 없음 → first_comment_no_link",
          S.validate_draft(dict(ad_row, first_comment="👉 https://other.example/x\n" + DISC)) == (False, "first_comment_no_link"))
    check("validate_draft ad first_comment 대가성 문구 없음 → first_comment_no_disclosure",
          S.validate_draft(dict(ad_row, first_comment="👉 " + AD_LINK)) == (False, "first_comment_no_disclosure"))

    # 2026-12-25 SHP — ad 해시태그는 3개까지(4개 이상이면 'hashtags') · daily(2개 이하) 규칙과 분리
    ad_hash3 = {"kind": "ad", "body": DISC + "\n\n상품 소개입니다. 겨울철 창문 결로 방지에 도움을 줍니다. #무선마우스 #직구템 #UGREEN",
                "first_comment": AD_FC, "link_url": AD_LINK}
    ad_hash4 = dict(ad_hash3, body=ad_hash3["body"] + " #마우스")
    check("validate_draft ad: 해시태그 3개 ok · 4개는 hashtags 반려",
          S.validate_draft(ad_hash3) == (True, "") and S.validate_draft(ad_hash4) == (False, "hashtags"),
          f"{S.validate_draft(ad_hash3)} / {S.validate_draft(ad_hash4)}")

    # 2026-12-29 SG — 맨 도메인 링크까지 본문 링크 0 · browser fallback · --post CLI 가드
    for bad in ("bitl.bz/NvUUlT", "link.coupang.com/a/x", "s.click.aliexpress.com/e/_c4", "hub.html",
                "naver.com", "bit.ly/abc", "ozip.me/FcJvfq9?af", "poery.me/t8hh7izdpg", "test.co.kr"):
        check("validate_draft ad 맨 도메인 링크 → body_link — " + bad,
              S.validate_draft(dict(ad_row, body=ad_row["body"] + " " + bad)) == (False, "body_link"))
    check("validate_draft daily 맨 도메인 링크 → url",
          S.validate_draft({"kind": "daily", "body": DAILY_BODY + " naver.com 참고"}) == (False, "url"))
    check("validate_draft 일상 문장 속 마침표·영문 약어·수치 오탐 0",
          S.validate_draft({"kind": "daily", "body": DAILY_BODY + " 2026.12.29 기준 1.5kg e.g. U.S. 확인"}) == (True, ""),
          str(S.validate_draft({"kind": "daily", "body": DAILY_BODY + " 2026.12.29 기준 1.5kg e.g. U.S. 확인"})))
    check("post_to_threads browser fallback — 맨 도메인 링크 → blocked(body_has_link) · 브라우저 0",
          S.post_to_threads("본문 link.coupang.com/a/x 소개", "comma") == {"ok": False, "blocked": "body_has_link",
                                                                           "error": "body_has_link"})
    os.environ["SNS_PUBLISH_MODE"] = "api"
    check("cli_post_guard ad 유효(api) → 통과", S.cli_post_guard(ad_row) == (True, ""), str(S.cli_post_guard(ad_row)))
    check("cli_post_guard ad 맨 도메인 링크 → body_link",
          S.cli_post_guard(dict(ad_row, body=ad_row["body"] + " bitl.bz/x")) == (False, "body_link"))
    check("cli_post_guard ad first_comment 없음 → no_first_comment",
          S.cli_post_guard(dict(ad_row, first_comment="")) == (False, "no_first_comment"))
    check("cli_post_guard daily 맨 도메인 링크 → url",
          S.cli_post_guard({"kind": "daily", "body": DAILY_BODY + " naver.com"}) == (False, "url"))
    check("cli_post_guard daily 유효 → 통과", S.cli_post_guard({"kind": "daily", "body": DAILY_BODY}) == (True, ""))
    os.environ.pop("SNS_PUBLISH_MODE", None)
    check("cli_post_guard ad browser 모드 → first_comment_requires_api",
          S.cli_post_guard(ad_row) == (False, "first_comment_requires_api"))
    src_sg = inspect.getsource(S)
    check("정적 — --post CLI 가드 배선(cli_post_guard · first_comment select · body_has_link)",
          "def cli_post_guard" in src_sg and "ok_cli, why_cli = cli_post_guard(row[0])" in src_sg
          and "first_comment, topic from public.sns_logs" in src_sg
          and '"blocked": "body_has_link"' in src_sg and "def _body_has_link" in src_sg)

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
        check("ai_review_draft 프롬프트: ad 본문 URL 0 · first_comment 에 link_url·대가성 문구 + payload first_comment",
              "본문에 URL(링크) 0개 · first_comment 에 link_url·대가성 문구 포함" in ask and '"first_comment"' in ask)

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
        # 2026-12-29 TF — 본문(링크 0) 게시 뒤 첫 번째 자기 댓글(first_comment) 자동 게시
        import mw_meta_api as MA
        orig_mode, orig_api = MA.publish_mode, MA.publish_threads_text
        api_calls = []
        try:
            S.APPROVAL_GATE = True
            MA.publish_mode = lambda: "api"
            MA.publish_threads_text = lambda channel, body, first_comment="": (api_calls.append((channel, body, first_comment)) or {
                "ok": True, "url": "https://www.threads.com/@comma.seat/post/API1", "media_id": "m1",
                "container_id": "c1", "method": "meta_api", "verified": "media_id"})
            posted_calls.clear()
            db_api = FakeDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_api, "2026-12-20", datetime.now())
            check("api mode posts via Meta API", n == 1 and len(api_calls) == 1 and len(posted_calls) == 0)
            check("api mode evidence method", any("status='posted'" in s and "meta_api" in s and "m1" in s for s in db_api.sqls))

            # 2026-12-29 TF — ad approved 행: first_comment 가 publish_threads_text 로 전달 · evidence.post.first_comment 기록
            MA.publish_threads_text = lambda channel, body, first_comment="": (api_calls.append((channel, body, first_comment)) or {
                "ok": True, "url": "https://www.threads.com/@comma.seat/post/API1", "media_id": "m1",
                "container_id": "c1", "method": "meta_api", "verified": "media_id", "first_comment": {
                    "ok": True, "media_id": "rc1", "url": "https://www.threads.com/@comma.seat/post/API1/1",
                    "attempts": 1, "text": AD_FC}})
            api_calls.clear()
            db_api_fc = FakeDB(approved=draft_row(status="approved", kind="ad",
                                                   body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                                   first_comment=AD_FC, link_url=AD_LINK))
            n = S.post_pending_sns(db_api_fc, "2026-12-20", datetime.now())
            check("api mode ad: 본문·first_comment 전달 + evidence.post.first_comment 기록",
                  n == 1 and bool(api_calls) and api_calls[-1][2] == AD_FC
                  and any("status='posted'" in s and "first_comment" in s and "rc1" in s for s in db_api_fc.sqls),
                  str(api_calls)[:200])
            # 2026-12-29 FP — 광고 게시(kind='ad') 전 7:3 lease(flyer_ad_slot) 획득 → 게시 → 해제
            check("FP ad: 7:3 lease 획득(insert) → 해제(delete) SQL",
                  any("insert into public.flyer_ad_slot" in x for x in db_api_fc.sqls)
                  and any("delete from public.flyer_ad_slot" in x for x in db_api_fc.sqls))
            api_calls.clear()
            db_api_lb = FakeDB(approved=draft_row(status="approved", kind="ad",
                                                  body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                                  first_comment=AD_FC, link_url=AD_LINK), lease_busy=True)
            n = S.post_pending_sns(db_api_lb, "2026-12-20", datetime.now())
            check("FP ad: lease 사용 중이면 게시 보류(호출 0 · 시도 횟수 안 씀)",
                  n == 0 and len(api_calls) == 0
                  and not any(x.startswith("update public.sns_logs") and "post_tries" in x for x in db_api_lb.sqls)
                  and not any("set status='posted'" in x for x in db_api_lb.sqls),
                  "n=%s api=%s" % (n, len(api_calls)))
            import inspect
            psrc_fp = inspect.getsource(S)
            check("FP 정적 — _ad_slot_acquire · _ad_slot_release · flyer_ad_slot 공용 lease 배선",
                  "def _ad_slot_acquire" in psrc_fp and "def _ad_slot_release" in psrc_fp
                  and 'AD_SLOT_KEY = "commafinds"' in psrc_fp and "public.flyer_ad_slot" in psrc_fp
                  and "expires_at < now()" in psrc_fp)

            # 첫 댓글 실패(first_comment.ok False) → 본문 게시는 posted 유지 · 루다 알림 1건 · 본문 재게시 0
            MA.publish_threads_text = lambda channel, body, first_comment="": {
                "ok": True, "url": "https://www.threads.com/@comma.seat/post/API2", "media_id": "m2",
                "container_id": "c2", "method": "meta_api", "verified": "media_id",
                "first_comment": {"ok": False, "attempts": 2, "error": "reply_container: HTTP 500", "text": AD_FC}}
            replies.clear()
            db_api_fcf = FakeDB(approved=draft_row(status="approved", kind="ad",
                                                    body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                                    first_comment=AD_FC, link_url=AD_LINK))
            n = S.post_pending_sns(db_api_fcf, "2026-12-20", datetime.now())
            check("api mode 첫 댓글 실패: 본문 posted 유지 · 알림 1건 · evidence.error 기록",
                  n == 1 and any("status='posted'" in s for s in db_api_fcf.sqls)
                  and any("첫 댓글 게시 실패" in t for t in replies)
                  and any("status='posted'" in s and "reply_container" in s for s in db_api_fcf.sqls),
                  f"n={n} replies={len(replies)}")

            # 2026-12-29 TF(뮤즈 필수 1) — 게시 직전 최종 가드 3케이스
            MA.publish_threads_text = lambda channel, body, first_comment="": (api_calls.append((channel, body, first_comment)) or {
                "ok": True, "url": "https://www.threads.com/@comma.seat/post/API3", "media_id": "m3",
                "container_id": "c3", "method": "meta_api", "verified": "media_id"})
            api_calls.clear()
            db_api_daily_fc = FakeDB(approved=draft_row(status="approved", first_comment=AD_FC))
            n = S.post_pending_sns(db_api_daily_fc, "2026-12-20", datetime.now())
            check("TF 가드: daily 행 first_comment 는 전달 0 (광고 행 전용)",
                  n == 1 and len(api_calls) == 1 and api_calls[-1][2] == "", str(api_calls)[:200])

            api_calls.clear()
            replies.clear()
            db_api_nofc = FakeDB(approved=draft_row(status="approved", kind="ad",
                                                    body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                                    first_comment="", link_url=AD_LINK))
            n = S.post_pending_sns(db_api_nofc, "2026-12-20", datetime.now())
            check("TF 가드: ad 승인 행 first_comment 없음 → 게시 차단(blocked·API 0·알림)",
                  n == 1 and len(api_calls) == 0
                  and any("status='blocked'" in s and "first_comment_missing" in s for s in db_api_nofc.sqls)
                  and any("광고 게시 차단" in t for t in replies), f"n={n} api={len(api_calls)}")

            api_calls.clear()
            db_api_nolink = FakeDB(approved=draft_row(status="approved", kind="ad",
                                                      body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                                      first_comment="👉 https://other.example/x\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고",
                                                      link_url=AD_LINK))
            n = S.post_pending_sns(db_api_nolink, "2026-12-20", datetime.now())
            check("TF 가드: ad 승인 행 first_comment 에 link_url 없음 → 게시 차단(first_comment_no_link)",
                  n == 1 and len(api_calls) == 0
                  and any("status='blocked'" in s and "first_comment_no_link" in s for s in db_api_nolink.sqls))

            api_calls.clear()
            posted_calls.clear()
            MA.publish_mode = lambda: "browser"
            db_br = FakeDB(approved=draft_row(status="approved", kind="ad",
                                              body="※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
                                              first_comment=AD_FC, link_url=AD_LINK))
            n = S.post_pending_sns(db_br, "2026-12-20", datetime.now())
            check("TF 가드: ad 행 + browser 모드 → 게시 차단(first_comment_requires_api · 게시 0)",
                  n == 1 and len(api_calls) == 0 and len(posted_calls) == 0
                  and any("status='blocked'" in s and "first_comment_requires_api" in s for s in db_br.sqls))
            MA.publish_mode = lambda: "api"

            MA.publish_threads_text = lambda channel, body, first_comment="": {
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

        # 2026-12-26 P2 — 스위치 post.switches.sns: OFF(수동·기본)=승인 글·캐러셀 기존대로 · ON(자동)=검수 PASS pending 자동 승인 · unknown=자동 승인 없음
        S.APPROVAL_GATE = True
        S.ai_review_draft = lambda row: review_ok()
        posted_calls.clear()
        tick_calls = []
        orig_meta_tick = S._meta_tick
        S._meta_tick = lambda db_, now_: tick_calls.append(1)
        SW_AUTO = [{"key": "post.switches", "value": {"v": 2, "video": False, "sns": True}}]
        AD_LINK = "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma"
        AD_BODY = ("※ 쿠팡 파트너스 활동으로 일정액의 수수료를 받습니다.\n\n"
                   "못 없이 붙이는 욕실선반, 1개 14,800원이면 끝.")
        AD_FC = "👉 " + AD_LINK + "\n※ 쿠팡 파트너스 활동으로 일정액의 수수료를 받습니다.\n#광고"

        def p2_pending(**kw):
            ev = {"run_date": "2026-12-20", "post_tries": 0,
                  "review": {"pass": True, "issues": [], "summary": "통과"},
                  "pending_at": "2026-12-20T10:00:00+09:00"}
            ev.update(kw.pop("evidence", {}))
            return draft_row(status="pending", evidence=ev, **kw)

        def p2_ad(**kw):
            ev = {"run_date": "2026-12-20", "post_tries": 0,
                  "review": {"pass": True, "issues": [], "summary": "통과"},
                  "link_check": {"ok": True, "url": AD_LINK, "status": 200},
                  "pending_at": "2026-12-20T10:00:00+09:00"}
            ev.update(kw.pop("evidence", {}))
            row = draft_row(status="pending", kind="ad", body=AD_BODY, first_comment=AD_FC, link_url=AD_LINK, evidence=ev)
            row.update(kw)
            return row

        try:
            # 1) 수동(행 없음·기본): 대표 승인 글 게시 · 캐러셀 기존대로 · 자동 승인 없음(되돌림 SQL 만)
            MS.clear_cache()
            posted_calls.clear()
            tick_calls.clear()
            db_man = FakeDB(approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_man, "2026-12-20", datetime.now())
            check("p2 manual(default): approved post proceeds", n == 1 and len(posted_calls) == 1, f"n={n}")
            check("p2 manual(default): carousel tick runs", len(tick_calls) == 1, str(len(tick_calls)))
            check("p2 manual(default): no auto approve — revert sql only",
                  not any("set status='approved'" in s for s in db_man.sqls)
                  and any("auto_reverted_at" in s for s in db_man.sqls))

            MS.clear_cache()
            posted_calls.clear()
            db_man_p = FakeDB(pending=p2_pending())
            n = S.post_pending_sns(db_man_p, "2026-12-20", datetime.now())
            check("p2 manual: pending stays pending (no auto approve)", n == 0 and len(posted_calls) == 0
                  and not any("set status='approved'" in s for s in db_man_p.sqls))

            # 2) 자동(ON): 검수 PASS + issues 0 + 정책 검증 PASS pending → approved 로 올리고 게시
            MS.clear_cache()
            posted_calls.clear()
            tick_calls.clear()
            db_auto = FakeDB(settings=SW_AUTO, pending=p2_pending(), approved=None)
            n = S.post_pending_sns(db_auto, "2026-12-20", datetime.now())
            auto_sql = [s for s in db_auto.sqls if "set status='approved'" in s and "auto_approved" in s]
            check("p2 auto: pending auto-approved (pending 조건부 update + auto_approved true)",
                  len(auto_sql) == 1 and "status='pending'" in auto_sql[0] and "auto_approved_at" in auto_sql[0]
                  and "auto_approved_by" in auto_sql[0], str(auto_sql)[:200])
            check("p2 auto: carousel tick still runs", len(tick_calls) == 1)

            MS.clear_cache()
            posted_calls.clear()
            db_auto2 = FakeDB(settings=SW_AUTO, pending=p2_pending(), approved=draft_row(status="approved"))
            n = S.post_pending_sns(db_auto2, "2026-12-20", datetime.now())
            check("p2 auto: after auto-approve, approved row posted same tick",
                  n == 1 and len(posted_calls) == 1
                  and any("set status='approved'" in s and "auto_approved" in s for s in db_auto2.sqls), f"n={n}")

            MS.clear_cache()
            posted_calls.clear()
            db_ad = FakeDB(settings=SW_AUTO, pending=p2_ad())
            n = S.post_pending_sns(db_ad, "2026-12-20", datetime.now())
            check("p2 auto: ad(pass·issues 0·대가성 문구·링크 확인 ok) auto-approved",
                  any("set status='approved'" in s and "auto_approved" in s for s in db_ad.sqls))

            # 3) 자동(ON)이어도 게이트 미달이면 자동 승인 0 + auto_hold 사유
            cases = [
                ("AI 검수 통과 아님", p2_pending(evidence={"review": {"pass": False, "issues": []}})),
                ("AI 검수 지적 있음", p2_pending(evidence={"review": {"pass": True, "issues": ["과장 표현"]}})),
                ("AI 검수 지적 있음", p2_pending(evidence={"review": {"pass": True}})),
                ("정책 검증 실패(url)", p2_pending(body="좋은 내용입니다. 링크 https://x.example/1 입니다. 오늘은 원룸 창문 결로 이야기를 해볼까요?")),
                ("링크 확인 실패", p2_ad(evidence={"link_check": {"ok": False, "url": AD_LINK, "status": 404}})),
            ]
            for label, bad in cases:
                MS.clear_cache()
                posted_calls.clear()
                db_bad = FakeDB(settings=SW_AUTO, pending=bad)
                n = S.post_pending_sns(db_bad, "2026-12-20", datetime.now())
                check("p2 auto gate fail — " + label + " → no auto approve · auto_hold",
                      n == 0 and len(posted_calls) == 0
                      and not any("set status='approved'" in s for s in db_bad.sqls)
                      and any("auto_hold" in s and label in s for s in db_bad.sqls), f"n={n}")

            MS.clear_cache()
            db_dup = FakeDB(settings=SW_AUTO, pending=p2_pending(), rows=[{"x": 1}])
            n = S.post_pending_sns(db_dup, "2026-12-20", datetime.now())
            check("p2 auto gate fail — 최근 14일 같은 주제(중복) → no auto approve · auto_hold",
                  n == 0 and not any("set status='approved'" in s for s in db_dup.sqls)
                  and any("auto_hold" in s and "최근 14일 같은 주제" in s for s in db_dup.sqls), f"n={n}")

            # 4) unknown(스위치 못 읽음): 자동 승인 없음 — 수동 승인 글은 그대로 게시
            MS.clear_cache()

            class _BoomDB(FakeDB):
                def q(self, sql):
                    if "from public.lab_settings" in sql:
                        self.sqls.append(sql)
                        raise RuntimeError("lab_settings down")
                    return FakeDB.q(self, sql)
            posted_calls.clear()
            tick_calls.clear()
            db_err = _BoomDB(approved=draft_row(status="approved"), pending=p2_pending())
            n = S.post_pending_sns(db_err, "2026-12-20", datetime.now())
            check("p2 switch read error: no auto approve (manual-like) · approved still posts",
                  n == 1 and len(posted_calls) == 1
                  and not any("set status='approved'" in s for s in db_err.sqls)
                  and not any("auto_reverted_at" in s for s in db_err.sqls), f"n={n}")
            check("p2 switch read error: carousel tick runs", len(tick_calls) == 1)

            # 5) APPROVAL_GATE=0 즉시 게시 경로 — 승인 단계가 없어 스위치와 무관하게 예전 그대로
            MS.clear_cache()
            S.APPROVAL_GATE = False
            posted_calls.clear()
            db_off0 = FakeDB(candidate=draft_row())
            n = S.post_pending_sns(db_off0, "2026-12-20", datetime.now())
            check("p2 gate False: immediate post unchanged (no switch gate)", n == 1 and len(posted_calls) == 1, f"n={n}")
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
