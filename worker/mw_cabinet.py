"""뮤즈 상품 캐비넷 — 노션 캐비넷 조회·상태 쓰기·파서·이미지 내려받기·가격/품절 재확인·checkout.
2026-12-22 뮤즈 캐비넷 전환 P1 — P1-1a-1(상수·조회·상태 쓰기) → P1-1a-2(파서·row_to_job_fields, 하단 추가) → P1-1b(하단 추가) → P1-1c(하단 추가).
"""
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

CABINET_DB_ID = "43e670c1-3c75-8102-b358-f0e362d8523d"
CABINET_SOURCE_ID = "43e670c1-3c75-816f-9f12-000b9afc0802"
STATUS_READY = "대기"; STATUS_USED = "사용완료"; STATUS_REJECTED = "탈락"
CHANNEL_LABELS = {"comma": "국내(쉼표의자리)", "commafinds": "직구(쉼표 직구템)"}
LABEL_CHANNELS = {v: k for k, v in CHANNEL_LABELS.items()}
MIN_IMAGES = 2; MAX_IMAGES = 4; PREFERRED_IMAGES = 4
DUPLICATE_DAYS = 30
PRICE_TOLERANCE_PCT = 10
MIN_MARGIN_PCT = 25        # 재확인 가격 기준 마진율이 이 아래면 탈락
STOCK_OUT_MARKERS = ("품절", "판매 종료", "판매종료", "판매 중지", "판매중지", "일시 품절", "out of stock", "sold out")
# 단 "품절 임박"은 제외(오탐 방지)
_URL_RE = re.compile(r"""https?://[^\s<>"']+""")   # URL 추출 안전 정규식 — `r"..."` 안에 `"`를 쓰지 않는다

def cabinet_mode() -> bool:
    """CABINET_MODE 미설정=False. `1/true/yes/on`만 True"""
    val = os.getenv("CABINET_MODE", "").lower()
    return val in ("1", "true", "yes", "on")

def db_id() -> str:
    """env NOTION_CABINET_DB_ID 우선, 없으면 CABINET_DB_ID"""
    return os.getenv("NOTION_CABINET_DB_ID") or CABINET_DB_ID

def notion_call(method, path, body=None) -> dict:
    """mw_moa_trigger._notion_call 지연 위임 — path의 /v1 접두는 여기서 정규화한다."""
    from mw_moa_trigger import _notion_call
    if path.startswith("/v1/"):
        path = path[3:]
    return _notion_call(method, path, body)

def _plain(prop) -> str:
    """Notion property JSON 안전 추출(없으면 "")"""
    if not prop or not prop.get("rich_text"):
        return ""
    return "".join(t.get("plain_text") or (t.get("text") or {}).get("content") or "" for t in prop["rich_text"])

def _rich(prop) -> list[dict]:
    """Notion rich_text property 안전 추출(없으면 [])"""
    return prop.get("rich_text", []) if prop else []

def _select(prop) -> str:
    """Notion select property 안전 추출(없으면 "")"""
    return ((prop or {}).get("select") or {}).get("name") or ""

def _number(prop) -> float | None:
    """Notion number property 안전 추출(없으면 None)"""
    return prop.get("number") if prop else None

def _url(prop) -> str:
    """Notion url property 안전 추출(없으면 "")"""
    return (prop.get("url") or "") if prop else ""

def _date_start(prop) -> str:
    """Notion date property start 안전 추출(없으면 "")"""
    date = (prop or {}).get("date") or {}
    return date.get("start") or ""

def _urls_from_rich(prop) -> list[str]:
    """plain_text·href·text.link.url에서 _URL_RE.findall(...)로 https?:// 추출, 중복 제거, 순서 유지"""
    if not prop:
        return []
    
    urls = set()
    result = []
    for item in _rich(prop):
        item_text = item.get("plain_text") or (item.get("text") or {}).get("content") or ""
        link = (item.get("text") or {}).get("link") or {}
        href = item.get("href") or link.get("url") or ""
        
        for source in [item_text, href]:
            for url in _URL_RE.findall(source or ""):
                if url not in urls:
                    urls.add(url)
                    result.append(url)
    return result

def parse_page(page: dict) -> dict:
    """21키로 정규화(원문 표기 그대로)"""
    props = page.get("properties", {})
    title = "".join(t.get("plain_text") or (t.get("text") or {}).get("content") or ""
                   for t in props.get("상품명", {}).get("title", []))
    return {
        "page_id": page["id"],
        "url": page.get("url", ""),
        "created_time": page.get("created_time", ""),
        "last_edited_time": page.get("last_edited_time", ""),
        "title": title,
        "channel": LABEL_CHANNELS.get(_select(props.get("구분")), ""),
        "channel_label": _select(props.get("구분")),
        "summary": _plain(props.get("한 줄 설명")),
        "demand": _plain(props.get("수요 근거")),
        "link": _url(props.get("판매처 주소")),
        "price": _number(props.get("판매가(원)")),
        "cost": _number(props.get("원가(원·배송포함)")),
        "margin_rate": _number(props.get("마진율(%)")),
        "shipping_raw": _plain(props.get("배송·원산지")),
        "detail_raw": _plain(props.get("상세 정보")),
        "images_raw": _plain(props.get("실물 이미지")),
        "image_urls": _urls_from_rich(props.get("실물 이미지")),
        "hook": _plain(props.get("영상 훅")),
        "valid_until": _date_start(props.get("유효기간")),
        "status": _select(props.get("상태")),
        "reject_reason": _plain(props.get("탈락 사유"))
    }

def query(filter_body=None, sorts=None, page_size=100, max_pages=5) -> list[dict]:
    """POST /v1/databases/{db_id()}/query, has_more+next_cursor 이어 조회(최대 max_pages), 각 결과 parse_page"""
    results = []
    cursor = None
    for _ in range(max_pages):
        body = {"page_size": page_size}
        if filter_body:
            body["filter"] = filter_body
        if sorts:
            body["sorts"] = sorts
        if cursor:
            body["start_cursor"] = cursor
        
        resp = notion_call("POST", f"/v1/databases/{db_id()}/query", body)
        results.extend(parse_page(p) for p in resp.get("results", []))
        
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return results

def ready_filter(channel, today) -> dict:
    """필터 그대로"""
    return {
        "and": [
            {"property": "상태", "select": {"equals": STATUS_READY}},
            {"property": "구분", "select": {"equals": CHANNEL_LABELS.get(channel, "")}},
            {"property": "유효기간", "date": {"on_or_after": today}}
        ]
    }

def query_ready(channel, today=None) -> list[dict]:
    """필터 조회 후 클라이언트 재확인"""
    today = today or datetime.date.today().isoformat()
    rows = query(
        filter_body=ready_filter(channel, today),
        sorts=[{"property": "유효기간", "direction": "ascending"}]
    )
    return sorted(
        [row for row in rows
         if row["status"] == STATUS_READY 
         and row["channel"] == channel 
         and row["valid_until"] 
         and row["valid_until"] >= today],
        key=lambda r: (r.get("valid_until") or "", r.get("created_time") or "")
    )

def title_key(text) -> str:
    """소문자화 + 공백·기호 제거 정규화"""
    return re.sub(r"[^\w]", "", text.lower()) if text else ""

def link_key(url) -> str:
    """소문자 host(www. 제거) + path(끝 슬래시 제거), 쿼리스트링 버림"""
    if not url:
        return ""
    parts = urllib.parse.urlsplit(url)
    netloc = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{netloc}{path}"

def recent_duplicates(today=None, days=DUPLICATE_DAYS) -> tuple[set, set]:
    """(title_keys, link_keys) — 최근 30일 사용완료/탈락 행"""
    today = today or datetime.date.today().isoformat()
    start = (datetime.date.fromisoformat(today) - datetime.timedelta(days=days)).isoformat()
    filter_body = {
        "and": [
            {"or": [
                {"property": "상태", "select": {"equals": STATUS_USED}},
                {"property": "상태", "select": {"equals": STATUS_REJECTED}}
            ]},
            {"timestamp": "created_time", "created_time": {"on_or_after": start}}
        ]
    }
    rows = query(filter_body=filter_body)
    title_keys = set()
    link_keys = set()
    for row in rows:
        if row["title"]:
            title_keys.add(title_key(row["title"]))
        if row["link"]:
            link_keys.add(link_key(row["link"]))
    return (title_keys, link_keys)

def is_duplicate(row, dups) -> bool:
    """title_key(row["title"]) in title_keys 또는 link_key(row["link"]) in link_keys"""
    if not dups:
        return False
    title_keys, link_keys = dups
    return (
        (row["title"] and title_key(row["title"]) in title_keys) or
        (row["link"] and link_key(row["link"]) in link_keys)
    )

def pick_ready(channel, today=None, dups=None, exclude_ids=None) -> dict | None:
    """query_ready에서 만료·중복·제외 id를 걸러 첫 1건"""
    today = today or datetime.date.today().isoformat()
    if dups is None:
        dups = recent_duplicates(today)
    exclude_ids = exclude_ids or set()
    
    for row in query_ready(channel, today):
        if (
            row["page_id"] not in exclude_ids and
            not is_duplicate(row, dups)
        ):
            return row
    return None

def get_row(page_id) -> dict:
    """GET /v1/pages/{page_id} → parse_page"""
    resp = notion_call("GET", f"/v1/pages/{page_id}")
    return parse_page(resp)

def mark_used(page_id) -> dict:
    """PATCH /v1/pages/{page_id} 상태를 사용완료로"""
    body = {
        "properties": {
            "상태": {"select": {"name": STATUS_USED}}
        }
    }
    return notion_call("PATCH", f"/v1/pages/{page_id}", body)

def mark_rejected(page_id, reason="") -> dict:
    """PATCH /v1/pages/{page_id} 상태를 탈락으로"""
    reason = (reason or "").strip() or "대표 폐기"
    reason = reason[:2000]
    body = {
        "properties": {
            "상태": {"select": {"name": STATUS_REJECTED}},
            "탈락 사유": {"rich_text": [{"type": "text", "text": {"content": reason}}]}
        }
    }
    return notion_call("PATCH", f"/v1/pages/{page_id}", body)
def parse_shipping(text) -> dict:
    """Parse shipping info from raw text into structured dict.
    
    Args:
        text: Raw shipping info string like "배송비 3,000원 · 배송기간 2~3일 · 원산지 중국"
    
    Returns:
        dict: {"shipping_fee": int|None, "delivery_days": str, "origin": str}
    """
    if not text:
        return {"shipping_fee": None, "delivery_days": "", "origin": ""}
    
    parts = [p.strip() for p in re.split(r"[/·|\n]", text) if p.strip()]
    result = {"shipping_fee": None, "delivery_days": "", "origin": ""}
    
    # Parse shipping fee
    for part in parts:
        if "배송비" in part or "무료" in part:
            if "무료" in part:
                result["shipping_fee"] = 0
            else:
                match = re.search(r"([0-9,]+)\s*원", part)
                if match:
                    result["shipping_fee"] = int(match.group(1).replace(",", ""))
            break
    
    # Parse delivery days
    for part in parts:
        match = re.search(r"(당일|익일|즉시|오늘|내일|\d+\s*(?:~\s*\d+\s*)?(?:일|영업일))", part)
        if match:
            result["delivery_days"] = match.group(1)
            break
    
    # Parse origin - only use last part if it looks like a country name
    origin_found = False
    for part in parts:
        if "원산지" in part:
            match = re.search(r"원산지\s*[:：]?\s*([^\n/·,|]+)", part)
            if match:
                result["origin"] = match.group(1).strip()
                origin_found = True
                break
    
    if not origin_found and parts:
        last_part = parts[-1]
        # Only accept last part if it looks like a country name (1-8 chars, no spaces)
        if (len(last_part) <= 8 and not re.search(r"\s", last_part) and 
            not any(word in last_part for word in ["배송비", "배송기간", "무료"])):
            result["origin"] = last_part
    
    return result


def parse_detail(text) -> dict:
    """Parse product details from raw text into structured sections.
    
    Args:
        text: Raw detail text with sections like "핵심 스펙\n- Item 1\n- Item 2"
    
    Returns:
        dict: {"specs": [...], "selling_points": [...], "cautions": [...]}
    """
    if not text:
        return {"specs": [], "selling_points": [], "cautions": []}
    
    sections = {"specs": [], "selling_points": [], "cautions": []}
    current_section = None
    
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        
        # Extract label by removing bullet/number prefix
        label = line
        if line.startswith(("-", "•", "·", "*")):
            label = re.sub(r"^[-•·*]\s*", "", line)
        elif re.match(r"^\d+[.)]\s*", line):
            label = re.sub(r"^\d+[.)]\s*", "", line)
        
        # Check for section headers (exact match only)
        stripped_label = label.strip()
        if re.match(r"^(스펙|상세 스펙|핵심 스펙|스펙 정보|장점|소구점|핵심 포인트|특징|주의사항|주의|단점|유의)\s*[:：]?\s*$", stripped_label):
            if stripped_label.startswith(("스펙", "상세 스펙", "핵심 스펙", "스펙 정보")):
                current_section = "specs"
            elif stripped_label.startswith(("장점", "소구점", "핵심 포인트", "특징")):
                current_section = "selling_points"
            elif stripped_label.startswith(("주의", "주의사항", "단점", "유의")):
                current_section = "cautions"
            continue
        
        # Skip placeholders
        if any(ph in line for ph in ["확인 필요", "확인필요", "미확인", "N/A", "없음"]):
            continue
            
        # Handle bullet points or regular lines
        if line.startswith(("-", "•", "·", "*")) or re.match(r"^\d+[.)]\s*", line):
            item = label.strip()
            if not item:
                continue
                
            if current_section:
                sections[current_section].append(item)
            elif re.search(r"(주의|단점|유의)", line):
                sections["cautions"].append(line)  # Keep original line for caution notes
            else:
                sections["specs"].append(item)
        elif current_section:
            sections[current_section].append(line)
        elif re.search(r"(주의|단점|유의)", line):
            sections["cautions"].append(line)
        else:
            sections["specs"].append(line)
    
    return sections


def row_to_job_fields(row, image_paths) -> dict:
    """Convert parsed cabinet row to job fields dict for production.
    
    Args:
        row: Parsed cabinet row from parse_page()
        image_paths: List of absolute paths to downloaded images
    
    Returns:
        dict: Structured job fields with required keys
    """
    shipping = parse_shipping(row["shipping_raw"])
    detail = parse_detail(row["detail_raw"])
    
    memo_parts = []
    if row["summary"]:
        memo_parts.append(row["summary"])
    if row["price"]:
        memo_parts.append(f"판매가 {int(row['price']):,}원")
    if row["shipping_raw"]:
        memo_parts.append(f"배송·원산지: {row['shipping_raw']}")
    memo = " · ".join(memo_parts)[:400]
    
    images = [{"src": path, "kind": "product"} for path in image_paths] if image_paths else []
    
    return {
        "channel": row["channel"],
        "channel_name": row.get("channel_label", ""),
        "topic": row["title"],
        "memo": memo,
        "link": row["link"],
        "price": int(row["price"]) if row["price"] else None,
        "cost": int(row["cost"]) if row["cost"] else None,
        "hook": row["hook"],
        "valid_until": row["valid_until"],
        "cabinet_page_id": row["page_id"],
        "shorts_type": "sale",
        "shipping_fee": shipping["shipping_fee"],
        "delivery_days": shipping["delivery_days"],
        "origin": shipping["origin"],
        "product_info": {
            "specs": detail["specs"],
            "selling_points": detail["selling_points"],
            "cautions": detail["cautions"],
            **shipping,
            "cost": int(row["cost"]) if row["cost"] else None,
        },
        "pre_images": image_paths,
        "images": images,
        "image_kind": "product",
        "sourcing_evidence": row["demand"],
        "margin_rate": float(row["margin_rate"]) if row["margin_rate"] else None,
    }
def image_candidates(urls) -> list[str]:
    """Generate image candidate URLs from original URLs by adding variants.
    
    Args:
        urls: List of original image URLs
        
    Returns:
        List of unique candidate URLs (original + variants)
    """
    candidates = set()
    for url in urls:
        if not url:
            continue
        candidates.add(url)
        
        # Naver image variants (main_<n>/<id>(.N).jpg → .1.jpg~.5.jpg)
        if "main_" in url and ".jpg" in url:
            base = url.split(".jpg")[0]
            for n in range(1, 6):
                candidates.add(f"{base}.{n}.jpg")
        
        # AliExpress variants (/kf/<id>_... → /kf/<id>.(jpg|png|webp))
        if "/kf/" in url and ("_jpg" in url or "_png" in url or "_webp" in url):
            base = url.split("_")[0]
            for ext in ["jpg", "png", "webp"]:
                candidates.add(f"{base}.{ext}")
        
        # Remove .avif extension variants
        if url.endswith(".avif"):
            candidates.add(url.rsplit(".", 1)[0])
    
    return sorted(candidates)


def download_images(row, limit=MAX_IMAGES, fetch=None) -> dict:
    """Download and validate product images from row's image_urls.
    
    Args:
        row: Parsed cabinet row with image_urls and page_id
        limit: Maximum number of images to download (default MAX_IMAGES)
        fetch: Optional fetch function (url) -> bytes, defaults to urllib.request
    
    Returns:
        dict: {
            "ok": bool, 
            "paths": [abs_paths], 
            "rel": [hub-img/rel_paths],
            "failed": [failed_urls],
            "network_failed": [network_failed_urls],
            "transient": bool,
            "reason": str
        }
    """
    result = {
        "ok": False,
        "paths": [],
        "rel": [],
        "failed": [],
        "network_failed": [],
        "transient": False,
        "reason": ""
    }
    
    if not row.get("image_urls"):
        result["reason"] = "이미지 URL 없음"
        return result
    
    if fetch is None:
        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "lab-studio-cabinet/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.read()
    
    candidates = image_candidates(row["image_urls"])
    os.makedirs("hub-img", exist_ok=True)
    page_prefix = row["page_id"][:8]
    
    for url in candidates:
        if len(result["paths"]) >= limit:
            break
            
        try:
            data = fetch(url)
        except Exception:
            result["network_failed"].append(url)
            continue
            
        # Validate image size and magic bytes
        size = len(data)
        if size < 4000 or size > 3200000:
            result["failed"].append(url)
            continue
            
        magic = data[:4]
        if magic.startswith(b"\xff\xd8"):  # JPEG
            ext = "jpg"
        elif magic.startswith(b"\x89PNG"):  # PNG
            ext = "png"
        elif magic.startswith(b"RIFF") and data[8:12] == b"WEBP":  # WebP
            ext = "webp"
        else:
            result["failed"].append(url)
            continue
            
        # Save image
        n = len(result["paths"]) + 1
        rel_path = f"hub-img/cab-{page_prefix}-{n}.{ext}"
        abs_path = os.path.abspath(rel_path)
        
        try:
            with open(abs_path, "wb") as f:
                f.write(data)
            result["paths"].append(abs_path)
            result["rel"].append(rel_path)
        except Exception:
            result["failed"].append(url)
            continue
    
    # Determine result status
    if len(result["paths"]) >= MIN_IMAGES:
        result["ok"] = True
    elif result["network_failed"] and len(result["network_failed"]) == len(candidates):
        result["transient"] = True
        result["reason"] = f"이미지 다운로드 일시 오류 — {len(candidates)}장 모두 실패"
    else:
        result["reason"] = f"이미지 부족 — {len(result['paths'])}장 확보(최소 {MIN_IMAGES}장)"
    
    return result


def recheck_price_stock(row, tool=None, tolerance_pct=PRICE_TOLERANCE_PCT) -> dict:
    """Recheck product price and stock status from source.
    
    Args:
        row: Parsed cabinet row with title, link, price, cost, channel
        tool: Optional tool function (name, params) -> dict, defaults to mw_sourcing_agent.browser_tool
        tolerance_pct: Price tolerance percentage (default PRICE_TOLERANCE_PCT)
        
    Returns:
        dict: {
            "ok": bool,
            "verdict": "ok|out_of_stock|price_changed|transient",
            "observed_price": int|null,
            "row_price": int|null,
            "match_confidence": "certain|uncertain",
            "margin_rate_new": float|null,
            "source": "naver_shopping_search|fetch_page|aliexpress_product",
            "reason": str,
            "checked_at": str (ISO KST)
        }
    """
    from mw_sourcing_agent import browser_tool  # Lazy import
    
    if tool is None:
        tool = browser_tool
    
    from datetime import timedelta, timezone
    
    result = {
        "ok": False,
        "verdict": "transient",
        "observed_price": None,
        "row_price": row.get("price"),
        "match_confidence": "uncertain",
        "margin_rate_new": None,
        "source": "",
        "reason": "가격·재고 확인 실패",
        "checked_at": datetime.datetime.now(timezone(timedelta(hours=9))).isoformat()
    }
    
    if not row.get("link"):
        return result
    
    # Aliexpress product check
    if row.get("channel") == "commafinds" or "aliexpress" in row["link"].lower():
        try:
            data = tool("aliexpress_product", {"url": row["link"]})
            if not data:
                return result
                
            price = data.get("price_krw")
            if not price and data.get("price") and data.get("currency"):
                if data["currency"].lower() in ["krw", "원", "won"]:
                    price = data["price"]
                elif data["currency"].lower() == "usd":
                    price = data["price"] * 1300  # Rough USD to KRW conversion
            
            if price:
                result["observed_price"] = int(price)
                result["match_confidence"] = "certain"
                result["source"] = "aliexpress_product"
                
                # Check stock status
                if any(m in str(data.get("stock_status", "")).lower() 
                       for m in STOCK_OUT_MARKERS if m != "품절 임박"):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result
                
                # Check price change
                row_price = row.get("price") or 0
                if abs(price - row_price) / max(row_price, 1) > tolerance_pct / 100:
                    cost = row.get("cost") or 0
                    margin = round((price - cost) / max(price, 1) * 100, 1)
                    result["margin_rate_new"] = margin
                    
                    if margin < MIN_MARGIN_PCT:
                        result["verdict"] = "price_changed"
                        result["reason"] = f"마진율 25% 미만 — 재확인가 {price:,}원·원가 {cost:,}원 (마진 {margin}%)"
                    else:
                        result["verdict"] = "price_changed"
                        result["reason"] = f"가격 변동 — 캐비넷 {row_price:,}원 → 판매처 {price:,}원 ({result['checked_at'][:16]})"
                    return result
                
                result["verdict"] = "ok"
                result["reason"] = "가격·재고 확인 완료"
                result["ok"] = True
                return result
        except Exception:
            return result
    
    # Domestic product check (Naver shopping search)
    try:
        search_data = tool("naver_shopping_search", {"keyword": row["title"], "limit": 10})
        if not search_data or not search_data.get("results"):
            raise ValueError("No search results")
            
        # Find matching product by link_key or title_key
        matched = None
        for item in search_data["results"]:
            item_link = item.get("link", "")
            if link_key(item_link) == link_key(row["link"]):
                matched = item
                result["match_confidence"] = "certain"
                break
                
            if title_key(item.get("title", "")) == title_key(row["title"]):
                matched = item
                result["match_confidence"] = "certain"
                break
        
        if matched:
            price = matched.get("price")
            if price:
                result["observed_price"] = int(price)
                result["source"] = "naver_shopping_search"
                
                # Check stock status
                if any(m in str(matched.get("stock_status", "")).lower() 
                       for m in STOCK_OUT_MARKERS if m != "품절 임박"):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result
                
                # Check price change
                row_price = row.get("price") or 0
                if abs(price - row_price) / max(row_price, 1) > tolerance_pct / 100:
                    cost = row.get("cost") or 0
                    margin = round((price - cost) / max(price, 1) * 100, 1)
                    result["margin_rate_new"] = margin
                    
                    if margin < MIN_MARGIN_PCT:
                        result["verdict"] = "price_changed"
                        result["reason"] = f"마진율 25% 미만 — 재확인가 {price:,}원·원가 {cost:,}원 (마진 {margin}%)"
                    else:
                        result["verdict"] = "price_changed"
                        result["reason"] = f"가격 변동 — 캐비넷 {row_price:,}원 → 판매처 {price:,}원 ({result['checked_at'][:16]})"
                    return result
                
                result["verdict"] = "ok"
                result["reason"] = "가격·재고 확인 완료"
                result["ok"] = True
                return result
    except Exception:
        pass
    
    # Fallback to direct page fetch
    try:
        page_data = tool("fetch_page", {"url": row["link"]})
        if not page_data:
            return result
            
        # Check stock status from page text
        page_text = (page_data.get("text") or "").lower()
        if any(m in page_text for m in STOCK_OUT_MARKERS if m != "품절 임박"):
            result["verdict"] = "out_of_stock"
            result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
            return result
            
        # Try to extract price from structured data or text
        price = None
        if page_data.get("data", {}).get("price"):
            price = page_data["data"]["price"]
            result["match_confidence"] = "certain"
        else:
            # Find first KRW price in text
            match = re.search(r"[0-9][0-9,]{2,8}\s*원", page_text)
            if match:
                price = int(match.group().replace(",", "").replace("원", "").strip())
                result["match_confidence"] = "uncertain"
                
        if price:
            result["observed_price"] = price
            result["source"] = "fetch_page"
            
            # Check price change
            row_price = row.get("price") or 0
            if abs(price - row_price) / max(row_price, 1) > tolerance_pct / 100:
                cost = row.get("cost") or 0
                margin = round((price - cost) / max(price, 1) * 100, 1)
                result["margin_rate_new"] = margin
                
                if margin < MIN_MARGIN_PCT:
                    result["verdict"] = "price_changed"
                    result["reason"] = f"마진율 25% 미만 — 재확인가 {price:,}원·원가 {cost:,}원 (마진 {margin}%)"
                else:
                    result["verdict"] = "price_changed"
                    result["reason"] = f"가격 변동 — 캐비넷 {row_price:,}원 → 판매처 {price:,}원 ({result['checked_at'][:16]})"
                return result
                
            result["verdict"] = "ok"
            result["reason"] = "가격·재고 확인 완료"
            result["ok"] = True
    except Exception:
        pass
    
    return result
def image_candidates(urls) -> list[str]:
    """Generate image candidate URLs from original URLs by adding variants.
    
    Args:
        urls: List of original image URLs
        
    Returns:
        List of unique candidate URLs (original + variants)
    """
    candidates = set()
    for url in urls:
        if not url:
            continue
        candidates.add(url)
        
        # Naver image variants (main_<n>/<id>(.N).jpg → .1.jpg~.5.jpg)
        if "main_" in url and ".jpg" in url:
            base = url.split(".jpg")[0]
            for n in range(1, 6):
                candidates.add(f"{base}.{n}.jpg")
        
        # AliExpress variants (/kf/<id>_... → /kf/<id>.(jpg|png|webp))
        if "/kf/" in url:
            match = re.match(r"^(https?://[^/]+/kf/[^_]+?)(?:_|\.(?:jpe?g|png|webp)$)", url)
            if match:
                base = match.group(1)
                for ext in ["jpg", "png", "webp"]:
                    candidates.add(f"{base}.{ext}")
        
        # Remove .avif extension variants
        if url.endswith(".avif"):
            candidates.add(url.rsplit(".", 1)[0])
    
    return sorted(candidates)


def download_images(row, limit=MAX_IMAGES, fetch=None) -> dict:
    """Download and validate product images from row's image_urls.
    
    Args:
        row: Parsed cabinet row with image_urls and page_id
        limit: Maximum number of images to download (default MAX_IMAGES)
        fetch: Optional fetch function (url) -> bytes, defaults to urllib.request
    
    Returns:
        dict: {
            "ok": bool, 
            "paths": [abs_paths], 
            "rel": [hub-img/rel_paths],
            "failed": [failed_urls],
            "network_failed": [network_failed_urls],
            "transient": bool,
            "reason": str
        }
    """
    result = {
        "ok": False,
        "paths": [],
        "rel": [],
        "failed": [],
        "network_failed": [],
        "transient": False,
        "reason": ""
    }
    
    if not row.get("image_urls"):
        result["reason"] = "이미지 URL 없음"
        return result
    
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    img_dir = os.path.join(root, "hub-img")
    os.makedirs(img_dir, exist_ok=True)
    
    if fetch is None:
        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "lab-studio-cabinet/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.read()
    
    candidates = image_candidates(row["image_urls"])
    page_prefix = row["page_id"][:8]
    
    for url in candidates:
        if len(result["paths"]) >= limit:
            break
            
        try:
            data = fetch(url)
        except Exception:
            result["network_failed"].append(url)
            continue
            
        # Validate image size and magic bytes
        size = len(data)
        if size < 4000 or size > 3200000:
            result["failed"].append(url)
            continue
            
        magic = data[:4]
        if magic.startswith(b"\xff\xd8"):  # JPEG
            ext = "jpg"
        elif magic.startswith(b"\x89PNG"):  # PNG
            ext = "png"
        elif magic.startswith(b"RIFF") and data[8:12] == b"WEBP":  # WebP
            ext = "webp"
        else:
            result["failed"].append(url)
            continue
            
        # Save image
        n = len(result["paths"]) + 1
        rel_path = f"hub-img/cab-{page_prefix}-{n}.{ext}"
        abs_path = os.path.join(root, rel_path)
        
        try:
            with open(abs_path, "wb") as f:
                f.write(data)
            result["paths"].append(abs_path)
            result["rel"].append(rel_path)
        except Exception:
            result["failed"].append(url)
            continue
    
    # Determine result status
    if len(result["paths"]) >= MIN_IMAGES:
        result["ok"] = True
    elif result["network_failed"] and len(result["network_failed"]) == len(candidates):
        result["transient"] = True
        result["reason"] = f"이미지 다운로드 일시 오류 — {len(candidates)}장 모두 실패"
    else:
        result["reason"] = f"이미지 부족 — {len(result['paths'])}장 확보(최소 {MIN_IMAGES}장)"
    
    return result


def recheck_price_stock(row, tool=None, tolerance_pct=PRICE_TOLERANCE_PCT) -> dict:
    """Recheck product price and stock status from source.
    
    Args:
        row: Parsed cabinet row with title, link, price, cost, channel
        tool: Optional tool function (name, params) -> dict, defaults to mw_sourcing_agent.browser_tool
        tolerance_pct: Price tolerance percentage (default PRICE_TOLERANCE_PCT)
        
    Returns:
        dict: {
            "ok": bool,
            "verdict": "ok|out_of_stock|price_changed|transient",
            "observed_price": int|null,
            "row_price": int|null,
            "match_confidence": "certain|uncertain",
            "margin_rate_new": float|null,
            "source": "naver_shopping_search|fetch_page|aliexpress_product",
            "reason": str,
            "checked_at": str (ISO KST)
        }
    """
    from mw_sourcing_agent import browser_tool  # Lazy import
    
    if tool is None:
        tool = browser_tool
    
    from datetime import timedelta, timezone
    
    result = {
        "ok": False,
        "verdict": "transient",
        "observed_price": None,
        "row_price": row.get("price"),
        "match_confidence": "uncertain",
        "margin_rate_new": None,
        "source": "",
        "reason": "가격·재고 확인 실패",
        "checked_at": datetime.datetime.now(timezone(timedelta(hours=9))).isoformat()
    }
    
    if not row.get("link"):
        return result
    
    def check_price(observed_price, match_confidence, source):
        """Common price check logic for all sources"""
        if not observed_price or match_confidence != "certain":
            return
            
        # Calculate margin rate
        cost = row.get("cost") or 0
        margin = round((observed_price - cost) / max(observed_price, 1) * 100, 1)
        result["margin_rate_new"] = margin
        result["observed_price"] = observed_price
        result["match_confidence"] = match_confidence
        result["source"] = source
        
        # Check margin first
        if margin < MIN_MARGIN_PCT:
            result["verdict"] = "price_changed"
            result["reason"] = f"마진율 25% 미만 — 재확인가 {observed_price:,}원·원가 {cost:,}원 (마진 {margin}%)"
            return
            
        # Then check price tolerance
        row_price = row.get("price") or 0
        if abs(observed_price - row_price) / max(row_price, 1) > tolerance_pct / 100:
            result["verdict"] = "price_changed"
            result["reason"] = f"가격 변동 — 캐비넷 {row_price:,}원 → 판매처 {observed_price:,}원 ({result['checked_at'][:16]})"
            return
            
        # All checks passed
        result["verdict"] = "ok"
        result["reason"] = "가격·재고 확인 완료"
        result["ok"] = True

    # Aliexpress product check
    if row.get("channel") == "commafinds" or "aliexpress" in row["link"].lower():
        try:
            data = tool("aliexpress_product", {"url": row["link"]})
            if not data:
                return result
                
            price = data.get("price_krw")
            if not price and data.get("price") and data.get("currency"):
                if data["currency"].lower() in ["krw", "원", "won"]:
                    price = data["price"]
                elif data["currency"].lower() == "usd":
                    price = data["price"] * 1300  # Rough USD to KRW conversion
            
            if price:
                # Check stock status
                stock_text = str(data.get("stock_status", "")).lower()
                stock_text = stock_text.replace("품절 임박", "")
                if any(m in stock_text for m in STOCK_OUT_MARKERS):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result
                
                check_price(int(price), "certain", "aliexpress_product")
                return result
        except Exception:
            return result
    
    # Domestic product check (Naver shopping search)
    try:
        search_data = tool("naver_shopping_search", {"keyword": row["title"], "limit": 10})
        if not search_data or not search_data.get("results"):
            raise ValueError("No search results")
            
        # Find matching product by link_key or title_key
        matched = None
        match_confidence = "uncertain"
        for item in search_data["results"]:
            item_link = item.get("link", "")
            if link_key(item_link) == link_key(row["link"]):
                matched = item
                match_confidence = "certain"
                break
                
            if title_key(item.get("title", "")) == title_key(row["title"]):
                item_host = urllib.parse.urlsplit(item_link).netloc
                row_host = urllib.parse.urlsplit(row["link"]).netloc
                if item_host == row_host:
                    matched = item
                    match_confidence = "certain"
                    break
        
        if matched:
            price = matched.get("price")
            if price:
                # Check stock status
                stock_text = str(matched.get("stock_status", "")).lower()
                stock_text = stock_text.replace("품절 임박", "")
                if any(m in stock_text for m in STOCK_OUT_MARKERS):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result
                
                check_price(int(price), match_confidence, "naver_shopping_search")
                return result
    except Exception:
        pass
    
    # Fallback to direct page fetch
    try:
        page_data = tool("fetch_page", {"url": row["link"]})
        if not page_data:
            return result
            
        # Check stock status from page text
        page_text = (page_data.get("text") or "").lower()
        page_text = page_text.replace("품절 임박", "")
        if any(m in page_text for m in STOCK_OUT_MARKERS):
            result["verdict"] = "out_of_stock"
            result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
            return result
            
        # Try to extract price from structured data or text
        price = None
        match_confidence = "uncertain"
        if page_data.get("data", {}).get("price"):
            price = page_data["data"]["price"]
            match_confidence = "certain"
        else:
            # Find first KRW price in text
            match = re.search(r"[0-9][0-9,]{2,8}\s*원", page_text)
            if match:
                price = int(match.group().replace(",", "").replace("원", "").strip())
                
        if price:
            check_price(price, match_confidence, "fetch_page")
    except Exception:
        pass
    
    return result

# P1-1c additions start here
_CHECKOUT_LOCK = threading.RLock()

def checkout(channel, today=None, tool=None, fetch=None, exclude_page_ids=None, max_tries=6) -> dict:
    """Check out a product from the cabinet with thread-safe locking.
    
    Args:
        channel: Channel name ("comma" or "commafinds")
        today: Date string in YYYY-MM-DD format (default: today)
        tool: Optional sourcing tool function (name, params) -> dict
        fetch: Optional image download function (url) -> bytes
        exclude_page_ids: List of page IDs to exclude
        max_tries: Maximum number of candidates to try
        
    Returns:
        dict: {
            "ok": bool,
            "fields": dict|None,  # row_to_job_fields result if ok
            "row": dict|None,     # Selected row if ok
            "rejected": list,     # List of rejected candidates
            "reason": str,        # Failure reason if not ok
            "failure_class": str  # "transient" or "permanent"
        }
    """
    try:
        with _CHECKOUT_LOCK:
            today = today or datetime.date.today().isoformat()
            dups = recent_duplicates(today)
            exclude = set(exclude_page_ids or [])
            rejected = []
            
            for _ in range(max_tries):
                try:
                    row = pick_ready(channel, today, dups=dups, exclude_ids=exclude)
                except Exception as e:
                    return {
                        "ok": False,
                        "reason": "transient",
                        "failure_class": "transient",
                        "detail": str(e)
                    }
                
                if not row:
                    return {
                        "ok": False,
                        "reason": "cabinet_empty",
                        "rejected": rejected,
                        "failure_class": "permanent"
                    }
                
                exclude.add(row["page_id"])
                
                # Recheck price and stock
                price_check = recheck_price_stock(row, tool=tool)
                if not price_check["ok"]:
                    if price_check["verdict"] in ("out_of_stock", "price_changed"):
                        try:
                            mark_rejected(row["page_id"], price_check["reason"])
                        except Exception as e:
                            print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                        rejected.append({"page_id": row["page_id"], "reason": price_check["reason"]})
                        continue
                    elif price_check["verdict"] == "transient":
                        return {
                            "ok": False,
                            "reason": "transient",
                            "failure_class": "transient",
                            "detail": price_check
                        }
                
                # Update price if recheck found a valid different price
                if price_check["ok"] and price_check["observed_price"] and price_check["observed_price"] != row["price"]:
                    row = {**row, "price": price_check["observed_price"]}
                
                # Download images
                img_result = download_images(row, fetch=fetch)
                if not img_result["ok"]:
                    if img_result["transient"]:
                        return {
                            "ok": False,
                            "reason": "transient",
                            "failure_class": "transient",
                            "detail": img_result
                        }
                    else:
                        try:
                            mark_rejected(row["page_id"], img_result["reason"])
                        except Exception as e:
                            print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                        rejected.append({"page_id": row["page_id"], "reason": img_result["reason"]})
                        continue
                
                # Convert to job fields
                fields = row_to_job_fields(row, img_result["paths"])
                return {
                    "ok": True,
                    "fields": fields,
                    "row": {
                        "page_id": row["page_id"],
                        "title": row["title"],
                        "channel": row["channel"],
                        "price": row["price"],
                        "cost": row["cost"],
                        "hook": row["hook"],
                        "valid_until": row["valid_until"]
                    },
                    "rejected": rejected,
                    "reason": ""
                }
            
            return {
                "ok": False,
                "reason": "max_tries_reached",
                "rejected": rejected,
                "failure_class": "permanent"
            }
    
    except Exception as e:
        return {
            "ok": False,
            "reason": "transient",
            "failure_class": "transient",
            "detail": str(e)
        }

def _cli_main() -> int:
    """Handle --check CLI command."""
    if "--check" in sys.argv:
        if not os.getenv("NOTION_TOKEN"):
            print("NOTION_TOKEN not set - skipping cabinet check")
            return 0
        
        try:
            rows = query_ready("comma")
            print(f"Found {len(rows)} ready items in cabinet (read-only check)")
            return 0
        except Exception as e:
            print(f"Error checking cabinet: {e}")
            return 1
    
    return 0

if __name__ == "__main__":
    sys.exit(_cli_main())

# P1-1c additions start here
_CHECKOUT_LOCK = threading.RLock()

def checkout(channel, today=None, tool=None, fetch=None, exclude_page_ids=None, max_tries=6) -> dict:
    """Check out a product from the cabinet with thread-safe locking.
    
    Args:
        channel: Channel name ("comma" or "commafinds")
        today: Date string in YYYY-MM-DD format (default: today)
        tool: Optional sourcing tool function (name, params) -> dict
        fetch: Optional image download function (url) -> bytes
        exclude_page_ids: List of page IDs to exclude
        max_tries: Maximum number of candidates to try
        
    Returns:
        dict: {
            "ok": bool,
            "fields": dict|None,  # row_to_job_fields result if ok
            "row": dict|None,     # Selected row if ok
            "rejected": list,     # List of rejected candidates
            "reason": str,        # Failure reason if not ok
            "failure_class": str  # "transient" or "permanent"
        }
    """
    try:
        with _CHECKOUT_LOCK:
            today = today or datetime.date.today().isoformat()
            dups = recent_duplicates(today)
            exclude = set(exclude_page_ids or [])
            rejected = []
            
            for _ in range(max_tries):
                try:
                    row = pick_ready(channel, today, dups=dups, exclude_ids=exclude)
                    if not row:
                        return {
                            "ok": False,
                            "reason": "cabinet_empty",
                            "rejected": rejected,
                            "failure_class": "permanent"
                        }
                    
                    exclude.add(row["page_id"])
                    
                    # Recheck price and stock
                    price_check = recheck_price_stock(row, tool=tool)
                    if not price_check["ok"]:
                        if price_check["verdict"] in ("out_of_stock", "price_changed"):
                            try:
                                mark_rejected(row["page_id"], price_check["reason"])
                            except Exception as e:
                                print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                            rejected.append({"page_id": row["page_id"], "reason": price_check["reason"]})
                            continue
                        elif price_check["verdict"] == "transient":
                            return {
                                "ok": False,
                                "reason": "transient",
                                "failure_class": "transient",
                                "detail": price_check
                            }
                    
                    # Update price if recheck found a valid different price
                    if price_check["ok"] and price_check["observed_price"] and price_check["observed_price"] != row["price"]:
                        row = {**row, "price": price_check["observed_price"]}
                    
                    # Download images
                    img_result = download_images(row, fetch=fetch)
                    if not img_result["ok"]:
                        if img_result["transient"]:
                            return {
                                "ok": False,
                                "reason": "transient",
                                "failure_class": "transient",
                                "detail": img_result
                            }
                        else:
                            try:
                                mark_rejected(row["page_id"], img_result["reason"])
                            except Exception as e:
                                print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                            rejected.append({"page_id": row["page_id"], "reason": img_result["reason"]})
                            continue
                    
                    # Convert to job fields
                    fields = row_to_job_fields(row, img_result["paths"])
                    return {
                        "ok": True,
                        "fields": fields,
                        "row": {
                            "page_id": row["page_id"],
                            "title": row["title"],
                            "channel": row["channel"],
                            "price": row["price"],
                            "cost": row["cost"],
                            "hook": row["hook"],
                            "valid_until": row["valid_until"]
                        },
                        "rejected": rejected,
                        "reason": ""
                    }
                
                except Exception as e:
                    print(f"WARN: Error during checkout attempt: {e}")
                    continue
            
            return {
                "ok": False,
                "reason": "max_tries_reached",
                "rejected": rejected,
                "failure_class": "permanent"
            }
    
    except Exception as e:
        return {
            "ok": False,
            "reason": "transient",
            "failure_class": "transient",
            "detail": str(e)
        }

def _cli_main() -> int:
    """Handle --check CLI command."""
    if "--check" in sys.argv:
        if not os.getenv("NOTION_TOKEN"):
            print("NOTION_TOKEN not set - skipping cabinet check")
            return 0
        
        try:
            rows = query_ready("comma")
            print(f"Found {len(rows)} ready items in cabinet (read-only check)")
            return 0
        except Exception as e:
            print(f"Error checking cabinet: {e}")
            return 1
    
    return 0

if __name__ == "__main__":
    sys.exit(_cli_main())
