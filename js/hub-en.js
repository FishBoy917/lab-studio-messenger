/* js/hub-en.js — BlinkIt English hub (hub-en.html) · 2026-12-30
   Data: hub-partners-en.json · static cards, direct outbound affiliate links (no cookies, no beacons).
   If the JSON fails to load, the page stays readable and shows a short message instead of breaking. */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function cardHtml(p) {
  const lines = Array.isArray(p.summary) ? p.summary : [p.summary].filter(Boolean);
  const badges = ['<span class="badge ad">AD</span>'];
  if (p.platform_label) badges.push(`<span class="badge platform">${esc(p.platform_label)}</span>`);
  const orig = p.orig_text ? `<span class="orig">${esc(p.orig_text)}</span>` : "";
  const off = p.off_text ? `<span class="off">${esc(p.off_text)}</span>` : "";
  const note = p.price_note ? `<span class="note">${esc(p.price_note)}</span>` : "";
  const points = lines.length ? `<ul class="points">${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : "";
  return `<article class="card">
    <a class="card-link" href="${esc(p.affiliate_url)}" target="_blank" rel="sponsored nofollow noopener">
      <span class="thumb-wrap">
        ${p.image ? `<img class="thumb" src="${esc(p.image)}" alt="${esc(p.image_alt || p.title)}" decoding="async">` : ""}
        <span class="badges">${badges.join("")}</span>
      </span>
      <span class="body">
        <span class="title">${esc(p.title)}</span>
        ${points}
        <span class="pricing">
          <span class="price">${esc(p.price_text || "")}</span>
          ${orig}${off}
        </span>
        ${note}
        <span class="cta">${esc(p.cta || "View on AliExpress")} <span aria-hidden="true">→</span></span>
      </span>
    </a>
  </article>`;
}

async function initHubEn() {
  const grid = $("productGrid");
  const state = $("picksState");
  const sub = $("picksSub");
  if (!grid || !state) return;
  try {
    const res = await fetch("hub-partners-en.json", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const items = Array.isArray(data.products) ? data.products : [];
    if (sub) sub.textContent = data.subtitle || "";
    if (items.length) {
      const soon = data.coming_soon ? `<div class="coming-soon">${esc(data.coming_soon)}</div>` : "";
      grid.innerHTML = items.map(cardHtml).join("") + soon;
      state.hidden = true;
    } else {
      state.textContent = data.coming_soon || "New finds are on the way — check back soon.";
    }
  } catch (e) {
    console.warn("hub-en: could not load hub-partners-en.json", e);
    state.textContent = "Couldn't load the finds right now. Please refresh the page.";
    state.classList.add("error");
  }
}
initHubEn();
