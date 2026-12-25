/* =====================================================================
   gems.js — 💎 내 Gems 8종 (개인 대화 탭 · 사내 메신저 피드에서 필터)
   연결: data.js(refreshAll→isGemMessage 필터) · tabs.js(setTab('gems'))
   ===================================================================== */
import { $, supabase } from './core.js';
import { setTab } from './tabs.js?v=17';

const GEMS = ["👦 아들 상담", "✉️ 이메일", "🏠 가전·집안", "🎣 낚시", "🗓️ 데이 매니저", "🎬 유튜브", "🛒 커머스", "⚖️ 법률·행정"];
let activeGem = "";

// 매직링크를 눌러 돌아왔을 때의 결과는 supabase 클라이언트가 주소에서 지워 버리므로 먼저 담아 둔다.
export const initialHash = window.location.hash;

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
export function isGemMessage(m) {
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

function renderGemsTabContent() {
  const gemsTabSection = $("tab-gems");
  if (!gemsTabSection) return;

  // Find or create the page container
  let pageDiv = gemsTabSection.querySelector(".page");
  if (!pageDiv) {
    pageDiv = gemNode("div", "class='page'");
    gemsTabSection.appendChild(pageDiv);
  }

  // Create or update gems cards grid
  let grid = $("gems-cards");
  if (!grid) {
    grid = gemNode("div", "display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px");
    grid.id = "gems-cards";
    pageDiv.appendChild(grid);
  }

  // Clear and repopulate gems cards (in case of updates)
  grid.replaceChildren();
  for (const g of GEMS) {
    const c = gemNode("button", null, g);
    c.type = "button";
    c.className = "card";
    c.style.cssText = "text-align:left;padding:10px 12px";
    c.addEventListener("click", () => openGemChat(g));
    grid.appendChild(c);
  }

  // Create or update chat interface
  let chat = $("gem-chat");
  if (!chat) {
    chat = gemNode("div", "margin-top:14px;border:1px solid #334155;border-radius:12px;padding:10px;background:#0f172a");
    chat.id = "gem-chat";
    chat.className = "hidden";
    pageDiv.appendChild(chat);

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
  }
}

function ensureGemsTabButton() {
  if ($("tab-btn-gems")) return; // Button already exists

  const btn = gemNode("button", null, "💎 Gems");
  btn.id = "tab-btn-gems";
  btn.type = "button";
  btn.className = "tab";
  btn.dataset.tab = "gems";
  btn.addEventListener("click", () => setTab("gems"));

  const nav = document.querySelector(".tabs");
  if (nav) nav.appendChild(btn);
}

// Initialize the Gems tab content and button if they don't exist
if ($("tab-gems")) {
  renderGemsTabContent();
  ensureGemsTabButton();
    
  // Ensure event bindings for existing elements (fix for #gem-send and #gem-input)
  const inputEl = $("gem-input");
  const sendEl = $("gem-send");
  if (sendEl && !sendEl.dataset.bound) {
    sendEl.dataset.bound = "1";
    sendEl.addEventListener("click", sendGem);
  }
  if (inputEl && !inputEl.dataset.bound) {
    inputEl.dataset.bound = "1";
    inputEl.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendGem(); } });
  }
}
