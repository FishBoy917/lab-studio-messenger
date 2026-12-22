# -*- coding: utf-8 -*-
"""selfcheck_news_balance.py — 뉴스 판독 채널별 균형 리미트(등대 5 · 벡터 5) + news_seen 보완 + last_run_at 시간 컷 자체 점검 (DB·네트워크 없음).
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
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


def _ctx(now):
    return {"db": FakeDB(), "slot_key": "news-1300", "slot": {}, "run_date": now.date().isoformat(), "now": now}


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

    def fake_llm(persona, prompt):
        PROMPTS.append(prompt)
        return ("[등대지기] 겨울철 난방비 지원 확대 — 한파 대비 지원\n"
                "[벡터 라이더 랩] 배달 수수료 개편 논의 — 라이더 영향", "mock:llm")

    def fake_traffic(db, cand, conf, now, mentions=0):
        return {"passed": False, "reason": "mock_traffic_low", "channel": cand.get("channel")}

    H._rss_items = fake_rss
    H._llm = fake_llm
    H._news_traffic = fake_traffic
    if not _STATE["patched"]:
        H.insert_reply = lambda *a, **k: None
        _STATE["patched"] = True


def _use_dir(path: Path):
    H.ROUTINE_DIR = path
    H.STATE_DIR = path


def _listing_lines(prompt):
    m = re.search(r"오늘 수집한 뉴스 제목:\n(.*?)\n\n이 중", prompt, re.S)
    return [ln for ln in m.group(1).splitlines() if ln.strip()] if m else []


def _group_marks(lines):
    return (sum(1 for ln in lines if "[등대지기]" in ln),
            sum(1 for ln in lines if "[벡터]" in ln))


def _key(idx):
    return H._hash(f"https://news.google.com/rss/articles/test-{idx}")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ================================================================ 1) 순수 함수 _pick_news_balanced
check("max per channel = 5", H.NEWS_MAX_PER_CHANNEL == 5)
mix = ([{"key": f"L{i}", "group": "등대지기"} for i in range(15)]
       + [{"key": f"V{i}", "group": "벡터"} for i in range(10)])
picked = H._pick_news_balanced(mix)
check("balanced 15L+10V -> 5L+5V", len(picked) == 10
      and sum(1 for x in picked if x["group"] == "등대지기") == 5
      and sum(1 for x in picked if x["group"] == "벡터") == 5, f"picked={len(picked)}")
picked_rev = H._pick_news_balanced(list(reversed(mix)))
check("balanced order-independent", len(picked_rev) == 10
      and sum(1 for x in picked_rev if x["group"] == "등대지기") == 5
      and sum(1 for x in picked_rev if x["group"] == "벡터") == 5)
picked_v = H._pick_news_balanced([{"key": f"V{i}", "group": "벡터"} for i in range(12)])
check("vector only capped 5", len(picked_v) == 5 and all(x["group"] == "벡터" for x in picked_v))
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
items1 = r1.get("evidence", {}).get("items", [])
seen_a1 = _read_json(TMP_A / "news_seen.json")
lh1, vec1 = _group_marks(_listing_lines(PROMPTS[-1]))
check("A run1: 판독 목록 등대 5 + 벡터 5 = 10건", lh1 == 5 and vec1 == 5 and len(items1) == 10,
      f"lh={lh1} vec={vec1} items={len(items1)}")
check("A run1: 첫 실행 12h 기본 창 — 20시간 전 기사 제외, 25건만 fresh",
      r1.get("evidence", {}).get("new") == 25 and _key(100) not in seen_a1,
      f"new={r1.get('evidence', {}).get('new')}")
leftover_keys = ({_key(i) for i in range(1, 16)} | {_key(i) for i in range(16, 26)}) - {it["key"] for it in items1}
check("A run1: seen = 선택 10키만 · 나머지 15키 미기록 유지",
      len(seen_a1) == 10 and {it["key"] for it in items1} == set(seen_a1)
      and len(leftover_keys) == 15 and all(k not in seen_a1 for k in leftover_keys),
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
check("A run2: seen 누적 10 + 8 = 18", len(seen_a2) == 18, f"seen={len(seen_a2)}")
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
    "국민연금 제도 변경 토론회 개최 안내",                  # 컷(6번째) → 미기록
    "어르신 건강검진 무료 대상 확대 안내",                  # 컷(7번째) → 미기록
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
check("B: 필터 뒤 판독 목록 = 등대 2 + 벡터 3 = 5건", lh_bm == 2 and vec_bm == 3 and len(items_b) == 5,
      f"lh={lh_bm} vec={vec_bm} items={len(items_b)}")
reasons = [d.get("reason", "") for d in dropped_b]
check("B: dropped 3건 사유(target_exclude·meta_topic·duplicate_7d)",
      len(dropped_b) == 3
      and any(r.startswith("target_exclude:서울시") for r in reasons)
      and any(r.startswith("meta_topic:구독자") for r in reasons)
      and "duplicate_7d" in reasons, str(reasons))
check("B: seen = 판독 5건 + 제외 3건 = 8키", len(seen_b) == 8, f"seen={len(seen_b)}")
unseen_b = [k for k in (_key(6), _key(7)) if k not in seen_b]
check("B: 컷에 걸린 2건은 seen 미기록 유지", len(unseen_b) == 2, f"unseen={len(unseen_b)}")

rb2 = H.handle_news(_ctx(NOW + timedelta(hours=1)))   # 14:00 — 11:00 기사는 last_run_at(13:00) 이전
check("B run2: 시간 컷으로 이전 기사 전부 제외 → 새 이슈 없음",
      "없음" in rb2.get("note", "") and rb2.get("evidence", {}).get("new") == 0, str(rb2.get("note"))[:80])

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

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
