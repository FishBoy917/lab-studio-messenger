# -*- coding: utf-8 -*-
"""mw_comment_meta.py — Threads·Instagram 댓글 봇 (Meta 공식 API 전용) (2026-12-28 MCM)

역할
  · 60분(POLL_GAP_SEC)마다 우리 게시물(Threads @comma.seat·@alzzajikgu / Instagram 2계정)의 댓글을 읽어
    public.sns_comment_bot 에 기록한다. 공식 API 만 쓴다(브라우저 자동화·비밀번호 로그인 0).
  · 공감·칭찬(효능 주장 제외)·사용 소감·간단 팁·글에 명시된 단순 질문 → 자동 답글(계정 톤 분리).
  · 질문·불만·환불·배송·가격·재고·제휴·협찬·개인정보·비방·법적·의료·안전·낮은 신뢰도 → held + 루다 알림(24시간 기한).
  · 광고·스팸·링크·코인·팔로우 유도 → skipped(기록만 — 삭제·차단·신고 같은 조치는 하지 않는다).
  · 답글 대상이 아닌 것: 우리 계정 댓글·고정댓글(작성자 ID) · 2단계 대댓글(우리 답글에 달린 답글, not_top_level)
    · 이미 우리 답글이 있는 스레드(already_answered).
  · 한도: 같은 댓글 스레드 1회(comment_id UNIQUE + 게시 전 /replies 확인 fail-closed) · 같은 사용자 하루 1회
    · 계정당 하루 5건 · 합산 10건(초과분은 버리지 않고 held) · 답글 08:00~23:00 KST(심야는 아침 회차로 이월)
    · 답글 간 최소 60초 + 1~5분 랜덤 지터(다음 답글 시각을 상태에 저장 — 작업자 tick 을 막지 않는다).
  · 429·스팸성 오류 → 즉시 중단(fail-closed) + 루다 알림 · 재시도 1회(지수 백오프) 후 실패하면 held.
  · Threads 장기 토큰 만료 14일·7일 전 알림 훅.

재사용(무수정)
  · mw_comment_bot.classify_rule · classify_llm · validate_reply · notify_held · _lang_of
  · mw_meta_api._http · _threads_publish · threads_token · instagram_token · _expiry_of · _sig · _load_state
  · mw_messages.insert_reply(알림) · mw_core(KST·lit·log)

연결
  · mw_routines.tick → tick_sns_comment_bot(db, now) (20초 tick · 내부 60분 폴링 게이트)
  · 표 public.sns_comment_bot · 설정 lab_settings[sns_comment_bot.enabled · sns_comment_bot.accounts · sns_comment_bot.state]
    - sns_comment_bot.enabled: 정확히 true 일 때만 동작(옵트인 · 킬 스위치)
    - sns_comment_bot.accounts: 켜 둔 계정(플랫폼:계정) JSON 배열 — 없으면 기본값 ['threads:comma'] 만(대표님 승인 14:15 "@comma.seat 먼저")
      예: ["threads:comma", "threads:commafinds"] · IG 2계정은 토큰 재발급 뒤에 추가
  · 비밀값(워커 .env): THREADS_TOKEN_COMMA_SEAT · THREADS_TOKEN_ALZZAJIKGU · INSTAGRAM_TOKEN_COMMA_SEAT · INSTAGRAM_TOKEN_ALZZAJIKGU
"""
from __future__ import annotations

import difflib
import json
import random
import re
import time
from datetime import datetime, timedelta

import mw_meta_api as MA
from mw_comment_bot import (_lang_of, PROMO_WORD_RE, classify_llm, classify_rule, notify_held,
                            validate_reply)
from mw_core import KST, lit, log
from mw_messages import insert_reply as insert_message

# ---------------------------------------------------------------- 상수 (확정 스펙)
POLL_GAP_SEC = 3600                 # 폴링 주기 60분
DAILY_CAP_ACCOUNT = 5               # 계정당 하루 답글 상한 (Meta 계정 = comma · commafinds)
DAILY_CAP_TOTAL = 10                # 합산 하루 상한 (2계정)
REPLY_MIN_INTERVAL_SEC = 60         # 답글 간 최소 간격
REPLY_JITTER_MIN_SEC = 60           # + 1분 랜덤 지터
REPLY_JITTER_MAX_SEC = 300          # ~ + 5분 랜덤 지터 (실효 간격 2~6분)
REPLY_WINDOW_START_H = 8            # 답글 시간대 08:00~23:00 KST
REPLY_WINDOW_END_H = 23
NEW_MAX_AGE_HOURS = 24              # new 가 24시간 넘으면 held(expired)
MAX_LLM_PER_POLL = 10               # 폴 1회 LLM 분류 상한
MAX_LLM_PER_DAY = 60                # 하루 LLM 분류 상한
MAX_META_REPLY_CHARS = 120          # 답글 1~2문장(80자 내외) — 상한 120자
MAX_ATTEMPTS = 2                    # 실패 1회 → 백오프 뒤 1회 재시도 · 두 번째 실패는 held
RETRY_BACKOFF_SEC = 300             # 지수 백오프 기준 (1회 5분)
MAX_SIMILARITY = 0.82               # 동일·유사 문구 반복 금지 (정규화 유사도)
RECENT_REPLY_N = 15                 # 최근 답글 비교 표본
THREADS_POSTS_LIMIT = 50
CONVERSATION_LIMIT = 100
IG_MEDIA_LIMIT = 25
IG_COMMENTS_LIMIT = 100
STATE_KEY = "sns_comment_bot.state"
ENABLED_KEY = "sns_comment_bot.enabled"
ALLOW_KEY = "sns_comment_bot.accounts"      # 켜 둔 계정(플랫폼:계정) JSON 배열 — 없으면 기본값만
DEFAULT_ALLOWED = ("threads:comma",)        # 대표님 승인(14:15) — 1차는 @comma.seat만 ON
STALE_COMMENT_HOURS = 24                    # 댓글 작성 시각이 이보다 오래되면 자동 답글 없이 held
PLATFORMS = ("threads", "instagram")
REQUIRED_SCOPES = {
    "threads": ("threads_manage_replies", "threads_read_replies"),
    "instagram": ("instagram_manage_comments",),
}
TOKEN_EXPIRY_ALERT_DAYS = (14, 7)   # Threads 장기 토큰 만료 14일·7일 전 알림

# ---------------------------------------------------------------- 문구 규칙
# 기존 유튜브 SENSITIVE_RE(환불·교환·결제·협찬·개인정보·비방·법적 …) 위에 Meta 전용 키워드를 더한다.
META_SENSITIVE_RE = re.compile(
    r"배송|택배|운송장|가격|얼마|재고|품절|입고|효능|효과|부작용|의료|병원|복용|처방|치료|안전|"
    r"사고|화상|부상|다쳤|상처|사이즈|정품|보증|수리|A/?S|전화|연락처|주소|계좌|결제", re.I)
META_SPAM_RE = re.compile(
    r"팔로우\s*(?:해|유도|해요|부탁|하세요)|선팔|맞팔|언팔|리그램|리포스트|에어드랍|바카라|토토|"
    r"재택\s*알바|부업\s*문의|수익\s*보장", re.I)
HASHTAG_RE = re.compile(r"#\S")
MENTION_RE = re.compile(r"@[\w.]+")
PRICE_RE = re.compile(r"\d[\d,]*\s*(?:천|만|백)?\s*원|₩|\$\s?\d")
SALES_RE = re.compile(r"할인|쿠폰|세일|특가|최저가|공동구매|구매|주문|판매|링크|프로필|파트너스|제휴")
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")
HANGUL_TOKEN_RE = re.compile(r"[가-힣]{2,}|[A-Za-z]{2,}")
SENTENCE_END_RE = re.compile(r"[.!?…]")

# 계정 톤 분리 — @comma.seat(따뜻한 생활 톤) / @alzzajikgu(담백한 가성비 톤) · 템플릿 미공유
THANKS_META = {
    "comma": {
        "ko": [
            "이렇게 남겨 주셔서 고마워요. 오늘 집안일이 조금은 가벼워지셨으면 좋겠어요 ☺️",
            "따뜻한 한마디 감사해요. 살림에 작게나마 도움이 되었길 바라요.",
            "읽어 주셔서 고마워요. 일상에 스며드는 팁으로 계속 찾아올게요.",
            "공감해 주셔서 감사해요. 오늘도 편안한 하루 보내세요 🌿",
            "이야기 나눠 주셔서 고마워요. 다음에도 생활 속 작은 팁 들고 올게요.",
            "함께 봐 주셔서 감사해요. 늘 도움이 되는 모습 보여 드릴게요.",
        ],
        "en": [
            "Thank you for the kind words — glad it was helpful!",
            "Thanks for stopping by! Hope it makes your day a little lighter.",
        ],
    },
    "commafinds": {
        "ko": [
            "확인해 주셔서 감사합니다. 가성비 기준에 도움이 되었길 바랍니다.",
            "관심 가져 주셔서 고맙습니다. 다음에도 괜찮은 직구템으로 정리해 드리겠습니다.",
            "반응 남겨 주셔서 감사합니다. 실사용 기준으로 계속 골라 보겠습니다.",
            "읽어 주셔서 감사합니다. 쓸 만한 것만 가려 올리겠습니다.",
            "코멘트 감사합니다. 다음 비교에도 참고하겠습니다.",
            "확인 감사합니다. 판단에 도움이 되는 정보로 이어 가겠습니다.",
        ],
        "en": [
            "Thanks for reading — glad the breakdown was useful.",
            "Appreciate the note! I'll keep comparing the value picks.",
        ],
    },
}

# 핵심어 판정에서 빼는 인사·대명사·상투어 (2자 이상 토큰만 본다)
_STOPWORDS = {
    "감사", "감사합니다", "감사해요", "감사합니당", "고맙습니다", "고마워요", "진짜", "정말", "너무",
    "이거", "저거", "그거", "이게", "그게", "이런", "저런", "오늘", "있어요", "없어요", "해요",
    "합니다", "같아요", "좋아요", "좋은", "좋네요", "좋아용", "쓸만해요", "쓸만해", "저는", "나는",
    "제가", "우리", "많이", "조금", "아주", "완전", "정도", "이번", "다음", "그냥", "보여요",
    "하네요", "네요", "해주세요", "이네요", "인데요", "거예요", "이에요", "예요", "하지만", "그리고",
    "그래서", "그런데", "그건", "이건", "저건", "대박", "짱", "굿",
}

_TS_FIELDS = ("commented_at", "llm_used_at", "notified_at", "replied_at")
_INSERT_COLS = ("platform", "account", "handle", "comment_id", "media_id", "media_permalink", "media_text",
                "author_name", "comment_text", "commented_at", "verdict", "reason", "status",
                "reply_text", "llm_used_at")


# ---------------------------------------------------------------- 시간·설정 헬퍼
def _now_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if getattr(now, "tzinfo", None) is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def _parse_ts(value):
    if not value:
        return None
    try:
        s = str(value).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?)([+-]\d{2})(\d{2})$", s)
        if m:
            s = m.group(1) + m.group(2) + ":" + m.group(3)
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt
    except Exception:  # noqa: BLE001
        return None


def _day_start(dt: datetime) -> datetime:
    return dt.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)


def _rows(db, sql):
    rows = db.q(sql)
    if isinstance(rows, list) and rows:
        data = rows[0].get("rows")
        if isinstance(data, str):
            data = json.loads(data)
        if isinstance(data, list):
            return data
    return []


def _get_setting(db, key):
    rows = db.q("select value::text as v from public.lab_settings where key = " + lit(key) + " limit 1")
    if not (isinstance(rows, list) and rows):
        return None
    raw = rows[0].get("v")
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            return raw
    return raw


def _state(db) -> dict:
    value = _get_setting(db, STATE_KEY)
    return value if isinstance(value, dict) else {}


def _save_state(db, state: dict) -> None:
    body = json.dumps(state, ensure_ascii=False)
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(STATE_KEY) + ", " + lit(body) + "::jsonb, now(), 'worker') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = 'worker'")


def _update(db, row_id, **fields) -> None:
    sets = []
    for key, value in fields.items():
        if key == "attempts":
            sets.append("attempts = " + str(int(value or 0)))
        elif key in _TS_FIELDS:
            sets.append(key + " = " + (lit(value) + "::timestamptz" if value else "null"))
        else:
            sets.append(key + " = " + lit(value))
    sets.append("updated_at = now()")
    db.q("update public.sns_comment_bot set " + ", ".join(sets) + " where id = " + lit(str(row_id)) + "::uuid")


def _insert_row(db, row: dict):
    """새 댓글 1건 insert (comment_id UNIQUE — on conflict do nothing) → 새 id 또는 None."""
    vals = []
    for col in _INSERT_COLS:
        value = row.get(col)
        if col in ("commented_at", "llm_used_at"):
            vals.append(lit(value) + "::timestamptz" if value else "null")
        else:
            vals.append(lit(value if value is not None else ""))
    sql = ("insert into public.sns_comment_bot (" + ", ".join(_INSERT_COLS) + ") values (" + ", ".join(vals) + ") "
           "on conflict (platform, comment_id) do nothing returning id::text as id")
    out = db.q(sql)
    if isinstance(out, list) and out and isinstance(out[0], dict) and out[0].get("id"):
        return str(out[0]["id"])
    return None


# ---------------------------------------------------------------- 계정·토큰
def _account_list() -> list[dict]:
    out = []
    for key, acc in MA.META_ACCOUNTS.items():
        for platform in PLATFORMS:
            out.append({"id": platform + ":" + key, "platform": platform, "key": key,
                        "channel": key, "handle": str(acc.get("handle") or "")})
    return out


def _acc_map() -> dict:
    return {a["id"]: a for a in _account_list()}


def _allowed_accounts(db) -> list:
    """켜 둔 계정(플랫폼:계정) 목록 — lab_settings['sns_comment_bot.accounts'] JSON 배열.
    설정이 없거나 잘못되면 DEFAULT_ALLOWED(threads:comma) 만 — 대표님 승인 범위 밖 계정은 명시할 때만 켜진다."""
    valid_ids = {a["id"] for a in _account_list()}
    raw = _get_setting(db, ALLOW_KEY)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            raw = None
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip() in valid_ids]
    return list(DEFAULT_ALLOWED)


def _account_token(platform: str, key: str) -> str:
    try:
        if platform == "threads":
            return str(MA.threads_token(key) or "").strip()
        return str(MA.instagram_token(key) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _probe_threads_scopes(token: str):
    """Threads debug_token(자기 토큰) → (ok, scopes). 실패 → (False, None). 토큰 값은 남기지 않는다."""
    res = MA._http("GET", f"{MA.THREADS_API}/debug_token",
                   params={"input_token": token, "access_token": token})
    if res.get("ok"):
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        data = body.get("data") if isinstance(body.get("data"), dict) else None
        if isinstance(data, dict) and isinstance(data.get("scopes"), list):
            return True, [str(s) for s in data["scopes"]]
    return False, None


def _account_status(state: dict, acc: dict, token: str, now_dt: datetime) -> dict:
    """계정 준비 상태 — 토큰 지문이 같으면 캐시를 쓴다(새 토큰이 들어오면 지문이 달라져 다시 판정 = 바로 켜짐).
    Threads 는 debug_token 스코프로 먼저 판정한다(필요 권한 없으면 ready=False · scope_missing).
    Instagram 은 스코프 조회에 앱 토큰이 필요해 미리 못 본다 — 실제 권한 오류(403·코드 10·200)를 받으면 차단한다."""
    acc_id = acc["id"]
    sig = MA._sig(token)
    cache = (state.get("accounts") or {}).get(acc_id) or {}
    if cache.get("token_sig") == sig and "ready" in cache:
        return cache
    ready, why = True, ""
    if acc["platform"] == "threads":
        ok, scopes = _probe_threads_scopes(token)
        if ok and isinstance(scopes, list):
            missing = [s for s in REQUIRED_SCOPES["threads"] if s not in scopes]
            if missing:
                ready, why = False, "scope_missing:" + ",".join(missing)
    return {"token_sig": sig, "ready": ready, "why": why, "checked_at": _iso(now_dt)}


def _block_account(state: dict, acc: dict, token: str, why: str, now_dt: datetime) -> None:
    state.setdefault("accounts", {})[acc["id"]] = {
        "token_sig": MA._sig(token), "ready": False, "why": why, "checked_at": _iso(now_dt)}


def _alert_once(db, state: dict, kind: str, now_dt: datetime, text: str, scope: str = "") -> bool:
    """같은 종류·같은 범위(scope: 계정 id 등) 알림은 하루 1회만 — 전송 성공 뒤에만 억제 표시를 남긴다."""
    day = now_dt.date().isoformat()
    key = "alert_" + kind + ("_" + scope if scope else "") + "_date"
    if str(state.get(key) or "") == day:
        return False
    try:
        insert_message(db, "ruda", str(text)[:850], None)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[Meta 댓글 봇] 알림 전송 실패: {str(error)[:120]}")
        return False
    state[key] = day
    return True


# ---------------------------------------------------------------- Meta API 읽기
def _threads_posts(token: str):
    res = MA._http("GET", f"{MA.THREADS_API}/me/threads",
                   params={"fields": "id,text,timestamp,permalink,has_replies",
                           "limit": str(THREADS_POSTS_LIMIT), "access_token": token})
    if not res.get("ok"):
        return [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    return [p for p in (body.get("data") or []) if isinstance(p, dict) and p.get("id")], None


def _threads_conversation(token: str, post_id: str):
    """게시물 한 건의 대화 전체(댓글+답글) — 최대 3쪽."""
    items, after = [], None
    for _ in range(3):
        params = {"fields": "id,text,timestamp,username,permalink,is_reply,is_reply_owned_by_me,"
                            "has_replies,root_post,replied_to",
                  "limit": str(CONVERSATION_LIMIT), "access_token": token}
        if after:
            params["after"] = after
        res = MA._http("GET", f"{MA.THREADS_API}/{post_id}/conversation", params=params)
        if not res.get("ok"):
            return [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        items.extend([x for x in (body.get("data") or []) if isinstance(x, dict)])
        paging = body.get("paging") if isinstance(body.get("paging"), dict) else {}
        cursors = paging.get("cursors") if isinstance(paging.get("cursors"), dict) else {}
        after = cursors.get("after") if paging.get("next") else None
        if not after:
            break
    return items, None


def _threads_comment_replies(token: str, comment_id: str):
    res = MA._http("GET", f"{MA.THREADS_API}/{comment_id}/replies",
                   params={"fields": "id,username,is_reply_owned_by_me,timestamp",
                           "limit": "100", "access_token": token})
    if not res.get("ok"):
        return False, [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    return True, [x for x in (body.get("data") or []) if isinstance(x, dict)], None


def _ig_media(token: str, ig_user: str):
    items, after = [], None
    for _ in range(2):
        params = {"fields": "id,caption,permalink,timestamp,media_type,comments_count",
                  "limit": str(IG_MEDIA_LIMIT), "access_token": token}
        if after:
            params["after"] = after
        res = MA._http("GET", f"{MA.GRAPH_API}/{ig_user}/media", params=params)
        if not res.get("ok"):
            return [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        items.extend([m for m in (body.get("data") or []) if isinstance(m, dict) and m.get("id")])
        paging = body.get("paging") if isinstance(body.get("paging"), dict) else {}
        cursors = paging.get("cursors") if isinstance(paging.get("cursors"), dict) else {}
        after = cursors.get("after") if paging.get("next") else None
        if not after:
            break
    return items, None


def _ig_comments(token: str, media_id: str):
    items, after = [], None
    for _ in range(2):
        params = {"fields": "id,text,username,timestamp,like_count,"
                            "replies{id,text,username,timestamp,like_count}",
                  "limit": str(IG_COMMENTS_LIMIT), "access_token": token}
        if after:
            params["after"] = after
        res = MA._http("GET", f"{MA.GRAPH_API}/{media_id}/comments", params=params)
        if not res.get("ok"):
            return [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        items.extend([c for c in (body.get("data") or []) if isinstance(c, dict)])
        paging = body.get("paging") if isinstance(body.get("paging"), dict) else {}
        cursors = paging.get("cursors") if isinstance(paging.get("cursors"), dict) else {}
        after = cursors.get("after") if paging.get("next") else None
        if not after:
            break
    return items, None


def _comment_replies(acc: dict, token: str, comment_id: str):
    """댓글 ID 의 답글 목록 — (ok, replies, err). 게시 전 중복 확인(fail-closed)용."""
    if acc["platform"] == "threads":
        return _threads_comment_replies(token, comment_id)
    res = MA._http("GET", f"{MA.GRAPH_API}/{comment_id}/replies",
                   params={"fields": "id,username,timestamp", "limit": "100", "access_token": token})
    if not res.get("ok"):
        return False, [], {"status": int(res.get("status") or 0), "error": str(res.get("error") or "http_error")}
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    return True, [x for x in (body.get("data") or []) if isinstance(x, dict)], None


def _find_our_reply(acc: dict, replies: list):
    """우리 계정이 이미 단 답글 — (id, timestamp) 또는 None."""
    handle = acc["handle"]
    for r in replies or []:
        if not isinstance(r, dict):
            continue
        mine = str(r.get("username") or "") == handle
        if acc["platform"] == "threads" and r.get("is_reply_owned_by_me") is True:
            mine = True
        if mine:
            return str(r.get("id") or ""), _parse_ts(r.get("timestamp"))
    return None


def _err_parts(err) -> tuple[int, int | None, str]:
    """오류 dict → (HTTP status, Meta code, 메시지)."""
    if isinstance(err, dict):
        status = int(err.get("status") or 0)
        text = str(err.get("error") or "")
        if "no_container_id" in text or "no_reply_id" in text:
            return status, None, text
    else:
        status, text = 0, str(err or "")
    m = re.search(r"code\s+(\d+)", text)
    code = int(m.group(1)) if m else None
    return status, code, text


def _is_rate_or_spam(status: int, code, err_text: str) -> bool:
    """429 · 스팸성/속도제한 오류 — 즉시 중단(fail-closed) 대상."""
    low = str(err_text or "").lower()
    if status == 429:
        return True
    if code in (4, 9, 17, 32, 368, 613):
        return True
    return any(t in low for t in ("rate limit", "too many", "spam", "temporarily blocked", "throttl"))


def _is_auth_error(status: int, code, err_text: str) -> bool:
    """토큰 무효·권한 없음 — 그 계정을 차단하고 토큰이 바뀔 때까지 쉰다."""
    low = str(err_text or "").lower()
    if status == 401 or code in (190, 10, 200):
        return True
    return any(t in low for t in ("permission", "access token", "invalid token", "oauth"))


# ---------------------------------------------------------------- 분류·문구 검증
def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").lower())


def _hashtag_or_mention(text: str) -> bool:
    return bool(HASHTAG_RE.search(text or "")) or bool(MENTION_RE.search(text or ""))


def _count_emoji(text: str) -> int:
    return len(EMOJI_RE.findall(str(text or "")))


def _is_emoji_only(text: str) -> bool:
    t = str(text or "").strip()
    if not t:
        return False
    core = re.sub(r"[\s\W_]", "", t)
    return core == "" and bool(EMOJI_RE.search(t))


def _keywords(text: str) -> list[str]:
    """댓글의 핵심어 후보(한글·영문 2자 이상 · 상투어 제외)."""
    out = []
    for tok in HANGUL_TOKEN_RE.findall(str(text or "")):
        if tok.lower() in _STOPWORDS:
            continue
        if tok not in out:
            out.append(tok)
    return out


def _keyword_grams(text: str) -> list[str]:
    """핵심어 2글자 조각 — 댓글 핵심어가 답글에 되받아졌는지 본다(한국어 조사·활용 차이를 허용)."""
    grams = []
    for tok in _keywords(text):
        low = tok.lower()
        if len(low) <= 2:
            pieces = [low]
        else:
            pieces = [low[i:i + 2] for i in range(len(low) - 1)]
        for g in pieces:
            if g not in grams:
                grams.append(g)
    return grams


def _too_similar(text: str, recent: list) -> bool:
    """동일·유사 문구 반복 금지 — 정규화 문자열 유사도 ≥ MAX_SIMILARITY."""
    a = _norm(text)
    if not a:
        return False
    for other in recent or []:
        b = _norm(other)
        if not b:
            continue
        if a == b:
            return True
        if difflib.SequenceMatcher(None, a, b).ratio() >= MAX_SIMILARITY:
            return True
    return False


def _pick_thanks_reply(channel: str, comment_text: str, recent: list) -> str:
    """감사·인사 규칙 답글 — 계정 톤 은행(템플릿 미공유)에서 최근 안 쓴 문구를 고른다."""
    bank = THANKS_META.get(channel) or THANKS_META["comma"]
    lang = _lang_of(comment_text) or "ko"
    options = list(bank.get(lang) or bank.get("ko") or [])
    pool = [opt for opt in options if not _too_similar(opt, recent)]
    return random.choice(pool) if pool else ""


def validate_reply_meta(account: str, comment_text: str, reply: str, recent: list | None = None) -> str:
    """답글 게시 전 검증 — 문제 있으면 사유, 없으면 ''.
    ① mw_comment_bot.validate_reply 재사용(5~300자·링크/이메일/전화·금칙어·언어 일치)
    ② 80자 내외(≤120자) ③ 문장 종결부호 ≤2 ④ 이모지 ≤1 ⑤ 해시태그·맨션 0
    ⑥ 가격·할인·구매 유도 문구 0 ⑦ 댓글 핵심어 1개 포함 ⑧ 최근 답글과 동일·유사 금지."""
    text = str(reply or "").strip()
    base = validate_reply(account, comment_text, text)
    if base:
        return base
    if len(text) > MAX_META_REPLY_CHARS:
        return "too_long"
    if len(SENTENCE_END_RE.findall(text)) > 2:
        return "too_many_sentences"
    if _count_emoji(text) > 1:
        return "too_many_emoji"
    if HASHTAG_RE.search(text):
        return "hashtag"
    if MENTION_RE.search(text):
        return "mention"
    if PRICE_RE.search(text):
        return "price"
    if SALES_RE.search(text):
        return "sales_word"
    # 2026-12-29 SG — 평문 홍보어(광고·홍보·대가성·쿠팡·무료배송·이벤트) 하드 차단.
    #   해시태그(해시태그 광고)·판매 유도어는 위에서 더 구체적인 사유(hashtag·sales_word)로 먼저 잡는다.
    if PROMO_WORD_RE.search(text):
        return "promo_word"
    kws = _keyword_grams(comment_text)
    if kws:
        norm = _norm(text)
        if not any(k in norm for k in kws):
            return "keyword_missing"
    if recent and _too_similar(text, recent):
        return "duplicate_phrase"
    return ""


def _post_title(media_text: str) -> str:
    return re.sub(r"\s+", " ", str(media_text or "")).strip()[:80]


def _post_context(media_text: str, handle: str) -> str:
    return "게시글 원문: " + str(media_text or "")[:500] + " / 계정: @" + str(handle or "")


def _classify_comment(channel: str, comment_text: str, media_text: str, handle: str,
                      counters: dict, recent: list, now_dt: datetime) -> dict:
    """댓글 1건 판정 → {"verdict","reason","reply_text","llm_used_at"}.
    규칙(기존 classify_rule → Meta 전용 민감/스팸/이모지) → LLM(기존 classify_llm · 무료 등급) 순."""
    t = str(comment_text or "").strip()
    rule = classify_rule(t)
    if rule:
        verdict, reason = rule
        if verdict == "hold":
            return {"verdict": "hold", "reason": reason, "reply_text": "", "llm_used_at": None}
        if verdict == "spam":
            return {"verdict": "spam", "reason": reason, "reply_text": "", "llm_used_at": None}
        # 감사·인사(auto) — 핵심어가 있는 댓글은 LLM 이 그 단어를 살려 한 문장으로 쓴다
        if not _keywords(t):
            reply = _pick_thanks_reply(channel, t, recent)
            if reply:
                return {"verdict": "auto", "reason": reason, "reply_text": reply, "llm_used_at": None}
    if META_SPAM_RE.search(t):
        return {"verdict": "spam", "reason": "spam_kw", "reply_text": "", "llm_used_at": None}
    if META_SENSITIVE_RE.search(t):
        return {"verdict": "hold", "reason": "sensitive_kw", "reply_text": "", "llm_used_at": None}
    if _is_emoji_only(t):
        reply = _pick_thanks_reply(channel, t, recent)
        if reply:
            return {"verdict": "auto", "reason": "emoji_kw", "reply_text": reply, "llm_used_at": None}
    if counters["llm_this_poll"] >= MAX_LLM_PER_POLL or counters["llm_today"] >= MAX_LLM_PER_DAY:
        return {"verdict": "pending", "reason": "llm_cap", "reply_text": "", "llm_used_at": None}
    counters["llm_this_poll"] += 1
    counters["llm_today"] += 1
    llm_at = _iso(now_dt)
    try:
        res = classify_llm(channel, _post_title(media_text), _post_context(media_text, handle), t)
    except Exception as error:  # noqa: BLE001 - 분류 실패는 fail-closed(hold)
        log("WARN", f"[Meta 댓글 봇] LLM 분류 실패: {str(error)[:120]}")
        res = {"verdict": "hold", "reason": "llm_error", "reply": ""}
    if not isinstance(res, dict):
        res = {"verdict": "hold", "reason": "llm_parse", "reply": ""}
    verdict = str(res.get("verdict") or "").strip().lower()
    if verdict == "auto":
        return {"verdict": "auto", "reason": str(res.get("reason") or "llm_auto")[:80],
                "reply_text": str(res.get("reply") or "").strip(), "llm_used_at": llm_at}
    if verdict == "spam":
        return {"verdict": "spam", "reason": str(res.get("reason") or "llm_spam")[:80], "reply_text": "",
                "llm_used_at": llm_at}
    # hold 와 예상 밖 값(빈 값·오타·새 판정 종류) 전부 hold — 낮은 신뢰도는 fail-closed(TASK-367)
    reason = str(res.get("reason") or ("llm_hold" if verdict == "hold" else "llm_unknown_verdict"))[:80]
    return {"verdict": "hold", "reason": reason, "reply_text": "", "llm_used_at": llm_at}


# ---------------------------------------------------------------- DB 조회 보조
def _existing_ids(db, comment_ids, platform: str) -> set:
    """이미 기록한 (platform, comment_id) 집합 — 플랫폼별로 본다."""
    ids = [str(x) for x in comment_ids if x]
    out = set()
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (select comment_id from "
               "public.sns_comment_bot where platform = " + lit(platform) + " and comment_id in ("
               + ", ".join(lit(x) for x in chunk) + ")) t")
        for row in _rows(db, sql):
            out.add(str(row.get("comment_id") or ""))
    return out


def _llm_today(db, today_start: datetime) -> int:
    rows = db.q("select count(*)::int as n from public.sns_comment_bot where llm_used_at >= "
                + lit(_iso(today_start)) + "::timestamptz")
    if isinstance(rows, list) and rows:
        return int(rows[0].get("n") or 0)
    return 0


def _daily_counts(db, today_start: datetime) -> dict:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select account, count(*)::int as n from public.sns_comment_bot "
                     "where status = 'replied' and replied_at >= " + lit(_iso(today_start)) + "::timestamptz "
                     "group by account) t")
    by = {str(r.get("account") or ""): int(r.get("n") or 0) for r in rows}
    return {"by_account": by, "total": sum(by.values())}


def _count_add(counts: dict, account: str) -> None:
    by = counts.setdefault("by_account", {})
    by[account] = int(by.get(account, 0)) + 1
    counts["total"] = int(counts.get("total", 0)) + 1


def _cap_reason(counts: dict, account: str) -> str:
    if int(counts.get("total", 0)) >= DAILY_CAP_TOTAL:
        return "daily_cap"
    if int((counts.get("by_account") or {}).get(account, 0)) >= DAILY_CAP_ACCOUNT:
        return "daily_cap"
    return ""


def _same_user_replied(db, today_start: datetime, account: str, author: str) -> bool:
    if not str(author or "").strip():
        return False
    sql = ("select 1 as x from public.sns_comment_bot where status = 'replied' and account = " + lit(account)
           + " and lower(author_name) = lower(" + lit(author) + ") and replied_at >= "
           + lit(_iso(today_start)) + "::timestamptz limit 1")
    rows = db.q(sql)
    return bool(isinstance(rows, list) and rows)


def _recent_replies(db, account: str, n: int = RECENT_REPLY_N) -> list:
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select reply_text from public.sns_comment_bot where account = " + lit(account)
                     + " and status = 'replied' and reply_text <> '' order by replied_at desc nulls last limit "
                     + str(int(n)) + ") t")
    return [str(r.get("reply_text") or "") for r in rows]


# ---------------------------------------------------------------- 수집 (읽기)
def _base_row(acc: dict, comment_id: str, media_id: str, media_permalink: str, media_text: str,
              author_name: str, comment_text: str, commented_at) -> dict:
    return {"platform": acc["platform"], "account": acc["key"], "handle": acc["handle"],
            "comment_id": comment_id, "media_id": media_id, "media_permalink": media_permalink,
            "media_text": str(media_text or "")[:1000], "author_name": author_name,
            "comment_text": comment_text, "commented_at": _iso(commented_at) if commented_at else None}


def _collect_threads_candidates(db, acc: dict, token: str):
    """Threads 우리 게시물 댓글 후보 → ([(base, pre|None)], err). 댓글만 본다(타인 글·멘션 안 봄)."""
    posts, err = _threads_posts(token)
    if err:
        return [], err
    items = []
    for post in posts:
        if not post.get("has_replies"):
            continue
        post_id = str(post.get("id") or "")
        conv, cerr = _threads_conversation(token, post_id)
        if cerr:
            return [], cerr      # 읽기 실패 = 이번 폴 fail-closed 중단(429·인증이면 상위에서 halt/차단)
        for it in conv:
            if it.get("is_reply_owned_by_me") is True:
                continue          # 우리 답글 자체 — 기록하지 않는다
            if not str(it.get("id") or ""):
                continue
            items.append((post, it))
    existing = _existing_ids(db, [str(it.get("id") or "") for _p, it in items], "threads")
    out = []
    for post, it in items:
        cid = str(it.get("id") or "")
        if not cid or cid in existing:
            continue
        post_id = str(post.get("id") or "")
        username = str(it.get("username") or "")
        replied_to = str((it.get("replied_to") or {}).get("id") or "")
        root = str((it.get("root_post") or {}).get("id") or post_id)
        base = _base_row(acc, cid, post_id, str(post.get("permalink") or ""), str(post.get("text") or ""),
                         username, str(it.get("text") or ""), _parse_ts(it.get("timestamp")))
        if username == acc["handle"]:
            out.append((base, {"verdict": "skip", "reason": "own_account", "status": "skipped"}))
            continue
        if root != post_id or replied_to != post_id:
            out.append((base, {"verdict": "skip", "reason": "not_top_level", "status": "skipped"}))
            continue
        if it.get("has_replies"):
            ok, replies, rerr = _threads_comment_replies(token, cid)
            if not ok:
                return [], rerr  # 답글 확인 실패 = fail-closed 중단(기록·게시 모두 보류 · 다음 폴 재시도)
            if _find_our_reply(acc, replies):
                out.append((base, {"verdict": "skip", "reason": "already_answered", "status": "skipped"}))
                continue
        out.append((base, None))
    return out, None


def _collect_instagram_candidates(db, acc: dict, token: str):
    """Instagram 우리 미디어 댓글 후보(최상위 댓글만) → ([(base, pre|None)], err)."""
    ig_user = str(MA.META_ACCOUNTS[acc["key"]].get("ig_user") or "")
    media, err = _ig_media(token, ig_user)
    if err:
        return [], err
    items = []
    for m in media:
        try:
            cc = int(m.get("comments_count") or 0)
        except (TypeError, ValueError):
            cc = 0
        if cc <= 0:
            continue
        comments, cerr = _ig_comments(token, str(m.get("id") or ""))
        if cerr:
            return [], cerr      # 읽기 실패 = 이번 폴 fail-closed 중단(429·인증이면 상위에서 halt/차단)
        for c in comments:
            items.append((m, c))
    existing = _existing_ids(db, [str(c.get("id") or "") for _m, c in items], "instagram")
    out = []
    for m, c in items:
        cid = str(c.get("id") or "")
        if not cid or cid in existing:
            continue
        username = str(c.get("username") or "")
        replies = ((c.get("replies") or {}).get("data") or []) if isinstance(c.get("replies"), dict) else []
        base = _base_row(acc, cid, str(m.get("id") or ""), str(m.get("permalink") or ""),
                         str(m.get("caption") or ""), username, str(c.get("text") or ""),
                         _parse_ts(c.get("timestamp")))
        if username == acc["handle"]:
            out.append((base, {"verdict": "skip", "reason": "own_account", "status": "skipped"}))
            continue
        if any(str(r.get("username") or "") == acc["handle"] for r in replies if isinstance(r, dict)):
            out.append((base, {"verdict": "skip", "reason": "already_answered", "status": "skipped"}))
            continue
        out.append((base, None))          # /comments 는 최상위 댓글만 준다
    return out, None


# ---------------------------------------------------------------- 게시 (답글)
def _post_threads_reply(acc: dict, token: str, comment_id: str, text: str) -> dict:
    """Threads 답글 — 컨테이너(TEXT · reply_to_id) → 준비(FINISHED) 대기 → threads_publish (기존 mw_meta_api 재사용).
    2026-12-29 SG — ⑴ 컨테이너 직후 publish 하면 'ID가 …인 미디어를 찾을 수 없습니다'(code 24) → _wait_container 로
      FINISHED 를 확인한 뒤 게시한다(첫 댓글 _threads_first_comment_call 과 같은 순서).
    ⑵ 'cannot be found' 만 같은 컨테이너 publish 1회 재시도(새 컨테이너 중복 생성 0).
    ⑶ 그 밖 오류는 응답 유실 가능 → /replies 로 이미 단 우리 답글을 확인(있으면 성공 처리 · 중복 게시 0)."""
    meta = MA.META_ACCOUNTS[acc["key"]]
    user_id = str(meta.get("threads_user") or "")
    res = MA._http("POST", f"{MA.THREADS_API}/{user_id}/threads",
                   data={"media_type": "TEXT", "text": text, "reply_to_id": comment_id, "access_token": token})
    if not res.get("ok"):
        status, code, text_err = _err_parts({"status": res.get("status"), "error": "container: " + str(res.get("error") or "")})
        return {"ok": False, "status": status, "code": code, "error": text_err}
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    container_id = str(body.get("id") or "")
    if not container_id:
        return {"ok": False, "status": int(res.get("status") or 0), "code": None, "error": "no_container_id"}
    wait = MA._wait_container("threads", container_id, token, timeout=MA.THREADS_COMMENT_WAIT_TIMEOUT)
    if not wait.get("ok"):
        return {"ok": False, "status": 0, "code": None, "error": "reply_status: " + str(wait.get("error") or "")}
    out: dict = {}
    for attempt in range(1, MA.THREADS_COMMENT_PUBLISH_TRIES + 1):
        out = MA._threads_publish_call(meta, token, container_id)
        if out.get("ok"):
            return {"ok": True, "id": str(out.get("media_id") or ""), "url": str(out.get("url") or "")}
        err = str(out.get("error") or "publish_failed")
        if "cannot be found" in err.lower():
            if attempt < MA.THREADS_COMMENT_PUBLISH_TRIES:
                time.sleep(max(0.0, MA.THREADS_COMMENT_RETRY_SEC))
                continue
        else:
            ok_rep, replies, _rerr = _threads_comment_replies(token, comment_id)
            if ok_rep:
                found = _find_our_reply(acc, replies)
                if found:
                    return {"ok": True, "id": str(found[0] or ""), "url": "", "verified": "replies_check"}
        break
    err = str(out.get("error") or "publish_failed")
    return {"ok": False, "status": int(out.get("status") or 0), "code": _err_parts({"status": 0, "error": err})[1],
            "error": err}


def _post_instagram_reply(acc: dict, token: str, comment_id: str, text: str) -> dict:
    """Instagram 공개 답글 — POST /{comment-id}/replies (DM·비공개 답장 아님)."""
    res = MA._http("POST", f"{MA.GRAPH_API}/{comment_id}/replies",
                   data={"message": text, "access_token": token})
    if res.get("ok"):
        body = res.get("json") if isinstance(res.get("json"), dict) else {}
        rid = str(body.get("id") or "")
        if rid:
            return {"ok": True, "id": rid}
        return {"ok": False, "status": int(res.get("status") or 0), "code": None, "error": "no_reply_id"}
    status, code, text_err = _err_parts({"status": res.get("status"), "error": "reply: " + str(res.get("error") or "")})
    return {"ok": False, "status": status, "code": code, "error": text_err}


# ---------------------------------------------------------------- 상태 보조 (재시도·중단)
def _set_retry(state: dict, comment_id: str, now_dt: datetime, attempts: int) -> None:
    delay = RETRY_BACKOFF_SEC * (2 ** max(0, attempts - 1))
    state.setdefault("retry", {})[comment_id] = _iso(now_dt + timedelta(seconds=delay))


def _halt(state: dict, now_dt: datetime) -> None:
    state["halted_until"] = _iso(now_dt + timedelta(seconds=POLL_GAP_SEC))


# ---------------------------------------------------------------- 게시 단일 관문
def _post_reply(db, row: dict, acc: dict, token: str, now_dt: datetime, state: dict, counts: dict) -> str:
    """모든 자동 답글의 단일 관문 — ①재검증 ②중복 확인(fail-closed) ③게시·오류 분기."""
    cid = str(row.get("comment_id") or "")
    text = str(row.get("reply_text") or "").strip()
    row_id = row.get("id")
    account = str(row.get("account") or "")
    comment_text = str(row.get("comment_text") or "")

    # ① 게시 직전 재검증
    recent = _recent_replies(db, account)
    problem = validate_reply_meta(account, comment_text, text, recent)
    if problem:
        _update(db, row_id, status="held", verdict="auto", reason="validate_fail", error=problem[:160],
                reply_text=text)
        return "held"

    # ② 이미 우리 답글이 있는지 — 확인이 실패하면 게시 금지(fail-closed) · 429/인증은 상위 규칙대로
    ok, replies, rerr = _comment_replies(acc, token, cid)
    if not ok:
        return _api_failure(db, row, acc, token, now_dt, state, rerr or {}, "reply_check_failed")
    found = _find_our_reply(acc, replies)
    if found:
        reply_id, reply_dt = found
        rep_iso = _iso(reply_dt) if reply_dt else _iso(now_dt)
        _update(db, row_id, status="replied", verdict="auto", reply_id=str(reply_id or ""),
                replied_at=rep_iso, reply_text=text, error="")
        if reply_dt is None or reply_dt >= _day_start(now_dt):
            _count_add(counts, account)
        (state.get("retry") or {}).pop(cid, None)
        return "replied"

    # ③ 게시
    try:
        if acc["platform"] == "threads":
            res = _post_threads_reply(acc, token, cid, text)
        else:
            res = _post_instagram_reply(acc, token, cid, text)
    except Exception as error:  # noqa: BLE001
        res = {"ok": False, "status": 0, "code": None, "error": f"{type(error).__name__}: {str(error)[:160]}"}
    if res.get("ok"):
        _update(db, row_id, status="replied", verdict="auto", reply_id=str(res.get("id") or ""),
                replied_at=_iso(now_dt), reply_text=text, error="")
        _count_add(counts, account)
        (state.get("retry") or {}).pop(cid, None)
        return "replied"
    return _api_failure(db, row, acc, token, now_dt, state, res, "reply_failed")


def _api_failure(db, row: dict, acc: dict, token: str, now_dt: datetime, state: dict, res: dict,
                 generic_reason: str) -> str:
    """API 오류 1건 분류 — 429·스팸성 → 즉시 중단(halted_until)·알림 · 인증 → 계정 차단+알림 · 4xx skipped · 그 밖(5xx·네트워크) 1회 재시도.
    게시뿐 아니라 게시 전 중복 확인(/replies) 실패에도 같은 규칙을 쓴다."""
    cid = str(row.get("comment_id") or "")
    row_id = row.get("id")
    text = str(row.get("reply_text") or "").strip()
    attempts = int(row.get("attempts") or 0) + 1
    status = int((res or {}).get("status") or 0)
    code = (res or {}).get("code")
    err_text = str((res or {}).get("error") or "")

    if _is_rate_or_spam(status, code, err_text):
        _set_retry(state, cid, now_dt, attempts)
        _halt(state, now_dt)
        _alert_once(db, state, "halt", now_dt,
                    "⚠️ [댓글 봇] Meta API 제한·스팸성 오류로 댓글 봇을 즉시 중단했습니다 — "
                    + err_text[:110] + " · 다음 회차부터 다시 시도합니다.")
        if attempts >= MAX_ATTEMPTS:
            _update(db, row_id, status="held", verdict="auto", reason=generic_reason, attempts=attempts,
                    error=("halt: " + err_text)[:200], reply_text=text)
            return "held"
        _update(db, row_id, status="new", verdict="auto", reason="retry_wait", attempts=attempts,
                error=("halt: " + err_text)[:200], reply_text=text)
        return "halted"

    if _is_auth_error(status, code, err_text):
        _block_account(state, acc, token, "auth_error", now_dt)
        _update(db, row_id, status="held", verdict="auto", reason="auth_error", attempts=attempts,
                error=err_text[:200], reply_text=text)
        _alert_once(db, state, "auth", now_dt,
                    "⚠️ [댓글 봇] @" + acc["handle"] + " " + acc["platform"]
                    + " 권한 또는 토큰 오류로 댓글 처리를 멈췄습니다 — " + err_text[:110],
                    scope=acc["id"])
        return "held"

    if 400 <= status < 500:
        _update(db, row_id, status="skipped", verdict="auto", reason="http_" + str(status), attempts=attempts,
                error=err_text[:200], reply_text=text)
        return "skipped"

    return _retry_or_hold(db, row, attempts, generic_reason, err_text, now_dt, state)


def _retry_or_hold(db, row: dict, attempts: int, reason: str, err: str, now_dt: datetime, state: dict) -> str:
    """실패 1회 → 백오프 뒤 1회 재시도(new·retry_wait) · 두 번째 실패 → held."""
    cid = str(row.get("comment_id") or "")
    if attempts >= MAX_ATTEMPTS:
        _update(db, row.get("id"), status="held", verdict="auto", reason=reason, attempts=attempts,
                error=str(err)[:200])
        return "held"
    _set_retry(state, cid, now_dt, attempts)
    _update(db, row.get("id"), status="new", verdict="auto", reason="retry_wait", attempts=attempts,
            error=str(err)[:200])
    return "failed"


# ---------------------------------------------------------------- 폴링
def _is_stale(commented_at, now_dt: datetime) -> bool:
    """댓글 작성 시각이 24시간을 넘었나 — 오래된 백로그 댓글에는 자동 답글을 달지 않는다(held)."""
    dt = _parse_ts(commented_at)
    return dt is not None and dt < now_dt - timedelta(hours=STALE_COMMENT_HOURS)


def _poll(db, now_dt: datetime, state: dict, dry_run: bool = False) -> dict:
    today_start = _day_start(now_dt)
    counters = {"llm_this_poll": 0, "llm_today": _llm_today(db, today_start)}
    allowed = set(_allowed_accounts(db))
    summary = {"dry_run": bool(dry_run), "accounts": {}, "inserted": 0, "pending_reclassified": 0,
               "would_reply": 0, "allowed": sorted(allowed)}
    for acc in _account_list():
        acc_summary = {"polled": False}
        if acc["id"] not in allowed:
            acc_summary["skipped"] = "not_allowed"
            summary["accounts"][acc["id"]] = acc_summary
            continue
        token = _account_token(acc["platform"], acc["key"])
        if not token:
            acc_summary["skipped"] = "missing_token"
            summary["accounts"][acc["id"]] = acc_summary
            continue
        st = _account_status(state, acc, token, now_dt)
        if not dry_run:
            state.setdefault("accounts", {})[acc["id"]] = st
        if not st.get("ready"):
            acc_summary["skipped"] = st.get("why") or "not_ready"
            summary["accounts"][acc["id"]] = acc_summary
            continue
        recent = _recent_replies(db, acc["key"])
        if acc["platform"] == "threads":
            cands, err = _collect_threads_candidates(db, acc, token)
        else:
            cands, err = _collect_instagram_candidates(db, acc, token)
        if err:
            status, code, err_text = _err_parts(err)
            acc_summary["error"] = err_text[:160]
            if _is_rate_or_spam(status, code, err_text):
                acc_summary["halted"] = True
                if not dry_run:
                    _halt(state, now_dt)
                    _alert_once(db, state, "halt", now_dt,
                                "⚠️ [댓글 봇] Meta API 제한·스팸성 오류로 댓글 봇을 즉시 중단했습니다 — "
                                + err_text[:110] + " · 다음 회차부터 다시 시도합니다.")
                log("WARN", f"[Meta 댓글 봇] {acc['id']} 읽기 제한/스팸성 오류 — 폴링 중단: {err_text[:160]}")
                summary["accounts"][acc["id"]] = acc_summary
                break                      # 즉시 중단 — 남은 계정도 이번 폴에서는 읽지 않는다
            if _is_auth_error(status, code, err_text):
                if not dry_run:
                    _block_account(state, acc, token, "auth_error", now_dt)
                    _alert_once(db, state, "auth", now_dt,
                                "⚠️ [댓글 봇] @" + acc["handle"] + " " + acc["platform"]
                                + " 권한 또는 토큰 오류 — 이 계정 폴링을 멈췄습니다. " + err_text[:100],
                                scope=acc["id"])
            log("WARN", f"[Meta 댓글 봇] {acc['id']} 읽기 실패: {err_text[:160]}")
            summary["accounts"][acc["id"]] = acc_summary
            continue
        acc_summary["polled"] = True
        acc_summary["candidates"] = len(cands)
        details = []
        for base, pre in cands:
            if pre is not None:
                cls = {"verdict": pre["verdict"], "reason": pre["reason"], "reply_text": "", "llm_used_at": None}
                status = pre["status"]
            else:
                cls = _classify_comment(acc["channel"], base["comment_text"], base["media_text"],
                                        acc["handle"], counters, recent, now_dt)
                status = {"hold": "held", "spam": "skipped", "pending": "new"}.get(cls["verdict"], "new")
                if status == "new" and _is_stale(base.get("commented_at"), now_dt):
                    status = "held"            # 오래된 백로그 댓글 → 자동 답글 없이 held(stale_comment)
                    cls = dict(cls, reason="stale_comment")
            details.append({"comment_id": base["comment_id"], "author": base["author_name"],
                            "verdict": cls["verdict"], "reason": cls["reason"], "status": status,
                            "reply": (cls["reply_text"] or "")[:80]})
            if dry_run:
                continue
            row = dict(base)
            row.update(verdict=cls["verdict"], reason=cls["reason"], status=status,
                       reply_text=cls["reply_text"], llm_used_at=cls["llm_used_at"])
            if _insert_row(db, row):
                summary["inserted"] += 1
                cnt = acc_summary.setdefault("counts", {})
                cnt[status] = cnt.get(status, 0) + 1
        if dry_run:
            would = {"auto": 0, "hold": 0, "spam": 0, "skip": 0, "pending": 0}
            for d in details:
                if d["verdict"] == "auto" and d["status"] == "new":
                    would["auto"] += 1
                elif d["verdict"] == "pending":
                    would["pending"] += 1
                elif d["verdict"] == "hold" or (d["verdict"] == "auto" and d["status"] != "new"):
                    would["hold"] += 1
                elif d["verdict"] == "spam":
                    would["spam"] += 1
                else:
                    would["skip"] += 1
            acc_summary["would"] = would
            summary["would_reply"] += would["auto"]
        acc_summary["details"] = details
        summary["accounts"][acc["id"]] = acc_summary

    if not dry_run:
        # LLM 상한에 막혀 pending 으로 남은 댓글 재분류
        pend = _rows(db, "select coalesce(json_agg(row_to_json(t) order by t.created_at asc), '[]'::json) as rows "
                         "from (select * from public.sns_comment_bot where status = 'new' and verdict = 'pending' "
                         "order by created_at asc limit 20) t")
        accs = _acc_map()
        for row in pend:
            if counters["llm_this_poll"] >= MAX_LLM_PER_POLL or counters["llm_today"] >= MAX_LLM_PER_DAY:
                break
            acc_id = str(row.get("platform") or "") + ":" + str(row.get("account") or "")
            acc = accs.get(acc_id)
            if not acc or acc_id not in allowed:
                continue
            recent = _recent_replies(db, acc["key"])
            cls = _classify_comment(acc["channel"], str(row.get("comment_text") or ""),
                                    str(row.get("media_text") or ""), acc["handle"], counters, recent, now_dt)
            if cls["verdict"] == "pending":
                break
            status = {"hold": "held", "spam": "skipped"}.get(cls["verdict"], "new")
            _update(db, row["id"], verdict=cls["verdict"], reason=cls["reason"], status=status,
                    reply_text=cls["reply_text"], llm_used_at=cls["llm_used_at"])
            summary["pending_reclassified"] += 1
    return summary


# ---------------------------------------------------------------- 답글 1건(지터 게이트)
def _reply_pass(db, now_dt: datetime, state: dict) -> dict:
    result = {"replied": 0, "held": 0, "skipped": 0, "failed": 0, "halted": 0, "skipped_reason": ""}
    if not (REPLY_WINDOW_START_H <= now_dt.hour < REPLY_WINDOW_END_H):
        result["skipped_reason"] = "window"
        return result
    halted_until = _parse_ts(state.get("halted_until"))
    if halted_until and now_dt < halted_until:
        result["skipped_reason"] = "halted"
        return result
    nxt = _parse_ts(state.get("next_reply_at"))
    if nxt and now_dt < nxt:
        result["skipped_reason"] = "jitter"
        return result
    allowed = _allowed_accounts(db)
    if not allowed:
        result["skipped_reason"] = "no_accounts"
        return result
    in_list = ", ".join(lit(x) for x in allowed)
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t) order by t.created_at asc), '[]'::json) as rows "
                     "from (select * from public.sns_comment_bot where status = 'new' and verdict = 'auto' "
                     "and (platform || ':' || account) in (" + in_list + ") "
                     "order by created_at asc limit 20) t")
    if not rows:
        result["skipped_reason"] = "none"
        return result
    today_start = _day_start(now_dt)
    counts = _daily_counts(db, today_start)
    accs = _acc_map()
    retry = state.get("retry") if isinstance(state.get("retry"), dict) else {}
    state["retry"] = retry
    for row in rows:
        acc = accs.get(str(row.get("platform") or "") + ":" + str(row.get("account") or ""))
        if not acc:
            continue
        token = _account_token(acc["platform"], acc["key"])
        if not token:
            continue
        st = _account_status(state, acc, token, now_dt)
        state.setdefault("accounts", {})[acc["id"]] = st
        if not st.get("ready"):
            continue
        cid = str(row.get("comment_id") or "")
        retry_at = _parse_ts(retry.get(cid))
        if retry_at is not None:
            if now_dt < retry_at:
                continue
            retry.pop(cid, None)
        created = _parse_ts(row.get("created_at"))
        if created is not None and created < now_dt - timedelta(hours=NEW_MAX_AGE_HOURS):
            _update(db, row["id"], status="held", reason="expired")
            result["held"] += 1
            continue
        if _is_stale(row.get("commented_at"), now_dt):
            _update(db, row["id"], status="held", reason="stale_comment")
            result["held"] += 1
            continue
        account = str(row.get("account") or "")
        cap = _cap_reason(counts, account)
        if cap:
            _update(db, row["id"], status="held", reason=cap)
            result["held"] += 1
            continue
        if _same_user_replied(db, today_start, account, str(row.get("author_name") or "")):
            _update(db, row["id"], status="held", reason="same_user_today")
            result["held"] += 1
            continue
        recent = _recent_replies(db, account)
        problem = validate_reply_meta(account, str(row.get("comment_text") or ""),
                                      str(row.get("reply_text") or ""), recent)
        if problem:
            _update(db, row["id"], status="held", verdict="auto", reason="validate_fail", error=problem[:160])
            result["held"] += 1
            continue
        outcome = _post_reply(db, row, acc, token, now_dt, state, counts)
        result[outcome] = result.get(outcome, 0) + 1
        # 게시·중복 확인 API 를 한 번이라도 호출한 행 뒤에는 결과와 무관하게 이번 tick 을 끝낸다
        # (실패가 이어져도 답글 간 최소 60초 + 1~5분 지터가 지켜지게).
        gap = REPLY_MIN_INTERVAL_SEC + random.randint(REPLY_JITTER_MIN_SEC, REPLY_JITTER_MAX_SEC)
        state["next_reply_at"] = _iso(now_dt + timedelta(seconds=gap))
        break
    return result


# ---------------------------------------------------------------- 만료·알림·토큰 만료 감시
def _expire_old(db, now_dt: datetime) -> int:
    """status='new' 가 24시간을 넘기면 held(expired) — 대기 댓글을 방치하지 않는다."""
    cut = _iso(now_dt - timedelta(hours=NEW_MAX_AGE_HOURS))
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select id from public.sns_comment_bot where status = 'new' and created_at < "
                     + lit(cut) + "::timestamptz limit 50) t")
    n = 0
    for r in rows:
        _update(db, r.get("id"), status="held", reason="expired")
        n += 1
    return n


def _notify_held_meta(db, now_dt: datetime) -> int:
    """held & notified_at null → 기존 notify_held 재사용으로 루다 알림(최대 5건) + 우리 표 notified_at 기록.
    notify_held 의 notified_at UPDATE 는 yt_comment_bot 대상이라(0행) 여기서 우리 표를 따로 닫는다."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t) order by t.created_at asc), '[]'::json) as rows "
                     "from (select * from public.sns_comment_bot where status = 'held' and notified_at is null "
                     "order by created_at asc limit 5) t")
    if not rows:
        return 0
    payload = []
    for r in rows:
        item = dict(r)
        item["channel"] = str(r.get("account") or "")
        reason = str(r.get("reason") or "").strip()
        item["reason"] = (reason + " · 24시간 내 확인").strip(" ·")
        payload.append(item)
    try:
        sent = notify_held(db, rows=payload)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[Meta 댓글 봇] 보류 알림 처리 오류: {str(error)[:120]}")
        return 0
    if sent:
        stamp = _iso(now_dt)
        for r in rows:
            _update(db, r.get("id"), notified_at=stamp)
    return int(sent or 0)


def _check_token_expiry(db, now_dt: datetime, state: dict) -> list:
    """Threads 장기 토큰 만료 14일·7일 전 알림 훅 — 만료 시각은 mw_meta_api 상태 파일에서 읽는다."""
    try:
        meta_state = MA._load_state()
    except Exception:  # noqa: BLE001
        meta_state = {}
    alerted = state.get("expiry_alerted") if isinstance(state.get("expiry_alerted"), dict) else {}
    state["expiry_alerted"] = alerted
    sent = []
    for key, acc in MA.META_ACCOUNTS.items():
        try:
            exp = MA._expiry_of(key, meta_state)
        except Exception:  # noqa: BLE001
            exp = None
        if not exp:
            continue
        stamp = exp.isoformat(timespec="seconds")
        days = (exp - now_dt).total_seconds() / 86400.0
        marks = alerted.get(key) if isinstance(alerted.get(key), dict) else {}
        alerted[key] = marks
        th = None
        for limit in sorted(TOKEN_EXPIRY_ALERT_DAYS):
            if days <= limit:
                th = limit
                break
        if th is not None and days > 0 and str(marks.get(str(th)) or "") != stamp:
            marks[str(th)] = stamp
            text = (f"[댓글 봇] Threads @{acc['handle']} 토큰 만료 D-{th} — 만료 {stamp[:10]}. "
                    "콘솔에서 토큰을 갱신해 주세요.")
            try:
                insert_message(db, "ruda", text, None)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"[Meta 댓글 봇] 토큰 만료 알림 실패: {str(error)[:120]}")
            sent.append(key + ":" + str(th))
    return sent


# ---------------------------------------------------------------- tick
def tick_sns_comment_bot(db, now=None, dry_run: bool = False) -> dict:
    """Threads·Instagram 댓글 봇 1 tick (mw_routines.tick 에서 ≈20초마다 호출).
    · 폴링(읽기·분류·기록)은 60분 게이트 · 답글 게시는 매 tick 지터 게이트를 통과한 1건만 · held 알림은 매 tick.
    · sns_comment_bot.enabled 가 정확히 true 일 때만 동작(opt-in · 킬 스위치). dry_run 은 읽기만 한다."""
    now_dt = _now_kst(now)
    if not dry_run and _get_setting(db, ENABLED_KEY) is not True:
        return {"skipped": "disabled"}
    state = _state(db)
    before = json.dumps(state, ensure_ascii=False, sort_keys=True)
    result = {}
    last = _parse_ts(state.get("last_poll_at"))
    if last is None or (now_dt - last).total_seconds() >= POLL_GAP_SEC:
        result["poll"] = _poll(db, now_dt, state, dry_run=dry_run)
        if not dry_run:
            state["last_poll_at"] = _iso(now_dt)
            result["expiry_alerts"] = _check_token_expiry(db, now_dt, state)
    if dry_run:
        return result
    result["expired"] = _expire_old(db, now_dt)
    result["reply"] = _reply_pass(db, now_dt, state)
    result["notified"] = _notify_held_meta(db, now_dt)
    if result["expired"] or json.dumps(state, ensure_ascii=False, sort_keys=True) != before:
        _save_state(db, state)
    return result
