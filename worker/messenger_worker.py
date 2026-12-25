#!/usr/bin/env python3
"""P1 — 사내 메신저 상시 워커 (Lab Studio 직원 방).

대표님이 관제실 사내 메신저(public.messages, sender_type='representative')에 남긴 글을
2초마다 폴링해서, 내용에 맞는 담당 직원(모아·로기·그록·마크·토리)이 **프로그램에서 직접**
답장을 남긴다. 루다(피클)가 대신 답하지 않는다.

같은 프로세스가 15초마다 Supabase `public.lab_deploy` 를 확인해 **최신 코드를 스스로 내려받아
교체·검증·재기동**한다(자동 배포 동기화). 이제 원격에서 PowerShell 을 길게 칠 필요가 없다.
직원 답장에 단계 표시(`[조사 완료]` 등)가 있으면 다음 직원에게 **한 단계씩 자동 릴레이**한다.

동작
  1. 새 대표 메시지를 읽는다 (마지막 처리 시각은 state.json에 저장 → 중복 응답 방지).
  2. 내용으로 담당 직원을 고른다 (이름 언급 우선, 유튜브 링크는 마크, 없으면 주제 키워드).
  3. 답장 직전에 **실시간 현황**(public.tasks·public.channel_counts·agents 상태·dev-status.json
     대기 순위)을 읽어 프롬프트에 넣는다 — "조회 불가/못 받았다" 답을 없앤다.
  4. 그 직원의 페르소나로 Gemini / Groq를 호출해 답장을 만든다 (실패하면 다른 제공자로 폴백).
     유튜브 링크는 마크가 Gemini에 영상(file_data file_uri)을 직접 넘겨 요약한다.
     단, 11자리 영상 ID가 `moa-to-ruda-brief.md`나 최근 기록에 이미 있으면 Gemini를 다시 부르지 않고
     "이미 [날짜]에 분석·정리된 영상입니다"와 그때 요약만 답하고 릴레이를 열지 않는다.
  5. public.messages에 sender_type='agent', sender_id=<직원> 로 INSERT 한다.
  6. 직원 상태(agents.status / status_note / last_seen_at)도 함께 갱신한다.
  7. 답장에 릴레이 표시가 있으면 다음 직원이 이어받아 답한다(최대 6단계, 메시지당 1회씩).
     `모아 [조사 완료] → 마크 [조사 검증 완료]/[조사 반려] → 로기 [조립 완료] →
      마크 [검수 통과]/[수정 요청] → 로기 [업로드 완료] → 모아 [홍보 완료]`
     유튜브 링크는 `마크 1차 분석 → 모아 적용안` **2단계에서 끝난다** — 모아가 채널·소싱 적용안을
     최종 정리해 사내 기록으로 남기는 것이 마지막이고, 그 뒤로는 어떤 단계 표시가 붙어도 이어받지 않는다.
     그 정리는 `D:\\LabStudio\\workspace\\moa-to-ruda-brief.md` 에 날짜·영상ID와 함께 누적된다(루다 참고용).
  8. 15초마다 `public.lab_deploy` 를 확인해 최신 파일을 자동 반영한다(해시 비교 → 구문 검증 →
     git commit·push → 필요하면 프로세스 재기동). 테이블이 없으면 조용히 넘어간다.
  9. 실시간 현황은 **그 직원 담당 건만** 요약해 넣는다(전체 100여 건 나열 없음).

실행
  python messenger_worker.py                 # 상시 (5초 폴링)
  python messenger_worker.py --once          # 한 번만 폴링
  python messenger_worker.py --once --dry-run    # 답장 문구만 보고 INSERT는 하지 않음
  python messenger_worker.py --once --message-id <uuid>   # 특정 글 하나만 (커서 무시)
  python messenger_worker.py --once --since 2026-12-17T12:00:00Z   # 이 시각 이후 글
  python messenger_worker.py --no-rogi        # 로기 자동개발 실행기 없이 (답장만)
  python messenger_worker.py --rogi-once      # --once 와 함께: 로기 지시 1건만 점검

설정 (.env — 코드에 비밀값을 넣지 않는다)
  SUPABASE_PAT        Supabase Management API 토큰 (scripts/api.py와 같은 방식)
  GEMINI_API_KEY      Google AI Studio 키
  GROQ_API_KEY        Groq 키 (없으면 Gemini만으로 동작)
  LAB_REF             Supabase 프로젝트 ref (기본 odqxvjmllpmpbqgrdeyv)
  WORKER_INTERVAL     폴링 주기(초, 기본 2)
  ROGI_INTERVAL       로기 자동개발 점검 주기(초, 기본 30 — rogi_runner.py)
  DEPLOY_SYNC_INTERVAL  자동 배포 확인 주기(초, 기본 15)
  WORKER_DEPLOY_SYNC 0 이면 자동 배포를 끈다(기본 켜짐)
  WORKER_TASK_NAME    작업 스케줄러 이름(기본 LabStudio_P1_MessengerWorker)
  WORKER_RESTART_TASK 재기동 도우미 작업 이름(기본 LabStudio_P1_WorkerRestart)

표준 라이브러리만 사용한다 (pythonw로 창 없이 실행 가능).
"""
# --------------------------------------------------------------------------
# 모듈 분리 안내 (2026-12-18)
#   mw_core.py        환경·상수·로그·DB(lit)·상태 파일
#   mw_config.py      AGENTS·공통 규칙·프롬프트 상수
#   mw_directive.py   담당 라우팅(pick_agent)·지시 판단·tasks 등록/완료
#   mw_gemini.py      Gemini/Groq 호출(텍스트·영상·조사 보고)
#   mw_youtube.py     유튜브 링크·이전 분석·모아 정리 누적
#   mw_messages.py    메신저 읽기/쓰기·worker_claims·직원 상태
#   mw_context.py     답장 직전 실시간 현황
#   mw_prompts.py     답장 프롬프트·모델 선택(generate/generate_mark)
#   mw_deploy.py      lab_deploy 검증·재기동 헬퍼
#   mw_sync.py        lab_deploy 자동 반영(sync_deploy_files)
#   mw_ops.py         lab_ops 원격 명령 큐·하트비트
#   mw_speaker_broadcast.py  피클 반복 방송 3종 이관(승인건 재실·날씨·출근 준비 — 스피커·Open-Meteo)
#   mw_relay.py       직원 릴레이 파이프라인
#   mw_broadcast.py   전 직원 호출 처리
#   mw_handle.py      대표 글 1건 처리(handle)
#   mw_tasks.py       모아·마크·그록 pending 지시 폴러
#   mw_task_report.py 지시 조사 보고서 생성·저장
#   이 파일은 슬림 엔트리포인트: CLI 파싱·폴링 루프(poll_once)·잠금·main()
#   rogi_runner.py / traffic_diagnostics.py 호환을 위해 DB·lit·load_env·
#   touch_agent·call_groq·call_gemini 를 여기서 그대로 re-export 한다.
# --------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback

from mw_core import (
    DB, DEFAULT_INTERVAL, DEFAULT_REF, DEFAULT_ROGI_INTERVAL, LOCK_PATH, PROCESSED_KEEP,
    load_env, lit, log, now_iso, parse_ts, read_state, write_state,
)
from mw_deploy import deploy_report
from mw_gemini import call_gemini, call_groq
from mw_handle import handle
from mw_messages import fetch_messages, fetch_one, touch_agent
from mw_ops import start_ops_loop, send_heartbeat
from mw_sync import sync_deploy_files
from mw_task_report import set_task_status_event  # 진단 스크립트 호환 re-export
from mw_tasks import run_pending_task_once, start_task_loop

__all__ = [
    "DB", "lit", "load_env", "log", "now_iso", "parse_ts", "touch_agent", "call_groq", "call_gemini",
    "set_task_status_event", "handle", "main",
]


# ---------------------------------------------------------------- 폴링 루프
def poll_once(db: DB, args, state: dict) -> int:
    if args.message_id:
        messages = fetch_one(db, args.message_id)
        for message in messages:
            message["_no_history"] = False
            handle(db, message, state, args.dry_run)
        return len(messages)

    since = args.since or state.get("cursor") or now_iso()
    messages = fetch_messages(db, since)
    processed = set(state.get("processed", []))
    handled = 0
    for message in messages:
        if message["id"] in processed:
            continue
        ok = handle(db, message, state, args.dry_run)
        if ok and not args.dry_run:
            processed.add(message["id"])
            state["processed"] = list(processed)[-PROCESSED_KEEP:]
            cursor = state.get("cursor") or since
            if parse_ts(message["created_at"]) > parse_ts(cursor):
                state["cursor"] = message["created_at"]
            state["last_poll"] = now_iso()
            write_state(state)
            handled += 1  # 성공한 글만 — 실패한 글은 다음 주기에 다시 시도(빠른 재시도 루프 방지)
    # 새 글이 없을 때도 살아 있음을 남긴다
    state["last_poll"] = now_iso()
    if not messages:
        if not state.get("cursor"):
            state["cursor"] = since
    write_state(state)
    return handled


def acquire_lock():
    if LOCK_PATH.exists():
        try:
            pid = int(LOCK_PATH.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if pid and pid != os.getpid() and _pid_alive(pid):
            raise SystemExit(f"이미 실행 중인 워커가 있습니다 (pid {pid})")
    LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, AttributeError, ValueError):
        return False


def release_lock():
    try:
        if LOCK_PATH.exists() and LOCK_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK_PATH.unlink()
    except OSError:
        pass


def stop_watchdog_loop(db) -> None:
    """로기 실행 중 지시가 보류·취소·반려됐는지 5초마다 확인해 자식 프로세스를 끝낸다."""
    while True:
        try:
            import rogi_runner
            rogi_runner.watchdog_tick(db)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"로기 중단 감시 오류: {str(error)[:160]}")
        time.sleep(float(os.environ.get("ROGI_WATCHDOG_S", "5") or 5))


def start_stop_watchdog(db):
    thread = threading.Thread(target=stop_watchdog_loop, args=(db,), name="rogi_stop_watchdog", daemon=True)
    thread.start()
    return thread


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="P1 사내 메신저 상시 워커")
    parser.add_argument("--once", action="store_true", help="한 번만 폴링하고 종료")
    parser.add_argument("--dry-run", action="store_true", help="답장을 INSERT 하지 않고 출력만")
    parser.add_argument("--message-id", default="", help="이 id의 대표 글 하나만 처리")
    parser.add_argument("--since", default="", help="이 시각(ISO) 이후 글부터 처리")
    parser.add_argument("--interval", type=int,
                        default=int(os.environ.get("WORKER_INTERVAL", DEFAULT_INTERVAL)))
    parser.add_argument("--no-rogi", action="store_true",
                        help="로기 자동개발 실행기(rogi_runner)를 붙이지 않는다")
    parser.add_argument("--rogi-interval", type=int,
                        default=int(os.environ.get("ROGI_INTERVAL", DEFAULT_ROGI_INTERVAL)),
                        help="로기 자동개발 점검 주기(초)")
    parser.add_argument("--rogi-once", action="store_true",
                        help="--once 와 함께 쓸 때 로기 지시 1건만 점검한다")
    parser.add_argument("--deploy-check", action="store_true",
                        help="public.lab_deploy 와 로컬 파일 해시만 비교하고 종료")
    parser.add_argument("--sync-deploy", action="store_true",
                        help="지금 한 번 자동 배포를 강제로 돌리고 종료")
    parser.add_argument("--traffic-check", action="store_true",
                        help="트래픽·클릭 집계 연동 점검 (traffic_diagnostics.py)")
    parser.add_argument("--task-once", action="store_true",
                        help="모아·마크·그록 pending 지시 1건을 동기로 조사·보고하고 종료")
    args = parser.parse_args()

    ref = os.environ.get("LAB_REF", DEFAULT_REF).strip()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")

    db = DB(ref, token)
    state = read_state()
    log("INFO", f"워커 시작 — ref={ref} interval={args.interval}s once={args.once} dry={args.dry_run} "
                f"cursor={state.get('cursor', '(없음=지금부터)')}")

    if args.deploy_check:
        print(json.dumps(deploy_report(db), ensure_ascii=False, indent=1))
        return
    if args.sync_deploy:
        state["deploy_checked_at"] = 0
        print("sync_deploy:", sync_deploy_files(db, state))
        return
    if args.traffic_check:
        try:
            import traffic_diagnostics
            report = traffic_diagnostics.run_diagnostics(
                type("Args", (), {"all": True, "infocreate": False, "channels": False,
                                  "coupang_ali": False, "sns": False, "output": str(traffic_diagnostics.REPORT_PATH)})()
            )
            print(json.dumps(report, ensure_ascii=False, indent=1))
        except Exception as error:
            log("ERROR", f"트래픽 점검 실패: {error}")
        return
    if args.task_once:
        print("task_once:", run_pending_task_once(db))
        return

    if args.once or args.dry_run:
        poll_once(db, args, state)
        if args.once and not args.dry_run:  # 백그라운드 릴레이가 끝나기 전에 프로세스가 종료되지 않게
            try:
                from mw_relay import wait_relays
                wait_relays(15)
            except Exception:
                pass
        if args.rogi_once and not args.dry_run and not args.no_rogi:
            try:
                import rogi_runner
                result = rogi_runner.check_once(db=db)
                log("INFO", f"로기 자동개발 점검 — {result}")
            except Exception as error:
                log("WARN", f"로기 자동개발 점검 실패: {error}")
        log("INFO", "한 번 실행 완료")
        return

    acquire_lock()
    if not args.no_rogi:  # 로기 자동개발 실행기를 같은 프로세스의 백그라운드 스레드로 붙인다
        try:
            import rogi_runner
            rogi_runner.start_loop(db, args.rogi_interval)
            log("INFO", f"로기 자동개발 실행기 연결 — {args.rogi_interval}s 간격")
        except Exception as error:
            log("WARN", f"로기 자동개발 실행기를 붙이지 못했습니다(답장은 계속): {error}")
        try:  # 🛑 로기 중단 감시 — 5초 주기
            start_stop_watchdog(db)
            log("INFO", f"로기 중단 감시 스레드 연결 — {os.environ.get('ROGI_WATCHDOG_S', '5')}s 간격")
        except Exception as error:
            log("WARN", f"로기 중단 감시 스레드를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # 🔊 구글 미니 스피커 로컬 볼륨 — 이 서버(집과 같은 Wi-Fi)가 pychromecast 로 실행한다(#829772e2 Step C)
        import mw_mini_speaker
        mw_mini_speaker.start_loop(db)
        log("INFO", f"구글 미니 스피커 워커 연결 — {mw_mini_speaker.POLL_INTERVAL:g}s 간격")
    except Exception as error:
        log("WARN", f"구글 미니 스피커 워커를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # 🔔 피클 반복 방송 3종 이관(SB) — 승인건 재실 방송 · 날씨 변화 · 출근 준비(스위치 SPEAKER_BROADCAST=1 일 때만 송출)
        import mw_speaker_broadcast
        mw_speaker_broadcast.start_loop(db)
        log("INFO", f"반복 방송 워커 연결 — {mw_speaker_broadcast.POLL_SECONDS:g}s 간격 · 스위치 {'ON' if mw_speaker_broadcast.switch_on() else 'OFF'}")
    except Exception as error:
        log("WARN", f"반복 방송 워커를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # 🛠️ 상시 자기정비 — 10분 주기
        import mw_selfheal
        mw_selfheal.start_loop(db)
        log("INFO", "자기정비(Self-Heal) 스레드 연결 — 10분 간격")
    except Exception as error:
        log("WARN", f"자기정비 스레드를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # 🗓️ 공통 루틴 러너 — schedule_plan/schedule_runs(스케줄 레지스트리)를 읽어 루틴을 실행·체크한다
        import mw_routines
        mw_routines.start_loop(db)
        log("INFO", f"공통 루틴 러너 연결 — {mw_routines.POLL_SECONDS}s 간격 · 재시도 {mw_routines.RETRY_MINUTES}분×{mw_routines.MAX_TRIES}")
    except Exception as error:
        log("WARN", f"공통 루틴 러너를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # ⚙️ lab_ops 원격 명령 큐 — 전용 스레드(메인 폴링을 막지 않는다, #56594)
        start_ops_loop(db)
        log("INFO", "lab_ops 명령 큐 연결 — 전용 스레드")
    except Exception as error:
        log("WARN", f"lab_ops 스레드를 붙이지 못했습니다(답장은 계속): {error}")
    try:  # 📋 모아·마크·그록 pending 지시 폴러 — 전용 스레드(5초)
        start_task_loop(db)
        log("INFO", "지시 폴러 연결 — 전용 스레드")
    except Exception as error:
        log("WARN", f"지시 폴러 스레드를 붙이지 못했습니다(답장은 계속): {error}")
    try:
        backoff = 0
        while True:
            try:
                handled = poll_once(db, args, state)
                backoff = 0
                if not args.once and not args.dry_run:
                    # lab_ops 실행·지시 폴러는 전용 스레드가 돌린다 — 메인 루프는 답장 폴링만 한다.
                    sync_deploy_files(db, state)
                    send_heartbeat(db, state)
            except Exception as error:
                backoff = min(backoff * 2 or 10, 120)
                log("ERROR", f"폴링 실패({backoff}s 뒤 재시도): {error}")
                log("ERROR", traceback.format_exc(limit=2))
                time.sleep(backoff)
                continue
            if handled:  # 새 글을 막 답했으면 바로 다음 폴링(연속 글 빠르게 처리)
                continue
            time.sleep(args.interval)
    except KeyboardInterrupt:
        log("INFO", "워커 종료(사용자 중단)")
    finally:
        release_lock()


if __name__ == "__main__":
    main()
