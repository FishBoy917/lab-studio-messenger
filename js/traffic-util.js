/* =====================================================================
   traffic-util.js — 📊 채널 트래픽 계산·평가·제휴 카운트 헬퍼
   연결: traffic.js(renderTraffic) · data.js(refreshAll→renderTraffic)
   ===================================================================== */
import { $, state } from './core.js';

/* ---------- 채널 트래픽 ---------- */
export const CHANNEL_COLORS = { gakkeum: "#16a34a", vector: "#2b5bd7", lighthouse: "#c2410c", comma: "#7c3aed", nyunkkambbak: "#0e7490", commafinds: "#be185d" };

// 영상 막대 색은 채널이 아니라 '조회수가 어디까지 갔나'로 읽는다. 위에서부터 먼저 맞는 구간을 쓴다.
export const VIEW_BANDS = [
  { key: "hit", min: 3000, from: "#dc2626", to: "#ef4444" }, // 폭발
  { key: "up", min: 1000, from: "#ea580c", to: "#f59e0b" }, // 상승
  { key: "good", min: 500, from: "#2563eb", to: "#60a5fa" }, // 좋음
  { key: "start", min: 0, from: "#94a3b8", to: "#cbd5e1" }, // 시작
];

export function viewBand(views) {
  const n = Number(views || 0);
  return VIEW_BANDS.find((b) => n >= b.min) || VIEW_BANDS[VIEW_BANDS.length - 1];
}

export function viewBandBg(views) {
  const band = viewBand(views);
  return `linear-gradient(90deg, ${band.from}, ${band.to})`;
}

// 스냅샷 시각을 KST 날짜·분으로 바꿔 '전일 같은 시간대'를 찾는 데 쓴다.
export function kstInfo(iso) {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return null;
  const k = new Date(t.getTime() + 9 * 3600 * 1000);
  return {
    key: k.toISOString().slice(0, 10),
    minutes: k.getUTCHours() * 60 + k.getUTCMinutes(),
    month: k.getUTCMonth() + 1,
    day: k.getUTCDate()
  };
}

export function kstLabel(iso) {
  const k = kstInfo(iso);
  if (!k) return "-";
  return `${k.month}/${k.day} ${String(Math.floor(k.minutes / 60)).padStart(2, "0")}:${String(k.minutes % 60).padStart(2, "0")}`;
}

export function hhmm(iso) {
  const k = kstInfo(iso);
  return k ? String(Math.floor(k.minutes / 60)).padStart(2, "0") + ":" + String(k.minutes % 60).padStart(2, "0") : "-";
}

// 영상 게시 경과일 — 기준일은 선택한 스냅샷의 KST 날짜(스냅샷이 없으면 KST 오늘).
// 예) 12/13 게시 · 12/14 기준 = D+1, 당일 게시 = D+0
export function kstTodayKey() {
  return new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

export function publishedAge(publishedAt, baseKey) {
  const pub = String(publishedAt || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(pub) || !baseKey) return null;
  const from = Date.parse(`${pub}T00:00:00Z`);
  const to = Date.parse(`${baseKey}T00:00:00Z`);
  if (Number.isNaN(from) || Number.isNaN(to)) return null;
  const days = Math.round((to - from) / 86400000);
  if (days < 0) return null;   // 기준일보다 나중에 올라간 영상이면 배지를 달지 않는다
  return { pub, days, label: `D+${days}` };
}

// 비교 기준 — 전일(어제) 같은 시간대(±3시간)에서 가장 가까운 스냅샷을 먼저 찾고,
// 없으면 같은 날 직전 스냅샷으로 대신한다(라벨에 '전일'/'직전'을 그대로 적어 오해가 없게).
export function pickBaseRow(rows, selected) {
  const cur = kstInfo(selected.captured_at);
  if (!cur) return null;
  const dayMs = 86400000;
  const prevKey = new Date(new Date(`${cur.key}T00:00:00Z`).getTime() - dayMs).toISOString().slice(0, 10);
  let prevDay = null;
  const sameDay = [];
  for (const row of rows) {
    if (row.id === selected.id) continue;
    const info = kstInfo(row.captured_at);
    if (!info) continue;
    if (info.key === prevKey && Math.abs(info.minutes - cur.minutes) <= 180) {
      if (!prevDay || Math.abs(info.minutes - cur.minutes) < Math.abs(prevDay.info.minutes - cur.minutes)) {
        prevDay = { row, info };
      }
    } else if (info.key === cur.key && info.minutes < cur.minutes) {
      sameDay.push({ row, info });
    }
  }
  if (prevDay) return { row: prevDay.row, label: `전일 ${hhmm(prevDay.row.captured_at)}` };
  if (sameDay.length) {
    sameDay.sort((a, b) => b.info.minutes - a.info.minutes);
    return { row: sameDay[0].row, label: `직전 ${hhmm(sameDay[0].row.captured_at)}` };
  }
  return null;
}

export function channelViews(payload) {
  const map = new Map();
  for (const ch of payload?.channels || []) {
    map.set(ch.key, (ch.videos || []).reduce((a, v) => a + Number(v.views || 0), 0));
  }
  return map;
}

export function viewsTotal(payload) {
  let sum = 0;
  for (const v of channelViews(payload).values()) sum += v;
  return sum;
}

/* 추적 영상 기준(쇼츠 3편 D+7 · 롱폼 2편 D+15)이 바뀌면서 스냅샷 사이에 영상이 빠질 수 있다.
   단순히 합계를 빼면 '조회가 줄었다'로 잘못 보이므로, 지금 추적 중인 영상이 얻은 조회수만 센다.
   = 같은 영상의 증가분 + 새 영상의 조회수 (기준 스냅샷에 채널이 없으면 null → '신규') */
export function gainedViews(ch, basePayload) {
  if (!basePayload) return null;
  const prevCh = (basePayload.channels || []).find((c) => c.key === ch.key);
  if (!prevCh) return null;
  const prev = new Map((prevCh.videos || []).map((v) => [v.id, num0(v.views)]));
  return (ch.videos || []).reduce((a, v) => a + num0(v.views) - (prev.has(v.id) ? prev.get(v.id) : 0), 0);
}

export function gainedTotal(payload, basePayload) {
  if (!basePayload) return null;
  let sum = 0;
  for (const ch of payload?.channels || []) {
    const g = gainedViews(ch, basePayload);
    if (g !== null) sum += g;
  }
  return sum;
}

export function num0(v) {
  return Number(v || 0);
}

// ▲ +123 / ▼ -12 / — 0 / 신규
export function deltaChip(diff, baseLabel, noneText = "신규") {
  const box = document.createElement("span");
  const kind = diff === null ? "new" : diff > 0 ? "up" : diff < 0 ? "down" : "flat";
  box.className = `delta ${kind}`;
  const mark = document.createElement("b");
  if (diff === null) mark.textContent = noneText;
  else if (diff > 0) mark.textContent = `▲ +${diff.toLocaleString("ko-KR")}`;
  else if (diff < 0) mark.textContent = `▼ ${diff.toLocaleString("ko-KR")}`;
  else mark.textContent = "— 0";
  box.append(mark);
  if (baseLabel) {
    const e = document.createElement("em");
    e.textContent = baseLabel;
    box.append(e);
  }
  return box;
}

/* ---------- 📊 채널 운영 평가 ----------
   스냅샷 payload.eval_summary 에 담긴 간결한 운영 평가(흐름·주의·진행)를 그대로 읽어 보여 준다.
   eval_summary 가 없는 옛 스냅샷은 숫자만으로 '상승·주의' 두 줄을 자동 생성한다. */
export const EVAL_KIND_LABEL = { up: "▲ 상승", warn: "⚠ 주의", next: "▶ 진행", info: "· 메모" };

export function evalKindOf(name) {
  const k = String(name ?? "").trim().toLowerCase();
  if (["up", "rise", "best", "good", "상승", "베스트"].includes(k)) return "up";
  if (["warn", "warning", "risk", "caution", "주의", "병목"].includes(k)) return "warn";
  if (["next", "action", "todo", "progress", "다음", "액션", "진행"].includes(k)) return "next";
  return "info";
}

// eval_summary 는 문자열 / 문자열 배열 / {up,warn,next} / {lines:[{kind,text}]} 모두 받는다.
export function readEvalSummary(payload) {
  const ev = payload?.eval_summary;
  const lines = [];
  const add = (kind, text) => {
    const t = String(text ?? "").replace(/\s+/g, " ").trim();
    if (t) lines.push({ kind: ["up", "warn", "next", "info"].includes(kind) ? kind : evalKindOf(kind), text: t });
  };
  const walk = (node, kind) => {
    if (node == null) return;
    if (typeof node === "string") { node.split(/\n+/).forEach((s) => add(kind || "info", s)); return; }
    if (Array.isArray(node)) { node.forEach((it) => walk(it, kind)); return; }
    if (typeof node === "object") {
      if (typeof node.text === "string") { add(node.kind || node.type || kind || "info", node.text); return; }
      for (const [k, v] of Object.entries(node)) {
        if (["when", "as_of", "auto"].includes(k)) continue;
        walk(v, k);
      }
    }
  };
  if (ev && typeof ev === "object" && !Array.isArray(ev)) walk(ev.lines ?? ev.items ?? ev, null);
  else walk(ev, null);
  // jsonb는 키 순서를 보존하지 않으므로 상승 → 주의 → 다음 순서를 여기서 고정한다.
  const order = { up: 0, warn: 1, next: 2, info: 3 };
  lines.sort((a, b) => order[a.kind] - order[b.kind]);
  return { lines: lines.slice(0, 3) };
}

// eval_summary 가 없을 때 — 숫자만으로 상승·주의 두 줄
export function autoEvalLines(channels, base, baseViews, payload) {
  const num = (v) => Number(v || 0);
  const out = [];
  if (channels.length) {
    const stat = channels.map((ch) => {
      const now = (ch.videos || []).reduce((a, v) => a + num(v.views), 0);
      const before = base && baseViews && baseViews.has(ch.key) ? baseViews.get(ch.key) : null;
      return { ch, now, diff: before === null ? null : now - before };
    });
    const ranked = stat.filter((r) => r.diff !== null);
    if (ranked.length) ranked.sort((a, b) => b.diff - a.diff);
    else stat.sort((a, b) => b.now - a.now);
    const top = (ranked.length ? ranked : stat)[0];
    if (top) {
      const move = top.diff === null ? "신규"
        : top.diff > 0 ? `▲+${top.diff.toLocaleString("ko-KR")}`
        : top.diff < 0 ? `▼${top.diff.toLocaleString("ko-KR")}` : "— 0";
      out.push({ kind: "up", text: `${top.ch.name} ${top.now.toLocaleString("ko-KR")}회(${move})` });
    }
  }
  const p = payload?.partners || {};
  const revenue = num(p.coupang?.revenue_krw) + num(p.aliexpress?.est_usd) * 1000;
  if (!revenue) out.push({ kind: "warn", text: "제휴 수익 0원 — 쿠팡 구매·알리 클릭 확인" });
  return out;
}

export function renderTrafficEval(snap, payload, channels, base, baseViews) {
  const box = $("tr-eval");
  const list = $("tr-eval-list");
  const whenEl = $("tr-eval-when");
  if (!box || !list) return;
  const manual = readEvalSummary(payload);
  const lines = manual.lines.length ? manual.lines : autoEvalLines(channels, base, baseViews, payload);
  list.replaceChildren();
  if (!lines.length) { box.classList.add("hidden"); if (whenEl) whenEl.textContent = "-"; return; }
  // 2026-12-31 CD1 — 고정 문구('10분마다 자동 갱신 — YouTube API')는 줄에서 빼고 머리줄로 흡수한다
  for (const line of lines.filter(l => !l.text.includes("30분") && !l.text.includes("자동 갱신"))) {
    const row = document.createElement("div");
    row.className = "eval-line";
    const k = document.createElement("span");
    k.className = `eval-k ${line.kind}`;
    k.textContent = EVAL_KIND_LABEL[line.kind] || EVAL_KIND_LABEL.info;
    const t = document.createElement("span");
    t.className = "eval-t";
    // 2026-12-31 CD1 — '제휴 확정 수익 0원 — 알리 예상 $16.97(정산 전)' 은 확정(굵게)과 예상(작게·파랑)으로 나눠 보여 준다
    const m = line.kind === "warn" ? String(line.text).match(/^(.*?)\s+—\s+(.+)$/) : null;
    if (m && m[2].includes("예상")) {
      const main = document.createElement("b");
      main.className = "eval-main";
      main.textContent = m[1];
      const est = document.createElement("span");
      est.className = "eval-est";
      est.textContent = m[2];
      t.append(main, est);
    } else {
      t.textContent = line.text;
    }
    row.append(k, t);
    list.append(row);
  }
  if (!list.children.length) { box.classList.add("hidden"); if (whenEl) whenEl.textContent = "-"; return; }
  if (whenEl) {
    const captured = payload?.captured_at || snap?.captured_at;
    const stamp = captured ? kstLabel(captured) : "";
    const auto = manual.lines.length ? "" : "자동 요약";
    whenEl.textContent = [stamp ? `${stamp} 기준` : "", "10분 자동 갱신", auto].filter(Boolean).join(" · ") || "-";
    whenEl.classList.toggle("auto", !manual.lines.length);
  }
  box.classList.remove("hidden");
}

// 제휴 상품 수 · SNS 활동 — 화면이 읽는 값이 비어 있으면 깨지지 않게 0 으로 채운다.
// (상품 수는 자체 허브 commerce_products 활성 상품 기준으로 get_channel_counts() 가 자동 집계 ·
//  2026-12-26 TOP4 부터 SNS 는 sns_logs 게시 성공 기록을 get_channel_counts() 가 바로 집계한다 — 옛 수동 channel_counts 아님)
// 2026-12-30 SNS-LIVE — 스레드 숫자만 예외: 우리 기록 누적(threads)이 아니라 Threads API 라이브 실측(threads_live).
//  라이브 실측이 없으면 0 으로 덮지 않고 '스레드 미확인', 최신 확인이 실패했거나 오래됐으면 '오래됨'으로 보여 준다.
export const COUNT_FALLBACK = {
  products: { coupang: 23, aliexpress: 10, updated_at: null },
  sns: { total: 0, instagram: 0, threads: 0, youtube_community: 0, updated_at: null,
         threads_live: null, threads_live_state: "unknown", threads_live_at: null, threads_live_accounts: [] }
};

export function channelCounts() {
  const c = state.counts || {};
  const p = c.products || {};
  const s = c.sns || {};
  const real = (v) => Number.isFinite(Number(v)) && Number(v) > 0;
  const products = (real(p.coupang) || real(p.aliexpress))
    ? { coupang: Number(p.coupang || 0), aliexpress: Number(p.aliexpress || 0), updated_at: p.updated_at || null }
    : COUNT_FALLBACK.products;
  const liveRaw = s.threads_live;
  const liveKnown = !(liveRaw === null || liveRaw === undefined || liveRaw === "") && Number.isFinite(Number(liveRaw));
  const rawLiveState = String(s.threads_live_state || "unknown");
  const liveState = liveKnown ? (rawLiveState === "ok" ? "ok" : "stale") : (rawLiveState === "partial" ? "partial" : "unknown");
  const sns = Number.isFinite(Number(s.total))
    ? { total: Number(s.total), instagram: Number(s.instagram || 0), threads: Number(s.threads || 0), youtube_community: Number(s.youtube_community ?? s.youtube ?? 0), updated_at: s.updated_at || null,
        threads_live: liveKnown ? Number(liveRaw) : null,
        threads_live_state: liveState,
        threads_live_at: s.threads_live_at || null,
        threads_live_accounts: Array.isArray(s.threads_live_accounts) ? s.threads_live_accounts : [] }
    : COUNT_FALLBACK.sns;
  return { products, sns };
}

// 스레드 라이브 실측 문구 — 값이 없으면 0 이 아니라 '미확인', 최신 확인이 실패했거나 오래됐으면 '오래됨'.
export function threadsLiveLabel(sns) {
  const n = (v) => Number(v || 0).toLocaleString("ko-KR");
  if (sns.threads_live === null) return `스레드 미확인(기록 ${n(sns.threads)})`;
  if (sns.threads_live_state === "ok") return `스레드 ${n(sns.threads_live)}(라이브)`;
  return `스레드 ${n(sns.threads_live)}(라이브 · 오래됨)`;
}

export function renderChannelCounts() {
  const { products, sns } = channelCounts();
  const n = (v) => Number(v || 0).toLocaleString("ko-KR");
  const when = (iso) => (iso ? `${kstLabel(iso)} 갱신` : "마지막 실측값");
  const set = (id, text, title) => {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.title = title;
  };
  // 2026-12-31 CD1 — 제휴 수익 카드 아래 한 줄: 쿠팡 수동 확인 · 등록 N개 · 마지막 확인 날짜(수동 확인을 잊지 않게 남긴다)
  set("tr-coupang-count", `쿠팡 수동 확인 · 등록 ${n(products.coupang)}개 · 마지막 확인 ${products.updated_at ? kstLabel(products.updated_at) : "기록 없음"}`,
    `자체 허브 등록 상품 (쿠팡) ${when(products.updated_at)} — 쿠팡 파트너스 실적은 승인 전이라 파트너스 화면에서 직접 확인해 주세요`);
  // 2026-12-30 SNS-LIVE — ④ SNS 활동: 인스타·유튜브 고정댓글은 자동 게시 성공 기록(sns_logs posted),
  // 스레드는 지금 살아있는 글 수(Threads 실측) — 합계 = 인스타 + 스레드 라이브 + 유튜브 고정댓글.
  // 라이브 실측이 없으면(미확인) 합계는 기록 합계(total)로 두고, 0 으로 덮지 않는다.
  const liveKnown = sns.threads_live !== null;
  const snsMain = liveKnown ? (sns.instagram + sns.threads_live + sns.youtube_community) : sns.total;
  const liveAt = sns.threads_live_at ? `${kstLabel(sns.threads_live_at)} 실측` : "실측 기록 없음";
  const liveAccounts = sns.threads_live_accounts.map((a) => `@${a.handle || a.account} ${n(a.count)}`).join(" · ");
  const liveNote = sns.threads_live_state === "ok"
    ? `Threads 라이브 ${liveAt}${liveAccounts ? ` (${liveAccounts})` : ""}`
    : (sns.threads_live_state === "partial"
      ? `Threads 라이브 한 계정만 확인됨 — 두 계정 모두 확인되기 전에는 합계를 라이브로 보여주지 않아요${liveAccounts ? ` (${liveAccounts})` : ""}`
      : (liveKnown
        ? `Threads 라이브 마지막 실측 ${liveAt} — 최신 확인 실패·오래됨, 지난 실측값 유지${liveAccounts ? ` (${liveAccounts})` : ""}`
        : "Threads 라이브 실측 기록 없음 — 아직 확인하지 못했어요"));
  set("tr-sns", `SNS 글 ${n(snsMain)}건`,
    `SNS 활동 합계 — 인스타·유튜브 고정댓글은 자동 게시 성공 기록(${when(sns.updated_at)}) · 스레드는 지금 살아있는 글 수(Threads 실측) · ${liveNote}`);
  set("tr-sns-sub", `인스타 ${n(sns.instagram)} · ${threadsLiveLabel(sns)} · 유튜브 고정댓글 ${n(sns.youtube_community)}`, liveNote);
  $("tr-sns")?.classList.add("val-brand");     // 2026-12-31 CD1 — SNS 활동 숫자는 파랑(진행·오늘)
}

