# -*- coding: utf-8 -*-
"""selfcheck_schedule_once_edit.py — 주간 시간표 그 날짜·요일 한정 시간 변경+삭제 기능 자체 점검.

DB·네트워크·외부패키지 없이 `python selfcheck_schedule_once_edit.py` 로 실행한다.
통과 → OK n/n · exit 0, 실패 → 항목 출력 · exit 1
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []

def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))

def read_file(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception as e:
        return f"파일 읽기 실패: {str(e)}"

# 1. SQL 파일 검사
sql_path = Path(HERE.parent / 'sql' / '2026-12-20_0930_schedule_once_edit.sql')
sql_content = read_file(sql_path)
checks = [
    ("skip_dates 컬럼", "skip_dates date[]" in sql_content),
    ("get_schedule_week skip_dates 조건", "not (d.run_date = any(coalesce(p.skip_dates,'{}'::date[])))" in sql_content),
    ("schedule_move_once 함수", "function public.schedule_move_once" in sql_content),
    ("schedule_delete_once 함수", "function public.schedule_delete_once" in sql_content),
    ("30분 가드", "abs(p_start_min - p.start_min) < 30" in sql_content),
    ("제작/공개 카테고리", "'제작','긴급제작','공개'" in sql_content),
]

for name, ok in checks:
    check(f"SQL {name}", ok)

# 2. mw_routines.py 검사
mw_path = Path(HERE / 'mw_routines.py')
mw_content = read_file(mw_path)
checks = [
    ("PLAN_SQL skip_dates", "coalesce(skip_dates,'{}'::date[])::text[] as skip_dates" in mw_content),
    ("tick skip_dates 조건", "if run_date in (plan.get(\"skip_dates\") or []):" in mw_content),
]

for name, ok in checks:
    check(f"mw_routines {name}", ok)

# 3. week.js 검사
week_path = Path(HERE.parent / 'js' / 'week.js')
week_content = read_file(week_path)
checks = [
    ("schedule_move_once 호출", "supabase.rpc('schedule_move_once'" in week_content),
    ("schedule_delete_once 호출", "supabase.rpc('schedule_delete_once'" in week_content),
    ("시간 변경 버튼", "'🕒 시간 변경'" in week_content),
    ("삭제 버튼", "'🗑 삭제'" in week_content),
]

for name, ok in checks:
    check(f"week.js {name}", ok)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)

print(f"SELFCHECK OK {len(checks)}/{len(checks)}")
