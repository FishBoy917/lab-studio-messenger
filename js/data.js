/* =====================================================================
   data.js — 실시간 구독 · 전체 데이터 새로고침(refreshAll)
   연결: auth.js(로그인 후 subscribe/refreshAll) · 각 탭의 scheduleRefresh()
   ===================================================================== */
import { $, state, supabase, kstDayStartIso } from './core.js';
import { renderStats, renderDayStats, renderOffice } from './office.js';
import { renderThreads, renderChat, renderDeliveries } from './chat.js';
import { renderIot } from './iot-board.js?v=3';
import { renderTraffic } from './traffic.js';
import { renderDev } from './dev.js';
import { isGemMessage } from './gems.js';
import { loadIotCommands } from './iot-controls.js?v=3';

/* ---------- 실시간 ---------- */
export function setLive(kind, text) {
  const el = $("live");
  el.classList.toggle("on", kind === "on");
  el.classList.toggle("err", kind === "err");
  $("live-text").textContent = text;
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
    .on("postgres_changes", { event: "*", schema: "public", table: "channel_counts" }, scheduleRefresh)
    .subscribe((status) => {
      if (status === "SUBSCRIBED") setLive("on", "실시간 연결됨");
      else if (status === "CHANNEL_ERROR" || status === "TIMED_OUT") setLive("err", "재연결 중");
      else setLive("off", "연결 중");
    });
}


export function scheduleRefresh() {
  clearTimeout(state.refreshTimer);
  state.refreshTimer = setTimeout(() => refreshAll(), 120);
}

/* ---------- 데이터 ---------- */
export async function refreshAll() {
  const seq = ++state.seq;
  const [tasks, feed, failed, office, day, iot, traffic, carry, counts, seasonRows] = await Promise.all([
    supabase.from("tasks").select("id,title,description,status,assignee,created_at,updated_at")
      .order("updated_at", { ascending: false }).limit(300),
    supabase.rpc("get_feed", { p_task_id: state.activeId, p_limit: 300 }),
    supabase.from("deliveries").select("id,task_id,status,attempt_count,last_http_status,last_error,updated_at")
      .in("status", ["failed", "retrying"]).order("updated_at", { ascending: false }).limit(20),
    supabase.rpc("get_office"),
    supabase.rpc("get_day_stats"),
    supabase.from("iot_snapshots").select("captured_at,life_mode,presence,payload,updated_at").maybeSingle(),
    supabase.from("traffic_snapshots")
      .select("id,captured_at,day_kst,source,note,payload")
      .order("captured_at", { ascending: false }).limit(60),
    // 전날 이월된 대기·진행 업무 — 전광판 큰 숫자는 오늘 기준으로 두고, 보조 글씨로만 알린다.
    supabase.from("tasks").select("id", { count: "exact", head: true })
      .in("status", ["pending", "in_progress"]).lt("created_at", kstDayStartIso()),
    // 제휴 등록 상품 수 · SNS 누적 게시 수 — 트래픽 스냅샷과 별도 표(하루 1회 20:45 갱신)
    supabase.rpc("get_channel_counts"),
    // 계절 가전 자동화 스위치 — 대표 계정만 읽는다(RLS)
    supabase.from("iot_seasonal_switches")
      .select("key,label,seat,note,enabled,sort_order,updated_at").order("sort_order")
  ]);
  if (seq !== state.seq) return;

  if (tasks.error) return setLive("err", "오류: " + tasks.error.message);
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
    state.trafficList = traffic.data ?? [];
    state.traffic = state.trafficList[0] ?? null;
    if (state.trafficSelected && !state.trafficList.some((r) => r.id === state.trafficSelected)) {
      state.trafficSelected = null;   // 새 스냅샷이 들어와 선택한 기준이 사라지면 최신으로 되돌린다
    }
  }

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
