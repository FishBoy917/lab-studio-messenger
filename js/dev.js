/* =====================================================================
   dev.js — 💻 개발현황 탭 (dev-status.json 대장 + Supabase 실시간 합성)
   연결: data.js(refreshAll→renderDev) · tabs.js(setTab('dev')) · dev-refresh → refreshAll
   ===================================================================== */
import { $, state, statusLabels, onEl, supabase } from './core.js';
import { refreshAll } from './data.js?v=68';

/* ---------- 탭 4 — 💻 개발현황 (임시) ---------- */
// 상태·제목은 Supabase tasks(담당 로기)에서 실시간으로 읽고, 구분·개발 목적·검수담당·진행율·기간과
// tasks에 아직 안 들어간 과거 완료 이력은 ./dev-status.json 으로 보완한다.
const DEV_SCOPE_CLASS = { "전체": "s-all", "부서": "s-dept", "개인": "s-personal" };
const DEV_STATUS_RANK = { completed: 0, in_progress: 1, pending: 2, on_hold: 3, rejected: 4 };

// 2026-12-25 Egress: tasks 목록(refreshAll)에서 description 을 뺐다 — 이 화면이 실제로 보일 때만,
// 아직 안 읽은 행의 description 만 id 묶음 1회로 읽어 둔다(세션 동안 캐시 · 실패해도 반복 조회하지 않는다).
const DEV_DESC = new Map();
let devDescBusy = false;

async function loadDevDescriptions(ids) {
  const need = ids.filter((id) => id && !DEV_DESC.has(id));
  if (!need.length || devDescBusy) return;
  devDescBusy = true;
  try {
    const { data, error } = await supabase.from("tasks").select("id,description").in("id", need);
    const map = new Map(((!error && Array.isArray(data)) ? data : []).map((r) => [r.id, r.description ?? ""]));
    for (const id of need) DEV_DESC.set(id, map.get(id) ?? "");
  } catch (e) {
    for (const id of need) DEV_DESC.set(id, "");
  }
  devDescBusy = false;
  renderDev();
}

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
      code: "NEW", name: t.title, scope: "부서", purpose: devFirstLine(DEV_DESC.get(t.id) ?? ""),
      reviewer: "루다", progress: 0, period: String(t.created_at ?? "").slice(0, 10),
      task: key, dbStatus: t.status, order: 900 + rows.length, _id: t.id
    });
  }
  for (const r of rows) {
    r.status = r.dbStatus || r.status || "pending";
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

export function renderDev() {
  const tbody = $("dev-rows");
  if (!tbody) return;
  const rows = devRows();
  // description 은 목록 조회에서 뺐다 — 개발현황 탭이 실제로 보일 때만, 아직 안 읽은 행을 모아 한 번에 읽는다
  if (state.tab === "dev") {
    const need = rows.filter((r) => r.code === "NEW" && r._id && !DEV_DESC.has(r._id)).map((r) => r._id);
    if (need.length) loadDevDescriptions(need);
  }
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
