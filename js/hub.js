/* js/hub.js — 채널별 전문몰 자체 허브 (hub.html) 2026-12-19
   ?ch=<channel> → 그 채널 상품만 · ?ch=<channel>&p=<slug> → 상품 상세페이지 딥링크
   데이터: Supabase RPC get_commerce_products(anon 공개 키) → 실패 시 hub-data.json 정적 폴백 */
const SUPABASE_URL = "https://odqxvjmllpmpbqgrdeyv.supabase.co";
const SUPABASE_KEY = "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk";
const INPOCK_URL = "https://link.inpock.co.kr/life.market";

const CHANNEL_ORDER = ["comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak"];
const CHANNELS = {
  comma: { name: "쉼표의자리", handle: "@comma.seat", tagline: "원룸·자취 살림꿀템만 모은 전문몰", emoji: "🛋️", color: "#e07a1f" },
  commafinds: { name: "쉼표 직구템", handle: "@alzzajikgu", tagline: "직구 살림꿀템만 모은 전문몰", emoji: "🛒", color: "#1f8a70" },
  vector: { name: "벡터 라이더 랩", handle: "", tagline: "배달 라이더가 실제 쓰는 용품만 모은 전문몰", emoji: "🛵", color: "#c99700" },
  lighthouse: { name: "등대지기", handle: "", tagline: "어르신 안전·생활용품만 모은 전문몰", emoji: "🏮", color: "#8a4b32" },
  gakkeum: { name: "오늘의 한 장", handle: "", tagline: "생활 카드뉴스 채널 — 소개할 상품을 준비 중입니다", emoji: "📰", color: "#3e8e41" },
  nyunkkambbak: { name: "눈깜빡", handle: "", tagline: "착시·실험 채널 — 소개할 상품을 준비 중입니다", emoji: "👀", color: "#c9a000" },
};
const PLATFORM_LABEL = { coupang: "쿠팡", aliexpress: "알리", other: "구매처" };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const won = (n) => (n === null || n === undefined || n === "") ? "" : Number(n).toLocaleString("ko-KR") + "원";
const discountPct = (p) => (p.price && p.original_price && p.original_price > p.price) ? Math.floor((1 - p.price / p.original_price) * 100) : 0;

let PRODUCTS = [];
let meta = CHANNELS;
let openedFromPush = false;
let gallery = { images: [], index: 0 };

async function loadData() {
  try {
    const res = await fetch(`${SUPABASE_URL}/rest/v1/rpc/get_commerce_products`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY },
      body: JSON.stringify({ p_channel: null }),
    });
    if (!res.ok) throw new Error("RPC " + res.status);
    const data = await res.json();
    if (!data || !Array.isArray(data.products)) throw new Error("empty");
    return data.products;
  } catch (e) {
    console.warn("RPC 실패 → hub-data.json 폴백", e);
    const res = await fetch("hub-data.json", { cache: "no-cache" });
    const data = await res.json();
    if (data.channels) meta = { ...CHANNELS, ...data.channels };
    return data.products || [];
  }
}

function currentParams() {
  const p = new URLSearchParams(location.search);
  return { ch: (p.get("ch") || "").toLowerCase(), slug: p.get("p") || "" };
}

function sortProducts(list) {
  return [...list].sort((a, b) => {
    const fa = a.detail_status === "full" ? 0 : 1, fb = b.detail_status === "full" ? 0 : 1;
    return fa - fb || (a.sort_order || 0) - (b.sort_order || 0) || String(a.slug).localeCompare(String(b.slug));
  });
}

function render() {
  const { ch, slug } = currentParams();
  const validCh = CHANNEL_ORDER.includes(ch) ? ch : "";
  if (validCh) {
    renderStore(validCh);
    $("landing").hidden = true; $("store").hidden = false;
    if (slug) {
      const prod = PRODUCTS.find((p) => p.slug === slug);
      if (prod) openDetail(prod, false);
    } else {
      closeDetail(false);
    }
  } else {
    closeDetail(false);
    renderLanding();
    $("landing").hidden = false; $("store").hidden = true;
  }
  window.scrollTo({ top: 0 });
}

function renderLanding() {
  const cards = $("channelCards");
  cards.innerHTML = CHANNEL_ORDER.map((ch) => {
    const c = meta[ch] || CHANNELS[ch] || { name: ch, tagline: "", emoji: "🛍️" };
    const count = PRODUCTS.filter((p) => p.channel === ch).length;
    return `<button class="channel-card" type="button" data-ch="${esc(ch)}">
      <span class="cc-emoji" aria-hidden="true">${esc(c.emoji || "🛍️")}</span>
      <span class="cc-text">
        <span class="cc-name">${esc(c.name)}</span>
        <span class="cc-tag">${esc(c.tagline || "")}</span>
      </span>
      <span class="cc-count">상품 ${count}개</span>
      <span class="cc-arrow" aria-hidden="true">›</span>
    </button>`;
  }).join("");
  cards.querySelectorAll("[data-ch]").forEach((el) => el.addEventListener("click", () => go({ ch: el.dataset.ch })));
}

function renderStore(ch) {
  const c = meta[ch] || CHANNELS[ch] || { name: ch, tagline: "", emoji: "🛍️" };
  const list = sortProducts(PRODUCTS.filter((p) => p.channel === ch));
  $("storeTitle").innerHTML = `<span class="st-emoji" aria-hidden="true">${esc(c.emoji || "🛍️")}</span><span>${esc(c.name)} <span class="st-count">상품 ${list.length}개</span></span>`;
  $("storeTagline").textContent = c.tagline || "";
  $("channelChips").innerHTML = CHANNEL_ORDER.map((key) => {
    const m = meta[key] || CHANNELS[key] || { name: key };
    return `<button class="chip ${key === ch ? "active" : ""}" type="button" data-ch="${esc(key)}">${esc(m.emoji || "")} ${esc(m.name)}</button>`;
  }).join("");
  $("channelChips").querySelectorAll("[data-ch]").forEach((el) => el.addEventListener("click", () => go({ ch: el.dataset.ch })));

  const grid = $("grid");
  grid.innerHTML = list.map(cardHtml).join("");
  grid.querySelectorAll("[data-slug]").forEach((el) => el.addEventListener("click", () => {
    const prod = PRODUCTS.find((p) => p.slug === el.dataset.slug);
    if (prod) openDetail(prod, true);
  }));
  const empty = $("storeEmpty");
  if (!list.length) { empty.hidden = false; empty.textContent = "이 채널은 아직 소개할 상품을 준비 중입니다."; }
  else empty.hidden = true;
}

function cardHtml(p) {
  const off = discountPct(p);
  const platform = p.affiliate_platform || "coupang";
  const badges = [];
  if (p.detail_status === "full") badges.push('<span class="badge full">상세페이지</span>');
  if (platform === "coupang" || platform === "aliexpress") badges.push(`<span class="badge ${esc(platform)}">${esc(PLATFORM_LABEL[platform])}</span>`);
  const priceHtml = p.price != null
    ? `<span class="price">${won(p.price)}</span>${off ? `<span class="orig">${won(p.original_price)}</span><span class="off">${off}%</span>` : ""}`
    : `<span class="price-unknown">가격은 구매 페이지에서 확인</span>`;
  return `<button class="card" type="button" data-slug="${esc(p.slug)}">
    <span class="thumb-wrap">
      ${p.images && p.images[0] ? `<img class="thumb" src="${esc(p.images[0])}" alt="${esc(p.title)}" loading="lazy">` : ""}
      <span class="badges">${badges.join("")}</span>
    </span>
    <span class="body">
      <span class="title">${p.emoji ? esc(p.emoji) + " " : ""}${esc(p.title)}</span>
      ${p.subtitle ? `<span class="sub">${esc(p.subtitle)}</span>` : ""}
      <span class="pricing">${priceHtml}</span>
    </span>
  </button>`;
}

function openDetail(p, push) {
  const ch = p.channel;
  if (push) {
    const url = `?ch=${encodeURIComponent(ch)}&p=${encodeURIComponent(p.slug)}`;
    history.pushState({ hubDetail: true }, "", url);
    openedFromPush = true;
  }
  $("detailBody").innerHTML = detailHtml(p);
  $("detailBuyBar").innerHTML = buyBarHtml(p);
  gallery = { images: p.images || [], index: 0 };
  bindDetail(p);
  const d = $("detail");
  d.hidden = false;
  document.body.style.overflow = "hidden";
  $("detailSheet").scrollTop = 0;
}

function closeDetail(push) {
  const d = $("detail");
  if (d.hidden) return;
  d.hidden = true;
  document.body.style.overflow = "";
  if (push && openedFromPush) {
    openedFromPush = false;
    history.back();
  } else if (push) {
    const { ch } = currentParams();
    history.replaceState({}, "", ch ? `?ch=${encodeURIComponent(ch)}` : location.pathname);
    render();
  }
}

function detailHtml(p) {
  const off = discountPct(p);
  const platform = p.affiliate_platform || "coupang";
  const images = p.images || [];
  const galleryHtml = images.length ? `
    <div class="gallery">
      <div class="gallery-main">
        <img id="galleryMain" src="${esc(images[0])}" alt="${esc(p.title)}">
        ${images.length > 1 ? `<button class="gallery-nav prev" type="button" data-gal="-1" aria-label="이전 이미지">‹</button>
        <button class="gallery-nav next" type="button" data-gal="1" aria-label="다음 이미지">›</button>` : ""}
      </div>
      ${images.length > 1 ? `<div class="gallery-thumbs">${images.map((src, i) => `<button type="button" data-thumb="${i}" class="${i === 0 ? "active" : ""}"><img src="${esc(src)}" alt="상세 이미지 ${i + 1}" loading="lazy"></button>`).join("")}</div>` : ""}
    </div>` : "";

  const points = (p.selling_points || []);
  const specs = p.specs || {};
  const specKeys = Object.keys(specs).filter((k) => specs[k] !== "" && specs[k] != null);
  const cautions = (p.cautions || []);

  return `<div class="d-top">
    ${galleryHtml}
    <div class="d-info">
      <div class="d-head">
        <h1 id="detailTitle">${p.emoji ? esc(p.emoji) + " " : ""}${esc(p.title)}</h1>
        ${p.subtitle ? `<p class="d-sub">${esc(p.subtitle)}</p>` : ""}
        <div class="d-price-row">
          ${p.price != null ? `<span class="d-price">${won(p.price)}</span>` : `<span class="d-price" style="font-size:18px">가격은 구매 페이지에서 확인</span>`}
          ${off ? `<span class="d-orig">${won(p.original_price)}</span><span class="d-off">${off}% 할인</span>` : ""}
        </div>
        <div class="d-meta">${p.shipping_days ? "배송 " + esc(p.shipping_days) : ""}${p.shipping_days && p.shipping_fee === 0 ? " · " : ""}${p.shipping_fee === 0 ? "무료배송" : (p.shipping_fee ? "배송비 " + won(p.shipping_fee) : "")} ${(p.shipping_days || p.shipping_fee != null) ? " · " : ""}구매처: ${esc(PLATFORM_LABEL[platform] || platform)} · 가격·배송은 구매처 기준</div>
      </div>
    </div>
  </div>

  ${points.length ? `<section class="d-section"><h2>핵심 소구점</h2><ol class="points">${points.map((t, i) => `<li><span class="num">${i + 1}</span><span>${esc(t)}</span></li>`).join("")}</ol></section>` : ""}
  ${specKeys.length ? `<section class="d-section"><h2>상세 스펙</h2><table class="spec-table"><tbody>${specKeys.map((k) => `<tr><th>${esc(k)}</th><td>${esc(typeof specs[k] === "string" ? specs[k] : JSON.stringify(specs[k]))}</td></tr>`).join("")}</tbody></table></section>` : ""}
  ${cautions.length ? `<section class="d-section"><h2>주의사항</h2><ul class="cautions">${cautions.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></section>` : ""}
  ${p.origin ? `<p class="d-origin">인증·원산지: ${esc(p.origin)}</p>` : ""}
  ${p.detail_status !== "full" ? `<div class="d-notice">이 상품의 상세 스펙·소구점은 소싱 보강 예정입니다. 가격·옵션·배송 정보는 구매 페이지에서 확인하세요.</div>` : ""}
  <div class="d-notice">전체 상품은 종합몰 <a href="${INPOCK_URL}" target="_blank" rel="noopener" style="text-decoration:underline">life.market</a>에서도 볼 수 있습니다.</div>
  <p class="d-sources">※ 이 페이지는 쿠팡 파트너스 및 알리익스프레스 어필리에이트 활동의 일환으로, 구매가 이루어지면 일정액의 수수료를 제공받습니다.${p.source ? `<br>데이터 출처: ${esc(p.source)}` : ""}</p>`;
}

function buyBarHtml(p) {
  const platform = PLATFORM_LABEL[p.affiliate_platform] || "구매처";
  return `<a class="buy-btn" href="${esc(p.affiliate_url)}" target="_blank" rel="sponsored nofollow noopener">${esc(platform)}에서 바로 구매하기 →</a>
    <p class="buy-note">쿠팡 파트너스·알리익스프레스 어필리에이트 활동으로 일정액의 수수료를 받습니다. 가격·배송은 구매처 기준입니다.</p>`;
}

function bindDetail(p) {
  const body = $("detailBody");
  body.querySelectorAll("[data-gal]").forEach((el) => el.addEventListener("click", () => stepGallery(Number(el.dataset.gal))));
  body.querySelectorAll("[data-thumb]").forEach((el) => el.addEventListener("click", () => setGallery(Number(el.dataset.thumb))));
  body.querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", () => closeDetail(true)));
  $("detailSheet").querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", () => closeDetail(true)));
}

function setGallery(i) {
  if (!gallery.images.length) return;
  gallery.index = (i + gallery.images.length) % gallery.images.length;
  const main = $("galleryMain");
  if (main) main.src = gallery.images[gallery.index];
  document.querySelectorAll(".gallery-thumbs [data-thumb]").forEach((el, idx) => el.classList.toggle("active", idx === gallery.index));
}
function stepGallery(delta) { setGallery(gallery.index + delta); }

function go(next) {
  if (next.ch) {
    history.pushState({}, "", `?ch=${encodeURIComponent(next.ch)}`);
    openedFromPush = false;
    render();
  } else {
    history.pushState({}, "", location.pathname);
    render();
  }
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDetail(true); });
window.addEventListener("popstate", () => { openedFromPush = false; render(); });

async function init() {
  try {
    PRODUCTS = await loadData();
    $("loading").hidden = true;
    $("backToChannels").addEventListener("click", () => go({}));
    render();
  } catch (e) {
    console.error(e);
    $("loading").hidden = true;
    const err = $("error");
    err.hidden = false;
    err.textContent = "상품 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.";
  }
}
init();
