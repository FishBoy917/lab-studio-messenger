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
   2026-12-31 CD1 — 1차 정리·디자인: 제휴사 비교는 값 있는 것만 · 제휴사 클릭+수익 = '제휴사 확인값' 1장 ·
                      확인 대기 카드는 제목·배지·날짜·경과시간만(누를 수 없는 버튼 · 빈 미리보기 상자 제거)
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
// 2026-12-31 FB — 채널별 보기 버튼 · 배정 채널 배지 · 게시일자별 묶음
const CHANNEL_LABEL = { threads_a: "Threads", threads_b: "Threads", tistory: "티스토리", pinterest: "Pinterest", naver: "네이버" };
const CHANNEL_VIEW = { tistory: "티스토리 보기", naver: "네이버 보기" };
const PINTEREST_VIEW = "Pinterest 보기";
const PINTEREST_BOARD_VIEW = "Pinterest 보드 보기";
const PINTEREST_BOARD = "https://www.pinterest.com/comma_dealnote/";
const WAIT_STATUS = { draft: 1, ready: 1, queued: 1, posting: 1, partial: 1 };   // 게시·확인 대기 묶음 + 배정 배지(닫힌 집합)
const WAIT_GROUP_LABEL = "게시·확인 대기";
const OTHER_GROUP_LABEL = "그 밖";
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

// 2026-12-31 FB — 배정 채널의 게시물 링크만(티스토리·네이버·Pinterest 핀) · 아니면 빈 값
function flyerSafePostUrl(v, ch) {
  const s = String(v || "").trim();
  if (!s.startsWith("https://") || s.includes("..") || s.length > 300) return "";
  if (s.includes("?") || s.includes("#")) return "";        // 쿼리·프래그먼트(추적 파라미터)는 받지 않는다
  if (ch === "tistory") return /^https:\/\/commadealnote\.tistory\.com\/\d+\/?$/.test(s) ? s : "";
  if (ch === "naver") return /^https:\/\/(blog|m\.blog)\.naver\.com\/kangbh74\/\d+$/.test(s) ? s : "";
  if (ch === "pinterest") return /^https:\/\/(www\.|kr\.)?pinterest\.com\/pin\/\d+\/?$/.test(s) ? s : "";
  return "";
}

// 2026-12-31 FB — 게시일자별 묶음 (KST 날짜): 대기 먼저 → 오늘 → 어제 → 그 이전 날짜 최신순
function flyerKstDayOf(ms) {
  const d = new Date(ms + 9 * 60 * 60 * 1000);
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  return `${d.getUTCFullYear()}-${mm}-${dd}`;
}
function flyerKstDay(iso) {
  const t = Date.parse(iso || "");
  return Number.isFinite(t) ? flyerKstDayOf(t) : "";
}
function flyerDayLabel(day, today, yday) {
  const short = day.slice(5).replace("-", "/");
  if (day === today) return `오늘 (${short})`;
  if (day === yday) return `어제 (${short})`;
  return day;
}
function flyerRecentGroups(recent) {
  const now = Date.now();
  const today = flyerKstDayOf(now), yday = flyerKstDayOf(now - 24 * 60 * 60 * 1000);
  const wait = [], other = [], byDay = new Map();
  for (const it of recent) {
    const st = String(it.status || "");
    if (WAIT_STATUS[st]) { wait.push(it); continue; }          // 닫힌 집합: draft·ready·queued·posting·partial
    const day = st === "posted" ? flyerKstDay(it.posted_at) : "";
    if (!day) { other.push(it); continue; }                     // 보류·만료·허브 등록·날짜 없는 게시 완료 → 맨 아래
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day).push(it);
  }
  const groups = [];
  if (wait.length) groups.push({ key: "wait", label: WAIT_GROUP_LABEL, items: wait });
  [...byDay.keys()].sort().reverse().forEach((day) => groups.push({ key: day, label: flyerDayLabel(day, today, yday), items: byDay.get(day) }));
  if (other.length) groups.push({ key: "other", label: OTHER_GROUP_LABEL, items: other });
  return groups;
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
function flyerNumOrNull(v) { return v === null || v === undefined || v === "" || !Number.isFinite(Number(v)) ? null : Number(v); }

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
  // 2026-12-31 CD1 — 값이 있는 것만 보여 준다(미확인·0건·표본 0건 반복 제거) · 클릭·수익·CTR 은 값이 생길 때까지 숨김
  const rows = keys.map((key) => {
    const bp = by[key] || {};
    const ap = abp[key] || {};
    const posts = flyerNumOrNull(bp.posts ?? ap.posts);
    const views = flyerNumOrNull(bp.views);
    const clicks = flyerNumOrNull(bp.clicks);
    const revenue = flyerNumOrNull(bp.revenue_krw);
    const nums = [];
    if (posts !== null) nums.push(`게시 ${flyerInt(posts)}건`);
    if (views !== null) nums.push(`조회 ${flyerViews(views, viewsWaiting)}`);
    if (clicks !== null) nums.push(`클릭 ${flyerInt(clicks)}`);
    if (revenue !== null) nums.push(`수익 ${flyerWon(revenue)}`);
    const line = [];
    const ctr = flyerNumOrNull(ap.ctr);
    const per1k = flyerNumOrNull(ap.revenue_per_1k_views);
    if (ctr !== null) line.push(`CTR ${flyerCtr(ctr)}`);
    if (per1k !== null) line.push(`수익/1,000조회 ${flyerPer1k(per1k)}`);
    if (line.length) {
      const settled = flyerNumOrNull(ap.settled);
      const accum = flyerNumOrNull(ap.accumulating);
      if (settled !== null && settled > 0) line.push(`정착 ${flyerInt(settled)}건`);
      if (accum !== null && accum > 0) line.push(`집계 중 ${flyerInt(accum)}건`);
      if (ap.verdict_note) line.push(ap.verdict_note);
    }
    return { key, nums, line };
  }).filter((r) => r.nums.length);
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "flyer-ab-empty";
    empty.textContent = "제휴사 비교 — 값 쌓는 중";
    body.append(empty);
    return;
  }
  for (const r of rows) {
    const row = document.createElement("div");
    row.className = "flyer-ab-row";
    const name = document.createElement("strong");
    name.className = "flyer-ab-name";
    name.textContent = PARTNER_LABEL[r.key] || "제휴사";
    const nums = document.createElement("span");
    nums.className = "flyer-ab-nums";
    nums.textContent = r.nums.join(" · ");
    row.append(name, nums);
    if (r.line.length) {
      const line = document.createElement("span");
      line.className = "flyer-ab-line";
      line.textContent = r.line.join(" · ");
      row.append(line);
    }
    body.append(row);
  }
}

/* ---------- ③ 최근 전단지 목록 ---------- */
function flyerLinkBtn(label, href, kind, tip) {
  if (!href) return null;                  // 2026-12-31 CD1 — 눌러도 아무 일 없는 비활성 버튼은 그리지 않는다
  const a = document.createElement("a");
  a.className = kind === "post" ? "btn small primary flyer-btn" : "btn small flyer-btn";
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  a.textContent = label;
  a.title = tip || (kind === "post" ? "스레드에서 게시물 보기" : "자체 허브에서 보기");
  return a;
}

// 2026-12-31 CD1 — 확인 대기 경과시간(예: 3시간째) · 모르면 빈 글자
function flyerElapsed(iso) {
  const t = Date.parse(iso || "");
  if (!Number.isFinite(t)) return "";
  const mins = Math.max(0, Math.floor((Date.now() - t) / 60000));
  if (mins < 1) return "방금";
  if (mins < 60) return `${mins}분째`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}시간째`;
  return `${Math.floor(hours / 24)}일째`;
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
    img.onerror = () => img.remove();     // 못 읽으면 '미리보기 없음' 빈 상자 없이 자리만 뺀다
    card.append(img);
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
  // 2026-12-31 FB — 확인 대기·게시 대기 카드에 어느 채널 배정인지 짧은 배지(배정 전 포함)
  if (WAIT_STATUS[st]) {
    const wch = String(it.deliver_channel || "");
    const waitBadge = document.createElement("span");
    waitBadge.className = "flyer-badge info";
    waitBadge.textContent = CHANNEL_LABEL[wch] ? `${CHANNEL_LABEL[wch]} 대기` : "배정 전";
    waitBadge.title = CHANNEL_LABEL[wch] ? `${CHANNEL_LABEL[wch]}에 올릴 차례예요` : "아직 어느 채널에 올릴지 정하지 않았어요";
    meta.append(waitBadge);
  }
  if (it.kind === "manual") {
    const manual = document.createElement("span");
    manual.className = "flyer-badge info";
    manual.textContent = "수동 등록분";
    manual.title = "손으로 올린 전단지예요(자동 등록분이 아니에요)";
    meta.append(manual);
  }
  if (it.posted_at) {
    const when = document.createElement("span");
    when.className = "flyer-when";
    when.textContent = shortWhen(it.posted_at);     // 게시 완료 시각은 그대로 유지
    meta.append(when);
  } else if (st !== "posted") {
    // 2026-12-31 CD1 — 확인 대기 카드: 날짜 + 경과시간만 남긴다(버튼 · 빈 미리보기 없음)
    if (it.as_of) {
      const when = document.createElement("span");
      when.className = "flyer-when";
      when.textContent = String(it.as_of).slice(5).replace("-", "/");
      when.title = `기준일 ${String(it.as_of).slice(0, 10)}`;
      meta.append(when);
    }
    const elapsed = flyerElapsed(it.waiting_since);
    if (elapsed) {
      const span = document.createElement("span");
      span.className = "flyer-elapsed";
      span.textContent = elapsed;
      span.title = "확인 대기 시작부터 지난 시간";
      meta.append(span);
    }
  }
  info.append(title, meta);
  const btns = document.createElement("div");
  btns.className = "flyer-btns";
  const post = flyerLinkBtn("Threads 보기", flyerSafeThreads(it.threads_url), "post");
  if (post) btns.append(post);
  // 2026-12-31 FB — 배정 채널의 보기 버튼(티스토리·Pinterest·네이버) · Pinterest 는 핀 링크가 없으면 보드로
  const ch = String(it.deliver_channel || "");
  if (ch === "tistory" || ch === "naver") {
    const cb = flyerLinkBtn(CHANNEL_VIEW[ch], flyerSafePostUrl(it.posted_url, ch), "post", `${CHANNEL_LABEL[ch]}에서 게시물 보기`);
    if (cb) btns.append(cb);
  } else if (ch === "pinterest") {
    const pin = flyerSafePostUrl(it.posted_url, "pinterest");
    const cb = pin
      ? flyerLinkBtn(PINTEREST_VIEW, pin, "post", "Pinterest에서 핀 보기")
      : flyerLinkBtn(PINTEREST_BOARD_VIEW, PINTEREST_BOARD, "post", "Pinterest 보드(게시물 아님) 열기");
    if (cb) btns.append(cb);
  }
  const hub = flyerLinkBtn("허브 보기", it.hub_url === "hub.html" ? "hub.html" : "", "hub");
  if (hub) btns.append(hub);
  if (btns.children.length) info.append(btns);
  card.append(info);
  return card;
}

function renderFlyerRecent(recent) {
  const box = $("flyer-recent");
  const wrap = $("flyer-cards");
  if (!box || !wrap) return;
  wrap.replaceChildren();
  if (!recent.length) { box.classList.add("hidden"); return; }
  // 2026-12-31 FB — 쭉 나열 대신 게시일자별 묶음 머리글(건수 표시) + 그 아래 카드 그리드
  for (const g of flyerRecentGroups(recent)) {
    const day = document.createElement("div");
    day.className = "flyer-day";
    const name = document.createElement("strong");
    name.textContent = g.label;
    const count = document.createElement("span");
    count.textContent = `· ${g.items.length}건`;
    day.append(name, count);
    wrap.append(day);
    g.items.forEach((it) => wrap.append(flyerCard(it)));
  }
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
  // 2026-12-31 CD1 — '제휴사 확인값' 1장: 큰 숫자는 수익(값 있을 때만 초록, 없으면 회색 '미확인') · 작은 줄은 클릭
  const rev = flyerNumOrNull(fl.est_revenue_krw);
  const revEl = $("flyer-sum-revenue"), clickEl = $("flyer-sum-clicks");
  if (revEl) {
    revEl.textContent = flyerWon(fl.est_revenue_krw);
    revEl.classList.toggle("val-ok", rev !== null && rev > 0);
    revEl.classList.toggle("val-muted", rev === null || !(rev > 0));
  }
  if (clickEl) clickEl.textContent = `클릭 ${flyerNum(fl.partner_clicks)}`;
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
