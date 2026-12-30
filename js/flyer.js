/* =====================================================================
   🧾 flyer.js — 관제실 「전단지」 탭 (2026-12-30 FL · 별도 최상위 탭)
   데이터: 최신 트래픽 스냅샷 payload.partners.flyer (요약 + 최근 목록 recent)
           + lab_settings['flyer.ab_report'] (제휴사 비교 A/B)
   화면: ① 요약 — 오늘/누적 게시 · 조회 · 허브 클릭 · 제휴사 클릭 · 수익
         ② 제휴사 비교 — 제휴사별 게시·조회·클릭·수익 + CTR·수익/1,000조회·경향/관찰
         ③ 최근 전단지 — 썸네일 · 제목 · 제휴사 · 상태 배지 + 3D 버튼(Threads 보기 · 허브 보기)
         ④ 데이터 0건이면 깔끔한 빈 상태 안내
         ⑤ 2026-12-30 US — 조회는 게시 다음 날(D+1) 집계 전까지 "집계 대기" · 손으로 올린 전단지는 "수동 등록분" 배지
   규칙: 쉬운 말만(내부 코드·모델명 0) · 모르는 값은 "미확인"(0 아님) · 썸네일은 hub-img/ 상대경로만 ·
         Threads 링크는 threads.com/threads.net 게시물만 · 허브 링크는 hub.html 만 · 버튼 없다고 비활성(회색 평면)
   연결: js/tabs.js(setTab('flyer')→renderFlyerTab) · index.html(#tab-flyer)
   2026-12-30 LV — 실시간 구독(flyer_items · flyer_events · traffic_snapshots) → 5초 디바운스 뒤
                      최신 트래픽 스냅샷 1건만 다시 읽어(state 교체) 전단지 탭을 저절로 다시 그린다(수동 새로고침 0)
   ===================================================================== */
import { $, state, shortWhen, supabase } from './core.js';

const PARTNER_LABEL = { coupang_travel: "쿠팡트래블", adpick: "애드픽", ohou: "오늘의집", tenping: "텐핑" };
const PARTNER_ORDER = ["coupang_travel", "adpick", "ohou", "tenping"];
const STATUS_LABEL = {
  draft: "확인 대기", ready: "게시 대기", queued: "게시 대기", posting: "게시 중",
  partial: "게시 확인 중", posted: "게시 완료", expired: "만료", blocked: "보류", hub_only: "허브 등록",
};
const STATUS_TONE = {
  posted: "ok", partial: "wait", posting: "wait", ready: "wait", queued: "wait",
  draft: "wait", blocked: "warn", expired: "off", hub_only: "info",
};
const RECENT_SHOW_MAX = 20;        // 최근 전단지 최대 표시 건수(스냅샷도 20건까지)
const AB_STALE_MS = 5 * 60 * 1000; // 제휴사 비교(A/B) 다시 읽기 간격
const POLL_MS = 30000;             // 탭이 보일 때만 30초마다 다시 그린다(네트워크 0 — state 재사용)
const FLYER_LIVE_GAP_MS = 5000;    // 2026-12-30 LV — 실시간 구독 푸시가 몰려도 5초에 1번만 다시 읽는다(429 폭주 방지)

let flyerAb = null;
let flyerAbAt = 0;
let flyerAbBusy = false;
let flyerPoll = null;
let flyerRetry = null;
let flyerChannel = null;           // 2026-12-30 LV — 실시간 구독 채널(로그인 뒤에 1개만 붙인다)
let flyerLiveTimer = null;
let flyerLiveAt = 0;
let flyerLiveBusy = false;

function flyerInt(v) { const n = Number(v); return Number.isFinite(n) ? n.toLocaleString("ko-KR") : "0"; }
function flyerNum(v) { return v === null || v === undefined ? "미확인" : Number(v).toLocaleString("ko-KR"); }
const VIEW_WAIT_DAYS = 7;          // 스레드 인사이트(D+1·D+3·D+7)를 도는 기간 — 이 기간이 지나도 조회가 비어 있으면 "미확인"
function flyerViewsWaiting(recent) {
  // 가장 최근 게시물(게시 시각 또는 기준일)이 7일 안이면 아직 인사이트 차례가 오지 않은 "집계 대기" — 7일이 지나면 "미확인"
  const newest = (recent || []).reduce((mx, it) => { const t = Date.parse((it && (it.posted_at || it.as_of)) || ""); return Number.isFinite(t) && t > mx ? t : mx; }, 0);
  return newest > 0 && (Date.now() - newest) < VIEW_WAIT_DAYS * 24 * 60 * 60 * 1000;
}
function flyerViews(v, waiting) { return v === null || v === undefined ? (waiting ? "집계 대기" : "미확인") : Number(v).toLocaleString("ko-KR"); }
function flyerWon(v) { return v === null || v === undefined ? "미확인" : `${Number(v).toLocaleString("ko-KR")}원`; }
function flyerCtr(v) {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return "미확인";
  return `${(Number(v) * 100).toFixed(1)}%`;
}
function flyerPer1k(v) { return v === null || v === undefined ? "미확인" : `${Number(v).toLocaleString("ko-KR")}원`; }

function flyerHasData(fl) {
  return !!fl && (Number(fl.posts || 0) > 0
    || (fl.views !== null && fl.views !== undefined)
    || (fl.hub_clicks !== null && fl.hub_clicks !== undefined)
    || (fl.partner_clicks !== null && fl.partner_clicks !== undefined)
    || (fl.est_revenue_krw !== null && fl.est_revenue_krw !== undefined)
    || (Array.isArray(fl.recent) && fl.recent.length > 0));
}

function flyerSafeThumb(v) {
  const s = String(v || "").trim();
  return s.startsWith("hub-img/") && !s.includes("..") ? s : "";
}

function flyerSafeThreads(v) {
  const s = String(v || "").trim();
  return /^https:\/\/(www\.)?threads\.(com|net)\//.test(s) && s.includes("/post/") ? s : "";
}

function flyerAbFresh() { return flyerAbAt > 0 && Date.now() - flyerAbAt < AB_STALE_MS; }

async function loadFlyerAb() {
  if (flyerAbBusy) return;
  flyerAbBusy = true;
  try {
    const { data, error } = await supabase.from("lab_settings")
      .select("key,value").eq("key", "flyer.ab_report").maybeSingle();
    if (!error) flyerAb = (data && data.value) || null;
  } catch (e) { /* 못 읽으면 다음에 다시 */ }
  flyerAbAt = Date.now();     // 실패해도 5분은 다시 읽지 않는다(반복 요청 0)
  flyerAbBusy = false;
  renderFlyerTab();
}

/* ---------- ② 제휴사 비교 (by_partner + A/B) ---------- */
function renderFlyerAb(fl, viewsWaiting) {
  const body = $("flyer-ab-body");
  if (!body) return;
  const by = fl && fl.by_partner && typeof fl.by_partner === "object" ? fl.by_partner : {};
  const abp = flyerAb && flyerAb.partners && typeof flyerAb.partners === "object" ? flyerAb.partners : {};
  const meta = $("flyer-ab-meta");
  if (meta) meta.textContent = flyerAb && flyerAb.generated_at ? `비교 기준 ${shortWhen(flyerAb.generated_at)}` : "";
  const keys = [...new Set([...Object.keys(by), ...Object.keys(abp)])].sort((a, b) => {
    const ia = PARTNER_ORDER.indexOf(a), ib = PARTNER_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || String(a).localeCompare(String(b));
  });
  body.replaceChildren();
  if (!keys.length) {
    const empty = document.createElement("p");
    empty.className = "flyer-ab-empty";
    empty.textContent = "아직 제휴사별 숫자가 없어요.";
    body.append(empty);
    return;
  }
  for (const key of keys) {
    const bp = by[key] || {};
    const ap = abp[key] || {};
    const row = document.createElement("div");
    row.className = "flyer-ab-row";
    const name = document.createElement("strong");
    name.className = "flyer-ab-name";
    name.textContent = PARTNER_LABEL[key] || "제휴사";
    const nums = document.createElement("span");
    nums.className = "flyer-ab-nums";
    nums.textContent = `게시 ${flyerInt(bp.posts ?? ap.posts)}건 · 조회 ${flyerViews(bp.views, viewsWaiting)} · 클릭 ${flyerNum(bp.clicks)} · 수익 ${flyerWon(bp.revenue_krw)}`;
    row.append(name, nums);
    if (Object.keys(ap).length) {
      const line = document.createElement("span");
      line.className = "flyer-ab-line";
      const settled = ap.settled !== undefined ? ` · 정착 ${flyerInt(ap.settled)}건 · 집계 중 ${flyerInt(ap.accumulating)}건` : "";
      const verdict = ap.verdict_note ? ` · ${ap.verdict_note}` : "";
      line.textContent = `CTR ${flyerCtr(ap.ctr)} · 수익/1,000조회 ${flyerPer1k(ap.revenue_per_1k_views)}${settled}${verdict}`;
      row.append(line);
    }
    body.append(row);
  }
}

/* ---------- ③ 최근 전단지 목록 ---------- */
function flyerThumbFallback() {
  const ph = document.createElement("div");
  ph.className = "flyer-thumb-empty";
  ph.textContent = "미리보기 없음";
  ph.setAttribute("aria-hidden", "true");
  return ph;
}

function flyerLinkBtn(label, href, kind, offTitle) {
  if (href) {
    const a = document.createElement("a");
    a.className = kind === "post" ? "btn small primary flyer-btn" : "btn small flyer-btn";
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = label;
    a.title = kind === "post" ? "스레드에서 게시물 보기" : "자체 허브에서 보기";
    return a;
  }
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn small flyer-btn";
  b.disabled = true;                       // 없으면 비활성(평면 회색)
  b.textContent = label;
  b.title = offTitle;
  return b;
}

function flyerCard(it) {
  const card = document.createElement("div");
  card.className = "flyer-card";
  const thumbPath = flyerSafeThumb(it.thumb);
  if (thumbPath) {
    const img = document.createElement("img");
    img.className = "flyer-thumb";
    img.src = thumbPath;
    img.alt = `${it.title} 전단지 미리보기`;
    img.loading = "lazy";
    img.onerror = () => { if (img.parentNode) img.replaceWith(flyerThumbFallback()); };
    card.append(img);
  } else {
    card.append(flyerThumbFallback());
  }
  const info = document.createElement("div");
  info.className = "flyer-info";
  const title = document.createElement("strong");
  title.className = "flyer-title";
  title.textContent = it.title;
  title.title = it.title;
  const meta = document.createElement("div");
  meta.className = "flyer-meta";
  const partner = document.createElement("span");
  partner.className = "flyer-partner";
  partner.textContent = PARTNER_LABEL[it.partner] || "제휴사";
  const st = String(it.status || "");
  const badge = document.createElement("span");
  badge.className = `flyer-badge ${STATUS_TONE[st] || "off"}`;
  badge.textContent = STATUS_LABEL[st] || "상태 미확인";
  meta.append(partner, badge);
  if (it.kind === "manual") {
    const manual = document.createElement("span");
    manual.className = "flyer-badge info";
    manual.textContent = "수동 등록분";
    manual.title = "손으로 올린 전단지예요(자동 등록분이 아니에요)";
    meta.append(manual);
  }
  if (it.posted_at || it.as_of) {
    const when = document.createElement("span");
    when.className = "flyer-when";
    when.textContent = it.posted_at ? shortWhen(it.posted_at) : String(it.as_of).slice(0, 10);
    meta.append(when);
  }
  const btns = document.createElement("div");
  btns.className = "flyer-btns";
  btns.append(flyerLinkBtn("Threads 보기", flyerSafeThreads(it.threads_url), "post", "아직 스레드 게시물이 없어요"));
  btns.append(flyerLinkBtn("허브 보기", it.hub_url === "hub.html" ? "hub.html" : "", "hub", "아직 허브에 올라가지 않았어요"));
  info.append(title, meta, btns);
  card.append(info);
  return card;
}

function renderFlyerRecent(recent) {
  const box = $("flyer-recent");
  const wrap = $("flyer-cards");
  if (!box || !wrap) return;
  wrap.replaceChildren();
  if (!recent.length) { box.classList.add("hidden"); return; }
  recent.forEach((it) => wrap.append(flyerCard(it)));
  const meta = $("flyer-recent-meta");
  if (meta) meta.textContent = `최근 ${recent.length}건`;
  const empty = $("flyer-empty");
  if (empty) empty.classList.toggle("hidden", recent.some((it) => it.kind === "flyer"));
  box.classList.remove("hidden");
}

/* ---------- 탭 렌더 ---------- */
export function renderFlyerTab() {
  if (!$("tab-flyer")) return;
  startFlyerLive();                          // 2026-12-30 LV — 탭을 열면 바로 실시간 구독(로그인 전이면 건너뜀)
  const rows = state.trafficList && state.trafficList.length ? state.trafficList : (state.traffic ? [state.traffic] : []);
  const snap = rows[0] || state.traffic;
  if (!snap || !snap.payload) {
    // 스냅샷을 아직 안 읽었으면(로그인 직후·#flyer 로 바로 열었을 때) 아무것도 바꾸지 않고 1초 뒤 다시 그린다(없다고 잘못 보여 주지 않는다)
    clearTimeout(flyerRetry);
    flyerRetry = setTimeout(() => { if (state.tab === "flyer") renderFlyerTab(); }, 1000);
    return;
  }
  const fl = (snap.payload.partners || {}).flyer || null;
  const recent = Array.isArray(fl && fl.recent)
    ? fl.recent.filter((it) => it && typeof it === "object" && it.title).slice(0, RECENT_SHOW_MAX)
    : [];
  const has = flyerHasData(fl);
  const head = $("flyer-headmeta");
  if (head) head.textContent = fl && fl.updated_at ? `${shortWhen(fl.updated_at)} 기준` : "";
  const summary = $("flyer-summary"), abBox = $("flyer-ab"), listBox = $("flyer-recent");
  const noneBox = $("flyer-none"), note = $("flyer-note");
  if (!has) {
    summary?.classList.add("hidden");
    abBox?.classList.add("hidden");
    listBox?.classList.add("hidden");
    note?.classList.add("hidden");
    noneBox?.classList.remove("hidden");
    if (!flyerAbFresh()) loadFlyerAb();     // 나중에 데이터가 생겼을 때 비교표가 바로 보이게 미리 읽어 둔다
    return;
  }
  noneBox?.classList.add("hidden");
  summary?.classList.remove("hidden");
  $("flyer-sum-posts").textContent = `${flyerInt(fl.posts)}건`;
  const manualN = recent.filter((it) => it.kind === "manual").length;
  $("flyer-sum-posts-sub").textContent = `오늘 ${flyerInt(fl.posted_today)}건` + (manualN ? ` · 최근 ${recent.length}건 중 수동 등록분 ${manualN}건` : "");
  const viewsWaiting = flyerViewsWaiting(recent);
  $("flyer-sum-views").textContent = flyerViews(fl.views, viewsWaiting);
  $("flyer-sum-hub").textContent = flyerNum(fl.hub_clicks);
  $("flyer-sum-clicks").textContent = flyerNum(fl.partner_clicks);
  $("flyer-sum-revenue").textContent = flyerWon(fl.est_revenue_krw);
  renderFlyerAb(fl, viewsWaiting);
  renderFlyerRecent(recent);
  const noteBody = $("flyer-note-body");
  if (noteBody) {
    const abNote = flyerAb && flyerAb.note ? ` · ${flyerAb.note}` : "";
    noteBody.textContent = "전단지 제휴 — 조회는 자동 등록분의 스레드 게시물 조회수만(손으로 올린 전단지 조회는 빠져요) · 게시 다음 날(D+1)부터 집계돼요(그 전에는 집계 대기, 일주일이 지나도 없으면 미확인) · 허브 클릭은 우리 쪽 기록(참고치) · "
      + "제휴사 클릭·수익은 제휴사 화면 확인값 · 모르는 값은 미확인 · 최근 목록은 자동 등록분과 수동 등록분(손으로 올린 전단지)을 함께 보여줘요"
      + abNote + (fl.updated_at ? ` · 기준 ${shortWhen(fl.updated_at)}` : "");
  }
  note?.classList.remove("hidden");
  if (!flyerAbFresh()) loadFlyerAb();
}

/* ---------- 2026-12-30 LV — 실시간 구독 (5초 디바운스) ---------- */
// flyer_items · flyer_events · traffic_snapshots 가 바뀌면 5초 디바운스 뒤 최신 스냅샷 1건만 다시 읽어
// state.traffic · state.trafficList 를 갈아 끼우고 전단지 탭을 다시 그린다 — 수동 새로고침 없이 바로 반영.
// 실패하면 직전 값 유지(다음 푸시·30초 그리기 때 다시). data.js 는 건드리지 않는다(별도 모듈 구독 — 자체점검 F16).
export function scheduleFlyerLiveRefresh() {
  if (document.hidden) return;
  clearTimeout(flyerLiveTimer);
  const wait = Math.max(150, FLYER_LIVE_GAP_MS - (Date.now() - flyerLiveAt));
  flyerLiveTimer = setTimeout(refreshFlyerSnapshot, wait);
}

async function refreshFlyerSnapshot() {
  if (document.hidden || flyerLiveBusy) return;
  flyerLiveBusy = true;
  flyerLiveAt = Date.now();
  try {
    const { data, error } = await supabase.from("traffic_snapshots")
      .select("id,captured_at,payload").order("captured_at", { ascending: false }).limit(1);
    if (error || !Array.isArray(data) || !data.length) return;   // 실패 — 직전 값 유지
    const row = data[0];
    const list = Array.isArray(state.trafficList) ? state.trafficList : [];
    const hit = list.find((r) => r && r.id === row.id);
    if (hit) hit.payload = row.payload;                          // 같은 스냅샷이면 payload 만 최신으로
    else state.trafficList = [row, ...list];                     // 새 스냅샷이면 맨 앞에 넣는다
    state.traffic = row;
    if (state.tab === "flyer") renderFlyerTab();
  } catch (e) { /* 다음 푸시·30초 그리기 때 다시 */ }
  finally { flyerLiveBusy = false; }
}

function startFlyerLive() {
  if (!state.session || flyerChannel) return;   // 로그인 전에는 구독하지 않는다
  flyerChannel = supabase.channel("flyer-live")
    .on("postgres_changes", { event: "*", schema: "public", table: "flyer_items" }, scheduleFlyerLiveRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "flyer_events" }, scheduleFlyerLiveRefresh)
    .on("postgres_changes", { event: "*", schema: "public", table: "traffic_snapshots" }, scheduleFlyerLiveRefresh)
    .subscribe();
}

function stopFlyerLive() {
  if (!flyerChannel) return;
  try { supabase.removeChannel(flyerChannel); } catch (e) { /* 이미 끊겼으면 그냥 둔다 */ }
  flyerChannel = null;
}

// 2026-12-30 LV — 백그라운드 탭에 있는 동안 건너뛴 푸시가 있을 수 있어, 탭으로 돌아오면 한 번 다시 읽는다(5초 디바운스).
document.addEventListener("visibilitychange", () => { if (!document.hidden) scheduleFlyerLiveRefresh(); });

export function startFlyerTab() {
  if (flyerPoll) return;
  flyerPoll = setInterval(() => {
    if (!state.session) { stopFlyerLive(); return; }   // 로그아웃 → 구독 해제
    startFlyerLive();                                    // 로그인 뒤 첫 30초 안에 구독을 붙인다
    if (state.tab !== "flyer" || document.hidden) return;
    renderFlyerTab();                       // state 는 data.js 실시간 구독이 갱신한다(네트워크 요청 0)
  }, POLL_MS);
}

startFlyerTab();
