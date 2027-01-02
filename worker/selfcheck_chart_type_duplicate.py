# -*- coding: utf-8 -*-
"""selfcheck_chart_type_duplicate.py — 눈깜빡 착시 도표(chart_type) 교차 편 중복 차단 자체 점검 (2026-12-22 · 2026-12-24 전체 이력·15종)

DB·네트워크 없이 `python selfcheck_chart_type_duplicate.py` 로 실행한다.
- pick_chart(exclude=...) — 전체 공개 이력에서 이미 쓴 종류를 빼고 고른다(활성 15종 · 안 쓴 종류 균등 난수 · 전 종 소진 시 LRU)
- _recent_chart_types — mp4_reviews meta.chart_type 또는 images[0].credit '(type)' 에서 전 기간 이력을 읽고(limit 없음),
  12-19 이전 공개분 PUBLISHED_LEGACY_CHARTS(ebbinghaus·checker_shadow·cafe_wall)를 맨 뒤에 붙인다
- _audit_prompt — QM 프롬프트에 이전 공개 이력 착시 종류·금기 목록(qm.forbidden)이 실린다
- run_production_meeting — 이전에 쓴 chart_type 과 같으면 하드 차단(LLM 호출 전)
- produce_video — 제작회의 게이트 전에 chart_type 을 확정하고, insert_review meta 에 chart_type 을 남긴다
- BLINK_CHART_BRIEFS — 활성 15종 전부 영어 대본용 착시 설명이 있다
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


# ① pick_chart exclude — 힌트가 쓴 종류와 같아도 다른 종류로 돌린다 (활성 15종)
ACTIVE15 = ["afterimage", "motion_aftereffect", "cafe_wall", "hering", "muller_lyer",
            "ebbinghaus", "checker_shadow", "ponzo",
            "hermann_grid", "scintillating_grid", "zollner", "poggendorff",
            "kanizsa_triangle", "jastrow", "troxler_fading"]
check("15 active charts", list(PC.chart_types()) == ACTIVE15, str(PC.chart_types()))
check("legacy published constant", tuple(PC.PUBLISHED_LEGACY_CHARTS) == ("ebbinghaus", "checker_shadow", "cafe_wall"),
      str(getattr(PC, "PUBLISHED_LEGACY_CHARTS", None)))
check("legacy constant in active", set(PC.PUBLISHED_LEGACY_CHARTS).issubset(set(ACTIVE15)))
check("pick no exclude", PC.pick_chart("보색 잔상 착시 — 하트") == "afterimage")
check("pick exclude 1 avoids", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["afterimage"]) not in ("afterimage",))
check("pick exclude 2 avoids", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["afterimage", "motion_aftereffect"])
      not in ("afterimage", "motion_aftereffect"))
check("pick exclude all LRU", PC.pick_chart("보색 잔상", seed=2, exclude=list(PC.ACTIVE_CHARTS)) == ACTIVE15[-1],
      str(PC.pick_chart("보색 잔상", seed=2, exclude=list(PC.ACTIVE_CHARTS))))
check("pick unknown exclude ignored", PC.pick_chart("보색 잔상 착시 — 하트", exclude=["bogus"]) == "afterimage")
# seed 균등 난수 — 1,400개 seed 가 15종에 고르게 퍼진다(편중 해소)
_picks = [PC.pick_chart("", "", seed=s) for s in range(1400)]
check("pick covers all 15", set(_picks) == set(ACTIVE15), str(sorted(set(_picks))))
_cnt = {k: _picks.count(k) for k in ACTIVE15}
check("pick uniform (all >= 60 of 1400)", min(_cnt.values()) >= 60, str(min(_cnt.values())))
check("pick deterministic same seed", PC.pick_chart("", "", seed=7) == PC.pick_chart("", "", seed=7))
# 안 쓴 종류가 남아 있으면 최근 5편을 뺀 10종 안에서만 고른다
_ex5 = ACTIVE15[:5]
_pool5 = [PC.pick_chart("보색 잔상 착시 — 하트", seed=s, exclude=_ex5) for s in range(40)]
check("pick exclude recent 5 stays out", all(x in ACTIVE15[5:] for x in _pool5), str(sorted(set(_pool5))))
check("pick exclude 5 hint skipped", PC.pick_chart("보색 잔상 착시 — 하트", exclude=_ex5) in ACTIVE15[5:])
# 전체 소진(LRU) — 15종을 다 쓰면 가장 오래 안 쓴 것(이력의 맨 끝)부터, 그 다음도 같은 순서로 한 바퀴
_hist = []
for _s in range(45):
    _excl = []
    for _k in reversed(_hist):          # 최신 사용 순(_recent_chart_types 와 같은 규칙)
        if _k not in _excl:
            _excl.append(_k)
    _hist.append(PC.pick_chart("", "", seed=_s * 7919 + 13, exclude=_excl))
check("first 15 all different", len(set(_hist[:15])) == 15, str(_hist[:15]))
check("LRU cycle repeats first-15 order", _hist[15:30] == _hist[:15], str(_hist[15:30]))
check("LRU cycle again", _hist[30:45] == _hist[:15])


# ② 전체 이력 chart_type 조회 — DB 오류 시에도 레거시 공개분 3종은 반환, credit 에서도 읽는다, 레거시 공개분 3종은 항상 뒤에 붙는다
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
check("recent types parse + legacy tail", P._recent_chart_types(_db) == ["afterimage", "cafe_wall", "ebbinghaus", "checker_shadow"],
      str(P._recent_chart_types(_db)))
check("recent types sql full history", "channel = 'nyunkkambbak'" in _db.sqls[0] and "limit" not in _db.sqls[0], _db.sqls[0])
check("no RECENT_CHART_LIMIT", not hasattr(P, "RECENT_CHART_LIMIT"), str(getattr(P, "RECENT_CHART_LIMIT", None)))
check("recent limit default None", inspect.signature(P._recent_chart_types).parameters["limit"].default is None,
      str(inspect.signature(P._recent_chart_types)))
_rows15 = [{"chart_type": k, "credit": ""} for k in reversed(ACTIVE15)]
_db15 = _FakeDB(_rows15)
check("recent types keeps all 15 distinct", P._recent_chart_types(_db15) == list(reversed(ACTIVE15)), str(P._recent_chart_types(_db15)))
_db15b = _FakeDB(_rows15)
P._recent_chart_types(_db15b, limit=3)
check("recent limit 3 sql", "limit 3" in _db15b.sqls[0], _db15b.sqls[0])
check("recent types legacy credit", P._recent_chart_types(_FakeDB([{"chart_type": "", "credit": "AI 도표(afterimage)"}]))
      == ["afterimage", "ebbinghaus", "checker_shadow", "cafe_wall"])
check("recent types db error keeps legacy", P._recent_chart_types(_BadDB()) == ["ebbinghaus", "checker_shadow", "cafe_wall"])

# ③ QM 프롬프트 — 이전 공개 이력 착시 종류 + 금기 목록
_ny_job = {"topic": "주제", "chart_type": "afterimage", "recent_chart_types": ["afterimage", "cafe_wall"],
           "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
_ny_script = {"title": "제목", "chart_type": "afterimage",
              "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"}]}
_ny_prompt = P._audit_prompt(_ny_job, C.get_channel("nyunkkambbak"), _ny_script, _ny_job["images_meta"])
check("audit nyun recent list", "이전 공개 이력의 착시 종류(afterimage, cafe_wall)" in _ny_prompt)
check("audit nyun forbidden block", "[채널 금기 — 하나라도 어기면 fail]" in _ny_prompt)
check("audit nyun forbidden item", "이전 편과 같은 착시 도표(chart_type)" in _ny_prompt)
_empty_job = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
_empty_prompt = P._audit_prompt(_empty_job, C.get_channel("nyunkkambbak"), {"title": "제목", "scenes": [{"text": "t", "tts": "t"}]}, _empty_job["images_meta"])
check("audit nyun recent none", "이전 공개 이력의 착시 종류(없음)" in _empty_prompt)
_ko_prompt = P._audit_prompt(_ny_job, C.get_channel("vector"), _ny_script, _ny_job["images_meta"])
check("audit other channel unchanged", "[채널 금기" not in _ko_prompt and "교차 편" not in _ko_prompt)

# ④ 제작회의 하드 게이트 — 이전에 쓴 chart_type 과 같으면 LLM 호출 전 차단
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

# ④-b 전 종 소진(LRU 재사용)과 게이트 충돌 해소 — 전 종을 다 쓴 경우에만 선정 1종을 게이트 목록에서 뺀다
_full15 = list(reversed(ACTIVE15))            # 최신 사용 순(맨 앞=가장 최근)
_gate_lru, _reused_lru = P._chart_gate_context(_full15, "afterimage")
check("gate ctx full-used reuse flag", _reused_lru is True and "afterimage" not in _gate_lru and len(_gate_lru) == 14, str(_gate_lru))
_short14 = [k for k in _full15 if k != "jastrow"]     # jastrow 미사용이 남아 있는 상태
_gate_short, _reused_short = P._chart_gate_context(_short14, "afterimage")
check("gate ctx unused remains not reuse", _reused_short is False and _gate_short == _short14, str(_gate_short))
_gate_new, _reused_new = P._chart_gate_context(_short14, "jastrow")
check("gate ctx brand-new type untouched", _reused_new is False and _gate_new == _short14)
# 전 종 소진이라도 LRU(가장 오래 안 쓴 것)가 아니면 면제하지 않는다 — 최근에 쓴 종류(rec 맨 앞)를 사전 지정한 경우
_gate_recent_type, _reused_recent_type = P._chart_gate_context(_full15, _full15[0])
check("gate ctx non-LRU recent type not exempt", _reused_recent_type is False and _gate_recent_type == _full15, str(_gate_recent_type[:3]))
# 전 종 소진(LRU 재사용) 상태의 제작회의는 통과, 미사용이 남았는데 쓴 종류는 여전히 차단
_orig_judge2 = M._llm_judge
try:
    M._llm_judge = lambda job, conf, today, visual: (
        {"blocked": False, "timeliness": {"pass": True, "reason": ""}, "fit": {"pass": True, "reason": ""},
         "meta": {"pass": True, "reason": ""}, "reasons": []}, "mock")
    _reuse_job = {"channel": "nyunkkambbak", "topic": "재사용 검증", "memo": "", "link": "",
                  "chart_type": "afterimage", "recent_chart_types": _gate_lru, "chart_reuse": True}
    _reuse_res = M.run_production_meeting(None, _reuse_job, _ny_conf)
    check("meeting passes LRU reuse", _reuse_res.get("result") == "pass"
          and (_reuse_res.get("checks") or {}).get("chart_type", {}).get("reuse") is True, str(_reuse_res.get("result")))
    _blocked_job = dict(_reuse_job, recent_chart_types=_short14, chart_reuse=False)
    _blocked_res = M.run_production_meeting(None, _blocked_job, _ny_conf)
    check("meeting blocks used type with unused left", _blocked_res.get("result") == "blocked"
          and (_blocked_res.get("checks") or {}).get("chart_type", {}).get("pass") is False, str(_blocked_res.get("result")))
    # 전 종 소진이라도 LRU 가 아닌 (사전 지정된 최근 종류) 경우 → 게이트가 그대로 차단
    _nonlru_job = dict(_reuse_job, chart_type=_full15[0], recent_chart_types=_full15, chart_reuse=False)
    _nonlru_res = M.run_production_meeting(None, _nonlru_job, _ny_conf)
    check("meeting blocks non-LRU type after all used", _nonlru_res.get("result") == "blocked"
          and (_nonlru_res.get("checks") or {}).get("chart_type", {}).get("pass") is False, str(_nonlru_res.get("result")))
finally:
    M._llm_judge = _orig_judge2
# QM 프롬프트 — LRU 재사용이면 선정 종류가 금기 목록 문자열에서 빠진다
_reuse_prompt = P._audit_prompt(_reuse_job, _ny_conf,
                                {"title": "제목", "chart_type": "afterimage",
                                 "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"}]},
                                [{"source": "chart", "credit": "AI chart (afterimage)", "prompt": "p", "desc": "d"}])
check("audit reuse list excludes chosen", f"이전 공개 이력의 착시 종류({', '.join(_gate_lru)})" in _reuse_prompt
      and "afterimage" not in _gate_lru)

# ⑤ 제작 순서·기록 — chart_type 확정이 제작회의 게이트보다 먼저, meta 에 chart_type 저장
_src_produce = inspect.getsource(P.produce_video)
check("produce picks chart before meeting",
      -1 < _src_produce.find("_recent_chart_types(db)") < _src_produce.find("# ---- 제작회의 게이트"))
check("produce passes exclude", "exclude=_recent_ct" in _src_produce)
check("produce gate context before meeting",
      -1 < _src_produce.find("_chart_gate_context(_recent_ct") < _src_produce.find("# ---- 제작회의 게이트"))
check("produce stores gate list", 'job["recent_chart_types"] = _gate_ct' in _src_produce)
check("produce stores reuse flag", 'job["chart_reuse"] = _reused' in _src_produce)
check("review meta chart_type", '"chart_type": str(job.get("chart_type") or "")' in inspect.getsource(P.insert_review))

# ⑥ 활성 15종 전부 영어 대본용 착시 설명(BLINK_CHART_BRIEFS) 이 있다
for _k in ACTIVE15:
    check(f"brief {_k}", bool(str(P.BLINK_CHART_BRIEFS.get(_k) or "").strip()))
check("briefs cover 15", set(ACTIVE15).issubset(set(P.BLINK_CHART_BRIEFS)))

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK")
