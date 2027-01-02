/* =====================================================================
   🗓️ W1 주간 시간표 (js/week.js) — 2026-12-18
   - 월~일 × 시간대(00~23시) 스케줄표. 상태 판정은 Supabase RPC get_schedule_week(서버 시각) 결과를 그대로 쓴다.
   - 실데이터만 사용: get_schedule_week + schedule_plan(detail) + schedule_runs(note·evidence·시각)
   - 계획 칸 클릭 → 드로어(drawer.js openDrawer 재사용) · 빈 칸 ➕ 클릭 → 긴급 영상제작 편성 모달
   - 긴급 편성 저장 → RPC schedule_emergency → public.tasks(제작 대기열) + public.schedule_plan(once_date 슬롯)
   연결: js/main.js → js/schedule-bridge.js → 이 파일 · js/tabs.js(setTab("week")) · index.html(#tab-week)
   ─────────────────────────────────────────────────────────────────────
   ⛔ 고정 계약 (#week 표시 불변 규칙 — 2026-12-29 대표님 지시 · notes/week-display-contract-20261229.md)
   이 파일을 고칠 때는 아래 §1·§2 를 먼저 확인하고 자체점검(worker/selfcheck_week_pair_no.py)을 통과해야 한다.
   §1 무조건 표시 (절대 숨김 금지): 살아 있는 유효 영상(내수·직구·눈깜빡·등대·벡터·한장 — 예정·진행·완료·업로드 완료)
      · 유효 영상에 붙은 홍보 슬롯(dyn-promo-*, 연결 영상이 살아 있을 때만) · 04:00 영상 정리(night-ledger-0400) · 09:00·13:00·18:00 뉴스
        (2026-12-30 NE-1: 뉴스 3슬롯은 실행이 skipped(state rest)여도 §1 이 §2 보다 먼저 — 무조건 표시! news-backfill-1830 은 종전대로 숨김)
   §2 무조건 숨김 (절대 노출 금지): discarded(폐기) · skipped(건너뜀) · auto_hold(보류) · 죽은 영상의 완료 칩
      · 중복 완료 기록 칩(detail.role='mp4_done' — 2026-12-29 WD-1: 한 편당 제작 칸 1칩만! source_slot_key 가 있거나 같은 날 제작 칸이 있으면 숨김 · 원본 제작 칸이 없는 독립 mp4_done 만 표시)
      · shop-serial-0100(묶음 — 그날 shopq-* 가 하나도 없을 때만 표시) · news-backfill-1830(OFF) · 일상 게시물(7) 스케줄
   §3 채널명 통일(내수·직구·눈깜빡·등대·벡터·한장) · #N 은 살아 있는 유효 편에만
   §4 2027-01-02 SCHED-CLEAN (마크 확인 · 뮤즈 TASK-571 조건부 합의): 전단지(제휴)는 수·일 전단지 데이에만 표시 — 매일 도는
      전단지 안전망(만료 00:10 · 청소 04:20 · tick 12/15/18/20:30)은 월~토 화면에서 숨긴다(DB·실행·기록 불변)
   ===================================================================== */
import { supabase } from './core.js';
import { openDrawer, closeDrawer } from '../drawer.js';
import { setTab } from './tabs.js?v=23';

const WEEKDAYS = ['월', '화', '수', '목', '금', '토', '일'];
const CHANNELS = [
  { key: 'gakkeum', name: '오늘의 한 장', topicRequired: false },
  { key: 'vector', name: '벡터 라이더 랩', topicRequired: true },
  { key: 'lighthouse', name: '등대지기', topicRequired: true },
  { key: 'comma', name: '쉼표의자리', topicRequired: false },
  { key: 'nyunkkambbak', name: '눈깜빡', topicRequired: false },
  { key: 'commafinds', name: '쉼표 직구템', topicRequired: false }
];
function channelTopicRequired(key) {
  const ch = CHANNELS.find((c) => c.key === key);
  return !!(ch && ch.topicRequired);
}
const STATE_META = {
  done:    { icon: '🟢', label: '완료', cls: 'done' },
  pending: { icon: '🟡', label: '진행', cls: 'pending' },
  planned: { icon: '🟡', label: '예정', cls: 'planned' },
  missed:  { icon: '🔴', label: '누락', cls: 'missed' },
  failed:  { icon: '🔴', label: '실패', cls: 'failed' },
  rest:    { icon: '⚪', label: '건너뜀', cls: 'rest' }
};
const KIND_LABEL = { slot: '업무', rest: '여유', publish: '공개·홍보', always: '상시' };

/* ---------- 영상제작 전용 필터 (2026-12-19 · 대표 지시 #56635 · 모아 #6af0edbd · 마크 #28fa703f 합의) ----------
   이 탭은 '영상제작 스케줄 관리 전용'이다. schedule_plan/schedule_runs 행은 서버 worker/mw_routines.py 가
   그대로 읽어 실행하므로 DB 는 한 줄도 건드리지 않고, 화면 표시만 아래 카테고리(화이트리스트)로 거른다.
   - 표시: 제작 · 긴급제작(emg-*) · 정리 · 공개·홍보(dyn-pub-* · dyn-promo-* 동적 슬롯) · 업로드(mp4-wait-* 검수 통과 대기) · 여유(rest + 빈 슬롯 긴급 편성) · 뉴스(영상 소재) · 제휴(전단지 — 수·일 전단지 데이에만 · 2027-01-02 SCHED-CLEAN)
   - 숨김: layer='life' 개인 일정, kind='always' 상시 감시, 대시보드·브리핑·트래픽 등 비제작 루틴 */
   // 2026-12-22: '업로드'(검수 통과 mp4-wait-*)·'홍보'(dyn-promo-*) 표시 누락 보완
   // 2027-01-02 SCHED-CLEAN(마크·뮤즈 TASK-571 안 B+C): '제휴' 추가 — 수·일 전단지 슬롯 표시 · 라벨 '🎬 영상·전단지'
const VIDEO_CATEGORIES = new Set(['제작', '긴급제작', '정리', '공개', '홍보', '업로드', '뉴스', '제휴']);
function isZeroPublish(r) { return !!r && r.kind === 'publish' && Number(r.end_min != null ? r.end_min : r.start_min) === Number(r.start_min); }
function isOpenForEmergency(items) { return items.length > 0 && items.every(function (it) { return isZeroPublish(it.row); }); }
function isVideoRow(r) {
  if (!r) return false;
  if (r.kind === 'rest' || r.category === '여유') return false;   // 여유 더미 슬롯은 화면에서 숨긴다(DB 행은 유지)
  if (r.layer === 'life' || r.kind === 'always') return false;
  if (r.slot_key === 'longform-nyun-daily') return false;   // 2026-12-27 C-3: #week 표시만 숨김 — 감시·기록(schedule_runs)은 그대로
  // 2026-12-29 WC-1(고정 계약 §1): 04:00 영상 정리(night-ledger-0400)는 정규 운영 슬롯 — 무조건 표시(WK-5 숨김 해제 · 대표님 05:38 "영상정리 슬롯이 없네요")
  if (r.slot_key === 'news-backfill-1830') return false;   // 2026-12-29 WC-1(고정 계약 §2): 비쇼핑 미달 보충(OFF) — #week 무조건 숨김
  if (r.category === '일상') return false;   // 2026-12-29 WC-1(고정 계약 §2): 일상 게시물(7) 스케줄 — #week 비표시(대표님 지시)
  // 2027-01-02 SCHED-CLEAN(뮤즈 TASK-571 안 B): 전단지(제휴)는 수·일 전단지 데이에만 표시 — 월~토는 안전망(만료·청소·tick)도 숨긴다(DB·실행·기록 불변). weekday 1=월 … 7=일
  if (r.category === '제휴' && Number(r.weekday) !== 3 && Number(r.weekday) !== 7) return false;
  // 2026-12-28 WK-2: #week 는 결과만 — 재제작·교체 등 '과정' 슬롯(emg-* · [재제작]/[교체])은 화면에서 숨긴다(DB·실행·기록은 유지)
  if (String(r.slot_key || '').startsWith('emg-')) return false;
  if (/^\[(재제작|교체)\]/.test(String(r.title || ''))) return false;
  return VIDEO_CATEGORIES.has(r.category);
}

const state = {
  ready: false,
  weekStart: '',
  rpcRows: [],
  hiddenCount: 0,
  rpcByDate: new Map(),
  planMap: new Map(),
  runMap: new Map(),
  mp4Map: new Map(),   // 2026-12-19: mp4_reviews 상태 일괄 조회(셀마다 개별 await → 표 지연 방지)
  fmtMap: new Map(),   // 2026-12-24: mp4_reviews.format (S/L 표시용 — id → 'shorts'|'longform')
  pairNoMap: new Map(),   // 2026-12-24: 같은 날 같은 채널 제작↔홍보 짝 번호(#N) — '날짜|slot_key' → N
  guidanceMap: new Map(), // 2027-01-01 EV: channel_guidance 활성 행(적용 지침 내용 1줄 표시용) — channel → {version, items}
  selectedDay: 0,
  loadSeq: 0,
  emg: { date: '', hour: 0, startMin: null, saving: false },
  move: { slotKey: '', date: '', curMin: 0, len: 60, sel: null, saving: false },
  resizeTimer: null,
  liveTimer: null,     // 2026-12-23: schedule_plan 실시간 변경 → 1초 debounce 재조회
  liveChannel: null    // 2026-12-23: week-live Realtime 채널
};

const $ = (id) => document.getElementById(id);

/* ---------- KST 날짜 도우미 (UTC toISOString 금지) ---------- */
function pad2(n) { return String(n).padStart(2, '0'); }
function slotStartMs(dateStr, hour) { return new Date(dateStr + 'T' + pad2(hour) + ':00:00+09:00').getTime(); }
function slotStartMsMin(dateStr, startMin) { return new Date(dateStr + 'T00:00:00+09:00').getTime() + Number(startMin || 0) * 60000; }
function isPastSlot(dateStr, hour) { return slotStartMs(dateStr, hour) <= Date.now(); }
function isPastMinute(dateStr, startMin) { return slotStartMsMin(dateStr, startMin) <= Date.now(); }
export function kstDateStr(d = new Date()) {
  const k = new Date(d.getTime() + 9 * 3600 * 1000);
  return k.toISOString().slice(0, 10);
}
function kstHourNow() {
  return Math.floor(((Date.now() + 9 * 3600 * 1000) % 86400000) / 3600000);
}
function addDaysStr(dateStr, n) {
  const d = new Date(dateStr + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
function dowIdx(dateStr) {
  return (new Date(dateStr + 'T00:00:00Z').getUTCDay() + 6) % 7; // 0=월 … 6=일
}
function mondayOf(dateStr) {
  return addDaysStr(dateStr, -dowIdx(dateStr));
}
function fmtHM(min) { return pad2(Math.floor(min / 60)) + ':' + pad2(min % 60); }

/* ---------- 가능 시작 시각 자동 계산 (2026-12-20 — 대표 승인 · 모아·마크 합의) ----------
   그 날짜 화면 표시 영상제작 슬롯(제작·긴급제작·정리·공개·홍보·뉴스)과 겹치지 않고 앞뒤 30분 여유가 있는
   시작 시각만 30분 격자로 돌려준다. 이동 대상 자신(excludeSlotKey)은 차단 대상에서 뺀다. */
const MOVE_STEP_MIN = 30;
const MOVE_BUFFER_MIN = 30;
function kstNowSec() {
  const d = new Date(Date.now() + 9 * 3600 * 1000);
  return d.getUTCHours() * 3600 + d.getUTCMinutes() * 60 + d.getUTCSeconds();
}
function moveBlockingSpans(dateStr, excludeSlotKey) {
  const ds = String(dateStr || '').slice(0, 10);
  const out = [];
  for (const r of (state.rpcByDate.get(ds) || [])) {
    if (!r || r.start_min == null) continue;
    if (excludeSlotKey && r.slot_key === excludeSlotKey) continue;
    if (isZeroPublish(r)) continue;   // 길이 0 공개 표시는 시간을 점유하지 않는다
    if (!(r.kind === 'publish' || VIDEO_CATEGORIES.has(r.category))) continue;
    const s = Number(r.start_min);
    const e = r.end_min != null ? Number(r.end_min) : s;
    out.push({ s: s, e: Math.max(s, e) });
  }
  return out;
}
function allowedStartMins(dateStr, lengthMin, excludeSlotKey) {
  const ds = String(dateStr || '').slice(0, 10);
  const len = Math.max(1, Number(lengthMin) || 60);
  if (ds < kstDateStr()) return { mins: [], reason: 'past' };
  const maxStart = Math.min(1380, 1439 - len);
  const floorSec = ds === kstDateStr() ? (kstNowSec() + MOVE_BUFFER_MIN * 60) : 0;
  const blocks = moveBlockingSpans(ds, excludeSlotKey);
  const mins = [];
  for (let c = 0; c <= maxStart; c += MOVE_STEP_MIN) {
    if (c * 60 < floorSec) continue;
    let ok = true;
    for (const b of blocks) {
      if (!(c + len + MOVE_BUFFER_MIN <= b.s || c >= b.e + MOVE_BUFFER_MIN)) { ok = false; break; }
    }
    if (ok) mins.push(c);
  }
  if (!mins.length) {
    const why = (ds === kstDateStr() && maxStart * 60 < floorSec) ? 'today-none' : 'no-slot';
    return { mins: [], reason: why };
  }
  return { mins: mins, reason: 'ok' };
}
function fmtShort(dateStr) {
  const d = new Date(dateStr + 'T00:00:00Z');
  return (d.getUTCMonth() + 1) + '/' + d.getUTCDate();
}
function dateLabel(dateStr) {
  return dateStr + '(' + WEEKDAYS[dowIdx(dateStr)] + ')';
}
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
function shortTitle(t) {
  let s = String(t || '').trim();
  // 2026-12-22(#76072): '(홍보)'·'(1차)' 같은 짧은 구분 괄호는 화면에 남긴다 — 그 밖의 끝 괄호만 정리.
  // 2026-12-25 OHJ: '(검증)' 도 같은 구분 괄호로 남긴다 — 이슈(검증) 이 '이슈' 로 보이던 3중 표기 정리.
  if (!/\((?:홍보|\d+차|검증)\)$/.test(s)) s = s.replace(/\s*\([^)]*\)\s*$/, '').trim();
  return s.length > 26 ? s.slice(0, 25) + '…' : s;
}

/* ---------- 쇼츠(S)·롱폼(L) 형식 표기 (2026-12-24 대표님 확정) ----------
   #week 슬롯 표시 이름: 채널 영상 슬롯(제작·긴급제작·홍보·업로드)에만 (S)/(L)을 붙인다.
   형식은 그 슬롯에 연결된 mp4_reviews.format (없으면 기본 shorts). `(홍보)` 꼬리 앞에 넣는다. */
const FMT_CATEGORIES = new Set(['제작', '긴급제작', '홍보', '업로드']);
function slotReviewIds(it) {
  const ids = [];
  const d = (it.plan && it.plan.detail) || {};
  if (d.mp4_review_id) ids.push(String(d.mp4_review_id));
  const ev = (it.run && it.run.evidence) || {};
  if (ev.mp4_review_id) { const id0 = String(ev.mp4_review_id); if (!ids.includes(id0)) ids.push(id0); }
  // 2026-12-28 WK-9: 쇼핑 직렬 제작(shopq-*)은 evidence.reviews[].mp4_review_id — 보류·폐기 판정에 필요(다건이면 전부)
  const rv = Array.isArray(ev.reviews) ? ev.reviews : [];
  for (const x of rv) {
    const id1 = x && x.mp4_review_id ? String(x.mp4_review_id) : '';
    if (id1 && !ids.includes(id1)) ids.push(id1);
  }
  return ids;
}
function slotReviewId(it) { return slotReviewIds(it)[0] || ''; }
function slotFmtTag(it) {
  const r = (it && it.row) || {};
  const d = (it && it.plan && it.plan.detail) || {};
  if (r.kind !== 'slot' || !FMT_CATEGORIES.has(r.category)) return '';
  if (!(d.channel || d.role === 'promo' || d.role === 'mp4_pending')) return '';
  const rid = slotReviewId(it);
  const fmt = rid ? (state.fmtMap.get(rid) || 'shorts') : (d.format === 'longform' ? 'longform' : 'shorts');
  return fmt === 'longform' ? 'L' : 'S';
}
function withFmtTag(title, tag) {
  if (!tag) return title;
  if (/\(홍보\)$/.test(title)) return title.replace(/\(홍보\)$/, '(' + tag + ')(홍보)');
  return title + '(' + tag + ')';
}
/* ---------- 같은 날 같은 채널 제작↔홍보 짝 번호(#N) (2026-12-24 대표님 확정 · 2026-12-25 OHJ 보완) ----------
   표시 이름에만 붙이는 번호다 — DB schedule_plan.title 은 건드리지 않는다.
   · 같은 날 같은 채널의 제작·긴급제작 슬롯을 시각 순으로 #1, #2 … (이어서 업로드 대기 mp4-wait 도 같은 번호열에 포함)
   · 홍보 슬롯(detail.role='promo')은 detail.source_slot_key(없으면 mp4_review_id)로 짝 제작을 찾아 같은 번호.
   · 2026-12-28 WK-4: 짝 제작이 그 날 화면(같은 날 제작·업로드 대기)에 있을 때만 번호를 붙인다 — 다른 날 제작·짝 없는 홍보는 번호 없이 `등대(S)(홍보)`.
   · 공백 없이 `눈깜빡#1` ↔ `눈깜빡#1(홍보)` (좁은 칸 유지). */
const PROD_CATEGORIES = new Set(['제작', '긴급제작']);
/* 2026-12-28 WK-3: 업로드 완료 기록 슬롯(detail.role='mp4_done' · mp4-wait-* 완료 기록)은 같은 영상의 완료 기록이라
   제작 편 번호(#N)·칸 카운트에서 뺀다 — 오늘 눈깜빡이 3편이 아닌 실제 2편(03:30 #1 · 15:00 #2)으로 보이게. */
function isDoneRecordSlot(it) {
  const r = (it && it.row) || {};
  const d = (it && it.plan && it.plan.detail) || {};
  return d.role === 'mp4_done' || (String(r.slot_key || '').startsWith('mp4-wait-') && r.category === '제작');
}
/* 2026-12-28 WK-9: 편 번호(#N)는 실제 실행·승인된 편만 — 건너뜀(state rest) 과 보류(제작 결과가 결재 대기 pending·보류 hold·폐기 discarded) 칸은
   번호에서 뺀다. 오늘 내수: 01:45 팬트리(오탐 보류→폐기)·01:23 직구(건너뜀) 제외 → 우산#1 · 폼롤러#2 · 직구 Blackdog#1.
   업로드 대기(mp4_pending · category 업로드) 칸은 그대로 번호열에 포함한다. */
function isSkippedSlot(it) {
  const r = (it && it.row) || {};
  return String(r.state || '') === 'rest';
}
function isHeldProdSlot(it) {
  const ids = slotReviewIds(it);
  if (!ids.length) return false;
  const sts = ids.map((id) => String(state.mp4Map.get(id) || ''));
  // 2026-12-28 WK-9: 수정 재제작으로 reviews[] 가 다건이면 — 승인된 검수가 하나라도 있으면 보류 아님
  if (sts.includes('approved')) return false;
  return sts.some((st) => st === 'pending' || st === 'hold' || st === 'discarded');
}
/* 2026-12-29 WC-1(고정 계약 §2): #week 는 살아 있는 유효 편만 — 채널 공통으로 죽은 칩을 아예 숨긴다.
   · 건너뜀 — state rest 또는 실행 status skipped
   · mp4_reviews 가 살아 있지 않은 칩 — 연결 검수(ids) 중 승인된 것이 없고 pending(결재 대기 · auto_hold 포함)·hold(보류)·discarded(폐기)가 있으면 죽음
   · 폐기된 유효 편에 붙은 홍보·완료 기록(mp4_done) 칩도 같은 규칙으로 숨긴다 (예: 12-29 01:23·01:26 원형 숯불 그릴)
   승인(approved)이 하나라도 있으면 살아 있음 · 검수 기록을 못 찾으면 살아 있음으로 본다. 드로어(전체 기록)는 그대로.
   2026-12-30 NE-1(§1 우선 · 대표님 "그건 약속 아닌가?"): 09:00·13:00·18:00 뉴스 3슬롯은 실행이 skipped(state rest·run skipped)여도
   무조건 표시한다 — §1(뉴스 무조건 표시)이 §2(skipped 숨김)보다 먼저다. news-backfill-1830 은 isVideoRow 숨김 그대로. */
const CORE_NEWS = new Set(['news-0900', 'news-1300', 'news-1800']);
function isDeadChip(it) {
  const r = (it && it.row) || {};
  if (CORE_NEWS.has(String(r.slot_key || ''))) return false;   // 2026-12-30 NE-1: 뉴스 3슬롯은 skipped여도 절대 숨김 금지(§1 우선)
  if (isSkippedSlot(it)) return true;
  const runSt = String((it && it.run && it.run.status) || r.run_status || '');
  if (runSt === 'skipped') return true;
  const ids = slotReviewIds(it);
  if (!ids.length) return false;
  const sts = ids.map((id) => String(state.mp4Map.get(id) || ''));
  if (sts.includes('approved')) return false;
  return sts.some((st) => st === 'pending' || st === 'hold' || st === 'discarded');
}
function slotPairKey(it) {
  const r = (it && it.row) || {};
  return String(r.run_date || '').slice(0, 10) + '|' + String(r.slot_key || '');
}
function pairTimeOrder(a, b) {
  return (Number(a.row.start_min) - Number(b.row.start_min)) || String(a.row.slot_key).localeCompare(String(b.row.slot_key));
}
function buildPairNoMap() {
  const out = new Map();
  const groups = [];
  for (const [date, rows] of state.rpcByDate.entries()) {
    const byCh = new Map();
    for (const r of rows) {
      if (!r || r.kind !== 'slot') continue;
      const it = toItem(r);
      const d = (it.plan && it.plan.detail) || {};
      if (!d.channel) continue;
      if (isDoneRecordSlot(it)) continue;   // 2026-12-28 WK-3: 완료 기록 슬롯은 제작 편 번호에서 제외
      const isProd = PROD_CATEGORIES.has(r.category);
      const isWait = r.category === '업로드' && d.role === 'mp4_pending';   // 검수 통과 — 업로드·승인 대기(mp4-wait)
      const isPromo = r.category === '홍보' && d.role === 'promo';
      if (!isProd && !isWait && !isPromo) continue;
      // 2026-12-28 WK-9: 건너뜀(state rest) 칸은 번호에서 빼고, 제작 칸은 보류(결재 대기·보류·폐기)면 번호에서 뺀다
      if ((isProd || isWait) && isSkippedSlot(it)) continue;
      if (isProd && isHeldProdSlot(it)) continue;
      if (!byCh.has(d.channel)) byCh.set(d.channel, { prod: [], wait: [], promo: [] });
      const grp = byCh.get(d.channel);
      if (isProd) grp.prod.push(it);
      else if (isWait) grp.wait.push(it);
      else grp.promo.push(it);
    }
    for (const grp of byCh.values()) {
      grp.prod.sort(pairTimeOrder);
      grp.wait.sort(pairTimeOrder);
      grp.promo.sort(pairTimeOrder);
      const byKey = new Map();
      const byReview = new Map();
      const numbered = grp.prod.concat(grp.wait);
      numbered.forEach((it, i) => {
        const n = i + 1;
        byKey.set(String(it.row.slot_key), n);
        const rid = slotReviewId(it);
        if (rid) byReview.set(rid, n);
        out.set(slotPairKey(it), n);
      });
      groups.push({ date, grp, byKey, byReview, numbered });
    }
  }
  for (const g of groups) {
    // 2026-12-28 WK-4: 홍보 #N 은 짝 제작 칸이 그 날 화면(같은 날 제작·업로드 대기)에 있을 때만 — 짝 없는 홍보는 번호를 뺀다
    const used = new Set();   // 홍보에 배정한 번호 — 같은 날 같은 채널 홍보끼리 겹치지 않게
    for (const it of g.grp.promo) {
      const d = (it.plan && it.plan.detail) || {};
      const src = String(d.source_slot_key || '');
      const rid = String(slotReviewId(it) || '');
      let n = 0;
      if (src && g.byKey.has(src)) n = g.byKey.get(src);
      else if (rid && g.byReview.has(rid)) n = g.byReview.get(rid);
      if (n && !used.has(n)) { used.add(n); out.set(slotPairKey(it), n); }
    }
  }
  return out;
}
function slotPairNo(it) {
  return state.pairNoMap.get(slotPairKey(it)) || 0;
}
function withPairNo(title, n) {
  if (!n) return title;
  if (/\(홍보\)$/.test(title)) return title.replace(/\(홍보\)$/, '#' + n + '(홍보)');
  return title + '#' + n;
}
/* 2026-12-27 C-3: #week 슬롯 표시 이름 축약(대표님 "함축적인 단어" 지시) — 셀 칸 표시 전용, hover title·드로어는 원문 */
const SLOT_SHORT_BY_KEY = {
  'shop-serial-0100': '쇼핑 예정',   // 2026-12-28 WK-6: 개별 상품 칸(내수·직구)이 없을 때만 보이는 묶음 칸 이름
  // 2026-12-28 WK-1: 시각(03:30·15:00)이 옆에 표시되므로 '오전·오후'는 뺀다 → 눈깜빡#1(S) / 눈깜빡#2(S)
  'blink-daily-0330': '눈깜빡',
  'blink-daily-1500': '눈깜빡',
  // 2026-12-28 WK-7: 뉴스 이름 통일 — 이슈(1·2·3차) → 뉴스 1·2·3차 · 뉴스 보충 → 비쇼핑 보충
  'news-0900': '뉴스 1차',
  'news-1300': '뉴스 2차',
  'news-1800': '뉴스 3차',
  'news-backfill-1830': '비쇼핑 보충',
};
const SLOT_SHORT_CH = { comma: '내수', commafinds: '직구', lighthouse: '등대', vector: '벡터', gakkeum: '한장', nyunkkambbak: '눈깜빡' };
// 2026-12-28 WK-8: 범례도 채널 이름을 내수·직구·등대·벡터·한장·눈깜빡 으로 통일(구 '쉼표의자리/쉼표 직구템' 제거)
const WEEK_LEGEND = '내수 · 직구 · 등대 · 벡터 · 한장 · 눈깜빡 · (S)쇼츠 (L)롱폼 · #N=같은 날 순번';

function slotShortTitle(it) {
  const key = String((it.row && it.row.slot_key) || '');
  const d = (it.plan && it.plan.detail) || {};
  const ch = String(d.channel || '');
  if (SLOT_SHORT_BY_KEY[key]) return SLOT_SHORT_BY_KEY[key];
  if (key.startsWith('shopq-')) return SLOT_SHORT_CH[ch] || '쇼핑';
  if (key.startsWith('newsbf-')) return '보충 ' + (SLOT_SHORT_CH[ch] || '뉴스');
  if (key.startsWith('blinkbf-')) return '보충 눈깜빡';
  if (key.startsWith('muse-news-')) return '뉴스 ' + (SLOT_SHORT_CH[ch] || '뉴스');
  // 2026-12-28 WK-8: 홍보·업로드 대기 칸도 채널 이름 통일 — 쉼표(홍보) → 내수(홍보) · 쉼표 직구템(홍보) → 직구(홍보)
  if (key.startsWith('dyn-promo-') && ch) return (SLOT_SHORT_CH[ch] || shortTitle(it.row.title)) + '(홍보)';
  if (key.startsWith('mp4-wait-') && ch) return SLOT_SHORT_CH[ch] || shortTitle(it.row.title);
  return shortTitle(it.row.title);   // 매핑에 없는 슬롯은 기존 그대로
}
function slotTitleText(it) {
  let s = slotShortTitle(it);
  s = withPairNo(s, slotPairNo(it));     // #N
  return withFmtTag(s, slotFmtTag(it));   // (S)/(L)
}

/* ---------- 초기화 ---------- */
export function initSchedule() {
  if (state.ready) return;
  state.ready = true;
  state.weekStart = mondayOf(kstDateStr());
  state.selectedDay = dowIdx(kstDateStr());

  $('week-prev')?.addEventListener('click', () => { state.weekStart = addDaysStr(state.weekStart, -7); loadWeek(); });
  $('week-next')?.addEventListener('click', () => { state.weekStart = addDaysStr(state.weekStart, 7); loadWeek(); });
  $('week-today')?.addEventListener('click', () => {
    state.weekStart = mondayOf(kstDateStr());
    state.selectedDay = dowIdx(kstDateStr());
    loadWeek();
  });

  $('week-grid')?.addEventListener('click', onWeekClick);
  $('week-mobile')?.addEventListener('click', onWeekClick);
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const t = e.target;
    if (t && t.matches && t.matches('[role="button"][data-date]')) { e.preventDefault(); t.click(); }
  });
  window.addEventListener('resize', () => {
    clearTimeout(state.resizeTimer);
    state.resizeTimer = setTimeout(() => { if (state.rpcRows.length) renderUI(); }, 150);
  });
  subscribeWeekLive();
}

/* ---------- 실시간 갱신 (2026-12-23) — 슬롯 등록·변경 시 F5 없이 화면이 따라간다 ----------
   - DB: public.schedule_plan 이 supabase_realtime 발행 대상이어야 이벤트가 온다(W1 SQL).
   - INSERT·UPDATE 만 구독한다 — DELETE 는 Realtime 이 RLS 를 적용할 수 없는 예외라 받지 않는다(공식 문서).
     hard DELETE(schedule_delete_once) 는 같은 화면 삭제 직후 loadWeek 가 이미 읽고, 다른 화면 삭제는 다음 진입 때 반영.
   - 이벤트가 몰려도 1초에 한 번만 loadWeek() (debounce) · #tab-week 이 보일 때만 재조회
   - 재연결(SUBSCRIBED) 때 1회 다시 읽어 끊김 동안 놓친 변경을 보충(최초 연결은 첫 loadWeek 가 이미 읽음) */
function scheduleLiveReload() {
  clearTimeout(state.liveTimer);
  state.liveTimer = setTimeout(function () {
    const pane = $('tab-week');
    if (pane && pane.classList.contains('hidden')) return;
    loadWeek();
  }, 1000);
}
function subscribeWeekLive() {
  if (state.liveChannel) return;
  let first = true;
  state.liveChannel = supabase
    .channel('week-live')
    .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'schedule_plan' }, scheduleLiveReload)
    .on('postgres_changes', { event: 'UPDATE', schema: 'public', table: 'schedule_plan' }, scheduleLiveReload)
    .subscribe(function (status) {
      if (status !== 'SUBSCRIBED') return;
      if (first) { first = false; return; }
      scheduleLiveReload();
    });
}

export function renderSchedule() {
  if (!state.ready) initSchedule();
  loadWeek();
}

function onWeekClick(e) {
  const tab = e.target.closest('.week-mobile-tab');
  if (tab) { state.selectedDay = Number(tab.dataset.day) || 0; renderMobile(); return; }
  const emptyBtn = e.target.closest('.week-empty-slot');
  if (emptyBtn) {
    e.stopPropagation();
    if (emptyBtn.disabled || isPastSlot(emptyBtn.dataset.date, Number(emptyBtn.dataset.hour))) return;
    openEmergencyModal(emptyBtn.dataset.date, Number(emptyBtn.dataset.hour));
    return;
  }
  const cell = e.target.closest('[data-date][data-hour]');
  if (!cell) return;
  const date = cell.dataset.date;
  if (cell.dataset.always) { openCellDrawer(date, null); return; }
  const hour = Number(cell.dataset.hour);
  if (cell.classList.contains('is-empty')) {
    if (cell.classList.contains('is-past') || isPastSlot(date, hour)) return;
    openEmergencyModal(date, hour);
  }
  else openCellDrawer(date, hour);
}

/* ---------- 데이터 ---------- */
async function loadWeek() {
  const seq = ++state.loadSeq;
  const ws = state.weekStart;
  const we = addDaysStr(ws, 6);
  try {
    const [rpcRes, planRes, runRes, guidRes] = await Promise.all([
      supabase.rpc('get_schedule_week', { p_week_start: ws }),
      supabase.from('schedule_plan').select('slot_key,kind,layer,weekdays,start_min,end_min,title,detail,category,assignee,action_name,grace_min,judged,sort_order,once_date,enabled'),
      supabase.from('schedule_runs').select('slot_key,run_date,attempt,status,started_at,finished_at,note,link_url,evidence,source,tries,next_retry_at').gte('run_date', ws).lte('run_date', we),
      // 2027-01-01 EV: 적용 지침 내용 표시용 — reject(네트워크 등)까지 catch로 잡아 null로 해소(추가 조회 1건이 기존 화면을 깨지 않게)
      (async () => { try { return await supabase.from('channel_guidance').select('channel,version,items').eq('active', true); } catch (err) { return null; } })()
    ]);
    if (seq !== state.loadSeq) return;
    if (rpcRes.error) throw rpcRes.error;
    if (planRes.error) throw planRes.error;
    if (runRes.error) throw runRes.error;
    // 2027-01-01 EV: 적용 지침 내용 표시용 — 조회 실패(error)든 reject(null)든 빈 맵으로 두고 화면은 그대로(기존 블록 그대로 그려짐)
    state.guidanceMap = new Map((guidRes && !guidRes.error && Array.isArray(guidRes.data) ? guidRes.data : []).map((g) => [String(g.channel), g]));

    // 영상제작 전용 — get_schedule_week 결과 중 영상제작 파이프라인 행만 남긴다(planMap/runMap 은 상세 조회용으로 전체 유지).
    const allRows = Array.isArray(rpcRes.data) ? rpcRes.data : [];
    state.rpcRows = allRows.filter(isVideoRow);
    const restRows = allRows.filter((r0) => r0 && (r0.kind === 'rest' || r0.category === '여유')).length;
    state.hiddenCount = Math.max(0, allRows.length - state.rpcRows.length - restRows);
    state.planMap = new Map((planRes.data || []).map((p) => [p.slot_key, p]));
    const rm = new Map();
    for (const r of (runRes.data || [])) {
      const k = r.slot_key + '|' + String(r.run_date).slice(0, 10);
      const prev = rm.get(k);
      if (!prev || betterRun(r, prev)) rm.set(k, r);
    }
    state.runMap = rm;
    // 2026-12-19: 슬롯별 mp4_reviews 상태를 한 번에 읽어 둔다(셀마다 await 조회 → 주간 표 1~2분 지연 방지)
    const mp4Ids = [];
    for (const r0 of rm.values()) {
      const id0 = r0 && r0.evidence && r0.evidence.mp4_review_id ? String(r0.evidence.mp4_review_id) : '';
      if (id0 && !mp4Ids.includes(id0)) mp4Ids.push(id0);
      // 2026-12-28 WK-9: 쇼핑 직렬 제작(shopq-*)의 evidence.reviews[].mp4_review_id 도 읽는다 — 보류·폐기 판정용
      const rv0 = r0 && r0.evidence && Array.isArray(r0.evidence.reviews) ? r0.evidence.reviews : [];
      for (const x0 of rv0) {
        const id2 = x0 && x0.mp4_review_id ? String(x0.mp4_review_id) : '';
        if (id2 && !mp4Ids.includes(id2)) mp4Ids.push(id2);
      }
    }
    // 2026-12-24: 대기·홍보 슬롯(detail.mp4_review_id)의 형식도 읽는다 — 표시 이름 (S)/(L)용
    for (const p0 of state.planMap.values()) {
      const d0 = (p0 && p0.detail) || {};
      const id1 = d0.mp4_review_id ? String(d0.mp4_review_id) : '';
      if (id1 && !mp4Ids.includes(id1)) mp4Ids.push(id1);
    }
    if (mp4Ids.length) {
      const mp4Res = await supabase.from('mp4_reviews').select('id,status,format').in('id', mp4Ids.slice(0, 80));
      state.mp4Map = new Map((mp4Res.data || []).map((m0) => [String(m0.id), m0.status]));
      state.fmtMap = new Map((mp4Res.data || []).map((m0) => [String(m0.id), String(m0.format || 'shorts')]));
    } else {
      state.mp4Map = new Map();
      state.fmtMap = new Map();
    }
    const byDate = new Map();
    for (const r of state.rpcRows) {
      const d = String(r.run_date).slice(0, 10);
      if (!byDate.has(d)) byDate.set(d, []);
      byDate.get(d).push(r);
    }
    state.rpcByDate = byDate;
    state.pairNoMap = buildPairNoMap();   // 2026-12-24: 제작↔홍보 짝 번호(#N)
    renderUI();
  } catch (err) {
    if (seq !== state.loadSeq) return;
    console.error('[week] load failed', err);
    const grid = $('week-grid');
    if (grid) grid.innerHTML = `<div class="week-empty">주간 시간표를 불러오지 못했습니다: ${esc(err && err.message ? err.message : err)}</div>`;
    const slots = document.querySelector('#week-mobile .week-mobile-slots');
    if (slots) slots.innerHTML = `<div class="week-empty">주간 시간표를 불러오지 못했습니다.</div>`;
  }
}

// attempt>1 이 섞여도 대표 기록 1건 선택: done/partial 우선 → attempt 큰 것 → finished_at 늦은 것
function betterRun(a, b) {
  const good = (r) => r.status === 'done' || r.status === 'partial';
  if (good(a) !== good(b)) return good(a);
  if ((a.attempt || 0) !== (b.attempt || 0)) return (a.attempt || 0) > (b.attempt || 0);
  return String(a.finished_at || '') > String(b.finished_at || '');
}

function toItem(r) {
  return {
    row: r,
    plan: state.planMap.get(r.slot_key) || null,
    run: state.runMap.get(r.slot_key + '|' + String(r.run_date).slice(0, 10)) || null
  };
}
function itemsForCell(dateStr, hour) {
  return (state.rpcByDate.get(dateStr) || [])
    .filter((r) => r.start_min != null && Math.floor(r.start_min / 60) === hour)
    .map(toItem)
    .sort((a, b) => (a.row.start_min - b.row.start_min) || String(a.row.slot_key).localeCompare(String(b.row.slot_key)));
}
function itemsForAlways(dateStr) {
  return (state.rpcByDate.get(dateStr) || []).filter((r) => r.start_min == null).map(toItem);
}
/* 2026-12-29 WC-1(고정 계약 §1·§2): 그리드·모바일에서 숨기는 칸(드로어에만 표시)
   · §2 무조건 숨김: isDeadChip(폐기·건너뜀·보류·죽은 검수 완료 칩) · shop-serial-0100(그날 shopq-* 개별 칸이 이미 보일 때만 — 2027-01-02 SCHED-CLEAN)
     · 중복 완료 기록 칩(mp4_done) — 2026-12-29 WD-1: 한 편당 제작 칸 1칩만 (isDoneRecordShadowed)
   · §1 무조건 표시: 살아 있는 유효 편 · 유효 영상에 붙은 홍보 · 04:00 영상 정리 · 09/13/18시 뉴스 · 원본 제작 칸이 없는 독립 mp4_done 칩 */
/* 2026-12-29 WD-1(고정 계약 §2 · 대표님 08:53 "3개 중 2개만 남기기로 전부터 지시했는데"):
   완료 기록 칩(detail.role='mp4_done' · mp4-wait-* 제작)은 같은 영상의 제작 칸이 이미 보일 때 중복이다 — 숨긴다.
   · source_slot_key 가 있는 mp4_done 은 100% 숨김(원본 제작 칸이 번호(#N)·형식(S/L) 표기를 담당)
   · source_slot_key 가 없어도 같은 날 화면에 같은 mp4_review_id 의 제작 칸(제작·긴급제작 · 살아 있음)이 있으면 숨김
   · 원본 제작 칸이 화면에 없는 독립 mp4_done (예: 12-28 00:54 등대(S) — 원본 udv8-20261227-lighthouse 는 #week 숨김 슬롯)만 유일한 제작 칸으로 표시 */
function isDoneRecordShadowed(it) {
  const r = (it && it.row) || {};
  const d = (it.plan && it.plan.detail) || {};
  if (String(d.source_slot_key || '')) return true;
  const ids = slotReviewIds(it);
  if (!ids.length) return false;
  const ds = String(r.run_date || '').slice(0, 10);
  for (const o of (state.rpcByDate.get(ds) || [])) {
    if (!o || o.slot_key === r.slot_key) continue;
    if (!PROD_CATEGORIES.has(o.category) || !isVideoRow(o)) continue;
    const oit = toItem(o);
    if (isDeadChip(oit)) continue;
    const oids = slotReviewIds(oit);
    if (oids.some((x) => ids.includes(x))) return true;
  }
  return false;
}
// 2027-01-02 SCHED-CLEAN: 그 날짜에 개별 쇼핑 칸(shopq-*)이 하나라도 있는지 — 있을 때만 묶음(shop-serial-0100)을 숨긴다.
//   shopq-* 는 당일 01:00 shop_queue.arm() 뒤에만 생기므로, 없으면(01-05·01-07·01-09 등) 묶음 칸을 표시한다.
function hasShopqOnDate(dateStr) {
  const ds = String(dateStr || '').slice(0, 10);
  return (state.rpcByDate.get(ds) || []).some((o) => String((o && o.slot_key) || '').startsWith('shopq-'));
}
function isGridHiddenChip(it) {
  const r = (it && it.row) || {};
  if (isDeadChip(it)) return true;
  if (r.slot_key === 'shop-serial-0100' && hasShopqOnDate(r.run_date)) return true;
  if (isDoneRecordSlot(it) && isDoneRecordShadowed(it)) return true;
  return false;
}
function gridItems(items) { return (items || []).filter((it) => !isGridHiddenChip(it)); }
function slotVisual(it) {
  const r = it.row;
  if (r.kind === 'publish') return { icon: '📅', label: '공개', cls: 'publish' };
  // 2026-12-22: 검수 통과 대기 슬롯(mp4-wait-* · detail.role='mp4_pending') — 업로드·승인 대기 표시
  if (it.plan && (it.plan.detail || {}).role === 'mp4_pending') return { icon: '📤', label: '업로드 대기', cls: 'pending' };
  
  // 2026-12-19: mp4_reviews 상태는 loadWeek 에서 한 번에 읽어 둔 map 에서 바로 꺼낸다(셀마다 await 조회 제거)
  const mp4Status = (r.state === 'done' && it.run?.evidence?.mp4_review_id)
    ? (state.mp4Map.get(String(it.run.evidence.mp4_review_id)) || '')
    : '';

  const m = STATE_META[r.state] || { icon: '⚪', label: String(r.state || ''), cls: 'rest' };
  let label = m.label;
  let cls = m.cls;
  
  if (mp4Status === 'pending') {
    label += ' [결재대기]';
    cls += ' mp4-pending';
  } else if (mp4Status === 'hold') {
    label += ' [보류]'; 
    cls += ' mp4-hold';
  } else if (mp4Status === 'revision') {
    label += ' [수정중]';
    cls += ' mp4-revision';
  }
  
  return { icon: m.icon, label, cls };
}
function cellSummary(items) {
  // 2026-12-28 WK-3: 완료 기록 슬롯(mp4_done)은 제작 편 칸 카운트에서 제외(완료 2/2 → 1/1)
  const slots = items.filter((it) => it.row.kind === 'slot' && !isDoneRecordSlot(it));
  const total = slots.length;
  const done = slots.filter((it) => it.row.state === 'done').length;
  let signal = 'none';
  if (total > 0) {
    if (slots.some((it) => it.row.state === 'missed' || it.row.state === 'failed')) signal = 'red';
    else if (done === total) signal = 'green';
    else signal = 'yellow';
  }
  return { total, done, signal };
}

/* ---------- 렌더 ---------- */
async function renderUI() {
  const bar = document.querySelector('.week-header-bar');
  if (bar) document.documentElement.style.setProperty('--wk-top', bar.offsetHeight + 'px');
  renderHeader();
  if (window.innerWidth >= 1024) await renderGrid();
  else await renderMobile();
}

function renderHeader() {
  const ws = state.weekStart;
  const we = addDaysStr(ws, 6);
  const range = $('week-range');
  if (range) range.textContent = fmtShort(ws) + ' ~ ' + fmtShort(we);

  let done = 0, missed = 0;
  for (const r of state.rpcRows) {
    if (r.kind !== 'slot') continue;
    if (isDoneRecordSlot(toItem(r))) continue;   // 2026-12-28 WK-3: 완료 기록 슬롯은 제작 편 카운트에서 제외
    if (isGridHiddenChip(toItem(r))) continue;   // 2026-12-29 WC-1(§2): 숨긴 칸(죽은 칩·쇼핑 묶음)은 완료·누락 카운트에서도 제외
    if (r.state === 'done') done += 1;
    if (r.state === 'missed' || r.state === 'failed') missed += 1;
  }
  const rate = (done + missed) > 0 ? Math.round((done / (done + missed)) * 100) + '%' : '-';
  const rateEl = $('week-rate');
  if (rateEl) rateEl.textContent = '🟢 ' + done + ' · 🔴 ' + missed + ' · 완료율 ' + rate;
  const scopeEl = $('week-scope');
  if (scopeEl) {
    scopeEl.textContent = '🎬 영상·전단지';
    scopeEl.title = WEEK_LEGEND + (state.hiddenCount > 0 ? ' · 개인 일정·상시 감시·인프라 ' + state.hiddenCount + '건 숨김' : '');
  }
  const legendEl = $('week-legend');
  if (legendEl) legendEl.textContent = WEEK_LEGEND;
}

async function cellInner(items) {
  const s = cellSummary(items);
  const sigEmoji = s.signal === 'green' ? '🟢' : s.signal === 'red' ? '🔴' : s.signal === 'yellow' ? '🟡' : '⚪';
  const count = s.total > 0
    ? '<span class="week-cell-count">완료 ' + s.done + '/' + s.total + '</span>'
    : '<span class="week-cell-count week-muted">' + (items.some((it) => it.row.kind === 'publish') ? '공개' : '여유') + '</span>';
  const chips = items.map((it) => {
    const v = slotVisual(it);
    const time = it.row.start_min != null ? '<span class="week-slot-time">' + fmtHM(it.row.start_min) + '</span> ' : '';
    return '<div class="week-slot state-' + v.cls + '" title="' + esc(it.row.title) + '">'
      + time + '<span class="week-slot-title">' + v.icon + ' ' + esc(slotTitleText(it)) + '</span></div>';
  }).join('');
  return '<div class="week-cell-head sig-' + s.signal + '"><span class="week-cell-sig">' + sigEmoji + '</span>' + count + '</div>' + chips;
}

async function renderGrid() {
  const grid = $('week-grid');
  if (!grid) return;
  const today = kstDateStr();
  const nowHour = kstHourNow();
  const dates = [];
  for (let i = 0; i < 7; i++) dates.push(addDaysStr(state.weekStart, i));

  let html = '<div class="week-time-col week-corner">시간</div>';
  for (let i = 0; i < 7; i++) {
    const d = dates[i];
    html += '<div class="week-day-header' + (d === today ? ' today' : '') + '">'
      + '<div class="week-day-name">' + WEEKDAYS[i] + '</div>'
      + '<div class="week-day-date">' + fmtShort(d) + '</div></div>';
  }

  // 상시 행 — 영상제작 전용 필터에서 kind='always' 는 숨기므로, 표시할 상시 항목이 없으면 행 자체를 그리지 않는다.
  if (dates.some((d) => itemsForAlways(d).length > 0)) {
    html += '<div class="week-time-col week-always-head">상시</div>';
    for (let i = 0; i < 7; i++) {
      const d = dates[i];
      const items = itemsForAlways(d);
      if (!items.length) { html += '<div class="week-cell week-cell-na" aria-hidden="true">·</div>'; continue; }
      html += '<div class="week-cell week-always-cell" data-date="' + d + '" data-hour="0" data-always="1" role="button" tabindex="0" aria-label="' + d + ' 상시 루틴">' + (await cellInner(items)) + '</div>';
    }
  }

  for (let h = 0; h < 24; h++) {
    const now = h === nowHour;
    html += '<div class="week-time-col' + (now ? ' now' : '') + '">' + pad2(h) + ':00' + (now ? ' <b class="week-now-tag">지금</b>' : '') + '</div>';
    for (let i = 0; i < 7; i++) {
      const d = dates[i];
      const allItems = itemsForCell(d, h);
      const items = gridItems(allItems);
      const cls = 'week-cell' + (d === today ? ' today' : '') + (now ? ' now' : '');
      const past = isPastSlot(d, h);
      if (!items.length && allItems.length) {
        // 2026-12-28 WK-6: 그리드에서 숨긴 칸(완료 기록·쇼핑 직렬 묶음)만 있는 시간 — 빈칸처럼 두고 누르면 드로어에서 상세
        html += '<div class="' + cls + ' week-cell-ghost' + (past ? ' is-past' : '') + '" data-date="' + d + '" data-hour="' + h + '" role="button" tabindex="0" aria-label="' + d + ' ' + pad2(h) + '시 숨김 기록 상세"></div>';
      } else if (!items.length) {
        html += '<div class="' + cls + ' is-empty' + (past ? ' is-past' : '') + '" data-date="' + d + '" data-hour="' + h + '"' + 
          (past ? ' aria-disabled="true" aria-label="지난 빈 슬롯"' : ' role="button" tabindex="0" aria-label="' + d + ' ' + pad2(h) + '시 빈 슬롯 — 긴급 편성"') + '>'
          + '<button type="button" class="week-empty-slot" data-date="' + d + '" data-hour="' + h + '"' + 
          (past ? ' disabled title="이미 지난 시간입니다"' : '') + '>➕ 빈 슬롯</button></div>';
      } else if (isOpenForEmergency(items)) {
        html += '<div class="' + cls + ' week-cell-open' + (past ? ' is-past' : '') + '" data-date="' + d + '" data-hour="' + h + '"' + (past ? ' aria-disabled="true"' : ' role="button" tabindex="0"') + '>' + (await cellInner(items))
          + '<button type="button" class="week-empty-slot" data-date="' + d + '" data-hour="' + h + '"' + (past ? ' disabled title="이미 지난 시간입니다"' : '') + '>➕ 빈 슬롯</button></div>';
      } else {
        html += '<div class="' + cls + '" data-date="' + d + '" data-hour="' + h + '" role="button" tabindex="0" aria-label="' + d + ' ' + pad2(h) + '시 계획 상세">' + (await cellInner(items)) + '</div>';
      }
    }
  }
  grid.innerHTML = html;
}

async function renderMobile() {
  const wrap = $('week-mobile');
  if (!wrap) return;
  const tabsEl = wrap.querySelector('.week-mobile-tabs');
  const slotsEl = wrap.querySelector('.week-mobile-slots');
  if (!tabsEl || !slotsEl) return;
  const today = kstDateStr();
  const nowHour = kstHourNow();
  const dates = [];
  for (let i = 0; i < 7; i++) dates.push(addDaysStr(state.weekStart, i));
  if (state.selectedDay < 0 || state.selectedDay > 6) state.selectedDay = dowIdx(today);

  tabsEl.innerHTML = dates.map((d, i) =>
    '<button type="button" class="week-mobile-tab' + (i === state.selectedDay ? ' active' : '') + (d === today ? ' today' : '') + '" data-day="' + i + '">'
    + WEEKDAYS[i] + ' ' + fmtShort(d) + '</button>').join('');
  // 선택한 요일 탭(오늘)이 화면 밖이면 탭 줄만 가로로 가운데로 옮긴다(세로 스크롤은 건드리지 않음)
  const actTab = tabsEl.querySelector('.week-mobile-tab.active');
  if (actTab) tabsEl.scrollLeft = Math.max(0, actTab.offsetLeft - Math.max(0, (tabsEl.clientWidth - actTab.offsetWidth) / 2));

  const date = dates[state.selectedDay];
  let html = '';
  const always = itemsForAlways(date);
  if (always.length) {
    html += '<div class="week-slot-card week-always-card" data-date="' + date + '" data-hour="0" data-always="1" role="button" tabindex="0">'
      + '<div class="week-slot-time">상시 (24시간)</div>' + (await cellInner(always)) + '</div>';
  }
  for (let h = 0; h < 24; h++) {
    const allItems = itemsForCell(date, h);
    const items = gridItems(allItems);
    const hourLabel = pad2(h) + ':00' + (h === nowHour && date === today ? ' · 지금' : '');
    const past = isPastSlot(date, h);
    if (!items.length && allItems.length) {
      // 2026-12-28 WK-6: 모바일도 그리드에서 숨긴 칸만 있는 시간은 빈 카드로 두고 누르면 드로어에서 상세
      html += '<div class="week-slot-card week-slot-ghost' + (past ? ' is-past' : '') + '" data-date="' + date + '" data-hour="' + h + '" role="button" tabindex="0">'
        + '<div class="week-slot-time">' + hourLabel + '</div></div>';
    } else if (!items.length) {
      html += '<div class="week-slot-card is-empty' + (past ? ' is-past' : '') + '" data-date="' + date + '" data-hour="' + h + '"'
        + (past ? ' aria-disabled="true"' : ' role="button" tabindex="0"') + '>'
        + '<div class="week-slot-time">' + hourLabel + '</div>'
        + '<button type="button" class="week-empty-slot" data-date="' + date + '" data-hour="' + h + '"' + (past ? ' disabled title="이미 지난 시간입니다"' : '') + '>➕ 빈 슬롯</button></div>';
    } else if (isOpenForEmergency(items)) {
      html += '<div class="week-slot-card week-slot-open' + (past ? ' is-past' : '') + '" data-date="' + date + '" data-hour="' + h + '"' + (past ? ' aria-disabled="true"' : ' role="button" tabindex="0"') + '>' + '<div class="week-slot-time">' + hourLabel + '</div>' + (await cellInner(items))
        + '<button type="button" class="week-empty-slot" data-date="' + date + '" data-hour="' + h + '"' + (past ? ' disabled title="이미 지난 시간입니다"' : '') + '>➕ 빈 슬롯</button></div>';
    } else {
      html += '<div class="week-slot-card" data-date="' + date + '" data-hour="' + h + '" role="button" tabindex="0">'
        + '<div class="week-slot-time">' + hourLabel + '</div>' + (await cellInner(items)) + '</div>';
    }
  }
  slotsEl.innerHTML = html;
}

/* ---------- 드로어 ---------- */
function openCellDrawer(dateStr, hour) {
  const items = hour == null ? itemsForAlways(dateStr) : itemsForCell(dateStr, hour);
  if (!items.length) return;
  const title = hour == null ? ('상시 루틴 · ' + dateLabel(dateStr)) : (dateLabel(dateStr) + ' ' + pad2(hour) + '시');
  openDrawer(title, items.map(slotDetailHtml).join('<hr class="wk-sep">'));
  bindDrawerButtons();
}

function evidenceHtml(ev) {
  let txt;
  try { txt = JSON.stringify(ev, null, 1); } catch (_) { txt = String(ev); }
  if (txt.length > 1600) txt = txt.slice(0, 1600) + '\n… (생략)';
  return '<details class="wk-evidence"><summary>evidence · 근거 데이터</summary><pre>' + esc(txt) + '</pre></details>';
}

function slotDetailHtml(it) {
  const r = it.row;
  const p = it.plan || {};
  const d = p.detail || {};
  const run = it.run;
  const v = slotVisual(it);
  const parts = [];
  const pastMark = (r.start_min != null && isPastMinute(String(r.run_date).slice(0, 10), r.start_min)) ? ' <em class="week-muted">(지난 슬롯)</em>' : '';
  const when = r.start_min != null
    ? dateLabel(String(r.run_date).slice(0, 10)) + ' ' + fmtHM(r.start_min) + '~' + fmtHM(r.end_min)
    : dateLabel(String(r.run_date).slice(0, 10)) + ' 상시 (24시간)';
  parts.push('<div class="drawer-section">'
    + '<div class="wk-d-title">' + esc(it.row.title) + '</div>'
    + '<div class="wk-d-badges">'
    + '<span class="wk-badge state-' + v.cls + '">' + v.icon + ' ' + esc(v.label) + '</span>'
    + '<span class="wk-badge">' + esc(KIND_LABEL[r.kind] || r.kind) + '</span>'
    + (r.category ? '<span class="wk-badge">' + esc(r.category) + '</span>' : '')
    + (r.assignee && r.assignee !== '—' ? '<span class="wk-badge">담당 ' + esc(r.assignee) + '</span>' : '')
    + '</div>'
    + '<div class="wk-d-row"><span>일시</span><b>' + esc(when) + pastMark + (r.judged ? ' <em class="week-muted">(유예 +' + esc(p.grace_min != null ? p.grace_min : 90) + '분)</em>' : '') + '</b></div>'
    + (d.note ? '<div class="wk-d-row"><span>메모</span><b>' + esc(d.note) + '</b></div>' : '')
    + (p.action_name ? '<div class="wk-d-row"><span>예약 액션</span><b>' + esc(p.action_name) + '</b></div>' : '')
    + '<div class="wk-d-row"><span>실행 주체</span><b>' + (d.runner === 'server' ? ('집 서버 루틴 · ' + esc(d.handler || '')) : (d.emergency ? '긴급 편성 (수동)' : '수동')) + '</b></div>'
    + '</div>');

  if (d.emergency) {
    const link = d.link || (/^https?:\/\//i.test(d.topic || '') ? d.topic : '');
    parts.push('<div class="drawer-section"><h3>🚨 긴급 편성</h3>'
      + '<div class="wk-d-row"><span>채널</span><b>' + esc(d.channel_name || '') + (d.channel ? ' (' + esc(d.channel) + ')' : '') + '</b></div>'
      + (d.topic ? '<div class="wk-d-row"><span>주제/링크</span><b>' + esc(d.topic) + '</b></div>' : '')
      + (link ? '<div class="wk-d-row"><span>링크</span><b><a class="drawer-link" href="' + esc(link) + '" target="_blank" rel="noopener">' + esc(link) + '</a></b></div>' : '')
      + (d.memo ? '<div class="wk-d-row"><span>메모</span><b>' + esc(d.memo) + '</b></div>' : '')
      + (d.task_id ? '<div class="wk-d-row"><span>연계 작업</span><b>#' + esc(String(d.task_id).slice(0, 8)) + '</b></div>' : '')
      + '</div>');
  }

  if (run) {
    const ev = run.evidence && Object.keys(run.evidence || {}).length ? evidenceHtml(run.evidence) : '';
    parts.push('<div class="drawer-section"><h3>실행 내역</h3>'
      + '<div class="wk-d-row"><span>상태</span><b>' + esc(run.status) + ' · 시도 ' + esc(run.tries != null ? run.tries : '-') + '회</b></div>'
      + '<div class="wk-d-row"><span>시작</span><b>' + esc(fmtTs(run.started_at)) + '</b></div>'
      + '<div class="wk-d-row"><span>종료</span><b>' + esc(fmtTs(run.finished_at)) + '</b></div>'
      + '<div class="wk-d-row"><span>출처</span><b>' + esc(run.source || '-') + '</b></div>'
      + (run.note ? '<div class="wk-d-note">' + esc(run.note) + '</div>' : '')
      + (run.link_url ? '<div class="wk-d-row"><span>링크</span><b><a class="drawer-link" href="' + esc(run.link_url) + '" target="_blank" rel="noopener">' + esc(run.link_url) + '</a></b></div>' : '')
      + resultBitsHtml(run.evidence || {}, esc)
      + ev
      + '</div>');
  } else {
    parts.push('<div class="drawer-section"><h3>실행 내역</h3><div class="week-muted">실행 기록 없음 (상태: ' + esc(v.label) + ')</div></div>');
  }

  if (r.kind === 'slot' || r.kind === 'always') {
    const sk = esc(r.slot_key);
    const rd = esc(String(r.run_date).slice(0, 10));
    const runStatus = String(r.run_status || (run && run.status) || '');
    const locked = ['done', 'partial', 'running', 'retry'].indexOf(runStatus) >= 0;
    const skipped = runStatus === 'skipped' || String(r.state || '') === 'rest';
    const startMin = r.start_min != null ? Number(r.start_min) : '';
    parts.push('<div class="drawer-actions">'
      + '<button type="button" class="btn primary small" data-act="done" data-slot="' + sk + '" data-date="' + rd + '"'
      + (locked ? ' disabled title="이미 완료되었거나 실행 중인 슬롯입니다"' : '') + '>✅ 완료로 표시</button>'
      + '<button type="button" class="btn small skip-btn" data-act="skip" data-slot="' + sk + '" data-date="' + rd + '"'
      + ((locked || skipped) ? ' disabled title="' + (skipped ? '이미 건너뜀 처리된 슬롯입니다' : '이미 완료되었거나 실행 중인 슬롯입니다') + '"' : '') + '>⏭ 건너뜀</button>'
      + (r.kind === 'slot'
        ? '<button type="button" class="btn small" data-act="move" data-slot="' + sk + '" data-date="' + rd + '" data-start-min="' + startMin + '"'
          + (locked ? ' disabled title="이미 완료되었거나 실행 중인 슬롯은 시간을 변경할 수 없습니다"' : ' title="이 날짜·요일 한정 시간 변경(오늘은 지금+30분 이후)"') + '>🕒 시간 변경</button>'
          + '<button type="button" class="btn danger small" data-act="delete" data-slot="' + sk + '" data-date="' + rd + '"'
          + (locked ? ' disabled title="이미 완료되었거나 실행 중인 슬롯은 삭제할 수 없습니다"' : ' title="이 날짜 편성만 삭제"') + '>🗑 삭제</button>'
        : '<button type="button" class="btn small" disabled title="상시 루틴은 이동·삭제를 지원하지 않습니다">🕒 시간 변경</button>'
          + '<button type="button" class="btn danger small" disabled title="상시 루틴은 이동·삭제를 지원하지 않습니다">🗑 삭제</button>')
      + '</div>');
  }
  return '<div class="wk-slot-detail">' + parts.join('') + '</div>';
}

function bindDrawerButtons() {
  const body = document.querySelector('#drawer .drawer-body');
  if (!body || body.dataset.w1bound) return;
  body.dataset.w1bound = '1';
  body.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    if (btn.dataset.act === 'mp4') { closeDrawer(); setTab('mp4'); if (window.mp4Review && window.mp4Review.focus) window.mp4Review.focus(btn.dataset.review); return; }
    const slotKey = btn.dataset.slot;
    const runDate = btn.dataset.date;
    if (btn.dataset.act === 'done') markDone(slotKey, runDate);
    else if (btn.dataset.act === 'skip') markSkipped(slotKey, runDate);
    else if (btn.dataset.act === 'move') {
      const curMin = Number(btn.dataset.startMin || 0);
      openMoveModal(slotKey, runDate, curMin);
    } else if (btn.dataset.act === 'delete') {
      if (!confirm(`정말 ${runDate} ${slotKey} 편성을 삭제하시겠습니까?\n연결된 대기 작업도 취소됩니다.`)) return;
      supabase.rpc('schedule_delete_once', {
        p_slot_key: slotKey,
        p_date: runDate
      }).then(({ error, data }) => {
        if (error) {
          toast(error.message, true);
        } else {
          closeDrawer();
          loadWeek();
          toast(`🗑 삭제 완료 · 취소된 대기 작업 ${data?.tasks_cancelled || 0}건`);
        }
      });
    }
  });
}

/* ---------- 수동 기록 ---------- */
export async function markDone(slotKey, runDate) { return markRun(slotKey, runDate, 'done'); }
export async function markSkipped(slotKey, runDate) { return markRun(slotKey, runDate, 'skipped'); }

async function markRun(slotKey, runDate, status) {
  if (!slotKey || !runDate) return;
  const cur = state.runMap.get(slotKey + '|' + String(runDate).slice(0, 10));
  const curStatus = String((cur && cur.status) || '');
  if (['done', 'partial', 'running', 'retry'].indexOf(curStatus) >= 0) {
    toast('이미 완료되었거나 실행 중인 슬롯은 상태를 바꿀 수 없습니다', true);
    return;
  }
  if (status === 'skipped' && curStatus === 'skipped') {
    toast('이미 건너뜀 처리된 슬롯입니다', true);
    return;
  }
  const row = {
    slot_key: slotKey,
    run_date: runDate,
    attempt: 1,
    status: status,
    finished_at: new Date().toISOString(),
    note: status === 'done' ? '대표 화면 수동 · 완료로 표시' : '대표 화면 수동 · 건너뜀',
    source: 'manual'
  };
  const { error } = await supabase.from('schedule_runs').upsert(row, { onConflict: 'slot_key,run_date,attempt' });
  if (error) { toast('표시 저장 실패: ' + error.message, true); return; }
  closeDrawer();
  await loadWeek();
  toast(status === 'done' ? '🟢 완료로 표시했습니다' : '⚪ 건너뜀으로 표시했습니다');
}

/* ---------- 시간 변경 모달 (2026-12-20 — 직접 입력창 대체 · 가능 시각 칩) ---------- */
function ensureMoveModal() {
  if (document.getElementById('wk-move-overlay')) return;
  const wrap = document.createElement('div');
  wrap.id = 'wk-move-overlay';
  wrap.className = 'emg-overlay hidden';
  wrap.innerHTML = ''
    + '<div class="emg-modal wk-move-modal" role="dialog" aria-modal="true" aria-labelledby="wk-move-title">'
    + '  <div class="emg-head"><h3 id="wk-move-title">🕒 시간 변경</h3>'
    + '    <button type="button" id="wk-move-close" class="drawer-close" aria-label="닫기">×</button></div>'
    + '  <div class="wk-move-body">'
    + '    <div class="wk-move-target" id="wk-move-target"></div>'
    + '    <p class="wk-move-hint">그 날 겹치지 않는 시작 시각만 표시합니다.</p>'
    + '    <div class="wk-times" id="wk-move-times" role="group" aria-label="가능한 시작 시각"></div>'
    + '    <p class="emg-error" id="wk-move-error" role="alert"></p>'
    + '    <div class="emg-actions">'
    + '      <button type="button" id="wk-move-cancel" class="btn ghost">취소</button>'
    + '      <button type="button" id="wk-move-ok" class="btn primary" disabled>변경 확정</button>'
    + '    </div>'
    + '  </div></div>';
  document.body.appendChild(wrap);
  wrap.addEventListener('click', (e) => { if (e.target === wrap) closeMoveModal(); });
  wrap.querySelector('#wk-move-close').addEventListener('click', closeMoveModal);
  wrap.querySelector('#wk-move-cancel').addEventListener('click', closeMoveModal);
  wrap.querySelector('#wk-move-ok').addEventListener('click', submitMoveModal);
  wrap.querySelector('#wk-move-times').addEventListener('click', (e) => {
    const chip = e.target.closest('.wk-chip');
    if (!chip) return;
    state.move.sel = Number(chip.dataset.min);
    wrap.querySelectorAll('#wk-move-times .wk-chip').forEach((c) => {
      const on = c === chip;
      c.classList.toggle('on', on);
      c.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    const okBtn = document.getElementById('wk-move-ok');
    if (okBtn) okBtn.disabled = false;
    const errEl = document.getElementById('wk-move-error');
    if (errEl) errEl.textContent = '';
  });
  // 드로어의 Esc 리스너(drawer.js)보다 먼저 잡아 모달만 닫는다(이중 닫힘 방지)
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !wrap.classList.contains('hidden')) {
      e.stopPropagation();
      closeMoveModal();
    }
  }, true);
}

function openMoveModal(slotKey, runDate, curMin) {
  const rd = String(runDate || '').slice(0, 10);
  const items = state.rpcByDate.get(rd) || [];
  const row = items.find((r) => r.slot_key === slotKey && String(r.run_date).slice(0, 10) === rd) || null;
  const len = (row && row.start_min != null && row.end_min != null && Number(row.end_min) > Number(row.start_min))
    ? Number(row.end_min) - Number(row.start_min) : 60;
  const cur = curMin ? Number(curMin) : (row && row.start_min != null ? Number(row.start_min) : 0);
  ensureMoveModal();
  state.move = { slotKey: slotKey, date: rd, curMin: cur, len: len, sel: null, saving: false };
  const target = $('wk-move-target');
  if (target) {
    target.innerHTML = '<b>' + esc(row && row.title ? row.title : slotKey) + '</b><br>'
      + esc(dateLabel(rd)) + ' ' + esc(fmtHM(cur)) + '~' + esc(fmtHM(cur + len)) + ' (' + len + '분)';
  }
  const res = allowedStartMins(rd, len, slotKey);
  const mins = res.mins.filter((m) => m !== cur);
  const timesEl = $('wk-move-times');
  const errEl = $('wk-move-error');
  const okBtn = $('wk-move-ok');
  const cancelBtn = $('wk-move-cancel');
  if (errEl) errEl.textContent = '';
  if (okBtn) { okBtn.disabled = true; okBtn.classList.remove('hidden'); }
  if (cancelBtn) cancelBtn.textContent = '취소';
  if (!mins.length) {
    const msg = res.reason === 'past' ? '과거 날짜는 시간을 변경할 수 없습니다.'
      : (res.reason === 'today-none' ? '오늘 남은 시간에 가능한 시작 시각이 없습니다.'
      : '그 날 다른 영상제작 일정과 겹치지 않는 시작 시각이 없습니다.');
    if (timesEl) timesEl.innerHTML = '<div class="wk-times-empty" role="status">' + esc(msg) + '</div>';
    if (okBtn) okBtn.classList.add('hidden');
    if (cancelBtn) cancelBtn.textContent = '닫기';
  } else if (timesEl) {
    timesEl.innerHTML = mins.map((m) => '<button type="button" class="wk-chip" data-min="' + m + '" aria-pressed="false">'
      + fmtHM(m) + '<small>~' + fmtHM(m + len) + '</small></button>').join('');
  }
  const overlay = $('wk-move-overlay');
  if (overlay) overlay.classList.remove('hidden');
  const first = timesEl ? timesEl.querySelector('.wk-chip') : null;
  if (first) setTimeout(() => first.focus(), 30);
}

function closeMoveModal() {
  const overlay = $('wk-move-overlay');
  if (overlay) overlay.classList.add('hidden');
  if (state.move) state.move.saving = false;
}

async function submitMoveModal() {
  const mv = state.move;
  if (!mv || !mv.slotKey || mv.saving || mv.sel == null) return;
  mv.saving = true;
  const okBtn = $('wk-move-ok');
  if (okBtn) okBtn.disabled = true;
  try {
    const { error } = await supabase.rpc('schedule_move_once', {
      p_slot_key: mv.slotKey,
      p_date: mv.date,
      p_start_min: mv.sel
    });
    if (error) throw error;
    const sel = mv.sel;
    const len = mv.len;
    const rd = mv.date;
    closeMoveModal();
    closeDrawer();
    await loadWeek();
    toast('🕒 ' + dateLabel(rd) + ' ' + fmtHM(sel) + '~' + fmtHM(sel + len) + ' 이동 완료');
  } catch (err2) {
    mv.saving = false;
    if (okBtn) okBtn.disabled = false;
    const errEl = $('wk-move-error');
    if (errEl) errEl.textContent = '이동 실패: ' + (err2 && err2.message ? err2.message : err2);
  }
}

/* ---------- 긴급 영상제작 편성 모달 ---------- */
function ensureModal() {
  if (document.getElementById('emg-overlay')) return;
  const wrap = document.createElement('div');
  wrap.id = 'emg-overlay';
  wrap.className = 'emg-overlay hidden';
  wrap.innerHTML = ''
    + '<div class="emg-modal" role="dialog" aria-modal="true" aria-labelledby="emg-title">'
    + '  <div class="emg-head"><h3 id="emg-title">🚨 긴급 영상제작 편성</h3>'
    + '    <button type="button" id="emg-close" class="drawer-close" aria-label="닫기">×</button></div>'
    + '  <form id="emg-form" class="emg-form">'
    + '    <p class="emg-when" id="emg-when"></p>'
    + '    <label class="emg-label">시작 시각</label>'
    + '    <div class="wk-times" id="emg-times" role="group" aria-label="가능한 시작 시각"></div>'
    + '    <label class="emg-label" for="emg-channel">채널</label>'
    + '    <select id="emg-channel">' + CHANNELS.map((c) => '<option value="' + c.key + '">' + esc(c.name) + '</option>').join('') + '</select>'
    + '    <label class="emg-label" for="emg-topic">주제 / 뉴스 링크 <span class="emg-req" id="emg-topic-req">(필수)</span></label>'
    + '    <input id="emg-topic" type="text" maxlength="200" autocomplete="off" placeholder="예) 기초연금 감액 기준 뉴스 링크 또는 주제">'
    + '    <label class="emg-label" for="emg-memo">한 줄 메모 <span class="emg-req">(선택)</span></label>'
    + '    <input id="emg-memo" type="text" maxlength="200" autocomplete="off" placeholder="예) 오늘 저녁 공개 목표">'
    + '    <p class="emg-error" id="emg-error" role="alert"></p>'
    + '    <div class="emg-actions">'
    + '      <button type="button" id="emg-cancel" class="btn ghost">취소</button>'
    + '      <button type="submit" id="emg-save" class="btn primary">편성 등록</button>'
    + '    </div>'
    + '  </form></div>';
  document.body.appendChild(wrap);
  wrap.addEventListener('click', (e) => { if (e.target === wrap) closeEmergencyModal(); });
  wrap.querySelector('#emg-close').addEventListener('click', closeEmergencyModal);
  wrap.querySelector('#emg-cancel').addEventListener('click', closeEmergencyModal);
  wrap.querySelector('#emg-form').addEventListener('submit', submitEmergency);
  wrap.querySelector('#emg-channel').addEventListener('change', syncEmergencyChannel);
  wrap.querySelector('#emg-times').addEventListener('click', (e) => {
    const chip = e.target.closest('.wk-chip');
    if (!chip) return;
    state.emg.startMin = Number(chip.dataset.min);
    wrap.querySelectorAll('#emg-times .wk-chip').forEach((c) => {
      const on = c === chip;
      c.classList.toggle('on', on);
      c.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    const errEl = document.getElementById('emg-error');
    if (errEl) errEl.textContent = '';
    updateEmgWhen();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !wrap.classList.contains('hidden')) closeEmergencyModal();
  });
}

function syncEmergencyChannel() {
  const key = ($('emg-channel') || {}).value || CHANNELS[0].key;
  const req = channelTopicRequired(key);
  const reqEl = $('emg-topic-req');
  if (reqEl) reqEl.textContent = req ? '(필수)' : '(선택)';
  const topicEl = $('emg-topic');
  if (topicEl) {
    topicEl.required = req;
    topicEl.placeholder = req ? '예) 기초연금 감액 기준 뉴스 링크 또는 주제' : '비우면 자동 주제·자동 소싱';
  }
  const errEl = $('emg-error');
  if (errEl) errEl.textContent = '';
}

function updateEmgWhen() {
  const when = $('emg-when');
  if (!when) return;
  const d = state.emg.date;
  if (state.emg.startMin == null) {
    when.textContent = dateLabel(d) + ' · 가능한 시작 시각이 없어 편성할 수 없습니다';
    return;
  }
  const s = Number(state.emg.startMin);
  when.textContent = dateLabel(d) + ' ' + fmtHM(s) + ' ~ ' + fmtHM(Math.min(s + 60, 1439));
}

function renderEmgTimes(dateStr, hour) {
  const timesEl = $('emg-times');
  const saveBtn = $('emg-save');
  state.emg.startMin = null;
  if (!timesEl) return;
  const res = allowedStartMins(dateStr, 60, null);
  const mins = res.mins;
  if (!mins.length) {
    const msg = res.reason === 'today-none' ? '오늘 남은 시간에 가능한 시작 시각이 없습니다.'
      : '그 날 다른 영상제작 일정과 겹치지 않는 시각이 없습니다.';
    timesEl.innerHTML = '<div class="wk-times-empty" role="status">' + esc(msg) + '</div>';
    if (saveBtn) saveBtn.disabled = true;
    return;
  }
  const want = hour * 60;
  let sel = mins.indexOf(want) >= 0 ? want : null;
  if (sel == null) { for (const m of mins) { if (m >= want) { sel = m; break; } } }
  if (sel == null) sel = mins[mins.length - 1];
  state.emg.startMin = sel;
  timesEl.innerHTML = mins.map((m) => '<button type="button" class="wk-chip' + (m === sel ? ' on' : '') + '" data-min="' + m + '" aria-pressed="' + (m === sel ? 'true' : 'false') + '">'
    + fmtHM(m) + '<small>~' + fmtHM(Math.min(m + 60, 1439)) + '</small></button>').join('');
  if (saveBtn) saveBtn.disabled = false;
}

function openEmergencyModal(dateStr, hour) {
  if (isPastSlot(dateStr, hour)) { toast('이미 지난 시간은 긴급 편성할 수 없습니다', true); return; }
  ensureModal();
  state.emg.date = dateStr;
  state.emg.hour = hour;
  const err = $('emg-error');
  if (err) err.textContent = '';
  const topic = $('emg-topic');
  if (topic) { topic.value = ''; }
  const memo = $('emg-memo');
  if (memo) memo.value = '';
  const ch = $('emg-channel');
  if (ch) ch.selectedIndex = 0;
  syncEmergencyChannel();
  renderEmgTimes(dateStr, hour);
  updateEmgWhen();
  const overlay = $('emg-overlay');
  if (overlay) overlay.classList.remove('hidden');
  if (topic) setTimeout(() => topic.focus(), 30);
}

function closeEmergencyModal() {
  const overlay = $('emg-overlay');
  if (overlay) overlay.classList.add('hidden');
}

async function submitEmergency(e) {
  e.preventDefault();
  if (state.emg.saving) return;
  const channelKey = ($('emg-channel') || {}).value || CHANNELS[0].key;
  const ch = CHANNELS.find((c) => c.key === channelKey) || { key: channelKey, name: channelKey };
  const topic = (($('emg-topic') || {}).value || '').trim();
  const memo = (($('emg-memo') || {}).value || '').trim();
  const errEl = $('emg-error');
  if (channelTopicRequired(channelKey) && !topic) { if (errEl) errEl.textContent = '주제 또는 뉴스 링크를 입력해 주세요.'; return; }
  if (state.emg.startMin == null) { if (errEl) errEl.textContent = '가능한 시작 시각을 먼저 선택해 주세요.'; return; }

  state.emg.saving = true;
  const saveBtn = $('emg-save');
  if (saveBtn) saveBtn.disabled = true;
  try {
    const { data, error } = await supabase.rpc('schedule_emergency', {
      p_date: state.emg.date,
      p_start_min: Number(state.emg.startMin),
      p_channel: channelKey,
      p_channel_name: ch.name,
      p_topic: topic,
      p_memo: memo
    });
    if (error) throw error;
    state.emg.saving = false;
    if (saveBtn) saveBtn.disabled = false;
    closeEmergencyModal();
    await loadWeek();
    const taskId = data && data.task_id ? '#' + String(data.task_id).slice(0, 8) : '';
    toast('🚨 긴급 편성 등록 · ' + ch.name + ' · ' + dateLabel(state.emg.date) + ' ' + fmtHM(Number(state.emg.startMin)) + ' ' + taskId);
  } catch (err2) {
    state.emg.saving = false;
    if (saveBtn) saveBtn.disabled = false;
    if (errEl) errEl.textContent = '등록 실패: ' + (err2 && err2.message ? err2.message : err2);
  }
}

/* ---------- 토스트 ---------- */
let toastTimer = null;
function toast(msg, bad) {
  let el = document.getElementById('week-toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'week-toast';
    el.setAttribute('role', 'status');
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.className = 'week-toast' + (bad ? ' bad' : '') + ' show';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.classList.remove('show'); }, 3600);
}

function evictEvalHtml(ev, esc) {
  const em = ev.evict_meeting || null, md = String(ev.report_md || ''), mu = ev.evict_muse || null;
  if (!em && !md && !mu) return '';
  const e = (x) => esc(x == null ? '' : x);
  const who = (n, a) => {
    if (!a) return '';
    let s = '';
    if (a.main_cause) s += `<div class="wk-d-row"><span>${e(n)} 원인</span><b>${e(a.main_cause)}${(a.causes || []).length ? ' (' + a.causes.map((c) => `${e(c.type)} ${e(c.pct)}%`).join(' · ') + ')' : ''}</b></div>`;
    if ((a.per_video || []).length) s += `<div class="wk-d-row"><span>${e(n)} 영상별 진단</span><ul class="wk-eval-list">${a.per_video.map((v) => `<li>${e(v.title || v.id)} (${e(v.views)}회·${e(v.duration_sec)}초) — ${e(v.diagnosis || '자료 없음')}</li>`).join('')}</ul></div>`;
    if (a.new_actions) s += `<div class="wk-d-row"><span>${e(n)} 신규 개선안</span>${a.new_actions.length ? `<ul class="wk-eval-list">${a.new_actions.map((x) => `<li>${e(x.channel_or_scope || '')}: ${e(x.action || '')}${x.evidence ? ` <span class="week-muted">(${e(x.evidence)})</span>` : ''}</li>`).join('')}</ul>` : '<b>신규 개선안 없음</b>'}</div>`;
    return s;
  };
  const out = ['<div class="wk-eval"><div class="wk-d-row"><b>🤖 자동 요약(뮤즈·마크)</b></div>'];
  if (em) out.push(who('뮤즈', em.moa), who('마크', em.mark));
  // 2027-01-01 EV: 이미 반영돼 제외된 기본 개선안(15개)을 접기로 보여 준다 — '신규 개선안 없음'의 이유가 화면에서 보이게
  // (새로 그리는 모든 문자열 — 제외 목록·채널명·제목·진단·지침 action — 은 아래에서 e()=esc()를 거친다)
  const skipped = em ? Array.from(new Set([].concat(
    (em.moa && Array.isArray(em.moa.already_applied_skipped)) ? em.moa.already_applied_skipped : [],
    (em.mark && Array.isArray(em.mark.already_applied_skipped)) ? em.mark.already_applied_skipped : []
  ).filter((x) => typeof x === 'string' && x.trim()))) : [];
  if (skipped.length) out.push(`<div class="wk-d-row"><span>제외된 기본 개선안</span><details class="wk-evidence wk-eval-more"><summary>이미 반영돼 제외된 기본 개선안 ${skipped.length}개</summary><ul class="wk-eval-list">${skipped.map((x) => `<li>${e(x)}</li>`).join('')}</ul></details></div>`);
  if (em && (em.merged || []).length) out.push(`<div class="wk-d-row"><span>공통 개선</span><ol class="wk-eval-list">${em.merged.map((x) => `<li>${e(typeof x === 'string' ? x : x.action)}</li>`).join('')}</ol></div>`);
  const list = ev.evict || [], evd = ev.evicted || [];
  if (list.length) out.push(`<div class="wk-d-row"><span>비공개 전환</span><ul class="wk-eval-list">${list.map((v) => { const h = evd.find((x) => x && x.id === v.id) || {}; return `<li>${e(v.channel)} · ${e(String(v.title || '').slice(0, 40))} (${e(v.id)}) · ${e(v.views)}회 · ${h.ok ? '✅ 비공개' : (h.error ? '⚠ ' + e(String(h.error).slice(0, 30)) : '–')}</li>`; }).join('')}</ul></div>`);
  if (md) out.push(`<div class="wk-d-row"><span>보고서 전문</span></div><pre style="white-space:pre-wrap;max-height:360px;overflow:auto">${e(md.slice(0, 8000))}</pre>`);
  if (mu) {
    const chName = (k) => { const c = CHANNELS.find((x) => x.key === k); return c ? c.name : String(k || ''); };
    const vmap = { ok: '반영 완료', no_change: '새 지침 없음', timeout: '마감 초과 · 미반영', invalid: '결과 무효 · 미반영', apply_error: '적용 실패 · 미반영', late: '늦은 답 · 기록만' };
    const va = (mu.version_applied && typeof mu.version_applied === 'object') ? mu.version_applied : {};
    const nc = Array.isArray(mu.no_change) ? mu.no_change : [];
    const verBits = Object.keys(va).map((k) => `${chName(k)} 지침 v${e(va[k])} 적용`).concat(nc.map((k) => `${chName(k)} 새 지침 없음`));
    out.push(`<div class="wk-d-row"><b>📮 뮤즈 퇴출 평가</b><b>${e(vmap[mu.verdict] || mu.verdict || '')}</b></div>`);
    // 2027-01-01 EV: 뮤즈가 남긴 영상별 진단(evict_muse.muse_diagnosis) — 그동안 화면에 안 그려져 빈칸처럼 보였음
    // 채널명·제목·진단 모두 LLM/DB 문자열이라 e()=esc()로 이스케이프한 뒤 innerHTML에 넣는다
    const mDiag = Array.isArray(mu.muse_diagnosis) ? mu.muse_diagnosis.filter((d) => d && (d.diagnosis || d.video_id)) : [];
    if (mDiag.length) {
      const titleOf = (vid) => {
        const all = [].concat(list, (em && Array.isArray(em.per_video)) ? em.per_video : [], (em && em.moa && Array.isArray(em.moa.per_video)) ? em.moa.per_video : []);
        const hit = all.find((v) => v && String(v.id || v.video_id || '') === String(vid));
        return hit ? String(hit.title || '').replace(/^\[[^\]]+\]\s*/, '') : String(vid || '');
      };
      out.push(`<div class="wk-d-row"><span>뮤즈 영상별 진단</span><ul class="wk-eval-list">${mDiag.map((d) => `<li>${e(chName(d.channel))} · ${e(titleOf(d.video_id))} — ${e(d.diagnosis || '자료 없음')}</li>`).join('')}</ul></div>`);
    }
    if (verBits.length) out.push(`<div class="wk-d-row"><span>적용 지침</span><b>${verBits.join(' · ')}</b></div>`);
    // 2027-01-01 EV: 이번에 적용된 channel_guidance.items 최신 지침 1줄씩(조회 실패·버전 불일치·적용 0개면 표시 안 함)
    const gRows = [];
    Object.keys(va).forEach((k) => {
      const g = state.guidanceMap.get(String(k));
      if (!g || Number(g.version) !== Number(va[k]) || !Array.isArray(g.items) || !g.items.length) return;
      const chInfo = (mu.channels && typeof mu.channels === 'object') ? mu.channels[k] : null;
      const cnt = Number(chInfo && chInfo.applied);
      if (!Number.isFinite(cnt) || cnt <= 0) return;   // 이번에 적용된 항목이 0개면 옛 지침을 최신처럼 보이지 않게 생략
      const items = g.items.slice(-cnt).map((x) => (x && typeof x === 'object') ? x.action : x).filter((x) => typeof x === 'string' && x.trim());
      if (!items.length) return;
      const act = items[items.length - 1];
      gRows.push(`<li>${e(chName(k))}: ${e(act.length > 160 ? act.slice(0, 160) + '…' : act)}</li>`);
    });
    if (gRows.length) out.push(`<div class="wk-d-row"><span>적용 지침 내용</span><ul class="wk-eval-list">${gRows.join('')}</ul></div>`);
    const mEdits = Array.isArray(mu.edit_candidates) ? mu.edit_candidates : [];
    if (mEdits.length) out.push(`<div class="wk-d-row"><span>편집 후보(2단계 · 미반영)</span><ul class="wk-eval-list">${mEdits.slice(0, 3).map((x) => `<li>${e(typeof x === 'string' ? x : ((x.channel ? chName(x.channel) + ' · ' : '') + (x.action || '')))}</li>`).join('')}</ul></div>`);
    const muUrl = String(mu.result_url || '');
    if (muUrl) out.push(`<div class="wk-d-row"><span>뮤즈 결과</span><b><a class="drawer-link" href="${e(muUrl)}" target="_blank" rel="noopener">결과 페이지</a></b></div>`);
  }
  out.push('</div>');
  return out.join('');
}

function resultBitsHtml(ev, esc) {
ev = ev || {}; const out = []; let mp4 = ev.mp4_review_id || '';
if (!mp4 && Array.isArray(ev.reviews) && ev.reviews[0]) mp4 = ev.reviews[0].mp4_review_id || '';
if (mp4) out.push('<div class=\u0022wk-d-row\u0022><span>MP4 ID</span><b>#' + esc(String(mp4).slice(0, 8)) + ' <button type=\u0022button\u0022 class=\u0022btn small primary\u0022 data-act=\u0022mp4\u0022 data-review=\u0022' + esc(mp4) + '\u0022>🎬 MP4 결재 보기</button></b></div>');
const yt = ev.upload_video_id || ev.youtube_id || '';
if (yt) out.push('<div class=\u0022wk-d-row\u0022><span>유튜브 ID</span><b><a class=\u0022drawer-link\u0022 href=\u0022' + esc(ev.upload_url || ('https://youtu.be/' + yt)) + '\u0022 target=\u0022_blank\u0022 rel=\u0022noopener\u0022>' + esc(yt) + '</a></b></div>');
if (ev.report_md || ev.evict_meeting || ev.evict_muse) out.push(evictEvalHtml(ev, esc));
if (Array.isArray(ev.drafts)) out.push('<div class=\u0022wk-d-row\u0022><span>홍보 초안</span><b>' + esc(ev.drafts.length) + '건</b></div>');
if (Array.isArray(ev.items) && ev.items.length) out.push('<div class=\u0022wk-d-row\u0022><span>뉴스 이슈</span><b>신규 ' + esc(ev.new != null ? ev.new : ev.items.length) + '건 · 긴급 ' + esc(ev.urgent != null ? ev.urgent : 0) + '건</b></div>');
if (ev.alerted === true && !out.length) out.push('<div class=\u0022wk-d-row\u0022><span>결과</span><b>알림만 발송(새 초안 없음)</b></div>');
return out.join('');
}
