/* js/hub-partners.js — 제휴 추천(오늘의집·텐핑·쿠팡트래블·애드픽) 정적 섹션 (2026-12-27 · 2026-12-29 FC 비콘)
   데이터: hub-partners.json · 기존 채널별 전문몰(hub.js · Supabase RPC)과 분리된 별도 섹션
   비콘: record_flyer_event(anon) — 섹션을 그릴 때 hub_view(탭당 1회 · sessionStorage), 카드 클릭에 hub_click 1회.
         서버가 노출 중(hub_active=true)인 전단지에만 기록하고 나머지는 조용히 0 · 개인정보·쿠키·IP 0 ·
         비콘이 실패해도 화면·링크 이동은 그대로(이동을 막지 않는다). */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// hub.js 와 같은 공개(anon) 키 — 이 키로는 비콘 RPC 하나만 부른다(다른 표 읽기·쓰기 없음)
const FLYER_BEACON_URL = "https://odqxvjmllpmpbqgrdeyv.supabase.co/rest/v1/rpc/record_flyer_event";
const FLYER_BEACON_KEY = "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk";

// 2027-01-02 HUB-SRC: 유입 구분자 — ?src={platform}-{YYYYMMDD} 범용(예: kakao-20270103 · 플랫폼별 분기 없음).
//   영문·숫자·-·_ 1~40자만 통과, 그 외는 빈 값(서버 record_flyer_event 가 null 로 저장).
function hubSrcParam() {
  try {
    const v = String(new URLSearchParams(location.search).get("src") || "").trim();
    return /^[A-Za-z0-9_-]{1,40}$/.test(v) ? v : "";
  } catch (e) { return ""; }
}

function flyerBeacon(slug, kind) {
  if (!slug) return;
  try {
    fetch(FLYER_BEACON_URL, {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", apikey: FLYER_BEACON_KEY, Authorization: "Bearer " + FLYER_BEACON_KEY },
      body: JSON.stringify({ p_slug: slug, p_kind: kind, p_src: hubSrcParam() }),
    }).catch(() => {});
  } catch (e) { /* 비콘 실패는 화면·이동에 영향 없음 */ }
}

function flyerViewOnce(slug) {
  if (!slug) return;
  const key = "flyer-hub-view:" + slug;
  try {
    if (sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, "1");
  } catch (e) { /* 저장 못 하는 브라우저여도 이번 1회는 보낸다 */ }
  flyerBeacon(slug, "hub_view");
}

// 2026-12-30 v1.1 2차 PI-1 — hub.html?p=<slug> 착지(Pinterest RSS item <link>).
//   진행 중 카드 = 그 카드의 카테고리 탭으로 전환 + 카드로 스크롤·강조 / 카드가 없으면(만료·제거) "종료된 특가예요" + 허브 목록 링크.
function partnerSlugFromUrl() {
  try { return String(new URLSearchParams(location.search).get("p") || "").trim(); } catch (e) { return ""; }
}

function flyerExpiredNoticeHtml() {
  return `<div id="flyerLandingNotice" role="status" style="margin:0 0 14px;padding:14px 16px;border:1px solid #e7e3da;border-radius:14px;background:#fffaf0;line-height:1.55">
    <strong style="display:block;font-size:16px;margin-bottom:4px">종료된 특가예요</strong>
    <span style="display:block;color:#5b5852;font-size:14px">이 전단지는 기간이 끝나 지금은 볼 수 없어요. 지금 진행 중인 다른 특가를 확인해 보세요.</span>
    <a href="hub.html" style="display:inline-block;margin-top:8px;font-weight:700;color:#1c6ee0">진행 중인 다른 특가 보기 →</a>
  </div>`;
}

function highlightPartnerCard(wrap, slug) {
  try {
    const cards = wrap.querySelectorAll("a.partner-card[data-slug]");
    for (const el of cards) {
      if (el.dataset.slug === slug) {
        el.style.outline = "3px solid #1c6ee0";
        el.style.outlineOffset = "3px";
        el.style.borderRadius = "14px";
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        break;
      }
    }
  } catch (e) { /* 강조 실패는 화면·이동에 영향 없음 */ }
}

function partnerCardHtml(p) {
  const lines = Array.isArray(p.summary) ? p.summary : [p.summary].filter(Boolean);
  const badges = ['<span class="badge ad">광고</span>'];
  if (p.platform_label) badges.push(`<span class="badge platform">${esc(p.platform_label)}</span>`);
  return `<a class="card partner-card" href="${esc(p.affiliate_url)}" target="_blank" rel="sponsored nofollow noopener" data-slug="${esc(p.slug || "")}">
    <span class="thumb-wrap">
      ${p.image ? `<img class="thumb" src="${esc(p.image)}" alt="${esc(p.image_alt || p.title)}" loading="lazy">` : ""}
      <span class="badges">${badges.join("")}</span>
    </span>
    <span class="body">
      <span class="title">${esc(p.title)}</span>
      <span class="sub">${lines.map(esc).join("<br>")}</span>
      <span class="pricing">
        <span class="price">${esc(p.price_text || "")}</span>
        ${p.orig_text ? `<span class="orig">${esc(p.orig_text)}</span>` : ""}
        ${p.off_text ? `<span class="off">${esc(p.off_text)}</span>` : ""}
      </span>
      <span class="cta">${esc(p.cta || "자세히 보기")} →</span>
    </span>
  </a>`;
}

// 2026-12-30 — 카테고리 탭(전체 · 🛒 일상생활 · 🛵 라이더 · 🎟️ 여행·전시 · 👀 재미템).
// 그룹명(hub-partners.json 의 group)으로 분류하고, group 이 없는 신규 전단지(예: 설악워터피아)는
// 여행·전시(기본)에 넣어 어떤 탭에서도 빠지지 않게 한다. ?cat=living 같은 주소와 연동.
const PARTNER_CATS = [
  { id: "living", label: "🛒 일상생활", re: /생활|살림|🛒/ },
  { id: "rider", label: "🛵 라이더", re: /라이더|🛵/ },
  { id: "travel", label: "🎟️ 여행·전시", re: /전시|여행|숙소|티켓|🎟/ },
  { id: "fun", label: "👀 재미템", re: /눈깜빡|재미|👁/ },
];
const PARTNER_CAT_DEFAULT = "travel";

// 2026-12-30 — 상단 탭에 채널 상품(내수 · 직구) 통합. hub.js 가 공개한 commerce_products
// (쉼표의자리 ?ch=comma · 쉼표 직구템 ?ch=commafinds)를 같은 탭 바에서 거르고,
// 카드·상세는 hub.js 렌더러를 그대로 재사용한다. 개수는 실제 조회 결과로 동적 표기.
const CHANNEL_TABS = [
  { id: "domestic", label: "🏠 내수", ch: "comma" },
  { id: "global", label: "🌍 직구", ch: "commafinds" },
];
let COMMERCE = null;   // hub.js PRODUCTS (준비되면 배열)

function commerceItems(ch) {
  if (!Array.isArray(COMMERCE)) return [];
  const api = window.__hubCommerce;
  const list = COMMERCE.filter((p) => p && p.channel === ch);
  return (api && api.sortProducts) ? api.sortProducts(list) : list;
}

function commerceGroupHtml(tab) {
  const api = window.__hubCommerce;
  const m = (api && api.channel && api.channel(tab.ch)) || { name: tab.ch, emoji: "🛍️" };
  const list = commerceItems(tab.ch);
  const head = `<h3 class="partner-group-title">${esc(m.emoji ? m.emoji + " " : "")}${esc(m.name || tab.ch)} <span class="st-count">상품 ${list.length}개</span></h3>`;
  const body = (list.length && api && api.cardHtml)
    ? `<div class="grid commerce-grid">${list.map((p) => api.cardHtml(p)).join("")}</div>`
    : `<p class="empty">등록된 상품이 없습니다.</p>`;
  return `<section class="partner-group commerce-group" data-channel="${esc(tab.ch)}">${head}${body}</section>`;
}

function partnerCatOf(p) {
  const g = String((p && p.group) || "");
  if (g) {
    for (const c of PARTNER_CATS) if (c.re.test(g)) return c.id;
  }
  return PARTNER_CAT_DEFAULT;
}

function partnerCatFromUrl() {
  let c = "";
  try {
    c = (new URLSearchParams(location.search).get("cat") || "").toLowerCase();
    if (!c && location.hash) c = (new URLSearchParams(location.hash.replace(/^#/, "")).get("cat") || "").toLowerCase();
  } catch (e) { c = ""; }
  return PARTNER_CATS.some((x) => x.id === c) || CHANNEL_TABS.some((x) => x.id === c) ? c : "all";
}

function partnerCatToUrl(cat) {
  try {
    const url = new URL(location.href);
    if (cat === "all") url.searchParams.delete("cat");
    else url.searchParams.set("cat", cat);
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  } catch (e) { /* 주소 연동이 안 되는 곳에서도 탭은 그대로 동작 */ }
}

function partnerTabsHtml(items, active) {
  const counts = { all: items.length };
  PARTNER_CATS.forEach((c) => { counts[c.id] = 0; });
  items.forEach((p) => { counts[partnerCatOf(p)] += 1; });
  CHANNEL_TABS.forEach((t) => { counts[t.id] = commerceItems(t.ch).length; });
  const tabs = [{ id: "all", label: "전체" }].concat(PARTNER_CATS).concat(CHANNEL_TABS);
  return tabs.map((t) => `<button class="partner-tab${t.id === active ? " active" : ""}" type="button" role="tab" aria-selected="${t.id === active ? "true" : "false"}" data-cat="${t.id}">${esc(t.label)} (${counts[t.id]})</button>`).join("");
}

// 2026-12-30 — 그룹 표시(products[].group · group_order 순서). group 이 하나도 없으면 기존처럼 한 줄 목록 그대로.
// cat 을 주면 그 카테고리 상품만 렌더한다(기본 전체).
function partnerGroupsHtml(items, order, cat) {
  const active = cat && cat !== "all" ? cat : "";
  const list = active ? items.filter((p) => partnerCatOf(p) === active) : items;
  const defaultTitle = (PARTNER_CATS.find((c) => c.id === PARTNER_CAT_DEFAULT) || {}).label || "";
  const keys = [];
  const byKey = new Map();
  list.forEach((p) => {
    const key = (p && p.group) || "";
    if (!byKey.has(key)) { byKey.set(key, []); keys.push(key); }
    byKey.get(key).push(p);
  });
  const rank = (k) => {
    const i = Array.isArray(order) ? order.indexOf(k) : -1;
    return i < 0 ? 999 : i;
  };
  keys.sort((a, b) => rank(a) - rank(b));
  return keys.map((k) => {
    const title = k || (active ? defaultTitle : "");
    return `<section class="partner-group"${k ? ` data-group="${esc(k)}"` : ""}>${title ? `<h3 class="partner-group-title">${esc(title)}</h3>` : ""}<div class="grid">${byKey.get(k).map(partnerCardHtml).join("")}</div></section>`;
  }).join("");
}

async function initPartners() {
  const section = $("partnerSection");
  const wrap = $("partnerCards");
  if (!section || !wrap) return;
  const api = window.__hubCommerce;
  if (api && api.ready) {
    try { await api.ready; } catch (e) { /* 상품 로드 실패해도 제휴 추천은 그대로 보여 준다 */ }
    COMMERCE = (api.products && api.products()) || [];
  }
  try {
    const res = await fetch("hub-partners.json", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const items = Array.isArray(data.products) ? data.products : [];
    if (!items.length) return;
    const grouped = items.some((p) => p && p.group);
    const tabsEl = $("partnerTabs");
    // 2026-12-30 v1.1 2차 PI-1 — ?p=<slug> 착지: 카드 있으면 그 카드, 없으면 종료 안내(대체 상품 = 허브 목록)
    const pSlug = partnerSlugFromUrl();
    let deepHit = null;
    if (pSlug) {
      deepHit = items.find((p) => p && String(p.slug || "") === pSlug) || null;
      if (!deepHit) {
        const commerce = (window.__hubCommerce && window.__hubCommerce.products && window.__hubCommerce.products()) || [];
        if (commerce.some((p) => p && String(p.slug || "") === pSlug)) {
          if (window.__hubCommerce.openBySlug) window.__hubCommerce.openBySlug(pSlug);
        } else {
          section.insertAdjacentHTML("afterbegin", flyerExpiredNoticeHtml());
        }
      }
    }
    let active = deepHit ? partnerCatOf(deepHit) : partnerCatFromUrl();
    const paint = () => {
      const channelTab = CHANNEL_TABS.find((t) => t.id === active);
      if (channelTab) {
        wrap.classList.add("partner-groups");
        wrap.innerHTML = commerceGroupHtml(channelTab);
      } else if (grouped) {
        wrap.classList.add("partner-groups");
        wrap.innerHTML = partnerGroupsHtml(items, data.group_order, active);
      } else {
        const list = active === "all" ? items : items.filter((p) => partnerCatOf(p) === active);
        wrap.innerHTML = list.map(partnerCardHtml).join("");
      }
      if (tabsEl) {
        tabsEl.innerHTML = partnerTabsHtml(items, active);
        tabsEl.querySelectorAll("[data-cat]").forEach((el) => el.addEventListener("click", () => {
          active = el.dataset.cat;
          partnerCatToUrl(active);
          paint();
        }));
      }
    };
    paint();
    if (deepHit && pSlug) highlightPartnerCard(wrap, pSlug);
    const disc = $("partnerDisc");
    if (disc) disc.innerHTML = (data.disclosures || []).map((t) => "※ " + esc(t)).join("<br>");
    section.hidden = false;
    // 2026-12-29 FC — 노출 비콘(탭당 1회) + 카드 클릭 비콘(이동을 막지 않는다)
    items.forEach((p) => flyerViewOnce(p && p.slug));
    wrap.addEventListener("click", (ev) => {
      const t = ev.target;
      if (!t || !t.closest) return;
      const card = t.closest("a.partner-card");
      if (card) { flyerBeacon(card.dataset.slug, "hub_click"); return; }
      const ccard = t.closest("button.card[data-slug]");
      if (ccard && window.__hubCommerce && window.__hubCommerce.openBySlug) window.__hubCommerce.openBySlug(ccard.dataset.slug);
    });
  } catch (e) {
    console.warn("제휴 추천 로드 실패 — 섹션 숨김", e);
  }
}
initPartners();
