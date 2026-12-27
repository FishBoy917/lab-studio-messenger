/* js/hub-partners.js — 제휴 추천(오늘의집·텐핑) 정적 섹션 (2026-12-27)
   데이터: hub-partners.json · 기존 채널별 전문몰(hub.js · Supabase RPC)과 분리된 별도 섹션 */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function partnerCardHtml(p) {
  const lines = Array.isArray(p.summary) ? p.summary : [p.summary].filter(Boolean);
  const badges = ['<span class="badge ad">광고</span>'];
  if (p.platform_label) badges.push(`<span class="badge platform">${esc(p.platform_label)}</span>`);
  return `<a class="card partner-card" href="${esc(p.affiliate_url)}" target="_blank" rel="sponsored nofollow noopener">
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
    wrap.innerHTML = items.map(partnerCardHtml).join("");
    const disc = $("partnerDisc");
    if (disc) disc.innerHTML = (data.disclosures || []).map((t) => "※ " + esc(t)).join("<br>");
    section.hidden = false;
  } catch (e) {
    console.warn("제휴 추천 로드 실패 — 섹션 숨김", e);
  }
}
initPartners();
