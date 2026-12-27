/* =====================================================================
   🎬 mp4-review.js — P2: 최종 MP4 검수·승인 결재 화면 (2026-12-18)
   - Supabase public.mp4_reviews 실데이터를 읽어 카드(영상 미리보기·마크 1차 검수·정보)로 보여 준다.
   - 대표가 [✅ 승인] [⏸ 보류] [✏️ 수정 + 코멘트] → RPC mp4_review_decide → 상태 전이.
   - approved 만 업로드 가능(그 외엔 "업로드 불가" 표시). 승인 후 워커가 업로드(dry-run 검증)·홍보 후속을 집는다.
   연결: js/tabs.js(setTab('mp4')→renderMp4Review) · index.html(#tab-mp4) · js/week.js(드로어 → window.mp4Review.focus)
   ===================================================================== */
import { supabase, kstDayStartIso } from './core.js';

const CHANNEL_NAMES = {
  gakkeum: '오늘의 한 장', vector: '벡터 라이더 랩', lighthouse: '등대지기',
  comma: '쉼표의자리', nyunkkambbak: '눈깜빡', commafinds: '쉼표 직구템'
};
const STATUS_META = {
  pending:  { icon: '⏳', label: '승인 대기', cls: 'pending' },
  approved: { icon: '✅', label: '승인',      cls: 'approved' },
  hold:     { icon: '⏸', label: '보류',      cls: 'hold' },
  revision: { icon: '✏️', label: '수정 요청', cls: 'revision' },
  discarded: { icon: '🗑️', label: '폐기', cls: 'discarded' }
};
const FILTERS = [
  { key: 'all', label: '전체' },
  { key: 'pending', label: '⏳ 승인 대기' },
  { key: 'approved', label: '✅ 승인' },
  { key: 'hold', label: '⏸ 보류' },
  { key: 'revision', label: '✏️ 수정' },
  { key: 'uploaded', label: '📤 업로드 완료' }
];
function isUploadedToday(r) {
  if (!(r && r.status === 'approved' && r.uploaded_at)) return false;
  const t = Date.parse(r.uploaded_at), start = Date.parse(kstDayStartIso());
  return !isNaN(t) && !isNaN(start) && t >= start;
}
function isUploadedAny(r) { return !!(r && r.status === 'approved' && r.uploaded_at); }

const REV_REASONS = [
  { code: 'cut', label: '화면 잘림·구도' }, { code: 'dup', label: '장면 중복' },
  { code: 'sub', label: '자막·싱크' }, { code: 'qual', label: '화질·전환' },
  { code: 'topic', label: '주제·소재 부적합' }, { code: 'script', label: '대본·훅 부족' },
  { code: 'audio', label: '음성·BGM 이상' }, { code: 'etc', label: '기타' }
];
// 2026-12-22: 쇼핑 카드 전용 사유 — 상품 문제(탈락+교체) / 편집 문제(같은 상품 재제작)
const SHOP_REASONS = [
  { code: 'pbad',   label: '상품 불량·파손',       group: 'product' },
  { code: 'pstock', label: '품절·판매 종료',       group: 'product' },
  { code: 'pprice', label: '가격·정보 오류',       group: 'product' },
  { code: 'ptopic', label: '주제·소재와 안 맞음',   group: 'product' },
  { code: 'pother', label: '기타(상품)',           group: 'product' },
  { code: 'cut',    label: '화면 잘림·구도',       group: 'edit' },
  { code: 'dup',    label: '장면 중복',            group: 'edit' },
  { code: 'sub',    label: '자막·싱크',            group: 'edit' },
  { code: 'qual',   label: '화질·전환',            group: 'edit' },
  { code: 'script', label: '대본·훅 부족',         group: 'edit' },
  { code: 'audio',  label: '음성·BGM 이상',        group: 'edit' },
  { code: 'etc',    label: '기타(편집)',           group: 'edit' }
];

const state = {
  ready: false,
  rows: [],
  filter: 'pending',   // 2026-12-19 대표 지시 #56535: 기본은 ⏳ 승인 대기 — 결재하면 카드가 화면에서 사라진다
  busy: '',
  loadSeq: 0,
  focusId: '',
  drafts: {},      // 입력 중인 코멘트 보존(15초 자동 새로고침에 덮이지 않게)
  revs: {},        // 카드별 수정 요청 사유 체크 상태(id → [code…]) — 재렌더에도 유지
  recogs: {},      // 카드별 음성 인식 객체 — 재렌더가 되어도 녹음이 끊기지 않게
  recordingId: '', // 지금 녹음 중인 카드 id
  snsRows: [],
  snsBusy: false,
  switches: { loaded: false, ok: true, video: true, sns: true, busy: '' },
  wideIds: new Set(),   // 16:9 가로 영상으로 확인된 카드 — 새로고침 때도 넓은 배치 유지
  timer: null
};

function $(id) { return document.getElementById(id); }
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function fmtTs(iso) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return String(iso);
  try {
    return d.toLocaleString('ko-KR', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  } catch (_) { return d.toISOString().replace('T', ' ').slice(5, 16); }
}
function hm(iso) {          // ISO → 'HH:MM'(로컬) — 고정댓글 대기 예정 시각 표시용
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  const p = (n) => String(n).padStart(2, '0');
  return p(d.getHours()) + ':' + p(d.getMinutes());
}

function pinState(r) {
  const m = r.meta || {};
  const s = m.pinned_status || '';
  if (s === 'posted') return { cls: 'ok', text: '달림 ✓' + (m.pinned_at ? ' (' + hm(m.pinned_at) + ')' : '') };
  if (s === 'failed') return { cls: 'bad', text: '실패 ✕' + (m.pinned_error ? ' · ' + String(m.pinned_error).slice(0, 40) : '') };
  if (s === 'waiting' || m.pinned_pending) {
    const hhmm = hm(m.pinned_due_at || m.publish_at_utc || '');
    return { cls: 'wait', text: '대기' + (hhmm ? '(' + hhmm + ')' : '') };
  }
  return { cls: 'off', text: '—' };
}

function fmtDur(sec) {
  const n = Number(sec);
  if (!isFinite(n) || n <= 0) return '-';
  return (Math.round(n * 10) / 10).toFixed(1) + '초';
}
function fmtSize(b) {
  const n = Number(b);
  if (!isFinite(n) || n <= 0) return '-';
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + 'MB';
  return Math.round(n / 1024) + 'KB';
}
function channelName(r) {
  return r.channel_name || CHANNEL_NAMES[r.channel] || r.channel || '-';
}
/* ---------- 쇼츠(S)·롱폼(L) 형식 표기 (2026-12-24 대표님 확정 · mp4_reviews.format) ---------- */
function fmtTag(r) { return (r && r.format === 'longform') ? 'L' : 'S'; }
function fmtBadge(r) {
  const t = fmtTag(r);
  return '<span class="mp4-fmt" title="' + (t === 'L' ? '롱폼' : '쇼츠') + '">(' + t + ')</span>';
}
function longformInfo(r) {
  if (fmtTag(r) !== 'L') return '';
  const m = r.meta || {};
  const bits = [];
  if (Array.isArray(m.clips)) bits.push('🧩 클립 ' + m.clips.length + '개');
  if (Array.isArray(m.chapters)) bits.push('📑 챕터 ' + m.chapters.length + '개');
  return bits.length ? '<span>' + esc(bits.join(' · ')) + '</span>' : '';
}
// 사유를 체크했거나 기타 내용을 입력·녹음 중인 카드가 있으면 15초 자동 새로고침을 건너뛴다
function isEditing() {
  if (Object.values(state.revs).some((a) => a && a.length)) return true;
  return Object.values(state.drafts).some((v) => String(v || '').length > 0);
}
function pickedRevs(id) { return Array.isArray(state.revs[id]) ? state.revs[id] : []; }
function reasonBox(id, x) {
  const on = pickedRevs(id).includes(x.code);
  return '<label class="mp4-rcheck' + (on ? ' on' : '') + '"><input type="checkbox" class="mp4-rbox" data-rev-code="' + x.code + '"' + (on ? ' checked' : '') + '><span class="mp4-rbox-mark" aria-hidden="true">✓</span><span>' + esc(x.label) + '</span></label>';
}
function reasonBoxes(id, group) {
  return SHOP_REASONS.filter((x) => x.group === group).map((x) => reasonBox(id, x)).join('');
}
function reasonsHtml(id, isCab) {
  if (!isCab) return '<div class="mp4-reasons" data-mid="' + esc(id) + '">' + REV_REASONS.map((x) => reasonBox(id, x)).join('') + '</div>';
  return '<div class="mp4-rgroup-t">상품 문제 (탈락 + 다음 상품으로 교체)</div>'
    + '<div class="mp4-reasons mp4-rgroup" data-mid="' + esc(id) + '">' + reasonBoxes(id, 'product') + '</div>'
    + '<div class="mp4-rgroup-t">편집 문제 (같은 상품 재제작)</div>'
    + '<div class="mp4-reasons mp4-rgroup" data-mid="' + esc(id) + '">' + reasonBoxes(id, 'edit') + '</div>';
}

/* ---------- 게시 스위치 (2026-12-26 P2) — post.switches { v:2, video, sns } · 수동 승인(off·기본) ↔ 자동 승인(on) ---------- */
const SWITCH_KEY = 'post.switches';
const SWITCH_V2 = 2;   // 2026-12-26 P2 — 값 모양 {"v":2,"video":bool,"sns":bool} · v 없음(1단계 값)은 수동으로 읽는다
const SWITCH_DEFS = [
  { key: 'video', label: '영상 자동 게시' },
  { key: 'sns', label: 'SNS 자동 게시' }
];
// 워커 post_switch_state 와 같은 규칙 — v===2 이고 x === true 만 자동(on) · 없음·1단계 값·이상값·깨진 값=수동(off)
function swParse(raw) {
  let v = raw;
  if (typeof v === 'string') { try { v = JSON.parse(v); } catch (_) { return { video: false, sns: false }; } }
  if (!v || typeof v !== 'object' || Array.isArray(v) || v.v !== SWITCH_V2) return { video: false, sns: false };
  return { video: v.video === true, sns: v.sns === true };
}
async function loadSwitches(silent = false) {
  try {
    const { data, error } = await supabase.from('lab_settings').select('key,value').eq('key', SWITCH_KEY).maybeSingle();
    if (error) throw error;
    const parsed = data ? swParse(data.value) : { video: false, sns: false };
    Object.assign(state.switches, parsed, { loaded: true, ok: true });
  } catch (err) {
    state.switches.loaded = true;
    state.switches.ok = false;      // 못 읽음 — 워커도 자동 승인 없이 수동으로 동작 · 화면은 수동으로 보여 주고 누를 수 없게 잠근다
    state.switches.video = false;
    state.switches.sns = false;
    if (!silent) console.warn('switch load failed', err);
  }
  paintSwitches();
}
function swWaitVideo() { return state.rows.filter((r) => r.status === 'pending' && !isUploadedAny(r)).length; }
function swWaitSns() {
  return (Array.isArray(state.snsRows) ? state.snsRows : []).filter((r) => r.status === 'pending' || r.status === 'approved').length;
}
function paintSwitches() {
  const box = $('mp4-switches');
  if (!box) return;
  const sw = state.switches;
  if (!sw.loaded) { box.innerHTML = '<span class="mp4-sw-wait">스위치 상태 확인 중…</span>'; return; }
  box.innerHTML = SWITCH_DEFS.map((d) => {
    const on = !!sw[d.key];
    const busy = sw.busy === d.key;
    const lock = !sw.ok || !!sw.busy;
    const n = d.key === 'sns' ? swWaitSns() : swWaitVideo();
    const hint = d.key === 'sns'
      ? (on ? '자동 — 검수 통과 SNS 글을 바로 게시해요(Threads 일상·광고 · 오늘 것)' : '수동 — 대표님이 승인한 글만 게시해요(Threads 일상·광고 · 오늘 것)' + (n ? ' · 대기 ' + n + '건' : ''))
      : (on ? '자동 — 검수 통과 영상을 바로 승인·업로드해요' : '수동 — 대표님이 승인한 영상만 올라가요' + (n ? ' · 대기 ' + n + '건' : ''));
    return '<button type="button" class="mp4-sw' + (on ? ' on' : '') + '" role="switch" aria-checked="' + (on ? 'true' : 'false') + '"'
      + ' data-mp4-sw="' + d.key + '" title="' + esc(d.label + ' — ' + hint) + '" aria-label="' + esc(d.label + ' — ' + hint) + '"' + (lock ? ' disabled' : '') + '>'
      + '<span class="mp4-sw-k">' + d.label + '</span>'
      + '<span class="mp4-sw-v">' + (busy ? '저장 중…' : (on ? '자동' : '수동')) + '</span>'
      + '<span class="mp4-sw-track" aria-hidden="true"><i></i></span>'
      + '</button>';
  }).join('') + (sw.ok ? '' : '<span class="mp4-sw-err" role="status">스위치 상태를 읽지 못해 잠갔어요 — 자동 승인 없이 수동으로 동작 중</span>');
}
async function toggleSwitch(key) {
  const sw = state.switches;
  const def = SWITCH_DEFS.find((d) => d.key === key);
  if (!def || sw.busy || !sw.ok) return;
  const next = { v: SWITCH_V2, video: sw.video, sns: sw.sns };
  next[key] = !sw[key];
  sw.busy = key;
  paintSwitches();
  try {
    const { error } = await supabase.rpc('lab_setting_save', { p_key: SWITCH_KEY, p_value: next });
    if (error) throw error;
    sw.busy = '';
    await loadSwitches();          // 로컬이 아니라 DB 값을 다시 읽어 표시한다
    toast(def.label + (next[key] ? ' 자동 — 검수 통과 건을 바로 승인·게시해요' : ' 수동 — 대표님이 승인한 것만 올라가요(이미 시작한 업로드·예약 공개는 그대로)') + ' · 1분 안에 반영돼요');
  } catch (err) {
    sw.busy = '';
    await loadSwitches(true);      // 실패해도 DB 값으로 되돌아간다
    toast(def.label + '를 바꾸지 못했어요: ' + String((err && err.message) || err || ''), true);
  }
}

/* ---------- 초기화 ---------- */
export function initMp4Review() {
  if (state.ready) return;
  state.ready = true;

  const list = $('mp4-list');
  if (list) {
    list.addEventListener('input', (e) => {
      const ta = e.target.closest('.mp4-comment');
      if (ta && ta.dataset.mid) state.drafts[ta.dataset.mid] = ta.value;
    });
    // 수정 요청 사유 체크박스(여러 개 동시 체크) — 선택 상태는 state.revs 에 보관해 재렌더에도 유지한다
    list.addEventListener('change', (e) => {
      const cb = e.target.closest('.mp4-rbox');
      if (!cb) return;
      const card0 = cb.closest('[data-mp4-id]');
      if (!card0) return;
      const id = card0.dataset.mp4Id;
      const picked = Array.from(card0.querySelectorAll('.mp4-rbox')).filter((b) => b.checked).map((b) => b.dataset.revCode);
      state.revs[id] = picked;
      const wrap = cb.closest('.mp4-rcheck');
      if (wrap) wrap.classList.toggle('on', cb.checked);
      const etcOn = picked.includes('etc') || picked.includes('pother');
      const ta0 = card0.querySelector('.mp4-comment');
      const lb0 = card0.querySelector('label.mp4-clabel');
      if (ta0) ta0.hidden = !etcOn;
      if (lb0) lb0.hidden = !etcOn;
      if ((cb.dataset.revCode === 'etc' || cb.dataset.revCode === 'pother') && cb.checked && ta0) ta0.focus();
    });
    list.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-mp4-act]');
      if (!btn) return;
      const card = btn.closest('[data-mp4-id]');
      if (!card) return;
    
      if (btn.dataset.mp4Act === 'mic') {
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SR) {
          toast('이 브라우저는 음성 인식을 지원하지 않습니다. Chrome에서 사용해 주세요.', true);
          return;
        }

        const id = card.dataset.mp4Id;
        const findTa = () => {
          const c = document.getElementById('mp4-card-' + id);
          return c ? c.querySelector('.mp4-comment') : null;
        };
        const setMicText = (text) => {
          const c = document.getElementById('mp4-card-' + id);
          const b = c ? c.querySelector('[data-mp4-act="mic"]') : null;
          if (b) b.textContent = text;
        };

        // 인식 객체는 카드 DOM 이 아니라 state 에 보관한다 — 새로고침 재렌더에도 녹음이 이어진다
        if (!state.recogs[id]) {
          const rec = new SR();
          rec.lang = 'ko-KR';
          rec.interimResults = true;
          rec.continuous = true;

          rec.onresult = (e) => {
            const ta = findTa();
            if (!ta) return;
            const base = rec._base || '';
            let finalText = '';
            let interim = '';

            for (let i = 0; i < e.results.length; i++) {
              const transcript = e.results[i][0].transcript;
              if (e.results[i].isFinal) finalText += (finalText ? ' ' : '') + transcript;
              else interim += transcript;
            }
            ta.value = (base + ' ' + finalText + ' ' + interim).trim();
            state.drafts[id] = ta.value;
          };

          rec.onstart = () => {
            const ta = findTa();
            rec._base = ta ? ta.value : ''; // Store initial text
            rec.recording = true;
            state.recordingId = id;
            setMicText('⏹ 정지');
          };

          rec.onend = () => {
            rec.recording = false;
            if (state.recordingId === id) state.recordingId = '';
            setMicText('🎤 말로 입력');
          };

          rec.onerror = (e) => {
            if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
              toast('마이크 권한이 없습니다. 주소창 왼쪽 마이크 아이콘에서 허용해 주세요.', true);
            }
            rec.recording = false;
            rec.onend();
          };
          state.recogs[id] = rec;
        }

        const rec = state.recogs[id];
        if (rec.recording) {
          rec.stop();
        } else {
          rec.start();
        }
        return;
      }
    
      decide(card.dataset.mp4Id, btn.dataset.mp4Act);
    });
    // 모바일 재생 실패 안내(2026-12-19): video 의 error 는 버블링하지 않아 capture 로 받는다
    list.addEventListener('error', (e) => {
      const v = e.target && e.target.closest ? e.target.closest('.mp4-video') : null;
      if (!v) return;
      const hint = v.parentElement ? v.parentElement.querySelector('[data-mp4-hint]') : null;
      if (hint) hint.hidden = false;
    }, true);
    list.addEventListener('loadeddata', (e) => {
      const v = e.target && e.target.closest ? e.target.closest('.mp4-video') : null;
      if (!v) return;
      const hint = v.parentElement ? v.parentElement.querySelector('[data-mp4-hint]') : null;
      if (hint) hint.hidden = true;
    }, true);
    // 16:9 롱폼(가로 영상)은 카드 전체를 넓은 미디어 영역으로 자동 배치한다
    list.addEventListener('loadedmetadata', (e) => {
      const v = e.target && e.target.closest ? e.target.closest('.mp4-video') : null;
      if (!v) return;
      const card = v.closest('[data-mp4-id]');
      if (!card) return;
      const wide = v.videoWidth > 0 && v.videoHeight > 0 && v.videoWidth > v.videoHeight;
      if (wide) state.wideIds.add(card.dataset.mp4Id); else state.wideIds.delete(card.dataset.mp4Id);
      card.classList.toggle('wide', wide);
    }, true);
  }
  const filters = $('mp4-summary');
  if (filters) {
    filters.addEventListener('click', (e) => {
      const go = e.target.closest('[data-mp4-goto]');
      if (go) {
        const sec = $('sns-review-section');
        if (sec && !sec.hidden) sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
      }
      const btn = e.target.closest('[data-mp4-filter]');
      if (!btn) return;
      const next = btn.dataset.mp4Filter || 'all';
      if (state.filter === next) { paint(); return; }
      state.filter = next;
      loadMp4();      // 필터가 바뀔 때만 그 필터에 보일 카드의 meta · mark_result 도 함께 다시 읽는다
    });
  }
  $('mp4-refresh')?.addEventListener('click', () => { loadMp4(); loadSnsReview(); loadSwitches(true); });

  // 게시 스위치 — 누르면 lab_setting_save 로 저장하고 DB 값을 다시 읽어 표시한다(2026-12-26 CS)
  const swBox = $('mp4-switches');
  if (swBox) {
    swBox.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-mp4-sw]');
      if (!btn || btn.disabled) return;
      toggleSwitch(btn.dataset.mp4Sw);
    });
  }

  // SNS 게시 승인 대기 섹션 — 결재 버튼 위임
  const snsList = $('sns-review-list');
  if (snsList) {
    snsList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-sns-act]');
      if (!btn) return;
      const card = btn.closest('[data-sns-id]');
      if (!card) return;
      decideSns(card.dataset.snsId, btn.dataset.snsAct);
    });
  }

  // 이 탭이 보일 때만 15초마다 자동 재조회 (워커가 승인/수정 후속을 반영한 결과를 따라간다)
  clearInterval(state.timer);
  state.timer = setInterval(() => {
    const pane = $('tab-mp4');
    if (!pane || pane.classList.contains('hidden')) return;
    if (document.hidden) return;   // 2026-12-25 Egress: 백그라운드 탭에서는 폴링하지 않는다
    if (state.busy) return;
    if (isEditing()) return;   // 사유 체크·기타 입력·녹음 중에는 15초 자동 새로고침을 건너뛴다
    loadMp4(true);
    loadSnsReview(true);
    loadSwitches(true);
  }, 15000);
}

export function renderMp4Review() {
  initMp4Review();
  loadMp4();
  loadSnsReview();
  loadSwitches();
}

// 2026-12-25 Egress: 목록 조회에서 무거운 meta · mark_result(jsonb)를 뺀다.
// 화면에 실제로 그릴 카드(지금 필터)의 것만 id 묶음 1회로 따로 읽어 붙인다(대개 1~4행).
const MP4_LIST_COLS = 'id,created_at,channel,channel_name,title,file_path,video_url,thumb_url,duration_sec,'
  + 'size_bytes,status,reviewed_by,reviewed_at,mark_overall,mark_summary,slot_key,run_date,source,'
  + 'revision_round,parent_id,revision_note,upload_status,upload_url,uploaded_at,promo_task_id,format';

function rowsForFilter(rows) {
  return rows.filter((r) => r.status !== 'discarded'
    && (state.filter === 'uploaded' ? isUploadedToday(r) : (!isUploadedAny(r) && (state.filter === 'all' || r.status === state.filter))));
}

export async function loadMp4(silent = false) {
  // 입력 중인 코멘트(초안)나 체크한 사유가 있으면 자동 새로고침은 건넌다 — 타이핑이 지워지지 않게
  if (silent && isEditing()) return;
  const seq = ++state.loadSeq;
  try {
    const { data, error } = await supabase
      .from('mp4_reviews')
      .select(MP4_LIST_COLS)
      .order('created_at', { ascending: false })
      .limit(60);
    if (seq !== state.loadSeq) return;
    if (error) throw error;
    const list = Array.isArray(data) ? data : [];
    const ids = rowsForFilter(list).map((r) => r.id);
    const extra = {};
    if (ids.length) {
      const det = await supabase.from('mp4_reviews').select('id,meta,mark_result').in('id', ids);
      if (seq !== state.loadSeq) return;
      if (det.error) throw det.error;
      for (const d of (det.data || [])) extra[d.id] = d;
    }
    state.rows = list.map((r) => (extra[r.id] ? Object.assign({}, r, { meta: extra[r.id].meta, mark_result: extra[r.id].mark_result }) : r));
    paint();
  } catch (err) {
    if (seq !== state.loadSeq) return;
    const box = $('mp4-list');
    if (box && !silent) {
      box.innerHTML = '<div class="mp4-empty">목록을 불러오지 못했습니다: ' + esc(err && err.message ? err.message : err) + '</div>';
    }
  }
}

/* ---------- SNS 게시 승인 대기 ---------- */
const SNS_STATUS = {
  pending:  { icon: '⏳', label: '승인 대기', cls: 'pending' },
  approved: { icon: '✅', label: '승인됨·게시 대기', cls: 'approved' },
  hold:     { icon: '⏸', label: '보류', cls: 'hold' }
};
function snsKindLabel(k) { return k === 'ad' ? '광고' : '일상'; }
function snsSourceBadge(r) {
  const ev = snsEvidence(r);
  const linked = r.source === 'followup' || !!(ev && ev.video_id);
  return '<span class="mp4-src ' + (linked ? 'src-video' : 'src-daily') + '">' + (linked ? '🎬 영상 연동' : '📝 일상 게시물') + '</span>';
}
function snsEvidence(r) {
  const ev = r && r.evidence;
  if (ev && typeof ev === 'object') return ev;
  try { return JSON.parse(ev || '{}') || {}; } catch (_) { return {}; }
}
function snsCardHtml(r) {
  const st = SNS_STATUS[r.status] || { icon: '·', label: r.status, cls: 'pending' };
  const ev = snsEvidence(r);
  const rev = ev.review && typeof ev.review === 'object' ? ev.review : null;
  const review = rev
    ? '<div class="mp4-mark ' + (rev.pass ? 'pass' : 'fail') + '">'
      + '<div class="mp4-mark-head"><span class="mp4-mark-badge">AI 1차 검수 ' + (rev.pass ? '✅ 통과' : '❌ 반려') + '</span>'
      + '</div>'
      + (rev.summary ? '<div class="mp4-mark-sum">' + esc(rev.summary) + '</div>' : '')
      + '</div>'
    : '';
  const link = r.link_url
    ? '<div class="mp4-path"><a class="drawer-link" href="' + esc(r.link_url) + '" target="_blank" rel="noopener">' + esc(r.link_url) + '</a></div>'
    : '';
  const actions = r.status === 'pending'
    ? '<div class="mp4-actions">'
      + '<button type="button" class="btn ok small" data-sns-act="approve">✅ 승인</button>'
      + '<button type="button" class="btn small" data-sns-act="hold">⏸ 보류</button>'
      + '<button type="button" class="btn warn small" data-sns-act="reject">❌ 반려</button>'
      + '</div>'
    : '';
  return '<article class="mp4-card st-' + esc(st.cls) + '" data-sns-id="' + esc(r.id) + '">'
    + '<div class="mp4-body">'
    +   '<div class="mp4-head">'
    +     snsSourceBadge(r)
    +     '<span class="mp4-ch">' + esc(snsKindLabel(r.kind)) + ' · ' + esc(channelName(r)) + '</span>'
    +     '<span class="mp4-st st-' + esc(st.cls) + '">' + st.icon + ' ' + esc(st.label) + '</span>'
    +   '</div>'
    +   '<div class="mp4-info"><span>🕒 ' + esc(fmtTs(r.created_at)) + '</span></div>'
    +   (r.topic ? '<h3 class="mp4-title">' + esc(r.topic) + '</h3>' : '')
    +   '<div class="mp4-body-text">' + esc(r.body || '').replace(/\n/g, '<br>') + '</div>'
    +   link
    +   review
    +   actions
    + '</div>'
    + '</article>';
}
function paintSnsReview() {
  const sec = $('sns-review-section');
  const box = $('sns-review-list');
  if (!sec || !box) return;
  const rows = Array.isArray(state.snsRows) ? state.snsRows : [];
  if (!rows.length) {
    sec.hidden = true;
    box.innerHTML = '';
  } else {
    sec.hidden = false;
    box.innerHTML = rows.map(snsCardHtml).join('');
    const sp = snsPendingCount();
    const h = sec.querySelector('h3');
    if (h) h.textContent = '📣 SNS 게시 승인 대기' + (sp ? ' ' + sp + '건' : '');
  }
  paint();
}
export async function loadSnsReview(silent = false) {
  try {
    const { data, error } = await supabase
      .from('sns_logs')
      .select('id,created_at,platform,kind,channel,topic,body,link_url,status,source,evidence')
      .in('status', ['pending', 'approved', 'hold'])
      .order('created_at', { ascending: false })
      .limit(20);
    if (error) throw error;
    state.snsRows = Array.isArray(data) ? data : [];
    paintSnsReview();
  } catch (err) {
    if (!silent) console.warn('SNS review load failed', err);
    state.snsRows = [];
    paintSnsReview();
  }
}
async function decideSns(id, decision) {
  if (!id || !decision || state.snsBusy) return;
  if (decision === 'approve' && !window.confirm('이 SNS 초안을 게시 승인할까요?')) return;
  if (decision === 'reject' && !window.confirm('이 SNS 초안을 반려(게시 건너뜀)할까요?')) return;
  state.snsBusy = true;
  try {
    const { error } = await supabase.rpc('sns_review_decide', {
      p_id: id, p_decision: decision, p_comment: ''
    });
    if (error) throw error;
    toast(decision === 'approve' ? '✅ SNS 승인 — 게시 대기로 넘겼습니다'
      : decision === 'hold' ? '⏸ SNS 보류로 두었습니다'
      : '❌ SNS 반려 — 게시를 건너뜁니다');
    await loadSnsReview();
  } catch (err) {
    toast('SNS 결재 저장 실패: ' + (err && err.message ? err.message : err), true);
  } finally {
    state.snsBusy = false;
  }
}

/* ---------- 그리기 ---------- */
function counts() {
  const visible = state.rows.filter((r) => r.status !== 'discarded' && !isUploadedAny(r));
  const c = { all: visible.length, pending: 0, approved: 0, hold: 0, revision: 0, uploaded: state.rows.filter(isUploadedToday).length };
  for (const r of visible) if (c[r.status] != null) c[r.status] += 1;
  return c;
}
function snsPendingCount() { return (Array.isArray(state.snsRows) ? state.snsRows : []).filter((r) => r.status === 'pending').length; }
function updateMp4Badge() {
  const vp = counts().pending, sp = snsPendingCount(), total = vp + sp;
  const el = $('tab-mp4-badge');
  if (!el) return;
  el.textContent = total ? ' ⏳' + total : '';
  el.title = '승인 대기: 영상 ' + vp + '건 · SNS 게시물 ' + sp + '건';
}

function paint() {
  const c = counts();
  const sp = snsPendingCount();
  const sum = $('mp4-summary');
  if (sum) {
    sum.innerHTML = FILTERS.map((f) => (
      '<button type="button" class="mp4-sum-chip mp4-sum-' + f.key + (state.filter === f.key ? ' on' : '') +
      '" data-mp4-filter="' + f.key + '" aria-pressed="' + (state.filter === f.key) + '">' +
      esc(f.label) + ' <b>' + c[f.key] + '</b></button>'
    )).join('') +
    '<button type="button" class="mp4-sum-chip mp4-sum-sns" data-mp4-goto="sns" title="누르면 SNS 게시물 승인 대기 목록으로 이동합니다">📣 SNS 승인 대기 <b>' + sp + '</b></button>';
  }
  const meta = $('mp4-meta');
  const visibleCount = state.rows.filter((r) => r.status !== 'discarded' && !isUploadedAny(r)).length;
  if (meta) meta.textContent = (visibleCount || sp) ? ('영상 ' + visibleCount + '건 · SNS 승인 대기 ' + sp + '건 · ' + fmtTs(new Date().toISOString()) + ' 갱신') : '승인 대기 중인 영상·SNS 게시물이 없습니다';
  updateMp4Badge();
  paintSwitches();

  const box = $('mp4-list');
  if (!box) return;
  const rows = rowsForFilter(state.rows);
  if (!rows.length) {
    const empty = state.filter === 'pending'
      ? '승인 대기 중인 영상이 없습니다.'
      : (visibleCount ? '이 상태의 영상이 없습니다.' : '아직 등록된 영상이 없습니다.');
    box.innerHTML = '<div class="mp4-empty">' + empty + '</div>';
    return;
  }
  // 다시 그리기 전에 포커스된 입력칸과 커서 위치를 기억했다가 그린 뒤 되돌린다
  const ae = document.activeElement;
  const foc = (ae && ae.classList && ae.classList.contains('mp4-comment') && box.contains(ae))
    ? { id: ae.id, s: ae.selectionStart, e: ae.selectionEnd, top: ae.scrollTop } : null;
  box.innerHTML = rows.map(cardHtml).join('');
  if (foc) {
    const el = document.getElementById(foc.id);
    if (el && !el.hidden) {
      try { el.focus({ preventScroll: true }); el.setSelectionRange(foc.s, foc.e); el.scrollTop = foc.top; } catch (_) {}
    }
  }

  // W1 드로어에서 넘어온 카드 강조
  if (state.focusId) {
    const el = document.getElementById('mp4-card-' + state.focusId);
    if (el) {
      el.classList.add('is-focus');
      try { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (_) {}
      state.focusId = '';
    }
  }
}

function checkLine(r) {
  const upCls = (r.upload_status === 'uploaded' || r.upload_status === 'dry_run') ? 'ok' : (r.upload_status === 'failed' ? 'bad' : 'off');
  const upTxt = r.upload_status === 'uploaded' ? '업로드 ✓' : (r.upload_status === 'dry_run' ? '업로드 ✓(검증)' : (r.upload_status === 'failed' ? '업로드 ✕' : '업로드 ·'));
  const prCls = r.promo_task_id ? 'ok' : 'off';
  const prTxt = '홍보전달 ' + (r.promo_task_id ? '✓' : '·');
  const p = pinState(r);
  return '<div class="mp4-checkline" role="status" aria-label="업로드·홍보전달·고정댓글 상태">'
    + '<span class="mp4-chk ' + upCls + '">' + upTxt + '</span>'
    + '<span class="mp4-chk ' + prCls + '">' + prTxt + '</span>'
    + '<span class="mp4-chk ' + p.cls + '">고정댓글: ' + esc(p.text) + '</span>'
    + '</div>';
}

function markBlock(r) {
  if (!r.mark_overall) return '';
  const ok = r.mark_overall === 'pass';
  const badge = ok ? '✅ 통과' : '❌ 불합격';
  const shown = Object.assign({}, r.mark_result || {}); delete shown.model;
  const detail = Object.keys(shown).length
    ? '<details class="mp4-mark-detail"><summary>마크 1차 검수 항목 자세히</summary><pre>' + esc(JSON.stringify(shown, null, 1).slice(0, 4000)) + '</pre></details>'
    : '';
  return '<div class="mp4-mark ' + (ok ? 'pass' : 'fail') + '">'
    + '<div class="mp4-mark-head"><span class="mp4-mark-badge">마크 1차 시청각 검수 ' + badge + '</span>'
    + '</div>'
    + (r.mark_summary ? '<div class="mp4-mark-sum">' + esc(r.mark_summary) + '</div>' : '')
    + ((r.status === 'pending' && r.meta && r.meta.auto_hold && Array.isArray(r.meta.auto_hold.reasons) && r.meta.auto_hold.reasons.length)
      ? '<div class="mp4-mark-sum">🤖 자동 승인 보류 — ' + esc(r.meta.auto_hold.reasons.join(' · ')) + '</div>' : '')
    + detail + '</div>';
}

function uploadBlock(r) {
  if (r.status !== 'approved') {
    return '<div class="mp4-gate off">🔒 승인 후 업로드 가능</div>';
  }
  const upHm = r.uploaded_at ? hm(r.uploaded_at) : '';
  const m = r.meta || {};
  const pa = m.publish_at || '';
  const pubMs = pa ? Date.parse(pa) : NaN;
  let bits = [];
  if (r.upload_status === 'uploaded') bits.push('📤 업로드 완료' + (upHm ? '(' + upHm + ')' : ''));
  else if (r.upload_status === 'dry_run') bits.push('🧪 업로드 검증 완료' + (upHm ? '(' + upHm + ')' : ''));
  else if (r.upload_status === 'failed') bits.push('⚠️ 업로드 실패 — 다시 확인이 필요합니다');
  else bits.push('⏳ 업로드 대기');
  if (r.upload_url) bits.push('<a class="drawer-link" href="' + esc(r.upload_url) + '" target="_blank" rel="noopener">유튜브 링크</a>');
  if (r.upload_status === 'uploaded' || r.upload_status === 'dry_run') {
    if (!isFinite(pubMs)) {
      bits.push('공개·홍보 시각 확인 불가');
    } else {
      bits.push((pubMs > Date.now() ? '공개 예정 ' : '공개 완료 ') + hm(pa));
      if (m.pinned_status === 'posted' || m.pinned_at) {
        const pinHm = hm(m.pinned_at || '');
        bits.push('홍보 완료' + (pinHm ? ' ' + pinHm : ''));
      } else {
        bits.push('홍보 예정 ' + hm(new Date(pubMs + 60000).toISOString()));
      }
    }
  }
  return '<div class="mp4-gate on">🔓 업로드 가능 — ' + bits.join(' · ') + '</div>';
}

function cardHtml(r) {
  const st = STATUS_META[r.status] || { icon: '·', label: r.status, cls: 'pending' };
  const cab = (r.meta && r.meta.cabinet) || {};
  const isCab = !!(cab.page_id) || r.channel === 'comma' || r.channel === 'commafinds';
  const video = r.video_url
    ? '<video class="mp4-video" controls playsinline webkit-playsinline preload="metadata"'
      + (r.thumb_url ? ' poster="' + esc(r.thumb_url) + '"' : '')
      + ' src="' + esc(r.video_url) + '"></video>'
      + '<div class="mp4-vlinks">'
      +   '<a class="mp4-vlink" href="' + esc(r.video_url) + '" target="_blank" rel="noopener">영상 직접 열기 ↗</a>'
      +   '<a class="mp4-vlink" href="' + esc(r.video_url) + '" download>다운로드</a>'
      + '</div>'
      + '<div class="mp4-vhint" data-mp4-hint hidden>휴대폰에서 영상이 열리지 않으면 "영상 직접 열기"를 눌러 주세요.</div>'
    : '<div class="mp4-novideo">영상 URL 없음</div>';
  const slot = r.slot_key
    ? '<span class="mp4-slot">W1 <b>' + esc(r.slot_key) + '</b>' + (r.run_date ? ' · ' + esc(String(r.run_date).slice(0, 10)) : '') + '</span>'
    : '';
  const rev = r.revision_round > 0
    ? '<span class="mp4-badge rev">수정 ' + esc(r.revision_round) + '차' + (r.parent_id ? ' · 원본 #' + esc(String(r.parent_id).slice(0, 8)) : '') + '</span>'
    : '';
  const note = r.revision_note
    ? '<div class="mp4-revnote">✏️ 수정 요청: ' + esc(r.revision_note) + '</div>'
    : '';
  return '<article class="mp4-card' + (state.wideIds.has(r.id) ? ' wide' : '') + ' st-' + esc(st.cls) + '" id="mp4-card-' + esc(r.id) + '" data-mp4-id="' + esc(r.id) + '">'
    + '<div class="mp4-media">' + video + '</div>'
    + '<div class="mp4-body">'
    +   '<div class="mp4-head">'
    +     '<span class="mp4-ch">' + esc(channelName(r)) + fmtBadge(r) + '</span>'
    +     '<span class="mp4-st st-' + esc(st.cls) + '">' + st.icon + ' ' + esc(st.label) + '</span>'
    +     rev
    +   '</div>'
    +   '<h3 class="mp4-title">' + esc(r.title) + '</h3>'
    +   checkLine(r)
    +   '<div class="mp4-info">'
    +     '<span>🕒 ' + esc(fmtTs(r.created_at)) + '</span>'
    +     '<span>⏱ ' + esc(fmtDur(r.duration_sec)) + '</span>'
    +     '<span>💾 ' + esc(fmtSize(r.size_bytes)) + '</span>'
    +     (r.meta && r.meta.format_version ? '<span>🏷 ' + esc(r.meta.format_version) + '</span>' : '')
    +     longformInfo(r)
    +     slot
    +   '</div>'
    +   (r.file_path ? '<div class="mp4-path">' + esc(r.file_path) + '</div>' : '')
    +   note
    +   markBlock(r)
    +   uploadBlock(r)
    +   '<div class="mp4-clabel">✏️ 수정 요청 사유 <em>(여러 개 체크할 수 있어요)</em></div>'
    +   reasonsHtml(r.id, isCab)
    +   '<label class="mp4-clabel" for="mp4-c-' + esc(r.id) + '"' + (pickedRevs(r.id).some((c) => c === 'etc' || c === 'pother') ? '' : ' hidden') + '>기타 내용</label>'
    +   '<textarea id="mp4-c-' + esc(r.id) + '" data-mid="' + esc(r.id) + '" class="mp4-comment" rows="2" maxlength="2000" placeholder="직접 적어 주세요"' + (pickedRevs(r.id).some((c) => c === 'etc' || c === 'pother') ? '' : ' hidden') + '>' + esc(state.drafts[r.id] != null ? state.drafts[r.id] : '') + '</textarea>'
    +   '<div class="mp4-actions">'
    +     '<button type="button" class="btn ghost small" data-mp4-act="mic">' + (state.recordingId === r.id ? '⏹ 정지' : '🎤 말로 입력') + '</button>'
    +     '<button type="button" class="btn ok small" data-mp4-act="approved"' + (r.status === 'approved' ? ' disabled' : '') + '>✅ 승인</button>'
    +     '<button type="button" class="btn small" data-mp4-act="hold"' + (r.status === 'hold' ? ' disabled' : '') + '>⏸ 보류</button>'
    +     '<button type="button" class="btn warn small" data-mp4-act="revision">✏️ 수정 요청</button>'
    +     (r.status === 'pending' || r.status === 'hold' ? '<button type="button" class="btn small" data-mp4-act="discarded">🗑️ 폐기</button>' : '')
    +     '<span class="mp4-reviewed">' + (r.reviewed_at ? '결재 ' + esc(fmtTs(r.reviewed_at)) + (r.reviewed_by ? ' · ' + esc(r.reviewed_by) : '') : '아직 결재 전') + '</span>'
    +   '</div>'
    + '</div>'
    + '</article>';
}

/* ---------- 결재 ---------- */
async function decide(id, status) {
  if (!id || !status || state.busy) return;
  const card = document.getElementById('mp4-card-' + id);
  const ta = card ? card.querySelector('.mp4-comment') : null;
  const etcTxt = (ta && !ta.hidden) ? ta.value.trim() : '';
  const row0 = state.rows.find((x) => x.id === id) || {};
  const cab = (row0.meta && row0.meta.cabinet) || {};
  const isCab = !!(cab.page_id) || row0.channel === 'comma' || row0.channel === 'commafinds';
  const picked = (state.revs[id] && state.revs[id].length)
    ? state.revs[id]
    : (card ? Array.from(card.querySelectorAll('.mp4-rbox')).filter((b) => b.checked).map((b) => b.dataset.revCode) : []);
  let comment = etcTxt;
  if (isCab) {
    const prod = picked.filter((c) => SHOP_REASONS.some((x) => x.code === c && x.group === 'product'));
    const edit = picked.filter((c) => SHOP_REASONS.some((x) => x.code === c && x.group === 'edit'));
    const lab = (codes) => SHOP_REASONS.filter((x) => codes.includes(x.code)).map((x) => x.label);
    if (status === 'revision') {
      if (prod.length) {
        toast('상품 문제가 함께 선택됐어요. 상품 문제는 🗑️ 폐기 버튼으로 처리해 주세요', true);
        return;
      }
      if (!edit.length) {
        toast('편집 사유를 선택해 주세요', true);
        return;
      }
      if (edit.includes('etc') && edit.length === 1 && !etcTxt) {
        toast('기타를 선택했으면 내용을 적어 주세요', true);
        if (ta) ta.focus();
        return;
      }
      comment = '편집 문제: ' + lab(edit).join(', ') + (etcTxt ? ' / ' + etcTxt : '');
    } else if (status === 'discarded') {
      if (!prod.length) {
        toast('폐기 사유(상품 문제)를 선택해 주세요', true);
        return;
      }
      if (prod.includes('pother') && prod.length === 1 && !etcTxt) {
        toast('기타를 선택했으면 내용을 적어 주세요', true);
        if (ta) ta.focus();
        return;
      }
      const desc = lab(prod).join(', ') + (edit.length ? ' / 편집: ' + lab(edit).join(', ') : '') + (etcTxt ? ' / ' + etcTxt : '');
      if (!window.confirm('이 영상을 폐기하고 다음 상품으로 교체할까요?\n사유: ' + desc)) return;
      comment = '상품 문제: ' + desc;
    }
  } else {
    if (status === 'discarded' && !window.confirm('이 영상을 폐기할까요?\n서버 원본(mp4·srt·jpg)과 저장소 파일이 삭제되고 화면에서 사라집니다.')) return;
    if (status === 'revision') {
      if (!picked.length) {
        toast('✏️ 수정 요청 사유를 하나 이상 선택해 주세요', true);
        return;
      }
      const labels = REV_REASONS.filter((x) => picked.includes(x.code) && x.code !== 'etc').map((x) => x.label);
      if (picked.includes('etc') && picked.length === 1 && !etcTxt) {
        toast('기타를 선택했으면 내용을 적어 주세요', true);
        if (ta) ta.focus();
        return;
      }
      comment = '사유: ' + (labels.join(', ') || '기타') + (etcTxt ? ' / ' + etcTxt : '');
    }
  }
  state.busy = id;
  if (card) card.classList.add('is-busy');
  try {
    const { data: decData, error } = await supabase.rpc('mp4_review_decide', { p_id: id, p_status: status, p_comment: comment });
    if (error) throw error;
    delete state.drafts[id];
    delete state.revs[id];
    const rel = decData && decData.slot_release;
    const relNote = (rel && Array.isArray(rel.disabled) && rel.disabled.length)
      ? ' · 시간표 시간대 ' + rel.disabled.length + '개를 비웠습니다' : '';
    const label = (STATUS_META[status] || {}).label || status;
    toast((status === 'approved' ? '✅ 승인 — 업로드 게이트로 넘겼습니다'
        : status === 'revision' ? '✏️ 수정 요청 — 워커가 코멘트대로 재제작·재검수합니다'
        : status === 'hold' ? '⏸ 보류로 두었습니다'
        : status === 'discarded' ? (isCab ? '🗑️ 폐기 — 노션에서 탈락 처리하고 다음 대기 상품으로 교체합니다' : '🗑️ 폐기 — 원본과 저장소 파일을 정리합니다')
        : '⏳ ' + label) + relNote);
    await loadMp4();
  } catch (err) {
    toast('결재 저장 실패: ' + (err && err.message ? err.message : err), true);
  } finally {
    state.busy = '';
    if (card) card.classList.remove('is-busy');
  }
}

/* ---------- W1 드로어에서 선택 카드로 이동 ---------- */
export function focusMp4Review(id) {
  if (!id) return;
  state.filter = 'all';
  state.focusId = String(id);
  renderMp4Review();
}

let toastTimer = null;
function toast(msg, bad) {
  let el = document.getElementById('mp4-toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'mp4-toast';
    el.setAttribute('role', 'status');
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.className = 'mp4-toast' + (bad ? ' bad' : '') + ' show';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.classList.remove('show'); }, 3800);
}

window.mp4Review = { focus: focusMp4Review, render: renderMp4Review, reload: loadMp4 };
