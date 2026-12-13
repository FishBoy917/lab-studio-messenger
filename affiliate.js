/* =====================================================================
   탭 4 · 🛒 제휴 카드 생성기  (affiliate.js)
   - 100% 브라우저 동작: HTML5 Canvas + localStorage. 서버·유료 API 없음.
   - 절대 하지 않는 것: URL 자동 수집/크롤링, 자동 게시, URL 단축/리다이렉트, 카톡 공유.
   - 정책 안전장치(하드코딩)
     ① 대가성 문구는 본문 "맨 첫 줄" 고정(수정 불가) — 끝 줄 삽입 금지
     ② 금지어·금지 카테고리 실시간 경고(빨간 배너) + 저장/복사 잠금
     ③ 채널당 하루 2건 상한 + 같은 상품 7일 내 재게시 경고
     ④ 카드 변주 로테이션(레이아웃 5 × 배색 4 × 카피 톤 3, 직전 조합 회피)
     ⑤ 1080×1080 하단 160px 안전영역 예약 · 대가성 바 2줄 고정
   ===================================================================== */

export const DISCLOSURE = "이 게시물은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.";

const FONT_STACK = '"Pretendard","Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR","Noto Sans CJK KR",system-ui,sans-serif';
const SAFE_BOTTOM = 920;          // 하단 160px는 대가성 고지 바 전용(본문 침범 금지)
const CAP_PER_CHANNEL = 2;        // 채널당 하루 생성/게시 상한
const DUP_DAYS = 7;               // 같은 상품 재게시 경고 기간
const STORE_LOG = "ls_aff_log_v1";
const STORE_VARIANT = "ls_aff_variant_v1";

const PLATFORMS = {
  threads: { label: "스레드", limit: 500, hint: "본문 링크 클릭 가능 · 하루 2건 이하" },
  instagram: { label: "인스타그램", limit: 2200, hint: "캡션 링크는 클릭 불가 → 프로필 인포크 경유" },
  youtube: { label: "유튜브 게시물", limit: 5000, hint: "게시물은 1:1 이미지 권장 · 링크 클릭은 고급 기능" }
};

const TONES = [
  { id: "summary", label: "정보 요약", kicker: "한눈에 정보 요약", cardLine: "필요한 정보만 정리했습니다",
    caption: "구성과 가격처럼 구매 전에 필요한 정보만 짧게 정리했습니다." },
  { id: "check", label: "체크 포인트", kicker: "구매 전 체크 포인트", cardLine: "고르기 전 확인할 세 가지",
    caption: "구매 전에 확인하면 좋은 포인트 세 가지를 카드에 담았습니다." },
  { id: "compare", label: "비교 팁", kicker: "비교해서 고르는 팁", cardLine: "비교할 때 보는 기준",
    caption: "비슷한 상품과 비교할 때 먼저 볼 기준 세 가지를 정리했습니다." }
];

const LAYOUT_NAMES = ["밴드형", "프레임형", "풀블리드", "타이포형", "스플릿형"];

const PALETTES = [
  { id: "navy",   name: "네이비",  bg: "#0b1b3a", bg2: "#16294f", panel: "#162c55", ink: "#ffffff", sub: "#c6d5f1", accent: "#ffd166", accentInk: "#1b1b1b", accentOnDark: "#ffd166", line: "rgba(255,255,255,.16)" },
  { id: "cream",  name: "크림",    bg: "#fff7ec", bg2: "#ffe7c9", panel: "#ffffff", ink: "#23170f", sub: "#6f5a49", accent: "#d9480f", accentInk: "#ffffff", accentOnDark: "#ffb703", line: "rgba(35,23,15,.14)" },
  { id: "forest", name: "포레스트", bg: "#0f3d2e", bg2: "#15563f", panel: "#145039", ink: "#f3fff9", sub: "#b8e0cd", accent: "#a7f3d0", accentInk: "#072c1d", accentOnDark: "#a7f3d0", line: "rgba(255,255,255,.16)" },
  { id: "slate",  name: "슬레이트", bg: "#eef2f8", bg2: "#dbe4f2", panel: "#ffffff", ink: "#0f172a", sub: "#4b5a76", accent: "#2563eb", accentInk: "#ffffff", accentOnDark: "#93c5fd", line: "rgba(15,23,42,.14)" }
];

/* ---------- 금지어·금지 카테고리 ---------- */
const BANNED_RULES = [
  { re: /클릭/, term: "클릭", why: "무효 클릭 유도 표현 — 쿠팡 파트너스 금지(수익 몰수 사유)" },
  { re: /도와\s*주세요/, term: "도와주세요", why: "무효 클릭 유도 표현 — 쿠팡 파트너스 금지" },
  { re: /써\s*봤|써\s*보니|한\s*달\s*써|써보고|사용\s*후기|직접\s*사용해/, term: "경험 후기 표현", why: "실제 경험이 없으면 허위·과장 표시광고(공정위)" },
  { re: /최저가/, term: "최저가", why: "근거 없는 가격 보장 표현 — 과장 광고 위험" },
  { re: /로켓\s*배송/, term: "로켓배송", why: "쿠팡 상표·서비스 오용 — 로고·배지 사용 금지" },
  { re: /쿠팡\s*공식|쿠팡\s*본사|쿠팡\s*직영/, term: "쿠팡 공식", why: "쿠팡 사칭 위험(도메인·프로필명 포함 금지)" },
  { re: /효능|치료|면역|다이어트|체지방|혈당|혈압|관절|숙면|수면\s*개선|탈모|임상|특효|만병통치|부작용\s*없|질환|염증|항암/,
    term: "의약품·건기식 효능 표현", why: "효능·치료 표현은 표시광고법·식품표시광고법 위반 위험" }
];
const CAUTION_RULES = [
  { re: /영양제|건강기능식품|보충제/, term: "건기식 카테고리", why: "제품은 가능하지만 효능·치료 표현은 쓰지 마세요" },
  { re: /1\s*위|최고|완벽|무조건|유일/, term: "최상급 표현", why: "객관적 근거 없는 최상급은 과장 광고 위험" }
];

// 단축 URL 호스트 — 제휴 링크를 단축·변형하면 추적이 끊겨 정책 위반이다.
// (쿠팡 link.coupang.com·인포크 inpock.co.kr은 원본 도메인이므로 여기 없다)
const SHORTENERS = ["bit.ly", "tinyurl.com", "is.gd", "me2.do", "han.gl", "url.kr", "vo.la", "buly.kr",
  "lnk.to", "t.co", "ow.ly", "cutt.ly", "rebrand.ly", "han.gl", "abit.ly", "kl.am"];

/* ---------- 작은 도구 ---------- */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function kstDayKey(d = new Date()) {
  return new Date(d.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10);
}
function loadLog() {
  try { const v = JSON.parse(localStorage.getItem(STORE_LOG) || "[]"); return Array.isArray(v) ? v : []; }
  catch { return []; }
}
function saveLog(list) { try { localStorage.setItem(STORE_LOG, JSON.stringify(list.slice(-300))); } catch { /* 저장 실패는 무시 */ } }
function loadVariantState() {
  try { return JSON.parse(localStorage.getItem(STORE_VARIANT) || "{}") || {}; } catch { return {}; }
}
function saveVariantState(s) { try { localStorage.setItem(STORE_VARIANT, JSON.stringify(s)); } catch { /* 무시 */ } }

const aff = { img: null, card: null, ready: false };

/* =====================================================================
   초기화
   ===================================================================== */
export function initAffiliate() {
  if (aff.ready || !$("aff-name")) return;
  aff.ready = true;

  const names = ["aff-name", "aff-price", "aff-f1", "aff-f2", "aff-f3", "aff-link"];
  for (const id of names) $(id).addEventListener("input", onFieldsChanged);
  $("aff-platform").addEventListener("change", () => { onFieldsChanged(); if (aff.card) refreshCaption(); });

  $("aff-gen").addEventListener("click", () => generate(false));
  $("aff-reroll").addEventListener("click", () => generate(true));
  $("aff-png").addEventListener("click", savePng);
  $("aff-copy").addEventListener("click", copyCaption);

  const file = $("aff-file");
  file.addEventListener("change", () => { if (file.files && file.files[0]) loadImageFile(file.files[0]); });
  const drop = $("aff-drop");
  drop.addEventListener("click", (e) => { if (e.target.id !== "aff-img-clear") file.click(); });
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); } });
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "dragend"]) drop.addEventListener(ev, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("over");
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) loadImageFile(f);
  });
  $("aff-img-clear").addEventListener("click", (e) => { e.stopPropagation(); clearImage(); });

  drawIdle();
  onFieldsChanged();
}

export function renderAffiliate() {
  if (!aff.ready) initAffiliate();
  if (!aff.ready) return;
  renderCounters();
  renderHead();
  syncButtons();
}

/* =====================================================================
   입력 읽기 · 검증
   ===================================================================== */
function collect() {
  return {
    name: ($("aff-name").value || "").trim(),
    price: ($("aff-price").value || "").trim(),
    bullets: [1, 2, 3].map((i) => ($(`aff-f${i}`).value || "").trim()).filter(Boolean),
    link: ($("aff-link").value || "").trim(),
    channel: $("aff-platform").value || "threads"
  };
}

function scanText(text) {
  const hits = [];
  for (const r of BANNED_RULES) if (r.re.test(text)) hits.push({ term: r.term, why: r.why });
  return hits;
}
function scanCaution(text) {
  const hits = [];
  for (const r of CAUTION_RULES) if (r.re.test(text)) hits.push({ term: r.term, why: r.why });
  return hits;
}
function checkLink(url) {
  if (!url) return "";
  let u;
  try { u = new URL(url); } catch { return "링크 형식이 아닙니다. https:// 로 시작하는 제휴 원본 링크를 그대로 붙여넣어 주세요."; }
  if (!/^https?:$/.test(u.protocol)) return "http/https 링크만 넣을 수 있습니다.";
  if (/(^|\.)coupang\.com$/.test(u.hostname)) return "";           // 쿠팡 원본 링크는 그대로 통과
  const host = u.hostname.toLowerCase();
  if (SHORTENERS.some((d) => host === d || host.endsWith("." + d))) {
    return "단축 URL은 제휴 정책 위반입니다(추적 누락·수익 몰수). 제휴사에서 받은 원본 링크를 그대로 쓰세요.";
  }
  return "";
}

function validate(d) {
  const all = [d.name, ...d.bullets].join(" ");
  return {
    banned: scanText(all),
    caution: scanCaution(all),
    link: checkLink(d.link)
  };
}

/* =====================================================================
   화면 상태
   ===================================================================== */
function onFieldsChanged() {
  const d = collect();
  const v = validate(d);
  renderBanners(d, v);
  syncButtons();
  renderCounters(d.channel);
  if (aff.card) refreshCaption();
  return v;
}

function renderBanners(d, v) {
  const flag = $("aff-flag");
  const warn = $("aff-warn");
  const problems = [];
  if (v.banned.length) {
    const uniq = [...new Map(v.banned.map((h) => [h.term, h])).values()];
    problems.push(`<b>⛔ 정책 위반 위험 문구 ${uniq.length}건 — 고치기 전에는 저장·복사가 잠깁니다</b>` +
      uniq.map((h) => `· ‘${esc(h.term)}’ — ${esc(h.why)}`).join("<br>"));
  }
  if (v.link) problems.push(`<b>⛔ 링크 확인</b>· ${esc(v.link)}`);
  flag.innerHTML = problems.join("<br><br>");
  flag.classList.toggle("hidden", !problems.length);

  const notes = [];
  if (v.caution.length) {
    const uniq = [...new Map(v.caution.map((h) => [h.term, h])).values()];
    notes.push(uniq.map((h) => `· ‘${esc(h.term)}’ — ${esc(h.why)}`).join("<br>"));
  }
  const cap = todayCount(d.channel);
  if (cap >= CAP_PER_CHANNEL) {
    notes.push(`· 오늘 ${PLATFORMS[d.channel].label} 채널은 이미 ${cap}건을 만들었습니다. 정책상 채널당 하루 2건까지 — 내일 다시 하거나 다른 채널을 선택하세요.`);
  }
  warn.innerHTML = notes.join("<br>");
  warn.classList.toggle("hidden", !notes.length);
}

function syncButtons() {
  const d = collect();
  const v = validate(d);
  const blocked = v.banned.length > 0 || Boolean(v.link);
  const capFull = todayCount(d.channel) >= CAP_PER_CHANNEL;

  $("aff-gen").disabled = blocked || capFull;
  $("aff-gen").title = blocked ? "경고 문구를 먼저 고쳐 주세요" : (capFull ? "오늘 이 채널은 2건을 이미 만들었습니다" : "");
  $("aff-png").disabled = !aff.card || blocked;
  $("aff-copy").disabled = !aff.card || blocked;
  $("aff-caplen").textContent = aff.card ? captionLengthText() : "";
}

function renderCounters(channel) {
  const ch = channel || $("aff-platform").value || "threads";
  const day = kstDayKey();
  const log = loadLog().filter((r) => r.type === "publish" && r.day === day);
  const box = $("aff-counter");
  if (!box) return;
  box.innerHTML = Object.entries(PLATFORMS).map(([key, p]) => {
    const n = log.filter((r) => r.channel === key).length;
    const cls = ["aff-count"];
    if (key === ch) cls.push("now");
    if (n >= CAP_PER_CHANNEL) cls.push("full");
    return `<span class="${cls.join(" ")}">오늘 ${esc(p.label)} ${n}/${CAP_PER_CHANNEL}</span>`;
  }).join("");
}

function renderHead() {
  const el = $("aff-headmeta");
  if (el) el.textContent = "브라우저에서만 동작 · 서버 저장 없음 · 자동 게시 없음";
}

function todayCount(channel) {
  const day = kstDayKey();
  return loadLog().filter((r) => r.type === "publish" && r.day === day && r.channel === channel).length;
}

function captionLengthText() {
  const t = $("aff-caption").value || "";
  const p = PLATFORMS[$("aff-platform").value] || PLATFORMS.threads;
  const over = t.length > p.limit;
  return `${t.length}자 / ${p.label} ${p.limit}자${over ? " 초과" : ""}`;
}

/* =====================================================================
   변주 로테이션 (레이아웃 5 · 배색 4 · 톤 3)
   ===================================================================== */
function hashText(s) {
  let h = 7;
  for (const ch of String(s || "")) h = (h * 31 + ch.codePointAt(0)) % 100003;
  return h;
}
function pickVariant(name) {
  const st = loadVariantState();
  st.seq = (Number(st.seq) || 0) + 1;
  const h = hashText(name || "상품");
  let layout = (st.seq * 3 + h) % 5;
  let palette = (st.seq + (h >> 3)) % 4;
  let tone = (st.seq * 2 + (h >> 5)) % 3;
  if (st.last && st.last.l === layout && st.last.p === palette && st.last.t === tone) {
    st.seq += 1;
    layout = (st.seq * 3 + h) % 5;
    palette = (st.seq + (h >> 3)) % 4;
    tone = (st.seq * 2 + (h >> 5)) % 3;
  }
  st.last = { l: layout, p: palette, t: tone };
  saveVariantState(st);
  return { layout, palette, tone };
}

/* =====================================================================
   카드 생성
   ===================================================================== */
function generate() {
  const d = collect();
  const v = validate(d);
  onFieldsChanged();

  if (v.banned.length || v.link) {
    setStatus("먼저 빨간 경고를 고쳐 주세요. 고치기 전에는 카드를 만들 수 없습니다.", true);
    return;
  }
  if (!d.name) {
    $("aff-name").focus();
    setStatus("상품명을 입력해 주세요.", true);
    return;
  }
  const ch = d.channel;
  if (todayCount(ch) >= CAP_PER_CHANNEL) {
    setStatus(`오늘 ${PLATFORMS[ch].label} 채널은 ${CAP_PER_CHANNEL}건을 이미 만들었습니다. 정책상 하루 2건까지입니다.`, true);
    return;
  }

  const variant = pickVariant(d.name);
  const model = buildModel(d, variant);
  drawCard($("aff-canvas"), model);

  aff.card = {
    id: `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`,
    product: d.name,
    productKey: d.name.replace(/\s+/g, "").toLowerCase(),
    variant
  };
  refreshCaption();
  $("aff-combo").textContent = `${LAYOUT_NAMES[variant.layout]} · ${PALETTES[variant.palette].name} · ${TONES[variant.tone].label}`;

  const dup = duplicateWarning(d.name);
  if (dup) setStatus(dup, true);
  else setStatus("카드 생성 완료. 마음에 안 들면 ‘변주 다시’를 눌러 다른 조합으로 바꾸세요.");

  syncButtons();
  renderCounters(ch);
}

function duplicateWarning(name) {
  const key = name.replace(/\s+/g, "").toLowerCase();
  const since = Date.now() - DUP_DAYS * 24 * 3600 * 1000;
  const hit = loadLog().find((r) => r.type === "publish" && r.productKey === key && Date.parse(r.t) > since);
  if (!hit) return "";
  const day = String(hit.day || hit.t.slice(0, 10)).slice(5).replace("-", "/");
  return `같은 상품을 ${DUP_DAYS}일 안에 다시 올립니다(최근 ${day} 게시). 같은 링크·문구 반복은 스팸 판정 위험이 있습니다.`;
}

function buildModel(d, variant) {
  const pal = PALETTES[variant.palette];
  const tone = TONES[variant.tone];
  return {
    pal, layout: variant.layout, variant,
    name: d.name,
    price: formatPrice(d.price),
    bullets: d.bullets.slice(0, 3),
    kicker: tone.kicker,
    toneLine: tone.cardLine,
    img: aff.img,
    channel: PLATFORMS[d.channel].label
  };
}

function formatPrice(v) {
  const s = String(v || "").trim();
  if (!s) return "";
  if (/원$/.test(s)) return s;
  const digits = s.replace(/[^\d]/g, "");
  if (!digits) return s;
  if (/^[\d,\s]+$/.test(s)) return `${Number(digits).toLocaleString("ko-KR")}원`;
  return s;
}

/* =====================================================================
   캡션 (대가성 문구 첫 줄 고정)
   ===================================================================== */
function buildCaption(d) {
  const tone = aff.card ? TONES[aff.card.variant.tone] : TONES[0];
  const lines = [DISCLOSURE, "", d.name + (formatPrice(d.price) ? ` · ${formatPrice(d.price)}` : "")];
  if (d.bullets.length) { lines.push(""); d.bullets.slice(0, 3).forEach((b) => lines.push(`· ${b}`)); }
  lines.push("", tone.caption);
  const link = d.link.trim();
  if (d.channel === "instagram") {
    lines.push("", "👉 프로필의 인포크 링크에서 같은 상품을 확인하실 수 있습니다.");
    if (link) lines.push(`(상품 링크: ${link})`);
  } else if (link) {
    lines.push("", `상품 링크: ${link}`);
  }
  return lines.join("\n");
}

function refreshCaption() {
  if (!aff.card) return;
  const ta = $("aff-caption");
  ta.value = buildCaption(collect());
  $("aff-caplen").textContent = captionLengthText();
  const p = PLATFORMS[$("aff-platform").value] || PLATFORMS.threads;
  $("aff-caplen").classList.toggle("over", ta.value.length > p.limit);
}

/* =====================================================================
   저장 · 복사 (게시 기록)
   ===================================================================== */
function recordPublish(via) {
  if (!aff.card) return false;
  const ch = $("aff-platform").value;
  const log = loadLog();
  if (log.some((r) => r.type === "publish" && r.cardId === aff.card.id && r.channel === ch)) return false;
  if (todayCount(ch) >= CAP_PER_CHANNEL) return false;
  log.push({
    type: "publish", cardId: aff.card.id, channel: ch, day: kstDayKey(), t: new Date().toISOString(),
    product: aff.card.product, productKey: aff.card.productKey,
    variant: aff.card.variant, via
  });
  saveLog(log);
  return true;
}

function savePng() {
  if (!aff.card || $("aff-png").disabled) return;
  const ch = $("aff-platform").value;
  const name = (aff.card.product || "상품").replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 24);
  const file = `제휴카드_${ch}_${kstDayKey()}_${name}.png`;

  $("aff-canvas").toBlob((blob) => {
    if (!blob) { setStatus("PNG 생성에 실패했습니다. 다시 시도해 주세요.", true); return; }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = file;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    const first = recordPublish("png");
    setStatus(`📥 ${file} 저장 완료 (1080×1080)${first ? ` · 오늘 ${PLATFORMS[ch].label} ${todayCount(ch)}/${CAP_PER_CHANNEL}` : ""}`);
    renderCounters(); syncButtons();
  }, "image/png");
}

async function copyCaption() {
  if (!aff.card || $("aff-copy").disabled) return;
  const text = $("aff-caption").value;
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    const ta = $("aff-caption");
    ta.removeAttribute("readonly");
    ta.select();
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.setAttribute("readonly", "readonly");
    ta.setSelectionRange(0, 0);
  }
  if (!ok) { setStatus("복사가 막혔습니다. 캡션을 길게 눌러 직접 복사해 주세요.", true); return; }
  const ch = $("aff-platform").value;
  const first = recordPublish("copy");
  setStatus(`📋 캡션 복사 완료 — 첫 줄에 대가성 문구가 들어 있습니다.${first ? ` · 오늘 ${PLATFORMS[ch].label} ${todayCount(ch)}/${CAP_PER_CHANNEL}` : ""}`);
  renderCounters(); syncButtons();
}

let statusTimer = null;
function setStatus(msg, bad = false) {
  const el = $("aff-status");
  if (!el) return;
  el.textContent = msg;
  el.classList.toggle("bad", bad);
  el.classList.remove("hidden");
  clearTimeout(statusTimer);
  statusTimer = setTimeout(() => el.classList.add("hidden"), 12000);
}

/* =====================================================================
   이미지
   ===================================================================== */
function loadImageFile(file) {
  if (!/^image\//.test(file.type)) { setStatus("이미지 파일만 올릴 수 있습니다.", true); return; }
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      // 큰 사진은 1440px로 줄여 메모리를 아낀다(카드에는 1080으로 그려진다).
      const max = 1440;
      const s = Math.min(1, max / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * s); c.height = Math.round(img.height * s);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      const small = new Image();
      small.onload = () => {
        aff.img = small;
        const thumb = $("aff-thumb");
        thumb.src = small.src; thumb.classList.remove("hidden");
        $("aff-drop-msg").classList.add("hidden");
        $("aff-img-clear").classList.remove("hidden");
        if (aff.card) redraw();
        setStatus(`이미지 올림 (${small.width}×${small.height}) — 새로고침하면 다시 올려야 합니다.`);
      };
      small.src = c.toDataURL("image/jpeg", 0.9);
    };
    img.onerror = () => setStatus("이미지를 읽지 못했습니다. JPG·PNG로 다시 시도해 주세요.", true);
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
}

function clearImage() {
  aff.img = null;
  $("aff-thumb").src = "";
  $("aff-thumb").classList.add("hidden");
  $("aff-drop-msg").classList.remove("hidden");
  $("aff-img-clear").classList.add("hidden");
  $("aff-file").value = "";
  if (aff.card) redraw();
}

function redraw() {
  if (!aff.card) return;
  drawCard($("aff-canvas"), buildModel(collect(), aff.card.variant));
}

/* =====================================================================
   Canvas 그리기
   ===================================================================== */
function setFont(ctx, weight, size) { ctx.font = `${weight} ${size}px ${FONT_STACK}`; }

function roundRect(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

// 한글은 단어 단위로, 숫자+단위는 한 덩어리로 끊는다.
function tokenizeUnits(word) {
  const out = [];
  const re = /[0-9][0-9.,]*\s?(?:%|원|개입|개|매|팩|세트|박스|병|포|정|캡슐|ml|mL|L|kg|g|cm|mm|m|시간|분|초|인치|W|GB|TB|호|년|개월|일|명|종|단|겹)?|[A-Za-z0-9+/.\-]+|./gu;
  let m;
  while ((m = re.exec(word)) !== null) out.push(m[0]);
  return out;
}

function splitLongWord(ctx, word, maxWidth) {
  const units = tokenizeUnits(word);
  const chunks = [];
  let cur = "";
  for (const u of units) {
    if (!cur || ctx.measureText(cur + u).width <= maxWidth) cur += u;
    else { chunks.push(cur); cur = u; }
  }
  if (cur) chunks.push(cur);
  return chunks;
}

function wrapLines(ctx, text, maxWidth, maxLines) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean);
  const lines = [];
  let line = "";
  let truncated = false;
  for (let i = 0; i < words.length; i++) {
    const word = words[i];
    if (lines.length >= maxLines) { truncated = true; break; }
    const cand = line ? `${line} ${word}` : word;
    if (ctx.measureText(cand).width <= maxWidth) { line = cand; continue; }
    if (line) { lines.push(line); line = ""; }
    if (lines.length >= maxLines) { truncated = true; break; }
    if (ctx.measureText(word).width <= maxWidth) { line = word; continue; }
    const chunks = splitLongWord(ctx, word, maxWidth);
    for (let j = 0; j < chunks.length; j++) {
      if (j === chunks.length - 1) line = chunks[j];
      else {
        lines.push(chunks[j]);
        if (lines.length >= maxLines) { truncated = true; break; }
      }
    }
    if (truncated) break;
  }
  if (line && lines.length < maxLines) lines.push(line);
  else if (line && lines.length >= maxLines) truncated = true;
  return { lines, truncated };
}

function drawCover(ctx, img, x, y, w, h, r, pal) {
  ctx.save();
  roundRect(ctx, x, y, w, h, r);
  ctx.clip();
  if (img && img.width) {
    const s = Math.max(w / img.width, h / img.height);
    const dw = img.width * s, dh = img.height * s;
    ctx.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
  } else {
    const g = ctx.createLinearGradient(x, y, x + w, y + h);
    g.addColorStop(0, pal.panel); g.addColorStop(1, pal.bg2);
    ctx.fillStyle = g; ctx.fillRect(x, y, w, h);
    ctx.globalAlpha = 0.08; ctx.strokeStyle = pal.ink; ctx.lineWidth = 2;
    for (let i = -h; i < w; i += 30) { ctx.beginPath(); ctx.moveTo(x + i, y + h); ctx.lineTo(x + i + h, y); ctx.stroke(); }
    ctx.globalAlpha = 1;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillStyle = pal.sub;
    setFont(ctx, 700, Math.max(20, Math.min(30, h / 14)));
    ctx.fillText("상품 이미지", x + w / 2, y + h / 2 - Math.max(12, h / 40));
    setFont(ctx, 500, Math.max(15, Math.min(21, h / 20)));
    ctx.globalAlpha = 0.75;
    ctx.fillText("직접 찍은 사진 · 상품 상세 이미지 사용 가능", x + w / 2, y + h / 2 + Math.max(18, h / 22));
    ctx.globalAlpha = 1;
    ctx.textAlign = "left"; ctx.textBaseline = "top";
  }
  ctx.restore();
  ctx.strokeStyle = pal.line; ctx.lineWidth = 2;
  roundRect(ctx, x, y, w, h, r); ctx.stroke();
}

function drawKicker(ctx, x, y, label, pal, color) {
  ctx.textBaseline = "top"; ctx.textAlign = "left";
  ctx.fillStyle = pal.accent;
  roundRect(ctx, x, y + 4, 10, 26, 3); ctx.fill();
  setFont(ctx, 700, 25);
  ctx.fillStyle = color || pal.sub;
  ctx.fillText(label, x + 22, y);
  return y + 40;
}

function drawName(ctx, x, y, w, name, pal, size, maxLines, lineH, color) {
  setFont(ctx, 800, size);
  ctx.textBaseline = "top"; ctx.textAlign = "left";
  const { lines, truncated } = wrapLines(ctx, name, w, maxLines);
  ctx.fillStyle = color || pal.ink;
  let yy = y;
  lines.forEach((ln, i) => {
    const t = i === lines.length - 1 && truncated ? `${ln.replace(/\s+$/, "")}…` : ln;
    ctx.fillText(t, x, yy);
    yy += lineH;
  });
  return yy;
}

function drawPrice(ctx, x, y, price, pal, size, opts = {}) {
  if (!price) return y;
  setFont(ctx, 800, size);
  if (opts.pill) {
    const tw = ctx.measureText(price).width;
    const padX = 26, h = size + 34;
    roundRect(ctx, x, y, tw + padX * 2, h, 18);
    ctx.fillStyle = pal.accent; ctx.fill();
    ctx.fillStyle = pal.accentInk;
    ctx.textBaseline = "middle"; ctx.textAlign = "left";
    ctx.fillText(price, x + padX, y + h / 2 + 2);
    ctx.textBaseline = "top";
    return y + h;
  }
  ctx.fillStyle = opts.color || pal.accent;
  ctx.textBaseline = "top"; ctx.textAlign = "left";
  ctx.fillText(price, x, y + size * 0.08);
  return y + size * 1.16;
}

/* 불릿: 특장점 3줄을 최대한 다 보여 주고, 넘치면 글자를 줄여 맞춘다(내용을 버리지 않는다). */
function planBullets(ctx, bullets, textW, size) {
  setFont(ctx, 600, size);
  return (bullets || []).map((b) => wrapLines(ctx, b, textW, 2));
}
function planLines(plan) { return plan.reduce((n, r) => n + r.lines.length, 0); }

function renderBullets(ctx, plan, x, y, pal, opts) {
  const { size, lineH, budget } = opts;
  const maxBottom = opts.maxBottom || SAFE_BOTTOM;
  const textX = x + 26;
  let yy = y, left = budget;
  ctx.textAlign = "left"; ctx.textBaseline = "top";
  setFont(ctx, 600, size);
  for (const res of plan) {
    if (left <= 0 || yy + lineH > maxBottom) break;
    ctx.fillStyle = pal.accent;
    roundRect(ctx, x, yy + size * 0.42, 9, 9, 2); ctx.fill();
    ctx.fillStyle = opts.color || pal.sub;
    res.lines.forEach((ln, i) => {
      if (left <= 0) return;
      const t = i === res.lines.length - 1 && res.truncated ? `${ln}…` : ln;
      ctx.fillText(t, textX, yy);
      yy += lineH; left -= 1;
    });
  }
  return yy;
}

function drawBullets(ctx, x, y, w, bullets, pal, opts = {}) {
  if (!bullets || !bullets.length) return y;
  const budget = opts.budget || 3;
  const maxBottom = opts.maxBottom || SAFE_BOTTOM;
  let size = opts.size || 30;
  let lineH = opts.lineH || 40;
  let plan = [];
  for (let i = 0; i < 5; i++) {
    plan = planBullets(ctx, bullets, w - 26, size);
    const total = planLines(plan);
    if (total <= budget && y + total * lineH <= maxBottom) break;
    size -= 2; lineH = Math.max(26, Math.round(lineH * 0.93));
  }
  return renderBullets(ctx, plan, x, y, pal, { size, lineH, budget, maxBottom, color: opts.color });
}

function drawTonePanel(ctx, x, y, w, h, m) {
  if (h < 74) return;
  roundRect(ctx, x, y, w, h, 18);
  ctx.fillStyle = m.pal.line; ctx.fill();
  setFont(ctx, 600, 26);
  ctx.fillStyle = m.pal.sub;
  ctx.textBaseline = "top"; ctx.textAlign = "left";
  const { lines } = wrapLines(ctx, m.toneLine, w - 40, 2);
  let yy = y + (h - lines.length * 34) / 2;
  lines.forEach((ln) => { ctx.fillText(ln, x + 20, yy); yy += 34; });
}

/* ---------- 레이아웃 5종 ---------- */
function layoutBand(ctx, m) {
  const pal = m.pal, x = 56, w = 968;
  setFont(ctx, 800, 58);
  const nameH = wrapLines(ctx, m.name, w, 2).lines.length * 68;
  const priceH = m.price ? 56 * 1.16 + 8 : 0;
  const plan = planBullets(ctx, m.bullets, w - 26, 30);
  const bH = m.bullets.length ? 20 + Math.min(planLines(plan), 4) * 40 : 0;
  const imgH = Math.max(300, Math.min(440, 864 - 52 - 26 - nameH - priceH - bH - 12));

  let y = drawKicker(ctx, x, 56, m.kicker, pal) + 12;
  drawCover(ctx, m.img, x, y, w, imgH, 26, pal);
  y += imgH + 26;
  y = drawName(ctx, x, y, w, m.name, pal, 58, 2, 68);
  if (m.price) y = drawPrice(ctx, x, y + 8, m.price, pal, 56);
  const yb = drawBullets(ctx, x, y + 20, w, m.bullets, pal, { size: 30, lineH: 40, budget: 4, maxBottom: SAFE_BOTTOM - 8 });
  if (SAFE_BOTTOM - 8 - yb >= 130) drawTonePanel(ctx, x, SAFE_BOTTOM - 8 - 104, w, 104, m);
}

function layoutFrame(ctx, m) {
  const pal = m.pal, x = 56, y0 = 56, w = 968, h = 864;
  roundRect(ctx, x, y0, w, h, 32);
  ctx.fillStyle = pal.panel; ctx.fill();
  ctx.strokeStyle = pal.line; ctx.lineWidth = 2; ctx.stroke();
  const ix = x + 44, iw = w - 88;
  let y = y0 + 38;
  y = drawKicker(ctx, ix, y, m.kicker, pal);
  y = drawName(ctx, ix, y + 2, iw, m.name, pal, 54, 2, 66);
  if (m.price) y = drawPrice(ctx, ix, y + 10, m.price, pal, 56) + 4;
  y += 8;
  y = drawBullets(ctx, ix, y, iw, m.bullets, pal, { size: 31, lineH: 42, budget: 4, maxBottom: y0 + h - 30 });
  const imgTop = y + 16;
  const imgBottom = y0 + h - 40;
  if (imgBottom - imgTop >= 140) drawCover(ctx, m.img, ix, imgTop, iw, imgBottom - imgTop, 22, pal);
}

function layoutFull(ctx, m) {
  const pal = m.pal;
  if (m.img) {
    drawCover(ctx, m.img, 0, 0, 1080, 1080, 0, pal);
  } else {
    // 이미지가 없을 때는 상단을 은은한 사선 결로 채워 빈 화면처럼 보이지 않게 한다.
    ctx.save();
    ctx.globalAlpha = 0.07; ctx.strokeStyle = pal.ink; ctx.lineWidth = 2;
    for (let i = -200; i < 1280; i += 46) {
      ctx.beginPath(); ctx.moveTo(i, 240); ctx.lineTo(i + 240, 0); ctx.stroke();
    }
    ctx.restore();
  }
  const g = ctx.createLinearGradient(0, 220, 0, SAFE_BOTTOM);
  g.addColorStop(0, "rgba(6,10,20,0)");
  g.addColorStop(0.42, "rgba(6,10,20,.74)");
  g.addColorStop(1, "rgba(6,10,20,.95)");
  ctx.fillStyle = g; ctx.fillRect(0, 200, 1080, SAFE_BOTTOM - 200);
  drawKicker(ctx, 56, 56, m.kicker, pal, m.img ? "rgba(255,255,255,.92)" : pal.sub);
  const x = 56, w = 968;
  let y = 452;
  y = drawName(ctx, x, y, w, m.name, pal, 66, 2, 78, "#ffffff");
  if (m.price) y = drawPrice(ctx, x, y + 6, m.price, pal, 62, { color: pal.accentOnDark });
  drawBullets(ctx, x, y + 18, w, m.bullets, pal, { size: 31, lineH: 42, budget: 4, color: "rgba(255,255,255,.92)", maxBottom: SAFE_BOTTOM - 8 });
}

function layoutType(ctx, m) {
  const pal = m.pal, x = 56, w = 968;
  let y = drawKicker(ctx, x, 56, m.kicker, pal) + 4;
  y = drawName(ctx, x, y, w, m.name, pal, 74, 3, 86);
  y += 14;
  if (m.price) y = drawPrice(ctx, x, y, m.price, pal, 46, { pill: true }) + 8;

  let size = 30, lineH = 40;
  let plan = planBullets(ctx, m.bullets, w - 26, size);
  let bulletsH = m.bullets.length ? planLines(plan) * lineH + 12 : 0;
  const imgTop = y + 20;
  let imgBottom = SAFE_BOTTOM - 12 - bulletsH;
  while (m.bullets.length && imgBottom - imgTop < 180 && size > 24) {
    size -= 2; lineH = Math.max(26, Math.round(lineH * 0.93));
    plan = planBullets(ctx, m.bullets, w - 26, size);
    bulletsH = planLines(plan) * lineH + 12;
    imgBottom = SAFE_BOTTOM - 12 - bulletsH;
  }
  if (imgBottom - imgTop >= 140) drawCover(ctx, m.img, x, imgTop, w, imgBottom - imgTop, 24, pal);
  if (bulletsH) renderBullets(ctx, plan, x, imgBottom + 12, pal, { size, lineH, budget: 99, maxBottom: SAFE_BOTTOM - 6 });
}

function layoutSplit(ctx, m) {
  const pal = m.pal, x = 56, w = 968;
  drawKicker(ctx, x, 56, m.kicker, pal);
  const leftW = 448, gap = 36;
  const rightX = x + leftW + gap, rightW = w - leftW - gap;
  const top = 118, bottom = SAFE_BOTTOM - 16;
  drawCover(ctx, m.img, x, top, leftW, bottom - top, 26, pal);

  const nameSize = 52, nameLH = 62, priceSize = 52;
  setFont(ctx, 800, nameSize);
  const nameH = wrapLines(ctx, m.name, rightW, 3).lines.length * nameLH;
  const plan = planBullets(ctx, m.bullets, rightW - 26, 28);
  const bLines = planLines(plan);
  const blockH = nameH + (m.price ? priceSize * 1.16 + 18 : 0) + (bLines ? 14 + bLines * 38 : 0);
  const panelTop = bottom - 112;
  const offset = Math.max(0, Math.min((panelTop - top - blockH) / 2, 240));

  let y = drawName(ctx, rightX, top + offset, rightW, m.name, pal, nameSize, 3, nameLH);
  if (m.price) y = drawPrice(ctx, rightX, y + 12, m.price, pal, priceSize) + 4;
  if (bLines) renderBullets(ctx, plan, rightX, y + 14, pal, { size: 28, lineH: 38, budget: 99, maxBottom: panelTop - 8 });
  drawTonePanel(ctx, rightX, panelTop, rightW, 100, m);
}
const LAYOUTS = [layoutBand, layoutFrame, layoutFull, layoutType, layoutSplit];

/* ---------- 대가성 고지 바 (하단 160px · 2줄 고정) ---------- */
function drawDisclosure(ctx) {
  const y = SAFE_BOTTOM;
  ctx.fillStyle = "#0c1424";
  ctx.fillRect(0, y, 1080, 160);
  ctx.fillStyle = "#6f9bff";
  ctx.fillRect(0, y, 1080, 4);

  const l1 = "이 게시물은 쿠팡 파트너스 활동의 일환으로,";
  const l2 = "이에 따른 일정액의 수수료를 제공받습니다.";
  let size = 31;
  setFont(ctx, 700, size);
  while (size > 21 && Math.max(ctx.measureText(l1).width, ctx.measureText(l2).width) > 952) {
    size -= 1;
    setFont(ctx, 700, size);
  }
  const lineH = 42;
  const top = y + (160 - lineH * 2) / 2 + 2;
  ctx.fillStyle = "#ffffff";
  ctx.textAlign = "left"; ctx.textBaseline = "top";
  ctx.fillText(l1, 56, top);
  ctx.fillText(l2, 56, top + lineH);
}

function drawCard(canvas, m) {
  const ctx = canvas.getContext("2d");
  const pal = m.pal;
  ctx.save();
  ctx.clearRect(0, 0, 1080, 1080);

  const bg = ctx.createLinearGradient(0, 0, 1080, 1080);
  bg.addColorStop(0, pal.bg); bg.addColorStop(1, pal.bg2);
  ctx.fillStyle = bg; ctx.fillRect(0, 0, 1080, 1080);
  ctx.globalAlpha = 0.07; ctx.fillStyle = pal.accent;
  ctx.beginPath(); ctx.arc(1020, -30, 250, 0, Math.PI * 2); ctx.fill();
  ctx.beginPath(); ctx.arc(-70, 890, 210, 0, Math.PI * 2); ctx.fill();
  ctx.globalAlpha = 1;

  // 본문은 어떤 레이아웃이든 하단 160px 안전영역을 침범할 수 없다.
  ctx.save();
  ctx.beginPath(); ctx.rect(0, 0, 1080, SAFE_BOTTOM - 4); ctx.clip();
  LAYOUTS[m.layout](ctx, m);
  ctx.restore();

  drawDisclosure(ctx);
  ctx.restore();
}

function drawIdle() {
  const canvas = $("aff-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const pal = PALETTES[0];
  const bg = ctx.createLinearGradient(0, 0, 1080, 1080);
  bg.addColorStop(0, pal.bg); bg.addColorStop(1, pal.bg2);
  ctx.fillStyle = bg; ctx.fillRect(0, 0, 1080, 1080);
  ctx.fillStyle = "rgba(255,255,255,.82)";
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  setFont(ctx, 700, 40);
  ctx.fillText("상품명을 입력하고 ‘카드 생성’을 누르세요", 540, 430);
  setFont(ctx, 500, 26);
  ctx.fillStyle = "rgba(255,255,255,.55)";
  ctx.fillText("1080×1080 · 하단 160px는 대가성 고지 바 전용", 540, 492);
  ctx.textAlign = "left"; ctx.textBaseline = "top";
  drawDisclosure(ctx);
}
