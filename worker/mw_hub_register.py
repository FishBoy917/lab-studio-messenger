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

import argparse
import io
import json
import os
import re
import urllib.request
from pathlib import Path

from mw_channel_config import affiliate_platform
from mw_core import DB, DEFAULT_REF, REPO_ROOT, lit, log, load_env
from mw_upload import public_origin

HUB_CHANNELS = ("comma", "commafinds")
HUB_PLATFORM = {"comma": "coupang", "commafinds": "aliexpress"}   # 채널-몰 짝(국내=쿠팡 · 직구=알리)
HUB_SOURCE = "cabinet-upload"
# 2026-12-25 SHP — 자체 허브 사진은 Supabase Storage(mp4-reviews 버킷 commerce/ 아래) 공개 절대 URL 로 싣는다.
#   기존 hub-img/<파일> 상대경로는 GitHub Pages 에 파일이 올라가지 않아 404(UGREEN cab-440670… 4장 · commafinds-2-5000 실측).
STORAGE_BUCKET = "mp4-reviews"
STORAGE_PREFIX = "commerce"
SUPABASE_URL = (os.environ.get("LAB_SUPABASE_URL") or "https://odqxvjmllpmpbqgrdeyv.supabase.co").rstrip("/")
SUPABASE_PUBLISHABLE = (os.environ.get("LAB_SUPABASE_PUBLISHABLE")
                        or "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk")
_IMAGE_CONTENT_TYPE = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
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


def hub_image_key(name: str) -> str:
    """로컬 사진 파일명 → Storage 객체 키('commerce/<파일명>') — 경로 구분자·이상 문자는 '_' 로 바꾼다."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(name or "").strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    if not safe or safe in (".", ".."):
        return ""
    return f"{STORAGE_PREFIX}/{safe}"


def hub_image_file(name: str, detail: dict | None = None) -> Path | None:
    """허브 사진 파일의 로컬 경로 — 캐비넷 detail.images 의 src(서버 절대경로) 우선, 없으면 REPO_ROOT/hub-img/<name>."""
    for im in ((detail or {}).get("images") or []):
        src = str((im or {}).get("src") if isinstance(im, dict) else im or "").strip()
        if src and src.replace("\\", "/").rsplit("/", 1)[-1] == name:
            p = Path(src)
            if p.is_file():
                return p
    p2 = Path(REPO_ROOT) / "hub-img" / name
    return p2 if p2.is_file() else None


def upload_hub_image(path: Path, key: str) -> str:
    """사진 1장 → Supabase Storage 업로드(x-upsert) → 공개 절대 URL. 실패는 예외를 그대로 올린다.
    버킷 allowed_mime_types 가 jpeg/png/mp4 뿐이라 webp 등은 JPEG 로 바꿔 올린다(키도 .jpg) — v1.1(마크 1차 검토)."""
    suffix = path.suffix.lower()
    data = path.read_bytes()
    if suffix not in (".jpg", ".jpeg", ".png"):
        from PIL import Image
        with Image.open(path) as im:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=92)
            data = buf.getvalue()
        key = key.rsplit(".", 1)[0] + ".jpg"
        suffix = ".jpg"
    ctype = _IMAGE_CONTENT_TYPE.get(suffix, "image/jpeg")
    url = f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{key}"
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "apikey": SUPABASE_PUBLISHABLE, "Authorization": "Bearer " + SUPABASE_PUBLISHABLE,
        "Content-Type": ctype, "x-upsert": "true", "User-Agent": "lab-studio-hub/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read()
    return f"{SUPABASE_URL}/storage/v1/object/public/{STORAGE_BUCKET}/{key}"


def publish_hub_images(images: list, detail: dict | None = None) -> list:
    """hub-img/<파일> 표시 경로 → Storage 절대 URL. 이미 절대 URL 인 항목은 그대로 둔다(재업로드·교체 금지 — v1.2).
    로컬 파일이 없거나 업로드가 실패한 사진은 기존 상대경로를 남긴다(fail-open)."""
    out = []
    for rel in (images or []):
        text = str(rel or "").strip()
        if not text.startswith("hub-img/"):      # 상대경로 표시만 업로드 대상 — 절대 URL·빈 값은 손대지 않는다
            out.append(rel)
            continue
        name = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
        key = hub_image_key(name)
        path = hub_image_file(name, detail) if key else None
        if not path:
            out.append(rel)
            continue
        try:
            out.append(upload_hub_image(path, key))
        except Exception as error:  # noqa: BLE001 - 사진 업로드 실패가 허브 등록을 막지 않는다
            log("WARN", f"자체 허브 사진 업로드 실패 {key}: {type(error).__name__}: {str(error)[:120]}")
            out.append(rel)
    return out


def _hub_detail(row: dict) -> dict:
    """mp4_reviews 행 meta.cabinet.detail — 사진 로컬 경로 조회용."""
    meta = (row or {}).get("meta")
    meta = meta if isinstance(meta, dict) else {}
    cab = meta.get("cabinet")
    cab = cab if isinstance(cab, dict) else {}
    detail = cab.get("detail")
    return detail if isinstance(detail, dict) else {}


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
        # 2026-12-25 SHP — 사진 4장을 Storage(commerce/)에 올리고 절대 URL 로 저장한다(hub-img/ 상대경로 → 404 방지)
        p["images"] = publish_hub_images(p.get("images") or [], _hub_detail(row))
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


def repair_hub_images(db, limit: int = 20) -> dict:
    """기존 commerce_products 행의 hub-img/ 상대경로 사진을 Storage 절대 URL 로 1회 이전한다(배포 뒤 기존 404 행 정리용).
    반환 {'rows': 훑은 행 수, 'images': 절대 URL 로 바꾼 사진 수, 'left': 남은 상대경로 사진 수}."""
    try:
        rows = db.q("select slug, images from public.commerce_products where active and images::text like '%hub-img/%' "
                    "order by updated_at desc nulls last limit " + str(int(limit)))
    except Exception as error:  # noqa: BLE001
        log("WARN", f"자체 허브 사진 점검 조회 실패: {type(error).__name__}: {str(error)[:120]}")
        return {"rows": 0, "images": 0, "left": 0}
    rows = rows if isinstance(rows, list) else []
    images_changed, left = 0, 0
    for r in rows:
        if not isinstance(r, dict):
            continue
        imgs = r.get("images") if isinstance(r.get("images"), list) else []
        new_imgs = publish_hub_images([str(x or "") for x in imgs])
        left += sum(1 for x in new_imgs if str(x).startswith("hub-img/"))   # 못 올린 장은 행이 안 바뀌어도 센다(v1.2)
        if new_imgs == imgs:
            continue
        images_changed += sum(1 for a, b in zip(imgs, new_imgs) if a != b)
        db.q("update public.commerce_products set images = " + lit(json.dumps(new_imgs, ensure_ascii=False)) + "::jsonb, "
             "updated_at = now() where slug = " + lit(str(r.get("slug") or "")))
    return {"rows": len(rows), "images": images_changed, "left": left}


def main():
    parser = argparse.ArgumentParser(description="자체 허브 자동 등록 — 기존 사진 Storage 이전 점검")
    parser.add_argument("--repair-images", action="store_true", help="기존 hub-img/ 상대경로 사진을 Storage 절대 URL 로 1회 이전")
    args = parser.parse_args()
    load_env()
    if not args.repair_images:
        parser.print_help()
        return
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise SystemExit("SUPABASE_PAT 가 없습니다 (.env 를 확인하세요)")
    db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)
    print(json.dumps(repair_hub_images(db), ensure_ascii=False))


if __name__ == "__main__":
    main()
