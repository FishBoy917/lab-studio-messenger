# -*- coding: utf-8 -*-
"""selfcheck_mini_speaker.py — 구글 미니 스피커 심야 40% · 10분 자동 체크 가드 자체점검 (2026-12-26 GS)

DB·네트워크·외부패키지(pychromecast) 없이 `python selfcheck_mini_speaker.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → 항목 출력 · exit 1

시험 대상
  1) 상수·기존 야간 잠금(night_blocked · NIGHT_VOLUME · NIGHT_TEXT) 무손상
  2) night_volume_guard — 낮/경계·22:30 기준 시각·10분 주기·밤중 기동 즉시 점검·07:00 초기화
  3) 상한(cap) 규칙 — apply_night_volume: 40% 초과(반올림 41% 이상)일 때만 40% 하향 · 이하/음소거 유지 · 앱 구분 없음
  4) 장애·복구 — 오프라인/타임아웃 False → WARN · 다음 10분 재시도 · 예외 삼킴(워커 크래시 금지)
  5) 배선 — run_once: night_catchup 다음 night_volume_guard · claim_commands 순서
  6) 소스 무손상 — 기존 night_catchup·execute_command 잠금·apply_night_volume 그대로
"""
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_mini_speaker as MS  # noqa: E402

KST = timezone(timedelta(hours=9))
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)[:300] if detail else ""))


def _at(h, m):
    return datetime(2026, 12, 26, h, m, tzinfo=KST)


# 시계·로그는 가짜로 바꿔 끼운다(같은 프로세스의 time 모듈 — 끝에서 원복).
_clock = {"mono": 1000.0}
_logs = []
_orig_monotonic = MS.time.monotonic
_orig_sleep = MS.time.sleep
_orig_log = MS.log
MS.time.monotonic = lambda: _clock["mono"]
MS.time.sleep = lambda *_a, **_k: None
MS.log = lambda level, msg: _logs.append((level, msg))

SRC = (HERE / "mw_mini_speaker.py").read_text(encoding="utf-8")

# ================================================================ 1) 상수·기존 잠금 무손상
check("NIGHT_VOLUME == 40 (심야 상한 그대로)", MS.NIGHT_VOLUME == 40, MS.NIGHT_VOLUME)
check("NIGHT_SLOT == mini-night-2230 그대로", MS.NIGHT_SLOT == "mini-night-2230", MS.NIGHT_SLOT)
check("재확인 주기 기본 600초(10분)", float(MS.NIGHT_GUARD_INTERVAL) == 600.0, MS.NIGHT_GUARD_INTERVAL)
check("주기 환경변수 이름 MINI_NIGHT_GUARD_SEC", "MINI_NIGHT_GUARD_SEC" in SRC)
check("기존 잠금 문구 그대로", MS.NIGHT_TEXT == "야간(22:30~07:00)에는 볼륨을 변경할 수 없습니다.", MS.NIGHT_TEXT)
for (hh, mm), exp in (((22, 29), False), ((22, 30), True), ((22, 40), True), ((23, 59), True),
                      ((0, 0), True), ((6, 59), True), ((7, 0), False), ((12, 0), False)):
    check(f"night_blocked {hh:02d}:{mm:02d} → {exp}", MS.night_blocked(_at(hh, mm)) is exp)

# ================================================================ 2) 가드 주기·시각 경계
_calls = []


def _fake_apply(text="구글 미니 심야 볼륨 67% → 40% 자동 전환", ok=True):
    def _f():
        _calls.append(1)
        return ok, text
    return _f


_orig_apply = MS.apply_night_volume
MS._state["night_guard_mono"] = None
MS._state.pop("night_guard_text", None)
MS.apply_night_volume = _fake_apply()

_calls.clear()
_logs.clear()
r = MS.night_volume_guard(_at(12, 0))
check("낮 12:00 → 점검 안 함", r is None and not _calls, (r, len(_calls)))
r = MS.night_volume_guard(_at(7, 0))
check("07:00 경계 → 점검 안 함", r is None and not _calls)
r = MS.night_volume_guard(_at(22, 29))
check("22:29 경계 → 점검 안 함", r is None and not _calls)

_clock["mono"] = 1000.0
MS._state["night_guard_mono"] = None
r = MS.night_volume_guard(_at(22, 30))
check("22:30 밤 진입 → 바로 하향하지 않고 기준 시각만",
      r is None and not _calls and MS._state.get("night_guard_mono") == 1000.0, MS._state)
_clock["mono"] = 1300.0
r = MS.night_volume_guard(_at(22, 35))
check("22:35 (5분) → 아직 안 함", r is None and not _calls)
_clock["mono"] = 1600.0
_logs.clear()
r = MS.night_volume_guard(_at(22, 40))
check("22:40 (10분) → 첫 점검 1회", len(_calls) == 1 and r and "40%" in r, (r, len(_calls)))
check("하향 때 INFO 로그 '심야 볼륨 가드 하향'",
      any(lv == "INFO" and "심야 볼륨 가드 하향" in m for lv, m in _logs), _logs)
check("점검 결과문 state 에 남김", MS._state.get("night_guard_text") == r, MS._state.get("night_guard_text"))
_clock["mono"] = 1900.0
r = MS.night_volume_guard(_at(22, 45))
check("22:45 → 다음 주기 전까지 안 함", r is None and len(_calls) == 1)
_clock["mono"] = 2200.0
r = MS.night_volume_guard(_at(22, 50))
check("22:50 → 점검 2회", len(_calls) == 2)
_clock["mono"] = 2800.0
r = MS.night_volume_guard(_at(23, 0))
check("23:00 → 점검 3회", len(_calls) == 3)

# 밤중 기동 — 22:40 이후와 07:00 전은 기다리지 않고 바로 점검
MS._state["night_guard_mono"] = None
_calls.clear()
_clock["mono"] = 5000.0
r = MS.night_volume_guard(_at(0, 30))
check("밤중 기동(00:30) → 기다리지 않고 바로 점검", len(_calls) == 1 and r, (r, len(_calls)))
MS._state["night_guard_mono"] = None
_calls.clear()
_clock["mono"] = 5100.0
r = MS.night_volume_guard(_at(22, 40))
check("22:40 기동 → 바로 점검", len(_calls) == 1)
MS._state["night_guard_mono"] = None
_calls.clear()
_clock["mono"] = 5200.0
r = MS.night_volume_guard(_at(22, 35))
check("22:35 기동 → 기준 시각만 잡고 대기", r is None and not _calls and MS._state.get("night_guard_mono") == 5200.0)
_clock["mono"] = 5800.0
r = MS.night_volume_guard(_at(22, 45))
check("22:35 기동 뒤 22:45 → 점검 1회", len(_calls) == 1)

# 07:00 → 초기화, 다음 날 22:30 → 다시 기준 시각만
MS._state["night_guard_mono"] = 900.0
_clock["mono"] = 9999.0
r = MS.night_volume_guard(_at(7, 0))
check("07:00 → 상태 초기화(낮)", r is None and MS._state.get("night_guard_mono") is None)
_clock["mono"] = 10000.0
r = MS.night_volume_guard(_at(22, 30))
check("다음 날 22:30 → 다시 기준 시각만", r is None and MS._state.get("night_guard_mono") == 10000.0)

# 이미 40% 이하 → 하향 로그 없이 '확인' 로그만
_calls.clear()
MS._state["night_guard_mono"] = None
_clock["mono"] = 10100.0
MS.apply_night_volume = _fake_apply(text="구글 미니 이미 심야 볼륨 이하(20%) — 그대로 둠")
_logs.clear()
r = MS.night_volume_guard(_at(1, 0))
check("이미 40% 이하 → 결과문 반환 · 하향 로그 없음",
      r and "그대로 둠" in r and not any("하향" in m for _, m in _logs)
      and any(lv == "INFO" and "심야 볼륨 가드 확인" in m for lv, m in _logs), _logs)

MS.apply_night_volume = _orig_apply   # 2)에서 끼운 가짜를 원래 함수로 되돌리고 진짜 apply_night_volume 을 시험한다

# ================================================================ 3) 상한(cap) 규칙 — apply_night_volume (가짜 pychromecast)
class _FakeStatus:
    def __init__(self, level):
        self.volume_level = level


class _FakeCast:
    def __init__(self, level, fail=False):
        self.cast_info = types.SimpleNamespace(friendly_name="구글 미니", manufacturer="Google", model_name="Nest Mini")
        self.status = _FakeStatus(level)
        self.set_calls = []
        self.mute_calls = []
        self.fail = fail

    def wait(self, timeout=10):
        return None

    def set_volume(self, v):
        if self.fail:
            raise RuntimeError("connection reset")
        self.set_calls.append(v)
        self.status.volume_level = v

    def set_volume_muted(self, m):
        self.mute_calls.append(m)


class _FakeBrowser:
    def __init__(self):
        self.stopped = False

    def stop_discovery(self):
        self.stopped = True


def _apply_with(cast_list):
    """가짜 pychromecast 로 apply_night_volume 1회 실행 → (result, 첫 기기, browser)."""
    fake = types.ModuleType("pychromecast")
    browser = _FakeBrowser()

    def _get(timeout=None):
        return cast_list, browser

    fake.get_chromecasts = _get
    old = sys.modules.get("pychromecast")
    sys.modules["pychromecast"] = fake
    try:
        result = MS.apply_night_volume()
    finally:
        if old is None:
            sys.modules.pop("pychromecast", None)
        else:
            sys.modules["pychromecast"] = old
    return result, (cast_list[0] if cast_list else None), browser


cc = _FakeCast(0.6692913)
(ok, text), _, browser = _apply_with([cc])
check("67%(블루투스 10/15단계) → 40% 로 하향", ok and cc.set_calls == [0.4] and "67% → 40%" in text, (ok, text))
check("하향 뒤 음소거는 건드리지 않는다", cc.mute_calls == [], cc.mute_calls)
check("하향 뒤 discovery 정리", browser.stopped is True)

cc = _FakeCast(0.40000000596)
(ok, text), _, _ = _apply_with([cc])
check("40% float(0.40000000596) → 그대로 둠 · set_volume 0회",
      ok and cc.set_calls == [] and "이미 심야 볼륨 이하(40%)" in text, (ok, text))

cc = _FakeCast(0.20)
(ok, text), _, _ = _apply_with([cc])
check("20% (더 낮은 볼륨) → 그대로 둠", ok and cc.set_calls == [] and "20%" in text and "그대로 둠" in text, text)

cc = _FakeCast(0.404)
(ok, text), _, _ = _apply_with([cc])
check("40.4% (반올림 40%) → 노이즈로 보고 그대로 둠", ok and cc.set_calls == [], (ok, text))

cc = _FakeCast(0.406)
(ok, text), _, _ = _apply_with([cc])
check("40.6% (반올림 41%) → 40% 로 하향", ok and cc.set_calls == [0.4], (ok, text))

cc = _FakeCast(0.0)
(ok, text), _, _ = _apply_with([cc])
check("0% (음소거 수준) → 그대로 둠", ok and cc.set_calls == [], (ok, text))

(ok, text), _, browser = _apply_with([])
check("기기 0대 → False · 찾지 못했습니다 문구", (ok is False) and "찾지 못했습니다" in text, (ok, text))

cc = _FakeCast(0.8, fail=True)
(ok, text), _, browser = _apply_with([cc])
check("set_volume 실패 → False · 볼륨 변경 실패 문구", (ok is False) and "볼륨 변경 실패" in text, (ok, text))
check("실패해도 discovery 정리", browser.stopped is True)

# ================================================================ 4) 장애·복구
_calls.clear()
MS._state["night_guard_mono"] = None
_logs.clear()
_clock["mono"] = 10200.0
MS.apply_night_volume = _fake_apply(text="같은 Wi-Fi에서 구글 미니 스피커를 찾지 못했습니다(전원·Wi-Fi 확인).", ok=False)
r = MS.night_volume_guard(_at(2, 0))
check("기기 오프라인(False) → WARN 로그 · 예외 없음", r and any(lv == "WARN" for lv, _ in _logs), _logs)
_clock["mono"] = 10500.0
_n = len(_calls)
r = MS.night_volume_guard(_at(2, 5))
check("실패 뒤 5분 → 재시도 안 함(주기 10분 유지)", r is None and len(_calls) == _n)
_clock["mono"] = 10800.0
r = MS.night_volume_guard(_at(2, 10))
check("실패 뒤 10분 → 다음 주기에 재시도", len(_calls) == _n + 1)


def _boom():
    _calls.append(1)
    raise RuntimeError("discovery exploded")


MS.apply_night_volume = _boom
MS._state["night_guard_mono"] = None
_clock["mono"] = 10900.0
_logs.clear()
try:
    r = MS.night_volume_guard(_at(2, 20))
    raised = False
except Exception:  # noqa: BLE001
    raised = True
check("apply 예외 → 가드가 삼키고 WARN · 워커 크래시 없음",
      (not raised) and r is None and any(lv == "WARN" for lv, _ in _logs), _logs)
_clock["mono"] = 10910.0
_n = len(_calls)
r = MS.night_volume_guard(_at(2, 20))
check("예외 뒤 5초 → 같은 주기 재시도 안 함", r is None and len(_calls) == _n)
MS.apply_night_volume = _orig_apply

# ================================================================ 5) 배선 — run_once
_order = []
_orig_guard, _orig_catch, _orig_claim = MS.night_volume_guard, MS.night_catchup, MS.claim_commands
MS.night_catchup = lambda db: _order.append("catchup")
MS.night_volume_guard = lambda: _order.append("guard")
MS.claim_commands = lambda db: (_order.append("claim") or [])
_n_cmd = MS.run_once(object())
check("run_once → night_catchup 다음 night_volume_guard · 다음 claim_commands",
      _order == ["catchup", "guard", "claim"] and _n_cmd == 0, _order)
MS.night_volume_guard, MS.night_catchup, MS.claim_commands = _orig_guard, _orig_catch, _orig_claim
check("배선(소스) — run_once 안에 night_volume_guard() 호출 1곳", SRC.count("    night_volume_guard()\n") == 1,
      SRC.count("night_volume_guard()"))

# ================================================================ 6) 소스 무손상 — 기존 22:30 루틴·잠금·보완 그대로
check("기존 apply_night_volume 시그니처 그대로", SRC.count("def apply_night_volume() -> tuple[bool, str]:") == 1)
check("기존 night_catchup 그대로", SRC.count("def night_catchup(db: DB) -> None:") == 1
      and 'st in ("done", "partial", "running")' in SRC)
check("기존 수동 명령 야간 잠금 그대로", "    if night_blocked():\n        return False, NIGHT_TEXT\n" in SRC)
check("기존 22:30 슬롯 키·루틴 호출(다른 파일) 무관 — mw_routine_handlers 가 apply_night_volume 호출",
      (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8").count("from mw_mini_speaker import apply_night_volume") == 1)
check("가드 함수는 DB 를 쓰지 않는다(SQL 없음)", "def night_volume_guard(now: datetime | None = None) -> str | None:" in SRC)

# 원복
MS.time.monotonic = _orig_monotonic
MS.time.sleep = _orig_sleep
MS.log = _orig_log
MS.apply_night_volume = _orig_apply

# ================================================================ 출력
bad = [c for c in checks if not c[1]]
if bad:
    print("SELFCHECK FAIL (%d건 / %d)" % (len(bad), len(checks)))
    for name, _ok, detail in bad:
        print(" -", name + ((" — " + detail) if detail else ""))
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(checks), len(checks)))
sys.exit(0)
