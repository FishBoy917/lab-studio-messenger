import io, subprocess, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
repo = r"D:\LabStudio\projects\lab-studio-messenger"
def g(*a):
    p = subprocess.run(["git", "-C", repo, *a], capture_output=True)
    print(" ".join(a[:2]), "rc", p.returncode)
    print(p.stdout.decode("utf-8","replace")[-800:])
    e = p.stderr.decode("utf-8","replace").strip()
    if e: print("ERR", e[-400:])
    return p.returncode
g("add", "--", "app.js")
g("-c", "user.name=Lab Studio Rogi", "-c", "user.email=fishboy917@gmail.com",
  "commit", "-m", "rogi(agy): [P3] 오늘 현황 숫자 클릭 목록 글자색·닫기 버튼 (task #507ea1be)")
g("push", "origin", "HEAD:main")
g("log", "--oneline", "-1")
g("status", "--porcelain")
