# -*- coding: utf-8 -*-
"""mw_sourcing_store.py — 모아 직접 소싱 상품 검증·저장 모듈 (2026-12-19)

주요 기능:
- validate_product: 상품 정보 검증 (필수 필드, 이미지 존재, 가격 유효성 등)
- upsert_commerce_product: 검증 후 상품 정보 DB에 저장/업데이트
- get_product_by_slug: slug로 상품 정보 조회 (보조)

상수:
- SOURCING_CHANNELS: 허용 채널 ("comma", "commafinds")
- AFFILIATE_PLATFORMS: 허용 플랫폼 ("coupang", "aliexpress", "other")
- SLUG_RE: slug 정규식 (3~60자 영소문자+숫자+하이픈)

연결 지점:
- mw_core.DB 사용 (기존 DB 클래스 재활용)
- commerce_products 테이블에 sourcing_evidence JSONB 컬럼 추가 필요
"""
import json
import os
import re
from pathlib import Path
from typing import Optional

from mw_core import DB, log, lit
from mw_channel_config import (
    sourcing_categories, normalize_sourcing_category,
    SHORTS_PLACEHOLDER_MARKERS, SHORTS_SPEC_COPY_RE, normalize_shorts_type, validate_shorts_payload,
)

SOURCING_CHANNELS = ("comma", "commafinds")
AFFILIATE_PLATFORMS = ("coupang", "aliexpress", "other")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,59}$")

# 2026-12-22 SH-3: 사입 최상단 기준 — '확인 필요'·AI 면책문구 등 더미/플레이스홀더 즉시 불합격
# (2026-12-22 쇼츠 구분 패치 — 목록은 mw_channel_config.SHORTS_PLACEHOLDER_MARKERS 한 곳에서 관리)
PLACEHOLDER_MARKERS = SHORTS_PLACEHOLDER_MARKERS
SPEC_COPY_RE = SHORTS_SPEC_COPY_RE


def _placeholder_in(text) -> str:
    s = str(text or "")
    return next((m for m in PLACEHOLDER_MARKERS if m in s), "")


def validate_product(payload: dict, repo_root: Optional[str] = None) -> dict:
    """상품 정보 검증 및 정규화
    
    Args:
        payload: 검증할 상품 정보 딕셔너리
        repo_root: 이미지 파일 검증을 위한 repo 루트 경로 (None이면 검증 생략)
    
    Returns:
        {
            "ok": bool,  # 전체 검증 통과 여부
            "missing": [str],  # 누락/유효하지 않은 필드 목록
            "normalized": dict  # 정규화된 상품 정보 (ok=True일 때만 유효)
        }
    """
    errors = []
    norm = {}

    # 1. 기본 필드 검증
    if not payload.get("channel") in SOURCING_CHANNELS:
        errors.append("channel")
    norm["channel"] = payload.get("channel")
    
    # 카테고리 검증 (2026-12-21 완화: SOURCING_CATEGORY_FREE 이면 품목 카테고리 자유 — 비면 '기타')
    channel = payload.get("channel")
    if channel in SOURCING_CHANNELS:
        raw_category = (payload.get("category") or "").strip()
        free_mode = False
        try:
            from mw_channel_config import SOURCING_CATEGORY_FREE
            free_mode = bool(SOURCING_CATEGORY_FREE)
        except Exception:
            free_mode = False
        if free_mode:
            norm["category"] = (raw_category or "기타")[:40]
        elif not raw_category:
            errors.append("category")
        else:
            category = normalize_sourcing_category(channel, raw_category)
            if not category or category not in sourcing_categories(channel):
                errors.append("category_not_allowed")
            else:
                norm["category"] = category

    slug = payload.get("slug", "").strip()
    if not SLUG_RE.match(slug):
        errors.append("slug")
    norm["slug"] = slug

    title = (payload.get("title") or "").strip()
    if not 1 <= len(title) <= 240:
        errors.append("title")
    norm["title"] = title

    norm["subtitle"] = (payload.get("subtitle") or "").strip()
    norm["emoji"] = payload.get("emoji", "").strip()
    norm["badge"] = payload.get("badge", "").strip()

    # 2026-12-22 쇼츠 구분 — 기본값 'sale'(상품판매쇼츠)로 기존 호출 100% 하위 호환, 'guide' = 상품안내쇼츠
    shorts_type = normalize_shorts_type(payload.get("shorts_type"))
    norm["shorts_type"] = shorts_type

    # 2026-12-22 SH-3R: 사입 불가 품목 하드 제외 — 판정은 validate_shorts_payload(sale) 한 곳에서 한다
    # (공통·유형별 필수값·사입 불가 품목까지 아래 validate_shorts_payload 호출에서 errors에 합쳐진다)

    # 2. 가격 정보 검증
    price = 0
    cost = 0
    
    # bool 타입 거부
    if isinstance(payload.get("price"), bool):
        errors.append("price")
    if isinstance(payload.get("cost"), bool):
        errors.append("cost")

    try:
        if payload.get("price") is None:
            errors.append("price")
        else:
            price = int(payload["price"])
            if not 1 <= price <= 9999999:
                errors.append("price")
            norm["price"] = price
    except (ValueError, TypeError):
        errors.append("price")
        norm["price"] = 0  # 임시값

    try:
        if payload.get("cost") is None:
            if shorts_type == "sale":
                errors.append("cost")
            norm["cost"] = 0
        else:
            cost = int(payload["cost"])
            if shorts_type == "sale":
                if cost < 1:
                    errors.append("cost")
                elif cost > price:
                    errors.append("cost>price")
                elif cost == price and payload.get("margin_mode") != "affiliate":
                    errors.append("cost==price")
            norm["cost"] = cost
    except (ValueError, TypeError):
        errors.append("cost")
        norm["cost"] = 0  # 임시값

    # original_price 설정
    try:
        norm["original_price"] = int(payload["original_price"]) if payload.get("original_price") is not None else price
    except (ValueError, TypeError):
        norm["original_price"] = price

    try:
        shipping_fee = int(payload.get("shipping_fee", 0))
        if shipping_fee < 0:
            errors.append("shipping_fee")
    except (ValueError, TypeError):
        errors.append("shipping_fee")
    norm["shipping_fee"] = shipping_fee

    # 사입 기준(배송일·원산지·주의사항 2개↑)은 상품판매쇼츠(sale) 필수 — 상품안내쇼츠(guide)는 선택
    shipping_days = (payload.get("shipping_days") or "").strip()
    if shorts_type == "sale":
        _sd_ph = _placeholder_in(shipping_days)
        if not shipping_days or _sd_ph:
            errors.append("shipping_days" + (":placeholder:" + _sd_ph if _sd_ph else ""))
        elif not re.search(r"\d|당일|익일|즉시|오늘|내일", shipping_days):
            errors.append("shipping_days:not_real")
    norm["shipping_days"] = shipping_days

    origin = (payload.get("origin") or "").strip()
    if shorts_type == "sale":
        _or_ph = _placeholder_in(origin)
        if not origin or _or_ph:
            errors.append("origin" + (":placeholder:" + _or_ph if _or_ph else ""))
    norm["origin"] = origin

    # 3. 상세 정보 검증 (2026-12-22 SH-3: 실제 스펙 3개 이상·플레이스홀더 즉시 불합격)
    raw_specs = [str(s).strip() for s in (payload.get("specs") or []) if str(s).strip()]
    _spec_ph = next((m for s in raw_specs for m in [_placeholder_in(s)] if m), "")
    if _spec_ph:
        errors.append("specs:placeholder:" + _spec_ph)
    specs = [s for s in raw_specs if not _placeholder_in(s) and not SPEC_COPY_RE.match(s)]
    if len(specs) < 3:
        errors.append("specs")
    norm["specs"] = specs

    selling_points = [str(s).strip() for s in (payload.get("selling_points") or []) if str(s).strip()]
    if shorts_type == "sale" and len(selling_points) < 3:
        errors.append("selling_points")
    norm["selling_points"] = selling_points

    raw_cautions = [str(s).strip() for s in (payload.get("cautions") or []) if str(s).strip()]
    if shorts_type == "sale":
        _cau_ph = next((m for s in raw_cautions for m in [_placeholder_in(s)] if m), "")
        if _cau_ph:
            errors.append("cautions:placeholder:" + _cau_ph)
    cautions = list(dict.fromkeys([s for s in raw_cautions if not _placeholder_in(s)]))
    if shorts_type == "sale" and len(cautions) < 2:
        errors.append("cautions")
    norm["cautions"] = cautions

    # 4. 이미지 검증
    images = [img.strip() for img in payload.get("images", []) if img.strip()]
    if len(images) < 2:
        errors.append("images")
    elif repo_root:
        for img in images:
            if not img.startswith("hub-img/"):
                errors.append(f"image_file:{img}")
                continue
            img_path = Path(repo_root) / img
            if not img_path.is_file() or os.path.getsize(img_path) < 4000:
                errors.append(f"image_file:{img}")
                continue
    norm["images"] = images

    # 5. 어필리에이트 정보 검증
    affiliate_url = (payload.get("affiliate_url") or "").strip()
    if not (affiliate_url.startswith("http://") or affiliate_url.startswith("https://")):
        errors.append("affiliate_url")
    norm["affiliate_url"] = affiliate_url

    if payload.get("affiliate_platform") not in AFFILIATE_PLATFORMS:
        errors.append("affiliate_platform")
    norm["affiliate_platform"] = payload.get("affiliate_platform")

    # 6. 소싱 근거 (선택)
    # 2026-12-22 쇼츠 구분은 DB 컬럼 추가 없이 기존 sourcing_evidence jsonb에 함께 저장한다.
    _ev = payload.get("sourcing_evidence", {})
    _ev = dict(_ev) if isinstance(_ev, dict) else {}
    _ev["shorts_type"] = shorts_type
    if shorts_type == "guide":
        _raw_ug = payload.get("usage_guide")
        if _raw_ug is None:
            _raw_ug = []
        elif isinstance(_raw_ug, str):
            _raw_ug = [_raw_ug]
        norm["usage_guide"] = [str(x).strip() for x in _raw_ug if str(x).strip()]
        if norm["usage_guide"]:
            _ev["usage_guide"] = norm["usage_guide"]
    norm["sourcing_evidence"] = _ev

    # 2026-12-22 쇼츠 공통(이미지 4장·실제 스펙 3개·pad_full)·유형별(sale 사입 기준 / guide 활용성 안내)
    # 필수 요건 판정은 mw_channel_config.validate_shorts_payload 한 곳에서만 한다.
    _shorts = validate_shorts_payload(shorts_type, payload)
    errors.extend(_shorts.get("missing") or [])
    errors = list(dict.fromkeys(errors))

    # 정규화된 데이터에 고정값 추가
    norm["detail_status"] = "full"
    norm["source"] = "moa"
    norm["sort_order"] = int(payload.get("sort_order", 0))

    return {
        "ok": not errors,
        "missing": errors,
        "normalized": norm if not errors else None
    }


def upsert_commerce_product(db: DB, payload: dict, repo_root: Optional[str] = None) -> dict:
    """상품 정보 검증 후 DB에 저장/업데이트
    
    Args:
        db: DB 인스턴스
        payload: 저장할 상품 정보
        repo_root: 이미지 검증을 위한 repo 루트 경로
    
    Returns:
        {
            "ok": bool,  # 성공 여부
            "missing": [str],  # 검증 실패 시 누락 필드
            "saved": Optional[dict],  # 성공 시 저장된 상품 정보 (id, slug, detail_status, cost)
            "error": Optional[str]  # DB 오류 시 오류 메시지
        }
    """
    validated = validate_product(payload, repo_root)
    if not validated["ok"]:
        return {"ok": False, "missing": validated["missing"], "saved": None}

    norm = validated["normalized"]
    try:
        original_price = norm.get("original_price", norm["price"])
        sql = (
            "INSERT INTO public.commerce_products "
            "(slug, channel, emoji, title, subtitle, price, original_price, shipping_fee, shipping_days, "
            "images, specs, selling_points, cautions, origin, affiliate_url, affiliate_platform, "
            "detail_status, active, sort_order, source, badge, cost, sourcing_evidence, category) "
            "VALUES (" + lit(norm["slug"]) + ", " + lit(norm["channel"]) + ", " + lit(norm["emoji"]) + ", " + 
            lit(norm["title"]) + ", " + lit(norm["subtitle"]) + ", " + str(norm["price"]) + ", " + 
            str(original_price) + ", " + str(norm["shipping_fee"]) + ", " + lit(norm["shipping_days"]) + ", " + 
            lit(json.dumps(norm["images"], ensure_ascii=False)) + "::jsonb, " + 
            lit(json.dumps(norm["specs"], ensure_ascii=False)) + "::jsonb, " + 
            lit(json.dumps(norm["selling_points"], ensure_ascii=False)) + "::jsonb, " + 
            lit(json.dumps(norm["cautions"], ensure_ascii=False)) + "::jsonb, " + 
            lit(norm["origin"]) + ", " + lit(norm["affiliate_url"]) + ", " + lit(norm["affiliate_platform"]) + ", " + 
            lit(norm["detail_status"]) + ", true, " + str(norm["sort_order"]) + ", " + 
            lit(norm["source"]) + ", " + lit(norm["badge"]) + ", " + str(norm["cost"]) + ", " + 
            lit(json.dumps(norm["sourcing_evidence"], ensure_ascii=False)) + "::jsonb, " + 
            lit(norm["category"]) + ") "
            "ON CONFLICT (slug) DO UPDATE SET "
            "channel = EXCLUDED.channel, "
            "emoji = EXCLUDED.emoji, "
            "title = EXCLUDED.title, "
            "subtitle = EXCLUDED.subtitle, "
            "price = EXCLUDED.price, "
            "original_price = EXCLUDED.original_price, "
            "shipping_fee = EXCLUDED.shipping_fee, "
            "shipping_days = EXCLUDED.shipping_days, "
            "images = EXCLUDED.images, "
            "specs = EXCLUDED.specs, "
            "selling_points = EXCLUDED.selling_points, "
            "cautions = EXCLUDED.cautions, "
            "origin = EXCLUDED.origin, "
            "affiliate_url = EXCLUDED.affiliate_url, "
            "affiliate_platform = EXCLUDED.affiliate_platform, "
            "detail_status = EXCLUDED.detail_status, "
            "sort_order = EXCLUDED.sort_order, "
            "source = EXCLUDED.source, "
            "badge = EXCLUDED.badge, "
            "cost = EXCLUDED.cost, "
            "category = EXCLUDED.category, "
            "sourcing_evidence = coalesce(public.commerce_products.sourcing_evidence, '{}'::jsonb) || EXCLUDED.sourcing_evidence, "
            "updated_at = now() "
            "RETURNING id::text AS id, slug, detail_status, cost"
        )
        result = db.q(sql)
        if result and len(result) == 1:
            return {"ok": True, "missing": [], "saved": result[0]}
        return {"ok": False, "missing": [], "error": "DB returned no rows"}
    except Exception as e:
        log("error", f"upsert_commerce_product failed: {str(e)}")
        return {"ok": False, "missing": [], "error": str(e)[:200]}


def get_product_by_slug(db: DB, slug: str) -> Optional[dict]:
    """slug로 상품 정보 조회
    
    Args:
        db: DB 인스턴스
        slug: 조회할 상품 slug
    
    Returns:
        상품 정보 딕셔너리 또는 None (없을 경우)
    """
    try:
        sql = (
            "SELECT id::text, slug, channel, title, detail_status, cost, category "
            "FROM public.commerce_products "
            "WHERE slug = " + lit(slug) + " "
            "LIMIT 1"
        )
        result = db.q(sql)
        return result[0] if result else None
    except Exception:
        return None
