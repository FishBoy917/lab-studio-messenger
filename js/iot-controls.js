/* =====================================================================
   iot-controls.js — IoT 입력 핸들러 · 자동화 규칙 · 계절 스위치 · 제어 기록
   연결: iot.js(sendIotCommand→loadIotCommands) · iot-board.js(renderIotAutomation/renderIotSeasonals)
   ===================================================================== */
import { $, state, supabase, onEl, shortWhen } from './core.js';
import { IOT_LIFE_MODES, IOT_KIND_LABELS, iotCmdTitle, setIotStatus, sendIotCommand, toggleIotDevice, renderIotControls, miniSpeakerNightBlocked } from './iot.js?v=2';

/* ---------- IoT 원격 제어 입력기 ---------- */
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

/* ---------- 🔊 구글 미니 스피커 로컬 볼륨 (미니PC Chromecast) ----------
   빅스비(클라우드)와 별도로 집 Wi-Fi 안 미니PC가 pychromecast로 실행한다.
   KST 22:30~07:00은 화면에서 먼저 막고(야간 소음 방지), DB·워커도 같은 시간을 막는다. */
const MINI_NIGHT_TEXT = "🌙 야간 잠금 (22:30~07:00 · 40%)";
const MINI_BUTTON_IDS = ["mini-spk-apply", "mini-spk-down", "mini-spk-mute"];

function miniSpeakerVolume() {
  if (!Number.isFinite(state.miniVolume)) state.miniVolume = 45;
  return state.miniVolume;
}

export function renderMiniSpeaker() {
  const vol = miniSpeakerVolume();
  const locked = miniSpeakerNightBlocked();
  const range = $("mini-spk-range");
  if (range) { range.value = String(vol); range.disabled = locked; }
  const val = $("mini-spk-val");
  if (val) val.textContent = `${vol}%`;
  const status = $("mini-spk-status");
  if (status) {
    status.textContent = locked ? MINI_NIGHT_TEXT : `${vol}%`;
    status.classList.toggle("night-lock", locked);
  }
  const pill = $("mini-spk-mute-state");
  if (pill) pill.textContent = locked ? "야간 잠금 중" : state.miniMute === true ? "음소거 켜짐" : state.miniMute === false ? "음소거 꺼짐" : "음소거 상태 -";
  for (const id of MINI_BUTTON_IDS) {
    const btn = $(id);
    if (btn) btn.disabled = locked || Boolean(state.iotSendBusy);
  }
  const muteBtn = $("mini-spk-mute");
  if (muteBtn) {
    const muted = state.miniMute === true;
    muteBtn.textContent = muted ? "음소거 해제" : "음소거";
    muteBtn.setAttribute("aria-pressed", muted ? "true" : "false");
  }
}

function sendMiniSpeaker(volume, mute) {
  if (state.iotSendBusy) return;
  if (miniSpeakerNightBlocked()) {
    setIotStatus("error", "야간(22:30~07:00)에는 볼륨을 변경할 수 없습니다.");
    return;
  }
  const v = Math.max(0, Math.min(100, Math.round(Number(volume) || 0)));
  state.miniVolume = v;
  state.miniMute = Boolean(mute);
  renderMiniSpeaker();
  const label = `구글 미니 볼륨 ${v}%${mute ? " · 음소거" : ""}`;
  sendIotCommand("mini_speaker_volume", { volume: v, mute: Boolean(mute), label }, label);
}

onEl("mini-spk-range", "input", (e) => {
  state.miniVolume = Math.max(0, Math.min(100, Number(e.target.value) || 0));
  renderMiniSpeaker();
});

onEl("mini-spk-apply", "click", () => {
  sendMiniSpeaker(miniSpeakerVolume(), Boolean(state.miniMute));
});

onEl("mini-spk-down", "click", () => {
  sendMiniSpeaker(miniSpeakerVolume() - 10, Boolean(state.miniMute));
});

onEl("mini-spk-mute", "click", () => {
  sendMiniSpeaker(miniSpeakerVolume(), !state.miniMute);
});

// 22:30 / 07:00 경계에서 화면을 열어 둔 채도 잠금 표시가 바뀌도록 30초마다 맞춘다.
setInterval(() => { if (state.session) renderMiniSpeaker(); }, 30000);
renderMiniSpeaker();


export function renderIotAutomation(auto) {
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

export function renderIotSeasonals() {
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

export function renderIotCommandLog() {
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

export async function loadIotCommands() {
  const { data, error } = await supabase.rpc("get_recent_iot_commands", { p_limit: 8 });
  if (error) return;   // 대표 계정이 아니면 조용히 넘어간다
  state.iotCommands = data ?? [];
  renderIotCommandLog();
}
