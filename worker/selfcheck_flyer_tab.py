# -*- coding: utf-8 -*-
"""selfcheck_flyer_tab.py — 전단지 제휴 5차: 「🧾 전단지」 탭(최근 목록·요약·제휴사 비교) 자체 점검 (2026-12-30 FL)

DB·네트워크 없음(FakeDB · 임시 hub-partners.json) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 도우미 — 썸네일 경로(hub-img/… 이미지만) · Threads 링크(threads.com/threads.net 게시물만) · 날짜(KST) · 제목 정규화
  B 레거시 수동 전단지 — hub-partners.json 의 쿠팡트래블·애드픽만 · flyer_items 와 겹치면 제외 · sns_logs 제목 일치 → 게시 완료
  C 최근 목록 — flyer_items 모든 상태(확인 대기·게시 대기·게시 완료·만료·보류) + 레거시 합침 · 최신순 · 최대 20건 · 허용 필드만
  D 레거시 게시 수 — posted 만 세고 hub_only 0 · 최근 7일 · 오늘(KST)
  E 스냅샷 — 레거시 게시 수 합산(중복 0) · posted_today · recent · snapshot_has_data · repo_root 통과
  F UI 정적 — index.html 새 탭(🧾 전단지) · tabs.js · js/flyer.js · css/flyer.css · 쉬운 말/내부 코드 0
  G 2026-12-30 US — 전단지 탭 바로가기 3D 링크(제휴사 콘솔 4 · 배포 채널 7) · 트래픽 탭 유튜브 6채널 바로가기 ·
    트래픽 탭 전단지 제휴 1칸 제거 · 조회 "집계 대기" · 손으로 올린 전단지 "수동 등록분" 배지
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_recent as R  # noqa: E402
import mw_flyer_stats as S  # noqa: E402
from mw_core import KST  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


class FakeDB:
    """q(sql) — (needle in sql) 규칙을 먼저 맞춘 응답을 돌려준다. 없으면 []. """

    def __init__(self, rules=None):
        self.rules = list(rules or [])
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        for needle, resp in self.rules:
            if needle in sql:
                return resp(sql) if callable(resp) else resp
        return []


def row_ins(rows):
    return [{"rows": rows}]


NOW = datetime(2026, 12, 29, 20, 0, tzinfo=KST)
TODAY = NOW.date()

# ====================================================================== A. 도우미
check("A1 썸네일 — hub-img/ 아래 이미지(.png/.jpg/.jpeg/.webp)만 허용",
      R._safe_thumb("hub-img/affiliate/x-info-card.png") == "hub-img/affiliate/x-info-card.png"
      and R._safe_thumb("hub-img/affiliate/x-official-1.JPG") == "hub-img/affiliate/x-official-1.JPG"
      and R._safe_thumb("hub-img/affiliate/x.webp") == "hub-img/affiliate/x.webp")
check("A2 썸네일 — 외부 URL · 상위 경로(..) · 영상(.mp4) · 빈 값은 None(미리보기 없음)",
      R._safe_thumb("https://evil.example/x.png") is None and R._safe_thumb("hub-img/../secret.png") is None
      and R._safe_thumb("hub-img/affiliate/x-official-1.mp4") is None and R._safe_thumb("") is None
      and R._safe_thumb(None) is None)
check("A3 Threads 링크 — https + threads.com/threads.net + /post/ 만 허용",
      R._safe_threads_url("https://www.threads.com/@alzzajikgu/post/DhhQAJjG_YE") == "https://www.threads.com/@alzzajikgu/post/DhhQAJjG_YE"
      and R._safe_threads_url("https://www.threads.net/@comma.seat/post/XYZ") == "https://www.threads.net/@comma.seat/post/XYZ")
check("A4 Threads 링크 — http · 다른 호스트 · 게시물 경로 아님 · javascript: 는 None",
      R._safe_threads_url("http://www.threads.com/@a/post/b") is None
      and R._safe_threads_url("https://evil.example/@a/post/b") is None
      and R._safe_threads_url("https://www.threads.com/@alzzajikgu") is None
      and R._safe_threads_url("javascript:alert(1)") is None and R._safe_threads_url("") is None)
check("A5 제목 정규화 — 공백·기호 제거 + 소문자", R._norm_title("2027 양주눈꽃축제 (입장권)") == R._norm_title("2027양주눈꽃축제입장권"))
check("A6 날짜 — UTC 문자열은 KST 로(04:46Z → 13:46 KST) · 날짜만 있으면 그날 00:00 KST",
      R._iso(R._parse_dt("2026-12-29 04:46:05+00")) == "2026-12-29T13:46:05+09:00"
      and R._iso(R._parse_dt("2026-12-29")) == "2026-12-29T00:00:00+09:00")
check("A7 hub-partners.json 없음 → [] (예외 없음)", R.read_hub_partners(str(HERE)) == [])

# ====================================================================== B. 레거시 수동 전단지
TMP = Path(tempfile.mkdtemp(prefix="flyer_tab_sc_"))
PRODUCTS = [
    {"slug": "partner-coupang-travel-splas-resom", "platform": "coupang_travel",
     "title": "스플라스 리솜 온천 워터파크 입장권 (~2027.02.28)",
     "image": "hub-img/affiliate/coupang-travel-splas-resom-info-card.png", "as_of": "2026-12-28",
     "affiliate_url": "https://link.coupang.com/a/jQes9M5Y84"},
    {"slug": "partner-adpick-trip-grand-josun-busan", "platform": "adpick",
     "title": "그랜드 조선 부산 슈페리어 시티뷰 더블 (1박 230,736원)",
     "image": "hub-img/affiliate/adpick-trip-grand-josun-busan-info-card.png", "as_of": "2026-12-29",
     "affiliate_url": "https://bitl.bz/NvUUlT"},
    {"slug": "partner-ohou-hoodfilter", "platform": "ohou", "title": "품격리빙 렌지 후드필터",
     "image": "hub-img/affiliate/ohou-hoodfilter-info-card.png", "as_of": "2026-12-27"},
    {"slug": "partner-ali-maxim", "platform": "aliexpress", "title": "맥심 모카골드 210T",
     "image": "hub-img/affiliate/ali-maxim-210t-info-card.png", "as_of": "2026-12-29"},
    {"slug": "partner-coupang-travel-dup", "platform": "coupang_travel", "title": "이미 자동에 있는 전단지",
     "image": "https://evil.example/x.png", "as_of": "2026-12-29"},
]
(TMP / "hub-partners.json").write_text(json.dumps({"ok": True, "products": PRODUCTS}, ensure_ascii=False), encoding="utf-8")

TITLES = row_ins([{"title": "이미 자동에 있는 전단지"}])
SNS_POSTS = row_ins([
    {"topic": "스플라스 리솜 온천 워터파크 입장권 (~2027.02.28)",
     "posted_url": "https://www.threads.com/@alzzajikgu/post/DhhQAJjG_YE", "created_at": "2026-12-29 04:46:05+00"},
    {"topic": "그랜드 조선 부산 슈페리어 시티뷰 더블 (1박 230,736원)",
     "posted_url": "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ", "created_at": "2026-12-29 02:24:43+00"},
    {"topic": "그랜드 조선 부산 슈페리어 시티뷰 더블 (1박 230,736원)",
     "posted_url": "https://www.threads.com/@alzzajikgu/post/OLD", "created_at": "2026-12-28 02:24:43+00"},
])
db = FakeDB([("select coalesce(title, '') as title from public.flyer_items", TITLES),
             ("select coalesce(topic, '') as topic", SNS_POSTS)])
legacy = R.legacy_manual_flyers(db, NOW, repo_root=str(TMP))
titles = [x["title"] for x in legacy]
check("B1 레거시 — 쿠팡트래블·애드픽만(오늘의집·알리 제외) · flyer_items 와 겹치는 건 제외 → 2건",
      len(legacy) == 2 and not any("후드필터" in t or "맥심" in t for t in titles)
      and not any("이미 자동에 있는" in t for t in titles), titles)
splas = next((x for x in legacy if "스플라스" in x["title"]), {})
josun = next((x for x in legacy if "조선" in x["title"]), {})
check("B2 스플라스 — 게시 완료 · Threads 직링크 · 게시 시각 13:46 KST · 허브 링크 hub.html · 썸네일 hub-img/",
      splas.get("kind") == "manual" and splas.get("partner") == "coupang_travel" and splas.get("status") == "posted"
      and splas.get("threads_url") == "https://www.threads.com/@alzzajikgu/post/DhhQAJjG_YE"
      and splas.get("posted_at") == "2026-12-29T13:46:05+09:00" and splas.get("hub_url") == "hub.html"
      and splas.get("thumb") == "hub-img/affiliate/coupang-travel-splas-resom-info-card.png", splas)
check("B3 그랜드 조선 — 제목이 같은 sns_logs 여러 행이면 가장 최신 글(Dhg_4FImhmZ) 하나만",
      josun.get("status") == "posted" and josun.get("threads_url") == "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ"
      and josun.get("posted_at") == "2026-12-29T11:24:43+09:00", josun)
check("B4 허용 필드만 — 추적 링크(affiliate_url)·slug 등 안 나간다",
      set().union(*[set(x.keys()) for x in legacy]) - {"kind", "title", "partner", "status", "thumb",
                                                       "threads_url", "hub_url", "posted_at", "as_of", "_sort"} == set()
      and all("affiliate_url" not in x and "slug" not in x for x in legacy))
# sns 게시 기록 없음 → 허브 등록(hub_only) · 위험한 이미지/링크는 None
TMP2 = Path(tempfile.mkdtemp(prefix="flyer_tab_sc2_"))
(TMP2 / "hub-partners.json").write_text(json.dumps({"products": [
    {"platform": "coupang_travel", "title": "게시 기록 없는 상품", "image": "https://evil.example/x.png", "as_of": "2026-12-29"},
    {"platform": "adpick", "title": "위험한 링크 상품", "image": "hub-img/affiliate/y-info-card.png", "as_of": "2026-12-29"},
]}, ensure_ascii=False), encoding="utf-8")
db2 = FakeDB([("select coalesce(title, '') as title from public.flyer_items", row_ins([])),
              ("select coalesce(topic, '') as topic", row_ins([
                  {"topic": "위험한 링크 상품", "posted_url": "https://evil.example/post/1", "created_at": "2026-12-29 01:00:00+00"}]))])
leg2 = R.legacy_manual_flyers(db2, NOW, repo_root=str(TMP2))
a, b = leg2[0], leg2[1]
check("B5 게시 기록이 없으면 허브 등록(hub_only) · threads_url·posted_at None · 외부 이미지 주소는 썸네일 None",
      a.get("status") == "hub_only" and a.get("threads_url") is None and a.get("posted_at") is None and a.get("thumb") is None, a)
check("B6 sns_logs 의 링크가 threads.com 이 아니면 게시로 치지 않는다 → 허브 등록",
      b.get("status") == "hub_only" and b.get("threads_url") is None and b.get("thumb") == "hub-img/affiliate/y-info-card.png", b)
check("B7 hub-partners.json 이 깨져 있어도 예외 없이 []", (TMP2 / "broken").mkdir() or True)
(TMP2 / "broken" / "hub-partners.json").write_text("{not json", encoding="utf-8")
check("B7 깨진 hub-partners.json → []", R.legacy_manual_flyers(FakeDB([]), NOW, repo_root=str(TMP2 / "broken")) == [])
check("B8 hub-partners.json 에 products 없음 → []",
      ((TMP2 / "noprod").mkdir() or True) and
      ((TMP2 / "noprod" / "hub-partners.json").write_text("{}", encoding="utf-8") or True)
      and R.legacy_manual_flyers(FakeDB([]), NOW, repo_root=str(TMP2 / "noprod")) == [])

# ====================================================================== C. 최근 목록
FLYER_ROWS = [
    {"partner": "coupang_travel", "title": "양주눈꽃축제 새 전단지", "status": "draft", "card_path": "", "media_path": "",
     "posted_url": "", "deliver_channel": "pinterest", "posted_at": None, "updated_at": "2026-12-29T19:00:00+09:00",
     "created_at": "2026-12-29T19:00:00+09:00", "hub_active": False, "as_of": "2026-12-29"},
    {"partner": "adpick", "title": "부산 호텔 전단지", "status": "posted",
     "card_path": "hub-img/affiliate/x-info-card.png", "media_path": "hub-img/affiliate/x-official-1.mp4",
     "posted_url": "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ", "deliver_channel": "threads_a", "posted_at": "2026-12-29T11:00:00+09:00",
     "updated_at": "2026-12-29T12:00:00+09:00", "created_at": "2026-12-29T10:00:00+09:00", "hub_active": True, "as_of": "2026-12-29"},
    {"partner": "coupang_travel", "title": "영상만 있는 전단지", "status": "expired", "card_path": "",
     "media_path": "hub-img/affiliate/v-official-1.mp4", "posted_url": "https://evil.example/post/x", "deliver_channel": "naver",
     "posted_at": "2026-12-20T10:00:00+09:00", "updated_at": "2026-12-28T10:00:00+09:00",
     "created_at": "2026-12-20T09:00:00+09:00", "hub_active": False, "as_of": "2026-12-20"},
    {"partner": "coupang_travel", "title": "미리보기 없는 준비 건", "status": "ready", "card_path": "https://evil.example/x.png",
     "media_path": "", "posted_url": "", "deliver_channel": "tistory", "posted_at": None, "updated_at": "2026-12-29T18:00:00+09:00",
     "created_at": "2026-12-29T18:00:00+09:00", "hub_active": False, "as_of": "2026-12-29"},
]
ROWS_RULE = ("from public.flyer_items order by coalesce(posted_at, updated_at, created_at) desc", row_ins(FLYER_ROWS))
db3 = FakeDB([("select coalesce(title, '') as title from public.flyer_items", TITLES),
              ("select coalesce(topic, '') as topic", SNS_POSTS), ROWS_RULE])
recent = R.recent_flyers(db3, NOW, repo_root=str(TMP))
check("C1 최근 목록 — 자동 4건 + 레거시 2건 = 6건 · 최신순(19:00 → 18:00 → 13:46 → 11:24 → 11:00 → 12-20)",
      len(recent) == 6 and recent[0]["title"] == "양주눈꽃축제 새 전단지" and recent[1]["title"] == "미리보기 없는 준비 건"
      and "스플라스" in recent[2]["title"] and "조선" in recent[3]["title"] and recent[4]["title"] == "부산 호텔 전단지"
      and recent[5]["title"] == "영상만 있는 전단지", [x["title"] for x in recent])
posted = next(x for x in recent if x["title"] == "부산 호텔 전단지")
check("C2 게시 완료 자동 전단지 — kind flyer · card_path 썸네일 · Threads 링크 · 허브 링크 · 게시 시각",
      posted.get("kind") == "flyer" and posted.get("status") == "posted" and posted.get("partner") == "adpick"
      and posted.get("thumb") == "hub-img/affiliate/x-info-card.png"
      and posted.get("threads_url") == "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ"
      and posted.get("deliver_channel") == "threads_a"
      and posted.get("posted_url") == "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ"
      and posted.get("hub_url") == "hub.html" and posted.get("posted_at") == "2026-12-29T11:00:00+09:00", posted)
exp = next(x for x in recent if x["title"] == "영상만 있는 전단지")
check("C3 영상만 있는 건 썸네일 없음(미리보기 없음) · 외부 호스트 링크는 None · 허브 비활성이면 허브 링크 None",
      exp.get("thumb") is None and exp.get("threads_url") is None and exp.get("hub_url") is None
      and exp.get("status") == "expired", exp)
ready = next(x for x in recent if x["title"] == "미리보기 없는 준비 건")
check("C4 준비(ready) 건 — 외부 이미지 주소는 썸네일 None · Threads·허브 링크 없음",
      ready.get("thumb") is None and ready.get("threads_url") is None and ready.get("hub_url") is None
      and ready.get("status") == "ready", ready)
draft = next(x for x in recent if x["title"] == "양주눈꽃축제 새 전단지")
check("C5 확인 대기(draft) 건 — 상태·제휴사 그대로 · 썸네일·링크 없음 · waiting_since(확인 대기 시작 시각) 있음",
      draft.get("status") == "draft" and draft.get("partner") == "coupang_travel" and draft.get("thumb") is None
      and draft.get("threads_url") is None and draft.get("hub_url") is None and draft.get("as_of") == "2026-12-29"
      and draft.get("waiting_since") == "2026-12-29T19:00:00+09:00", draft)
small = R.recent_flyers(FakeDB([ROWS_RULE]), NOW, repo_root=str(HERE), limit=2)
check("C6 최대 건수 제한(limit 2 → 2건) · hub 없으면 레거시 0", len(small) == 2 and small[0]["title"] == "양주눈꽃축제 새 전단지")
ALLOWED = {"kind", "title", "partner", "status", "thumb", "threads_url", "hub_url", "posted_at", "as_of", "waiting_since",
           "deliver_channel", "posted_url"}
check("C7 허용 필드만 — 모든 항목의 키가 표시용 12개 안(민감·내부 값 0)",
      all(set(x.keys()) <= ALLOWED for x in recent), [sorted(x.keys()) for x in recent])
long_title = "가" * 300
long_rows = row_ins([dict(FLYER_ROWS[0], title=long_title)])
rl = R.recent_flyers(FakeDB([("from public.flyer_items order by", long_rows)]), NOW, repo_root=str(HERE))
check("C8 긴 제목은 160자로 자른다", len(rl[0]["title"]) == 160, len(rl[0]["title"]))
check("C9 DB 응답 [] 여도 예외 없이 빈 목록", R.recent_flyers(FakeDB([]), NOW, repo_root=str(HERE)) == [])
check("C10 2026-12-31 CD1 — waiting_since 는 게시 전 건만(확인 대기·준비) · 게시된 건은 None · 게시 완료 posted_at 유지",
      draft.get("waiting_since") == "2026-12-29T19:00:00+09:00"
      and ready.get("waiting_since") == "2026-12-29T18:00:00+09:00"
      and posted.get("waiting_since") is None and posted.get("posted_at") == "2026-12-29T11:00:00+09:00"
      and exp.get("waiting_since") is None)
check("C11 2026-12-31 FB — 배정 채널·채널 게시 링크: 확인 대기 pinterest 는 posted_url None · 준비 tistory 도 None · 게시 threads_a 는 threads 링크 그대로",
      draft.get("deliver_channel") == "pinterest" and draft.get("posted_url") is None
      and ready.get("deliver_channel") == "tistory" and ready.get("posted_url") is None
      and exp.get("deliver_channel") == "naver" and exp.get("posted_url") is None
      and posted.get("deliver_channel") == "threads_a"
      and posted.get("posted_url") == "https://www.threads.com/@alzzajikgu/post/Dhg_4FImhmZ")

# ====================================================================== D. 레거시 게시 수
lc = R.legacy_counts([
    {"partner": "coupang_travel", "status": "posted", "posted_at": "2026-12-29T13:46:05+09:00"},
    {"partner": "adpick", "status": "posted", "posted_at": "2026-12-29T11:24:43+09:00"},
    {"partner": "coupang_travel", "status": "hub_only", "posted_at": None},
    {"partner": "adpick", "status": "posted", "posted_at": "2026-12-01T10:00:00+09:00"},
], NOW)
check("D1 제휴사별 게시 수 — 쿠팡트래블 1 · 애드픽 2(오늘 1 · 7일 1 · 오래된 1 포함)",
      lc.get("coupang_travel") == {"posts": 1, "posted_7d": 1, "posted_today": 1}
      and lc.get("adpick") == {"posts": 2, "posted_7d": 1, "posted_today": 1}, lc)
check("D2 허브 등록(hub_only)은 게시 수 0", R.legacy_counts([{"partner": "coupang_travel", "status": "hub_only"}], NOW) == {})
check("D3 오늘 판정은 KST 날짜 — 15:00Z(다음날 00:00 KST)는 오늘 아님",
      R.legacy_counts([{"partner": "coupang_travel", "status": "posted", "posted_at": "2026-12-29T15:00:00+00:00"}], NOW)
      == {"coupang_travel": {"posts": 1, "posted_7d": 1, "posted_today": 0}})

# ====================================================================== E. 스냅샷 통합
POSTS_E = row_ins([{"partner": "coupang_travel", "posts": 2, "posted_7d": 1, "posted_today": 1},
                   {"partner": "adpick", "posts": 1, "posted_7d": 1, "posted_today": 0}])
db4 = FakeDB([("group by partner) t", POSTS_E),
              ("select coalesce(title, '') as title from public.flyer_items", TITLES),
              ("select coalesce(topic, '') as topic", SNS_POSTS),
              ("from public.flyer_items order by coalesce(posted_at, updated_at, created_at) desc", row_ins([]))])
snap = S.build_snapshot(db4, NOW, repo_root=str(TMP))
check("E1 합계 = 자동(게시 3 · 7일 2 · 오늘 1) + 레거시(게시 2 · 7일 2 · 오늘 2) → 5 · 4 · 3",
      snap["posts"] == 5 and snap["posted_7d"] == 4 and snap["posted_today"] == 3, snap)
check("E2 제휴사별 게시 수도 합산 — 쿠팡트래블 3 · 애드픽 2 (조회·클릭·수익은 모름 = null)",
      snap["by_partner"].get("coupang_travel", {}).get("posts") == 3
      and snap["by_partner"].get("adpick", {}).get("posts") == 2
      and snap["by_partner"]["coupang_travel"].get("views") is None
      and snap["by_partner"]["coupang_travel"].get("clicks") is None, snap["by_partner"])
check("E3 최근 목록 recent 2건(레거시) · 자동 최근 0건이면 그대로 2건", len(snap.get("recent") or []) == 2
      and {x["status"] for x in snap["recent"]} == {"posted"}, snap.get("recent"))
check("E4 데이터 있음 판정 — posts 0 이어도 recent 있으면 보여 준다 · recent 비면 숨김",
      S.snapshot_has_data({"posts": 0, "recent": [{"title": "x"}]}) is True
      and S.snapshot_has_data({"posts": 0, "recent": []}) is False
      and S.snapshot_has_data(snap) is True)
check("E5 레거시 없음(repo_root=worker 폴더) → recent [] · 게시 수 자동 3 그대로",
      S.build_snapshot(FakeDB([("group by partner) t", POSTS_E)]), NOW, repo_root=str(HERE))["posts"] == 3
      and S.build_snapshot(FakeDB([("group by partner) t", POSTS_E)]), NOW, repo_root=str(HERE))["recent"] == [])
check("E6 레거시만 있으면(자동 게시 0) posts 2 · by_partner 에 레거시 제휴사가 들어간다",
      S.build_snapshot(FakeDB([("select coalesce(title, '') as title from public.flyer_items", TITLES),
                               ("select coalesce(topic, '') as topic", SNS_POSTS)]), NOW, repo_root=str(TMP))["posts"] == 2)
import inspect  # noqa: E402
check("E7 build_snapshot · sync_flyer 가 repo_root 를 받는다",
      "repo_root" in inspect.signature(S.build_snapshot).parameters
      and "repo_root" in inspect.signature(S.sync_flyer).parameters)

# ====================================================================== F. UI 정적
IDX = (ROOT / "index.html").read_text(encoding="utf-8")
FLYER = (ROOT / "js" / "flyer.js").read_text(encoding="utf-8")
TABS = (ROOT / "js" / "tabs.js").read_text(encoding="utf-8")
MAIN = (ROOT / "js" / "main.js").read_text(encoding="utf-8")
CSS = (ROOT / "css" / "flyer.css").read_text(encoding="utf-8")
TRAFFIC = (ROOT / "js" / "traffic.js").read_text(encoding="utf-8")
main_v = re.search(r"\./js/main\.js\?v=(\d+)", IDX).group(1)

check("F1 index.html — 새 최상위 탭 버튼(🧾 전단지 · data-tab=flyer) · 탭 9개 · tab-flyer 섹션",
      'id="tab-btn-flyer" class="tab" type="button" role="tab" aria-selected="false" data-tab="flyer">🧾 전단지</button>' in IDX
      and IDX.count('class="tab"') == 9 and '<section id="tab-flyer" class="tabpane hidden">' in IDX)
check("F2 index.html — css/flyer.css?v=5 · main.js v=" + main_v + " · 새 탭은 트래픽 다음",
      '<link rel="stylesheet" href="css/flyer.css?v=5">' in IDX
      and f'./js/main.js?v={main_v}' in IDX and IDX.find("tab-btn-flyer") > IDX.find("tab-btn-traffic")
      and IDX.find("tab-btn-flyer") < IDX.find("tab-btn-week"))
need_ids = ["flyer-headmeta", "flyer-summary", "flyer-sum-posts", "flyer-sum-posts-sub", "flyer-sum-views", "flyer-sum-hub",
            "flyer-sum-clicks", "flyer-sum-revenue", "flyer-ab", "flyer-ab-meta", "flyer-ab-body", "flyer-recent",
            "flyer-recent-meta", "flyer-cards", "flyer-empty", "flyer-none", "flyer-note", "flyer-note-body"]
check("F3 index.html — 요약·제휴사 비교·최근 목록·빈 상태·비고 자리 모두 있음",
      all(('id="' + i + '"') in IDX for i in need_ids), [i for i in need_ids if ('id="' + i + '"') not in IDX])
check("F4 index.html — 빈 상태 안내 문구(데이터 0건일 때 깔끔한 안내)",
      "아직 전단지 제휴 결과가 없어요." in IDX and "첫 전단지가 등록·게시되면 여기에 요약과 최근 목록이 보여요." in IDX)
check("F5 tabs.js — TABS 에 flyer · tab-flyer 토글 · renderFlyerTab 호출 · flyer.js?v=5 import",
      '"office", "traffic", "flyer", "week", "mp4"' in TABS
      and '$("tab-flyer")?.classList.toggle("hidden", state.tab !== "flyer");' in TABS
      and 'if (state.tab === "flyer") renderFlyerTab();' in TABS
      and "import { renderFlyerTab } from './flyer.js?v=5';" in TABS)
check("F6 tabs.js importers 5곳 모두 v=23 (새 탭 코드가 바로 적용되게 캐시 버프)",
      sum(1 for p in (ROOT / "js").glob("*.js") for _ in re.finditer(r"tabs\.js\?v=(\d+)", p.read_text(encoding="utf-8")))
      == 5 and all(int(m.group(1)) == 23 for p in (ROOT / "js").glob("*.js")
                   for m in re.finditer(r"tabs\.js\?v=(\d+)", p.read_text(encoding="utf-8"))))
check("F7 flyer.js — renderFlyerTab · core.js state 재사용 · flyer.ab_report 읽기",
      "export function renderFlyerTab()" in FLYER and "from './core.js'" in FLYER
      and 'eq("key", "flyer.ab_report")' in FLYER and "state.trafficList" in FLYER)
check("F8 flyer.js — 상태 라벨 4종(확인 대기 · 허브 등록 · 게시 완료 · 만료) + 쉬운 라벨",
      all(s in FLYER for s in ['확인 대기', '허브 등록', '게시 완료', '만료']) and '상태 미확인' in FLYER)
check("F9 flyer.js — 3D 버튼(Threads 보기 · 허브 보기)은 링크 있을 때만 · 누를 수 없는 비활성 버튼 0 (CD1)",
      '"Threads 보기"' in FLYER and '"허브 보기"' in FLYER and "b.disabled" not in FLYER
      and "if (!href) return null;" in FLYER and "if (btns.children.length) info.append(btns);" in FLYER
      and "btn small primary flyer-btn" in FLYER and 'it.hub_url === "hub.html"' in FLYER)
check("F10 flyer.js — 썸네일은 hub-img/ 만 · Threads 링크는 threads.com/threads.net 만 · 못 읽으면 빈 상자 없이 자리만 뺀다",
      'startsWith("hub-img/")' in FLYER and 'img.onerror = () => img.remove();' in FLYER and '"미리보기 없음"' not in FLYER
      and "/^https:\\/\\/(www\\.)?threads\\.(com|net)\\//" in FLYER and 's.includes("/post/")' in FLYER)
check("F11 flyer.js — 모르는 값은 '미확인' · 오늘/누적 · 제휴사 비교(CTR · 수익/1,000조회 · 경향/관찰)",
      '"미확인"' in FLYER and "posted_today" in FLYER and '제휴사 비교' in FLYER
      and "CTR " in FLYER and "수익/1,000조회" in FLYER and "verdict_note" in FLYER)
check("F12 flyer.js — 빈 상태 문구('제휴사 비교 — 값 쌓는 중') · 자동 0건 안내(손으로 올린 전단지만) · 새 탭 1개로 탭 9개 유지",
      "제휴사 비교 — 값 쌓는 중" in FLYER and "손으로 올린 전단지만" in IDX
      and 'recent.some((it) => it.kind === "flyer")' in FLYER)
check("F13 flyer.js — 내부 코드·모델명이 화면 문구에 없다(상수 정의 앞 구간에 영문 키 0)",
      "gpt" not in FLYER.lower() and "openai" not in FLYER.lower()
      and "coupang_travel" not in FLYER.split("const PARTNER_LABEL")[0]
      and "draft" not in FLYER.split("const STATUS_LABEL")[0])
check("F14 css/flyer.css — 카드 목록·썸네일·배지·버튼(a.btn 3D 보정)·빈 상태·모바일 1열 (빈 미리보기 상자 제거 · 경과시간 추가)",
      ".flyer-cards {" in CSS and ".flyer-card {" in CSS and ".flyer-thumb" in CSS and ".flyer-elapsed {" in CSS
      and ".flyer-thumb-empty" not in CSS
      and ".flyer-badge.ok" in CSS and ".flyer-btns" in CSS and "a.flyer-btn, button.flyer-btn" in CSS
      and "text-decoration: none" in CSS and ".flyer-none" in CSS and "@media (max-width: 640px)" in CSS)
check("F15 2026-12-30 US — 트래픽 탭의 전단지 제휴 1칸은 제거(중복 요약 없음 · 🧾 전단지 탭으로 일원화)",
      "renderFlyerStat" not in TRAFFIC and 'tr-flyer-grid' not in IDX and 'id="tr-flyer"' not in IDX)
check("F16 flyer.js 는 data.js 를 건드리지 않는다(별도 모듈 구독·state 재사용) — data.js 에 renderFlyerTab 없음",
      "renderFlyerTab" not in (ROOT / "js" / "data.js").read_text(encoding="utf-8"))
check("F17 스냅샷을 아직 안 읽었으면 빈 상태로 오해하지 않게 1초 뒤 다시 그린다(flyerRetry)",
      "if (!snap || !snap.payload) {" in FLYER and "flyerRetry = setTimeout(() => { if (state.tab === \"flyer\") renderFlyerTab(); }, 1000);" in FLYER)
check("F18 2026-12-30 LV — flyer.js 실시간 구독 — flyer_items · flyer_events · traffic_snapshots → scheduleFlyerLiveRefresh (5초 디바운스)",
      "const FLYER_LIVE_GAP_MS = 5000;" in FLYER and 'supabase.channel("flyer-live")' in FLYER
      and 'table: "flyer_items" }, scheduleFlyerLiveRefresh)' in FLYER
      and 'table: "flyer_events" }, scheduleFlyerLiveRefresh)' in FLYER
      and 'table: "traffic_snapshots" }, scheduleFlyerLiveRefresh)' in FLYER
      and "export function scheduleFlyerLiveRefresh()" in FLYER
      and "clearTimeout(flyerLiveTimer);" in FLYER
      and "const wait = Math.max(150, FLYER_LIVE_GAP_MS - (Date.now() - flyerLiveAt));" in FLYER)
check("F19 2026-12-30 LV — 푸시 처리 — 최신 스냅샷 1건만 다시 읽어 state 교체 · 실패는 직전 값 유지 · 로그인 뒤 구독·로그아웃 해제",
      'supabase.from("traffic_snapshots")' in FLYER
      and '.select("id,captured_at,payload").order("captured_at", { ascending: false }).limit(1)' in FLYER
      and "if (hit) hit.payload = row.payload;" in FLYER and "else state.trafficList = [row, ...list];" in FLYER
      and "state.traffic = row;" in FLYER and 'if (state.tab === "flyer") renderFlyerTab();' in FLYER
      and "if (!state.session || flyerChannel) return;" in FLYER and "startFlyerLive();" in FLYER
      and "stopFlyerLive();" in FLYER and "if (document.hidden) return;" in FLYER
      and 'document.addEventListener("visibilitychange", () => { if (!document.hidden) scheduleFlyerLiveRefresh(); });' in FLYER)
check("F20 캐시 버프 flyer.js?v=5 · 옛 v4 잔존 0 · data.js 무수정(F16 계약 유지)",
      "import { renderFlyerTab } from './flyer.js?v=5';" in TABS and "flyer.js?v=4" not in TABS
      and "renderFlyerTab" not in (ROOT / "js" / "data.js").read_text(encoding="utf-8"))

# ====================================================================== G. 2026-12-30 US — 바로가기 · 카운터 표기
check("G1 index.html 전단지 탭 바로가기 — 제휴사 콘솔 4칸(쿠팡 · 애드픽 · 오늘의집 · 텐핑 · 원래 이름은 title 툴팁)",
      'id="flyer-links"' in IDX and 'href="https://partners.coupang.com/"' in IDX
      and 'href="https://adpick.co.kr/"' in IDX and 'href="https://ohou.se/curator/activity"' in IDX
      and 'href="https://tenping.kr/"' in IDX
      and all(s in IDX for s in ('title="쿠팡 파트너스 콘솔 열기">쿠팡</a>', '>애드픽</a>', '>오늘의집</a>', '>텐핑</a>')))
check("G2 index.html 배포 채널 바로가기 7칸 — 스레드 전단지·스레드 쉼표 · 허브·영문허브 · 네이버·티스토리·핀터(라벨 단축 · title 원래 이름)",
      IDX.count('class="btn small quick-link"') == 11
      and 'href="https://www.threads.com/@alzzajikgu"' in IDX and 'href="https://www.threads.com/@comma.seat"' in IDX
      and 'href="hub.html"' in IDX and 'href="hub-en.html"' in IDX
      and 'href="https://blog.naver.com/kangbh74"' in IDX and 'href="https://commadealnote.tistory.com/"' in IDX
      and 'href="https://www.pinterest.com/comma_dealnote/"' in IDX
      and all(s in IDX for s in ('title="스레드 @alzzajikgu 열기">스레드 전단지</a>', 'title="스레드 @comma.seat 열기">스레드 쉼표</a>',
                                 'title="영문 허브(hub-en.html) 열기">영문허브</a>', 'title="네이버 블로그 kangbh74 열기">네이버</a>',
                                 'title="핀터레스트 comma_dealnote 열기">핀터</a>')))
check("G3 바로가기 링크는 새 창(target=_blank · rel=noopener noreferrer) · 3D 버튼 클래스(btn small quick-link)",
      IDX.count('class="btn small quick-link"') == IDX.count('target="_blank" rel="noopener noreferrer"'))
check("G4 2026-12-30 YL — 트래픽 탭 6줄 막대(tr-yt-links) 제거 · 유튜브는 채널 카드 제목 옆 작은 3D 버튼(열기 ↗ · channel_id)",
      'tr-yt-links' not in IDX and '유튜브 채널 바로가기' not in IDX
      and 'open.href = `https://www.youtube.com/channel/${ch.channel_id}`;' in TRAFFIC
      and 'open.className = "btn small quick-link ch-open";' in TRAFFIC
      and 'open.target = "_blank";' in TRAFFIC and 'open.rel = "noopener noreferrer";' in TRAFFIC
      and 'open.textContent = "열기 ↗";' in TRAFFIC
      and 'head.append(open);' in TRAFFIC and 'if (ch.channel_id) {' in TRAFFIC)
check("G5 css/flyer.css — 바로가기 버튼 스타일(quick-links · CD1b 고정 폭 플렉스 줄바꿈 · a.quick-link text-decoration none · 좁은 화면 줄바꿈)",
      ".quick-links {" in CSS and ".quick-links-row {" in CSS and ".quick-links-label {" in CSS
      and "a.quick-link {" in CSS and "text-decoration: none" in CSS
      and ".quick-links-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }" in CSS
      and ".quick-links a.quick-link { flex: 0 0 104px; width: 104px; padding: 6px 10px; font-size: 12px; }" in CSS)
check("G6 flyer.js — 조회 모르면 7일 안은 '집계 대기'(D+1 전) · 7일 지나도 없으면 '미확인' · 미확인은 제휴사 클릭·수익에만",
      'function flyerViewsWaiting(recent)' in FLYER and '(waiting ? "집계 대기" : "미확인")' in FLYER
      and '$("flyer-sum-views").textContent = flyerViews(fl.views, viewsWaiting);' in FLYER
      and '조회 ${flyerViews(views, viewsWaiting)}' in FLYER)
check("G7 flyer.js — 손으로 올린 전단지(kind=manual)는 '수동 등록분' 배지 · 보조줄은 범위를 밝힌 '최근 N건 중 수동 등록분 M건'",
      'it.kind === "manual"' in FLYER and 'manual.textContent = "수동 등록분";' in FLYER
      and '최근 ${recent.length}건 중 수동 등록분 ${manualN}건' in FLYER)
check("G8 flyer.js 비고 — D+1 집계 안내 · 수동 등록분 표기(쉬운 말)",
      "게시 다음 날(D+1)부터 집계돼요" in FLYER and "수동 등록분(손으로 올린 전단지)" in FLYER
      and "자동 등록분의 스레드 게시물 조회수만" in FLYER)
check("G9 flyer.js — '집계 대기' 만료 조건(D+7 이후 null → 미확인) · 일주일 기준 상수",
      "VIEW_WAIT_DAYS = 7" in FLYER and "(Date.now() - newest) < VIEW_WAIT_DAYS * 24 * 60 * 60 * 1000" in FLYER
      and "일주일이 지나도 없으면 미확인" in FLYER)

# ====================================================================== H. 2026-12-31 CW/CD1 — 카운터 이름 옆 기준 시점 배지(● 실시간 / 어제) + 1차 정리
BASE_CSS = (ROOT / "css" / "base.css").read_text(encoding="utf-8")
TUTIL = (ROOT / "js" / "traffic-util.js").read_text(encoding="utf-8")
TR_GRID = IDX.split('class="stat-grid" role="group" aria-label="오늘 현황"')[1].split("stat-legend")[0]
FL_GRID = IDX.split('id="flyer-summary"')[1].split("stat-legend")[0]
check("H1 전단지 카드 4장 배지 — 누적 게시·허브 클릭 = ● 실시간(live) · 조회·제휴사 확인값 = 어제(prev) · 클릭+수익 1장 합침(CD1)",
      '<div class="stat"><span>누적 게시<b class="stat-when live" title="전단지가 게시되면 바로 반영돼요">● 실시간</b></span><strong id="flyer-sum-posts">' in IDX
      and '<div class="stat"><span>조회<b class="stat-when prev" title="스레드 게시물 조회수 — 게시 다음 날(D+1)부터 집계돼요">어제</b></span><strong id="flyer-sum-views">' in IDX
      and '<div class="stat"><span>허브 클릭<b class="stat-when live" title="우리 쪽 허브 클릭 기록 — 누르면 바로 반영돼요(참고치)">● 실시간</b></span><strong id="flyer-sum-hub">' in IDX
      and '<div class="stat"><span>제휴사 확인값<b class="stat-when prev" title="제휴사 화면 확인값 — 어제까지 반영돼요 · 알리는 1~2일 늦게 보일 수 있어요">어제</b></span><strong id="flyer-sum-revenue">-</strong><em id="flyer-sum-clicks">-</em></div>' in IDX
      and FL_GRID.count('class="stat"') == 4)
check("H2 영상(트래픽) 카드 3장 배지 — 채널 조회 합계·SNS 활동 = ● 실시간(live) · 제휴 수익 = 어제(prev) · 쿠팡+알리 1장 합침(CD1)",
      '<div class="stat"><span>채널 조회 합계<b class="stat-when live" title="유튜브 공개 통계를 10분마다 자동으로 받아요">● 실시간</b></span><strong id="tr-views">' in IDX
      and '<div class="stat"><span>SNS 활동<b class="stat-when live" title="게시 성공 기록과 스레드 라이브 실측 — 바뀌면 바로 반영돼요">● 실시간</b></span><strong id="tr-sns">' in IDX
      and '<div class="stat"><span>제휴 수익<b class="stat-when prev" title="제휴사 화면 확인값 — 어제까지 반영돼요 · 알리는 1~2일 늦게 보일 수 있어요">어제</b></span><strong id="tr-revenue">' in IDX
      and 'id="tr-coupang"' not in IDX and 'id="tr-ali"' not in IDX and 'id="tr-ali-count"' not in IDX
      and 'id="tr-ali-delta"' in IDX and 'id="tr-coupang-count"' in IDX and 'id="tr-ali-sub"' in IDX
      and TR_GRID.count('class="stat"') == 3)
check("H3 배지 수 — ● 실시간 4장(트래픽 2 + 전단지 2) · 어제 3장(트래픽 1 + 전단지 2) · 이름 옆 <b> 만 · 합쳐서 7",
      IDX.count('<b class="stat-when live"') == 4 and IDX.count('<b class="stat-when prev"') == 3
      and IDX.count('class="stat-when') == 7)
check("H4 알리 1~2일 지연 안내 — 제휴 수익·제휴사 확인값 title 2곳 + 범례 2줄",
      IDX.count("알리는 1~2일 늦게 보일 수 있어요") >= 2
      and '<p class="stat-legend">● 실시간 = 지금 바로 반영 · 어제 = 어제까지 반영된 값(알리 주문은 1~2일 늦게 보일 수 있어요)</p>' in IDX
      and '<p class="stat-legend">● 실시간 = 지금 바로 반영 · 어제 = 어제까지 반영된 값(스레드 조회는 게시 다음 날부터, 알리 주문은 1~2일 늦게 보일 수 있어요)</p>' in IDX)
check("H5 css/base.css — .stat .stat-when(초록 점 live · 회색 prev) + .stat-legend · base.css?v=6 캐시 버프(옛 v5 잔존 0)",
      ".stat .stat-when {" in BASE_CSS and ".stat .stat-when.live {" in BASE_CSS and ".stat .stat-when.prev {" in BASE_CSS
      and ".stat-legend {" in BASE_CSS and 'css/base.css?v=6' in IDX and 'css/base.css?v=5' not in IDX)

# ====================================================================== I. 2026-12-31 CD1 — 1차 정리·디자인 (전단지·트래픽)
check("I1 트래픽 — 고정 문구('10분마다 자동 갱신') 줄 삭제 → 머리줄로 흡수 · 확정/예상 나눠 표시(예상엔 초록 금지)",
      '!l.text.includes("자동 갱신")' in TUTIL
      and '"10분 자동 갱신", auto].filter(Boolean).join(" · ")' in TUTIL
      and 'main.className = "eval-main";' in TUTIL and 'est.className = "eval-est";' in TUTIL
      and 'if (m && m[2].includes("예상")) {' in TUTIL)
check("I2 트래픽 — 제휴 수익 1장: 확정 수익(쿠팡 revenue_krw) 큰 숫자 + 알리 예상 작은 줄 · 쿠팡 수동 확인·등록·마지막 확인 한 줄 유지",
      'const confirmed = num(cp.revenue_krw);' in TRAFFIC
      and 'revEl.textContent = `${confirmed.toLocaleString("ko-KR")}원`;' in TRAFFIC
      and 'revEl.classList.toggle("val-ok", confirmed > 0);' in TRAFFIC
      and 'revEl.classList.toggle("val-muted", !(confirmed > 0));' in TRAFFIC
      and '`예상 $${num(al.est_usd).toFixed(2)} · ${num(al.orders)}건 ·' in TRAFFIC
      and '쿠팡 수동 확인 · 등록 ${n(products.coupang)}개 · 마지막 확인 ${products.updated_at ? kstLabel(products.updated_at) : "기록 없음"}' in TUTIL
      and '$("tr-sns")?.classList.add("val-brand");' in TUTIL)
check("I3 트래픽 — 변동 0 칩 숨김 · 롱폼(L) 0 숨김(1편 이상만) · 합계 표기",
      'if (base && (gained === null || gained !== 0)) {' in TRAFFIC
      and 'if (longN > 0) parts.push(`롱폼(L) ${longN}`);' in TRAFFIC
      and 'l.textContent = parts.length ? `${parts.join(" · ")} 합계` : `영상 ${vids.length}편 합계`;' in TRAFFIC
      and "— 0" not in TRAFFIC)
check("I4 전단지 — 제휴사 비교는 값 있는 것만(미확인·0건·표본 0건 반복 제거) · 없으면 '제휴사 비교 — 값 쌓는 중'",
      'function flyerNumOrNull(v)' in FLYER
      and 'if (posts !== null) nums.push(`게시 ${flyerInt(posts)}건`);' in FLYER
      and 'if (views !== null) nums.push(`조회 ${flyerViews(views, viewsWaiting)}`);' in FLYER
      and 'if (clicks !== null) nums.push(`클릭 ${flyerInt(clicks)}`);' in FLYER
      and 'if (revenue !== null) nums.push(`수익 ${flyerWon(revenue)}`);' in FLYER
      and 'empty.textContent = "제휴사 비교 — 값 쌓는 중";' in FLYER
      and '게시 ${flyerInt(bp.posts ?? ap.posts)}건 · 조회 ${flyerViews(bp.views, viewsWaiting)} · 클릭 ${flyerNum(bp.clicks)} · 수익 ${flyerWon(bp.revenue_krw)}' not in FLYER
      and "아직 제휴사별 숫자가 없어요." not in FLYER)
check("I5 전단지 — 확인 대기 카드는 제목·배지·날짜·경과시간만 · 누를 수 없는 버튼·빈 미리보기 제거 · 게시 완료 시각 유지",
      'function flyerElapsed(iso)' in FLYER and 'span.textContent = elapsed;' in FLYER
      and 'const elapsed = flyerElapsed(it.waiting_since);' in FLYER
      and 'if (mins < 60) return `${mins}분째`;' in FLYER and 'return `${hours}시간째`;' in FLYER
      and 'when.textContent = shortWhen(it.posted_at);' in FLYER
      and 'if (!href) return null;' in FLYER and 'b.disabled' not in FLYER
      and 'flyer-thumb-empty' not in FLYER and 'flyerThumbFallback' not in FLYER
      and 'img.onerror = () => img.remove();' in FLYER
      and 'if (btns.children.length) info.append(btns);' in FLYER)
check("I6 전단지 — 제휴사 확인값 1장: 수익 큰 숫자(값 있을 때만 초록 · 없으면 회색 미확인) · 클릭 작은 줄",
      'const rev = flyerNumOrNull(fl.est_revenue_krw);' in FLYER
      and 'revEl.classList.toggle("val-ok", rev !== null && rev > 0);' in FLYER
      and 'revEl.classList.toggle("val-muted", rev === null || !(rev > 0));' in FLYER
      and 'if (clickEl) clickEl.textContent = `클릭 ${flyerNum(fl.partner_clicks)}`;' in FLYER)
check("I7 css/base.css — 핵심 숫자 19→27px · 4색 뜻 고정(초록 확정 / 회색 없음 / 파랑 진행) · 최소 12px · 예상 수익 초록 금지",
      ".stat strong { font-size: 27px;" in BASE_CSS and ".stat span { display: block; font-size: 12.5px;" in BASE_CSS
      and ".stat strong.val-ok { color: var(--ok); }" in BASE_CSS and ".stat strong.val-muted { color: var(--muted); }" in BASE_CSS
      and ".stat strong.val-brand { color: var(--brand); }" in BASE_CSS
      and "#tr-ali-sub { color: var(--info); font-weight: 600; }" in BASE_CSS
      and ".eval-est { margin-left: 6px; font-size: 12px; font-weight: 700; color: var(--info);" in BASE_CSS
      and ".stat-legend { margin: -6px 2px 0; font-size: 12px;" in BASE_CSS
      and ".stat em { font-style: normal; font-size: 12px;" in BASE_CSS
      and ".stat em.stat-count { font-size: 12px;" in BASE_CSS
      and ".eval-k { font-size: 12px;" in BASE_CSS)
check("I8 버튼 균일 — 전단지 바로가기 고정 폭 104px 플렉스 줄바꿈(CD1b) · 라벨 단축(원래 이름 title) · 높이 32px · 좁은 화면 라벨 전체 줄",
      ".quick-links-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }" in CSS
      and ".quick-links a.quick-link { flex: 0 0 104px; width: 104px; padding: 6px 10px; font-size: 12px; }" in CSS
      and "min-height: 32px; padding: 4px 8px; font-size: 12.5px;" in CSS
      and "@media (max-width: 900px)" in CSS and ".quick-links-label { flex: 1 0 100%; }" in CSS
      and 'class="quick-links-row quick-links-row-7"' in IDX
      and "grid-template-columns: 76px repeat" not in CSS)
check("I9 css/flyer.css — 최소 12px · 경과시간 .flyer-elapsed(노랑 = 확인 대기) · 빈 미리보기 상자 제거 · flyer.css?v=5",
      ".flyer-elapsed { font-size: 12px; font-weight: 700; color: var(--warn);" in CSS
      and ".flyer-badge { display: inline-flex; align-items: center; padding: 1px 8px; border-radius: 999px; font-size: 12px;" in CSS
      and ".flyer-when { font-size: 12px;" in CSS
      and ".flyer-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; font-size: 12px;" in CSS
      and ".flyer-thumb-empty" not in CSS
      and '<link rel="stylesheet" href="css/flyer.css?v=5">' in IDX and 'css/flyer.css?v=4' not in IDX)

# ====================================================================== J. 2026-12-31 CD1b — 요약 카드 슬림 · 바로가기 버튼 고정 폭
check("J1 css/base.css — 트래픽·전단지 요약 카드 슬림(플렉스 가로 정렬 · 패딩 8px 12px · 라벨 줄 전체 · strong 1.1 · em 1.25)",
      ".page-traffic .stat-grid .stat,\n#flyer-summary .stat { display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 8px; padding: 8px 12px; }" in BASE_CSS
      and ".page-traffic .stat-grid .stat > span:first-child,\n#flyer-summary .stat > span:first-child { flex: 1 0 100%; line-height: 1.3; }" in BASE_CSS
      and ".page-traffic .stat-grid .stat > strong,\n#flyer-summary .stat > strong { line-height: 1.1; }" in BASE_CSS
      and ".page-traffic .stat-grid .stat > em,\n#flyer-summary .stat > em { margin-top: 0; line-height: 1.25; }" in BASE_CSS
      and ".page-traffic .stat-grid .stat > em.stat-count { margin-top: 0; padding-top: 0; border-top: 0; }" in BASE_CSS
      and ".page-traffic .stat-grid .stat > .delta-line:empty,\n#flyer-summary .stat > .delta-line:empty { display: none; }" in BASE_CSS)
check("J2 css/base.css — '— 0' 빈 줄 제거(슬림 요약 카드의 변동 0 칸 숨김) · 범례 컴팩트(margin -6px · line-height 1.3)",
      ".page-traffic .stat-grid .stat .delta.flat,\n#flyer-summary .stat .delta.flat { display: none; }" in BASE_CSS
      and ".stat-legend { margin: -6px 2px 0; font-size: 12px; line-height: 1.3; color: var(--muted); }" in BASE_CSS)
check("J3 css/flyer.css — 바로가기 고정 폭(104px · padding 6px 10px) · 플렉스 줄바꿈 · 1fr 가로 늘림 해제 · 3D .btn 클래스 유지",
      ".quick-links a.quick-link { flex: 0 0 104px; width: 104px; padding: 6px 10px; font-size: 12px; }" in CSS
      and ".quick-links-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }" in CSS
      and ".quick-links-label { flex: 0 0 76px;" in CSS
      and ".quick-links-label { flex: 1 0 100%; }" in CSS
      and "grid-template-columns: repeat(auto-fit" not in CSS
      and IDX.count('class="btn small quick-link"') == 11)
check("J4 index.html — css/base.css?v=6 · css/flyer.css?v=5 (CD1b 캐시 버프 · 옛 버전 잔존 0)",
      'css/base.css?v=6' in IDX and 'css/base.css?v=5' not in IDX
      and 'css/flyer.css?v=5' in IDX and 'css/flyer.css?v=4' not in IDX)
check("J5 CD1b 는 CSS·index.html 만(JS·SQL 0) — 채널 카드 '열기 ↗' 버튼은 quick-links 밖이라 폭 영향 0",
      "open.className = \"btn small quick-link ch-open\";" in TRAFFIC
      and ".quick-links a.quick-link {" in CSS and "\na.quick-link {" in CSS
      and "ch-open" in TRAFFIC)

# ====================================================================== K. 2026-12-31 FB — 채널별 보기 버튼 · 배정 배지 · 게시일자 묶음
check("K1 채널 게시 링크 — 티스토리(commadealnote.tistory.com/숫자)만 허용 · http·다른 호스트·숫자 아님·.. 는 None",
      R._safe_post_url("https://commadealnote.tistory.com/12", "tistory") == "https://commadealnote.tistory.com/12"
      and R._safe_post_url("http://commadealnote.tistory.com/12", "tistory") is None
      and R._safe_post_url("https://evil.example/12", "tistory") is None
      and R._safe_post_url("https://commadealnote.tistory.com/manage", "tistory") is None
      and R._safe_post_url("https://commadealnote.tistory.com/1/../x", "tistory") is None
      and R._safe_post_url("https://commadealnote.tistory.com/12?utm_source=x", "tistory") is None
      and R._safe_post_url("https://commadealnote.tistory.com/12/extra", "tistory") is None)
check("K2 채널 게시 링크 — 네이버(blog.naver.com·m.blog.naver.com/kangbh74/숫자)만 · 다른 호스트·다른 블로그ID·쿼리·# 는 None",
      R._safe_post_url("https://blog.naver.com/kangbh74/223456789", "naver") == "https://blog.naver.com/kangbh74/223456789"
      and R._safe_post_url("https://m.blog.naver.com/kangbh74/1", "naver") == "https://m.blog.naver.com/kangbh74/1"
      and R._safe_post_url("https://evil.example/kangbh74/1", "naver") is None
      and R._safe_post_url("https://blog.naver.com", "naver") is None
      and R._safe_post_url("https://blog.naver.com/otherid/223456789", "naver") is None
      and R._safe_post_url("https://blog.naver.com/kangbh74/223456789?x=1", "naver") is None
      and R._safe_post_url("https://m.blog.naver.com/kangbh74/1#top", "naver") is None)
check("K3 채널 게시 링크 — Pinterest 는 /pin/숫자 링크만 · 보드 주소·쿼리·다른 호스트는 None(화면은 보드 버튼으로 보낸다)",
      R._safe_post_url("https://www.pinterest.com/pin/123456789/", "pinterest") == "https://www.pinterest.com/pin/123456789/"
      and R._safe_post_url("https://kr.pinterest.com/pin/1/", "pinterest") == "https://kr.pinterest.com/pin/1/"
      and R._safe_post_url("https://www.pinterest.com/comma_dealnote/", "pinterest") is None
      and R._safe_post_url("https://evil.example/pin/1/", "pinterest") is None
      and R._safe_post_url("https://www.pinterest.com/pin/123456789/?utm=1", "pinterest") is None
      and R._safe_post_url("https://www.pinterest.com/pin/abc/", "pinterest") is None)
check("K4 채널과 링크가 다르면 None — threads_a 는 threads /post/ 만 · tistory 에 threads 링크는 None · 빈 채널은 threads 만 · 모르는 채널은 ''",
      R._safe_post_url("https://www.threads.com/@a/post/XYZ", "threads_a") == "https://www.threads.com/@a/post/XYZ"
      and R._safe_post_url("https://commadealnote.tistory.com/3", "threads_a") is None
      and R._safe_post_url("https://www.threads.com/@a/post/XYZ", "tistory") is None
      and R._safe_post_url("https://www.threads.com/@a/post/XYZ", "") == "https://www.threads.com/@a/post/XYZ"
      and R._deliver_channel("tistory") == "tistory" and R._deliver_channel("bogus") == ""
      and R._deliver_channel(None) == "")
TISTORY_ROW = row_ins([{"partner": "coupang_travel", "title": "티스토리 게시 건", "status": "posted", "card_path": "",
                        "media_path": "", "posted_url": "https://commadealnote.tistory.com/4", "deliver_channel": "tistory",
                        "posted_at": "2026-12-29T15:00:00+09:00", "updated_at": "2026-12-29T15:01:00+09:00",
                        "created_at": "2026-12-29T14:00:00+09:00", "hub_active": True, "as_of": "2026-12-29"}])
tl = R.recent_flyers(FakeDB([("from public.flyer_items order by", TISTORY_ROW)]), NOW, repo_root=str(HERE))
check("K5 게시 완료 티스토리 건 — deliver_channel tistory · posted_url 티스토리 링크 · threads_url None",
      len(tl) == 1 and tl[0].get("deliver_channel") == "tistory"
      and tl[0].get("posted_url") == "https://commadealnote.tistory.com/4"
      and tl[0].get("threads_url") is None, tl)
check("K6 flyer.js — 채널별 보기 버튼(Threads 보기 · 티스토리 보기 · 네이버 보기 · Pinterest 보기/보드 보기) · 채널 정규 경로 검증(쿼리·# 거부)",
      all(s in FLYER for s in ('"Threads 보기"', '"티스토리 보기"', '"네이버 보기"', '"Pinterest 보기"'))
      and 'const PINTEREST_BOARD_VIEW = "Pinterest 보드 보기";' in FLYER
      and 'Pinterest 보드(게시물 아님) 열기' in FLYER and 'Pinterest에서 핀 보기' in FLYER
      and 'const PINTEREST_BOARD = "https://www.pinterest.com/comma_dealnote/";' in FLYER
      and 'function flyerSafePostUrl(v, ch)' in FLYER
      and 'if (s.includes("?") || s.includes("#")) return "";' in FLYER
      and 'commadealnote\\.tistory\\.com' in FLYER and 'kangbh74' in FLYER and 'pinterest\\.com\\/pin\\/\\d+' in FLYER
      and 'flyerLinkBtn(CHANNEL_VIEW[ch], flyerSafePostUrl(it.posted_url, ch), "post"' in FLYER
      and 'flyerLinkBtn(PINTEREST_BOARD_VIEW, PINTEREST_BOARD, "post"' in FLYER)
check("K7 flyer.js — 확인 대기·게시 대기 카드에 배정 채널 배지(Pinterest 대기 · 티스토리 대기 · Threads 대기 · 배정 전)",
      'const WAIT_STATUS = { draft: 1, ready: 1, queued: 1, posting: 1, partial: 1 };' in FLYER
      and 'waitBadge.textContent = CHANNEL_LABEL[wch] ? `${CHANNEL_LABEL[wch]} 대기` : "배정 전";' in FLYER
      and 'threads_a: "Threads", threads_b: "Threads", tistory: "티스토리", pinterest: "Pinterest", naver: "네이버"' in FLYER
      and 'meta.append(waitBadge);' in FLYER)
check("K8 flyer.js — 게시일자별 묶음(게시·확인 대기 먼저 → 오늘 → 어제 → 그 이전 날짜 최신순 → 그 밖) · 닫힌 상태 집합 · 묶음 머리글에 건수",
      'const WAIT_GROUP_LABEL = "게시·확인 대기";' in FLYER and 'const OTHER_GROUP_LABEL = "그 밖";' in FLYER
      and 'if (WAIT_STATUS[st]) { wait.push(it); continue; }' in FLYER
      and 'if (other.length) groups.push({ key: "other", label: OTHER_GROUP_LABEL, items: other });' in FLYER
      and 'if (day === today) return `오늘 (${short})`;' in FLYER
      and 'if (day === yday) return `어제 (${short})`;' in FLYER
      and 'function flyerRecentGroups(recent)' in FLYER
      and 'count.textContent = `· ${g.items.length}건`;' in FLYER
      and 'day.className = "flyer-day";' in FLYER)
check("K9 css/flyer.css — 묶음 머리글 .flyer-day(그리드 한 줄 전체 · 첫 묶음 위 줄 없음) · flyer.css?v=5 · tabs.js flyer.js?v=5",
      ".flyer-day { grid-column: 1 / -1;" in CSS and ".flyer-day:first-child {" in CSS
      and "css/flyer.css?v=5" in IDX and "flyer.js?v=5" in TABS)

# ====================================================================== 결과
if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
