# -*- coding: utf-8 -*-
"""selfcheck_shop_publish.py — 쇼핑 2채널 공개 시각표(업로드 간격 6시간↑) · publish_target_at 자체 점검 (2026-12-26 정상 운영).

대표님(11:03 KST): "쇼핑도 채널도 업로드 간격을 넓게 잡아야 할 것 같은데"
  · 쉼표의자리(comma): 09:30 · 18:30 (9시간 간격) / 쉼표 직구템(commafinds): 11:30 · 20:00 (8.5시간 간격)
  · 같은 채널 같은 날 2편은 최소 6시간 간격 · 이미 잡힌 공개 시각(reserved)은 건너뛴다.
  · 비쇼핑(뉴스 3·눈깜빡)과 shop23 은 기존(+30분 · 23:00) 그대로.
DB·네트워크·외부패키지 없이 `python selfcheck_shop_publish.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import os
import sys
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

import mw_publish as P  # noqa: E402
import mw_upload as U  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, reserved=None):
        self.reserved = list(reserved or [])
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "coalesce(meta->>'publish_at','') as publish_at" in sql:
            return [{"publish_at": v} for v in self.reserved]
        return []


D = datetime(2026, 12, 27, 0, 0, tzinfo=KST)


def at(h, m=0):
    return D + timedelta(hours=h, minutes=m)


# 1) 시각표 상수
check("SHOP_PUBLISH_SLOTS", P.SHOP_PUBLISH_SLOTS == {"comma": ("09:30", "18:30"), "commafinds": ("11:30", "20:00")},
      str(P.SHOP_PUBLISH_SLOTS))
check("min gap 6h", P.SHOP_PUBLISH_MIN_GAP_MIN == 360)
check("comma same-day gap 9h", (9 * 60 + 30 + 540) == 18 * 60 + 30)
check("commafinds same-day gap 8.5h", (11 * 60 + 30 + 510) == 20 * 60)

# 2) 다음 공개 시각 — 시각표의 가장 빠른 빈 칸
g = P.next_shop_publish_at("comma", now=at(1))
check("comma 01:00 -> 09:30", g == at(9, 30), str(g))
g = P.next_shop_publish_at("commafinds", now=at(1))
check("commafinds 01:00 -> 11:30", g == at(11, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(9, 0))      # earliest 09:30 == cand → 허용
check("comma 09:00 -> 09:30", g == at(9, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(9, 10))     # earliest 09:40 → 09:30 지남 → 18:30
check("comma 09:10 -> 18:30", g == at(18, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(18, 0))     # earliest 18:30 == cand → 허용
check("comma 18:00 -> 18:30", g == at(18, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(18, 31))    # 18:30 지남 → 다음 날 09:30
check("comma 18:31 -> next day 09:30", g == at(9, 30) + timedelta(days=1), str(g))
g = P.next_shop_publish_at("commafinds", now=at(20, 1))
check("commafinds 20:01 -> next day 11:30", g == at(11, 30) + timedelta(days=1), str(g))
check("unknown channel -> None", P.next_shop_publish_at("vector", now=at(1)) is None)
check("gakkeum -> None", P.next_shop_publish_at("gakkeum", now=at(1)) is None)

# 3) reserved — 이미 잡힌 시각 · 같은 날 6시간 미만 간격은 건너뛴다
g = P.next_shop_publish_at("comma", now=at(1), reserved=["2026-12-27T09:30:00+09:00"])
check("reserved 09:30 -> 18:30", g == at(18, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(1), reserved=["2026-12-27T00:30:00Z"])   # UTC 표기 = 09:30 KST
check("reserved UTC 00:30Z (=09:30 KST) -> 18:30", g == at(18, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(1), reserved=["2026-12-27T18:30:00+09:00"])
check("reserved 18:30 → 09:30 free (9h gap ok)", g == at(9, 30), str(g))
g = P.next_shop_publish_at("comma", now=at(1),
                           reserved=["2026-12-27T09:30:00+09:00", "2026-12-27T18:30:00+09:00"])
check("both slots reserved -> next day 09:30", g == at(9, 30) + timedelta(days=1), str(g))
g = P.next_shop_publish_at("comma", now=at(1), reserved=["2026-12-27T15:00:00+09:00"])
check("reserved 15:00 → 09:30(5.5h)·18:30(3.5h) both <6h -> next day", g == at(9, 30) + timedelta(days=1), str(g))
g = P.next_shop_publish_at("comma", now=at(1), reserved=["2026-12-28T09:30:00+09:00"])
check("other-day reserved does not block today", g == at(9, 30), str(g))

# 4) publish_target_at — 쇼핑 2채널은 시각표, 그 외는 +30분 그대로 · shop23 우선
db0 = FakeDB()
t = U.publish_target_at(db0, {"channel": "comma", "slot_key": "shopq-20261227-01", "meta": {}}, now=at(1))
check("target comma -> 09:30", t == at(9, 30), str(t))
t = U.publish_target_at(db0, {"channel": "commafinds", "slot_key": "shopq-20261227-02", "meta": {}}, now=at(1))
check("target commafinds -> 11:30", t == at(11, 30), str(t))
t = U.publish_target_at(db0, {"channel": "nyunkkambbak", "slot_key": "blink-daily-0330", "meta": {}}, now=at(3, 40))
check("target nyun -> +30m", t == at(4, 10), str(t))
t = U.publish_target_at(db0, {"channel": "lighthouse", "slot_key": "muse-news-x", "meta": {}}, now=at(9, 20))
check("target lighthouse -> +30m", t == at(9, 50), str(t))
t = U.publish_target_at(db0, {"channel": "gakkeum", "slot_key": "", "meta": {}}, now=at(13, 20))
check("target gakkeum -> +30m", t == at(13, 50), str(t))
t = U.publish_target_at(db0, {"channel": "vector", "slot_key": "shop23-produce-1030",
                              "meta": {"publish_track": "shop23"}}, now=at(10, 40))
check("target shop23 -> 23:00 그대로", t == at(23, 0), str(t))

# 5) reserved 반영 — DB 에 09:30 예약이 있으면 18:30
db1 = FakeDB(reserved=["2026-12-27T09:30:00+09:00"])
t = U.publish_target_at(db1, {"id": "row-1", "channel": "comma", "meta": {}}, now=at(1))
check("target comma with reserved 09:30 -> 18:30", t == at(18, 30), str(t))
sql = [s for s in db1.sqls if "as publish_at" in s][0]
check("reserved SQL channel/upload_status/exclude", "channel = 'comma'" in sql
      and "coalesce(upload_status,'') not in ('', 'failed', 'skipped')" in sql
      and "id::text <> 'row-1'" in sql, sql[:300])

# 5-B) reserved 조회 기준 — status pending/approved 만 · 최근 2일 안의 예약만(오래된 값·폐기 행 무해)
db2 = FakeDB(reserved=["2026-12-20T09:30:00+09:00"])
t = U.publish_target_at(db2, {"id": "row-1", "channel": "comma", "meta": {}}, now=at(1))
check("old (>2d) reserved ignored -> 09:30", t == at(9, 30), str(t))
sql2 = [s for s in db2.sqls if "as publish_at" in s][0]
check("reserved SQL status pending/approved", "status in ('pending','approved')" in sql2, sql2[:300])
check("reserved SQL excludes skipped", "not in ('', 'failed', 'skipped')" in sql2, sql2[:300])

# 6) 시각표에 칸이 없으면(15일+) +30분 폴백 — publishAt 없는 private 고착 방지
_orig = U.next_shop_publish_at
U.next_shop_publish_at = lambda *a, **k: None
try:
    t = U.publish_target_at(db0, {"channel": "comma", "meta": {}}, now=at(1))
    check("shop slot None -> fallback +30m", t == at(1, 30), str(t))
finally:
    U.next_shop_publish_at = _orig

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
