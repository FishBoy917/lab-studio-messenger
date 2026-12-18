import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm";

// 매직링크를 눌러 돌아왔을 때의 결과는 supabase 클라이언트가 주소에서 지워 버리므로 먼저 담아 둔다.
const initialHash = window.location.hash;

const SUPABASE_URL = "https://odqxvjmllpmpbqgrdeyv.supabase.co";
const SUPABASE_KEY = "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk";

const supabase = createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true }
});

const $ = (id) => document.getElementById(id);
const statusLabels = {
  pending: "대기", in_progress: "진행 중", completed: "완료",
  on_hold: "보류", rejected: "반려"
};

// 직원 자리 — DB(agents)에 없는 경우에도 자리는 보이게 한다.
const AGENT_META = {
  ruda: { name: "루다", role: "비서실장", color: "#2b5bd7" },
  rogi: { name: "로기", role: "전산팀 · 스크립트/DB", color: "#0f766e" },
  cody: { name: "코디&프리랜서", role: "전산팀 · 프론트/대형파일 (임시 프리랜서)", color: "#0369a1" },
  moa: { name: "모아", role: "채널관리 · 소싱", color: "#7c3aed" },
  tori: { name: "토리", role: "인프라 · IoT 대리", color: "#c2410c" },
  mark: { name: "마크", role: "영상 검수 · Gemini", color: "#0e7490" },
  grok: { name: "그록", role: "보조 · 해외 트렌드", color: "#334155" }
};

const state = {
  session: null,
  tasks: [],
  messages: [],
  deliveries: [],
  office: [],
  dayStats: null,
  iot: null,
  carry: 0,             // 오늘 이전에 등록돼 아직 대기·진행인 업무 수(전광판 보조 표기용)
  traffic: null,
  trafficList: [],
  trafficSelected: null,
  counts: null,           // 제휴 등록 상품 수 · SNS 누적 게시 수 (channel_counts)
  iotCommands: [],        // 최근 원격 제어 8건
  seasonals: null,        // 계절 가전 자동화 스위치 4종 (iot_seasonal_switches)
  seasonBusy: false,
  iotSendBusy: false,
  iotVolume: 45,          // 빅스비 볼륨 슬라이더 값
  activeId: null,       // null = 전체 채널
  agentFilter: null,    // 사무실 카드 클릭 필터 (agent_key)
  channel: null,
  seq: 0,
  refreshTimer: null,
  tab: "office",
  dev: { items: [], loaded: false, updated: null, error: null, status: "all", scope: "all" }
};

// 트래픽 탭 기준 시간 선택 — 드롭다운을 바꾸면 그 스냅샷 기준으로 다시 그린다.
document.addEventListener("change", (e) => {
  if (e.target && e.target.id === "tr-snap") {
    state.trafficSelected = e.target.value;
    renderTraffic();
  }
});

/* ---------- 로그인 ---------- */
const EMAIL_COOLDOWN_SEC = 60;
let cooldownTimer = null;

function showLoginError(msg = "") { $("login-error").textContent = msg; }
function showLoginNotice(msg = "") { $("login-notice").textContent = msg; }

// Supabase 응답을 대표님이 바로 알아볼 수 있는 말로 바꾼다.
function describeAuthError(error) {
  const raw = String(error?.message ?? "").trim();
  const low = raw.toLowerCase();
  const code = String(error?.code || error?.error_code || "");
  const wait = raw.match(/after (\d+) seconds?/i);

  if (code === "over_email_send_rate_limit" || low.includes("email rate limit exceeded")) {
    return "메일 발송 한도를 넘었어요. 무료 기본 메일은 한 시간에 2통까지만 보낼 수 있습니다. " +
      "이미 받은 ‘Your sign-in link’ 메일의 링크를 누르면 바로 로그인되고, 새 링크가 필요하면 1시간 뒤에 다시 보내 주세요. 비밀번호로 로그인해도 됩니다.";
  }
  if (low.includes("for security purposes")) {
    return `방금 한 번 보냈습니다. ${wait ? wait[1] + "초" : "잠시"} 뒤에 다시 눌러 주세요.`;
  }
  if (low.includes("invalid login credentials") || code === "invalid_credentials") {
    return "이메일이나 비밀번호가 맞지 않습니다. 비밀번호 없이 ‘매직링크 보내기’로도 로그인할 수 있습니다.";
  }
  if (low.includes("not allowed") || code === "user_not_found" || low.includes("user not found")) {
    return "등록되지 않은 대표 이메일입니다. 주소를 정확히 입력해 주세요.";
  }
  if (low.includes("failed to fetch") || low.includes("networkerror")) {
    return "서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.";
  }
  return raw ? `로그인에 실패했습니다: ${raw}` : "로그인에 실패했습니다. 잠시 뒤 다시 시도해 주세요.";
}

function startCooldown() {
  const btn = $("magic");
  let left = EMAIL_COOLDOWN_SEC;
  btn.disabled = true;
  btn.textContent = `매직링크 보내기 (${left}초)`;
  clearInterval(cooldownTimer);
  cooldownTimer = setInterval(() => {
    left -= 1;
    if (left <= 0) {
      clearInterval(cooldownTimer);
      btn.disabled = false;
      btn.textContent = "매직링크 보내기";
      return;
    }
    btn.textContent = `매직링크 보내기 (${left}초)`;
  }, 1000);
}

// 매직링크를 열었지만 만료·사용됨·취소로 끝난 경우를 알려 준다.
function showLinkResult() {
  if (!initialHash || initialHash.length < 2) return;
  const p = new URLSearchParams(initialHash.replace(/^#/, ""));
  const code = p.get("error_code");
  if (!code) return;
  showLoginError(code === "otp_expired"
    ? "매직링크가 만료되었거나 이미 사용된 링크입니다. ‘매직링크 보내기’로 새 링크를 받아 주세요."
    : describeAuthError({ message: p.get("error_description") || code, code }));
  history.replaceState(null, "", window.location.pathname + window.location.search);
}

function setSignedIn(session) {
  state.session = session;
  const on = Boolean(session);
  $("login").classList.toggle("hidden", on);
  $("app").classList.toggle("hidden", !on);
  if (!on) {
    if (state.channel) { supabase.removeChannel(state.channel); state.channel = null; }
    setLive("off", "로그아웃");
    return;
  }
  $("account").textContent = session.user.email;
  if (!state.channel) subscribe();
  if (window.IotSpeakerLocal) window.IotSpeakerLocal.init({ supabase });
  // 탭 밖의 해시(옛 #affiliate 링크 등)는 사무실로 열고 주소도 #office 로 정리한다.
  setTab(initialHash.replace(/^#/, "") || "office");
  refreshAll();
  loadIotCommands();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  const password = $("password").value;
  if (!password) { showLoginError("비밀번호를 입력하거나 ‘매직링크 보내기’를 눌러 주세요."); return; }
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) showLoginError(describeAuthError(error));
});

$("magic").addEventListener("click", async () => {
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  if (!email) { showLoginError("대표 이메일을 입력해 주세요."); return; }
  if ($("magic").disabled) return;
  $("magic").disabled = true;
  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: { shouldCreateUser: false, emailRedirectTo: window.location.origin + window.location.pathname }
  });
  if (error) {
    $("magic").disabled = false;
    const wait = describeAuthError(error);
    showLoginError(wait);
    if (/^방금 한 번 보냈습니다/.test(wait)) startCooldown();
    return;
  }
  startCooldown();
  showLoginNotice(`${email} 으로 매직링크를 보냈습니다. 메일함(스팸함 포함)에서 ‘Sign in’ 링크를 눌러 주세요. 링크는 1시간 뒤 만료됩니다.`);
});

$("logout").addEventListener("click", async () => {
  await supabase.auth.signOut();
});

/* ---------- 실시간 ---------- */
function setLive(kind, text) {
  const el = $("live");
  el.classList.toggle("on", kind === "on");
  el.classList.toggle("err", kind === "err");
  $("live-text").textContent = text;
}

function subscribe() {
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

function scheduleRefresh() {
  clearTimeout(state.refreshTimer);
  state.refreshTimer = setTimeout(() => refreshAll(), 120);
}

// 오늘(KST) 0시를 UTC ISO 문자열로 — 서버 get_day_stats 와 같은 하루 경계(자정~현재)를 쓴다.
function kstDayStartIso() {
  const kst = new Date(Date.now() + 9 * 3600 * 1000);
  const start = new Date(Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth(), kst.getUTCDate()) - 9 * 3600 * 1000);
  return start.toISOString();
}

/* ---------- 데이터 ---------- */
async function refreshAll() {
  const seq = ++state.seq;
  const [tasks, feed, failed, office, day, iot, traffic, carry, counts, seasonRows] = await Promise.all([
    supabase.from("tasks").select("id,title,description,status,assignee,created_at,updated_at")
      .order("updated_at", { ascending: false }).limit(100),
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

function renderDayStats() {
  const s = state.dayStats;
  const dateEl = $("day-date");
  if (!s) {
    dateEl.textContent = "KST";
    $("d-progress").textContent = "-";
    $("d-closed-sub").textContent = "완료·반려";
    return;
  }
  const d = new Date(`${s.day_kst}T00:00:00+09:00`);
  dateEl.textContent = `${d.getMonth() + 1}/${d.getDate()} (${'일월화수목금토'[d.getDay()]}) KST`;
  $("d-progress").textContent = s.in_progress ?? 0;
  const any = s.closed_any ?? 0;
  $("d-closed-sub").textContent = any > (s.closed ?? 0) ? `오늘 완료 처리 ${any}건` : "완료·반려";
}

// '오늘 현황' 전광판 — 네 숫자 모두 오늘(KST) 등록된 지시 기준으로 맞춘다.
// 전체·진행·종료는 서버(get_day_stats) 값을 그대로 쓰고, 대기는 '전체 - 진행 - 종료'로 계산한다.
// 상태는 pending/in_progress/completed/rejected/on_hold 다섯 가지뿐이라 보류(on_hold)까지 대기에 묶여
// 대기 + 진행 + 종료 = 전체 가 어떤 상태가 섞여도 정확히 맞는다.
function renderStats() {
  const s = state.dayStats;
  const start = Date.parse(kstDayStartIso());
  const today = state.tasks.filter((t) => Date.parse(t.created_at) >= start);

  const created = s ? Number(s.created ?? 0) : today.length;
  const active = s ? Number(s.in_progress ?? 0) : today.filter((t) => t.status === "in_progress").length;
  const closed = s
    ? Number(s.closed ?? 0)
    : today.filter((t) => t.status === "completed" || t.status === "rejected").length;
  const pending = Math.max(0, created - active - closed);

  $("d-created").textContent = created;
  $("c-pending").textContent = pending;
  $("c-active").textContent = active;
  $("d-closed").textContent = closed;

  // 전날 이월된 대기·진행은 큰 숫자를 흔들지 않고 옅은 보조 글씨로만 알린다(0이면 표기 없음).
  const carryEl = $("c-pending-carry");
  if (carryEl) {
    const carry = Number(state.carry ?? 0);
    carryEl.textContent = carry > 0 ? `이월 +${carry}` : "";
    carryEl.hidden = carry <= 0;
  }
  $("c-failed").textContent = state.deliveries.length;
  $("d-count").textContent = state.deliveries.length ? `(${state.deliveries.length})` : "";
}

/* ---------- 탭 ---------- */
// 관제실은 4탭이다(2026-12-17 '개발현황' 임시 추가). 제휴 카드 생성기는 affiliate.html 로 따로 있다.
const TABS = ["office", "traffic", "iot", "dev", "gems"];const KPI_MAP=[['d-created','all','전체'],['c-pending','pending','대기'],['c-active','in_progress','진행'],['d-closed','closed','종료']];function kpiRows(k){const s=Date.parse(kstDayStartIso());const t=state.tasks.filter((x)=>Date.parse(x.created_at)>=s);if(k==='all')return t;if(k==='closed')return t.filter((x)=>x.status==='completed'||x.status==='rejected');if(k==='in_progress')return t.filter((x)=>x.status==='in_progress');return t.filter((x)=>x.status==='pending'||x.status==='on_hold');}function openKpi(k, label) {
  const rows = kpiRows(k);
  const wrap = document.createElement("div");
  wrap.style.cssText = "position:fixed;inset:0;z-index:80;background:rgba(15,23,42,.55);padding:24px 12px;overflow:auto";
  wrap.addEventListener("click", (e) => { if (e.target === wrap) wrap.remove(); });
  const box = document.createElement("div");
  box.style.cssText = "max-width:640px;margin:0 auto;background:#fff;color:#0f172a;border-radius:14px;padding:14px;box-shadow:0 12px 32px rgba(0,0,0,.35)";
  const bar = document.createElement("div");
  bar.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px";
  const head = document.createElement("div");
  head.style.cssText = "font-weight:700;color:#0f172a;font-size:15px";
  head.textContent = "오늘 현황 " + label + " " + rows.length + "건";
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "닫기";
  close.style.cssText = "border:0;background:#eef2f7;color:#0f172a;border-radius:8px;padding:4px 10px;font-size:13px;cursor:pointer";
  close.addEventListener("click", () => wrap.remove());
  bar.appendChild(head);
  bar.appendChild(close);
  box.appendChild(bar);
  for (const t of rows) {
    const b = document.createElement("button");
    b.type = "button";
    b.style.cssText = "display:block;width:100%;text-align:left;padding:9px 4px;border:0;border-top:1px solid #e5e7eb;background:none;color:#0f172a;font:inherit;font-size:14px;line-height:1.45;cursor:pointer";
    b.textContent = t.title + " · " + (t.assignee || "-") + " · " + t.status;
    b.addEventListener("click", () => { wrap.remove(); selectThread(t.id); });
    box.appendChild(b);
  }
  if (!rows.length) {
    const p = document.createElement("p");
    p.style.cssText = "color:#475569;font-size:14px;margin:10px 2px";
    p.textContent = "해당 상태 작업이 없습니다";
    box.appendChild(p);
  }
  wrap.appendChild(box);
  document.body.appendChild(wrap);
}for(const k of KPI_MAP){const el=$(k[0])&&$(k[0]).closest('.kpi-item');if(!el)continue;el.style.cursor='pointer';el.tabIndex=0;el.setAttribute('role','button');el.addEventListener('click',()=>openKpi(k[1],k[2]));}

const GEMS = ["👦 아들 상담", "✉️ 이메일", "🏠 가전·집안", "🎣 낚시", "🗓️ 데이 매니저", "🎬 유튜브", "🛒 커머스", "⚖️ 법률·행정"];
let activeGem = "";

// 💎 Gems 는 개인 대화다 — 사내 메신저(전체·직원별 피드)에는 절대 올리지 않는다.
// 질문은 `[💎 이름] 내용`, 워커 답장도 같은 태그로 저장되므로, 이 태그가 붙은 글은
// Gems 탭 안에서만 보여 주고 일반 피드에서는 걸러 낸다.
const GEM_TAG_RE = /^\s*\[💎\s*([^\]]+)\]\s*/;
function gemTagOf(body) {
  const m = String(body || "").match(GEM_TAG_RE);
  return m ? m[1].trim() : "";
}
function gemBody(body) {
  return String(body || "").replace(GEM_TAG_RE, "");
}
function isGemMessage(m) {
  return GEM_TAG_RE.test(String(m?.body || ""));
}

function gemNode(tag, style, text) {
  const el = document.createElement(tag);
  if (style) el.style.cssText = style;
  if (text != null) el.textContent = text;
  return el;
}

function gemLog(text, who, label) {
  const log = $("gem-log");
  if (!log) return;
  const mine = who === "me";
  const row = gemNode("div",
    "padding:8px 10px;border-radius:10px;margin:6px 0;font-size:14px;line-height:1.5;max-width:92%;white-space:pre-wrap;" +
    (mine ? "background:#2563eb;color:#fff;margin-left:auto"
          : "background:#1e293b;color:#e2e8f0;border:1px solid #334155"), label ? label + ": " + text : text);
  log.appendChild(row);
  log.scrollTop = log.scrollHeight;
}

async function gemAgentNames() {
  const res = await supabase.from("agents").select("id,display_name");
  const names = {};
  for (const a of (res.data || [])) names[a.id] = a.display_name;
  return names;
}

async function gemHistory(name) {
  const res = await supabase
    .from("messages")
    .select("id,sender_type,sender_id,created_at,body")
    .like("body", "[💎%")
    .order("created_at", { ascending: true })
    .limit(300);
  if (res.error) return [];
  return (res.data || []).filter((m) => gemTagOf(m.body) === name);
}

async function loadGemHistory() {
  const log = $("gem-log");
  if (!log || !activeGem) return;
  log.replaceChildren();
  gemLog(activeGem + " Gem입니다. 질문을 적고 전송을 누르면 담당 직원이 답합니다.\n" +
    "이 대화는 💎 Gems 탭에만 남고 사내 메신저에는 올라가지 않습니다.", "sys");
  const rows = await gemHistory(activeGem);
  if (!rows.length) return;
  const names = await gemAgentNames();
  for (const m of rows) {
    const mine = m.sender_type === "representative";
    gemLog(gemBody(m.body), mine ? "me" : "sys", mine ? "" : (names[m.sender_id] || "직원"));
  }
}

async function openGemChat(name) {
  activeGem = name;
  const card = $("gem-chat");
  if (!card) return;
  card.classList.remove("hidden");
  const title = $("gem-chat-title");
  if (title) title.textContent = "💎 " + name + " 대화";
  const input = $("gem-input");
  if (input) { input.value = ""; input.focus(); }
  await loadGemHistory();
}

async function sendGem() {
  const input = $("gem-input");
  if (!input || !activeGem) return;
  const text = input.value.trim();
  if (!text) return;
  const btn = $("gem-send");
  if (btn) btn.disabled = true;
  gemLog(text, "me");
  input.value = "";
  const sent = new Date().toISOString();
  const res = await supabase.rpc("send_message", { p_task_id: null, p_body: "[💎 " + activeGem + "] " + text });
  if (res.error) {
    gemLog("전송 실패: " + res.error.message, "sys");
    if (btn) btn.disabled = false;
    return;
  }
  gemLog("전송했습니다. 담당 직원 답장을 기다립니다…", "sys");
  let tries = 0;
  const poll = async () => {
    tries += 1;
    const rows = await gemHistory(activeGem);
    const answers = rows.filter((m) => m.sender_type === "agent" &&
      Date.parse(m.created_at) > Date.parse(sent));
    if (answers.length) {
      const names = await gemAgentNames();
      for (const m of answers) gemLog(gemBody(m.body), "sys", names[m.sender_id] || "직원");
      if (btn) btn.disabled = false;
      return;
    }
    if (tries < 12) { setTimeout(poll, 3000); return; }
    gemLog("아직 답장이 없습니다. 잠시 뒤 다시 열면 남아 있습니다.", "sys");
    if (btn) btn.disabled = false;
  };
  setTimeout(poll, 3000);
}

function ensureGemsTab() {
  if ($("tab-gems")) return;
  const sec = document.createElement("section");
  sec.id = "tab-gems";
  sec.className = "tabpane hidden";
  const page = document.createElement("div");
  page.className = "page";
  const bar = document.createElement("div");
  bar.className = "page-bar";
  bar.appendChild(gemNode("h2", null, "💎 내 Gems 8종"));
  const grid = gemNode("div", "display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px");
  grid.id = "gems-cards";
  page.appendChild(bar);
  page.appendChild(grid);
  const chat = gemNode("div", "margin-top:14px;border:1px solid #334155;border-radius:12px;padding:10px;background:#0f172a");
  chat.id = "gem-chat";
  chat.className = "hidden";
  const chatTitle = gemNode("div", "font-weight:700;font-size:14px;color:#e2e8f0;margin-bottom:6px");
  chatTitle.id = "gem-chat-title";
  chat.appendChild(chatTitle);
  const log = gemNode("div", "max-height:240px;overflow:auto;display:flex;flex-direction:column;gap:4px");
  log.id = "gem-log";
  chat.appendChild(log);
  const row = gemNode("div", "display:flex;gap:6px;margin-top:8px");
  const input = gemNode("input", "flex:1;padding:8px 10px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#e2e8f0;font-size:14px");
  input.id = "gem-input";
  input.placeholder = "질문을 입력하세요";
  const send = gemNode("button", null, "전송");
  send.id = "gem-send";
  send.type = "button";
  send.style.cssText = "border:0;border-radius:8px;background:#2563eb;color:#fff;padding:8px 14px;font-size:14px;cursor:pointer";
  send.addEventListener("click", sendGem);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendGem(); } });
  row.appendChild(input);
  row.appendChild(send);
  chat.appendChild(row);
  page.appendChild(chat);
  sec.appendChild(page);
  $("tab-dev").parentElement.appendChild(sec);
  const btn = gemNode("button", null, "💎 Gems");
  btn.id = "tab-btn-gems";
  btn.type = "button";
  btn.className = "tab";
  btn.dataset.tab = "gems";
  btn.addEventListener("click", () => setTab("gems"));
  const nav = document.querySelector(".tabs");
  if (nav) nav.appendChild(btn);
  for (const g of GEMS) {
    const c = gemNode("button", null, g);
    c.type = "button";
    c.className = "card";
    c.style.cssText = "text-align:left;padding:10px 12px";
    c.addEventListener("click", () => openGemChat(g));
    grid.appendChild(c);
  }
}
ensureGemsTab();

function setTab(name, { updateHash = true } = {}) {
  state.tab = TABS.includes(name) ? name : "office";
  $("tab-office").classList.toggle("hidden", state.tab !== "office");
  $("tab-traffic").classList.toggle("hidden", state.tab !== "traffic");
  $("tab-iot").classList.toggle("hidden", state.tab !== "iot");
  $("tab-week")?.classList.toggle("hidden", state.tab !== "week");
  $("tab-dev")?.classList.toggle("hidden", state.tab !== "dev");
  $("tab-gems")?.classList.toggle("hidden", state.tab !== "gems");
  for (const btn of document.querySelectorAll(".tab")) {
    const on = btn.dataset.tab === state.tab;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  }
  // 탭 바는 어떤 경우에도 감추지 않는다(예전 #affiliate 숨김 로직 제거).
  document.querySelector(".tabs")?.classList.remove("hidden");
  if (updateHash) history.replaceState(null, "", `#${state.tab}`);
  if (state.tab === "iot") {
    renderIot();
    if (window.IotSpeakerLocal) window.IotSpeakerLocal.refresh();
    if (!state.iotCommands.length) loadIotCommands();
  }
  if (state.tab === "traffic") renderTraffic();
  if (state.tab === "week") {
    if (typeof window.scheduleModule !== 'undefined' && window.scheduleModule.renderSchedule) {
      window.scheduleModule.renderSchedule();
    }
  }
  if (state.tab === "dev") renderDev();
}

for (const btn of document.querySelectorAll(".tab")) {
  btn.addEventListener("click", () => setTab(btn.dataset.tab));
}

/* ---------- 탭 4 — 💻 개발현황 (임시) ---------- */
// 상태·제목은 Supabase tasks(담당 로기)에서 실시간으로 읽고, 구분·개발 목적·검수담당·진행율·기간과
// tasks에 아직 안 들어간 과거 완료 이력은 ./dev-status.json 으로 보완한다.
const DEV_SCOPE_CLASS = { "전체": "s-all", "부서": "s-dept", "개인": "s-personal" };
const DEV_STATUS_RANK = { completed: 0, in_progress: 1, pending: 2, on_hold: 3, rejected: 4 };

async function loadDevMeta() {
  try {
    const res = await fetch("./dev-status.json", { cache: "no-cache" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.dev.items = Array.isArray(data.items) ? data.items : [];
    state.dev.updated = data.updated || null;
    state.dev.error = null;
  } catch (e) {
    state.dev.items = [];
    state.dev.error = String(e?.message ?? e);
  }
  state.dev.loaded = true;
  renderDev();
}

function devIsRogi(t) {
  // 전산팀(로기·코디) 담당 개발건
  return /(로기|코디|rogi|cody)/i.test(String(t?.assignee ?? ""));
}

function devFirstLine(text, max = 130) {
  const line = String(text ?? "").replace(/\s+/g, " ").trim();
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

// 대장(JSON)과 Supabase 실시간 값을 한 줄로 합친다. 대장에 없는 새 작업도 기본값으로 보여 준다.
function devRows() {
  const rows = state.dev.items.map((it, i) => ({ ...it, order: i }));
  const byTask = new Map();
  for (const r of rows) if (r.task) byTask.set(String(r.task).slice(0, 8), r);
  const seen = new Set();
  for (const t of state.tasks) {
    const key = String(t.id ?? "").slice(0, 8);
    const known = byTask.get(key);
    if (!known) continue;
    known.title = t.title;
    known.dbStatus = t.status;
    seen.add(key);
  }
  for (const t of state.tasks) {
    const key = String(t.id ?? "").slice(0, 8);
    if (!devIsRogi(t) || seen.has(key)) continue;
    rows.push({
      code: "NEW", name: t.title, scope: "부서", purpose: devFirstLine(t.description),
      reviewer: "루다", progress: 0, period: String(t.created_at ?? "").slice(0, 10),
      task: key, dbStatus: t.status, order: 900 + rows.length
    });
  }
  for (const r of rows) {
    const db = r.dbStatus || r.status || "pending";
    // Supabase 값이 실제와 어긋나 대장이 정정한 건(예: 이미 배포된 12-14 건)
    r.stale = Boolean(r.statusOverride && db !== r.statusOverride);
    r.status = r.stale ? r.statusOverride : db;
    r.progress = r.status === "completed" ? 100 : (Number(r.progress) || 0);
    if (!r.scope) r.scope = "부서";
    if (!r.name) r.name = r.title || "";
  }
  const rank = (s) => (s in DEV_STATUS_RANK ? DEV_STATUS_RANK[s] : 9);
  rows.sort((a, b) => rank(a.status) - rank(b.status) || (a.order ?? 999) - (b.order ?? 999));
  return rows;
}

function devCell(label, cls) {
  const td = document.createElement("td");
  td.dataset.label = label;
  const wrap = document.createElement("span");
  wrap.className = cls ? `c ${cls}` : "c";
  td.append(wrap);
  return { td, wrap };
}

function renderDev() {
  const tbody = $("dev-rows");
  if (!tbody) return;
  const rows = devRows();
  const counts = { all: rows.length, completed: 0, in_progress: 0, pending: 0, on_hold: 0, rejected: 0 };
  for (const r of rows) counts[r.status] = (counts[r.status] || 0) + 1;
  const wait = counts.pending + counts.on_hold;

  const setNum = (id, v) => { const el = $(id); if (el) el.textContent = String(v); };
  setNum("dev-s-all", counts.all);
  setNum("dev-s-done", counts.completed);
  setNum("dev-s-ing", counts.in_progress);
  setNum("dev-s-wait", wait);
  setNum("dev-c-all", counts.all);
  setNum("dev-c-done", counts.completed);
  setNum("dev-c-ing", counts.in_progress);
  setNum("dev-c-wait", wait);
  const badge = $("tab-dev-badge");
  if (badge) badge.textContent = counts.in_progress + wait > 0 ? ` ${counts.in_progress + wait}` : "";

  for (const btn of document.querySelectorAll("#dev-filters button.dev-f")) {
    const on = btn.dataset.kind === "status" ? state.dev.status === btn.dataset.v : state.dev.scope === btn.dataset.v;
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  }

  const shown = rows.filter((r) => {
    const st = state.dev.status;
    const okStatus = st === "all" || r.status === st || (st === "pending" && r.status === "on_hold");
    const okScope = state.dev.scope === "all" || r.scope === state.dev.scope;
    return okStatus && okScope;
  });

  const meta = $("dev-filter-meta");
  if (meta) {
    const kst = new Date(Date.now() + 9 * 3600 * 1000);
    const stamp = `${String(kst.getUTCMonth() + 1).padStart(2, "0")}-${String(kst.getUTCDate()).padStart(2, "0")} ${String(kst.getUTCHours()).padStart(2, "0")}:${String(kst.getUTCMinutes()).padStart(2, "0")}`;
    const src = state.dev.items.length ? "Supabase 실시간 + 대장 보완" : "Supabase 실시간";
    meta.textContent = `표시 ${shown.length} / 전체 ${counts.all}건 · ${src} · 기준 ${stamp} KST`;
  }

  tbody.replaceChildren();
  for (const r of shown) {
    const tr = document.createElement("tr");

    const id = devCell("ID", "dev-id");
    const code = document.createElement("span");
    code.className = "code";
    code.textContent = r.code || "—";
    id.wrap.append(code);
    if (r.task) {
      const key = document.createElement("small");
      key.textContent = r.task;
      id.wrap.append(key);
    }
    tr.append(id.td);

    const nm = devCell("프로그램", "dev-name");
    nm.wrap.append(document.createTextNode(r.name));
    const pill = document.createElement("span");
    pill.className = `pill ${r.status}`;
    pill.textContent = statusLabels[r.status] ?? r.status;
    nm.wrap.append(pill);
    tr.append(nm.td);

    const sc = devCell("구분", "");
    const scope = document.createElement("span");
    scope.className = `dev-scope ${DEV_SCOPE_CLASS[r.scope] ?? ""}`.trim();
    scope.textContent = r.scope;
    sc.wrap.append(scope);
    tr.append(sc.td);

    const pu = devCell("개발 목적", "dev-purpose");
    pu.wrap.append(document.createTextNode(r.purpose || "—"));
    if (r.note) {
      const note = document.createElement("small");
      note.className = "dev-note";
      note.textContent = r.note;
      pu.wrap.append(note);
    }
    tr.append(pu.td);

    const rv = devCell("검수담당", "dev-reviewer");
    rv.wrap.textContent = r.reviewer || "—";
    tr.append(rv.td);

    const pr = devCell("진행율", "dev-prog");
    const pct = document.createElement("b");
    pct.textContent = `${r.progress}%`;
    const bar = document.createElement("span");
    bar.className = r.progress >= 100 ? "dev-bar done" : "dev-bar";
    const fill = document.createElement("i");
    fill.style.width = `${Math.max(0, Math.min(100, r.progress))}%`;
    bar.append(fill);
    pr.wrap.append(pct, bar);
    tr.append(pr.td);

    const pd = devCell("기간", "dev-period");
    pd.wrap.textContent = r.period || "—";
    tr.append(pd.td);

    tbody.append(tr);
  }
  $("dev-empty")?.classList.toggle("hidden", shown.length > 0);
}

onEl("dev-filters", "click", (e) => {
  const btn = e.target.closest("button.dev-f");
  if (!btn) return;
  if (btn.dataset.kind === "status") state.dev.status = btn.dataset.v;
  else if (btn.dataset.kind === "scope") state.dev.scope = btn.dataset.v;
  renderDev();
});

onEl("dev-refresh", "click", () => refreshAll());

loadDevMeta();

/* ---------- IoT 원격 제어 입력기 ---------- */
// 옛 HTML이 브라우저 캐시에 남아 있는 동안에도 이 스크립트가 죽지 않도록, 요소가 있을 때만 건다.
function onEl(id, event, handler) {
  const el = $(id);
  if (el) el.addEventListener(event, handler);
  return el;
}

onEl("life-btns", "click", (e) => {
  const btn = e.target.closest("button[data-mode]");
  if (!btn || btn.disabled || state.iotSendBusy) return;
  const mode = IOT_LIFE_MODES.find((m) => m.key === btn.dataset.mode);
  if (!mode) return;
  
  // 2-step confirmation for away/home/sleep modes
  const needsConfirm = ["away", "home", "sleep"].includes(mode.key);
  if (needsConfirm && !btn.dataset.confirmed) {
    btn.dataset.confirmed = "true";
    btn.classList.add("confirm");
    const origText = btn.textContent;
    btn.textContent = `${mode.label} (한 번 더)`;
    setTimeout(() => {
      delete btn.dataset.confirmed;
      btn.classList.remove("confirm");
      btn.textContent = origText;
    }, 3000);
    return;
  }
  
  delete btn.dataset.confirmed;
  btn.classList.remove("confirm");
  sendIotCommand("life_mode", { mode: mode.key, label: mode.label }, `${mode.label} 모드`);
});

onEl("seq-btns", "click", (e) => {
  const btn = e.target.closest("button[data-target]");
  if (!btn || btn.disabled || state.iotSendBusy) return;
  toggleIotDevice(btn.dataset.target, btn.dataset.power === "true");
});

onEl("season-list", "click", (e) => {
  const btn = e.target.closest("button.season-row[data-key]");
  if (!btn || btn.disabled || state.seasonBusy) return;
  toggleIotSeasonal(btn.dataset.key, btn.getAttribute("aria-checked") !== "true");
});

onEl("spk-presets", "click", (e) => {
  const btn = e.target.closest("button[data-vol]");
  if (!btn || btn.disabled || state.iotSendBusy) return;
  state.iotVolume = Number(btn.dataset.vol);
  renderIotControls();
  sendIotCommand("speaker_volume", { volume: state.iotVolume, label: `볼륨 ${state.iotVolume}%` }, `빅스비 볼륨 ${state.iotVolume}%`);
});

onEl("spk-range", "input", (e) => {
  state.iotVolume = Number(e.target.value);
  const label = $("spk-val");
  if (label) label.textContent = `${state.iotVolume}%`;
  for (const btn of document.querySelectorAll("#spk-presets button")) {
    btn.classList.toggle("on", Number(btn.dataset.vol) === state.iotVolume);
  }
});

onEl("spk-apply", "click", () => {
  if (state.iotSendBusy) return;
  sendIotCommand("speaker_volume", { volume: state.iotVolume, label: `볼륨 ${state.iotVolume}%` }, `빅스비 볼륨 ${state.iotVolume}%`);
});

onEl("spk-stop", "click", () => {
  if (state.iotSendBusy) return;
  sendIotCommand("speaker_stop", { label: "재생 정지" }, "빅스비 재생 정지");
});

/* ---------- 가상 사무실 ---------- */
function minutesSince(iso) {
  if (!iso) return Infinity;
  return (Date.now() - new Date(iso).getTime()) / 60000;
}

// 상태는 DB(agents.status)가 정답이다. '작업 중'은 DB가 30분 뒤 자동으로 '대기'로 내린다.
// status 값이 없는 옛 응답일 때만 마지막 메시지 시각으로 짐작한다.
function agentStatus(row) {
  const st = row && row.status;
  if (st === "working") return { cls: "working", label: "작업 중" };
  if (st === "always") return { cls: "working", label: "가동 중" };
  if (st === "offline") return { cls: "away", label: "오프라인" };
  if (st === "idle") return { cls: "", label: "대기" };

  const diff = minutesSince(row && row.last_at);
  if (!Number.isFinite(diff)) return { cls: "", label: "대기" };
  if (diff <= 20) return { cls: "working", label: "작업 중" };
  if (diff <= 240) return { cls: "away", label: "자리 비움" };
  return { cls: "", label: "대기" };
}

function shortWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const time = d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return `오늘 ${time}`;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `어제 ${time}`;
  return d.toLocaleDateString("ko-KR", { month: "numeric", day: "numeric" }) + " " + time;
}

// 사무실 말풍선은 '잘리지 않는 1~2줄 요약'으로 보여 준다.
// CSS로 잘라내면 말줄임(...)이 생기므로, 문장부호·띄어쓰기 경계에서 미리 줄여 넣는다.
function summarize(text, max = 52) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  if (!s) return "";
  if (s.length <= max) return s;
  const cut = s.slice(0, max);
  const at = Math.max(cut.lastIndexOf(" "), cut.lastIndexOf("."), cut.lastIndexOf(","), cut.lastIndexOf("·"));
  const base = at > max * 0.6 ? cut.slice(0, at) : cut;
  return base.replace(/[.,·]+$/, "") + "…";
}

function normName(v) {
  return String(v || "").replace(/\s+/g, "").toLowerCase();
}

// 지시의 담당(assignee)이 이 직원인지 — 이름·에이전트 키 어느 쪽으로 적혀도 잡는다.
function taskOfAgent(task, row) {
  const who = normName(task.assignee);
  if (!who) return false;
  const names = [row.display_name, AGENT_META[row.agent_key]?.name, row.agent_key].map(normName).filter(Boolean);
  return names.some((n) => who === n || who.includes(n) || n.includes(who));
}

function visibleTasks() {
  if (!state.agentFilter) return state.tasks;
  const row = state.office.find((r) => r.agent_key === state.agentFilter)
    ?? { agent_key: state.agentFilter, display_name: AGENT_META[state.agentFilter]?.name || state.agentFilter };
  return state.tasks.filter((t) => taskOfAgent(t, row));
}

function toggleAgentFilter(row) {
  state.agentFilter = state.agentFilter === row.agent_key ? null : row.agent_key;
  $("desk-clear").classList.toggle("hidden", !state.agentFilter);
  renderOffice();
  renderThreads();
}

$("desk-clear").addEventListener("click", () => {
  state.agentFilter = null;
  $("desk-clear").classList.add("hidden");
  renderOffice();
  renderThreads();
});

function renderOffice() {
  const root = $("desks");
  root.replaceChildren();
  const rows = state.office.length
    ? state.office
    : Object.keys(AGENT_META).map((key) => ({ agent_key: key, display_name: AGENT_META[key].name || key, last_body: null, last_at: null, today_count: 0 }));

  let todayTotal = 0;
  const byStatus = { working: 0, always: 0, idle: 0 };
  for (const row of rows) {
    const meta = AGENT_META[row.agent_key] ?? { role: "직원", color: "#475569" };
    const st = agentStatus(row);
    const count = Number(row.today_count || 0);
    todayTotal += count;
    if (st.label === "작업 중") byStatus.working += 1;
    else if (st.label === "가동 중") byStatus.always += 1;
    else byStatus.idle += 1;

    const card = document.createElement("div");
    card.className = "desk" + (state.agentFilter === row.agent_key ? " active" : "");
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    card.setAttribute("aria-pressed", state.agentFilter === row.agent_key ? "true" : "false");
    card.title = `${row.display_name} — 눌러서 이 직원 지시만 보기`;
    card.addEventListener("click", () => toggleAgentFilter(row));
    card.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleAgentFilter(row); }
    });

    const who = document.createElement("div");
    who.className = "who";
    const av = document.createElement("div");
    av.className = "avatar";
    av.style.background = `linear-gradient(140deg, ${meta.color}, ${meta.color}cc)`;
    av.textContent = (row.display_name || "?").slice(0, 1);
    const box = document.createElement("div");
    box.style.minWidth = "0";
    const nm = document.createElement("div");
    nm.className = "nm";
    nm.textContent = row.display_name || "";
    const role = document.createElement("div");
    role.className = "role";
    role.textContent = meta.role;
    box.append(nm, role);

    const stateAt = st.cls === "working" && row.status_at ? row.status_at : row.last_at;
    const stBox = document.createElement("div");
    stBox.className = "st";
    const stRow = document.createElement("b");
    stRow.className = st.cls === "working" ? "st-working" : (st.cls === "away" ? "st-away" : "");
    const dot = document.createElement("span");
    dot.className = `dot ${st.cls}`;
    stRow.append(dot, document.createTextNode(st.label));
    const stMeta = document.createElement("em");
    stMeta.textContent = count ? `오늘 ${count}건${stateAt ? ` · ${shortWhen(stateAt).replace("오늘 ", "")}` : ""}` : (stateAt ? shortWhen(stateAt) : "");
    stBox.append(stRow, stMeta);

    who.append(av, box, stBox);

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    const speech = row.status_note || row.last_body || "";
    bubble.textContent = summarize(speech) || "아직 남긴 말이 없습니다.";
    if (speech) bubble.title = speech;

    card.append(who, bubble);
    root.append(card);
  }

  // 마지막 칸: 사무실 요약 타일 (빈 칸을 매워 5명이 정갈하게 보이도록)
  const tile = document.createElement("div");
  tile.className = "desk-summary";
  const th = document.createElement("h3");
  th.textContent = "오늘 사무실";
  tile.append(th);
  const lines = [
    ["작업 중", byStatus.working, "working"],
    ["가동 중", byStatus.always, "working"],
    ["대기", byStatus.idle, ""]
  ];
  for (const [label, value, cls] of lines) {
    const line = document.createElement("div");
    line.className = "line";
    const left = document.createElement("span");
    left.className = "d";
    const d = document.createElement("span");
    d.className = `dot ${cls}`;
    left.append(d, document.createTextNode(label));
    const val = document.createElement("b");
    val.textContent = `${value}명`;
    line.append(left, val);
    tile.append(line);
  }
  if (todayTotal) {
    const line = document.createElement("div");
    line.className = "line";
    const left = document.createElement("span");
    left.textContent = "직원 메시지";
    const val = document.createElement("b");
    val.textContent = `${todayTotal}건`;
    line.append(left, val);
    tile.append(line);
  }
  root.append(tile);

  const bits = [];
  if (todayTotal) bits.push(`직원 메시지 오늘 ${todayTotal}건`);
  if (state.agentFilter) {
    const name = rows.find((r) => r.agent_key === state.agentFilter)?.display_name || state.agentFilter;
    bits.push(`${name} 지시 ${visibleTasks().length}건만 보는 중`);
  }
  $("office-meta").textContent = bits.join(" · ") || "새 메시지는 새로고침 없이 갱신";
}

/* ---------- 채널 트래픽 ---------- */
const CHANNEL_COLORS = { gakkeum: "#16a34a", vector: "#2b5bd7", lighthouse: "#c2410c", comma: "#7c3aed", nyunkkambbak: "#0e7490", commafinds: "#be185d" };

// 영상 막대 색은 채널이 아니라 '조회수가 어디까지 갔나'로 읽는다. 위에서부터 먼저 맞는 구간을 쓴다.
const VIEW_BANDS = [
  { key: "hit", min: 3000, from: "#dc2626", to: "#ef4444" }, // 폭발
  { key: "up", min: 1000, from: "#ea580c", to: "#f59e0b" }, // 상승
  { key: "good", min: 500, from: "#2563eb", to: "#60a5fa" }, // 좋음
  { key: "start", min: 0, from: "#94a3b8", to: "#cbd5e1" }, // 시작
];

function viewBand(views) {
  const n = Number(views || 0);
  return VIEW_BANDS.find((b) => n >= b.min) || VIEW_BANDS[VIEW_BANDS.length - 1];
}

function viewBandBg(views) {
  const band = viewBand(views);
  return `linear-gradient(90deg, ${band.from}, ${band.to})`;
}

// 스냅샷 시각을 KST 날짜·분으로 바꿔 '전일 같은 시간대'를 찾는 데 쓴다.
function kstInfo(iso) {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return null;
  const k = new Date(t.getTime() + 9 * 3600 * 1000);
  return {
    key: k.toISOString().slice(0, 10),
    minutes: k.getUTCHours() * 60 + k.getUTCMinutes(),
    month: k.getUTCMonth() + 1,
    day: k.getUTCDate()
  };
}

function kstLabel(iso) {
  const k = kstInfo(iso);
  if (!k) return "-";
  return `${k.month}/${k.day} ${String(Math.floor(k.minutes / 60)).padStart(2, "0")}:${String(k.minutes % 60).padStart(2, "0")}`;
}

function hhmm(iso) {
  const k = kstInfo(iso);
  return k ? String(Math.floor(k.minutes / 60)).padStart(2, "0") + ":" + String(k.minutes % 60).padStart(2, "0") : "-";
}

// 영상 게시 경과일 — 기준일은 선택한 스냅샷의 KST 날짜(스냅샷이 없으면 KST 오늘).
// 예) 12/13 게시 · 12/14 기준 = D+1, 당일 게시 = D+0
function kstTodayKey() {
  return new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

function publishedAge(publishedAt, baseKey) {
  const pub = String(publishedAt || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(pub) || !baseKey) return null;
  const from = Date.parse(`${pub}T00:00:00Z`);
  const to = Date.parse(`${baseKey}T00:00:00Z`);
  if (Number.isNaN(from) || Number.isNaN(to)) return null;
  const days = Math.round((to - from) / 86400000);
  if (days < 0) return null;   // 기준일보다 나중에 올라간 영상이면 배지를 달지 않는다
  return { pub, days, label: `D+${days}` };
}

// 비교 기준 — 전일(어제) 같은 시간대(±3시간)에서 가장 가까운 스냅샷을 먼저 찾고,
// 없으면 같은 날 직전 스냅샷으로 대신한다(라벨에 '전일'/'직전'을 그대로 적어 오해가 없게).
function pickBaseRow(rows, selected) {
  const cur = kstInfo(selected.captured_at);
  if (!cur) return null;
  const dayMs = 86400000;
  const prevKey = new Date(new Date(`${cur.key}T00:00:00Z`).getTime() - dayMs).toISOString().slice(0, 10);
  let prevDay = null;
  const sameDay = [];
  for (const row of rows) {
    if (row.id === selected.id) continue;
    const info = kstInfo(row.captured_at);
    if (!info) continue;
    if (info.key === prevKey && Math.abs(info.minutes - cur.minutes) <= 180) {
      if (!prevDay || Math.abs(info.minutes - cur.minutes) < Math.abs(prevDay.info.minutes - cur.minutes)) {
        prevDay = { row, info };
      }
    } else if (info.key === cur.key && info.minutes < cur.minutes) {
      sameDay.push({ row, info });
    }
  }
  if (prevDay) return { row: prevDay.row, label: `전일 ${hhmm(prevDay.row.captured_at)}` };
  if (sameDay.length) {
    sameDay.sort((a, b) => b.info.minutes - a.info.minutes);
    return { row: sameDay[0].row, label: `직전 ${hhmm(sameDay[0].row.captured_at)}` };
  }
  return null;
}

function channelViews(payload) {
  const map = new Map();
  for (const ch of payload?.channels || []) {
    map.set(ch.key, (ch.videos || []).reduce((a, v) => a + Number(v.views || 0), 0));
  }
  return map;
}

function viewsTotal(payload) {
  let sum = 0;
  for (const v of channelViews(payload).values()) sum += v;
  return sum;
}

/* 추적 영상 기준(쇼츠 3편 D+7 · 롱폼 2편 D+15)이 바뀌면서 스냅샷 사이에 영상이 빠질 수 있다.
   단순히 합계를 빼면 '조회가 줄었다'로 잘못 보이므로, 지금 추적 중인 영상이 얻은 조회수만 센다.
   = 같은 영상의 증가분 + 새 영상의 조회수 (기준 스냅샷에 채널이 없으면 null → '신규') */
function gainedViews(ch, basePayload) {
  if (!basePayload) return null;
  const prevCh = (basePayload.channels || []).find((c) => c.key === ch.key);
  if (!prevCh) return null;
  const prev = new Map((prevCh.videos || []).map((v) => [v.id, num0(v.views)]));
  return (ch.videos || []).reduce((a, v) => a + num0(v.views) - (prev.has(v.id) ? prev.get(v.id) : 0), 0);
}

function gainedTotal(payload, basePayload) {
  if (!basePayload) return null;
  let sum = 0;
  for (const ch of payload?.channels || []) {
    const g = gainedViews(ch, basePayload);
    if (g !== null) sum += g;
  }
  return sum;
}

function num0(v) {
  return Number(v || 0);
}

// ▲ +123 / ▼ -12 / — 0 / 신규
function deltaChip(diff, baseLabel, noneText = "신규") {
  const box = document.createElement("span");
  const kind = diff === null ? "new" : diff > 0 ? "up" : diff < 0 ? "down" : "flat";
  box.className = `delta ${kind}`;
  const mark = document.createElement("b");
  if (diff === null) mark.textContent = noneText;
  else if (diff > 0) mark.textContent = `▲ +${diff.toLocaleString("ko-KR")}`;
  else if (diff < 0) mark.textContent = `▼ ${diff.toLocaleString("ko-KR")}`;
  else mark.textContent = "— 0";
  box.append(mark);
  if (baseLabel) {
    const e = document.createElement("em");
    e.textContent = baseLabel;
    box.append(e);
  }
  return box;
}

/* ---------- 📊 채널 운영 평가 ----------
   스냅샷 payload.eval_summary 에 담긴 간결한 운영 평가(흐름·주의·진행)를 그대로 읽어 보여 준다.
   eval_summary 가 없는 옛 스냅샷은 숫자만으로 '상승·주의' 두 줄을 자동 생성한다. */
const EVAL_KIND_LABEL = { up: "▲ 상승", warn: "⚠ 주의", next: "▶ 진행", info: "· 메모" };

function evalKindOf(name) {
  const k = String(name ?? "").trim().toLowerCase();
  if (["up", "rise", "best", "good", "상승", "베스트"].includes(k)) return "up";
  if (["warn", "warning", "risk", "caution", "주의", "병목"].includes(k)) return "warn";
  if (["next", "action", "todo", "progress", "다음", "액션", "진행"].includes(k)) return "next";
  return "info";
}

// eval_summary 는 문자열 / 문자열 배열 / {up,warn,next} / {lines:[{kind,text}]} 모두 받는다.
function readEvalSummary(payload) {
  const ev = payload?.eval_summary;
  const lines = [];
  const add = (kind, text) => {
    const t = String(text ?? "").replace(/\s+/g, " ").trim();
    if (t) lines.push({ kind: ["up", "warn", "next", "info"].includes(kind) ? kind : evalKindOf(kind), text: t });
  };
  const walk = (node, kind) => {
    if (node == null) return;
    if (typeof node === "string") { node.split(/\n+/).forEach((s) => add(kind || "info", s)); return; }
    if (Array.isArray(node)) { node.forEach((it) => walk(it, kind)); return; }
    if (typeof node === "object") {
      if (typeof node.text === "string") { add(node.kind || node.type || kind || "info", node.text); return; }
      for (const [k, v] of Object.entries(node)) {
        if (["when", "as_of", "auto"].includes(k)) continue;
        walk(v, k);
      }
    }
  };
  if (ev && typeof ev === "object" && !Array.isArray(ev)) walk(ev.lines ?? ev.items ?? ev, null);
  else walk(ev, null);
  // jsonb는 키 순서를 보존하지 않으므로 상승 → 주의 → 다음 순서를 여기서 고정한다.
  const order = { up: 0, warn: 1, next: 2, info: 3 };
  lines.sort((a, b) => order[a.kind] - order[b.kind]);
  return { lines: lines.slice(0, 3) };
}

// eval_summary 가 없을 때 — 숫자만으로 상승·주의 두 줄
function autoEvalLines(channels, base, baseViews, payload) {
  const num = (v) => Number(v || 0);
  const out = [];
  if (channels.length) {
    const stat = channels.map((ch) => {
      const now = (ch.videos || []).reduce((a, v) => a + num(v.views), 0);
      const before = base && baseViews && baseViews.has(ch.key) ? baseViews.get(ch.key) : null;
      return { ch, now, diff: before === null ? null : now - before };
    });
    const ranked = stat.filter((r) => r.diff !== null);
    if (ranked.length) ranked.sort((a, b) => b.diff - a.diff);
    else stat.sort((a, b) => b.now - a.now);
    const top = (ranked.length ? ranked : stat)[0];
    if (top) {
      const move = top.diff === null ? "신규"
        : top.diff > 0 ? `▲+${top.diff.toLocaleString("ko-KR")}`
        : top.diff < 0 ? `▼${top.diff.toLocaleString("ko-KR")}` : "— 0";
      out.push({ kind: "up", text: `${top.ch.name} ${top.now.toLocaleString("ko-KR")}회(${move})` });
    }
  }
  const p = payload?.partners || {};
  const revenue = num(p.coupang?.revenue_krw) + num(p.aliexpress?.est_usd) * 1000;
  if (!revenue) out.push({ kind: "warn", text: "제휴 수익 0원 — 인포크 클릭·쿠팡 구매 확인" });
  return out;
}

function renderTrafficEval(snap, payload, channels, base, baseViews) {
  const box = $("tr-eval");
  const list = $("tr-eval-list");
  const whenEl = $("tr-eval-when");
  if (!box || !list) return;
  const manual = readEvalSummary(payload);
  const lines = manual.lines.length ? manual.lines : autoEvalLines(channels, base, baseViews, payload);
  list.replaceChildren();
  if (!lines.length) { box.classList.add("hidden"); if (whenEl) whenEl.textContent = "-"; return; }
  for (const line of lines) {
    const row = document.createElement("div");
    row.className = "eval-line";
    const k = document.createElement("span");
    k.className = `eval-k ${line.kind}`;
    k.textContent = EVAL_KIND_LABEL[line.kind] || EVAL_KIND_LABEL.info;
    const t = document.createElement("span");
    t.className = "eval-t";
    t.textContent = line.text;
    row.append(k, t);
    list.append(row);
  }
  if (whenEl) {
    const captured = payload?.captured_at || snap?.captured_at;
    const stamp = captured ? kstLabel(captured) : "";
    const auto = manual.lines.length ? "" : "자동 요약";
    whenEl.textContent = [stamp ? `${stamp} 기준` : "", auto].filter(Boolean).join(" · ") || "-";
    whenEl.classList.toggle("auto", !manual.lines.length);
  }
  box.classList.remove("hidden");
}

// 제휴 상품 수 · SNS 게시 수 — 화면이 읽는 값이 비어 있으면 마지막 실측 기본값으로 깨지지 않게 채운다.
// (실제 값은 public.channel_counts · get_channel_counts() — 하루 1회 20:45 배치와 수동 갱신이 함께 쓴다)
const COUNT_FALLBACK = {
  products: { inpock: 25, coupang: 19, aliexpress: 6, updated_at: null },
  sns: { total: 15, instagram: 2, threads: 2, youtube_community: 11, updated_at: null }
};

function channelCounts() {
  const c = state.counts || {};
  const p = c.products || {};
  const s = c.sns || {};
  const real = (v) => Number.isFinite(Number(v)) && Number(v) > 0;
  const products = real(p.inpock)
    ? { inpock: Number(p.inpock), coupang: Number(p.coupang || 0), aliexpress: Number(p.aliexpress || 0), updated_at: p.updated_at || null }
    : COUNT_FALLBACK.products;
  const sns = Number.isFinite(Number(s.total))
    ? { total: Number(s.total), instagram: Number(s.instagram || 0), threads: Number(s.threads || 0), youtube_community: Number(s.youtube_community || 0), updated_at: s.updated_at || null }
    : COUNT_FALLBACK.sns;
  return { products, sns };
}

function renderChannelCounts() {
  const { products, sns } = channelCounts();
  const n = (v) => Number(v || 0).toLocaleString("ko-KR");
  const when = (iso) => (iso ? `${kstLabel(iso)} 갱신` : "마지막 실측값");
  const set = (id, text, title) => {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.title = title;
  };
  set("tr-inpock-count", `상품 ${n(products.inpock)}개 (쿠팡 ${n(products.coupang)} / 알리 ${n(products.aliexpress)})`,
    `인포크 등록 상품 ${when(products.updated_at)}`);
  set("tr-coupang-count", `등록 ${n(products.coupang)}개`, `쿠팡 파트너스 등록 상품 ${when(products.updated_at)}`);
  set("tr-ali-count", `등록 ${n(products.aliexpress)}개`, `알리 제휴 등록 상품 ${when(products.updated_at)}`);
  set("tr-sns", `${n(sns.total)}건`, `SNS 누적 게시 ${when(sns.updated_at)}`);
  set("tr-sns-sub", `인스타 ${n(sns.instagram)} · 스레드 ${n(sns.threads)} · 유튜브 커뮤니티 ${n(sns.youtube_community)}`,
    `@comma.seat 게시물 누적 ${when(sns.updated_at)}`);
}

function renderTraffic() {
  const rows = state.trafficList.length ? state.trafficList : (state.traffic ? [state.traffic] : []);
  const snap = rows.find((r) => r.id === state.trafficSelected) || rows[0] || state.traffic;
  const payload = snap?.payload ?? null;
  const root = $("tr-channels");
  const num = (v) => Number(v || 0);

  // 상품 수·SNS 게시 수는 스냅샷과 무관한 별도 표라, 스냅샷이 없어도 먼저 그린다.
  renderChannelCounts();

  if (!payload) {
    $("tr-headmeta").textContent = "";
    for (const [id, v] of [["tr-views", "-"], ["tr-inpock", "-"], ["tr-coupang", "-"], ["tr-ali", "-"]]) $(id).textContent = v;
    $("tr-views-sub").textContent = "-";
    $("tr-inpock-sub").textContent = "-";
    $("tr-coupang-sub").textContent = "-";
    $("tr-ali-sub").textContent = "-";
    $("tr-views-delta")?.replaceChildren();
    $("tr-inpock-delta")?.replaceChildren();
    $("tr-coupang-delta")?.replaceChildren();
    $("tr-ali-delta")?.replaceChildren();
    const noBase = $("tr-baseline");
    if (noBase) { noBase.textContent = ""; noBase.classList.add("hidden"); }
    $("tr-snap")?.classList.add("hidden");
    $("tr-eval")?.classList.add("hidden");
    $("tr-note")?.classList.add("hidden");
    root.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = "아직 트래픽 스냅샷이 없습니다.";
    root.append(empty);
    $("tab-traffic-badge").textContent = "";
    return;
  }

  const channels = payload.channels || [];
  // 채널 카드는 구독자 수 내림차순, 같으면 채널 총 조회수(영상 조회 합) 내림차순으로 놓는다.
  const chViewSum = (c) => (c.videos || []).reduce((a, v) => a + num(v.views), 0);
  channels.sort((a, b) => (num(b.subs_total) - num(a.subs_total)) || (chViewSum(b) - chViewSum(a)));
  // D+N 배지의 기준일 = 지금 보고 있는 스냅샷 날짜 (없을 때만 오늘)
  const baseKey = kstInfo(snap?.captured_at)?.key || kstTodayKey();
  const allViews = channels.flatMap((c) => (c.videos || []).map((v) => num(v.views)));
  const maxViews = Math.max(1, ...allViews);
  const totalViews = allViews.reduce((a, b) => a + b, 0);
  const subsTotal = channels.reduce((a, c) => a + num(c.subs_total), 0);

  $("tr-views").textContent = totalViews.toLocaleString("ko-KR");
  $("tr-views-sub").textContent = `${channels.length}채널 조회 · 구독자 합계 ${subsTotal}명`;

  // 기준 시간 선택 칸 (스냅샷이 2건 이상일 때만 보인다)
  const sel = $("tr-snap");
  if (sel) {
    sel.replaceChildren(...rows.map((r) => {
      const o = document.createElement("option");
      o.value = r.id;
      o.textContent = kstLabel(r.captured_at);
      return o;
    }));
    sel.value = snap.id;
    sel.classList.toggle("hidden", rows.length < 2);
  }

  // 전일 같은 시간대(없으면 같은 날 직전) 대비 증감
  const base = pickBaseRow(rows, snap);
  const baseViews = base ? channelViews(base.row.payload) : null;
  const baseLabel = base ? base.label : "";
  // 비교 기준은 카드마다 반복하지 않고 상단 바에 한 번만 적는다(카드 안엔 ▲/▼/신규만).
  const baseChipEl = $("tr-baseline");
  if (baseChipEl) {
    baseChipEl.textContent = base ? `vs ${baseLabel}` : "vs 비교 스냅샷 없음";
    baseChipEl.classList.toggle("off", !base);
    baseChipEl.classList.remove("hidden");
  }
  const deltaBox = $("tr-views-delta");
  if (deltaBox) {
    deltaBox.replaceChildren(base
      ? deltaChip(gainedTotal(payload, base.row.payload))
      : deltaChip(null, "", "—"));
  }

  const partners = payload.partners || {};
  const ip = partners.inpock || {};
  const cp = partners.coupang || {};
  const al = partners.aliexpress || {};
  $("tr-inpock").textContent = `${num(ip.total).toLocaleString("ko-KR")}회`;
  $("tr-inpock-sub").textContent = `클릭 ${num(ip.clicks)}`;
  $("tr-coupang").textContent = `${num(cp.revenue_krw).toLocaleString("ko-KR")}원`;
  $("tr-coupang-sub").textContent = `클릭 ${num(cp.clicks)}`;
  $("tr-ali").textContent = `$${num(al.est_usd).toFixed(2)}`;
  $("tr-ali-sub").textContent = `외부클릭 ${num(al.external_clicks)}${al.note ? ` · ${al.note}` : ""}`;

  // 제휴 3카드도 위 '채널 조회 합계'와 같은 방법으로 증감을 붙인다.
  // 기준은 같은 비교 스냅샷(전일 같은 시간대 → 없으면 직전)이고, 보조 지표(클릭·수익)는 실제로 움직였을 때만 덧붙인다.
  const prevPartners = base ? (base.row.payload?.partners || null) : null;
  const signed = (n, unit = "") => `${n > 0 ? "+" : n < 0 ? "-" : ""}${Math.abs(n).toLocaleString("ko-KR")}${unit}`;
  const subNote = (label, nowVal, prevVal, fmt) => {
    const diff = num(nowVal) - num(prevVal);
    if (!diff) return null;
    const i = document.createElement("i");
    i.className = `delta-sub ${diff > 0 ? "up" : "down"}`;
    i.textContent = `${label} ${diff > 0 ? "▲" : "▼"} ${fmt(diff)}`;
    return i;
  };
  const paintPartner = (id, nowRow, prevRow, field, subs) => {
    const el = $(id);
    if (!el) return;
    if (!base) { el.replaceChildren(deltaChip(null, "", "—")); return; }
    if (!prevRow) { el.replaceChildren(deltaChip(null, "", "—")); return; }
    const chip = deltaChip(num(nowRow[field]) - num(prevRow[field]));
    for (const sub of subs) if (sub) chip.append(sub);   // 보조 지표는 같은 줄에 작게 붙인다
    el.replaceChildren(chip);
  };

  // 인포크 — 방문 수 증감 + 클릭 수 변동
  paintPartner("tr-inpock-delta", ip, prevPartners?.inpock, "total", [
    prevPartners?.inpock && subNote("클릭", ip.clicks, prevPartners.inpock.clicks, (d) => signed(d))
  ]);
  // 쿠팡 파트너스 — 클릭 수 증감 + 수익 변동(0원이 아닐 때만)
  paintPartner("tr-coupang-delta", cp, prevPartners?.coupang, "clicks", [
    prevPartners?.coupang && (num(cp.revenue_krw) || num(prevPartners.coupang.revenue_krw))
      ? subNote("수익", cp.revenue_krw, prevPartners.coupang.revenue_krw, (d) => signed(d, "원"))
      : null
  ]);
  // 알리 제휴 — 외부클릭 수 증감 + 예상 수익 변동
  paintPartner("tr-ali-delta", al, prevPartners?.aliexpress, "external_clicks", [
    prevPartners?.aliexpress && subNote("예상수익", al.est_usd, prevPartners.aliexpress.est_usd,
      (d) => `${d > 0 ? "+" : "-"}$${Math.abs(d).toFixed(2)}`)
  ]);

  const captured = payload.captured_at || snap?.captured_at;
  $("tr-headmeta").textContent = captured ? `${shortWhen(captured)} 기준${payload.source ? ` · ${payload.source}` : ""}` : "";

  // 상단 평가 박스 — 긴 note는 아래 '집계 기준·비고'로 접어 중복을 없앤다.
  renderTrafficEval(snap, payload, channels, base, baseViews);
  const noteText = String(payload.note || "").trim();
  const noteEl = $("tr-note");
  const noteBody = $("tr-note-body");
  if (noteEl && noteBody) {
    noteBody.textContent = noteText;
    noteEl.classList.toggle("hidden", !noteText);
    noteEl.open = false;
  }
  $("tr-foot").textContent = noteText
    ? "실측 스냅샷 — 집계 기준·비고는 위에서 펼쳐 볼 수 있습니다."
    : "유튜브 스튜디오·인포크·쿠팡·알리 실측값을 스냅샷으로 쌓아 보여 줍니다.";
  $("tab-traffic-badge").textContent = "";

  root.replaceChildren();
  for (const ch of channels) {
    const card = document.createElement("div");
    card.className = "ch-card";

    const head = document.createElement("div");
    head.className = "ch-head";
    const nm = document.createElement("strong");
    nm.textContent = ch.name;
    const hd = document.createElement("span");
    hd.textContent = ch.handle || "";
    head.append(nm, hd);
    const chip = deltaChip(
      base ? gainedViews(ch, base.row.payload) : null,
      "",
      base ? "신규" : "—"
    );
    chip.classList.add("ch-delta");
    head.append(chip);

    const subs = document.createElement("div");
    subs.className = "ch-subs";
    subs.textContent = "구독자";
    const b = document.createElement("b");
    b.textContent = `${num(ch.subs_total)}명`;
    subs.append(b);

    card.append(head, subs);

    const vids = ch.videos || [];
    const chTotal = vids.reduce((a, v) => a + num(v.views), 0);
    for (const v of vids) {
      const box = document.createElement("div");
      box.className = "ch-video";
      const row = document.createElement("div");
      row.className = "vrow";
      const t = document.createElement("span");
      t.className = "vtitle";
      t.textContent = v.title || "영상";
      t.title = v.title || "";
      const vv = document.createElement("span");
      vv.className = "vviews";
      vv.textContent = `${num(v.views).toLocaleString("ko-KR")}회`;
      if (v.kind === "shorts" || v.kind === "long") {
        const k = document.createElement("span");
        k.className = `vkind ${v.kind}`;
        k.textContent = v.kind === "shorts" ? "쇼츠" : "롱폼";
        k.title = v.fallback
          ? "D+7·D+15 안에 영상이 없어 가장 최근 1편을 표시합니다"
          : `${v.duration_sec || 0}초 영상`;
        row.append(k);
      }
      const age = publishedAge(v.published_at, baseKey);
      if (age) {
        const badge = document.createElement("span");
        badge.className = `vage${age.days === 0 ? " fresh" : ""}`;
        badge.textContent = age.label;
        badge.title = `게시 ${age.pub} · 기준 ${baseKey}`;
        row.append(badge);
      }
      row.append(t, vv);
      const bar = document.createElement("div");
      bar.className = "bar";
      const fill = document.createElement("i");
      const pct = Math.max(3, Math.round((num(v.views) / maxViews) * 100));
      fill.style.width = `${pct}%`;
      fill.style.background = viewBandBg(v.views);
      fill.dataset.band = viewBand(v.views).key;
      bar.append(fill);
      box.append(row, bar);
      card.append(box);
    }

    // 1편뿐인 채널은 위 '영상 조회'와 합계가 똑같아 중복 줄이 되므로 2편 이상일 때만 보여 준다.
    if (vids.length >= 2) {
      const total = document.createElement("div");
      total.className = "ch-total";
      const l = document.createElement("span");
      const shortsN = vids.filter((v) => v.kind === "shorts").length;
      const longN = vids.filter((v) => v.kind === "long").length;
      l.textContent = shortsN + longN
        ? `쇼츠 ${shortsN} · 롱폼 ${longN} 합계`
        : `영상 ${vids.length}편 합계`;
      const r = document.createElement("b");
      r.textContent = `${chTotal.toLocaleString("ko-KR")}회`;
      total.append(l, r);
      card.append(total);
    }
    root.append(card);
  }
}

/* ---------- IoT 현황 ---------- */
function fmtNum(v, unit = "") {
  return v === null || v === undefined || Number.isNaN(Number(v)) ? "-" : `${v}${unit}`;
}

function presenceLabel(v) {
  if (v === "present") return { main: "재실", sub: "집에 있습니다" };
  if (v === "not present") return { main: "외출", sub: "부재중" };
  return { main: "모름", sub: "SmartThings 응답 없음" };
}

/* ---------- IoT 원격 제어 (2026-12-14) ----------
   브라우저는 기기를 직접 부르지 않는다. enqueue_iot_command()로 큐에 넣으면
   집 VM의 iot_command_worker.py가 3초 안에 집어 실행하고, 끝나면 스냅샷을 바로 밀어 넣는다.
   잠근 구멍(1-2·3-4·3-3)은 DB RPC·VM 워커·이 화면 세 곳에서 모두 막는다. */
const IOT_LOCKED_SEATS = {
  "3-4": "로봇청소기 충전 도크입니다. 끊기면 청소기가 충전되지 않아 잠갔습니다.",
  "3-3": "접속불량으로 사용을 중지한 구멍입니다."
};

const IOT_LIFE_MODES = [
  { key: "away", label: "외출", quiet: true },
  { key: "home", label: "귀가", quiet: true },
  { key: "sleep", label: "취침", quiet: true },
  { key: "morning", label: "굿모닝" },
  { key: "rest", label: "휴식" },
  { key: "rest_end", label: "휴식 끝", slim: true },
  { key: "ventilation", label: "환기 20분" }
];

// ⚡ 기기 원클릭 순차 제어 — 멀티탭 전원 + IR 리모컨 + 회전까지 VM이 한 번에 실행한다.
const IOT_DEVICE_SEQS = [
  { key: "sub_fan", label: "보조 선풍기", hint: "2-2 전원 → IR → 회전 4회" },
  { key: "main_fan", label: "메인 선풍기", hint: "2-1 전원 → IR → 회전" },
  { key: "heater", label: "온풍기", hint: "플러그 → IR 모드·풍량" },
  { key: "room_light", label: "방 조명", hint: "2-4 조명 · 끌 때 3-USB 리셋" },
  { key: "bath_fan", label: "화장실 선풍기", hint: "헤이홈 IR" },
  { key: "blanket", label: "전기장판", hint: "SmartThings 플러그" }
];

const IOT_KIND_LABELS = {
  outlet: "구별 전원", life_mode: "생활모드", device_seq: "기기 순차",
  speaker_volume: "빅스비 볼륨", speaker_stop: "빅스비 정지"
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function iotCmdTitle(cmd) {
  const label = (cmd.payload && cmd.payload.label) || "";
  return label || IOT_KIND_LABELS[cmd.kind] || cmd.kind || "명령";
}

function setIotStatus(kind, text) {
  const el = $("ctrl-status");
  if (!el) return;
  el.className = "ctrl-status" + (text ? " show" : "") + (kind === "ok" ? " ok" : kind === "bad" ? " bad" : "");
  el.textContent = text || "";
}

function setIotBusy(busy) {
  state.iotSendBusy = Boolean(busy);
  for (const btn of document.querySelectorAll("#seq-btns button, #life-btns button, #spk-presets button, #spk-apply, #spk-stop")) {
    btn.disabled = state.iotSendBusy;
  }
  for (const btn of document.querySelectorAll("#iot-strips .seat-tile")) {
    if (!btn.dataset.locked) btn.disabled = state.iotSendBusy;
  }
}

// 명령 1건을 큐에 넣고 완료/실패가 될 때까지 1초 간격으로 지켜본다(최대 45초).
async function sendIotCommand(kind, payload, title) {
  if (state.iotSendBusy) return;
  setIotBusy(true);
  setIotStatus("pending", `${title} — 실행 중…`);
  try {
    const { data: id, error } = await supabase.rpc("enqueue_iot_command", { p_kind: kind, p_payload: payload });
    if (error) {
      setIotStatus("bad", `${title} — 보내지 못했습니다: ${error.message}`);
      return;
    }
    const started = Date.now();
    while (Date.now() - started < 45000) {
      await sleep(1000);
      const { data: row, error: qErr } = await supabase
        .from("iot_commands").select("id,status,result_text").eq("id", id).maybeSingle();
      if (qErr) {
        setIotStatus("bad", `${title} — 상태를 읽지 못했습니다: ${qErr.message}`);
        return;
      }
      if (!row) continue;
      if (row.status === "done" || row.status === "failed") {
        setIotStatus(row.status === "done" ? "ok" : "bad", row.result_text || `${title} ${row.status === "done" ? "완" : "실패"}`);
        loadIotCommands();
        scheduleRefresh();
        // 스냅샷 push는 명령 직후 2~6초 걸린다 — 한 번 더 늦게 상태를 맞춘다.
        setTimeout(() => { if (state.tab === "iot") refreshAll(); }, 6000);
        return;
      }
      setIotStatus("pending", `${title} — ${row.status === "running" ? "집 VM이 실행 중…" : "대기열에 있음…"}`);
    }
    setIotStatus("bad", `${title} — 45초 안에 응답이 없습니다. VM 워커(iot-command-worker) 상태를 확인해 주세요.`);
  } finally {
    setIotBusy(false);
  }
}

function toggleIotOutlet(stripNum, outlet) {
  const lock = IOT_LOCKED_SEATS[outlet.seat];
  if (lock) return;
  const isOn = outlet.on === true;
  const label = `${outlet.seat} ${outlet.name}`;
  // 수경재배(6번)는 끄면 물이 마르니 한 번 더 확인한다.
  if (String(stripNum) === "6" && isOn && !window.confirm(`${label} — 수경재배 전원입니다.\n정말 끌까요?`)) return;
  sendIotCommand(
    "outlet",
    { strip: String(stripNum), code: outlet.code, on: !isOn, label },
    `${label} ${isOn ? "끄기" : "켜기"}`
  );
}

function toggleIotDevice(target, power) {
  const dev = IOT_DEVICE_SEQS.find((d) => d.key === target);
  if (!dev) return;
  sendIotCommand(
    "device_seq",
    { target: dev.key, power: Boolean(power), label: `${dev.label} ${power ? "켜기" : "끄기"}` },
    `${dev.label} ${power ? "켜기" : "끄기"}`
  );
}

function renderIotDeviceSeq() {
  const wrap = $("seq-btns");
  if (!wrap || wrap.childElementCount) return;
  for (const dev of IOT_DEVICE_SEQS) {
    const tile = document.createElement("div");
    tile.className = "seq-tile";
    const name = document.createElement("b");
    name.className = "n";
    name.textContent = dev.label;
    const hint = document.createElement("span");
    hint.className = "h";
    hint.textContent = dev.hint;
    const acts = document.createElement("div");
    acts.className = "a";
    for (const on of [true, false]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seq-btn " + (on ? "on" : "off");
      btn.dataset.target = dev.key;
      btn.dataset.power = on ? "true" : "false";
      btn.textContent = on ? "켜기" : "끄기";
      btn.title = `${dev.label} ${on ? "켜기" : "끄기"} — ${dev.hint}`;
      acts.append(btn);
    }
    tile.append(name, hint, acts);
    wrap.append(tile);
  }
}

function renderIotControls() {
  const lifeWrap = $("life-btns");
  if (lifeWrap && !lifeWrap.childElementCount) {
    for (const mode of IOT_LIFE_MODES) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "life-btn" + (mode.quiet ? " quiet" : "") + (mode.slim ? " slim" : "");
      btn.dataset.mode = mode.key;
      btn.textContent = mode.label;
      const needsConfirm = ["away", "home", "sleep"].includes(mode.key);
      btn.title = mode.quiet 
        ? (needsConfirm ? "집 전체 기기가 바뀝니다 (한 번 더 누르기)" : "집 전체 기기가 바뀝니다")
        : "누르면 3초 안에 실행됩니다";
      lifeWrap.append(btn);
    }
  }
  const range = $("spk-range");
  if (range) {
    range.value = String(state.iotVolume);
    const label = $("spk-val");
    if (label) label.textContent = `${state.iotVolume}%`;
  }
  for (const btn of document.querySelectorAll("#spk-presets button")) {
    btn.classList.toggle("on", Number(btn.dataset.vol) === state.iotVolume);
  }
  renderIotDeviceSeq();
  renderIotCommandLog();
}

function renderIotAutomation(auto) {
  const list = $("auto-list");
  const meta = $("auto-meta");
  const foot = $("auto-foot");
  if (!list) return;
  list.replaceChildren();
  foot.replaceChildren();
  if (!auto || !Array.isArray(auto.rules) || !auto.rules.length) {
    meta.textContent = "";
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = "자동화 상태를 아직 받지 못했습니다. VM이 3분마다 상태를 밀어 넣으면 여기에 9종이 나옵니다.";
    list.append(empty);
    return;
  }
  const stateText = { active: "가동 중", inactive: "멈춤", failed: "오류", unknown: "상태 모름" };
  const active = auto.service_state === "active";
  meta.textContent = `${active ? "🟢" : "⚪"} ${stateText[auto.service_state] || auto.service_state || "상태 모름"} · ${auto.summary || `${auto.rules.length}종`}`;
  for (const rule of auto.rules) {
    const chip = document.createElement("div");
    chip.className = "rule-chip" + (rule.status === "동작" ? " run" : rule.status === "오류" ? " err" : "");
    const dot = document.createElement("i");
    dot.className = "sdot";
    const name = document.createElement("b");
    name.textContent = rule.label || rule.key;
    const iv = document.createElement("span");
    iv.className = "iv";
    const when = rule.minutes_ago === null || rule.minutes_ago === undefined
      ? ""
      : rule.minutes_ago < 1 ? "방금" : `${Math.round(rule.minutes_ago)}분 전`;
    iv.textContent = [rule.interval_text ? `주기 ${rule.interval_text}` : "", when].filter(Boolean).join(" · ");
    const detail = document.createElement("span");
    detail.className = "d";
    detail.textContent = `${rule.status || "대기"} · ${rule.detail || ""}`.replace(/ · $/, "");
    chip.title = `${rule.label || rule.key} — ${rule.status || "대기"}${rule.detail ? ` · ${rule.detail}` : ""}${when ? ` (최근 ${when})` : ""}`;
    chip.append(dot, name, iv, detail);
    list.append(chip);
  }
  const parts = [];
  if (auto.essentials_last_on) parts.push(`필수 전원 마지막 ON ${auto.essentials_last_on}`);
  if (auto.manual_timers_active) parts.push(`수동 자동 OFF 타이머 ${auto.manual_timers_active}건 진행`);
  parts.push("주기는 VM iot-automation.service 기준");
  for (const p of parts) {
    const span = document.createElement("span");
    span.textContent = p;
    foot.append(span);
  }
}

/* ---------- 🌡️ 계절 가전 자동화 스위치 (2026-12-14 대표님 지시) ----------
   스위치 값은 Supabase 표(iot_seasonal_switches)에 남기고, 집 VM 데몬이 토큰 RPC로 60초 안에 읽어
   그 가전을 자동 제어 대상에서 빼거나 다시 넣는다. 화면은 표를 직접 고치지 않고 RPC(set_iot_seasonal_switch)만 쓴다. */
function seasonRows() {
  const rows = Array.isArray(state.seasonals) ? state.seasonals : [];
  return rows.slice().sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
}

function renderIotSeasonals() {
  const list = $("season-list");
  const meta = $("season-meta");
  const foot = $("season-foot");
  if (!list) return;
  list.replaceChildren();
  foot.replaceChildren();
  const rows = seasonRows();
  const vm = state.iot?.payload?.seasonal_switches || null;

  if (!rows.length) {
    meta.textContent = "켜 둔 가전만 온습도 조건에 따라 자동 제어합니다";
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = state.seasonals === null
      ? "계절 스위치를 읽지 못했습니다. 대표 계정으로 로그인했는지 확인해 주세요."
      : "계절 스위치가 아직 없습니다. 011_seasonal_switches.sql 을 적용해 주세요.";
    list.append(empty);
    return;
  }

  const onN = rows.filter((r) => r.enabled).length;
  meta.textContent = `켜짐 ${onN} · 꺼 둠 ${rows.length - onN} — 끈 가전은 온습도 조건 판단에서 빠집니다`;

  for (const row of rows) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "season-row";
    btn.dataset.key = row.key;
    btn.setAttribute("role", "switch");
    btn.setAttribute("aria-checked", row.enabled ? "true" : "false");
    btn.setAttribute("aria-label", `${row.label} 자동화 ${row.enabled ? "끄기" : "켜기"}`);
    btn.title = `${row.label}${row.seat ? ` (${row.seat})` : ""} — ${row.note || ""}`;
    if (state.seasonBusy) btn.disabled = true;

    const keyBox = document.createElement("span");
    keyBox.className = "sk";
    const name = document.createElement("b");
    name.textContent = row.label || row.key;
    const sub = document.createElement("em");
    sub.textContent = [row.seat, row.note || ""].filter(Boolean).join(" · ");
    keyBox.append(name, sub);

    const chip = document.createElement("span");
    chip.className = "ss";
    chip.textContent = row.enabled ? "자동 ON" : "꺼 둠";

    const sw = document.createElement("span");
    sw.className = "season-sw";
    sw.append(document.createElement("i"));

    btn.append(keyBox, chip, sw);
    list.append(btn);
  }

  // VM이 지금 어떤 값으로 판단 중인지 — 표와 다르면 곧 따라간다고 알린다.
  const parts = [];
  if (vm && Array.isArray(vm.items) && vm.items.length) {
    const vmMap = new Map(vm.items.map((i) => [i.key, Boolean(i.enabled)]));
    const diff = rows.filter((r) => vmMap.has(r.key) && vmMap.get(r.key) !== Boolean(r.enabled));
    const when = vm.checked_at ? shortWhen(vm.checked_at).replace("오늘 ", "") : "";
    parts.push(`VM 확인 ${when || "-"}${vm.source ? ` (${vm.source === "supabase" ? "표 값" : vm.source})` : ""}`);
    if (diff.length) parts.push(`VM 반영 대기: ${diff.map((r) => r.label).join(", ")} — 60초 안에 따라갑니다`);
    if (vm.error) parts.push(`VM 읽기 경고: ${vm.error}`);
  } else {
    parts.push("VM 적용 상태는 다음 상태 푸시(3분)에 표시됩니다");
  }
  for (const p of parts) {
    const span = document.createElement("span");
    span.textContent = p;
    if (p.startsWith("VM 반영 대기") || p.startsWith("VM 읽기 경고")) span.className = "bad";
    foot.append(span);
  }
}

// 스위치 1개 바꾸기 — 실패하면 화면을 되돌리고 이유를 그대로 보여 준다.
async function toggleIotSeasonal(key, enabled) {
  if (state.seasonBusy) return;
  const row = seasonRows().find((r) => r.key === key);
  const label = (row && row.label) || key;
  state.seasonBusy = true;
  const btn = document.querySelector(`#season-list .season-row[data-key="${key}"]`);
  if (btn) { btn.disabled = true; btn.classList.add("busy"); }
  setIotStatus("pending", `${label} 자동화를 ${enabled ? "켜는 중" : "끄는 중"}…`);
  try {
    const { data, error } = await supabase.rpc("set_iot_seasonal_switch", {
      p_key: key, p_enabled: Boolean(enabled)
    });
    if (error) {
      setIotStatus("bad", `${label} 자동화 — 바꾸지 못했습니다: ${error.message}`);
      return;
    }
    const saved = Array.isArray(data) ? data[0] : data;
    state.seasonals = seasonRows().map((r) => (r.key === key
      ? { ...r, enabled: Boolean(saved && saved.enabled !== undefined ? saved.enabled : enabled),
          updated_at: (saved && saved.updated_at) || r.updated_at }
      : r));
    setIotStatus("ok", `${label} 자동화를 ${enabled ? "켰습니다" : "껐습니다"} — 집 VM이 60초 안에 반영합니다.`);
  } finally {
    state.seasonBusy = false;
    renderIotSeasonals();
  }
}

function renderIotCommandLog() {
  const root = $("ctrl-log");
  if (!root) return;
  root.replaceChildren();
  const rows = state.iotCommands || [];
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "meta";
    empty.textContent = "아직 원격 제어 기록이 없습니다.";
    root.append(empty);
    return;
  }
  const statusText = { pending: "대기", running: "실행 중", done: "완료", failed: "실패" };
  for (const cmd of rows) {
    const line = document.createElement("div");
    line.className = "line";
    const when = document.createElement("span");
    when.className = "w";
    const d = cmd.created_at ? new Date(cmd.created_at) : null;
    when.textContent = d ? shortWhen(d.toISOString()).replace("오늘 ", "") : "-";
    const kind = document.createElement("span");
    kind.className = "k";
    kind.textContent = cmd.payload && cmd.payload.local ? "구글 미니 볼륨" : (IOT_KIND_LABELS[cmd.kind] || cmd.kind);
    const result = document.createElement("span");
    result.className = "r";
    result.textContent = cmd.result_text || iotCmdTitle(cmd);
    result.title = result.textContent;
    const st = document.createElement("span");
    st.className = `s ${cmd.status}`;
    st.textContent = statusText[cmd.status] || cmd.status;
    line.append(when, kind, result, st);
    root.append(line);
  }
}

async function loadIotCommands() {
  const { data, error } = await supabase.rpc("get_recent_iot_commands", { p_limit: 8 });
  if (error) return;   // 대표 계정이 아니면 조용히 넘어간다
  state.iotCommands = data ?? [];
  renderIotCommandLog();
}

function renderIot() {
  const snap = state.iot;
  const payload = snap?.payload ?? null;

  if (!$("board-mode")) return;   // 옛 HTML(전광판 이전) 캐시로 열린 경우 — 조용히 넘어간다
  renderIotControls();
  renderIotSeasonals();

  if (!payload) {
    $("iot-headmeta").textContent = "";
    $("iot-alert").classList.add("hidden");
    $("board-mode").textContent = "-";
    $("board-mode-sub").textContent = "아직 받은 상태가 없습니다";
    $("board-presence").querySelector("span").textContent = "재실 -";
    $("board-auto").textContent = "자동화 -";
    $("board-on").textContent = "0";
    $("board-online").textContent = "온라인 기기 -";
    $("board-bar").style.width = "0%";
    $("board-dots").replaceChildren();
    $("board-temp").textContent = "-";
    $("board-hum").textContent = "습도 -";
    $("board-plant").textContent = "-";
    $("board-out").textContent = "-";
    $("board-alert").textContent = "-";
    $("board-alert-sub").textContent = "-";
    $("board-vent").textContent = "-";
    $("board-door").textContent = "-";
    $("iot-stripmeta").textContent = "";
    $("iot-strips").replaceChildren();
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = "VM에서 상태를 밀어 넣으면 여기에 표시됩니다.";
    $("iot-strips").append(empty);
    $("note-hydro").replaceChildren();
    $("note-plugs").replaceChildren();
    $("note-security").replaceChildren();
    $("tab-iot-badge").textContent = "";
    renderIotAutomation(null);
    return;
  }

  const strips = payload.strips || [];
  const allSeats = strips.flatMap((s) => s.outlets || []);
  const onSeats = allSeats.filter((o) => !o.usb && o.on === true).length;
  const usbOn = allSeats.filter((o) => o.usb && o.on === true).length;

  /* 1) 전광판 — 지금 전략 */
  const modeLabel = payload.life_mode_label || payload.life_mode || "모름";
  const modeSrc = payload.life_mode_source;
  const ventLeft = payload.ventilation?.active
    ? Math.max(0, Math.ceil((payload.ventilation.remaining_seconds || 0) / 60))
    : null;
  $("board-mode").textContent = modeLabel;
  $("board-mode-sub").textContent =
    ventLeft !== null ? `환기 남은 ${ventLeft}분 · 창문 열어 두세요`
      : modeSrc === "presence" ? "기기 기록 없음 · 재실로 추정"
      : modeSrc === "wifi" ? "Wi-Fi 웹훅 기록"
      : modeSrc === "mode" ? "생활모드 실행 기록"
      : "기록 없음";

  const pr = presenceLabel(payload.presence);
  const pchip = $("board-presence");
  pchip.querySelector("span").textContent = `${pr.main} · ${pr.sub}`;
  pchip.querySelector("i").className = payload.presence === "present" ? "on" : (payload.presence === "not present" ? "no" : "");

  const auto = payload.automation_rules;
  const autoChip = $("board-auto");
  if (auto && Array.isArray(auto.rules) && auto.rules.length) {
    const running = auto.service_state === "active";
    autoChip.className = "bchip auto" + (running ? "" : " off");
    autoChip.textContent = running ? `자동화 ${auto.rules.length}종 가동 중` : `자동화 멈춤(${auto.service_state || "?"})`;
  } else {
    autoChip.className = "bchip auto off";
    autoChip.textContent = "자동화 상태 없음";
  }

  /* 2) 전광판 — 전체 가동 */
  $("board-on").textContent = String(onSeats);
  $("board-online").textContent = (() => {
    const devs = payload.devices || [];
    const on = devs.filter((x) => x.online === true).length;
    const base = devs.length ? `온라인 기기 ${on}/${devs.length}대` : "기기 응답 확인 전";
    return usbOn ? `${base} · USB ${usbOn}구 ON` : base;
  })();
  $("board-bar").style.width = `${Math.round((onSeats / 24) * 100)}%`;
  const dots = $("board-dots");
  dots.replaceChildren();
  for (const o of allSeats) {
    const d = document.createElement("i");
    if (IOT_LOCKED_SEATS[o.seat]) d.className = "lk";
    else if (o.disabled) d.className = "dis";
    else if (o.on === true) d.className = "on";
    d.title = `${o.seat} ${o.name} ${o.on === true ? "ON" : o.on === false ? "OFF" : "?"}`;
    dots.append(d);
  }

  /* 3) 전광판 — 실내 환경 */
  const temp = payload.indoor?.temp_c;
  const hum = payload.indoor?.humidity_pct;
  const plant = payload.plant || {};
  $("board-temp").textContent = temp === null || temp === undefined ? "온도 -" : `${temp}°C`;
  $("board-hum").textContent = hum === null || hum === undefined ? "습도 -" : `습도 ${hum}%`;
  $("board-plant").textContent = plant.temp_c === null || plant.temp_c === undefined
    ? "-" : `${plant.temp_c}°C / ${plant.humidity_pct ?? "-"}%`;
  $("board-out").textContent = payload.outside_temp_c === null || payload.outside_temp_c === undefined
    ? "-" : `${payload.outside_temp_c}°C`;

  /* 4) 경보 */
  const alerts = [];
  const offline = payload.offline || [];
  if (offline.length) alerts.push("응답 없음: " + offline.map((d) => d.name).join(", "));
  const downStrips = strips.filter((s) => s.online === false).map((s) => `${s.strip}번 멀티탭`);
  if (downStrips.length) alerts.push("상태를 읽지 못한 멀티탭: " + downStrips.join(", "));
  if (plant.temp_c !== null && plant.temp_c !== undefined && plant.temp_c < 12) alerts.push(`식물장 ${plant.temp_c}°C — 냉해 주의`);
  const captured = payload.captured_at || snap?.captured_at;
  const mins = minutesSince(captured);
  if (Number.isFinite(mins) && mins > 15) alerts.push(`상태가 ${Math.round(mins)}분째 갱신되지 않았습니다. VM 푸시를 확인해 주세요.`);
  const health = $("board-health");
  health.classList.toggle("ok", alerts.length === 0);
  health.classList.toggle("bad", alerts.length > 0);
  $("board-alert").textContent = alerts.length ? `경보 ${alerts.length}건` : "이상 없음";
  $("board-alert-sub").textContent = alerts.length ? alerts[0] : "응답 없음 · 냉해 · 지연 없음";
  $("board-vent").textContent = ventLeft !== null ? `${ventLeft}분 남음` : "없음";
  const door = payload.door_battery_pct;
  $("board-door").textContent = door === null || door === undefined ? "-" : `${door}%`;

  const alertEl = $("iot-alert");
  alertEl.textContent = alerts.join(" · ");
  alertEl.classList.toggle("hidden", alerts.length === 0);
  $("tab-iot-badge").textContent = alerts.length ? ` ⚠︎${alerts.length}` : "";
  const updated = captured ? shortWhen(captured).replace("오늘 ", "") : "-";
  $("iot-headmeta").textContent = Number.isFinite(mins)
    ? `${updated} 갱신 · ${mins < 1 ? "방금" : `${Math.round(mins)}분 전`} · VM 3분 주기`
    : "VM 3분 주기 갱신";

  /* 5) 멀티탭 구멍 타일 */
  const stripsRoot = $("iot-strips");
  stripsRoot.replaceChildren();
  if (!strips.length) {
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = "멀티탭 상태가 없습니다.";
    stripsRoot.append(empty);
  }
  for (const strip of strips) {
    const card = document.createElement("div");
    card.className = "strip-card" + (strip.online === false ? " offline" : "");
    const hd = document.createElement("div");
    hd.className = "hd";
    const name = document.createElement("span");
    name.textContent = `${strip.strip}번`;
    const st = document.createElement("span");
    st.className = "st";
    const dot = document.createElement("i");
    dot.className = `sdot ${strip.online === false ? "" : "on"}`;
    st.append(dot, document.createTextNode(strip.online === false ? "읽기 실패" : `${strip.on_count ?? 0} ON`));
    hd.append(name, st);
    card.append(hd);

    const seats = document.createElement("div");
    seats.className = "seats";
    for (const o of strip.outlets || []) {
      const lockReason = IOT_LOCKED_SEATS[o.seat];
      const unreadable = strip.online === false;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seat-tile"
        + (o.on === true ? " on" : "")
        + (lockReason ? " locked" : "")
        + (o.disabled || unreadable ? " unusable" : "");
      btn.setAttribute("role", "switch");
      btn.setAttribute("aria-checked", o.on === true ? "true" : "false");
      btn.setAttribute("aria-label", `${o.seat} ${o.name} ${o.on === true ? "끄기" : "켜기"}`);
      const d = document.createElement("i");
      d.className = "sdot" + (o.on === true ? " on" : "");
      const nm = document.createElement("span");
      nm.className = "n";
      nm.textContent = `${o.seat} ${o.name}`;
      const v = document.createElement("span");
      v.className = "v";
      v.textContent = lockReason ? "🔒 잠금" : o.disabled ? "⛔ 중지" : unreadable ? "?" : (o.on === true ? "ON" : "OFF");
      btn.append(d, nm, v);
      if (lockReason) {
        btn.disabled = true;
        btn.dataset.locked = "1";
        btn.title = lockReason;
      } else if (o.disabled) {
        btn.disabled = true;
        btn.title = "접속불량으로 사용을 중지한 구멍입니다";
      } else if (unreadable) {
        btn.disabled = true;
        btn.title = "멀티탭 상태를 읽지 못해 잠시 막았습니다";
      } else {
        btn.title = o.on === true ? "누르면 끕니다" : "누르면 켭니다";
        btn.disabled = state.iotSendBusy;
        const stripNum = strip.strip;
        btn.addEventListener("click", () => toggleIotOutlet(stripNum, o));
      }
      seats.append(btn);
    }
    card.append(seats);
    stripsRoot.append(card);
  }
  $("iot-stripmeta").textContent = strips.length
    ? `켜짐 ${onSeats}구${usbOn ? ` + USB ${usbOn}` : ""} / 24구`
    : "";

  /* 6) ⚙️ 자동화 규칙 현황 */
  renderIotAutomation(auto);

  /* 7) 수경재배 · 식물장 */
  const hydro = $("note-hydro");
  hydro.replaceChildren();
  addKv(hydro, "식물장 온도", fmtNum(plant.temp_c, "°C"), plant.temp_c !== null && plant.temp_c < 12 ? "bad" : "");
  addKv(hydro, "식물장 습도", fmtNum(plant.humidity_pct, "%"));
  addKv(hydro, "식물장 배터리", fmtNum(plant.battery_pct, "%"), plant.battery_pct !== null && plant.battery_pct < 20 ? "warn" : "");
  addKv(hydro, "외기 온도", fmtNum(payload.outside_temp_c, "°C"));
  addKv(hydro, "오늘 일출", payload.sunrise_hhmm || "-");

  /* 8) 온열·환기 플러그 */
  const plugs = $("note-plugs");
  plugs.replaceChildren();
  for (const p of payload.plugs || []) {
    addKv(plugs, p.name,
      p.ok ? `${p.state === "on" ? "켜짐" : "꺼짐"}${p.power_w ? ` · ${p.power_w}W` : ""}` : "응답 없음",
      p.ok ? "" : "warn");
  }
  addKv(plugs, "환기", ventLeft !== null ? `${ventLeft}분 남음` : "없음", ventLeft !== null ? "warn" : "");

  /* 9) 보안 · 기기 응답 */
  const sec = $("note-security");
  sec.replaceChildren();
  addKv(sec, "현관열쇠 배터리", fmtNum(door, "%"), door !== null && door !== undefined && door < 20 ? "warn" : "");
  const devs = payload.devices || [];
  const onlineCount = devs.filter((x) => x.online === true).length;
  addKv(sec, "핵심 기기 응답", devs.length ? `${onlineCount}/${devs.length}` : "확인 전");
  addKv(sec, "응답 없음", offline.length ? offline.map((x) => x.name).join(", ") : "없음", offline.length ? "bad" : "");

  $("iot-foot").textContent = "생활모드·구별 전원·빅스비 볼륨을 여기서 바로 제어합니다. 명령은 집 VM이 3초 안에 실행하고 끝나면 상태를 즉시 한 번 더 밀어 넣습니다.";
}

function addKv(root, label, value, cls = "") {
  const row = document.createElement("div");
  row.className = "kv";
  const l = document.createElement("span");
  l.textContent = label;
  const v = document.createElement("b");
  v.textContent = value;
  if (cls) v.className = cls;
  row.append(l, v);
  root.append(row);
}

/* ---------- 스레드 ---------- */
function renderThreads() {
  const root = $("threads");
  root.replaceChildren();

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "thread" + (state.activeId === null ? " active" : "");
  const title = document.createElement("div");
  title.className = "t";
  title.textContent = "전체 채널";
  const sub = document.createElement("div");
  sub.className = "p";
  sub.textContent = "모두에게 보내는 메시지";
  allBtn.append(title, sub);
  allBtn.title = "모두에게 보내는 메시지";
  allBtn.addEventListener("click", () => selectThread(null));
  root.append(allBtn);

  const tasks = visibleTasks();
  if (!tasks.length) {
    const empty = document.createElement("span");
    empty.className = "chips-empty";
    const name = state.agentFilter
      ? (state.office.find((r) => r.agent_key === state.agentFilter)?.display_name || state.agentFilter)
      : null;
    empty.textContent = name ? `${name} 님에게 배정된 지시가 없습니다` : "등록된 지시가 없습니다";
    root.append(empty);
    return;
  }

  for (const task of tasks) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "thread" + (state.activeId === task.id ? " active" : "");
    const t = document.createElement("div");
    t.className = "t";
    const name = document.createElement("span");
    name.textContent = task.title;
    const pill = document.createElement("span");
    pill.className = `pill ${task.status}`;
    pill.textContent = statusLabels[task.status] ?? task.status;
    t.append(name, pill);
    const p = document.createElement("div");
    p.className = "p";
    p.textContent = (task.assignee ? `담당 ${task.assignee} · ` : "") +
      new Date(task.updated_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
    btn.append(t, p);
    btn.title = `${task.title}
${p.textContent}`;
    btn.addEventListener("click", () => selectThread(task.id));
    root.append(btn);
  }
}

function selectThread(id) {
  state.activeId = id;
  $("body").classList.add("show-chat");
  refreshAll();
}

function renderChat() {
  const task = state.tasks.find((t) => t.id === state.activeId) ?? null;
  $("chat-title").textContent = task ? task.title : "전체 채널";
  const pill = $("chat-pill");
  pill.className = task ? `pill ${task.status}` : "";
  pill.textContent = task ? (statusLabels[task.status] ?? task.status) : "";
  $("task-bar").classList.toggle("hidden", !task);
  const upd = new Date(task?.updated_at ?? Date.now()).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  $("chat-meta").textContent = task ? `${task.assignee ? task.assignee + " · " : ""}${upd}` : "";
  $("chat-meta").title = task ? `담당 ${task.assignee || "-"} · 갱신 ${new Date(task.updated_at).toLocaleString("ko-KR")}` : "";
  $("chat-title").title = task ? task.title : "전체 채널";

  const root = $("msgs");
  root.replaceChildren();
  if (!state.messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = task ? "아직 대화가 없습니다." : "메시지를 보내 팀과 대화를 시작하세요.";
    root.append(empty);
    return;
  }
  const chars = [];

  for (const m of state.messages) {
    const wrap = document.createElement("div");
    wrap.className = "msg";
    if (m.sender_type === "representative") wrap.classList.add("mine");
    else if (m.sender_type === "agent") wrap.classList.add("agent");
    else wrap.classList.add("system");

    const who = document.createElement("div");
    who.className = "who";
    who.textContent = `${m.sender_name} · ${new Date(m.created_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}`;

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.textContent = m.body;

    wrap.append(who, bubble);
    root.append(wrap);
    chars.push(m.id);
  }
  root.dataset.lastId = chars[chars.length - 1] ?? "";
  root.scrollTop = root.scrollHeight;
}

function renderDeliveries() {
  const root = $("d-list");
  root.replaceChildren();
  if (!state.deliveries.length) {
    const p = document.createElement("div");
    p.className = "empty";
    p.textContent = "실패하거나 재시도 중인 전달이 없습니다.";
    root.append(p);
    return;
  }
  for (const d of state.deliveries) {
    const row = document.createElement("div");
    row.className = "d";
    row.textContent = `${d.status} · 시도 ${d.attempt_count}회` +
      (d.last_http_status ? ` · HTTP ${d.last_http_status}` : "") +
      (d.last_error ? ` · ${d.last_error}` : "");
    root.append(row);
  }
}

/* ---------- 동작 ---------- */
$("composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("msg-input");
  const body = input.value.trim();
  if (!body) return;
  const btn = e.submitter;
  if (btn) btn.disabled = true;
  const { error } = await supabase.rpc("send_message", { p_task_id: state.activeId, p_body: body });
  if (btn) btn.disabled = false;
  if (error) { alert("전송 실패: " + error.message); return; }
  input.value = "";
  refreshAll();
});

$("msg-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
});

$("task-bar").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-status]");
  if (!btn) return;
  if (!state.activeId) return;
  btn.disabled = true;
  const { error } = await supabase.rpc("set_task_status", {
    p_task_id: state.activeId, p_status: btn.dataset.status
  });
  btn.disabled = false;
  if (error) alert("상태 변경 실패: " + error.message);
  refreshAll();
});

$("toggle-new").addEventListener("click", () => $("new-form").classList.toggle("hidden"));
$("cancel-new").addEventListener("click", () => $("new-form").classList.add("hidden"));

$("new-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = e.submitter;
  if (btn) btn.disabled = true;
  const { data, error } = await supabase.rpc("create_task", {
    p_title: $("nt-title").value.trim(),
    p_description: $("nt-desc").value.trim(),
    p_assignee: $("nt-assignee").value.trim()
  });
  if (btn) btn.disabled = false;
  if (error) { alert("지시 등록 실패: " + error.message); return; }
  $("new-form").reset();
  $("new-form").classList.add("hidden");
  state.activeId = data;
  $("body").classList.add("show-chat");
  refreshAll();
});

$("back").addEventListener("click", () => $("body").classList.remove("show-chat"));

supabase.auth.onAuthStateChange((_event, session) => {
  setTimeout(() => setSignedIn(session), 0);
});

const { data: sessionData } = await supabase.auth.getSession();
setSignedIn(sessionData?.session ?? null);
if (!sessionData?.session) showLinkResult();

// 1분마다 '몇 분 전' 표시만 갱신한다(데이터 요청 없음).
setInterval(() => {
  if (state.session && !$("app").classList.contains("hidden")) {
    renderOffice();
    if (state.tab === "iot") {
      // '몇 분 전'만 다시 계산해 상단 메타를 갱신한다(데이터 요청 없음).
      const mins = minutesSince(state.iot?.payload?.captured_at);
      if (Number.isFinite(mins)) {
        const updated = shortWhen(state.iot?.payload?.captured_at).replace("오늘 ", "");
        $("iot-headmeta").textContent = `${updated} 갱신 · ${mins < 1 ? "방금" : `${Math.round(mins)}분 전`} · VM 3분 주기`;
      }
    }
  }
}, 60000);
