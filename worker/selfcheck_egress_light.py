# -*- coding: utf-8 -*-
"""selfcheck_egress_light.py — Supabase Egress 절감(조회 경량화 3곳 + 자동 새로고침 스로틀) 자체 점검 (2026-12-25 · EG).

배경: 2026-12-25 감사에서 무료 플랜 Egress 11.526 GB / 5 GB(231%) 초과 원인의 97.6% 가
      관제실 브라우저의 큰 JSON 반복 조회였다(새로고침 1회 약 2.1 MB · #mp4 결재 탭 15초 폴링 285 KB).
      화면 동작은 그대로 두고 조회만 가볍게 바꿨는지 — 다시 무거워지지 않았는지 — 를 파일 읽기만으로 검사한다.

검사
  1) tasks 목록(refreshAll) 300행에서 description 제외 · 개발현황 탭 열 때만 dev.js 가 지연 조회
  2) traffic_snapshots 목록은 id,captured_at 60행만 · payload 는 최신 1건 + 비교 기준 1건만 지연 조회
  3) #mp4 결재 목록에서 meta · mark_result 제외 · 지금 필터에 보일 카드만 id 묶음 1회로 지연 조회
  4) 자동 새로고침 30초 스로틀 · 백그라운드 탭(document.hidden) 폴링 중단 · 다시 보이면 1회 갱신
  5) 캐시 버전 일관성(data 66 · tabs 15 · dev 2 · notify 3 · mp4-review 16 · main 72)

DB·네트워크 없음 — 파일 읽기만. 통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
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


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


data = rd("js/data.js")
dev = rd("js/dev.js")
mp4 = rd("js/mp4-review.js")
notify = rd("js/notify.js")
main = rd("js/main.js")
allsj = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "js").glob("*.js")))

# ---------------------------------------------------------------- 1) tasks 목록 description 제외
check("data.js tasks 목록 select 에 description 없음",
      'supabase.from("tasks").select("id,title,status,assignee,created_at,updated_at")' in data
      and '"id,title,description,status,assignee,created_at,updated_at"' not in data)
check("data.js tasks 목록 300행 유지", '.order("updated_at", { ascending: false }).limit(300)' in data)
check("dev.js description 지연 조회 — DEV_DESC 캐시 · select(\"id,description\") · in(\"id\", need)",
      'const DEV_DESC = new Map();' in dev
      and 'supabase.from("tasks").select("id,description").in("id", need)' in dev)
check("dev.js 는 개발현황 탭이 보일 때만 조회", 'if (state.tab === "dev") {' in dev)
check("dev.js 목적은 캐시에서 읽고 t.description 잔존 0",
      'devFirstLine(DEV_DESC.get(t.id) ?? "")' in dev and "devFirstLine(t.description)" not in dev)

# ---------------------------------------------------------------- 2) traffic payload 지연 조회
check("data.js traffic 목록은 id,captured_at 만 · 60행",
      '.select("id,captured_at")' in data and '.select("id,captured_at,day_kst,source,note,payload")' not in data
      and '.order("captured_at", { ascending: false }).limit(60)' in data)
check("data.js traffic payload 는 최신 + 비교 기준 1~2건만 (.in(\"id\", needIds))",
      '.from("traffic_snapshots").select("id,payload").in("id", needIds)' in data)
check("data.js 비교 기준(pickBaseRow)을 captured_at 만으로 먼저 고름",
      "import { pickBaseRow, renderChannelCounts } from './traffic-util.js?v=3';" in data
      and "const base = snapRow ? pickBaseRow(list, snapRow) : null;" in data)
check("data.js 비교 기준이 사라졌을 때만 실패 처리(trafficOk) — 실패하면 이전 목록 유지",
      "let trafficOk = true;" in data and "if (trafficOk) {" in data and "state.trafficList = list;" in data)
check("traffic 화면은 rows[0] 을 그리고 trafficSelected 를 쓰는 UI 가 없다",
      "const snap = rows[0] || state.traffic;" in rd("js/traffic.js")
      and sorted(q.name for q in (ROOT / "js").glob("*.js") if "trafficSelected" in q.read_text(encoding="utf-8")) == ["core.js", "data.js"]
      and "trafficSelected" not in rd("index.html"))
check("data.js 보여 줄 행 = list[0] (traffic.js 와 같은 행) — trafficSelected 로 payload 행을 고르지 않는다",
      "const snapRow = list[0] || null;" in data and "list.find((r) => r.id === state.trafficSelected)" not in data)
check("visibilitychange 는 방금 새로 읽었으면(5초) 건너뛴다",
      "if (Date.now() - lastAutoRefreshAt < 5000) return;" in data)
check("traffic-util.js pickBaseRow 는 기존 그대로(id·captured_at 만 사용)",
      "export function pickBaseRow(rows, selected) {" in rd("js/traffic-util.js")
      and "kstInfo(row.captured_at)" in rd("js/traffic-util.js"))

# ---------------------------------------------------------------- 3) #mp4 결재 목록 경량화
check("mp4-review.js 목록은 select('*') 가 아니라 MP4_LIST_COLS",
      "const MP4_LIST_COLS = " in mp4 and ".select(MP4_LIST_COLS)" in mp4 and ".select('*')" not in mp4)
_m = re.search(r"const MP4_LIST_COLS = '([^']*)'\s*\n\s*\+ '([^']*)'\s*\n\s*\+ '([^']*)';", mp4)
_cols = (_m.group(1) + _m.group(2) + _m.group(3)).split(",") if _m else []
check("MP4_LIST_COLS 에 meta · mark_result 없음", bool(_cols) and "meta" not in _cols and "mark_result" not in _cols,
      str(_cols[:6]))
need_cols = ["id", "created_at", "channel", "channel_name", "title", "file_path", "video_url", "thumb_url",
             "duration_sec", "size_bytes", "status", "reviewed_by", "reviewed_at", "mark_overall", "mark_summary",
             "slot_key", "run_date", "source", "revision_round", "parent_id", "revision_note", "upload_status",
             "upload_url", "uploaded_at", "promo_task_id", "format"]
_missing = [c for c in need_cols if c not in _cols]
check("MP4_LIST_COLS 에 카드가 쓰는 컬럼 26개 모두 있음", bool(_cols) and not _missing, str(_missing))
check("상세(meta·mark_result)는 지금 필터에 보일 카드만 id 묶음 1회로 조회",
      "supabase.from('mp4_reviews').select('id,meta,mark_result').in('id', ids)" in mp4
      and "const ids = rowsForFilter(list).map((r) => r.id);" in mp4)
check("rowsForFilter 를 loadMp4 · paint 가 같이 쓴다(필터 규칙 한 곳)",
      mp4.count("rowsForFilter(") >= 3 and "const rows = rowsForFilter(state.rows);" in mp4)
check("#mp4 필터를 바꾸면 loadMp4() 로 그 필터 카드의 상세도 다시 읽는다(같은 필터면 paint 만)",
      "const next = btn.dataset.mp4Filter || 'all';\n      if (state.filter === next) { paint(); return; }\n      state.filter = next;\n      loadMp4();" in mp4)

# ---------------------------------------------------------------- 4) 자동 새로고침 스로틀 · 백그라운드 중단
check("data.js 자동 새로고침 최소 간격 30초", "const AUTO_REFRESH_GAP_MS = 30000;" in data)
check("data.js scheduleRefresh — document.hidden 이면 건너뛴다(2곳)",
      "export function scheduleRefresh() {\n  if (document.hidden) return;" in data
      and "  state.refreshTimer = setTimeout(() => {\n    if (document.hidden) return;\n    refreshAll();\n  }, wait);" in data)
check("data.js refreshAll 시작에 기준 시각 기록",
      "  const seq = ++state.seq;\n  lastAutoRefreshAt = Date.now();" in data)
check("data.js visibilitychange — 다시 보이면 1회 새로 읽는다",
      'document.addEventListener("visibilitychange", () => {' in data
      and "if (document.hidden || !state.session) return;" in data)
check("mp4-review.js 15초 폴링은 백그라운드 탭에서 건너뛴다",
      "if (!pane || pane.classList.contains('hidden')) return;\n    if (document.hidden) return;" in mp4)
check("notify.js checkMessages · checkMp4 백그라운드 탭에서 건너뛴다",
      "async function checkMessages(){if(!state.session||msgBusy||document.hidden)return;" in notify
      and "async function checkMp4(){if(!state.session||mp4Busy||document.hidden)return;" in notify)
check("main.js 1분 확인도 백그라운드 탭에서 건너뛴다",
      'setInterval(() => {\n  if (document.hidden) return;' in main)

# ---------------------------------------------------------------- 5) 캐시 버전 일관성
def importers(name):
    pat = re.compile(r"\./" + re.escape(name) + r"\?v=(\d+)")
    return sorted((p.name, int(m.group(1))) for p in (ROOT / "js").glob("*.js") for m in pat.finditer(p.read_text(encoding="utf-8")))


_d = importers("data.js")
check("data.js importers 6곳 모두 v=70", len(_d) == 6 and all(v == 70 for _, v in _d), str(_d))
_t = importers("tabs.js")
check("tabs.js importers 5곳 모두 v=23", len(_t) == 5 and all(v == 23 for _, v in _t), str(_t))
_dv = importers("dev.js")
check("dev.js importers 3곳 모두 v=2", len(_dv) == 3 and all(v == 2 for _, v in _dv), str(_dv))
_n = importers("notify.js")
check("notify.js importers 2곳 모두 v=3", len(_n) == 2 and all(v == 3 for _, v in _n), str(_n))
check("tabs.js mp4-review.js?v=19 import", "from './mp4-review.js?v=19'" in rd("js/tabs.js"))
check("index.html main.js?v=79", './js/main.js?v=79' in rd("index.html"))
check("구버전 잔존 0 (data v65/v66/v67/v68 · tabs v14/v15/v16/v17/v18/v19/v20/v21 · mp4-review v15/v16/v17/v18)",
      "data.js?v=65" not in allsj and "data.js?v=66" not in allsj and "data.js?v=67" not in allsj and "data.js?v=68" not in allsj
      and "tabs.js?v=14" not in allsj
      and "tabs.js?v=15" not in allsj and "tabs.js?v=16" not in allsj and "tabs.js?v=17" not in allsj
      and "tabs.js?v=18" not in allsj and "tabs.js?v=19" not in allsj and "tabs.js?v=20" not in allsj and "tabs.js?v=21" not in allsj
      and "mp4-review.js?v=15" not in allsj and "mp4-review.js?v=16" not in allsj and "mp4-review.js?v=17" not in allsj
      and "mp4-review.js?v=18" not in allsj)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
