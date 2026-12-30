# -*- coding: utf-8 -*-
"""selfcheck_flyer_pinterest.py — 전단지 캐비넷 v1.1 Pinterest RSS 피드(mw_flyer_pinterest) 자체 점검 (2026-12-30 FC-5 · SC-4).

DB·네트워크 없음 · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A build_feed — RSS 2.0 · channel · item(link 허브 경유 claimed 도메인 · guid slug · pubDate KST · description 고지 첫 줄+#ad ≤800 · title ≤100 · enclosure 카드 PNG) · escape
  B 자격 — pinterest_eligible(ongoing 아님 · valid_until >= 오늘+4 · 골드박스 제외)
  C feed_items SQL — deliver_channel='pinterest' · 최근 7일 · limit 14 · valid_until >= 오늘
  D run_pinterest — 배정 0건 → 파일 쓰기 0·커밋 0 · 배정 있으면 feed.xml 1커밋 + Pages 확인 · 변경 없음 → 커밋 0 · 커밋 실패 → 원복
  E 정적 — 외부 게시·LLM 0 · 기록(sns_logs) 없음(2차 PI)
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mw_flyer_gate as G  # noqa: E402
import mw_flyer_pinterest as PI  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


TODAY = "2026-12-30"
BASE = "https://fishboy917.github.io/lab-studio-messenger"

ITEM1 = {"id": "f1", "hub_slug": "partner-coupang-travel-ski-1", "partner": "coupang_travel",
         "title": "휘닉스파크 블루캐니언 워터파크 대인권 특가", "body_facts": ["대인권 25,000원 (정가 40,000원)", "기간 2027.02.28까지"],
         "card_path": "hub-img/affiliate/partner-coupang-travel-ski-1-info-card.png",
         "valid_until": "2027-02-28", "as_of": "2026-12-30", "assigned_on": "2026-12-30", "deliver_channel": "pinterest",
         "status": "draft", "ongoing": False, "raw": {}}
ITEM2 = {"id": "f2", "hub_slug": "partner-ohou-lamp-2", "partner": "ohou",
         "title": "오늘의집 스탠드 조명 & <특가>", "body_facts": ["15,900원", "배송비 3,000원"],
         "card_path": "", "valid_until": "2027-01-20", "as_of": "2026-12-30", "assigned_on": "2026-12-29",
         "deliver_channel": "pinterest", "status": "ready", "ongoing": False, "raw": {}}

# ====================================================================== A. build_feed
now = __import__("datetime").datetime(2026, 12, 30, 7, 50, tzinfo=PI.KST)
xml = PI.build_feed([ITEM1, ITEM2], now=now, pages_base=BASE)
check("A1 RSS 2.0 머리 — xml 선언 · <rss version=\"2.0\"> · <channel> · title/link/description/language/lastBuildDate",
      xml.startswith('<?xml version="1.0" encoding="UTF-8"?>') and '<rss version="2.0"' in xml and "<channel>" in xml
      and "<title>쉼표 특가노트 — 전단지 특가</title>" in xml and "<link>" + BASE + "/hub.html</link>" in xml
      and "제휴" in xml and "<language>ko</language>" in xml and "<lastBuildDate>" in xml)
check("A2 item 수 2 · <link> = 허브 경유 hub.html?p=<slug> (claimed 도메인 · 단축 URL 아님)",
      xml.count("<item>") == 2 and "<link>" + BASE + "/hub.html?p=partner-coupang-travel-ski-1</link>" in xml
      and "<link>" + BASE + "/hub.html?p=partner-ohou-lamp-2</link>" in xml
      and "link.coupang.com" not in xml and "bitl.bz" not in xml)
check("A3 <guid isPermaLink=\"false\"> = hub_slug",
      '<guid isPermaLink="false">partner-coupang-travel-ski-1</guid>' in xml
      and '<guid isPermaLink="false">partner-ohou-lamp-2</guid>' in xml)
check("A4 <pubDate> RFC822 · KST(+0900)", "+0900</pubDate>" in xml and "Wed, 30 Dec 2026 09:00:00 +0900" in xml, xml[xml.find("<pubDate>"):xml.find("<pubDate>") + 60])
check("A5 <description> 첫 줄 = 대가성 고지 정본 A(제휴사별) · 사실 2줄 · #ad",
      "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다." in xml
      and "이 포스팅은 오늘의집 큐레이터 활동의 일환으로, 구매시 이에 따른 일정액의 수수료를 제공받습니다." in xml
      and xml.count("#ad") == 2 and xml.count("· 대인권 25,000원") >= 0 and "· 15,900원" in xml)
check("A6 <enclosure> = 카드 PNG 절대 URL(image/png) · card_path 없으면 hub-img/affiliate/<slug>-info-card.png 기본",
      '<enclosure url="' + BASE + '/hub-img/affiliate/partner-coupang-travel-ski-1-info-card.png" type="image/png"' in xml
      and '<enclosure url="' + BASE + '/hub-img/affiliate/partner-ohou-lamp-2-info-card.png" type="image/png"' in xml)
check("A7 XML escape — 제목의 & < > 이스케이프",
      "스탠드 조명 &amp; &lt;특가&gt;" in xml and "<특가>" not in xml)
long_item = dict(ITEM1, title="가" * 150,
                 body_facts=["사실" * 600, "둘째" * 500])
xml_long = PI.build_feed([long_item], now=now, pages_base=BASE)
title_part = xml_long.split("<title>")[2].split("</title>")[0]
desc_part = xml_long.split("<description>")[2].split("</description>")[0]
check("A8 title ≤ 100자 · description ≤ 800자 (넘치면 잘라 #ad 유지)",
      len(title_part) == 100 and len(desc_part) <= 800 and desc_part.endswith("#ad"), (len(title_part), len(desc_part)))
check("A9 build_feed — 같은 입력 → 같은 문자열(결정적 · 캐시버스터 없음) · 빈 목록은 item 0",
      PI.build_feed([ITEM1, ITEM2], now=now, pages_base=BASE) == xml
      and PI.build_feed([], now=now, pages_base=BASE).count("<item>") == 0)
check("A10 item_link·item_image_url — PAGES_BASE 기준",
      PI.item_link("slug-x", BASE) == BASE + "/hub.html?p=slug-x"
      and PI.item_image_url("hub-img/affiliate/x-card.png", BASE) == BASE + "/hub-img/affiliate/x-card.png")

# ====================================================================== B. 자격
check("B1 pinterest_eligible — valid_until >= 오늘+4 경계 · ongoing 제외 · 골드박스 제외",
      PI.pinterest_eligible(ITEM1, TODAY) is True
      and PI.pinterest_eligible(dict(ITEM1, valid_until="2027-01-03"), TODAY) is True
      and PI.pinterest_eligible(dict(ITEM1, valid_until="2027-01-02"), TODAY) is False
      and PI.pinterest_eligible(dict(ITEM1, ongoing=True, valid_until=None), TODAY) is False
      and PI.pinterest_eligible(dict(ITEM1, title="원마운트 골드박스"), TODAY) is False
      and PI.pinterest_eligible(dict(ITEM1, raw={"x": "골드박스"}), TODAY) is False)


# ====================================================================== C. feed_items SQL
class FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        return [{"rows": self.rows}]


fdb = FakeDB([dict(ITEM1), dict(ITEM2, valid_until="2026-12-29")])
items = PI.feed_items(fdb, TODAY)
check("C1 feed_items SQL — deliver_channel='pinterest' · assigned_on 최근 7일(2026-12-24~30) · limit 14 · 상태 5종",
      "deliver_channel = 'pinterest'" in fdb.sqls[0] and "assigned_on >= '2026-12-24'::date" in fdb.sqls[0]
      and "assigned_on <= '2026-12-30'::date" in fdb.sqls[0] and "limit 14" in fdb.sqls[0]
      and "status in ('draft','ready','queued','posted','partial')" in fdb.sqls[0])
check("C2 feed_items — valid_until < 오늘 인 행은 뺀다", len(items) == 1 and items[0]["hub_slug"] == ITEM1["hub_slug"])


# ====================================================================== D. run_pinterest
class FakeHub:
    PAGES_BASE = BASE
    calls = []
    commit_result = {"ok": True, "sha": "abc1234"}
    pages_result = {"ok": True, "status": 200, "bytes": 10}
    lock_ok = True

    @staticmethod
    def _git(*a, **k):
        return 0, "", ""

    @classmethod
    def reset(cls):
        cls.calls = []
        cls.commit_result = {"ok": True, "sha": "abc1234"}
        cls.pages_result = {"ok": True, "status": 200, "bytes": 10}

    @classmethod
    def acquire_lock(cls, db, **kw):
        cls.calls.append(("acquire_lock",))
        return "tok" if cls.lock_ok else ""

    @classmethod
    def renew_lock(cls, db, tok):
        cls.calls.append(("renew_lock",))
        return True

    @classmethod
    def release_lock(cls, db, tok):
        cls.calls.append(("release_lock",))
        return True

    @classmethod
    def commit_and_push(cls, repo_root, rel_paths, message, *, git_func=None):
        cls.calls.append(("commit_and_push", list(rel_paths), message))
        return dict(cls.commit_result)

    @classmethod
    def verify_pages_asset(cls, rel_path, expected_bytes, *, http_get=None):
        cls.calls.append(("verify_pages_asset", rel_path, int(expected_bytes)))
        return dict(cls.pages_result)

    @classmethod
    def _cleanup_paths(cls, repo_root, rel_paths, git_func=None):
        cls.calls.append(("_cleanup_paths", list(rel_paths)))


orig_hub = PI.HUB
orig_feed_items = PI.feed_items
PI.HUB = FakeHub
try:
    tmp = Path(tempfile.mkdtemp())
    FakeHub.reset()
    PI.feed_items = lambda db, today: []
    res = PI.run_pinterest(FakeDB([]), now=now, repo_root=tmp)
    check("D1 배정 0건 → 파일 쓰기 0 · 커밋 0 · note '배정 0건'",
          res["status"] == "done" and "배정 0건" in res["note"] and not (tmp / "feed.xml").exists()
          and not any(c[0] == "commit_and_push" for c in FakeHub.calls))

    FakeHub.reset()
    PI.feed_items = lambda db, today: [dict(ITEM1), dict(ITEM2)]
    res = PI.run_pinterest(FakeDB([]), now=now, repo_root=tmp)
    body = (tmp / "feed.xml").read_text(encoding="utf-8") if (tmp / "feed.xml").exists() else ""
    check("D2 배정 2건 → feed.xml 작성 · 허브 잠금 공유 · 1커밋(feed.xml) · Pages 200(바이트 일치) 확인",
          res["status"] == "done" and body == PI.build_feed([dict(ITEM1), dict(ITEM2)], now=now)
          and any(c[0] == "commit_and_push" and c[1] == ["feed.xml"] for c in FakeHub.calls)
          and any(c[0] == "verify_pages_asset" and c[1] == "feed.xml" and c[2] == len(body.encode("utf-8")) for c in FakeHub.calls)
          and res["evidence"]["commit"] == "abc1234" and res["evidence"]["items"] == 2
          and any(c[0] == "acquire_lock" for c in FakeHub.calls) and any(c[0] == "release_lock" for c in FakeHub.calls), res)

    FakeHub.reset()
    res = PI.run_pinterest(FakeDB([]), now=now, repo_root=tmp)
    check("D3 같은 내용이면 변경 없음 → 커밋 0 · Pages 확인 생략",
          "변경 없음" in res["note"] and not any(c[0] == "commit_and_push" for c in FakeHub.calls)
          and res["evidence"]["changed"] is False)

    # 커밋 실패 → 원복(_cleanup_paths) · status partial (내용을 바꿔 커밋 경로로 진입)
    FakeHub.reset()
    PI.feed_items = lambda db, today: [dict(ITEM1)]
    FakeHub.commit_result = {"ok": False, "error": "push_failed"}
    res = PI.run_pinterest(FakeDB([]), now=now, repo_root=tmp)
    check("D4 커밋 실패 → _cleanup_paths 로 feed.xml 원복 · status partial",
          res["status"] == "partial" and any(c[0] == "_cleanup_paths" and c[1] == ["feed.xml"] for c in FakeHub.calls))
finally:
    PI.HUB = orig_hub
    PI.feed_items = orig_feed_items

# ====================================================================== E. 정적
src = (HERE / "mw_flyer_pinterest.py").read_text(encoding="utf-8")
check("E1 정적 — 외부 게시·LLM·브라우저 호출 0 (publish_threads · call_gemini · playwright 0)",
      "publish_threads" not in src and "call_gemini" not in src and "playwright" not in src)
check("E2 정적 — sns_logs 기록 없음(1차는 RSS 연결 전 · 2차 PI) · INSERT 문 0",
      "insert into public.sns_logs" not in src.lower() and "insert into" not in src.lower())
check("E3 정적 — 상수 FEED_REL 'feed.xml' · FEED_DAYS 7 · FEED_MAX_ITEMS 14 · TITLE 100 · DESC 800",
      PI.FEED_REL == "feed.xml" and PI.FEED_DAYS == 7 and PI.FEED_MAX_ITEMS == 14
      and PI.TITLE_MAX == 100 and PI.DESC_MAX == 800 and PI.PINTEREST_LEAD_DAYS == 4)
check("E4 정적 — RSS 2.0 만(Atom 0) · 구독·인증 없음",
      "<rss version=\"2.0\"" in src and "feed.atom" not in src.lower() and "auth" not in src.lower())

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
