/* =====================================================================
   iot.js — 🏠 IoT 현황 공통 상수·원격 제어 명령·제어 입력기 렌더링
   연결: iot-board.js(renderIot) · iot-controls.js(자동화/계절/로그) · data.js
   ===================================================================== */
import { $, state, supabase, sleep } from './core.js';
import { refreshAll, scheduleRefresh } from './data.js?v=66';
import { loadIotCommands, renderIotCommandLog } from './iot-controls.js?v=4';

/* ---------- IoT 현황 ---------- */
export function fmtNum(v, unit = "") {
  return v === null || v === undefined || Number.isNaN(Number(v)) ? "-" : `${v}${unit}`;
}

export function presenceLabel(v) {
  if (v === "present") return { main: "재실", sub: "집에 있습니다" };
  if (v === "not present") return { main: "외출", sub: "부재중" };
  return { main: "모름", sub: "SmartThings 응답 없음" };
}

/* ---------- IoT 원격 제어 (2026-12-14) ----------
   브라우저는 기기를 직접 부르지 않는다. enqueue_iot_command()로 큐에 넣으면
   집 VM의 iot_command_worker.py가 3초 안에 집어 실행하고, 끝나면 스냅샷을 바로 밀어 넣는다.
   잠근 구멍(1-2·3-4·3-3)은 DB RPC·VM 워커·이 화면 세 곳에서 모두 막는다. */
export const IOT_LOCKED_SEATS = {
  "3-4": "로봇청소기 충전 도크입니다. 끊기면 청소기가 충전되지 않아 잠갔습니다.",
  "3-3": "접속불량으로 사용을 중지한 구멍입니다."
};

export const IOT_LIFE_MODES = [
  { key: "away", label: "외출", quiet: true },
  { key: "home", label: "귀가", quiet: true },
  { key: "sleep", label: "취침", quiet: true },
  { key: "morning", label: "굿모닝" },
  { key: "rest", label: "휴식" },
  { key: "rest_end", label: "휴식 끝", slim: true },
  { key: "ventilation", label: "환기 20분" }
];

// ⚡ 기기 원클릭 순차 제어 — 멀티탭 전원 + IR 리모컨 + 회전까지 VM이 한 번에 실행한다.
export const IOT_DEVICE_SEQS = [
  { key: "sub_fan", label: "보조 선풍기", hint: "2-2 전원 → IR → 회전 4회" },
  { key: "main_fan", label: "메인 선풍기", hint: "2-1 전원 → IR → 회전" },
  { key: "heater", label: "온풍기", hint: "플러그 → IR 모드·풍량" },
  { key: "room_light", label: "방 조명", hint: "2-4 조명 · 끌 때 3-USB 리셋" },
  { key: "bath_fan", label: "화장실 선풍기", hint: "헤이홈 IR" },
  { key: "blanket", label: "전기장판", hint: "SmartThings 플러그" }
];

export const IOT_KIND_LABELS = {
  outlet: "구별 전원", life_mode: "생활모드", device_seq: "기기 순차",
  speaker_volume: "빅스비 볼륨", speaker_stop: "빅스비 정지",
  mini_speaker_volume: "구글 미니 볼륨"
};

export function iotCmdTitle(cmd) {
  const label = (cmd.payload && cmd.payload.label) || "";
  return label || IOT_KIND_LABELS[cmd.kind] || cmd.kind || "명령";
}

export function setIotStatus(kind, text) {
  const el = $("ctrl-status");
  if (!el) return;
  const tone = kind === "ok" ? " ok" : (kind === "bad" || kind === "error") ? " bad" : "";
  el.className = "ctrl-status" + (text ? " show" : "") + tone;
  el.textContent = text || "";
}

/* 22:30~07:00 KST — 구글 미니 볼륨 잠금 시간(화면·DB·워커와 같은 기준). */
export function miniSpeakerNightBlocked() {
  const kst = new Date(Date.now() + 9 * 3600 * 1000);
  const mins = kst.getUTCHours() * 60 + kst.getUTCMinutes();
  return mins >= 22 * 60 + 30 || mins < 7 * 60;
}

export function setIotBusy(busy) {
  state.iotSendBusy = Boolean(busy);
  const miniLocked = miniSpeakerNightBlocked();
  for (const btn of document.querySelectorAll("#seq-btns button, #life-btns button, #spk-presets button, #spk-apply, #spk-stop, #mini-spk-apply, #mini-spk-down, #mini-spk-mute")) {
    btn.disabled = state.iotSendBusy || (miniLocked && btn.id.startsWith("mini-spk-"));
  }
  const miniRange = $("mini-spk-range");
  if (miniRange) miniRange.disabled = miniLocked;
  for (const btn of document.querySelectorAll("#iot-strips .seat-tile")) {
    if (!btn.dataset.locked) btn.disabled = state.iotSendBusy;
  }
}

// 명령 1건을 큐에 넣고 완료/실패가 될 때까지 1초 간격으로 지켜본다(최대 45초).
export async function sendIotCommand(kind, payload, title) {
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

export function toggleIotOutlet(stripNum, outlet) {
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

export function toggleIotDevice(target, power) {
  const dev = IOT_DEVICE_SEQS.find((d) => d.key === target);
  if (!dev) return;
  sendIotCommand(
    "device_seq",
    { target: dev.key, power: Boolean(power), label: `${dev.label} ${power ? "켜기" : "끄기"}` },
    `${dev.label} ${power ? "켜기" : "끄기"}`
  );
}

export function renderIotDeviceSeq() {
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

export function renderIotControls() {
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
  // 구글 미니 볼륨 슬라이더 — 값은 state.miniVolume (iot-controls.js 가 갱신한다)
  const miniRange = $("mini-spk-range");
  if (miniRange) {
    if (!Number.isFinite(state.miniVolume)) state.miniVolume = Number(miniRange.value) || 45;
    miniRange.value = String(state.miniVolume);
    const miniLabel = $("mini-spk-val");
    if (miniLabel) miniLabel.textContent = `${state.miniVolume}%`;
    const miniStatus = $("mini-spk-status");
    if (miniStatus && miniStatus.textContent === "—") miniStatus.textContent = `${state.miniVolume}%`;
  }
  renderIotDeviceSeq();
  renderIotCommandLog();
}
