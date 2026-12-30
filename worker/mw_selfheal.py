#!/usr/bin/env python3
"""mw_selfheal.py — 상시 자기정비(Self-Heal) 프로그램 + 30일 롤링 메신저·DB 일일 정리.

기능:
- 10분 주기로 시스템 자원·프로세스·태스크 상태 점검
- 화이트리스트 기반 정리 작업 수행
- 문제 발견 시 6시간 간격으로 메신저 알림
- 매일 30일 지난 메신저·태스크 데이터 롤링 정리(하루 5,000행 상한)
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from mw_core import DB, KST, log
from mw_messages import insert_reply

# 상수
INTERVAL = int(os.environ.get("SELFHEAL_INTERVAL_S", "600") or 600)  # 10분
STATE_PATH = Path(__file__).resolve().parent / "state" / "selfheal.json"
REPORT_DIR = Path(os.environ.get("LAB_WORKSPACE_DIR") or r"D:\LabStudio\workspace") / "selfheal"
WORKER_LOG_PATH = Path(__file__).resolve().parent / "worker.log"
LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"
PYCACHE_DIR = Path(__file__).resolve().parent / "__pycache__"
ALERT_GAP_S = 6 * 3600  # 같은 사유 메신저 알림 6시간 1회
TEMP_DIR = Path(os.environ.get("TEMP") or r"C:\Users\Admin\AppData\Local\Temp")
WHITELIST_DELETE_DAYS = 7
WORKER_LOG_MAX = 5 * 1024 * 1024  # 5MB
PURGE_ROW_LIMIT = 5000  # 하루 최대 정리 행 수
PURGE_ALLOWED_TABLES = {"messages", "tasks", "task_events"}  # 정리 허용 테이블
# 절대 삭제 금지 테이블 - tasks 중 pending/in_progress/on_hold도 나이 무관 보존
PROTECTED_TABLES = ("mp4_reviews", "video_ledger", "commerce_products", "schedule_plan", "agents")

# psutil 폴백을 위한 ctypes 메모리 구조체
class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]

def _load_state() -> dict:
    """상태 파일 로드"""
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        if STATE_PATH.exists():
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            # Ensure required keys exist
            state.setdefault("alerts", {})
            state.setdefault("last_run", None)
            state.setdefault("last_result", None)
            return state
    except Exception:
        pass
    return {"alerts": {}, "last_run": None, "last_result": None}

def _save_state(data: dict) -> None:
    """상태 파일 저장"""
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass

def _psutil() -> Optional[object]:
    """psutil 모듈 로드 시도"""
    try:
        import psutil
        return psutil
    except ImportError:
        return None

def _get_memory() -> Optional[int]:
    """사용 가능한 메모리(MB) 반환"""
    ps = _psutil()
    if ps:
        return ps.virtual_memory().available // 1048576
    
    # ctypes 폴백
    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullAvailPhys // 1048576
    except Exception:
        return None

def _alert(db: DB, reason_key: str, text: str, state: dict) -> bool:
    """메신저 알림 보내기 (6시간 1회 제한)"""
    alerts = state.setdefault("alerts", {})
    last_alert = alerts.get(reason_key, 0)
    if time.time() - last_alert < ALERT_GAP_S:
        return False
    
    try:
        insert_reply(db, "ruda", text, None)
        state["alerts"][reason_key] = time.time()
        return True
    except Exception:
        return False

def check_resources() -> list[dict]:
    """시스템 자원 점검"""
    issues = []
    
    # 메모리 체크
    mem = _get_memory()
    if mem is not None and mem < 600:
        issues.append({
            "kind": "resource",
            "key": "ram",
            "message": f"메모리 여유 {mem}MB (600MB 미만)"
        })
    
    # 디스크 체크
    for drive in ("C:", "D:"):
        try:
            total, used, free = shutil.disk_usage(drive)
            if free < 5 * 1024**3:  # 5GB
                issues.append({
                    "kind": "resource", 
                    "key": f"disk_{drive[0].lower()}",
                    "message": f"{drive} 여유 {free // 1024**3}GB (5GB 미만)"
                })
        except Exception:
            pass
    
    # TEMP 폴더 체크
    try:
        temp_size = sum(f.stat().st_size for f in TEMP_DIR.glob("*") if f.is_file())
        if temp_size > 1024**3:  # 1GB
            issues.append({
                "kind": "resource",
                "key": "temp",
                "message": f"TEMP 폴더 크기 {temp_size // 1024**2}MB (1GB 초과)"
            })
    except Exception:
        pass
    
    return issues

def check_processes(db: DB) -> list[dict]:
    """프로세스 상태 점검"""
    issues = []
    ps = _psutil()
    
    # Heartbeat 체크
    try:
        rows = db.q("select 1 from public.worker_heartbeat where updated_at > now() - interval '3 minutes'")
        if not rows:
            issues.append({"key": "heartbeat_stale", "message": "워커 하트비트 3분 이상 갱신 안 됨"})
    except Exception:
        pass
    
    # 오래된 lab_ops 마감
    try:
        rows = db.q("""
            select id::text from public.lab_ops 
            where status='running' and started_at < now() - interval '10 minutes'
        """)
        if rows:
            ids = [r["id"] for r in rows]
            db.q(f"""
                update public.lab_ops set status='error', 
                result=coalesce(result,'') || '\n[selfheal] 10분 초과 — error 마감',
                finished_at=now() 
                where id in ({','.join(f"'{id}'" for id in ids)})
            """)
            issues.append({
                "key": "stale_lab_ops",
                "ids": ids,
                "message": f"오래된 lab_ops {len(ids)}건 마감"
            })
    except Exception:
        pass
    
    # 고아 프로세스 종료
    if ps:
        orphans = []
        for proc in ps.process_iter(['pid', 'name', 'ppid']):
            try:
                name = proc.info['name'].lower()
                if (("aider" in name or "opencode" in name or "cmd.exe" in name) and
                    proc.info['ppid'] not in (0, 1)):
                    parent = ps.Process(proc.info['ppid'])
                    parent_name = parent.name().lower()
                    if not (parent_name.startswith(("python", "pythonw", "explorer"))):
                        orphans.append(proc)
            except (ps.NoSuchProcess, ps.AccessDenied):
                continue
        
        for proc in orphans:
            try:
                proc.terminate()
                time.sleep(2)
                if proc.is_running():
                    proc.kill()
                issues.append({
                    "key": "orphan_process",
                    "pid": proc.pid,
                    "name": proc.name(),
                    "message": f"고아 프로세스 종료: {proc.name()} (PID {proc.pid})"
                })
            except Exception:
                pass
    
    return issues

def check_status_mismatch(db: DB) -> list[dict]:
    """상태 불일치 점검 (rogi_runner.watchdog_tick 재사용)"""
    try:
        import rogi_runner
        rogi_runner.watchdog_tick(db)
        return []
    except Exception:
        return []

def cleanup(state: dict) -> list[dict]:
    """화이트리스트 기반 정리 작업"""
    cleaned = []
    
    # TEMP 폴더 정리
    temp_cleaned = 0
    temp_size = 0
    try:
        for f in TEMP_DIR.glob("*"):
            if f.is_file() and (time.time() - f.stat().st_mtime) > WHITELIST_DELETE_DAYS * 86400:
                if f.stat().st_size < 500 * 1024**2:  # 500MB 미만
                    temp_size += f.stat().st_size
                    f.unlink()
                    temp_cleaned += 1
        if temp_cleaned:
            cleaned.append({
                "key": "temp_files",
                "count": temp_cleaned,
                "size_mb": temp_size // 1024**2,
                "message": f"TEMP 폴더 {temp_cleaned}개 파일 삭제 ({temp_size//1024**2}MB)"
            })
    except Exception:
        pass
    
    # ops_job_*.py 잔여 정리
    ops_cleaned = 0
    try:
        for f in (Path(__file__).parent / "state").glob("ops_job_*.py"):
            if f.is_file() and (time.time() - f.stat().st_mtime) > 86400:
                f.unlink()
                ops_cleaned += 1
        if ops_cleaned:
            cleaned.append({
                "key": "ops_jobs",
                "count": ops_cleaned,
                "message": f"ops_job 잔여 {ops_cleaned}개 삭제"
            })
    except Exception:
        pass
    
    # 로그 정리
    log_cleaned = 0
    try:
        if LOGS_DIR.exists():
            for f in LOGS_DIR.glob("*"):
                if f.is_file() and (time.time() - f.stat().st_mtime) > WHITELIST_DELETE_DAYS * 86400:
                    f.unlink()
                    log_cleaned += 1
            if log_cleaned:
                cleaned.append({
                    "key": "old_logs",
                    "count": log_cleaned,
                    "message": f"오래된 로그 {log_cleaned}개 삭제"
                })
    except Exception:
        pass
    
    # worker.log 로테이트
    try:
        if WORKER_LOG_PATH.exists() and WORKER_LOG_PATH.stat().st_size > WORKER_LOG_MAX:
            backup = Path(str(WORKER_LOG_PATH) + ".1")
            if backup.exists():
                backup.unlink()
            size_mb = WORKER_LOG_PATH.stat().st_size // 1024**2
            WORKER_LOG_PATH.replace(backup)
            cleaned.append({
                "key": "log_rotate",
                "message": f"worker.log 로테이트 ({size_mb}MB)"
            })
    except Exception:
        pass
    
    # __pycache__ 정리
    try:
        if PYCACHE_DIR.exists():
            shutil.rmtree(PYCACHE_DIR)
            cleaned.append({
                "key": "pycache",
                "message": "__pycache__ 폴더 정리"
            })
    except Exception:
        pass
    
    return cleaned

def check_stalled_tasks(db: DB) -> list[dict]:
    """멈춘 태스크 점검"""
    issues = []
    try:
        rows = db.q("""
            select t.id::text, left(t.title,60) as title 
            from public.tasks t
            where t.status='in_progress' and t.updated_at < now() - interval '30 minutes'
              and not exists (
                select 1 from public.messages m 
                where m.task_id = t.id and m.created_at > now() - interval '30 minutes'
                limit 1
              )
        """)
        for row in rows:
            issues.append({
                "key": "stalled_task",
                "id": row["id"],
                "title": row["title"],
                "message": f"멈춘 태스크: {row['title']} ({row['id'][:8]})"
            })
    except Exception:
        pass
    return issues

def purge_old_rows(db: DB, state: dict) -> dict:
    """30일 지난 메신저·태스크 데이터 정리 (하루 5,000행 상한 단일 트랜잭션)"""
    today = datetime.now(KST).strftime("%Y-%m-%d")
    if state.get("last_purge_date") == today:
        return {"messages": 0, "tasks": 0, "task_events": 0}
    
    result = {"messages": 0, "tasks": 0, "task_events": 0}
    try:
        # 단일 트랜잭션으로 3개 테이블 정리 (합계 5,000행 이내)
        sql = f"""
        WITH
        deleted_messages AS (
            DELETE FROM public.messages
            WHERE ctid IN (
                SELECT ctid FROM public.messages
                WHERE created_at < now() - interval '30 days'
                  AND (task_id IS NULL OR task_id NOT IN (
                      SELECT id FROM public.tasks
                      WHERE status IN ('pending','in_progress','on_hold')
                  ))
                LIMIT {PURGE_ROW_LIMIT}
            )
            RETURNING 1
        ),
        message_count AS (SELECT COUNT(*) AS n FROM deleted_messages),
        deleted_tasks AS (
            DELETE FROM public.tasks
            WHERE id IN (
                SELECT id FROM public.tasks
                WHERE status IN ('completed','rejected','cancelled')
                  AND updated_at < now() - interval '30 days'
                LIMIT ({PURGE_ROW_LIMIT} - COALESCE((SELECT n FROM message_count), 0))
            )
            RETURNING id::text
        ),
        task_ids AS (SELECT array_agg(id) AS ids FROM deleted_tasks),
        deleted_events AS (
            DELETE FROM public.task_events
            WHERE ctid IN (
                SELECT ctid FROM public.task_events
                WHERE task_id::text IN (SELECT unnest(ids) FROM task_ids)
                   OR task_id IN (
                       SELECT id FROM public.tasks
                       WHERE status IN ('completed','rejected','cancelled')
                         AND updated_at < now() - interval '30 days'
                   )
                LIMIT ({PURGE_ROW_LIMIT} - COALESCE((SELECT n FROM message_count), 0)
                       - COALESCE((SELECT array_length(ids, 1) FROM task_ids), 0))
            )
            RETURNING 1
        )
        SELECT
            (SELECT n FROM message_count) AS messages,
            (SELECT array_length(ids, 1) FROM task_ids) AS tasks,
            (SELECT COUNT(*) FROM deleted_events) AS task_events
        """
        
        rows = db.q(sql)
        if rows:
            result = {
                "messages": rows[0].get("messages", 0) or 0,
                "tasks": rows[0].get("tasks", 0) or 0,
                "task_events": rows[0].get("task_events", 0) or 0
            }
        
        state["last_purge_date"] = today
        state["last_purge"] = {
            "messages": result["messages"],
            "tasks": result["tasks"],
            "task_events": result["task_events"],
            "at": datetime.now(KST).isoformat()
        }
        return result
    except Exception as error:
        log("WARN", f"30일 데이터 정리 실패: {error}")
        return result

def run_once(db: DB) -> dict:
    """자기정비 1회 실행"""
    state = _load_state()
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")

    # 2026-12-25 MA — Meta Threads 장기 토큰 자동 연장(50일 주기) — 개발 모드와 무관하게 10분마다 점검(하루 1회 시도)
    try:
        from mw_meta_api import tick_token_refresh
        tick_token_refresh(db, now)
    except Exception as error:  # noqa: BLE001 - 토큰 점검이 자기정비 본체를 막지 않는다
        log("WARN", f"[Meta 토큰] 자기정비 점검 오류: {str(error)[:160]}")

    # 2026-12-30 SNS-LIVE — Threads 실제 라이브 글 수 실측(10분 주기 · GET 만 · 0원) → 관제실 'SNS 활동' 카드
    try:
        from mw_sns_live import tick_threads_live
        tick_threads_live(db, now)
    except Exception as error:  # noqa: BLE001 - 라이브 수 점검이 자기정비 본체를 막지 않는다
        log("WARN", f"[SNS 라이브] 자기정비 점검 오류: {str(error)[:160]}")

    # 2026-12-30 LV — 전단지 성과 동기화(10분 주기 · 허브 비콘 델타·스냅샷 partners.flyer) → 관제실 🧾 전단지 탭
    try:
        from mw_flyer_stats import tick_flyer_live
        flyer_live = tick_flyer_live(db, now)
        if isinstance(flyer_live, dict) and flyer_live.get("ok") is False:   # tick 이 삼킨 실패 — 여기서 WARN 으로 남긴다
            log("WARN", f"[전단지 라이브] 동기화 실패: {str(flyer_live.get('reason') or '')[:120]} "
                        f"{str(flyer_live.get('warnings') or [])[:200]}")
    except Exception as error:  # noqa: BLE001 - 전단지 갱신이 자기정비 본체를 막지 않는다
        log("WARN", f"[전단지 라이브] 자기정비 점검 오류: {str(error)[:160]}")
    
    # 리포트 디렉터리 준비
    try:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        report_path = REPORT_DIR / f"report-{today}.md"
        if not report_path.exists():
            report_path.write_text(f"# 자기정비 리포트 {today}\n", encoding="utf-8")
    except Exception:
        pass
    
    # 점검 실행
    issues = []
    issues.extend(check_resources())
    issues.extend(check_processes(db))
    issues.extend(check_status_mismatch(db))
    issues.extend(check_stalled_tasks(db))
    cleaned = cleanup(state)
    
    # 30일 데이터 정리 (매일 1회)
    purge_result = {}
    if state.get("last_purge_date") != today:
        try:
            purge_result = purge_old_rows(db, state)
            if sum(purge_result.values()) > 0:
                cleaned.append({
                    "key": "purge_old",
                    "messages": purge_result["messages"],
                    "tasks": purge_result["tasks"],
                    "task_events": purge_result["task_events"],
                    "message": f"30일 정리: 메시지 {purge_result['messages']} · 태스크 {purge_result['tasks']} · 이벤트 {purge_result['task_events']}"
                })
        except Exception as error:
            log("WARN", f"30일 데이터 정리 실패: {error}")
    
    # 리포트 기록
    try:
        with report_path.open("a", encoding="utf-8") as f:
            f.write(f"\n## {now.strftime('%H:%M')} selfheal\n")
            for item in issues:
                f.write(f"- ⚠️ {item['message']}\n")
            for item in cleaned:
                f.write(f"- 🧹 {item['message']}\n")
            if purge_result:
                f.write(f"- 🗑️ 30일 정리: 메시지 {purge_result['messages']} · 태스크 {purge_result['tasks']} · 이벤트 {purge_result['task_events']}\n")
    except Exception:
        pass
    
    # 알림 발송
    for issue in issues:
        _alert(db, issue["key"], f"🛠️ [자기정비] {issue['message']}", state)
    
    # 상태 저장
    result = {
        "at": now.isoformat(),
        "issues": len(issues),
        "cleaned": cleaned,
        "notes": [i["message"] for i in issues],
        "purge": purge_result
    }
    state["last_run"] = now.isoformat()
    state["last_result"] = result
    _save_state(state)
    
    return result

def selfheal_loop(db: DB, interval: float | None = None) -> None:
    """자기정비 메인 루프"""
    while True:
        try:
            run_once(db)
        except Exception as error:
            log("WARN", f"자기정비 실행 실패: {error}")
        time.sleep(interval or INTERVAL)

import threading

def start_loop(db: DB, interval: float | None = None) -> threading.Thread:
    """자기정비 스레드 시작"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return _thread
    
    _thread = threading.Thread(
        target=selfheal_loop,
        args=(db, interval),
        name="selfheal_loop",
        daemon=True
    )
    _thread.start()
    return _thread

_thread = None
