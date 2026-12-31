# -*- coding: utf-8 -*-
"""mw_comment_bot.py — 유튜브 6채널 시청자 댓글 봇 (자동 답글·보류 알림·중복 방지) (2026-12-23)

역할
  · 1시간(POLL_GAP_SEC=3600)마다 6채널 commentThreads.list 를 읽어 새 스레드(최상위 댓글)와, 각 스레드 replies 중
    우리 채널이 아닌 작성자의 새 대댓글(REPLY_MAX_AGE_HOURS 이내)을 public.yt_comment_bot 에 기록. (2027-01-01 RF)
  · 단순 감사·인사·확인된 정보 안의 단순 질문 → 채널 말투 1~2문장 자동 답글(comments.insert, parentId=최상위 댓글).
  · 환불·결제·협찬·개인정보·비방·법적·불확실한 질문 → 자동 답글 금지, held + 대표님(루다) 알림 1회.
  · 스팸·광고·맞구독·연락처 / 우리 채널 댓글(고정댓글) / 이미 답한 스레드 → skipped(기록만).
  · 같은 스레드에 두 번 답하지 않는다 — comment_id UNIQUE(최상위=thread_id · 대댓글=replies[].id) + 게시 전 _thread_has_our_reply 확인(fail-closed).
    단, 최상위가 우리 채널인 고정댓글 스레드의 대댓글 후보는 새 대댓글마다 답한다(중복은 comment_id 와 같은 문구 답글 존재로만 본다 · 2027-01-01 RF v1.1).
  · commentThreads 의 replies 가 잘려(totalReplyCount > 반환 수) 오면 comments.list(parentId) 로 보충한다(추가 호출은 잘린 스레드만).
  · 답글의 parentId 는 언제나 최상위 댓글(thread_id) — YouTube Data API v3 는 대댓글 ID 를 parentId 로 거부한다(HTTP 400).

주요 함수
  tick_comment_bot(db, now) — mw_routines.tick 에서 20초마다 호출(내부 1시간 간격 게이트·enabled 옵트인).
  fetch_threads · _thread_has_our_reply · classify_rule · classify_llm · validate_reply · notify_held · _post_reply

연결
  mw_core(KST·UA·lit·log) · mw_gemini(call_groq·call_gemini) · mw_channel_config ·
  mw_youtube_oauth(get_access_token·verify_channel·insert_reply·invalidate_token_cache) ·
  mw_messages(insert_reply → insert_message) · 표 public.yt_comment_bot · 설정 lab_settings[comment_bot.*]
"""
from __future__ import annotations

import json
import random
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from mw_core import KST, UA, lit, log
from mw_gemini import call_gemini, call_groq
from mw_channel_config import CHANNEL_CONFIG, CHANNEL_NAMES, CHANNEL_ORDER
from mw_messages import insert_reply as insert_message
from mw_youtube_oauth import (YouTubeOAuthError, account_for_channel, get_access_token,
                              insert_reply, invalidate_token_cache, verify_channel)

# ---------------------------------------------------------------- 상수
POLL_GAP_SEC = 3600           # 1시간 최소 간격 (2026-12-23 대표님 확정)
DAILY_CAP_CHANNEL = 5         # 채널당 하루 답글 상한
DAILY_CAP_TOTAL = 20          # 전체 하루 답글 상한
MAX_REPLY_CHARS = 300
MAX_THREADS_PER_CHANNEL = 50  # commentThreads.list maxResults
MAX_LLM_PER_POLL = 10
MAX_LLM_PER_DAY = 60
MAX_REPLIES_PER_CHANNEL_POLL = 2
MAX_REPLIES_PER_POLL = 5
NEW_MAX_AGE_HOURS = 24        # new 가 이보다 오래되면 held(expired)
REPLY_MAX_AGE_HOURS = 24      # 2027-01-01 RF — 이보다 오래된 대댓글은 후보로 수집하지 않는다(과거 대댓글 소급 0 · new 만료와 같은 기준)
STATE_KEY = "comment_bot.state"
ENABLED_KEY = "comment_bot.enabled"
COMMENT_THREADS_API = "https://www.googleapis.com/youtube/v3/commentThreads"
COMMENTS_API = "https://www.googleapis.com/youtube/v3/comments"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")

# ---------------------------------------------------------------- 정규식·문구
SENSITIVE_RE = re.compile(
    r"환불|반품|교환|결제|입금|계좌|취소|주문|오배송|파손|불량|하자|변호사|고소|신고|소송|저작권|표절|법적|"
    r"협찬|제휴|광고\s*문의|비즈니스|섭외|콜라보|개인정보|전화번호|주소|신상|비방|욕설|삭제해|정정", re.I)
SPAM_RE = re.compile(
    r"https?://|www\.|t\.me/|bit\.ly|\b[a-z0-9-]+\.(com|net|kr|io|me|shop|ly)\b|"
    r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}|"
    r"카톡|카카오톡|텔레그램|라인|오픈채팅|맞구독|서로\s*구독|도박|대출|부업|비트코인|코인|수익\s*인증|레플리카|복권", re.I)
THANKS_RE = re.compile(
    r"감사합니다|감사해요|고맙습니다|고마워요|최고예요|좋은\s*영상|잘\s*봤어요|유익해요|화이팅|응원합니다|재밌어요|"
    r"\bthanks\b|\bthank you\b|\blove it\b|\bawesome\b|\bgreat video\b|\bcool\b", re.I)
HANGUL_RE = re.compile(r"[가-힣]")
LATIN_RE = re.compile(r"[A-Za-z]")
URL_RE = re.compile(r"https?://|www\.", re.I)
# 2026-12-29 SG — 스킴 없는 맨 도메인(bitl.bz · link.coupang.com · hub.html · naver.com · *.co.kr …)까지 링크로 본다.
#   오탐 방지: 일반 문장 속 마침표·영문 약어(e.g. U.S. A.M. etc.)·수치(1.5kg · 2026.12.29)는 잡지 않는다.
BARE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9@._/-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:com|net|org|kr|me|bz|ly|io|shop|html|app|xyz|info|top|site|online|store|pub|link|cc|tv|gl|to)"
    r"(?:[/?#][^\s]*)?", re.I)
# 2026-12-29 SG — 답글 하드 가드: 메신저 유도(카톡·텔레그램·오픈채팅) · 평문 홍보어(광고·홍보·대가성·쿠팡·무료배송·이벤트)
MESSENGER_RE = re.compile(r"카톡|카카오톡|텔레그램|오픈채팅")
PROMO_WORD_RE = re.compile(r"광고|홍보|대가성|쿠팡|무료\s*배송|이벤트")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}")
BANNED_RE = re.compile(r"수익\s*보장|수익\s*보증|원금\s*보장|100\s*%|최고|무조건|보장합니다")

# 규칙 3(감사·인사) 자동 답글 문구 — 댓글 언어와 같은 언어로 고른다(전 채널 공통 언어 일치)
THANKS_REPLIES = {
    "vector": {"ko": ["감사합니다! 안전 운행하세요 🛵", "감사해요! 오늘도 안전 운행하세요 🛵"],
               "en": ["Thanks for watching! Ride safe 🛵", "Thank you! Stay safe on the road 🛵"]},
    "lighthouse": {"ko": ["감사해요. 도움이 되셨다니 기뻐요.", "감사합니다. 주변에도 좋은 정보 나눠 주세요."],
                   "en": ["Thank you! Glad it was helpful.", "Thanks for watching!"]},
    "comma": {"ko": ["댓글 감사해요! 도움이 되셨으면 좋겠어요.", "감사합니다! 다음 영상도 기대해 주세요."],
              "en": ["Thanks for watching! Glad it was helpful.", "Thank you for your comment!"]},
    "commafinds": {"ko": ["댓글 감사해요! 도움이 되셨으면 좋겠어요.", "감사합니다! 다음 영상도 기대해 주세요."],
                   "en": ["Thanks for watching! Glad it was helpful.", "Thank you for your comment!"]},
    "gakkeum": {"ko": ["감사해요, 카드 한 장 읽어 주셔서 좋아요.", "감사합니다! 오늘도 좋은 생활 정보 카드로 찾아올게요."],
                "en": ["Thank you for watching!", "Thanks! Glad you enjoy it."]},
    "nyunkkambbak": {"ko": ["시청해 주셔서 감사해요! 눈이 속았나요?", "댓글 감사합니다! 다시 한 번 봐 주세요 👀"],
                     "en": ["Thanks for watching! Did it fool your eyes?", "Thank you! Watch it once more 👀"]},
}


# ---------------------------------------------------------------- 채널별 댓글 성격·허용 유형·예시 (2026-12-24 · 5-A)
# 실측: nyunkkambbak held 2건("They look straight how could it be😮😮😮" · "Who are you lying to your universe like what the")처럼
# 가벼운 착시 리액션까지 공통 프롬프트의 "확실하지 않은 모든 것 → hold" 때문에 과잉 보류됐다.
# 채널마다 성격·허용 유형·예시 답글 2~3줄을 넣고, 민감·환불·협찬·법적·개인정보·사실 단정은 그대로 hold 로 둔다.
# (예시 줄에 `→ hold` 가 붙은 줄은 경계 사례로, LLM 이 그 유형을 auto 로 보내지 않게 한다.)
CHANNEL_REPLY_PROFILES = {
    "nyunkkambbak": {
        "persona": "글로벌 영문 착시·시각 실험 채널 — 호기심 많은 전 세계 시청자(영어 전용).",
        "allow": "감탄·놀람·원리 호기심·가벼운 장난 — 영문 재치 한 줄로 받아 준다.",
        "examples": (
            "They look straight how could it be😮😮😮 → auto · Your eyes are playing tricks on you — that's the illusion! 👀",
            "Who are you lying to... → auto · Only your brain! Stare at it again for 15 seconds 😄",
            "Why do the lines look bent? → auto · That's the Zöllner illusion — the lines are actually parallel.",
        ),
    },
    "vector": {
        "persona": "배달 라이더 실무·공감 채널 — 현장을 아는 동료 라이더들.",
        "allow": "공감·응원·현장 경험 이야기 — 안전운행·공감 한 줄로 받아 준다.",
        "examples": (
            "저도 비 오는 날 미끄러질 뻔했어요 → auto · 고생 많으셨어요. 안전 운행이 최고입니다 🛵",
            "이 정보 진짜 도움돼요 → auto · 도움이 되셨다니 다행이에요. 오늘도 안전하게!",
            "수수료가 왜 이래요... → auto · 현장에서 많이 힘드시죠. 영상이 조금이나마 도움되길 바라요.",
        ),
    },
    "lighthouse": {
        "persona": "시니어 복지·연금 정보 채널 — 40~70대 시니어와 그 가족.",
        "allow": "감사·어렵다는 반응 — 따뜻한 안내 한 줄로 받아 준다. (신청 자격·금액·날짜 같은 수치 단정은 hold)",
        "examples": (
            "귀한 정보 감사합니다 → auto · 감사해요. 도움이 되셨다니 기뻐요.",
            "너무 어려워요 → auto · 처음엔 어렵게 느껴지지요. 영상 다시 보시면 도움될 거예요.",
            "저도 받을 수 있나요? 금액이 얼마인가요? → hold (자격·금액 단정은 영상 정보로 확정될 때만)",
        ),
    },
    "comma": {
        "persona": "쇼핑 큐레이션 채널(쉼표의자리) — 원룸·자취 살림을 챙기는 20~40대.",
        "allow": "사용 소감·호기심 — 친근한 한 줄로 받아 준다. (배송·환불·효능·가격 보장은 hold)",
        "examples": (
            "이거 진짜 쓸만해요 → auto · 써 보셨다니 기뻐요! 자취방에 잘 어울리죠 😊",
            "어디서 사요? → auto · 영상 설명과 프로필 링크를 확인해 주세요!",
            "환불 되나요? 가격이 얼마예요? → hold (배송·환불·가격 보장은 단정하지 않는다)",
        ),
    },
    "commafinds": {
        "persona": "쇼핑 큐레이션 채널(쉼표 직구템) — 가성비 직구 꿀템을 찾는 3050·자취.",
        "allow": "사용 소감·호기심 — 친근한 한 줄로 받아 준다. (배송·환불·효능·가격 보장은 hold)",
        "examples": (
            "이거 진짜 쓸만해요 → auto · 써 보셨다니 기뻐요! 가성비 좋죠 😊",
            "직구 배송 오래 걸려요? → hold (배송 기간 보장은 단정하지 않는다)",
            "어디서 사요? → auto · 영상 설명과 프로필 링크를 확인해 주세요!",
        ),
    },
    "gakkeum": {
        "persona": "생활 카드뉴스 채널(오늘의 한 장) — 뉴스를 카드 한 장으로 읽는 20~60대.",
        "allow": "감사·공감·생활 정보 호기심 — 친근하고 담백한 한 줄로 받아 준다. (사실·수치·정책·날짜 단정은 hold)",
        "examples": (
            "좋은 정보 감사합니다 → auto · 도움이 되셨다니 기뻐요. 오늘도 좋은 소식 카드로 전해 드릴게요.",
            "다음 카드도 궁금해요 → auto · 관심 가져 주셔서 감사해요. 내일도 한 장 준비할게요 📰",
            "언제부터 적용되나요? → hold (날짜·금액·자격 같은 수치는 영상 정보로 확정될 때만)",
        ),
    },
}


def _reply_profile(channel: str) -> dict:
    """채널별 댓글 성격·허용 유형·예시 — 모르는 채널은 쇼핑 공통 프로필로 안전하게."""
    return CHANNEL_REPLY_PROFILES.get(channel) or CHANNEL_REPLY_PROFILES["comma"]


_TS_FIELDS = ("commented_at", "llm_used_at", "notified_at", "replied_at")
_INSERT_COLS = ("channel", "video_id", "video_title", "thread_id", "comment_id", "author_channel_id", "author_name",
                "comment_text", "commented_at", "verdict", "reason", "status", "reply_text", "llm_used_at")
_OUTCOMES = ("new", "replied", "held", "skipped", "failed")


# ---------------------------------------------------------------- 시간·설정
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
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt
    except Exception:  # noqa: BLE001
        return None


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
    db.q("update public.yt_comment_bot set " + ", ".join(sets) + " where id = " + lit(str(row_id)) + "::uuid")


def _insert_row(db, row: dict):
    """새 후보 1건 insert — comment_id 중복(또는 최상위 thread_id 중복)이면 do nothing → 새 id 또는 None."""
    vals = []
    for col in _INSERT_COLS:
        value = row.get(col)
        if col == "comment_id" and not value:  # 2027-01-01 RF — comment_id 없는 호출은 최상위 댓글(thread_id)로 본다
            value = row.get("thread_id") or ""
        if col in ("commented_at", "llm_used_at"):
            vals.append(lit(value) + "::timestamptz" if value else "null")
        else:
            vals.append(lit(value if value is not None else ""))
    sql = ("insert into public.yt_comment_bot (" + ", ".join(_INSERT_COLS) + ") values (" + ", ".join(vals) + ") "
           "on conflict do nothing returning id::text as id")
    out = db.q(sql)
    if isinstance(out, list) and out and isinstance(out[0], dict) and out[0].get("id"):
        return str(out[0]["id"])
    return None


# ---------------------------------------------------------------- YouTube 읽기
def _yt_key(db) -> str:
    try:
        rows = db.q("select app_private.yt_api_key() as k")
        if isinstance(rows, list) and rows:
            return str(rows[0].get("k") or "")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] yt_api_key 조회 실패: {str(error)[:120]}")
    return ""


def _yt_channels(db) -> list[dict]:
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(c) order by c.ord), '[]'::json) as rows "
                         "from app_private.yt_channels() c")
        return [r for r in rows if isinstance(r, dict) and r.get("key")]
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] yt_channels 조회 실패: {str(error)[:120]}")
        return []


def fetch_threads(api_key: str, channel_id: str) -> list[dict]:
    """commentThreads.list — 채널 최근 댓글 스레드 최대 50건. 실패 시 빈 목록 + WARN(다른 채널은 계속)."""
    if not api_key or not channel_id:
        return []
    query = urllib.parse.urlencode({
        "part": "snippet,replies", "allThreadsRelatedToChannelId": channel_id, "order": "time",
        "maxResults": str(MAX_THREADS_PER_CHANNEL), "key": api_key,
    })
    try:
        req = urllib.request.Request(COMMENT_THREADS_API + "?" + query, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] commentThreads.list 실패({channel_id[:8]}): {str(error)[:120]}")
        return []
    items = data.get("items") or []
    if len(items) >= MAX_THREADS_PER_CHANNEL:
        log("WARN", f"[댓글 봇] list_full — {channel_id[:8]} 50건 꽉 참(오래된 댓글 밀림 가능)")
    return items


def _thread_has_our_reply(api_key: str, channel_id: str, thread_id: str) -> tuple[str, str]:
    """comments.list?parentId=<thread_id> — 우리 채널 답글 (id, publishedAt) 또는 ("",""). 예외는 그대로 올림."""
    query = urllib.parse.urlencode({
        "part": "snippet", "parentId": thread_id, "maxResults": "100", "key": api_key,
    })
    req = urllib.request.Request(COMMENTS_API + "?" + query, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for item in data.get("items") or []:
        sn = item.get("snippet") or {}
        author = str((sn.get("authorChannelId") or {}).get("value") or "")
        if author == channel_id:
            return str(item.get("id") or ""), str(sn.get("publishedAt") or "")
    return "", ""


def _thread_has_our_text(api_key: str, channel_id: str, thread_id: str, text: str) -> tuple[str, str]:
    """comments.list?parentId=<thread_id> — 우리 채널 답글 중 본문이 text 와 같은 것 (id, publishedAt) 또는 ("","").
    2027-01-01 RF v1.1 — 고정댓글 스레드의 대댓글 후보는 과거 우리 답글 존재로 막지 않고, 같은 문구(응답 유실 재시도)만 중복으로 본다."""
    query = urllib.parse.urlencode({
        "part": "snippet", "parentId": thread_id, "maxResults": "100", "key": api_key, "textFormat": "plainText",
    })
    req = urllib.request.Request(COMMENTS_API + "?" + query, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    want = re.sub(r"\s+", " ", str(text or "")).strip()
    for item in data.get("items") or []:
        sn = item.get("snippet") or {}
        author = str((sn.get("authorChannelId") or {}).get("value") or "")
        got = re.sub(r"\s+", " ", str(sn.get("textOriginal") or sn.get("textDisplay") or "")).strip()
        if author == channel_id and got == want:
            return str(item.get("id") or ""), str(sn.get("publishedAt") or "")
    return "", ""


def _thread_top_is_own(api_key: str, channel_id: str, thread_id: str) -> bool:
    """스레드 최상위 댓글의 작성자가 우리 채널인가 — 고정댓글 스레드 판별 (comments.list?id=<thread_id>)."""
    query = urllib.parse.urlencode({"part": "snippet", "id": thread_id, "maxResults": "1", "key": api_key})
    req = urllib.request.Request(COMMENTS_API + "?" + query, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for item in data.get("items") or []:
        sn = item.get("snippet") or {}
        author = str((sn.get("authorChannelId") or {}).get("value") or "")
        return author == channel_id
    return False


def fetch_replies(api_key: str, thread_id: str) -> list[dict]:
    """comments.list?parentId=<thread_id> — 스레드의 모든 대댓글(100건씩 페이지네이션 · 최대 500건).
    2027-01-01 RF v1.1: commentThreads 의 replies 는 일부(최대 5건)만 올 수 있어, 잘린 스레드만 이것으로 보충한다."""
    out: list[dict] = []
    token = ""
    while True:
        params = {"part": "snippet", "parentId": thread_id, "maxResults": "100", "key": api_key}
        if token:
            params["pageToken"] = token
        query = urllib.parse.urlencode(params)
        req = urllib.request.Request(COMMENTS_API + "?" + query, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out.extend(data.get("items") or [])
        token = str(data.get("nextPageToken") or "")
        if not token or len(out) >= 500:
            break
    return out


def _existing_comments(db, comment_ids) -> set:
    """이미 DB에 있는 후보 댓글 ID(comment_id) — 최상위 댓글은 thread_id 와 같다. 2027-01-01 RF."""
    ids = [str(x) for x in comment_ids if x]
    out = set()
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        inlist = ", ".join(lit(x) for x in chunk)
        sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (select comment_id, thread_id from "
               "public.yt_comment_bot where comment_id in (" + inlist + ") or thread_id in (" + inlist + ")) t")
        for row in _rows(db, sql):
            cid = str(row.get("comment_id") or "")
            # comment_id 가 빈 옛 행(RF 이전 코드가 넣은 행)은 thread_id 로 본다
            out.add(cid if cid else str(row.get("thread_id") or ""))
    return out


def _video_info(db, video_ids) -> dict:
    ids = [v for v in {str(x or "") for x in video_ids} if v]
    if not ids:
        return {}
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select upload_video_id, coalesce(title, '') as title, "
           "coalesce(meta->>'pinned', '') as pinned, coalesce(meta->>'topic', '') as topic "
           "from public.mp4_reviews where upload_video_id in (" + ", ".join(lit(x) for x in ids) + ")) t")
    out = {}
    for row in _rows(db, sql):
        out[str(row.get("upload_video_id") or "")] = {
            "title": str(row.get("title") or ""), "pinned": str(row.get("pinned") or ""),
            "topic": str(row.get("topic") or "")}
    return out


def _video_context(info: dict) -> str:
    if not info:
        return ""
    parts = []
    if info.get("topic"):
        parts.append("주제: " + str(info["topic"])[:300])
    if info.get("pinned"):
        parts.append("고정댓글: " + str(info["pinned"])[:500])
    return " / ".join(parts)


# ---------------------------------------------------------------- 분류
def classify_rule(text: str):
    """민감(hold) → 스팸(spam) → 감사·인사(auto) 순. 해당 없으면 None. 반환 (verdict, reason)."""
    t = str(text or "").strip()
    if not t:
        return None
    if SENSITIVE_RE.search(t):
        return "hold", "sensitive_kw"
    if SPAM_RE.search(t):
        return "spam", "spam_kw"
    if "?" not in t and len(t) <= 80 and THANKS_RE.search(t):
        return "auto", "thanks_kw"
    return None


def _lang_of(text: str) -> str:
    """한글 위주면 'ko', 영문 위주면 'en', 어느 쪽도 아니면 ''."""
    t = str(text or "")
    ko = len(HANGUL_RE.findall(t))
    en = len(LATIN_RE.findall(t))
    if ko == 0 and en == 0:
        return ""
    return "ko" if ko >= en else "en"


def _thanks_reply(channel: str, comment_text: str) -> str:
    bank = THANKS_REPLIES.get(channel) or THANKS_REPLIES["comma"]
    lang = _lang_of(comment_text) or "ko"
    options = bank.get(lang) or bank.get("ko") or []
    return random.choice(options) if options else ""


def _llm_result(raw_text) -> dict:
    """LLM 응답 문자열 → {"verdict","reason","reply"}. 파싱 실패·형식 위반 → hold(llm_parse)."""
    bad = {"verdict": "hold", "reason": "llm_parse", "reply": ""}
    if not raw_text:
        return bad
    text = str(raw_text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return bad
    try:
        data = json.loads(text[start:end + 1])
    except Exception:  # noqa: BLE001
        return bad
    if not isinstance(data, dict):
        return bad
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("auto", "hold", "spam"):
        return bad
    reason = str(data.get("reason") or "").strip()[:80]
    reply = str(data.get("reply") or "").strip()
    if verdict == "hold":
        reply = ""
    return {"verdict": verdict, "reason": reason, "reply": reply}


def classify_llm(channel: str, title: str, context: str, text: str) -> dict:
    """Groq → Gemini 폴백 JSON 판정 {verdict, reason, reply}. 파싱 실패 → hold(llm_parse)."""
    cfg = CHANNEL_CONFIG.get(channel) or {}
    name = str(cfg.get("name") or channel)
    tone = str(cfg.get("qm_tone") or "")
    prof = _reply_profile(channel)
    ex = "\n".join("- " + str(x) for x in (prof.get("examples") or ()))
    persona = ("당신은 유튜브 채널의 댓글 담당자다. 시청자 댓글에 짧은 답글을 달아도 되는지 판정한다. "
               "반드시 JSON 하나만 출력한다 — 설명·코드블록 없이.")
    prompt = (
        f"채널: {name} ({channel})\n채널 말투: {tone}\n"
        f"채널 성격: {prof.get('persona') or ''}\n"
        f"허용 유형: {prof.get('allow') or ''}\n"
        f"예시(말투 참고용 — 영상 정보에 없는 사실·수치·링크는 답글에 쓰지 않는다):\n{ex}\n"
        f"영상 제목: {title or '(없음)'}\n영상 정보: {context or '(없음)'}\n"
        f"시청자 댓글(500자까지): {str(text or '')[:500]}\n\n"
        "판정 규칙:\n"
        "- auto: ① 단순 감사·응원·인사 ② 위 채널의 '허용 유형'에 맞는 가벼운 반응·감탄·놀람·원리 호기심·공감·응원(영상 정보로 답이 확정되거나 예시처럼 안전한 1줄) ③ 위 영상 정보만으로 답이 확정되는 단순 질문.\n"
        "- hold: 환불·결제·협찬·비방·법적·개인정보 언급, 영상 정보에 없는 사실·수치·효능·수익·의료·법률·투자 질문·단정, 또는 허용 유형에 없는 불확실한 것.\n"
        "- spam: 링크·연락처·광고·맞구독·도박·대출 유도.\n"
        "- 영상 제목·정보가 없으면 감사·인사와 채널 허용 유형의 가벼운 반응만 auto, 질문은 hold.\n"
        "- 답글은 1~2문장·300자 이내, 링크·이메일·전화번호 금지, 과장·보장 표현 금지, 영상에 없는 내용 금지.\n"
        "- 답글 언어는 시청자 댓글과 같은 언어(한글이면 한글, 영어면 영어).\n"
        '출력 예: {"verdict":"auto","reason":"단순 질문","reply":"답글"} (hold·spam 이면 reply 는 "")'
    )
    raw = ""
    try:
        raw = call_groq(persona, prompt)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] Groq 분류 실패 → Gemini 폴백: {str(error)[:120]}")
        for model in GEMINI_MODELS:
            try:
                raw = call_gemini(model, persona, prompt)
                if raw:
                    break
            except Exception as error2:  # noqa: BLE001
                log("WARN", f"[댓글 봇] Gemini 분류 실패({model}): {str(error2)[:100]}")
        if not raw:
            return {"verdict": "hold", "reason": "llm_parse", "reply": ""}
    return _llm_result(raw)


def validate_reply(channel: str, comment_text: str, reply: str) -> str:
    """답글 게시 전 검증 — 문제 있으면 사유 문자열, 없으면 ''. 전 채널 공통(언어 일치 포함)."""
    text = str(reply or "").strip()
    if len(text) < 5:
        return "too_short"
    if len(text) > MAX_REPLY_CHARS:
        return "too_long"
    if URL_RE.search(text) or BARE_DOMAIN_RE.search(text) or EMAIL_RE.search(text) or PHONE_RE.search(text):
        return "contact_or_link"
    if BANNED_RE.search(text):
        return "banned_phrase"
    if MESSENGER_RE.search(text):
        return "messenger"
    want = _lang_of(comment_text)
    if want == "ko":
        if not HANGUL_RE.search(text) or len(HANGUL_RE.findall(text)) < len(LATIN_RE.findall(text)):
            return "language_mismatch: 한글 댓글에는 한글 답글"
    elif want == "en":
        if HANGUL_RE.search(text) or not LATIN_RE.search(text):
            return "language_mismatch: 영어 댓글에는 영어 답글"
    return ""
# ---------------------------------------------------------------- 상한·알림

# ---------------------------------------------------------------- tick
def tick_comment_bot(db, now=None) -> dict:
    """댓글 봇 1회 tick. comment_bot.enabled 가 정확히 true 일 때만 동작(opt-in)."""
    now_dt = _now_kst(now)
    if _get_setting(db, ENABLED_KEY) is not True:
        return {"skipped": "disabled"}

    state = _state(db)
    last = _parse_ts(state.get("last_poll_at"))
    if last is not None and (now_dt - last).total_seconds() < POLL_GAP_SEC:
        return {"skipped": "gap"}

    today_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    total_today, ch_today = _daily_counts(db, today_start)
    counters = {
        "replies_this_poll": 0,
        "replies_this_poll_ch": {ch: 0 for ch in CHANNEL_ORDER},
        "replies_today_total": total_today,
        "replies_today_ch": {ch: 0 for ch in CHANNEL_ORDER},
        "llm_this_poll": 0,
        "llm_today": _daily_llm_used(db, today_start),
    }
    for ch, n in (ch_today or {}).items():
        counters["replies_today_ch"][str(ch)] = int(n or 0)

    result = {k: 0 for k in _OUTCOMES}
    api_key = _yt_key(db)
    channels = _yt_channels(db)
    ch_ids = {str(c.get("key")): str(c.get("channel_id") or "") for c in channels}

    # ---- [A] 기존 행 재처리 — (a) 만료 → (b) pending 재분류 → (c) failed 재시도 → (d) new(auto) 대기
    a_rows = _rows(db, "select coalesce(json_agg(row_to_json(t) order by t.created_at asc), '[]'::json) as rows from ("
                       "select * from public.yt_comment_bot where status in ('failed', 'new')) t")
    for row in a_rows:
        ch = str(row.get("channel") or "")
        cid = ch_ids.get(ch, "")
        created = _parse_ts(row.get("created_at"))

        # (a) 24시간 지난 new 는 게시·재분류보다 먼저 만료 처리
        if row.get("status") == "new" and created is not None and created < now_dt - timedelta(hours=NEW_MAX_AGE_HOURS):
            _update(db, row["id"], status="held", reason="expired")
            result["held"] += 1
            continue

        # (b) verdict='pending' 재분류 (LLM 상한 안에서)
        if row.get("status") == "new" and row.get("verdict") == "pending":
            if counters["llm_this_poll"] >= MAX_LLM_PER_POLL or counters["llm_today"] >= MAX_LLM_PER_DAY:
                continue
            info = _video_info(db, [row.get("video_id")]).get(str(row.get("video_id") or ""), {})
            title = str(row.get("video_title") or info.get("title") or "")
            counters["llm_this_poll"] += 1
            counters["llm_today"] += 1
            res = classify_llm(ch, title, _video_context(info), str(row.get("comment_text") or ""))
            llm_at = _iso(now_dt)
            verdict = res.get("verdict") or "hold"
            if verdict == "hold":
                _update(db, row["id"], verdict="hold", reason=(res.get("reason") or "llm_hold"),
                        status="held", llm_used_at=llm_at)
                result["held"] += 1
            elif verdict == "spam":
                _update(db, row["id"], verdict="spam", reason=(res.get("reason") or "llm_spam"),
                        status="skipped", llm_used_at=llm_at)
                result["skipped"] += 1
            else:
                reply = str(res.get("reply") or "").strip()
                _update(db, row["id"], verdict="auto", reply_text=reply, llm_used_at=llm_at)
                row = dict(row, verdict="auto", reply_text=reply)
                result[_auto_outcome(db, row, reply, counters, now_dt, today_start, api_key, cid)] += 1
            continue

        # (c) failed 재시도 (attempts < 3)
        if row.get("status") == "failed":
            if int(row.get("attempts") or 0) >= 3:
                _update(db, row["id"], status="held", reason="reply_failed")
                result["held"] += 1
                continue
            out = _post_reply(db, row, str(row.get("reply_text") or ""), counters, now_dt, today_start, api_key, cid)
            result[out if out in result else "new"] += 1
            continue

        # (d) new + verdict='auto' (상한·쿨다운 대기) — 게시 직전 재검증·상한 확인
        if row.get("status") == "new" and row.get("verdict") == "auto":
            result[_auto_outcome(db, row, str(row.get("reply_text") or ""), counters, now_dt, today_start, api_key, cid)] += 1
            continue

    # ---- [B] 신규 수집 — 6채널 commentThreads.list → DB에 없는 comment_id 만
    #      2027-01-01 RF — 최상위 댓글 뿐 아니라 각 스레드 replies 의 '우리 채널이 아닌 작성자의 새 대댓글' 도 후보로 등록.
    #      (최상위가 우리 채널인 고정댓글 스레드·이미 최상위 행이 있는 기존 스레드도 replies 는 계속 본다.)
    for c in channels:
        ch = str(c.get("key") or "")
        cid = str(c.get("channel_id") or "")
        if not ch or not cid:
            continue
        items = fetch_threads(api_key, cid)
        if not items:
            continue
        # 2027-01-01 RF v1.1 — commentThreads 의 replies 는 일부(최대 5건)만 온다. totalReplyCount 보다 적으면 comments.list 로 보충.
        thread_replies: dict = {}
        for it in items:
            tid1 = str(it.get("id") or "")
            if not tid1:
                continue
            sn1 = it.get("snippet") or {}
            reps1 = ((it.get("replies") or {}).get("comments") or [])
            try:
                total1 = int(sn1.get("totalReplyCount") or 0)
                if total1 > len(reps1):
                    reps1 = fetch_replies(api_key, tid1)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"[댓글 봇] replies 보충 실패({tid1[:12]}): {str(error)[:120]}")
            thread_replies[tid1] = reps1
        wanted = []
        for it in items:
            tid0 = str(it.get("id") or "")
            if tid0:
                wanted.append(tid0)
            for r in (thread_replies.get(tid0) or []):
                rid0 = str(r.get("id") or "")
                if rid0:
                    wanted.append(rid0)
        existing = _existing_comments(db, wanted)
        parsed = []
        for it in items:
            sn = it.get("snippet") or {}
            top = ((sn.get("topLevelComment") or {}).get("snippet") or {})
            thread_id = str(it.get("id") or "")
            if not thread_id:
                continue
            video_id = str(sn.get("videoId") or "")
            replies = thread_replies.get(thread_id) or []
            author = str((top.get("authorChannelId") or {}).get("value") or "")
            has_own = any(str(((r.get("snippet") or {}).get("authorChannelId") or {}).get("value") or "") == cid
                          for r in replies)
            # (1) 최상위 댓글 후보 — 기존과 동일 (thread_id == comment_id)
            if thread_id not in existing:
                parsed.append({
                    "thread_id": thread_id,
                    "comment_id": thread_id,
                    "video_id": video_id,
                    "author_channel_id": author,
                    "author_name": str(top.get("authorDisplayName") or ""),
                    "comment_text": str(top.get("textOriginal") or top.get("textDisplay") or ""),
                    "commented_at": str(top.get("publishedAt") or "") or None,
                    "has_own": has_own,
                })
            # (2) 대댓글 후보 — 우리 채널이 아닌 작성자의 새 대댓글(REPLY_MAX_AGE_HOURS 이내)만
            #     RF v1.1 — 최상위가 우리 채널인 스레드(고정댓글)는 과거 우리 답글이 있어도 막지 않는다(계속 창구).
            for r in replies:
                rid = str(r.get("id") or "")
                rs = r.get("snippet") or {}
                if not rid or rid in existing:
                    continue
                rauthor = str((rs.get("authorChannelId") or {}).get("value") or "")
                if rauthor in ("", cid):
                    continue
                rpub = str(rs.get("publishedAt") or "")
                rpub_dt = _parse_ts(rpub)
                if rpub_dt is not None and (now_dt - rpub_dt) > timedelta(hours=REPLY_MAX_AGE_HOURS):
                    continue
                parsed.append({
                    "thread_id": thread_id,
                    "comment_id": rid,
                    "video_id": video_id,
                    "author_channel_id": rauthor,
                    "author_name": str(rs.get("authorDisplayName") or ""),
                    "comment_text": str(rs.get("textOriginal") or rs.get("textDisplay") or ""),
                    "commented_at": rpub or None,
                    "has_own": has_own and author != cid,
                })
        infos = _video_info(db, [p["video_id"] for p in parsed])
        for p in parsed:
            info = infos.get(p["video_id"]) or {}
            title = str(info.get("title") or "")
            base = {"channel": ch, "video_id": p["video_id"], "video_title": title, "thread_id": p["thread_id"],
                    "comment_id": p["comment_id"], "author_channel_id": p["author_channel_id"],
                    "author_name": p["author_name"], "comment_text": p["comment_text"],
                    "commented_at": p["commented_at"]}

            # 0) 우리 채널(고정댓글 포함)·작성자 없는 댓글 → 기록만
            if p["author_channel_id"] in ("", cid):
                if _insert_row(db, dict(base, verdict="skip", reason="own_channel", status="skipped")):
                    result["skipped"] += 1
                continue
            # 이미 우리 답글이 달린 스레드 → 기록만
            if p["has_own"]:
                if _insert_row(db, dict(base, verdict="skip", reason="already_answered", status="skipped")):
                    result["skipped"] += 1
                continue

            rule = classify_rule(p["comment_text"])
            if rule:
                verdict, reason = rule
                if verdict == "hold":
                    if _insert_row(db, dict(base, verdict="hold", reason=reason, status="held")):
                        result["held"] += 1
                elif verdict == "spam":
                    if _insert_row(db, dict(base, verdict="spam", reason=reason, status="skipped")):
                        result["skipped"] += 1
                else:  # auto (감사·인사) — LLM 없이 채널 톤 문구
                    reply = _thanks_reply(ch, p["comment_text"])
                    rowid = _insert_row(db, dict(base, verdict="auto", reason=reason, status="new", reply_text=reply))
                    if rowid:
                        row = dict(base, id=rowid, status="new", verdict="auto", reply_text=reply, attempts=0)
                        result[_auto_outcome(db, row, reply, counters, now_dt, today_start, api_key, cid)] += 1
                continue

            # LLM 분류 — 폴·하루 상한 (호출 시점에 카운터 +1)
            if counters["llm_this_poll"] >= MAX_LLM_PER_POLL or counters["llm_today"] >= MAX_LLM_PER_DAY:
                if _insert_row(db, dict(base, verdict="pending", reason="llm_cap", status="new")):
                    result["new"] += 1
                continue
            counters["llm_this_poll"] += 1
            counters["llm_today"] += 1
            res = classify_llm(ch, title, _video_context(info), p["comment_text"])
            llm_at = _iso(now_dt)
            verdict = res.get("verdict") or "hold"
            if verdict == "hold":
                if _insert_row(db, dict(base, verdict="hold", reason=(res.get("reason") or "llm_hold"),
                                        status="held", llm_used_at=llm_at)):
                    result["held"] += 1
            elif verdict == "spam":
                if _insert_row(db, dict(base, verdict="spam", reason=(res.get("reason") or "llm_spam"),
                                        status="skipped", llm_used_at=llm_at)):
                    result["skipped"] += 1
            else:
                reply = str(res.get("reply") or "").strip()
                rowid = _insert_row(db, dict(base, verdict="auto", reason=(res.get("reason") or "llm_auto"),
                                             status="new", reply_text=reply, llm_used_at=llm_at))
                if not rowid:
                    continue
                row = dict(base, id=rowid, status="new", verdict="auto", reply_text=reply, attempts=0)
                result[_auto_outcome(db, row, reply, counters, now_dt, today_start, api_key, cid)] += 1

    # ---- 보류 알림 (held & notified_at null 전체, created_at 순 최대 5건 · 폴 1회)
    try:
        notify_held(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] 보류 알림 처리 오류: {str(error)[:120]}")

    # ---- 상태 저장 (last_poll_at)
    try:
        _save_state(db, {"last_poll_at": _iso(now_dt), "last_alert_date": now_dt.date().isoformat()})
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] 상태 저장 실패: {str(error)[:120]}")

    return result
def _daily_counts(db, day_start: datetime) -> tuple[int, dict]:
    """(오늘 replied 전체 수, {채널: n}) — status='replied' and replied_at >= 오늘 0시 KST."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select channel, count(*)::int as n from public.yt_comment_bot "
                     "where status = 'replied' and replied_at >= " + lit(_iso(day_start)) + "::timestamptz "
                     "group by channel) t")
    total, out = 0, {}
    for row in rows:
        n = int(row.get("n") or 0)
        out[str(row.get("channel") or "")] = n
        total += n
    return total, out


def _daily_llm_used(db, day_start: datetime) -> int:
    """오늘(KST) LLM 분류한 행 수 — llm_used_at >= 오늘 0시."""
    rows = db.q("select count(*)::int as n from public.yt_comment_bot where llm_used_at >= "
                + lit(_iso(day_start)) + "::timestamptz")
    if isinstance(rows, list) and rows:
        return int(rows[0].get("n") or 0)
    return 0


def _cap_reason(counters: dict, ch: str) -> str:
    if (counters["replies_today_total"] >= DAILY_CAP_TOTAL
            or counters["replies_today_ch"].get(ch, 0) >= DAILY_CAP_CHANNEL):
        return "daily_cap"
    if (counters["replies_this_poll"] >= MAX_REPLIES_PER_POLL
            or counters["replies_this_poll_ch"].get(ch, 0) >= MAX_REPLIES_PER_CHANNEL_POLL):
        return "cooldown"
    return ""


def notify_held(db, rows=None) -> int:
    """held & notified_at null → created_at 순 최대 5건 1건 알림·notified_at 갱신. 반환: 알린 건수."""
    if rows is None:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t) order by t.created_at asc), '[]'::json) as rows "
                         "from (select * from public.yt_comment_bot where status = 'held' and notified_at is null "
                         "order by created_at asc limit 5) t")
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return 0
    lines = []
    for row in rows:
        ch = str(row.get("channel") or "")
        name = CHANNEL_NAMES.get(ch, ch)
        author = str(row.get("author_name") or "").strip() or "시청자"
        text = re.sub(r"\s+", " ", str(row.get("comment_text") or "")).strip()[:90]
        lines.append(f"· [{name}] {author} — {text} (사유: {row.get('reason') or ''})")
    body = f"💬 [댓글 봇] 확인 필요 댓글 {len(rows)}건 — 대표님 확인이 필요해요.\n" + "\n".join(lines)
    try:
        insert_message(db, "ruda", body[:850], None)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[댓글 봇] 보류 알림 전송 실패 — 다음 폴에 다시: {str(error)[:120]}")
        return 0
    stamp = _iso(datetime.now(KST))
    for row in rows:
        _update(db, row.get("id"), notified_at=stamp)
    return len(rows)


# ---------------------------------------------------------------- 게시(단일 관문)
def _auto_outcome(db, row, reply, counters, now_dt, today_start, api_key, channel_id) -> str:
    """auto 후보 1건 — 게시 전 검증 → 상한 확인 → 게시. 반환: replied/held/new/failed/skipped."""
    ch = str(row.get("channel") or "")
    problem = validate_reply(ch, str(row.get("comment_text") or ""), reply)
    if problem:
        _update(db, row["id"], status="held", verdict="auto", reason="validate_fail",
                reply_text=reply, error=problem[:160])
        return "held"
    cap = _cap_reason(counters, ch)
    if cap:
        fields = {"verdict": "auto", "reply_text": reply, "reason": cap}
        if row.get("status") == "failed":
            fields["status"] = "new"
        _update(db, row["id"], **fields)
        return "new"
    return _post_reply(db, row, reply, counters, now_dt, today_start, api_key, channel_id)


def _post_reply(db, row, reply_text, counters, now_dt, today_start, api_key, channel_id) -> str:
    """모든 게시 경로의 단일 관문 — ①검증 ②중복 확인(fail-closed) ③상한 재확인 ④게시·오류 분기."""
    ch = str(row.get("channel") or "")
    thread_id = str(row.get("thread_id") or "")
    # 2027-01-01 RF — parentId 는 언제나 이 스레드의 최상위 댓글 ID(thread_id).
    # 대댓글 후보(comment_id != thread_id)도 같은 스레드의 답글로 단다 — YouTube Data API v3 comments.insert 는
    # 최상위 댓글 ID 만 parentId 로 받는다(대댓글 ID 를 주면 HTTP 400 processingFailure · Google issuetracker 573256239).
    parent_id = thread_id
    text = str(reply_text or "").strip()
    row_id = row.get("id")
    attempts = int(row.get("attempts") or 0)

    # ① 게시 직전 재검증
    problem = validate_reply(ch, str(row.get("comment_text") or ""), text)
    if problem:
        _update(db, row_id, status="held", verdict="auto", reason="validate_fail", reply_text=text, error=problem[:160])
        return "held"

    # ② 이미 우리 답글이 있는지 — 모든 경로 공통, 확인 자체가 실패하면 게시 금지(fail-closed)
    is_reply_row = bool(str(row.get("comment_id") or "")) and str(row.get("comment_id") or "") != thread_id
    try:
        if not api_key or not channel_id:
            raise RuntimeError("api_key 또는 channel_id 없음")
        found_id, found_at = _thread_has_our_reply(api_key, channel_id, thread_id)
        if found_id and is_reply_row:
            # 2027-01-01 RF v1.1 — 대댓글 후보는 '스레드에 우리 답글이 있다'만으로 막지 않는다(고정댓글 스레드 재질문 차단 방지).
            #   같은 문구(reply_text)의 우리 답글이 이미 있으면 응답 유실 재시도로 보고 게시하지 않는다.
            #   시청자 최상위 스레드(고정댓글 아님)는 지금처럼 한 번 원칙으로 막는다.
            same_id, same_at = _thread_has_our_text(api_key, channel_id, thread_id, text)
            if same_id:
                found_id, found_at = same_id, same_at
            elif _thread_top_is_own(api_key, channel_id, thread_id):
                found_id, found_at = "", ""
    except Exception as error:  # noqa: BLE001
        attempts += 1
        err = ("reply_check_failed: " + type(error).__name__ + ": " + str(error))[:200]
        if attempts >= 3:
            _update(db, row_id, status="held", verdict="auto", reason="reply_check_failed",
                    attempts=attempts, error=err, reply_text=text)
            return "held"
        _update(db, row_id, verdict="auto", attempts=attempts, error=err, reply_text=text)
        return "failed"
    if found_id:
        rep_at = found_at or _iso(now_dt)
        _update(db, row_id, status="replied", verdict="auto", reply_comment_id=found_id, replied_at=rep_at,
                reply_text=text, error="")
        rep_dt = _parse_ts(found_at)
        if rep_dt is None or rep_dt.astimezone(KST) >= today_start:
            counters["replies_today_total"] += 1
            counters["replies_today_ch"][ch] = counters["replies_today_ch"].get(ch, 0) + 1
        return "replied"

    # ③ 일일 상한·폴 카운터 재확인
    cap = _cap_reason(counters, ch)
    if cap:
        fields = {"verdict": "auto", "reply_text": text, "reason": cap}
        if row.get("status") == "failed":
            fields["status"] = "new"
        _update(db, row_id, **fields)
        return "new"

    # ④ 게시 — HTTP 오류 코드·reason 구조화 분기
    try:
        acc = account_for_channel(ch)
        token = get_access_token(acc, channel=ch)
        check = verify_channel(ch, token)
        if not (isinstance(check, dict) and check.get("ok")):
            detail = str(check.get("reason") if isinstance(check, dict) else "")[:120]
            attempts += 1
            err = ("verify_failed: " + detail)[:200]
            if attempts >= 3:
                _update(db, row_id, status="held", verdict="auto", reason="reply_failed",
                        attempts=attempts, error=err, reply_text=text)
                return "held"
            _update(db, row_id, status="failed", verdict="auto", attempts=attempts, error=err, reply_text=text)
            return "failed"
        new_id = insert_reply(token, parent_id, text)
    except YouTubeOAuthError as error:
        code = int(getattr(error, "code", 0) or 0)
        why = str(getattr(error, "reason", "") or "")
        err = ("insert_reply: " + str(error))[:200]
        attempts += 1
        if code == 403 and why in ("commentsDisabled", "forbidden"):
            _update(db, row_id, status="skipped", verdict="auto", reply_text=text, error=err,
                    reason=("comments_disabled" if why == "commentsDisabled" else "forbidden"))
            return "skipped"
        if code == 404:
            _update(db, row_id, status="skipped", verdict="auto", reason="comment_gone", reply_text=text, error=err)
            return "skipped"
        if code == 400:
            _update(db, row_id, status="skipped", verdict="auto", reason="invalid_parent", reply_text=text, error=err)
            return "skipped"
        if code == 401:
            try:
                invalidate_token_cache(ch)
            except Exception:  # noqa: BLE001
                pass
            if attempts >= 3:
                _update(db, row_id, status="held", verdict="auto", reason="auth_error",
                        attempts=attempts, error=err, reply_text=text)
                return "held"
            _update(db, row_id, status="failed", verdict="auto", attempts=attempts, error=err, reply_text=text)
            return "failed"
        if (code == 429 or code >= 500 or code == 0
                or (code == 403 and why in ("quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded"))):
            if attempts >= 3:
                _update(db, row_id, status="held", verdict="auto", reason="reply_failed",
                        attempts=attempts, error=err, reply_text=text)
                return "held"
            _update(db, row_id, status="failed", verdict="auto", attempts=attempts, error=err, reply_text=text)
            return "failed"
        _update(db, row_id, status="skipped", verdict="auto", reason=f"http_{code}", reply_text=text, error=err)
        return "skipped"
    except Exception as error:  # noqa: BLE001
        attempts += 1
        err = ("insert_reply_exc: " + type(error).__name__ + ": " + str(error))[:200]
        if attempts >= 3:
            _update(db, row_id, status="held", verdict="auto", reason="reply_failed",
                    attempts=attempts, error=err, reply_text=text)
            return "held"
        _update(db, row_id, status="failed", verdict="auto", attempts=attempts, error=err, reply_text=text)
        return "failed"

    counters["replies_this_poll"] += 1
    counters["replies_this_poll_ch"][ch] = counters["replies_this_poll_ch"].get(ch, 0) + 1
    counters["replies_today_total"] += 1
    counters["replies_today_ch"][ch] = counters["replies_today_ch"].get(ch, 0) + 1
    _update(db, row_id, status="replied", verdict="auto", reply_comment_id=str(new_id or ""),
            replied_at=_iso(now_dt), reply_text=text, error="")
    return "replied"
