import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm";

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

const state = {
  session: null,
  tasks: [],
  messages: [],
  deliveries: [],
  activeId: null,       // null = 전체 채널
  channel: null,
  seq: 0,
  refreshTimer: null
};

/* ---------- 로그인 ---------- */
function showLoginError(msg = "") { $("login-error").textContent = msg; }
function showLoginNotice(msg = "") { $("login-notice").textContent = msg; }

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
  refreshAll();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  const password = $("password").value;
  if (!password) { showLoginError("비밀번호를 입력하거나 ‘매직링크 보내기’를 눌러 주세요."); return; }
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) showLoginError(`로그인 실패: ${error.message}`);
});

$("magic").addEventListener("click", async () => {
  showLoginError(""); showLoginNotice("");
  const email = $("email").value.trim();
  if (!email) { showLoginError("대표 이메일을 입력해 주세요."); return; }
  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: { shouldCreateUser: false, emailRedirectTo: window.location.origin + window.location.pathname }
  });
  if (error) showLoginError(`매직링크 전송 실패: ${error.message}`);
  else showLoginNotice("등록된 대표 이메일로 매직링크를 보냈습니다. 메일에서 링크를 눌러 주세요.");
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
    .on("postgres_changes", { event: "*", schema: "public", table: "deliveries" }, scheduleRefresh)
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

/* ---------- 데이터 ---------- */
async function refreshAll() {
  const seq = ++state.seq;
  const [tasks, feed, failed] = await Promise.all([
    supabase.from("tasks").select("id,title,description,status,assignee,created_at,updated_at")
      .order("updated_at", { ascending: false }).limit(100),
    supabase.rpc("get_feed", { p_task_id: state.activeId, p_limit: 300 }),
    supabase.from("deliveries").select("id,task_id,status,attempt_count,last_http_status,last_error,updated_at")
      .in("status", ["failed", "retrying"]).order("updated_at", { ascending: false }).limit(20)
  ]);
  if (seq !== state.seq) return;

  if (tasks.error) return setLive("err", "오류: " + tasks.error.message);
  state.tasks = tasks.data ?? [];
  state.messages = feed.error ? [] : (feed.data ?? []);
  state.deliveries = failed.error ? [] : (failed.data ?? []);

  renderStats();
  renderThreads();
  renderChat();
  renderDeliveries();
}

function renderStats() {
  const pending = state.tasks.filter((t) => t.status === "pending").length;
  const active = state.tasks.filter((t) => t.status === "in_progress").length;
  $("c-pending").textContent = pending;
  $("c-active").textContent = active;
  $("c-failed").textContent = state.deliveries.length;
  $("d-count").textContent = state.deliveries.length ? `(${state.deliveries.length})` : "";
}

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
  allBtn.addEventListener("click", () => selectThread(null));
  root.append(allBtn);

  for (const task of state.tasks) {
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
  $("chat-meta").textContent = task
    ? `${task.assignee ? "담당 " + task.assignee + " · " : ""}갱신 ${new Date(task.updated_at).toLocaleString("ko-KR")}`
    : "";

  const root = $("msgs");
  root.replaceChildren();
  if (!state.messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = task ? "아직 대화가 없습니다." : "메시지를 보내 팀과 대화를 시작하세요.";
    root.append(empty);
    return;
  }
  const me = state.session?.user?.id;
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
