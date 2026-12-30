# -*- coding: utf-8 -*-
"""mw_flyer_cleanup.py — 전단지 자산 청소 (04:20 · 별도 슬롯 flyer_cleanup · FC-6)

설계: reports/2026-12-30-전단지-캐비넷-자동화4종-설계서-v1.1.md §7
연결: mw_routine_handlers.handle_flyer_cleanup → run_cleanup(db, now=ctx["now"])
      · mw_flyer_hub(허브 잠금 공유 flyer_hub_lock · commit_and_push · _cleanup_paths) · mw_core(STATE_DIR · REPO_ROOT)

하는 일 (00:10 flyer_expire 는 DB 만료·허브 카드 제거만 그대로 · 04:20 은 파일 청소만)
  ⑴ hub_state='removed' 이고 updated_at 7일 경과 인 행의 card_path·media_path (repo hub-img/affiliate/… 만)
  ⑵ 고아 이미지 — hub-partners.json 어느 카드도 참조 안 하고 flyer_items(card_path·media_path) 에도 없고
     hub-img/affiliate/* 에 남은 파일 중 7일 경과
  ⑶ STATE_DIR/flyer_journal/*.done · STATE_DIR/flyer_media/* 7일 경과
  · Pinterest 30일 유예 — deliver_channel='pinterest' 인 행(과 그 카드 참조)은 updated_at 30일 경과까지 지우지 않는다
    (핀 이미지 자체 호스팅 여부 미확인).
  · 스위치 lab_settings['flyer.cleanup'] — 없음 → dry_run True(첫 1주 · 목록·크기·이유 로그만) ·
    {"v":1,"dry_run":false} 일 때만 실제 삭제.
  · 삭제 0건 → 커밋 0 · 삭제 있으면 허브 잠금 공유 → 1커밋 → 실패 시 원복(다음 날 재시도 · 멱등).
  · 화이트리스트 밖 경로 0건 · 추가 비용 0 · LLM 0.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, log

import mw_flyer_hub as HUB

SWITCH_KEY = "flyer.cleanup"          # lab_settings — 없음/다름 → dry_run True (fail-closed)
SWITCH_V = 1
REPO_ASSET_PREFIX = "hub-img/affiliate/"   # 저장소 쪽 화이트리스트(이 밖은 건드리지 않는다)
GRACE_DAYS = 7                        # 일반 유예
PINTEREST_GRACE_DAYS = 30             # Pinterest 배정 건 이미지 유예
STATE_SUBDIRS = ("flyer_journal", "flyer_media")
COMMIT_MSG = "chore(flyer): 자산 청소 — 7일 유예 지난 전단지 파일 {n}건 삭제 (04:20 · v1.1)"


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _parse_ts(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def cleanup_switch(db) -> dict:
    """{"dry_run": bool} — 스위치 없음·다름·오류 → dry_run True(fail-closed · 첫 1주)."""
    try:
        data = db.q("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                    "select value from public.lab_settings where key = '" + SWITCH_KEY + "' limit 1) t")
        rows = []
        if isinstance(data, list) and data and isinstance(data[0], dict):
            value = data[0].get("rows")
            if isinstance(value, str):
                value = json.loads(value)
            rows = value or []
        if not rows:
            return {"dry_run": True}
        sw = rows[0].get("value")
        if isinstance(sw, str):
            sw = json.loads(sw)
        if not isinstance(sw, dict) or sw.get("v") != SWITCH_V:
            return {"dry_run": True}
        return {"dry_run": sw.get("dry_run") is not False}
    except Exception:  # noqa: BLE001 - 못 읽으면 dry-run(안전)
        return {"dry_run": True}


def _safe_repo_rel(rel) -> str:
    """저장소 상대 경로 정규화 — hub-img/affiliate/ 화이트리스트 밖·상위 경로(..) → ''."""
    text = str(rel or "").strip().replace("\\", "/")
    if not text:
        return ""
    while text.startswith("./"):
        text = text[2:]
    text = text.lstrip("/")
    if ".." in text.split("/"):
        return ""
    if not text.startswith(REPO_ASSET_PREFIX):
        return ""
    return text


def _hub_referenced_images(repo_root: Path) -> set:
    """hub-partners.json 이 참조하는 이미지 경로(products[].image) — 고아 판정 보호."""
    try:
        data = json.loads((Path(repo_root) / "hub-partners.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out = set()
    for p in (data.get("products") or []) if isinstance(data, dict) else []:
        if not isinstance(p, dict):
            continue
        for key in ("image", "card", "card_path"):
            rel = _safe_repo_rel(p.get(key))
            if rel:
                out.add(rel)
    return out


def _file_age_days(path: Path, now: datetime) -> float:
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=KST)
    except OSError:
        return -1.0
    return (now - mtime).total_seconds() / 86400.0


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def collect_targets(db, repo_root, now: datetime, state_dir: Path | None = None) -> dict:
    """청소 대상 목록(삭제 안 함 · 순수 판정) — repo_files(rel) · state_files(절대경로 str).
    반환 {"repo": [{"path","bytes","reason"}], "state": [...], "protected_pinterest": n}"""
    repo_root = Path(str(repo_root))
    state = Path(str(state_dir)) if state_dir else (STATE_DIR if isinstance(STATE_DIR, Path) else Path(str(STATE_DIR)))
    now = _as_kst(now)
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select id::text as id, hub_slug, hub_state, status, card_path, media_path, deliver_channel, "
                     "updated_at, assigned_on from public.flyer_items) t")
    active_refs, known_refs = set(), set()
    pinterest_protected = set()
    targets = {}
    for r in rows:
        card = _safe_repo_rel(r.get("card_path"))
        media = _safe_repo_rel(r.get("media_path"))
        for rel in (card, media):
            if rel:
                known_refs.add(rel)
        if str(r.get("hub_state") or "") != "removed":
            for rel in (card, media):
                if rel:
                    active_refs.add(rel)
            continue
        upd = _parse_ts(r.get("updated_at"))
        age_ok = bool(upd) and (now - upd) >= timedelta(days=GRACE_DAYS)
        if not age_ok:
            continue
        if str(r.get("deliver_channel") or "") == "pinterest":
            # Pinterest 30일 유예 — updated_at 30일 경과까지 보호
            if not (upd and (now - upd) >= timedelta(days=PINTEREST_GRACE_DAYS)):
                for rel in (card, media):
                    if rel:
                        pinterest_protected.add(rel)
                continue
        for rel in (card, media):
            if rel and rel not in active_refs:
                targets.setdefault(rel, {"path": rel, "reason": "removed_row_7d"})
    for rel in list(known_refs):
        if rel in pinterest_protected and rel not in targets:
            pass  # 이미 targets 에 없음(보호)

    # 고아 이미지 — hub-img/affiliate/* 참조 0 · 7일 경과
    hub_ref = _hub_referenced_images(repo_root)
    asset_dir = repo_root / REPO_ASSET_PREFIX
    if asset_dir.is_dir():
        for p in sorted(asset_dir.iterdir()):
            if not p.is_file():
                continue
            rel = REPO_ASSET_PREFIX + p.name
            if rel in known_refs or rel in hub_ref:
                continue
            if p.name.endswith(".part"):
                pass
            if _file_age_days(p, now) < GRACE_DAYS:
                continue
            targets.setdefault(rel, {"path": rel, "reason": "orphan_7d"})

    repo_list = []
    for rel in sorted(targets.keys()):
        p = repo_root / rel
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        repo_list.append({"path": rel, "bytes": int(size), "reason": targets[rel]["reason"]})

    state_list = []
    for sub in STATE_SUBDIRS:
        d = state / sub
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if not p.is_file():
                continue
            if sub == "flyer_journal" and not p.name.endswith(".done"):
                continue
            if _file_age_days(p, now) < GRACE_DAYS:
                continue
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            state_list.append({"path": str(p), "bytes": int(size), "reason": sub + "_7d"})

    return {"repo": repo_list, "state": state_list, "protected_pinterest": len(pinterest_protected)}


def run_cleanup(db, *, now=None, repo_root=None, state_dir=None, git_func=None) -> dict:
    """04:20 flyer_cleanup — dry-run 기본(스위치 없음). 실제 삭제는 {"v":1,"dry_run":false} 일 때만 · 1커밋."""
    now = _as_kst(now)
    repo_root = Path(str(repo_root or REPO_ROOT))
    sw = cleanup_switch(db)
    dry_run = bool(sw.get("dry_run", True))
    tg = collect_targets(db, repo_root, now, state_dir=state_dir)
    repo_list, state_list = tg["repo"], tg["state"]
    ev = {"date": now.date().isoformat(), "mode": "dry_run" if dry_run else "apply",
          "repo_targets": repo_list, "state_targets": state_list,
          "protected_pinterest": tg.get("protected_pinterest", 0),
          "deleted_repo": [], "deleted_state": [], "commit": "", "error": ""}
    total = len(repo_list) + len(state_list)
    if dry_run:
        for t in repo_list:
            log("INFO", f"[전단지 청소] dry-run — {t['path']} ({t['bytes']}B · {t['reason']})")
        for t in state_list:
            log("INFO", f"[전단지 청소] dry-run — {t['path']} ({t['bytes']}B · {t['reason']})")
        note = f"전단지 청소(dry-run) — 대상 {total}건(저장소 {len(repo_list)} · 상태 {len(state_list)}) · 삭제 0"
        return {"status": "done", "note": note, "link": "", "evidence": ev}
    if total == 0:
        return {"status": "done", "note": "전단지 청소 — 대상 0건(커밋 0)", "link": "", "evidence": ev}

    g = git_func or HUB._git
    rel_paths = [t["path"] for t in repo_list]
    token = ""
    try:
        for t in rel_paths:
            try:
                (repo_root / t).unlink()
                ev["deleted_repo"].append(t)
            except OSError as error:  # noqa: BLE001
                ev["error"] = "unlink:" + str(error)[:120]
        for t in state_list:
            try:
                Path(t["path"]).unlink()
                ev["deleted_state"].append(t["path"])
            except OSError as error:  # noqa: BLE001
                ev["error"] = "unlink_state:" + str(error)[:120]
        if rel_paths:
            token = HUB.acquire_lock(db) if db is not None else ""
            res = HUB.commit_and_push(repo_root, rel_paths, COMMIT_MSG.format(n=len(ev["deleted_repo"])), git_func=git_func)
            if not res.get("ok"):
                HUB._cleanup_paths(repo_root, rel_paths, g)
                ev["error"] = str(res.get("error") or "commit_failed")[:200]
                ev["deleted_repo"] = []
                note = f"전단지 청소 — 커밋 실패 · 파일 원복(저장소 {len(rel_paths)}건)"
                return {"status": "partial", "note": note, "link": "", "evidence": ev}
            ev["commit"] = str(res.get("sha") or "")
        note = (f"전단지 청소 — 삭제 {len(ev['deleted_repo']) + len(ev['deleted_state'])}건"
                f"(저장소 {len(ev['deleted_repo'])} · 상태 {len(ev['deleted_state'])})"
                + (f" · 커밋 {ev['commit']}" if ev["commit"] else " · 커밋 0"))
        log("INFO", "[전단지 청소] " + note[:200])
        return {"status": "done", "note": note, "link": "", "evidence": ev}
    finally:
        if token:
            HUB.release_lock(db, token)
