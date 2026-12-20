/* =====================================================================
   tabs.js — 탭 전환(setTab) · 오늘 현황 KPI 클릭 목록(openKpi)
   연결: auth.js(setSignedIn→setTab) · gems.js · index.html 탭 버튼
   ===================================================================== */
import { $, state, kstDayStartIso, statusLabels, easyTitle, supabase } from './core.js';
import { selectThread } from './chat.js';
import { renderIot } from './iot-board.js';
import { loadIotCommands } from './iot-controls.js';
import { renderTraffic } from './traffic.js';
import { renderDev } from './dev.js';
import { renderMp4Review } from './mp4-review.js?v=8';

/* ---------- 탭 ---------- */
// 관제실은 4탭이다(2026-12-17 '개발현황' 임시 추가). 제휴 카드 생성기는 affiliate.html 로 따로 있다.
// 2026-12-18: "mp4"(🎬 MP4 검수·승인 결재, P2) 탭 추가.
// 2026-12-20 대표님 지시 — 개발현황·Gems 탭 비활성화(UI 숨김). 재활성화하려면 true 로.
const TAB_FLAGS = { dev: false, gems: false };
const TAB_ORDER_ALL = ["office", "traffic", "iot", "week", "mp4", "dev", "gems"];  // 재활성화 시 원래 순서 복원용

// 활성 탭만. 비활성(flag false) dev·gems 는 제외하고, iot 는 맨 마지막에 오도록
const TABS = ["office", "traffic", "week", "mp4", ...(TAB_FLAGS.dev ? ["dev"] : []), ...(TAB_FLAGS.gems ? ["gems"] : []), "settings", "iot"];const KPI_MAP=[['d-created','all','전체'],['c-pending','pending','대기'],['c-active','in_progress','진행'],['d-closed','closed','종료']];function kpiRows(k){const s=Date.parse(kstDayStartIso());const t=state.tasks.filter((x)=>Date.parse(x.created_at)>=s);if(k==='all')return t;if(k==='closed')return t.filter((x)=>x.status==='completed'||x.status==='rejected');if(k==='in_progress')return t.filter((x)=>x.status==='in_progress');return t.filter((x)=>x.status==='pending'||x.status==='on_hold');}function openKpi(k, label) {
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
    b.textContent = easyTitle(t.title) + " · " + (t.assignee || "-") + " · " + (statusLabels[t.status] ?? t.status);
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


export function setTab(name, { updateHash = true } = {}) {
  state.tab = TABS.includes(name) ? name : "office";
  // Initialize hidden state for feature tabs
  for (const btn of document.querySelectorAll('.tab[data-feature]')) {
    btn.hidden = !TAB_FLAGS[btn.dataset.feature];
  }
  $("tab-office").classList.toggle("hidden", state.tab !== "office");
  $("tab-traffic").classList.toggle("hidden", state.tab !== "traffic");
  $("tab-iot").classList.toggle("hidden", state.tab !== "iot");
  $("tab-week")?.classList.toggle("hidden", state.tab !== "week");
  $("tab-mp4")?.classList.toggle("hidden", state.tab !== "mp4");
  $("tab-dev")?.classList.toggle("hidden", state.tab !== "dev");
  $("tab-gems")?.classList.toggle("hidden", state.tab !== "gems");
  $("tab-settings")?.classList.toggle("hidden", state.tab !== "settings");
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
  if (state.tab === "mp4") renderMp4Review();
  if (state.tab === "dev") renderDev();
  if (state.tab === "settings") renderSettings();
}


for (const btn of document.querySelectorAll(".tab")) {
  btn.addEventListener("click", () => setTab(btn.dataset.tab));
}

/* ⚙️ 설정 화면 (tabs.js 인라인, 2026-12-21) */
const SET_CH = [['lighthouse', '등대지기'], ['vector', '벡터 라이더 랩'], ['comma', '쉼표의자리'], ['commafinds', '쉼표 직구템'], ['nyunkkambbak', '눈깜빡'], ['gakkeum', '가끔,상추']];
const escS = (s) => String(s == null ? '' : s).replace(/[&<>\u0022']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '\u0022': '&quot;', '\'': '&#39;' }[c]));
const csvS = (v) => Array.isArray(v) ? v.join(', ') : '';
const listS = (v) => String(v || '').split(',').map((x) => x.trim()).filter(Boolean);
const bac = (id, label, on) => '<label class="set-chk"><input type="checkbox" id="' + id + '"' + (on ? ' checked' : '') + '> ' + label + '</label>';
const inpS = (id, label, val, attr) => '<label class="set-lb" for="' + id + '">' + label + '</label><input class="set-in" id="' + id + '"' + (attr || '') + ' value="' + escS(val) + '">';
const cardS = (t, h, body, key) => '<div class="set-card"><h3>' + t + '</h3><p class="set-hint">' + h + '</p>' + body + '<div class="set-row"><button type="button" class="btn primary small" data-save="' + key + '">저장</button><span class="set-note" data-note="' + key + '"></span></div></div>';
const numS = (v, d) => v != null ? v : d;
async function saveS(key, val) {
  try {
    const { error } = await supabase.rpc('lab_setting_save', { p_key: key, p_value: val });
    if (error) throw error;
    return '저장했습니다 · 1분 안에 반영';
  } catch (err) {
    return '저장하지 못했습니다: ' + String(err && err.message ? err.message : err);
  }
}
