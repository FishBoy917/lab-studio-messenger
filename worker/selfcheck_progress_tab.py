# -*- coding: utf-8 -*-
"""selfcheck_progress_tab.py — 관제실 「진행현황」 탭(8단계 진행 배지 · 실시간 갱신) 자체 점검 (2026-12-25 PG · IP 8단계)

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
check("index.html 탭 버튼 라벨 📋 진행현황(숨김 플래그)", '<button id="tab-btn-progress" class="tab" type="button" role="tab" aria-selected="false" data-tab="progress" hidden data-feature="progress">📋 진행현황' in idx)
check("index.html 진행현황 탭 버튼이 MP4 결재 바로 뒤", idx.find('id="tab-btn-mp4"') < idx.find('id="tab-btn-progress"') < idx.find('id="tab-btn-iot"'))
check("index.html 진행현황 섹션 tab-progress tabpane hidden", '<section id="tab-progress" class="tabpane hidden">' in idx)
check("index.html 진행현황 화면 요소 7종(pg-date 포함)",
      all(x in idx for x in ('id="pg-date"', 'id="pg-meta"', 'id="pg-live"', 'id="pg-refresh"', 'id="pg-summary"', 'id="pg-legend"', 'id="pg-list"')))
check("index.html 일자 기준 필터 자리(pg-date)가 상태 필터(pg-summary) 위",
      idx.find('id="pg-date"') > 0 and idx.find('id="pg-date"') < idx.find('id="pg-summary"')
      and 'id="pg-date" class="pg-date" role="group" aria-label="일자 기준 필터"' in idx)
check("index.html 배지 탭 카운터 span", 'id="tab-progress-badge"' in idx)
check("index.html 배지 뜻 5종(완료·진행 중·대기·막힘·수동)",
      all(('</i> ' + x + '<') in idx for x in ('완료', '진행 중', '대기', '막힘', '수동')))
check("index.html 쇼핑 2채널 한정 안내 문구", '쇼핑 2채널(쉼표의자리·쉼표 직구템)만 보여 주고 뉴스·기타 4채널은 표시하지 않아요' in idx)
check("index.html 일자 기준 안내 문구 — 예정 시각 포함", '일자 기준은 기본이 오늘이고' in idx and '오늘(KST 00:00~23:59)' in idx and '「최근 3일」·「최근 24건」으로 넓혀 볼 수 있어요' in idx and '예정 시각' in idx)
check("index.html 바닥 고지 — 쇼핑 2채널의 최근 24건만 조회", '쇼핑 2채널(쉼표의자리·쉼표 직구템)의 최근 24건(폐기 제외)만 조회합니다' in idx)
check("index.html styles.css?v=20 (버프)", 'css/styles.css?v=20' in idx)
check("index.html 8단계 진행 배지 배지 표기", '8단계 진행 배지' in idx)
check("index.html main.js?v=79 (버프)", './js/main.js?v=79' in idx)
check("index.html 바닥 고지 — 출고 전 캐비넷 대기 상품 미표시", '출고 전 캐비넷 대기 상품은 아직 표시되지 않고' in idx)
check("index.html 바닥 고지 — 최근 24건 밖으로 밀리면 빠짐", '최근 24건 밖으로 밀리면 빠져요' in idx)
check("index.html 바닥 고지 — 배지 신선도(탭을 열 때 갱신)", '막힘 배지 ⛔N은 진행현황 탭을 열 때 갱신돼요' in idx)

# ---------------------------------------------------------------- 2) tabs.js
check("tabs.js progress 모듈 import v=3 (progress.js 내용 변경 버프)", "import { renderProgress } from './progress.js?v=3';" in tabs)
check("tabs.js TABS progress 조건부(숨김 플래그 · mp4 뒤)", '"mp4", ...(TAB_FLAGS.progress ? ["progress"] : []),' in tabs and 'progress: false' in tabs)
check("tabs.js tab-progress hidden 토글", '$("tab-progress")?.classList.toggle("hidden", state.tab !== "progress");' in tabs)
check("tabs.js progress 탭에서 renderProgress() 호출", 'if (state.tab === "progress") renderProgress();' in tabs)
check("tabs.js 기존 탭 순서 보존(office·traffic·flyer·week·mp4 — 2026-12-30 전단지 탭 추가)", '"office", "traffic", "flyer", "week", "mp4"' in tabs)
check("tabs.js importers 5곳 모두 v=23 (최종 캐시 1:1)",
      "import { setTab } from './tabs.js?v=23';" in auth and "import { setTab } from './tabs.js?v=23';" in gems_js
      and "import { setTab } from './tabs.js?v=23';" in week_js and "import './tabs.js?v=23';" in main_js
      and "from'./tabs.js?v=23'" in notify_js)
check("main.js auth.js?v=4 (auth.js 내용 변경 버프)", "import './auth.js?v=4';" in main_js)
check("구버전 잔존 0 (tabs v15/v16/v17/v18/v19/v20/v21 · auth v1/v2/v3 · main v72/v73/v74/v75/v76/v77/v78)",
      "tabs.js?v=15" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=16" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=17" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=18" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=19" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=20" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "tabs.js?v=21" not in (auth + main_js + gems_js + week_js + notify_js + tabs)
      and "auth.js?v=1" not in main_js and "auth.js?v=2" not in main_js and "auth.js?v=3" not in main_js
      and "main.js?v=72" not in idx and "main.js?v=73" not in idx and "main.js?v=74" not in idx and "main.js?v=75" not in idx and "main.js?v=76" not in idx and "main.js?v=77" not in idx and "main.js?v=78" not in idx)
check("기존 selfcheck 5종 버프 단언 갱신(22 · 79)",
      'tabs.js importers 5곳 모두 v=23' in read("worker/selfcheck_sl_format.py")
      and './js/main.js?v=79' in read("worker/selfcheck_sl_format.py")
      and './js/main.js?v=79' in read("worker/selfcheck_mp4_wait_slot.py")
      and './js/main.js?v=79' in read("worker/selfcheck_week_pair_no.py")
      and 'tabs.js importers 5곳 모두 v=23' in read("worker/selfcheck_egress_light.py"))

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

# 일자 기준 필터 (2026-12-25 PH) — 오늘(기본) · 최근 3일 · 최근 24건
_dm = re.search(r"const DATE_FILTERS = \[(.*?)\];", js, re.S)
_dtxt = _dm.group(1) if _dm else ""
check("일자 기준 필터 3단 — 오늘 · 최근 3일 · 최근 24건 순서",
      bool(_dm) and re.findall(r"key: '([^']+)'", _dtxt) == ['today', 'd3', 'r24']
      and re.findall(r"label: '([^']+)'", _dtxt) == ['오늘', '최근 3일', '최근 24건'], _dtxt[:120])
check("일자 기준 기본값 오늘(dateFilter: 'today') · 로그아웃 시 되돌림", "dateFilter: 'today'" in js and "pg.dateFilter = 'today';" in js)
check("KST 하루 경계 계산(DAY_MS · KST_OFF_MS +9 · kstDayStartMs)",
      "const DAY_MS = 24 * 3600 * 1000;" in js and "const KST_OFF_MS = 9 * 3600 * 1000;" in js
      and "function kstDayStartMs(ms)" in js and "Math.floor((ms + KST_OFF_MS) / DAY_MS) * DAY_MS - KST_OFF_MS" in js)
check("오늘 활동 시각 소스 — 생성·승인·업로드·공개·고정댓글·캐비넷 출고 + 단계 기록(at·due)",
      "function activityTimes(it)" in js
      and all(x in js for x in ("add(it.created_at)", "add(it.reviewed_at)", "add(it.uploaded_at)",
                                "add(it.publish_at)", "add(it.pinned_at)", "add(it.pinned_due_at)", "add(it.cab_used_at)",
                                "add(tr.at)", "add(tr.due)")))
check("기간 판정 — 오늘은 KST 00:00~23:59 · 최근 3일은 오늘·어제·그제 · 최근 24건은 거르지 않음",
      "export function passesDate(it, key, nowMs)" in js and "if (key === 'r24') return true;" in js
      and "const from = key === 'today' ? day0 : day0 - 2 * DAY_MS;" in js and "const to = day0 + DAY_MS;" in js
      and "times.some((t) => t >= from && t < to)" in js)
check("progress.js passesDate·activityTimes 내보내기", "export function passesDate(" in js and "export function activityTimes(" in js)
check("일자 기준 단추 3D 칩(pg-date-btn · aria-pressed) + 클릭 시 다시 그림(data-pg-date)",
      "function paintDate(all, nowMs)" in js and 'class="pg-chip pg-date-btn' in js and "data-pg-date=" in js
      and "aria-pressed=" in js and "e.target.closest('[data-pg-date]')" in js and "pg.dateFilter = k;" in js)
check("일자 필터 적용 — 날짜로 거른 부분집합으로 상태 칩·목록을 그리고 일자 단추 숫자는 전체 기준",
      "const inDate = all.filter((row) => passesDate(row.it, pg.dateFilter, nowMs));" in js
      and "paintDate(all, nowMs);" in js and "paintSummary(inDate);" in js and "paintList(inDate, all.length);" in js
      and "function dateCount(all, key, nowMs)" in js)
check("빈 목록 안내 — 오늘/최근 3일 필터에 걸린 것이 없을 때 더 넓혀 보라는 문구",
      "오늘 활동한 쇼핑 콘텐츠가 없어요. 「최근 3일」이나 「최근 24건」을 눌러 더 볼 수 있어요." in js
      and "최근 3일 동안 활동한 쇼핑 콘텐츠가 없어요. 「최근 24건」을 눌러 더 볼 수 있어요." in js)

# 쇼핑 2채널 한정 (2026-12-25 PH) — 비쇼핑 4채널은 조회·표시하지 않는다
check("쇼핑 2채널 한정 — RPC 응답도 paint 도 SHOP_CHANNELS(comma·commafinds)만 남긴다",
      "payload.items.filter((it) => it && SHOP_CHANNELS.has(it.channel))" in js
      and "(pg.items || []).filter((it) => it && SHOP_CHANNELS.has(it.channel))" in js)
check("상태 필터 4종(전체·진행 중·막힘·완료) — 쇼핑만 보여 주므로 채널 칩('쇼핑 2채널'·'뉴스·기타 4채널') 없음",
      "key: 'all'" in js and "key: 'doing'" in js and "key: 'blocked'" in js and "key: 'done'" in js
      and "key: 'shop'" not in js and "key: 'news'" not in js and "뉴스·기타 4채널" not in js)
check("탭 배지 ⛔N 은 일자 필터와 무관하게 쇼핑 전체 기준",
      "const b = all.filter((x) => x.sum.blocked > 0).length;" in js and "일자 필터와 무관하게 쇼핑 전체 기준" in js)

# 8단계 순서 — DEFS 를 순서대로
m = re.search(r"const STEP_DEFS = \[(.*?)\];", js, re.S)
defs_txt = m.group(1) if m else ""
labels = re.findall(r"label: '([^']+)'", defs_txt)
check("8단계 라벨 순서", labels == ['소싱', '입/출고', 'MP4 생성·검수', '제휴 링크', '유튜브 업로드', '공개', '홍보', '자체 허브'], labels)
keys = re.findall(r"key: '([^']+)'", defs_txt)
check("8단계 키 8종", keys == ['sourcing', 'inout', 'mp4', 'affiliate', 'upload', 'publish', 'promo', 'hub'], keys)
shoponly = re.findall(r"shopOnly: (true|false)", defs_txt)
check("비쇼핑 4채널은 4·8(제휴 링크·자체 허브) 생략", shoponly == ['false', 'false', 'false', 'true', 'false', 'false', 'false', 'true'], shoponly)
check("단계 필터 — shopOnly 는 쇼핑 2채널에만", "STEP_DEFS.filter((d) => !d.shopOnly || shop)" in js and "SHOP_CHANNELS = new Set(['comma', 'commafinds'])" in js)
_short = re.findall(r"short: '([^']+)'", defs_txt)
check("막대 짧은 단계명 8개 순서(소싱·입출고·MP4·제휴·업로드·공개·홍보·허브)",
      _short == ['소싱', '입출고', 'MP4', '제휴', '업로드', '공개', '홍보', '허브'], str(_short))
check("2단 구조 — 위: 채널·이름·진행률 n/8·상태 / 아래: 가로 1줄 8구간 막대(pg-steps)",
      "function segHtml(s, openKey)" in js and '<div class="pg-steps" role="group" aria-label="' in js
      and '<span class="pg-prog"' in js and "row.doneN + '/' + steps.length" in js
      and "const doneN = steps.filter((s) => s.res.state === 'done').length;" in js)
check("8구간 막대 — 구간마다 막대(pg-seg-bar)와 짧은 단계명(pg-seg-lb) · 누르면 상세 펼침 유지(data-pg-step · aria-expanded)",
      'class="pg-seg st-' in js and '<span class="pg-seg-bar" aria-hidden="true">' in js
      and '<span class="pg-seg-lb" aria-hidden="true">' in js
      and 'data-pg-step="' in js and 'aria-expanded="' in js and "pg-detail" in js)
check("배지 상태 라벨 5종", "const STATE_LABEL = { done: '완료', doing: '진행 중', wait: '대기', blocked: '막힘', manual: '수동' };" in js)
check("배지 5종 아이콘 정의", "const STATE_ICON = { done: '✓', doing: '⏳', wait: '·', blocked: '⛔', manual: '✋' };" in js)
check("막힘·수동 판정 규칙 — 업로드 실패/건너뜀", "it.upload_status === 'failed'" in js and "it.upload_status === 'skipped'" in js)
check("제휴 링크 — 승인 뒤 발급 / 쿠팡 수동 / 업로드 뒤 없으면 막힘",
      "대표님 승인 뒤 업로드 직전에 발급해요" in js and "쿠팡 링크는 직접 발급해 넣어요" in js and "제휴 링크 없이 올라갔어요" in js)
check("공개 — 예약 시각 전이면 진행 중 · 지나면 완료", "공개 예정 " in js and "공개됐어요" in js)
check("홍보 — 고정댓글+SNS 묶음 · 비쇼핑은 고정댓글만", "function stepPromo(it)" in js and "function stepPromoDirect(it)" in js
      and "function snsAgg(" in js and "function pinFromTracking(" in js)
check("SNS 결정 코드를 쉬운 말로(내부 코드 노출 0)", "SNS_DECISION_KO" in js and "AI 검수에서 건너뜀" in js and "중복이라 건너뜀" in js)
check("인포크 단계 제거(IP) — 인포크·inpock 문구 0", "인포크" not in js and "inpock" not in js and "stepInpock" not in js)
check("소싱·입출고 — 쇼핑 캐비넷 / 비쇼핑 대본·소재", "it.cabinet" in js and "it.cab_used_at" in js and "it.has_script" in js)
check("MP4 생성·검수 — 승인 대기/승인/보류/수정/폐기", all(x in js for x in ("'pending'", "'approved'", "'hold'", "'revision'", "'discarded'")))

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
check("styles.css 8구간 막대 — 구간 5상태 색(.pg-seg.st-*)", all((".pg-seg.st-" + k) in css for k in ('done', 'doing', 'wait', 'blocked', 'manual')))
check("styles.css 막대 색 구분 — 완료 초록 · 진행 중 파랑(흐름) · 막힘 빨강 · 수동 노랑 점선 · 대기 회색 빈 막대",
      '.pg-seg.st-done .pg-seg-bar { background: linear-gradient(180deg, #34c26b 0%, #15803d 100%)' in css
      and '.pg-seg.st-doing .pg-seg-bar { background: linear-gradient(90deg, #2f5fe0 0%, #6b9bff 50%, #2f5fe0 100%)' in css
      and 'animation: pg-flow' in css and '@keyframes pg-flow' in css
      and '.pg-seg.st-blocked .pg-seg-bar { background: linear-gradient(180deg, #e04b57 0%, #b4232f 100%)' in css
      and '.pg-seg.st-manual .pg-seg-bar { background: repeating-linear-gradient(45deg, #f2c94c 0 4px, #fbe7a1 4px 8px); border: 1px dashed #b88a1e;' in css
      and '.pg-seg.st-wait .pg-seg-bar { background: linear-gradient(180deg, #eef1f7 0%, #dfe4ee 100%)' in css)
check("styles.css 3D 눌림(막대 양각 box-shadow · 누름 :active) · 일자 칩 3D(.pg-chip)", '.pg-seg-bar {' in css and '.pg-seg:active .pg-seg-bar' in css
      and '.pg-chip:active:not(:disabled)' in css and 'box-shadow: 0 2px 0' in css)
check("styles.css 다크 모드 변형", '[data-theme="dark"] .pg-seg.st-done .pg-seg-bar' in css and '[data-theme="dark"] .pg-chip:not(.on)' in css)
check("styles.css 선택 눌림(.pg-seg.open) · 진행률 n/8 배지(.pg-prog)", ".pg-seg.open" in css and ".pg-prog {" in css)
check("styles.css 일자 기준 필터 줄(.pg-date · .pg-date-label · .pg-date-btn)", ".pg-date {" in css and ".pg-date-label {" in css and ".pg-date-btn {" in css)
check("styles.css 모바일 390px 가로 1줄 유지(짧은 라벨 축소 · 막대 높이 16px)", "@media (max-width: 640px)" in css and ".pg-seg-lb { font-size: 9.5px;" in css and ".pg-seg-bar { height: 16px; }" in css)
check("styles.css 진행 중 흐름 애니메이션 — 모션 최소화 설정이면 끔", "@media (prefers-reduced-motion: reduce)" in css)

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

# ---------------------------------------------------------------- 6) SQL — 쇼핑 2채널 한정 (PH-1)
sql_shop = read("sql/2026-12-25_1145_pipeline_progress_shop_only.sql")
check("SQL PH — get_pipeline_progress 재정의(쇼핑 2채널 한정) · security invoker · search_path",
      "create or replace function public.get_pipeline_progress(p_limit int default 24)" in sql_shop
      and "security invoker" in sql_shop and "set search_path = public" in sql_shop)
check("SQL PH — 쇼핑 2채널만 조회: r.channel in ('comma', 'commafinds') + 폐기 제외 유지",
      "r.status <> 'discarded'" in sql_shop and "and r.channel in ('comma', 'commafinds')" in sql_shop)
check("SQL PH — tracking 은 base(쇼핑 2채널) 행만 · meta 전체 안 내림 · p_limit 1~60 유지",
      "where t.mp4_review_id in (select id from base)" in sql_shop and "limit greatest(1, least(coalesce(p_limit, 24), 60))" in sql_shop
      and "'meta', b." not in sql_shop)
check("SQL PH — authenticated 만 실행 권한 · anon/public 회수 유지",
      "grant execute on function public.get_pipeline_progress(int) to authenticated;" in sql_shop
      and "revoke all on function public.get_pipeline_progress(int) from public, anon;" in sql_shop)
check("SQL PH — 적용 순서(0930 뒤 1회) · 되돌리기 · 실행 뒤 확인 2항목",
      "0930_pipeline_progress.sql" in sql_shop and "되돌리기:" in sql_shop
      and "실행 뒤 확인(완료 조건 2가지" in sql_shop and "anon 은 그대로 거부" in sql_shop)

# ---------------------------------------------------------------- 출력
bad = [c for c in checks if not c[1]]
if bad:
    print("FAIL (%d건 / %d)" % (len(bad), len(checks)))
    for name, _ok, detail in bad:
        print(" -", name + ((" — " + detail) if detail else ""))
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(checks), len(checks)))
sys.exit(0)
