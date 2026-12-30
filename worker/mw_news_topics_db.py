# -*- coding: utf-8 -*-
"""mw_news_topics_db.py — 뉴스 주제 원장(news_topics) DB 동기화 + 중복 확인 키(topic_key·url_hash) 도우미.

2026-12-30 OPT-2(2단계 최적화):
  - 뉴스 주제 기록(news_topics.json)을 DB public.news_topics 에도 **1 SQL** 로 upsert 한다
    (파일 평문 스캔·원격 읽기 대신 SQL 1방으로 중복 확인 — news_duplicate_check RPC 와 같은 규칙).
  - mp4_reviews.topic_key / url_hash 값 계산을 한 곳에 모은다.
  - 규칙: 정규화 제목 = 끝 말줄임 제거 · 중간 말줄임 공백 · 언론사 꼬리·괄호·구두점 제거 · 소문자(ND-1 과 동일).
          topic_key = md5(정규화 제목) · url_hash = md5(정규화 URL: 호스트(www. 제거)+경로(끝 / 제거)+정렬 쿼리(utm_* 제외)).
연결: mw_routine_handlers.handle_news → sync_topic_state · mw_a1_producer.insert_review → topic_key_of / url_hash_of
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse

_PUBLISHER_TAIL_RE = re.compile(r"\s[-–—|:]\s*[^-–—|:]{2,30}$")
_BRACKET_RE = re.compile(r"[\[\(（].*?[\]\)）]")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_ELLIPSIS_TAIL_RE = re.compile(r"(?:…|\.\.\.)+\s*$")
_ELLIPSIS_ANY_RE = re.compile(r"…|\.\.\.")
_STOP_TOKENS = ("대한", "위한", "관련")


def norm_news_title(title: str) -> str:
    """뉴스 제목 정규화 — 2026-12-30 ND-1 의 _norm_news_title 과 같은 규칙(끝 말줄임만 제거 · 중간 말줄임은 공백)."""
    text = str(title or "").strip()
    text = _ELLIPSIS_TAIL_RE.sub(" ", text)
    text = _ELLIPSIS_ANY_RE.sub(" ", text)
    text = _PUBLISHER_TAIL_RE.sub("", text)
    text = _BRACKET_RE.sub(" ", text)
    text = re.sub(r"[^가-힣A-Za-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def news_tokens(title: str) -> list:
    """정규화 제목의 토큰(2자 이상 · 불용어 제외 · 정렬 · 20개)."""
    norm = norm_news_title(title)
    return sorted({t for t in _TOKEN_RE.findall(norm) if len(t) >= 2 and t not in _STOP_TOKENS})[:20]


def topic_key_from_norm(norm: str) -> str:
    """이미 정규화된 제목의 md5(utf-8) — 비면 빈 문자열."""
    text = str(norm or "").strip()
    return hashlib.md5(text.encode("utf-8")).hexdigest() if text else ""


def topic_key_of(text: str) -> str:
    """제목 → 정규화 → md5. news_topics.topic_key · mp4_reviews.topic_key 공용."""
    return topic_key_from_norm(norm_news_title(text))


def url_hash_of(url: str) -> str:
    """원문 URL 정규화 후 md5 — 호스트(소문자·www. 제거) + 경로(끝 / 제거) + 정렬 쿼리(utm_* 제외)."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw if "://" in raw else "https://" + raw)
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parts.path or "").rstrip("/")
        query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
                 if not k.lower().startswith("utm_")]
        query.sort()
        key = host + path + ("?" + urllib.parse.urlencode(query) if query else "")
    except Exception:  # noqa: BLE001
        return ""
    return hashlib.md5(key.encode("utf-8")).hexdigest() if key else ""


def _lit(value) -> str:
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


def sync_topic_state(db, topic_state: dict) -> int:
    """news_topics.json 전체(최근 7일 topics)를 DB public.news_topics 에 1 SQL 로 upsert. 반환: 올린 행 수.

    - first_date = 항목의 date(첫 기록일 — ND-3) · last_date = 항목의 date(실제 마지막 기록일 — 없으면 first_date).
      ※ 파일은 ND-3 로 첫 기록일만 날짜를 바꾸지 않으므로 보통 last_date == first_date 다(마지막 동기화일로 밀지 않는다).
    - status·strikes 는 파일(topic_state) 값을 그대로 반영한다(파일이 기준 — news_topic_record 로 DB 만 고친 값은 다음 sync 에 파일 값으로 돌아온다).
    - topic_key = md5(절단 전 정규화 제목) — OPT-6 의 topic_key_of 와 같은 입력(200자 절단 전)으로 계산한다.
    - news_topics.url_hash 는 파일에 URL 이 없어 보통 비어 있다(중복 확인의 URL 해시는 mp4_reviews.url_hash 담당).
    - 실패해도 예외를 던지지 않는다(뉴스 수집·인계를 막지 않는다) — WARN 로그만 남긴다.
    """
    topics = [t for t in (topic_state.get("topics") or []) if isinstance(t, dict)]
    rows = []
    for t in topics:
        channel = str(t.get("channel") or "").strip()
        title = str(t.get("title") or "").strip()[:200]
        if not channel or not title:
            continue
        raw_norm = str(t.get("norm") or "").strip()
        full_norm = raw_norm or norm_news_title(title)
        norm = full_norm[:200]
        tokens = t.get("tokens") if isinstance(t.get("tokens"), list) else news_tokens(title)
        date = str(t.get("date") or "").strip()[:10]
        if not date:
            continue
        rows.append({
            "channel": channel, "title": title, "norm": norm,
            "tokens": [str(x) for x in tokens][:20],
            "topic_key": topic_key_from_norm(full_norm) or topic_key_of(title),
            "first_date": date, "last_date": date,
            "status": str(t.get("status") or "queued"), "strikes": int(t.get("strikes") or 0),
        })
    if not rows:
        return 0
    payload = json.dumps(rows, ensure_ascii=False)
    sql = (
        "insert into public.news_topics (channel, title, norm, tokens, topic_key, first_date, last_date, status, strikes, updated_at)\n"
        "select x.channel, x.title, x.norm, x.tokens, x.topic_key, x.first_date, x.last_date, x.status, x.strikes, now()\n"
        "from jsonb_to_recordset(" + _lit(payload) + "::jsonb) as x("
        "channel text, title text, norm text, tokens text[], topic_key text, first_date date, last_date date, status text, strikes int)\n"
        "on conflict (channel, topic_key) do update set\n"
        "  title = excluded.title, norm = excluded.norm, tokens = excluded.tokens,\n"
        "  first_date = least(public.news_topics.first_date, excluded.first_date),\n"
        "  last_date = greatest(public.news_topics.last_date, excluded.last_date),\n"
        "  status = excluded.status, strikes = excluded.strikes, updated_at = now()"
    )
    try:
        db.q(sql)
        return len(rows)
    except Exception as error:  # noqa: BLE001 — DB 기록 실패가 뉴스 수집·인계를 막지 않는다
        try:
            from mw_core import log
            log("WARN", f"news_topics DB 동기화 실패: {str(error)[:160]}")
        except Exception:  # noqa: BLE001
            pass
        return 0
