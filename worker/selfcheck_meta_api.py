# -*- coding: utf-8 -*-
"""selfcheck_meta_api.py — mw_meta_api.py(Meta 공식 API·Threads 토큰 자동 연장·카드뉴스 캐러셀) 자체 검증.

네트워크·브라우저·DB 없음: _http 와 upload_cardnews_images 를 가짜로 바꿔 호출 순서·본문만 확인한다.
"""
import inspect
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
td = Path(tempfile.mkdtemp())
os.environ["LAB_META_STATE_DIR"] = str(td / "state")
os.environ["LAB_VIDEO_ROOT"] = str(td / "videos")
os.environ["META_FIRST_COMMENT_RETRY_SEC"] = "0"   # 2026-12-29 TF — 첫 댓글 재시도 대기 0(자체점검)
os.environ["META_FIRST_COMMENT_WAIT_TIMEOUT"] = "1"   # 2026-12-29 SEP — 첫 댓글 컨테이너 준비 대기 1초(자체점검)
for _k in ("SNS_PUBLISH_MODE", "SNS_CAROUSEL_ENABLED", "SNS_REELS_ENABLED", "SNS_REELS_SINCE", "META_GRAPH_VERSION"):
    os.environ.pop(_k, None)
os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-comma"
os.environ["THREADS_TOKEN_ALZZAJIKGU"] = "tok-finds"
os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"
os.environ["INSTAGRAM_TOKEN_ALZZAJIKGU"] = "ig-finds"
EXP_COMMA = "2027-02-23T08:04:28+09:00"
EXP_FINDS = "2027-02-23T07:29:03+09:00"
os.environ["THREADS_TOKEN_COMMA_SEAT_EXPIRES"] = EXP_COMMA
os.environ["THREADS_TOKEN_ALZZAJIKGU_EXPIRES"] = EXP_FINDS

import mw_meta_api as M  # noqa: E402
import mw_messages  # noqa: E402

M.WAIT_TIMEOUT = 1
M.WAIT_INTERVAL = 0
M.REELS_WAIT_TIMEOUT = 1
KST = timezone(timedelta(hours=9))

F = []
N = [0]
ck = lambda ok, name="": (N.__setitem__(0, N[0] + 1), (ok or F.append(name or f"check {N[0]}")))


class FakeDB:
    def __init__(self, rows=None, claim_ok=True, log_exists=False, stale_rows=None, stale_ok=True,
                 reels_rows=None, reels_claim_ok=True, reels_stale_rows=None, reels_log=None, last_post_at=None,
                 reels_unlogged=None, reels_dup=False, reels_log_state_error=False, reels_log_fail=False, reels_dup_error=False,
                 reels_container_patch_fail=False, cardnews_reels_rows=None):
        self.rows = rows or []
        self.cardnews_reels_rows = cardnews_reels_rows or []
        self.claim_ok = claim_ok
        self.log_exists = log_exists
        self.stale_rows = stale_rows or []
        self.stale_ok = stale_ok
        self.reels_rows = reels_rows or []
        self.reels_claim_ok = reels_claim_ok
        self.reels_stale_rows = reels_stale_rows or []
        self.reels_log = list(reels_log or [])
        self.last_post_at = last_post_at
        self.reels_unlogged = reels_unlogged or []
        self.reels_dup = reels_dup
        self.reels_log_state_error = reels_log_state_error
        self.reels_log_fail = reels_log_fail
        self.reels_dup_error = reels_dup_error
        self.reels_container_patch_fail = reels_container_patch_fail
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            return [{"rows": []}]      # 2026-12-30 PPAUSE — 상품 제휴 중지 스위치 기본(행 없음 → active)
        if "from public.mp4_reviews" in sql and "as due_at" in sql:
            if "jsonb_typeof(meta->'cardnews_prepared')" in sql and "sns_reels_status" in sql:
                return [{"rows": self.cardnews_reels_rows}]      # 2026-12-31 GK — 오늘의 한 장 릴스 후보
            if "channel in ('comma','commafinds')" in sql:
                return [{"rows": self.reels_rows}]
            return [{"rows": self.rows}]
        if "from public.mp4_reviews" in sql and "= 'posting'" in sql:
            if "channel in ('comma','commafinds'" in sql:
                return [{"rows": self.reels_stale_rows}]
            return [{"rows": self.stale_rows}]
        if "sns_reels_logged" in sql and "as rows" in sql:
            return [{"rows": self.reels_unlogged}]
        if "returning id::text as id" in sql and "sns_reels_claim_at','') =" in sql:
            # 릴스 stale 점유 해제(조건부 UPDATE)
            if not self.stale_ok:
                return []
            m = re.search(r"where id = '([0-9a-f-]+)'", sql)
            return [{"id": m.group(1) if m else "x"}]
        if "returning id::text as id" in sql and "sns_carousel_claim_at','') =" in sql:
            # stale 점유 해제(조건부 UPDATE) — stale_ok False 면 그 사이 상태가 바뀐 것으로 본다
            if not self.stale_ok:
                return []
            m = re.search(r"where id = '([0-9a-f-]+)'", sql)
            return [{"id": m.group(1) if m else "x"}]
        if "returning id::text as id" in sql and "posting" in sql:
            if "sns_reels_claim_at" in sql:
                if not self.reels_claim_ok:
                    return []
                m = re.search(r"where id = '([0-9a-f-]+)'", sql)
                return [{"id": m.group(1) if m else "x"}]
            if not self.claim_ok:
                return []
            m = re.search(r"where id = '([0-9a-f-]+)'", sql)
            return [{"id": m.group(1) if m else "x"}]
        if "from public.sns_logs where channel = 'gakkeum' and kind = 'daily'" in sql:
            return [{"x": 1}] if self.log_exists else []
        if "from public.sns_logs where channel = 'commafinds' and kind = 'daily'" in sql:
            return [{"x": 1}] if self.log_exists else []
        if "platform = 'instagram' and kind = 'reels'" in sql and sql.lstrip().lower().startswith("select id::text as id, status"):
            if self.reels_log_state_error:
                raise RuntimeError("sns_logs down")
            return self.reels_log
        if "from public.sns_logs where platform = 'instagram' and kind = 'reels'" in sql and "status = 'posted' and channel =" in sql:
            if self.reels_dup_error:
                raise RuntimeError("dup check down")
            return [{"x": 1}] if self.reels_dup else []
        if "max((evidence->'post'->>'at')::timestamptz)" in sql:
            return [{"last_at": self.last_post_at}]
        if "update public.mp4_reviews" in sql and "sns_reels_container_id" in sql and "sns_reels_status" not in sql:
            if self.reels_container_patch_fail:
                raise RuntimeError("container patch down")
            return []
        if "insert into public.sns_logs" in sql:
            if self.reels_log_fail:
                raise RuntimeError("sns_logs insert down")
            return [{"id": "log-1"}]
        if "update public.sns_logs" in sql:
            if self.reels_log_fail:
                raise RuntimeError("sns_logs update down")
            return [{"id": "log-1"}]
        return []


def patches(db):
    out = []
    for s in db.sqls:
        if "update public.mp4_reviews" in s and "::jsonb where id" in s:
            m = re.search(r"\| '(\{.*\})'::jsonb where id = '", s)
            if m:
                out.append(json.loads(m.group(1)))
    return out


class FakeHTTP:
    """순서 기반 응답 — handler(call_index, method, url, params, data)."""

    def __init__(self, handler):
        self.calls = []
        self.handler = handler

    def __call__(self, method, url, params=None, data=None, timeout=None):
        call = {"method": method, "url": url, "params": params or {}, "data": data or {}}
        idx = len(self.calls)
        self.calls.append(call)
        return self.handler(idx, method, url, call["params"], call["data"])


def reset_state():
    p = M._state_path()
    for q in (p, p.with_name(p.name + ".bak"), p.with_name("meta_reels.json"),
              p.with_name("meta_cardnews_reels.json")):
        if q.exists():
            q.unlink()
    for k in ("SNS_PUBLISH_MODE", "SNS_CAROUSEL_ENABLED", "SNS_REELS_ENABLED", "SNS_REELS_SINCE",
              "SNS_CARDNEWS_REELS_SINCE"):
        os.environ.pop(k, None)
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-comma"
    os.environ["THREADS_TOKEN_ALZZAJIKGU"] = "tok-finds"
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"
    os.environ["INSTAGRAM_TOKEN_ALZZAJIKGU"] = "ig-finds"
    os.environ["THREADS_TOKEN_COMMA_SEAT_EXPIRES"] = EXP_COMMA
    os.environ["THREADS_TOKEN_ALZZAJIKGU_EXPIRES"] = EXP_FINDS


orig_http = M._http
orig_upload = M.upload_cardnews_images
orig_insert_reply = mw_messages.insert_reply
IMGS = [f"https://x.supabase.co/storage/v1/object/public/mp4-reviews/sns-cards/v1/card-{i:02d}.jpg" for i in range(1, 8)]

try:
    # ---------------------------------------------------------------- 1) 설정·안전 스위치·계정 매핑
    reset_state()
    ck(M.publish_mode() == "browser", "publish_mode 기본 browser")
    ck(M.carousel_enabled() is False, "carousel_enabled 기본 False")
    for bad in ("1", "true", "on", "yes", "api2", " api x"):
        os.environ["SNS_PUBLISH_MODE"] = bad
        ck(M.publish_mode() == "browser", f"publish_mode fail-closed({bad!r})")
    os.environ["SNS_PUBLISH_MODE"] = " API "
    ck(M.publish_mode() == "api", "publish_mode api(대소문자·공백 허용)")
    ck(M.carousel_enabled() is False, "api 만으로는 캐러셀 꺼짐")
    os.environ["SNS_PUBLISH_MODE"] = "browser"
    os.environ["SNS_CAROUSEL_ENABLED"] = "1"
    ck(M.carousel_enabled() is False, "browser 모드에서는 캐러셀 꺼짐")
    os.environ["SNS_PUBLISH_MODE"] = "api"
    ck(M.carousel_enabled() is True, "api + SNS_CAROUSEL_ENABLED=1 캐러셀 켜짐")
    os.environ["SNS_CAROUSEL_ENABLED"] = "0"
    ck(M.carousel_enabled() is False, "api + SNS_CAROUSEL_ENABLED=0 캐러셀 꺼짐")
    os.environ.pop("SNS_CAROUSEL_ENABLED", None)
    ck(M.account_key("comma") == "comma" and M.account_key("commafinds") == "commafinds"
       and M.account_key("gakkeum") == "comma" and M.account_key("vector") == "", "채널→계정 매핑")
    ck(M.META_ACCOUNTS["comma"]["threads_user"] == "29792375437071670"
       and M.META_ACCOUNTS["comma"]["ig_user"] == "17841413013742203"
       and M.META_ACCOUNTS["commafinds"]["threads_user"] == "29353970524301985"
       and M.META_ACCOUNTS["commafinds"]["ig_user"] == "17841455884859740", "계정 ID")
    ck("threads_expires" not in M.META_ACCOUNTS["comma"] and "2027" not in inspect.getsource(M), "만료일 하드코딩 없음")
    ck("graph.threads.com/v1.0" in M.THREADS_API and M.GRAPH_API.startswith("https://graph.facebook.com/"), "호스트")
    ck(M.threads_token("comma") == "tok-comma" and M.threads_token("commafinds") == "tok-finds", "threads_token env")
    ck(M.instagram_token("comma") == "ig-comma" and M.instagram_token("commafinds") == "ig-finds", "instagram_token env")
    ck(M.threads_token("vector") == "" and M.instagram_token("vector") == "", "계정 없는 채널 토큰 없음")

    os.environ["SNS_PUBLISH_MODE"] = "browser"
    pf = M.preflight()
    ck(pf.get("ok") is True and pf["tokens"]["comma"]["threads"] and pf["tokens"]["comma"]["instagram"]
       and pf["tokens"]["commafinds"]["threads"] and pf["tokens"]["commafinds"]["instagram"], "preflight ok")
    ck(pf.get("ready_for_api") is False and pf.get("publish_mode") == "browser", "preflight browser 기본")
    os.environ["SNS_PUBLISH_MODE"] = "api"
    ck(M.preflight().get("ready_for_api") is True, "preflight ready_for_api")
    os.environ.pop("INSTAGRAM_TOKEN_ALZZAJIKGU")
    ck(M.preflight().get("ok") is False, "preflight 토큰 누락 감지")
    os.environ["INSTAGRAM_TOKEN_ALZZAJIKGU"] = "ig-finds"
    ck("tok-comma" not in json.dumps(pf), "preflight 값 비노출")

    # ---------------------------------------------------------------- 2) Threads 글 게시 (준비 상태 조회 없이 바로 게시)
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"

    def h_text(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh = FakeHTTP(h_text)
    M._http = fh
    r = M.publish_threads_text("comma", "안녕하세요 테스트 글입니다")
    ck(r.get("ok") and r.get("url") == "https://www.threads.com/@comma.seat/post/ABC"
       and r.get("media_id") == "m1" and r.get("container_id") == "c1" and r.get("method") == "meta_api",
       "threads 글 게시 성공")
    ck(fh.calls[0]["data"].get("media_type") == "TEXT" and fh.calls[0]["data"].get("text") == "안녕하세요 테스트 글입니다"
       and fh.calls[0]["data"].get("access_token") == "tok-comma", "threads 글 컨테이너 파라미터")
    ck(any(c["url"].endswith("/threads_publish") and c["data"].get("creation_id") == "c1" for c in fh.calls),
       "threads threads_publish creation_id")
    ck(not any(c["method"] == "GET" and c["url"].endswith("/c1") for c in fh.calls), "threads 글은 상태 조회 없이 게시")

    r = M.publish_threads_text("comma", "가" * 501)
    ck(r.get("ok") is False and r.get("blocked") == "text_too_long" and "501" in str(r.get("alert")), "threads 500자 초과 blocked(절단 안 함)")
    r = M.publish_threads_text("comma", "가" * 500)
    ck(r.get("ok") is True, "threads 정확히 500자 허용")

    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": False, "status": 400, "json": {}, "error": "Invalid parameter (code 100)"})
    r = M.publish_threads_text("comma", "본문")
    ck(r.get("ok") is False and str(r.get("error", "")).startswith("container:"), "threads 컨테이너 오류 전달")

    os.environ.pop("THREADS_TOKEN_COMMA_SEAT", None)
    r = M.publish_threads_text("comma", "본문")
    ck(r.get("ok") is False and r.get("blocked") == "missing_token"
       and r.get("error") == "THREADS_TOKEN_COMMA_SEAT" and "THREADS_TOKEN_COMMA_SEAT" in str(r.get("alert")),
       "threads 토큰 없음 blocked")
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-comma"
    r = M.publish_threads_text("vector", "본문")
    ck(r.get("ok") is False and r.get("blocked") == "unknown_channel", "threads 계정 없는 채널 blocked")
    r = M.publish_threads_text("comma", "   ")
    ck(r.get("ok") is False and r.get("error") == "empty_text", "threads 빈 본문 실패")

    # ---------------------------------------------------------------- 2b) Threads 자기 첫 댓글 (2026-12-29 TF)
    # 본문 게시 성공 직후 reply_to_id=본문 media_id 로 첫 댓글(링크+대가성 고지) 게시
    FC_TEXT = "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고"
    fcs = {"body": 0, "reply": 0}

    def h_fc(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "m1":
                fcs["reply"] += 1
                return {"ok": True, "status": 200, "json": {"id": "rc1"}, "error": ""}
            fcs["body"] += 1
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            if data.get("creation_id") == "rc1":
                return {"ok": True, "status": 200, "json": {"id": "mrc1"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/rc1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        if method == "GET" and url.endswith("/mrc1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC/1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_fc = FakeHTTP(h_fc)
    M._http = fh_fc
    r = M.publish_threads_text("comma", "본문만 있는 글입니다", FC_TEXT)
    ck(r.get("ok") is True and r.get("media_id") == "m1"
       and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("media_id") == "mrc1"
       and r["first_comment"].get("attempts") == 1
       and r["first_comment"].get("text") == FC_TEXT, "threads 자기 첫 댓글 게시 성공")
    rep_calls = [c for c in fh_fc.calls if c["method"] == "POST" and c["url"].endswith("/29792375437071670/threads")
                 and c["data"].get("reply_to_id") == "m1"]
    ck(len(rep_calls) == 1 and rep_calls[0]["data"].get("media_type") == "TEXT" and rep_calls[0]["data"].get("text") == FC_TEXT,
       "threads 첫 댓글 컨테이너 파라미터(reply_to_id=본문 media_id · TEXT)")
    ck(fcs["body"] == 1 and fcs["reply"] == 1, "threads 첫 댓글 — 본문 1회 · 댓글 1회")

    # 첫 댓글 첫 시도 실패 → 1회 재시도 성공(시도 2회) · 본문 게시는 1회뿐
    fcr = {"attempt": 0, "body": 0}

    def h_fc_retry(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "m1":
                fcr["attempt"] += 1
                if fcr["attempt"] == 1:
                    return {"ok": False, "status": 500, "json": {}, "error": "temporary"}
                return {"ok": True, "status": 200, "json": {"id": "rc1"}, "error": ""}
            fcr["body"] += 1
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            if data.get("creation_id") == "rc1":
                return {"ok": True, "status": 200, "json": {"id": "mrc1"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/m1/replies"):
            return {"ok": True, "status": 200, "json": {"data": []}, "error": ""}
        if method == "GET" and url.endswith("/rc1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        if method == "GET" and url.endswith("/mrc1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC/1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fc_retry)
    r = M.publish_threads_text("comma", "본문", FC_TEXT)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("attempts") == 2 and fcr["attempt"] == 2 and fcr["body"] == 1,
       "threads 첫 댓글 실패 1회 → 재시도 1회 성공 · 본문 재게시 없음")

    # 두 번 모두 실패 → 본문 게시는 성공 유지 · first_comment.ok False · attempts 2 · 본문 재게시 금지
    fcf = {"reply": 0, "body": 0}

    def h_fc_fail(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "m1":
                fcf["reply"] += 1
                return {"ok": False, "status": 500, "json": {}, "error": "reply down"}
            fcf["body"] += 1
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/m1/replies"):
            return {"ok": True, "status": 200, "json": {"data": []}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fc_fail)
    r = M.publish_threads_text("comma", "본문", FC_TEXT)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is False
       and r["first_comment"].get("attempts") == 2 and "reply_container" in str(r["first_comment"].get("error"))
       and fcf["body"] == 1 and fcf["reply"] == 2,
       "threads 첫 댓글 2회 실패 → 본문만 게시(재게시 0) · 실패 기록")

    # 본문에 외부 링크 → 게시 차단(body_has_link) · API 호출 0
    fh_link = FakeHTTP(h_text)
    M._http = fh_link
    r = M.publish_threads_text("comma", "소개 https://example.com/hub")
    ck(r.get("ok") is False and r.get("blocked") == "body_has_link" and len(fh_link.calls) == 0,
       "threads 본문 링크 있으면 blocked(body_has_link) · API 호출 0")

    # 첫 댓글 500자 초과 → 댓글 게시 안 함 · 본문 게시는 유지
    fh_too = FakeHTTP(h_fc)
    M._http = fh_too
    r = M.publish_threads_text("comma", "본문", "가" * 501)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is False
       and "text_too_long" in str(r["first_comment"].get("error"))
       and not any(c["data"].get("reply_to_id") == "m1" for c in fh_too.calls),
       "threads 첫 댓글 500자 초과 → 댓글 게시 안 함 · 본문 유지")

    # ---------------------------------------------------------------- 3) Threads 캐러셀 (준비 상태 폴링 · fail-closed)
    calls = {"n": 0, "st": 0}

    def h_carousel(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("media_type") == "IMAGE":
                calls["n"] += 1
                return {"ok": True, "status": 200, "json": {"id": f"i{calls['n']}"}, "error": ""}
            if data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": "p1"}, "error": ""}
        if method == "GET" and re.match(r".*/i[1-7]$", url):
            calls["child"] = calls.get("child", 0) + 1
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/p1"):
            calls["st"] += 1
            return {"ok": True, "status": 200,
                    "json": {"status": "IN_PROGRESS" if calls["st"] == 1 else "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/threads_publish"):
            return {"ok": True, "status": 200, "json": {"id": "m9"}, "error": ""}
        if method == "GET" and url.endswith("/m9"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/CAR"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected"}

    fh = FakeHTTP(h_carousel)
    M._http = fh
    r = M.publish_threads_carousel("gakkeum", "캡션", IMGS)
    ck(r.get("ok") and r.get("url") == "https://www.threads.com/@comma.seat/post/CAR" and r.get("items") == [f"i{i}" for i in range(1, 8)],
       "threads 캐러셀 성공(7장 · IN_PROGRESS→FINISHED)")
    item_calls = [c for c in fh.calls if c["data"].get("media_type") == "IMAGE"]
    ck(len(item_calls) == 7 and all(c["data"].get("is_carousel_item") == "true" for c in item_calls),
       "threads 캐러셀 항목 7장 is_carousel_item")
    par = [c for c in fh.calls if c["data"].get("media_type") == "CAROUSEL"][0]
    ck(par["data"].get("children") == "i1,i2,i3,i4,i5,i6,i7" and par["data"].get("text") == "캡션",
       "threads 캐러셀 children·text")
    ck(calls["st"] == 2, "threads 캐러셀 준비 상태 2회 확인")
    # 2026-12-25 CA — 자식 7장 준비(FINISHED) 확인 뒤에 부모(CAROUSEL)를 만든다
    kid_idx = [i for i, c in enumerate(fh.calls) if c["method"] == "GET" and re.match(r".*/i[1-7]$", c["url"])]
    car_idx = [i for i, c in enumerate(fh.calls) if c["data"].get("media_type") == "CAROUSEL"][0]
    ck(calls.get("child") == 7 and len(kid_idx) == 7 and max(kid_idx) < car_idx,
       "threads 캐러셀 자식 7장 준비(FINISHED) 확인 뒤 부모 생성")
    r = M.publish_threads_carousel("comma", "x", IMGS[:1])
    ck(r.get("ok") is False and "carousel_count" in str(r.get("error")), "threads 캐러셀 1장 거부")
    r = M.publish_threads_carousel("comma", "x", IMGS * 3)
    ck(r.get("ok") is False and "carousel_count" in str(r.get("error")), "threads 캐러셀 20장 초과 거부")

    # 상태 조회가 ERROR 를 줘도 글(TEXT)은 상태 조회를 하지 않고 threads_publish 로 간다
    def h_text2(i, m, u, p, d):
        if m == "POST" and u.endswith("/threads"):
            return {"ok": True, "status": 200, "json": {"id": "c2"}, "error": ""}
        if m == "POST" and u.endswith("/threads_publish"):
            return {"ok": True, "status": 200, "json": {"id": "m2"}, "error": ""}
        if m == "GET" and u.endswith("/m2"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/DEF"}, "error": ""}
        if m == "GET" and u.endswith("/c2"):
            return {"ok": True, "status": 200, "json": {"status": "ERROR"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + u}

    fh_t2 = FakeHTTP(h_text2)
    M._http = fh_t2
    r = M.publish_threads_text("comma", "본문")
    ck(r.get("ok") is True and r.get("media_id") == "m2"
       and not any(c["url"].endswith("/c2") for c in fh_t2.calls), "threads 글은 상태 조회를 하지 않는다")

    def h_unknown(i, m, u, p, d):
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "IMAGE":
            return {"ok": True, "status": 200, "json": {"id": "ii"}, "error": ""}
        if m == "GET" and u.endswith("/ii"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "CAROUSEL":
            return {"ok": True, "status": 200, "json": {"id": "p2"}, "error": ""}
        if m == "GET" and u.endswith("/p2"):
            return {"ok": True, "status": 200, "json": {"status": "WHATEVER"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected"}

    M._http = FakeHTTP(h_unknown)
    r = M.publish_threads_carousel("comma", "x", IMGS)
    ck(r.get("ok") is False and "unexpected_status" in str(r.get("error")), "threads 캐러셀 알 수 없는 status 실패(fail-closed)")

    def h_error(i, m, u, p, d):
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "IMAGE":
            return {"ok": True, "status": 200, "json": {"id": "ii"}, "error": ""}
        if m == "GET" and u.endswith("/ii"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "CAROUSEL":
            return {"ok": True, "status": 200, "json": {"id": "p3"}, "error": ""}
        if m == "GET" and u.endswith("/p3"):
            return {"ok": True, "status": 200, "json": {"status": "ERROR", "error_message": "FAILED"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected"}

    M._http = FakeHTTP(h_error)
    r = M.publish_threads_carousel("comma", "x", IMGS)
    ck(r.get("ok") is False and "status:" in str(r.get("error")), "threads 캐러셀 ERROR 상태 실패")

    # 2026-12-25 CA — 자식 항목이 ERROR 면 부모를 만들지 않고 바로 실패(item:)
    ce = {"n": 0, "parent": 0}

    def h_child_error(i, m, u, p, d):
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "IMAGE":
            ce["n"] += 1
            return {"ok": True, "status": 200, "json": {"id": f"ci{ce['n']}"}, "error": ""}
        if m == "GET" and u.endswith("/ci2"):
            return {"ok": True, "status": 200, "json": {"status": "ERROR", "error_message": "IMAGE_DOWNLOAD_FAILED"}, "error": ""}
        if m == "GET" and re.match(r".*/ci\d+$", u):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if m == "POST" and u.endswith("/threads") and d.get("media_type") == "CAROUSEL":
            ce["parent"] += 1
            return {"ok": True, "status": 200, "json": {"id": "p4"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + u}

    fh_ce = FakeHTTP(h_child_error)
    M._http = fh_ce
    r = M.publish_threads_carousel("comma", "x", IMGS)
    ck(r.get("ok") is False and str(r.get("error", "")).startswith("item:") and "IMAGE_DOWNLOAD_FAILED" in str(r.get("error"))
       and ce["parent"] == 0 and len(r.get("items") or []) == 7, "threads 자식 ERROR → 부모 만들지 않고 즉시 실패")

    # 캐러셀도 본문 게시 뒤 자기 첫 댓글 — reply_to_id = 캐러셀 media_id
    ccs = {"n": 0, "reply": 0}

    def h_car_fc(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("media_type") == "IMAGE":
                ccs["n"] += 1
                return {"ok": True, "status": 200, "json": {"id": f"ci{ccs['n']}"}, "error": ""}
            if data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": "cp1"}, "error": ""}
            if data.get("reply_to_id") == "cm1":
                ccs["reply"] += 1
                return {"ok": True, "status": 200, "json": {"id": "crc1"}, "error": ""}
        if method == "GET" and re.match(r".*/ci[0-9]+$", url):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/cp1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/threads_publish"):
            if data.get("creation_id") == "crc1":
                return {"ok": True, "status": 200, "json": {"id": "cmrc1"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "cm1"}, "error": ""}
        if method == "GET" and url.endswith("/cm1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/CAR"}, "error": ""}
        if method == "GET" and url.endswith("/crc1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/cmrc1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/CAR/1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_cf = FakeHTTP(h_car_fc)
    M._http = fh_cf
    r = M.publish_threads_carousel("gakkeum", "캡션", IMGS, "👉 https://example.com/hub\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고")
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("media_id") == "cmrc1" and ccs["reply"] == 1
       and any(c["data"].get("reply_to_id") == "cm1" for c in fh_cf.calls),
       "threads 캐러셀 게시 뒤 자기 첫 댓글(reply_to_id=캐러셀 media_id)")

    # 캐러셀 본문(캡션) 링크 → 차단 · 항목 업로드 0
    fh_cl = FakeHTTP(h_car_fc)
    M._http = fh_cl
    r = M.publish_threads_carousel("gakkeum", "캡션 https://x.example", IMGS)
    ck(r.get("ok") is False and r.get("blocked") == "body_has_link" and len(fh_cl.calls) == 0,
       "threads 캐러셀 캡션 링크 있으면 blocked(body_has_link) · API 호출 0")

    # ---------------------------------------------------------------- 4) Instagram 캐러셀 (Unified Login · graph.facebook.com)
    igc = {"n": 0, "poll": 0}

    def h_ig(idx, method, url, params, data):
        if method == "POST" and url == "https://graph.facebook.com/v23.0/17841413013742203/media":
            if data.get("is_carousel_item") == "true":
                igc["n"] += 1
                return {"ok": True, "status": 200, "json": {"id": f"ic{igc['n']}"}, "error": ""}
            if data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": "ip1"}, "error": ""}
        if method == "GET" and url.endswith("/ip1"):
            igc["poll"] += 1
            if igc["poll"] == 1:
                return {"ok": True, "status": 200,
                        "json": {"status_code": "IN_PROGRESS", "status": "IN PROGRESS: MEDIA IS STILL BEING PROCESSED.", "id": "ip1"}, "error": ""}
            return {"ok": True, "status": 200,
                    "json": {"status_code": "FINISHED", "status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED.", "id": "ip1"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            return {"ok": True, "status": 200, "json": {"id": "im1"}, "error": ""}
        if method == "GET" and url.endswith("/im1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/p/XYZ/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh = FakeHTTP(h_ig)
    M._http = fh
    r = M.publish_instagram_carousel("gakkeum", "인스타 캡션", IMGS, content_type="info")
    ck(r.get("ok") and r.get("url") == "https://www.instagram.com/p/XYZ/" and r.get("media_id") == "im1",
       "instagram 캐러셀 성공")
    ck(igc["poll"] == 2, "instagram status_code 우선 — IN_PROGRESS→FINISHED(status 설명 문장 무시)")
    par = [c for c in fh.calls if c["data"].get("media_type") == "CAROUSEL"][0]
    ck(par["data"].get("children") == "ic1,ic2,ic3,ic4,ic5,ic6,ic7" and par["data"].get("caption") == "인스타 캡션",
       "instagram 캐러셀 children·caption")
    ck(any(c["url"].endswith("/media_publish") and c["data"].get("creation_id") == "ip1" for c in fh.calls),
       "instagram media_publish creation_id")
    r = M.publish_instagram_carousel("comma", "x", [f"u{i}" for i in range(11)], content_type="daily")
    ck(r.get("ok") is False and "carousel_count" in str(r.get("error")), "instagram 캐러셀 10장 초과 거부")
    os.environ.pop("INSTAGRAM_TOKEN_COMMA_SEAT", None)
    r = M.publish_instagram_carousel("comma", "x", IMGS, content_type="daily")
    ck(r.get("ok") is False and r.get("blocked") == "missing_token" and r.get("error") == "INSTAGRAM_TOKEN_COMMA_SEAT",
       "instagram 토큰 없음 blocked")
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"

    # 2026-12-25 CA — _wait_container 상태 판정: status_code 우선 · status 설명 문장의 콜론 앞 단어
    wseq = {"n": 0}

    def h_wait(i, m, u, p, d):
        wseq["n"] += 1
        if wseq["n"] == 1:
            return {"ok": True, "status": 200,
                    "json": {"status_code": "IN_PROGRESS", "status": "IN PROGRESS: MEDIA IS STILL BEING PROCESSED."}, "error": ""}
        return {"ok": True, "status": 200,
                "json": {"status_code": "FINISHED", "status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED."}, "error": ""}

    M._http = FakeHTTP(h_wait)
    w = M._wait_container("instagram", "icw", "ig-comma")
    ck(w.get("ok") is True and w.get("status") == "FINISHED" and wseq["n"] == 2,
       "_wait_container IG status_code 우선(설명 문장 무시 · 2회 폴링)")
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200,
                                               "json": {"status_code": "ERROR", "status": "ERROR: SOMETHING FAILED", "error_message": "bad image"}, "error": ""})
    w = M._wait_container("instagram", "ixe", "ig-comma")
    ck(w.get("ok") is False and w.get("status") == "ERROR" and "bad image" in str(w.get("error")), "_wait_container ERROR 즉시 실패")
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200,
                                               "json": {"status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED."}, "error": ""})
    w = M._wait_container("instagram", "isf", "ig-comma")
    ck(w.get("ok") is True and w.get("status") == "FINISHED", "_wait_container status 문장만 와도 콜론 앞 단어")
    wseq2 = {"n": 0}

    def h_wait2(i, m, u, p, d):
        wseq2["n"] += 1
        if wseq2["n"] == 1:
            return {"ok": True, "status": 200, "json": {"status": "in progress: still working"}, "error": ""}
        return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}

    M._http = FakeHTTP(h_wait2)
    w = M._wait_container("instagram", "isn", "ig-comma")
    ck(w.get("ok") is True and wseq2["n"] == 2, "_wait_container status 문장만 와도 콜론 앞 단어(IN_PROGRESS→FINISHED)")
    M._http = orig_http

    # ---------------------------------------------------------------- 5) Threads 토큰 자동 연장
    reset_state()
    now0 = datetime(2027, 2, 14, 9, 0, tzinfo=KST)   # 만료(2027-02-23) - 10일 = 2027-02-13 08:04 → 도래
    fh = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200,
                                         "json": {"access_token": "new-comma-token", "token_type": "bearer", "expires_in": 5183944},
                                         "error": ""})
    M._http = fh
    res = M.refresh_threads_token("comma", now=now0)
    ck(res.get("ok") and res.get("expires_in") == 5183944 and res.get("expires_at", "").startswith("2027-04-15"),
       "refresh_threads_token 성공·만료 60일 뒤")
    ck(fh.calls[0]["url"] == M.THREADS_REFRESH_URL and fh.calls[0]["params"].get("grant_type") == "th_refresh_token"
       and fh.calls[0]["params"].get("access_token") == "tok-comma", "refresh 요청 파라미터")
    ck(M.threads_token("comma") == "new-comma-token", "연장 토큰을 상태 파일에서 우선 사용")
    ck(M.threads_token("commafinds") == "tok-finds", "다른 계정 토큰은 그대로")
    saved = json.loads(M._state_path().read_text(encoding="utf-8"))
    ck(saved["threads"]["comma"]["access_token"] == "new-comma-token" and saved["threads"]["comma"].get("env_sig"),
       "상태 파일 저장 · env_sig")
    M._save_state(M._load_state())
    ck(M._state_path().with_name(M._state_path().name + ".bak").exists(), "상태 파일 .bak 백업")
    # .env 토큰 재발급 감지 → env 토큰 사용
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "reissued-token"
    ck(M.threads_token("comma") == "reissued-token", "env 재발급(지문 변경) 시 env 토큰 우선")
    ck(M._expiry_of("comma", M._load_state()) == datetime(2027, 2, 23, 8, 4, 28, tzinfo=KST), "재발급 후 만료는 env EXPIRES")
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-comma"
    reset_state()
    M._http = orig_http

    # 실패 → 계정별 1회 알림(같은 만료일에는 반복 안 함) · 만료 3일 전 재알림
    reset_state()
    replied = []
    mw_messages.insert_reply = lambda db, who, text, tid=None: (replied.append(text) or "m1")
    fh = FakeHTTP(lambda i, m, u, p, d: {"ok": False, "status": 400, "json": {}, "error": "Invalid OAuth access token"})
    M._http = fh
    db = FakeDB()
    ck(M.tick_token_refresh(db, datetime(2026, 12, 25, 9, 0, tzinfo=KST)) == 0 and len(fh.calls) == 0,
       "만료 10일 전 전에는 연장 안 함")
    n = M.tick_token_refresh(db, now0)
    ck(n == 0 and len(fh.calls) == 2 and any("토큰 자동 연장 실패" in t and "comma.seat" in t for t in replied),
       "만료 도래 → 두 계정 연장 시도·실패 알림")
    ck(str(M._load_state().get("last_attempt_date")) == "2027-02-14", "시도 날짜 기록(하루 1회)")
    cnt = len(fh.calls)
    ck(M.tick_token_refresh(db, now0 + timedelta(hours=5)) == 0 and len(fh.calls) == cnt, "같은 날 재시도 없음")
    M.tick_token_refresh(db, now0 + timedelta(days=1))
    ck(len([t for t in replied if "comma.seat" in t and "자동 연장 실패" in t]) == 1, "같은 만료일 실패 알림 1회만")
    ck(fh.calls[0]["url"] == M.THREADS_REFRESH_URL, "refresh URL")
    # 만료 3일 전 → 임박 재알림 1회
    replied.clear()
    M.tick_token_refresh(db, datetime(2027, 2, 21, 9, 0, tzinfo=KST))
    ck(any("만료 임박" in t and "comma.seat" in t for t in replied), "만료 3일 전 임박 재알림")
    replied.clear()
    M.tick_token_refresh(db, datetime(2027, 2, 21, 13, 0, tzinfo=KST))
    ck(not any("만료 임박" in t for t in replied), "임박 알림은 만료일마다 1회")
    M._http = orig_http

    # 토큰 없음 → 알림 없이 건너뜀
    reset_state()
    replied.clear()
    for k in ("THREADS_TOKEN_COMMA_SEAT", "THREADS_TOKEN_ALZZAJIKGU", "THREADS_TOKEN_COMMA_SEAT_EXPIRES", "THREADS_TOKEN_ALZZAJIKGU_EXPIRES"):
        os.environ.pop(k, None)
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200, "json": {}, "error": ""})
    ck(M.tick_token_refresh(FakeDB(), now0) == 0 and len(replied) == 0, "토큰 없음 → 알림 없이 건너뜀")
    M._http = orig_http
    reset_state()

    # 만료일을 모를 때(env EXPIRES 없음 · 상태 파일 없음) → debug_token 으로 조회해 상태 파일에 기록
    for k in ("THREADS_TOKEN_COMMA_SEAT_EXPIRES", "THREADS_TOKEN_ALZZAJIKGU_EXPIRES"):
        os.environ.pop(k, None)
    probe_exp = int(datetime(2027, 2, 23, 8, 4, 28, tzinfo=KST).timestamp())
    fh = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200,
                                         "json": {"data": {"is_valid": True, "expires_at": probe_exp, "scopes": ["threads_content_publish"]}},
                                         "error": ""})
    M._http = fh
    ck(M.tick_token_refresh(FakeDB(), datetime(2026, 12, 25, 9, 0, tzinfo=KST)) == 0 and any(u["url"].endswith("/debug_token") for u in fh.calls),
       "만료일 모르면 debug_token 조회(연장 전)")
    st = M._load_state()
    ck(st["threads"]["comma"]["expires_at"].startswith("2027-02-23") and st["threads"]["commafinds"]["expires_at"].startswith("2027-02-23"),
       "debug_token 만료를 상태 파일에 기록")
    ck(any(c["params"].get("input_token") == "tok-comma" for c in fh.calls), "debug_token 입력 토큰")
    n_probe = len(fh.calls)
    M.tick_token_refresh(FakeDB(), datetime(2026, 12, 25, 9, 10, tzinfo=KST))
    ck(len(fh.calls) == n_probe, "debug_token 만료는 상태 파일에서 재사용(매 tick 재조회 없음)")
    # 무효 토큰 → 알림
    reset_state()
    for k in ("THREADS_TOKEN_COMMA_SEAT_EXPIRES", "THREADS_TOKEN_ALZZAJIKGU_EXPIRES"):
        os.environ.pop(k, None)
    replied.clear()
    mw_messages.insert_reply = lambda db, who, text, tid=None: (replied.append(text) or "m1")
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": True, "status": 200, "json": {"data": {"is_valid": False}}, "error": ""})
    M.tick_token_refresh(FakeDB(), datetime(2026, 12, 25, 9, 0, tzinfo=KST))
    ck(any("토큰 무효" in t for t in replied), "무효 토큰 알림")
    M._http = orig_http
    reset_state()
    mw_messages.insert_reply = orig_insert_reply

    # ---------------------------------------------------------------- 6) 오늘의 한 장 캡션·이미지
    reset_state()
    row_cn = {"id": "b30f6a82-9f43-4c2c-987f-da6137345733", "title": "2027년 복권제도, 이렇게 바뀐다", "slot_key": "ct-x",
              "upload_video_id": "vid123", "meta": {"cardnews_prepared": {
                  "title": "2027년 복권제도, 이렇게 바뀐다", "caption": "준비된 캡션 그대로",
                  "cover": {"title": "복권 확 바뀐다", "sub": "부제"},
                  "summary": ["전자복권 7종 종료", "9월 새 복권", "인터넷 로또 수령"],
                  "sources": [{"name": "강릉뉴스", "date": "2026-12-24"}]}}}
    ck(M.cardnews_caption(row_cn) == "준비된 캡션 그대로", "caption 필드 우선")
    row_cn2 = json.loads(json.dumps(row_cn))
    row_cn2["meta"]["cardnews_prepared"].pop("caption")
    cap = M.cardnews_caption(row_cn2)
    ck("복권 확 바뀐다" in cap and "전자복권 7종 종료" in cap and "출처: 강릉뉴스" in cap and "#오늘의한장" in cap
       and len(cap) <= M.THREADS_TEXT_LIMIT, "caption 폴백 조립(제목·요약·출처·해시태그)")
    from mw_channel_config import CHANNEL_CONFIG
    ck(CHANNEL_CONFIG.get("gakkeum", {}).get("hashtags") == ["#오늘의한장", "#카드뉴스", "#뉴스요약", "#생활정보"],
       "gakkeum 해시태그 설정 키 고정")
    # 요약이 길어 500자를 넘으면 요약부터 줄이고 출처·해시태그는 남긴다
    row_long = json.loads(json.dumps(row_cn2))
    row_long["meta"]["cardnews_prepared"]["summary"] = ["가" * 180, "나" * 180, "다" * 180]
    cap_long = M.cardnews_caption(row_long)
    ck(len(cap_long) <= 500 and "출처: 강릉뉴스" in cap_long and "#생활정보" in cap_long and cap_long.count("가" * 180) == 1,
       "caption 500자 맞춤 — 요약 뒤에서 줄이고 출처·해시태그 보존")
    ck(len(M.cardnews_caption({"meta": {"cardnews_prepared": {"caption": "라" * 700}}})) <= 500, "caption 필드 500자 절단")
    cap_ht = M.cardnews_caption({"meta": {"cardnews_prepared": {"caption": ("마" * 600) + "\n\n#오늘의한장 #카드뉴스"}}})
    ck(len(cap_ht) <= 500 and cap_ht.endswith("#오늘의한장 #카드뉴스"), "뮤즈 caption 500자 초과 — 끝줄 해시태그 보존")
    # 2026-12-25 CA — 뮤즈 caption 계약 {first, body, hashtags} dict 를 줄로 조립한다(dict 문자열 게시 금지)
    row_dict = json.loads(json.dumps(row_cn))
    row_dict["meta"]["cardnews_prepared"]["caption"] = {
        "first": "2027년 복권제도가 크게 달라져요.",
        "body": "전자복권 7종이 끝나고 9월부터 새 복권이 나와요.",
        "hashtags": ["#오늘의한장", "#카드뉴스", "#복권제도"],
    }
    cap_dict = M.cardnews_caption(row_dict)
    ck(cap_dict == "2027년 복권제도가 크게 달라져요.\n\n전자복권 7종이 끝나고 9월부터 새 복권이 나와요.\n\n#오늘의한장 #카드뉴스 #복권제도",
       "caption dict → first·body·hashtags 줄 조립")
    ck("{" not in cap_dict and "'first'" not in cap_dict and len(cap_dict) <= 500, "caption dict 문자열 노출 0")
    row_dict_long = json.loads(json.dumps(row_dict))
    row_dict_long["meta"]["cardnews_prepared"]["caption"] = {
        "first": "복권 제도가 바뀝니다.",
        "body": "\n".join("가" * 60 for _ in range(12)),
        "hashtags": ["#오늘의한장", "#카드뉴스"],
    }
    cap_dict_long = M.cardnews_caption(row_dict_long)
    ck(len(cap_dict_long) <= 500 and cap_dict_long.endswith("#오늘의한장 #카드뉴스")
       and cap_dict_long.startswith("복권 제도가 바뀝니다.\n\n"), "caption dict 500자 맞춤 — 해시태그 줄 보존")
    row_dict_empty = json.loads(json.dumps(row_dict))
    row_dict_empty["meta"]["cardnews_prepared"]["caption"] = {"first": "첫 줄", "body": "본문", "hashtags": []}
    ck(M.cardnews_caption(row_dict_empty) == "첫 줄\n\n본문", "caption dict 해시태그 없이 조립")

    asset = Path(os.environ["LAB_VIDEO_ROOT"]) / "03_assets" / row_cn["id"]
    asset.mkdir(parents=True, exist_ok=True)
    for i in range(1, 8):
        (asset / f"life_card_{i:02d}.jpg").write_bytes(b"\xff\xd8\xff" + b"0" * 300)
    files = M.cardnews_image_files(row_cn["id"])
    ck(len(files) == 7 and files[0].name == "life_card_01.jpg" and files[6].name == "life_card_07.jpg", "life_card 01~07 7장 인식")
    (asset / "life_card_08.jpg").write_bytes(b"\xff\xd8\xff" + b"0" * 300)
    ck(len(M.cardnews_image_files(row_cn["id"])) == 7, "8장째(08)는 무시 — 정확히 01~07")
    (asset / "life_card_04.jpg").unlink()
    ck(M.cardnews_image_files(row_cn["id"]) == [], "6장이면 빈 목록(부분 게시 금지)")
    (asset / "life_card_04.jpg").write_bytes(b"\xff\xd8\xff" + b"0" * 300)
    scene_only = Path(os.environ["LAB_VIDEO_ROOT"]) / "03_assets" / "sceneonly"
    scene_only.mkdir(parents=True, exist_ok=True)
    for i in range(1, 8):
        (scene_only / f"scene_{i:02d}.jpg").write_bytes(b"\xff\xd8\xff" + b"0" * 300)
    ck(M.cardnews_image_files("sceneonly") == [], "scene_* fallback 없음")

    uploads = []

    def fake_upload(vid):
        uploads.append(vid)
        return list(IMGS) if vid == row_cn["id"] else []

    M.upload_cardnews_images = fake_upload
    ck(M.upload_cardnews_images(row_cn["id"]) == IMGS and M.upload_cardnews_images("other") == [], "업로드 자리 확인")

    # ---------------------------------------------------------------- 7) 카드뉴스 캐러셀 tick
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_CAROUSEL_ENABLED"] = "1"
    mrow = {"id": row_cn["id"], "channel": "gakkeum", "title": row_cn["title"], "slot_key": "ct-x",
            "upload_video_id": "vid123", "upload_url": "https://youtube.com/shorts/x",
            "meta": {"cardnews_prepared": row_cn["meta"]["cardnews_prepared"], "pinned_due_at": "2027-02-14T08:00:00Z"}}
    db = FakeDB(rows=[mrow])
    replied = []
    mw_messages.insert_reply = lambda db, who, text, tid=None: (replied.append(text) or "m1")
    fh = FakeHTTP(lambda i, m, u, p, d: {"ok": False, "status": 500, "json": {}, "error": "unexpected"})
    M._http = fh
    ck(M.tick_cardnews_carousel(db, datetime(2027, 2, 14, 7, 50, tzinfo=KST)) == 0 and len(fh.calls) == 0,
       "게시 기한 전에는 게시 안 함")
    ck(not any("returning id::text as id" in s for s in db.sqls), "기한 전에는 점유(claim)도 안 함")

    # 기한 뒤 24시간 창 초과 → expired 로만 표시(게시 안 함)
    db_exp = FakeDB(rows=[mrow])
    ck(M.tick_cardnews_carousel(db_exp, datetime(2027, 2, 15, 17, 5, tzinfo=KST)) == 0 and len(fh.calls) == 0
       and any(p.get("sns_carousel_status") == "expired" for p in patches(db_exp)), "기한 +24시간 초과 → expired(게시 안 함)")
    ck(any("interval '24 hours'" in s for s in db_exp.sqls), "만료 정리 SQL 실행")

    # next_at(백오프) 이전에는 시도 안 함
    mrow_next = json.loads(json.dumps(mrow))
    mrow_next["meta"].update({"sns_carousel_next_at": "2027-02-14T17:20:00+09:00", "sns_carousel_attempts": 1})
    db_next = FakeDB(rows=[mrow_next])
    ck(M.tick_cardnews_carousel(db_next, datetime(2027, 2, 14, 17, 10, tzinfo=KST)) == 0 and len(fh.calls) == 0
       and not any("returning id::text as id" in s for s in db_next.sqls), "next_at 전에는 점유·시도 없음")

    # 점유(claim) 실패(다른 처리 중) → 아무 것도 안 함
    db_claim = FakeDB(rows=[mrow], claim_ok=False)
    ck(M.tick_cardnews_carousel(db_claim, datetime(2027, 2, 14, 17, 5, tzinfo=KST)) == 0 and len(fh.calls) == 0,
       "점유 실패 → 게시 안 함")
    ck(any("sns_carousel_claim_at" in s and "returning id::text as id" in s for s in db_claim.sqls), "점유 SQL(상태 ''/failed → posting)")

    # stale 점유(15분 넘은 posting) → attempts 1 소모 · 백오프 · 3회면 중단 알림
    replied.clear()
    stale_row = {"id": "22222222-3333-4444-5555-666666666666", "title": "오늘의 한 장 테스트",
                 "meta": {"sns_carousel_status": "posting", "sns_carousel_claim_at": "2027-02-14T16:30:00+09:00",
                          "sns_carousel_attempts": 0}}
    db_st = FakeDB(rows=[], stale_rows=[stale_row])
    fh_before = len(fh.calls)
    n = M.tick_cardnews_carousel(db_st, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    pst = [p for p in patches(db_st) if p.get("sns_carousel_error") == "stale_claim"]
    ck(n == 0 and len(pst) == 1 and pst[0].get("sns_carousel_attempts") == 1
       and pst[0].get("sns_carousel_next_at", "").startswith("2027-02-14T17:10")
       and pst[0].get("sns_carousel_claim_at") is None, "stale 점유 해제 → attempts 1 · +5분 대기")
    ck(len(fh.calls) == fh_before, "stale 해제만으로 게시 호출은 없다")
    stale_row2 = json.loads(json.dumps(stale_row))
    stale_row2["meta"]["sns_carousel_attempts"] = 2
    replied.clear()
    db_st2 = FakeDB(rows=[], stale_rows=[stale_row2])
    M.tick_cardnews_carousel(db_st2, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    pst2 = [p for p in patches(db_st2) if p.get("sns_carousel_error") == "stale_claim"]
    ck(len(pst2) == 1 and pst2[0].get("sns_carousel_attempts") == 3 and pst2[0].get("sns_carousel_next_at") is None
       and any("3회 풀려" in t for t in replied), "stale 해제로 attempts 3 도달 → next_at 없음 · 중단 알림")

    # 조회 뒤 상태가 바뀐 행(posted 등)은 건드리지 않는다 · 중단 알림은 해제가 성공한 뒤에만
    stale_row3 = json.loads(json.dumps(stale_row))
    stale_row3["meta"]["sns_carousel_attempts"] = 2
    replied.clear()
    db_st3 = FakeDB(rows=[], stale_rows=[stale_row3], stale_ok=False)
    n = M.tick_cardnews_carousel(db_st3, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    ck(n == 0 and not replied
       and any("sns_carousel_claim_at','') =" in x and "coalesce(meta->>'sns_carousel_status','') = 'posting'" in x for x in db_st3.sqls),
       "상태 바뀐 stale 행 무시(조건부 UPDATE) · 중단 알림 없음")
    ck(not any("insert into public.sns_logs" in x for x in db_st3.sqls), "상태 바뀐 stale 행은 기록도 없음")

    # 정상 게시: claim → 포스팅 → posted · sns_logs daily 2행(@comma.seat · @alzzajikgu)
    ph = {"n": 0}

    def h_ok(i, method, url, params, data):
        # 2026-12-25 AZ — 계정 구분: @alzzajikgu(29353970524301985 · 17841455884859740) / @comma.seat(나머지)
        finds = url.endswith("finds") or "29353970524301985" in url or "17841455884859740" in url
        tag = "finds" if finds else "seat"
        if url.startswith(M.THREADS_API):
            if method == "POST" and data.get("media_type") == "IMAGE":
                ph["n"] += 1
                return {"ok": True, "status": 200, "json": {"id": f"ti{tag}{ph['n']}"}, "error": ""}
            if method == "GET" and re.match(r".*/ti(?:finds|seat)\d+$", url):
                return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
            if method == "POST" and data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": f"tp{tag}"}, "error": ""}
            if method == "GET" and re.search(r"/tp(?:finds|seat)$", url):
                return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
            if method == "POST" and url.endswith("/threads_publish"):
                return {"ok": True, "status": 200, "json": {"id": f"tm{tag}"}, "error": ""}
            if method == "GET" and re.search(r"/tm(?:finds|seat)$", url):
                link = "https://www.threads.com/@alzzajikgu/post/AZ1" if finds else "https://www.threads.com/@comma.seat/post/T1"
                return {"ok": True, "status": 200, "json": {"permalink": link}, "error": ""}
        if url.startswith(M.GRAPH_API):
            if method == "POST" and data.get("is_carousel_item") == "true":
                ph["n"] += 1
                return {"ok": True, "status": 200, "json": {"id": f"ii{tag}{ph['n']}"}, "error": ""}
            if method == "POST" and data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": f"ip{tag}"}, "error": ""}
            if method == "GET" and re.search(r"/ip(?:finds|seat)$", url):
                return {"ok": True, "status": 200,
                        "json": {"status_code": "FINISHED", "status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED."}, "error": ""}
            if method == "POST" and url.endswith("/media_publish"):
                return {"ok": True, "status": 200, "json": {"id": f"im{tag}"}, "error": ""}
            if method == "GET" and re.search(r"/im(?:finds|seat)$", url):
                link = "https://www.instagram.com/p/AZIG1/" if finds else "https://www.instagram.com/p/IG1/"
                return {"ok": True, "status": 200, "json": {"permalink": link}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh = FakeHTTP(h_ok)
    M._http = fh
    db_ok = FakeDB(rows=[mrow])
    n = M.tick_cardnews_carousel(db_ok, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    ps = patches(db_ok)
    final = [p for p in ps if p.get("sns_carousel_status") == "posted"]
    ck(n == 1 and len(final) == 1 and final[0].get("sns_carousel_attempts") == 1, "정상 게시 → posted")
    log_sql = [s for s in db_ok.sqls if "insert into public.sns_logs" in s]
    ck(len(log_sql) == 2 and "'gakkeum'" in log_sql[0] and "'commafinds'" in log_sql[1]
       and "'daily'" in log_sql[0] and "'instagram'" in log_sql[0] and "'routine'" in log_sql[0]
       and "'threads'" not in log_sql[0] and "'threads'" not in log_sql[1]
       and "https://www.instagram.com/p/IG1/" in log_sql[0]
       and "post' ->" not in log_sql[0].replace("", "")
       and "https://www.instagram.com/p/AZIG1/" in log_sql[1],
       "sns_logs daily 2행(platform=instagram) — @comma.seat(gakkeum)·@alzzajikgu(commafinds) 각 1행")
    ck(any(p.get("sns_carousel_instagram", {}).get("ok") for p in ps)
       and not any(p.get("sns_carousel_threads") for p in ps),
       "Instagram 성공 직후 진행 저장 · Threads 진행 저장 없음")
    ck(any(p.get("sns_carousel_instagram_finds", {}).get("ok") for p in ps)
       and not any(p.get("sns_carousel_threads_finds") for p in ps),
       "@alzzajikgu Instagram 성공 직후 진행 저장(instagram_finds) · threads_finds 없음")
    # 2026-12-31 GK — 오늘의 한 장 Threads 게시 안 함: THREADS_API 호출 0
    ck(not any(c["url"].startswith(M.THREADS_API) for c in fh.calls), "오늘의 한 장 Threads 호출 0")
    # 2026-12-25 AZ — @alzzajikgu 도 같은 7장 · 그 계정 ID·토큰으로 호출
    az_ig = [c for c in fh.calls if c["url"].startswith(M.GRAPH_API)
             and ("17841455884859740" in c["url"] or c["url"].endswith("finds"))]
    _tok = lambda c: c["data"].get("access_token") or c["params"].get("access_token") or ""
    ck(len([c for c in az_ig if c["data"].get("is_carousel_item") == "true"]) == 7
       and all(_tok(c) == "ig-finds" for c in az_ig)
       and any(c["url"].endswith("/17841455884859740/media") and c["data"].get("media_type") == "CAROUSEL" for c in az_ig),
       "@alzzajikgu Instagram 캐러셀 7장 · INSTAGRAM_TOKEN_ALZZAJIKGU · 계정 17841455884859740")
    ck(any(p.get("sns_carousel", {}).get("threads_finds", {}).get("skipped") == "threads_off" for p in ps)
       and any(p.get("sns_carousel", {}).get("threads", {}).get("skipped") == "threads_off" for p in ps)
       and any(p.get("sns_carousel", {}).get("instagram_finds", {}).get("ok") for p in ps),
       "sns_carousel 요약 — Threads 2건 skipped(threads_off) · @alzzajikgu Instagram ok")
    ck(M._progress({"sns_carousel_threads_finds": {"ok": True}, "sns_carousel_instagram_finds": {"ok": True}})
       .get("threads_finds", {}).get("ok") is True and M._progress({}).get("instagram_finds") == {},
       "_progress @alzzajikgu 성공분 이어받기")
    ck(any(p.get("sns_carousel_caption") for p in ps) and any(p.get("sns_carousel_images") for p in ps), "캡션·이미지 URL 저장")
    # sns_logs 멱등 — 이미 기록이 있으면 다시 넣지 않는다
    db_dup = FakeDB(rows=[mrow], log_exists=True)
    ck(M.tick_cardnews_carousel(db_dup, datetime(2027, 2, 14, 17, 6, tzinfo=KST)) == 1
       and not any("insert into public.sns_logs" in s for s in db_dup.sqls), "sns_logs 멱등(기존 기록 있으면 insert 안 함)")

    # 1 tick 1건 — 후보가 2건이어도 첫 1건만 게시
    mrow_b = json.loads(json.dumps(mrow))
    mrow_b["id"] = "11111111-2222-3333-4444-555555555555"
    fh = FakeHTTP(h_ok)
    M._http = fh
    db_two = FakeDB(rows=[mrow, mrow_b])
    ck(M.tick_cardnews_carousel(db_two, datetime(2027, 2, 14, 17, 5, tzinfo=KST)) == 1
       and sum(1 for s in db_two.sqls if "sns_carousel_claim_at" in s and "returning" in s) == 1,
       "1 tick 1건(후보 2건이어도 점유 1회)")
    ck("limit 1" in M.CAROUSEL_CANDIDATE_SQL and "due_at asc" in M.CAROUSEL_CANDIDATE_SQL, "후보 SQL due_at 정렬 · limit 1")
    ck("between now() - interval '24 hours' and now()" in M.CAROUSEL_CANDIDATE_SQL
       and "sns_carousel_next_at" in M.CAROUSEL_CANDIDATE_SQL, "후보 SQL 24시간 창·next_at")

    # 부분 성공(Threads ok · Instagram 실패) → Threads 성공분 저장 → 2회차엔 Instagram 만 재시도
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_CAROUSEL_ENABLED"] = "1"

    def h_partial(i, method, url, params, data):
        if url.startswith(M.THREADS_API):
            if method == "POST" and data.get("media_type") == "IMAGE":
                return {"ok": True, "status": 200, "json": {"id": "ti"}, "error": ""}
            if method == "GET" and url.endswith("/ti"):
                return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
            if method == "POST" and data.get("media_type") == "CAROUSEL":
                return {"ok": True, "status": 200, "json": {"id": "tp"}, "error": ""}
            if method == "GET" and url.endswith("/tp"):
                return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
            if method == "POST" and url.endswith("/threads_publish"):
                return {"ok": True, "status": 200, "json": {"id": "tm"}, "error": ""}
            if method == "GET" and url.endswith("/tm"):
                return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/T1"}, "error": ""}
        if url.startswith(M.GRAPH_API):
            return {"ok": False, "status": 400, "json": {}, "error": "instagram down"}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected"}

    fh_partial = FakeHTTP(h_partial)
    M._http = fh_partial
    db_p = FakeDB(rows=[mrow])
    n = M.tick_cardnews_carousel(db_p, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    ps = patches(db_p)
    fail1 = [p for p in ps if p.get("sns_carousel_status") == "failed"]
    ck(n == 0 and len(fail1) == 1 and fail1[0].get("sns_carousel_attempts") == 1
       and fail1[0].get("sns_carousel_next_at", "").startswith("2027-02-14T17:10"), "실패 → attempts 1 · 5분 뒤 재시도(next_at)")
    ck(not any(c["url"].startswith(M.THREADS_API) for c in fh_partial.calls), "실패 때도 Threads 호출 0")
    ck(not any(p.get("sns_carousel_threads") for p in ps) and not any(p.get("sns_carousel_threads_finds") for p in ps),
       "실패 패치에도 Threads 진행 저장 없음")
    ck(not any("insert into public.sns_logs" in s for s in db_p.sqls), "실패 시 sns_logs 기록 안 함")
    mrow2 = json.loads(json.dumps(mrow))
    for p in ps:
        mrow2["meta"].update(p)
    mrow2["meta"]["sns_carousel_next_at"] = "2027-02-14T17:10:00+09:00"
    fh2 = FakeHTTP(lambda i, m, u, p_, d: (
        {"ok": False, "status": 500, "json": {}, "error": "threads should be reused"} if u.startswith(M.THREADS_API) else
        ({"ok": True, "status": 200, "json": {"id": "ii"}, "error": ""} if m == "POST" and d.get("is_carousel_item") == "true" else
         {"ok": True, "status": 200, "json": {"id": "ip"}, "error": ""} if m == "POST" and d.get("media_type") == "CAROUSEL" else
         {"ok": True, "status": 200, "json": {"status_code": "FINISHED", "status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED."}, "error": ""} if m == "GET" and u.endswith("/ip") else
         {"ok": True, "status": 200, "json": {"id": "im"}, "error": ""} if m == "POST" and u.endswith("/media_publish") else
         {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/p/IG1/"}, "error": ""})))
    M._http = fh2
    db_p2 = FakeDB(rows=[mrow2])
    n = M.tick_cardnews_carousel(db_p2, datetime(2027, 2, 14, 17, 12, tzinfo=KST))
    ck(n == 1 and any(p.get("sns_carousel_status") == "posted" for p in patches(db_p2)), "2회차 Instagram 재시도 성공 → posted")
    ck(not any(c["url"].startswith(M.THREADS_API) for c in fh2.calls), "2회차 Threads 는 다시 만들지 않는다(성공분 재사용)")
    ck(sum(1 for c in fh2.calls if "17841455884859740" in c["url"] and c["data"].get("is_carousel_item") == "true") == 7
       and all((c["data"].get("access_token") or c["params"].get("access_token") or "") == "ig-finds"
               for c in fh2.calls if "17841455884859740" in c["url"]),
       "2회차 @alzzajikgu Instagram 7장 재시도(계정 토큰)")

    # 준비 안 됨(토큰 없음) → 시도 횟수 미소모 · 30분 뒤 · 알림 하루 1회
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_CAROUSEL_ENABLED"] = "1"
    os.environ.pop("THREADS_TOKEN_COMMA_SEAT", None)
    os.environ.pop("INSTAGRAM_TOKEN_COMMA_SEAT", None)
    os.environ.pop("THREADS_TOKEN_ALZZAJIKGU", None)
    os.environ.pop("INSTAGRAM_TOKEN_ALZZAJIKGU", None)
    replied.clear()
    mw_messages.insert_reply = lambda db, who, text, tid=None: (replied.append(text) or "m1")
    fh = FakeHTTP(lambda i, m, u, p_, d: {"ok": False, "status": 500, "json": {}, "error": "should not call"})
    M._http = fh
    db_nr = FakeDB(rows=[mrow])
    n = M.tick_cardnews_carousel(db_nr, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    ps = patches(db_nr)
    ck(n == 0 and len(fh.calls) == 0 and not any("sns_carousel_attempts" in p for p in ps)
       and any(p.get("sns_carousel_next_at", "").startswith("2027-02-14T17:35") for p in ps), "준비 안 됨 → attempts 미소모 · 30분 뒤")
    ck(len(replied) == 1 and "준비 안 됨" in replied[0], "준비 안 됨 알림 1회")
    mrow_nr = json.loads(json.dumps(mrow))
    for p in ps:
        mrow_nr["meta"].update(p)
    mrow_nr["meta"]["sns_carousel_next_at"] = "2027-02-14T17:35:00+09:00"
    db_nr2 = FakeDB(rows=[mrow_nr])
    M.tick_cardnews_carousel(db_nr2, datetime(2027, 2, 14, 17, 36, tzinfo=KST))
    ck(len(replied) == 1, "같은 날 준비 안 됨 알림 반복 안 함")
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-comma"
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"
    os.environ["THREADS_TOKEN_ALZZAJIKGU"] = "tok-finds"
    os.environ["INSTAGRAM_TOKEN_ALZZAJIKGU"] = "ig-finds"

    # 3회 실패 → 알림 · next_at 없음
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_CAROUSEL_ENABLED"] = "1"
    mrow3 = {"id": row_cn["id"], "channel": "gakkeum", "title": row_cn["title"], "slot_key": "ct-x",
             "upload_video_id": "vid123", "upload_url": "",
             "meta": {"cardnews_prepared": row_cn["meta"]["cardnews_prepared"],
                      "pinned_due_at": "2027-02-14T08:00:00Z", "sns_carousel_attempts": 2,
                      "sns_carousel_next_at": "2027-02-14T17:00:00+09:00"}}
    replied.clear()
    M._http = FakeHTTP(lambda i, m, u, p_, d: {"ok": False, "status": 500, "json": {}, "error": "all down"})
    db3 = FakeDB(rows=[mrow3])
    n = M.tick_cardnews_carousel(db3, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    f3 = [p for p in patches(db3) if p.get("sns_carousel_status") == "failed"]
    ck(n == 0 and f3 and f3[0].get("sns_carousel_attempts") == 3 and f3[0].get("sns_carousel_next_at") is None,
       "3회 실패 → attempts 3 · next_at 없음")
    ck(any("3회 시도 후 중단" in t for t in replied), "3회 실패 → 알림")

    # 캐러셀 꺼짐 → DB 조회 자체를 하지 않는다
    os.environ.pop("SNS_CAROUSEL_ENABLED", None)
    db4 = FakeDB(rows=[mrow])
    ck(M.tick_cardnews_carousel(db4, datetime(2027, 2, 14, 17, 5, tzinfo=KST)) == 0 and db4.sqls == [], "캐러셀 꺼짐 → 조회 0")
    ck(M.tick(FakeDB(), datetime(2026, 12, 25, 9, 0, tzinfo=KST)) == {"carousels": 0, "reels": 0, "cardnews_reels": 0}, "tick 반환")
    M._http = orig_http
    mw_messages.insert_reply = orig_insert_reply

    # ---------------------------------------------------------------- 8) 쇼핑 2채널 Instagram 릴스 (2026-12-26 IR)
    reset_state()
    ck(M.reels_enabled() is False, "릴스 기본 꺼짐")
    os.environ["SNS_REELS_ENABLED"] = "1"
    ck(M.reels_enabled() is False, "릴스 — SNS_PUBLISH_MODE=api 없으면 꺼짐(fail-closed)")
    os.environ["SNS_PUBLISH_MODE"] = "api"
    ck(M.reels_enabled() is True, "릴스 — api + SNS_REELS_ENABLED=1 켜짐")
    os.environ["SNS_REELS_ENABLED"] = "0"
    ck(M.reels_enabled() is False, "릴스 — SNS_REELS_ENABLED=0 꺼짐")
    os.environ["SNS_REELS_ENABLED"] = "1"

    # 캡션 — 대가성 문구(맨 첫 줄 · 더보기 전) + 제목 + 프로필 허브 안내 + 해시태그 ≤3 (2026-12-29 TF: 첫 줄 이동)
    cap_c = M.reels_caption({"channel": "comma", "title": "브리타 필터 3개 21,200원"})
    ck(cap_c.startswith("※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.") and "프로필 허브" in cap_c
       and "브리타 필터 3개 21,200원" in cap_c
       and "알리익스프레스" not in cap_c, "릴스 캡션 comma — 첫 줄 대가성 고지·제목·프로필 허브")
    ck(cap_c.index("수수료를 받습니다") < cap_c.index("브리타 필터") < cap_c.index("프로필 허브") < cap_c.index("#쉼표의자리")
       and cap_c.split("\n\n")[0].startswith("※"), "릴스 캡션 순서 — 대가성 고지 → 제목 → 프로필 허브 → 해시태그")
    ck(cap_c[-1] != "다" and not cap_c.rstrip().endswith("수수료를 받습니다."), "릴스 캡션 — 대가성 고지가 맨 끝이 아니다(12-26 회귀 복구)")
    ck(cap_c.count("#") == 3 and "#쉼표의자리" in cap_c, "릴스 캡션 해시태그 3개 상한")
    ck("life.market" not in cap_c and "인포크" not in cap_c and "inpock" not in cap_c, "릴스 캡션 인포크·life.market 금지")
    cap_f = M.reels_caption({"channel": "commafinds", "title": "22,925원 UGREEN 블루투스 5.4 무선 마우스 Mouse"})
    ck("알리익스프레스 어필리에이트 활동의 일환으로 일정액의 수수료를 받습니다" in cap_f
       and "쿠팡 파트너스" not in cap_f and "#쉼표직구템" in cap_f, "릴스 캡션 commafinds — 알리 대가성 분기")
    ck(M.reels_caption({"channel": "comma", "title": "인포크 life.market 안내"}) == "", "릴스 캡션 — 금지 문구 들어가면 빈 문자열(차단)")
    ck(M.reels_caption({"channel": "comma", "title": ""}) == "", "릴스 캡션 — 제목 없으면 빈 문자열")

    # publish_instagram_reels — media_type=REELS · video_url · share_to_feed → status_code FINISHED → media_publish
    rl = {"calls": [], "poll": 0, "publish": {}}

    def h_reels(i, method, url, params, data):
        if method == "POST" and url.endswith("/17841413013742203/media"):
            rl["calls"].append(dict(data))
            return {"ok": True, "status": 200, "json": {"id": "rc1"}, "error": ""}
        if method == "GET" and url.endswith("/rc1"):
            rl["poll"] += 1
            if rl["poll"] == 1:
                return {"ok": True, "status": 200, "json": {"status_code": "IN_PROGRESS", "status": "IN PROGRESS: MEDIA IS BEING PROCESSED."}, "error": ""}
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED", "status": "FINISHED: MEDIA HAS BEEN UPLOADED AND IT IS READY TO BE PUBLISHED."}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            rl["publish"] = dict(data)
            return {"ok": True, "status": 200, "json": {"id": "rm1"}, "error": ""}
        if method == "GET" and url.endswith("/rm1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/reel/RX1/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh = FakeHTTP(h_reels)
    M._http = fh
    r = M.publish_instagram_reels("comma", "캡션 본문", "https://x.supabase.co/v.mp4", content_type="product")
    ck(r.get("ok") is True and r.get("media_id") == "rm1" and r.get("url") == "https://www.instagram.com/reel/RX1/",
       "릴스 게시 — media_id·permalink")
    ck(rl["calls"] and rl["calls"][0].get("media_type") == "REELS" and rl["calls"][0].get("video_url") == "https://x.supabase.co/v.mp4"
       and rl["calls"][0].get("share_to_feed") == "true" and rl["calls"][0].get("caption") == "캡션 본문"
       and rl["publish"].get("creation_id") == "rc1" and rl["calls"][0].get("access_token") == "ig-comma",
       "릴스 컨테이너 REELS·video_url·caption·share_to_feed → media_publish(@comma.seat)")
    ck(rl["poll"] == 2, "릴스 — status_code IN_PROGRESS→FINISHED 폴링")

    seen = {}

    def h_finds(i, method, url, params, data):
        if method == "POST" and url.endswith("/media"):
            seen["url"] = url
            seen["tok"] = data.get("access_token")
            return {"ok": True, "status": 200, "json": {"id": "fc1"}, "error": ""}
        if method == "GET" and url.endswith("/fc1"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/media_publish"):
            return {"ok": True, "status": 200, "json": {"id": "fm1"}, "error": ""}
        if method == "GET" and url.endswith("/fm1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/reel/F1/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_finds)
    rf = M.publish_instagram_reels("commafinds", "캡션", "https://x.supabase.co/f.mp4", content_type="product")
    ck(rf.get("ok") is True and "17841455884859740" in seen["url"] and seen["tok"] == "ig-finds",
       "릴스 — @alzzajikgu 계정(17841455884859740)·토큰(ig-finds)")

    # ERROR 상태 → 실패 · video_url/캡션/토큰 없음 → blocked
    M._http = FakeHTTP(lambda i, m, u, p_, d: ({"ok": True, "status": 200, "json": {"id": "ec1"}, "error": ""} if m == "POST"
                       else {"ok": True, "status": 200, "json": {"status_code": "ERROR", "status": "ERROR: bad video"}, "error": ""}))
    r = M.publish_instagram_reels("comma", "캡션", "https://x.supabase.co/v.mp4", content_type="product")
    ck(r.get("ok") is False and "ERROR" in str(r.get("error")), "릴스 — status_code ERROR 실패")
    r = M.publish_instagram_reels("comma", "캡션", "", content_type="product")
    ck(r.get("ok") is False and r.get("blocked") == "missing_video_url", "릴스 — video_url 없음 blocked")
    r = M.publish_instagram_reels("comma", "", "https://x.supabase.co/v.mp4", content_type="product")
    ck(r.get("ok") is False and r.get("blocked") == "empty_caption", "릴스 — 캡션 없음 blocked")
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = ""
    r = M.publish_instagram_reels("comma", "캡션", "https://x.supabase.co/v.mp4", content_type="product")
    ck(r.get("ok") is False and r.get("blocked") == "missing_token" and r.get("error") == "INSTAGRAM_TOKEN_COMMA_SEAT",
       "릴스 — 토큰 없음 blocked")
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"
    M._http = orig_http

    # reels_since — (since, error) · 첫 가동 시각을 meta_reels.json 에 1회 기록 · env SNS_REELS_SINCE 우선 · 잘못되면 보류
    reset_state()
    since1, err1 = M.reels_since(datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ck(since1 == datetime(2027, 2, 14, 16, 5, tzinfo=KST) and err1 == ""
       and M._state_path().with_name("meta_reels.json").exists(), "릴스 since — 첫 가동 시각 기록")
    since2, err2 = M.reels_since(datetime(2027, 2, 15, 9, 0, tzinfo=KST))
    ck(since2 == since1 and err2 == "", "릴스 since — 두 번째 tick 도 첫 가동 시각 유지")
    os.environ["SNS_REELS_SINCE"] = "2027-02-01T00:00:00+09:00"
    ck(M.reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST)) == (datetime(2027, 2, 1, 0, 0, tzinfo=KST), ""),
       "릴스 since — env SNS_REELS_SINCE 우선")
    os.environ["SNS_REELS_SINCE"] = "not-a-date"
    sv, se = M.reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST))
    ck(sv is None and "SNS_REELS_SINCE" in se, "릴스 since — env 형식 오류면 (None, error) 보류(fail-closed)")
    os.environ.pop("SNS_REELS_SINCE", None)
    rp = M._state_path().with_name("meta_reels.json")
    rp.write_text("{broken", encoding="utf-8")
    sv, se = M.reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST))
    ck(sv is None and "깨짐" in se, "릴스 since — meta_reels.json 깨지면 (None, error) 보류")
    rp.write_text(json.dumps({}), encoding="utf-8")
    sv, se = M.reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST))
    ck(sv is None and "enabled_since" in se, "릴스 since — enabled_since 없으면 (None, error) 보류")
    rp.unlink()
    from unittest.mock import patch as _wpatch
    _PathCls = type(M._state_path())
    with _wpatch.object(_PathCls, "write_text", side_effect=OSError("disk full")):
        sv, se = M.reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST))
    ck(sv is None and "쓰기 실패" in se, "릴스 since — meta_reels.json 쓰기 실패면 (None, error) 보류(since 전진 금지)")
    ck("os.replace(tmp, path)" in inspect.getsource(M.reels_since)
       and "tmp = path.with_name(path.name + \".tmp\")" in inspect.getsource(M.reels_since),
       "릴스 since — meta_reels.json 은 임시 파일에 쓰고 os.replace 로 원자적 교체(동시 읽기 부분 JSON 방지)")
    sq = M.reels_candidate_sql(datetime(2027, 2, 1, 0, 0, tzinfo=KST))
    ck("upload_status = 'uploaded'" in sq and "channel in ('comma','commafinds')" in sq
       and "sns_reels_status" in sq and "uploaded_at >=" in sq and "interval '24 hours'" in sq
       and "as due_at" in sq, "릴스 후보 SQL — uploaded·미게시·24시간 창·since 컷오프")
    ck("uploaded_at >=" not in M.reels_candidate_sql(None), "릴스 후보 SQL — since 없으면 컷오프 없음")

    # 릴스 tick — 꺼짐이면 조회 0
    reset_state()
    db0 = FakeDB(reels_rows=[])
    ck(M.tick_instagram_reels(db0, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and db0.sqls == [],
       "릴스 꺼짐 → tick 조회 0")

    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_REELS_ENABLED"] = "1"
    rrow = {"id": "44444444-5555-4666-8777-888888888888", "channel": "comma", "title": "브리타 필터 3개 21,200원",
            "slot_key": "publish-1000", "upload_video_id": "YMgvpAd6rU4",
            "video_url": "https://x.supabase.co/storage/v1/object/public/mp4-reviews/a.mp4",
            "meta": {"publish_at_utc": "2027-02-14T07:00:00Z"}, "due_at": "2027-02-14T16:01:00+09:00"}
    replied = []
    mw_messages.insert_reply = lambda db, who, text, tid=None: (replied.append(text) or "m1")

    # 정상 게시: claim → REELS 게시 → sns_logs 1행(instagram · reels · posted) → meta posted
    rl2 = {"calls": []}

    def h_tick(i, method, url, params, data):
        if method == "POST" and url.endswith("/17841413013742203/media"):
            rl2["calls"].append(dict(data))
            return {"ok": True, "status": 200, "json": {"id": "tc1"}, "error": ""}
        if method == "GET" and url.endswith("/tc1"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            return {"ok": True, "status": 200, "json": {"id": "tm1"}, "error": ""}
        if method == "GET" and url.endswith("/tm1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/reel/T1/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh = FakeHTTP(h_tick)
    M._http = fh
    db_ok = FakeDB(reels_rows=[rrow])
    n = M.tick_instagram_reels(db_ok, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ps = patches(db_ok)
    final = [p for p in ps if p.get("sns_reels_status") == "posted"]
    ck(n == 1 and len(final) == 1 and final[0].get("sns_reels_attempts") == 1
       and final[0].get("sns_reels", {}).get("url") == "https://www.instagram.com/reel/T1/", "릴스 정상 게시 → meta posted")
    ck(any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_ok.sqls),
       "릴스 점유 SQL(상태 ''/failed → posting)")
    lsql = [s for s in db_ok.sqls if "insert into public.sns_logs" in s]
    ck(len(lsql) == 1 and "'instagram'" in lsql[0] and "'reels'" in lsql[0] and "'posted'" in lsql[0]
       and "'followup'" in lsql[0] and "'comma'" in lsql[0]
       and "https://www.instagram.com/reel/T1/" in lsql[0]
       and "44444444-5555-4666-8777-888888888888" in lsql[0] and "YMgvpAd6rU4" in lsql[0],
       "sns_logs 1행 — platform='instagram' · kind='reels' · posted · permalink · mp4_review_id")
    ck(rl2["calls"] and rl2["calls"][0].get("media_type") == "REELS"
       and "브리타 필터 3개 21,200원" in rl2["calls"][0].get("caption", "")
       and "프로필 허브" in rl2["calls"][0].get("caption", ""), "릴스 게시 호출 — 캡션 조립 그대로")
    ck("uploaded_at >=" in [s for s in db_ok.sqls if "as due_at" in s][0], "릴스 후보 SQL 에 since 컷오프 포함")

    # due(공개+60초) 전 · 24시간 창 밖 → 게시 안 함
    rrow_early = json.loads(json.dumps(rrow))
    rrow_early["due_at"] = "2027-02-14T16:06:00+09:00"
    db_e = FakeDB(reels_rows=[rrow_early])
    fh_before = len(fh.calls)
    ck(M.tick_instagram_reels(db_e, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before,
       "릴스 — due 전에는 게시 안 함")
    ck(not any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_e.sqls), "due 전에는 점유도 안 함")
    rrow_old = json.loads(json.dumps(rrow))
    rrow_old["due_at"] = "2027-02-13T16:04:00+09:00"
    db_o = FakeDB(reels_rows=[rrow_old])
    ck(M.tick_instagram_reels(db_o, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before,
       "릴스 — due +24시간 창 밖이면 게시 안 함")

    # next_at(백오프) 전 → 시도 없음
    rrow_next = json.loads(json.dumps(rrow))
    rrow_next["meta"].update({"sns_reels_next_at": "2027-02-14T16:20:00+09:00", "sns_reels_attempts": 1})
    db_n = FakeDB(reels_rows=[rrow_next])
    ck(M.tick_instagram_reels(db_n, datetime(2027, 2, 14, 16, 10, tzinfo=KST)) == 0 and len(fh.calls) == fh_before
       and not any("returning id::text as id" in s for s in db_n.sqls), "릴스 — next_at 전에는 점유·시도 없음")

    # 점유 실패(다른 처리 중) → 게시 없음
    db_c = FakeDB(reels_rows=[rrow], reels_claim_ok=False)
    ck(M.tick_instagram_reels(db_c, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before,
       "릴스 — 점유 실패 → 게시 안 함")

    # 직렬 쿨다운 — 5분 안에 다른 게시가 있으면 (_gap_ok False) 시도 없음
    db_g = FakeDB(reels_rows=[rrow], last_post_at="2027-02-14T16:02:00+09:00")
    ck(M.tick_instagram_reels(db_g, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before
       and not any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_g.sqls),
       "릴스 — MIN_GAP_MIN(5분) 안이면 게시 안 함")
    db_g2 = FakeDB(reels_rows=[rrow], last_post_at="2027-02-14T15:55:00+09:00")
    ck(M.tick_instagram_reels(db_g2, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 1, "릴스 — 5분 지나면 게시")

    # sns_logs 가 이미 posted 면 다시 게시하지 않고 meta 만 posted 로 정리
    db_l = FakeDB(reels_rows=[rrow], reels_log=[{"id": "log-9", "status": "posted"}])
    fh_before = len(fh.calls)
    ck(M.tick_instagram_reels(db_l, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before
       and any(p.get("sns_reels_status") == "posted" for p in patches(db_l))
       and not any("insert into public.sns_logs" in s for s in db_l.sqls),
       "릴스 — sns_logs posted 면 재게시 0 · meta 만 posted 정리")

    # stale 점유 해제 — attempts 1 · +5분 / 3회면 중단 알림
    stale_r = {"id": "55555555-6666-4777-8888-999999999999", "channel": "comma", "title": "브리타 필터 3개 21,200원",
               "meta": {"sns_reels_status": "posting", "sns_reels_claim_at": "2027-02-14T16:35:00+09:00", "sns_reels_attempts": 0}}
    replied.clear()
    db_st = FakeDB(reels_rows=[], reels_stale_rows=[stale_r])
    n = M.tick_instagram_reels(db_st, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pst = [p for p in patches(db_st) if p.get("sns_reels_error") == "stale_claim"]
    ck(n == 0 and len(pst) == 1 and pst[0].get("sns_reels_attempts") == 1
       and pst[0].get("sns_reels_next_at", "").startswith("2027-02-14T16:10")
       and pst[0].get("sns_reels_claim_at") is None, "릴스 stale 점유 해제 → attempts 1 · +5분 대기")
    stale_r2 = json.loads(json.dumps(stale_r))
    stale_r2["meta"]["sns_reels_attempts"] = 2
    replied.clear()
    db_st2 = FakeDB(reels_rows=[], reels_stale_rows=[stale_r2])
    M.tick_instagram_reels(db_st2, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pst2 = [p for p in patches(db_st2) if p.get("sns_reels_error") == "stale_claim"]
    ck(len(pst2) == 1 and pst2[0].get("sns_reels_attempts") == 3 and pst2[0].get("sns_reels_next_at") is None
       and any("3회 풀려" in t for t in replied), "릴스 stale 해제로 attempts 3 도달 → next_at 없음 · 중단 알림")

    # 게시 실패 — 1회 → attempts 1 · +5분 / 3회 → next_at 없음 · sns_logs failed 행 · 알림
    replied.clear()
    M._http = FakeHTTP(lambda i, m, u, p_, d: {"ok": False, "status": 500, "json": {}, "error": "all down"})
    db_f1 = FakeDB(reels_rows=[rrow])
    M.tick_instagram_reels(db_f1, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pf1 = [p for p in patches(db_f1) if p.get("sns_reels_status") == "failed"]
    ck(len(pf1) == 1 and pf1[0].get("sns_reels_attempts") == 1
       and pf1[0].get("sns_reels_next_at", "").startswith("2027-02-14T16:10")
       and not any("insert into public.sns_logs" in s for s in db_f1.sqls), "릴스 실패 1회 → attempts 1 · +5분 · 기록 없음")
    rrow_f3 = json.loads(json.dumps(rrow))
    rrow_f3["meta"]["sns_reels_attempts"] = 2
    replied.clear()
    db_f3 = FakeDB(reels_rows=[rrow_f3])
    M.tick_instagram_reels(db_f3, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pf3 = [p for p in patches(db_f3) if p.get("sns_reels_status") == "failed"]
    lsql3 = [s for s in db_f3.sqls if "insert into public.sns_logs" in s]
    ck(len(pf3) == 1 and pf3[0].get("sns_reels_attempts") == 3 and pf3[0].get("sns_reels_next_at") is None
       and len(lsql3) == 1 and "'failed'" in lsql3[0] and "'reels'" in lsql3[0]
       and any("3회 시도 후 중단" in t for t in replied), "릴스 3회 실패 → 중단 · sns_logs failed 1행 · 알림")

    # 준비 안 됨(토큰 없음) → 시도 횟수 유지 · 30분 뒤 재시도 · 알림 하루 1회
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = ""
    replied.clear()
    db_b = FakeDB(reels_rows=[rrow])
    M.tick_instagram_reels(db_b, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pb = [p for p in patches(db_b) if p.get("sns_reels_status") == "failed"]
    ck(len(pb) == 1 and "sns_reels_attempts" not in pb[0]
       and pb[0].get("sns_reels_next_at", "").startswith("2027-02-14T16:35")
       and pb[0].get("sns_reels_setup_alert_date") == "2027-02-14"
       and any("준비 안 됨" in t for t in replied), "릴스 준비 안 됨(토큰 없음) → 시도 횟수 유지 · +30분 · 알림 1회")
    replied.clear()
    rrow_b2 = json.loads(json.dumps(rrow))
    rrow_b2["meta"]["sns_reels_setup_alert_date"] = "2027-02-14"
    db_b2 = FakeDB(reels_rows=[rrow_b2])
    M.tick_instagram_reels(db_b2, datetime(2027, 2, 14, 16, 40, tzinfo=KST))
    ck(not replied, "릴스 준비 안 됨 알림은 하루 1회")
    os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"

    # 2026-12-26 IR v1.1 — fail-closed 보강
    # ① 캡션 — 대가성 문구 없으면 빈 문자열(차단) · inpock 마커
    import mw_sns as SNSM
    orig_ad = SNSM.ad_disclosure
    SNSM.ad_disclosure = lambda pf: ""
    ck(M.reels_caption({"channel": "comma", "title": "브리타 필터"}) == "", "릴스 캡션 — 대가성 문구가 비면 빈 문자열(차단)")
    SNSM.ad_disclosure = orig_ad
    ck(M.reels_caption({"channel": "comma", "title": "inpock 전환 안내"}) == "", "릴스 캡션 — inpock 마커 차단")
    # ② _env_int — 숫자 아님 → 기본값 · 범위 밖 → 경계 클램프
    os.environ["X_IR_TEST_INT"] = "abc"
    ck(M._env_int("X_IR_TEST_INT", 300, 30, 900) == 300, "_env_int — 숫자 아님 → 기본값")
    os.environ["X_IR_TEST_INT"] = "5"
    ck(M._env_int("X_IR_TEST_INT", 300, 30, 900) == 30, "_env_int — 하한 30 클램프")
    os.environ["X_IR_TEST_INT"] = "5000"
    ck(M._env_int("X_IR_TEST_INT", 300, 30, 900) == 900, "_env_int — 상한 900 클램프")
    os.environ.pop("X_IR_TEST_INT", None)

    # ③ sns_logs 조회 예외 → 이번 tick 게시 0회(fail-closed)
    fh_before = len(fh.calls)
    db_le = FakeDB(reels_rows=[rrow], reels_log_state_error=True)
    ck(M.tick_instagram_reels(db_le, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before
       and not any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_le.sqls),
       "릴스 — sns_logs 조회 실패면 게시 0회(점유도 안 함 · fail-closed)")

    # ④ 게시 성공 + sns_logs 기록 실패 → 복구 상태(meta) 남김 → 다음 tick 재게시 0회 · 기록만 복구
    replied.clear()
    M._http = fh
    db_lf = FakeDB(reels_rows=[rrow], reels_log_fail=True)
    n = M.tick_instagram_reels(db_lf, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    plf = [p for p in patches(db_lf) if p.get("sns_reels_status") == "posted"]
    ck(n == 1 and len(plf) == 1 and plf[0].get("sns_reels_logged") is False
       and plf[0].get("sns_reels", {}).get("url") == "https://www.instagram.com/reel/T1/"
       and plf[0].get("sns_reels", {}).get("media_id") == "tm1"
       and plf[0].get("sns_reels", {}).get("container_id") == "tc1",
       "릴스 게시 성공·기록 실패 → meta 에 posted + sns_reels(url·media_id·container_id) + sns_reels_logged False")
    fh_before = len(fh.calls)
    unlogged = {"id": rrow["id"], "channel": "comma", "title": rrow["title"], "slot_key": "publish-1000",
                "upload_video_id": "YMgvpAd6rU4",
                "meta": {"sns_reels_status": "posted", "sns_reels_logged": False, "sns_reels_attempts": 1,
                         "sns_reels": {"url": "https://www.instagram.com/reel/T1/", "media_id": "tm1", "container_id": "tc1",
                                       "channel": "comma", "video_url": rrow["video_url"], "caption": "캡션",
                                       "at": "2027-02-14T16:05:00+09:00"}}}
    db_rc = FakeDB(reels_rows=[], reels_unlogged=[unlogged])
    n = M.tick_instagram_reels(db_rc, datetime(2027, 2, 14, 16, 6, tzinfo=KST))
    lsq = [s for s in db_rc.sqls if "insert into public.sns_logs" in s]
    prc = [p for p in patches(db_rc) if p.get("sns_reels_logged") is True]
    ck(n == 0 and len(fh.calls) == fh_before and len(lsq) == 1 and "'posted'" in lsq[0]
       and "https://www.instagram.com/reel/T1/" in lsq[0] and len(prc) == 1,
       "릴스 기록 복구 — 재게시 0회(publish 호출 0) · sns_logs posted 1행 · sns_reels_logged True")
    db_rcf = FakeDB(reels_rows=[], reels_unlogged=[unlogged], reels_log_fail=True)
    M.tick_instagram_reels(db_rcf, datetime(2027, 2, 14, 16, 6, tzinfo=KST))
    prf = [p for p in patches(db_rcf) if p.get("sns_reels_log_next_at", "").startswith("2027-02-14T16:11")]
    ck(len(prf) == 1, "릴스 기록 복구 실패 → 5분 뒤 재시도(log_next_at)")

    # ⑤ 같은 채널·같은 제목 릴스 posted 가 14일 안에 있으면 건너뜀(skipped_duplicate) · 검사 실패면 보류
    replied.clear()
    db_du = FakeDB(reels_rows=[rrow], reels_dup=True)
    fh_before = len(fh.calls)
    n = M.tick_instagram_reels(db_du, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pdu = [p for p in patches(db_du) if p.get("sns_reels_status") == "skipped_duplicate"]
    ldu = [s for s in db_du.sqls if "insert into public.sns_logs" in s]
    ck(n == 0 and len(fh.calls) == fh_before and len(pdu) == 1
       and pdu[0].get("sns_reels_error") == "duplicate_title_14d"
       and len(ldu) == 1 and "'skipped'" in ldu[0] and "skipped_duplicate" in ldu[0],
       "릴스 중복 가드 — 같은 제목 14일 내 posted → 게시 0회 · skipped_duplicate 기록")
    db_de = FakeDB(reels_rows=[rrow], reels_dup_error=True)
    ck(M.tick_instagram_reels(db_de, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and len(fh.calls) == fh_before,
       "릴스 중복 검사 실패 → 게시 0회(fail-closed)")

    # 2026-12-26 IR v1.2 — 컨테이너 재사용 가드(media_publish 직전 선점) · 수정본 예외
    ck(any(p.get("sns_reels_container_id") == "tc1" and "sns_reels_status" not in p for p in patches(db_ok)),
       "릴스 — media_publish 직전 container_id 선점 기록(on_container)")
    calls6 = {"media": 0, "publish": 0, "creation": ""}

    def h_cid(i, method, url, params, data):
        if method == "POST" and url.endswith("/17841413013742203/media"):
            calls6["media"] += 1
            return {"ok": True, "status": 200, "json": {"id": "newc"}, "error": ""}
        if method == "GET" and url.endswith("/cid-old"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            calls6["publish"] += 1
            calls6["creation"] = str((data or {}).get("creation_id") or "")
            return {"ok": True, "status": 200, "json": {"id": "tm9"}, "error": ""}
        if method == "GET" and url.endswith("/tm9"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/reel/R9/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_cid)
    rrow_cid = json.loads(json.dumps(rrow))
    rrow_cid["meta"]["sns_reels_container_id"] = "cid-old"
    db_cid = FakeDB(reels_rows=[rrow_cid])
    n = M.tick_instagram_reels(db_cid, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ck(n == 1 and calls6["media"] == 0 and calls6["publish"] == 1 and calls6["creation"] == "cid-old",
       "릴스 컨테이너 재사용 — 저장된 container_id 로 새 컨테이너 0회 · 같은 creation_id 로 media_publish")

    def h_pf(i, method, url, params, data):
        if method == "POST" and url.endswith("/17841413013742203/media"):
            return {"ok": True, "status": 200, "json": {"id": "pc1"}, "error": ""}
        if method == "GET" and url.endswith("/pc1"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            return {"ok": False, "status": 500, "json": {}, "error": "publish down"}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_pf)
    db_pf = FakeDB(reels_rows=[rrow])
    M.tick_instagram_reels(db_pf, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ppf = [p for p in patches(db_pf) if p.get("sns_reels_status") == "failed"]
    ck(len(ppf) == 1 and ppf[0].get("sns_reels_container_id") == "pc1" and ppf[0].get("sns_reels_attempts") == 1,
       "릴스 media_publish 실패 → container_id 저장(다음 tick 재사용)")

    # 컨테이너 선점 기록 실패(on_container 예외) → media_publish 0회 · 실패 기록에 container_id 저장
    pub8 = {"calls": 0}

    def h_of(i, method, url, params, data):
        if method == "POST" and url.endswith("/17841413013742203/media"):
            return {"ok": True, "status": 200, "json": {"id": "oc1"}, "error": ""}
        if method == "GET" and url.endswith("/oc1"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            pub8["calls"] += 1
            return {"ok": True, "status": 200, "json": {"id": "m"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_of)
    db_cf = FakeDB(reels_rows=[rrow], reels_container_patch_fail=True)
    n = M.tick_instagram_reels(db_cf, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    pcf = [p for p in patches(db_cf) if p.get("sns_reels_status") == "failed"]
    ck(n == 0 and pub8["calls"] == 0 and len(pcf) == 1 and pcf[0].get("sns_reels_container_id") == "oc1"
       and pcf[0].get("sns_reels_attempts") == 1,
       "릴스 — 컨테이너 선점 기록 실패 → media_publish 0회 · 실패 기록 · container_id 저장(다음 tick 재사용)")

    # 수정본 예외 — meta.sns_reels_allow_duplicate=true 면 같은 제목 14일 가드 통과
    M._http = fh
    rrow_allow = json.loads(json.dumps(rrow))
    rrow_allow["meta"]["sns_reels_allow_duplicate"] = True
    db_al = FakeDB(reels_rows=[rrow_allow], reels_dup=True)
    n = M.tick_instagram_reels(db_al, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ck(n == 1 and not any(p.get("sns_reels_status") == "skipped_duplicate" for p in patches(db_al)),
       "릴스 수정본 — sns_reels_allow_duplicate=true 면 중복 가드 예외로 게시")

    # ---------------------------------------------------------------- 8-2) 오늘의 한 장 Instagram 릴스 2계정 (2026-12-31 GK)
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_REELS_ENABLED"] = "1"
    gkrow = {"id": "77777777-8888-4999-8aaa-bbbbbbbbbbbb", "channel": "gakkeum", "title": "실손24 미청구 찾기, 내년 1분기 시작",
             "slot_key": "muse-news-2279f050", "upload_video_id": "G_oMeUi4uGI",
             "video_url": "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/gk.mp4",
             "meta": {"publish_at_utc": "2027-02-14T07:00:00Z",
                      "cardnews_prepared": {"title": "실손24 미청구 찾기, 내년 1분기 시작",
                                            "caption": {"first": "내년 1분기부터 실손24에서 최근 3년간 미청구 추정 진료내역을 확인할 수 있어요.",
                                                        "body": "생명보험협회와 손해보험협회가 발표한 2027년 달라지는 보험제도에 담긴 내용이에요.",
                                                        "hashtags": ["#오늘의한장", "#카드뉴스", "#실손24"]}}},
             "due_at": "2027-02-14T16:01:00+09:00"}
    gk_cap = M.cardnews_reels_caption(gkrow)
    ck(gk_cap == M.cardnews_caption(gkrow) and "실손24" in gk_cap and len(gk_cap) <= M.THREADS_TEXT_LIMIT,
       "한장 릴스 캡션 — 카드뉴스 캡션(cardnews_caption) 그대로")
    ck(M.cardnews_reels_caption({"meta": {"cardnews_prepared": {"caption": "인포크 life.market 안내"}}}) == "",
       "한장 릴스 캡션 — 금지 문구(inpock) 들어가면 빈 문자열(차단)")
    ck(M.cardnews_reels_caption({"meta": {}}) == M.cardnews_caption({"meta": {}}),
       "한장 릴스 캡션 — caption 없으면 cardnews_caption 폴백 그대로")
    ck(M.CARDNEWS_REELS_CHANNELS == ("gakkeum", "commafinds") and M.CARDNEWS_REELS_CONTENT_TYPE == "info",
       "한장 릴스 대상 2계정(gakkeum→@comma.seat · commafinds→@alzzajikgu) · content_type=info")
    gk_sq = M.cardnews_reels_candidate_sql(datetime(2027, 2, 1, 0, 0, tzinfo=KST))
    ck("channel = 'gakkeum'" in gk_sq
       and "jsonb_typeof(meta->'cardnews_prepared')" in gk_sq
       and "sns_reels_status" in gk_sq and "interval '24 hours'" in gk_sq
       and "due_at asc limit 1" in gk_sq and "uploaded_at >=" in gk_sq,
       "한장 릴스 후보 SQL — gakkeum·cardnews_prepared·미게시·24시간 창·since 컷오프·1건")
    ck("uploaded_at >=" not in M.cardnews_reels_candidate_sql(None),
       "한장 릴스 후보 SQL — since 없으면 컷오프 없음")
    gk_since1, gk_err1 = M.cardnews_reels_since(datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ck(gk_since1 == datetime(2027, 2, 14, 16, 5, tzinfo=KST) and gk_err1 == ""
       and M._state_path().with_name("meta_cardnews_reels.json").exists(),
       "한장 릴스 since — 첫 가동 시각을 meta_cardnews_reels.json 에 1회 기록(소급 게시 방지)")
    gk_since2, gk_err2 = M.cardnews_reels_since(datetime(2027, 2, 15, 9, 0, tzinfo=KST))
    ck(gk_since2 == gk_since1 and gk_err2 == "", "한장 릴스 since — 다음 tick 도 같은 값 유지")
    os.environ["SNS_CARDNEWS_REELS_SINCE"] = "not-a-date"
    gsv, gse = M.cardnews_reels_since(datetime(2027, 2, 16, 9, 0, tzinfo=KST))
    ck(gsv is None and "SNS_CARDNEWS_REELS_SINCE" in gse, "한장 릴스 since — env 형식 오류면 (None, error) 보류(fail-closed)")
    os.environ.pop("SNS_CARDNEWS_REELS_SINCE", None)

    gk = {"calls": [], "pub": [], "n": 0}

    def h_gk(i, method, url, params, data):
        finds = "17841455884859740" in url
        tag = "finds" if finds else "seat"
        if method == "POST" and url.endswith("/media"):
            gk["calls"].append({"tag": tag, "data": dict(data or {})})
            return {"ok": True, "status": 200, "json": {"id": "gc-" + tag}, "error": ""}
        if method == "GET" and (url.endswith("/gc-finds") or url.endswith("/gc-seat")):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/media_publish"):
            gk["pub"].append(tag)
            return {"ok": True, "status": 200, "json": {"id": "gm-" + tag}, "error": ""}
        if method == "GET" and (url.endswith("/gm-finds") or url.endswith("/gm-seat")):
            tg = "finds" if url.endswith("/gm-finds") else "seat"
            return {"ok": True, "status": 200,
                    "json": {"permalink": "https://www.instagram.com/reel/G" + tg.upper() + "1/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_gk)
    db_gk = FakeDB(cardnews_reels_rows=[gkrow])
    n = M.tick_cardnews_reels(db_gk, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ps = patches(db_gk)
    fin = [p for p in ps if p.get("sns_reels_status") == "posted"]
    acc = fin[0].get("sns_reels_accounts", {}) if fin else {}
    ck(n == 1 and len(fin) == 1 and fin[0].get("sns_reels_attempts") == 1
       and acc.get("gakkeum", {}).get("ok") is True and acc.get("commafinds", {}).get("ok") is True
       and acc.get("gakkeum", {}).get("url") == "https://www.instagram.com/reel/GSEAT1/"
       and acc.get("commafinds", {}).get("url") == "https://www.instagram.com/reel/GFINDS1/",
       "한장 릴스 — 2계정 게시 성공 → posted · 계정별 성공분 저장")
    ck(len(gk["calls"]) == 2 and sorted(c["tag"] for c in gk["calls"]) == ["finds", "seat"]
       and all(c["data"].get("media_type") == "REELS" and c["data"].get("video_url") == gkrow["video_url"]
               and "실손24" in str(c["data"].get("caption") or "") and c["data"].get("share_to_feed") == "true"
               for c in gk["calls"])
       and [c["data"].get("access_token") for c in gk["calls"] if c["tag"] == "seat"] == ["ig-comma"]
       and [c["data"].get("access_token") for c in gk["calls"] if c["tag"] == "finds"] == ["ig-finds"],
       "한장 릴스 — REELS 컨테이너 2계정(@comma.seat ig-comma · @alzzajikgu ig-finds) · 캡션·영상 URL")
    lsql = [s for s in db_gk.sqls if "insert into public.sns_logs" in s]
    ck(len(lsql) == 2 and "'instagram'" in lsql[0] and "'reels'" in lsql[0] and "'gakkeum'" in lsql[0]
       and "'commafinds'" in lsql[1] and "https://www.instagram.com/reel/GSEAT1/" in lsql[0]
       and "https://www.instagram.com/reel/GFINDS1/" in lsql[1] and "77777777-8888-4999-8aaa-bbbbbbbbbbbb" in lsql[0],
       "한장 릴스 sns_logs 2행 — 채널 gakkeum·commafinds · platform=instagram · kind=reels · permalink")
    ck(any(p.get("sns_reels_caption") for p in ps), "한장 릴스 캡션 meta 저장")
    ck(any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_gk.sqls)
       and not any("THREADS_API" in c.get("url", "") or "graph.threads.com" in c.get("url", "") for c in gk["calls"]),
       "한장 릴스 — 점유(claim) 후 게시 · Threads 호출 0")

    # 한 계정 실패 → 성공 계정은 저장 · 재시도는 실패 계정만(컨테이너 재사용)
    gk["calls"].clear()
    gk["pub"].clear()

    def h_gk_finds_down(i, method, url, params, data):
        if "17841455884859740" in url and url.endswith("/media_publish"):
            return {"ok": False, "status": 500, "json": {}, "error": "finds publish down"}
        return h_gk(i, method, url, params, data)

    M._http = FakeHTTP(h_gk_finds_down)
    db_gk2 = FakeDB(cardnews_reels_rows=[gkrow])
    n = M.tick_cardnews_reels(db_gk2, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ps2 = patches(db_gk2)
    f2 = [p for p in ps2 if p.get("sns_reels_status") == "failed"]
    acc2 = (f2[0].get("sns_reels_accounts") or {}) if f2 else {}
    ck(n == 0 and len(f2) == 1 and f2[0].get("sns_reels_attempts") == 1
       and f2[0].get("sns_reels_next_at", "").startswith("2027-02-14T16:10")
       and acc2.get("gakkeum", {}).get("ok") is True and not acc2.get("commafinds", {}).get("ok"),
       "한장 릴스 — 한 계정 실패 → attempts 1 · +5분 · 성공 계정(gakkeum) 성공분 저장")
    mrow_gk2 = json.loads(json.dumps(gkrow))
    for pp in ps2:
        mrow_gk2["meta"].update(pp)
    mrow_gk2["meta"]["sns_reels_next_at"] = "2027-02-14T16:10:00+09:00"
    gk["calls"].clear()
    gk["pub"].clear()

    def h_gk_finds_only(i, method, url, params, data):
        if "17841413013742203" in url:
            return {"ok": False, "status": 500, "json": {}, "error": "seat should be reused"}
        return h_gk(i, method, url, params, data)

    M._http = FakeHTTP(h_gk_finds_only)
    db_gk3 = FakeDB(cardnews_reels_rows=[mrow_gk2])
    n = M.tick_cardnews_reels(db_gk3, datetime(2027, 2, 14, 16, 12, tzinfo=KST))
    ck(n == 1 and any(p.get("sns_reels_status") == "posted" for p in patches(db_gk3))
       and gk["calls"] == [] and gk["pub"] == ["finds"],
       "한장 릴스 — 재시도는 실패 계정(commafinds)만 · 컨테이너 재사용 · 성공 계정 재게시 0 → posted")

    # 이미 두 계정 성공분이 있으면 HTTP 0 · posted 로 마감
    gkrow_done = json.loads(json.dumps(gkrow))
    gkrow_done["meta"]["sns_reels_accounts"] = {"gakkeum": {"ok": True, "url": "u1"},
                                               "commafinds": {"ok": True, "url": "u2"}}
    gk["calls"].clear()
    gk["pub"].clear()
    M._http = FakeHTTP(h_gk)
    db_gk_done = FakeDB(cardnews_reels_rows=[gkrow_done])
    n = M.tick_cardnews_reels(db_gk_done, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ck(n == 0 and gk["calls"] == [] and gk["pub"] == []
       and any(p.get("sns_reels_status") == "posted" for p in patches(db_gk_done)),
       "한장 릴스 — 두 계정 성공분 있으면 게시 0 · posted 마감")

    # 3회 실패 → attempts 3 · next_at 없음 · 알림
    gkrow3 = json.loads(json.dumps(gkrow))
    gkrow3["meta"].update({"sns_reels_attempts": 2, "sns_reels_next_at": "2027-02-14T16:00:00+09:00"})
    replied.clear()
    M._http = FakeHTTP(lambda i, m, u, p_, d: {"ok": False, "status": 500, "json": {}, "error": "all down"})
    db_gk4 = FakeDB(cardnews_reels_rows=[gkrow3])
    n = M.tick_cardnews_reels(db_gk4, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    f4 = [p for p in patches(db_gk4) if p.get("sns_reels_status") == "failed"]
    ck(n == 0 and f4 and f4[0].get("sns_reels_attempts") == 3 and f4[0].get("sns_reels_next_at") is None,
       "한장 릴스 — 3회 실패 → attempts 3 · next_at 없음")
    ck(any("오늘의 한 장 릴스 게시 실패" in t for t in replied), "한장 릴스 — 3회 실패 알림")

    # 준비 안 됨(영상 URL 없음) → 시도 횟수 미소모 · 30분 뒤 · 알림 1회
    replied.clear()
    gkrow_nv = json.loads(json.dumps(gkrow))
    gkrow_nv["video_url"] = ""
    M._http = FakeHTTP(lambda i, m, u, p_, d: {"ok": False, "status": 500, "json": {}, "error": "should not call"})
    db_gk5 = FakeDB(cardnews_reels_rows=[gkrow_nv])
    n = M.tick_cardnews_reels(db_gk5, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    p5 = patches(db_gk5)
    ck(n == 0 and any(p.get("sns_reels_error") == "not_ready_video_url" for p in p5)
       and not any("sns_reels_attempts" in p for p in p5)
       and any(str(p.get("sns_reels_next_at", "")).startswith("2027-02-14T16:35") for p in p5),
       "한장 릴스 — 영상 URL 없음 → 준비 안 됨(시도 횟수 미소모 · 30분 뒤)")
    ck(len(replied) == 1 and "오늘의 한 장 릴스 게시 준비 안 됨" in replied[0], "한장 릴스 — 준비 안 됨 알림 1회")

    # 스위치 꺼짐 → 조회 0
    os.environ["SNS_REELS_ENABLED"] = "0"
    db_gk6 = FakeDB(cardnews_reels_rows=[gkrow])
    ck(M.tick_cardnews_reels(db_gk6, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == 0 and db_gk6.sqls == [],
       "한장 릴스 꺼짐 → 조회 0")
    os.environ["SNS_REELS_ENABLED"] = "1"

    # 배선(정적) — 한장 릴스
    gsrc = inspect.getsource(M)
    ck("def tick_cardnews_reels" in gsrc and "cardnews_reels_candidate_sql" in gsrc
       and "cardnews_reels_since" in gsrc
       and 'out["cardnews_reels"] = tick_cardnews_reels' in gsrc
       and "content_type=CARDNEWS_REELS_CONTENT_TYPE" in gsrc,
       "한장 릴스 배선 — tick_cardnews_reels · since · tick() 호출 · content_type=info")
    ck("threads = {\"ok\": False, \"skipped\": \"threads_off\"}" in gsrc
       and "threads_finds = {\"ok\": False, \"skipped\": \"threads_off\"}" in gsrc
       and "publish_threads_carousel(\"gakkeum\"" not in gsrc,
       "한장 캐러셀 Threads 호출 0 코드 게이트")

    # tick() — 켜져 있으면 reels 결과가 반환 dict 에 실린다
    os.environ["SNS_REELS_ENABLED"] = "0"
    ck(M.tick(FakeDB(), datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == {"carousels": 0, "reels": 0, "cardnews_reels": 0}, "tick 반환(릴스 꺼짐)")
    os.environ["SNS_REELS_ENABLED"] = "1"
    db_t = FakeDB(reels_rows=[])
    ck(M.tick(db_t, datetime(2027, 2, 14, 16, 5, tzinfo=KST)) == {"carousels": 0, "reels": 0, "cardnews_reels": 0}
       and any("mp4_reviews" in s for s in db_t.sqls), "tick 반환 — 릴스 켜짐이면 tick 이 reels 점검 호출")
    os.environ.pop("SNS_REELS_ENABLED", None)
    os.environ.pop("SNS_PUBLISH_MODE", None)
    M._http = orig_http
    mw_messages.insert_reply = orig_insert_reply

    # ---------------------------------------------------------------- 9) 배선(텍스트 검사)
    src = inspect.getsource(M)
    ck("graph.threads.com" in src and "refresh_access_token" in src and "th_refresh_token" in src, "Threads API·갱신 URL")
    ck("is_carousel_item" in src and "media_type" in src and "CAROUSEL" in src and "media_publish" in src, "캐러셀·게시 엔드포인트")
    ck("SNS_PUBLISH_MODE" in src and "SNS_CAROUSEL_ENABLED" in src, "안전 스위치")
    ck("TOKEN_REFRESH_DAYS = 50" in src and "TOKEN_TTL_DAYS = 60" in src and "TOKEN_URGENT_DAYS = 3" in src, "토큰 50일·60일·3일 상수")
    ck("debug_token" in src and "_EXPIRES" in src, "만료일 env·debug_token")
    ck(".bak" in src and "shutil.copy2" in src, "상태 파일 백업")
    ck("sns_carousel_next_at" in src and "posting" in src and "expired_window" in src and "stale_claim" in src, "백오프·점유·만료")
    ck("RETRY_BACKOFF_MIN = (5, 15)" in src and "_recover_stale_claims" in src and "STALE_CLAIM_ROWS_SQL" in src, "백오프(5·15분)·stale 점유 해제")
    ck("coalesce(meta->>'sns_carousel_status','') = 'posting'" in src and "coalesce(meta->>'sns_carousel_claim_at','') = " in src, "stale 점유 해제 조건부 UPDATE")
    ck("mp4_review_id" in src and "_sns_log_exists" in src, "sns_logs 멱등")
    ck(src.count("log(") >= 15, "로그 호출 존재")
    ck("for child in children:" in src and '_wait_container("threads", child, token)' in src, "Threads 캐러셀 자식 준비 대기 배선")
    ck('body.get("status_code") or body.get("status")' in src and 'raw.split(":", 1)[0]' in src, "컨테이너 상태 status_code 우선")
    ck("isinstance(raw_caption, dict)" in src and 'raw_caption.get("hashtags")' in src, "caption dict 조립 배선")
    ck('CAROUSEL_FINDS_CHANNEL = "commafinds"' in src
       and "publish_threads_carousel(CAROUSEL_FINDS_CHANNEL" not in src
       and "publish_instagram_carousel(CAROUSEL_FINDS_CHANNEL" in src, "@alzzajikgu 캐러셀 추가 배선(Instagram만 · Threads 0)")
    ck("sns_carousel_threads_finds" in src and "sns_carousel_instagram_finds" in src, "@alzzajikgu 진행 저장 키")
    ck("SNS_REELS_ENABLED" in src and "SNS_REELS_SINCE" in src and "def reels_enabled" in src and "def reels_since" in src,
       "릴스 스위치·since 배선")
    ck('"media_type": "REELS"' in src and '"share_to_feed": "true"' in src and "def publish_instagram_reels" in src
       and "timeout=REELS_WAIT_TIMEOUT" in src, "릴스 게시(REELS) 엔드포인트·대기 상한 배선")
    ck("REELS_UNLOGGED_SQL" in src and "def _recover_reels_logs" in src and "skipped_duplicate" in src
       and "def _reels_recent_duplicate" in src and "def _env_int" in src and "reels_logged" in src,
       "릴스 fail-closed·기록 복구·중복 가드 배선")
    ck("on_container" in src and "container_record:" in src and "sns_reels_container_id" in src
       and "os.replace(tmp, path)" in src, "릴스 컨테이너 선점(실패 시 게시 중단)·원자적 쓰기 배선")
    ck("def reels_caption" in src and "REELS_HUB_NOTE" in src and "REELS_BANNED_MARKERS" in src
       and "ad_disclosure(channel_affiliate_platform(ch))" in src, "릴스 캡션(프로필 허브·대가성·금지 문구) 배선")
    ck("parts = [disclosure, title, REELS_HUB_NOTE]" in src and "parts.append(disclosure)" not in src,
       "릴스 캡션 대가성 고지 첫 줄(parts=[disclosure, title, hub note, tags]) 배선")
    ck("def tick_instagram_reels" in src and "sns_reels_status" in src and "sns_reels_claim_at" in src
       and "sns_reels_next_at" in src and "_recover_reels_stale_claims" in src, "릴스 tick·점유·백오프 배선")
    ck("reply_to_id" in src and "def _threads_first_comment_call" in src and "def _attach_threads_first_comment" in src
       and "THREADS_FIRST_COMMENT_ATTEMPTS = 2" in src and "body_has_link" in src,
       "Threads 자기 첫 댓글(reply_to_id)·재시도 1회·본문 링크 0 차단 배선")
    ck("lit(\"reels\")" in src and "lit(\"instagram\")" in src and "mp4_review_id" in src,
       "sns_logs platform='instagram' · kind='reels' 기록 배선")
    ck("from mw_sns_post import _gap_ok" in src, "릴스 — 기존 5분 간격(_gap_ok) 재사용 배선")
    ck("_log_cardnews_sns(db, row, res, atom, channel=CAROUSEL_FINDS_CHANNEL)" in src
       and "def _sns_log_exists(db, review_id: str, channel: str = \"gakkeum\")" in src,
       "계정별 sns_logs 기록 배선")

    import mw_sns_post as P
    psrc = inspect.getsource(P)
    ck("from mw_meta_api import publish_mode, publish_threads_text" in psrc, "mw_sns_post API 분기 import")
    ck('mode = publish_mode()' in psrc and 'if mode == "api":' in psrc and "publish_threads_text(row.get" in psrc
       and "publish_threads_text(row.get(\"channel\") or \"comma\", row.get(\"body\") or \"\", fc_note)" in psrc,
       "mw_sns_post api 경로")
    ck("_meta_tick(db, now)" in psrc and "from mw_meta_api import tick as meta_tick" in psrc, "post_pending_sns tick 배선")
    ck(psrc.find("_meta_tick(db, now)") < psrc.find("if APPROVAL_GATE:"), "tick이 게이트보다 먼저")
    ck("channel={lit(row.get('channel') or '')}" in psrc, "blocked 알림 24시간 중복 방지 채널 구분")
    sh = (HERE / "mw_selfheal.py").read_text(encoding="utf-8")
    ck("from mw_meta_api import tick_token_refresh" in sh and "tick_token_refresh(db, now)" in sh,
       "mw_selfheal 토큰 연장 배선")

    # ---------------------------------------------------------------- 10) 제휴 정책 게이트 정적 단언 (2026-12-29 · notes/affiliate-platform-policy-gate-20261229.md)
    ck("정책 게이트 Threads: 본문 외부 링크 0(텍스트·캐러셀 body_has_link) + 첫 댓글 reply_to_id 링크 + 고지(본문 첫 줄·첫 댓글)",
       "def _threads_has_link" in src and "_threads_body_link_blocked()" in src and "body_has_link" in src
       and '"reply_to_id": media_id' in src and "def _attach_threads_first_comment" in src
       and "def _threads_first_comment_call" in src)
    ck("정책 게이트 Instagram: 캡션 첫 줄 대가성 고지(해시태그 위) + 본문 외부 링크 0",
       cap_c.split("\n\n")[0].startswith("※ 쿠팡 파트너스") and "http" not in cap_c and "www." not in cap_c
       and cap_c.index("수수료를 받습니다") < cap_c.index("#쉼표의자리")
       and "parts = [disclosure, title, REELS_HUB_NOTE]" in src and "parts.append(disclosure)" not in src)

    # ---------------------------------------------------------------- 11) 2026-12-29 SEP — SNS 채널 분리(전단지 Instagram 제외 코드 게이트) + 첫 댓글 재시도 안정화
    fc_succ_get = [i for i, c in enumerate(fh_fc.calls) if c["method"] == "GET" and c["url"].endswith("/rc1")]
    fc_succ_pub = [i for i, c in enumerate(fh_fc.calls) if c["method"] == "POST"
                   and c["url"].endswith("/threads_publish") and c["data"].get("creation_id") == "rc1"]
    ck(bool(fc_succ_get) and bool(fc_succ_pub) and fc_succ_get[0] < fc_succ_pub[0],
       "threads 첫 댓글 — 컨테이너 준비(FINISHED) 확인 뒤 threads_publish(준비 전 publish 경합 차단)")

    # 'cannot be found'(준비 전) → 새 컨테이너 없이 같은 컨테이너 publish 재시도 1회 성공
    sep = {"reply": 0, "pub": 0}

    def h_fc_sep(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "m1":
                sep["reply"] += 1
                return {"ok": True, "status": 200, "json": {"id": "rc9"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "GET" and url.endswith("/rc9"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            if data.get("creation_id") == "rc9":
                sep["pub"] += 1
                if sep["pub"] == 1:
                    return {"ok": False, "status": 400, "json": {},
                            "error": "The media with id 17902952325457990 cannot be found."}
                return {"ok": True, "status": 200, "json": {"id": "mrc9"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        if method == "GET" and url.endswith("/mrc9"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC/9"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fc_sep)
    r = M.publish_threads_text("comma", "본문", FC_TEXT)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("media_id") == "mrc9" and r["first_comment"].get("attempts") == 1
       and sep["reply"] == 1 and sep["pub"] == 2,
       "threads 첫 댓글 'cannot be found' → 같은 컨테이너 publish 재시도 1회 성공 · 새 컨테이너 0")

    # 응답 유실 시 — 재시도 전 /replies 확인으로 이미 달린 내 댓글을 채택(중복 게시 0 · # 해시태그 제거 차이 흡수)
    dup = {"reply": 0}

    def h_fc_dup(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "m1":
                dup["reply"] += 1
                return {"ok": True, "status": 200, "json": {"id": "rcd1"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "c1"}, "error": ""}
        if method == "GET" and url.endswith("/rcd1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            if data.get("creation_id") == "rcd1":
                dup["pub"] = dup.get("pub", 0) + 1
                return {"ok": False, "status": 500, "json": {}, "error": "network reset (response lost)"}
            return {"ok": True, "status": 200, "json": {"id": "m1"}, "error": ""}
        if method == "GET" and url.endswith("/m1/replies"):
            return {"ok": True, "status": 200, "json": {"data": [
                {"id": "mrd1", "username": "comma.seat", "text": FC_TEXT.replace("#광고", "광고"),
                 "permalink": "https://www.threads.com/@comma.seat/post/ABC/1"}]}, "error": ""}
        if method == "GET" and url.endswith("/m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/ABC"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fc_dup)
    r = M.publish_threads_text("comma", "본문", FC_TEXT)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("media_id") == "mrd1" and r["first_comment"].get("verified") == "replies_check"
       and r["first_comment"].get("attempts") == 1 and dup["reply"] == 1 and dup.get("pub") == 1,
       "threads 첫 댓글 응답 유실 — 'cannot be found' 아님 → 같은 컨테이너 재시도 0 · /replies 확인으로 중복 게시 0")

    # SNS 채널 분리 코드 게이트 — 전단지(flyer)·여행(travel) 유형은 Instagram 절대 제외(API 호출 0)
    fh_gate = FakeHTTP(lambda i, m, u, p_, d: {"ok": True, "status": 200, "json": {"id": "g1"}, "error": ""})
    M._http = fh_gate
    r = M.publish_instagram_carousel("comma", "캡션", IMGS, content_type="flyer")
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0
       and "Instagram" in str(r.get("alert")), "Instagram 캐러셀 — 전단지(flyer) 유형 blocked · API 호출 0")
    r = M.publish_instagram_carousel("comma", "캡션", IMGS, content_type="travel")
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0,
       "Instagram 캐러셀 — 여행(travel) 유형 blocked · API 호출 0")
    r = M.publish_instagram_reels("comma", "캡션", "https://x.supabase.co/a.mp4", content_type="flyer")
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0,
       "Instagram 릴스 — 전단지(flyer) 유형 blocked · API 호출 0")
    r = M.publish_instagram_reels("comma", "캡션", "https://x.supabase.co/a.mp4", content_type="travel")
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0,
       "Instagram 릴스 — 여행(travel) 유형 blocked · API 호출 0")
    # fail-closed — 유형을 빠뜨린 호출(기본값 "") · 모르는 유형은 막는다(새 호출부가 유형을 안 넘기면 게시 0)
    r = M.publish_instagram_carousel("comma", "캡션", IMGS)
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0,
       "Instagram 캐러셀 — content_type 빠뜨림(기본값 '') → blocked · API 호출 0 (fail-closed)")
    r = M.publish_instagram_reels("comma", "캡션", "https://x.supabase.co/a.mp4")
    ck(r.get("ok") is False and r.get("blocked") == "instagram_excluded" and len(fh_gate.calls) == 0,
       "Instagram 릴스 — content_type 빠뜨림(기본값 '') → blocked · API 호출 0 (fail-closed)")
    ck(M._instagram_content_blocked("daily") is False and M._instagram_content_blocked("info") is False
       and M._instagram_content_blocked("product") is False and M._instagram_content_blocked("전단지") is True
       and M._instagram_content_blocked("") is True and M._instagram_content_blocked("무엇") is True
       and M._instagram_content_blocked("제휴") is True
       and M._instagram_content_blocked("내수") is False and M._instagram_content_blocked("직구") is False,
       "Instagram 게이트 fail-closed — product·daily·info(별칭 내수·직구 포함)만 통과 · 빈 값·모르는 유형·제휴전단지 차단")

    # 릴스 tick 2차 방어 — content_type=flyer 행은 후보 SQL 제외 + tick 에서도 게시하지 않는다
    ck("meta->>'content_type','') not in ('flyer','travel')" in M.reels_candidate_sql(None),
       "릴스 후보 SQL — content_type flyer/travel 제외")
    reset_state()
    os.environ["SNS_PUBLISH_MODE"] = "api"
    os.environ["SNS_REELS_ENABLED"] = "1"
    rrow_flyer = json.loads(json.dumps(rrow))
    rrow_flyer["meta"] = {"publish_at_utc": "2027-02-14T07:00:00Z", "content_type": "flyer"}
    fh_flyer = FakeHTTP(h_tick)
    M._http = fh_flyer
    db_flyer = FakeDB(reels_rows=[rrow_flyer])
    n = M.tick_instagram_reels(db_flyer, datetime(2027, 2, 14, 16, 5, tzinfo=KST))
    ps_f = patches(db_flyer)
    blk_f = [p for p in ps_f if p.get("sns_reels_status") == "blocked_instagram_excluded"]
    ck(n == 0 and len(blk_f) == 1 and blk_f[0].get("sns_reels_error") == "instagram_excluded_flyer"
       and len(fh_flyer.calls) == 0,
       "릴스 tick — content_type=flyer 행은 Instagram 게시 0 · blocked_instagram_excluded 기록")

    ck("def _instagram_content_blocked" in src and "def _instagram_blocked_result" in src
       and '"blocked": "instagram_excluded"' in src
       and 'content_type: str = ""' in src and 'content_type: str = "daily"' not in src
       and 'content_type: str = "product"' not in src and "content_type=ctype" in src
       and "blocked_instagram_excluded" in src,
       "정적 — Instagram 게이트(fail-closed 기본값 ''·blocked·tick 2차 방어) 배선")
    ck("정적 — Instagram 호출부 전수 content_type 전달(카드뉴스 info ×2 · 릴스 tick ctype)",
       'publish_instagram_carousel("gakkeum", caption, images, content_type="info")' in src
       and 'publish_instagram_carousel(CAROUSEL_FINDS_CHANNEL, caption, images, content_type="info")' in src
       and "content_type=ctype" in src)
    ck("def _threads_own_reply" in src and "def _threads_first_comment_call" in src
       and "THREADS_COMMENT_WAIT_TIMEOUT" in src and "THREADS_COMMENT_PUBLISH_TRIES" in src
       and "cannot be found" in src and "reply_status" in src and "replies_check" in src,
       "정적 — 첫 댓글 안정화(컨테이너 준비 대기·같은 컨테이너 publish 재시도·/replies 중복 차단) 배선")
    # ---------------------------------------------------------------- 2026-12-29 SG — Threads 본문 링크 0: 스킴 없는 맨 도메인까지
    for bad_domain in ("bitl.bz/NvUUlT", "link.coupang.com/a/jRJlPDIKVU", "s.click.aliexpress.com/e/_c4b8TxOR",
                       "hub.html", "naver.com", "bit.ly/abc", "ozip.me/FcJvfq9?af", "poery.me/t8hh7izdpg",
                       "test.co.kr", "a.me", "temp.bz"):
        ck(M._threads_has_link("소개 " + bad_domain + " 여기요"), "SG 맨 도메인 링크 감지 — " + bad_domain)
    for ok_text in ("가격·재고는 2026.12.29 기준이니 결제 전에 확인하세요.",
                    "4.9점 (리뷰 10) · 108 판매 · 1.55kg",
                    "e.g. U.S. A.M. etc. 참고하세요", "No.1 상품 · ver.2.0",
                    "2027.01.01 ~ 2027.02.14 운영", "주방정리 팁 좋아요 :)"):
        ck(not M._threads_has_link(ok_text), "SG 맨 도메인 오탐 0 — " + ok_text[:20])
    fh_bare = FakeHTTP(h_text)
    M._http = fh_bare
    r = M.publish_threads_text("comma", "소개 bitl.bz/NvUUlT")
    ck(r.get("ok") is False and r.get("blocked") == "body_has_link" and len(fh_bare.calls) == 0,
       "SG threads 본문 맨 도메인 링크 → blocked(body_has_link) · API 호출 0")
    r = M.publish_threads_text("comma", "소개 hub.html?ch=comma")
    ck(r.get("ok") is False and r.get("blocked") == "body_has_link" and len(fh_bare.calls) == 0,
       "SG threads 본문 hub.html 맨 도메인 링크 → blocked(body_has_link) · API 호출 0")
    ck("THREADS_BARE_DOMAIN_RE" in src and "def _threads_has_link" in src
       and "THREADS_BARE_DOMAIN_RE.search(raw)" in src,
       "SG 정적 — Threads 본문 링크 가드(스킴+맨 도메인) 배선")

    # ---------------------------------------------------------------- 13) 2026-12-29 FP — Threads 단일 이미지·영상 · 첫 댓글 복구 · 최근 글
    M._http = orig_http
    fpi = {"img": 0, "reply": 0}

    def h_fp_img(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            if data.get("reply_to_id") == "im1":
                fpi["reply"] += 1
                return {"ok": True, "status": 200, "json": {"id": "rc_i1"}, "error": ""}
            if data.get("media_type") == "IMAGE":
                fpi["img"] += 1
                return {"ok": True, "status": 200, "json": {"id": "ic_1"}, "error": ""}
        if method == "GET" and url.endswith("/ic_1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "GET" and url.endswith("/rc_i1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            if data.get("creation_id") == "rc_i1":
                return {"ok": True, "status": 200, "json": {"id": "rcm_1"}, "error": ""}
            return {"ok": True, "status": 200, "json": {"id": "im1"}, "error": ""}
        if method == "GET" and url.endswith("/im1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/IMG"}, "error": ""}
        if method == "GET" and url.endswith("/rcm_1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/IMG/1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_fp = FakeHTTP(h_fp_img)
    M._http = fh_fp
    r = M.publish_threads_image("comma", "본문 한 줄", "https://fishboy917.github.io/x/card.png")
    ck(r.get("ok") is True and r.get("media_id") == "im1" and r.get("media_type") == "image"
       and r.get("url") == "https://www.threads.com/@comma.seat/post/IMG",
       "FP threads 단일 이미지 게시 성공(IMAGE 컨테이너 → FINISHED → publish)")
    c0 = fh_fp.calls[0]
    ck(c0["data"].get("media_type") == "IMAGE" and c0["data"].get("image_url") == "https://fishboy917.github.io/x/card.png"
       and c0["data"].get("text") == "본문 한 줄", "FP 단일 이미지 컨테이너 파라미터(image_url·text)")
    ck(any(c["method"] == "GET" and c["url"].endswith("/ic_1") for c in fh_fp.calls),
       "FP 단일 이미지 준비(FINISHED) 대기")
    fh_fp2 = FakeHTTP(h_fp_img)
    M._http = fh_fp2
    r = M.publish_threads_image("comma", "본문", "https://x/card.png", FC_TEXT)
    ck(r.get("ok") is True and (r.get("first_comment") or {}).get("ok") is True
       and r["first_comment"].get("media_id") == "rcm_1" and fpi["img"] == 2 and fpi["reply"] == 1,
       "FP 단일 이미지 게시 뒤 자기 첫 댓글(reply_to_id=본문 media_id)")
    r = M.publish_threads_image("comma", "소개 https://example.com", "https://x/card.png")
    ck(r.get("ok") is False and r.get("blocked") == "body_has_link", "FP 단일 이미지 본문 링크 → blocked")
    r = M.publish_threads_image("comma", "가" * 501, "https://x/card.png")
    ck(r.get("ok") is False and r.get("blocked") == "text_too_long", "FP 단일 이미지 500자 초과 blocked")
    fh_fp3 = FakeHTTP(h_fp_img)
    M._http = fh_fp3
    r = M.publish_threads_image("comma", "본문", "")
    ck(r.get("ok") is False and r.get("error") == "missing_image_url" and len(fh_fp3.calls) == 0,
       "FP 단일 이미지 URL 없음 → 실패 · API 호출 0")
    r = M.publish_threads_image("vector", "본문", "https://x/card.png")
    ck(r.get("ok") is False and r.get("blocked") == "unknown_channel", "FP 단일 이미지 계정 없는 채널 blocked")

    # 영상 게시 — VIDEO 컨테이너 · 준비 대기
    def h_fp_vid(idx, method, url, params, data):
        if method == "POST" and url.endswith("/29792375437071670/threads") and data.get("media_type") == "VIDEO":
            return {"ok": True, "status": 200, "json": {"id": "vc_1"}, "error": ""}
        if method == "GET" and url.endswith("/vc_1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads_publish"):
            return {"ok": True, "status": 200, "json": {"id": "vm_1"}, "error": ""}
        if method == "GET" and url.endswith("/vm_1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/VID"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_fpv = FakeHTTP(h_fp_vid)
    M._http = fh_fpv
    r = M.publish_threads_video("comma", "영상 본문", "https://fishboy917.github.io/x/v.mp4")
    ck(r.get("ok") is True and r.get("media_id") == "vm_1" and r.get("media_type") == "video",
       "FP threads 영상 게시 성공(VIDEO → FINISHED → publish)")
    ck(fh_fpv.calls[0]["data"].get("media_type") == "VIDEO"
       and fh_fpv.calls[0]["data"].get("video_url") == "https://fishboy917.github.io/x/v.mp4"
       and fh_fpv.calls[0]["data"].get("text") == "영상 본문",
       "FP 영상 컨테이너 파라미터(video_url·text)")

    def h_fp_vid_err(idx, method, url, params, data):
        if method == "POST" and url.endswith("/threads") and data.get("media_type") == "VIDEO":
            return {"ok": True, "status": 200, "json": {"id": "vc_2"}, "error": ""}
        if method == "GET" and url.endswith("/vc_2"):
            return {"ok": True, "status": 200, "json": {"status": "ERROR", "error_message": "VIDEO_PROCESS_FAILED"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fp_vid_err)
    r = M.publish_threads_video("comma", "본문", "https://x/v.mp4")
    ck(r.get("ok") is False and "status:" in str(r.get("error")), "FP 영상 컨테이너 ERROR → 게시 안 함(fail-closed)")
    M._http = FakeHTTP(h_fp_vid)
    r = M.publish_threads_video("comma", "본문", "")
    ck(r.get("ok") is False and r.get("error") == "missing_video_url", "FP 영상 URL 없음 실패")

    # ---------------------------------------------------------------- 13b) 2026-12-30 FL — 전단지 본문 맨 끝 링크 1개 직접 표시(allow_body_link)
    ck(M._threads_body_link_problem("본문\n\nhttps://link.coupang.com/a/X1", allow_body_link=True) == ""
       and M._threads_body_link_problem("본문\n\nhttps://link.coupang.com/a/X1\n\n끝", allow_body_link=True) == "body_link_not_last"
       and M._threads_body_link_problem("본문 https://link.coupang.com/a/X1\nhttps://link.coupang.com/a/X1", allow_body_link=True) == "too_many_links"
       and M._threads_body_link_problem("본문만", allow_body_link=True) == "body_link_missing"
       and M._threads_body_link_problem("본문만") == ""
       and M._threads_body_link_problem("본문 https://link.coupang.com/a/X1") == "body_has_link"
       and M._threads_body_link_problem("소개 bitl.bz/NvUUlT", allow_body_link=True) == "body_link_not_last",
       "FL 본문 링크 규칙 헬퍼 — allow_body_link=True 맨 끝 링크 1개만 · 기본은 링크 0(body_has_link)")
    fh_fl = FakeHTTP(h_fp_img)
    M._http = fh_fl
    r = M.publish_threads_image("comma", "전단지 본문\n\n#광고\n\nhttps://link.coupang.com/a/X1", "https://x/card.png", "", allow_body_link=True)
    ck(r.get("ok") is True and r.get("media_type") == "image" and not r.get("first_comment")
       and any(c["method"] == "POST" and c["data"].get("text") == "전단지 본문\n\n#광고\n\nhttps://link.coupang.com/a/X1" for c in fh_fl.calls),
       "FL 단일 이미지 allow_body_link=True — 본문 맨 끝 링크 1개 게시 성공")
    ck(not any((c.get("data") or {}).get("reply_to_id") for c in fh_fl.calls),
       "FL allow_body_link=True — reply_to_id 첫 댓글 호출 0(중복 링크 없음)")
    for _body, _code in (("본문 https://link.coupang.com/a/X1\nhttps://link.coupang.com/a/X1", "too_many_links"),
                         ("https://link.coupang.com/a/X1\n본문", "body_link_not_last"),
                         ("본문만", "body_link_missing")):
        fh_flb = FakeHTTP(h_fp_img)
        M._http = fh_flb
        r = M.publish_threads_image("comma", _body, "https://x/card.png", "", allow_body_link=True)
        ck(r.get("ok") is False and r.get("blocked") == _code and len(fh_flb.calls) == 0,
           "FL 단일 이미지 allow_body_link=True 차단(" + _code + ") · API 호출 0")
    fh_flv = FakeHTTP(h_fp_vid)
    M._http = fh_flv
    r = M.publish_threads_video("comma", "영상 전단지\n\nhttps://link.coupang.com/a/X1", "https://x/v.mp4", "", allow_body_link=True)
    ck(r.get("ok") is True and r.get("media_type") == "video", "FL 단일 영상 allow_body_link=True — 본문 맨 끝 링크 1개 게시 성공")
    fh_flv2 = FakeHTTP(h_fp_vid)
    M._http = fh_flv2
    r = M.publish_threads_video("comma", "https://link.coupang.com/a/X1\nhttps://link.coupang.com/a/X1", "https://x/v.mp4", "", allow_body_link=True)
    ck(r.get("ok") is False and r.get("blocked") == "too_many_links" and len(fh_flv2.calls) == 0,
       "FL 단일 영상 allow_body_link=True 링크 2개 → blocked · API 호출 0")

    # threads_first_comment — 이미 있으면 채택(중복 0), 없으면 1회 게시(본문 재게시 없음)
    def h_fp_fc_exist(idx, method, url, params, data):
        if method == "GET" and url.endswith("/mm1/replies"):
            return {"ok": True, "status": 200, "json": {"data": [
                {"id": "ex1", "username": "comma.seat", "text": FC_TEXT.replace("#광고", "광고"),
                 "permalink": "https://www.threads.com/@comma.seat/post/MM/1"}]}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_fce = FakeHTTP(h_fp_fc_exist)
    M._http = fh_fce
    r = M.threads_first_comment("comma", "mm1", FC_TEXT)
    ck(r.get("ok") is True and r.get("already") is True and r.get("media_id") == "ex1"
       and not any(c["method"] == "POST" for c in fh_fce.calls),
       "FP threads_first_comment — /replies 에 이미 있으면 채택(게시 0)")

    fcx = {"post": 0}

    def h_fp_fc_new(idx, method, url, params, data):
        if method == "GET" and url.endswith("/mm2/replies"):
            return {"ok": True, "status": 200, "json": {"data": []}, "error": ""}
        if method == "POST" and url.endswith("/29792375437071670/threads") and data.get("reply_to_id") == "mm2":
            fcx["post"] += 1
            return {"ok": True, "status": 200, "json": {"id": "fcx_c1"}, "error": ""}
        if method == "GET" and url.endswith("/fcx_c1"):
            return {"ok": True, "status": 200, "json": {"status": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/threads_publish") and data.get("creation_id") == "fcx_c1":
            return {"ok": True, "status": 200, "json": {"id": "fcx_m1"}, "error": ""}
        if method == "GET" and url.endswith("/fcx_m1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.threads.com/@comma.seat/post/MM2/1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    fh_fcn = FakeHTTP(h_fp_fc_new)
    M._http = fh_fcn
    r = M.threads_first_comment("comma", "mm2", FC_TEXT)
    ck(r.get("ok") is True and r.get("already") is False and r.get("media_id") == "fcx_m1" and fcx["post"] == 1,
       "FP threads_first_comment — 없으면 reply_to_id 1회 게시(already=False)")

    # threads_find_own_reply — 읽기만(게시 0)
    M._http = FakeHTTP(h_fp_fc_exist)
    r = M.threads_find_own_reply("comma", "mm1", FC_TEXT)
    ck(r.get("ok") is True and r.get("found") is True and r.get("media_id") == "ex1",
       "FP threads_find_own_reply — 내 첫 댓글 찾음")
    M._http = FakeHTTP(h_fp_fc_new)
    r = M.threads_find_own_reply("comma", "mm2", FC_TEXT)
    ck(r.get("ok") is True and r.get("found") is False and fcx["post"] == 1,
       "FP threads_find_own_reply — 없음(found=False) · 게시 0")
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": False, "status": 500, "json": {}, "error": "down"})
    r = M.threads_find_own_reply("comma", "mm2", FC_TEXT)
    ck(r.get("ok") is False and r.get("found") is False, "FP threads_find_own_reply — 확인 실패 ok=False")

    # threads_recent_posts — /me/threads
    def h_fp_recent(idx, method, url, params, data):
        if method == "GET" and url.endswith("/me/threads"):
            return {"ok": True, "status": 200, "json": {"data": [
                {"id": "p1", "text": "글 하나", "permalink": "https://www.threads.com/@comma.seat/post/P1", "timestamp": "2026-12-29T01:00:00+0000"},
                {"id": "p2", "text": "글 둘", "permalink": "https://www.threads.com/@comma.seat/post/P2", "timestamp": "2026-12-29T02:00:00+0000"}]}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    M._http = FakeHTTP(h_fp_recent)
    r = M.threads_recent_posts("comma", limit=5)
    ck(r.get("ok") is True and len(r.get("posts") or []) == 2
       and r["posts"][0].get("permalink") == "https://www.threads.com/@comma.seat/post/P1",
       "FP threads_recent_posts — 최근 글 2건 파싱")
    M._http = FakeHTTP(lambda i, m, u, p, d: {"ok": False, "status": 429, "json": {}, "error": "rate limited"})
    r = M.threads_recent_posts("comma")
    ck(r.get("ok") is False and r.get("posts") == [], "FP threads_recent_posts — 오류 → ok=False posts=[]")

    ck("def publish_threads_image" in src and "def publish_threads_video" in src and "THREADS_VIDEO_WAIT_TIMEOUT" in src,
       "FP 정적 — 단일 미디어 2함수 · 영상 대기 상수 배선")
    ck('"media_type": "IMAGE", "image_url": url, "text": body' in src
       and '"media_type": "VIDEO", "video_url": url, "text": body' in src,
       "FP 정적 — 컨테이너 파라미터(IMAGE·VIDEO + text)")
    ck("def threads_first_comment" in src and "def threads_find_own_reply" in src and "def threads_recent_posts" in src
       and "/me/threads" in src and "already" in src,
       "FP 정적 — 첫 댓글 복구(중복 확인) · 최근 글 조회(/me/threads) 배선")
    ck("def _threads_body_link_problem" in src and "allow_body_link" in src
       and "def publish_threads_image(channel: str, text: str, image_url: str, first_comment: str = \"\", *," in src
       and "def publish_threads_video(channel: str, text: str, video_url: str, first_comment: str = \"\", *," in src
       and 'link_problem = _threads_body_link_problem(body, allow_body_link=allow_body_link)' in src,
       "FL 정적 — 전단지 단일 미디어 allow_body_link(기본 False · 본문 링크 0 불변) 배선")
finally:
    M._http = orig_http
    M.upload_cardnews_images = orig_upload
    mw_messages.insert_reply = orig_insert_reply

print(f"SELFCHECK {'OK' if not F else 'FAIL'} {N[0] - len(F)}/{N[0]}")
if F:
    for f in F:
        print(" -", f)
    sys.exit(1)
sys.exit(0)
