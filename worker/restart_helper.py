#!/usr/bin/env python3
"""작업 스케줄러 재기동 도우미 — 메신저 워커 작업을 내렸다가 다시 올린다.

자동 배포(`messenger_worker.sync_deploy_files`)가 새 코드를 반영한 뒤 이 도우미를 깨우면,
도우미는 **별도 작업 인스턴스**로 떠서 메인 워커를 내리고(/End) 다시 올린다(/Run).

왜 도우미를 따로 두나
  작업 스케줄러는 작업이 끝날 때 그 작업이 만든 자식 프로세스까지 함께 정리한다.
  그래서 워커가 자기 자신을 `Popen(["schtasks","/Run",...])` 으로 다시 띄우면
  방금 만든 프로세스가 같이 죽어 버린다. 도우미를 별도 작업으로 등록해 두면
  메인 작업을 내려도 도우미는 살아 있어서 다시 올릴 수 있다.

실행 (작업 스케줄러가 부른다)
  pythonw restart_helper.py
설정
  WORKER_TASK_NAME  다시 올릴 작업 이름(기본 LabStudio_P1_MessengerWorker)
"""
from __future__ import annotations

import os
import subprocess
import time

TASK = os.environ.get("WORKER_TASK_NAME", "LabStudio_P1_MessengerWorker")
# 2026-12-26 CNW-4: schtasks 호출에 콘솔 창이 뜨지 않게 한다(mw_core 와 같은 규칙 · 단독 스크립트라 자체 정의)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def proc_flags() -> dict:
    return {"creationflags": CREATE_NO_WINDOW} if CREATE_NO_WINDOW else {}


def run(*args: str) -> int:
    try:
        return subprocess.run(["schtasks", *args], capture_output=True, timeout=60,
                              **proc_flags()).returncode  # 2026-12-26 CNW-4: 숨은 콘솔 창 방지
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"schtasks 실패: {error}", flush=True)
        return 1


def main() -> None:
    time.sleep(3)  # 워커가 스스로 종료할 시간을 준다
    print(f"재기동 대상: {TASK}", flush=True)
    print(f"종료 → {run('/End', '/TN', TASK)}", flush=True)
    time.sleep(3)
    print(f"시작 → {run('/Run', '/TN', TASK)}", flush=True)


if __name__ == "__main__":
    main()
# lab_deploy sync marker 2026-12-21: lab_ops thread recovery restart
# lab_deploy sync marker 2026-12-21 b: worker restart 2 (rogi loop check)
