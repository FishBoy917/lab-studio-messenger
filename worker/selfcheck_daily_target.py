# -*- coding: utf-8 -*-
"""selfcheck_daily_target.py — 일일 목표 편수(채널당 2편/일) · 오늘 생성 편수 · 진행 중 · 미달 계산 (2026-12-26 정상 운영).

DB·네트워크·외부패키지 없이 `python selfcheck_daily_target.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import json
import os
import sys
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

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


DAY = "2026-12-26"


class FakeDB:
    """SQL 종류로 응답을 고른다 — made(mp4_reviews 그룹 count) · tasks([MUSE_NEWS]) · slots(진행 중 슬롯)."""

    def __init__(self, made=None, tasks=None, slots=None):
        self.made = made or []
        self.tasks = tasks or []
        self.slots = slots or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": self.made}]
        if "from public.tasks" in sql:
            return [{"rows": self.tasks}]
        if "from public.schedule_plan p" in sql:
            return [{"rows": self.slots}]
        return []


# 1) 목표 편수 — 6채널 모두 2편(업로드 상한 2편과 같은 수) · 모르는 채널은 기본 2
for _ch in ("lighthouse", "vector", "gakkeum", "nyunkkambbak", "comma", "commafinds"):
    check(f"target {_ch} = 2", DT.target_for(_ch) == 2, str(DT.target_for(_ch)))
check("target unknown -> default 2", DT.target_for("unknown") == DT.DAILY_TARGET_DEFAULT == 2)
check("channel constants", DT.NEWS_CHANNELS == ("lighthouse", "vector", "gakkeum")
      and DT.NONSHOP_CHANNELS == ("lighthouse", "vector", "gakkeum", "nyunkkambbak")
      and DT.SHOP_CHANNELS == ("comma", "commafinds"))
check("inflight prefixes", set(DT.INFLIGHT_SLOT_PREFIXES) == {"muse-news-", "shopq-", "newsbf-", "blinkbf-"})

# 2) made_counts — mp4_reviews today · pending/approved · upload_status<>skipped 만 센다

# 1-B) exclude_slot_key — 지금 돌고 있는 슬롯 자신은 진행 중에서 뺀다(18:30 보충이 자기 슬롯에 막히지 않게)
db_ex = FakeDB(slots=[{"slot_key": "newsbf-20261226-vector-1", "detail": {"channel": "vector"},
                       "run_status": "running"}])
inf_ex = DT.inflight_counts(db_ex, DAY)
check("inflight includes own without exclude", inf_ex.get("vector") == 1, str(inf_ex))
sql_ex = [s for s in db_ex.sqls if "from public.schedule_plan p" in s][-1]
check("no exclude clause by default", "p.slot_key <>" not in sql_ex)
inf_ex2 = DT.inflight_counts(db_ex, DAY, exclude_slot_key="newsbf-20261226-vector-1")
sql_ex2 = [s for s in db_ex.sqls if "from public.schedule_plan p" in s][-1]
check("exclude clause in SQL", "and p.slot_key <> 'newsbf-20261226-vector-1'" in sql_ex2, sql_ex2[:300])


class OwnExcludingDB(FakeDB):
    """진행 중 슬롯 SQL 에 exclude_slot_key 가 들어오면 그 슬롯은 빼고 돌려준다 — 실제 SQL 필터를 흉내."""

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.schedule_plan p" in sql:
            import re as _re
            m = _re.search(r"p\.slot_key <> '([^']+)'", sql)
            excl = m.group(1) if m else ""
            return [{"rows": [s for s in self.slots if s.get("slot_key") != excl]}]
        if "from public.mp4_reviews" in sql and "group by channel" in sql:
            return [{"rows": self.made}]
        if "from public.tasks" in sql:
            return [{"rows": self.tasks}]
        return []


db_own = OwnExcludingDB(made=[{"channel": "vector", "n": 1}],
                        slots=[{"slot_key": "newsbf-20261226-vector-1", "detail": {"channel": "vector"},
                                "run_status": "running"}])
check("shortfall with self excluded -> vector still short",
      DT.shortfall_channels(db_own, DAY, ("vector",), exclude_slot_key="newsbf-20261226-vector-1") == ["vector"])
check("shortfall without exclude -> vector blocked (old bug)",
      DT.shortfall_channels(db_own, DAY, ("vector",)) == [])

db = FakeDB(made=[{"channel": "lighthouse", "n": 2}, {"channel": "vector", "n": 1}])
got = DT.made_counts(db, DAY)
check("made_counts read", got == {"lighthouse": 2, "vector": 1}, str(got))
sql = db.sqls[-1]
check("made SQL run_date", f"run_date = '{DAY}'::date" in sql, sql[:200])
check("made SQL status pending/approved", "status in ('pending','approved')" in sql)
check("made SQL excludes skipped", "coalesce(upload_status,'') <> 'skipped'" in sql)
check("made SQL group by channel", "group by channel" in sql)

# 3) inflight_counts — [MUSE_NEWS] 대기 태스크(description JSON channel) + 진행 중 1회성 슬롯(리뷰 없음)
db = FakeDB(
    tasks=[{"description": "[MUSE_NEWS]\n" + json.dumps({"channel": "vector", "topic": "t", "channel_name": "벡터"})},
           {"description": "[MUSE_NEWS]\n" + json.dumps({"channel": "gakkeum", "topic": "t"})},
           {"description": "[MUSE_NEWS]\nnot-json"}],
    slots=[{"slot_key": "muse-news-abcd1234", "detail": {"channel": "lighthouse"}, "run_status": "running"},
           {"slot_key": "shopq-20261226-01", "detail": {"targets": [{"channel": "comma", "count": 1}]},
            "run_status": ""},
           {"slot_key": "newsbf-20261226-lighthouse-1", "detail": {"channel": "lighthouse"}, "run_status": "retry"},
           {"slot_key": "blinkbf-20261226-1", "detail": {"channel": "nyunkkambbak"}, "run_status": ""}],
)
infl = DT.inflight_counts(db, DAY)
check("inflight tasks", infl.get("vector") == 1 and infl.get("gakkeum") == 1, str(infl))
check("inflight slots", infl.get("lighthouse") == 2 and infl.get("comma") == 1
      and infl.get("nyunkkambbak") == 1, str(infl))
ssql = [s for s in db.sqls if "from public.schedule_plan p" in s][0]
check("inflight slot SQL today once_date", f"p.once_date = '{DAY}'::date" in ssql)
check("inflight slot SQL status", "coalesce(r.status,'') in ('', 'running', 'retry')" in ssql)
check("inflight slot SQL no review",
      "not exists (select 1 from public.mp4_reviews m where m.slot_key = p.slot_key)" in ssql)
check("inflight slot SQL prefixes", all(f"'{p}%" in ssql for p in DT.INFLIGHT_SLOT_PREFIXES), ssql[:400])

# 4) daily_status / shortfall — 미달 = max(0, 목표 − (생성 + 진행 중))
db = FakeDB(made=[{"channel": "lighthouse", "n": 2}, {"channel": "vector", "n": 1},
                  {"channel": "comma", "n": 1}],
            tasks=[{"description": "[MUSE_NEWS]\n" + json.dumps({"channel": "vector"})}],
            slots=[{"slot_key": "shopq-20261226-01", "detail": {"channel": "comma"}, "run_status": ""},
                   {"slot_key": "muse-news-12345678", "detail": {"channel": "gakkeum"}, "run_status": "running"}])
st = DT.daily_status(db, DAY, ("lighthouse", "vector", "gakkeum", "nyunkkambbak", "comma"))
check("status lighthouse full", st["lighthouse"] == {"made": 2, "inflight": 0, "total": 2, "target": 2, "short": 0},
      str(st["lighthouse"]))
check("status vector made1+inflight1 -> short 0", st["vector"]["short"] == 0 and st["vector"]["total"] == 2,
      str(st["vector"]))
check("status gakkeum inflight1 -> short 1", st["gakkeum"]["short"] == 1 and st["gakkeum"]["made"] == 0,
      str(st["gakkeum"]))
check("status nyun 0 -> short 2", st["nyunkkambbak"]["short"] == 2, str(st["nyunkkambbak"]))
check("status comma made1+inflight1 -> short 0", st["comma"]["short"] == 0, str(st["comma"]))
sf = DT.shortfall(db, DAY, ("lighthouse", "vector", "gakkeum", "nyunkkambbak"))
check("shortfall dict", sf == {"lighthouse": 0, "vector": 0, "gakkeum": 1, "nyunkkambbak": 2}, str(sf))
check("shortfall_channels order", DT.shortfall_channels(db, DAY, DT.NONSHOP_CHANNELS) == ["gakkeum", "nyunkkambbak"])

# 5) reached — mp4_reviews 생성분만(진행 중 제외 · 실행 중인 슬롯 자신을 세지 않는다)
db = FakeDB(made=[{"channel": "nyunkkambbak", "n": 1}],
            slots=[{"slot_key": "blink-daily-0330", "detail": {"channel": "nyunkkambbak"}, "run_status": "running"}])
check("reached nyun false (1/2)", DT.reached(db, "nyunkkambbak", DAY) is False)
db = FakeDB(made=[{"channel": "nyunkkambbak", "n": 2}])
check("reached nyun true (2/2)", DT.reached(db, "nyunkkambbak", DAY) is True)
db = FakeDB(made=[{"channel": "comma", "n": 1}], slots=[{"slot_key": "x", "detail": {}, "run_status": ""}])
check("reached comma false", DT.reached(db, "comma", DAY) is False)

# 6) 집계 실패 — 예외를 삼키지 않고(로그만) 빈 dict 으로 → 미달 과대 계산 쪽은 호출부가 보수 처리
class BadDB:
    def q(self, sql):
        raise RuntimeError("HTTP 544")


bad = DT.made_counts(BadDB(), DAY) if False else None  # made_counts 는 예외를 그대로 올린다(호출부가 처리)
try:
    DT.made_counts(BadDB(), DAY)
    _raised = False
except RuntimeError:
    _raised = True
check("made_counts raises on db error", _raised)
_ok = True
try:
    DT.inflight_counts(BadDB(), DAY)
except Exception:  # noqa: BLE001
    _ok = False
check("inflight_counts swallows db error (0 쪽)", _ok)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
