# -*- coding: utf-8 -*-
"""selfcheck_exact_patch.py — rogi_runner ⚡Fast Path(exact-patch·신규 파일 전문) 자체점검. DB·네트워크 없음."""
import inspect, json, os, sys, tempfile
from pathlib import Path

H = Path(__file__).resolve().parent
td = Path(tempfile.mkdtemp())
os.environ["ROGI_LOG"] = str(td / "l")
os.environ["WORKER_STATE_DIR"] = str(td / "st")
sys.path.insert(0, str(H))
import rogi_runner as R  # noqa: E402

F = []
ck = lambda ok: ok or F.append(1)
BKD = H / "state" / "fastpath_backup"


def dp(rel, pairs):
    s = f"- **[대상 파일]** {rel}\n"
    for i, (a, b) in enumerate(pairs, 1):
        s += f"[찾기 {i}]\n```python\n{a}\n```\n[바꾸기 {i}]\n```python\n{b}\n```\n"
    return s


class DB:
    def __init__(self):
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        return [{"status": "in_progress"}] if "where id" in sql else []


def mkrepo(name, rel, text, origin=True):
    """임시 git 저장소(+ bare origin) 1개 — init→commit→(push origin HEAD:main)."""
    base = td / name
    (base / "repo" / rel).parent.mkdir(parents=True)
    repo = base / "repo"
    (repo / rel).write_text(text, encoding="utf-8")
    R.git(repo, "init", "-q")
    R.git(repo, "config", "user.email", "t@t")
    R.git(repo, "config", "user.name", "t")
    if origin:
        R.git(base, "init", "--bare", "-q", "origin.git")
        R.git(repo, "remote", "add", "origin", str(base / "origin.git"))
        R.git(repo, "add", ".")
        R.git(repo, "commit", "-qm", "init")
        R.git(repo, "push", "-q", "origin", "HEAD:main")
    else:
        R.git(repo, "add", ".")
        R.git(repo, "commit", "-qm", "init")
    return repo


SRC = "import os\n\n\ndef a():\n    return 1\n"
a = td / "a"
(a / "worker").mkdir(parents=True)
(a / "worker" / "mw_x.py").write_text(SRC, encoding="utf-8")
hint = lambda d, repo=a: R.target_file_hint(d, repo, R.list_repo_files(repo))
d = dp("worker/mw_x.py", [("import os", "import os\nimport re"), ("    return 1", "    return 2")])
p = R.fastpath_plan(d, a, hint(d))
ck(p.get("ok") and p["mode"] == "patch" and R.fp_apply(SRC, p) == "import os\nimport re\n\n\ndef a():\n    return 2\n")
for dd in (dp("worker/mw_x.py", [("nope", "x")]), dp("worker/mw_x.py", [("e", "E")]),
           dp("worker/mw_x.py", [("    return 1", "    return 2"), ("    return 1", "    x")])):
    pp = R.fastpath_plan(dd, a, hint(dd))
    try:
        R.fp_apply(SRC, pp); ok = 0
    except ValueError: ok = 1
    ck(bool(pp.get("ok")) and ok)
ch = dp("worker/mw_x.py", [("    return 1", "    return 2"), ("    return 2", "    return 3")])
ck(R.fp_apply(SRC, R.fastpath_plan(ch, a, hint(ch))).endswith("    return 3\n"))
b2 = dp("worker/mw_x.py", [("nope", "x")])
db0 = DB()
ck(R.run_exact_patch(db0, {"id": "t0000001", "description": b2}, "rogi", a, "a", b2, "t", {}) is None
   and (a / "worker/mw_x.py").read_text(encoding="utf-8") == SRC and not db0.sqls)
nd = "- **[대상 파일]** worker/nm.py\n[새 파일 전체 내용]\n```python\ndef f():\n    return 1\n```\n"
np_ = R.fastpath_plan(nd, a, hint(nd))
ck(np_.get("ok") and np_["mode"] == "new" and R.fp_apply("", np_) == "def f():\n    return 1\n")
(a / "worker/nm.py").write_text("x = 1\n", encoding="utf-8")
ck(not R.fastpath_plan(nd, a, {"rel": "worker/nm.py", "kind": "new"}).get("ok")
   and not any(R.fastpath_plan(d, a, {"rel": r, "kind": "existing"}).get("ok") for r in (".env", "../evil.py", "worker/.env")))
# 펜스: 4개 백틱 블록이면 내용 속 ``` 줄이 절단되지 않고 보존 · 설명용 코드블록 안의 가짜 마커는 무시
inner = 'x = 0\ns = """\n```\n"""\ny = 2'
fc = f"- **[대상 파일]** worker/mw_x.py\n\n설명:\n```text\n[찾기 9]\n```\n\n[찾기 1]\n````python\nx = 0\n````\n[바꾸기 1]\n````python\n{inner}\n````\n"
fp_ = R.fastpath_plan(fc, a, hint(fc))
ck(fp_.get("ok") and len(fp_["pairs"]) == 1 and R.fp_apply("x = 0\n", fp_) == inner + "\n")
# 성공 경로(임시 git + bare origin): 쓰기 → py_compile → commit → push → review · 백업 삭제
okr = mkrepo("ok", "worker/mw_x.py", SRC)
dok = dp("worker/mw_x.py", [("import os", "import os\nimport re"), ("    return 1", "    return 2")])
dbo = DB()
st = {}
res = R.run_exact_patch(dbo, {"id": "t0000011", "description": dok}, "rogi", okr, "okr", dok, "t", st)
ck(res == "review" and (okr / "worker/mw_x.py").read_text(encoding="utf-8").endswith("    return 2\n")
   and "return 2" in R.git(td / "ok" / "origin.git", "show", "main:worker/mw_x.py")[1]
   and st.get("last_fastpath", {}).get("mode") == "patch" and "검수대기" in " ".join(dbo.sqls)
   and not list(BKD.glob("t0000011_*.bak")))
# 커밋·푸시 실패(origin 없음): push 실패 → reset --hard → 원복 + on_hold
fr = mkrepo("fail", "worker/mw_y.py", SRC, origin=False)
df = dp("worker/mw_y.py", [("    return 1", "    return 2")])
dbf = DB()
resf = R.run_exact_patch(dbf, {"id": "t0000012", "description": df}, "rogi", fr, "fr", df, "t", {})
ck(resf == "on_hold" and (fr / "worker/mw_y.py").read_text(encoding="utf-8") == SRC
   and len(R.git(fr, "rev-list", "HEAD")[1].split()) == 1 and "fastpath_commit_failed" in " ".join(dbf.sqls))
# 커밋 뒤 예외: 커밋·푸시 완료 뒤 기록 단계 오류 → 작업트리 원복 금지(커밋 유지) + on_hold(post_commit_error)
pr = mkrepo("post", "worker/mw_z.py", SRC)
dpz = dp("worker/mw_z.py", [("    return 1", "    return 3")])
dbp = DB()
orig_touch = R.touch_agent
def boom(*_a, **_k):
    raise RuntimeError("boom")
R.touch_agent = boom
try:
    resp = R.run_exact_patch(dbp, {"id": "t0000013", "description": dpz}, "rogi", pr, "pr", dpz, "t", {})
finally:
    R.touch_agent = orig_touch
ck(resp == "on_hold" and "return 3" in (pr / "worker/mw_z.py").read_text(encoding="utf-8")
   and len(R.git(pr, "rev-list", "HEAD")[1].split()) == 2 and "fastpath_post_commit_error" in " ".join(dbp.sqls))
# 절단 가드: 250줄 → 60줄 치환 → truncation_guard 원복 + on_hold
big = "".join(f"v{i} = {i}\n" for i in range(250))
tr = mkrepo("trunc", "worker/big.py", big)
dt = dp("worker/big.py", [("\n".join(f"v{i} = {i}" for i in range(10, 201)), "v10 = 10")])
dbt = DB()
rest = R.run_exact_patch(dbt, {"id": "t0000014", "description": dt}, "rogi", tr, "tr", dt, "t", {})
ck(rest == "on_hold" and (tr / "worker/big.py").read_text(encoding="utf-8") == big and "truncation_guard" in " ".join(dbt.sqls))
# 구문 검증 실패 롤백 + on_hold
(a / "worker/bad.py").write_text("def a():\n    return 1\n", encoding="utf-8")
bd = dp("worker/bad.py", [("    return 1", "    return (")])
dbb = DB()
resb = R.run_exact_patch(dbb, {"id": "t0000015", "description": bd}, "rogi", a, "a", bd, "t", {})
ck(resb == "on_hold" and (a / "worker/bad.py").read_text(encoding="utf-8") == "def a():\n    return 1\n"
   and "fastpath_verify_failed" in " ".join(dbb.sqls))
# 배선(run_task: aider 앞) · 킬스위치
rt = inspect.getsource(R.run_task)
ck("run_exact_patch" in rt and rt.find("run_exact_patch") < rt.find("run_aider_freelance"))
os.environ["ROGI_FASTPATH"] = "0"
ck(not R.fastpath_plan(d, a, hint(d)).get("ok"))
print(f"SELFCHECK {'OK' if not F else 'FAIL'} {16 - len(F)}/16")
if F:
    print(" -", F)
    sys.exit(1)
