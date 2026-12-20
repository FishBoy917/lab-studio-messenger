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

# --- 1-B: js/week.js · css/styles.css ---
week_path = HERE.parent / "js" / "week.js"
week = week_path.read_text(encoding="utf-8") if week_path.exists() else ""
css_path = HERE.parent / "css" / "styles.css"
css = css_path.read_text(encoding="utf-8") if css_path.exists() else ""
jchecks = [
    ("week.js slotVisual 동기 전환", "async function slotVisual" not in week and "function slotVisual(it)" in week),
    ("week.js data-start-min", 'data-start-min="' in week),
    ("week.js move 핸들러 it 참조 제거", "const currentHour = Math.floor((it.row.start_min" not in week and "const curMin = Number(btn.dataset.startMin || 0);" in week),
    ("week.js isPastMinute", "function isPastMinute(" in week),
    ("week.js 채널별 필수 표", "topicRequired" in week and "channelTopicRequired" in week),
    ("week.js 빈 주제 허용 모달", "syncEmergencyChannel" in week and "channelTopicRequired(channelKey) && !topic" in week),
    ("week.js markRun 가드", "이미 완료되었거나 실행 중인 슬롯은 상태를 바꿀 수 없습니다" in week),
    ("week.js 여유 숨김", "r.kind === 'rest' || r.category === '여유'" in week and "'여유', '뉴스'" not in week),
    ("week.js 건너뜀 버튼 스타일", "skip-btn" in week),
    ("styles.css drawer 비활성 스타일", ".drawer-actions .btn:disabled" in css and "not-allowed" in css),
    ("week.js 직접 입력창 제거", "prompt(" not in week),
    ("week.js 가능 시작 시각 계산 함수", "function allowedStartMins(" in week and "function moveBlockingSpans(" in week and "function kstNowSec(" in week),
    ("week.js 겹침+앞뒤 30분 여유 규칙", "c + len + MOVE_BUFFER_MIN <= b.s || c >= b.e + MOVE_BUFFER_MIN" in week),
    ("week.js 시간 변경 모달", "wk-move-overlay" in week and "function openMoveModal(" in week and "function submitMoveModal(" in week),
    ("week.js 가능 시각 칩·접근성", 'class="wk-chip"' in week and "aria-pressed" in week and "wk-times-empty" in week),
    ("week.js 긴급 모달 시각 칩", "emg-times" in week and "function renderEmgTimes(" in week and "function updateEmgWhen(" in week and "p_start_min: Number(state.emg.startMin)" in week),
    ("styles.css 가능 시각 칩 스타일", ".wk-chip.on" in css and ".wk-times" in css and ".wk-times-empty" in css),
]
for name, ok in jchecks:
    check(name, ok)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
total = len(checks) + len(jchecks)
print(f"SELFCHECK OK {total}/{total}")
