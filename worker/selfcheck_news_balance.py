# -*- coding: utf-8 -*-
"""selfcheck_news_balance.py — 뉴스 판독 채널별 균형 리미트(등대 5 · 벡터 5) + news_seen 보완 + last_run_at 시간 컷 + 회차별 고정 시간 창 자체 점검 (DB·네트워크 없음).
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import inspect
import json
import os
import re
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_routine_handlers as H  # noqa: E402
from mw_core import KST  # noqa: E402

_REAL_NEWS_TRAFFIC = H._news_traffic   # 2026-12-25 NW-2: _install_mocks 가 가짜로 바꾸기 전 진짜 함수

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


NOW = datetime(2026, 12, 22, 13, 0, tzinfo=KST)
RUN_DATE = NOW.date().isoformat()


class FakeDB:
    def q(self, sql):
        return []


def _ctx(now, slot_key=None):
    """slot_key 미지정 → 고정 창 슬롯이 아닌 테스트·수동 호출(12h/last_run_at 폴백 경로)."""
    ctx = {"db": FakeDB(), "slot": {}, "run_date": now.date().isoformat(), "now": now}
    if slot_key:
        ctx["slot_key"] = slot_key
    return ctx


def _ent(title, pub, idx):
    return {"title": title, "pub": pub, "idx": idx}


LIGHTHOUSE_Q = [q for g, q in H.NEWS_QUERIES if g == "등대지기"]
VECTOR_Q = [q for g, q in H.NEWS_QUERIES if g == "벡터"]


def _build_query_map(lh_entries, vec_entries):
    """항목을 NEWS_QUERIES 각 쿼리에 고르게 배분 → 쿼리별 RSS mock."""
    qmap = {}

    def spread(queries, entries):
        base, extra = divmod(len(entries), len(queries))
        pos = 0
        for qi, q in enumerate(queries):
            n = base + (1 if qi < extra else 0)
            qmap.setdefault(q, []).extend(entries[pos:pos + n])
            pos += n
        if pos < len(entries):
            qmap.setdefault(queries[-1], []).extend(entries[pos:])

    spread(LIGHTHOUSE_Q, lh_entries)
    spread(VECTOR_Q, vec_entries)
    return qmap


PROMPTS = []
_STATE = {"patched": False}


def _install_mocks(query_map):
    """_rss_items·_llm·_news_traffic·insert_reply 를 mock 으로 교체."""
    PROMPTS.clear()

    def fake_rss(url, timeout=20):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
        return [{"title": e["title"], "link": f"https://news.google.com/rss/articles/test-{e['idx']}",
                 "published": e["pub"], "summary": "", "source_url": ""} for e in query_map.get(query, [])]

    def fake_llm(persona, prompt, key=None, max_tokens=None):
        PROMPTS.append(prompt)
        return ("[등대지기] 겨울철 난방비 지원 확대 — 한파 대비 지원\n"
                "[벡터 라이더 랩] 배달 수수료 개편 논의 — 라이더 영향", "mock:llm")

    def fake_traffic(db, cand, conf, now, mentions=0):
        return {"passed": False, "reason": "mock_traffic_low", "channel": cand.get("channel")}

    H._rss_items = fake_rss
    H._llm = fake_llm
    H._news_traffic = fake_traffic
    H._decode_gnews_url = lambda link, timeout=15: ""      # N3: 원문 링크 해제·요약 보강은 실 네트워크 — 테스트에선 끈다
    H._news_article_text = lambda url, timeout=15: ""
    if not _STATE["patched"]:
        H.insert_reply = lambda *a, **k: None
        _STATE["patched"] = True


def _use_dir(path: Path):
    H.ROUTINE_DIR = path
    H.STATE_DIR = path


def _listing_lines(prompt):
    m = re.search(r"오늘 수집한 뉴스 제목·원문 요약:\n(.*?)\n\n이 중", prompt, re.S)
    return [ln for ln in m.group(1).splitlines() if ln.strip()] if m else []


def _group_marks(lines):
    return (sum(1 for ln in lines if "[등대지기]" in ln),
            sum(1 for ln in lines if "[벡터]" in ln))


def _key(idx):
    return H._hash(f"https://news.google.com/rss/articles/test-{idx}")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ================================================================ 1) 순수 함수 _pick_news_balanced
# 2026-12-27 B-5: 상한 5 → 12 · 채널 라운드로빈 + 채널별 published 최신순(없음·실패는 맨 뒤 · 동률은 원래 순서)
check("max per channel = 12", H.NEWS_MAX_PER_CHANNEL == 12)
check("article fetch max = 12", H.NEWS_ARTICLE_FETCH_MAX == 12)
mix = ([{"key": f"L{i}", "group": "등대지기"} for i in range(15)]
       + [{"key": f"V{i}", "group": "벡터"} for i in range(10)])
picked = H._pick_news_balanced(mix)
check("balanced 15L+10V -> 12L+10V = 22건", len(picked) == 22
      and sum(1 for x in picked if x["group"] == "등대지기") == 12
      and sum(1 for x in picked if x["group"] == "벡터") == 10, f"picked={len(picked)}")
# published 가 모두 있으면 질의 순서와 무관하게 같은 결과(최신순 · 라운드로빈)
mix_pub = ([{"key": f"L{i}", "group": "등대지기", "published": (NOW - timedelta(minutes=i)).isoformat()} for i in range(15)]
           + [{"key": f"V{i}", "group": "벡터", "published": (NOW - timedelta(minutes=i)).isoformat()} for i in range(10)])
picked_pub = H._pick_news_balanced(mix_pub)
picked_pub_rev = H._pick_news_balanced(list(reversed(mix_pub)))
check("balanced published order-independent (질의 순서 무관 · 같은 순서 22건)",
      len(picked_pub) == 22 and [x["key"] for x in picked_pub] == [x["key"] for x in picked_pub_rev],
      f"len={len(picked_pub)}/{len(picked_pub_rev)}")
mix3 = ([{"key": f"L{i}", "group": "등대지기"} for i in range(12)]
        + [{"key": f"V{i}", "group": "벡터"} for i in range(12)]
        + [{"key": f"G{i}", "group": "오늘의 한 장"} for i in range(12)])
picked3 = H._pick_news_balanced(mix3)
head12 = picked3[:H.NEWS_ARTICLE_FETCH_MAX]
check("round-robin: 3채널 각 12건 → 36건 · 선두 12건 4/4/4",
      len(picked3) == 36
      and sum(1 for x in head12 if x["group"] == "등대지기") == 4
      and sum(1 for x in head12 if x["group"] == "벡터") == 4
      and sum(1 for x in head12 if x["group"] == "오늘의 한 장") == 4,
      f"len={len(picked3)} head={[x['key'] for x in head12]}")
_pub_mix = [
    {"key": "old", "group": "벡터", "published": (NOW - timedelta(hours=3)).isoformat()},
    {"key": "new", "group": "벡터", "published": (NOW - timedelta(minutes=5)).isoformat()},
    {"key": "mid", "group": "벡터", "published": (NOW - timedelta(hours=1)).isoformat()},
]
check("published 최신순 정렬", [x["key"] for x in H._pick_news_balanced(_pub_mix)] == ["new", "mid", "old"],
      str([x["key"] for x in H._pick_news_balanced(_pub_mix)]))
_pub_bad = [
    {"key": "bad", "group": "벡터", "published": "not-a-date"},
    {"key": "empty", "group": "벡터", "published": ""},
    {"key": "ok1", "group": "벡터", "published": (NOW - timedelta(hours=2)).isoformat()},
    {"key": "ok2", "group": "벡터", "published": (NOW - timedelta(hours=1)).isoformat()},
    {"key": "none", "group": "벡터"},
]
check("published 빈 값·파싱 실패·없음 → 맨 뒤(제외 아님)",
      [x["key"] for x in H._pick_news_balanced(_pub_bad)] == ["ok2", "ok1", "bad", "empty", "none"],
      str([x["key"] for x in H._pick_news_balanced(_pub_bad)]))
_pub_tie = [
    {"key": "t1", "group": "등대지기", "published": NOW.isoformat()},
    {"key": "t2", "group": "등대지기", "published": NOW.isoformat()},
    {"key": "t3", "group": "등대지기", "published": NOW.isoformat()},
]
check("published 동점 → 원래 입력 순서",
      [x["key"] for x in H._pick_news_balanced(_pub_tie)] == ["t1", "t2", "t3"])
_pub_fut = [
    {"key": "now", "group": "벡터", "published": NOW.isoformat()},
    {"key": "future", "group": "벡터", "published": (NOW + timedelta(hours=1)).isoformat()},
    {"key": "past", "group": "벡터", "published": (NOW - timedelta(hours=1)).isoformat()},
]
check("미래 시각 → 최신순 앞",
      [x["key"] for x in H._pick_news_balanced(_pub_fut)] == ["future", "now", "past"])
picked_v = H._pick_news_balanced([{"key": f"V{i}", "group": "벡터"} for i in range(20)])
check("vector only capped 12", len(picked_v) == 12 and all(x["group"] == "벡터" for x in picked_v))
check("empty -> []", H._pick_news_balanced([]) == [])

# ================================================================ 2) 시나리오 A — 첫 실행(12h 기본 창) 25건 → 등대 5 + 벡터 5, seen 10건만
TMP_A = Path(tempfile.mkdtemp(prefix="news_balance_a_"))
_use_dir(TMP_A)

lh_titles = [f"기초연금 인상 논의 {i:02d}차 복지 정책 변경 안내" for i in range(1, 16)]
vec_titles = [f"배달 라이더 안전 정책 발표 {i:02d}탄 - 테스트뉴스" for i in range(1, 11)]
lh_entries_a = [_ent(t, NOW - timedelta(hours=2), i + 1) for i, t in enumerate(lh_titles)]
vec_entries_a = [_ent(t, NOW - timedelta(hours=2), 16 + i) for i, t in enumerate(vec_titles)]
OLD_ENTRY = _ent("기초연금 인상 논의 옛기사 복지 정책 변경 안내", NOW - timedelta(hours=20), 100)
QMAP_A1 = _build_query_map(lh_entries_a + [OLD_ENTRY], vec_entries_a)
_install_mocks(QMAP_A1)

r1 = H.handle_news(_ctx(NOW))
check("A run1: 뮤즈 인계 0건 → status skipped", r1.get("status") == "skipped", str(r1.get("status")))
check("A run1: note 건너뜀 표시", "뮤즈 인계 0건" in r1.get("note", ""), str(r1.get("note"))[-60:])
items1 = r1.get("evidence", {}).get("items", [])
seen_a1 = _read_json(TMP_A / "news_seen.json")
lh1, vec1 = _group_marks(_listing_lines(PROMPTS[-1]))
check("A run1: 판독 목록 등대 12 + 벡터 10 = 22건", lh1 == 12 and vec1 == 10 and len(items1) == 22,
      f"lh={lh1} vec={vec1} items={len(items1)}")
check("A run1: 첫 실행 12h 기본 창 — 20시간 전 기사 제외, 25건만 fresh",
      r1.get("evidence", {}).get("new") == 25 and _key(100) not in seen_a1,
      f"new={r1.get('evidence', {}).get('new')}")
leftover_keys = ({_key(i) for i in range(1, 16)} | {_key(i) for i in range(16, 26)}) - {it["key"] for it in items1}
check("A run1: seen = 선택 22키만 · 나머지 3키 미기록 유지",
      len(seen_a1) == 22 and {it["key"] for it in items1} == set(seen_a1)
      and len(leftover_keys) == 3 and all(k not in seen_a1 for k in leftover_keys),
      f"seen={len(seen_a1)} leftover={len(leftover_keys)}")
lr1 = _read_json(TMP_A / "news_last_run.json").get("last_run_at")
check("A run1: last_run_at = 성공 시각 기록", lr1 == NOW.isoformat(), str(lr1))

# ================================================================ 3) 시나리오 A run2 — last_run_at(13:00) 이후 새 기사 8건만 통과, 이전 기사(미판독 15건 포함)는 제외
NOW2 = NOW + timedelta(hours=4)   # 17:00
new_lh = [_ent(f"기초연금 인상 논의 신규 {i:02d}차 복지 정책 변경 안내", NOW2 - timedelta(hours=2), 25 + i)
          for i in range(1, 5)]
new_vec = [_ent(f"배달 라이더 안전 정책 신규 {i:02d}탄 - 테스트뉴스", NOW2 - timedelta(hours=2), 30 + i)
           for i in range(1, 5)]
QMAP_A2 = _build_query_map(lh_entries_a + [OLD_ENTRY] + new_lh, vec_entries_a + new_vec)
_install_mocks(QMAP_A2)

r2 = H.handle_news(_ctx(NOW2))
items2 = r2.get("evidence", {}).get("items", [])
lines2 = _listing_lines(PROMPTS[-1])
lh2, vec2 = _group_marks(lines2)
seen_a2 = _read_json(TMP_A / "news_seen.json")
check("A run2: last_run_at 이후 신규 8건만 fresh → 등대 4 + 벡터 4",
      r2.get("evidence", {}).get("new") == 8 and lh2 == 4 and vec2 == 4 and len(items2) == 8,
      f"new={r2.get('evidence', {}).get('new')} lh={lh2} vec={vec2}")
check("A run2: last_run_at 이전 기사(11:00)는 미판독 15건까지 전부 제외",
      all("신규" in ln for ln in lines2) and not ({it["key"] for it in items2} & leftover_keys))
check("A run2: seen 누적 22 + 8 = 30", len(seen_a2) == 30, f"seen={len(seen_a2)}")
check("A run2: last_run_at = NOW2", _read_json(TMP_A / "news_last_run.json").get("last_run_at") == NOW2.isoformat())

# ================================================================ 4) 시나리오 B — 필터 제외(dropped)만 seen 기록 · 컷에 걸린 건 미기록 · 다음 회차 시간 컷 제외
TMP_B = Path(tempfile.mkdtemp(prefix="news_balance_b_"))
_use_dir(TMP_B)
(TMP_B / "news_topics.json").write_text(json.dumps({
    "version": 1,
    "topics": [{"channel": "lighthouse", "title": "국민연금 수령 연령 변경 논의", "date": RUN_DATE,
                "status": "blocked", "strikes": 1}],
    "blacklist": []}, ensure_ascii=False), encoding="utf-8")

lh_b = [
    "기초연금 인상 논의 A안 복지 정책 변경 안내",          # 통과 → 판독
    "국민연금 수령 연령 변경 논의 - 테스트언론",             # duplicate_7d
    "서울시 기초연금 추가 지원 신청 안내",                  # target_exclude:서울시
    "기초생활수급 지원금 확대 — 유튜브 구독자 이벤트",       # meta_topic:구독자
    "기초연금 지급 대상 확대 검토 — 복지부 발표",           # 통과 → 판독
    "국민연금 제도 변경 토론회 개최 안내",                  # 상한 12 확대 후 포함 → 판독 (3번째)
    "어르신 건강검진 무료 대상 확대 안내",                  # 신규 후보 keyword 탈락(수집 제외) → 미기록
]
vec_b = [
    "배달 수수료 조정 논의 01탄 - 테스트뉴스",
    "배달 라이더 산재보험 확대 02탄 - 테스트뉴스",
    "이륜차 안전 정책 발표 03탄 - 테스트뉴스",
]
entries_b = ([_ent(t, NOW - timedelta(hours=2), i + 1) for i, t in enumerate(lh_b)]
             + [_ent(t, NOW - timedelta(hours=2), 100 + i) for i, t in enumerate(vec_b)])
QMAP_B = _build_query_map([e for e in entries_b if e["idx"] < 100], [e for e in entries_b if e["idx"] >= 100])
_install_mocks(QMAP_B)

rb = H.handle_news(_ctx(NOW))
items_b = rb.get("evidence", {}).get("items", [])
dropped_b = rb.get("evidence", {}).get("dropped", [])
seen_b = _read_json(TMP_B / "news_seen.json")
lh_bm, vec_bm = _group_marks(_listing_lines(PROMPTS[-1]))
check("B: 필터 뒤 판독 목록 = 등대 3 + 벡터 3 = 6건", lh_bm == 3 and vec_bm == 3 and len(items_b) == 6,
      f"lh={lh_bm} vec={vec_bm} items={len(items_b)}")
reasons = [d.get("reason", "") for d in dropped_b]
check("B: dropped 3건 사유(target_exclude·meta_topic·duplicate_7d)",
      len(dropped_b) == 3
      and any(r.startswith("target_exclude:서울시") for r in reasons)
      and any(r.startswith("meta_topic:구독자") for r in reasons)
      and "duplicate_7d" in reasons, str(reasons))
check("B: seen = 판독 6건 + 제외 3건 = 9키", len(seen_b) == 9, f"seen={len(seen_b)}")
unseen_b = [k for k in (_key(6), _key(7)) if k not in seen_b]
check("B: keyword 탈락 1건은 seen 미기록 유지", len(unseen_b) == 1, f"unseen={len(unseen_b)}")

rb2 = H.handle_news(_ctx(NOW + timedelta(hours=1)))   # 14:00 — 11:00 기사는 last_run_at(13:00) 이전
check("B run2: 시간 컷으로 이전 기사 전부 제외 → 새 이슈 없음",
      "없음" in rb2.get("note", "") and rb2.get("evidence", {}).get("new") == 0, str(rb2.get("note"))[:80])
check("B run2: 새 이슈 없음 → status skipped", rb2.get("status") == "skipped", str(rb2.get("status")))

# ================================================================ 5) 시나리오 C — 4줄 이하 후보는 그대로(과소 선별 없음)
TMP_C = Path(tempfile.mkdtemp(prefix="news_balance_c_"))
_use_dir(TMP_C)
QMAP_C = _build_query_map([_ent(t, NOW - timedelta(hours=2), i + 1) for i, t in enumerate(lh_titles[:3])],
                          [_ent(t, NOW - timedelta(hours=2), 50 + i) for i, t in enumerate(vec_titles[:2])])
_install_mocks(QMAP_C)
H.handle_news(_ctx(NOW))
lh_c, vec_c = _group_marks(_listing_lines(PROMPTS[-1]))
check("C: 3L+2V → 그대로 3L+2V=5건", lh_c == 3 and vec_c == 2, f"lh={lh_c} vec={vec_c}")

# ================================================================ 6) 시나리오 D — last_run_at 경계: 이후 기사만 통과, 이전 기사 제외
TMP_D = Path(tempfile.mkdtemp(prefix="news_balance_d_"))
_use_dir(TMP_D)
LAST_D = NOW - timedelta(hours=2)   # 11:00
(TMP_D / "news_last_run.json").write_text(json.dumps({"last_run_at": LAST_D.isoformat()}), encoding="utf-8")
lh_d = [
    _ent("기초연금 인상 논의 D1안 복지 정책 변경 안내", NOW - timedelta(hours=1), 201),     # 12:00 → 통과
    _ent("기초연금 인상 논의 D2안 복지 정책 변경 안내", NOW - timedelta(minutes=90), 202),   # 11:30 → 통과
    _ent("기초연금 인상 논의 D3안 복지 정책 변경 안내", NOW - timedelta(hours=2, minutes=1), 203),   # 10:59 → 제외
    _ent("기초연금 인상 논의 D4안 복지 정책 변경 안내", NOW - timedelta(hours=3), 204),      # 10:00 → 제외
]
vec_d = [
    _ent("배달 라이더 안전 정책 D1탄 - 테스트뉴스", LAST_D, 205),                             # 11:00 정각 → 통과(경계 포함)
    _ent("배달 라이더 안전 정책 D2탄 - 테스트뉴스", NOW - timedelta(hours=2, minutes=1), 206),  # 10:59 → 제외
]
QMAP_D = _build_query_map(lh_d, vec_d)
_install_mocks(QMAP_D)
rd = H.handle_news(_ctx(NOW))
items_d = rd.get("evidence", {}).get("items", [])
lines_d = _listing_lines(PROMPTS[-1])
joined = "\n".join(lines_d)
lh_dm, vec_dm = _group_marks(lines_d)
check("D: last_run_at(11:00) 이후 기사만 통과 — 등대 2 + 벡터 1 = 3건",
      rd.get("evidence", {}).get("new") == 3 and lh_dm == 2 and vec_dm == 1 and len(items_d) == 3,
      f"new={rd.get('evidence', {}).get('new')} lh={lh_dm} vec={vec_dm}")
check("D: 이전 기사(D3 10:59·D4 10:00·벡터 D2 10:59) 목록에서 제외",
      len(lines_d) == 3 and "D1안" in joined and "D2안" in joined and "D1탄" in joined
      and "D3" not in joined and "D4" not in joined and "D2탄" not in joined, joined)
check("D: last_run_at = NOW 갱신", _read_json(TMP_D / "news_last_run.json").get("last_run_at") == NOW.isoformat())

# ================================================================ 7) 시나리오 E — last_run_at 이 12시간보다 오래되면 12시간 기본 창으로 폴백
TMP_E = Path(tempfile.mkdtemp(prefix="news_balance_e_"))
_use_dir(TMP_E)
(TMP_E / "news_last_run.json").write_text(
    json.dumps({"last_run_at": (NOW - timedelta(hours=20)).isoformat()}), encoding="utf-8")
lh_e = [
    _ent("기초연금 인상 논의 E1안 복지 정책 변경 안내", NOW - timedelta(hours=11), 301),   # 02:00 → 통과
    _ent("기초연금 인상 논의 E2안 복지 정책 변경 안내", NOW - timedelta(hours=14), 302),   # 전날 23:00 → 제외(12h 초과)
]
QMAP_E = _build_query_map(lh_e, [])
_install_mocks(QMAP_E)
re_ = H.handle_news(_ctx(NOW))
items_e = re_.get("evidence", {}).get("items", [])
check("E: last_run_at 20h 전 → 12h 기본 창 폴백(11h 전만 통과)",
      re_.get("evidence", {}).get("new") == 1 and len(items_e) == 1 and "E1" in items_e[0]["title"],
      f"new={re_.get('evidence', {}).get('new')} items={[it['title'] for it in items_e]}")

# ================================================================ 8) 시나리오 F — 회차별 고정 시간 창(KST, 당일)
# F0) 고정 창 정의
check("F0: NEWS_SLOT_WINDOWS 새 키 3개(0900·1300·1800) + 전환기 옛 키 2개(0915·2015) 호환", set(H.NEWS_SLOT_WINDOWS) == {"news-0900", "news-1300", "news-1800", "news-0915", "news-2015"}
      and H._news_slot_window("news-0900", "2026-12-22") == (datetime(2026, 12, 22, 1, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 8, 59, 59, tzinfo=KST))
      and H._news_slot_window("news-1800", "2026-12-22") == (datetime(2026, 12, 22, 13, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 19, 59, 59, tzinfo=KST))
      and H._news_slot_window("news-0915", "2026-12-22") == (datetime(2026, 12, 22, 1, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 8, 59, 59, tzinfo=KST))
      and H._news_slot_window("news-0915", "2026-12-22") == (datetime(2026, 12, 22, 1, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 8, 59, 59, tzinfo=KST))
      and H._news_slot_window("news-1300", "2026-12-22") == (datetime(2026, 12, 22, 9, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 12, 59, 59, tzinfo=KST))
      and H._news_slot_window("news-2015", "2026-12-22") == (datetime(2026, 12, 22, 13, 0, 0, tzinfo=KST),
                                                             datetime(2026, 12, 22, 19, 59, 59, tzinfo=KST))
      and H._news_slot_window("partner-2045", "2026-12-22") is None
      and H._news_slot_window("", "2026-12-22") is None, str(H._news_slot_window("news-1300", "2026-12-22")))


def _kt(h, m, s=0, day=22):
    return datetime(2026, 12, day, h, m, s, tzinfo=KST)

# F1) news-0915 — 18:46 밀려 실행돼도 당일 01:00:00~08:59:59 만(이전 회차 last_run_at 무시)
TMP_F1 = Path(tempfile.mkdtemp(prefix="news_balance_f1_"))
_use_dir(TMP_F1)
(TMP_F1 / "news_last_run.json").write_text(json.dumps({"last_run_at": _kt(12, 30).isoformat()}), encoding="utf-8")
lh_f1 = [
    _ent("기초연금 인상 논의 F1-0059 복지 정책 변경 안내", _kt(0, 59), 401),            # 00:59 → 제외
    _ent("기초연금 인상 논의 F1-0100 복지 정책 변경 안내", _kt(1, 0), 402),             # 01:00 → 포함
    _ent("기초연금 인상 논의 F1-085959 복지 정책 변경 안내", _kt(8, 59, 59), 403),      # 08:59:59 → 포함
    _ent("기초연금 인상 논의 F1-0900 복지 정책 변경 안내", _kt(9, 0), 404),             # 09:00 → 13시 차(제외)
    _ent("기초연금 인상 논의 F1-125959 복지 정책 변경 안내", _kt(12, 59, 59), 405),     # 제외
    _ent("기초연금 인상 논의 F1-1300 복지 정책 변경 안내", _kt(13, 0), 406),            # 20시 차(제외)
    _ent("기초연금 인상 논의 F1-195959 복지 정책 변경 안내", _kt(19, 59, 59), 407),     # 제외
    _ent("기초연금 인상 논의 F1-2000 복지 정책 변경 안내", _kt(20, 0), 408),            # 20:00 → 제외
    _ent("기초연금 인상 논의 F1-PREV 복지 정책 변경 안내", _kt(23, 0, day=21), 409),    # 전날 → 제외
]
_install_mocks(_build_query_map(lh_f1, []))
rf1 = H.handle_news(_ctx(_kt(18, 46), "news-0915"))
items_f1 = rf1.get("evidence", {}).get("items", [])
joined_f1 = "\n".join(it["title"] for it in items_f1)
check("F1 news-0915: 18:46 늦게 실행돼도 01:00:00·08:59:59 2건만 통과(00:59·09:00·전날 등 제외)",
      rf1.get("evidence", {}).get("new") == 2 and len(items_f1) == 2
      and "F1-0100" in joined_f1 and "F1-085959" in joined_f1
      and all(tag not in joined_f1 for tag in ("F1-0059", "F1-0900", "F1-125959", "F1-1300", "F1-195959", "F1-2000", "F1-PREV")),
      f"new={rf1.get('evidence', {}).get('new')} items={[it['title'] for it in items_f1]}")

# F2) news-1300 — 09:00:00~12:59:59 (09:00 경계 포함, 13:00 제외)
TMP_F2 = Path(tempfile.mkdtemp(prefix="news_balance_f2_"))
_use_dir(TMP_F2)
lh_f2 = [
    _ent("기초연금 인상 논의 F2-0059 복지 정책 변경 안내", _kt(0, 59), 411),            # 제외
    _ent("기초연금 인상 논의 F2-0100 복지 정책 변경 안내", _kt(1, 0), 412),             # 제외
    _ent("기초연금 인상 논의 F2-085959 복지 정책 변경 안내", _kt(8, 59, 59), 413),      # 제외
    _ent("기초연금 인상 논의 F2-0900 복지 정책 변경 안내", _kt(9, 0), 414),             # 09:00 → 13시 차 포함
    _ent("기초연금 인상 논의 F2-125959 복지 정책 변경 안내", _kt(12, 59, 59), 415),     # 12:59:59 → 포함
    _ent("기초연금 인상 논의 F2-1300 복지 정책 변경 안내", _kt(13, 0), 416),            # 13:00 → 20시 차(제외)
    _ent("기초연금 인상 논의 F2-2000 복지 정책 변경 안내", _kt(20, 0), 417),            # 제외
]
_install_mocks(_build_query_map(lh_f2, []))
rf2 = H.handle_news(_ctx(_kt(12, 30), "news-1300"))
items_f2 = rf2.get("evidence", {}).get("items", [])
joined_f2 = "\n".join(it["title"] for it in items_f2)
check("F2 news-1300: 09:00:00·12:59:59 2건만 통과(08:59:59·13:00·00:59 제외)",
      rf2.get("evidence", {}).get("new") == 2 and len(items_f2) == 2
      and "F2-0900" in joined_f2 and "F2-125959" in joined_f2
      and all(tag not in joined_f2 for tag in ("F2-0059", "F2-0100", "F2-085959", "F2-1300", "F2-2000")),
      f"new={rf2.get('evidence', {}).get('new')} items={[it['title'] for it in items_f2]}")

# F3) news-2015 — 13:00:00~19:59:59 (20:00 제외, 전날 제외)
TMP_F3 = Path(tempfile.mkdtemp(prefix="news_balance_f3_"))
_use_dir(TMP_F3)
lh_f3 = [
    _ent("기초연금 인상 논의 F3-125959 복지 정책 변경 안내", _kt(12, 59, 59), 421),     # 제외
    _ent("기초연금 인상 논의 F3-1300 복지 정책 변경 안내", _kt(13, 0), 422),            # 13:00 → 20시 차 포함
    _ent("기초연금 인상 논의 F3-195959 복지 정책 변경 안내", _kt(19, 59, 59), 423),     # 19:59:59 → 포함
    _ent("기초연금 인상 논의 F3-2000 복지 정책 변경 안내", _kt(20, 0), 424),            # 20:00 → 제외
    _ent("기초연금 인상 논의 F3-PREV 복지 정책 변경 안내", _kt(23, 0, day=21), 425),    # 전날 → 제외
]
_install_mocks(_build_query_map(lh_f3, []))
rf3 = H.handle_news(_ctx(_kt(20, 15), "news-2015"))
items_f3 = rf3.get("evidence", {}).get("items", [])
joined_f3 = "\n".join(it["title"] for it in items_f3)
check("F3 news-2015: 13:00:00·19:59:59 2건만 통과(12:59:59·20:00·전날 제외)",
      rf3.get("evidence", {}).get("new") == 2 and len(items_f3) == 2
      and "F3-1300" in joined_f3 and "F3-195959" in joined_f3
      and all(tag not in joined_f3 for tag in ("F3-125959", "F3-2000", "F3-PREV")),
      f"new={rf3.get('evidence', {}).get('new')} items={[it['title'] for it in items_f3]}")

# F4) 고정 창 슬롯은 last_run_at 유무와 무관하게 자기 창만 읽는다(같은 run_date 의 창끼리 겹침 0)
TMP_F4 = Path(tempfile.mkdtemp(prefix="news_balance_f4_"))
_use_dir(TMP_F4)
(TMP_F4 / "news_last_run.json").write_text(json.dumps({"last_run_at": _kt(19, 0).isoformat()}), encoding="utf-8")
lh_f4 = [
    _ent("기초연금 인상 논의 F4-1500 복지 정책 변경 안내", _kt(15, 0), 431),            # 15:00 → 포함
    _ent("기초연금 인상 논의 F4-125959 복지 정책 변경 안내", _kt(12, 59, 59), 432),     # 이전 창 → 제외
]
_install_mocks(_build_query_map(lh_f4, []))
rf4 = H.handle_news(_ctx(_kt(20, 15), "news-2015"))
items_f4 = rf4.get("evidence", {}).get("items", [])
check("F4 news-2015: last_run_at(19:00) 있어도 고정 창 13:00~19:59:59 기준으로 15:00 기사 포함",
      rf4.get("evidence", {}).get("new") == 1 and len(items_f4) == 1 and "F4-1500" in items_f4[0]["title"],
      f"new={rf4.get('evidence', {}).get('new')} items={[it['title'] for it in items_f4]}")

# ================================================================ 9) 시나리오 G — N4: [MUSE_NEWS] 뮤즈 인계 태스크 생성 → status done
TMP_G = Path(tempfile.mkdtemp(prefix="news_balance_g_"))
_use_dir(TMP_G)
_install_mocks(_build_query_map([_ent("기초연금 인상 논의 G1 복지 정책 변경 안내", _kt(11, 30), 501)], []))
H._news_traffic = lambda db, cand, conf, now, mentions=0: {"passed": True, "channel": cand.get("channel")}
import mw_a1_meeting as M  # noqa: E402
M.run_production_meeting = lambda db, job, conf, day: {"result": "pass", "reasons": []}
_G_SQL = []


class _GDB:
    def q(self, sql):
        _G_SQL.append(sql)
        if "insert into public.tasks" in sql:
            return [{"id": "11111111-2222-3333-4444-555555555555"}]
        return []


os.environ["NEWS_HANDOFF_ENABLED"] = "1"
_ctxg = _ctx(_kt(12, 30), "news-1300")
_ctxg["db"] = _GDB()
rg = H.handle_news(_ctxg)
os.environ.pop("NEWS_HANDOFF_ENABLED", None)
check("G: [MUSE_NEWS] 뮤즈 인계 → status done", rg.get("status") == "done", str(rg.get("status")))
check("G: 선정 주제 evidence 있음", bool(rg.get("evidence", {}).get("selected")), str(rg.get("evidence", {}).get("selected")))
check("G: [MUSE_NEWS] 태스크 insert + assignee 모아", any("[MUSE_NEWS]" in x and "'모아'" in x for x in _G_SQL), str(_G_SQL[-1])[:200] if _G_SQL else "")
check("G: 인계 JSON 에 task_id·template_version·deadline_at", any("template_version" in x and "notion_row_sent_at+60" in x for x in _G_SQL))

# G2) 기능 스위치 OFF — [MUSE_NEWS] 태스크 0 · note flag_off
TMP_G2 = Path(tempfile.mkdtemp(prefix="news_balance_g2_"))
_use_dir(TMP_G2)
_install_mocks(_build_query_map([_ent("기초연금 인상 논의 G2 복지 정책 바뀐 안내", _kt(11, 40), 502)], []))
H._news_traffic = lambda db, cand, conf, now, mentions=0: {"passed": True, "channel": cand.get("channel")}
_G2_SQL = []


class _G2DB:
    def q(self, sql):
        _G2_SQL.append(sql)
        return []


os.environ["NEWS_HANDOFF_ENABLED"] = "0"
_ctxg2 = _ctx(_kt(12, 30), "news-1300")
_ctxg2["db"] = _G2DB()
rg2 = H.handle_news(_ctxg2)
os.environ.pop("NEWS_HANDOFF_ENABLED", None)
check("G2: 스위치 OFF → status skipped · note flag_off", rg2.get("status") == "skipped" and "flag_off" in rg2.get("note", ""), str(rg2.get("note"))[-80:])
check("G2: 스위치 OFF → [MUSE_NEWS] insert 0", not any("insert into public.tasks" in x for x in _G2_SQL), str(_G2_SQL)[:200])

# ================================================================ 10) 시나리오 H — 필터 뒤 0건(전부 제외) → status skipped
TMP_H = Path(tempfile.mkdtemp(prefix="news_balance_h_"))
_use_dir(TMP_H)
lh_h = [
    _ent("서울시 기초연금 추가 지원 신청 안내", NOW - timedelta(hours=1), 601),            # target_exclude:서울시
    _ent("기초연금 지급 대상 확대 — 유튜브 구독자 이벤트", NOW - timedelta(hours=1), 602),   # meta_topic:구독자
]
_install_mocks(_build_query_map(lh_h, []))
rh = H.handle_news(_ctx(NOW))
check("H: 필터 뒤 0건 → status skipped", rh.get("status") == "skipped", str(rh.get("status")))
check("H: note 필터 뒤 0건 문구", "필터 뒤 0건" in rh.get("note", ""), str(rh.get("note"))[:80])
check("H: dropped 2건", len(rh.get("evidence", {}).get("dropped", [])) == 2, str(rh.get("evidence", {}).get("dropped")))

# ================================================================ 11) 시나리오 I — 2026-12-25 NEWS-CH: 판독 세 채널(오늘의 한 장) + gakkeum 지침 주입
TMP_I = Path(tempfile.mkdtemp(prefix="news_balance_i_"))
_use_dir(TMP_I)
_install_mocks(_build_query_map([_ent("기초연금 인상 논의 I1 복지 정책 변경 안내", _kt(11, 30), 701)], []))
import mw_channel_guidance as CG  # noqa: E402


def _hint_i(db, channel, scopes=("topic",)):
    return {"lighthouse": "등대 지침", "vector": "벡터 지침", "gakkeum": "한 장 지침"}.get(channel, "")


_CG_HINT_ORIG = CG.hint
CG.hint = _hint_i
try:
    ri = H.handle_news(_ctx(_kt(12, 30), "news-1300"))
finally:
    CG.hint = _CG_HINT_ORIG
_psrc_i = inspect.getsource(H.handle_news)
_prompt_i = PROMPTS[-1]
check("I: 판독 페르소나 세 채널(두 유튜브 채널 문구 없음)",
      "세 유튜브 채널" in _psrc_i and "두 유튜브 채널" not in _psrc_i)
check("I: 판독 프롬프트 — 채널 목록·출력 스키마에 오늘의 한 장(gakkeum)",
      "③ 오늘의 한 장(gakkeum)" in _prompt_i and '"channel":"lighthouse|vector|gakkeum"' in _prompt_i)
check("I: 오늘의 한 장 채널 지침 주입", "· 오늘의 한 장 채널 지침: 한 장 지침" in _prompt_i, _prompt_i[-160:])
check("I: 기존 긴급 기준·빈 결과 문구 그대로",
      "긴급한 순" in _prompt_i and '쓸 만한 것이 없으면 {"picks":[]} 만 출력' in _prompt_i)
# 2026-12-27 B-4 — 판독 프롬프트 문구 2개(채널당 최대 2건 · 최근 7일 '같은 사건만 제외')
check("B4: 채널당 최대 2건(하루 목표 2편) · 5건 문구 제거",
      "· 채널당 최대 2건(하루 목표 2편), 긴급한 순. 쓸 만한 것이 없으면 {\"picks\":[]} 만 출력." in _prompt_i
      and "채널당 최대 5건" not in _prompt_i, _prompt_i[:220])
TMP_B4 = Path(tempfile.mkdtemp(prefix="news_balance_b4_"))
_use_dir(TMP_B4)
(TMP_B4 / "news_topics.json").write_text(json.dumps({
    "version": 1,
    "topics": [{"channel": "lighthouse", "title": "국민연금 수령 연령 변경 논의", "date": RUN_DATE, "status": "done"}],
    "blacklist": []}, ensure_ascii=False), encoding="utf-8")
_install_mocks(_build_query_map([_ent("기초연금 인상 논의 B4 복지 정책 변경 안내", NOW - timedelta(hours=1), 751)], []))
H.handle_news(_ctx(NOW))
_prompt_b4 = PROMPTS[-1]
check("B4: 최근 7일 주제 — 같은 사건만 제외(새 수치·새 제도·새 대상은 허용)",
      "· 최근 7일 다룬 주제(같은 사건만 다시 고르지 말 것 — 같은 분야라도 새 수치·새 제도·새 대상이면 고를 수 있다): " in _prompt_b4,
      _prompt_b4[:160])

# ================================================================ 12) 시나리오 J — 2026-12-25 NW-1: 판독 JSON 필드 보존 · 요약 주제 매칭 보강 · RSS 출처 폴백
#   gk2 실전 재실행 실측(2026-12-25 13:45): ① 등대지기 — 원문 URL 해제 성공(elderlypress 57261)인데
#   publisher(모델 source.name) 빈 값 → official_source_missing ② 벡터 — 모델 주제 문장이 RSS 제목과 유사도 미달
#   → news_mentions_low(mentions 0 < 1). 두 탈락이 모두 같은 기사 매칭(제목 유사도 뿐)에서 생겼다.
_LH_IT = {"title": "국민연금을 받아도 기초연금을 받을 수 있나 - 고령자주택신문",
          "link": "https://news.google.com/rss/articles/test-j801",
          "article_url": "https://www.elderlypress.co.kr/news/articleView.html?idxno=57261",
          "source_name": "고령자주택신문"}
_VEC_IT = {"title": "[연말기획 / 위기의 식탁②] 플랫폼 거래비용에 짓눌린 외식업계···소비자 가격 부담도 확대 - 서울파이낸스",
           "link": "https://news.google.com/rss/articles/test-j811",
           "article_url": "https://www.seoulfn.com/news/articleView.html?idxno=646616",
           "source_name": "서울파이낸스"}
_PICK_LH = {"channel": "lighthouse", "topic": "국민연금과 기초연금 중복 수령 기준 및 감액 조건 안내",
            "keywords": ["국민연금", "기초연금", "감액"], "facts": ["중복 수령 가능"], "reason": "노후 자금 직결",
            "urgency": 2, "source": {"name": "", "date": "2026-12-25", "time": "11:00",
                                     "url": "https://www.elderlypress.co.kr/news/articleView.html?idxno=57261",
                                     "official_url": "", "official_image_url": ""}}
_PICK_VEC = {"channel": "vector", "topic": "플랫폼 거래비용 가중과 이중가격제 확산으로 본 배달시장 진단",
             "keywords": ["플랫폼 거래비용", "외식업계", "이중가격제"], "facts": ["거래비용 부담 확대"], "reason": "배달 라이더 영향",
             "urgency": 2, "source": {"name": "", "date": "2026-12-25", "time": "10:30",
                                      "url": "https://www.seoulfn.com/news/articleView.html?idxno=646616",
                                      "official_url": "", "official_image_url": ""}}
_J_JSON_LH = json.dumps({"picks": [_PICK_LH]}, ensure_ascii=False)
_J_JSON_VEC = json.dumps({"picks": [_PICK_VEC]}, ensure_ascii=False)
_JP = H._parse_mark_picks(json.dumps({"picks": [_PICK_LH, _PICK_VEC]}, ensure_ascii=False))
check("J0: JSON 판독 2건 — source_url·keywords·facts 보존", len(_JP) == 2
      and _JP[1].get("source_url", "").endswith("idxno=646616") and _JP[1].get("keywords") == ["플랫폼 거래비용", "외식업계", "이중가격제"]
      and _JP[0].get("facts") == ["중복 수령 가능"], str(_JP[1].get("keywords")))
check("J1: 제목 유사도 실패해도 원문 URL 일치 → 같은 기사",
      not H._news_topic_similar(_VEC_IT["title"], _JP[1]["topic"]) and H._news_cand_match(_VEC_IT, _JP[1]) is True)
_JP_NURL = dict(_JP[1], source_url="")
check("J2: URL 없어도 확인 키워드 2개↑ 겹침 → 같은 기사", H._news_cand_match(_VEC_IT, _JP_NURL) is True)
_JP_BAD = dict(_JP[1], source_url="", keywords=["이중가격제", "수수료 개편"])
check("J2: 키워드 1개 겹침뿐이면 다른 기사(오매칭 없음)", H._news_cand_match(_VEC_IT, _JP_BAD) is False)

_J_SPY = []
_J_CUR = {"text": "", "article": ""}


def _fake_llm_j(persona, prompt, key=None, max_tokens=None):
    PROMPTS.append(prompt)
    return (_J_CUR["text"], "mock:llm-json")


def _fake_decode_j(link, timeout=15):
    if "821" in link:   # v1.1 J9 — 키워드만 겹치는 다른 기사는 다른 원문 URL
        return "https://www.dailywelfare.example/news/1"
    return _J_CUR["article"]


def _fake_article_j(url, timeout=15):
    return ""


def _spy_traffic(db, cand, conf, now, mentions=0):
    out = _REAL_NEWS_TRAFFIC(db, cand, conf, now, mentions=mentions)
    _J_SPY.append({"channel": cand.get("channel"), "source_name": cand.get("source_name"),
                   "mentions": mentions, "keywords": cand.get("keywords"),
                   "passed": out.get("passed"), "reason": out.get("reason"),
                   "out_source_name": out.get("source_name")})
    return out


import mw_a1_meeting as M  # noqa: E402

M.run_production_meeting = lambda db, job, conf, day: {"result": "pass", "reasons": []}

# J-A) 등대지기 단독 — 모델 source.name 빈 값 → RSS 원문 출처명 폴백 → 인포그래픽 경로 통과
_J_CUR.update({"text": _J_JSON_LH, "article": _LH_IT["article_url"]})
_J_SPY.clear()
TMP_J1 = Path(tempfile.mkdtemp(prefix="news_balance_j1_"))
_use_dir(TMP_J1)
_install_mocks(_build_query_map([_ent(_LH_IT["title"], _kt(11, 0), 801)], []))
H._llm, H._decode_gnews_url, H._news_article_text = _fake_llm_j, _fake_decode_j, _fake_article_j
H._news_traffic = _spy_traffic
try:
    rj1 = H.handle_news(_ctx(NOW))
finally:
    H._news_traffic = _REAL_NEWS_TRAFFIC
check("J3: 등대지기 — publisher 빈 값 + RSS 출처 폴백 → 인포그래픽 통과",
      len(_J_SPY) == 1 and _J_SPY[0]["channel"] == "lighthouse" and _J_SPY[0]["passed"] is True
      and _J_SPY[0]["reason"] == "infographic_source_ok" and _J_SPY[0]["out_source_name"] == "고령자주택신문"
      and _J_SPY[0]["source_name"] == "고령자주택신문", str(_J_SPY))
check("J4: handle_news JSON 판독 — 후보 keywords 보존(빈 목록 아님)",
      bool(_J_SPY) and _J_SPY[0].get("keywords") == ["국민연금", "기초연금", "감액"], str(_J_SPY))

# J-B) 벡터 단독 — 요약 주제 문장이어도 원문 URL·키워드로 같은 기사 → mentions 1↑ → 통과
_J_CUR.update({"text": _J_JSON_VEC, "article": _VEC_IT["article_url"]})
_J_SPY.clear()
TMP_J2 = Path(tempfile.mkdtemp(prefix="news_balance_j2_"))
_use_dir(TMP_J2)
_install_mocks(_build_query_map([], [_ent(_VEC_IT["title"], _kt(10, 30), 811)]))
H._llm, H._decode_gnews_url, H._news_article_text = _fake_llm_j, _fake_decode_j, _fake_article_j
H._news_traffic = _spy_traffic
try:
    rj2 = H.handle_news(_ctx(NOW))
finally:
    H._news_traffic = _REAL_NEWS_TRAFFIC
check("J5: 벡터 후보 mentions ≥ 1 — 요약 주제 문장도 같은 기사로 집계",
      len(_J_SPY) == 1 and _J_SPY[0]["channel"] == "vector" and _J_SPY[0]["mentions"] >= 1, str(_J_SPY))
check("J6: 벡터 트래픽 news_mentions_ok 통과",
      bool(_J_SPY) and _J_SPY[0]["passed"] is True and "news_mentions_ok" in str(_J_SPY[0]["reason"]), str(_J_SPY))
check("J7: 벡터 후보 keywords 보존", bool(_J_SPY) and _J_SPY[0].get("keywords") == ["플랫폼 거래비용", "외식업계", "이중가격제"],
      str(_J_SPY))

# J-C) v1.1 — 키워드만 겹치는 다른 기사(등급 1)가 먼저 있어도 출처는 원문 기사(등급 3) 것 · 키워드만이면 폴백 안 함
_J_DECOY_IT = {"title": "기초연금·국민연금 문의 폭주 - 데일리복지",
               "link": "https://news.google.com/rss/articles/test-j821",
               "article_url": "https://www.dailywelfare.example/news/1", "source_name": "데일리복지"}
check("J8: 매칭 등급 — 원문 URL 일치 3 · 키워드만 겹침 1",
      H._news_cand_rank(_LH_IT, _JP[0]) == 3 and H._news_cand_rank(_J_DECOY_IT, _JP[0]) == 1
      and H._news_cand_rank(_LH_IT, dict(_JP[0], source_url="")) == 1,
      f"{H._news_cand_rank(_LH_IT, _JP[0])} / {H._news_cand_rank(_J_DECOY_IT, _JP[0])} / {H._news_cand_rank(_LH_IT, dict(_JP[0], source_url=''))}")
_J_CUR.update({"text": _J_JSON_LH, "article": _LH_IT["article_url"]})
_J_SPY.clear()
TMP_J3 = Path(tempfile.mkdtemp(prefix="news_balance_j3_"))
_use_dir(TMP_J3)
_install_mocks(_build_query_map([_ent(_J_DECOY_IT["title"], _kt(11, 0), 821), _ent(_LH_IT["title"], _kt(11, 5), 801)], []))
H._llm, H._decode_gnews_url, H._news_article_text = _fake_llm_j, _fake_decode_j, _fake_article_j
H._news_traffic = _spy_traffic
try:
    rj3 = H.handle_news(_ctx(NOW))
finally:
    H._news_traffic = _REAL_NEWS_TRAFFIC
check("J9: 키워드만 겹치는 기사가 먼저 있어도 출처는 원문 기사(고령자주택신문)",
      len(_J_SPY) == 1 and _J_SPY[0]["source_name"] == "고령자주택신문"
      and _J_SPY[0]["reason"] == "infographic_source_ok" and _J_SPY[0]["mentions"] == 2, str(_J_SPY))
_J_SPY.clear()
_J_CUR.update({"text": json.dumps({"picks": [dict(_PICK_LH, source=dict(_PICK_LH["source"], url=""))]}, ensure_ascii=False),
               "article": ""})
TMP_J4 = Path(tempfile.mkdtemp(prefix="news_balance_j4_"))
_use_dir(TMP_J4)
_install_mocks(_build_query_map([_ent(_LH_IT["title"], _kt(11, 5), 801)], []))
H._llm, H._decode_gnews_url, H._news_article_text = _fake_llm_j, _fake_decode_j, _fake_article_j
H._news_traffic = _spy_traffic
try:
    rj4 = H.handle_news(_ctx(NOW))
finally:
    H._news_traffic = _REAL_NEWS_TRAFFIC
check("J10: URL·제목 유사도 없이 키워드만 겹치면 출처 폴백 안 함(등급 1)",
      len(_J_SPY) == 1 and _J_SPY[0]["source_name"] == "" and _J_SPY[0]["passed"] is False
      and _J_SPY[0]["reason"] == "official_source_missing", str(_J_SPY))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
