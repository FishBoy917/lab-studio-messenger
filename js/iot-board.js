/* =====================================================================
   iot-board.js — 🏠 IoT 전광판·멀티탭·환경/경보 렌더링(renderIot)
   연결: data.js(refreshAll→renderIot) · tabs.js(setTab('iot')) · iot.js / iot-controls.js
   ===================================================================== */
import { $, state, shortWhen, minutesSince } from './core.js';
import { fmtNum, presenceLabel, IOT_LOCKED_SEATS, toggleIotOutlet, renderIotControls } from './iot.js?v=2';
import { renderIotSeasonals, renderIotAutomation } from './iot-controls.js?v=2';

export function renderIot() {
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
