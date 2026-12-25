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
for _k in ("SNS_PUBLISH_MODE", "SNS_CAROUSEL_ENABLED", "META_GRAPH_VERSION"):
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
KST = timezone(timedelta(hours=9))

F = []
N = [0]
ck = lambda ok, name="": (N.__setitem__(0, N[0] + 1), (ok or F.append(name or f"check {N[0]}")))


class FakeDB:
    def __init__(self, rows=None, claim_ok=True, log_exists=False, stale_rows=None, stale_ok=True):
        self.rows = rows or []
        self.claim_ok = claim_ok
        self.log_exists = log_exists
        self.stale_rows = stale_rows or []
        self.stale_ok = stale_ok
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.mp4_reviews" in sql and "as due_at" in sql:
            return [{"rows": self.rows}]
        if "from public.mp4_reviews" in sql and "= 'posting'" in sql:
            return [{"rows": self.stale_rows}]
        if "returning id::text as id" in sql and "sns_carousel_claim_at','') =" in sql:
            # stale 점유 해제(조건부 UPDATE) — stale_ok False 면 그 사이 상태가 바뀐 것으로 본다
            if not self.stale_ok:
                return []
            m = re.search(r"where id = '([0-9a-f-]+)'", sql)
            return [{"id": m.group(1) if m else "x"}]
        if "returning id::text as id" in sql and "posting" in sql:
            if not self.claim_ok:
                return []
            m = re.search(r"where id = '([0-9a-f-]+)'", sql)
            return [{"id": m.group(1) if m else "x"}]
        if "from public.sns_logs where channel = 'gakkeum' and kind = 'daily'" in sql:
            return [{"x": 1}] if self.log_exists else []
        if "from public.sns_logs where channel = 'commafinds' and kind = 'daily'" in sql:
            return [{"x": 1}] if self.log_exists else []
        if "insert into public.sns_logs" in sql:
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
    for q in (p, p.with_name(p.name + ".bak")):
        if q.exists():
            q.unlink()
    for k in ("SNS_PUBLISH_MODE", "SNS_CAROUSEL_ENABLED"):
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
    r = M.publish_instagram_carousel("gakkeum", "인스타 캡션", IMGS)
    ck(r.get("ok") and r.get("url") == "https://www.instagram.com/p/XYZ/" and r.get("media_id") == "im1",
       "instagram 캐러셀 성공")
    ck(igc["poll"] == 2, "instagram status_code 우선 — IN_PROGRESS→FINISHED(status 설명 문장 무시)")
    par = [c for c in fh.calls if c["data"].get("media_type") == "CAROUSEL"][0]
    ck(par["data"].get("children") == "ic1,ic2,ic3,ic4,ic5,ic6,ic7" and par["data"].get("caption") == "인스타 캡션",
       "instagram 캐러셀 children·caption")
    ck(any(c["url"].endswith("/media_publish") and c["data"].get("creation_id") == "ip1" for c in fh.calls),
       "instagram media_publish creation_id")
    r = M.publish_instagram_carousel("comma", "x", [f"u{i}" for i in range(11)])
    ck(r.get("ok") is False and "carousel_count" in str(r.get("error")), "instagram 캐러셀 10장 초과 거부")
    os.environ.pop("INSTAGRAM_TOKEN_COMMA_SEAT", None)
    r = M.publish_instagram_carousel("comma", "x", IMGS)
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
       and "'daily'" in log_sql[0] and "'threads'" in log_sql[0] and "'routine'" in log_sql[0]
       and "https://www.threads.com/@comma.seat/post/T1" in log_sql[0]
       and "https://www.instagram.com/p/IG1/" in log_sql[0]
       and "https://www.threads.com/@alzzajikgu/post/AZ1" in log_sql[1]
       and "https://www.instagram.com/p/AZIG1/" in log_sql[1],
       "sns_logs daily 2행 — @comma.seat(gakkeum)·@alzzajikgu(commafinds) 각 1행")
    ck(any(p.get("sns_carousel_threads", {}).get("ok") for p in ps) and any(p.get("sns_carousel_instagram", {}).get("ok") for p in ps),
       "플랫폼 성공 직후 진행 저장")
    ck(any(p.get("sns_carousel_threads_finds", {}).get("ok") for p in ps)
       and any(p.get("sns_carousel_instagram_finds", {}).get("ok") for p in ps),
       "@alzzajikgu 성공 직후 진행 저장(threads_finds·instagram_finds)")
    # 2026-12-25 AZ — @alzzajikgu 도 같은 7장 · 그 계정 ID·토큰으로 호출
    az_threads = [c for c in fh.calls if c["url"].startswith(M.THREADS_API)
                  and ("29353970524301985" in c["url"] or c["url"].endswith("finds"))]
    az_ig = [c for c in fh.calls if c["url"].startswith(M.GRAPH_API)
             and ("17841455884859740" in c["url"] or c["url"].endswith("finds"))]
    _tok = lambda c: c["data"].get("access_token") or c["params"].get("access_token") or ""
    ck(len([c for c in az_threads if c["data"].get("media_type") == "IMAGE"]) == 7
       and all(_tok(c) == "tok-finds" for c in az_threads)
       and any(c["method"] == "POST" and c["url"].endswith("/29353970524301985/threads")
               and c["data"].get("media_type") == "CAROUSEL"
               and str(c["data"].get("children", "")).startswith("tifinds") for c in az_threads),
       "@alzzajikgu Threads 캐러셀 7장 · THREADS_TOKEN_ALZZAJIKGU · 계정 29353970524301985")
    ck(len([c for c in az_ig if c["data"].get("is_carousel_item") == "true"]) == 7
       and all(_tok(c) == "ig-finds" for c in az_ig)
       and any(c["url"].endswith("/17841455884859740/media") and c["data"].get("media_type") == "CAROUSEL" for c in az_ig),
       "@alzzajikgu Instagram 캐러셀 7장 · INSTAGRAM_TOKEN_ALZZAJIKGU · 계정 17841455884859740")
    ck(any(p.get("sns_carousel", {}).get("threads_finds", {}).get("url") == "https://www.threads.com/@alzzajikgu/post/AZ1" for p in ps)
       and any(p.get("sns_carousel", {}).get("instagram_finds", {}).get("ok") for p in ps),
       "sns_carousel 요약에 @alzzajikgu 포함")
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

    M._http = FakeHTTP(h_partial)
    db_p = FakeDB(rows=[mrow])
    n = M.tick_cardnews_carousel(db_p, datetime(2027, 2, 14, 17, 5, tzinfo=KST))
    ps = patches(db_p)
    fail1 = [p for p in ps if p.get("sns_carousel_status") == "failed"]
    ck(n == 0 and len(fail1) == 1 and fail1[0].get("sns_carousel_attempts") == 1
       and fail1[0].get("sns_carousel_next_at", "").startswith("2027-02-14T17:10"), "실패 → attempts 1 · 5분 뒤 재시도(next_at)")
    ck(any(p.get("sns_carousel_threads", {}).get("ok") for p in ps), "Threads 성공분을 실패 패치에도 저장")
    ck(any(p.get("sns_carousel_threads_finds", {}).get("ok") for p in ps),
       "@alzzajikgu Threads 성공분도 실패 패치에 저장")
    ck(not any("insert into public.sns_logs" in s for s in db_p.sqls), "부분 성공은 sns_logs 기록 안 함")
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
    ck(M.tick(FakeDB(), datetime(2026, 12, 25, 9, 0, tzinfo=KST)) == {"carousels": 0}, "tick 반환")
    M._http = orig_http
    mw_messages.insert_reply = orig_insert_reply

    # ---------------------------------------------------------------- 8) 배선(텍스트 검사)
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
       and "publish_threads_carousel(CAROUSEL_FINDS_CHANNEL" in src
       and "publish_instagram_carousel(CAROUSEL_FINDS_CHANNEL" in src, "@alzzajikgu 캐러셀 추가 배선")
    ck("sns_carousel_threads_finds" in src and "sns_carousel_instagram_finds" in src, "@alzzajikgu 진행 저장 키")
    ck("_log_cardnews_sns(db, row, res, atom, channel=CAROUSEL_FINDS_CHANNEL)" in src
       and "def _sns_log_exists(db, review_id: str, channel: str = \"gakkeum\")" in src,
       "계정별 sns_logs 기록 배선")

    import mw_sns_post as P
    psrc = inspect.getsource(P)
    ck("from mw_meta_api import publish_mode, publish_threads_text" in psrc, "mw_sns_post API 분기 import")
    ck('if publish_mode() == "api":' in psrc and "publish_threads_text(row.get" in psrc, "mw_sns_post api 경로")
    ck("_meta_tick(db, now)" in psrc and "from mw_meta_api import tick as meta_tick" in psrc, "post_pending_sns tick 배선")
    ck(psrc.find("_meta_tick(db, now)") < psrc.find("if APPROVAL_GATE:"), "tick이 게이트보다 먼저")
    ck("channel={lit(row.get('channel') or '')}" in psrc, "blocked 알림 24시간 중복 방지 채널 구분")
    sh = (HERE / "mw_selfheal.py").read_text(encoding="utf-8")
    ck("from mw_meta_api import tick_token_refresh" in sh and "tick_token_refresh(db, now)" in sh,
       "mw_selfheal 토큰 연장 배선")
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
