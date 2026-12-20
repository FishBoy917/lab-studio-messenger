# -*- coding: utf-8 -*-
"""selfcheck_settings.py — mw_settings.py 자체 점검 (DB 없이 가짜 db 객체로 검증).
통과 → SELFCHECK OK 7/7 · exit 0, 실패 → FAIL · exit 1
"""
import json
import os
import sys
from pathlib import Path

try:  # Windows 콘솔(cp1252)에서 한글 로그 print 가 터지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_settings as S  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, rows=None, boom=False):
        self.rows = rows or []
        self.boom = boom
        self.calls = 0

    def q(self, sql):
        self.calls += 1
        if self.boom:
            raise RuntimeError("relation public.lab_settings does not exist")
        return [{"rows": self.rows}]


class StrRowsDB(FakeDB):
    def q(self, sql):
        self.calls += 1
        return [{"rows": json.dumps(self.rows)}]


S.clear_cache()
db = FakeDB([{"key": "news.max_per_run", "value": 2},
             {"key": "sourcing.categories", "value": {"comma": ["올리브영 뷰티"]}}])
check("get int", S.get_setting(db, "news.max_per_run", 1) == 2)
check("get json", S.get_setting(db, "sourcing.categories", {}).get("comma") == ["올리브영 뷰티"])
check("default missing", S.get_setting(db, "no.such.key", "dflt") == "dflt")
check("cache single query", db.calls == 1, f"calls={db.calls}")

S.clear_cache()
sdb = StrRowsDB([{"key": "news.max_per_run", "value": 4}])
check("rows json string", S.get_setting(sdb, "news.max_per_run", 1) == 4)

S.clear_cache()
check("db None default", S.get_setting(None, "x", 7) == 7)

S.clear_cache()
bad = FakeDB(boom=True)
check("table missing default", S.get_setting(bad, "news.max_per_run", 1) == 1)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK 7/7")
