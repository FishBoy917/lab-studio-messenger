# -*- coding: utf-8 -*-
"""selfcheck_week_edit_v2.py — #week RPC v2(이동·삭제·긴급 편성) 자체 점검 (DB 없이 SQL 문자열 검사).
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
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


sql_path = HERE.parent / "sql" / "2026-12-20_1700_week_edit_v2.sql"
try:
    sql = sql_path.read_text(encoding="utf-8")
except OSError as e:
    print("FAIL")
    print(" - SQL 파일 읽기 실패:", e)
    sys.exit(1)

checks = [
    ("schedule_move_once 있음", "function public.schedule_move_once" in sql),
    ("schedule_delete_once 있음", "function public.schedule_delete_once" in sql),
    ("schedule_emergency 있음", "function public.schedule_emergency" in sql),
    ("이동 완료·실행중 잠금", "status in ('done','partial','running','retry')" in sql),
    ("이동 30분 가드", "p_start_min < v_current_time + 30" in sql),
    ("삭제 지난 시각 제한 제거", "v_plan.start_min <= v_current_time" not in sql and "이미 지난 슬롯은 삭제할 수 없습니다" not in sql),
    ("삭제 날짜 가드 유지", "과거 날짜는 삭제할 수 없습니다" in sql),
    ("긴급 필수 채널만 빈 주제 차단", "v_topic = '' and v_channel in ('vector','lighthouse')" in sql),
    ("긴급 빈 주제 제목 형식", "case when v_topic = '' then ' — '" not in sql and "[긴급 영상제작] " in sql),
    ("권한 재설정", "grant execute on function public.schedule_emergency" in sql),
]
for name, ok in checks:
    check(name, ok)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(checks)}/{len(checks)}")
