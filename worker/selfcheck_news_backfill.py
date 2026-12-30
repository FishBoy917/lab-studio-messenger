# -*- coding: utf-8 -*-
"""selfcheck_news_backfill.py — 18:30 비쇼핑 미달 보충(news_backfill) + 뉴스 일일 목표 가드 + 하루 전체 창(backfill) 자체 점검.

2026-12-26 정상 운영: 09/13/18시 뉴스 3회 + 18:30 미달 보충(newsbf-*)으로 비쇼핑 4채널(뉴스 3 + 눈깜빡)을
채널당 하루 2편으로 맞춘다. 진행 중([MUSE_NEWS] 대기 · muse-news · 직렬 큐 슬롯)도 미달 계산에 넣어 과다 보충 0.
DB·네트워크·외부패키지 없이 `python selfcheck_news_backfill.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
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
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_daily_target as DT  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="news_bf_"))
H.ROUTINE_DIR = TMP
H.STATE_DIR = TMP
_REAL_INSERT_REPLY = H.insert_reply
H.insert_reply = lambda *a, **k: None

# ================================================================ 1) _news_slot_window — newsbf-* 하루 전체 창
D = "2026-12-27"
w = H._news_slot_window("newsbf-20261227-lighthouse-1", D)
check("newsbf window 01:00~19:59", w is not None and w[0] == datetime(2026, 12, 27, 1, 0, 0, tzinfo=KST)
      and w[1] == datetime(2026, 12, 27, 19, 59, 59, tzinfo=KST), str(w))
w0 = H._news_slot_window("news-0900", D)
check("news-0900 window unchanged", w0 is not None and w0[0].hour == 1 and w0[1].hour == 8 and w0[1].minute == 59)
w1 = H._news_slot_window("news-1300", D)
check("news-1300 window unchanged", w1 is not None and w1[0].hour == 9 and w1[1].hour == 12)
check("unknown key window None", H._news_slot_window("something-else", D) is None)
check("NEWS_BACKFILL_PREFIX", H.NEWS_BACKFILL_PREFIX == "newsbf-")


# ================================================================ 2) handle_news_backfill — 미달분만 슬롯 등록
class BFDB:
    def __init__(self):
        self.inserts = []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if s.startswith("insert into public.schedule_plan"):
            self.inserts.append(sql)
        return []


NOW = datetime(2026, 12, 27, 18, 30, tzinfo=KST)
_ORIG_SF = DT.shortfall
DT.shortfall = lambda db, day, channels=None: {"lighthouse": 1, "vector": 0, "gakkeum": 1, "nyunkkambbak": 1}
db = BFDB()
res = H.handle_news_backfill({"db": db, "now": NOW, "run_date": D, "slot": {}, "slot_key": "news-backfill-1830"})
check("backfill done", res["status"] == "done", str(res)[:200])
check("backfill 3 slots", len(db.inserts) == 3, str(len(db.inserts)))
keys = [str(x) for x in (res["evidence"].get("created") or [])]
check("backfill created keys", keys == ["newsbf-20261227-lighthouse-1", "newsbf-20261227-gakkeum-1",
                                         "blinkbf-20261227-1"], str(keys))
s_lh = db.inserts[0]
check("newsbf lighthouse detail", '"only_channels": ["lighthouse"]' in s_lh and '"backfill": true' in s_lh
      and '"handler": "news"' in s_lh and '"channel": "lighthouse"' in s_lh, s_lh[:400])
check("newsbf category 뉴스", "'뉴스'" in s_lh)
check("newsbf once_date + stagger start", "'2026-12-27'::date" in s_lh and ", 1110, 1170, " in s_lh, s_lh[:300])
s_gk = db.inserts[1]
check("newsbf gakkeum start 1113", ", 1113, 1173, " in s_gk, s_gk[:200])
s_bl = db.inserts[2]
check("blinkbf produce guard", '"handler": "produce"' in s_bl and '"channel": "nyunkkambbak"' in s_bl
      and '"daily_target_guard": true' in s_bl and '"emergency": true' in s_bl and '"backfill": true' in s_bl,
      s_bl[:400])
check("blinkbf memo nonempty (needs_source 회피)", '"memo": "눈깜빡' in s_bl)
check("blinkbf category 제작", "'제작'" in s_bl)
check("blinkbf start 1116", ", 1116, 1176, " in s_bl, s_bl[:200])
check("backfill evidence need", res["evidence"].get("need", {}).get("nyunkkambbak") == 1)

# 미달 2편이면 2개 슬롯
DT.shortfall = lambda db, day, channels=None: {"lighthouse": 0, "vector": 2, "gakkeum": 0, "nyunkkambbak": 0}
db = BFDB()
res2 = H.handle_news_backfill({"db": db, "now": NOW, "run_date": D, "slot": {}, "slot_key": "news-backfill-1830"})
check("shortfall 2 -> 2 slots", res2["status"] == "done" and
      [str(x) for x in (res2["evidence"].get("created") or [])] ==
      ["newsbf-20261227-vector-1", "newsbf-20261227-vector-2"], str(res2.get("evidence", {}).get("created")))

# 미달 0 → skipped · insert 0
DT.shortfall = lambda db, day, channels=None: {"lighthouse": 0, "vector": 0, "gakkeum": 0, "nyunkkambbak": 0}
db = BFDB()
res3 = H.handle_news_backfill({"db": db, "now": NOW, "run_date": D, "slot": {}, "slot_key": "news-backfill-1830"})
check("no shortfall -> skipped", res3["status"] == "skipped" and len(db.inserts) == 0, str(res3)[:200])


# 집계 실패 → partial + transient (보충 안 함)
def _boom(db, day, channels=None):
    raise RuntimeError("HTTP 544")


DT.shortfall = _boom
res4 = H.handle_news_backfill({"db": BFDB(), "now": NOW, "run_date": D, "slot": {}, "slot_key": "news-backfill-1830"})
check("shortfall error -> partial transient", res4["status"] == "partial"
      and res4["evidence"].get("failure_class") == "transient", str(res4)[:200])
DT.shortfall = _ORIG_SF


# ================================================================ 3) handle_news — 일일 목표 가드 · only_channels · backfill(seen 무시)
class NewsDB:
    """실집계 모양 재현 — made(mp4_reviews)·slots(진행 중 1회성 슬롯)·tasks([MUSE_NEWS] 대기)를 응답한다.
    진행 중 슬롯 SQL 의 exclude_slot_key(p.slot_key <> '…') 를 실제로 반영해 ‘자기 슬롯 제외’를 재현한다."""

    def __init__(self, made=None, slots=None, tasks=None):
        self.made = made or []
        self.slots = slots or []
        self.tasks = tasks or []
        self.inserts = []
        self.task_id = "11111111-2222-3333-4444-555555555555"

    def q(self, sql):
        s = sql.strip()
        if "group by channel" in s and "from public.mp4_reviews" in s:
            return [{"rows": self.made}]
        if "from public.schedule_plan p" in s:
            import re as _re
            m = _re.search(r"p\.slot_key <> '([^']+)'", sql)
            excl = m.group(1) if m else ""
            return [{"rows": [x for x in self.slots
                               if str(x.get("slot_key")) != excl
                               and str(x.get("run_status") or "") in ("", "running", "retry")]}]
        if "from public.tasks" in s and "json_agg" in s:
            return [{"rows": self.tasks}]
        if s.startswith("select 1 from public.tasks"):
            return []
        if s.startswith("insert into public.tasks"):
            self.inserts.append(s)
            return [{"id": self.task_id}]
        if s.startswith("update public.tasks"):
            return []
        return []


PROMPTS = []
PICKS = {"text": ""}


def _fake_rss(url, timeout=20):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
    base = datetime(2026, 12, 27, 11, 0, tzinfo=KST) - timedelta(hours=1)   # news-1300 창(09:00~12:59) 안
    items = {
        "기초연금 when:2d": [{"title": "기초연금 인상 논의 본격화 - 테스트뉴스", "link": "https://news.google.com/rss/articles/bf-1",
                            "published": base, "summary": "", "source_url": ""}],
        "배달 수수료 when:2d": [{"title": "배달 수수료 개편 논의 본격화 - 테스트뉴스", "link": "https://news.google.com/rss/articles/bf-2",
                             "published": base, "summary": "", "source_url": ""}],
        "생활경제 when:2d": [{"title": "생활 물가 인상 발표 - 테스트뉴스", "link": "https://news.google.com/rss/articles/bf-3",
                            "published": base, "summary": "", "source_url": ""}],
    }
    return items.get(q, [])


def _fake_llm(persona, prompt, key=None, max_tokens=None):
    PROMPTS.append(prompt)
    return PICKS["text"], "mock:llm"


def _fake_traffic(db, cand, conf, now, mentions=0):
    return {"passed": True, "official_source": "", "article_url": "https://example.com/a",
            "source_name": "테스트뉴스", "source_date": "2026-12-27", "needs_infographic": False}


def _fake_meeting(db, job, conf, *a, **k):
    return {"result": "pass", "model": "mock", "reasons": []}


import mw_a1_meeting  # noqa: E402

mw_a1_meeting.run_production_meeting = _fake_meeting
H._rss_items = _fake_rss
H._llm = _fake_llm
H._news_traffic = _fake_traffic
H._decode_gnews_url = lambda link, timeout=15: ""
H._news_article_text = lambda url, timeout=15: ""
os.environ["NEWS_HANDOFF_ENABLED"] = "1"

PICKS["text"] = json.dumps({"picks": [
    {"channel": "lighthouse", "topic": "기초연금 인상 논의", "keywords": ["기초연금", "인상"],
     "facts": ["기초연금 인상 논의가 시작됐다."], "reason": "r", "urgency": 1,
     "source": {"name": "테스트뉴스", "date": "2026-12-27", "time": "11:00", "url": "https://example.com/a",
                "official_url": "", "official_image_url": ""}},
    {"channel": "vector", "topic": "배달 수수료 개편 논의", "keywords": ["배달", "수수료"],
     "facts": ["배달 수수료 개편 논의가 시작됐다."], "reason": "r", "urgency": 1,
     "source": {"name": "테스트뉴스", "date": "2026-12-27", "time": "11:00", "url": "https://example.com/b",
                "official_url": "", "official_image_url": ""}},
    {"channel": "gakkeum", "topic": "생활 물가 인상 발표", "keywords": ["물가", "인상"],
     "facts": ["생활 물가가 인상됐다."], "reason": "r", "urgency": 1,
     "source": {"name": "테스트뉴스", "date": "2026-12-27", "time": "11:00", "url": "https://example.com/c",
                "official_url": "", "official_image_url": ""}},
]}, ensure_ascii=False)


def _ctx(now, slot_key, detail=None):
    return {"db": None, "slot": {"detail": detail or {}}, "slot_key": slot_key,
            "run_date": now.date().isoformat(), "now": now}


# 3-A) 일일 목표 가드 — lighthouse 이미 2편(목표 달성) → 후보에서 제외되고 vector 가 뽑힌다
NEWSDB = NewsDB(made=[{"channel": "lighthouse", "n": 2}])
ctx = _ctx(datetime(2026, 12, 27, 13, 0, tzinfo=KST), "news-1300")
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
ins = NEWSDB.inserts[0] if NEWSDB.inserts else ""
_insall = "\n".join(NEWSDB.inserts)
# 2026-12-30 ND-4: 첫 통과에서 멈추지 않고 회차당 최대 2채널(채널별 1건) 인계 — lighthouse(목표 달성) 제외 → vector·gakkeum
check("guard: lighthouse(2/2) skipped -> vector·gakkeum 2채널 인계(ND-4)", r["status"] == "done" and len(NEWSDB.inserts) == 2
      and '"channel": "vector"' in ins and '"channel": "gakkeum"' in _insall
      and '"channel": "lighthouse"' not in _insall, str(r)[:200])

# 3-B) only_channels — backfill 슬롯은 지정한 채널 1개만
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 2026-12-30 ND-4: 3-A 가 gakkeum 도 인계해 queued 로 남김 → 비우기
NEWSDB = NewsDB(made=[])
ctx = _ctx(datetime(2026, 12, 27, 18, 30, tzinfo=KST), "newsbf-20261227-gakkeum-1",
           {"only_channels": ["gakkeum"], "backfill": True, "channel": "gakkeum"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
ins = NEWSDB.inserts[0] if NEWSDB.inserts else ""
check("only_channels -> gakkeum only", r["status"] == "done" and len(NEWSDB.inserts) == 1
      and '"channel": "gakkeum"' in ins, str(r)[:200])
check("backfill window = 하루 전체(11:00 기사 채택)", r["status"] == "done")

# 3-C) seen 무시는 backfill 에서만 — 같은 기사를 seen 에 넣어 두면 일반 뉴스 회차는 건너뛴다
seen_keys = {}
for _i in (1, 2, 3):
    seen_keys[H._hash(f"https://news.google.com/rss/articles/bf-{_i}")] = "2026-12-27"
(TMP / "news_seen.json").write_text(json.dumps(seen_keys, ensure_ascii=False), encoding="utf-8")
NEWSDB = NewsDB(made=[])
ctx = _ctx(datetime(2026, 12, 27, 13, 0, tzinfo=KST), "news-1300")
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("normal slot: seen items skipped", r["status"] == "skipped" and len(NEWSDB.inserts) == 0, str(r)[:200])
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 2026-12-28 GAP-3: 앞 시험(3-A·3-B)이 queued 로 남긴 주제 기록 비우기
NEWSDB = NewsDB(made=[])
ctx = _ctx(datetime(2026, 12, 27, 18, 30, tzinfo=KST), "newsbf-20261227-gakkeum-1",
           {"only_channels": ["gakkeum"], "backfill": True, "channel": "gakkeum"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("backfill: seen ignored -> re-read", r["status"] == "done" and len(NEWSDB.inserts) == 1, str(r)[:200])

# 3-D) 목표 다 찬 채널만 남으면 후보 0 → 인계 0(skipped)
NEWSDB = NewsDB(made=[{"channel": "lighthouse", "n": 2}, {"channel": "vector", "n": 2}, {"channel": "gakkeum", "n": 2}])
ctx = _ctx(datetime(2026, 12, 27, 13, 0, tzinfo=KST), "news-1300")
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("all channels at target -> no handoff", r["status"] == "skipped" and len(NEWSDB.inserts) == 0, str(r)[:200])

# 3-E) 집계 실패 시 가드 없이 기존 동작(가드 예외를 삼킨다)
class BadMade(NewsDB):
    def q(self, sql):
        if "group by channel" in sql:
            raise RuntimeError("HTTP 544")
        return super().q(sql)


NEWSDB = BadMade(made=[])
(TMP / "news_seen.json").write_text("{}", encoding="utf-8")   # 앞 시험의 seen 비우기
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 2026-12-30 ND-4: 앞 시험의 queued 주제 기록 비우기
ctx = _ctx(datetime(2026, 12, 27, 13, 0, tzinfo=KST), "news-1300")
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
# 2026-12-30 ND-4: 가드 없이 판독 3채널 후보 → 회차 상한 2채널(lighthouse·vector) 인계
check("guard error -> proceed without guard (상한 2채널)", r["status"] == "done" and len(NEWSDB.inserts) == 2
      and '"channel": "lighthouse"' in NEWSDB.inserts[0] and '"channel": "vector"' in NEWSDB.inserts[1], str(r)[:200])

# 3-F) 연결 — HANDLERS 등록
check("HANDLERS news_backfill", H.HANDLERS.get("news_backfill") is H.handle_news_backfill)

# 3-G) 실집계 — 오늘 1편 + 보충 슬롯(newsbf-…-vector-1)이 지금 running: 자기 슬롯을 빼고 세면 미달 1 → 인계 1 (뮤즈 필수 1)
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 앞 시험이 남긴 7일 주제 중복 기록 비우기
SELF_SLOT = "newsbf-20261227-vector-1"
NEWSDB = NewsDB(made=[{"channel": "vector", "n": 1}],
                slots=[{"slot_key": SELF_SLOT, "detail": {"channel": "vector"}, "run_status": "running"}])
ctx = _ctx(datetime(2026, 12, 27, 18, 30, tzinfo=KST), SELF_SLOT,
           {"only_channels": ["vector"], "backfill": True, "channel": "vector"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("3-G made1 + own newsbf slot -> handoff 1", r["status"] == "done" and len(NEWSDB.inserts) == 1
      and '"channel": "vector"' in NEWSDB.inserts[0], str(r)[:200])

# 3-H) 오늘 0편 + 보충 슬롯 2개(자기 running + 동생 ''): 자기 제외 → 진행 중 1 → 미달 1 → 인계 1
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 2026-12-28 GAP-3: 3-G 가 queued 로 남긴 vector 주제 기록 비우기
NEWSDB = NewsDB(made=[],
                slots=[{"slot_key": SELF_SLOT, "detail": {"channel": "vector"}, "run_status": "running"},
                       {"slot_key": "newsbf-20261227-vector-2", "detail": {"channel": "vector"}, "run_status": ""}])
ctx = _ctx(datetime(2026, 12, 27, 18, 30, tzinfo=KST), SELF_SLOT,
           {"only_channels": ["vector"], "backfill": True, "channel": "vector"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("3-H made0 + newsbf2 -> handoff 1 at slot1", r["status"] == "done" and len(NEWSDB.inserts) == 1, str(r)[:200])

# 3-I) 두 번째 슬롯: 동생 슬롯(뒷편)은 running·자기 제외 · 첫 슬롯의 [MUSE_NEWS] task 대기(1) 가 진행 중 → 미달 1 → 인계 1
(TMP / "news_topics.json").write_text("{}", encoding="utf-8")   # 2026-12-28 GAP-3: 3-H 가 queued 로 남긴 vector 주제 기록 비우기
NEWSDB = NewsDB(made=[],
                slots=[{"slot_key": SELF_SLOT, "detail": {"channel": "vector"}, "run_status": "done"},
                       {"slot_key": "newsbf-20261227-vector-2", "detail": {"channel": "vector"}, "run_status": "running"}],
                tasks=[{"description": "[MUSE_NEWS]\n" + json.dumps({"channel": "vector"})}])
ctx = _ctx(datetime(2026, 12, 27, 18, 33, tzinfo=KST), "newsbf-20261227-vector-2",
           {"only_channels": ["vector"], "backfill": True, "channel": "vector"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("3-I slot2: task pending(1) counts inflight -> handoff 1", r["status"] == "done"
      and len(NEWSDB.inserts) == 1, str(r)[:200])

# 3-J) 이미 2편(목표 달성) + 자기 슬롯 → 미달 0 → 인계 0
NEWSDB = NewsDB(made=[{"channel": "vector", "n": 2}],
                slots=[{"slot_key": SELF_SLOT, "detail": {"channel": "vector"}, "run_status": "running"}])
ctx = _ctx(datetime(2026, 12, 27, 18, 30, tzinfo=KST), SELF_SLOT,
           {"only_channels": ["vector"], "backfill": True, "channel": "vector"})
ctx["db"] = NEWSDB
r = H.handle_news(ctx)
check("3-J made2 -> no handoff", r["status"] == "skipped" and len(NEWSDB.inserts) == 0, str(r)[:200])

# 3-K) [MUSE_NEWS] task 와 muse-news-* 슬롯 이중 계상 — 결과 등록 때 task 가 completed 로 바뀐다(동시에 안 남는다)
import inspect as _inspect
import mw_news_handoff as NH
_src = _inspect.getsource(NH._complete_news_task)
check("task completed at registration (no double count)",
      "status = 'completed'" in _src and "status in ('pending','in_progress')" in _src)

H.insert_reply = _REAL_INSERT_REPLY

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
