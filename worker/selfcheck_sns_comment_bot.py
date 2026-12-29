# -*- coding: utf-8 -*-
"""selfcheck_sns_comment_bot.py — Threads·Instagram 댓글 봇(mw_comment_meta.py) 오프라인 자체 점검.

네트워크·실 DB·실 Meta API 호출 없음 — FakeDB 와 unittest.mock.patch 만 사용한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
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
import mw_comment_meta as M  # noqa: E402
from mw_core import KST  # noqa: E402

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


NOW = datetime(2026, 12, 28, 15, 0, tzinfo=KST)
DAY_START = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
MSGS = []


def fake_insert_message(db, agent_key, body, task_id=None, gem=""):
    MSGS.append(str(body))
    return "msg-%d" % len(MSGS)


def _unlit(text):
    return str(text).replace("''", "'")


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
    m = re.match(r"^'(.*)'(?:::[a-z]+)?$", tok, re.S)
    if m:
        return _unlit(m.group(1))
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    return tok


class FakeDB:
    """mw_comment_meta 가 쓰는 SQL 모양만 흉내 내는 가짜 DB(public.sns_comment_bot · lab_settings)."""

    def __init__(self, settings=None, rows=None, now_iso=None):
        self.settings = dict(settings or {})
        self.rows = [dict(r) for r in (rows or [])]
        self.seq = 0
        self.calls = []
        self.now_iso = now_iso or NOW.isoformat(timespec="seconds")
        for i, r in enumerate(self.rows, 1):
            if not r.get("id"):
                r["id"] = "00000000-0000-4000-8000-0000000%05d" % i
        self.seq = len(self.rows) + 1000

    def _find(self, rid):
        return next((r for r in self.rows if str(r.get("id")) == str(rid)), None)

    # ---------- insert/update
    def _insert(self, s):
        m = re.match(r"insert into public\.sns_comment_bot \(([^)]*)\) values \((.*)\) "
                     r"on conflict \(platform, comment_id\) do nothing returning id::text as id", s, re.S)
        if not m:
            return []
        cols = [c.strip() for c in m.group(1).split(",")]
        vals = [_decode_token(v) for v in _split_values(m.group(2))]
        row = dict(zip(cols, vals))
        if any(r.get("comment_id") == row.get("comment_id") and r.get("platform") == row.get("platform")
               for r in self.rows):
            return []           # on conflict (platform, comment_id) do nothing
        self.seq += 1
        row["id"] = "00000000-0000-4000-8000-%012d" % self.seq
        row["created_at"] = self.now_iso
        row["updated_at"] = self.now_iso
        row.setdefault("notified_at", None)
        row.setdefault("replied_at", None)
        row.setdefault("attempts", 0)
        row.setdefault("error", "")
        row.setdefault("reply_text", "")
        row.setdefault("reply_id", "")
        self.rows.append(row)
        return [{"id": row["id"]}]

    def _update(self, s):
        m = re.match(r"update public\.sns_comment_bot set (.*) where id = '([0-9a-f-]+)'::uuid$", s, re.S)
        if not m:
            return []
        body, rid = m.group(1), m.group(2)
        row = self._find(rid)
        if row is None:
            return []
        for field in _split_values(body):
            key, _, value = field.partition(" = ")
            key = key.strip()
            value = value.strip()
            if key == "updated_at":
                continue
            if value == "null":
                row[key] = None
                continue
            mm = re.match(r"^'(.*)'(?:::[a-z]+)?$", value, re.S)
            val = _unlit(mm.group(1)) if mm else value
            if key == "attempts":
                row[key] = int(val or 0)
            else:
                row[key] = val
        row["updated_at"] = self.now_iso
        return []

    # ---------- select
    def q(self, sql):
        self.calls.append(sql)
        s = sql.strip()
        if "from public.lab_settings where key =" in s:
            m = re.search(r"where key = '((?:[^']|'')*)'", s)
            key = _unlit(m.group(1)) if m else ""
            if key in self.settings:
                return [{"v": json.dumps(self.settings[key], ensure_ascii=False)}]
            return []
        if "insert into public.lab_settings" in s:
            m = re.search(r"values \('((?:[^']|'')*)', '((?:[^']|'')*)'::jsonb", s)
            if m:
                self.settings[_unlit(m.group(1))] = json.loads(_unlit(m.group(2)))
            return []
        if s.startswith("insert into public.sns_comment_bot"):
            return self._insert(s)
        if s.startswith("update public.sns_comment_bot set"):
            return self._update(s)
        if s.startswith("update public.yt_comment_bot"):
            return []           # notify_held 재사용이 우리 행 id 로 실행하는 no-op UPDATE
        if "where status = 'new' and verdict = 'pending'" in s:
            rows = sorted([r for r in self.rows if r.get("status") == "new" and r.get("verdict") == "pending"],
                          key=lambda x: x.get("created_at") or "")
            return [{"rows": rows[:20]}]
        if "where status = 'new' and verdict = 'auto'" in s:
            mm = re.search(r"\(platform \|\| ':' \|\| account\) in \(([^)]*)\)", s)
            allowed = set(_unlit(x) for x in re.findall(r"'((?:[^']|'')*)'", mm.group(1))) if mm else None
            rows = sorted([r for r in self.rows if r.get("status") == "new" and r.get("verdict") == "auto"
                           and (allowed is None
                                or (str(r.get("platform")) + ":" + str(r.get("account"))) in allowed)],
                          key=lambda x: x.get("created_at") or "")
            return [{"rows": rows[:20]}]
        if "select comment_id from public.sns_comment_bot where platform = " in s:
            m = re.search(r"platform = '((?:[^']|'')*)' and comment_id in \((.*)\)\) t", s, re.S)
            plat = _unlit(m.group(1)) if m else ""
            ids = [_unlit(x) for x in re.findall(r"'((?:[^']|'')*)'", m.group(2))] if m else []
            return [{"rows": [{"comment_id": r.get("comment_id")} for r in self.rows
                              if r.get("platform") == plat and r.get("comment_id") in ids]}]
        if "select account, count(*)::int as n from public.sns_comment_bot" in s:
            m = re.search(r"replied_at >= '([^']+)'::timestamptz", s)
            start = M._parse_ts(m.group(1)) if m else None
            by = {}
            for r in self.rows:
                if r.get("status") != "replied":
                    continue
                ra = M._parse_ts(r.get("replied_at"))
                if ra is not None and start is not None and ra >= start:
                    by[str(r.get("account") or "")] = by.get(str(r.get("account") or ""), 0) + 1
            return [{"rows": [{"account": k, "n": v} for k, v in by.items()]}]
        if "select count(*)::int as n from public.sns_comment_bot where llm_used_at >= " in s:
            m = re.search(r"llm_used_at >= '([^']+)'::timestamptz", s)
            start = M._parse_ts(m.group(1)) if m else None
            n = 0
            for r in self.rows:
                if r.get("llm_used_at") and start is not None and M._parse_ts(r["llm_used_at"]) >= start:
                    n += 1
            return [{"n": n}]
        if "select 1 as x from public.sns_comment_bot where status = 'replied' and account = " in s:
            m = re.search(r"account = '((?:[^']|'')*)' and lower\(author_name\) = lower\('((?:[^']|'')*)'\) "
                          r"and replied_at >= '([^']+)'", s)
            if not m:
                return []
            account, author, start = _unlit(m.group(1)), _unlit(m.group(2)), M._parse_ts(m.group(3))
            for r in self.rows:
                ra = M._parse_ts(r.get("replied_at"))
                if (r.get("status") == "replied" and str(r.get("account") or "") == account
                        and str(r.get("author_name") or "").lower() == author.lower()
                        and ra is not None and ra >= start):
                    return [{"x": 1}]
            return []
        if "select reply_text from public.sns_comment_bot where account = " in s:
            m = re.search(r"account = '((?:[^']|'')*)'", s)
            account = _unlit(m.group(1)) if m else ""
            lm = re.search(r"limit (\d+)", s)
            lim = int(lm.group(1)) if lm else 15
            rows = [r for r in self.rows if r.get("account") == account and r.get("status") == "replied"
                    and r.get("reply_text")]
            rows.sort(key=lambda x: x.get("replied_at") or "", reverse=True)
            return [{"rows": [{"reply_text": r.get("reply_text")} for r in rows[:lim]]}]
        if "where status = 'held' and notified_at is null" in s:
            rows = sorted([r for r in self.rows if r.get("status") == "held" and not r.get("notified_at")],
                          key=lambda x: x.get("created_at") or "")
            return [{"rows": rows[:5]}]
        if "select id from public.sns_comment_bot where status = 'new' and created_at < " in s:
            m = re.search(r"created_at < '([^']+)'::timestamptz", s)
            cut = M._parse_ts(m.group(1)) if m else None
            rows = []
            for r in self.rows:
                c = M._parse_ts(r.get("created_at"))
                if r.get("status") == "new" and c is not None and cut is not None and c < cut:
                    rows.append({"id": r.get("id")})
            return [{"rows": rows[:50]}]
        return []


# ---------------------------------------------------------------- 공통 픽스처
TOKENS = {"threads:comma": "tok-t-comma", "threads:commafinds": "tok-t-finds",
          "instagram:comma": "tok-i-comma", "instagram:commafinds": "tok-i-finds"}
FULL_SCOPES = ["threads_basic", "threads_content_publish", "threads_manage_replies",
               "threads_read_replies", "threads_manage_insights"]
POST_TEXT = "주방 조리대에 작은 트레이를 두면, 사용 후 기름을 한 곳에 모아 닦기 쉬워집니다."


def _token(platform, key):
    return TOKENS.get(platform + ":" + key, "")


def _acct_row(**kw):
    base = {"platform": "threads", "account": "comma", "handle": "comma.seat", "comment_id": "c-1",
            "media_id": "p-1", "media_permalink": "https://www.threads.com/@comma.seat/post/P1",
            "media_text": POST_TEXT, "author_name": "someone", "comment_text": "주방정리 팁 감사합니다 ㅎㅎ",
            "commented_at": NOW.isoformat(timespec="seconds"), "verdict": "auto", "reason": "thanks_kw",
            "status": "new", "reply_text": "감사합니다! 작은 트레이가 주방 정리에 도움이 되셨다니 기뻐요 😊",
            "llm_used_at": None, "notified_at": None, "replied_at": None, "attempts": 0, "error": "",
            "reply_id": "", "created_at": NOW.isoformat(timespec="seconds")}
    base.update(kw)
    return base


ALL_IDS = ["threads:comma", "instagram:comma", "threads:commafinds", "instagram:commafinds"]


def _settings(enabled=True, state=None, accounts="all"):
    st = dict(state or {})
    out = {"sns_comment_bot.enabled": enabled, "sns_comment_bot.state": st}
    out["sns_comment_bot.accounts"] = list(ALL_IDS) if accounts == "all" else accounts
    return out


class LLMStub:
    """classify_llm 대역 — 호출 기록 + 정해 둔 결과를 돌려준다."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result or {"verdict": "auto", "reason": "단순 감사·응원",
                                 "reply": "감사합니다! 작은 트레이가 주방 정리에 도움이 되셨다니 기뻐요 😊"}

    def __call__(self, channel, title, context, text):
        self.calls.append({"channel": channel, "title": title, "context": context, "text": text})
        return dict(self.result)


def _with_api(fake_posts=None, fake_conv=None, fake_thread_replies=None, fake_ig_media=None,
              fake_ig_comments=None, fake_post=None, scopes=None, fake_comment_replies=None):
    """Meta API 읽기·쓰기 대역을 한꺼번에 건 patch 문맥 — 기본값은 '새 댓글 없음'."""
    posts = fake_posts if fake_posts is not None else (lambda token: ([], None))
    conv = fake_conv if fake_conv is not None else (lambda token, post_id: ([], None))
    trep = fake_thread_replies if fake_thread_replies is not None else (lambda token, cid: (True, [], None))
    igm = fake_ig_media if fake_ig_media is not None else (lambda token, ig_user: ([], None))
    igc = fake_ig_comments if fake_ig_comments is not None else (lambda token, mtype: ([], None))
    post = fake_post if fake_post is not None else (lambda acc, token, cid, text: {"ok": True, "id": "reply-1"})

    def _comment_replies(acc, token, cid):
        if fake_comment_replies is not None:
            return fake_comment_replies(acc, token, cid)
        if acc["platform"] == "threads":
            return trep(token, cid)
        return True, [], None

    class _Ctx:
        def __enter__(self):
            self.ps = [patch.object(M.MA, "_http", return_value={"ok": False, "status": 0, "error": "unused"}),
                       patch.object(M, "_account_token", side_effect=_token),
                       patch.object(M, "_probe_threads_scopes", return_value=(True, list(scopes or FULL_SCOPES))),
                       patch.object(M, "_threads_posts", side_effect=posts),
                       patch.object(M, "_threads_conversation", side_effect=conv),
                       patch.object(M, "_threads_comment_replies", side_effect=trep),
                       patch.object(M, "_ig_media", side_effect=igm),
                       patch.object(M, "_ig_comments", side_effect=igc),
                       patch.object(M, "_comment_replies", side_effect=_comment_replies),
                       patch.object(M, "_post_threads_reply", side_effect=post),
                       patch.object(M, "_post_instagram_reply", side_effect=post),
                       patch.object(M, "insert_message", side_effect=fake_insert_message),
                       patch.object(C, "insert_message", side_effect=fake_insert_message)]
            for p in self.ps:
                p.start()
            return self

        def __exit__(self, *exc):
            for p in reversed(self.ps):
                p.stop()
            return False

    return _Ctx()


# ---------------------------------------------------------------- 1. 분류 규칙
def test_classify():
    db = FakeDB()
    recent = []
    cnt = {"llm_this_poll": 0, "llm_today": 0}
    r = M._classify_comment("comma", "환불 되나요?", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("1 환불 → hold(sensitive_kw)", r["verdict"] == "hold" and r["reason"] == "sensitive_kw", r)
    r = M._classify_comment("comma", "배송 며칠 걸려요?", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("2 Meta 민감(배송) → hold", r["verdict"] == "hold" and r["reason"] == "sensitive_kw", r)
    r = M._classify_comment("comma", "가격 좋네요", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("3 Meta 민감(가격) → hold", r["verdict"] == "hold", r)
    r = M._classify_comment("comma", "맞팔 부탁드려요", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("4 팔로우 유도 → spam", r["verdict"] == "spam", r)
    r = M._classify_comment("comma", "감사합니다!", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("5 감사(핵심어 없음) → auto 템플릿(comma 톤)", r["verdict"] == "auto" and r["reason"] == "thanks_kw"
          and r["reply_text"] in M.THANKS_META["comma"]["ko"], r)
    r2 = M._classify_comment("commafinds", "감사합니다!", POST_TEXT, "alzzajikgu", cnt, recent, NOW)
    check("6 계정 톤 분리 — commafinds 템플릿은 comma 와 공유 0",
          r2["reply_text"] in M.THANKS_META["commafinds"]["ko"]
          and not (set(M.THANKS_META["comma"]["ko"]) & set(M.THANKS_META["commafinds"]["ko"])), r2)
    stub = LLMStub({"verdict": "auto", "reason": "칭찬", "reply": "주방정리 칭찬 감사해요! 기분 좋아요 😊"})
    with patch.object(M, "classify_llm", side_effect=stub):
        r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, recent, NOW)
    check("7 핵심어 있는 감사 → 규칙 템플릿 대신 LLM 분류로", len(stub.calls) == 1 and r["verdict"] == "auto", r)
    r = M._classify_comment("comma", "😊", POST_TEXT, "comma.seat", cnt, recent, NOW)
    check("8 이모지만 → auto(emoji_kw) 템플릿", r["verdict"] == "auto" and r["reason"] == "emoji_kw" and r["reply_text"], r)

    # LLM 경로 (patch)
    stub = LLMStub({"verdict": "auto", "reason": "칭찬", "reply": "주방정리 칭찬 감사해요! 기분 좋아요 😊"})
    with patch.object(M, "classify_llm", side_effect=stub):
        cnt2 = {"llm_this_poll": 0, "llm_today": 0}
        r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat", cnt2, recent, NOW)
        check("9 LLM auto → auto · reply_text 사용 · 카운터 증가",
              r["verdict"] == "auto" and r["reply_text"].startswith("주방정리") and cnt2["llm_this_poll"] == 1
              and cnt2["llm_today"] == 1 and stub.calls and stub.calls[0]["channel"] == "comma", r)
        check("10 LLM 호출 인자 — 게시글 원문 앞 80자를 제목으로", stub.calls and stub.calls[0]["title"] == POST_TEXT[:80],
              stub.calls[:1])
        stub.result = {"verdict": "hold", "reason": "구매처 질문", "reply": ""}
        r = M._classify_comment("comma", "트레이 어디서 샀어요?", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, recent, NOW)
        check("11 LLM hold → hold · reply_text 빈값", r["verdict"] == "hold" and r["reply_text"] == "", r)
        stub.result = {"verdict": "spam", "reason": "광고", "reply": ""}
        r = M._classify_comment("comma", "좋아요 한번 눌러주세요", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, recent, NOW)
        check("12 LLM spam → spam", r["verdict"] == "spam", r)
    cnt3 = {"llm_this_poll": 0, "llm_today": M.MAX_LLM_PER_DAY}
    r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat", cnt3, recent, NOW)
    check("13 하루 LLM 상한 → pending(llm_cap)", r["verdict"] == "pending" and r["reason"] == "llm_cap", r)
    cnt4 = {"llm_this_poll": M.MAX_LLM_PER_POLL, "llm_today": 0}
    r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat", cnt4, recent, NOW)
    check("14 폴 LLM 상한 10건 → pending(llm_cap)", r["verdict"] == "pending", r)


# ---------------------------------------------------------------- 2. 문구 검증
def test_validate():
    good = "감사합니다! 작은 트레이가 주방 정리에 도움이 되셨다니 기뻐요 😊"
    check("15 정상 답글 → ''", M.validate_reply_meta("comma", "주방정리 팁 감사합니다", good, []) == "")
    check("16 링크 → 차단", M.validate_reply_meta("comma", "주방정리", "여기서 보세요 https://a.com", []) == "contact_or_link")
    check("17 해시태그 → 차단", M.validate_reply_meta("comma", "주방정리", "주방정리 팁 #주방정리 좋아요", []) == "hashtag")
    check("18 맨션 → 차단", M.validate_reply_meta("comma", "주방정리", "@someone 주방정리 팁 좋네요", []) == "mention")
    check("19 가격 문구 → 차단", M.validate_reply_meta("comma", "주방정리", "주방정리 5,000원이면 좋아요", []) == "price")
    check("20 구매 유도 → 차단", M.validate_reply_meta("comma", "주방정리", "주방정리 쿠폰 적용할인 좋아요", []) == "sales_word")
    check("21 이모지 2개 → 차단", M.validate_reply_meta("comma", "주방정리", "주방정리 좋아요 😊😊", []) == "too_many_emoji")
    check("22 3문장 → 차단",
          M.validate_reply_meta("comma", "주방정리", "주방정리 좋아요! 정말 좋아요. 감사해요.", []) == "too_many_sentences")
    long_reply = "주방정리 " + ("가" * 130)
    check("23 120자 초과 → too_long", M.validate_reply_meta("comma", "주방정리", long_reply, []) == "too_long")
    check("24 언어 불일치(한글 댓글·영문 답글) → 차단",
          M.validate_reply_meta("comma", "주방정리 팁 감사합니다", "thanks for the tip!", []).startswith("language_mismatch"))
    check("25 핵심어 미포함 → keyword_missing",
          M.validate_reply_meta("comma", "주방정리 팁 감사합니다 ㅎㅎ", "감사합니다! 도움이 되셨다니 기뻐요 😊", []) == "keyword_missing")
    check("26 핵심어 2글자 조각 포함 → 통과(조사 차이 허용)",
          M.validate_reply_meta("comma", "반찬통 지워지는 마카로 쓰면 편해요", "마카 활용 아이디어 좋네요!", []) == "")
    check("27 유사 문구 반복 → duplicate_phrase",
          M.validate_reply_meta("comma", "주방정리 팁 감사합니다", good, [good]) == "duplicate_phrase")
    check("28 짧은 답글 → too_short", M.validate_reply_meta("comma", "주방정리", "네", []) == "too_short")
    check("29 금칙어(최고) → base 차단",
          M.validate_reply_meta("comma", "주방정리", "주방정리 최고예요 정말", []) == "banned_phrase")
    # 계정 템플릿 전수 통과(핵심어 없는 감사 댓글 기준)
    bad = []
    for ch in ("comma", "commafinds"):
        for opt in M.THANKS_META[ch]["ko"]:
            p = M.validate_reply_meta(ch, "감사합니다!", opt, [])
            if p:
                bad.append((ch, p, opt))
        for opt in M.THANKS_META[ch]["en"]:
            p = M.validate_reply_meta(ch, "Thanks!", opt, [])
            if p:
                bad.append((ch, p, opt))
    check("30 템플릿 문구 전수 검증 통과", not bad, bad[:2])


# ---------------------------------------------------------------- 3. 수집·중복 (Threads)
def test_collect_threads():
    def posts(token):
        return ([{"id": "P1", "text": POST_TEXT, "permalink": "https://x/P1", "has_replies": True},
                 {"id": "P2", "text": "다른 글", "permalink": "https://x/P2", "has_replies": False}], None)

    def conv(token, post_id):
        return ([{"id": "c-own", "username": "comma.seat", "is_reply_owned_by_me": True, "text": "우리 답글",
                  "replied_to": {"id": "c-x"}, "root_post": {"id": "P1"}, "timestamp": "2026-12-28T05:00:00+0000"},
                 {"id": "c-self", "username": "comma.seat", "is_reply_owned_by_me": False, "text": "우리 글 댓글",
                  "replied_to": {"id": "P1"}, "root_post": {"id": "P1"}, "timestamp": "2026-12-28T05:00:00+0000"},
                 {"id": "c-nested", "username": "someone", "is_reply_owned_by_me": False, "text": "답글에 또 답글",
                  "replied_to": {"id": "c-self"}, "root_post": {"id": "P1"}, "has_replies": False,
                  "timestamp": "2026-12-28T05:00:00+0000"},
                 {"id": "c-answered", "username": "someone", "is_reply_owned_by_me": False, "text": "이미 답 단 댓글",
                  "replied_to": {"id": "P1"}, "root_post": {"id": "P1"}, "has_replies": True,
                  "timestamp": "2026-12-28T04:00:00+0000"},
                 {"id": "c-new", "username": "newbie", "is_reply_owned_by_me": False, "text": "감사합니다!",
                  "replied_to": {"id": "P1"}, "root_post": {"id": "P1"}, "has_replies": False,
                  "timestamp": "2026-12-28T03:00:00+0000"}], None)

    def trep(token, cid):
        return True, ([{"id": "r-1", "username": "comma.seat", "is_reply_owned_by_me": True}] if cid == "c-answered" else []), None

    db = FakeDB(rows=[{"id": "00000000-0000-4000-8000-0000000000aa", "comment_id": "c-new", "platform": "threads"}])
    acc = {"id": "threads:comma", "platform": "threads", "key": "comma", "channel": "comma", "handle": "comma.seat"}
    with _with_api(fake_posts=posts, fake_conv=conv, fake_thread_replies=trep):
        cands, err = M._collect_threads_candidates(db, acc, "tok")
    by = {b["comment_id"]: pre["reason"] if pre else None for b, pre in cands}
    check("31 우리 답글(is_reply_owned_by_me)은 후보에서 제외", "c-own" not in by)
    check("32 우리 계정 댓글 → skip own_account", by.get("c-self") == "own_account", by)
    check("33 2단계 대댓글 → skip not_top_level", by.get("c-nested") == "not_top_level", by)
    check("34 이미 우리 답글 → skip already_answered", by.get("c-answered") == "already_answered", by)
    check("35 DB 에 있는 댓글은 후보에서 제외(중복 0)", "c-new" not in by, by)
    check("36 오류 없음", err is None)

    # 이미 답글 확인 실패 → fail-closed(이번 폴 건너뜀 · 후보 0)
    db2 = FakeDB()
    with _with_api(fake_posts=posts, fake_conv=conv,
                   fake_thread_replies=lambda t, c: (False, [], {"status": 500, "error": "boom"})):
        cands2, err2 = M._collect_threads_candidates(db2, acc, "tok")
    check("37 답글 확인 실패 → fail-closed(후보 0 · err 반환 · c-answered 미기록)",
          bool(err2) and cands2 == [], {"err": err2, "cands": [b["comment_id"] for b, _ in cands2]})

    # 새 외부 댓글 → 후보(분류 대상)
    db3 = FakeDB()
    with _with_api(fake_posts=posts, fake_conv=conv, fake_thread_replies=trep):
        cands3, _ = M._collect_threads_candidates(db3, acc, "tok")
    new3 = [b for b, pre in cands3 if pre is None]
    check("38 새 외부 최상위 댓글 → 분류 대상 1건", len(new3) == 1 and new3[0]["comment_id"] == "c-new"
          and new3[0]["author_name"] == "newbie", new3)


# ---------------------------------------------------------------- 4. 수집 (Instagram)
def test_collect_instagram():
    acc = {"id": "instagram:comma", "platform": "instagram", "key": "comma", "channel": "comma", "handle": "comma.seat"}

    def ig_media(token, ig_user):
        return ([{"id": "m1", "caption": "캡션", "permalink": "https://ig/p1", "comments_count": 2},
                 {"id": "m2", "caption": "댓글 없음", "permalink": "https://ig/p2", "comments_count": 0}], None)

    def ig_comments(token, media_id):
        return ([{"id": "c1", "text": "우리 댓글", "username": "comma.seat", "timestamp": "2026-12-28T01:00:00+0000"},
                 {"id": "c2", "text": "이미 답 단 댓글", "username": "u1", "timestamp": "2026-12-28T01:00:00+0000",
                  "replies": {"data": [{"id": "r1", "username": "comma.seat"}]}},
                 {"id": "c3", "text": "새 댓글", "username": "u2", "timestamp": "2026-12-28T02:00:00+0000",
                  "replies": {"data": []}}], None)

    db = FakeDB()
    with _with_api(fake_ig_media=ig_media, fake_ig_comments=ig_comments):
        cands, err = M._collect_instagram_candidates(db, acc, "tok")
    by = {b["comment_id"]: (pre["reason"] if pre else None) for b, pre in cands}
    check("39 IG 우리 계정 댓글 → own_account", by.get("c1") == "own_account", by)
    check("40 IG 답글에 우리 계정 → already_answered", by.get("c2") == "already_answered", by)
    check("41 IG 새 최상위 댓글 → 분류 대상", by.get("c3") is None and "c3" in by, by)
    check("42 댓글 0건 미디어는 comments 호출 안 함(media m2)", err is None and len(cands) == 3, cands)


# ---------------------------------------------------------------- 5. 폴링 tick·중복·전환
def test_poll_flow():
    def posts(token):
        if token != "tok-t-comma":
            return [], None
        return [{"id": "P1", "text": POST_TEXT, "permalink": "https://x/P1", "has_replies": True}], None

    def conv(token, post_id):
        return [{"id": "c-1", "username": "newbie", "is_reply_owned_by_me": False, "text": "감사합니다!",
                 "replied_to": {"id": "P1"}, "root_post": {"id": "P1"}, "has_replies": False,
                 "timestamp": "2026-12-28T05:00:00+0000"}], None

    # 전환 꺼짐 → 아무것도 안 함
    db = FakeDB(settings=_settings(enabled=False))
    with _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW)
    check("43 enabled=false → skipped disabled · DB 쓰기 0", res == {"skipped": "disabled"} and not db.rows, res)

    # dry_run — 기록·상태 저장 없음
    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW, dry_run=True)
    acc_s = res["poll"]["accounts"]["threads:comma"]
    check("44 dry_run — 후보 1건(감사 → auto) · DB insert 0 · last_poll_at 저장 0",
          acc_s.get("polled") and acc_s["candidates"] == 1 and acc_s["details"][0]["verdict"] == "auto"
          and not db.rows and "last_poll_at" not in db.settings.get("sns_comment_bot.state", {}),
          {"acc": acc_s, "rows": len(db.rows), "settings": db.settings})
    check("45 dry_run — threads 2계정 스코프 확인 · IG 는 토큰 대역 있음(스코프 조회 없음 → 낙관) → polled",
          res["poll"]["accounts"].get("threads:commafinds", {}).get("polled") is True
          and res["poll"]["accounts"].get("instagram:comma", {}).get("polled") is True,
          res["poll"]["accounts"].keys())

    # 실제 폴링 — 댓글 1건 insert · 중복 0 · 상태 저장
    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW)
    check("46 폴링 → sns_comment_bot 1행 auto 기록 · last_poll_at 저장",
          len(db.rows) == 1 and db.rows[0]["comment_id"] == "c-1" and db.rows[0]["verdict"] == "auto"
          and db.rows[0]["reply_text"] and db.settings["sns_comment_bot.state"].get("last_poll_at")
          and res["poll"]["inserted"] == 1,
          {"rows": db.rows, "state": db.settings.get("sns_comment_bot.state")})
    # 같은 데이터로 다시 폴링(1시간 뒤) → 중복 0
    later = NOW + timedelta(hours=1)
    db.now_iso = later.isoformat(timespec="seconds")
    with _with_api(fake_posts=posts, fake_conv=conv):
        res2 = M.tick_sns_comment_bot(db, later)
    check("47 같은 댓글 재폴링 → insert 0 (comment_id UNIQUE + existing 제외)",
          res2["poll"]["inserted"] == 0 and len(db.rows) == 1, res2.get("poll"))
    # 60분 게이트 — 30분 뒤에는 폴링 자체를 안 한다
    half = NOW + timedelta(minutes=30)
    db2 = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}))
    with _with_api(fake_posts=posts, fake_conv=conv) as ctx:
        res3 = M.tick_sns_comment_bot(db2, half)
    check("48 60분 게이트 — 30분 뒤엔 poll 없음", "poll" not in res3, res3)
    # state 계정 캐시 — 토큰 지문 바뀌면 다시 스코프 판정
    st = dict(db.settings["sns_comment_bot.state"])
    st["accounts"] = {"threads:comma": {"token_sig": M.MA._sig("old-token"), "ready": False,
                                         "why": "scope_missing:threads_manage_replies", "checked_at": NOW.isoformat()}}
    db3 = FakeDB(settings=_settings(state=st))
    with _with_api(fake_posts=posts, fake_conv=conv):
        st_new = M._account_status(db3.settings["sns_comment_bot.state"],
                                   {"id": "threads:comma", "platform": "threads", "key": "comma",
                                    "channel": "comma", "handle": "comma.seat"}, "tok-t-comma", NOW)
    check("49 새 토큰(지문 변경) → 계정 준비 재판정(바로 켜짐)", st_new.get("ready") is True, st_new)
    st_same = {"accounts": {"threads:comma": {"token_sig": M.MA._sig("tok-t-comma"), "ready": False,
                                               "why": "scope_missing:threads_manage_replies",
                                               "checked_at": NOW.isoformat()}}}
    with patch.object(M, "_probe_threads_scopes", return_value=(True, list(FULL_SCOPES))) as probe:
        st_keep = M._account_status(st_same, {"id": "threads:comma", "platform": "threads", "key": "comma",
                                              "channel": "comma", "handle": "comma.seat"}, "tok-t-comma", NOW)
    check("50 같은 토큰이면 캐시 유지(차단 유지 · debug_token 재호출 0)",
          st_keep.get("ready") is False and probe.call_count == 0, st_keep)
    # 스코프 없는 Threads 토큰 → ready False
    with patch.object(M, "_probe_threads_scopes", return_value=(True, ["threads_basic"])):
        st_no = M._account_status({}, {"id": "threads:commafinds", "platform": "threads", "key": "commafinds",
                                       "channel": "commafinds", "handle": "alzzajikgu"}, "tok-t-finds", NOW)
    check("51 threads_manage_replies 없음 → ready False(scope_missing)",
          st_no.get("ready") is False and "scope_missing" in st_no.get("why", ""), st_no)


# ---------------------------------------------------------------- 6. 답글 게이트 (시간대·지터·상한·사용자·중복)
def test_reply_gates():
    # 07:30 → 시간대 밖
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    early = NOW.replace(hour=7, minute=30)
    with _with_api() as ctx:
        res = M.tick_sns_comment_bot(db, early)
    check("52 07:30 → window 차단(게시 0 · 행 변화 없음)",
          res["reply"]["skipped_reason"] == "window" and db.rows[0]["status"] == "new", res)
    # 23:00 → 밖
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    with _with_api():
        res = M.tick_sns_comment_bot(db, NOW.replace(hour=23, minute=0))
    check("53 23:00 → window 차단", res["reply"]["skipped_reason"] == "window", res)
    # 지터 게이트
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds"),
                                          "next_reply_at": (NOW + timedelta(minutes=3)).isoformat(timespec="seconds")}),
                rows=[_acct_row()])
    with _with_api():
        res = M.tick_sns_comment_bot(db, NOW)
    check("54 next_reply_at 전 → jitter 차단", res["reply"]["skipped_reason"] == "jitter", res)
    # 게시 성공 + 지터 간격 2~6분
    posted = []

    def post_ok(acc, token, cid, text):
        posted.append((acc["id"], cid, text))
        return {"ok": True, "id": "reply-9"}

    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    nxt = M._parse_ts(st.get("next_reply_at"))
    gap = (nxt - NOW).total_seconds() if nxt else -1
    check("55 답글 게시 성공 → replied · reply_id · next_reply_at 2~6분 뒤",
          db.rows[0]["status"] == "replied" and db.rows[0]["reply_id"] == "reply-9" and posted
          and 120 <= gap <= 360, {"row": db.rows[0].get("status"), "gap": gap})
    # 계정당 하루 5건 → held(daily_cap) · 게시 0
    rows = [_acct_row(comment_id="c-%d" % i, status="replied",
                      replied_at=NOW.isoformat(timespec="seconds")) for i in range(5)]
    rows.append(_acct_row(comment_id="c-6"))
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=rows)
    posted.clear()
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    row6 = next(r for r in db.rows if r["comment_id"] == "c-6")
    check("56 계정당 하루 5건 초과 → held(daily_cap) · 초과분 버리지 않음",
          row6["status"] == "held" and row6["reason"] == "daily_cap" and len(posted) == 0
          and res["reply"]["held"] >= 1, {"row6": row6.get("status"), "reason": row6.get("reason")})
    # 합산 10건 (comma 5 + commafinds 5) → held(daily_cap)
    rows = [_acct_row(comment_id="t-%d" % i, status="replied", replied_at=NOW.isoformat(timespec="seconds"))
            for i in range(5)]
    rows += [_acct_row(comment_id="f-%d" % i, account="commafinds", handle="alzzajikgu",
                       status="replied", replied_at=NOW.isoformat(timespec="seconds")) for i in range(5)]
    rows.append(_acct_row(comment_id="c-x", account="commafinds", handle="alzzajikgu"))
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=rows)
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    rx = next(r for r in db.rows if r["comment_id"] == "c-x")
    check("57 합산 10건 초과 → held(daily_cap)", rx["status"] == "held" and rx["reason"] == "daily_cap", rx.get("reason"))
    # 같은 사용자 하루 1회 → held(same_user_today)
    rows = [_acct_row(comment_id="prev", author_name="someone", status="replied",
                      replied_at=NOW.isoformat(timespec="seconds")),
            _acct_row(comment_id="c-2", author_name="Someone")]
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=rows)
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    r2 = next(r for r in db.rows if r["comment_id"] == "c-2")
    check("58 같은 사용자 하루 1회 → held(same_user_today)",
          r2["status"] == "held" and r2["reason"] == "same_user_today", r2.get("reason"))
    # 게시 전 중복 확인 — 이미 우리 답글 → replied(기존 id) · 게시 0
    def trep_ours(token, cid):
        return True, [{"id": "already-1", "username": "comma.seat", "is_reply_owned_by_me": True,
                       "timestamp": NOW.isoformat(timespec="seconds")}], None

    posted.clear()
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    with _with_api(fake_thread_replies=trep_ours, fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    check("59 게시 전 중복 확인(이미 우리 답글) → replied · 게시 호출 0",
          db.rows[0]["status"] == "replied" and db.rows[0]["reply_id"] == "already-1" and not posted, db.rows[0])
    # 중복 확인 실패 → fail-closed (게시 0 · retry_wait)
    posted.clear()
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    with _with_api(fake_thread_replies=lambda t, c: (False, [], {"status": 500, "error": "boom"}), fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    r = db.rows[0]
    check("60 중복 확인 실패 → fail-closed(게시 0 · new retry_wait · attempts 1)",
          not posted and r["status"] == "new" and r["reason"] == "retry_wait" and r["attempts"] == 1, r)
    # 24시간 넘은 대기 → held(expired)
    old = NOW - timedelta(hours=25)
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}),
                rows=[_acct_row(created_at=old.isoformat(timespec="seconds"))])
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    check("61 24시간 지난 대기 → held(expired)", db.rows[0]["status"] == "held"
          and db.rows[0]["reason"] == "expired", db.rows[0].get("reason"))
    # Instagram 답글 게시 경로
    ig_row = _acct_row(platform="instagram", comment_id="ig-1", media_id="m-1")
    ig_posted = []

    def post_ig(acc, token, cid, text):
        ig_posted.append(acc["id"])
        return {"ok": True, "id": "ig-reply-1"}

    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[ig_row])
    with _with_api(fake_post=post_ig):
        res = M.tick_sns_comment_bot(db, NOW)
    check("62 Instagram 답글 게시 경로 → replied", db.rows[0]["status"] == "replied"
          and db.rows[0]["reply_id"] == "ig-reply-1" and ig_posted == ["instagram:comma"], db.rows[0])
    # 검증 실패 답글 → held(validate_fail · 게시 0)
    posted.clear()
    bad_row = _acct_row(reply_text="주방정리 쿠폰 할인 받아가세요")
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[bad_row])
    with _with_api(fake_post=post_ok):
        res = M.tick_sns_comment_bot(db, NOW)
    check("63 문구 규칙 위반 답글 → held(validate_fail) · 게시 0",
          db.rows[0]["status"] == "held" and db.rows[0]["reason"] == "validate_fail" and not posted, db.rows[0])


# ---------------------------------------------------------------- 7. 오류 분기 (429·4xx·인증·5xx)
def test_error_branches():
    st0 = {"last_poll_at": NOW.isoformat(timespec="seconds")}

    # 429 → 즉시 중단 · 알림 · retry_wait (재시도 1회)
    MSGS.clear()
    db = FakeDB(settings=_settings(state=dict(st0)), rows=[_acct_row()])
    with _with_api(fake_post=lambda a, t, c, x: {"ok": False, "status": 429, "code": 4, "error": "rate limit"}):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    r = db.rows[0]
    check("64 429 → 즉시 중단(halted_until) · new retry_wait · attempts 1 · 루다 알림 1건",
          r["status"] == "new" and r["reason"] == "retry_wait" and r["attempts"] == 1
          and st.get("halted_until") and any("중단" in m for m in MSGS), {"r": r.get("reason"), "msgs": MSGS[:2]})
    # 중단 중엔 게시를 안 한다
    MSGS.clear()
    with _with_api(fake_post=lambda a, t, c, x: {"ok": True, "id": "should-not"}):
        res = M.tick_sns_comment_bot(db, NOW + timedelta(minutes=1))
    check("65 halted_until 전 → replied 차단", res["reply"]["skipped_reason"] == "halted"
          and db.rows[0]["status"] == "new", res["reply"])
    # 백오프(5분) 뒤 재시도 → 또 429 → 두 번째 실패는 held (중단은 60분 뒤 해제)
    with _with_api(fake_post=lambda a, t, c, x: {"ok": False, "status": 429, "code": 4, "error": "rate limit"}):
        res = M.tick_sns_comment_bot(db, NOW + timedelta(minutes=61))
    r = db.rows[0]
    check("66 429 두 번째 실패 → held(reply_failed) · attempts 2",
          r["status"] == "held" and r["reason"] == "reply_failed" and r["attempts"] == 2, r)
    # 400 → skipped (재시도 0)
    db = FakeDB(settings=_settings(state=dict(st0)), rows=[_acct_row()])
    with _with_api(fake_post=lambda a, t, c, x: {"ok": False, "status": 400, "code": 100, "error": "invalid parent"}):
        res = M.tick_sns_comment_bot(db, NOW)
    check("67 400 → skipped(http_400) · 재시도 0", db.rows[0]["status"] == "skipped"
          and db.rows[0]["reason"] == "http_400", db.rows[0].get("reason"))
    # 401/190 → held(auth_error) · 계정 차단 · 알림
    MSGS.clear()
    db = FakeDB(settings=_settings(state=dict(st0)), rows=[_acct_row()])
    with _with_api(fake_post=lambda a, t, c, x: {"ok": False, "status": 401, "code": 190, "error": "invalid token (code 190)"}):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    check("68 401/190 → held(auth_error) · 계정 차단 · 알림",
          db.rows[0]["status"] == "held" and db.rows[0]["reason"] == "auth_error"
          and st["accounts"]["threads:comma"]["ready"] is False
          and any("권한" in m or "토큰" in m for m in MSGS), {"r": db.rows[0], "st": st.get("accounts")})
    # 5xx → 재시도 1회 후 성공
    seq = {"n": 0}

    def flaky(a, t, c, x):
        seq["n"] += 1
        if seq["n"] == 1:
            return {"ok": False, "status": 500, "code": None, "error": "HTTP 500"}
        return {"ok": True, "id": "ok-after-retry"}

    db = FakeDB(settings=_settings(state=dict(st0)), rows=[_acct_row()])
    with _with_api(fake_post=flaky):
        M.tick_sns_comment_bot(db, NOW)
    check("69 5xx 1차 → retry_wait(attempts 1)", db.rows[0]["status"] == "new"
          and db.rows[0]["reason"] == "retry_wait" and db.rows[0]["attempts"] == 1, db.rows[0].get("reason"))
    with _with_api(fake_post=flaky):
        M.tick_sns_comment_bot(db, NOW + timedelta(minutes=6))
    check("70 백오프 뒤 재시도 성공 → replied", db.rows[0]["status"] == "replied"
          and db.rows[0]["reply_id"] == "ok-after-retry", db.rows[0].get("status"))
    # 5xx 두 번째 실패 → held
    db = FakeDB(settings=_settings(state=dict(st0)), rows=[_acct_row()])
    with _with_api(fake_post=lambda a, t, c, x: {"ok": False, "status": 503, "code": None, "error": "HTTP 503"}):
        M.tick_sns_comment_bot(db, NOW)
        M.tick_sns_comment_bot(db, NOW + timedelta(minutes=6))
    check("71 503 두 번째 실패 → held(reply_failed)", db.rows[0]["status"] == "held"
          and db.rows[0]["reason"] == "reply_failed", db.rows[0].get("status"))


# ---------------------------------------------------------------- 8. 알림·토큰 만료·pending 재분류
def test_notify_and_expiry():
    MSGS.clear()
    rows = [_acct_row(comment_id="h-1", status="held", verdict="hold", reason="sensitive_kw"),
            _acct_row(comment_id="h-2", status="held", verdict="hold", reason="llm_hold")]
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=rows)
    with _with_api():
        res = M.tick_sns_comment_bot(db, NOW)
    check("72 held → notify_held 재사용 1건 알림(루다) · notified_at 기록 · 24시간 기한 문구",
          res["notified"] == 2 and len(MSGS) == 1 and "[댓글 봇]" in MSGS[0] and "24시간 내 확인" in MSGS[0]
          and all(r.get("notified_at") for r in db.rows), {"notified": res["notified"], "msg": MSGS[:1]})
    MSGS.clear()
    with _with_api():
        res2 = M.tick_sns_comment_bot(db, NOW + timedelta(minutes=1))
    check("73 알림한 held 는 다시 알리지 않는다", res2["notified"] == 0 and not MSGS, res2.get("notified"))

    # 토큰 만료 14일·7일 전 알림 훅
    exp14 = NOW + timedelta(days=14)
    st = {"last_poll_at": NOW.isoformat(timespec="seconds")}
    db = FakeDB(settings=_settings(state=st))
    with patch.object(M.MA, "_load_state", return_value={}), \
            patch.object(M.MA, "_expiry_of", side_effect=lambda key, s: exp14 if key == "comma" else None):
        sent1 = M._check_token_expiry(db, NOW, st)
        sent2 = M._check_token_expiry(db, NOW + timedelta(hours=1), st)
    check("74 토큰 만료 D-14 알림 1회(같은 만료일 재알림 0)", sent1 == ["comma:14"] and sent2 == [], (sent1, sent2))
    exp7 = NOW + timedelta(days=7)
    with patch.object(M.MA, "_load_state", return_value={}), \
            patch.object(M.MA, "_expiry_of", side_effect=lambda key, s: exp7 if key == "comma" else None):
        sent3 = M._check_token_expiry(db, NOW, st)
    check("75 토큰 만료 D-7 알림(별도 1회)", sent3 == ["comma:7"], sent3)

    # pending 재분류 — LLM 상한이 풀린 다음 폴에서 auto 로
    pend = _acct_row(comment_id="p-1", verdict="pending", reason="llm_cap", reply_text="")
    db = FakeDB(settings=_settings(state={"last_poll_at": (NOW - timedelta(hours=2)).isoformat(timespec="seconds"),
                                         "next_reply_at": (NOW + timedelta(minutes=10)).isoformat(timespec="seconds")}),
                rows=[pend])
    stub = LLMStub({"verdict": "auto", "reason": "칭찬", "reply": "주방정리 칭찬 감사해요! 기분 좋아요 😊"})
    with patch.object(M, "classify_llm", side_effect=stub), _with_api():
        res = M.tick_sns_comment_bot(db, NOW)
    check("76 pending 재분류 → auto(new) · llm_used_at 기록",
          res["poll"]["pending_reclassified"] == 1 and db.rows[0]["verdict"] == "auto"
          and db.rows[0]["status"] == "new" and db.rows[0]["llm_used_at"], db.rows[0])
    # LLM 상한에 막힌 새 댓글 → pending 으로 저장
    def posts(token):
        if token != "tok-t-comma":
            return [], None
        return [{"id": "P1", "text": POST_TEXT, "permalink": "https://x/P1", "has_replies": True}], None

    def conv(token, post_id):
        return [{"id": "c-llm", "username": "u9", "is_reply_owned_by_me": False, "text": "주방정리 어떻게 해요?",
                 "replied_to": {"id": "P1"}, "root_post": {"id": "P1"}, "has_replies": False,
                 "timestamp": "2026-12-28T05:00:00+0000"}], None

    db = FakeDB(settings=_settings(enabled=True))
    with patch.object(M, "classify_llm", side_effect=RuntimeError("should not be called")), \
            patch.object(M, "_llm_today", return_value=M.MAX_LLM_PER_DAY), \
            _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW)
    check("77 LLM 상한 소진 → 새 댓글 pending(llm_cap) 저장",
          len(db.rows) == 1 and db.rows[0]["verdict"] == "pending" and db.rows[0]["reason"] == "llm_cap", db.rows[:1])


# ---------------------------------------------------------------- 9. 뮤즈 TASK-369 필수 보완 반영분
def test_review_fixes():
    def posts(token):
        if token == "tok-t-comma":
            return [{"id": "P1", "text": POST_TEXT, "permalink": "https://x/P1", "has_replies": True}], None
        if token == "tok-t-finds":
            return [{"id": "P2", "text": POST_TEXT, "permalink": "https://x/P2", "has_replies": True}], None
        return [], None

    def conv(token, post_id):
        if token == "tok-t-comma":
            return [{"id": "c-a", "username": "u1", "text": "감사합니다!", "replied_to": {"id": "P1"},
                     "root_post": {"id": "P1"}, "has_replies": False,
                     "timestamp": "2026-12-28T05:30:00+0000"}], None
        return [{"id": "c-b", "username": "u2", "text": "감사합니다!", "replied_to": {"id": "P2"},
                 "root_post": {"id": "P2"}, "has_replies": False,
                 "timestamp": "2026-12-28T05:30:00+0000"}], None

    # 78 설정 없음 → 기본 허용은 threads:comma 하나뿐(대표 승인 14:15 "@comma.seat 먼저")
    db = FakeDB(settings={"sns_comment_bot.enabled": True, "sns_comment_bot.state": {}})
    check("78 계정 목록 설정 없음 → 기본값 ['threads:comma'] 만",
          M._allowed_accounts(db) == ["threads:comma"], M._allowed_accounts(db))
    with _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW, dry_run=True)
    accs = res["poll"]["accounts"]
    check("79 기본 허용 → 폴링은 threads:comma 만 · 나머지 3계정 not_allowed",
          accs["threads:comma"]["polled"] is True and accs["threads:commafinds"].get("skipped") == "not_allowed"
          and accs["instagram:comma"].get("skipped") == "not_allowed"
          and accs["instagram:commafinds"].get("skipped") == "not_allowed"
          and res["poll"]["would_reply"] == 1, accs)
    # 79-b 목록에 두 계정을 넣으면 둘 다 폴링
    db = FakeDB(settings={"sns_comment_bot.enabled": True, "sns_comment_bot.state": {},
                          "sns_comment_bot.accounts": ["threads:comma", "threads:commafinds"]})
    with _with_api(fake_posts=posts, fake_conv=conv):
        res = M.tick_sns_comment_bot(db, NOW, dry_run=True)
    accs = res["poll"]["accounts"]
    check("80 계정 목록에 @alzzajikgu Threads 추가 → 두 계정 모두 폴링(즉시 ON)",
          accs["threads:comma"]["polled"] is True and accs["threads:commafinds"]["polled"] is True
          and accs["instagram:comma"].get("skipped") == "not_allowed", accs)
    # 81 목록 [] → 아무것도 안 함
    db = FakeDB(settings={"sns_comment_bot.enabled": True,
                          "sns_comment_bot.state": {"last_poll_at": NOW.isoformat(timespec="seconds")},
                          "sns_comment_bot.accounts": []}, rows=[_acct_row()])
    with _with_api():
        res = M.tick_sns_comment_bot(db, NOW)
    check("81 계정 목록 [] → 답글 패스 no_accounts · 게시 0",
          res["reply"]["skipped_reason"] == "no_accounts" and db.rows[0]["status"] == "new", res["reply"])

    # 82 LLM 예상 밖 판정값 → hold
    stub = LLMStub({"verdict": "maybe", "reason": "", "reply": "좋아요"})
    with patch.object(M, "classify_llm", side_effect=stub):
        r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, [], NOW)
    check("82 LLM 예상 밖 판정값 → hold(llm_unknown_verdict) · auto 아님",
          r["verdict"] == "hold" and r["reason"] == "llm_unknown_verdict" and r["reply_text"] == "", r)
    with patch.object(M, "classify_llm", return_value="auto"):
        r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, [], NOW)
    check("83 LLM 반환이 dict 가 아니면 → hold(llm_parse) · 예외 없음",
          r["verdict"] == "hold" and r["reason"] == "llm_parse", r)
    with patch.object(M, "classify_llm", return_value=None):
        r = M._classify_comment("comma", "주방정리 팁 감사합니다 ㅎㅎ", POST_TEXT, "comma.seat",
                                {"llm_this_poll": 0, "llm_today": 0}, [], NOW)
    check("84 LLM 반환 None → hold (예외 없음)", r["verdict"] == "hold", r)

    # 85 읽기 429 → 폴링 즉시 중단 + 알림 · 다른 계정 읽기 0
    MSGS.clear()
    called = []

    def posts_429(token):
        called.append(token)
        return [], {"status": 429, "error": "too many requests (code 4)"}

    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts_429):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    check("85 읽기 429 → 즉시 중단(halted_until) · 알림 1건 · 남은 계정 읽기 0",
          bool(st.get("halted_until")) and called == ["tok-t-comma"] and any("중단" in m for m in MSGS)
          and res["poll"]["accounts"]["threads:comma"].get("halted") is True
          and "instagram:comma" not in res["poll"]["accounts"],
          {"called": called, "st": st.get("halted_until"), "acc": list(res["poll"]["accounts"])})

    # 86 읽기 401 → 계정 차단 + 알림 · 다음 계정은 계속
    MSGS.clear()

    def posts_401(token):
        if token == "tok-t-comma":
            return [], {"status": 401, "error": "invalid token (code 190)"}
        if token == "tok-t-finds":
            return [{"id": "P2", "text": POST_TEXT, "permalink": "https://x/P2", "has_replies": False}], None
        return [], None

    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts_401):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    accs = res["poll"]["accounts"]
    check("86 읽기 401 → 계정 차단(ready False) + 계정별 알림 · 다음 계정은 계속 폴링",
          st["accounts"]["threads:comma"]["ready"] is False and accs["threads:comma"].get("error")
          and accs.get("threads:commafinds", {}).get("polled") is True
          and any("권한" in m or "토큰" in m for m in MSGS),
          {"st": st["accounts"].get("threads:comma"), "acc": accs.get("threads:commafinds")})

    # 87 게시 전 중복 확인 429 → 즉시 중단 + 알림 + retry_wait
    MSGS.clear()
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=[_acct_row()])
    with _with_api(fake_comment_replies=lambda a, t, c: (False, [], {"status": 429, "error": "rate limit (code 4)"})):
        res = M.tick_sns_comment_bot(db, NOW)
    st = db.settings["sns_comment_bot.state"]
    r = db.rows[0]
    check("87 게시 전 중복 확인 429 → 즉시 중단(halted_until)·알림 · new retry_wait",
          r["status"] == "new" and r["reason"] == "retry_wait" and r["attempts"] == 1
          and bool(st.get("halted_until")) and any("중단" in m for m in MSGS), {"r": r.get("reason")})

    # 88 첫 행 게시 400 → 같은 tick 에 둘째 행 게시 0 · next_reply_at 설정
    posted = []

    def post_400(acc, token, cid, text):
        posted.append(cid)
        return {"ok": False, "status": 400, "code": 100, "error": "invalid parent (code 100)"}

    rows = [_acct_row(comment_id="c-1", author_name="u1"), _acct_row(comment_id="c-2", author_name="u2")]
    db = FakeDB(settings=_settings(state={"last_poll_at": NOW.isoformat(timespec="seconds")}), rows=rows)
    with _with_api(fake_post=post_400):
        res = M.tick_sns_comment_bot(db, NOW)
    r1 = next(r for r in db.rows if r["comment_id"] == "c-1")
    r2 = next(r for r in db.rows if r["comment_id"] == "c-2")
    st = db.settings["sns_comment_bot.state"]
    check("88 첫 행 게시 400 → 둘째 행 게시 0(같은 tick 종료 · next_reply_at 설정)",
          r1["status"] == "skipped" and r2["status"] == "new" and posted == ["c-1"] and bool(st.get("next_reply_at")),
          {"posted": posted, "r2": r2["status"]})

    # 89 작성 24시간 지난 댓글 → 자동 답글 없이 held(stale_comment)
    old_utc = (NOW - timedelta(hours=30)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")

    def posts_old(token):
        if token != "tok-t-comma":
            return [], None
        return [{"id": "P9", "text": POST_TEXT, "permalink": "https://x/P9", "has_replies": True}], None

    def conv_old(token, post_id):
        return [{"id": "c-old", "username": "oldie", "text": "감사합니다!", "replied_to": {"id": "P9"},
                 "root_post": {"id": "P9"}, "has_replies": False, "timestamp": old_utc}], None

    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts_old, fake_conv=conv_old):
        res = M.tick_sns_comment_bot(db, NOW)
    r = db.rows[0]
    check("89 작성 24시간 지난 댓글 → 자동답글 없이 held(stale_comment)",
          r["status"] == "held" and r["reason"] == "stale_comment", {"s": r.get("status"), "reason": r.get("reason")})

    # 90 (platform, comment_id) UNIQUE — 플랫폼 다르면 둘 다 저장 · 같은 플랫폼 중복 0
    db = FakeDB()
    a = M._insert_row(db, dict(_acct_row(comment_id="same-id", platform="threads"), verdict="skip", reason="x",
                               status="skipped", reply_text="", llm_used_at=None))
    b = M._insert_row(db, dict(_acct_row(comment_id="same-id", platform="instagram"), verdict="skip", reason="x",
                               status="skipped", reply_text="", llm_used_at=None))
    c = M._insert_row(db, dict(_acct_row(comment_id="same-id", platform="threads"), verdict="skip", reason="x",
                               status="skipped", reply_text="", llm_used_at=None))
    check("90 (platform, comment_id) UNIQUE — 플랫폼 다르면 둘 다 저장 · 같은 플랫폼 중복 0",
          bool(a) and bool(b) and c is None and len(db.rows) == 2, {"a": a, "b": b, "c": c, "n": len(db.rows)})

    # 91 알림 하루 1회는 계정(scope)별 · 전송 실패 시 억제 표시를 남기지 않는다
    MSGS.clear()
    st2 = {}
    db = FakeDB()
    with patch.object(M, "insert_message", side_effect=fake_insert_message):
        ok1 = M._alert_once(db, st2, "auth", NOW, "알림1", scope="threads:comma")
        ok2 = M._alert_once(db, st2, "auth", NOW, "알림2", scope="threads:commafinds")
        ok3 = M._alert_once(db, st2, "auth", NOW, "알림1-다시", scope="threads:comma")
    check("91 알림 하루 1회는 계정별 — 두 계정 모두 알림 · 같은 계정 재알림 0",
          ok1 and ok2 and not ok3 and len(MSGS) == 2, len(MSGS))
    st3 = {}
    with patch.object(M, "insert_message", side_effect=RuntimeError("boom")):
        okf = M._alert_once(db, st3, "halt", NOW, "x")
    after_fail = dict(st3)
    ok4 = M._alert_once(db, st3, "halt", NOW, "x")
    check("92 알림 전송 실패 → 억제 표시 미기록 · 다음 호출 재시도 성공",
          (not okf) and after_fail == {} and ok4 is True, {"okf": okf, "st": after_fail, "ok4": ok4})

    # 93 dry_run would 집계 필드 — 이미 답글 있는 댓글은 would_reply 0
    def posts_d(token):
        if token != "tok-t-comma":
            return [], None
        return [{"id": "P1", "text": POST_TEXT, "permalink": "https://x/P1", "has_replies": True}], None

    def conv_d(token, post_id):
        return [{"id": "c-ans", "username": "u1", "text": "좋아요", "replied_to": {"id": "P1"},
                 "root_post": {"id": "P1"}, "has_replies": True,
                 "timestamp": "2026-12-28T05:30:00+0000"}], None

    def trep_d(token, cid):
        return True, [{"id": "r1", "username": "comma.seat", "is_reply_owned_by_me": True}], None

    db = FakeDB(settings=_settings(enabled=True))
    with _with_api(fake_posts=posts_d, fake_conv=conv_d, fake_thread_replies=trep_d):
        res = M.tick_sns_comment_bot(db, NOW, dry_run=True)
    a = res["poll"]["accounts"]["threads:comma"]
    check("93 dry_run → would_reply 집계·skip 집계 (이미 답글 있는 댓글 → would_reply 0)",
          res["poll"]["would_reply"] == 0 and a["would"]["auto"] == 0 and a["would"]["skip"] == 1
          and a["details"][0]["reason"] == "already_answered", {"would": a.get("would")})


# ---------------------------------------------------------------- 정책 게이트 (2026-12-29)
def test_policy_gate():
    """제휴 정책 게이트 정적 단언 — 타인 댓글봇(mw_comment_meta·mw_comment_bot)은 제휴 링크·#광고 0건.
    notes/affiliate-platform-policy-gate-20261229.md §2."""
    import inspect
    src_meta = inspect.getsource(M)
    src_bot = inspect.getsource(C)
    check("정책 게이트 댓글봇: https 제휴 링크 → contact_or_link 차단",
          M.validate_reply_meta("comma", "주방정리", "여기서 보세요 https://link.coupang.com/a/abc", []) == "contact_or_link")
    check("정책 게이트 댓글봇: 알리 추적 링크 → contact_or_link 차단",
          M.validate_reply_meta("comma", "주방정리", "여기요 https://s.click.aliexpress.com/e/_abc", []) == "contact_or_link")
    check("정책 게이트 댓글봇: #광고 해시태그 → hashtag 차단(Threads·Instagram 댓글 링크·광고 0)",
          M.validate_reply_meta("comma", "주방정리", "주방정리 팁 #광고 좋아요", []) == "hashtag")
    check("정책 게이트 댓글봇: 쿠팡 파트너스·제휴 문구 → sales_word 차단",
          M.validate_reply_meta("comma", "주방정리", "주방정리 쿠팡 파트너스 링크예요", []) == "sales_word")
    check("정책 게이트 댓글봇 소스 정적: HASHTAG_RE('#\\S')·SALES_RE(파트너스·제휴)·URL_RE·'링크·이메일·전화번호 금지' · '#광고' 생성 0",
          'HASHTAG_RE = re.compile(r"#\\S")' in src_meta and "SALES_RE" in src_meta and "contact_or_link" in src_bot
          and "링크·이메일·전화번호 금지" in src_bot and "#광고" not in src_meta and "#광고" not in src_bot
          and 'URL_RE = re.compile(r"https?://|www\\."' in src_bot)


# ---------------------------------------------------------------- 2026-12-29 SG — 하드 가드 강화 · Threads 답글 code 24 수정
def test_sg_guards():
    """SG — 맨 도메인 링크 · 메신저 유도 · 평문 홍보어 하드 차단(오탐 0) + 댓글봇 Threads 답글 준비 대기·재시도·/replies 중복 차단."""
    import inspect
    src_meta = inspect.getsource(M)
    # 1) 스킴 없는 맨 도메인 링크 → contact_or_link
    for bad in ("bitl.bz/NvUUlT", "link.coupang.com/a/x", "s.click.aliexpress.com/e/_c4", "hub.html",
                "naver.com", "bit.ly/abc", "ozip.me/FcJvfq9?af", "poery.me/t8hh7izdpg", "test.co.kr"):
        check("SG 맨 도메인 링크 차단 — " + bad,
              M.validate_reply_meta("comma", "주방정리", "주방정리 " + bad + " 참고하세요", []) == "contact_or_link")
    # 2) 메신저 유도 → messenger
    for word in ("카톡", "텔레그램", "오픈채팅"):
        check("SG 메신저 유도 차단 — " + word,
              M.validate_reply_meta("comma", "주방정리", "주방정리 " + word + " 남겨 주세요", []) == "messenger")
    # 3) 평문 홍보어 → promo_word
    for word in ("광고", "홍보", "대가성", "쿠팡", "무료배송", "이벤트"):
        check("SG 평문 홍보어 차단 — " + word,
              M.validate_reply_meta("comma", "주방정리", "주방정리 " + word + " 좋아요", []) == "promo_word")
    # 4) 기존 사유 우선순위 유지 · 일반 문장 속 마침표/영문 약어/수치는 오탐 0
    check("SG 기존 해시태그 광고 → hashtag 유지",
          M.validate_reply_meta("comma", "주방정리", "주방정리 팁 #광고 좋아요", []) == "hashtag")
    check("SG 기존 쿠팡 파트너스 → sales_word 유지",
          M.validate_reply_meta("comma", "주방정리", "주방정리 쿠팡 파트너스 링크예요", []) == "sales_word")
    for oktext in ("좋아요 e.g. 참고하세요", "미국 U.S. 기준으로도 좋아요", "오전 A.M. 기준 좋아요",
                   "1.5kg 이하 상품이에요", "2026.12.29 기준 가격이에요", "No.1 상품 좋아요",
                   "ver.2.0 업데이트 됐어요", "etc. 그리고 좋아요", "P.S. 참고하세요"):
        check("SG 오탐 0 — " + oktext, C.validate_reply("comma", "한글 댓글입니다", oktext) == "",
              C.validate_reply("comma", "한글 댓글입니다", oktext))

    # 5) _post_threads_reply — 컨테이너 준비(FINISHED) 대기 → publish (code 24 수정)
    acc_t = {"id": "threads:comma", "platform": "threads", "key": "comma", "handle": "comma.seat", "channel": "comma"}
    FC_NOTE = "감사합니다! 작은 트레이가 도움이 되셨다니 기뻐요 😊"

    def fake_http_ok(method, url, params=None, data=None, timeout=None):
        if method == "POST" and url.endswith("/29792375437071670/threads"):
            return {"ok": True, "status": 200, "json": {"id": "rc1"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    flow = {"wait": [], "pub": []}

    def fake_wait_ok(kind, cid, token, timeout=None):
        flow["wait"].append((kind, cid, timeout))
        return {"ok": True, "status": "FINISHED"}

    def fake_pub_ok(acc, token, cid):
        flow["pub"].append(cid)
        return {"ok": True, "media_id": "r-ok", "url": "https://www.threads.com/@comma.seat/post/R1"}

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", side_effect=fake_wait_ok), \
         patch.object(M.MA, "_threads_publish_call", side_effect=fake_pub_ok):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — 컨테이너 FINISHED 대기 뒤 publish 성공",
          r.get("ok") is True and r.get("id") == "r-ok" and flow["wait"] == [("threads", "rc1", M.MA.THREADS_COMMENT_WAIT_TIMEOUT)]
          and flow["pub"] == ["rc1"], (r, flow))

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", return_value={"ok": False, "status": "IN_PROGRESS",
                                                             "error": "status_wait_timeout (IN_PROGRESS)"}), \
         patch.object(M.MA, "_threads_publish_call", side_effect=AssertionError("publish must not be called")):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — 준비 대기 실패 → publish 0 · reply_status 오류",
          r.get("ok") is False and "reply_status" in str(r.get("error")), r)

    seq = [{"ok": False, "status": 400, "error": "publish: The media cannot be found."},
           {"ok": True, "media_id": "r2", "url": "https://www.threads.com/@comma.seat/post/R2"}]
    pub2 = []

    def fake_pub_cnf(acc, token, cid):
        pub2.append(cid)
        return seq[min(len(pub2) - 1, len(seq) - 1)]

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", side_effect=fake_wait_ok), \
         patch.object(M.MA, "_threads_publish_call", side_effect=fake_pub_cnf), \
         patch.object(M.MA, "THREADS_COMMENT_RETRY_SEC", 0.0):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — cannot be found 1회 재시도(같은 컨테이너) → 성공",
          r.get("ok") is True and r.get("id") == "r2" and pub2 == ["rc1", "rc1"], (r, pub2))

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", side_effect=fake_wait_ok), \
         patch.object(M.MA, "_threads_publish_call", return_value={"ok": False, "status": 400,
                                                                   "error": "publish: media cannot be found."}), \
         patch.object(M.MA, "THREADS_COMMENT_RETRY_SEC", 0.0), \
         patch.object(M, "_threads_comment_replies", side_effect=AssertionError("replies must not be checked")):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — cannot be found 2회 → 실패(재시도 1회로 끝)",
          r.get("ok") is False and "cannot be found" in str(r.get("error")), r)

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", side_effect=fake_wait_ok), \
         patch.object(M.MA, "_threads_publish_call", return_value={"ok": False, "status": 500, "error": "publish: reply down"}), \
         patch.object(M, "_threads_comment_replies", return_value=(True, [{"id": "r9", "username": "comma.seat",
                                                                          "is_reply_owned_by_me": True}], None)):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — 다른 오류 → /replies 에 이미 단 답글 있으면 성공(replies_check) · 중복 게시 0",
          r.get("ok") is True and r.get("id") == "r9" and r.get("verified") == "replies_check", r)

    with patch.object(M.MA, "_http", side_effect=fake_http_ok), \
         patch.object(M.MA, "_wait_container", side_effect=fake_wait_ok), \
         patch.object(M.MA, "_threads_publish_call", return_value={"ok": False, "status": 500, "error": "publish: reply down"}), \
         patch.object(M, "_threads_comment_replies", return_value=(True, [], None)):
        r = M._post_threads_reply(acc_t, "tok-t-comma", "c-1", FC_NOTE)
    check("SG 댓글봇 Threads 답글 — 다른 오류 + /replies 에 내 답글 없음 → 실패",
          r.get("ok") is False and "reply down" in str(r.get("error")), r)

    check("SG 정적 — 댓글봇 답글 안정화(_wait_container·THREADS_COMMENT_WAIT_TIMEOUT·cannot be found·replies_check·PROMO_WORD_RE)",
          'wait = MA._wait_container("threads", container_id, token, timeout=MA.THREADS_COMMENT_WAIT_TIMEOUT)' in src_meta
          and "MA._threads_publish_call(meta, token, container_id)" in src_meta
          and "cannot be found" in src_meta and "replies_check" in src_meta
          and "PROMO_WORD_RE.search(text)" in src_meta,
          "mw_comment_meta 정적 배선")


# ---------------------------------------------------------------- 실행
def main():
    test_classify()
    test_policy_gate()
    test_sg_guards()
    test_validate()
    test_collect_threads()
    test_collect_instagram()
    test_poll_flow()
    test_reply_gates()
    test_error_branches()
    test_notify_and_expiry()
    test_review_fixes()
    print(f"SELFCHECK OK {passed}/{total}" if not fails else f"FAIL ({len(fails)}건) {passed}/{total}")
    for f in fails:
        print("  -", f[:300])
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
