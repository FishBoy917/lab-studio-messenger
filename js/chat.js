/* =====================================================================
   chat.js — 메신저 스레드 · 채팅 · 전달 실패 목록 · 입력/상태 변경 동작
   연결: data.js(refreshAll→renderThreads/renderChat/renderDeliveries) · tabs.js(openKpi→selectThread)
   ===================================================================== */
import { $, state, statusLabels, supabase, easyTitle } from './core.js';
import { visibleTasks } from './office.js?v=1';
import { refreshAll } from './data.js?v=64';

/* ---------- 스레드 ---------- */
export function renderThreads() {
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
    const easy = easyTitle(task.title);
    name.textContent = easy;
    const pill = document.createElement("span");
    pill.className = `pill ${task.status}`;
    pill.textContent = statusLabels[task.status] ?? task.status;
    t.append(name, pill);
    const p = document.createElement("div");
    p.className = "p";
    p.textContent = (task.assignee ? `담당 ${task.assignee} · ` : "") +
      new Date(task.updated_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
    btn.append(t, p);
    btn.title = `${easy}
${p.textContent}`;
    btn.addEventListener("click", () => selectThread(task.id));
    root.append(btn);
  }
}

export function selectThread(id) {
  state.activeId = id;
  $("body").classList.add("show-chat");
  refreshAll();
}

export function renderChat() {
  const task = state.tasks.find((t) => t.id === state.activeId) ?? null;
  $("chat-title").textContent = task ? easyTitle(task.title) : "전체 채널";
  const pill = $("chat-pill");
  pill.className = task ? `pill ${task.status}` : "";
  pill.textContent = task ? (statusLabels[task.status] ?? task.status) : "";
  $("task-bar").classList.toggle("hidden", !task);
  const upd = new Date(task?.updated_at ?? Date.now()).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  $("chat-meta").textContent = task ? `${task.assignee ? task.assignee + " · " : ""}${upd}` : "";
  $("chat-meta").title = task ? `담당 ${task.assignee || "-"} · 갱신 ${new Date(task.updated_at).toLocaleString("ko-KR")}` : "";
  $("chat-title").title = task ? easyTitle(task.title) : "전체 채널";

  const root = $("msgs");
  const wasScrolledToBottom = root.scrollHeight - root.scrollTop - root.clientHeight < 50;
  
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
  
  // Auto-scroll only if user was near bottom or it's a new message
  if (wasScrolledToBottom || state.tab === "office") {
    root.scrollTop = root.scrollHeight;
  }
}

export function renderDeliveries() {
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
// Speech recognition instance (singleton)
let recognition = null;

function setupSpeechRecognition() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    alert("이 브라우저는 음성 인식을 지원하지 않습니다. Chrome에서 사용해 주세요.");
    return null;
  }

  const recog = new SR();
  recog.lang = 'ko-KR';
  recog.interimResults = true;
  recog.continuous = true;

  recog.onresult = (e) => {
    const ta = $("msg-input");
    const base = ta.dataset.recogBase || ''; // Get initial text when recording started
    let finalText = '';
    let interim = '';

    for (let i = 0; i < e.results.length; i++) {
      const transcript = e.results[i][0].transcript;
      if (e.results[i].isFinal) finalText += (finalText ? ' ' : '') + transcript;
      else interim += transcript;
    }
    ta.value = (base + ' ' + finalText + ' ' + interim).trim();
  };

  recog.onstart = () => {
    const btn = $("mic-btn");
    const ta = $("msg-input");
    ta.dataset.recogBase = ta.value; // Store initial text as base
    btn.textContent = "⏹";
    btn.title = "녹음 중지";
    btn.classList.add("on");
    recog.recording = true;
  };

  recog.onend = () => {
    const btn = $("mic-btn");
    btn.textContent = "🎤";
    btn.title = "말로 입력";
    btn.classList.remove("on");
    recog.recording = false;
  };

  recog.onerror = (e) => {
    if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
      alert("마이크 권한이 없습니다. 주소창 왼쪽 마이크 아이콘에서 허용해 주세요.");
    } else {
      console.warn("음성 인식 오류:", e.error);
    }
    recog.recording = false;
    recog.onend();
  };

  return recog;
}

$("mic-btn").addEventListener("click", () => {
  if (!recognition) {
    recognition = setupSpeechRecognition();
    if (!recognition) return;
  }

  if (recognition && recognition.recording) {
    recognition.stop();
  } else {
    recognition.start();
  }
});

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
