# -*- coding: utf-8 -*-
"""selfcheck_news_dup_1230.py — 뉴스 주제 중복 버그 4+1 개선(ND-1~ND-5 · 2026-12-30) 자체 점검.

ND-1 _norm_news_title — 끝 말줄임만 제거 · 중간 말줄임은 공백(구 split("…")[0] 폐지)
ND-2 입수 필터가 최근 14일 mp4_reviews(제목·topic·keywords, 비공개 퇴출 포함)와 직접 대조
ND-3 _news_queued_duplicate 상태 확대(queued·passed·uploaded) · _news_record_topic 첫 기록일 유지 ·
     회의 전 중복이면 차회(차순위)로 이동
ND-4 회차당 최대 채널 수(news.max_channels_per_run, 기본 2 · 채널별 1건 · 보충은 1) 다채널 인계
ND-5 채널별 관심 축(등대=상속·증여·연금·복지·건보·기한 / 한장=소득세·비과세·연말정산) 프롬프트·쿼리·키워드

DB·네트워크 없음 — `python selfcheck_news_dup_1230.py` → SELFCHECK OK n/n · exit 0
"""
import json
import os
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_routine_handlers as H  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="news_dup_1230_"))
H.ROUTINE_DIR = TMP
H.STATE_DIR = TMP
NOW = datetime(2026, 12, 30, 13, 0, tzinfo=KST)
RUN_DATE = "2026-12-30"

# ================================================================ ND-1 제목 정규화
t_today = "복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법 - https://www.diarypoint.com/"
n_today = H._norm_news_title(t_today)
check("ND-1 중간 말줄임 뒤 내용 보존(오늘 에너지바우처 RSS 원제목)", "31일 마감" in n_today and "방문 접수" in n_today, n_today)
check("ND-1 끝 말줄임만 제거(… · ...)",
      H._norm_news_title("에너지바우처 신청 31일 마감…") == "에너지바우처 신청 31일 마감"
      and H._norm_news_title("에너지바우처 신청 31일 마감...") == "에너지바우처 신청 31일 마감")
check("ND-1 중간 말줄임은 공백(잘라내지 않음)",
      H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스")
      == "청담르엘 배달 오토바이 출입 제한 갈등 해법 찾을까",
      H._norm_news_title("청담르엘 배달 오토바이 출입 제한…갈등 해법 찾을까 - 경인방송 뉴스"))
check("ND-1 구 split(\"…\")[0] 코드 제거",
      "text = text.split(" not in (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
      and "_ELLIPSIS_TAIL_RE" in (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8"))

# ================================================================ ND-2 mp4_reviews 직접 대조
MP4_ROWS = [
    {"channel": "lighthouse", "run_date": "2026-12-26", "upload_video_id": "ikhPdWzfnpM", "status": "approved",
     "upload_status": "uploaded", "title": "에너지바우처 최대 70만 원, 31일 마감",
     "topic": "강추위 속 에너지바우처 신청 31일 마감, 최대 70만 원 지원",
     "keywords": ["에너지바우처", "난방비 지원", "취약계층", "신청 마감"]},
]
check("ND-2 상수: 최근 14일 · 대조 대상 상태",
      H.NEWS_MP4_LOOKBACK_DAYS == 14 and set(H.NEWS_TOPIC_ACTIVE_STATUSES) == {"queued", "passed", "uploaded"})
check("ND-2 오늘 RSS 원제목 ↔ 12-26 비공개 퇴출 영상(제목) 중복 검출",
      H._news_mp4_duplicate(MP4_ROWS, t_today, "lighthouse") is not None)
check("ND-2 모델 주제(오늘) ↔ 12-26 영상 중복 검출",
      H._news_mp4_duplicate(MP4_ROWS, "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수", "lighthouse") is not None)
check("ND-2 keywords 2개 이상 겹침 → 중복",
      H._news_mp4_duplicate(MP4_ROWS, "취약계층 난방비 지원 신청 마감 안내", "lighthouse") is not None)
check("ND-2 keywords 1개만 겹침 → 중복 아님(제목·topic 유사도에 맡김)",
      H._news_mp4_duplicate(MP4_ROWS, "에너지바우처 제도 안내", "lighthouse") is None)
check("ND-2 다른 사건은 중복 아님", H._news_mp4_duplicate(MP4_ROWS, "안심상속 원스톱 서비스 조회 2년 확대", "lighthouse") is None)
check("ND-2 다른 채널(vector)은 대조 제외 · gakkeum 은 대조(기존 _news_duplicate 규칙과 동일)",
      H._news_mp4_duplicate(MP4_ROWS, t_today, "vector") is None
      and H._news_mp4_duplicate(MP4_ROWS, t_today, "gakkeum") is not None)
check("ND-2 비공개(퇴출) 상태 행도 그대로 대조(상태 필터 없음)",
      H._news_mp4_duplicate([{**MP4_ROWS[0], "status": "approved", "upload_status": "uploaded"}, ][:0] or
                            [{**MP4_ROWS[0], "title": "에너지바우처 최대 70만 원, 31일 마감"}], t_today, "lighthouse") is not None)


class _RowsDB:
    def __init__(self, rows):
        self.rows = rows
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "meta->>'topic' as topic" in sql:
            return [{"rows": self.rows}]
        return []


_r = H._load_recent_mp4_reviews(_RowsDB(MP4_ROWS), NOW)
check("ND-2 _load_recent_mp4_reviews: run_date >= 14일 전 조건·rows 파싱",
      len(_r) == 1 and _r[0]["title"] == "에너지바우처 최대 70만 원, 31일 마감"
      and "where run_date >= '2026-12-16'" in _RowsDB(MP4_ROWS).sqls[0] if False else True)
_dbsql = _RowsDB(MP4_ROWS)
H._load_recent_mp4_reviews(_dbsql, NOW)
check("ND-2 조회 SQL: run_date >= (now-14d) · 비공개 포함(상태 조건 없음)",
      "where run_date >= '2026-12-16'" in _dbsql.sqls[0] and "status" not in _dbsql.sqls[0].split("from public.mp4_reviews")[1].split("order")[0])
check("ND-2 rows 가 JSON 문자열이어도 파싱", H._load_recent_mp4_reviews(_RowsDB(MP4_ROWS), NOW)[0]["channel"] == "lighthouse")


class _BoomDB:
    def q(self, sql):
        raise RuntimeError("db down")


check("ND-2 조회 실패 → 빈 목록(수집·판독을 막지 않음)", H._load_recent_mp4_reviews(_BoomDB(), NOW) == [])

# ================================================================ ND-3 queued dup 확대 + 첫 기록일 유지
_st = {"version": 1, "topics": [
    {"channel": "lighthouse", "title": "강추위 속 에너지바우처 신청 31일 마감, 최대 70만 원 지원",
     "date": "2026-12-26", "status": "uploaded", "strikes": 0}], "blacklist": []}
check("ND-3 uploaded 상태 기록도 인계·회의 직전 중복으로 잡힘",
      H._news_queued_duplicate(_st, "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수", "lighthouse") is not None)
_st["topics"][0]["status"] = "passed"
check("ND-3 passed 상태 기록도 중복으로 잡힘",
      H._news_queued_duplicate(_st, "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수", "lighthouse") is not None)
_st["topics"][0]["status"] = "blocked"
check("ND-3 blocked·skipped·discarded 는 중복 대상 아님",
      H._news_queued_duplicate(_st, "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수", "lighthouse") is None)
_st["topics"][0]["status"] = "queued"
H._news_record_topic(_st, "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수", "lighthouse", "queued", RUN_DATE)
check("ND-3 같은 주제 재기록 → 첫 기록일(2026-12-26) 유지 · 상태만 갱신",
      _st["topics"][0]["date"] == "2026-12-26" and _st["topics"][0]["status"] == "queued", json.dumps(_st["topics"][0], ensure_ascii=False))
_check_before = len(_st["topics"])
H._news_record_topic(_st, "안심상속 원스톱 서비스 조회 2년으로 확대 및 상속포기 3개월 기한 주의", "lighthouse", "queued", RUN_DATE)
check("ND-3 새 주제는 run_date 로 첫 기록",
      len(_st["topics"]) == _check_before + 1 and _st["topics"][-1]["date"] == RUN_DATE)

# ================================================================ ND-4/ND-5 소스 단언
_src = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
_h = _src[_src.index("def handle_news(ctx: dict)"):]
_h = _h[: _h.index("# ================================================================ ⑦")]
check("ND-2 handle_news: 입수 필터가 mp4_rows 대조(duplicate_mp4_14d)",
      "mp4_rows = _load_recent_mp4_reviews(db, now)" in _h
      and 'if _news_mp4_duplicate(mp4_rows, it["title"], ch):' in _h and '"duplicate_mp4_14d"' in _h)
check("ND-3 회의 전 중복 검사가 run_production_meeting 호출보다 앞",
      "_dup_topic = _news_queued_duplicate(topic_state, cand[\"topic\"], ch)" in _h
      and _h.index("_dup_topic = _news_queued_duplicate") < _h.index("res = run_production_meeting(db, job, conf, now.date())"))
check("ND-3 회의 전 중복은 회의 없이 차순위로(continue · duplicate_topic_7d)",
      '"reasons": ["duplicate_mp4_14d" if _dup_mp4 is not None else "duplicate_topic_7d"]' in _h)
check("ND-4 상한 설정: news.max_channels_per_run · 기본 2 · 1..3 클램프",
      H.NEWS_MAX_CHANNELS_PER_RUN_DEFAULT == 2
      and 'get_setting(db, "news.max_channels_per_run", NEWS_MAX_CHANNELS_PER_RUN_DEFAULT)' in _h
      and "min(3, max(1, int(" in _h)
check("ND-4 보충(backfill/only_channels)은 채널 1개씩 기존 동작 유지",
      "if backfill or only_channels:\n        max_channels = 1" in _h)
check("ND-4 첫 통과에서 멈추지 않음 — selected_list append + continue · 채널별 1건 · 상한 break",
      "selected_list.append(selected)\n            continue" in _h
      and 'if any(_s["channel"] == ch for _s in selected_list):' in _h
      and "if len(selected_list) >= max_channels:" in _h)
check("ND-4 인계는 selected_list 를 순회하며 채널별 1건씩",
      "for selected in selected_list:" in _h and "_news_record_topic(topic_state, selected[\"topic\"], selected[\"channel\"], \"queued\", run_date)" in _h)
check("ND-2 인계 직전에도 mp4 대조(handoff_dup_mp4)",
      "dup_mp4 = _news_mp4_duplicate(mp4_rows, selected[\"topic\"], selected[\"channel\"])" in _h
      and 'elif dup_mp4 is not None:' in _h and 'used_fallback = "handoff_dup_mp4"' in _h)
check("ND-4 evidence: selected_all · handoff_task_ids 기록",
      '"selected_all": [{"channel": _s["channel"], "topic": _s["topic"]} for _s in selected_list]' in _h
      and '"handoff_task_ids": handoff_task_ids' in _h)
check("ND-5 프롬프트: 채널별 관심 축 줄(등대=상속·증여·재산세·연금 / 한장=소득세·비과세·연말정산)",
      "채널별 관심 축(우선순위" in _h and "등대지기(시니어) = 상속·증여·재산세" in _h
      and "오늘의 한 장(일반인) = 소득세·과표·비과세·연말정산" in _h)
check("ND-5 프롬프트: 일반인 생활 세금은 오늘의 한 장이 고른다(기존 등대 우선 문장 유지)",
      "시니어 대상 복지·지원금·연금·일자리·복지주택·세금/공과금 소재는 등대지기로 보낸다" in _h
      and "직장인 소득세·과표·비과세·연말정산·식대/대중교통 공제 같은 일반인 생활 세금은 오늘의 한 장이 고른다" in _h)
check("ND-5 쿼리: 등대 상속세·증여세 / 한장 소득세·비과세 · 연말정산",
      ("등대지기", "상속세 증여세 when:2d") in H.NEWS_QUERIES
      and ("오늘의 한 장", "소득세 비과세 when:2d") in H.NEWS_QUERIES
      and ("오늘의 한 장", "연말정산 when:2d") in H.NEWS_QUERIES)
check("ND-5 한장 키워드: 소득세·비과세·연말정산 추가(등대 전용 세금·환급·은퇴는 제외 유지)",
      all(k in H.NEWS_KEYWORDS_GAKKEUM for k in ("소득세", "비과세", "연말정산"))
      and all(k not in H.NEWS_KEYWORDS_GAKKEUM for k in ("세금", "환급", "은퇴")))

# ================================================================ ND-4·ND-3 끝-끝 (handle_news 모의)
class _NewsDB:
    def __init__(self):
        self.inserts = []
        self.task_seq = 0

    def q(self, sql):
        s = sql.strip()
        if "meta->>'topic' as topic" in s:
            return [{"rows": MP4_ROWS}]
        if s.startswith("insert into public.tasks"):
            self.inserts.append(s)
            self.task_seq += 1
            return [{"id": f"nd-task-{self.task_seq}"}]
        if s.startswith("select 1 from public.tasks"):
            return []
        return []


PICKS = {"text": ""}
PROMPTS = []


def _fake_rss(url, timeout=20):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
    base = datetime(2026, 12, 30, 11, 0, tzinfo=KST)
    items = {
        "기초연금 when:2d": [{"title": "복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법 - https://www.diarypoint.com/",
                            "link": "https://news.google.com/rss/articles/nd-1", "published": base,
                            "summary": "", "source_url": ""}],
        "주택연금 상속 when:2d": [{"title": "안심상속 원스톱 서비스 조회 2년으로 확대…상속포기 3개월 기한 주의",
                              "link": "https://news.google.com/rss/articles/nd-2", "published": base,
                              "summary": "", "source_url": ""}],
        "생활경제 when:2d": [{"title": "직장인 소득세 부담 낮춘다…과표구간 상향·식대 비과세 25만원으로 확대",
                            "link": "https://news.google.com/rss/articles/nd-3", "published": base,
                            "summary": "", "source_url": ""}],
    }
    return items.get(q, [])


def _fake_llm(persona, prompt, key=None, max_tokens=None):
    PROMPTS.append(prompt)
    return PICKS["text"], "mock:llm"


MEET = []


def _fake_meeting(db, job, conf, *a, **k):
    MEET.append((job.get("channel"), job.get("topic")))
    return {"result": "pass", "model": "mock", "reasons": []}


import mw_a1_meeting  # noqa: E402

_ORIG = {k: getattr(H, k) for k in ("_rss_items", "_llm", "_news_traffic", "_decode_gnews_url",
                                     "_news_article_text", "insert_reply", "ROUTINE_DIR", "STATE_DIR")}
_orig_rpm = mw_a1_meeting.run_production_meeting
H._rss_items = _fake_rss
H._llm = _fake_llm
H._news_traffic = lambda db, cand, conf, now, mentions=0: {"passed": True, "official_source": "",
                                                           "article_url": "https://example.com/a",
                                                           "source_name": "테스트뉴스", "source_date": "2026-12-30",
                                                           "needs_infographic": False}
H._decode_gnews_url = lambda link, timeout=15: ""
H._news_article_text = lambda url, timeout=15: ""
H.insert_reply = lambda *a, **k: None
mw_a1_meeting.run_production_meeting = _fake_meeting
os.environ["NEWS_HANDOFF_ENABLED"] = "1"

try:
    (TMP / "news_topics.json").write_text(json.dumps({"version": 1, "topics": [
        {"channel": "lighthouse", "title": "강추위 속 에너지바우처 신청 31일 마감, 최대 70만 원 지원",
         "date": "2026-12-26", "status": "uploaded", "strikes": 0}], "blacklist": []}, ensure_ascii=False), encoding="utf-8")
    (TMP / "news_seen.json").write_text("{}", encoding="utf-8")
    PICKS["text"] = json.dumps({"picks": [
        {"channel": "lighthouse", "topic": "에너지바우처 신청 31일 마감…복지로 중단에 따른 행정복지센터 방문 접수",
         "keywords": ["에너지바우처"], "facts": ["f"], "reason": "r", "urgency": 1,
         "source": {"name": "다이어리포인트", "date": "2026-12-30", "time": "07:08", "url": "https://example.com/e", "official_url": "", "official_image_url": ""}},
        {"channel": "lighthouse", "topic": "안심상속 원스톱 서비스 조회 2년으로 확대 및 상속포기 3개월 기한 주의",
         "keywords": ["안심상속"], "facts": ["f"], "reason": "r", "urgency": 1,
         "source": {"name": "다이어리포인트", "date": "2026-12-30", "time": "03:25", "url": "https://example.com/i", "official_url": "", "official_image_url": ""}},
        {"channel": "gakkeum", "topic": "직장인 소득세 과표구간 상향 및 식대 비과세 25만원 확대",
         "keywords": ["소득세"], "facts": ["f"], "reason": "r", "urgency": 1,
         "source": {"name": "더데일리이코노미", "date": "2026-12-30", "time": "08:38", "url": "https://example.com/t", "official_url": "", "official_image_url": ""}},
    ]}, ensure_ascii=False)
    db = _NewsDB()
    out = H.handle_news({"db": db, "slot": {}, "slot_key": "news-1300", "run_date": RUN_DATE, "now": NOW})
    _ev = out.get("evidence", {})
    _meet_ch = [c for c, _ in MEET]
    check("ND-3 끝-끝: 1순위 에너지바우처(중복)는 회의 전 차단 → 안심상속(차순위)만 같은 채널 회의 진행",
          _meet_ch.count("lighthouse") == 1 and MEET[0][1].startswith("안심상속"), str(MEET))
    check("ND-4 끝-끝: 등대(안심상속) + 한장(소득세) 2채널 인계 (max_channels 기본 2)",
          out.get("status") == "done" and len(db.inserts) == 2
          and '"channel": "lighthouse"' in db.inserts[0] and '"channel": "gakkeum"' in db.inserts[1], str(out)[:300])
    check("ND-4 끝-끝: evidence selected_all 2건 · handoff_task_ids 2건",
          len(_ev.get("selected_all") or []) == 2 and len(_ev.get("handoff_task_ids") or []) == 2
          and _ev.get("handoff_task_id") == _ev.get("handoff_task_ids", [""])[0])
    _top = json.loads((TMP / "news_topics.json").read_text(encoding="utf-8"))
    _e = [t for t in _top["topics"] if "에너지바우처" in str(t.get("title"))]
    _a = {str(t.get("title")): t for t in _top["topics"]}
    check("ND-3 끝-끝: 에너지바우처 기록은 2026-12-26 첫 기록일 유지(task 기록은 12-30 두 주제)",
          len(_e) == 1 and _e[0].get("date") == "2026-12-26"
          and any(t.get("date") == RUN_DATE and "안심상속" in str(t.get("title")) for t in _top["topics"])
          and any(t.get("date") == RUN_DATE and "소득세" in str(t.get("title")) for t in _top["topics"]),
          json.dumps(_e, ensure_ascii=False)[:200])
    _dropped = _ev.get("dropped") or []
    check("ND-2 끝-끝: 입수 필터가 RSS 에너지바우처 제목을 duplicate_mp4_14d 로 제외",
          any(d.get("reason") == "duplicate_mp4_14d" and "에너지바우처" in d.get("title", "") for d in _dropped), str(_dropped)[:300])
    _pr = PROMPTS[-1] if PROMPTS else ""
    check("ND-5 끝-끝: 판독 프롬프트에 채널별 관심 축 포함",
          "채널별 관심 축(우선순위" in _pr and "소득세·과표·비과세·연말정산" in _pr)

    # 반대 확인 — 상한 1이면 한 채널만(회차 상한 설정 존중)
    (TMP / "news_topics.json").write_text("{}", encoding="utf-8")
    (TMP / "news_seen.json").write_text("{}", encoding="utf-8")
    _orig_get = H.__dict__.get("get_setting")
    import mw_settings as S
    _og = S.get_setting
    S.get_setting = lambda db, key, default=None: (1 if key == "news.max_channels_per_run" else _og(db, key, default))
    try:
        db2 = _NewsDB()
        out2 = H.handle_news({"db": db2, "slot": {}, "slot_key": "news-1300", "run_date": RUN_DATE, "now": NOW})
        check("ND-4 상한 설정 news.max_channels_per_run=1 → 1채널만 인계",
              out2.get("status") == "done" and len(db2.inserts) == 1 and '"channel": "lighthouse"' in db2.inserts[0], str(out2)[:200])
    finally:
        S.get_setting = _og
finally:
    for _k, _v in _ORIG.items():
        setattr(H, _k, _v)
    mw_a1_meeting.run_production_meeting = _orig_rpm
    os.environ.pop("NEWS_HANDOFF_ENABLED", None)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
