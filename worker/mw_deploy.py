# -*- coding: utf-8 -*-
"""mw_deploy.py — public.lab_deploy 자동 배포 검증·반영·재기동 헬퍼.

연결: mw_sync(sync_deploy_files) · mw_ops(send_heartbeat→git_run) · messenger_worker(--deploy-check)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from mw_core import BASE_DIR, DB, KST, REPO_ROOT, STATE_DIR, log, proc_flags

DEPLOY_ALLOW = {
    "worker/messenger_worker.py",
    "worker/mw_core.py",
    "worker/mw_config.py",
    "worker/mw_directive.py",
    "worker/mw_gemini.py",
    "worker/mw_youtube.py",
    "worker/mw_messages.py",
    "worker/mw_context.py",
    "worker/mw_prompts.py",
    "worker/mw_deploy.py",
    "worker/mw_ops.py",
    "worker/mw_sync.py",
    "worker/mw_relay.py",
    "worker/mw_broadcast.py",
    "worker/mw_handle.py",
    "worker/mw_tasks.py",
    "worker/mw_task_report.py",
    "worker/rogi_runner.py",
    "worker/restart_helper.py",
    "worker/deploy.ps1",
    "worker/boot.ps1",
    "worker/.gitignore",
    "dev-status.json",
    ".env",
}
ENV_ALLOW_KEYS = {
    "WORKER_INTERVAL", "ROGI_INTERVAL", "ROGI_SINCE", "ROGI_MAX_PER_HOUR",
    "DEPLOY_SYNC_INTERVAL", "GROQ_MODEL", "ROGI_GEMINI_MODELS", "WORKER_DEPLOY_SYNC",
    "OPENROUTER_API_KEY", "ROGI_FREELANCE", "ROGI_FREELANCE_MODEL", "ROGI_FREELANCE_TIMEOUT",
    "ROGI_OPENCODE", "ROGI_OPENCODE_MODELS", "ROGI_OPENCODE_TIMEOUT",
    "GROK_MODEL", "GROK_MONTH_BUDGET_USD", "GROK_MIN_BALANCE_USD", "GEMINI_API_KEY_MARK",
}
BACKUP_DIR = BASE_DIR / ".deploy_backup"
WORKER_TASK = os.environ.get("WORKER_TASK_NAME", "LabStudio_P1_MessengerWorker")
RESTART_TASK = os.environ.get("WORKER_RESTART_TASK", "LabStudio_P1_WorkerRestart")
DEPLOY_LIST_SQL = """
select coalesce(json_agg(row_to_json(d) order by d.target_path), '[]'::json) as rows from (
  select target_path, sha256, restart_needed, coalesce(note, '') as note,
         updated_at::text as updated_at
  from public.lab_deploy) d
"""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    try:
        return sha256_bytes(path.read_bytes())
    except OSError:
        return ""


def git_run(*args: str, timeout: int = 120) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", "-C", str(REPO_ROOT), *args],
                              capture_output=True, timeout=timeout, **proc_flags())
    except (OSError, subprocess.TimeoutExpired) as error:
        return 124, f"git 실행 실패: {error}"
    out = ((proc.stdout or b"").decode("utf-8", "replace")
           + (proc.stderr or b"").decode("utf-8", "replace"))
    return proc.returncode, out.strip()


def verify_deploy_text(target: str, text: str) -> str:
    """배포본 구문 검증. 문제 없으면 'ok'."""
    lower = target.lower()
    if lower.endswith(".py"):
        tmpdir = Path(os.environ.get("TEMP") or "/tmp") / "worker_deploy"
        try:
            tmpdir.mkdir(parents=True, exist_ok=True)
            tmp = tmpdir / Path(target).name
            tmp.write_text(text, encoding="utf-8")
            proc = subprocess.run([sys.executable, "-m", "py_compile", str(tmp)],
                                  capture_output=True, timeout=90, **proc_flags())
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"검증 실행 실패: {error}"
        if proc.returncode != 0:
            return (proc.stderr or b"").decode("utf-8", "replace")[-400:]
        return "ok"
    if lower.endswith(".json"):
        try:
            json.loads(text)
        except ValueError as error:
            return f"JSON 오류: {error}"
        return "ok"
    return "ok"


def apply_env_patch(patch_text: str) -> tuple[bool, str]:
    """.env 를 지우지 않고 허용된 키만 바꿔 쓴다(비밀값은 건드리지 않는다)."""
    path = BASE_DIR / ".env"
    try:
        current = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    except OSError as error:
        return False, f".env 읽기 실패: {error}"
    wanted: dict[str, str] = {}
    for raw in patch_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key not in ENV_ALLOW_KEYS:
            return False, f"허용되지 않은 .env 키: {key}"
        wanted[key] = value
    if not wanted:
        return False, ".env 패치에 키가 없습니다"
    out: list[str] = []
    seen: set[str] = set()
    for raw in current.splitlines():
        line = raw.strip()
        key = line.partition("=")[0].strip() if line and not line.startswith("#") and "=" in line else ""
        if key and key in wanted:
            out.append(f"{key}={wanted[key]}")
            seen.add(key)
        else:
            out.append(raw)
    for key, value in wanted.items():
        if key not in seen:
            out.append(f"{key}={value}")
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, BACKUP_DIR / f"env.{datetime.now(KST):%Y%m%d-%H%M%S}")
        path.write_text("\n".join(out).strip() + "\n", encoding="utf-8")
    except OSError as error:
        return False, f".env 쓰기 실패: {error}"
    return True, ", ".join(f"{key}={value}" for key, value in wanted.items())


def deploy_report(db: DB) -> dict:
    """public.lab_deploy 와 로컬 파일 해시 비교(--deploy-check 점검용)."""
    out = {"ok": True, "repo": str(REPO_ROOT), "rows": [], "error": ""}
    try:
        rows = db.q(DEPLOY_LIST_SQL)
    except Exception as error:
        out["ok"] = False
        out["error"] = str(error)[:300]
        return out
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    for row in data or []:
        if not isinstance(row, dict):
            continue
        target = str(row.get("target_path") or "")
        want = str(row.get("sha256") or "")
        local = "" if target == ".env" else file_sha256(REPO_ROOT / target)
        out["rows"].append({
            "target": target,
            "remote": want[:12],
            "local": local[:12],
            "match": None if target == ".env" else (local == want),
            "restart_needed": bool(row.get("restart_needed")),
            "note": str(row.get("note") or ""),
        })
    return out


def _spawn_restart_helper(delay: int = 8) -> bool:
    """작업 스케줄러 밖(WMI)에서 재기동 명령을 띄운다.

    우리 프로세스의 자식으로 띄우면 작업이 끝날 때 같이 죽는다. WMI 로 만들면
    부모가 WmiPrvSE 라서 작업 종료와 무관하게 살아남는다.
    """
    cmd_path = STATE_DIR / "restart_worker.cmd"
    try:
        cmd_path.write_text(
            "@echo off\r\n"
            f"timeout /t {delay} /nobreak >nul\r\n"
            f'schtasks /Run /TN "{WORKER_TASK}"\r\n',
            encoding="utf-8")
    except OSError as error:
        log("WARN", f"재기동 명령 파일 생성 실패: {error}")
        return False
    line = f'cmd /c "{cmd_path}"'
    quoted = '"' + line.replace('"', '`"') + '"'
    script = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
              "-Arguments @{ CommandLine = " + quoted + " } | ForEach-Object { $_.ReturnValue }")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, timeout=60, **proc_flags())
        out = (proc.stdout or b"").decode("utf-8", "replace").strip()
        if proc.returncode == 0 and out.startswith("0"):
            return True
        log("WARN", f"WMI 재기동 실패(rc={proc.returncode}, out={out[:80]})")
    except (OSError, subprocess.TimeoutExpired) as error:
        log("WARN", f"WMI 재기동 오류: {error}")
    return False


def restart_worker(reason: str) -> None:
    """새 코드로 프로세스를 다시 띄운다.

    ① 재기동 도우미 작업(`LabStudio_P1_WorkerRestart`)이 등록돼 있으면 그걸 깨운다.
    ② 없으면 WMI 로 8초 뒤 `schtasks /Run` 을 띄우고(작업 트리 밖) 이 프로세스는 정상 종료한다.
    ③ 그도 안 되면 os.execv 로 현재 프로세스를 새 코드로 갈아끼운다.
    """
    log("INFO", f"프로세스 재기동 — {reason}")
    if os.name == "nt":
        try:
            probe = subprocess.run(["schtasks", "/Query", "/TN", RESTART_TASK],
                                   capture_output=True, timeout=30, **proc_flags())
            if probe.returncode == 0:
                run = subprocess.run(["schtasks", "/Run", "/TN", RESTART_TASK],
                                     capture_output=True, timeout=30, **proc_flags())
                if run.returncode == 0:
                    log("INFO", f"재기동 도우미({RESTART_TASK}) 실행 — 잠시 뒤 새 코드로 뜬다")
                    time.sleep(2)
                    os._exit(0)
                log("WARN", f"재기동 도우미 실행 실패({run.returncode})")
        except (OSError, subprocess.TimeoutExpired) as error:
            log("WARN", f"재기동 도우미 확인 오류: {error}")
        if _spawn_restart_helper():
            log("INFO", "WMI 로 8초 뒤 재시작을 예약했다 — 이 프로세스는 종료한다")
            time.sleep(1)
            os._exit(0)
        log("WARN", "WMI 재기동 예약 실패 — execv 로 대체")
    try:
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:])
    except Exception as error:  # noqa: BLE001 - 마지막 수단
        log("ERROR", f"재기동 실패 — 수동 재시작 필요: {error}")
