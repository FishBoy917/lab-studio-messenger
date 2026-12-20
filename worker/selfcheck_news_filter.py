# -*- coding: utf-8 -*-
"""selfcheck_news_filter.py — 뉴스 주제 필터(7일 중복·30개 블랙리스트·타겟·메타·트래픽·quota) 자체 점검 (DB·네트워크 없음).
통과 → SELFCHECK OK 14/14 · exit 0 / 실패 → FAIL · exit 1
"""
import os
import sys
import tempfile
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

# 1) 제목 정규화 — 언론사 꼬리·말줄임 제거
check("norm title", H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스")
      == "청담르엘 배달 오토바이 출입 제한", H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스"))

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

# 9) YouTube 할당량 누계·상한 시 quota_skip (DB 호출 없음)
H._yt_quota(NOW, 9000, "search")
r_q = H._news_traffic(None, {"topic": "배달 수수료 인상"}, {"key": "vector"}, NOW)
check("quota cap skip", r_q.get("reason") == "quota_skip" and r_q.get("passed") is True)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
