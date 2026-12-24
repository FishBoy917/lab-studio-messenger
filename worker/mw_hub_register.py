# -*- coding: utf-8 -*-
"""mw_hub_register.py — 업로드 성공 시 자체 허브(commerce_products) 자동 등록 (2026-12-25 SHP)

흐름: mp4_reviews.status='approved' → 업로드(uploaded) 성공 → mw_a1_followup._run_approved 가
      register_hub_product(db, row, res) 를 부른다.
- 대상: 쇼핑 2채널(comma·commafinds) 캐비넷 제휴 행 + 업로드 성공(mode='uploaded') + 제휴 추적 링크
        (link.coupang.com/… 또는 s.click.aliexpress.com/…)
- slug: 'cab-' + 캐비넷 페이지 id(하이픈 제거 32자) → 같은 상품을 다시 올려도 같은 행을 update(idempotent).
- 실패해도 업로드·홍보 후속을 막지 않는다(예외는 WARN 로그만 · 반환 {'ok': False}).

연결: worker/mw_a1_followup.py (_run_approved) · worker/mw_upload.py (제휴 링크 발급)
"""
from __future__ import annotations

import json
import re

from mw_channel_config import affiliate_platform
from mw_core import lit, log
from mw_upload import public_origin

HUB_CHANNELS = ("comma", "commafinds")
HUB_PLATFORM = {"comma": "coupang", "commafinds": "aliexpress"}   # 채널-몰 짝(국내=쿠팡 · 직구=알리)
HUB_SOURCE = "cabinet-upload"
# 자체 허브 상세페이지에 그대로 내보내면 안 되는 내부 표기(제휴용·옵션 …·이미지 200…·원가 등) — mw_a1_producer._COMMA_INTERNAL_SPEC_RE 와 같은 규칙.
_HUB_SPEC_DROP_RE = re.compile(
    r"^(?:제휴용|사입용|직구용|도매용|옵션(?:\s|$)|이미지\s*\d|평점\s*\d|상품평\s*\d|리뷰\s*\d|배송|무료배송|원가|도매가|기준가)|"
    r"(?:무료배송|HTTP\s*200|이미지\s*\d+\s*장|\d[\d,]*\s*원\s*(?:\(|$))")


def hub_slug(page_id: str) -> str:
    """캐비넷 페이지 id → 자체 허브 slug('cab-' + 하이픈 제거 id). 같은 상품은 언제나 같은 slug."""
    key = re.sub(r"[^a-f0-9]", "", str(page_id or "").lower())
    if len(key) < 8:
        return ""
    return ("cab-" + key)[:60]


def _hub_images(detail: dict) -> list:
    """캐비넷 detail.images → 허브 표시 경로(hub-img/<파일명>) 목록(서버 경로의 파일명만 쓴다)."""
    out = []
    for im in (detail.get("images") or []):
        src = str((im or {}).get("src") if isinstance(im, dict) else im or "").strip()
        if not src:
            continue
        name = src.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not name:
            continue
        rel = "hub-img/" + name
        if rel not in out:
            out.append(rel)
    return out[:8]


def _public_specs(specs) -> list:
    out = []
    for x in (specs or []):
        s = str(x or "").strip()
        if s and not _HUB_SPEC_DROP_RE.search(s) and s not in out:
            out.append(s[:120])
    return out[:12]


def _texts(values, limit: int = 8) -> list:
    out = []
    for x in (values or []):
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s[:120])
    return out[:limit]


def _int_or_none(value):
    if value in (None, ""):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def build_hub_product(row: dict, upload: dict | None = None) -> dict:
    """mp4_reviews 행(meta.cabinet 스냅샷) + 업로드 결과 → commerce_products 1행 값. 대상 아니면 {}."""
    channel = str((row or {}).get("channel") or "").strip()
    if channel not in HUB_CHANNELS:
        return {}
    if str((upload or {}).get("mode") or "") != "uploaded":   # dry_run·실패는 허브에 올리지 않는다
        return {}
    meta = (row or {}).get("meta")
    meta = meta if isinstance(meta, dict) else {}
    cab = meta.get("cabinet")
    cab = cab if isinstance(cab, dict) else {}
    detail = cab.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    page_id = str(cab.get("page_id") or detail.get("cabinet_page_id") or "").strip()
    slug = hub_slug(page_id)
    link = str(meta.get("link") or detail.get("link") or "").strip()
    platform = affiliate_platform(link)
    is_tracking = link.startswith("https://link.coupang.com/") or link.startswith("https://s.click.aliexpress.com/")
    want_platform = HUB_PLATFORM.get(channel, "")
    if not slug or not want_platform or platform != want_platform or not is_tracking:
        return {}      # 제휴 추적 링크가 아니거나 채널-몰 짝(국내=쿠팡 · 직구=알리)이 틀리면 허브에 싣지 않는다
    info = detail.get("product_info")
    info = info if isinstance(info, dict) else {}
    title = str(detail.get("topic") or cab.get("title") or "").strip()[:240]
    if not title:
        return {}
    price = _int_or_none(detail.get("price") if detail.get("price") not in (None, "") else cab.get("price"))
    cost = _int_or_none(detail.get("cost"))
    ship_raw = info.get("shipping_fee") if info.get("shipping_fee") not in (None, "") else detail.get("shipping_fee")
    ship = _int_or_none(ship_raw)
    ev = {"cabinet_page_id": page_id, "review_id": str((row or {}).get("id") or ""),
          "video_id": str((upload or {}).get("video_id") or ""),
          "youtube_url": str((upload or {}).get("url") or ""), "registered_by": "upload"}
    note = str(detail.get("sourcing_evidence") or "").strip()
    if note:
        ev["note"] = note[:400]
    return {
        "slug": slug, "channel": channel, "emoji": "", "title": title,
        "subtitle": str(detail.get("hook") or cab.get("hook") or "").strip()[:200],
        "price": price, "shipping_fee": ship,
        "shipping_days": str(detail.get("delivery_days") or info.get("delivery_days") or "").strip()[:80],
        "images": _hub_images(detail), "specs": _public_specs(info.get("specs")),
        "selling_points": _texts(info.get("selling_points")), "cautions": _texts(info.get("cautions")),
        "origin": public_origin(detail.get("origin")) or public_origin(info.get("origin")),   # 정제 후 빈 값이면 다음 후보로
        "affiliate_url": link, "affiliate_platform": platform,
        "detail_status": "full", "sort_order": 0, "source": HUB_SOURCE, "badge": "",
        "cost": cost, "sourcing_evidence": ev, "category": None,
    }


def hub_upsert_sql(p: dict) -> str:
    """commerce_products upsert — slug 충돌 시 update + active=true (이미지·스펙·원가는 빈 값이면 기존 유지)."""
    def j(v):
        return lit(json.dumps(v, ensure_ascii=False)) + "::jsonb"

    def n(v):
        return "null" if v is None else str(int(v))

    price = p.get("price")
    return (
        "insert into public.commerce_products "
        "(slug, channel, emoji, title, subtitle, price, original_price, shipping_fee, shipping_days, "
        "images, specs, selling_points, cautions, origin, affiliate_url, affiliate_platform, "
        "detail_status, active, sort_order, source, badge, cost, sourcing_evidence, category) values ("
        + lit(p["slug"]) + ", " + lit(p["channel"]) + ", " + lit(p["emoji"]) + ", " + lit(p["title"]) + ", "
        + lit(p["subtitle"]) + ", " + n(price) + ", " + n(price) + ", " + n(p.get("shipping_fee")) + ", "
        + lit(p["shipping_days"]) + ", " + j(p["images"]) + ", " + j(p["specs"]) + ", "
        + j(p["selling_points"]) + ", " + j(p["cautions"]) + ", " + lit(p["origin"]) + ", "
        + lit(p["affiliate_url"]) + ", " + lit(p["affiliate_platform"]) + ", " + lit(p["detail_status"]) + ", true, "
        + str(int(p["sort_order"])) + ", " + lit(p["source"]) + ", " + lit(p["badge"]) + ", " + n(p.get("cost")) + ", "
        + j(p["sourcing_evidence"]) + ", " + ("null" if p.get("category") is None else lit(p["category"])) + ") "
        "on conflict (slug) do update set channel = excluded.channel, title = excluded.title, "
        "subtitle = excluded.subtitle, price = excluded.price, original_price = excluded.original_price, "
        "shipping_fee = excluded.shipping_fee, shipping_days = excluded.shipping_days, "
        "images = case when jsonb_array_length(excluded.images) > 0 then excluded.images else public.commerce_products.images end, "
        "specs = case when jsonb_array_length(excluded.specs) > 0 then excluded.specs else public.commerce_products.specs end, "
        "selling_points = excluded.selling_points, cautions = excluded.cautions, "
        "origin = case when excluded.origin <> '' then excluded.origin else public.commerce_products.origin end, "
        "affiliate_url = excluded.affiliate_url, affiliate_platform = excluded.affiliate_platform, "
        "detail_status = excluded.detail_status, active = true, source = excluded.source, badge = excluded.badge, "
        "cost = coalesce(excluded.cost, public.commerce_products.cost), "
        "sourcing_evidence = coalesce(public.commerce_products.sourcing_evidence, '{}'::jsonb) || excluded.sourcing_evidence, "
        "updated_at = now() "
        "returning id::text as id, slug"
    )


def existing_hub_slug(db, channel: str, affiliate_url: str) -> str:
    """같은 채널·같은 제휴 링크로 이미 올라가 있는 허브 행(수동 등록 포함)의 slug — 있으면 그 행을 갱신해 중복 카드를 막는다."""
    if not affiliate_url:
        return ""
    try:
        res = db.q("select slug from public.commerce_products where channel = " + lit(str(channel or ""))
                   + " and affiliate_url = " + lit(str(affiliate_url)) + " limit 1")
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(res, list) and res and isinstance(res[0], dict):
        return str(res[0].get("slug") or "").strip()
    return ""


def register_hub_product(db, row: dict, upload: dict | None = None) -> dict:
    """업로드 성공 직후 자체 허브 등록(멱등 upsert). 실패해도 예외를 던지지 않는다 → {'ok', 'slug', ...}.
    같은 제휴 링크의 기존 허브 행(수동 등록 예: comma-crnk-pickleball)이 있으면 그 slug 로 갱신한다(중복 카드 방지)."""
    try:
        p = build_hub_product(row, upload)
        if not p:
            return {"ok": False, "skipped": True, "slug": "", "reason": "대상 아님"}
        same = existing_hub_slug(db, p["channel"], p["affiliate_url"])
        if same:
            p["slug"] = same
        res = db.q(hub_upsert_sql(p))
        ok = bool(res)
        log("INFO" if ok else "WARN",
            f"자체 허브 {'등록 완료' if ok else '등록 응답 없음'} {p['slug']} · {p['channel']} · {p['title'][:40]}"
            + (" (기존 행 갱신)" if same else ""))
        return {"ok": ok, "slug": p["slug"]}
    except Exception as error:  # noqa: BLE001 - 허브 등록 실패가 업로드·홍보 후속을 막지 않는다
        log("WARN", f"자체 허브 등록 실패 {str((row or {}).get('id') or '')[:8]}: {type(error).__name__}: {str(error)[:160]}")
        return {"ok": False, "slug": "", "error": str(error)[:200]}
