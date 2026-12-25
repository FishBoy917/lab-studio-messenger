# -*- coding: utf-8 -*-
"""selfcheck_progress_tab.py — 관제실 「진행현황」 탭(9단계 진행 배지 · 실시간 갱신) 자체 점검 (2026-12-25 PG)

DB·네트워크·외부패키지 없이 `python selfcheck_progress_tab.py` 로 실행한다.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
try:  # Windows(cp1252) 콘솔·subprocess 캡처에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

checks = []


def read(rel: str) -> str:
    p = ROOT / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)[:200]))


idx = read("index.html")
tabs = read("js/tabs.js")
auth = read("js/auth.js")
main_js = read("js/main.js")
gems_js = read("js/gems.js")
week_js = read("js/week.js")
notify_js = read("js/notify.js")
js = read("js/progress.js")
css = read("css/styles.css")
sql = read("sql/2026-12-25_0930_pipeline_progress.sql")

# ---------------------------------------------------------------- 1) index.html
check("index.html 진행현황 탭 버튼 존재", 'id="tab-btn-progress"' in idx and 'data-tab="progress"' in idx)
check("index.html 탭 버튼 라벨 📋 진행현황", '<button id="tab-btn-progress" class="tab" type="button" role="tab" aria-selected="false" data-tab="progress">📋 진행현황' in idx)
check("index.html 진행현황 탭 버튼이 MP4 결재 바로 뒤", idx.find('id="tab-btn-mp4"') < idx.find('id="tab-btn-progress"') < idx.find('id="tab-btn-iot"'))
check("index.html 진행현황 섹션 tab-progress tabpane hidden", '<section id="tab-progress" class="tabpane hidden">' in idx)
check("index.html 진행현황 화면 요소 6종",
      all(x in idx for x in ('id="pg-meta"', 'id="pg-live"', 'id="pg-refresh"', 'id="pg-summary"', 'id="pg-legend"', 'id="pg-list"')))
check("index.html 배지 탭 카운터 span", 'id="tab-progress-badge"' in idx)
check("index.html 배지 뜻 5종(완료·진행 중·대기·막힘·수동)",
      all(('</i> ' + x + '<') in idx for x in ('완료', '진행 중', '대기', '막힘', '수동')))
check("index.html 비쇼핑 6단계 안내 문구", '제휴 링크·자체 허브·인포크를 건너뛰어요' in idx)
check("index.html styles.css?v=17 (버프)", 'css/styles.css?v=17' in idx)
check("index.html 9단계 진행 배지 배지 표기", '9단계 진행 배지' in idx)
check("index.html main.js?v=73 (버프)", './js/main.js?v=73' in idx)
check("index.html 바닥 고지 — 출고 전 캐비넷 대기 상품 미표시", '출고 전 캐비넷 대기 상품은 아직 표시되지 않고' in idx)
check("index.html 바닥 고지 — 최근 24건 밖으로 밀리면 빠짐", '최근 24건 밖으로 밀리면 빠져요' in idx)
check("index.html 바닥 고지 — 배지 신선도(탭을 열 때 갱신)", '막힘 배지 ⛔N은 진행현황 탭을 열 때 갱신돼요' in idx)

# ---------------------------------------------------------------- 2) tabs.js
check("tabs.js progress 모듈 import", "import { renderProgress } from './progress.js?v=1';" in tabs)
check("tabs.js TABS 에 progress (mp4 뒤)", '"mp4", "progress",' in tabs)
check("tabs.js tab-progress hidden 토글", '$("tab-progress")?.classList.toggle("hidden", state.tab !== "progress");' in tabs)
check("tabs.js progress 탭에서 renderProgress() 호출", 'if (state.tab === "progress") renderProgress();' in tabs)
check("tabs.js 기존 탭 순서 보존(office·traffic·week·mp4)", '"office", "traffic", "week", "mp4"' in tabs)
check("tabs.js importers 5곳 모두 v=16 (최종 캐시 1:1)",
      "import { setTab } from './tabs.js?v=16';" in auth and "import { setTab } from './tabs.js?v=16';" in gems_js
      and "import { setTab } from './tabs.js?v=16';" in week_js and "import './tabs.js?v=16';" in main_js
      and "from'./tabs.js?v=16'" in notify_js)
check("main.js auth.js?v=2 (auth.js 내용 변경 버프)", "import './auth.js?v=2';" in main_js)
check("구버전 잔존 0 (tabs v15 · auth v1 · main v72)",
      "tabs.js?v=15" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "auth.js?v=1" not in main_js and "main.js?v=72" not in idx)
check("기존 selfcheck 3종 버프 단언 갱신(16 · 73)",
      'tabs.js importers 5곳 모두 v=16' in read("worker/selfcheck_sl_format.py")
      and './js/main.js?v=73' in read("worker/selfcheck_sl_format.py")
      and './js/main.js?v=73' in read("worker/selfcheck_mp4_wait_slot.py")
      and './js/main.js?v=73' in read("worker/selfcheck_week_pair_no.py")
      and 'tabs.js importers 5곳 모두 v=16' in read("worker/selfcheck_egress_light.py"))

# ---------------------------------------------------------------- 3) progress.js
check("progress.js RPC 이름", "supabase.rpc('get_pipeline_progress'" in js and "p_limit: LIMIT" in js)
check("progress.js RPC 외 테이블 직접 조회 없음", ".from(" not in js and "select(" not in js)
check("progress.js LIMIT 24 · POLL 30초 · 최소 간격 5초 · 묶음 0.7초",
      "const LIMIT = 24;" in js and "const POLL_MS = 30000;" in js and "const MIN_GAP_MS = 5000;" in js and "const DEBOUNCE_MS = 700;" in js)
check("progress.js Realtime 구독 두 표(pipeline_tracking·mp4_reviews)",
      "table: 'pipeline_tracking'" in js and "table: 'mp4_reviews'" in js and "supabase.channel('progress-tab')" in js)
check("progress.js 백그라운드 탭(document.hidden) 조회 차단", "if (document.hidden) { pg.dirty = true; return; }" in js
      and "if (!paneVisible() || document.hidden) return;" in js)
check("progress.js visibilitychange 1회 보충 갱신", "document.addEventListener('visibilitychange'" in js)
check("progress.js 탭이 보일 때만 조회(paneVisible)", "function paneVisible()" in js and "$('tab-progress')" in js)
check("progress.js data.js(refreshAll) 무관 — 독립 조회", "data.js" not in js and "refreshAll" not in js)

# 9단계 순서 — DEFS 를 순서대로
m = re.search(r"const STEP_DEFS = \[(.*?)\];", js, re.S)
defs_txt = m.group(1) if m else ""
labels = re.findall(r"label: '([^']+)'", defs_txt)
check("9단계 라벨 순서", labels == ['소싱', '입/출고', 'MP4 생성·검수', '제휴 링크', '유튜브 업로드', '공개', '홍보', '자체 허브', '인포크'], labels)
keys = re.findall(r"key: '([^']+)'", defs_txt)
check("9단계 키 9종", keys == ['sourcing', 'inout', 'mp4', 'affiliate', 'upload', 'publish', 'promo', 'hub', 'inpock'], keys)
shoponly = re.findall(r"shopOnly: (true|false)", defs_txt)
check("비쇼핑 4채널은 4·8·9(제휴 링크·자체 허브·인포크) 생략", shoponly == ['false', 'false', 'false', 'true', 'false', 'false', 'false', 'true', 'true'], shoponly)
check("단계 필터 — shopOnly 는 쇼핑 2채널에만", "STEP_DEFS.filter((d) => !d.shopOnly || shop)" in js and "SHOP_CHANNELS = new Set(['comma', 'commafinds'])" in js)
check("배지 상태 라벨 5종", "const STATE_LABEL = { done: '완료', doing: '진행 중', wait: '대기', blocked: '막힘', manual: '수동' };" in js)
check("배지 5종 아이콘 정의", "const STATE_ICON = { done: '✓', doing: '⏳', wait: '·', blocked: '⛔', manual: '✋' };" in js)
check("막힘·수동 판정 규칙 — 업로드 실패/건너뜀", "it.upload_status === 'failed'" in js and "it.upload_status === 'skipped'" in js)
check("제휴 링크 — 승인 뒤 발급 / 쿠팡 수동 / 업로드 뒤 없으면 막힘",
      "대표님 승인 뒤 업로드 직전에 발급해요" in js and "쿠팡 링크는 직접 발급해 넣어요" in js and "제휴 링크 없이 올라갔어요" in js)
check("공개 — 예약 시각 전이면 진행 중 · 지나면 완료", "공개 예정 " in js and "공개됐어요" in js)
check("홍보 — 고정댓글+SNS 묶음 · 비쇼핑은 고정댓글만", "function stepPromo(it)" in js and "function stepPromoDirect(it)" in js
      and "function snsAgg(" in js and "function pinFromTracking(" in js)
check("SNS 결정 코드를 쉬운 말로(내부 코드 노출 0)", "SNS_DECISION_KO" in js and "AI 검수에서 건너뜀" in js and "중복이라 건너뜀" in js)
check("인포크 — 지금은 수동", "인포크 등록은 지금 직접 해요" in js and "state: 'manual'" in js)
check("소싱·입출고 — 쇼핑 캐비넷 / 비쇼핑 대본·소재", "it.cabinet" in js and "it.cab_used_at" in js and "it.has_script" in js)
check("MP4 생성·검수 — 승인 대기/승인/보류/수정/폐기", all(x in js for x in ("'pending'", "'approved'", "'hold'", "'revision'", "'discarded'")))
check("필터 칩 6종", "key: 'all'" in js and "key: 'shop'" in js and "key: 'news'" in js and "key: 'doing'" in js
      and "key: 'blocked'" in js and "key: 'done'" in js)
check("단계 클릭 → 근거·사유 펼침(data-pg-step · aria-expanded)", "data-pg-step=" in js and "aria-expanded=" in js and "pg-detail" in js)
check("필터 칩 접근성 aria-pressed", "aria-pressed=" in js)
check("배지 탭 카운터 갱신(tab-progress-badge)", "tab-progress-badge" in js)
check("불러오기 실패 문구(쉬운 말)", "진행현황을 불러오지 못했어요. 잠시 뒤 새로고침해 주세요." in js)
check("빈 목록 문구", "진행현황에 표시할 콘텐츠가 없어요." in js)
check("무료·0원·확인 필요 같은 금지 문구 없음", all(x not in js for x in ("무료", "0원", "확인 필요")))
check("실시간 연결 상태 표시", "🟢 실시간 연결" in js and "🟡 30초 자동 갱신" in js)
check("새로고침 버튼 즉시 조회(lastLoad=0)", "pg.lastLoad = 0; loadProgress();" in js)
check("computeSteps·renderProgress·loadProgress 내보내기", "export function computeSteps(" in js and "export function renderProgress(" in js and "export async function loadProgress(" in js)
check("progress.js KST 고정 표기(Asia/Seoul 고정 +9)", "9 * 3600 * 1000" in js)
check("progress.js 배지 title 신선도 문구", "진행현황 탭을 열 때 갱신 · 마지막 조회 기준" in js)
check("auth.js 로그아웃 시 진행현황 구독 정리", "    stopNotify();\n    window.pipelineProgress?.stop?.();\n" in auth)
check("progress.js stopProgress — 구독 해제·목록 비움·재구독 가능",
      "export function stopProgress()" in js and "supabase.removeChannel(pg.chan)" in js
      and "window.pipelineProgress = { render: renderProgress, reload: () => { pg.lastLoad = 0; return loadProgress(); }, stop: stopProgress, state: pg };" in js)

# ---------------------------------------------------------------- 4) CSS
check("styles.css 진행현황 스타일 블록", ".pg-card {" in css and ".pg-steps {" in css and ".pg-detail {" in css)
check("styles.css 단계 배지 5상태 색", all((".pg-step.st-" + k) in css for k in ('done', 'doing', 'wait', 'blocked', 'manual')))
check("styles.css 3D 버튼(양각 box-shadow · 누름 :active)", ".pg-step {" in css and ".pg-step:active" in css and ".pg-chip:active:not(:disabled)" in css and "box-shadow: 0 2px 0" in css)
check("styles.css 다크 모드 변형", '[data-theme="dark"] .pg-step.st-done' in css and '[data-theme="dark"] .pg-chip:not(.on)' in css)
check("styles.css 선택 눌림(.pg-step.open)", ".pg-step.open" in css)

# ---------------------------------------------------------------- 5) SQL
check("SQL 파일 — get_pipeline_progress 함수", "create or replace function public.get_pipeline_progress(p_limit int default 24)" in sql)
check("SQL — security invoker · search_path = public", "security invoker" in sql and "set search_path = public" in sql)
check("SQL — authenticated 실행 권한 · anon/public 회수", "grant execute on function public.get_pipeline_progress(int) to authenticated;" in sql
      and "revoke all on function public.get_pipeline_progress(int) from public, anon;" in sql)
check("SQL — Realtime 발행에 pipeline_tracking·mp4_reviews 추가(멱등)",
      "array['pipeline_tracking', 'mp4_reviews']" in sql and "pg_publication_tables" in sql and "alter publication supabase_realtime add table public.%I" in sql)
check("SQL — 폐기(discarded) 제외 · 최근 N건 1~60 제한", "where r.status <> 'discarded'" in sql
      and "limit greatest(1, least(coalesce(p_limit, 24), 60))" in sql)
check("SQL — pipeline_tracking 은 보여 줄 행만 join", "where t.mp4_review_id in (select id from base)" in sql)
check("SQL — meta 전체를 내보내지 않는다(필요 키만)", "coalesce(r.meta->>'publish_at', '')" in sql and "'meta', b." not in sql and "r.meta," not in sql)
check("SQL — pinned_pending 안전 캐스팅", "in ('true', 't', '1', 'yes')" in sql)
check("SQL — topic 은 문자열일 때만", "jsonb_typeof(r.meta->'topic') = 'string'" in sql)
check("SQL — 되돌리기·확인 주석", "되돌리기:" in sql and "실행 뒤 확인" in sql)
check("SQL — SHP-18 뒤 실행 안내", "pipeline_tracking.sql" in sql and "반영 뒤 1회 실행" in sql)
check("SQL — 실행 뒤 확인 3항목(발행 목록 · authenticated 응답 · anon 거부)",
      "실행 뒤 확인(완료 조건 3가지" in sql and "(3) anon 은 거부되는가" in sql and "401/403" in sql)
check("SQL — p_limit null 이어도 coalesce(…, 24) 뒤 1~60 · created_at desc 정렬 주석",
      "coalesce(p_limit, 24)" in sql and "order by r.created_at desc" in sql and "정렬은 created_at desc" in sql)

# ---------------------------------------------------------------- 출력
bad = [c for c in checks if not c[1]]
if bad:
    print("FAIL (%d건 / %d)" % (len(bad), len(checks)))
    for name, _ok, detail in bad:
        print(" -", name + ((" — " + detail) if detail else ""))
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(checks), len(checks)))
sys.exit(0)
