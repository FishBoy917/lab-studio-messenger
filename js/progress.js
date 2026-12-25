/* =====================================================================
   📋 progress.js — 관제실 「진행현황」 탭 — 쇼핑 2채널 9구간 진행 막대 (2026-12-25 · PH)
   - 대상: 쇼핑 2채널(comma·commafinds)만. RPC 가 쇼핑 2채널만 돌려주고, 화면에서도 한 번 더 걸러
     비쇼핑 4채널은 조회·표시하지 않는다.
   - 데이터: RPC get_pipeline_progress 1회 호출 — 최근 mp4_reviews 24건(폐기 제외) + pipeline_tracking(단계별 기록)을
     꼭 필요한 필드만 받아 온다(meta 전체를 내려받지 않는다).
   - 일자 기준 필터 3단: 오늘(기본) · 최근 3일 · 최근 24건 — KST 하루 경계 기준.
     '오늘 활동' = 생성·승인·업로드·공개·고정댓글·캐비넷 출고·단계 기록 시각 중 하나라도 오늘(KST 00:00~23:59)인 항목
     (어제 만든 영상이 오늘 올라온 경우도 들어온다).
   - 2단 구조: 위 = 상품 이름(+채널·날짜·완료 n/9) · 아래 = 가로 1줄 9구간 연결 막대
     (① 소싱 → ② 입/출고 → ③ MP4 생성·검수 → ④ 제휴 링크 → ⑤ 유튜브 업로드 → ⑥ 공개 → ⑦ 홍보 → ⑧ 자체 허브 → ⑨ 인포크).
   - 막대 색 5종: 완료(초록) / 진행 중(파랑) / 막힘(빨강) / 수동(노랑 점선) / 대기(회색 빈 막대) — 구간을 누르면 그 자리 아래에 근거·사유를 펼친다.
   - 실시간: Supabase Realtime(pipeline_tracking · mp4_reviews) → 바뀌면 다시 읽어 화면을 갱신.
            폴백으로 탭이 보일 때만 30초 주기 조회하고, 백그라운드 탭(document.hidden)은 조회하지 않는다.
   연결: js/tabs.js(setTab('progress')→renderProgress) · index.html(#tab-progress) · sql/2026-12-25_1145_pipeline_progress_shop_only.sql
   ===================================================================== */
import { $, supabase } from './core.js';

const LIMIT = 24;              // 최근 24건(폐기 제외) — RPC 가 1~60 사이로 제한한다
const POLL_MS = 30000;         // 폴백 주기 조회 — 탭이 보이고 화면이 앞일 때만
const DEBOUNCE_MS = 700;       // 실시간 변경이 몰릴 때 묶음
const MIN_GAP_MS = 5000;       // 자동 조회 최소 간격 — 같은 내용 반복 조회 방지
const DAY_MS = 24 * 3600 * 1000;      // 하루(ms) — 일자 기준 필터 계산용
const KST_OFF_MS = 9 * 3600 * 1000;   // KST(UTC+9) 고정 오프셋

const CHANNEL_NAMES = {
  comma: '쉼표의자리', commafinds: '쉼표 직구템', lighthouse: '등대지기',
  vector: '벡터 라이더 랩', gakkeum: '오늘의 한 장', nyunkkambbak: '눈깜빡'
};
const SHOP_CHANNELS = new Set(['comma', 'commafinds']);
const PLATFORM_NAMES = { threads: '스레드', instagram: '인스타그램', youtube: '유튜브' };

// 9단계 — shopOnly 는 쇼핑 2채널에만 있는 단계(비쇼핑은 건너뜀)
const STEP_DEFS = [
  { key: 'sourcing',  n: 1, label: '소싱',          short: '소싱',   shopOnly: false },
  { key: 'inout',     n: 2, label: '입/출고',       short: '입출고', shopOnly: false },
  { key: 'mp4',       n: 3, label: 'MP4 생성·검수', short: 'MP4',    shopOnly: false },
  { key: 'affiliate', n: 4, label: '제휴 링크',     short: '제휴',   shopOnly: true },
  { key: 'upload',    n: 5, label: '유튜브 업로드', short: '업로드', shopOnly: false },
  { key: 'publish',   n: 6, label: '공개',          short: '공개',   shopOnly: false },
  { key: 'promo',     n: 7, label: '홍보',          short: '홍보',   shopOnly: false },
  { key: 'hub',       n: 8, label: '자체 허브',     short: '허브',   shopOnly: true },
  { key: 'inpock',    n: 9, label: '인포크',        short: '인포크', shopOnly: true }
];
const STATE_LABEL = { done: '완료', doing: '진행 중', wait: '대기', blocked: '막힘', manual: '수동' };
const STATE_ICON = { done: '✓', doing: '⏳', wait: '·', blocked: '⛔', manual: '✋' };

// 상태 필터 4종 — 쇼핑 2채널만 보여 주므로 채널을 나누는 칩은 없다
const FILTERS = [
  { key: 'all',     label: '전체' },
  { key: 'doing',   label: '⏳ 진행 중' },
  { key: 'blocked', label: '⛔ 막힘' },
  { key: 'done',    label: '✅ 완료' }
];

// 일자 기준 필터 3단 — 오늘(기본) · 최근 3일(오늘·어제·그제) · 최근 24건(거르지 않음)
const DATE_FILTERS = [
  { key: 'today', label: '오늘' },
  { key: 'd3',    label: '최근 3일' },
  { key: 'r24',   label: '최근 24건' }
];

// SNS 게시 기록의 결정 코드 → 쉬운 말 (내부 코드를 화면에 그대로 쓰지 않는다)
const SNS_DECISION_KO = {
  approve: '게시 승인', approved: '게시 승인', hold: '보류', reject: '반려', rejected: '반려',
  skipped_duplicate: '중복이라 건너뜀', skipped_ai_review: 'AI 검수에서 건너뜀',
  skipped_no_audio: '소리 없음이라 건너뜀', skipped_url: '링크가 없어 건너뜀'
};

const pg = {
  ready: false,
  items: [],
  generatedAt: '',
  filter: 'all',
  dateFilter: 'today',   // 일자 기준 필터 — 'today'(기본) · 'd3' · 'r24'
  open: null,            // { id, key } — 펼쳐 둔 단계 상세
  loaded: false,
  loading: false,
  again: false,
  dirty: false,
  lastLoad: 0,
  timer: null,
  chan: null,
  live: 'off',           // off 연결 중 · on 실시간 연결 · poll 자동 갱신만
  error: ''
};

/* ---------- 유틸 ---------- */
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function p2(n) { return String(n).padStart(2, '0'); }
function kstParts(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  if (isNaN(d.getTime())) return null;
  const t = new Date(d.getTime() + 9 * 3600 * 1000);   // KST(UTC+9) 고정 표기
  return { m: t.getUTCMonth() + 1, d: t.getUTCDate(), hh: t.getUTCHours(), mm: t.getUTCMinutes() };
}
function fmtTs(iso) { const p = kstParts(iso); return p ? (p2(p.m) + '-' + p2(p.d) + ' ' + p2(p.hh) + ':' + p2(p.mm)) : '-'; }
function hm(iso) { const p = kstParts(iso); return p ? (p2(p.hh) + ':' + p2(p.mm)) : ''; }
function trRows(it, stage) { return ((it && it.tracking) || []).filter((t) => t && t.stage === stage); }
function trOne(it, stage) { return trRows(it, stage)[0] || null; }

/* ---------- 일자 기준 필터 (KST 하루 경계) ---------- */
// 그 시각이 속한 KST 날짜의 00:00(UTC ms)
export function kstDayStartMs(ms) {
  return Math.floor((ms + KST_OFF_MS) / DAY_MS) * DAY_MS - KST_OFF_MS;
}

// 항목이 '진행된' 시각 — 생성·승인·업로드·공개·고정댓글·캐비넷 출고 + 단계 기록(파이프라인 추적) 시각
export function activityTimes(it) {
  const out = [];
  const add = (v) => {
    if (v == null || v === '') return;
    const t = (typeof v === 'number') ? v : Date.parse(String(v));
    if (!isNaN(t)) out.push(t);
  };
  if (!it) return out;
  add(it.created_at); add(it.reviewed_at); add(it.uploaded_at);
  add(it.publish_at); add(it.pinned_at); add(it.pinned_due_at); add(it.cab_used_at);
  for (const tr of (it.tracking || [])) { if (tr) { add(tr.at); add(tr.due); } }
  return out;
}

// 오늘(KST 00:00~23:59) · 최근 3일(오늘·어제·그제) · 최근 24건(거르지 않음)
export function passesDate(it, key, nowMs) {
  if (key === 'r24') return true;
  const times = activityTimes(it);
  if (!times.length) return false;
  const day0 = kstDayStartMs(nowMs);
  const from = key === 'today' ? day0 : day0 - 2 * DAY_MS;
  const to = day0 + DAY_MS;
  return times.some((t) => t >= from && t < to);
}

function snsDecisionKo(txt) {
  const k = String(txt || '').trim();
  if (!k) return '미게시';
  if (SNS_DECISION_KO[k]) return SNS_DECISION_KO[k];
  if (k.indexOf('skipped') === 0) return '건너뜀';
  return '게시 전';
}

/* ---------- 단계별 판정 (item → { state, note, when, url }) ---------- */
function stepSourcing(it) {
  if (SHOP_CHANNELS.has(it.channel)) {
    if (it.cabinet) return { state: 'done', note: '뮤즈가 캐비넷에 올린 상품이에요' };
    return { state: 'wait', note: '캐비넷 상품 기록이 없어요' };
  }
  return { state: 'done', note: it.topic ? ('소재: ' + it.topic) : '소재를 정했어요' };
}

function stepInout(it) {
  if (SHOP_CHANNELS.has(it.channel)) {
    if (!it.cabinet) return { state: 'wait', note: '캐비넷 상품이 아니에요' };
    if (it.cab_used_at) return { state: 'done', when: it.cab_used_at, note: '캐비넷에서 출고됐어요' };
    return { state: 'done', note: '출고 시각은 기록되지 않았어요' };
  }
  if (it.has_script) return { state: 'done', note: '소재·대본을 준비해 제작에 넘겼어요' };
  return { state: 'wait', note: '대본 준비 기록이 없어요' };
}

function stepMp4(it) {
  if (it.mark_overall === 'fail') {
    return { state: 'blocked', when: it.created_at, note: it.mark_summary ? ('마크 검수 불합격 — ' + it.mark_summary) : '마크 검수 불합격' };
  }
  const rev = Number(it.revision_round) > 0 ? ('수정 ' + Number(it.revision_round) + '차') : '';
  const st = String(it.status || '');
  if (st === 'pending') return { state: 'doing', when: it.created_at, note: it.mark_overall === 'pass' ? '마크 1차 검수 통과 · 대표님 승인 대기' : '대표님 승인 대기' };
  if (st === 'approved') return { state: 'done', when: it.reviewed_at, note: '대표님 승인 완료' + (rev ? ' · ' + rev : '') };
  if (st === 'hold') return { state: 'doing', when: it.created_at, note: '보류 — 대표님 확인을 기다려요' };
  if (st === 'revision') return { state: 'doing', when: it.reviewed_at, note: '수정 요청 — 다시 만드는 중' + (rev ? ' (' + rev + ')' : '') };
  if (st === 'discarded') return { state: 'blocked', when: it.created_at, note: '폐기된 영상이에요' };
  return { state: 'wait', note: '' };
}

function stepAffiliate(it) {
  const r = trOne(it, 'affiliate_link');
  if (r && r.ok) return { state: 'done', when: r.at, url: r.url, note: '제휴 링크가 발급됐어요' };
  if (it.status !== 'approved') return { state: 'wait', note: '대표님 승인 뒤 업로드 직전에 발급해요' };
  if (it.upload_status === 'uploaded') return { state: 'blocked', note: '제휴 링크 없이 올라갔어요' + (r && r.note ? ' — ' + r.note : '') };
  if (it.channel === 'comma') return { state: 'manual', note: '쿠팡 링크는 직접 발급해 넣어요' };
  return { state: 'doing', note: '업로드 직전에 자동으로 발급해요' };
}

function stepUpload(it) {
  if (it.upload_status === 'uploaded' && it.upload_video_id) {
    return { state: 'done', when: it.uploaded_at, url: it.upload_url, note: '유튜브에 올라갔어요' };
  }
  const r = trOne(it, 'youtube_upload');
  if (r && r.ok) return { state: 'done', when: r.at, url: r.url, note: '유튜브에 올라갔어요' };
  if (it.upload_status === 'failed') {
    const why = it.upload_error || (r && r.note) || '';
    return { state: 'blocked', note: '유튜브 업로드 실패' + (why ? ' — ' + why : '') };
  }
  if (it.upload_status === 'skipped') {
    return { state: 'blocked', note: '업로드가 건너뛰어졌어요' + (it.upload_error ? ' — ' + it.upload_error : '') };
  }
  if (it.status === 'approved') return { state: 'doing', note: '업로드 대기 — 승인은 끝났어요' };
  return { state: 'wait', note: '대표님 승인 뒤에 올라가요' };
}

function stepPublish(it, nowMs) {
  if (SHOP_CHANNELS.has(it.channel)) {
    const r = trOne(it, 'schedule_publish');
    if (r && r.ok) {
      const t = Date.parse(r.at || '');
      if (!isNaN(t) && t <= nowMs) return { state: 'done', when: r.at, url: r.url || it.upload_url, note: '공개됐어요' };
      if (!isNaN(t)) return { state: 'doing', when: r.at, url: r.url || it.upload_url, note: '공개 예정 ' + hm(r.at) };
      return { state: 'doing', url: r.url || it.upload_url, note: '공개를 준비하고 있어요' };
    }
    if (it.upload_status === 'uploaded') return { state: 'wait', note: (r && r.note) ? r.note : '공개 시각이 기록되지 않았어요' };
    return { state: 'wait', note: '업로드 뒤에 공개 시각이 잡혀요' };
  }
  // 비쇼핑 4채널 — mp4_reviews 의 예약 공개 시각(publish_at)으로 판정한다
  if (it.upload_status !== 'uploaded') return { state: 'wait', note: '업로드 뒤에 공개 시각이 잡혀요' };
  const t = Date.parse(it.publish_at || '');
  if (!it.publish_at || isNaN(t)) return { state: 'wait', note: '공개 시각이 기록되지 않았어요' };
  if (t <= nowMs) return { state: 'done', when: it.publish_at, url: it.upload_url, note: '공개됐어요' };
  return { state: 'doing', when: it.publish_at, url: it.upload_url, note: '공개 예정 ' + hm(it.publish_at) };
}

function pinFromTracking(pin) {
  if (!pin) return { state: 'wait', note: '고정댓글 기록이 없어요' };
  if (pin.ok) return { state: 'done', when: pin.at, url: pin.url, note: '고정댓글이 달렸어요' };
  const st = String(pin.status || '');
  if (st === 'waiting') return { state: 'doing', when: pin.due, note: '고정댓글 대기' + (pin.due ? ' · ' + hm(pin.due) : '') };
  if (st === 'failed' || st === 'blocked') return { state: 'blocked', note: '고정댓글 실패' + (pin.error ? ' — ' + pin.error : '') };
  return { state: 'wait', note: '고정댓글 미등록' };
}

function snsRowRes(r) {
  if (r.ok) return { state: 'done', note: '게시 완료', when: r.at, url: r.url };
  const st = String(r.status || '');
  if (st === 'pending') return { state: 'doing', note: '승인 대기' };
  if (st === 'approved') return { state: 'doing', note: '게시 대기' };
  if (st === 'hold') return { state: 'doing', note: '보류' };
  if (st === 'failed' || st === 'blocked') return { state: 'blocked', note: '게시 실패' + (r.error ? ' — ' + r.error : '') };
  return { state: 'wait', note: snsDecisionKo(r.note || st) };
}

function snsAgg(rows) {
  const real = rows.filter((r) => r.platform);
  if (!real.length) return { state: 'wait', note: '게시 기록이 없어요' };
  const rs = real.map((r) => ({ r, res: snsRowRes(r) }));
  const bad = rs.find((x) => x.res.state === 'blocked');
  if (bad) return { state: 'blocked', note: bad.res.note };
  const doneN = rs.filter((x) => x.res.state === 'done').length;
  if (doneN === real.length) return { state: 'done', when: rs[0].res.when, url: rs[0].res.url, note: real.length + '곳 게시 완료' };
  if (doneN > 0) return { state: 'doing', note: doneN + '/' + real.length + '곳 게시' };
  const doing = rs.find((x) => x.res.state === 'doing');
  if (doing) return { state: 'doing', note: doing.res.note };
  return { state: 'wait', note: rs[0].res.note };
}

function stepPromoDirect(it) {
  const ps = String(it.pinned_status || '');
  if (ps === 'posted' && it.comment_id) {
    return { state: 'done', when: it.pinned_at, url: it.upload_url, note: '고정댓글이 달렸어요' + (it.pinned_at ? ' (' + hm(it.pinned_at) + ')' : '') };
  }
  if (ps === 'failed' || ps === 'blocked') return { state: 'blocked', note: '고정댓글 실패' + (it.pinned_error ? ' — ' + it.pinned_error : '') };
  if (ps === 'waiting' || it.pinned_pending) return { state: 'doing', when: it.pinned_due_at, note: '고정댓글 대기' + (it.pinned_due_at ? ' · ' + hm(it.pinned_due_at) : '') };
  if (it.upload_status === 'uploaded') return { state: 'wait', note: '고정댓글 미등록' };
  return { state: 'wait', note: '업로드·공개 뒤에 홍보해요' };
}

function stepPromo(it) {
  if (!SHOP_CHANNELS.has(it.channel)) return stepPromoDirect(it);
  const pinRes = pinFromTracking(trOne(it, 'pinned_comment'));
  const snsRes = snsAgg(trRows(it, 'sns'));
  if (pinRes.state === 'blocked') return { state: 'blocked', note: pinRes.note };
  if (snsRes.state === 'blocked') return { state: 'blocked', note: snsRes.note };
  if (pinRes.state === 'done' && snsRes.state === 'done') {
    return { state: 'done', when: pinRes.when || snsRes.when, url: pinRes.url || snsRes.url, note: '고정댓글 ✓ · SNS ' + snsRes.note };
  }
  const started = ['done', 'doing'].indexOf(pinRes.state) >= 0 || ['done', 'doing'].indexOf(snsRes.state) >= 0;
  if (started) {
    return {
      state: 'doing', when: pinRes.when || snsRes.when, url: pinRes.url || snsRes.url,
      note: '고정댓글: ' + (pinRes.state === 'done' ? '달림 ✓' : pinRes.note) + ' · SNS: ' + snsRes.note
    };
  }
  if (it.upload_status !== 'uploaded') return { state: 'wait', note: '업로드·공개 뒤에 홍보해요' };
  return { state: 'wait', note: '고정댓글: ' + pinRes.note + ' · SNS: ' + snsRes.note };
}

function stepHub(it) {
  const r = trOne(it, 'hub_register');
  if (r && r.ok) return { state: 'done', when: r.at, url: r.url, note: '자체 허브에 올라갔어요' };
  if (it.upload_status !== 'uploaded') return { state: 'wait', note: '업로드하면 자체 허브에 자동 등록돼요' };
  return { state: 'blocked', note: '자체 허브에 아직 없어요' + (r && r.note ? ' — ' + r.note : '') };
}

function stepInpock(it) {
  const r = trOne(it, 'inpock');
  if (r && r.ok) return { state: 'done', when: r.at, url: r.url, note: '인포크 페이지에 링크가 있어요' };
  if (it.upload_status !== 'uploaded') return { state: 'wait', note: '업로드 뒤에 인포크에 등록해요' };
  return { state: 'manual', note: '인포크 등록은 지금 직접 해요' };
}

// 홍보 상세 — 고정댓글 + SNS 플랫폼별
function promoSubs(it) {
  const subs = [];
  if (SHOP_CHANNELS.has(it.channel)) {
    const p = pinFromTracking(trOne(it, 'pinned_comment'));
    subs.push({ label: '고정댓글', state: p.state, note: p.note, when: p.when || '', url: p.url || '' });
    const sns = trRows(it, 'sns').filter((r) => r.platform);
    if (!sns.length) subs.push({ label: 'SNS', state: 'wait', note: '게시 기록이 없어요', when: '', url: '' });
    for (const r of sns) {
      const res = snsRowRes(r);
      subs.push({ label: 'SNS · ' + (PLATFORM_NAMES[r.platform] || r.platform), state: res.state, note: res.note, when: res.when || '', url: res.url || '' });
    }
    return subs;
  }
  const p = stepPromoDirect(it);
  subs.push({ label: '고정댓글', state: p.state, note: p.note, when: p.when || '', url: p.url || '' });
  return subs;
}

// 콘텐츠 1건 → 단계 목록 [{ def, res, subs? }] — 테스트용으로도 내보낸다
export function computeSteps(it, nowMs) {
  const shop = SHOP_CHANNELS.has(it.channel);
  const res = {
    sourcing: stepSourcing(it),
    inout: stepInout(it),
    mp4: stepMp4(it),
    affiliate: stepAffiliate(it),
    upload: stepUpload(it),
    publish: stepPublish(it, nowMs),
    promo: stepPromo(it),
    hub: stepHub(it),
    inpock: stepInpock(it)
  };
  return STEP_DEFS.filter((d) => !d.shopOnly || shop).map((d) => {
    const out = { def: d, res: res[d.key] };
    if (d.key === 'promo') out.subs = promoSubs(it);
    return out;
  });
}

function classify(steps) {
  const blocked = steps.filter((s) => s.res.state === 'blocked').length;
  const doing = steps.filter((s) => s.res.state === 'doing').length;
  const manual = steps.filter((s) => s.res.state === 'manual').length;
  const allDone = steps.every((s) => s.res.state === 'done');
  let overall = 'wait';
  if (blocked) overall = 'blocked';
  else if (allDone) overall = 'done';
  else if (doing || manual) overall = 'doing';
  return { blocked, doing, manual, allDone, overall };
}

/* ---------- 그리기 ---------- */
function whenLine(it) {
  const bits = ['🕒 ' + fmtTs(it.created_at) + ' 생성'];
  if (it.reviewed_at) bits.push('승인 ' + fmtTs(it.reviewed_at));
  if (it.uploaded_at) bits.push('업로드 ' + fmtTs(it.uploaded_at));
  if (Number(it.revision_round) > 0) bits.push('수정 ' + Number(it.revision_round) + '차');
  if (it.format === 'longform') bits.push('롱폼');
  return bits.join(' · ');
}

function detailHtml(st) {
  const r = st.res;
  const parts = [];
  parts.push('<div class="pg-dt-head"><b>' + st.def.n + ' · ' + esc(st.def.label) + '</b>'
    + '<span class="pg-stt st-' + esc(r.state) + '">' + STATE_ICON[r.state] + ' ' + STATE_LABEL[r.state] + '</span></div>');
  if (r.note) parts.push('<p class="pg-dt-note">' + esc(r.note) + '</p>');
  if (r.when) parts.push('<span class="pg-dt-when">🕒 ' + esc(fmtTs(r.when)) + '</span>');
  if (r.url) parts.push('<a class="pg-dt-link" href="' + esc(r.url) + '" target="_blank" rel="noopener">근거 열기 ↗</a>');
  if (st.subs && st.subs.length) {
    parts.push('<ul class="pg-dt-sub">' + st.subs.map((s) => (
      '<li><span class="pg-stt st-' + esc(s.state) + '">' + STATE_ICON[s.state] + ' ' + STATE_LABEL[s.state] + '</span>'
      + ' <b>' + esc(s.label) + '</b> — ' + esc(s.note || '')
      + (s.when ? ' <em>(' + esc(fmtTs(s.when)) + ')</em>' : '')
      + (s.url ? ' <a class="pg-dt-link" href="' + esc(s.url) + '" target="_blank" rel="noopener">열기 ↗</a>' : '')
      + '</li>'
    )).join('') + '</ul>');
  }
  return parts.join('');
}

// 9구간 연결 막대의 구간 1개 — 막대(색) + 짧은 단계명. 누르면 아래 상세가 펼쳐진다.
function segHtml(s, openKey) {
  const st = s.res.state;
  const on = openKey === s.def.key;
  const tip = s.def.n + ' ' + s.def.label + ' — ' + STATE_LABEL[st] + (s.res.note ? ': ' + s.res.note : '');
  return '<button type="button" class="pg-seg st-' + esc(st) + (on ? ' open' : '') + '" data-pg-step="' + esc(s.def.key) + '"'
    + ' aria-expanded="' + (on ? 'true' : 'false') + '" aria-label="' + esc(tip) + '" title="' + esc(tip) + '">'
    + '<span class="pg-seg-bar" aria-hidden="true"><i class="pg-seg-ic">' + STATE_ICON[st] + '</i></span>'
    + '<span class="pg-seg-lb" aria-hidden="true">' + esc(s.def.short || s.def.label) + '</span></button>';
}

function cardHtml(row) {
  const it = row.it, steps = row.steps, sum = row.sum;
  const openKey = (pg.open && pg.open.id === it.id) ? pg.open.key : '';
  const segs = steps.map((s) => segHtml(s, openKey)).join('');
  const openStep = openKey ? steps.find((s) => s.def.key === openKey) : null;
  const detail = openStep ? '<div class="pg-detail">' + detailHtml(openStep) + '</div>' : '';
  const flag = sum.blocked
    ? '<span class="pg-flag st-blocked">⛔ 막힘 ' + sum.blocked + '</span>'
    : (sum.allDone ? '<span class="pg-flag st-done">✅ 완료</span>' : '<span class="pg-flag st-doing">⏳ 진행 중</span>');
  const prog = '<span class="pg-prog" title="' + steps.length + '단계 중 완료 ' + row.doneN + '개">' + row.doneN + '/' + steps.length + '</span>';
  return '<article class="pg-card" data-pg-id="' + esc(it.id) + '">'
    + '<div class="pg-head"><span class="pg-ch">' + esc(CHANNEL_NAMES[it.channel] || it.channel) + '</span>'
    + '<h3 class="pg-title">' + esc(it.title || '') + '</h3>' + prog + flag + '</div>'
    + '<div class="pg-when">' + esc(whenLine(it)) + '</div>'
    + '<div class="pg-steps" role="group" aria-label="' + steps.length + '단계 진행 막대">' + segs + '</div>'
    + detail + '</article>';
}

function passesFilter(row) {
  const k = pg.filter, sum = row.sum;
  if (k === 'blocked') return sum.blocked > 0;
  if (k === 'done') return sum.allDone;
  if (k === 'doing') return sum.overall === 'doing';
  return true;
}

function countFor(rows, key) {
  if (key === 'all') return rows.length;
  if (key === 'blocked') return rows.filter((x) => x.sum.blocked > 0).length;
  if (key === 'done') return rows.filter((x) => x.sum.allDone).length;
  if (key === 'doing') return rows.filter((x) => x.sum.overall === 'doing').length;
  return 0;
}

// 일자 기준 단추의 숫자 — 그 기간에 활동한 쇼핑 콘텐츠 수(최근 24건은 거르지 않은 전체)
function dateCount(all, key, nowMs) {
  if (key === 'r24') return all.length;
  return all.filter((row) => passesDate(row.it, key, nowMs)).length;
}

function paintDate(all, nowMs) {
  const box = $('pg-date');
  if (!box) return;
  box.innerHTML = '<span class="pg-date-label">일자 기준</span>' + DATE_FILTERS.map((f) => (
    '<button type="button" class="pg-chip pg-date-btn' + (pg.dateFilter === f.key ? ' on' : '') + '" data-pg-date="' + esc(f.key) + '" aria-pressed="' + (pg.dateFilter === f.key ? 'true' : 'false') + '">'
    + esc(f.label) + ' <b>' + dateCount(all, f.key, nowMs) + '</b></button>'
  )).join('');
}

// 상태 필터 칩(숫자는 지금 일자 기준에 걸린 콘텐츠 안에서 센다)
function paintSummary(rows) {
  const box = $('pg-summary');
  if (!box) return;
  box.innerHTML = FILTERS.map((f) => (
    '<button type="button" class="pg-chip' + (pg.filter === f.key ? ' on' : '') + '" data-pg-filter="' + esc(f.key) + '" aria-pressed="' + (pg.filter === f.key ? 'true' : 'false') + '">'
    + esc(f.label) + ' <b>' + countFor(rows, f.key) + '</b></button>'
  )).join('');
}

function paintList(rows, allCount) {
  const box = $('pg-list');
  if (!box) return;
  const shown = rows.filter(passesFilter);
  if (!shown.length) {
    let msg = '이 조건에 맞는 콘텐츠가 없어요.';
    if (!allCount) msg = '진행현황에 표시할 콘텐츠가 없어요.';
    else if (!rows.length && pg.dateFilter === 'today') msg = '오늘 활동한 쇼핑 콘텐츠가 없어요. 「최근 3일」이나 「최근 24건」을 눌러 더 볼 수 있어요.';
    else if (!rows.length) msg = '최근 3일 동안 활동한 쇼핑 콘텐츠가 없어요. 「최근 24건」을 눌러 더 볼 수 있어요.';
    box.innerHTML = '<div class="pg-empty">' + msg + '</div>';
    return;
  }
  box.innerHTML = shown.map(cardHtml).join('');
}

function paint() {
  const nowMs = Date.now();
  // 쇼핑 2채널(comma·commafinds)만 — 비쇼핑 4채널은 조회·표시하지 않는다(RPC 도 쇼핑만 돌려준다 · 방어 한 겹)
  const all = (pg.items || []).filter((it) => it && SHOP_CHANNELS.has(it.channel)).map((it) => {
    const steps = computeSteps(it, nowMs);
    const doneN = steps.filter((s) => s.res.state === 'done').length;
    return { it, steps, sum: classify(steps), doneN };
  });
  const inDate = all.filter((row) => passesDate(row.it, pg.dateFilter, nowMs));
  paintDate(all, nowMs);
  paintSummary(inDate);
  paintList(inDate, all.length);
  const meta = $('pg-meta');
  if (meta) {
    const t = pg.generatedAt ? fmtTs(pg.generatedAt) : fmtTs(new Date().toISOString());
    const cnt = (pg.dateFilter === 'r24') ? (all.length + '건') : (inDate.length + '건 (쇼핑 전체 ' + all.length + '건)');
    meta.textContent = (pg.error ? '갱신 실패 — 이전 내용 · ' : '') + cnt + ' · ' + t + ' 갱신';
  }
  const badge = $('tab-progress-badge');
  if (badge) {
    const b = all.filter((x) => x.sum.blocked > 0).length;   // 배지 ⛔N 은 일자 필터와 무관하게 쇼핑 전체 기준
    badge.textContent = b ? (' ⛔' + b) : '';
    badge.title = '진행현황 탭을 열 때 갱신 · 마지막 조회 기준 — 막힘이 있는 쇼핑 콘텐츠 ' + b + '건';
  }
}

function paintError() {
  const box = $('pg-list');
  if (box) box.innerHTML = '<div class="pg-empty">진행현황을 불러오지 못했어요. 잠시 뒤 새로고침해 주세요.</div>';
  const meta = $('pg-meta');
  if (meta) meta.textContent = '불러오기 실패';
}

function paintLive() {
  const el = $('pg-live');
  if (!el) return;
  if (pg.error && !pg.loaded) { el.textContent = '🔴 불러오기 실패'; el.className = 'pg-live err'; }
  else if (pg.live === 'on') { el.textContent = '🟢 실시간 연결'; el.className = 'pg-live on'; }
  else if (pg.live === 'poll') { el.textContent = '🟡 30초 자동 갱신'; el.className = 'pg-live poll'; }
  else { el.textContent = '연결 중…'; el.className = 'pg-live'; }
}

/* ---------- 데이터 ---------- */
function paneVisible() {
  const p = $('tab-progress');
  return !!(p && !p.classList.contains('hidden'));
}

export async function loadProgress(silent = false) {
  if (!paneVisible()) return;
  if (document.hidden) { pg.dirty = true; return; }     // 백그라운드 탭은 조회하지 않는다
  if (pg.loading) { pg.again = true; return; }
  pg.loading = true;
  try {
    const { data, error } = await supabase.rpc('get_pipeline_progress', { p_limit: LIMIT });
    if (error) throw error;
    const payload = (data && typeof data === 'object') ? data : {};
    pg.items = Array.isArray(payload.items) ? payload.items.filter((it) => it && SHOP_CHANNELS.has(it.channel)) : [];
    pg.generatedAt = payload.generated_at || '';
    pg.error = '';
    pg.loaded = true;
    pg.dirty = false;
    pg.lastLoad = Date.now();
    paint();
  } catch (err) {
    pg.error = String((err && err.message) || err || '오류');
    if (!pg.loaded) paintError();
    paintLive();
    if (!silent) console.warn('progress load failed', err);
  } finally {
    pg.loading = false;
    if (pg.again) { pg.again = false; scheduleLoad(0); }
  }
}

function scheduleLoad(delay) {
  clearTimeout(pg.timer);
  pg.timer = setTimeout(() => {
    const gap = Date.now() - pg.lastLoad;
    if (gap < MIN_GAP_MS) { scheduleLoad(MIN_GAP_MS - gap); return; }
    loadProgress(true);
  }, Math.max(0, Number(delay) || 0));
}

function onDbChange() {
  if (!paneVisible() || document.hidden) { pg.dirty = true; return; }   // 안 보일 때는 바뀐 사실만 기록
  scheduleLoad(DEBOUNCE_MS);
}

function ensureLive() {
  if (pg.chan) return;
  try {
    pg.chan = supabase.channel('progress-tab')
      .on('postgres_changes', { event: '*', schema: 'public', table: 'pipeline_tracking' }, onDbChange)
      .on('postgres_changes', { event: '*', schema: 'public', table: 'mp4_reviews' }, onDbChange)
      .subscribe((status) => {
        if (status === 'SUBSCRIBED') pg.live = 'on';
        else if (status === 'CHANNEL_ERROR' || status === 'TIMED_OUT' || status === 'CLOSED') pg.live = 'poll';
        paintLive();
      });
  } catch (err) {
    pg.live = 'poll';
    console.warn('progress realtime failed', err);
  }
}

/* ---------- 초기화 · 진입 ---------- */
function initProgress() {
  if (pg.ready) return;
  pg.ready = true;
  const list = $('pg-list');
  if (list) {
    list.addEventListener('click', (e) => {
      const btn = e.target.closest ? e.target.closest('[data-pg-step]') : null;
      if (!btn) return;
      const card = btn.closest('[data-pg-id]');
      if (!card) return;
      const id = card.dataset.pgId, key = btn.dataset.pgStep;
      pg.open = (pg.open && pg.open.id === id && pg.open.key === key) ? null : { id, key };
      paint();
    });
  }
  const sum = $('pg-summary');
  if (sum) {
    sum.addEventListener('click', (e) => {
      const btn = e.target.closest ? e.target.closest('[data-pg-filter]') : null;
      if (!btn) return;
      const k = btn.dataset.pgFilter;
      if (!k || k === pg.filter) return;    // 같은 칩을 다시 누르면 다시 그리지 않는다
      pg.filter = k;
      paint();
    });
  }
  const dateBox = $('pg-date');
  if (dateBox) {
    dateBox.addEventListener('click', (e) => {
      const btn = e.target.closest ? e.target.closest('[data-pg-date]') : null;
      if (!btn) return;
      const k = btn.dataset.pgDate;
      if (!k || k === pg.dateFilter) return;    // 같은 단추를 다시 누르면 다시 그리지 않는다
      pg.dateFilter = k;
      paint();
    });
  }
  const ref = $('pg-refresh');
  if (ref) ref.addEventListener('click', () => { pg.lastLoad = 0; loadProgress(); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    if (paneVisible() && (pg.dirty || Date.now() - pg.lastLoad >= POLL_MS)) { pg.dirty = false; loadProgress(true); }
  });
  // 폴백 주기 조회 — 탭이 보이고 화면이 앞일 때만(백그라운드 탭 0회)
  setInterval(() => {
    if (!paneVisible() || document.hidden) return;
    loadProgress(true);
  }, POLL_MS);
}

export function renderProgress() {
  initProgress();
  ensureLive();
  paintLive();
  if (!pg.loaded) {
    const box = $('pg-list');
    if (box && !pg.loading) box.innerHTML = '<div class="pg-empty">불러오는 중…</div>';
    loadProgress();
    return;
  }
  paint();
  if (Date.now() - pg.lastLoad >= MIN_GAP_MS) loadProgress(true);
}

// 로그아웃 — 구독을 끊고 읽은 목록을 비운다(auth.js setSignedIn(false) 에서 호출)
export function stopProgress() {
  if (pg.chan) {
    try { supabase.removeChannel(pg.chan); } catch (err) { /* 이미 끊겼으면 그대로 */ }
    pg.chan = null;
  }
  pg.live = 'off';
  pg.loaded = false;
  pg.loading = false;
  pg.dirty = false;
  pg.items = [];
  pg.open = null;
  pg.dateFilter = 'today';
  paintLive();
}

window.pipelineProgress = { render: renderProgress, reload: () => { pg.lastLoad = 0; return loadProgress(); }, stop: stopProgress, state: pg };
