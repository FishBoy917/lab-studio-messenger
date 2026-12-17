import io, sys
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
p = Path(r"D:\LabStudio\projects\lab-studio-messenger\worker\rogi.log")
txt = p.read_bytes().decode("utf-8", "replace")
print("\n".join(txt.splitlines()[-45:]))
