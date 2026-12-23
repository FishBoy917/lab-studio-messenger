# -*- coding: utf-8 -*-
"""selfcheck_channel_guidance.py — 채널 지침 버전 관리(mw_channel_guidance.py · G10) 오프라인 자체 점검.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
네트워크·실 DB 호출 없음 — 가짜 DB(FakeGuidanceDB)만 사용한다.
- FakeGuidanceDB 는 public.channel_guidance_new_version / channel_guidance_rollback SQL 함수를 흉내 낸다.
"""
import json
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_channel_guidance as G  # noqa: E402

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ---------------------------------------------------------------- 가짜 DB (SQL 함수 RPC 흉내)
def _sql_args(sql, fn_prefix):
    i = sql.index(fn_prefix)
    k = i + len(fn_prefix)
    args, cur, in_q, depth = [], [], False, 1
    while k < len(sql) and depth > 0:
        c = sql[k]
        if in_q:
            if c == "'":
                if k + 1 < len(sql) and sql[k + 1] == "'":
                    cur.append("'")
                    k += 2
                    continue
                in_q = False
                k += 1
                continue
            cur.append(c)
            k += 1
            continue
        if c == "'":
            in_q = True
            k += 1
            continue
        if c == "(":
            depth += 1
        if c == ")" and depth == 1:
            args.append("".join(cur).strip())
            break
        if c == "," and depth == 1:
            args.append("".join(cur).strip())
            cur = []
            k += 1
            continue
        cur.append(c)
        k += 1
    return args


def _strip_cast(a):
    a = (a or "").strip()
    for suf in ("::jsonb", "::text", "::int"):
        if a.endswith(suf):
            a = a[: -len(suf)]
    a = a.strip()
    if len(a) >= 2 and a[0] == "'" and a[-1] == "'":
        a = a[1:-1].replace("''", "'")
    return a


class FakeGuidanceDB:
    """public.channel_guidance 표 + SQL 함수 2개를 메모리에서 흉내 낸다."""

    def __init__(self):
        self.rows = []
        self.sqls = []
        self.fail_new = False
        self._seq = 0

    def q(self, sql):
        self.sqls.append(sql)
        s = sql
        if "channel_guidance_new_version(" in s:
            if self.fail_new:
                raise RuntimeError("DB down")
            args = _sql_args(s, "channel_guidance_new_version(")
            ch = _strip_cast(args[0])
            items = json.loads(_strip_cast(args[1]))
            ev = json.loads(_strip_cast(args[2]))
            created_by = _strip_cast(args[3]) if len(args) > 3 else "muse_evict"
            note = _strip_cast(args[4]) if len(args) > 4 else ""
            nextv = max([int(r["version"]) for r in self.rows if r["channel"] == ch] or [0]) + 1
            now = "2026-12-23T13:00:00+09:00"
            for r in self.rows:
                if r["channel"] == ch and r["active"]:
                    r["active"] = False
                    r["superseded_at"] = now
                    if not r["note"]:
                        r["note"] = "새 버전으로 교체"
            self._seq += 1
            row = {"id": f"11111111-1111-1111-1111-{self._seq:012d}", "channel": ch, "version": nextv,
                   "items": items, "evidence": ev, "active": True, "applied_at": now,
                   "superseded_at": None, "rolled_back_at": None, "note": note,
                   "created_by": created_by, "created_at": now}
            self.rows.append(row)
            return [dict(row)]
        if "channel_guidance_rollback(" in s:
            args = _sql_args(s, "channel_guidance_rollback(")
            ch = _strip_cast(args[0])
            to_v = int(_strip_cast(args[1]))
            reason = _strip_cast(args[2]) if len(args) > 2 else ""
            cur = next((r for r in self.rows if r["channel"] == ch and r["active"]), None)
            hit = next((r for r in self.rows if r["channel"] == ch and int(r["version"]) == to_v), None)
            if hit is None:
                return [{"result": {"ok": False, "error": "version_not_found", "channel": ch, "to_version": to_v}}]
            if cur and int(cur["version"]) == to_v:
                return [{"result": {"ok": True, "noop": True, "active_version": to_v}}]
            cur_v = int(cur["version"]) if cur else None
            now = "2026-12-23T14:00:00+09:00"
            if cur:
                cur["active"] = False
                cur["rolled_back_at"] = now
                cur["note"] = reason if reason else "롤백으로 비활성"
            hit["active"] = True
            hit["superseded_at"] = None
            hit["rolled_back_at"] = None
            if reason:
                hit["note"] = "롤백 복원: " + reason
            return [{"result": {"ok": True, "noop": False, "from_version": cur_v, "active_version": to_v}}]
        if "from public.channel_guidance" in s and "limit 1" in s:
            m = re.search(r"channel\s*=\s*'((?:[^']|'')*)'", s)
            ch = m.group(1).replace("''", "'") if m else ""
            row = next((r for r in self.rows if r["channel"] == ch and r["active"]), None)
            return [{"rows": ([dict(row)] if row else [])}]
        if "from public.channel_guidance" in s:
            return [{"rows": [dict(r) for r in sorted(self.rows, key=lambda r: (r["channel"], r["version"]))]}]
        return []


EVICTED = [{"video_id": "IICfjoV94vQ", "channel": "gakkeum", "channel_name": "가끔,상추",
            "title": "실내 온도가 떨어지자 멈춰버린 3단 수경재배 텃밭의 겨울 근황", "views": 152,
            "duration_sec": 20, "d3": "2026-12-22"}]
ON = {"EVICT_FEEDBACK_ENABLED": "1"}


def _g(action, scope="script", video_id="IICfjoV94vQ", why="새 이유", evidence="근거"):
    return {"scope": scope, "action": action, "why_new": why, "evidence": evidence, "video_id": video_id}


def _payload(guidance=None, diagnosis=None, edit=None, ch="gakkeum", task_id=None,
             run_date="2026-12-23", also=None):
    if task_id is None:
        task_id = "evict-" + run_date
    channels = {}
    if guidance is not None or diagnosis is not None or edit is not None or ch:
        channels[ch] = {"diagnosis": diagnosis if diagnosis is not None else [{"video_id": "IICfjoV94vQ", "diagnosis": "원인"}],
                        "guidance": guidance or [], "edit": edit or [], "already_applied_skipped": ["첫 3초 훅"]}
    if also:
        channels.update(also)
    return {"task_id": task_id, "run_date": run_date, "channels": channels}


A1 = "겨울 실내 수경재배 대본은 첫 장면에서 성장이 멈춘 이유를 온도 숫자로 먼저 말하세요."
A2 = "겨울철 실내 수경재배는 성장 정지 원인 진단형 주제로 고르세요."
A3 = "마지막 장면에서 다음에 확인할 변화 한 가지를 예고하세요."


def test_apply_v1_and_hint():
    """1. 첫 적용 → v1 활성 · hint 머리말 · DB 함수 1회 호출(max+1 파이썬 계산 없음)"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        res = G.apply_muse_result(db, _payload([_g(A1)]), run_date="2026-12-23", task_id="task-uuid-1",
                                  evicted=EVICTED, task_no="TASK-101", result_url="https://n/1")
        check("t01 v1 created", res["channels"].get("gakkeum", {}).get("version") == 1, str(res)[:200])
        row = G.active(db, "gakkeum")
        check("t01 active v1", bool(row) and int(row["version"]) == 1, str(row)[:120])
        h = G.hint(db, "gakkeum", ("script",))
        check("t01 hint header", "[채널 지침 v1" in h and "(대본)" in h and "2026-12-23 적용]" in h, h[:160])
        check("t01 items stored", len(row["items"]) == 1 and row["items"][0]["scope"] == "script")
        check("t01 rpc once", sum(1 for s in db.sqls if "channel_guidance_new_version(" in s) == 1)
        check("t01 no python max(version)", not any("max(version)" in s.lower() for s in db.sqls))
        check("t01 evidence", row["evidence"].get("run_date") == "2026-12-23"
              and row["evidence"].get("task_id") == "task-uuid-1" and row["evidence"].get("task_no") == "TASK-101")


def test_v2_accumulate():
    """2. 같은 채널 새 항목 → v2 (v1 active=false) · 스냅샷 누적 · v1 행 잔존"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        G.apply_muse_result(db, _payload([_g(A1)]), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        res2 = G.apply_muse_result(db, _payload([_g(A2, scope="topic")], run_date="2026-12-24"), run_date="2026-12-24", task_id="t2", evicted=EVICTED)
        rows = [r for r in db.rows if r["channel"] == "gakkeum"]
        check("t02 v2 created", res2["channels"].get("gakkeum", {}).get("version") == 2, str(res2)[:200])
        check("t02 v1 kept inactive", len(rows) == 2 and rows[0]["version"] == 1 and rows[0]["active"] is False
              and rows[0]["superseded_at"] is not None)
        check("t02 v2 active + snapshot", rows[1]["active"] is True and len(rows[1]["items"]) == 2
              and rows[1]["items"][0]["action"] == A1 and rows[1]["items"][1]["action"] == A2)
        check("t02 active v2", int(G.active(db, "gakkeum")["version"]) == 2)


def test_channel_isolation():
    """3. 활성 0개 · 다른 채널 격리"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        check("t03 none active → hint ''", G.hint(db, "gakkeum", ("script",)) == "")
        G.apply_muse_result(db, _payload([_g(A1)]), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        check("t03 other channel isolated", G.active(db, "vector") is None and G.hint(db, "vector", ("script",)) == "")


def test_max_items_evict():
    """4. MAX_ITEMS 초과 → 가장 오래된 항목 제외 + dropped max_items_evicted"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        first = [_g(A1), _g(A2, scope="topic"), _g(A3, scope="meeting")]
        G.apply_muse_result(db, _payload(first), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        nxt = [_g("첫 장면에 온도계 화면을 먼저 보여 주세요.", scope="script"),
               _g("주제는 실제 실패 사례의 원인 비교로 잡으세요.", scope="topic"),
               _g("회의에서는 겨울철 수경재배 소재의 반복을 줄이세요.", scope="meeting")]
        res = G.apply_muse_result(db, _payload(nxt, run_date="2026-12-24"), run_date="2026-12-24", task_id="t2", evicted=EVICTED)
        row = G.active(db, "gakkeum")
        check("t04 items capped 5", len(row["items"]) == 5, str(len(row["items"])))
        check("t04 oldest dropped", all(it["action"] != A1 for it in row["items"]))
        check("t04 dropped reason", any(d.get("reason") == "max_items_evicted" for d in res["dropped"]),
              str(res["dropped"])[:200])
        check("t04 channel dropped count", res["channels"]["gakkeum"]["dropped"] == 1)


def test_validation_rules():
    """5. 검증 — 금지·중복·길이·채널 화이트리스트·개수 상한"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        G.apply_muse_result(db, _payload([_g(A1)]), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        bad = [_g(A1.split(" ")[0] + " 첫 3초 훅을 더 강하게 만들어라."),  # banned
               _g(A1),                                                    # duplicate (기존 활성과)
               _g("짧은 지침"),                                            # too_short
               _g("가" * 130),                                            # too_long
               _g(A2, scope="topic"), _g(A3, scope="meeting"),
               _g("회의에서 장면 순서를 에너지 흐름에 맞게 점검하세요.", scope="meeting"),
               _g("대본 마지막에 시청자 질문을 한 줄로 남겨 주세요.", scope="script")]  # 4번째 정상 → over_limit
        res = G.apply_muse_result(db, _payload(bad, run_date="2026-12-24"), run_date="2026-12-24", task_id="t2", evicted=EVICTED)
        reasons = {d["reason"] for d in res["dropped"]}
        check("t05 banned dropped", "banned" in reasons, str(reasons))
        check("t05 duplicate dropped", "duplicate" in reasons)
        check("t05 too_short dropped", "too_short" in reasons)
        check("t05 too_long dropped", "too_long" in reasons)
        check("t05 over_limit (3 max)", res["channels"]["gakkeum"]["applied"] == 3 and "over_limit" in reasons,
              str(res["channels"])[:160])
        unknown = _payload([], also={"tiktok": {"guidance": [_g(A1)]}})
        res_u = G.apply_muse_result(db, _payload([], run_date="2026-12-24", also={"tiktok": {"guidance": [_g(A1)]}}), run_date="2026-12-24", task_id="t3", evicted=EVICTED)
        check("t05 unknown_channel rejected", any(d["reason"] == "unknown_channel" for d in res_u["dropped"]))
        badch = _payload([], also={"vector": {"guidance": [_g("벡터 대본 첫 컷에 인물을 넣으세요.")]}})
        res_b = G.apply_muse_result(db, _payload([], run_date="2026-12-24", also={"vector": {"guidance": [_g("벡터 대본 첫 컷에 인물을 넣으세요.")]}}), run_date="2026-12-24", task_id="t4", evicted=EVICTED)
        check("t05 bad_channel (not evicted) rejected", any(d["reason"] == "bad_channel" for d in res_b["dropped"])
              and "vector" not in res_b["channels"])


def test_edit_vocab():
    """6. 편집 어휘 강/약 — 강은 숫자 없이도 edit · 약은 숫자 조합만 · 전환율 예외"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        items = [_g("장면에 1.5배 줌인 컷을 넣어라.", scope="script"),       # 강 + 숫자 → edit
                 _g("줌인 컷을 넣어 시선을 잡으세요.", scope="script"),       # 강, 숫자 없음 → edit
                 _g("사진 전환 1초 단축으로 흐름을 살리세요.", scope="script"),  # 약 + 숫자 → edit
                 _g("전환 흐름을 자연스럽게 이어 주세요.", scope="script"),        # 약, 숫자 없음 → 통과
                 _g("클릭 전환율 2배 주제로 고르세요.", scope="topic")]        # 전환율 예외 → 통과
        res = G.apply_muse_result(db, _payload(items), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        edits = res["edit_candidates"]
        actions = [x["action"] for x in edits]
        check("t06 strong+num → edit", any("1.5배 줌인" in a for a in actions), str(actions)[:200])
        check("t06 strong no-num → edit", any("줌인 컷을 넣어" in a for a in actions), str(actions)[:200])
        check("t06 weak+num → edit", any("전환 1초" in a for a in actions))
        row = G.active(db, "gakkeum")
        applied_actions = [it["action"] for it in row["items"]]
        check("t06 weak no-num passes", any("전환 흐름을 자연스럽게" in a for a in applied_actions), str(applied_actions)[:200])
        check("t06 전환율 exception passes", any("전환율 2배" in a for a in applied_actions))
        check("t06 edit_route dropped recorded", any(d["reason"] == "edit_route" for d in res["dropped"]))
        check("t06 edit candidates have channel", all(x.get("channel") == "gakkeum" for x in edits))


def test_conflict_rule():
    """7. 하드 규칙 충돌 문구 제외"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        items = [_g("등대지기 영상 길이 늘려 35초로 맞추세요.", scope="script"),
                 _g("영상 끝 구독 안내 빼고 바로 마무리하세요.", scope="script"),
                 _g("첫 장면 숫자 빼고 감성으로 시작하세요.", scope="script")]
        res = G.apply_muse_result(db, _payload(items), run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        reasons = [d["reason"] for d in res["dropped"]]
        check("t07 conflict dropped", reasons.count("conflict") == 3 and not res["channels"], str(reasons))
        check("t07 no_change", res["no_change"] == ["gakkeum"] and len(db.rows) == 0)


def test_no_change():
    """8. 통과 0개 → no_change · 새 버전 없음"""
    db = FakeGuidanceDB()
    with patch.dict(os.environ, ON):
        G.clear_cache()
        res = G.apply_muse_result(db, _payload([], diagnosis=[{"video_id": "IICfjoV94vQ", "diagnosis": "진단만"}]),
                                  run_date="2026-12-23", task_id="t1", evicted=EVICTED)
        check("t08 no_change", res["no_change"] == ["gakkeum"] and not res["channels"] and len(db.rows) == 0,
              str(res)[:160])
