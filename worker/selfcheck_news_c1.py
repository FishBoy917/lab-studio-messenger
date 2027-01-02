# -*- coding: utf-8 -*-
"""selfcheck_news_c1.py — 2027-01-02 C-1 자체점검: 뉴스 슬롯 1:1 고정(detail.channel) + issue_only 게이트 + 월요일 중대 이슈 예외.

DB·네트워크·LLM 없음(_rss_items·_llm·_news_traffic·run_production_meeting 스텁).
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 정적 — NEWS_SLOT_CHANNELS(gakkeum·vector·lighthouse) · handle_news 가 detail.channel·issue_only 를 읽고
           슬롯 채널 외 수집·판독을 버리며 max_channels=1 · 월요일 프롬프트 1줄 · 잘못된 채널은 ValueError(오류)
  B 슬롯 채널 1:1 — news-0900(오늘의 한 장) 회차에 3채널 후보·판독이 있어도 그 채널 1건만 인계(RSS 도 그 그룹만 요청)
  C issue_only — 통과 0건이면 skipped(정상 스킵) · note '이슈 없음' · 알림(insert_reply) 0(무음) · 오류 상태 아님
  D 잘못된 detail.channel(오타) → ValueError(failed 로 남김 — skipped 위장 금지)
  E 월요일 예외 — urgency==1 + 공식 출처(official_url http) 만 통과 · 나머지는 후보만 기록(deferred_monday) · 인계 0 · skipped
  F 월요일 통과 — urgency==1 + official_url 있으면 정상 인계(done)
  G deferred_monday 기록 — (topic_hash, channel) dedup(3슬롯 중복 기록 0) · 중복 대조(_news_duplicate)에서 제외(만료)
  H 프롬프트 — 월요일에만 중대 이슈 urgency 1줄 추가(다른 요일 0)
"""
import json
import os
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

try:  # cp949 콘솔·파이프에서도 로그의 '—' 문자로 깨지지 않게 UTF-8 로 출력
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_routine_handlers as H  # noqa: E402
from mw_core import KST  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="news_c1_"))
H.ROUTINE_DIR = TMP
H.STATE_DIR = TMP

# ====================================================================== A. 정적
src = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
check("A1 NEWS_SLOT_CHANNELS = (gakkeum, vector, lighthouse)", H.NEWS_SLOT_CHANNELS == ("gakkeum", "vector", "lighthouse"),
      str(H.NEWS_SLOT_CHANNELS))
check("A2 handle_news — detail.channel·issue_only 를 읽는다",
      'slot_channel = str(_slot_detail.get("channel") or "").strip().lower()' in src
      and 'issue_only = bool(_slot_detail.get("issue_only"))' in src)
check("A3 잘못된 채널 → ValueError(오류) · skipped 로 위장하지 않는다",
      "if slot_channel and slot_channel not in NEWS_SLOT_CHANNELS:" in src
      and 'raise ValueError(f"뉴스 슬롯 detail.channel 설정 오류' in src)
check("A4 슬롯 채널 1:1 — 수집 그룹 필터 · 판독 채널 필터 · max_channels = 1",
      "if slot_channel and NEWS_GROUP_CHANNEL.get(group) != slot_channel:" in src
      and 'parsed = [p for p in parsed if p.get("channel") == slot_channel]' in src
      and "if slot_channel:\n        max_channels = 1" in src)
check("A5 월요일 헬퍼 — _news_monday_urgent_ok(urgency==1 + 공식 출처) · _news_record_deferred_monday",
      "def _news_monday_urgent_ok(" in src and "def _news_record_deferred_monday(" in src
      and "NEWS_DEFERRED_MONDAY" in src and H.NEWS_DEFERRED_MONDAY == "deferred_monday")

# ====================================================================== 공용 스텁
class NewsDB:
    def __init__(self):
        self.inserts = []
        self.sqls = []
        self.task_id = "11111111-2222-3333-4444-555555555555"

    def q(self, sql):
        s = sql.strip()
        self.sqls.append(sql)
        if s.startswith("select 1 from public.tasks"):
            return []
        if s.startswith("insert into public.tasks"):
            self.inserts.append(s)
            return [{"id": self.task_id}]
        return []


RSS_CALLS = []
PROMPTS = []
PICKS = {"text": ""}
REPLIES = []


def _fake_rss(url, timeout=20):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
    RSS_CALLS.append(q)
    for group, gq in H.NEWS_QUERIES:
        if gq != q:
            continue
        if group == "등대지기":
            return [{"title": "기초연금 인상 논의 본격화 - 테스트뉴스", "link": "https://news.google.com/rss/articles/c1-lh",
                     "published": BASE_DT, "summary": "", "source_url": ""}]
        if group == "벡터":
            return [{"title": "배달 수수료 개편 논의 본격화 - 테스트뉴스", "link": "https://news.google.com/rss/articles/c1-vt",
                     "published": BASE_DT, "summary": "", "source_url": ""}]
        return [{"title": "생활 물가 인상 발표 - 테스트뉴스", "link": "https://news.google.com/rss/articles/c1-gk",
                 "published": BASE_DT, "summary": "", "source_url": ""}]
    return []


def _fake_llm(persona, prompt, key=None, max_tokens=None):
    PROMPTS.append(prompt)
    return PICKS["text"], "mock:llm"


TRAFFIC = {"ok": True}


def _fake_traffic(db, cand, conf, now, mentions=0):
    if not TRAFFIC["ok"]:
        return {"passed": False, "reason": "mock_traffic_low", "channel": cand.get("channel")}
    return {"passed": True, "official_source": "", "article_url": "https://example.com/a",
            "source_name": "테스트뉴스", "source_date": now.date().isoformat(), "needs_infographic": False}


def _fake_meeting(db, job, conf, *a, **k):
    return {"result": "pass", "model": "mock", "reasons": []}


import mw_a1_meeting  # noqa: E402
import mw_daily_target as DT  # noqa: E402

_orig = (H._rss_items, H._llm, H._news_traffic, H._decode_gnews_url, H._news_article_text,
         H.insert_reply, mw_a1_meeting.run_production_meeting, DT.shortfall_channels, H._news_judge_call)


def fake_judge(persona, prompt, mark_key):
    PROMPTS.append(prompt)
    return PICKS["text"], "mock:llm"


H._rss_items = _fake_rss
H._llm = _fake_llm
H._news_judge_call = fake_judge
H._news_traffic = _fake_traffic
H._decode_gnews_url = lambda link, timeout=15: ""
H._news_article_text = lambda url, timeout=15: ""
H.insert_reply = lambda *a, **k: REPLIES.append((a, k))
mw_a1_meeting.run_production_meeting = _fake_meeting
DT.shortfall_channels = lambda db, day, channels=None, exclude_slot_key="": list(channels or ())
os.environ["NEWS_HANDOFF_ENABLED"] = "1"

BASE_DT = datetime(2027, 1, 3, 7, 0, tzinfo=KST)   # news-0900 창(01:00~08:59:59) 안


def _reset():
    for name in ("news_topics.json", "news_seen.json", "news_last_run.json"):
        try:
            (TMP / name).unlink()
        except FileNotFoundError:
            pass
    RSS_CALLS.clear(); PROMPTS.clear(); REPLIES.clear()
    TRAFFIC["ok"] = True


def _pick(channel, topic, urgency=1, official="", url="https://example.com/a", kw=None, facts=None):
    return {"channel": channel, "topic": topic, "keywords": kw or ["키워드", "테스트"],
            "facts": facts or ["테스트 사실이다."], "reason": "r", "urgency": urgency,
            "source": {"name": "테스트뉴스", "date": "2027-01-03", "time": "07:00", "url": url,
                       "official_url": official, "official_image_url": ""}}


def _picks(*picks):
    return json.dumps({"picks": list(picks)}, ensure_ascii=False)


def _ctx(now, slot_key, detail):
    return {"db": NewsDB(), "slot": {"detail": detail}, "slot_key": slot_key,
            "run_date": now.date().isoformat(), "now": now}


NOW_SUN = datetime(2027, 1, 3, 9, 0, tzinfo=KST)     # 일요일
NOW_MON = datetime(2027, 1, 4, 13, 0, tzinfo=KST)    # 월요일

try:
    # ================================================================== B. 슬롯 채널 1:1 (news-0900 · 오늘의 한 장 · issue_only)
    _reset()
    PICKS["text"] = _picks(_pick("lighthouse", "기초연금 인상 논의"),
                           _pick("vector", "배달 수수료 개편 논의"),
                           _pick("gakkeum", "생활 물가 인상 발표"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakkeum", "issue_only": True})
    r = H.handle_news(ctx)
    ins = "\n".join(ctx["db"].inserts)
    gk_queries = [q for g, q in H.NEWS_QUERIES if g == "오늘의 한 장"]
    other_queries = [q for g, q in H.NEWS_QUERIES if g != "오늘의 한 장"]
    check("B1 news-0900(오늘의 한 장) — 판독 3채널이어도 gakkeum 1건만 인계(done · insert 1)",
          r["status"] == "done" and len(ctx["db"].inserts) == 1 and '"channel": "gakkeum"' in ins
          and '"channel": "lighthouse"' not in ins and '"channel": "vector"' not in ins, str(r)[:240])
    check("B2 슬롯 채널 외 RSS 그룹은 요청하지 않는다(수집 단계 필터)",
          all(q in gk_queries for q in RSS_CALLS) and bool(RSS_CALLS)
          and not any(q in other_queries for q in RSS_CALLS), str(RSS_CALLS[:4]))
    check("B3 evidence.slot_channel·issue_only 기록", r["evidence"].get("slot_channel") == "gakkeum"
          and r["evidence"].get("issue_only") is True, str(r["evidence"].get("slot_channel")))

    # 진행 중(queued) 주제와 중복이면 인계 0 — max_channels=1 로 다른 채널로 새지 않는다
    _reset()
    PICKS["text"] = _picks(_pick("lighthouse", "기초연금 인상 논의"),
                           _pick("vector", "배달 수수료 개편 논의"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakkeum", "issue_only": True})
    r = H.handle_news(ctx)
    check("B4 슬롯 채널 판독 0건 → 다른 채널로 대체 인계 0 · skipped", len(ctx["db"].inserts) == 0
          and r["status"] == "skipped", str(r)[:240])

    # ================================================================== C. issue_only — 통과 0건 무음 skipped
    _reset()
    TRAFFIC["ok"] = False      # 트래픽 게이트 차단 → 통과 0
    PICKS["text"] = _picks(_pick("gakkeum", "생활 물가 인상 발표"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakkeum", "issue_only": True})
    r = H.handle_news(ctx)
    check("C1 issue_only 통과 0건 → skipped · note '이슈 없음' · 인계 0",
          r["status"] == "skipped" and "이슈 없음" in r["note"] and len(ctx["db"].inserts) == 0,
          str(r.get("note"))[:200])
    check("C2 issue_only skipped 는 무음 — 알림(insert_reply) 0", REPLIES == [], str(REPLIES[:1]))

    # issue_only 가 아니면 기존처럼 후보 알림을 남긴다(회귀)
    _reset()
    TRAFFIC["ok"] = False
    PICKS["text"] = _picks(_pick("gakkeum", "생활 물가 인상 발표"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakkeum"})
    r = H.handle_news(ctx)
    check("C3 issue_only 없음 → 통과 0건이어도 기존대로 후보 알림 1건(회귀)", r["status"] == "skipped"
          and len(REPLIES) == 1, str(len(REPLIES)))

    # ================================================================== D. 잘못된 채널 → ValueError
    _reset()
    PICKS["text"] = _picks(_pick("gakkeum", "생활 물가 인상 발표"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakeum", "issue_only": True})
    raised = ""
    try:
        H.handle_news(ctx)
    except ValueError as e:
        raised = str(e)
    except Exception as e:  # noqa: BLE001
        raised = "OTHER:" + repr(e)
    check("D1 detail.channel 오타('gakeum') → ValueError(failed) · skipped 아님", "설정 오류" in raised
          and "gakeum" in raised, raised[:160])

    # ================================================================== E. 월요일 예외 — 중대 이슈 아님
    _reset()
    BASE_DT = datetime(2027, 1, 4, 11, 0, tzinfo=KST)
    PICKS["text"] = _picks(_pick("vector", "배달 수수료 개편 논의", urgency=2, official="https://www.molit.go.kr/a"))
    ctx = _ctx(NOW_MON, "news-1300", {"channel": "vector", "issue_only": True})
    r = H.handle_news(ctx)
    topics = json.loads((TMP / "news_topics.json").read_text(encoding="utf-8"))
    deferred = [t for t in topics.get("topics") or [] if t.get("status") == "deferred_monday"]
    check("E1 월요일 urgency==2 후보만 → skipped · note '월요일 — 중대 이슈 없음 · 후보만 기록' · 인계 0",
          r["status"] == "skipped" and "월요일 — 중대 이슈 없음 · 후보만 기록" in r["note"]
          and len(ctx["db"].inserts) == 0, str(r.get("note"))[:200])
    check("E2 후보는 news_topics 에 deferred_monday 로 기록(1건) · evidence.deferred_monday",
          len(deferred) == 1 and deferred[0].get("channel") == "vector"
          and len(r["evidence"].get("deferred_monday") or []) == 1, str(deferred)[:200])

    # E3 — urgency==1 인데 공식 출처(official_url) 없음 → 통과 못 함(인플레이션 방지 · 뮤즈 4)
    _reset()
    PICKS["text"] = _picks(_pick("vector", "배달 수수료 개편 논의", urgency=1, official=""))
    ctx = _ctx(NOW_MON, "news-1300", {"channel": "vector", "issue_only": True})
    r = H.handle_news(ctx)
    check("E3 월요일 urgency==1 이어도 official_url 없으면 defer · 인계 0 · skipped",
          r["status"] == "skipped" and len(ctx["db"].inserts) == 0 and "월요일" in r["note"], str(r)[:200])

    # ================================================================== F. 월요일 통과 — urgency==1 + 공식 출처
    _reset()
    PICKS["text"] = _picks(_pick("vector", "배달 수수료 개편 논의", urgency=1, official="https://www.molit.go.kr/a"))
    ctx = _ctx(NOW_MON, "news-1300", {"channel": "vector", "issue_only": True})
    r = H.handle_news(ctx)
    check("F1 월요일 urgency==1 + official_url → 정상 인계(done · insert 1)",
          r["status"] == "done" and len(ctx["db"].inserts) == 1
          and '"channel": "vector"' in ctx["db"].inserts[0], str(r)[:200])

    # ================================================================== G. deferred_monday dedup · 만료
    st = {"version": 1, "topics": [], "blacklist": []}
    a = H._news_record_deferred_monday(st, "생활 물가 인상 발표", "gakkeum", "2027-01-04")
    b = H._news_record_deferred_monday(st, "생활 물가 인상 발표", "gakkeum", "2027-01-04")
    c = H._news_record_deferred_monday(st, "생활 물가 인상 발표", "vector", "2027-01-04")
    check("G1 (topic_hash, channel) dedup — 같은 채널·같은 주제 두 번 기록해도 1건 · 다른 채널은 따로",
          a is True and b is False and c is True and len(st["topics"]) == 2
          and all(t.get("topic_hash") for t in st["topics"]), str(st["topics"])[:200])
    check("G2 deferred_monday 는 활성 상태가 아니다(자동 제작 대상 0 · 화요일 재평가 없음)",
          "deferred_monday" not in H.NEWS_TOPIC_ACTIVE_STATUSES
          and H._news_queued_duplicate(st, "생활 물가 인상 발표", "gakkeum") is None)
    check("G3 deferred_monday 후보는 입수 중복 대조에서도 제외(만료 — 다음 날 새 기사로 다시 볼 수 있다)",
          H._news_duplicate(st, "생활 물가 인상 발표", "gakkeum") is None)

    # ================================================================== H. 월요일 프롬프트 1줄
    _reset()
    PICKS["text"] = _picks(_pick("vector", "배달 수수료 개편 논의", urgency=1, official="https://www.molit.go.kr/a"))
    ctx = _ctx(NOW_MON, "news-1300", {"channel": "vector", "issue_only": True})
    H.handle_news(ctx)
    mon_prompt = PROMPTS[-1] if PROMPTS else ""
    _reset()
    BASE_DT = datetime(2027, 1, 3, 7, 0, tzinfo=KST)
    PICKS["text"] = _picks(_pick("gakkeum", "생활 물가 인상 발표"))
    ctx = _ctx(NOW_SUN, "news-0900", {"channel": "gakkeum", "issue_only": True})
    H.handle_news(ctx)
    sun_prompt = PROMPTS[-1] if PROMPTS else ""
    check("H1 월요일 판독 프롬프트에 '중대 이슈(전 국민 대상 제도 변경·재난·급변)만 · urgency 1' 1줄 포함",
          "월요일 제작은 중대 이슈" in mon_prompt and "urgency 1" in mon_prompt, mon_prompt[-200:])
    check("H2 다른 요일 프롬프트에는 그 줄 없음", "월요일 제작은 중대 이슈" not in sun_prompt)
finally:
    (H._rss_items, H._llm, H._news_traffic, H._decode_gnews_url, H._news_article_text,
     H.insert_reply, mw_a1_meeting.run_production_meeting, DT.shortfall_channels, H._news_judge_call) = _orig

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(CHECKED), len(CHECKED)))
sys.exit(0)

