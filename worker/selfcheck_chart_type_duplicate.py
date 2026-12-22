# -*- coding: utf-8 -*-
"""selfcheck_chart_type_duplicate.py — 눈깜빡 착시 도표(chart_type) 교차 편 중복 차단 자체 점검 (2026-12-22)

DB·네트워크 없이 `python selfcheck_chart_type_duplicate.py` 로 실행한다.
- pick_chart(exclude=...) — 최근 편에 쓴 착시 종류를 빼고 고른다(활성 8종 순환 · 최근 5편 제외)
- _recent_chart_types — mp4_reviews meta.chart_type 또는 images[0].credit '(type)' 에서 최근 편 종류를 읽는다(기본 limit=5)
- _audit_prompt — QM 프롬프트에 최근 편 착시 종류·금기 목록(qm.forbidden)이 실린다
- run_production_meeting — 최근 편과 같은 chart_type 이면 하드 차단(LLM 호출 전)
- produce_video — 제작회의 게이트 전에 chart_type 을 확정하고, insert_review meta 에 chart_type 을 남긴다
- BLINK_CHART_BRIEFS — 활성 8종 전부 영어 대본용 착시 설명이 있다
통과 → OK · exit 0, 실패 → 실패 항목 출력 · exit 1
"""
import inspect
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_a1_meeting as M  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import mw_pillow_chart as PC  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ① pick_chart exclude — 힌트가 최근 종류와 같아도 다른 종류로 돌린다 (활성 8종)
ACTIVE8 = ["afterimage", "motion_aftereffect", "cafe_wall", "hering", "muller_lyer",
           "ebbinghaus", "checker_shadow", "ponzo"]
check("8 active charts", list(PC.chart_types()) == ACTIVE8, str(PC.chart_types()))
check("pick no exclude", PC.pick_chart("보색 잔상 착시 — 하트") == "afterimage")
check("pick exclude 1", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["afterimage"]) == "motion_aftereffect")
check("pick exclude 2", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["afterimage", "motion_aftereffect"]) == "cafe_wall")
check("pick exclude all fallback", PC.pick_chart("보색 잔상", seed=2, exclude=list(PC.ACTIVE_CHARTS)) == "cafe_wall")
check("pick unknown exclude ignored", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["bogus"]) == "afterimage")
check("pick seed no exclude", [PC.pick_chart("", "", seed=s) for s in (1, 2, 3)] == ["motion_aftereffect", "cafe_wall", "hering"])
# 최근 5편 제외 — 8종 중 남은 3종 안에서만 고른다(같은 착시 최소 6편 뒤 재등장)
_ex5 = ACTIVE8[:5]
_pool5 = [PC.pick_chart("보색 잔상 착시 — 하트", seed=s, exclude=_ex5) for s in range(12)]
check("pick exclude recent 5", all(x in ACTIVE8[5:] for x in _pool5) and set(_pool5) == set(ACTIVE8[5:]), str(_pool5))
check("pick exclude 5 hint skipped", PC.pick_chart("보색 잔상 착시 — 하트", exclude=_ex5) in ACTIVE8[5:])
# 최근 5편 제외 순환 — 한 종류가 최근 5편 안에 다시 나오지 않는다 (seed=0 고정: 8종이 차례로 순환)
_hist, _repeat_bad = [], []
for _i in range(30):
    _pick = PC.pick_chart("", "", seed=0, exclude=_hist[-5:])
    if _pick in _hist[-5:]:
        _repeat_bad.append((_i, _pick))
    _hist.append(_pick)
check("no repeat within 5 eps", not _repeat_bad, str(_repeat_bad[:3]))
# 실제 흐름처럼 매 편 해시로 뽑은 seed 를 흉내 내면 8종 전부가 고르게 다시 나온다
import random as _random  # noqa: E402
_rng = _random.Random(20261222)
_hist2, _bad2 = [], []
for _i in range(200):
    _pick = PC.pick_chart("", "", seed=_rng.randrange(1_000_000), exclude=_hist2[-5:])
    if _pick in _hist2[-5:]:
        _bad2.append((_i, _pick))
    _hist2.append(_pick)
check("200 eps no repeat within 5", not _bad2, str(_bad2[:3]))
check("200 eps covers all 8", set(_hist2) == set(ACTIVE8), str(sorted(set(_hist2))))
_under = {k: _hist2.count(k) for k in ACTIVE8 if _hist2.count(k) < 8}
check("200 eps balanced (all >= 8)", not _under, str(_under))


# ② 최근 편 chart_type 조회 — DB 오류는 빈 목록, credit 에서도 읽는다
class _FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        return [{"rows": self.rows}]


class _BadDB:
    def q(self, sql):
        raise RuntimeError("no db")


_db = _FakeDB([{"chart_type": "", "credit": "AI chart (afterimage)"},
               {"chart_type": "cafe_wall", "credit": "AI chart (cafe_wall)"}])
check("recent types parse", P._recent_chart_types(_db) == ["afterimage", "cafe_wall"], str(_db.rows))
check("recent types sql limit 5", "channel = 'nyunkkambbak'" in _db.sqls[0] and "limit 5" in _db.sqls[0], _db.sqls[0])
check("recent limit constant 5", int(getattr(P, "RECENT_CHART_LIMIT", 0)) == 5, str(getattr(P, "RECENT_CHART_LIMIT", None)))
check("recent limit default 5", inspect.signature(P._recent_chart_types).parameters["limit"].default == 5,
      str(inspect.signature(P._recent_chart_types)))
_rows5 = [{"chart_type": k, "credit": ""} for k in ACTIVE8[:5]]
_db5 = _FakeDB(_rows5)
check("recent types keeps 5 distinct", P._recent_chart_types(_db5) == ACTIVE8[:5], str(P._recent_chart_types(_db5)))
_db5b = _FakeDB(_rows5)
P._recent_chart_types(_db5b, limit=3)
check("recent limit 3 sql", "limit 3" in _db5b.sqls[0], _db5b.sqls[0])
check("recent types legacy credit", P._recent_chart_types(_FakeDB([{"chart_type": "", "credit": "AI 도표(afterimage)"}])) == ["afterimage"])
check("recent types db error", P._recent_chart_types(_BadDB()) == [])

# ③ QM 프롬프트 — 최근 편 착시 종류 + 금기 목록
_ny_job = {"topic": "주제", "chart_type": "afterimage", "recent_chart_types": ["afterimage", "cafe_wall"],
           "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
_ny_script = {"title": "제목", "chart_type": "afterimage",
              "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"}]}
_ny_prompt = P._audit_prompt(_ny_job, C.get_channel("nyunkkambbak"), _ny_script, _ny_job["images_meta"])
check("audit nyun recent list", "최근 편 착시 종류(afterimage, cafe_wall)" in _ny_prompt)
check("audit nyun forbidden block", "[채널 금기 — 하나라도 어기면 fail]" in _ny_prompt)
check("audit nyun forbidden item", "이전 편과 같은 착시 도표(chart_type)" in _ny_prompt)
_empty_job = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
_empty_prompt = P._audit_prompt(_empty_job, C.get_channel("nyunkkambbak"), {"title": "제목", "scenes": [{"text": "t", "tts": "t"}]}, _empty_job["images_meta"])
check("audit nyun recent none", "최근 편 착시 종류(없음)" in _empty_prompt)
_ko_prompt = P._audit_prompt(_ny_job, C.get_channel("vector"), _ny_script, _ny_job["images_meta"])
check("audit other channel unchanged", "[채널 금기" not in _ko_prompt and "교차 편" not in _ko_prompt)

# ④ 제작회의 하드 게이트 — 최근 편과 같은 chart_type 이면 LLM 호출 전 차단
_ny_conf = C.get_channel("nyunkkambbak")
_dup_job = {"channel": "nyunkkambbak", "topic": "flag afterimage", "memo": "", "link": "",
            "chart_type": "afterimage", "recent_chart_types": ["afterimage", "cafe_wall"]}
_dup = M.run_production_meeting(None, _dup_job, _ny_conf)
check("meeting blocks duplicate", _dup.get("result") == "blocked" and _dup.get("model") == "rules", str(_dup.get("result")))
check("meeting chart_type check", (_dup.get("checks") or {}).get("chart_type", {}).get("pass") is False)
check("meeting duplicate reason", "chart_type(afterimage)" in " ".join(_dup.get("reasons") or []), str(_dup.get("reasons")))
_orig_judge = M._llm_judge
try:
    M._llm_judge = lambda job, conf, today, visual: (
        {"blocked": False, "timeliness": {"pass": True, "reason": ""}, "fit": {"pass": True, "reason": ""},
         "meta": {"pass": True, "reason": ""}, "reasons": []}, "mock")
    _ok_job = dict(_dup_job, chart_type="motion_aftereffect")
    _ok = M.run_production_meeting(None, _ok_job, _ny_conf)
    check("meeting passes new type", _ok.get("result") == "pass"
          and (_ok.get("checks") or {}).get("chart_type", {}).get("pass") is True, str(_ok.get("result")))
finally:
    M._llm_judge = _orig_judge

# ⑤ 제작 순서·기록 — chart_type 확정이 제작회의 게이트보다 먼저, meta 에 chart_type 저장
_src_produce = inspect.getsource(P.produce_video)
check("produce picks chart before meeting",
      -1 < _src_produce.find("_recent_chart_types(db)") < _src_produce.find("# ---- 제작회의 게이트"))
check("produce passes exclude", "exclude=_recent_ct" in _src_produce)
check("produce stores recent list", 'job["recent_chart_types"] = _recent_ct' in _src_produce)
check("review meta chart_type", '"chart_type": str(job.get("chart_type") or "")' in inspect.getsource(P.insert_review))

# ⑥ 활성 8종 전부 영어 대본용 착시 설명(BLINK_CHART_BRIEFS) 이 있다
for _k in ACTIVE8:
    check(f"brief {_k}", bool(str(P.BLINK_CHART_BRIEFS.get(_k) or "").strip()))
check("briefs cover 8", set(ACTIVE8).issubset(set(P.BLINK_CHART_BRIEFS)))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK")
