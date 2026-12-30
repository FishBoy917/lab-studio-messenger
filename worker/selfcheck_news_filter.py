# -*- coding: utf-8 -*-
"""selfcheck_news_filter.py — 뉴스 주제 필터(7일 중복·30개 블랙리스트·타겟·메타·트래픽·quota) 자체 점검 (DB·네트워크 없음).
2026-12-25 NR — 트래픽은 뉴스 RSS 언급수 단일 기준(YouTube 조회수 조회 폐지) + RSS 429 간격·재시도 점검 추가
통과 → SELFCHECK OK · exit 0 / 실패 → FAIL · exit 1
"""
import inspect
import os
import sys
import tempfile
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_routine_handlers as H  # noqa: E402
from mw_core import KST  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="news_filter_"))
H.ROUTINE_DIR = TMP
H.STATE_DIR = TMP
NOW = datetime(2026, 12, 20, 13, 0, tzinfo=KST)

# 1) 제목 정규화 — 언론사 꼬리·끝 말줄임 제거, 중간 말줄임은 공백 처리 (2026-12-30 ND-1: split("…")[0] 폐지)
check("norm title", H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스")
      == "청담르엘 배달 오토바이 출입 제한 갈등 해법 찾을까", H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스"))
check("norm title: 끝 말줄임 제거 · 중간 말줄임 공백 · 원제목 보존(ND-1)",
      H._norm_news_title("복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법 - 다이어리포인트")
      == "복지로 중단 기간에 에너지바우처 신청하려면 31일 마감 전 방문 접수 방법"
      and H._norm_news_title("에너지바우처 신청 31일 마감…") == "에너지바우처 신청 31일 마감"
      and H._norm_news_title("에너지바우처 신청 31일 마감...") == "에너지바우처 신청 31일 마감",
      H._norm_news_title("복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법 - 다이어리포인트"))

# 2) 같은 사건(오늘 09:15·13:00 실제 두 제목) → 중복
a = "청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까"
b = "청담르엘 등 아파트 오토바이 출입 제한 갈등에 국토부·배달 플랫폼 해법 논의"
check("similar same event", H._news_topic_similar(a, b) is True)
# 3) 다른 사건 → 중복 아님
check("similar different event", H._news_topic_similar(a, "겨울철 전기요금 복지할인 신청 마감 안내") is False)

# 4) 채널명 정규식 — [벡터 라이더 랩]·[등대]도 파싱
p1 = H._parse_news_line("[벡터 라이더 랩] 아파트 오토바이 출입 제한 — 라이더 현장 이슈")
p2 = H._parse_news_line("[등대] 기초연금 인상 — 시니어 복지")
check("parse vector long", bool(p1) and p1["channel"] == "vector" and "출입 제한" in p1["topic"])
check("parse lighthouse short", bool(p2) and p2["channel"] == "lighthouse")

# 5) 타겟 제외·메타 주제 — 설정값으로 걸러지는지
check("target exclude: 여성청소년 생리용품",
      "여성청소년" in "여성청소년 생리용품 지원금 16만8천원".lower() and "여성청소년" in H.NEWS_TARGET_FILTER["lighthouse"]["exclude"])
check("meta keyword", any(w in "유튜브 구독자 늘리는 방법" for w in H.QUALITY_META_KEYWORDS))

# 6) 7일 중복 기록·만료
st = {"version": 1, "topics": [{"channel": "vector", "title": a, "date": "2026-12-18", "status": "blocked", "strikes": 0}], "blacklist": []}
check("duplicate detected", H._news_duplicate(st, b, "vector") is not None)
old = {"version": 1, "topics": [{"channel": "vector", "title": a, "date": "2026-12-01", "status": "blocked", "strikes": 0}], "blacklist": []}
H._save_news_topics(old)
st2 = H._load_news_topics(NOW)
check("expired 7d removed", len(st2["topics"]) == 0)

# 7) 2회 연속 차단 → discarded + blacklist (30개 상한 유지)
st3 = H._load_news_topics(NOW)
H._news_record_topic(st3, a, "vector", "blocked", "2026-12-20")
H._news_record_topic(st3, b, "vector", "blocked", "2026-12-20")
check("2 strikes discarded+blacklist", any(t.get("status") == "discarded" for t in st3["topics"]) and len(st3["blacklist"]) >= 1)
for i in range(40):
    st3["blacklist"].append(f"주제 {i}")
H._save_news_topics(st3)
st4 = H._load_news_topics(NOW)
check("blacklist capped 30", len(st4["blacklist"]) == 30)

# 8) 공식 출처 링크(등대지기) — go.kr 통과 / 없으면 차단
conf_l = {"key": "lighthouse"}
r_ok = H._news_traffic(None, {"topic": "기초연금", "link": "https://www.mohw.go.kr/news/1"}, conf_l, NOW)
r_no = H._news_traffic(None, {"topic": "기초연금", "link": "https://news.google.com/rss/articles/abc"}, conf_l, NOW)
check("official link pass", r_ok.get("passed") is True)
check("official link missing block", r_no.get("passed") is False)

# 9) 2026-12-25 NR — 뉴스 채널 트래픽은 뉴스 RSS 언급수 단일 기준 (YouTube 조회수 조회 없음)
def _yt_boom(*a, **k):
    raise AssertionError("뉴스 트래픽에서 YouTube API 를 부르면 안 된다")


_yt_saved = (H._yt, H._yt_quota, H._yt_key)
H._yt, H._yt_quota, H._yt_key = _yt_boom, _yt_boom, _yt_boom
try:
    r_v1 = H._news_traffic(None, {"topic": "배달 수수료 인상"}, {"key": "vector"}, NOW, mentions=1)
    r_v0 = H._news_traffic(None, {"topic": "배달 수수료 인상"}, {"key": "vector"}, NOW, mentions=0)
    r_v2 = H._news_traffic(None, {"topic": "배달 수수료 인상"}, {"key": "vector"}, NOW, mentions=2)
    r_g1 = H._news_traffic(None, {"topic": "생활 물가 인상"}, {"key": "gakkeum"}, NOW, mentions=1)
    r_g0 = H._news_traffic(None, {"topic": "생활 물가 인상"}, {"key": "gakkeum"}, NOW, mentions=0)
finally:
    H._yt, H._yt_quota, H._yt_key = _yt_saved
check("vector mentions 1 → pass (YouTube 조회 없음)",
      r_v1.get("passed") is True and "news_mentions_ok" in r_v1.get("reason", "") and r_v1.get("mentions") == 1, str(r_v1))
check("vector mentions 0 → block", r_v0.get("passed") is False and "news_mentions_low" in r_v0.get("reason", ""), str(r_v0))
check("vector mentions 2 → pass", r_v2.get("passed") is True, str(r_v2))
check("gakkeum mentions 1 → pass · 0 → block", r_g1.get("passed") is True and r_g0.get("passed") is False, str(r_g1) + str(r_g0))
check("기준 1건 — vector·gakkeum alt_news_mentions == 1",
      H.TOPIC_TRAFFIC["vector"]["alt_news_mentions"] == 1 and H.TOPIC_TRAFFIC["gakkeum"]["alt_news_mentions"] == 1)

# 10) 2026-12-25 NR — 판독(JSON) 후보는 source_url 만 있다(link 없음) → source_url 로 원문 기사 확인
_pick = H._parse_mark_picks('{"picks":[{"channel":"lighthouse","topic":"주택연금 지방 가입 개편","keywords":["주택연금"],"facts":["f"],"reason":"r","urgency":1,"source":{"name":"매일경제","date":"2026-12-25","time":"04:30","url":"https://www.mk.co.kr/news/economy/1","official_url":"","official_image_url":""}}]}')[0]
check("pick: source_url 있음 · link 없음", "link" not in _pick and _pick.get("source_url", "").startswith("https://www.mk.co.kr"))
_dec_orig = H._decode_gnews_url
H._decode_gnews_url = lambda link, timeout=15: link if str(link).startswith("http") and "news.google.com" not in str(link) else ""
try:
    r_pick = H._news_traffic(None, _pick, conf_l, NOW)
finally:
    H._decode_gnews_url = _dec_orig
check("lighthouse pick: source_url 로 인포그래픽 출처 통과",
      r_pick.get("passed") is True and r_pick.get("reason") == "infographic_source_ok"
      and r_pick.get("needs_infographic") is True and r_pick.get("article_url") == "https://www.mk.co.kr/news/economy/1", str(r_pick))

# 11) 2026-12-25 NR — Google 뉴스 RSS 429: 간격을 벌리고 1회 재시도
RSS_OK = (b"<rss><channel><item><title>t</title><link>https://example.com/1</link>"
          b"<pubDate>Thu, 25 Dec 2026 01:00:00 +0900</pubDate></item></channel></rss>")
_calls = {"http": 0, "sleep": []}
_http_orig, _sleep_orig = H._http_get, H.time.sleep


def _http_429_once(url, timeout=20):
    _calls["http"] += 1
    if _calls["http"] == 1:
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
    return RSS_OK


H._http_get = _http_429_once
H.time.sleep = lambda s: _calls["sleep"].append(s)
try:
    _items_retry = H._rss_items("https://news.google.com/rss/search?q=t")
finally:
    H._http_get, H.time.sleep = _http_orig, _sleep_orig
check("RSS 429 → 1회 재시도로 성공", len(_items_retry) == 1 and _calls["http"] == 2, str(_calls))
check("RSS 429 → 재시도 전 대기(>= RSS_429_SLEEP_S) · 요청 간격 대기",
      max(_calls["sleep"] or [0]) >= H.RSS_429_SLEEP_S and len(_calls["sleep"]) >= 2, str(_calls["sleep"]))

# 11-b) 429 두 번이면 포기(빈 목록 · 재시도는 1회만) · 일반 오류는 재시도 없음
_calls2 = {"http": 0}


def _http_429_always(url, timeout=20):
    _calls2["http"] += 1
    raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)


H._http_get, H.time.sleep = _http_429_always, (lambda s: None)
try:
    _items_giveup = H._rss_items("https://news.google.com/rss/search?q=t")
finally:
    H._http_get, H.time.sleep = _http_orig, _sleep_orig
check("RSS 429 두 번 → 빈 목록(재시도 1회만)", _items_giveup == [] and _calls2["http"] == 2, str(_calls2))

_calls3 = {"http": 0}


def _http_boom(url, timeout=20):
    _calls3["http"] += 1
    raise RuntimeError("boom")


H._http_get, H.time.sleep = _http_boom, (lambda s: None)
try:
    _items_err = H._rss_items("https://news.google.com/rss/search?q=t")
finally:
    H._http_get, H.time.sleep = _http_orig, _sleep_orig
check("RSS 일반 오류 → 재시도 없음(1회)", _items_err == [] and _calls3["http"] == 1, str(_calls3))

# 12) Google 뉴스 링크 해제(_decode_gnews_url)도 간격·429 재시도 경유
_src_decode = inspect.getsource(H._decode_gnews_url)
check("Google 뉴스 링크 해제 GET/POST → _rss_fetch·_rss_post 경유", "_rss_fetch(" in _src_decode and "_rss_post(" in _src_decode)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
