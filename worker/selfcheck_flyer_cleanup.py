# -*- coding: utf-8 -*-
"""selfcheck_flyer_cleanup.py — 전단지 자산 청소(mw_flyer_cleanup · 04:20) 자체 점검 (2026-12-30 FC-6 · SC-5).

DB·네트워크 없음(임시 저장소·상태 폴더 + FakeHub) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 스위치 — 없음/다름/오류 → dry_run True(fail-closed · 첫 1주) · {"v":1,"dry_run":false} 만 실제 삭제
  B 화이트리스트 — hub-img/affiliate/ 만 · .. 탈출 금지
  C 대상 — removed 7일 · 고아 이미지 7일 · STATE_DIR(flyer_journal *.done · flyer_media) 7일 · Pinterest 30일 유예 · active 참조 보호
  D run_cleanup — dry-run 삭제 0 · apply 1커밋 · 대상 0건 커밋 0 · 커밋 실패 시 원복(_cleanup_paths)
  E 정적 — 7일/30일 상수 · 화이트리스트 · 외부 게시·LLM 0
"""
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mw_flyer_cleanup as CL  # noqa: E402
from mw_core import KST  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


NOW = datetime(2026, 12, 30, 4, 20, tzinfo=KST)


class FakeDB:
    def __init__(self, switch=None, rows=None, boom=False):
        self.switch = switch
        self.rows = rows or []
        self.boom = boom

    def q(self, sql):
        if self.boom:
            raise RuntimeError("db down")
        if "from public.lab_settings" in sql:
            return [{"rows": ([{"value": self.switch}] if self.switch is not None else [])}]
        return [{"rows": self.rows}]


# ====================================================================== A. 스위치
check("A1 스위치 없음 → dry_run True (첫 1주 · fail-closed)", CL.cleanup_switch(FakeDB(None)) == {"dry_run": True})
check("A2 {'v':1,'dry_run':true} → dry_run True", CL.cleanup_switch(FakeDB({"v": 1, "dry_run": True})) == {"dry_run": True})
check("A3 {'v':1,'dry_run':false} → dry_run False (실제 삭제 허용)", CL.cleanup_switch(FakeDB({"v": 1, "dry_run": False})) == {"dry_run": False})
check("A4 {v:1} 만 있으면 dry_run True(명시 false 아님) · 버전 다름 True · DB 오류 True",
      CL.cleanup_switch(FakeDB({"v": 1})) == {"dry_run": True}
      and CL.cleanup_switch(FakeDB({"v": 2, "dry_run": False})) == {"dry_run": True}
      and CL.cleanup_switch(FakeDB(boom=True)) == {"dry_run": True})

# ====================================================================== B. 화이트리스트
check("B1 _safe_repo_rel — hub-img/affiliate/ 만 허용 · .. 탈출·다른 폴더 → ''",
      CL._safe_repo_rel("hub-img/affiliate/x-card.png") == "hub-img/affiliate/x-card.png"
      and CL._safe_repo_rel("/hub-img/affiliate/x.png") == "hub-img/affiliate/x.png"
      and CL._safe_repo_rel("hub-img/affiliate/../secret.txt") == ""
      and CL._safe_repo_rel("hub-img/other/x.png") == ""
      and CL._safe_repo_rel("worker/mw_core.py") == ""
      and CL._safe_repo_rel("") == "")


def mk_repo():
    root = Path(tempfile.mkdtemp())
    ad = root / "hub-img" / "affiliate"
    ad.mkdir(parents=True)
    st = Path(tempfile.mkdtemp())
    return root, st


def put(path: Path, age_days: float, data=b"x" * 10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


root, state = mk_repo()
put(root / "hub-img" / "affiliate" / "a-card.png", 9, b"a" * 100)      # removed 9일 → 대상
put(root / "hub-img" / "affiliate" / "b-card.png", 9, b"b" * 100)      # active 참조 → 보호
put(root / "hub-img" / "affiliate" / "orphan-old.png", 8, b"o" * 50)   # 고아 8일 → 대상
put(root / "hub-img" / "affiliate" / "orphan-new.png", 1, b"n" * 50)   # 고아 1일 → 보호
put(root / "hub-img" / "affiliate" / "hubcard.png", 8, b"h" * 50)      # hub-partners.json 참조 → 보호
put(root / "hub-img" / "affiliate" / "pin-card.png", 9, b"p" * 60)     # removed 9일 · pinterest → 30일 유예
put(root / "hub-img" / "affiliate" / "recent-removed.png", 2, b"r" * 40)   # removed 2일 → 보호
(root / "hub-partners.json").write_text(json.dumps({"products": [{"slug": "x", "image": "hub-img/affiliate/hubcard.png"}]}), encoding="utf-8")
put(state / "flyer_journal" / "done1.json.done", 8, b"j" * 5)
put(state / "flyer_journal" / "keep.json", 8, b"k" * 5)                # .done 아님 → 보호
put(state / "flyer_media" / "old-1.jpg", 8, b"m" * 7)
put(state / "flyer_media" / "new-1.jpg", 1, b"m" * 7)
put(state / "other_dir" / "x.bin", 30, b"z" * 3)                        # 화이트리스트 밖 → 보호

old_iso = (NOW - timedelta(days=9)).isoformat()
PIN_iso = (NOW - timedelta(days=9)).isoformat()
rows = [
    {"id": "f1", "hub_slug": "s-a", "hub_state": "removed", "status": "expired", "card_path": "hub-img/affiliate/a-card.png",
     "media_path": "", "deliver_channel": "threads_a", "updated_at": old_iso, "assigned_on": None},
    {"id": "f2", "hub_slug": "s-b", "hub_state": "committed", "status": "posted", "card_path": "hub-img/affiliate/b-card.png",
     "media_path": "", "deliver_channel": "threads_a", "updated_at": old_iso, "assigned_on": None},
    {"id": "f3", "hub_slug": "s-pin", "hub_state": "removed", "status": "expired", "card_path": "hub-img/affiliate/pin-card.png",
     "media_path": "", "deliver_channel": "pinterest", "updated_at": PIN_iso, "assigned_on": None},
    {"id": "f4", "hub_slug": "s-rec", "hub_state": "removed", "status": "expired", "card_path": "hub-img/affiliate/recent-removed.png",
     "media_path": "", "deliver_channel": "threads_a", "updated_at": (NOW - timedelta(days=2)).isoformat(), "assigned_on": None},
]
tg = CL.collect_targets(FakeDB(rows=rows), root, NOW, state_dir=state)
repo_reasons = {t["path"]: t["reason"] for t in tg["repo"]}
state_reasons = {Path(t["path"]).name: t["reason"] for t in tg["state"]}
check("C1 대상 — removed 9일(a-card.png) · 고아 8일(orphan-old.png)",
      repo_reasons.get("hub-img/affiliate/a-card.png") == "removed_row_7d"
      and repo_reasons.get("hub-img/affiliate/orphan-old.png") == "orphan_7d", repo_reasons)
check("C2 보호 — active 참조(b-card.png) · hub-partners 참조(hubcard.png) · removed 2일(recent-removed.png) · 고아 1일(orphan-new.png) · Pinterest 9일(pin-card.png · 30일 유예)",
      not any(p in repo_reasons for p in ("hub-img/affiliate/b-card.png", "hub-img/affiliate/hubcard.png",
                                           "hub-img/affiliate/recent-removed.png", "hub-img/affiliate/orphan-new.png",
                                           "hub-img/affiliate/pin-card.png"))
      and tg["protected_pinterest"] == 1, repo_reasons)
check("C3 상태 폴더 — flyer_journal/*.done 8일 · flyer_media 8일 → 대상 · .json(미완)·새 파일·다른 폴더 보호",
      state_reasons.get("done1.json.done") == "flyer_journal_7d" and state_reasons.get("old-1.jpg") == "flyer_media_7d"
      and "keep.json" not in state_reasons and "new-1.jpg" not in state_reasons and "x.bin" not in state_reasons,
      state_reasons)


# ====================================================================== D. run_cleanup
class FakeHub:
    calls = []
    commit_result = {"ok": True, "sha": "cln1234"}

    @staticmethod
    def _git(*a, **k):
        return 0, "", ""

    @classmethod
    def reset(cls):
        cls.calls = []
        cls.commit_result = {"ok": True, "sha": "cln1234"}

    @classmethod
    def acquire_lock(cls, db, **kw):
        cls.calls.append(("acquire_lock",))
        return "tok"

    @classmethod
    def release_lock(cls, db, tok):
        cls.calls.append(("release_lock",))
        return True

    @classmethod
    def commit_and_push(cls, repo_root, rel_paths, message, *, git_func=None):
        cls.calls.append(("commit_and_push", sorted(rel_paths), message))
        return dict(cls.commit_result)

    @classmethod
    def _cleanup_paths(cls, repo_root, rel_paths, git_func=None):
        cls.calls.append(("_cleanup_paths", sorted(rel_paths)))


orig_hub = CL.HUB
CL.HUB = FakeHub
try:
    # dry-run — 스위치 없음 → 삭제 0 · 파일 그대로 · 커밋 0
    FakeHub.reset()
    res = CL.run_cleanup(FakeDB(None, rows=rows), now=NOW, repo_root=root, state_dir=state)
    check("D1 dry-run(스위치 없음) — 대상 n건 로그만 · 삭제 0 · 커밋 0 · note 'dry-run'",
          res["status"] == "done" and "dry-run" in res["note"] and res["evidence"]["mode"] == "dry_run"
          and (root / "hub-img" / "affiliate" / "a-card.png").exists()
          and (state / "flyer_media" / "old-1.jpg").exists()
          and not any(c[0] == "commit_and_push" for c in FakeHub.calls), res["note"])

    # apply — {"v":1,"dry_run":false} → 삭제 + 1커밋
    FakeHub.reset()
    res = CL.run_cleanup(FakeDB({"v": 1, "dry_run": False}, rows=rows), now=NOW, repo_root=root, state_dir=state)
    ev = res["evidence"]
    check("D2 apply — 대상 파일 삭제(a-card.png · orphan-old.png · old-1.jpg · done1.json.done) · 보호 파일 유지",
          res["status"] == "done" and ev["mode"] == "apply"
          and not (root / "hub-img" / "affiliate" / "a-card.png").exists()
          and not (root / "hub-img" / "affiliate" / "orphan-old.png").exists()
          and not (state / "flyer_media" / "old-1.jpg").exists()
          and not (state / "flyer_journal" / "done1.json.done").exists()
          and (root / "hub-img" / "affiliate" / "b-card.png").exists()
          and (root / "hub-img" / "affiliate" / "pin-card.png").exists()
          and (state / "flyer_journal" / "keep.json").exists(), ev.get("deleted_repo"))
    check("D3 apply — 저장소 삭제분만 1커밋 · 허브 잠금 공유 · 커밋 sha 기록 · 상태폴더는 커밋 대상 아님",
          ev["commit"] == "cln1234"
          and any(c[0] == "commit_and_push" and c[1] == ["hub-img/affiliate/a-card.png", "hub-img/affiliate/orphan-old.png"] for c in FakeHub.calls)
          and any(c[0] == "acquire_lock" for c in FakeHub.calls) and any(c[0] == "release_lock" for c in FakeHub.calls)
          and "flyer_media" not in json.dumps([c[1] for c in FakeHub.calls if c[0] == "commit_and_push"]), ev)

    # 대상 0건 → 커밋 0
    FakeHub.reset()
    res = CL.run_cleanup(FakeDB({"v": 1, "dry_run": False}, rows=rows), now=NOW, repo_root=root, state_dir=state)
    check("D4 apply · 대상 0건 → 커밋 0 · note '대상 0건'",
          "대상 0건" in res["note"] and not any(c[0] == "commit_and_push" for c in FakeHub.calls))

    # 커밋 실패 → 원복(_cleanup_paths) · deleted_repo 비움 · partial
    root2, state2 = mk_repo()
    put(root2 / "hub-img" / "affiliate" / "fail-card.png", 9, b"f" * 30)
    rows2 = [{"id": "f9", "hub_slug": "s-f", "hub_state": "removed", "status": "expired",
              "card_path": "hub-img/affiliate/fail-card.png", "media_path": "", "deliver_channel": "threads_a",
              "updated_at": old_iso, "assigned_on": None}]
    FakeHub.reset()
    FakeHub.commit_result = {"ok": False, "error": "push_failed"}
    res = CL.run_cleanup(FakeDB({"v": 1, "dry_run": False}, rows=rows2), now=NOW, repo_root=root2, state_dir=state2)
    check("D5 커밋 실패 → _cleanup_paths 원복 · status partial · deleted_repo 비움",
          res["status"] == "partial" and any(c[0] == "_cleanup_paths" and c[1] == ["hub-img/affiliate/fail-card.png"] for c in FakeHub.calls)
          and res["evidence"]["deleted_repo"] == [] and "커밋 실패" in res["note"])
finally:
    CL.HUB = orig_hub

# ====================================================================== E. 정적
src = (HERE / "mw_flyer_cleanup.py").read_text(encoding="utf-8")
check("E1 상수 — GRACE_DAYS 7 · PINTEREST_GRACE_DAYS 30 · REPO_ASSET_PREFIX hub-img/affiliate/ · STATE_SUBDIRS flyer_journal·flyer_media",
      CL.GRACE_DAYS == 7 and CL.PINTEREST_GRACE_DAYS == 30
      and CL.REPO_ASSET_PREFIX == "hub-img/affiliate/" and CL.STATE_SUBDIRS == ("flyer_journal", "flyer_media"))
check("E2 정적 — 외부 게시·LLM·네트워크 0 · 삭제는 unlink 1곳 경로 · 00:10 flyer_expire 와 분리(이 파일은 DB 만료 상태 안 바꿈)",
      "publish_threads" not in src and "call_gemini" not in src and "urllib" not in src
      and src.count(".unlink()") == 2 and "update public.flyer_items" not in src.lower())
check("E3 정적 — dry_run 기본 True(fail-closed) · 스위치 키 flyer.cleanup",
      CL.SWITCH_KEY == "flyer.cleanup" and 'return {"dry_run": True}' in src and 'sw.get("dry_run") is not False' in src)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
