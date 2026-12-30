# -*- coding: utf-8 -*-
"""mw_ops.py — 원격 운영 명령 큐(public.lab_ops) 실행과 워커 하트비트.

연결: 메인 루프(main → run_ops_queue/send_heartbeat) · mw_deploy.git_run
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

from mw_core import DB, DEFAULT_INTERVAL, REPO_ROOT, STATE_DIR, lit, log, proc_flags
from mw_deploy import git_run

# ---------------------------------------------------------------- 원격 운영 명령 (lab_ops)
# 미니PC 화면(크롬 원격 데스크톱)을 열지 않고도 필요한 점검·설치를 하기 위한 **감사 가능한 명령 큐**.
# public.lab_ops 에 status='new' 로 넣은 명령을 워커가 하나씩 실행하고 결과를 같은 행에 남긴다.
# (실행 권한은 이미 lab_deploy 로 코드를 배포·재기동할 수 있는 것과 같다 — 명령·결과가 모두 DB에 기록된다.)
#   insert into public.lab_ops (shell, cmd, note) values ('ps', 'gemini.cmd --version', '점검');
OPS_LIST_SQL = """
select coalesce(json_agg(row_to_json(o)), '[]'::json) as rows from (
  select id, shell, cmd, coalesce(timeout_s, 600) as timeout_s
  from public.lab_ops where status = 'new' order by id limit 3) o
"""


def _run_ops_command(row: dict) -> tuple[str, str]:
    """한 행을 실행하고 (상태, 결과문자열) 을 돌려준다."""
    shell = (row.get("shell") or "ps").strip().lower()
    cmd = str(row.get("cmd") or "")
    timeout_s = int(row.get("timeout_s") or 600)
    job = None
    if shell == "py":
        # 행마다 고유 파일 — 백그라운드 실행 중 다른 작업이 같은 파일을 덮어쓰지 않게 한다.
        job = STATE_DIR / f"ops_job_{int(row.get('id') or 0)}.py"
        job.write_text(cmd, encoding="utf-8")
        argv = [sys.executable, str(job)]
    elif shell == "cmd":
        argv = ["cmd", "/c", cmd]
    else:
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", cmd]
    try:
        proc = subprocess.run(argv, cwd=str(REPO_ROOT), capture_output=True, timeout=timeout_s,
                              **proc_flags())
    finally:
        if job is not None:
            try:
                job.unlink()
            except OSError:
                pass
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    text = out + ("\n[stderr]\n" + err if err.strip() else "")
    return ("done" if proc.returncode == 0 else "error"), f"rc={proc.returncode}\n{text.strip()}"[:20000]


def run_ops_queue(db: DB, state: dict) -> int:
    """public.lab_ops 의 새 명령을 실행한다(테이블이 없으면 조용히 넘어간다)."""
    try:
        rows = db.q(OPS_LIST_SQL)
    except Exception as error:  # noqa: BLE001 - 테이블 없음/권한 문제는 배포와 무관하게 무시
        message = str(error)
        if "lab_ops" in message or "42P01" in message:
            return 0
        log("WARN", f"lab_ops 확인 실패: {message[:160]}")
        return 0
    data = rows[0].get("rows") if isinstance(rows, list) and rows else []
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = []
    done = 0
    for row in data or []:
        if not isinstance(row, dict):
            continue
        rid = int(row.get("id") or 0)
        cmd = str(row.get("cmd") or "")
        try:  # 여러 PC·크론이 동시에 돌아도 한 번만 실행되게 잡는다
            claimed = db.q("update public.lab_ops set status='running', started_at=now() "
                           f"where id = {rid} and status = 'new' returning id")
        except Exception as error:
            log("WARN", f"lab_ops #{rid} 잡기 실패: {str(error)[:120]}")
            continue
        if not claimed:
            continue
        log("INFO", f"lab_ops #{rid} 실행 — {cmd[:100]}")
        try:
            status, text = _run_ops_command(row)
        except subprocess.TimeoutExpired:
            status, text = "timeout", f"시간 초과({row.get('timeout_s')}s)"
        except Exception as error:  # noqa: BLE001
            status, text = "error", f"실행 실패: {error}"
        try:
            db.q("update public.lab_ops set status = " + lit(status) + ", result = " + lit(text)
                 + ", finished_at = now() where id = " + str(rid))
        except Exception as error:
            log("WARN", f"lab_ops #{rid} 결과 저장 실패: {str(error)[:120]}")
        log("INFO", f"lab_ops #{rid} {status} — {text[:160].replace(chr(10), ' | ')}")
        done += 1
    return done


# ---------------------------------------------------------------- 백그라운드 실행(메인 폴링 차단 방지)
# 예전에는 메인 루프가 run_ops_queue 를 동기 호출해서, lab_ops 작업(배포·영상 생성 등 수백 초)이
# 도는 동안 새 대표 글을 폴링하지 못했다(2026-12-19 02:57~03:14 로그: 260초·383초 지연).
# 이제 전용 데몬 스레드가 새 명령을 하나씩 실행하고 메인 루프는 답장 폴링만 한다.
OPS_LOOP_INTERVAL = 15.0  # 2026-12-27 A-5: 3.0 → 15.0 (lab_ops 폴링 완화 · Supabase I/O 절감)
_ops_thread: dict = {"thread": None}


def ops_loop(db: DB, interval: float = OPS_LOOP_INTERVAL) -> None:
    while True:
        try:
            run_ops_queue(db, {})
        except Exception as error:  # noqa: BLE001 - 루프는 계속 돈다
            log("WARN", f"lab_ops 루프 오류: {str(error)[:160]}")
        try:  # 2026-12-30 OPT-2: worker.log WARN/ERROR 요약을 5분마다 worker_log_digest 에 upsert
            from mw_log_digest import maybe_flush
            maybe_flush(db)
        except Exception:  # noqa: BLE001 — 다이제스트 실패가 루프를 막지 않는다
            pass
        time.sleep(interval)


def start_ops_loop(db: DB, interval: float = OPS_LOOP_INTERVAL):
    """lab_ops 명령 큐를 전용 스레드로 돌린다(이미 살아 있으면 그 스레드를 돌려준다)."""
    thread = _ops_thread.get("thread")
    if thread is not None and thread.is_alive():
        return thread
    thread = threading.Thread(target=ops_loop, args=(db, interval), name="lab_ops_loop", daemon=True)
    _ops_thread["thread"] = thread
    thread.start()
    return thread


def send_heartbeat(db: DB, state: dict, note: str = "") -> None:
    """워커 상태를 public.worker_heartbeat 에 남긴다(30초에 한 번).

    미니PC 화면을 열지 않아도 밖에서 워커가 살아 있는지·git 이 더러운지 볼 수 있게 한다.
    """
    now = time.time()
    if now < float(state.get("heartbeat_backoff_until") or 0):
        return
    if now - float(state.get("heartbeat_at") or 0) < 60:
        return
    state["heartbeat_at"] = now
    host = os.environ.get("COMPUTERNAME") or (os.uname().nodename if hasattr(os, "uname") else "unknown")
    dirty = ""
    try:
        if (REPO_ROOT / ".git").exists():
            code, out = git_run("status", "--porcelain")
            if code == 0:
                dirty = "\n".join(line for line in out.splitlines()
                                  if line.strip() and not line.startswith("??"))[:400]
    except Exception:  # noqa: BLE001
        pass
    deploy_last = json.dumps(state.get("deploy_last") or {}, ensure_ascii=False)[:300]
    rogi_state: dict = {}
    try:
        rogi_state = json.loads((STATE_DIR / "rogi_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rogi_last = json.dumps(rogi_state.get("last_task") or state.get("rogi_last") or {},
                           ensure_ascii=False)[:300]
    sql = f"""
    insert into public.worker_heartbeat
      (host, pid, interval_s, cursor, deploy_last, rogi_last, git_dirty, note, updated_at)
    values ({lit(host)}, {os.getpid()}, {int(os.environ.get("WORKER_INTERVAL", DEFAULT_INTERVAL))},
            {lit(state.get("cursor"))}, {lit(deploy_last)}, {lit(rogi_last)}, {lit(dirty)},
            {lit(note[:300])}, now())
    on conflict (host) do update set
      pid = excluded.pid, interval_s = excluded.interval_s, cursor = excluded.cursor,
      deploy_last = excluded.deploy_last, rogi_last = excluded.rogi_last,
      git_dirty = excluded.git_dirty, note = excluded.note, updated_at = now()
    """
    try:
        db.q(sql)
        state.pop("heartbeat_backoff_until", None)
    except Exception as error:  # 테이블이 없으면 조용히 넘어간다
        msg = str(error)
        if "worker_heartbeat" not in msg:
            log("WARN", f"하트비트 실패: {msg[:160]}")
        if any(k in msg for k in ("500", "502", "503", "504", "429", "Timeout", "timed out", "timeout", "timedout")):
            state["heartbeat_backoff_until"] = time.time() + 300
            log("WARN", "하트비트 실패 — 5분 백오프로 전환: " + msg[:120])
