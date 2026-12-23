# -*- coding: utf-8 -*-
"""selfcheck_comment_bot.py — 유튜브 6채널 댓글 봇(mw_comment_bot.py) 오프라인 자체 점검(30항목).

네트워크·실 DB·실 YouTube 호출 없음 — FakeDB 와 unittest.mock.patch 만 사용한다.
patch 대상: C.fetch_threads · C.classify_llm · C._thread_has_our_reply · C.get_access_token ·
            C.verify_channel · C.insert_reply · C.invalidate_token_cache · C.insert_message
통과 → SELFCHECK OK 30/30 · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_comment_bot as C  # noqa: E402
from mw_channel_config import CHANNEL_NAMES, CHANNEL_ORDER  # noqa: E402
from mw_core import KST  # noqa: E402

fails = []
passed = 0
total = 0

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=KST)
HOUR = timedelta(hours=1)
GOOD_KO = "감사합니다! 안전 운행하세요 🛵"
GOOD_EN = "Thanks for watching! Ride safe 🛵"


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ---------------------------------------------------------------- FakeDB
CHANNELS = [{"key": k, "name": CHANNEL_NAMES.get(k, k), "channel_id": "UC_" + k, "ord": i + 1}
            for i, k in enumerate(CHANNEL_ORDER)]
CH_IDS = {c["key"]: c["channel_id"] for c in CHANNELS}


def _unlit(text):
    return text.replace("''", "'")


def _split_values(text):
    """최상위 콤마로만 나눈다 — 따옴표 안 콤마는 보존."""
    out, cur, in_q, i = [], [], False, 0
    while i < len(text):
        ch = text[i]
        if in_q:
            cur.append(ch)
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    cur.append("'")
                    i += 1
                else:
                    in_q = False
        elif ch == "'":
            in_q = True
            cur.append(ch)
        elif ch == ",":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def _decode_token(tok):
    tok = tok.strip()
    if tok.lower() == "null":
        return None
    m = re.match(r"^'(.*)'(?:::[\w]+)?$", tok, re.S)
    if m:
        return _unlit(m.group(1))
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    return tok


class FakeDB:
    """mw_comment_bot 이 쓰는 SQL 모양만 흉내 내는 가짜 DB(public.yt_comment_bot · lab_settings)."""

    def __init__(self, settings=None, rows=None, video_rows=None, api_key="test-key"):
        self.settings = dict(settings or {})
        self.rows = list(rows or [])   # 시험에서 넘긴 행 객체를 그대로 공유한다
        self.video_rows = list(video_rows or [])
        self.api_key = api_key
        self.seq = 0
        self.calls = []

    # --- 조회 도우미
    def _find(self, rid):
        return next((r for r in self.rows if str(r.get("id")) == str(rid)), None)

    def q(self, sql):
        self.calls.append(sql)
        if "app_private.yt_api_key()" in sql:
            return [{"k": self.api_key}]
        if "app_private.yt_channels()" in sql:
            return [{"rows": CHANNELS}]
        if "from public.lab_settings where key =" in sql:
            m = re.search(r"where key = '((?:[^']|'')*)'", sql)
            key = _unlit(m.group(1)) if m else ""
            if key in self.settings:
                return [{"v": json.dumps(self.settings[key], ensure_ascii=False)}]
            return []
        if "insert into public.lab_settings" in sql:
            m = re.search(r"values \('((?:[^']|'')*)', '((?:[^']|'')*)'::jsonb", sql)
            if m:
                self.settings[_unlit(m.group(1))] = json.loads(_unlit(m.group(2)))
            return []
        if "insert into public.yt_comment_bot" in sql:
            m = re.search(r"insert into public\.yt_comment_bot \(([^)]*)\) values \((.*)\) on conflict", sql, re.S)
            if not m:
                return []
            cols = [c.strip() for c in m.group(1).split(",")]
            vals = [_decode_token(t) for t in _split_values(m.group(2))]
            row = dict(zip(cols, vals))
            if any(str(r.get("thread_id")) == str(row.get("thread_id")) for r in self.rows):
                return []  # on conflict (thread_id) do nothing
            self.seq += 1
            row["id"] = "r%03d" % self.seq
            self.rows.append(row)
            return [{"id": row["id"]}]
        if "update public.yt_comment_bot set" in sql:
            m = re.search(r"update public\.yt_comment_bot set (.*) where id = '((?:[^']|'')*)'::uuid", sql, re.S)
            if not m:
                return []
            row = self._find(_unlit(m.group(2)))
            if row is None:
                return []
            for part in _split_values(m.group(1)):
                if "=" not in part:
                    continue
                key, val = part.split("=", 1)
                key = key.strip()
                if key == "updated_at":
                    continue
                row[key] = _decode_token(val.strip())
            return []
        if "where status in ('failed', 'new')" in sql:
            rows = [r for r in self.rows if r.get("status") in ("failed", "new")]
            rows.sort(key=lambda r: str(r.get("created_at") or ""))
            return [{"rows": rows}]
        if "status = 'held' and notified_at is null" in sql:
            rows = [r for r in self.rows if r.get("status") == "held" and not r.get("notified_at")]
            rows.sort(key=lambda r: str(r.get("created_at") or ""))
            return [{"rows": rows[:5]}]
        if "group by channel" in sql:
            m = re.search(r"replied_at >= '((?:[^']|'')*)'::timestamptz", sql)
            cutoff = _unlit(m.group(1)) if m else ""
            counts = {}
            for r in self.rows:
                if r.get("status") == "replied" and r.get("replied_at") and str(r["replied_at"]) >= cutoff:
                    counts[r.get("channel") or ""] = counts.get(r.get("channel") or "", 0) + 1
            return [{"rows": [{"channel": k, "n": v} for k, v in counts.items()]}]
        if "select count(*)::int as n from public.yt_comment_bot where llm_used_at >=" in sql:
            m = re.search(r"llm_used_at >= '((?:[^']|'')*)'::timestamptz", sql)
            cutoff = _unlit(m.group(1)) if m else ""
            n = sum(1 for r in self.rows if r.get("llm_used_at") and str(r["llm_used_at"]) >= cutoff)
            return [{"n": n}]
        if "select thread_id from public.yt_comment_bot where thread_id in" in sql:
            m = re.search(r"where thread_id in \((.*)\)\) t", sql)
            ids = [_decode_token(t) for t in _split_values(m.group(1))] if m else []
            out = [{"thread_id": r.get("thread_id")} for r in self.rows if r.get("thread_id") in ids]
            return [{"rows": out}]
        if "from public.mp4_reviews where upload_video_id in" in sql:
            m = re.search(r"where upload_video_id in \((.*)\)\) t", sql)
            ids = [_decode_token(t) for t in _split_values(m.group(1))] if m else []
            return [{"rows": [v for v in self.video_rows if v.get("upload_video_id") in ids]}]
        return []


# ---------------------------------------------------------------- 시험 재료
def _thread(tid, author, text, channel_id="UC_vector", video_id="vid1", replies=None,
            published="2026-12-23T05:00:00Z", name="시청자"):
    item = {
        "id": tid,
        "snippet": {
            "videoId": video_id,
            "topLevelComment": {"snippet": {
                "textOriginal": text,
                "authorChannelId": {"value": author},
                "authorDisplayName": name,
                "publishedAt": published,
            }},
        },
    }
    if replies is not None:
        item["replies"] = {"comments": [
            {"snippet": {"authorChannelId": {"value": a}, "publishedAt": p}} for a, p in replies]}
    return item


def _row(rid, **kw):
    base = {
        "id": rid, "created_at": "2026-12-23T14:00:00+09:00", "updated_at": "2026-12-23T14:00:00+09:00",
        "channel": "vector", "video_id": "vid1", "video_title": "테스트 영상",
        "thread_id": "t-" + str(rid), "author_channel_id": "UC_visitor", "author_name": "시청자",
        "comment_text": "감사합니다!", "commented_at": "2026-12-23T05:00:00Z",
        "verdict": "auto", "reason": "thanks_kw", "status": "new", "reply_text": GOOD_KO,
        "reply_comment_id": "", "attempts": 0, "error": "",
        "llm_used_at": None, "notified_at": None, "replied_at": None,
    }
    base.update(kw)
    return base


def _enabled(**extra):
    settings = {"comment_bot.enabled": True}
    settings.update(extra)
    return settings


def _oauth(code, reason):
    return C.YouTubeOAuthError("보냄 실패", code=code, reason=reason)


def run_tick(db, now=NOW, fetch=None, llm=None, has_reply=None, insert=None, send=None,
             verify=None, token="tok"):
    """tick_comment_bot 1회 — 바깥 호출 전부 모의. 반환 (결과, 호출기록)."""
    calls = {"llm": [], "insert": [], "invalidate": [], "send": []}

    def _fetch(api_key, cid):
        return fetch(api_key, cid) if callable(fetch) else (fetch or {}).get(cid, [])

    def _llm(channel, title, context, text):
        calls["llm"].append(text)
        if callable(llm):
            return llm(channel, title, context, text)
        if isinstance(llm, dict):
            return dict(llm)
        return {"verdict": "hold", "reason": "llm_hold", "reply": ""}

    def _has(api_key, channel_id, thread_id):
        if callable(has_reply):
            return has_reply(api_key, channel_id, thread_id)
        if isinstance(has_reply, tuple):
            return has_reply
        return ("", "")

    def _insert(_token, parent_id, text):
        calls["insert"].append((parent_id, text))
        if isinstance(insert, Exception):
            raise insert
        if callable(insert):
            return insert(_token, parent_id, text)
        return insert or "rc-1"

    def _send(_db, _agent, body, task_id=None, gem=""):
        calls["send"].append(body)
        if isinstance(send, Exception):
            raise send
        if callable(send):
            return send(body)
        return "msg-1"

    def _inv(channel="", account=""):
        calls["invalidate"].append(channel)

    with patch.object(C, "fetch_threads", side_effect=_fetch), \
         patch.object(C, "classify_llm", side_effect=_llm), \
         patch.object(C, "_thread_has_our_reply", side_effect=_has), \
         patch.object(C, "get_access_token", return_value=token), \
         patch.object(C, "verify_channel", return_value=verify or {"ok": True}), \
         patch.object(C, "insert_reply", side_effect=_insert), \
         patch.object(C, "invalidate_token_cache", side_effect=_inv), \
         patch.object(C, "insert_message", side_effect=_send):
        out = C.tick_comment_bot(db, now)
    return out, calls


def _replied_rows(n, channel="vector", day="2026-12-23"):
    return [_row(f"rep{i}", thread_id=f"t-rep{i}", status="replied", channel=channel,
                 replied_at=f"{day}T01:00:00+09:00") for i in range(n)]


# ================================================================ ①~⑩
def t01_optin():
    db = FakeDB(settings={})
    out, _ = run_tick(db)
    ok1 = out == {"skipped": "disabled"} and not any("yt_comment_bot" in s for s in db.calls)
    db2 = FakeDB(settings={"comment_bot.enabled": False})
    out2, _ = run_tick(db2)
    db3 = FakeDB(settings={"comment_bot.enabled": "true"})
    out3, _ = run_tick(db3)
    check("① 옵트인(키 없음·false·문자열 true → 비활성)", ok1 and out2 == {"skipped": "disabled"}
          and out3 == {"skipped": "disabled"})


def t02_gap():
    gap_state = {"last_poll_at": "2026-12-23T14:30:00+09:00"}
    db = FakeDB(settings=_enabled(**{"comment_bot.state": gap_state}))
    out, _ = run_tick(db)
    old_state = {"last_poll_at": "2026-12-23T13:00:00+09:00"}
    db2 = FakeDB(settings=_enabled(**{"comment_bot.state": old_state}))
    out2, _ = run_tick(db2)
    check("② 1시간 간격 게이트(POLL_GAP_SEC=3600)", C.POLL_GAP_SEC == 3600
          and out == {"skipped": "gap"} and out2.get("skipped") != "gap",
          f"{out} {out2}")


def t03_own_channel():
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-own", "UC_vector", "고정댓글입니다")]}
    out, calls = run_tick(db, fetch=fetch)
    row = db.rows[0] if db.rows else {}
    check("③ 우리 채널(고정댓글) skip", row.get("verdict") == "skip" and row.get("reason") == "own_channel"
          and row.get("status") == "skipped" and not calls["insert"], str(row)[:160])


def t04_already_answered():
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-ans", "UC_visitor", "감사합니다",
                                   replies=[("UC_vector", "2026-12-22T00:00:00Z")])]}
    out, calls = run_tick(db, fetch=fetch)
    row = db.rows[0] if db.rows else {}
    check("④ 이미 답한 스레드 skip", row.get("reason") == "already_answered"
          and row.get("status") == "skipped" and not calls["insert"], str(row)[:160])


def t05_sensitive_before_spam():
    rule = C.classify_rule("환불 문의드려요 https://example.com/refund")
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-ref", "UC_visitor", "환불해 주세요 https://example.com/refund")]}
    out, calls = run_tick(db, fetch=fetch)
    row = db.rows[0] if db.rows else {}
    check("⑤ 민감 정규식(링크 섞인 환불) → held(스팸보다 먼저)", rule == ("hold", "sensitive_kw")
          and row.get("status") == "held" and row.get("reason") == "sensitive_kw"
          and not calls["insert"] and len(calls["send"]) == 1, f"{rule} {str(row)[:120]}")


def t06_spam():
    rule = C.classify_rule("비트코인 대출 정보 https://spam.example")
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-spam", "UC_visitor", "비트코인 대출 정보 https://spam.example")]}
    out, calls = run_tick(db, fetch=fetch)
    row = db.rows[0] if db.rows else {}
    check("⑥ 스팸 정규식 → skipped", rule == ("spam", "spam_kw") and row.get("status") == "skipped"
          and row.get("reason") == "spam_kw" and not calls["insert"], f"{rule} {str(row)[:120]}")


def t07_thanks_auto():
    rule = C.classify_rule("감사합니다!")
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-thx", "UC_visitor", "감사합니다!")]}
    out, calls = run_tick(db, fetch=fetch)
    row = db.rows[0] if db.rows else {}
    check("⑦ 감사 정규식 → auto 답글 1회", rule == ("auto", "thanks_kw") and row.get("status") == "replied"
          and len(calls["insert"]) == 1 and row.get("reply_comment_id") == "rc-1", str(row)[:160])


def t08_llm_parse_fail():
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-q", "UC_visitor", "이 영상 어디서 찍었어요?")]}
    out, calls = run_tick(db, fetch=fetch, llm={"verdict": "hold", "reason": "llm_parse", "reply": ""})
    row = db.rows[0] if db.rows else {}
    direct = C._llm_result("이건 JSON 이 아니에요")
    check("⑧ LLM 파싱 실패 → held(llm_parse)", row.get("status") == "held" and row.get("reason") == "llm_parse"
          and direct.get("verdict") == "hold" and direct.get("reason") == "llm_parse"
          and not calls["insert"], str(row)[:160])


def t09_thread_unique():
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-dup", "UC_visitor", "감사합니다!")]}
    out1, c1 = run_tick(db, fetch=fetch)
    out2, c2 = run_tick(db, now=NOW + 2 * HOUR, fetch=fetch)
    out3, c3 = run_tick(db, now=NOW + 4 * HOUR, fetch=fetch)
    again = C._insert_row(db, {"channel": "vector", "thread_id": "t-dup"})
    check("⑨ thread_id 중복 insert 방지", len(db.rows) == 1 and len(c2["insert"]) == 0
          and len(c3["insert"]) == 0 and again is None and len(c1["insert"]) == 1,
          f"rows={len(db.rows)} c1={c1['insert']} c2={c2['insert']} again={again}")


def t10_daily_cap_then_next_poll():
    rows = _replied_rows(20)  # 오늘 전체 20건 = 상한
    db = FakeDB(settings=_enabled(), rows=rows)
    fetch = {"UC_vector": [_thread("t-cap", "UC_visitor", "감사합니다!")]}
    out1, c1 = run_tick(db, fetch=fetch)
    row = next(r for r in db.rows if r.get("thread_id") == "t-cap")
    ok1 = row.get("status") == "new" and row.get("reason") == "daily_cap" and row.get("verdict") == "auto" \
        and row.get("reply_text") and not c1["insert"]
    for r in rows:  # 다음 날 — 상한 풀림
        r["replied_at"] = "2026-12-22T01:00:00+09:00"
    out2, c2 = run_tick(db, now=NOW + HOUR)
    ok2 = row.get("status") == "replied" and len(c2["insert"]) == 1
    check("⑩ 일일 상한 초과 → new(daily_cap) → 다음 폴에 게시", ok1 and ok2, f"{ok1} {ok2} {str(row)[:140]}")


def t11_cooldown_per_channel():
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread(f"t-cd{i}", "UC_visitor", "감사합니다!") for i in range(3)]}
    out1, c1 = run_tick(db, fetch=fetch)
    new_row = next((r for r in db.rows if r.get("reason") == "cooldown"), None)
    ok1 = len(c1["insert"]) == 2 and new_row is not None and new_row.get("status") == "new"
    out2, c2 = run_tick(db, now=NOW + HOUR)
    ok2 = len(c2["insert"]) == 1 and new_row.get("status") == "replied"
    check("⑪ 쿨다운(채널당 폴 2건) 초과 → new(cooldown) → 다음 폴 게시", ok1 and ok2,
          f"c1={len(c1['insert'])} c2={len(c2['insert'])} r={str(new_row)[:120]}")


def t12_language_match():
    bad_ko = C.validate_reply("vector", "한글 질문입니다", "Thanks for watching!")
    good_ko = C.validate_reply("vector", "한글 질문입니다", "감사합니다!")
    good_en = C.validate_reply("vector", "How did you make this?", "Great video! Thanks for asking.")
    bad_en = C.validate_reply("vector", "How did you make this?", "감사합니다!")
    all_ok = True
    for ch in CHANNEL_ORDER:
        if not C.validate_reply(ch, "한글 댓글", "Thanks a lot for watching"):
            all_ok = False
        if not C.validate_reply(ch, "English comment here", "감사합니다 좋아요"):
            all_ok = False
    # tick 경로: 한글 질문에 영어 답글 → held(validate_fail)
    db = FakeDB(settings=_enabled())
    fetch = {"UC_vector": [_thread("t-lang", "UC_visitor", "이거 어떻게 만드셨어요?")]}
    run_tick(db, fetch=fetch, llm={"verdict": "auto", "reason": "질문", "reply": "Thanks for asking, made with AI."})
    row = db.rows[0] if db.rows else {}
    check("⑫ 언어 일치(전 채널 공통) — 한↔영 차단·통과", bool(bad_ko) and not good_ko and not good_en
          and bool(bad_en) and all_ok and row.get("status") == "held" and row.get("reason") == "validate_fail",
          f"{bad_ko!r} {good_ko!r} {good_en!r} {bad_en!r} {row.get('status')} {row.get('reason')}")


def t13_notify_held_batch_and_retry():
    rows = [_row(f"h{i}", status="held", reason="sensitive_kw", notified_at=None,
                 created_at=f"2026-12-23T0{i}:00:00+09:00") for i in range(6)]
    db = FakeDB(settings=_enabled(), rows=rows)
    out1, c1 = run_tick(db)
    first5 = all(rows[i].get("notified_at") for i in range(5))
    ok1 = len(c1["send"]) == 1 and "5건" in c1["send"][0] and first5 and not rows[5].get("notified_at")
    out2, c2 = run_tick(db, now=NOW + HOUR)
    ok2 = len(c2["send"]) == 1 and "1건" in c2["send"][0] and bool(rows[5].get("notified_at"))
    # insert_message 실패 → notified_at 유지 → 다음 폴 재시도
    rows2 = [_row("hf", status="held", reason="sensitive_kw", notified_at=None)]
    db2 = FakeDB(settings=_enabled(), rows=rows2)
    out3, c3 = run_tick(db2, send=RuntimeError("messenger down"))
    ok3 = not rows2[0].get("notified_at")
    out4, c4 = run_tick(db2, now=NOW + HOUR)
    ok4 = bool(rows2[0].get("notified_at")) and len(c4["send"]) == 1
    check("⑬ 알림 5건씩 이어 보냄(누락 0)·실패 시 다음 폴 재시도", ok1 and ok2 and ok3 and ok4,
          f"{ok1} {ok2} {ok3} {ok4}")


def t14_failed_retry_success():
    row = _row("f1", status="failed", verdict="auto", attempts=1, reply_text=GOOD_KO,
               created_at="2026-12-22T10:00:00+09:00")
    db = FakeDB(settings=_enabled(), rows=[row])
    out, calls = run_tick(db)
    check("⑭ failed 재시도 성공 → replied", row.get("status") == "replied" and len(calls["insert"]) == 1
          and row.get("reply_comment_id") == "rc-1", str(row)[:160])


def t15_failed_three_times():
    row = _row("f3", status="failed", verdict="auto", attempts=2, reply_text=GOOD_KO,
               created_at="2026-12-22T10:00:00+09:00")
    db = FakeDB(settings=_enabled(), rows=[row])
    out, calls = run_tick(db, insert=_oauth(429, "rateLimitExceeded"))
    check("⑮ failed 3회 → held(reply_failed) + 알림", row.get("status") == "held"
          and row.get("reason") == "reply_failed" and int(row.get("attempts") or 0) == 3
          and len(calls["send"]) == 1, str(row)[:160])


def t16_http_branches():
    def once(err, attempts=0):
        r = _row("hb", status="failed", verdict="auto", attempts=attempts, reply_text=GOOD_KO,
                 created_at="2026-12-22T10:00:00+09:00")
        db = FakeDB(settings=_enabled(), rows=[r])
        out, calls = run_tick(db, insert=err)
        return r, calls

    r404, c404 = once(_oauth(404, "commentNotFound"))
    rforb, _ = once(_oauth(403, "forbidden"))
    rdis, _ = once(_oauth(403, "commentsDisabled"))
    rquo, _ = once(_oauth(403, "quotaExceeded"))
    r429, _ = once(_oauth(429, "rateLimitExceeded"))
    r500, _ = once(_oauth(500, "backendError"))
    r401, c401 = once(_oauth(401, "authError"))
    r401b, c401b = once(_oauth(401, "authError"), attempts=2)
    ok = (r404.get("status") == "skipped" and r404.get("reason") == "comment_gone" and int(r404.get("attempts") or 0) == 0
          and not c404["send"]
          and rforb.get("reason") == "forbidden" and rforb.get("status") == "skipped"
          and rdis.get("reason") == "comments_disabled" and rdis.get("status") == "skipped"
          and rquo.get("status") == "failed" and int(rquo.get("attempts") or 0) == 1
          and r429.get("status") == "failed" and r500.get("status") == "failed"
          and r401.get("status") == "failed" and int(r401.get("attempts") or 0) == 1
          and c401["invalidate"] == ["vector"]
          and r401b.get("status") == "held" and r401b.get("reason") == "auth_error"
          and c401b["invalidate"] == ["vector"])
    check("⑯ HTTP 오류 분기(404/403 forbidden·disabled → skipped · 403 quota/429/5xx → failed · 401 → 캐시삭제·3회 held auth_error)", ok,
          f"{r404.get('status')}/{r404.get('reason')} {rforb.get('reason')} {rdis.get('reason')} "
          f"{rquo.get('status')} {r401.get('status')} {r401b.get('status')}/{r401b.get('reason')} {c401['invalidate']}")


def t17_llm_cap_then_reclassify():
    llm_rows = [_row(f"l{i}", status="skipped", verdict="hold", thread_id=f"t-l{i}",
                     llm_used_at="2026-12-23T09:00:00+09:00") for i in range(60)]
    db = FakeDB(settings=_enabled(), rows=llm_rows)
    fetch = {"UC_vector": [_thread("t-p", "UC_visitor", "이거 어떻게 만드셨어요?")]}
    out1, c1 = run_tick(db, fetch=fetch)
    row = next(r for r in db.rows if r.get("thread_id") == "t-p")
    ok1 = row.get("verdict") == "pending" and row.get("reason") == "llm_cap" and row.get("status") == "new" \
        and not c1["llm"]
    # 다음 날 — 오늘 LLM 0건 → [A] pending 재분류 → 게시
    out2, c2 = run_tick(db, now=NOW + timedelta(hours=24), llm={"verdict": "auto", "reason": "질문", "reply": GOOD_KO})
    ok2 = row.get("status") == "replied" and len(c2["llm"]) == 1 and row.get("llm_used_at")
    check("⑰ LLM 하루 상한 초과 → pending·new(llm_cap) → 다음 폴 [A] 재분류", ok1 and ok2, f"{ok1} {ok2} {str(row)[:140]}")


def t18_pending_reclassify_and_poll_cap():
    pend = [_row(f"p{i}", status="new", verdict="pending", reason="llm_cap", thread_id=f"t-p{i}",
                 comment_text="질문입니다?", created_at="2026-12-23T13:00:00+09:00") for i in range(8)]
    db = FakeDB(settings=_enabled(), rows=pend)
    fetch = {"UC_vector": [_thread(f"t-n{i}", "UC_visitor", "이거 어디서 봤어요?") for i in range(5)]}
    out, calls = run_tick(db, fetch=fetch)
    oldest8 = all(r.get("llm_used_at") == "2026-12-23T15:00:00+09:00" for r in pend)
    new_pending = [r for r in db.rows if r.get("thread_id", "").startswith("t-n") and r.get("verdict") == "pending"]
    check("⑱ [A] pending 재분류 llm_used_at=오늘 · llm_this_poll [A]+[B] 합산 10건",
          len(calls["llm"]) == 10 and oldest8 and len(new_pending) == 3,
          f"llm={len(calls['llm'])} oldest8={oldest8} new_pending={len(new_pending)}")


def t19_combined_poll_cap():
    waiting = [_row(f"w{i}", status="new", verdict="auto", reason="cooldown", reply_text=GOOD_KO,
                    thread_id=f"t-w{i}", created_at=f"2026-12-23T0{i}:00:00+09:00") for i in range(2)]
    db = FakeDB(settings=_enabled(), rows=waiting)
    fetch = {"UC_vector": [_thread(f"t-b{i}", "UC_visitor", "감사합니다!") for i in range(3)]}
    out, calls = run_tick(db, fetch=fetch)
    cooldown_rows = [r for r in db.rows if r.get("reason") == "cooldown" and r.get("status") == "new"]
    check("⑲ [A] 대기 + [B] 신규 합쳐 폴 게시 전체 5·채널 2 넘지 않음", len(calls["insert"]) == 2
          and all(r.get("status") == "replied" for r in waiting) and len(cooldown_rows) == 3,
          f"insert={len(calls['insert'])} cd={len(cooldown_rows)}")


def t20_expired():
    old = _row("e1", status="new", verdict="auto", reply_text=GOOD_KO,
               created_at="2026-12-22T12:00:00+09:00")  # 27시간 전
    old_pending = _row("e2", status="new", verdict="pending", reason="llm_cap", thread_id="t-e2",
                       comment_text="질문입니다?", created_at="2026-12-22T12:00:00+09:00")
    db = FakeDB(settings=_enabled(), rows=[old, old_pending])
    out, calls = run_tick(db, llm={"verdict": "auto", "reason": "질문", "reply": GOOD_KO})
    check("⑳ 24시간 지난 new → held(expired) (게시·재분류보다 먼저)", old.get("status") == "held"
          and old.get("reason") == "expired" and old_pending.get("status") == "held"
          and old_pending.get("reason") == "expired" and not calls["insert"] and not calls["llm"],
          f"{old.get('status')}/{old.get('reason')} {old_pending.get('status')}/{old_pending.get('reason')}")
