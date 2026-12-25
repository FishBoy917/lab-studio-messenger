/* =====================================================================
   tabs.js — 탭 전환(setTab) · 오늘 현황 KPI 클릭 목록(openKpi)
   연결: auth.js(setSignedIn→setTab) · gems.js · index.html 탭 버튼
   ===================================================================== */
import { $, state, kstDayStartIso, statusLabels, easyTitle, supabase } from './core.js';
import { selectThread } from './chat.js?v=1';
import { renderIot } from './iot-board.js?v=4';
import { loadIotCommands } from './iot-controls.js?v=4';
import { renderTraffic } from './traffic.js?v=3';
import { renderProgress } from './progress.js?v=3';
import { renderDev } from './dev.js?v=2';
import { renderMp4Review } from './mp4-review.js?v=16';

/* ---------- 탭 ---------- */
// 관제실은 4탭이다(2026-12-17 '개발현황' 임시 추가). 제휴 카드 생성기는 affiliate.html 로 따로 있다.
// 2026-12-18: "mp4"(🎬 MP4 검수·승인 결재, P2) 탭 추가.
// 2026-12-20 대표님 지시 — 개발현황·Gems 탭 비활성화(UI 숨김). 재활성화하려면 true 로.
const TAB_FLAGS = { dev: false, gems: false };
const TAB_ORDER_ALL = ["office", "traffic", "iot", "week", "mp4", "dev", "gems"];  // 재활성화 시 원래 순서 복원용

// 활성 탭만. 비활성(flag false) dev·gems 는 제외하고, iot 는 맨 마지막에 오도록
const TABS = ["office", "traffic", "week", "mp4", "progress", ...(TAB_FLAGS.dev ? ["dev"] : []), ...(TAB_FLAGS.gems ? ["gems"] : []), "settings", "iot"];const KPI_MAP=[['d-created','all','전체'],['c-pending','pending','대기'],['c-active','in_progress','진행'],['d-closed','closed','종료']];function kpiRows(k){const s=Date.parse(kstDayStartIso());const t=state.tasks.filter((x)=>Date.parse(x.created_at)>=s);if(k==='all')return t;if(k==='closed')return t.filter((x)=>x.status==='completed'||x.status==='rejected');if(k==='in_progress')return t.filter((x)=>x.status==='in_progress');return t.filter((x)=>x.status==='pending'||x.status==='on_hold');}function openKpi(k, label) {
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
  $("tab-progress")?.classList.toggle("hidden", state.tab !== "progress");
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
  if (state.tab === "progress") renderProgress();
  if (state.tab === "dev") renderDev();
  if (state.tab === "settings") renderSettings();
}


for (const btn of document.querySelectorAll(".tab")) {
  btn.addEventListener("click", () => setTab(btn.dataset.tab));
}

/* ⚙️ 설정 화면 (tabs.js 인라인, 2026-12-21) */
const SET_CH = [['lighthouse', '등대지기'], ['vector', '벡터 라이더 랩'], ['comma', '쉼표의자리'], ['commafinds', '쉼표 직구템'], ['nyunkkambbak', '눈깜빡'], ['gakkeum', '오늘의 한 장']];
const escS = (s) => String(s == null ? '' : s).replace(/[&<>\u0022']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '\u0022': '&quot;', '\'': '&#39;' }[c]));
const SET_CATS = ['올리브영 뷰티', '반려견/반려동물', '캠핑/아웃도어', '차량/바이크', '데스크/가젯', '패션/잡화', '육아'];
const SET_CAT_DEF = { comma: ['올리브영 뷰티', '반려견/반려동물'], commafinds: ['캠핑/아웃도어', '차량/바이크'] };
const listS = (v) => String(v || '').split(',').map((x) => x.trim()).filter(Boolean);
const bac = (id, label, on) => '<label class="set-chk"><input type="checkbox" id="' + id + '"' + (on ? ' checked' : '') + '> ' + label + '</label>';
const catOptsS = () => SET_CATS.map((x) => ({ v: x, l: x }));
const chipGroupS = (grp, opts, sel) => {
  const cur = (Array.isArray(sel) ? sel : []).map((x) => String(x));
  const all = opts.concat(cur.filter((x) => !opts.some((o) => String(o.v) === x)).map((x) => ({ v: x, l: x })));
  return '<div class="set-chips" role="group" data-grp="' + grp + '" data-multi="1">' + all.map((o) => { const on = cur.indexOf(String(o.v)) >= 0; return '<button type="button" class="set-chip' + (on ? ' on' : '') + '" aria-pressed="' + on + '" data-val="' + escS(o.v) + '">' + escS(o.l) + '</button>'; }).join('') + '</div>';
};
const numChipsS = (grp, vals, cur, unit) => {
  const c = Number(cur), all = vals.map(Number).filter((n) => isFinite(n));
  if (isFinite(c) && all.indexOf(c) < 0) all.unshift(c);
  return '<div class="set-chips" role="group" data-grp="' + grp + '" data-multi="0">' + all.map((n) => '<button type="button" class="set-chip' + (n === c ? ' on' : '') + '" aria-pressed="' + (n === c) + '" data-val="' + n + '">' + n.toLocaleString('ko-KR') + unit + '</button>').join('') + '</div>';
};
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
function settingsCardsTop(S) {
  const cat = S['sourcing.categories'] || {}, nch = S['news.channels'] || {};
  return (cardS('① 채널별 소싱 카테고리', '채널별로 쓸 카테고리를 골라 주세요.', '<div class="set-lb">쉼표의자리 카테고리</div>' + chipGroupS('set-src-comma', catOptsS(), Array.isArray(cat.comma) ? cat.comma : SET_CAT_DEF.comma) + '<div class="set-lb">쉼표 직구템 카테고리</div>' + chipGroupS('set-src-commafinds', catOptsS(), Array.isArray(cat.commafinds) ? cat.commafinds : SET_CAT_DEF.commafinds), 'sourcing.categories') +
    cardS('② 뉴스 범위·건수', '뉴스 이슈를 모을 채널과 한 번에 다룰 건수입니다.', '<div class="set-chks">' + bac('set-news-lighthouse', '등대지기', nch.lighthouse !== false) + bac('set-news-vector', '벡터 라이더 랩', nch.vector !== false) + '</div>' + '<div class="set-lb">한 번에 다룰 건수</div>' + numChipsS('set-news-max', [1, 2, 3, 4, 5], numS(S['news.max_per_run'], 2), '건'), 'news') +
    cardS('③ 제작·공개 스위치', '자동으로 처리할지 직접 결재할지 고릅니다.', '<div class="set-chks">' + bac('set-mp4-auto', '영상 자동 승인 — 끄면 직접 결재', S['mp4.auto_approve'] === true) + bac('set-sns-auto', 'SNS 자동 게시 — 끄면 직접 결재', S['sns.auto_post'] === true) + bac('set-ledger-private', 'D+3 퇴출 영상 자동 비공개', S['ledger.auto_private'] === true) + '</div>' + '<div class="set-lb">D+3 퇴출 기준 조회수</div>' + numChipsS('set-ledger-views', [100, 300, 500, 1000], numS(S['ledger.evict_min_views'], 300), '회'), 'produce'));
}
function settingsCardsBottom(S) {
  const yt = S['traffic.youtube_scope'] || {}, src = S['traffic.sourcing_scope'] || {};
  const ytCh = SET_CH.map(([k, l]) => bac('set-yt-ch-' + k, l, Array.isArray(yt.channels) ? yt.channels.includes(k) : true)).join('');
  return (cardS('④ 프리랜서', '큰 작업을 맡길 임시 개발자 사용 여부와 충전금 알림 기준입니다.', '<div class="set-chks">' + bac('set-fr-enabled', '유료 프리랜서 사용', S['freelancer.enabled'] !== false) + '</div>' + '<div class="set-lb">충전금 최소 알림 기준</div>' + numChipsS('set-fr-min', [1, 3, 5, 10], numS(S['freelancer.min_balance_usd'], 1), '달러'), 'freelancer') +
    cardS('⑤ 유튜브 트래픽 조회 설정', '채널 영상의 조회 지표를 볼 기간과 채널입니다.', '<div class="set-chks">' + bac('set-yt-enabled', '트래픽 조회 사용', yt.enabled !== false) + '</div>' + '<div class="set-lb">조회 기간</div>' + numChipsS('set-yt-days', [7, 14, 30, 90], numS(yt.period_days, 7), '일') + '<div class="set-chks">' + ytCh + '</div>', 'traffic.youtube_scope') +
    cardS('⑥ 상품 소싱 트래픽 조회 설정', '소싱 상품의 조회 지표를 볼 기간과 카테고리입니다.', '<div class="set-chks">' + bac('set-src-enabled', '트래픽 조회 사용', src.enabled !== false) + '</div>' + '<div class="set-lb">조회 기간</div>' + numChipsS('set-src-days', [7, 14, 30, 90], numS(src.period_days, 7), '일') + '<div class="set-lb">카테고리</div>' + chipGroupS('set-src-cats', catOptsS(), Array.isArray(src.categories) ? src.categories : SET_CATS.slice(0, 4)), 'traffic.sourcing_scope'));
}
async function renderSettings() {
  const root = $('settings-root');
  if (!root) return;
  root.innerHTML = '<p class="set-hint">불러오는 중…</p>';
  let S = {};
  try {
    const { data, error } = await supabase.from('lab_settings').select('key,value');
    if (error) throw error;
    for (const row of (data || [])) S[row.key] = row.value;
  } catch (err) {
    root.innerHTML = '<p class="set-note bad">설정을 불러오지 못했습니다: ' + escS(err && err.message ? err.message : err) + '</p>';
    return;
  }
  root.innerHTML = settingsCardsTop(S) + settingsCardsBottom(S);
  settingsBindSave(root, S);
}
function settingsSaveJobs(w, v, c, S) {
  const yt = S['traffic.youtube_scope'] || {}, src = S['traffic.sourcing_scope'] || {};
  const jobs = [];
  if (w === 'sourcing.categories') jobs.push(['sourcing.categories', { comma: listS(v('set-src-comma')), commafinds: listS(v('set-src-commafinds')) }]);
  else if (w === 'news') { jobs.push(['news.channels', { lighthouse: c('set-news-lighthouse'), vector: c('set-news-vector') }]); jobs.push(['news.max_per_run', Math.max(1, Math.min(5, Number(v('set-news-max')) || 2))]); }
  else if (w === 'produce') { jobs.push(['mp4.auto_approve', c('set-mp4-auto')]); jobs.push(['sns.auto_post', c('set-sns-auto')]); jobs.push(['ledger.auto_private', c('set-ledger-private')]); jobs.push(['ledger.evict_min_views', Math.max(0, Number(v('set-ledger-views')) || 0)]); }
  else if (w === 'freelancer') { jobs.push(['freelancer.enabled', c('set-fr-enabled')]); jobs.push(['freelancer.min_balance_usd', Number(v('set-fr-min')) || 0]); }
  else if (w === 'traffic.youtube_scope') jobs.push(['traffic.youtube_scope', { enabled: c('set-yt-enabled'), period_days: Math.max(1, Number(v('set-yt-days')) || 7), channels: SET_CH.map(([k]) => k).filter((k) => c('set-yt-ch-' + k)), metrics: Array.isArray(yt.metrics) ? yt.metrics : ['views', 'watch_time', 'subs'] }]);
  else if (w === 'traffic.sourcing_scope') jobs.push(['traffic.sourcing_scope', { enabled: c('set-src-enabled'), period_days: Math.max(1, Number(v('set-src-days')) || 7), categories: listS(v('set-src-cats')), metrics: Array.isArray(src.metrics) ? src.metrics : ['views', 'likes', 'comments'] }]);
  return jobs;
}
function settingsBindSave(root, S) {
  root.onclick = async (e) => {
    const chip = e.target.closest('.set-chip');
    if (chip) {
      const box = chip.closest('.set-chips');
      if (box && box.dataset.multi === '1') {
        const on = !chip.classList.contains('on');
        chip.classList.toggle('on', on); chip.setAttribute('aria-pressed', on ? 'true' : 'false');
      } else if (box) {
        for (const b of box.querySelectorAll('.set-chip.on')) { b.classList.remove('on'); b.setAttribute('aria-pressed', 'false'); }
        chip.classList.add('on'); chip.setAttribute('aria-pressed', 'true');
      }
      return;
    }
    const btn = e.target.closest('button[data-save]');
    if (!btn || btn.disabled) return;
    const w = btn.dataset.save, note = root.querySelector('[data-note="' + w + '"]');
    const v = (id) => { const box = root.querySelector('.set-chips[data-grp="' + id + '"]'); return box ? Array.from(box.querySelectorAll('.set-chip.on')).map((b) => b.dataset.val).join(',') : ''; }, c = (id) => { const el = $(id); return !!(el && el.checked); };
    const jobs = settingsSaveJobs(w, v, c, S);
    btn.disabled = true;
    let msg = '저장했습니다 · 1분 안에 반영';
    for (const [key, val] of jobs) { const res = await saveS(key, val); if (res.indexOf('저장하지 못했습니다') === 0) msg = res; }
    btn.disabled = false;
    if (note) { note.textContent = msg; note.className = 'set-note ' + (msg.indexOf('저장하지 못했습니다') === 0 ? 'bad' : 'ok'); }
  };
}
