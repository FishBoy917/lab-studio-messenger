/* =====================================================================
   office.js — 🏢 사무실(직원 카드 · 오늘 현황 전광판 · 지시 스레드 필터)
   연결: data.js(refreshAll→renderOffice/renderStats) · tabs.js(KPI 클릭) · chat.js(visibleTasks)
   ===================================================================== */
import { $, state, AGENT_META, kstDayStartIso, shortWhen, minutesSince, summarize, normName, cleanBotText } from './core.js';
import { renderThreads } from './chat.js';

export function renderDayStats() {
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

export function renderStats() {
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

/* ---------- 가상 사무실 ---------- */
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

// 지시의 담당(assignee)이 이 직원인지 — 이름·에이전트 키 어느 쪽으로 적혀도 잡는다.
export function taskOfAgent(task, row) {
  const who = normName(task.assignee);
  if (!who) return false;
  const names = [row.display_name, AGENT_META[row.agent_key]?.name, row.agent_key].map(normName).filter(Boolean);
  return names.some((n) => who === n || who.includes(n) || n.includes(who));
}

export function visibleTasks() {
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

function bubbleShort(text) {
  let s = cleanBotText(String(text || ""));
  s = s.replace(/\([^)]*\)/g, " ").replace(/#\s*[0-9a-f]{6,10}\b/gi, " ").replace(/\b[0-9a-f]{7,8}\b/gi, " ");
  s = s.replace(/[A-Za-z][A-Za-z0-9_:.+\-/]*/g, " ").replace(/\b\d{1,2}:\d{2}\b/g, " ");
  s = s.replace(/(안녕하세요|감사합니다|고생하셨습니다|수고하셨습니다|완료했습니다|작업을 시작합니다|조사를 시작합니다)[.!]?/g, " ");
  s = s.split(/\s*[—–]\s*|\s*·\s*/)[0].replace(/\s+/g, " ").trim();
  if (!s) return "";
  return s.length > 15 ? s.slice(0, 15).replace(/[\s,·]+$/, "") + "…" : s;
}

export function renderOffice() {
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
    bubble.textContent = bubbleShort(speech) || (st.label === "작업 중" ? "일하는 중" : "대기 중");
    if (speech) bubble.title = cleanBotText(speech);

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
