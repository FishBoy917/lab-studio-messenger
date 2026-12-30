# -*- coding: utf-8 -*-
"""selfcheck_sl_format.py — 눈깜빡 쇼츠(S)·롱폼(L) 구분 표시 자체 점검 (2026-12-24 · SL-1~SL-17).

DB·네트워크·Node 없음 — 파일 정적 검사 + 표시 변환 기대표만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 1) SL-1 SQL
sqlp = ROOT / "sql" / "2026-12-24_add_format_columns.sql"
sql = sqlp.read_text(encoding="utf-8") if sqlp.exists() else ""
check("sql file exists", sqlp.exists())
check("sql mp4_reviews format 기본 shorts",
      "alter table public.mp4_reviews" in sql and "add column if not exists format text not null default 'shorts'" in sql)
check("sql video_ledger format", "alter table public.video_ledger" in sql
      and "add column if not exists format text not null default 'shorts'" in sql)
check("sql check shorts/longform", sql.count("check (format in ('shorts', 'longform'))") == 2)
check("sql 멱등(if not exists)", sql.count("if not exists") >= 2)
check("sql comment 2개", "comment on column public.mp4_reviews.format" in sql
      and "comment on column public.video_ledger.format" in sql)

# ---------------------------------------------------------------- 2) SL-2 mp4-review.js
mj = read("js/mp4-review.js")
check("mp4 기본값 shorts 판정", "function fmtTag(r) { return (r && r.format === 'longform') ? 'L' : 'S'; }" in mj)
check("mp4 fmtBadge (S)/(L)", "function fmtBadge(r)" in mj and "(' + t + ')</span>" in mj and "(t === 'L' ? '롱폼' : '쇼츠')" in mj)
check("mp4 헤더 배지 호출", "esc(channelName(r)) + fmtBadge(r) + '</span>'" in mj)
check("mp4 longformInfo 클립·챕터", "function longformInfo(r)" in mj
      and "m.clips.length" in mj and "m.chapters.length" in mj and "🧩 클립 " in mj and "📑 챕터 " in mj)
check("mp4 longformInfo 롱폼만", "if (fmtTag(r) !== 'L') return '';" in mj)
check("mp4 정보줄에 longformInfo", "+     longformInfo(r)\n" in mj)
check("mp4 목록 select 는 MP4_LIST_COLS(format 포함 · meta·mark_result 제외)", ".from('mp4_reviews')\n      .select(MP4_LIST_COLS)" in mj and "promo_task_id,format'" in mj and ".select('*')" not in mj)
check("mp4 기존 헤더 채널명 유지", "'<span class=\"mp4-ch\">' + esc(channelName(r)) + fmtBadge(r)" in mj)

# ---------------------------------------------------------------- 3) SL-3 traffic.js
tr = read("js/traffic.js")
check("traffic (S)/(L) 배지", 'k.textContent = v.kind === "shorts" ? "(S)" : "(L)";' in tr)
check("traffic 툴팁 쇼츠/롱폼 유지", '(v.kind === "shorts" ? "쇼츠" : "롱폼")' in tr)
check("traffic 집계 쇼츠(S)·롱폼(L) — 2026-12-31 CD1: 롱폼 0 은 숨김 · 합계 표기",
      "if (shortsN > 0) parts.push(`쇼츠(S) ${shortsN}`);" in tr
      and "if (longN > 0) parts.push(`롱폼(L) ${longN}`);" in tr
      and 'l.textContent = parts.length ? `${parts.join(" · ")} 합계` : `영상 ${vids.length}편 합계`;' in tr)
check("traffic 기존 단어 배지 잔존 없음", 'k.textContent = v.kind === "shorts" ? "쇼츠"' not in tr)

# ---------------------------------------------------------------- 4) SL-4 week.js
wk = read("js/week.js")
check("week fmtMap 상태", "fmtMap: new Map()," in wk)
check("week format 조회", ".select('id,status,format')" in wk)
check("week detail review id 수집", "const id1 = d0.mp4_review_id ? String(d0.mp4_review_id) : '';" in wk)
check("week FMT_CATEGORIES", "const FMT_CATEGORIES = new Set(['제작', '긴급제작', '홍보', '업로드']);" in wk)
check("week slotFmtTag 기본 shorts", "fmt === 'longform' ? 'L' : 'S'" in wk)
check("week slotFmtTag 채널 영상 슬롯만", "if (!(d.channel || d.role === 'promo' || d.role === 'mp4_pending')) return '';" in wk)
check("week withFmtTag 홍보 꼬리 앞", "if (/\\(홍보\\)$/.test(title)) return title.replace(/\\(홍보\\)$/, '(' + tag + ')(홍보)');" in wk)
check("week slotTitleText", "function slotTitleText(it)" in wk and "return withFmtTag(s, slotFmtTag(it));" in wk)
check("week 셀 제목 slotTitleText 사용", "esc(slotTitleText(it)) + '</span></div>'" in wk)
check("C-3 week 드로어 제목 원문 title 사용", "'<div class=\"wk-d-title\">' + esc(it.row.title) + '</div>'" in wk)
check("week 셀 shortTitle 직접 사용 잔존 0", "esc(shortTitle(it.row.title))" not in wk)
check("week tabs import v=23", "import { setTab } from './tabs.js?v=23';" in wk)

# 표시 변환 기대표 (JS 헬퍼와 같은 규칙을 파이썬으로 재현해 확인)
def _short_title(t):
    s = str(t or "").strip()
    if not re.search(r"\((?:홍보|\d+차|검증)\)$", s):
        s = re.sub(r"\s*\([^)]*\)\s*$", "", s).strip()
    return (s[:25] + "…") if len(s) > 26 else s


def _with_fmt(title, tag):
    if not tag:
        return title
    if re.search(r"\(홍보\)$", title):
        return re.sub(r"\(홍보\)$", "(" + tag + ")(홍보)", title)
    return title + "(" + tag + ")"


CASE_TABLE = [
    ("눈깜빡", "S", "눈깜빡(S)"),
    ("눈깜빡", "L", "눈깜빡(L)"),
    ("눈깜빡(홍보)", "S", "눈깜빡(S)(홍보)"),
    ("눈깜빡(홍보)", "L", "눈깜빡(L)(홍보)"),
    ("눈깜빡", "", "눈깜빡"),
    ("벡터", "S", "벡터(S)"),
]
for raw, tag, want in CASE_TABLE:
    got = _with_fmt(_short_title(raw), tag)
    check(f"표기 {raw!r}+{tag!r} → {want!r}", got == want, got)
check("표기 홍보 꼬리 보존", _short_title("눈깜빡(홍보)") == "눈깜빡(홍보)")
check("표기 검증 꼬리 보존 — 이슈(검증)", _short_title("이슈(검증)") == "이슈(검증)")

# ---------------------------------------------------------------- 5) SL-5~SL-15 캐시 버프
def imports_of(name):
    out = []
    pat = re.compile(r"\./" + re.escape(name) + r"\?v=(\d+)")
    for p in sorted((ROOT / "js").glob("*.js")):
        for m in pat.finditer(p.read_text(encoding="utf-8")):
            out.append((p.name, int(m.group(1))))
    return out


tabs_refs = imports_of("tabs.js")
check("tabs.js importers 5곳 모두 v=23", len(tabs_refs) == 5 and all(v == 23 for _, v in tabs_refs), str(tabs_refs))
data_refs = imports_of("data.js")
check("data.js importers 6곳 모두 v=70", len(data_refs) == 6 and all(v == 70 for _, v in data_refs), str(data_refs))
traffic_refs = imports_of("traffic.js")
check("traffic.js importers 3곳 모두 v=9", len(traffic_refs) == 3 and all(v == 9 for _, v in traffic_refs), str(traffic_refs))
check("mp4-review.js importer tabs.js v=19", "from './mp4-review.js?v=19'" in read("js/tabs.js"))
check("progress.js importer tabs.js v=3", "from './progress.js?v=3'" in read("js/tabs.js"))
check("week.js importer schedule-bridge.js v=26", "from './week.js?v=26'" in read("js/schedule-bridge.js"))
check("schedule-bridge.js importer main.js v=22", "import './schedule-bridge.js?v=22';" in read("js/main.js"))
check("auth.js importer main.js v=4", "import './auth.js?v=4';" in read("js/main.js"))
check("index.html main.js v=91", './js/main.js?v=91' in read("index.html"))
alljs = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "js").glob("*.js")))
check("구버전 잔존 0 (data v64)", "data.js?v=64" not in alljs)
check("구버전 잔존 0 (traffic v1/v2/v3/v4/v5)", "traffic.js?v=1'" not in alljs and 'traffic.js?v=1"' not in alljs
      and "traffic.js?v=2" not in alljs and "traffic.js?v=3" not in alljs and "traffic.js?v=4" not in alljs
      and "traffic.js?v=5" not in alljs and "traffic.js?v=6" not in alljs and "traffic.js?v=7" not in alljs
      and "traffic.js?v=8" not in alljs)
check("구버전 잔존 0 (mp4-review v13)", "mp4-review.js?v=13" not in alljs)
check("구버전 잔존 0 (tabs v11/v12/v13)", "tabs.js?v=11" not in alljs and "tabs.js?v=12" not in alljs and "tabs.js?v=13" not in alljs)
check("구버전 잔존 0 (week v15~v25)", all(("week.js?v=" + str(v)) not in alljs for v in (15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25)))
check("구버전 잔존 0 (schedule-bridge v13~v21)", all(("schedule-bridge.js?v=" + str(v)) not in alljs for v in (13, 14, 15, 16, 17, 18, 19, 20, 21)))
check("구버전 잔존 0 (main v68~v90)", all(("main.js?v=" + str(v)) not in read("index.html") for v in range(68, 91)))
check("구버전 잔존 0 (mp4-review v14)", "mp4-review.js?v=14" not in alljs)
check("구버전 잔존 0 (data v65/v66/v67/v68/v69)", "data.js?v=65" not in alljs and "data.js?v=66" not in alljs
      and "data.js?v=67" not in alljs and "data.js?v=68" not in alljs and "data.js?v=69" not in alljs)
check("구버전 잔존 0 (tabs v14/v15/v16/v17/v18/v19/v20/v21)", "tabs.js?v=14" not in alljs and "tabs.js?v=15" not in alljs and "tabs.js?v=16" not in alljs and "tabs.js?v=17" not in alljs and "tabs.js?v=18" not in alljs and "tabs.js?v=19" not in alljs and "tabs.js?v=20" not in alljs and "tabs.js?v=21" not in alljs and "tabs.js?v=22" not in alljs)
check("구버전 잔존 0 (mp4-review v15/v16/v17/v18)", "mp4-review.js?v=15" not in alljs and "mp4-review.js?v=16" not in alljs and "mp4-review.js?v=17" not in alljs and "mp4-review.js?v=18" not in alljs)
check("구버전 잔존 0 (main v71/v72/v73/v74/v75/v76/v77/v78)", "main.js?v=71" not in read("index.html") and "main.js?v=72" not in read("index.html")
      and "main.js?v=73" not in read("index.html") and "main.js?v=74" not in read("index.html") and "main.js?v=75" not in read("index.html")
      and "main.js?v=76" not in read("index.html") and "main.js?v=77" not in read("index.html") and "main.js?v=78" not in read("index.html"))
check("구버전 잔존 0 (auth v1/v2/v3)", "auth.js?v=1" not in alljs and "auth.js?v=2" not in alljs and "auth.js?v=3" not in alljs)

# ---------------------------------------------------------------- 6) SL-16 mp4_wait_slot 캐시 단언
mws = read("worker/selfcheck_mp4_wait_slot.py")
check("mp4_wait_slot 단언 26/22/91", './week.js?v=26' in mws and './schedule-bridge.js?v=22' in mws and './js/main.js?v=91' in mws)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
