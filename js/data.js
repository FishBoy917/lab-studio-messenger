/* =====================================================================
   data.js — 실시간 구독 · 전체 데이터 새로고침(refreshAll) · 최상단 3상태 배지
   연결: auth.js(로그인 후 subscribe/refreshAll) · 각 탭의 scheduleRefresh()
   ===================================================================== */
import { $, state, supabase, kstDayStartIso, shortWhen } from './core.js';
import { renderStats, renderDayStats, renderOffice } from './office.js?v=1';
import { renderThreads, renderChat, renderDeliveries } from './chat.js?v=1';
import { renderIot } from './iot-board.js?v=4';
import { renderTraffic } from './traffic.js?v=9';
import { renderDev } from './dev.js?v=2';
import { isGemMessage } from './gems.js?v=1';
import { loadIotCommands } from './iot-controls.js?v=4';
import { pickBaseRow, renderChannelCounts } from './traffic-util.js?v=3';

/* ---------- 최상단 3상태 배지 공통 상태 ---------- */
// 실시간 연결 상태: state.liveKind ('on' 정상 / 'err' 오류 / 'off' 연결 중·끊김)
// 현재 모드: state.systemMode — 워커가 public.lab_settings['system_mode'] 에 남긴 값
//   { mode: 'prod' | 'dev', active_count, source: 'auto' | 'manual', switched_at, last_from, next_prod_at ... }
// 하트비트: state.heartbeatOk — 60초마다 가벼운 조회(1행)로 연결 생존 확인
state.liveKind = state.liveKind || 'off';
state.liveNote = state.liveNote || '';
state.systemMode = state.systemMode || null;
state.heartbeatOk = state.heartbeatOk !== false;

/* ---------- 실시간 ---------- */
export function setLive(kind, text) {
  state.liveKind = kind;
  if (text !== undefined) state.liveNote = String(text || '');
  paintLiveBadge();
}

// 라벨 규칙(쉬운 한글만): 정상 연결 + 운영 모드 → 🟢 운영 중 / 정상 연결 + 개발 모드 → 🛠️ 개발 중 (N건)
// 연결이 끊기거나 하트비트가 끊기면 🔴 연결 끊김. 별도 배지를 추가하지 않고 기존 배지 하나만 바꾼다.
function liveBadgeInfo() {
  const sm = state.systemMode;
  const connected = state.liveKind === 'on' && state.heartbeatOk !== false;
  if (!connected) return { cls: 'err', text: '🔴 연결 끊김', connected: false, sm };
  if (sm && sm.mode === 'dev') {
    const n = Math.max(0, Number(sm.active_count) || 0);
    return { cls: 'dev', text: `🛠️ 개발 중 (${n}건)`, connected: true, sm };
  }
  return { cls: 'on', text: '🟢 운영 중', connected: true, sm };
}

function liveWhen(iso) {
  const text = shortWhen(iso);
  return text || '';
}

export function liveDetailLines() {
  const { connected, sm } = liveBadgeInfo();
  const lines = ['실시간 연결 상태: ' + (connected ? '정상 연결됨' : '연결이 끊겼습니다')];
  if (sm && sm.mode) {
    const modeName = sm.mode === 'dev' ? '개발 모드' : '운영 모드';
    const how = sm.source === 'manual' ? '수동 지정' : '자동 전환';
    lines.push(`현재 모드: ${modeName} (${how})`);
    lines.push(`활성 개발 의뢰: ${Math.max(0, Number(sm.active_count) || 0)}건`);
    const when = liveWhen(sm.switched_at);
    if (when) {
      const move = sm.last_from === 'prod' && sm.mode === 'dev' ? ' · 운영 → 개발'
        : sm.last_from === 'dev' && sm.mode === 'prod' ? ' · 개발 → 운영' : '';
      lines.push(`마지막 전환: ${when}${move}`);
    }
    if (sm.mode === 'dev' && sm.source !== 'manual' && sm.next_prod_at) {
      const back = liveWhen(sm.next_prod_at);
      if (back) lines.push(`운영 복귀 예정: ${back} (의뢰 0건 3분 유지 시)`);
    }
  } else {
    lines.push('현재 모드: 확인 중');
  }
  return lines;
}

export function paintLiveBadge() {
  const el = $('live');
  const textEl = $('live-text');
  if (!el || !textEl) return;
  const { cls, text } = liveBadgeInfo();
  el.classList.toggle('on', cls === 'on');
  el.classList.toggle('dev', cls === 'dev');
  el.classList.toggle('err', cls === 'err');
  textEl.textContent = text;
  const lines = liveDetailLines();
  el.title = lines.join('\n');            // 마우스를 올리면 상세 표시
  el.setAttribute('aria-label', '실시간 연결 상태 — ' + lines.join(', '));
  const pop = $('live-pop');
  if (pop) pop.textContent = lines.join('\n');  // 배지를 누르면 같은 상세를 펼쳐 보인다
}

export function initLiveBadge() {
  const el = $('live');
  const pop = $('live-pop');
  if (!el) return;
  const toggle = (show) => {
    if (!pop) return;
    const next = show === undefined ? pop.hidden : show;
    pop.hidden = !next;
    el.setAttribute('aria-expanded', String(next));
  };
  el.addEventListener('click', (e) => { e.stopPropagation(); paintLiveBadge(); toggle(); });
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); paintLiveBadge(); toggle(); }
  });
  document.addEventListener('click', (e) => {
    if (!pop || pop.hidden) return;
    if (!pop.contains(e.target) && e.target !== el) toggle(false);
  });
  paintLiveBadge();
}

// 가벼운 하트비트 확인(1행 조회) — 현재 모드·활성 건수를 바로 읽고, 실패하면 '🔴 연결 끊김'으로 바꾼다.
export async function refreshSystemMode() {
  try {
    const { data, error } = await supabase.from('lab_settings')
      .select('key,value').eq('key', 'system_mode').maybeSingle();
    if (error) throw error;
    state.systemMode = (data && data.value) || null;
    state.heartbeatOk = true;
  } catch (e) {
    state.heartbeatOk = false;
  }
  paintLiveBadge();
  return state.heartbeatOk;
}

export function subscribe() {
  state.channel = supabase
    .channel("lab-studio-messenger")
    .on("postgres_changes", { event: "*", schema: "public", table: "messages" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "tasks" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "agents" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "deliveries" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "iot_snapshots" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "iot_commands" }, () => loadIotCommands())
    .on("postgres_changes", { event: "*", schema: "public", table: "iot_seasonal_switches" }, scheduleRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "traffic_snapshots" }, scheduleRefresh)
    // 2026-12-30 SNS-LIVE — 관제실 카운터(get_channel_counts)가 읽는 표 3개를 구독한다(옛 channel_counts 표는 더 이상 읽지 않는다).
    // 표가 실시간 출판(supabase_realtime)에 들어 있어야 push 가 온다 — sql/2026-12-30_0210_sns_live_counts.sql.
    .on("postgres_changes", { event: "*", schema: "public", table: "sns_logs" }, scheduleCountsRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "commerce_products" }, scheduleCountsRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "sns_live_counts" }, scheduleCountsRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "lab_settings" }, scheduleRefresh)
    .subscribe((status) => {
      if (status === "SUBSCRIBED") {
        state.liveKind = "on";
        state.heartbeatOk = true;
        paintLiveBadge();
        refreshSystemMode();          // 연결 직후 현재 모드·개발 의뢰 건수를 바로 읽는다
      }
      else if (status === "CHANNEL_ERROR" || status === "TIMED_OUT" || status === "CLOSED") setLive("err", "재연결 중");
      else setLive("off", "연결 중");
    });
}


// 2026-12-25 Egress: 실시간 변경이 몰릴 때 자동 새로고침을 30초에 1번으로 묶고,
// 백그라운드 탭(document.hidden)에서는 아예 돌리지 않는다 — 다시 보이면 한 번만 새로 읽는다.
const AUTO_REFRESH_GAP_MS = 30000;
let lastAutoRefreshAt = 0;

export function scheduleRefresh() {
  if (document.hidden) return;
  clearTimeout(state.refreshTimer);
  const wait = Math.max(120, AUTO_REFRESH_GAP_MS - (Date.now() - lastAutoRefreshAt));
  state.refreshTimer = setTimeout(() => {
    if (document.hidden) return;
    refreshAll();
  }, wait);
}

// 백그라운드에 있는 동안 놓친 변경은 탭이 다시 보일 때 한 번만 새로 읽는다.
// 방금 새로 읽었으면(5초 안) 탭을 빠르게 오가도 다시 읽지 않는다.
document.addEventListener("visibilitychange", () => {
  clearTimeout(state.refreshTimer);
  if (document.hidden || !state.session) return;
  if (Date.now() - lastAutoRefreshAt < 5000) return;
  state.refreshTimer = setTimeout(() => refreshAll(), 150);
});

// 2026-12-30 SNS-LIVE — 관제실 카운터 자동 갱신: sns_logs·commerce_products·sns_live_counts 가 바뀌면
// get_channel_counts() 한 번만 다시 읽어 카운터(tr-sns·tr-*-count)만 다시 그린다(전체 refreshAll 아님).
// 같은 순간 여러 행이 바뀌어도 COUNTS_REFRESH_GAP_MS(5초)에 1번으로 묶는다(429 폭주 방지 · 백그라운드 탭은 건너뜀).
const COUNTS_REFRESH_GAP_MS = 5000;
let lastCountsRefreshAt = 0;
let countsTimer = null;

export function scheduleCountsRefresh() {
  if (document.hidden) return;
  clearTimeout(countsTimer);
  const wait = Math.max(150, COUNTS_REFRESH_GAP_MS - (Date.now() - lastCountsRefreshAt));
  countsTimer = setTimeout(async () => {
    if (document.hidden) return;
    lastCountsRefreshAt = Date.now();
    try {
      const { data, error } = await supabase.rpc("get_channel_counts");
      if (error || !data) return;      // 실패하면 직전 값 유지 — 다음 이벤트·새로고침 때 다시 읽는다
      state.counts = data;
      renderChannelCounts();
    } catch (e) { /* 다음 이벤트·새로고침 때 다시 읽는다 */ }
  }, wait);
}

/* ---------- 데이터 ---------- */
export async function refreshAll() {
  const seq = ++state.seq;
  lastAutoRefreshAt = Date.now();      // 자동(실시간) 새로고침 간격의 기준 시각
  const [tasks, feed, failed, office, day, iot, traffic, carry, counts, seasonRows, modeRow] = await Promise.all([
    // 2026-12-25 Egress: description(행당 수 KB)은 목록에서 뺀다 — 개발현황 탭이 열릴 때 dev.js 가 그때만 읽는다.
    supabase.from("tasks").select("id,title,status,assignee,created_at,updated_at")
      .order("updated_at", { ascending: false }).limit(300),
    supabase.rpc("get_feed", { p_task_id: state.activeId, p_limit: 100 }),
    supabase.from("deliveries").select("id,task_id,status,attempt_count,last_http_status,last_error,updated_at")
      .in("status", ["failed", "retrying"]).order("updated_at", { ascending: false }).limit(20),
    supabase.rpc("get_office"),
    supabase.rpc("get_day_stats"),
    supabase.from("iot_snapshots").select("captured_at,life_mode,presence,payload,updated_at").maybeSingle(),
    // 2026-12-25 Egress: 목록은 가벼운 식별자만 — 무거운 payload 는 보여 줄 스냅샷과 비교 기준 1건만 아래에서 따로 읽는다.
    supabase.from("traffic_snapshots")
      .select("id,captured_at")
      .order("captured_at", { ascending: false }).limit(60),
    // 전날 이월된 대기·진행 업무 — 전광판 큰 숫자는 오늘 기준으로 두고, 보조 글씨로만 알린다.
    supabase.from("tasks").select("id", { count: "exact", head: true })
      .in("status", ["pending", "in_progress"]).lt("created_at", kstDayStartIso()),
    // 제휴 등록 상품 수 · SNS 누적 게시 수 — 트래픽 스냅샷과 별도 표(하루 1회 20:45 갱신)
    supabase.rpc("get_channel_counts"),
    // 계절 가전 자동화 스위치 — 대표 계정만 읽는다(RLS)
    supabase.from("iot_seasonal_switches")
      .select("key,label,seat,note,enabled,sort_order,updated_at").order("sort_order"),
    // 워커가 남긴 현재 모드(운영/개발)·활성 개발 의뢰 건수 — 최상단 3상태 배지가 읽는다
    supabase.from("lab_settings").select("key,value").eq("key", "system_mode").maybeSingle()
  ]);
  if (seq !== state.seq) return;

  if (tasks.error) {
    state.heartbeatOk = false;        // 실패 → 배지 '🔴 연결 끊김', 다음 성공 때 자동 복구
    paintLiveBadge();
    return;
  }
  state.heartbeatOk = true;
  if (!modeRow.error) state.systemMode = (modeRow.data && modeRow.data.value) || null;
  state.tasks = tasks.data ?? [];
  // 개인 Gems 문답은 사내 메신저 피드에서 빼고 💎 Gems 탭에서만 본다.
  state.messages = feed.error ? [] : (feed.data ?? []).filter((m) => !isGemMessage(m));
  state.deliveries = failed.error ? [] : (failed.data ?? []);
  state.office = office.error ? state.office : (office.data ?? []);
  state.dayStats = day.error ? state.dayStats : ((day.data ?? [])[0] ?? null);
  state.iot = iot.error ? state.iot : (iot.data ?? null);
  state.carry = carry.error ? state.carry : (carry.count ?? 0);
  state.counts = counts.error ? state.counts : (counts.data ?? null);
  state.seasonals = seasonRows.error ? state.seasonals : (seasonRows.data ?? []);
  if (!traffic.error) {
    const list = traffic.data ?? [];
    if (state.trafficSelected && !list.some((r) => r.id === state.trafficSelected)) {
      state.trafficSelected = null;   // 새 스냅샷이 들어와 선택한 기준이 사라지면 최신으로 되돌린다
    }
    // 화면(js/traffic.js)은 언제나 rows[0] 을 그린다 — 스냅샷을 고르는 UI 가 없다(trafficSelected 를 쓰는 화면 0).
    // 보여 줄 행은 list[0] 하나로 고정한다. 나중에 선택 UI 가 생기면 traffic.js 와 같은 행을 여기서도 골라야 한다.
    const snapRow = list[0] || null;
    const base = snapRow ? pickBaseRow(list, snapRow) : null;
    const needIds = [...new Set([snapRow && snapRow.id, base && base.row && base.row.id].filter(Boolean))];
    let trafficOk = true;
    if (needIds.length) {
      // 비교 기준(전일 같은 시간대 → 없으면 직전)은 captured_at 만으로 고르고, payload 는 이 1~2건만 읽는다.
      const pay = await supabase.from("traffic_snapshots").select("id,payload").in("id", needIds);
      if (seq !== state.seq) return;
      if (pay.error) trafficOk = false;
      else {
        const byId = new Map((pay.data ?? []).map((p) => [p.id, p.payload]));
        for (const r of list) if (byId.has(r.id)) r.payload = byId.get(r.id);
      }
    }
    if (trafficOk) {
      state.trafficList = list;
      state.traffic = snapRow;
    }
  }

  paintLiveBadge();
  renderStats();
  renderDayStats();
  renderOffice();
  renderThreads();
  renderChat();
  renderDeliveries();
  renderIot();
  renderTraffic();
  renderDev();
}
