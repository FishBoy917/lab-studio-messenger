# -*- coding: utf-8 -*-
"""mw_sync.py — public.lab_deploy 를 확인해 바뀐 파일만 내려받아 반영(sync_deploy_files).

연결: 메인 루프(main → sync_deploy_files) · mw_deploy(검증·재기동 헬퍼)
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from mw_core import DB, DEFAULT_DEPLOY_SYNC, KST, REPO_ROOT, lit, log, now_iso, write_state
from mw_deploy import (
    BACKUP_DIR, DEPLOY_ALLOW, DEPLOY_LIST_SQL, apply_env_patch, file_sha256, git_run,
    restart_worker, sha256_bytes, verify_deploy_text,
)

def dev_status_stamp(source) -> str:
    """dev-status.json 의 updated 문자열(최신 판 비교용). 실패하면 빈 문자열."""
    try:
        if isinstance(source, bytes):
            data = json.loads(source.decode("utf-8"))
        elif isinstance(source, Path):
            data = json.loads(source.read_text(encoding="utf-8-sig"))
        else:
            data = source
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return ""
    if isinstance(data, dict):
        return str(data.get("updated") or "")
    return ""


def sync_deploy_files(db: DB, state: dict) -> str:
    """public.lab_deploy 를 확인해 바뀐 파일만 반영한다. 'none'/'applied'/'failed'."""
    if os.environ.get("WORKER_DEPLOY_SYNC", "1").strip().lower() in ("0", "false", "no", "off"):
        return "off"
    try:
        interval = int(os.environ.get("DEPLOY_SYNC_INTERVAL", DEFAULT_DEPLOY_SYNC))
    except ValueError:
        interval = DEFAULT_DEPLOY_SYNC
    now = time.time()
    if now - float(state.get("deploy_checked_at") or 0) < interval:
        return "skip"
    state["deploy_checked_at"] = now
    try:
        rows = db.q(DEPLOY_LIST_SQL)
    except Exception as error:  # 테이블이 없거나 권한이 없으면 배포 기능만 쉰다
        message = str(error)
        if "lab_deploy" not in message and "42P01" not in message:
            log("WARN", f"배포 목록 조회 실패: {message[:160]}")
        return "none"
    data = rows[0].get("rows") if isinstance(rows, list) and rows else None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    failed = state.setdefault("deploy_failed", {})
    plan: list[tuple[str, bytes, dict]] = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        target = str(row.get("target_path") or "")
        want = str(row.get("sha256") or "")
        if target not in DEPLOY_ALLOW or not want:
            continue
        if target != ".env" and file_sha256(REPO_ROOT / target) == want:
            continue  # 이미 같은 내용
        if failed.get(target) == want:
            continue  # 같은 판이 이미 검증 실패 — 다시 쓰지 않는다
        try:
            got = db.q("select content_b64 from public.lab_deploy where target_path = " + lit(target))
            body = got[0].get("content_b64") if isinstance(got, list) and got else ""
        except Exception as error:
            log("WARN", f"배포 본문 조회 실패 {target}: {str(error)[:120]}")
            continue
        try:
            blob = base64.b64decode(str(body or "").encode(), validate=False)
        except (ValueError, TypeError):
            failed[target] = want
            log("WARN", f"배포 본문 base64 오류 — 건너뜀 {target}")
            continue
        if sha256_bytes(blob) != want:
            failed[target] = want
            log("WARN", f"배포 해시 불일치 — 건너뜀 {target}")
            continue
        if target == "dev-status.json":
            # 현장(로기)이 더 최신으로 고쳐 놓았으면 덮어쓰지 않는다
            local_stamp = dev_status_stamp(REPO_ROOT / target)
            remote_stamp = dev_status_stamp(blob)
            if local_stamp and remote_stamp and local_stamp >= remote_stamp:
                # 2026-12-30 OPT-2: 1분마다 같은 줄이 worker.log 에 쌓이던 반복 로그(26%) 제거 —
                # 같은 현장 판(local_stamp)을 이미 알린 뒤에는 다시 남기지 않는다(판이 바뀔 때만 1줄).
                if state.get("deploy_devstatus_skip") != local_stamp:
                    state["deploy_devstatus_skip"] = local_stamp
                    log("INFO", f"dev-status.json 은 현장 판({local_stamp})이 더 최신 — 배포 건너뜀")
                continue
        plan.append((target, blob, row))
    if not plan:
        return "none"

    applied: list[str] = []
    notes: list[str] = []
    need_restart = False
    for target, blob, row in plan:
        want = str(row.get("sha256") or "")
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            failed[target] = want
            log("WARN", f"배포 본문이 UTF-8 이 아니다 — 건너뜀 {target}")
            continue
        if target == ".env":
            ok, note = apply_env_patch(text)
            if not ok:
                failed[target] = want
                log("WARN", f".env 패치 실패: {note}")
                continue
            applied.append(target)
            notes.append(f".env({note})")
            need_restart = True
            continue
        problem = verify_deploy_text(target, text)
        if problem != "ok":
            failed[target] = want
            log("ERROR", f"배포 검증 실패 {target}: {problem[:200]}")
            continue
        path = REPO_ROOT / target
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            if path.exists():
                shutil.copy2(path, BACKUP_DIR / f"{path.name}.{datetime.now(KST):%Y%m%d-%H%M%S}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        except OSError as error:
            failed[target] = want
            log("ERROR", f"배포 쓰기 실패 {target}: {error}")
            continue
        applied.append(target)
        notes.append(f"{target}({len(blob)}B)")
        if row.get("restart_needed") and target.endswith(".py"):
            need_restart = True
    if not applied:
        return "failed"

    repo_files = [item for item in applied if item != ".env"]
    if repo_files and (REPO_ROOT / ".git").exists():
        message = "deploy: lab_deploy sync - " + ", ".join(repo_files)
        code, out = git_run("add", "--", *repo_files)
        if code != 0:
            log("WARN", f"배포 git add 실패: {out[:200]}")
        else:
            code, out = git_run("commit", "-m", message)
            if code != 0:
                log("WARN", f"배포 git commit 실패: {out[:200]}")
            else:
                code, out = git_run("push", "origin", "HEAD:main")
                if code != 0:
                    log("WARN", f"배포 git push 실패(로컬 반영은 완료): {out[-300:]}")
    log("INFO", f"자동 배포 반영 — {', '.join(notes)}")
    state["deploy_applied"] = {item: file_sha256(REPO_ROOT / item) for item in repo_files}
    state["deploy_last"] = {"at": now_iso(), "files": applied}
    write_state(state)
    if need_restart:
        restart_worker("자동 배포 반영: " + ", ".join(applied))
    return "applied"
