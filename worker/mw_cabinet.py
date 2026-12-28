"""뮤즈 상품 캐비넷 — 노션 캐비넷 조회·상태 쓰기·파서·이미지 내려받기·가격/품절 재확인·checkout.
2026-12-22 뮤즈 캐비넷 전환 P1 — P1-1a-1(상수·조회·상태 쓰기) → P1-1a-2(파서·row_to_job_fields, 하단 추가) → P1-1b(하단 추가) → P1-1c(하단 추가).
"""
import datetime
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from mw_channel_config import commerce_mode

CABINET_DB_ID = "43e670c1-3c75-8102-b358-f0e362d8523d"
CABINET_SOURCE_ID = "43e670c1-3c75-816f-9f12-000b9afc0802"
STATUS_READY = "대기"; STATUS_USED = "사용완료"; STATUS_REJECTED = "탈락"
CHANNEL_LABELS = {"comma": "국내(쉼표의자리)", "commafinds": "직구(쉼표 직구템)"}
LABEL_CHANNELS = {v: k for k, v in CHANNEL_LABELS.items()}
MIN_IMAGES = 2; MAX_IMAGES = 4; PREFERRED_IMAGES = 4
DUPLICATE_DAYS = 30
EXPIRE_REJECT_REASON = "유효기간 만료(7일 경과)"   # 2026-12-23 C-dup: 만료 스윕 탈락 사유 상수(문구 고정)
# 2026-12-25 DUP: 재입고(수정 입고)를 막지 않는 '입고·출고 단계 탈락 사유' 접두어.
# 만료·가격 변동·품절·마진 미달·이미지 불량·옵션 혼입은 상품을 고쳐 다시 넣을 수 있으므로 30일 중복에서 뺀다.
# 이 목록에 없는 탈락 사유(편집:·상품 문제:·반복 편집 차단·포맷 확인 실측 반려·검수 반려·대표 폐기 등 실제 영상 제작·승인·폐기 단계)와
# 사용완료 행은 기존대로 30일 중복 차단을 유지한다(목록에 없는 사유는 차단 유지 — 안전).
# '포맷 확인 실측 반려(Dual Slots 혼입 포함)'는 제목 잘림·아이콘 깨짐 등 포맷 결함이 섞여 있어 차단 유지.
RESTOCKABLE_REJECT_PREFIXES = (
    "유효기간 만료",
    "가격 변동",
    "품절",
    "마진율 25% 미만",
    "이미지 주소 접속 불가",
    "이미지 부족",
    "제휴 이미지 4장 기준 미달",
    "실물 이미지",
    "옵션 혼입",
    "수익화 링크 아님",     # 2026-12-25 SHP — 비제휴 판매처(네이버 단독 등) 구매 링크 → 뮤즈가 링크를 고쳐 재입고 가능
    "수익화 링크 없음",
)
# 2026-12-26 SH: 표준 탈락 사유 코드(`[CODE] 사유`) 중 재입고(수정 입고)를 막지 않는 입고·출고 단계 코드 7종.
RESTOCKABLE_REJECT_CODES = (
    "DUP_IMG_HASH",
    "DUP_IMG_URL",
    "IMG_LT4",
    "IMG_URL_EMPTY",   # 2026-12-28 CAB-1 v1.1: 이미지 URL 없음 — 뮤즈가 실물 이미지 4 URL 채워 재입고 가능
    "PRICE_MISMATCH",
    "SPEC_MISSING",
    "MULTI_OPTION_MIX",
    "NON_AFFILIATE",
)
PRICE_TOLERANCE_PCT = 10
MIN_MARGIN_PCT = 25        # 재확인 가격 기준 마진율이 이 아래면 탈락
STOCK_OUT_MARKERS = ("품절", "판매 종료", "판매종료", "판매 중지", "판매중지", "일시 품절", "out of stock", "sold out")
# 단 "품절 임박"은 제외(오탐 방지)
# 2026-12-24 AL-3: 마크다운 링크 `[https://…png](https://…png)`에서 `](…)`까지 붙어 URL이 깨지던 문제 수정
#  — URL 끝을 닫는 `)`·`]`·인용부호·공백에서 끊는다(`_URL_RE` 하나로 계속 통일 — 따옴표 규약 유지).
_URL_RE = re.compile(r"""https?://[^\s<>"')\]]+""")   # URL 추출 안전 정규식 — `r"..."` 안에 `"`를 쓰지 않는다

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
                url = url.rstrip(".,;:!?")     # 2026-12-24 AL-3: 문장 끝 문장부호 제거
                if url and url not in urls:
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

def restockable_reject(row) -> bool:
    """재입고(수정 입고) 가능한 탈락인가 — True면 30일 중복에서 뺀다.

    True: 상태 '탈락'이고 탈락 사유가 RESTOCKABLE_REJECT_PREFIXES(만료·가격 변동·품절·마진 미달·이미지 불량·옵션 혼입 등
    입고·출고 단계 사유)로 시작하는 행 → 상품을 고쳐 다시 넣어도 30일 중복으로 막지 않는다.
    False: 사용완료 행 · 영상 제작/검수/폐기 단계 탈락 · 사유 없음 → 기존대로 30일 중복 차단.
    """
    if row.get("status") != STATUS_REJECTED:
        return False
    reason = str(row.get("reject_reason") or "").strip()
    if any(reason.startswith(prefix) for prefix in RESTOCKABLE_REJECT_PREFIXES):
        return True
    # 2026-12-26 SH: 표준 코드 접두어 `[CODE] 사유` — 입고·출고 단계 코드는 재입고 허용
    if reason.startswith("[") and "]" in reason[:40]:
        return reason[1:reason.find("]")].strip().upper() in RESTOCKABLE_REJECT_CODES
    return False

def recent_duplicates(today=None, days=DUPLICATE_DAYS) -> tuple[set, set]:
    """(title_keys, link_keys) — 최근 30일 사용완료/탈락 행(재입고 가능한 탈락은 제외)"""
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
        # 2026-12-25 DUP: 만료·가격 변동·품절·이미지 불량·옵션 혼입 등 재입고(수정 입고) 가능한 탈락 행은 30일 중복에서 제외
        # (2026-12-23 C-dup 만료 예외를 일반화 — 사용완료·영상 제작/검수/폐기 탈락은 기존대로 차단)
        if restockable_reject(row):
            continue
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
    """PATCH /v1/pages/{page_id} 상태를 탈락으로 + 2026-12-26 SH 표준 코드 접두어·자가개선 집계 트리거"""
    reason = (reason or "").strip() or "대표 폐기"
    reason = _tag_reject_code(reason)
    reason = reason[:2000]
    body = {
        "properties": {
            "상태": {"select": {"name": STATUS_REJECTED}},
            "탈락 사유": {"rich_text": [{"type": "text", "text": {"content": reason}}]}
        }
    }
    resp = notion_call("PATCH", f"/v1/pages/{page_id}", body)
    try:  # 2026-12-26 SH — 탈락 사유 코드가 최근 24시간 2회↑면 자동 경고 구간(1순위 TASK-236 본문 · 보조 고정 지침 행) 갱신
        code = _reject_code(reason)
        if code:
            from mw_sourcing_selfheal import run_after_reject
            run_after_reject(code=code, page_id=page_id)
    except Exception as error:  # noqa: BLE001 — 자가개선 실패가 탈락 기록을 막지 않는다
        print(f"WARN: 소싱 자가개선 갱신 실패 {page_id}: {type(error).__name__}: {str(error)[:120]}")
    return resp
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
    
    # Parse delivery days — 2026-12-23 B4: "12월 29일-1월 05일" 같은 도착 날짜(범위)는 소요일로 오인하지 않는다
    for part in parts:
        dm = re.search(r"(\d{1,2}\s*월\s*\d{1,2}\s*일)\s*[-~–]\s*(?:(\d{1,2})\s*월\s*)?(\d{1,2}\s*일)", part)
        if dm:
            tail = (f"{dm.group(2)}월 " if dm.group(2) else "") + dm.group(3)
            result["delivery_days"] = f"{dm.group(1)}~{tail}"
            break
        dm1 = re.search(r"\d{1,2}\s*월\s*\d{1,2}\s*일", part)
        if dm1:
            result["delivery_days"] = dm1.group(0)
            break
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
                origin = re.sub(r"\s*표시(?=\s*[)）]|\s*$)", "", match.group(1)).strip()
                result["origin"] = re.sub(r"\(\s*\)", "", origin).strip()
                origin_found = True
                break
    
    if not origin_found and parts:
        last_part = parts[-1]
        # Only accept last part if it looks like a country name (1-8 chars, no spaces)
        if (len(last_part) <= 8 and not re.search(r"\s", last_part) and 
            not any(word in last_part for word in ["배송비", "배송기간", "무료"])):
            result["origin"] = last_part
    
    return result


# 2026-12-23 B3: 플레이스홀더는 "값 전체"가 이 목록 중 하나일 때만 제외한다(부분일치 금지 — "고농도 화학 물질 없음 표시" 보존)
_DETAIL_PLACEHOLDERS = ("없음", "확인 필요", "확인필요", "미확인", "n/a", "tbd", "정보 없음", "알 수 없음", "해당 없음", "미정", "추후", "검토 중")
# 한 문단 장점 후보 힌트(라벨이 없는 원문에서 장점성 조각만 selling_points로 보낸다)
_DETAIL_POINT_HINTS = ("접이식", "접기", "쌓을", "방수", "재사용", "인출", "조절", "다용도", "휴대", "수용량", "대용량", "용량",
                       "편리", "간편", "튼튼", "절약", "수납", "내구", "가벼", "성능", "구조", "포함")


def _split_detail_fragments(text: str) -> list[str]:
    """한 문장을 스펙 조각으로 분리 — 괄호 밖의 쉼표(,)·가운데점(·)·공백 포함 슬래시(' / ')만 자른다.
    2026-12-28 CAB-1 v1.1: 공백 없는 슬래시(ABS/PP · 충전/유선)와 숫자 사이 쉼표(1,200mm)는 값의 일부로 보존한다."""
    out, buf, depth = [], [], 0
    s = str(text or "")
    for i, ch in enumerate(s):
        if ch in "([（":
            depth += 1
            buf.append(ch)
        elif ch in ")]）":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif depth == 0 and ch == "·":
            out.append("".join(buf))
            buf = []
        elif depth == 0 and ch == ",":
            if 0 < i < len(s) - 1 and s[i - 1].isdigit() and s[i + 1].isdigit():
                buf.append(ch)   # 1,200mm 같은 치수 표기 — 쉼표를 값의 일부로 보존
            else:
                out.append("".join(buf))
                buf = []
        elif depth == 0 and ch == "/" and ((i > 0 and s[i - 1].isspace()) or (i + 1 < len(s) and s[i + 1].isspace())):
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return out


# ---------------------------------------------------------------- 2026-12-28 CAB-1 v1.1 — '상세 정보' 구조화 파싱
#  · 항목 구분자는 괄호 깊이 0의 공백 포함 슬래시(' / ')와 쉼표(,)만 인정하고, 공백 없는 슬래시(ABS/PP·충전/유선)와
#    숫자 사이 쉼표(1,200mm)는 값의 일부로 보존한다(뮤즈 TASK-309 필수 1).
#  · '스펙:' 라벨이 있을 때만 구조화 모드 — '스펙:·장점:·주의:' 라벨 구간 본문만 섹션으로 넣고 나머지 라벨은 버린다.
#  · '스펙:' 라벨이 있는데 구조화 결과가 0개면 폴백하지 않고 WARN 1줄 + 빈 스펙(제작회의 blocked 로 드러남 — 뮤즈 권장 2).
def _detail_warn(message: str) -> None:
    try:
        from mw_core import log as _core_log
        _core_log("WARN", message)
    except Exception:  # noqa: BLE001 — 로그 모듈을 못 읽어도 파싱은 계속한다
        print(f"WARN: {message}")


# 2026-12-28 CAB-1 v1.2: 공백 없는 '/'·가운데점('·')은 '뒤가 라벨일 때'만 구간 경계다 — 값 안의 ABS/PP·냉·온 은 보존.
_DETAIL_SEG_LABEL_RE = re.compile(
    r"^\s*(?:스펙|상세\s*스펙|핵심\s*스펙|스펙\s*정보|장점|소구점|핵심\s*포인트|특징|주의사항|주의|단점|유의|"
    r"고시\s*원산지|원산지|선택\s*옵션|실판매가|일반\s*표시가|제휴|입고검증)\s*(?:[:：(]|\s|$)")


def _detail_slash_segments(text: str) -> list[str]:
    """한 줄 '상세 정보'를 괄호 밖 구분자로 자른다 (2026-12-28 CAB-1 v1.2).
    · 구분자: 공백 포함 슬래시(' / ') · 뒤가 라벨인 가운데점(' · 스펙:') · 뒤가 라벨인 공백 없는 슬래시('선택옵션/스펙:').
    · 값 안의 공백 없는 슬래시(ABS/PP·충전/유선)와 가운데점(냉·온)은 값의 일부로 보존한다."""
    out, buf, depth = [], [], 0
    s = str(text or "")
    for i, ch in enumerate(s):
        if ch in "([（":
            depth += 1
            buf.append(ch)
        elif ch in ")]）":
            depth = max(0, depth - 1)
            buf.append(ch)
        else:
            cut = False
            if depth == 0 and ch in "/·":
                if ch == "/" and ((i > 0 and s[i - 1].isspace()) or (i + 1 < len(s) and s[i + 1].isspace())):
                    cut = True
                elif _DETAIL_SEG_LABEL_RE.match(s[i + 1:]):
                    cut = True
            if cut:
                out.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
    out.append("".join(buf))
    return out


_DETAIL_SECTION_LABEL_RE = re.compile(
    r"^(스펙|상세\s*스펙|핵심\s*스펙|스펙\s*정보|장점|소구점|핵심\s*포인트|특징|주의사항|주의|단점|유의)\s*[:：]\s*(.+)$")
_DETAIL_SPEC_LABEL_RE = re.compile(r"^(스펙|상세\s*스펙|핵심\s*스펙|스펙\s*정보)\s*[:：]\s*(.+)$")
_DETAIL_NOISE_RE = re.compile(
    r"^\s*\[?\s*(?:입고검증|제휴용?(?:\s*[:：(]|\s)|알리\s*SiteStripe|선택\s*옵션|실판매가|일반\s*표시가|"
    r"고시\s*원산지|원산지\s*[:：])")
_DETAIL_NEXT_LABEL_RE = re.compile(
    r"(?:\s|^)(?:고시\s*원산지|원산지\s*[:：]|선택\s*옵션|실판매가|일반\s*표시가|제휴|입고검증)")
_DETAIL_URL_RE = re.compile(r"https?://")
_DETAIL_PRICE_RE = re.compile(
    r"(?:[0-9][0-9,]*\s*원(?:\s|$|[.,)])|₩|[$＄]\s*[0-9]|(?:할인|수수료|적립|포인트|쿠폰)[^,:]{0,14}[0-9]+\s*%)")


def _detail_sentence_noise(sentence: str) -> bool:
    """'스펙'이 아닌 메타 문장 — 선택 옵션·실판매가·일반 표시가·고시 원산지·제휴 수수료·입고검증·이미지 대기 안내(2026-12-28)."""
    t = str(sentence or "").strip()
    if not t:
        return True
    if "입고검증" in t or "SiteStripe" in t:
        return True
    if "제휴" in t and "수수료" in t:
        return True
    if "자동 추출" in t or ("이미지" in t and "800px" in t) or ("갤러리" in t and "눈 확인" in t):
        return True
    return bool(_DETAIL_NOISE_RE.match(t))


def _detail_fragment_noise(fragment: str) -> bool:
    """스펙·장점·주의가 아닌 잡음 조각 — 가격(원·₩)·URL·할인/수수료 %·제휴/입고검증 문구(2026-12-28).
    재질 함량 %(예 폴리에스터 92%)는 할인·수수료 문맥이 아니면 보존한다."""
    t = str(fragment or "").strip()
    if not t:
        return True
    if _detail_sentence_noise(t):
        return True
    if _DETAIL_URL_RE.search(t) or _DETAIL_PRICE_RE.search(t):
        return True
    return False


def _detail_has_spec_label(text) -> bool:
    """'상세 정보' 원문에 '스펙:' 라벨이 있었는지 — 제작회의 blocked 사유에서 기재 부족과 파싱 오탐을 가르는 표시(2026-12-28)."""
    for line in str(text or "").split("\n"):
        line = re.split(r"\s*\[?\s*입고검증", line, 1)[0].strip()
        if not line:
            continue
        for seg in _detail_slash_segments(line):
            for piece in re.split(r"(?<=[.!?])\s+", seg):
                if _DETAIL_SPEC_LABEL_RE.match(piece.strip()):
                    return True
    return False


def _parse_labeled_detail_line(line: str, placeholder_exact: set) -> dict | None:
    """'스펙:' 라벨이 있는 한 줄 '상세 정보'에서 '스펙:·장점:·주의:' 라벨 구간만 구조화 파싱한다.
    '스펙:' 라벨이 없으면 None(기존 문장 분리 경로로). (2026-12-28 CAB-1 v1.1)"""
    pieces = []
    for seg in _detail_slash_segments(line):
        for piece in re.split(r"(?<=[.!?])\s+", seg):
            piece = piece.strip()
            if piece:
                pieces.append(piece)
    if not any(_DETAIL_SPEC_LABEL_RE.match(p) for p in pieces):
        return None
    out = {"specs": [], "selling_points": [], "cautions": []}
    seen = set()

    def _add(target, fragment):
        fragment = fragment.strip().strip(".。").strip()
        if not fragment or fragment.lower() in placeholder_exact:
            return
        if _detail_fragment_noise(fragment):
            return
        key = re.sub(r"\s+", " ", fragment).lower()
        if key in seen:      # 중복·공백 조각은 스펙 개수에 세지 않는다(뮤즈 권장 1)
            return
        seen.add(key)
        out[target].append(fragment)

    for piece in pieces:
        m = _DETAIL_SECTION_LABEL_RE.match(piece)
        if not m:
            continue
        label, body = m.group(1), m.group(2)
        body = _DETAIL_NEXT_LABEL_RE.split(body, 1)[0]   # 라벨 구간은 다음 라벨에서 끝난다(뮤즈 필수 1)
        if label.startswith(("주의", "단점", "유의")):
            target = "cautions"
        elif label.startswith(("장점", "소구점", "특징")) or label == "핵심 포인트":
            target = "selling_points"
        else:
            target = "specs"
        for fragment in _split_detail_fragments(body):
            _add(target, fragment)
    if not out["specs"]:
        _detail_warn("상세 정보 '스펙:' 라벨 구조화 파싱 결과 0개 — 폴백 없이 빈 스펙(제작회의 blocked 예정) · 원문: " + line[:100])
    return out


def parse_detail(text) -> dict:
    """Parse product details from raw text into structured sections.

    Args:
        text: Raw detail text — "핵심 스펙\n- Item 1\n- Item 2" 형식 또는
              줄바꿈 없는 한 문단(마침표·쉼표·가운데점·슬래시 구분)

    Returns:
        dict: {"specs": [...], "selling_points": [...], "cautions": [...]}
    """
    if not text:
        return {"specs": [], "selling_points": [], "cautions": []}

    sections = {"specs": [], "selling_points": [], "cautions": []}
    current_section = None
    placeholder_exact = {p.lower() for p in _DETAIL_PLACEHOLDERS}

    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue

        # Extract label by removing bullet/number prefix
        label = line
        is_bullet = line.startswith(("-", "•", "·", "*")) or bool(re.match(r"^\d+[.)]\s*", line))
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

        # Skip placeholders — 2026-12-23 B3: 값 "전체"가 플레이스홀더일 때만 제외(부분일치 금지)
        if stripped_label.strip(" .。").lower() in placeholder_exact:
            continue

        # 2026-12-23 B3: 라벨 없는 한 문단 → 문장·조각으로 나눠 스펙/장점/주의 후보로 분리
        # (v2 · 필수 보완 1) 이 분기에 들어온 줄은 결과와 무관하게 여기서 끝낸다 —
        # 플레이스홀더·제휴 문장만 있는 줄이 아래 일반 처리로 떨어져 specs로 되살아나지 않게.
        if not current_section and not is_bullet:
            # 2026-12-28 CAB-1 v1.1: '[입고검증 …]' 꼬리표와 그 뒤는 스펙이 아니다(한 줄·다줄 공통)
            line = re.split(r"\s*\[?\s*입고검증", line, 1)[0].strip()
            if not line:
                continue
            # 2026-12-28 CAB-1 v1.1: '스펙:' 라벨이 있는 한 줄 '상세 정보'(선택 옵션 / 실판매가 / 스펙: … /
            #   고시 원산지 / 제휴 / [입고검증 …])는 '스펙:·장점:·주의:' 라벨 구간만 구조화 파싱한다.
            labeled = _parse_labeled_detail_line(line, placeholder_exact)
            if labeled is not None:
                for _key in ("specs", "selling_points", "cautions"):
                    sections[_key].extend(labeled[_key])
                continue
            for seg in _detail_slash_segments(line):   # 2026-12-28 CAB-1 v1.1: 한 줄 슬래시 필드를 먼저 구간으로 나눈다
                for sentence in re.split(r"(?<=[.!?])\s+", seg):
                    sentence = sentence.strip()
                    if not sentence:
                        continue
                    target = None
                    sm = re.match(r"^(주의사항|주의|단점|유의)\s*[:：]\s*(.+)$", sentence)
                    lm = re.match(r"^(장점|소구점|특징|핵심 포인트)\s*[:：]\s*(.+)$", sentence)
                    if sm:
                        target, sentence = "cautions", sm.group(2)
                    elif lm:
                        target, sentence = "selling_points", lm.group(2)
                    elif _detail_sentence_noise(sentence):
                        continue  # 2026-12-28: 선택 옵션·실판매가·고시 원산지·제휴 수수료 안내 구간은 버린다
                    for fragment in _split_detail_fragments(sentence):
                        fragment = fragment.strip().strip(".").strip()
                        if not fragment or fragment.lower() in placeholder_exact:
                            continue
                        if _detail_fragment_noise(fragment):
                            continue  # 2026-12-28: 제휴·입고검증 잡음은 조각 단위로만 버린다(한 문장 전체를 버리지 않는다)
                        if target == "cautions":
                            sections["cautions"].append(fragment)
                        elif target == "selling_points" or any(h in fragment for h in _DETAIL_POINT_HINTS):
                            sections["selling_points"].append(fragment)
                        else:
                            sections["specs"].append(fragment)
            continue

        # Handle bullet points or regular lines
        if is_bullet:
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
        "commerce_mode": commerce_mode(),   # 2026-12-24 CF: 출고 시점의 상품 기준 스냅샷(제작·업로드 문구가 나중에 바뀌지 않게)
        "shipping_fee": shipping["shipping_fee"],
        "delivery_days": shipping["delivery_days"],
        "origin": shipping["origin"],
        "product_info": {
            "specs": detail["specs"],
            "spec_label": _detail_has_spec_label(row.get("detail_raw")),   # 2026-12-28 CAB-1 v1.1 — 제작회의 blocked 사유에서 parse_empty(파싱 오탐) 구분용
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

    2026-12-23 B2: 알리 /kf/ 썸네일·변환 꼬리(_220x220q75.jpg_.avif)를 떼어낸
    원본 /kf/<id>.<ext> 를 최우선 후보로 두고(모든 URL 원본 먼저), 나머지는 뒤에 붙인다.
    """
    primary, fallback, seen = [], [], set()

    def _add(bucket, url):
        if url and url not in seen:
            seen.add(url)
            bucket.append(url)

    ali_re = re.compile(r"^(https?://[^/]+/kf/.+?\.(?:jpe?g|png|webp))([_?#].*)?$", re.IGNORECASE)
    ali_bases = []
    for url in urls:  # ① 알리 원본(/kf/<id>.<ext>) — 모든 URL 원본을 먼저
        if not url:
            continue
        m = ali_re.match(url)
        if m:
            ali_bases.append(m.group(1))
            _add(primary, m.group(1))
    for base in ali_bases:  # ①-2 같은 stem의 다른 확장자(.png/.webp)
        stem = re.sub(r"\.(?:jpe?g|png|webp)$", "", base, flags=re.IGNORECASE)
        for ext in ("png", "webp"):
            _add(primary, f"{stem}.{ext}")
    for url in urls:  # ② 나머지(원본 URL·네이버 변형·확장자 없는 꼬리)
        if not url:
            continue
        _add(fallback, url)
        if "main_" in url and ".jpg" in url:
            base = url.split(".jpg")[0]
            for n in range(1, 6):
                _add(fallback, f"{base}.{n}.jpg")
        if url.endswith(".avif") and not ali_re.match(url):
            _add(fallback, url.rsplit(".", 1)[0])
    return primary + fallback


def _image_error_kind(exc):
    """이미지 다운로드 예외 → (영구 여부, 짧은 사유).

    영구(이 URL 을 다시 받아도 안 됨): 잘못된 주소(ValueError), DNS 해석 실패(도메인 없음), HTTP 404/410.
    그 밖(타임아웃·연결 실패·5xx·429 등)은 일시 오류(transient)로 본다.
    """
    if isinstance(exc, urllib.error.HTTPError):
        code = int(getattr(exc, "code", 0) or 0)
        if code in (404, 410):
            return True, f"HTTP {code}"
        return False, f"HTTP {code}"
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, socket.gaierror):
            return True, "도메인 없음(DNS 실패)"
        if isinstance(reason, ValueError):
            return True, "주소 형식 오류"
        return False, f"네트워크 오류({type(reason or exc).__name__})"
    if isinstance(exc, socket.gaierror):
        return True, "도메인 없음(DNS 실패)"
    if isinstance(exc, ValueError):
        return True, "주소 형식 오류"
    return False, f"네트워크 오류({type(exc).__name__})"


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
            "reason": str,
            "permanent_failed": [영구 오류 URL — 도메인 없음·404/410·주소 오류],
            "transient_failed": [일시 오류 URL — 타임아웃·5xx 등],
            "error_kinds": ["host: 사유", ...]
        }
    """
    result = {
        "ok": False,
        "paths": [],
        "rel": [],
        "failed": [],
        "network_failed": [],
        "transient": False,
        "reason": "",
        "permanent_failed": [],
        "transient_failed": [],
        "error_kinds": [],
        "hashes": []   # 2026-12-26 SH: 저장한 이미지 파일의 SHA-256 목록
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
    # 2026-12-24 CI: 노션 페이지 id 는 같은 타임스탬프 접두(43f670c1·43e670c1 등)를 공유해
    # 앞 8자만 쓰면 서로 다른 상품이 같은 파일명(cab-43f670c1-1.jpg)을 덮어쓴다 → 하이픈 뺀 32자 전체로 고유화.
    page_key = str(row["page_id"]).replace("-", "")
    
    for url in candidates:
        if len(result["paths"]) >= limit:
            break
            
        try:
            data = fetch(url)
        except Exception as exc:
            result["network_failed"].append(url)
            permanent, label = _image_error_kind(exc)
            (result["permanent_failed"] if permanent else result["transient_failed"]).append(url)
            host = urllib.parse.urlsplit(url).netloc.lower()
            note = f"{host}: {label}" if host else label
            if note not in result["error_kinds"]:
                result["error_kinds"].append(note)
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
        rel_path = f"hub-img/cab-{page_key}-{n}.{ext}"
        abs_path = os.path.join(root, rel_path)
        
        try:
            with open(abs_path, "wb") as f:
                f.write(data)
            result["paths"].append(abs_path)
            result["rel"].append(rel_path)
            result["hashes"].append(hashlib.sha256(data).hexdigest())   # 2026-12-26 SH
        except Exception:
            result["failed"].append(url)
            continue
    
    # Determine result status
    if len(result["paths"]) >= MIN_IMAGES:
        result["ok"] = True
    elif result["network_failed"] and len(result["network_failed"]) == len(candidates) and result["transient_failed"]:
        # 전부 실패했고 일시 오류(타임아웃·5xx 등)가 하나라도 섞임 → 지금은 통과 불가, 다음 실행에 재시도
        result["transient"] = True
        result["reason"] = f"이미지 다운로드 일시 오류 — {len(candidates)}장 모두 실패"
    elif result["network_failed"] and len(result["network_failed"]) == len(candidates):
        # 전부 영구 오류(도메인 없음·404/410·주소 오류) → 상품 데이터 문제 → 탈락 사유 남기고 다음 후보
        example = result["permanent_failed"][0] if result["permanent_failed"] else candidates[0]
        result["reason"] = (f"이미지 주소 접속 불가 — {len(candidates)}장 모두 실패 ("
                            + "; ".join(result["error_kinds"][:3]) + ") · 예: " + str(example)[:160])
    elif result["transient_failed"] and len(result["paths"]) + len(result["transient_failed"]) >= MIN_IMAGES:
        # 일부만 받았고 부족분이 일시 오류뿐 → 회복되면 최소 장수를 채울 수 있다 → 영구 탈락 대신 보류
        result["transient"] = True
        result["reason"] = (f"이미지 일부 일시 오류 — {len(result['paths'])}장 확보·"
                            f"{len(result['transient_failed'])}장 일시 실패(최소 {MIN_IMAGES}장)")
    else:
        result["reason"] = f"이미지 부족 — {len(result['paths'])}장 확보(최소 {MIN_IMAGES}장)"
    
    return result


def _tool_payload(resp):
    """browser_tool 래퍼({ok, tool, data, error, needs_login, elapsed_s})에서 data(dict)만 꺼낸다.

    - 래퍼 모양('ok'와 'data' 키가 함께 있음): ok=False·needs_login=True 또는 data가 dict가 아니면(None·비dict) {}.
    - 래퍼 모양이 아니면(모의·구형 도구가 알맹이를 바로 준 경우): ok=False·needs_login만 거르고 그대로 돌려준다.
    """
    if not isinstance(resp, dict):
        return {}
    if resp.get("ok") is False or resp.get("needs_login"):
        return {}
    if "ok" in resp and "data" in resp:
        payload = resp.get("data")
        return payload if isinstance(payload, dict) else {}
    return resp


def _stock_out_hit(text):
    """STOCK_OUT_MARKERS 부분일치 검사. '반품절차'의 '품절'은 오탐이므로 앞 글자가 '반'이면 제외하고, '품절 임박'·'품절임박'은 제거한다."""
    if not text:
        return None
    s = str(text).lower().replace("품절 임박", "").replace("품절임박", "")
    for m in STOCK_OUT_MARKERS:
        if m == "품절":
            pos = 0
            while True:
                i = s.find("품절", pos)
                if i < 0:
                    break
                if i == 0 or s[i - 1] != "반":
                    return m
                pos = i + 1
        elif m in s:
            return m
    return None


# ---------------------------------------------------------------- 2026-12-25 SHP: 직구(알리) 옵션 토큰
# 알리 상품 페이지는 SKU 옵션마다 가격이 다르고 첫 화면은 '기본 선택 옵션' 가격이다
# (예: 로코렌 10000mAh 행인데 기본 선택 5000mAh — 10000mAh 가격을 읽으려면 그 옵션을 골라야 한다).
# 캐비넷 제목·상세의 용량·사이즈 토큰을 aliexpress_product(option_tokens=…)에 넘긴다.
ALI_OPTION_TOKEN_RE = re.compile(r"((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s?(mah|ml|gb|tb|겹|매|입|인치|cm|mm|l)(?![a-z0-9])", re.I)


_CALC_CAP = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s?(?:mah|ml|gb|tb|겹|매|입|인치|cm|mm|l)"


def _ali_calc_context(text: str, start: int, end: int) -> bool:
    """합산·곱셈 **표현식** 안의 용량 토큰인가(토큰 *추출*에서 빼기 위한 정밀 판정 — v1.3).
    맞음: '5000mAh×2' · '5000mAh x2' · '5000mAh+5000mAh' · '5000mAh×2=10000mAh' · '5000mAh x2 = 10000mAh' · '5000mAh+5000mAh=10000mAh'
    아님: '10000mAh + 케이스' · '10000mAh + 22.5W'(구성·스펙 나열) · '용량=10000mAh'"""
    s = str(text or "")
    after = s[end:end + 24]
    before = s[max(0, start - 32):start]
    if re.match(r"\s*[×*]\s*\d+", after) or re.match(r"\s*[xX]\s*\d+", after):          # 토큰 뒤 곱셈 '×2' · 'x2'
        return True
    if re.match(r"\s*\+\s*" + _CALC_CAP + r"(?![a-z0-9])", after, re.I):                # 토큰 뒤 '+ 용량 토큰'
        return True
    if re.search(r"=\s*$", before) and re.search(r"[+×*]|[xX]\s*\d", before):           # '…연산자 =' 직전의 결과 토큰
        return True
    if re.search(r"[+×*]\s*$", before) and re.search(_CALC_CAP, before, re.I):          # 앞 용량 토큰과 연산자로 이어진 토큰
        return True
    return False


def _ali_toks_in(text: str) -> list:
    """텍스트의 용량·사이즈 토큰 — 쉼표 숫자 정규화('10,000mAh' → '10000mAh') · 합산 표기(×2·=·+·x2) 토큰 제외."""
    out = []
    s = str(text or "")
    for m in ALI_OPTION_TOKEN_RE.finditer(s):
        if _ali_calc_context(s, m.start(), m.end()):
            continue
        tok = (m.group(1).replace(",", "") + m.group(2)).replace(" ", "")
        if tok.lower() not in [x.lower() for x in out]:
            out.append(tok)
    return out


def _ali_has_raw_token(text: str) -> bool:
    return ALI_OPTION_TOKEN_RE.search(str(text or "")) is not None


def _ali_unit_of(tok: str) -> str:
    return re.sub(r"^[0-9.]+", "", str(tok or "")).lower()


def ali_option_tokens(row: dict) -> list:
    """알리 SKU 옵션 **목표** 토큰(단위별 1개) — 제목 우선, 제목에 없을 때만 상세 첫 토큰.
    2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 4): 상세에 '옵션 5000mAh/10000mAh' 처럼 다른 옵션이 나열돼 있어도
    목표가 흔들리지 않게 **상세 나열 토큰은 목표에서 제외**한다. 같은 단위(예: mAh) 토큰이 여럿이면 첫 토큰을 목표로 삼는다.
    예: '로코렌 10000mAh …'(상세에 5000mAh/10000mAh 나열) → ['10000mAh'] · 'SEAMETAL 72L' → ['72L'] · 'Ortizan 40W' → []."""
    row = row or {}
    title = row.get("title") or ""
    title_toks = _ali_toks_in(title)
    # v1.2 — 제목에 토큰이 보이는데 전부 합산 표기(예: '5000mAh×2=10000mAh')면 목표 없음(상세 나열로 흘러가지 않는다)
    if title_toks or _ali_has_raw_token(title):
        source = title_toks
    else:
        source = _ali_toks_in(" ".join(str(row.get(k) or "") for k in ("detail_raw", "summary")))
    out, units = [], set()
    for tok in source:
        u = _ali_unit_of(tok)
        if u in units:
            continue
        units.add(u)
        out.append(tok)
    return out[:4]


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

    attempts = []  # 2026-12-23 TASK-076: 시도 기록(국내 comma uncertain 통과 근거)
    # 2026-12-24 CF: 직구 제휴(commafinds) 또는 제휴 모드(COMMERCE_MODE=affiliate)면 사입 마진 기준(25%)을 적용하지 않는다
    # (제휴 캐비넷 행은 원가 칸=배송비 포함 실제 구매가, 마진율 칸=제휴 수수료율이라 사입 마진 계산이 성립하지 않는다)
    is_affiliate = row.get("channel") == "commafinds" or commerce_mode() == "affiliate"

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

        # Check margin first — 2026-12-23 B5: 직구(commafinds) 제휴 상품은 마진 25% 검사를 건너뛴다
        if not is_affiliate and margin < MIN_MARGIN_PCT:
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
            ai_resp = tool("aliexpress_product", {"url": row["link"], "option_tokens": ali_option_tokens(row)})
            data = _tool_payload(ai_resp)  # 2026-12-23 TASK-076: browser_tool 래퍼 언랩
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
                if _stock_out_hit(data.get("stock_status", "")):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result

                check_price(int(price), "certain", "aliexpress_product")
                return result
        except Exception as e:
            print(f"WARN: recheck_price_stock aliexpress 오류: {type(e).__name__}: {str(e)[:120]}")
            return result

    # Domestic product check (Naver shopping search)
    try:
        search_resp = tool("naver_shopping_search", {"keyword": row["title"], "limit": 10})
        search_data = _tool_payload(search_resp)  # 2026-12-23 TASK-076: 래퍼 언랩(실측 data: keyword·items·checked_at)
        items = search_data.get("items") or search_data.get("results") or []
        attempts.append(f"naver items={len(items)}")
        if not items:
            raise ValueError("No search results")

        # Find matching product by link_key or title_key
        matched = None
        match_confidence = "uncertain"
        for item in items:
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
                # Check stock status (실측 items에 stock_status 키 없음 → 빈값 유지)
                if _stock_out_hit(matched.get("stock_status", "")):
                    result["verdict"] = "out_of_stock"
                    result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                    return result

                check_price(int(price), match_confidence, "naver_shopping_search")
                return result
            attempts.append("naver matched_no_price")
        else:
            attempts.append("naver no_match")
    except Exception as e:
        attempts.append("naver error")
        print(f"WARN: recheck_price_stock naver 오류: {type(e).__name__}: {str(e)[:120]}")

    # Fallback to direct page fetch
    try:
        page_resp = tool("fetch_page", {"url": row["link"]})
        page_data = _tool_payload(page_resp)  # 2026-12-23 TASK-076: 래퍼 언랩(실측 data: url·title·text·images)
        if not page_data:
            attempts.append("fetch empty")
        else:
            # Check stock status from page text ('반품절차'의 '품절' 오탐은 _stock_out_hit가 제외)
            page_text = (page_data.get("text") or "").lower()
            attempts.append(f"fetch text={len(page_text)}")
            if _stock_out_hit(page_text):
                result["verdict"] = "out_of_stock"
                result["reason"] = f"품절 — 판매처 페이지에서 품절 확인 ({result['checked_at'][:16]} 재확인)"
                return result

            # Try to extract price from structured data or text
            price = None
            match_confidence = "uncertain"
            if page_data.get("price"):
                price = page_data["price"]
                match_confidence = "certain"
            else:
                # Find first KRW price in text
                match = re.search(r"[0-9][0-9,]{2,8}\s*원", page_text)
                if match:
                    price = int(match.group().replace(",", "").replace("원", "").strip())
                    attempts.append(f"fetch price_text={price}")

            if price:
                check_price(price, match_confidence, "fetch_page")
    except Exception as e:
        attempts.append("fetch error")
        print(f"WARN: recheck_price_stock fetch 오류: {type(e).__name__}: {str(e)[:120]}")

    # 2026-12-23 TASK-076 S2-②: 국내(comma)는 확인 불가(uncertain)면 탈락시키지 않고 통과(탈락 유예)
    if row.get("channel") == "comma" and result.get("verdict") == "transient":
        result["ok"] = True
        result["verdict"] = "ok"
        result["match_confidence"] = "uncertain"
        result["observed_price"] = None
        result["reason"] = "확인 불가 — 국내(comma) uncertain 통과·탈락 유예 (" + "; ".join(attempts) + ")"
        result["attempts"] = attempts
        return result

    return result

# 2026-12-24 AL(발급 시점 이동): 제휴 링크 발급은 출고(checkout)에서 하지 않는다 — 업로드 직전(mw_upload.ensure_affiliate_link).
#   출고는 원본 판매처 주소만 fields["link"] 로 넘기고, 발급 실패로 인한 출고 보류(link_deferred)는 생기지 않는다.

# 2026-12-26 SH — 자가개선 루프(mw_sourcing_selfheal) 안전 위임 4종. 모듈이 없거나 실패하면 원래 동작 그대로.
def _reject_code(reason: str) -> str:
    """탈락 사유 → 표준 코드(대표 1개). 코드가 없거나 모듈 오류면 ''."""
    try:
        from mw_sourcing_selfheal import classify_reason
        return classify_reason(reason)
    except Exception:  # noqa: BLE001
        return ""


def _tag_reject_code(reason: str) -> str:
    """탈락 사유에 표준 코드 접두어 `[CODE] ` — 이미 붙었거나 코드가 없으면 원문 그대로."""
    try:
        from mw_sourcing_selfheal import tag_reason
        return tag_reason(reason)
    except Exception:  # noqa: BLE001
        return reason


def _image_url_guard(row: dict):
    """입고 전 URL 선검증(이미지 URL 4개 미만·중복 URL) → (code, reason) 또는 None."""
    try:
        from mw_sourcing_selfheal import precheck_image_urls
        return precheck_image_urls(row)
    except Exception:  # noqa: BLE001
        return None


def _image_hash_guard(img_result: dict):
    """입고 전 바이트 선검증(서로 다른 URL이어도 SHA-256 동일) → (code, reason) 또는 None."""
    try:
        from mw_sourcing_selfheal import precheck_image_hashes
        return precheck_image_hashes((img_result or {}).get("hashes"))
    except Exception:  # noqa: BLE001
        return None


def _image_count_guard(img_result: dict):
    """입고 전 장수 선검증(다운로드 성공분 4장 미만) → (code, reason) 또는 None."""
    try:
        from mw_sourcing_selfheal import precheck_image_count
        return precheck_image_count((img_result or {}).get("paths"), (img_result or {}).get("hashes"))
    except Exception:  # noqa: BLE001
        return None


def _affiliate_precheck_guard(row: dict):
    """2026-12-26 AP — 출고 전 제휴 가능 여부 사전 체크(알리 API 1회 · api 모드만) → (verdict, reason) 또는 None.
    · non_affiliate → 탈락([NON_AFFILIATE]) · transient → 대기 보류 · ok/off/모듈 오류 → None(현행 진행)."""
    try:
        from mw_affiliate_link import precheck_link
        res = precheck_link(str((row or {}).get("link") or ""), channel=str((row or {}).get("channel") or ""))
    except Exception as error:  # noqa: BLE001 - 가드 모듈 오류로 출고를 멈추지 않는다
        print(f"WARN: 제휴 사전 체크 확인 실패 {str((row or {}).get('page_id') or '')[:8]}: "
              f"{type(error).__name__}: {str(error)[:120]}")
        return None
    if not isinstance(res, dict) or res.get("ok"):
        return None
    return (str(res.get("verdict") or "transient"), str(res.get("reason") or "unknown")[:140])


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
            "rejected": list,     # List of rejected candidates (영구 탈락 — 상태 '탈락' 기록)
            "deferred": list,     # List of transient-deferred candidates (상태 '대기' 유지 — 다음 실행 재시도)
            "link_deferred": list, # 2026-12-24 AL: 항상 빈 목록 — 발급 시점 이동으로 출고 보류 없음(호환용 필드)
            "reason": str,        # Failure reason if not ok
            "failure_class": str  # "transient" or "permanent"
        }
    """
    today = today or datetime.date.today().isoformat()
    rejected = []
    deferred = []
    link_deferred = []   # 2026-12-24 AL: 발급 시점 이동으로 항상 빈 목록(호환용 — 아래 분기들은 그대로 동작)
    result = None

    def _done(res):
        """락을 놓은 뒤 호출한다 — 탈락·보류·출고 실패가 있으면 뮤즈 재입고 요청(중복 방지는 mw_restock)을 시도하고 결과를 돌려준다."""
        res.setdefault("link_deferred", link_deferred)
        # 2026-12-24 AL: 제휴 링크 발급 실패만으로 보류된 것은 상품 문제가 아니다 — 재입고 요청을 하지 않는다
        if res.get("link_deferred") and not (res.get("rejected") or res.get("deferred")):
            return res
        if res.get("rejected") or res.get("deferred") or not res.get("ok"):
            _notify_restock(channel, res.get("rejected") or [], res.get("deferred") or [], today)
        return res

    try:
        with _CHECKOUT_LOCK:
            dups = recent_duplicates(today)
            exclude = set(exclude_page_ids or [])
            # 2026-12-24 AL(발급 시점 이동): 출고 시점에는 제휴 링크를 발급하지 않는다 — 원본 판매처 주소(link)만 보존한다.
            #   발급은 승인 통과 뒤 업로드 직전(mw_upload.ensure_affiliate_link)에서 한 번만 한다.

            for _ in range(max_tries):
                try:
                    row = pick_ready(channel, today, dups=dups, exclude_ids=exclude)
                except Exception as e:
                    result = {
                        "ok": False,
                        "reason": "transient",
                        "failure_class": "transient",
                        "rejected": rejected,
                        "deferred": deferred,
                        "detail": str(e)
                    }
                    break
                
                if not row:
                    if deferred or link_deferred:      # 남은 후보가 일시 오류·링크 발급 실패로 보류됐을 뿐 → 다음 실행에서 재시도(transient)
                        result = {
                            "ok": False,
                            "reason": "transient",
                            "failure_class": "transient",
                            "rejected": rejected,
                            "deferred": deferred,
                            "link_deferred": link_deferred,
                            "detail": {"deferred": deferred, "link_deferred": link_deferred}
                        }
                    else:
                        result = {
                            "ok": False,
                            "reason": "cabinet_empty",
                            "rejected": rejected,
                            "deferred": deferred,
                            "failure_class": "permanent"
                        }
                    break
                
                exclude.add(row["page_id"])
                
                # 2026-12-26 SH — 입고 전 자동 선검증(예방): 실물 이미지 URL 4개 미만·중복 URL → 즉시 '탈락' + 표준 코드 사유
                _pre = _image_url_guard(row)
                if _pre:
                    _pre_reason = _pre[1]
                    try:
                        mark_rejected(row["page_id"], _pre_reason)
                    except Exception as e:
                        print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                    rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "reason": _pre_reason})
                    continue
                
                # 2026-12-25 SHP — 수익화 전용 소싱: 국내(comma)=쿠팡 · 직구(commafinds)=알리 구매 링크만 출고한다.
                # 비제휴 판매처(네이버 단독 등) 구매 링크는 탈락 사유를 남기고 다음 후보로 넘긴다.
                # 사진 교차 출처는 이 가드와 무관하다 — 구매 링크(row["link"])만 본다.
                try:
                    from mw_upload import monetizable_link_reason, monetize_guard_active
                    _mon = (monetizable_link_reason(row.get("channel") or "", row.get("link") or "")
                            if monetize_guard_active(row.get("channel") or "") else "")
                except Exception as error:  # noqa: BLE001 - 가드 모듈 오류로 출고를 멈추지 않는다
                    _mon = ""
                    print(f"WARN: 수익화 링크 가드 확인 실패 {row.get('page_id')}: {type(error).__name__}: {str(error)[:120]}")
                if _mon:
                    try:
                        mark_rejected(row["page_id"], _mon)
                    except Exception as e:
                        print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                    rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "reason": _mon})
                    continue
                
                # 2026-12-26 AP — 출고 전 제휴 가능 여부 사전 체크(알리 제휴 API 1회 · MP4 제작 전):
                #   promotion_link 없음(resp_code 200) → 제작하지 않고 즉시 탈락 [NON_AFFILIATE] · 일시 오류는 대기 보류
                _ap = _affiliate_precheck_guard(row)
                if _ap and _ap[0] == "non_affiliate":
                    _ap_reason = f"[NON_AFFILIATE] 알리 제휴 링크 없음(제휴 대상 아님) — {_ap[1]} · 자동 선검증"
                    try:
                        mark_rejected(row["page_id"], _ap_reason)
                    except Exception as e:
                        print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                    rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "reason": _ap_reason})
                    continue
                if _ap and _ap[0] == "transient":
                    _ap_reason = f"제휴 링크 발급 확인 일시 오류 — {_ap[1]}"
                    deferred.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "stage": "affiliate", "reason": _ap_reason})
                    print(f"WARN: 캐비넷 출고 보류 — {row.get('title') or row['page_id']} · affiliate · {_ap_reason[:120]}")
                    continue
                
                # Recheck price and stock
                price_check = recheck_price_stock(row, tool=tool)
                if not price_check["ok"]:
                    if price_check["verdict"] in ("out_of_stock", "price_changed"):
                        try:
                            mark_rejected(row["page_id"], price_check["reason"])
                        except Exception as e:
                            print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                        rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                         "link": row.get("link") or "", "reason": price_check["reason"]})
                        continue
                    elif price_check["verdict"] == "transient":
                        # 일시 오류(타임아웃·5xx 등) → 이 후보는 상태 '대기' 유지(보류)하고 다음 후보로
                        reason = price_check.get("reason") or "가격·재고 확인 일시 오류"
                        deferred.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                         "link": row.get("link") or "", "stage": "recheck", "reason": reason})
                        print(f"WARN: 캐비넷 출고 보류 — {row.get('title') or row['page_id']} · recheck · {str(reason)[:120]}")
                        continue
                
                # Update price if recheck found a valid different price
                if price_check["ok"] and price_check["observed_price"] and price_check["observed_price"] != row["price"]:
                    row = {**row, "price": price_check["observed_price"]}
                
                # Download images
                img_result = download_images(row, fetch=fetch)
                if not img_result["ok"]:
                    if img_result["transient"]:
                        # 일시 오류(타임아웃·5xx 등) → 보류(상태 '대기' 유지)하고 다음 후보로
                        reason = img_result.get("reason") or "이미지 다운로드 일시 오류"
                        deferred.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                         "link": row.get("link") or "", "stage": "images", "reason": reason})
                        print(f"WARN: 캐비넷 출고 보류 — {row.get('title') or row['page_id']} · images · {str(reason)[:120]}")
                        continue
                    else:
                        try:
                            mark_rejected(row["page_id"], img_result["reason"])
                        except Exception as e:
                            print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                        rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                         "link": row.get("link") or "", "reason": img_result["reason"]})
                        continue
                
                # 2026-12-26 SH — 입고 전 자동 선검증(예방): 서로 다른 URL이어도 파일 바이트(SHA-256)가 같으면 같은 사진 → 즉시 '탈락'
                _dup = _image_hash_guard(img_result)
                if _dup:
                    _dup_reason = _dup[1]
                    for _saved in img_result.get("paths") or []:
                        try:
                            os.remove(_saved)   # 방금 저장한 중복 사진 파일 정리(허브에 남기지 않는다)
                        except OSError as _rm_error:
                            print(f"WARN: 중복 사진 파일 정리 실패 {_saved}: {_rm_error}")
                    try:
                        mark_rejected(row["page_id"], _dup_reason)
                    except Exception as e:
                        print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                    rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "reason": _dup_reason})
                    continue
                
                # 2026-12-26 SH v1.1 — URL 4개여도 실제로 받은 사진이 4장 미만이면 출고 금지(IMG_LT4 · 뮤즈 TASK-263 필수 1)
                #   · 일시 오류로 빠진 컷이 있으면 기존처럼 '대기' 유지 보류(deferred) · 아니면 탈락 + 부분 사진 정리
                _short = _image_count_guard(img_result)
                if _short:
                    _short_reason = _short[1]
                    if img_result.get("transient_failed"):
                        deferred.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                         "link": row.get("link") or "", "stage": "images",
                                         "reason": _short_reason + " · 일시 오류 컷 다음 실행 재시도"})
                        print(f"WARN: 캐비넷 출고 보류 — {row.get('title') or row['page_id']} · images · {str(_short_reason)[:120]}")
                        continue
                    for _saved in img_result.get("paths") or []:
                        try:
                            os.remove(_saved)   # 4장 미만으로 탈락한 부분 사진 정리
                        except OSError as _rm_error:
                            print(f"WARN: 부족 사진 파일 정리 실패 {_saved}: {_rm_error}")
                    try:
                        mark_rejected(row["page_id"], _short_reason)
                    except Exception as e:
                        print(f"WARN: Failed to mark rejected {row['page_id']}: {e}")
                    rejected.append({"page_id": row["page_id"], "title": row.get("title") or "",
                                     "link": row.get("link") or "", "reason": _short_reason})
                    continue
                
                # Convert to job fields
                fields = row_to_job_fields(row, img_result["paths"])
                result = {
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
                    "deferred": deferred,
                    "link_deferred": link_deferred,
                    "reason": ""
                }
                break
            
            else:                 # max_tries 전부 시도(전부 탈락·보류) 또는 후보 없음 → break 없이 끝남
                if deferred or link_deferred:          # 시도 상한(기본 6건)까지 모두 일시 오류로 보류 → 다음 실행에서 재시도
                    result = {
                        "ok": False,
                        "reason": "transient",
                        "failure_class": "transient",
                        "rejected": rejected,
                        "deferred": deferred,
                        "link_deferred": link_deferred,
                        "detail": {"deferred": deferred, "link_deferred": link_deferred}
                    }
                else:
                    result = {
                        "ok": False,
                        "reason": "max_tries_reached",
                        "rejected": rejected,
                        "deferred": deferred,
                        "failure_class": "permanent"
                    }
    
    except Exception as e:
        result = {
            "ok": False,
            "reason": "transient",
            "failure_class": "transient",
            "rejected": rejected,
            "deferred": deferred,
            "detail": str(e)
        }

    return _done(result)

def _notify_restock(channel, rejected, deferred, today=None) -> dict:
    """출고 탈락·보류·실패를 뮤즈 캐비넷 재입고 요청(mw_restock.request_restock)에 넘긴다.

    판단(대기 5건 미만·같은 날 같은 채널 1회·하루 상한·08:00~09:30 조용한 시간)은 mw_restock 이 한다.
    무슨 일이 있어도 checkout 결과를 막지 않는다(예외는 WARN 만).
    """
    try:
        from mw_restock import request_restock
        return request_restock(channel, rejected=rejected or [], deferred=deferred or [],
                               source="checkout", today=today)
    except Exception as error:  # noqa: BLE001
        print(f"WARN: 캐비넷 재입고 요청 실패: {type(error).__name__}: {str(error)[:120]}")
        return {}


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

# ---- 2026-12-23: 입고·만료 1회 자동 점검 (C1) -------------------------------
def expire_stale(today=None) -> dict:
    """유효기간이 지난 '대기' 행 → '탈락' + '유효기간 만료(7일 경과)' (만료 스윕, 멱등)."""
    from mw_core import log
    today = today or datetime.date.today().isoformat()
    flt = {"and": [
        {"property": "상태", "select": {"equals": STATUS_READY}},
        {"property": "유효기간", "date": {"before": today}},
    ]}
    raw = query(filter_body=flt)
    rows = [r for r in raw
            if r.get("status") == STATUS_READY and r.get("valid_until") and r["valid_until"] < today]
    rows.sort(key=lambda r: (r.get("valid_until") or "", r.get("page_id") or ""))
    expired, errors = [], []
    for row in rows:
        try:
            mark_rejected(row["page_id"], EXPIRE_REJECT_REASON)
            expired.append({"page_id": row["page_id"], "title": row.get("title") or "",
                            "channel": row.get("channel") or "", "valid_until": row.get("valid_until") or ""})
        except Exception as error:  # noqa: BLE001 — 한 건 실패가 나머지 정리를 막지 않는다
            log("WARN", f"만료 탈락 처리 실패 {row.get('page_id')}: {str(error)[:140]}")
            errors.append({"page_id": row["page_id"], "error": str(error)[:200]})
    return {"ok": not errors, "date": today, "expired": expired,
            "expired_count": len(expired), "errors": errors, "queried": len(raw)}


def stock_counts(today=None) -> dict:
    """국내(comma)·직구(commafinds) 사용 가능 대기 재고 — 30일 중복은 usable에서 제외,
    유효기간이 빈 '대기' 행은 no_date로 따로 센다."""
    today = today or datetime.date.today().isoformat()
    dups = recent_duplicates(today)
    channels = {}
    for ch in ("comma", "commafinds"):
        rows = query_ready(ch, today)
        usable = [r for r in rows if not is_duplicate(r, dups)]
        all_ready = query(filter_body={"and": [
            {"property": "상태", "select": {"equals": STATUS_READY}},
            {"property": "구분", "select": {"equals": CHANNEL_LABELS.get(ch, "")}},
        ]})
        no_date = [r for r in all_ready
                   if r.get("status") == STATUS_READY and r.get("channel") == ch and not r.get("valid_until")]
        channels[ch] = {"ready": len(rows), "usable": len(usable),
                        "duplicate": len(rows) - len(usable), "no_date": len(no_date),
                        "queried": len(all_ready)}
    return {"date": today, "channels": channels}

