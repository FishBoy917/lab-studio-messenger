/* =====================================================================
   🗓️ 주간 시간표 모듈 (schedule.js)
   
   역할:
   - 주간 시간표 탭(4번째 탭) UI 렌더링
   - 계획(schedule_plan) vs 실행(schedule_runs) 상태 표시
   - 월~일 격자(PC) / 오늘 카드+스와이프(모바일)
   - 슬롯 클릭 → 드로어(P3 공유 컴포넌트)
   
   주요 함수:
   - initSchedule() — 탭 초기화, 이벤트 바인딩
   - renderSchedule() — 주간 데이터 fetch → 격자/카드 렌더
   - openSlotDrawer(slot) — 드로어 열기(계획/실행/링크/연계 task)
   
   연결 지점:
   - app.js: setTab("week"), TABS 배열에 "week" 추가
   - index.html: #tab-week 섹션, #tab-btn-week 버튼
   - drawer.js: 공유 드로어 컴포넌트(P3와 동일)
   ===================================================================== */

import { openDrawer, closeDrawer } from './drawer.js';

const WEEKDAYS = ['월', '화', '수', '목', '금', '토', '일'];
const WEEKDAYS_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const STATE_COLORS = {
  done: { light: '#15803d', dark: '#4ade80', label: '완료', icon: '🟢' },
  partial: { light: '#a86200', dark: '#fbbf24', label: '일부', icon: '🟡' },
  pending: { light: '#a86200', dark: '#fbbf24', label: '진행', icon: '🟡' },
  planned: { light: '#6b7590', dark: '#8b9ab6', label: '예정', icon: '⚪' },
  missed: { light: '#b4232f', dark: '#f87171', label: '누락', icon: '🔴' },
  skipped: { light: '#6b7590', dark: '#8b9ab6', label: '건너뜀', icon: '⚪' },
  rest: { light: '#6b7590', dark: '#8b9ab6', label: '여유', icon: '⚪' }
};

const state = {
  weekStart: null,
  data: null,
  selectedDay: 0,
  ready: false
};

const $ = (id) => document.getElementById(id);

/* ===== 초기화 ===== */
export function initSchedule() {
  if (state.ready) return;
  state.ready = true;
  
  // 이번 주 월요일
  const today = new Date();
  const day = today.getDay();
  const diff = day === 0 ? -6 : 1 - day;
  state.weekStart = new Date(today);
  state.weekStart.setDate(today.getDate() + diff);
  state.weekStart.setHours(0, 0, 0, 0);
  
  // 이벤트
  $('week-prev')?.addEventListener('click', () => moveWeek(-1));
  $('week-next')?.addEventListener('click', () => moveWeek(1));
  $('week-today')?.addEventListener('click', () => goToday());
  
  renderSchedule();
}

export function renderSchedule() {
  if (!state.ready) initSchedule();
  fetchWeekData();
}

/* ===== 주 이동 ===== */
function moveWeek(delta) {
  state.weekStart.setDate(state.weekStart.getDate() + delta * 7);
  renderSchedule();
}

function goToday() {
  const today = new Date();
  const day = today.getDay();
  const diff = day === 0 ? -6 : 1 - day;
  state.weekStart = new Date(today);
  state.weekStart.setDate(today.getDate() + diff);
  state.weekStart.setHours(0, 0, 0, 0);
  renderSchedule();
}

/* ===== 데이터 fetch ===== */
async function fetchWeekData() {
  const dateStr = state.weekStart.toISOString().slice(0, 10);
  
  // TODO: Supabase RPC 호출 (get_schedule_week)
  // 임시 mock 데이터
  state.data = {
    week_start: dateStr,
    days: Array(7).fill(null).map((_, i) => ({
      date: addDays(state.weekStart, i).toISOString().slice(0, 10),
      slots: []
    }))
  };
  
  renderUI();
}

function addDays(date, days) {
  const result = new Date(date);
  result.setDate(result.getDate() + days);
  return result;
}

/* ===== UI 렌더링 ===== */
function renderUI() {
  renderHeader();
  
  if (window.innerWidth >= 1024) {
    renderGrid();
  } else {
    renderMobile();
  }
}

function renderHeader() {
  const end = addDays(state.weekStart, 6);
  const range = `${state.weekStart.getMonth() + 1}/${state.weekStart.getDate()} ~ ${end.getMonth() + 1}/${end.getDate()}`;
  
  const el = $('week-range');
  if (el) el.textContent = range;
  
  // 완료율 계산
  const total = state.data?.days.reduce((sum, day) => sum + day.slots.filter(s => s.judged).length, 0) || 0;
  const done = state.data?.days.reduce((sum, day) => sum + day.slots.filter(s => s.state === 'done').length, 0) || 0;
  const rate = total > 0 ? Math.round((done / total) * 100) : 0;
  
  const rateEl = $('week-rate');
  if (rateEl) rateEl.textContent = `완료율 ${rate}%`;
}

function renderGrid() {
  const grid = $('week-grid');
  if (!grid) return;
  
  grid.innerHTML = '';
  grid.className = 'week-grid';
  
  // 헤더 행
  const header = document.createElement('div');
  header.className = 'week-header';
  header.innerHTML = '<div class="week-time-col">시간</div>';
  
  const today = new Date().toISOString().slice(0, 10);
  
  for (let i = 0; i < 7; i++) {
    const date = addDays(state.weekStart, i);
    const dateStr = date.toISOString().slice(0, 10);
    const isToday = dateStr === today;
    
    const cell = document.createElement('div');
    cell.className = `week-day-header${isToday ? ' today' : ''}`;
    cell.innerHTML = `<div class="week-day-name">${WEEKDAYS[i]}</div><div class="week-day-date">${date.getMonth() + 1}/${date.getDate()}</div>`;
    header.appendChild(cell);
  }
  
  grid.appendChild(header);
  
  // 시간 행들 (임시 - 실제 데이터 연결 필요)
  for (let hour = 0; hour < 24; hour++) {
    const row = document.createElement('div');
    row.className = 'week-row';
    
    const timeCell = document.createElement('div');
    timeCell.className = 'week-time-col';
    timeCell.textContent = `${String(hour).padStart(2, '0')}:00`;
    row.appendChild(timeCell);
    
    for (let day = 0; day < 7; day++) {
      const cell = document.createElement('div');
      cell.className = 'week-cell';
      cell.dataset.day = day;
      cell.dataset.hour = hour;
      
      // 임시 빈 칸
      cell.innerHTML = '<div class="week-slot-empty"></div>';
      
      row.appendChild(cell);
    }
    
    grid.appendChild(row);
  }
}

function renderMobile() {
  const container = $('week-mobile');
  if (!container) return;
  
  container.innerHTML = '';
  
  // 요일 탭
  const tabs = document.createElement('div');
  tabs.className = 'week-mobile-tabs';
  
  const today = new Date().toISOString().slice(0, 10);
  
  for (let i = 0; i < 7; i++) {
    const date = addDays(state.weekStart, i);
    const dateStr = date.toISOString().slice(0, 10);
    const isToday = dateStr === today;
    const isSelected = i === state.selectedDay;
    
    const tab = document.createElement('button');
    tab.className = `week-mobile-tab${isSelected ? ' active' : ''}${isToday ? ' today' : ''}`;
    tab.textContent = WEEKDAYS[i];
    tab.addEventListener('click', () => {
      state.selectedDay = i;
      renderMobile();
    });
    
    tabs.appendChild(tab);
  }
  
  container.appendChild(tabs);
  
  // 선택된 날의 슬롯들
  const slots = document.createElement('div');
  slots.className = 'week-mobile-slots';
  
  const dayData = state.data?.days[state.selectedDay];
  if (dayData && dayData.slots.length > 0) {
    dayData.slots.forEach(slot => {
      const card = createSlotCard(slot);
      slots.appendChild(card);
    });
  } else {
    slots.innerHTML = '<div class="week-empty">이 날은 일정이 없습니다</div>';
  }
  
  container.appendChild(slots);
}

function createSlotCard(slot) {
  const card = document.createElement('div');
  card.className = `week-slot-card state-${slot.state}`;
  
  const stateInfo = STATE_COLORS[slot.state] || STATE_COLORS.rest;
  
  card.innerHTML = `
    <div class="week-slot-time">${formatTime(slot.start_min)} ~ ${formatTime(slot.end_min)}</div>
    <div class="week-slot-title">${slot.title}</div>
    <div class="week-slot-meta">
      <span class="week-slot-assignee">${slot.assignee || ''}</span>
      <span class="week-slot-state">${stateInfo.icon} ${stateInfo.label}</span>
    </div>
  `;
  
  card.addEventListener('click', () => openSlotDrawer(slot));
  
  return card;
}

function formatTime(minutes) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

/* ===== 드로어 (P3 공유) ===== */
function openSlotDrawer(slot) {
  const content = `
    <div class="drawer-section">
      <h3>계획</h3>
      <div class="drawer-field">
        <span class="drawer-label">시간</span>
        <span class="drawer-value">${formatTime(slot.start_min)} ~ ${formatTime(slot.end_min)}</span>
      </div>
      <div class="drawer-field">
        <span class="drawer-label">제목</span>
        <span class="drawer-value">${slot.title}</span>
      </div>
      <div class="drawer-field">
        <span class="drawer-label">담당</span>
        <span class="drawer-value">${slot.assignee || '-'}</span>
      </div>
    </div>
    
    <div class="drawer-section">
      <h3>실행</h3>
      <div class="drawer-field">
        <span class="drawer-label">상태</span>
        <span class="drawer-value">${STATE_COLORS[slot.state]?.label || '-'}</span>
      </div>
      ${slot.note ? `<div class="drawer-field"><span class="drawer-label">메모</span><span class="drawer-value">${slot.note}</span></div>` : ''}
      ${slot.link_url ? `<div class="drawer-field"><span class="drawer-label">결과</span><a href="${slot.link_url}" target="_blank" class="drawer-link">링크 열기</a></div>` : ''}
    </div>
    
    <div class="drawer-actions">
      <button class="btn ghost" onclick="window.scheduleModule.markDone('${slot.slot_key}', '${slot.date}')">완료로 표시</button>
      <button class="btn ghost" onclick="window.scheduleModule.markSkipped('${slot.slot_key}', '${slot.date}')">건너뜀</button>
    </div>
  `;
  
  openDrawer(slot.title, content);
}

/* ===== 수동 기록 ===== */
export async function markDone(slotKey, date) {
  // TODO: Supabase RPC 호출
  console.log('Mark done:', slotKey, date);
  closeDrawer();
  renderSchedule();
}

export async function markSkipped(slotKey, date) {
  // TODO: Supabase RPC 호출
  console.log('Mark skipped:', slotKey, date);
  closeDrawer();
  renderSchedule();
}

// 전역 노출 (drawer 버튼용)
if (typeof window !== 'undefined') {
  window.scheduleModule = { markDone, markSkipped };
}
