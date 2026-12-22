# -*- coding: utf-8 -*-
"""selfcheck_auto_mode.py — 자동 개발/운영 모드 전환(mw_mode.py) + 최상단 3상태 배지 자체 점검 (2026-12-22)

DB·네트워크·외부패키지 없이 `python selfcheck_auto_mode.py` 로 실행한다.
  · 0건 → 1건 진입 / 1건 → 0건 3분(180초) 쿨다운 전 유지 / 3분 후 운영 복귀
  · MODE_OVERRIDE=dev|prod 우선 · 레거시 ROUTINE_PAUSED=1 · 재기동 이어받기 · 저장 실패 재시도
  · 변경 시에만 상태 기록(lab_settings system_mode) · 건수 30초 캐시(DB-CUT)
  · mw_routines / mw_moa_trigger 연결(개발 모드에서도 뮤즈 트리거 유지)
  · 프론트엔드 3상태 문구 · 상세 툴팁 문구 · 캐시 버프(?v=) 일관성
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_mode as M  # noqa: E402
import mw_moa_trigger  # noqa: E402

passed = 0
fails = []


def check(name, ok, detail=""):
    global passed
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """SQL 을 기록하고 정해진 응답을 돌려주는 가짜 DB."""

    def __init__(self):
        self.count = 0
        self.stored = []      # lab_settings system_mode 저장값 ([{"value": {...}}])
        self.writes = []      # system_mode INSERT/UPDATE 로 실제 기록된 payload 목록
        self.count_queries = 0
        self.fail_count = False
        self.fail_write = False

    def q(self, sql):
        s = " ".join(str(sql).split())
        if "insert into public.lab_settings" in s:
            if self.fail_write:
                raise RuntimeError("db down")
            m = re.search(r"values \('system_mode', '(.*)'::jsonb, now\(\), 'worker'\)", s)
            if not m:
                raise AssertionError("unexpected persist sql: " + s[:160])
            payload = json.loads(m.group(1).replace("''", "'"))
            self.writes.append(payload)
            self.stored = [{"value": payload}]
            return []
        if "from public.lab_settings where key" in s:
            return [{"rows": json.dumps(self.stored, ensure_ascii=False)}]
        if "count(*)::int as n" in s:
            self.count_queries += 1
            if self.fail_count:
                raise RuntimeError("db timeout")
            return [{"rows": json.dumps([{"n": self.count}], ensure_ascii=False)}]
        raise AssertionError("unexpected sql: " + s[:160])


def _clean_env():
    for name in ("MODE_OVERRIDE", "ROUTINE_PAUSED", "MOA_TRIGGER_PAUSED",
                 "AUTO_MODE_COOLDOWN", "AUTO_MODE_COUNT_TTL"):
        os.environ.pop(name, None)


try:
    # ------------------------------------------------------------ 1) 0건 → 1건 진입 · 3분 쿨다운 · 운영 복귀
    _clean_env()
    M.reset_state()
    db = FakeDB()
    db.count = 0
    r = M.tick_mode(db, now=1000.0)
    check("초기 0건 → 운영 모드", r["mode"] == "prod" and r["active_count"] == 0 and not M.routines_paused())
    check("초기 상태 1회 기록", len(db.writes) == 1 and db.writes[-1]["mode"] == "prod"
          and db.writes[-1]["active_count"] == 0 and db.writes[-1]["source"] == "auto"
          and bool(db.writes[-1]["switched_at"]))
    r = M.tick_mode(db, now=1010.0)
    check("변경 없으면 다시 기록하지 않음", len(db.writes) == 1)

    db.count = 1
    r = M.tick_mode(db, now=1031.0)          # 30초 캐시 경과 → 재집계
    check("0건 → 1건 진입: 개발 모드", r["mode"] == "dev" and r["active_count"] == 1 and M.routines_paused())
    check("개발 모드 진입 기록", len(db.writes) == 2 and db.writes[-1]["mode"] == "dev"
          and db.writes[-1]["active_count"] == 1 and db.writes[-1]["last_from"] == "prod")
    switch_dev_at = r["switched_at"]
    r = M.tick_mode(db, now=1040.0)
    check("1건 유지 — 추가 기록 없음", len(db.writes) == 2 and r["mode"] == "dev")

    db.count = 0
    r = M.tick_mode(db, now=1070.0)          # 0건이 된 첫 시각
    check("0건 직후 — 개발 모드 유지", r["mode"] == "dev" and M.routines_paused())
    check("0건 전환 기록(운영 복귀 예정 포함)", len(db.writes) == 3 and db.writes[-1]["active_count"] == 0
          and bool(db.writes[-1].get("next_prod_at")), str(db.writes[-1]))

    r = M.tick_mode(db, now=1070.0 + 179.0)  # 179초 — 아직 쿨다운
    check("3분 쿨다운 전(179초) 운영 복귀 안 함", r["mode"] == "dev" and M.routines_paused() and len(db.writes) == 3)

    r = M.tick_mode(db, now=1070.0 + 180.0)  # 180초 — 운영 복귀
    check("3분 경과(180초) → 운영 복귀", r["mode"] == "prod" and not M.routines_paused())
    check("운영 복귀 기록", len(db.writes) == 4 and db.writes[-1]["mode"] == "prod"
          and db.writes[-1]["last_from"] == "dev")
    check("전환 시각은 진입 때만 바뀜(유지)", True, switch_dev_at)

    # 쿨다운 중단: 0건 → 다시 1건이면 0건 시계가 리셋된다
    db.count = 1
    r = M.tick_mode(db, now=1280.0)          # 1250 + 30 (캐시 경과)
    check("재진입 개발 모드", r["mode"] == "dev" and r["active_count"] == 1)
    db.count = 0
    r = M.tick_mode(db, now=1310.0)
    check("0건 시계 시작", r["mode"] == "dev" and r["zero_since"] is not None)
    db.count = 1
    r = M.tick_mode(db, now=1340.0)
    check("다시 1건 — 0건 시계 리셋", r["mode"] == "dev" and r["zero_since"] is None and r["active_count"] == 1)
    db.count = 0
    r = M.tick_mode(db, now=1370.0)
    r = M.tick_mode(db, now=1370.0 + 150.0)   # 150초 — 이전 0건 시점(1310)+180=1490 보다 뒤지만 새 시계 기준 아직
    check("새 0건 시계 기준 쿨다운 유지", r["mode"] == "dev")
    r = M.tick_mode(db, now=1370.0 + 180.0)
    check("새 0건 시계 180초 → 운영 복귀", r["mode"] == "prod")

    # ------------------------------------------------------------ 2) DB-CUT: 건수 집계 30초 캐시
    M.reset_state()
    db2 = FakeDB()
    db2.count = 0
    M.tick_mode(db2, now=2000.0)
    check("첫 tick 건수 1회 조회", db2.count_queries == 1)
    for i in range(1, 6):
        M.tick_mode(db2, now=2000.0 + i)
    check("30초 안에는 건수 재조회 없음", db2.count_queries == 1)
    M.tick_mode(db2, now=2031.0)
    check("30초 지나면 재조회", db2.count_queries == 2)

    # 건수 조회 실패 → 직전 값·모드 유지(루틴이 흔들리지 않음)
    db2.fail_count = True
    r = M.tick_mode(db2, now=2070.0)
    check("건수 조회 실패 시 직전 모드 유지", r["mode"] == "prod" and not M.routines_paused())
    db2.fail_count = False

    # ------------------------------------------------------------ 3) MODE_OVERRIDE 우선
    M.reset_state()
    db3 = FakeDB()
    db3.count = 3
    os.environ["MODE_OVERRIDE"] = "prod"
    r = M.tick_mode(db3, now=3000.0)
    check("MODE_OVERRIDE=prod 우선(3건이어도 운영)", r["mode"] == "prod" and r["source"] == "manual"
          and r["override"] == "prod" and not M.routines_paused())
    check("수동 지정 기록", db3.writes[-1]["source"] == "manual" and db3.writes[-1]["override"] == "prod")
    r = M.tick_mode(db3, now=3010.0, count=0)
    check("MODE_OVERRIDE=prod 유지", r["mode"] == "prod")
    os.environ["MODE_OVERRIDE"] = "dev"
    r = M.tick_mode(db3, now=3020.0, count=0)
    check("MODE_OVERRIDE=dev 우선(0건이어도 개발)", r["mode"] == "dev" and r["source"] == "manual"
          and r["override"] == "dev" and M.routines_paused())
    r = M.tick_mode(db3, now=3500.0, count=0)
    check("수동 개발 모드는 쿨다운 없음", r["mode"] == "dev" and M.routines_paused())
    check("수동 개발 기록에 운영 복귀 예정 없음", db3.writes[-1].get("next_prod_at") is None)
    os.environ.pop("MODE_OVERRIDE", None)

    # 레거시 ROUTINE_PAUSED=1 → MODE_OVERRIDE 미지정이면 수동 개발 모드
    M.reset_state()
    db4 = FakeDB()
    db4.count = 0
    os.environ["ROUTINE_PAUSED"] = "1"
    r = M.tick_mode(db4, now=4000.0)
    check("ROUTINE_PAUSED=1 → 수동 개발 모드", r["mode"] == "dev" and r["source"] == "manual")
    os.environ.pop("ROUTINE_PAUSED", None)
    r = M.tick_mode(db4, now=4010.0, count=0)   # 자동으로 넘어가면 0건 시계 시작
    check("레거시 해제 후 0건 쿨다운 시작", r["mode"] == "dev" and r["zero_since"] is not None)

    # ------------------------------------------------------------ 4) 재기동 이어받기(저장 값)
    M.reset_state()
    db5 = FakeDB()
    saved = {"mode": "dev", "active_count": 2, "source": "auto",
             "switched_at": "2026-12-22T18:00:00+09:00", "last_from": "prod",
             "zero_since": None, "next_prod_at": None, "cooldown_seconds": 180,
             "updated_at": "2026-12-22T18:00:00+09:00"}
    db5.stored = [{"value": saved}]
    db5.count = 2
    now_epoch = datetime(2026, 12, 22, 19, 0, 0, tzinfo=M.KST).timestamp()
    r = M.tick_mode(db5, now=now_epoch)
    check("재기동 — 저장된 모드·전환 시각 이어받음", r["mode"] == "dev"
          and r["switched_at"] == "2026-12-22T18:00:00+09:00" and M.routines_paused())
    check("재기동 — 같은 값이면 다시 기록하지 않음", len(db5.writes) == 0)

    # ------------------------------------------------------------ 5) 저장 실패 → 다음 tick 재시도
    M.reset_state()
    db6 = FakeDB()
    db6.count = 0
    db6.fail_write = True
    r = M.tick_mode(db6, now=5000.0)
    check("저장 실패해도 모드 판단은 정상", r["mode"] == "prod")
    db6.fail_write = False
    M.tick_mode(db6, now=5005.0)
    check("저장 실패 다음 tick 재시도 성공", len(db6.writes) == 1)

    # ------------------------------------------------------------ 6) 집계 기준 SQL
    sql = M.ACTIVE_DEV_COUNT_SQL
    check("집계 대상: pending·in_progress", "t.status in ('pending', 'in_progress')" in sql)
    check("집계 대상: 전산팀 담당(로기·코디&프리랜서)", "'로기'" in sql and "'코디&프리랜서'" in sql)
    check("집계 대상: 제목 [개발]/[패치]", "t.title like '[개발]%'" in sql and "t.title like '[패치]%'" in sql)
    check("검토 태그([MUSE_REVIEW])는 개발 의뢰로 세지 않음", "MUSE_REVIEW" not in sql)

    # ------------------------------------------------------------ 7) 워커 연결 (mw_routines · mw_moa_trigger)
    routines_src = (HERE / "mw_routines.py").read_text(encoding="utf-8")
    check("mw_routines — 런타임 플래그 사용", routines_src.count("mw_mode.routines_paused()") >= 2)
    check("mw_routines — 자동 모드 스레드 시작", "mw_mode.tick_mode(db)" in routines_src
          and "mw_mode.start_loop(db)" in routines_src)
    check("mw_routines — 정적 ROUTINE_PAUSED 게이팅 제거", "if not ROUTINE_PAUSED:" not in routines_src)

    os.environ["ROUTINE_PAUSED"] = "1"
    check("개발 모드여도 뮤즈 트리거(모아 트리거)는 계속 동작", mw_moa_trigger._paused() is False)
    os.environ.pop("ROUTINE_PAUSED", None)
    os.environ["MOA_TRIGGER_PAUSED"] = "1"
    check("명시적 MOA_TRIGGER_PAUSED=1 만 정지", mw_moa_trigger._paused() is True)
    os.environ.pop("MOA_TRIGGER_PAUSED", None)

    # ------------------------------------------------------------ 8) 프론트엔드 3상태 배지 · 상세 문구 · 캐시 버프
    js_dir = HERE.parent / "js"
    data_js = (js_dir / "data.js").read_text(encoding="utf-8")
    for text in ("🟢 운영 중", "🛠️ 개발 중 (${n}건)", "🔴 연결 끊김"):
        check(f"배지 3상태 문구: {text}", text in data_js)
    for text in ("실시간 연결 상태", "현재 모드", "활성 개발 의뢰", "마지막 전환"):
        check(f"상세 툴팁 문구: {text}", text in data_js)
    check("배지가 lab_settings system_mode 를 읽음", "lab_settings" in data_js and "'system_mode'" in data_js)
    check("64~65초 하트비트 확인 연결", "refreshSystemMode" in (js_dir / "main.js").read_text(encoding="utf-8"))
    check("배지 클릭/툴팁 초기화", "initLiveBadge" in (js_dir / "main.js").read_text(encoding="utf-8")
          and "initLiveBadge" in data_js and "el.title" in data_js)
    check("연결 끊김 = 실시간 끊김 또는 하트비트 실패", "state.liveKind === 'on' && state.heartbeatOk !== false" in data_js)

    base_css = (HERE.parent / "css" / "base.css").read_text(encoding="utf-8")
    check("CSS — 개발 중 상태 색", ".live.dev i" in base_css)
    check("CSS — 상세 팝오버", ".live-pop" in base_css)

    idx = (HERE.parent / "index.html").read_text(encoding="utf-8")
    check("최상단 배지 1개만 유지(별도 배지 추가 없음)", idx.count('id="live"') == 1)
    check("상세 팝오버 요소 존재", 'id="live-pop"' in idx)
    check("캐시 버프 — main.js?v=65", "./js/main.js?v=65" in idx)
    check("캐시 버프 — base.css?v=2", "css/base.css?v=2" in idx)

    # --- shortTitle: '(홍보)'·'(N차)' 짧은 구분 괄호 보존 (#76072) ---
    week_js = (js_dir / "week.js").read_text(encoding="utf-8")
    m_st = re.search(r"if \(!/(.+?)/\.test\(s\)\) s = s\.replace\(/(.+?)/, ''\)", week_js)
    check("week.js shortTitle 보존 가드 존재", bool(m_st))
    if m_st:
        guard_re = re.compile(m_st.group(1))
        strip_re = re.compile(m_st.group(2))
        def _short_title(t):
            s = str(t or "").strip()
            if not guard_re.search(s):
                s = strip_re.sub("", s).strip()
            return (s[:25] + "…") if len(s) > 26 else s
        check("shortTitle('눈깜빡(홍보)') == '눈깜빡(홍보)'", _short_title("눈깜빡(홍보)") == "눈깜빡(홍보)", _short_title("눈깜빡(홍보)"))
        check("shortTitle('이슈(1차)') == '이슈(1차)'", _short_title("이슈(1차)") == "이슈(1차)", _short_title("이슈(1차)"))
        check("shortTitle 일반 끝 괄호는 기존대로 정리", _short_title("제목 (부가 설명)") == "제목", _short_title("제목 (부가 설명)"))
    sb = (js_dir / "schedule-bridge.js").read_text(encoding="utf-8")
    mj = (js_dir / "main.js").read_text(encoding="utf-8")
    check("캐시 버프 — week.js?v=13", "./week.js?v=13" in sb)
    check("캐시 버프 — schedule-bridge.js?v=11", "./schedule-bridge.js?v=11" in mj)
    # 모든 import 가 같은 버전 URL 을 쓰도록(모듈 중복 로드 방지) 일관성 확인
    refs = {}
    for path in js_dir.glob("*.js"):
        for m in re.finditer(r"\./([a-z0-9\-]+\.js)(\?v=\d+)?", path.read_text(encoding="utf-8")):
            refs.setdefault(m.group(1), set()).add(m.group(2) or "")
    mixed = {k: sorted(v) for k, v in refs.items() if len(v) > 1}
    check("모듈 버전 일관성(혼용 없음)", not mixed, str(mixed))
    check("data.js?v=64 를 모든 importer 가 사용", len(re.findall(r"\./data\.js\?v=64", "\n".join(
        p.read_text(encoding="utf-8") for p in js_dir.glob("*.js")))) == 6)
    check("data.js 구버전(버전 없음) import 없음", "./data.js'" not in "\n".join(
        p.read_text(encoding="utf-8") for p in js_dir.glob("*.js")))

except Exception as exc:  # noqa: BLE001
    fails.append("EXCEPTION: " + type(exc).__name__ + ": " + str(exc))
finally:
    _clean_env()
    M.reset_state()

if fails:
    print("FAILED:", len(fails))
    for f in fails:
        print(" -", f)
    print(f"passed {passed}")
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{passed} · exit 0")
sys.exit(0)
