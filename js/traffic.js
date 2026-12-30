/* =====================================================================
   traffic.js — 📊 채널 트래픽 탭 렌더링
   연결: data.js(refreshAll→renderTraffic) · tabs.js(setTab('traffic')) · #tr-snap 변경 이벤트
   2026-12-30 US — 전단지 제휴 요약 1칸(FC-4)은 🧾 전단지 탭으로 일원화해 제거(이 탭은 채널만 보여 준다)
   2026-12-30 YL — 위 유튜브 6줄 막대(#tr-yt-links) 제거 → 채널 카드 제목 옆 작은 3D 버튼(열기 ↗ · ch.channel_id)
   2026-12-31 CD1 — 1차 정리·디자인: 제휴 수익 1장(쿠팡+알리 합침) · 변동 0 칩 숨김 · 롱폼(L) 0 숨김 ·
                      큰 숫자 27px · 초록/회색/파랑 뜻 고정
   ===================================================================== */
import { $, state, shortWhen, supabase } from './core.js';
import { refreshAll } from './data.js?v=70';
import { kstInfo, kstTodayKey, kstLabel, pickBaseRow, channelViews, gainedTotal, deltaChip, gainedViews, publishedAge, viewBand, viewBandBg, num0, renderTrafficEval, renderChannelCounts } from './traffic-util.js?v=3';


export function renderTraffic() {
  const rows = state.trafficList.length ? state.trafficList : (state.traffic ? [state.traffic] : []);
  const snap = rows[0] || state.traffic;
  const payload = snap?.payload ?? null;
  const root = $("tr-channels");
  const num = (v) => Number(v || 0);

  // 상품 수·SNS 게시 수는 스냅샷과 무관한 별도 표라, 스냅샷이 없어도 먼저 그린다.
  renderChannelCounts();

  if (!payload) {
    const headEl = $("tr-headmeta");
    if (headEl) headEl.textContent = "";
    for (const [id, v] of [["tr-views", "-"], ["tr-revenue", "-"], ["tr-ali-sub", "-"]]) $(id).textContent = v;
    $("tr-views-sub").textContent = "-";
    $("tr-views-delta")?.replaceChildren();
    $("tr-ali-delta")?.replaceChildren();
    const noBase = $("tr-baseline");
    if (noBase) { noBase.textContent = ""; noBase.classList.add("hidden"); }
    $("tr-eval")?.classList.add("hidden");
    $("tr-note")?.classList.add("hidden");
    root.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "iot-empty";
    empty.textContent = "아직 트래픽 스냅샷이 없습니다.";
    root.append(empty);
    $("tab-traffic-badge").textContent = "";
    return;
  }

  const channels = payload.channels || [];
  // 채널 카드는 구독자 수 내림차순, 같으면 채널 총 조회수(영상 조회 합) 내림차순으로 놓는다.
  const chViewSum = (c) => (c.videos || []).reduce((a, v) => a + num(v.views), 0);
  channels.sort((a, b) => (num(b.subs_total) - num(a.subs_total)) || (chViewSum(b) - chViewSum(a)));
  // D+N 배지의 기준일 = 지금 보고 있는 스냅샷 날짜 (없을 때만 오늘)
  const baseKey = kstInfo(snap?.captured_at)?.key || kstTodayKey();
  const allViews = channels.flatMap((c) => (c.videos || []).map((v) => num(v.views)));
  const maxViews = Math.max(1, ...allViews);
  const totalViews = allViews.reduce((a, b) => a + b, 0);
  const subsTotal = channels.reduce((a, c) => a + num(c.subs_total), 0);

  $("tr-views").textContent = totalViews.toLocaleString("ko-KR");
  $("tr-views-sub").textContent = `${channels.length}채널 조회 · 구독자 합계 ${subsTotal}명`;


  // 전일 같은 시간대(없으면 같은 날 직전) 대비 증감
  const base = pickBaseRow(rows, snap);
  const baseViews = base ? channelViews(base.row.payload) : null;
  const baseLabel = base ? base.label : "";
  // 비교 기준은 카드마다 반복하지 않고 상단 바에 한 번만 적는다(카드 안엔 ▲/▼/신규만).
  const baseChipEl = $("tr-baseline");
  if (baseChipEl) {
    baseChipEl.textContent = base ? `vs ${baseLabel}` : "비교 없음";
    baseChipEl.classList.toggle("off", !base);
    baseChipEl.classList.remove("hidden");
  }
  const deltaBox = $("tr-views-delta");
  if (deltaBox) {
    deltaBox.replaceChildren(base
      ? deltaChip(gainedTotal(payload, base.row.payload))
      : deltaChip(null, "", "—"));
  }

  const partners = payload.partners || {};
  const al = partners.aliexpress || {};
  const cp = partners.coupang || {};
  // 2026-12-31 CD1 — 2026-12-26 TOP4의 쿠팡 파트너스 + 알리 제휴 두 카드를 '제휴 수익' 1장으로 합침.
  //   큰 숫자 = 확정 수익(쿠팡 파트너스 화면 확인값·원 · 0이면 회색, 값 있으면 초록) /
  //   작은 보조 줄 = 알리 예상 수익·주문 건수·정산 상태(예상 수익엔 초록 금지 → 파랑).
  const confirmed = num(cp.revenue_krw);
  const revEl = $("tr-revenue");
  if (revEl) {
    revEl.textContent = `${confirmed.toLocaleString("ko-KR")}원`;
    revEl.classList.toggle("val-ok", confirmed > 0);
    revEl.classList.toggle("val-muted", !(confirmed > 0));
    revEl.title = "확정 수익 = 쿠팡 파트너스 화면 확인값(원) · 알리 주문은 정산 전이라 예상으로만 보여요";
  }
  const aliSynced = Boolean(al.updated_at);
  const aliSettled = num(al.settled_usd);
  const aliSubEl = $("tr-ali-sub");
  if (aliSubEl) {
    aliSubEl.textContent = aliSynced
      ? `예상 $${num(al.est_usd).toFixed(2)} · ${num(al.orders)}건 · ${aliSettled > 0 ? `정산 완료 $${aliSettled.toFixed(2)}` : "정산 전"}`
      : "알리 자동 집계 대기";
    aliSubEl.title = aliSynced
      ? `알리 주문 자동 집계 · ${kstLabel(al.updated_at)} 갱신 · 외부 클릭 수는 알리 API에 없어 표시하지 않아요`
      : "알리 주문 자동 집계는 09·14·20시 대시보드에서 갱신돼요";
  }

  // 제휴 카드 증감 — 기준은 같은 비교 스냅샷(전일 같은 시간대 → 없으면 직전)이고, 알리 자동 집계 스냅샷끼리만 비교한다.
  const prevPartners = base ? (base.row.payload?.partners || null) : null;
  const subNote = (label, nowVal, prevVal, fmt) => {
    const diff = num(nowVal) - num(prevVal);
    if (!diff) return null;
    const i = document.createElement("i");
    i.className = `delta-sub ${diff > 0 ? "up" : "down"}`;
    i.textContent = `${label} ${diff > 0 ? "▲" : "▼"} ${fmt(diff)}`;
    return i;
  };
  const paintPartner = (id, nowRow, prevRow, field, subs) => {
    const el = $(id);
    if (!el) return;
    if (!base) { el.replaceChildren(deltaChip(null, "", "—")); return; }
    if (!prevRow) { el.replaceChildren(deltaChip(null, "", "—")); return; }
    const chip = deltaChip(num(nowRow[field]) - num(prevRow[field]));
    for (const sub of subs) if (sub) chip.append(sub);   // 보조 지표는 같은 줄에 작게 붙인다
    el.replaceChildren(chip);
  };

  // 알리 제휴 — 자동 집계 스냅샷끼리만 주문 건수 증감 + 예상 수익 변동을 붙인다(옛 수동값 스냅샷과는 비교하지 않는다).
  const prevAli = prevPartners?.aliexpress;
  if (aliSynced && prevAli && prevAli.updated_at) {
    paintPartner("tr-ali-delta", al, prevAli, "orders", [
      subNote("예상수익", al.est_usd, prevAli.est_usd, (d) => `${d > 0 ? "+" : "-"}$${Math.abs(d).toFixed(2)}`)
    ]);
  } else {
    $("tr-ali-delta")?.replaceChildren();
  }

  const captured = payload.captured_at || snap?.captured_at;
  const headEl = $("tr-headmeta");
  if (headEl) headEl.textContent = captured ? `${shortWhen(captured)} 기준${payload.source ? ` · ${String(payload.source || "").replace(/\s*·?\s*Supabase\s*스케줄\s*\(30분\)/g, "").trim()}` : ""}` : "";

  // 상단 평가 박스 — 긴 note는 아래 '집계 기준·비고'로 접어 중복을 없앤다.
  renderTrafficEval(snap, payload, channels, base, baseViews);
  const noteText = String(payload.note || "").replace(/[^.]*30분[^.]*\.?/g, " ").replace(/\s+/g, " ").trim();
  const noteEl = $("tr-note");
  const noteBody = $("tr-note-body");
  if (noteEl && noteBody) {
    noteBody.textContent = noteText;
    noteEl.classList.toggle("hidden", !noteText);
    noteEl.open = false;
  }
  $("tab-traffic-badge").textContent = "";

  root.replaceChildren();
  for (const ch of channels) {
    const card = document.createElement("div");
    card.className = "ch-card";

    const head = document.createElement("div");
    head.className = "ch-head";
    const nm = document.createElement("strong");
    nm.textContent = ch.name;
    const hd = document.createElement("span");
    hd.textContent = ch.handle || "";
    head.append(nm, hd);
    // 2026-12-30 YL — 채널 카드 제목 옆 작은 3D 바로가기 버튼(↗ · 새 창). 위 6줄 막대(#tr-yt-links)는 없앴다.
    if (ch.channel_id) {
      const open = document.createElement("a");
      open.className = "btn small quick-link ch-open";
      open.href = `https://www.youtube.com/channel/${ch.channel_id}`;
      open.target = "_blank";
      open.rel = "noopener noreferrer";
      open.textContent = "열기 ↗";
      open.title = `${ch.name} 유튜브 채널 열기(새 창)`;
      open.setAttribute("aria-label", `${ch.name} 유튜브 채널 열기(새 창)`);
      head.append(open);
    }
    // 2026-12-31 CD1 — 변동 있을 때만(▲ +1 · ▼ -2 · 신규). 변동이 0인 칩과 비교 없음 칩은 그리지 않는다
    const gained = base ? gainedViews(ch, base.row.payload) : null;
    if (base && (gained === null || gained !== 0)) {
      const chip = deltaChip(gained, "", "신규");
      chip.classList.add("ch-delta");
      head.append(chip);
    }

    const subs = document.createElement("div");
    subs.className = "ch-subs";
    subs.textContent = "구독자";
    const b = document.createElement("b");
    b.textContent = `${num(ch.subs_total)}명`;
    subs.append(b);

    card.append(head, subs);

    const vids = ch.videos || [];
    const chTotal = vids.reduce((a, v) => a + num(v.views), 0);
    for (const v of vids) {
      const box = document.createElement("div");
      box.className = "ch-video";
      const row = document.createElement("div");
      row.className = "vrow";
      const t = document.createElement("span");
      t.className = "vtitle";
      t.textContent = v.title || "영상";
      t.title = v.title || "";
      const vv = document.createElement("span");
      vv.className = "vviews";
      vv.textContent = `${num(v.views).toLocaleString("ko-KR")}회`;
      if (v.kind === "shorts" || v.kind === "long") {
        const k = document.createElement("span");
        k.className = `vkind ${v.kind}`;
        k.textContent = v.kind === "shorts" ? "(S)" : "(L)";   // 2026-12-24: 쇼츠(S) · 롱폼(L) 한 글자 배지
        k.title = (v.kind === "shorts" ? "쇼츠" : "롱폼") + (v.fallback
          ? " · 최근 영상 1편 표시"
          : ` · ${v.duration_sec || 0}초 영상`);
        row.append(k);
      }
      const age = publishedAge(v.published_at, baseKey);
      if (age) {
        const badge = document.createElement("span");
        badge.className = `vage${age.days === 0 ? " fresh" : ""}`;
        badge.textContent = age.label;
        badge.title = `게시 ${age.pub} · 기준 ${baseKey}`;
        row.append(badge);
      }
      row.append(t, vv);
      const bar = document.createElement("div");
      bar.className = "bar";
      const fill = document.createElement("i");
      const pct = Math.max(3, Math.round((num(v.views) / maxViews) * 100));
      fill.style.width = `${pct}%`;
      fill.style.background = viewBandBg(v.views);
      fill.dataset.band = viewBand(v.views).key;
      bar.append(fill);
      box.append(row, bar);
      card.append(box);
    }

    // 1편뿐인 채널은 위 '영상 조회'와 합계가 똑같아 중복 줄이 되므로 2편 이상일 때만 보여 준다.
    if (vids.length >= 2) {
      const total = document.createElement("div");
      total.className = "ch-total";
      const l = document.createElement("span");
      // 2026-12-31 CD1 — 롱폼(L) 0 은 숨긴다(1편 이상일 때만 표시) · 합계는 '합계 N회'
      const shortsN = vids.filter((v) => v.kind === "shorts").length;
      const longN = vids.filter((v) => v.kind === "long").length;
      const parts = [];
      if (shortsN > 0) parts.push(`쇼츠(S) ${shortsN}`);
      if (longN > 0) parts.push(`롱폼(L) ${longN}`);
      l.textContent = parts.length ? `${parts.join(" · ")} 합계` : `영상 ${vids.length}편 합계`;
      const r = document.createElement("b");
      r.textContent = `${chTotal.toLocaleString("ko-KR")}회`;
      total.append(l, r);
      card.append(total);
    }
    root.append(card);
  }
}

let trRefreshing = false;
async function refreshTrafficLive() {
  const btn = $("tr-refresh");
  if (!btn || trRefreshing) return;
  trRefreshing = true; btn.disabled = true; btn.textContent = "⏳ 갱신 중…";
  let ok = false, errMsg = "";
  try {
    for (let i = 0; i < 20; i++) {
      const { data, error } = await supabase.rpc("refresh_channel_traffic");
      if (error) throw error;
      if (data && data.done) { ok = true; break; }
      if (data && data.failed) throw new Error(data.error || "YouTube 응답 실패");
      await new Promise((r) => setTimeout(r, 1500));
    }
    if (!ok) throw new Error("시간 초과 — 잠시 뒤 다시 눌러 주세요");
    await refreshAll();
  } catch (err) { errMsg = err && err.message ? err.message : String(err); }
  btn.disabled = false; btn.textContent = ok ? "✅ 갱신됨" : "⚠ 실패";
  btn.title = ok ? "지금 유튜브에서 6채널 최신 수치를 다시 받아옵니다" : errMsg;
  setTimeout(() => { btn.textContent = "🔄 새로고침"; }, 2000);
  trRefreshing = false;
}
document.addEventListener("click", (e) => { if (e.target && e.target.id === "tr-refresh") refreshTrafficLive(); });
