# -*- coding: utf-8 -*-
"""selfcheck_aider_slim.py — rogi_runner aider 경량 경로(컨텍스트 축소·짧은 지침·가드) 자체점검. DB·네트워크 없음."""
import inspect, os, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

H = Path(__file__).resolve().parent
td = Path(tempfile.mkdtemp())
os.environ["ROGI_LOG"] = str(td / "l")
os.environ["WORKER_STATE_DIR"] = str(td / "st")
sys.path.insert(0, str(H))
import rogi_runner as R  # noqa: E402

F, N = [], 0


def ck(ok):
    global N
    N += 1
    if not ok:
        F.append(N)


# 1) 짧은 지침 상한
long_inst = "\n".join("줄 %d %s" % (i, "가" * 40) for i in range(300))
p = R.aider_slim_prompt(long_inst, "제목", "lab-studio-messenger")
ck(len(p) <= R.AIDER_SLIM_PROMPT_CHARS + 1000 and p.count("\n") <= 215)
ck("원문이 길어 앞부분만" in p and "--read 참조 파일은 읽기 전용" in p and "git 명령 금지" in p)
ck("줄 0 " in p and "줄 299 " not in p)
short = R.aider_slim_prompt("한 줄 지시", "제목", "repo")
ck("원문이 길어" not in short and "한 줄 지시" in short and "repo" in short)

# 2) 파일 계획
repo = td / "repo"


def wf(rel, n):
    fp = repo / rel
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text("x" * n, encoding="utf-8")


wf("worker/a.py", 1000); wf("worker/b.py", 1000); wf("worker/c.py", 1000); wf("worker/d.py", 1000)
wf("index.html", 500); wf("js/main.js", 500); wf("js/core.js", 500)
files = ["worker/a.py", "worker/b.py", "worker/c.py", "worker/d.py", "index.html", "js/main.js", "js/core.js"]
pl = R.aider_slim_plan(repo, files, "", files)
ck(pl["ok"] and pl["editable"] == ["worker/a.py"] and pl["read"] == ["worker/b.py", "worker/c.py"] and pl["bytes"] == 3000)
ui = R.aider_slim_plan(repo, ["index.html", "worker/a.py", "worker/b.py", "js/main.js"], "", files)
ck(ui["ok"] and ui["editable"] == ["index.html"] and ui["read"] == ["js/main.js", "js/core.js"])
py = R.aider_slim_plan(repo, ["worker/a.py", "index.html", "worker/nope.py", "worker/b.py", "js/main.js"], "worker/a.py 지시", files)
ck(py["ok"] and py["read"] == ["worker/b.py"])  # 비-UI: UI 입구·없는 파일은 참조에서 빠진다
(repo / "worker/big.py").write_text("가" * 116334, encoding="utf-8")  # 349,002 bytes — a.py(1,000) 와 합치면 350,000 상한 초과 → 참조는 건너뛴다
bp = R.aider_slim_plan(repo, ["worker/a.py", "worker/big.py", "worker/b.py"], "", files)
ck(bp["ok"] and bp["read"] == ["worker/b.py"] and bp["bytes"] < R.AIDER_SLIM_CONTEXT_BYTES)
(repo / "worker/huge.py").write_text("가" * 116667, encoding="utf-8")  # 350,001 bytes — bytes 기준으로 건너뛴다
hg = R.aider_slim_plan(repo, ["worker/huge.py"], "", files)
ck(hg["ok"] is False and "컨텍스트 과다" in hg["note"])
(repo / "worker/prod.py").write_text("가" * 68300, encoding="utf-8")  # 204,900 bytes — 200KB 넘는 운영 파일(mw_a1_producer 204,809 bytes)도 350,000 상한 안이면 통과
pg = R.aider_slim_plan(repo, ["worker/prod.py"], "", files)
ck(pg["ok"] and pg["read"] == [] and pg["bytes"] == 204900)
nf = R.aider_slim_plan(repo, ["worker/new.py", "worker/nope.py"], "", files + ["worker/new.py"])
ck(nf["ok"] and nf["bytes"] == 0 and nf["read"] == [])  # 신규 파일 대상(없음)은 0 bytes 로 통과

# 3) 타임아웃 상한
os.environ.pop("ROGI_AIDER_SLIM_TIMEOUT", None)
ck(R.aider_slim_timeout(1100) == 420 and R.aider_slim_timeout(300) == 300)
os.environ["ROGI_AIDER_SLIM_TIMEOUT"] = "60"
ck(R.aider_slim_timeout(1100) == 60)
os.environ["ROGI_AIDER_SLIM_TIMEOUT"] = "abc"
ck(R.aider_slim_timeout(1100) == 420)
os.environ.pop("ROGI_AIDER_SLIM_TIMEOUT", None)

# 4) 인자·킬스위치
av = R.aider_argv("a.exe", "m", "msg", ["t.py"], ["r1.py", "r2.py"], True)
ck(av[-7:] == ["--map-tokens", "0", "--read", "r1.py", "--read", "r2.py", "t.py"])
old = R.aider_argv("a.exe", "m", "msg", ["t.py", "r1.py"], [], False)
ck(old[-3:] == ["msg", "t.py", "r1.py"] and "--map-tokens" not in old and "--read" not in old)
os.environ["ROGI_AIDER_SLIM"] = "0"
ck(R.aider_slim_on() is False)
os.environ.pop("ROGI_AIDER_SLIM", None)
ck(R.aider_slim_on() is True)

# 5) 쿨다운 — 600초 전 실패는 300초에선 풀리고 1,800초에선 막힌다
ago = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat().replace("+00:00", "Z")
st = {"freelance_failed": {"t1": ago}}
ck(R._recently_failed_freelance(st, "t1", 300) is False
   and R._recently_failed_freelance(st, "t1", R.AIDER_SLIM_FAIL_COOLDOWN) is True)
ck("AIDER_SLIM_FAIL_COOLDOWN" in inspect.getsource(R.run_task)
   and "AIDER_SLIM_FAIL_COOLDOWN" in inspect.getsource(R.schedule_newfile_retry))


# 6) 신규 파일 재시도 간격
class DB:
    def q(self, sql):
        return []


task = {"id": "t0000001", "title": "t"}


def wait_of():
    st2 = {}
    R.schedule_newfile_retry(DB(), task, "cody", "lab-studio-messenger", st2, "worker/x.py", "사유")
    na = st2["newfile_retry"][task["id"]]["next_at"]
    return (datetime.fromisoformat(na.replace("Z", "+00:00")) - datetime.now(timezone.utc)).total_seconds()


ck(1750 < wait_of() <= 1805)
os.environ["ROGI_AIDER_SLIM"] = "0"
ck(250 < wait_of() <= 305)
os.environ.pop("ROGI_AIDER_SLIM", None)

# 7) _run_aider_once 배선
calls = []
orig = R._run_tree


def fake_tree(argv, cwd, timeout, env=None):
    calls.append((argv, timeout))
    return 0, b"", b"", ""


R._run_tree = fake_tree
try:
    os.environ["ROGI_FREELANCE_TIMEOUT"] = "1100"
    r1 = R._run_aider_once(repo, "repo", "- **[대상 파일]** worker/a.py\nworker/b.py 와 맞춰 고쳐줘", "제목", "cody", "a.exe", "k", "m")
    av2, tmo = calls[-1]
    ck(r1["note"].startswith("변경 0건") and tmo == 420)
    ck("--map-tokens" in av2 and av2[-1] == "worker/a.py" and av2[av2.index("--read") + 1] == "worker/b.py")
    ck(len(av2[av2.index("--message") + 1]) < 1500)
    r2 = R._run_aider_once(repo, "repo", "- **[대상 파일]** worker/huge.py\n고쳐줘", "제목", "cody", "a.exe", "k", "m")
    ck("컨텍스트 과다" in r2["note"] and len(calls) == 1)
finally:
    R._run_tree = orig
    os.environ.pop("ROGI_FREELANCE_TIMEOUT", None)

print("SELFCHECK %s %d/%d" % ("OK" if not F else "FAIL", N - len(F), N))
sys.exit(1 if F else 0)
