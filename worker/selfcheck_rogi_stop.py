import os
import sys
import json
import tempfile
import pathlib
import inspect
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rogi_runner as rr

class FakeDB:
    def __init__(self, reply=None):
        self.reply = reply or []
        self.sqls = []
    
    def q(self, sql):
        self.sqls.append(sql)
        return self.reply

def check(name, ok, detail=""):
    if not ok:
        print(f"FAIL - {name}" + (f" — {detail}" if detail else ""))
        sys.exit(1)

def main():
    # 1) STOP_STATUSES check
    check("STOP_STATUSES contains on_hold/rejected",
          "on_hold" in rr.STOP_STATUSES and "rejected" in rr.STOP_STATUSES)

    # 2) stopped_or_none with on_hold
    db = FakeDB(reply=[{"status": "on_hold"}])
    tid = "00000000-0000-0000-0000-000000000001"
    result = rr.stopped_or_none(db, tid)
    check("stopped_or_none returns on_hold", result == "on_hold")
    check("aborted event recorded", 
          any("aborted" in sql and "task_status_on_hold" in sql for sql in db.sqls))

    # 3) stopped_or_none with in_progress
    db = FakeDB(reply=[{"status": "in_progress"}])
    result = rr.stopped_or_none(db, tid)
    check("stopped_or_none returns None for in_progress", result is None)

    # 4) watchdog_tick clears procs file
    orig_procs_path = rr.procs_path
    try:
        temp_dir = Path(tempfile.mkdtemp())
        rr.procs_path = lambda: temp_dir / "rogi_procs.json"
        
        tid = "00000000-0000-0000-0000-000000000002"
        with open(rr.procs_path(), "w", encoding="utf-8") as f:
            json.dump({"task_id": tid, "pids": [999999], "at": "2026-12-20T00:00:00Z"}, f)
        
        db = FakeDB(reply=[{"status": "rejected"}])
        rr.watchdog_tick(db)
        check("watchdog_tick clears procs file", not rr.procs_path().exists())
        check("watchdog records rejected status",
              any("task_status_rejected" in sql for sql in db.sqls))
    finally:
        rr.procs_path = orig_procs_path

    # 5) Guard checks in key functions
    funcs = [
        rr.run_task, 
        rr.try_free_cli_chain,
        rr.finish_cli_changes,
        rr.run_api_patch
    ]
    for func in funcs:
        src = inspect.getsource(func)
        check(f"{func.__name__} has stopped_or_none guard", 
              "stopped_or_none" in src)

    # 6) _ACTIVE init and _run_tree cleanup
    rr._ACTIVE = {"task_id": "", "pids": []}
    rc, _, _, _ = rr._run_tree([sys.executable, "-c", "print(1)"], os.getcwd(), 30)
    check("_run_tree succeeds", rc == 0)
    check("_ACTIVE pids cleaned up", rr._ACTIVE["pids"] == [])

    print("SELFCHECK OK 6/6")

if __name__ == "__main__":
    main()
