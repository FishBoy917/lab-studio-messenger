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

function flyerBeacon(slug, kind) {
  if (!slug) return;
  try {
    fetch(FLYER_BEACON_URL, {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", apikey: FLYER_BEACON_KEY, Authorization: "Bearer " + FLYER_BEACON_KEY },
      body: JSON.stringify({ p_slug: slug, p_kind: kind }),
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

// 2026-12-30 — 그룹 표시(products[].group · group_order 순서). group 이 하나도 없으면 기존처럼 한 줄 목록 그대로.
function partnerGroupsHtml(items, order) {
  const keys = [];
  const byKey = new Map();
  items.forEach((p) => {
    const key = (p && p.group) || "";
    if (!byKey.has(key)) { byKey.set(key, []); keys.push(key); }
    byKey.get(key).push(p);
  });
  const rank = (k) => {
    const i = Array.isArray(order) ? order.indexOf(k) : -1;
    return i < 0 ? 999 : i;
  };
  keys.sort((a, b) => rank(a) - rank(b));
  return keys.map((k) => `<section class="partner-group"${k ? ` data-group="${esc(k)}"` : ""}>${k ? `<h3 class="partner-group-title">${esc(k)}</h3>` : ""}<div class="grid">${byKey.get(k).map(partnerCardHtml).join("")}</div></section>`).join("");
}

async function initPartners() {
  const section = $("partnerSection");
  const wrap = $("partnerCards");
  if (!section || !wrap) return;
  try {
    const res = await fetch("hub-partners.json", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const items = Array.isArray(data.products) ? data.products : [];
    if (!items.length) return;
    if (items.some((p) => p && p.group)) {
      wrap.classList.add("partner-groups");
      wrap.innerHTML = partnerGroupsHtml(items, data.group_order);
    } else {
      wrap.innerHTML = items.map(partnerCardHtml).join("");
    }
    const disc = $("partnerDisc");
    if (disc) disc.innerHTML = (data.disclosures || []).map((t) => "※ " + esc(t)).join("<br>");
    section.hidden = false;
    // 2026-12-29 FC — 노출 비콘(탭당 1회) + 카드 클릭 비콘(이동을 막지 않는다)
    items.forEach((p) => flyerViewOnce(p && p.slug));
    wrap.addEventListener("click", (ev) => {
      const card = ev.target && ev.target.closest ? ev.target.closest("a.partner-card") : null;
      if (card) flyerBeacon(card.dataset.slug, "hub_click");
    });
  } catch (e) {
    console.warn("제휴 추천 로드 실패 — 섹션 숨김", e);
  }
}
initPartners();
