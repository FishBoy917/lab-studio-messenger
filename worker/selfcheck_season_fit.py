# -*- coding: utf-8 -*-
"""selfcheck_season_fit.py — 쇼핑 제작회의 season_fit 하드 파싱 게이트 + 통과/차단 기록 자체 점검 (2026-12-29 SF).

DB·네트워크 없음(mock). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. SHOP_MEETING_PROMPT 출력 JSON 예시에 season_fit 키(checks 4키 필수) · format() 유지
  B. _parse_shop_verdict — season_fit false·누락·비bool → 무조건 blocked · checks 4키
  C. shop_script_fit_check — 통과·차단 INFO 로그(season_fit 결과 포함)
  D. producer _meeting_record — mp4_reviews.meta.meeting · schedule_runs.evidence.gate 기록
"""
import inspect
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_a1_meeting as MT  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_gemini as GM  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def _ok(season=True):
    checks = {"script_flow": {"pass": True, "reason": "ok"}, "hook3s": {"pass": True, "reason": "ok"},
              "photo_layout": {"pass": True, "reason": "ok"}}
    if season is not None:
        checks["season_fit"] = {"pass": season, "reason": "겨울 방한 적합" if season else "여름 샌들 — 비시즌"}
    return {"result": "pass", "checks": checks, "reasons": []}


# ====================================================================== A. 프롬프트 JSON 예시
_smp = MT.SHOP_MEETING_PROMPT
check("A1 프롬프트 출력 JSON 예시에 season_fit 키 + 4키 필수 문구",
      '"season_fit":{{"pass":true,"reason":".."}}' in _smp and "checks 4키 모두 필수" in _smp
      and "checks.season_fit.pass=false" in _smp)
try:
    _fmt = _smp.format(channel_name="쉼표의자리", target="t", topic="무선 청소기", hook="h", demand="겨울 현관 미끄럼",
                       photo_desc="1번 …", script="s", now_text="2026-12-29 14:00")
    _okfmt = '"season_fit"' in _fmt and "2026-12-29 14:00" in _fmt
except Exception:  # noqa: BLE001
    _okfmt = False
check("A2 SHOP_MEETING_PROMPT.format() — season_fit 예시 그대로 출력", _okfmt)

# ====================================================================== B. _parse_shop_verdict 하드 게이트
v_pass = MT._parse_shop_verdict(json.dumps(_ok(True), ensure_ascii=False))
check("B1 전부 통과 + season_fit true → pass · checks 4키",
      v_pass is not None and v_pass["result"] == "pass"
      and set(v_pass["checks"].keys()) == {"script_flow", "hook3s", "photo_layout", "season_fit"}
      and v_pass["checks"]["season_fit"]["pass"] is True)

v_sf_false = MT._parse_shop_verdict(json.dumps(_ok(False), ensure_ascii=False))
check("B2 result=pass 여도 season_fit false → 무조건 blocked + 사유",
      v_sf_false is not None and v_sf_false["result"] == "blocked"
      and v_sf_false["checks"]["season_fit"]["pass"] is False
      and any("season_fit" in r for r in v_sf_false["reasons"]), str(v_sf_false)[:200])

v_sf_missing = MT._parse_shop_verdict(json.dumps(_ok(None), ensure_ascii=False))
check("B3 season_fit 키 누락 → 무조건 blocked + 누락 사유",
      v_sf_missing is not None and v_sf_missing["result"] == "blocked"
      and v_sf_missing["checks"]["season_fit"]["pass"] is False
      and any("판정 누락" in r for r in v_sf_missing["reasons"]), str(v_sf_missing)[:200])

v_sf_str = MT._parse_shop_verdict(json.dumps(
    {"result": "pass", "checks": {"script_flow": {"pass": True}, "hook3s": {"pass": True},
                                  "photo_layout": {"pass": True}, "season_fit": {"pass": "true"}}}, ensure_ascii=False))
check("B4 season_fit pass 가 문자열 'true' → true 만 인정 · blocked",
      v_sf_str is not None and v_sf_str["result"] == "blocked" and v_sf_str["checks"]["season_fit"]["pass"] is False)

v_blocked = MT._parse_shop_verdict(json.dumps(
    {"result": "blocked", "checks": _ok(True)["checks"], "reasons": ["다른 사유"]}, ensure_ascii=False))
check("B5 result=blocked + season_fit true → blocked 유지",
      v_blocked is not None and v_blocked["result"] == "blocked" and "다른 사유" in v_blocked["reasons"])

v_nochecks = MT._parse_shop_verdict(json.dumps({"result": "pass", "checks": {}}, ensure_ascii=False))
check("B6 checks 비어 있음 → blocked(season_fit 누락)",
      v_nochecks is not None and v_nochecks["result"] == "blocked"
      and v_nochecks["checks"]["season_fit"]["pass"] is False)

# ====================================================================== C. shop_script_fit_check INFO 로그
_CONF = {"key": "comma", "name": "쉼표의자리", "target": "20~30대 1인가구"}
_JOB = {"channel": "comma", "topic": "테스트 상품", "slot_key": "shopq-20261230-01"}
_SCRIPT = {"scenes": [{"text": "고충 훅", "tts": "고충 훅"}, {"text": "특징", "tts": "특징"}]}
_LOGS = []


def _fake_log(level, msg, *a, **k):
    _LOGS.append((level, str(msg)))


with patch.object(MT, "log", side_effect=_fake_log):
    with patch.object(GM, "call_gemini", return_value=json.dumps(_ok(True), ensure_ascii=False)), \
         patch.object(GM, "call_groq", return_value=json.dumps(_ok(True), ensure_ascii=False)):
        f_pass = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, ["/tmp/a.jpg"], "훅")
    with patch.object(GM, "call_gemini", return_value=json.dumps(_ok(False), ensure_ascii=False)), \
         patch.object(GM, "call_groq", return_value=json.dumps(_ok(False), ensure_ascii=False)):
        f_block = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, ["/tmp/a.jpg"], "훅")

check("C1 통과 시 INFO 로그(season_fit=pass) + result pass",
      f_pass.get("result") == "pass" and any(
          lv == "INFO" and "제작회의 통과" in m and "season_fit=pass" in m for lv, m in _LOGS), str(_LOGS)[:300])
check("C2 season_fit=false 면 result=pass 응답이어도 blocked + 차단 INFO 로그(season_fit=fail)",
      f_block.get("result") == "blocked" and any(
          lv == "INFO" and "제작회의 차단" in m and "season_fit=fail" in m for lv, m in _LOGS), str(_LOGS)[:300])

# ====================================================================== D. producer _meeting_record · meta · evidence
_rec = P._meeting_record({"result": "pass", "model": "gemini:gemini-3.5-flash-lite", "stage": "shop_script",
                          "checked_at": "2026-12-30 01:02", "reasons": [], "checks": _ok(True)["checks"]})
check("D1 _meeting_record — result·model·stage·checks 4키·season_fit.pass",
      _rec.get("result") == "pass" and _rec.get("model", "").startswith("gemini:")
      and _rec.get("stage") == "shop_script"
      and _rec.get("checks") == {"script_flow": True, "hook3s": True, "photo_layout": True, "season_fit": True}
      and (_rec.get("season_fit") or {}).get("pass") is True
      and (_rec.get("season_fit") or {}).get("reason") == "겨울 방한 적합", str(_rec)[:300])
_rec_blk = P._meeting_record({"result": "blocked", "model": "gemini:x", "stage": "shop_script",
                              "reasons": ["season_fit: 여름 샌들 — 비시즌"], "checks": _ok(False)["checks"]})
check("D2 _meeting_record — 차단 시 season_fit false + 사유",
      _rec_blk.get("result") == "blocked" and (_rec_blk.get("season_fit") or {}).get("pass") is False
      and any("season_fit" in r for r in _rec_blk.get("reasons") or []), str(_rec_blk)[:300])
check("D3 _meeting_record 빈 값 — result 빈 문자열 · season_fit 키 없음",
      P._meeting_record(None).get("result") == "" and "season_fit" not in P._meeting_record({}))

_ir = inspect.getsource(P.insert_review)
check("D4 insert_review meta.meeting = _meeting_record(job.meeting)",
      'meta["meeting"] = _meeting_record(_mt)' in _ir)
_pp = inspect.getsource(P._run_planned_production)
check("D5 _run_planned_production — 하드코딩 gate 제거 · 통과 gate 에서 season_fit 기록",
      '"gate": {"result": "pass", "model": ""}' not in _pp and '"gate": _meeting_record' in _pp
      and '"gate": first.get("gate") or {}' in _pp)
_pp_src = inspect.getsource(P.run_production)
check("D6 run_production — 성공 gate _meeting_record(gate)",
      '"gate": _meeting_record(gate)}}' in _pp_src)
_all = inspect.getsource(P)
check("D7 producer — gate 하드코딩 잔존 0",
      '"gate": {"result":' not in _all)


class _FakeDB:
    def q(self, sql):
        return []


_SLOT = {"title": "[쇼핑직렬] 쉼표의자리", "start_min": 60,
         "detail": {"channel": "comma", "handler": "produce", "cabinet_precheckout": True,
                    "assign_source": "cabinet", "cabinet_page_id": "pid-sf",
                    "topic": "테스트 상품", "memo": "메모", "link": "https://shop.example/x",
                    "targets": [{"channel": "comma", "count": 1}]}}
_fit_pass = {"result": "pass", "model": "gemini:gemini-3.5-flash-lite", "stage": "shop_script",
             "checked_at": "2026-12-30 01:02", "reasons": [], "checks": _ok(True)["checks"],
             "channel_name": "쉼표의자리", "topic": "테스트 상품"}
_fit_block = {"result": "blocked", "model": "gemini:gemini-3.5-flash-lite", "stage": "shop_script",
              "checked_at": "2026-12-30 01:02", "reasons": ["season_fit: 여름 샌들 — 비시즌"],
              "checks": _ok(False)["checks"], "channel_name": "쉼표의자리", "topic": "테스트 상품"}
os.environ["CABINET_MODE"] = "1"
try:
    with patch.object(P, "cabinet_checkout", side_effect=AssertionError("재출고 금지")), \
         patch.object(P, "produce_video", return_value={
             "ok": True, "review_id": "rid-sf", "title": "테스트 상품", "duration": 1.0, "video_url": "u",
             "job": {"meeting": _fit_pass}}):
        _r_ok = P._run_planned_production(_FakeDB(), _SLOT, "shopq-20261230-01", "2026-12-30", [("comma", 1)])
    _g_ok = ((_r_ok.get("evidence") or {}).get("gate") or {})
    check("D8 통과 evidence.gate — result·model·season_fit.pass 기록",
          _g_ok.get("result") == "pass" and _g_ok.get("model") == "gemini:gemini-3.5-flash-lite"
          and (_g_ok.get("season_fit") or {}).get("pass") is True, str(_g_ok)[:300])
    with patch.object(P, "cabinet_checkout", side_effect=AssertionError("재출고 금지")), \
         patch.object(P, "_meeting_alert", return_value=None), \
         patch.object(P, "produce_video", return_value={
             "ok": False, "reason": "meeting_blocked", "meeting": _fit_block,
             "failure_class": "deterministic", "fail_cause": "meeting_blocked"}):
        _r_blk = P._run_planned_production(_FakeDB(), _SLOT, "shopq-20261230-01", "2026-12-30", [("comma", 1)])
    _ev_blk = (_r_blk.get("evidence") or {})
    _g_blk = (_ev_blk.get("gate") or {})
    check("D9 차단 evidence — blocked True · gate.season_fit.pass False · reasons 기록",
          _ev_blk.get("blocked") is True and _g_blk.get("result") == "blocked"
          and (_g_blk.get("season_fit") or {}).get("pass") is False
          and any("season_fit" in r for r in _g_blk.get("reasons") or []), str(_ev_blk)[:300])
finally:
    os.environ.pop("CABINET_MODE", None)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
