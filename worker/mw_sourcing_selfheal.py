# -*- coding: utf-8 -*-
"""mw_sourcing_selfheal.py — 소싱 자가개선 루프 (2026-12-26 SH)

① 입고 전 자동 선검증(예방)
   집 서버가 캐비넷 '대기' 행을 출고 후보로 볼 때(mw_cabinet.checkout) —
   실물 이미지 URL 4개 미만(IMG_LT4) · 같은 주소 반복(DUP_IMG_URL) · URL은 달라도 파일 바이트가 같은
   SHA-256 중복(DUP_IMG_HASH)이면 즉시 상태 '탈락' + 표준 코드 접두어 `[CODE] 사유`를 남긴다.
   그 밖의 기존 탈락(가격 변동 · 수익화 링크 아님 · 옵션 혼입 등)도 mw_cabinet.mark_rejected 에서 같은 표준 코드를 붙인다.
   (PRICE_MISMATCH · SPEC_MISSING · MULTI_OPTION_MIX · NON_AFFILIATE · IMG_LT4 · IMG_URL_EMPTY — 코드 8종)
   · 2026-12-28 SRC-3: IMG_URL_EMPTY(이미지 URL 없음) 추가 + '실측 스펙' 자동 승인 보류(auto_hold) 집계,
     핵심 요약 ① 의 '집 서버가 알리 이미지 4장 자동 추출' 문구 제거(뮤즈가 실물 이미지 4 URL 직접 입력)

② 탈락 사유 자동 집계 → 지침 자동 반영(자가개선)
   - 집계: 노션 🗄️ 뮤즈 상품 캐비넷 DB 에서 최근 24시간 탈락 행(상태=탈락 · last_edited_time 24시간 이내)을 읽어
     탈락 사유를 표준 코드로 분류(1행 = 대표 코드 1개).
   - 갱신 대상(0. 최근 반복 탈락 자동 경고 구간):
       ★ 1순위 — 뮤즈가 실제로 읽는 TASK 지시서 본문
           · TASK-236 (상시 소싱 지시서) 행 본문 셀 맨 위
           · 집 서버가 새로 만드는 소싱 TASK(restock · sourcing) 지시서 본문 맨 위(task_alert_prefix)
       · 보조 — 캐비넷 고정 지침 행(441670c1-3c75-819e-b928-d44f25ff4081)의 전용 마커 구간(블록)
   - 규칙: 최근 24시간 같은 코드가 2회 이상 → 탈락 직후(run_after_reject) 또는 매일 09:30 cabinet-check-0930
     (run_daily)에 갱신. 마커 구간만 지우고 새로 쓴다(무한 누적 금지). 마커가 반쪽만 있으면 아무것도 지우지 않는다.
   - 1·2 대상 모두 기존 고정 지침 본문(1~7절 / ■0~5절)은 절대 건드리지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from mw_core import DB, KST, lit, log

GUIDELINE_PAGE_ID = "441670c1-3c75-819e-b928-d44f25ff4081"
TASK236_ROW_ID = "441670c1-3c75-8157-9a6f-d76164c340ad"   # 상태창 표 TASK-236 행(상시 소싱 지시서)
SECTION_TITLE = "0. 최근 반복 탈락 자동 경고"
SECTION_TITLE_FULL = "0. 최근 반복 탈락 자동 경고 (집 서버 자동 갱신 · 매일 09:30)"
SECTION_END = "▲ 자동 경고 끝"
SECTION_END_TEXT = "▲ 자동 경고 끝 — 아래 본문은 자동으로 고치지 않습니다(사람이 관리)."
WINDOW_HOURS = 24
REPEAT_THRESHOLD = 2
PREFERRED_IMAGES = 4
STATE_KEY = "sourcing.selfheal"
DEFAULT_REF = "odqxvjmllpmpbqgrdeyv"
SOURCE_TASK_KINDS = ("restock", "sourcing")

# 1행 = 대표 코드 1개. 앞에 있는 코드가 우선한다.
CODE_ORDER = (
    "DUP_IMG_HASH", "DUP_IMG_URL", "IMG_LT4", "IMG_URL_EMPTY", "PRICE_MISMATCH",
    "SPEC_MISSING", "MULTI_OPTION_MIX", "NON_AFFILIATE",
)

# 탈락 사유 원문 → 표준 코드. 앞에 있는 규칙이 우선한다.
CODE_RULES = (
    ("DUP_IMG_HASH", ("바이트 동일", "바이트 중복", "같은 파일", "sha-256", "sha256")),
    ("DUP_IMG_URL", ("url 중복", "주소 중복", "같은 주소", "url 반복", "주소 반복", "1장 4번", "url 이 같")),
    ("IMG_LT4", ("이미지 부족", "4장 기준 미달", "4개 미만", "4장 미만", "3장만", "이미지 url 4개 미만")),
    ("IMG_URL_EMPTY", ("이미지 url 없음", "이미지url 없음", "실물 이미지 없음", "실물 이미지 url 없음", "이미지 주소 없음")),
    ("PRICE_MISMATCH", ("가격 변동", "가격 불일치", "가격 불일", "실판매가 불일치", "표시가 불일치", "마진율 25% 미만")),
    ("SPEC_MISSING", ("스펙 누락", "스펙 빈약", "스펙 부족", "스펙 미기재", "원산지 누락", "원산지 미기재", "실측 스펙 부족")),
    ("MULTI_OPTION_MIX", ("옵션 혼입", "타 옵션", "타 색상", "타 용량", "타 모델", "타 브랜드", "멀티팩", "옵션 불일치")),
    ("NON_AFFILIATE", ("수익화 링크 아님", "수익화 링크 없음", "비제휴")),
)

# 뮤즈가 다음 소싱 때 바로 피하도록 경고 줄에 붙이는 지침 문구.
CODE_GUIDE = {
    "DUP_IMG_HASH": "실물 이미지 4장이 서로 다른 파일인지 확인(같은 사진 반복 금지) · 무브랜드보다 공식 브랜드 상품 우선",
    "DUP_IMG_URL": "URL 4개가 서로 다른 주소인지 확인 · 같은 주소 복붙 금지 · 무브랜드보다 공식 브랜드 상품 우선",
    "IMG_LT4": "실물 이미지 4장을 모두 채운 뒤 입고(갤러리 3장뿐이면 탈락)",
    "IMG_URL_EMPTY": "뮤즈가 '실물 이미지' 칸에 800px 이상 이미지 URL 4개를 직접 채워 입고(집 서버 자동 추출 없음 — 12-28 확정)",
    "PRICE_MISMATCH": "캐비넷 기재가와 판매처 표시가(선택 옵션 실판매가)를 다시 대조",
    "SPEC_MISSING": "치수·무게·재질·제조/수입자·고시 원산지 실측값을 채운다(빈칸·확인 필요 금지)",
    "MULTI_OPTION_MIX": "선택 옵션 하나만 4장 · 타 색상·타 용량·멀티팩·연출컷 혼입 금지",
    "NON_AFFILIATE": "국내는 쿠팡 상품 링크 · 직구는 알리 링크만 입고(다른 몰 링크 금지)",
}

# 2026-12-26 지침 요약 — TASK-236 본문·소싱 TASK 지시서·고정 지침 행의 경고 구간에 늘 함께 적는다.
CORE_SUMMARY_LINES = (
    "· 핵심 요약 — ① 알리 browser 모드 분업(12-26 대표님 승인 → 12-28 이미지 일원화 · notes/ali-browser-mode-sourcing-guideline-20261226.md): "
    "뮤즈는 후보·가격·옵션·스펙·원산지 실측과 함께 '실물 이미지' 칸에 800px 이상 이미지 URL 4개를 직접 채워 입고"
    "(집 서버 자동 추출 없음 — 12-28 대표님 확정)",
    "· ② 교차 출처 보충 허용(12-24 확정): 같은 브랜드·같은 모델·같은 옵션임이 확인된 공식몰·제조사 이미지로 "
    "부족한 컷을 보충할 수 있음(무브랜드·타 모델·타 옵션 혼입 금지)",
    "· ③ 이미지 4장 중복 금지(6항목 게이트 ② · 12-26 05:18·05:29 실측): URL 4개가 서로 다르고 파일 바이트(SHA-256)도 "
    "서로 달라야 함 — 같은 사진 반복(1장 4번 복붙 포함) 즉시 탈락",
)

_URL_RE = re.compile(r"""https?://[^\s<>"')\]]+""")
# 2026-12-26 SH-9: 노션 캐비넷 '실물 이미지' 가 마크다운 링크 `[https://…](https://…)` 형식이면
#  같은 URL 을 라벨 안·괄호 안 2번 세어 정상 4장을 '8개 중 4개'로 오탐([DUP_IMG_URL] 탈락)했던 버그.
#  URL 을 세기 전에 링크 `[label](url)`(닫는 괄호가 잘린 오염 입력 포함)을 괄호 안 url 1개로 바꾼다.
_MD_LINK_RE = re.compile(r"\[[^\]\n]*\]\([ \t]*(https?://[^\s)]+)[ \t]*\)?")


# ------------------------------------------------------------------ 표준 코드
def classify_reason(reason) -> str:
    """탈락 사유 원문 → 표준 코드(대표 1개). 코드가 없으면 ''."""
    text = str(reason or "").strip()
    if not text:
        return ""
    if text.startswith("[") and "]" in text[:40]:
        head = text[1:text.find("]")].strip().upper()
        if head in CODE_ORDER:
            return head
    low = text.lower()
    for code, words in CODE_RULES:
        if any(w in low for w in words):
            return code
    return ""


def tag_reason(reason) -> str:
    """탈락 사유에 표준 코드 접두어 `[CODE] ` — 이미 표준 코드가 붙었거나 코드가 없으면 원문 그대로.
    (`[입고검증 FAIL] …` 처럼 다른 대괄호 라벨로 시작해도 코드가 판정되면 앞에 `[CODE] `를 붙인다.)"""
    text = str(reason or "").strip()
    if not text:
        return text
    if text.startswith("[") and "]" in text[:40] and text[1:text.find("]")].strip().upper() in CODE_ORDER:
        return text
    code = classify_reason(text)
    return f"[{code}] {text}" if code else text


# ------------------------------------------------------------------ ① 입고 전 선검증
def _url_key(url: str) -> str:
    """URL 비교용 키 — 소문자 host(www. 제거) + 경로(끝 슬래시 제거) · 쿼리·프래그먼트는 버린다."""
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return str(url or "").strip().lower()
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{host}{path}"


def raw_image_urls(row) -> list:
    """실물 이미지 URL 원문 목록(중복 제거 전) — images_raw 에 적힌 순서·개수 그대로.
    mw_cabinet._urls_from_rich(row['image_urls']) 는 중복을 지우므로 '같은 주소 4번 복붙'을 셀 수 없다 → 원문에서 뽑는다."""
    text = str((row or {}).get("images_raw") or "")
    text = _MD_LINK_RE.sub(r"\1", text)   # SH-9: `[label](url)` → url 1개로 정규화한 뒤 URL 추출
    urls = [u.rstrip(".,;:!?") for u in _URL_RE.findall(text)]
    urls = [u for u in urls if u]
    if urls:
        return urls
    return [str(u) for u in ((row or {}).get("image_urls") or []) if u]


def precheck_image_urls(row):
    """입고 전 URL 선검증 — (code, reason) 또는 None.
    · 이미지 정보가 전혀 없는 행(시험용 최소 행)은 None → 기존 download_images 경로에 맡긴다.
    · 같은 주소 반복 → DUP_IMG_URL(우선) · 4개 미만 → IMG_LT4."""
    urls = raw_image_urls(row)
    if not urls:
        return None
    n = len(urls)
    uniq = {_url_key(u) for u in urls}
    if len(uniq) < n:
        return ("DUP_IMG_URL",
                f"[DUP_IMG_URL] 실물 이미지 URL 중복 — {n}개 중 서로 다른 주소 {len(uniq)}개(같은 주소 {n - len(uniq)}개 반복) · 자동 선검증")
    if n < PREFERRED_IMAGES:
        return ("IMG_LT4",
                f"[IMG_LT4] 실물 이미지 {n}장(서로 다른 {len(uniq)}장) — 4장 필수(URL 4개 미만) · 자동 선검증")
    return None


def precheck_image_hashes(hashes):
    """입고 전 바이트 선검증 — download_images 가 돌려준 sha256 목록에 같은 해시가 2번 이상이면 DUP_IMG_HASH."""
    values = [str(h or "").strip().lower() for h in (hashes or []) if str(h or "").strip()]
    if not values:
        return None
    seen, dups = {}, []
    for i, h in enumerate(values, 1):
        if h in seen:
            dups.append((h[:12], seen[h], i))
        else:
            seen[h] = i
    if not dups:
        return None
    first = dups[0]
    return ("DUP_IMG_HASH",
            f"[DUP_IMG_HASH] 실물 이미지 바이트 중복 — {len(values)}장 중 같은 파일 {len(values) - len(seen)}장 반복"
            f"(SHA-256 {first[0]}… {first[1]}·{first[2]}컷) · 자동 선검증")


def precheck_image_count(paths, hashes=None):
    """다운로드 성공분이 4장 미만이면 IMG_LT4 — URL이 4개여도 실제로 받은 컷이 4장 미만이면 출고 금지.
    해시 목록이 없는 구식 모의 결과(기존 자체점검)는 None → 기존 경로 그대로."""
    if not hashes:
        return None
    n_paths = len([p for p in (paths or []) if p])
    n_hashes = len([h for h in (hashes or []) if h])
    n = n_paths if n_paths else n_hashes
    n = min(n, n_hashes) if n_paths else n_hashes
    if n >= PREFERRED_IMAGES:
        return None
    return ("IMG_LT4",
            f"[IMG_LT4] 실물 이미지 {n}장 확보 — 4장 필수(다운로드 성공분 4장 미만) · 자동 선검증")


# ------------------------------------------------------------------ ② 집계
def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def recent_reject_rows(now=None, hours=WINDOW_HOURS) -> list:
    """노션 캐비넷 DB에서 최근 N시간 안에 탈락된 행 — 상태=탈락 + last_edited_time on_or_after."""
    from mw_cabinet import query
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    since = _iso_utc(now - timedelta(hours=hours))
    filter_body = {"and": [
        {"property": "상태", "select": {"equals": "탈락"}},
        {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": since}},
    ]}
    return query(filter_body=filter_body)


def tally_codes(rows) -> dict:
    """행 목록 → {코드: 건수}. 코드 판정이 안 되는 탈락(편집·폐기·만료·품절 등)은 세지 않는다."""
    counts = {}
    for row in rows or []:
        code = classify_reason((row or {}).get("reject_reason"))
        if code:
            counts[code] = counts.get(code, 0) + 1
    return counts


HOLD_SPEC_WORD = "실측 스펙"


def count_spec_auto_hold(db=None, now=None, hours=WINDOW_HOURS) -> int:
    """최근 N시간 안에 '실측 스펙' 사유로 자동 승인 보류(auto_hold)된 pending 영상 수 — 자가개선 사각지대 보완(2026-12-28).
    탈락(노션 캐비넷) 집계와 별개 — 캐비넷 스펙 파싱·기재 문제가 영상 승인 단계에서 드러난 횟수다. 실패해도 0."""
    db = _db_or_env(db)
    if db is None:
        return 0
    try:
        rows = db.q("select count(*)::int as n from public.mp4_reviews where status = 'pending'"
                    " and coalesce(meta->'auto_hold'->>'reason','') like '%" + HOLD_SPEC_WORD + "%'"
                    " and (meta->'auto_hold'->>'at') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T'"
                    " and (meta->'auto_hold'->>'at')::timestamptz >= now() - interval '" + str(int(hours)) + " hours'")
    except Exception as error:  # noqa: BLE001 — 집계 실패가 자동 경고 갱신을 막지 않는다
        log("WARN", f"실측 스펙 자동승인 보류 집계 실패: {type(error).__name__}: {str(error)[:120]}")
        return 0
    try:
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return int(rows[0].get("n") or 0)
    except (TypeError, ValueError):
        pass
    return 0


def repeated_codes(counts, threshold=REPEAT_THRESHOLD) -> dict:
    """같은 코드가 threshold회 이상 — CODE_ORDER 순서 유지."""
    return {c: int((counts or {}).get(c) or 0) for c in CODE_ORDER if int((counts or {}).get(c) or 0) >= threshold}


def _signature(repeated) -> str:
    return "|".join(f"{c}:{repeated[c]}" for c in CODE_ORDER if c in (repeated or {}))


# ------------------------------------------------------------------ ② 경고 구간 내용
def render_section_lines(repeated, counts, total_rows, now, hold_spec=0) -> list[str]:
    """「0. 최근 반복 탈락 자동 경고」 본문 줄들 — TASK 지시서(평문)와 고정 지침 행(블록)이 같은 내용을 쓴다."""
    now_k = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    start = (now_k - timedelta(hours=WINDOW_HOURS)).strftime("%m-%d %H:%M")
    end = now_k.strftime("%m-%d %H:%M")
    counts = counts or {}
    repeated = repeated or {}
    flagged = sum(1 for v in counts.values() if int(v or 0) > 0)
    lines = [
        f"## {SECTION_TITLE_FULL}",
        f"· 마지막 갱신 {now_k.strftime('%Y-%m-%d %H:%M')} KST · 최근 {WINDOW_HOURS}시간({start} ~ {end} KST) "
        f"캐비넷 탈락 {int(total_rows or 0)}건 · 사유 코드 판정 {flagged}종 · "
        f"반복(같은 사유 코드 {REPEAT_THRESHOLD}회 이상) {len(repeated)}종",
    ]
    if repeated:
        for code in CODE_ORDER:
            if code in repeated:
                lines.append(f"· {code} {int(repeated[code])}회 — {CODE_GUIDE.get(code, '')}")
    else:
        lines.append(f"· 최근 {WINDOW_HOURS}시간 반복 탈락(같은 사유 코드 {REPEAT_THRESHOLD}회 이상) 없음 — "
                     "아래 핵심 요약과 고정 지침만 지키면 됩니다.")
    if int(hold_spec or 0) > 0:   # 2026-12-28: 자가개선 사각지대 — '실측 스펙' 자동 승인 보류 집계
        lines.append(f"· 실측 스펙 자동승인 보류 {int(hold_spec)}건 — 캐비넷 '스펙:' 라벨·구조를 확인"
                     "(파싱 오탐 parse_empty / 기재 부족 spec_missing)")
    lines.extend(CORE_SUMMARY_LINES)
    lines.append(SECTION_END_TEXT)
    return lines


def section_text(repeated, counts, total_rows, now, hold_spec=0) -> str:
    return "\n".join(render_section_lines(repeated, counts, total_rows, now, hold_spec))


def _rt(text) -> dict:
    return {"type": "text", "text": {"content": str(text)[:1900]}}


def render_section_blocks(repeated, counts, total_rows, now, hold_spec=0) -> list:
    """고정 지침 행(노션 블록)용 구간 블록 — heading_2(제목) + 불릿들 + 끝 마커 문단."""
    lines = render_section_lines(repeated, counts, total_rows, now, hold_spec)
    blocks = [{"object": "block", "type": "heading_2", "heading_2": {"rich_text": [_rt(SECTION_TITLE_FULL)]}}]
    for line in lines[1:-1]:
        text = line[2:] if line.startswith("· ") else line
        if line.startswith("· "):
            blocks.append({"object": "block", "type": "bulleted_list_item",
                           "bulleted_list_item": {"rich_text": [_rt(text)]}})
        else:
            blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": [_rt(text)]}})
    blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": [_rt(SECTION_END_TEXT)]}})
    return blocks


# ------------------------------------------------------------------ 보조 타겟: 고정 지침 행(블록)
def _block_text(block: dict) -> str:
    kind = (block or {}).get("type") or ""
    body = (block or {}).get(kind) or {}
    return "".join(str(t.get("plain_text") or ((t.get("text") or {}).get("content")) or "")
                   for t in (body.get("rich_text") or []))


def _block_children(block_id: str) -> list:
    from mw_moa_trigger import _notion_call
    out, cursor = [], None
    for _ in range(20):
        path = f"/blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        resp = _notion_call("GET", path) or {}
        out.extend(resp.get("results") or [])
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return out


def _is_section_start(text: str) -> bool:
    return str(text or "").strip().lstrip("# ").startswith(SECTION_TITLE)


def find_section_range(children) -> dict:
    """마커 구간 찾기 — {"start": i|None, "end": i|None, "status": "none"|"found"|"mismatch"}."""
    start_i = None
    end_i = None
    orphan_end = False
    for i, block in enumerate(children or []):
        txt = _block_text(block).strip()
        if start_i is None:
            if txt.startswith(SECTION_END):
                orphan_end = True
                break
            if _is_section_start(txt):
                start_i = i
        elif txt.startswith(SECTION_END):
            end_i = i
            break
    if start_i is None and not orphan_end:
        return {"start": None, "end": None, "status": "none"}
    if start_i is None or end_i is None or end_i <= start_i:
        return {"start": start_i, "end": end_i, "status": "mismatch"}
    return {"start": start_i, "end": end_i, "status": "found"}


def update_guideline_section(blocks, page_id=GUIDELINE_PAGE_ID) -> dict:
    """[보조] 고정 지침 행의 「0. 최근 반복 탈락 자동 경고」 구간만 덮어쓴다 — 1~7절 고정 지침은 건드리지 않는다.

    ① 기존 구간(시작 마커 ~ 끝 마커)이 있으면 그 블록들만 DELETE(아카이브) → 바로 앞 블록 뒤에 새 구간 삽입.
    ② 구간이 없으면 맨 첫 블록(안내 callout) 뒤에 새 구간 삽입.
    ③ 마커가 한쪽만 있으면 아무것도 지우거나 쓰지 않고 실패(marker_mismatch) — 고정 지침 훼손 방지.
    """
    from mw_moa_trigger import _notion_call
    children = _block_children(page_id)
    found = find_section_range(children)
    if found["status"] == "mismatch":
        return {"ok": False, "reason": "marker_mismatch", "deleted": 0, "inserted": 0, "anchor": ""}
    anchor_id = ""
    deleted = 0
    if found["status"] == "found":
        i, j = found["start"], found["end"]
        if i > 0:
            anchor_id = str(children[i - 1].get("id") or "")
        for block in children[i:j + 1]:
            _notion_call("DELETE", f"/blocks/{block['id']}")
            deleted += 1
            time.sleep(0.05)
    elif children:
        anchor_id = str(children[0].get("id") or "")
    payload = {"children": blocks}
    if anchor_id:
        payload["position"] = {"type": "after_block", "after_block": {"id": anchor_id}}
    else:
        payload["position"] = {"type": "start"}
    resp = _notion_call("PATCH", f"/blocks/{page_id}/children", payload) or {}
    # 2026-12-26 SH-7: 노션 PATCH(position) 응답 results 는 새 블록만이 아니라 삽입 지점 이후 전체를 돌려줄 수 있다
    # (실측 삽입 9블록 · results 52개) → 응답 개수 대신 다시 읽어 구간 길이로 삽입을 확인한다.
    fresh = _block_children(page_id)
    fr = find_section_range(fresh)
    inserted = (fr["end"] - fr["start"] + 1) if fr.get("status") == "found" else 0
    ok = inserted == len(blocks)
    return {"ok": ok, "reason": "" if ok else "insert_count_mismatch",
            "deleted": deleted, "inserted": inserted, "anchor": anchor_id or "start"}


# ------------------------------------------------------------------ 1순위 타겟: TASK 지시서 본문(표 행)
def _plain_rich(cell) -> str:
    if isinstance(cell, str):
        return cell
    out = []
    for t in cell or []:
        if not isinstance(t, dict):
            continue
        out.append(str(t.get("plain_text") or ((t.get("text") or {}).get("content")) or ""))
    return "".join(out)


def splice_section_text(body_text, text):
    """지시서 본문 맨 위에만 「## 0. 최근 반복 탈락 자동 경고」 구간을 둔다.
    기존 같은 구간(시작~끝 마커)은 지우고 맨 위에 새로 쓴다. 마커가 반쪽이면 (None, 'marker_mismatch') — 본문 무손상."""
    lines = str(body_text or "").splitlines()
    start = None
    end = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if start is None:
            if s.startswith(SECTION_END):
                return None, "marker_mismatch"
            if _is_section_start(s):
                start = i
        elif s.startswith(SECTION_END):
            end = i
            break
    if start is not None and end is None:
        return None, "marker_mismatch"
    if start is not None:
        rest_lines = lines[:start] + lines[end + 1:]
        body = "\n".join(rest_lines).strip("\n")
    else:
        body = "\n".join(lines).strip("\n")
    head = str(text or "").strip()
    if not body:
        return head + "\n", "ok"
    return head + "\n\n" + body, "ok"


MAX_RICH_CHARS = 1900


def _chunk_rich(text) -> list:
    """평문 → Notion rich_text 배열(1900자 이하 조각)."""
    body = str(text or "")
    return [_rt(body[i:i + MAX_RICH_CHARS]) for i in range(0, len(body), MAX_RICH_CHARS)]


def _clean_rich(cell) -> list:
    """Notion 이 돌려준 rich_text 항목을 다시 보낼 수 있는 최소 필드로 정리 — 링크·강조(서식) 보존용."""
    out = []
    for t in cell or []:
        if not isinstance(t, dict):
            continue
        kind = t.get("type") or "text"
        plain = str(t.get("plain_text") or ((t.get("text") or {}).get("content")) or "")
        if kind != "text":
            out.append({"type": "text", "text": {"content": plain}})
            continue
        body = t.get("text") or {}
        content = body.get("content")
        node = {"content": plain if content is None else str(content)}
        link = body.get("link")
        if isinstance(link, dict) and link.get("url"):
            node["link"] = {"url": str(link["url"])}
        item = {"type": "text", "text": node}
        ann = t.get("annotations") or {}
        style = {k: bool(ann.get(k)) for k in ("bold", "italic", "strikethrough", "underline", "code")}
        color = ann.get("color")
        if any(style.values()) or (color and color != "default"):
            item["annotations"] = dict(style)
            if color and color != "default":
                item["annotations"]["color"] = color
        out.append(item)
    return out


def _strip_leading_section_rich(items) -> list:
    """맨 앞 경고 구간(우리가 쓴 평문 조각)만 rich_text 에서 잘라낸다 — 나머지 항목(링크·서식)은 그대로 둔다."""
    if not items:
        return []
    head = _plain_rich([items[0]]).lstrip()
    if not _is_section_start(head):
        return list(items)
    acc = ""
    for i, item in enumerate(items):
        acc += _plain_rich([item])
        if SECTION_END in acc:
            rest = list(items[i + 1:])
            while rest and not _plain_rich([rest[0]]).strip():
                rest = rest[1:]
            return rest
    return list(items)


def update_task_instruction(row_id, text, label="") -> dict:
    """상태창 표 TASK 행(본문 = 5번째 칸) 맨 위에 경고 구간을 덮어쓴다 — 나머지 칸·기존 본문 서식(링크·강조)은 그대로.
    구간은 평문 rich_text 조각으로 맨 앞에 넣고, 기존 본문 항목은 서식 그대로 뒤에 붙인다.
    쓴 뒤 다시 읽어 맨 위가 `## 0. 최근 반복 탈락 자동 경고` 인지 확인(허위 완료 금지)."""
    from mw_moa_trigger import _notion_call
    block = _notion_call("GET", f"/blocks/{row_id}") or {}
    cells = (block.get("table_row") or {}).get("cells") or []
    if len(cells) <= 4:
        return {"ok": False, "reason": "no_body_cell", "changed": False, "row_id": row_id, "label": label}
    texts = [_plain_rich(c) for c in cells]
    new_body, status = splice_section_text(texts[4], text)
    if status != "ok":
        return {"ok": False, "reason": status, "changed": False, "row_id": row_id, "label": label}
    if new_body == texts[4]:
        return {"ok": True, "reason": "unchanged", "changed": False, "row_id": row_id, "label": label}
    rest_rich = _strip_leading_section_rich(_clean_rich(cells[4]))
    payload_cells = [_clean_rich(c) for c in cells]
    payload_cells[4] = _chunk_rich(str(text or "").strip() + "\n\n") + rest_rich
    _notion_call("PATCH", f"/blocks/{row_id}", {"table_row": {"cells": payload_cells}})
    block2 = _notion_call("GET", f"/blocks/{row_id}") or {}
    cells2 = (block2.get("table_row") or {}).get("cells") or []
    ok = bool(cells2) and _plain_rich(cells2[4]).strip().startswith("## " + SECTION_TITLE)
    return {"ok": ok, "reason": "" if ok else "verify_failed", "changed": True,
            "row_id": row_id, "label": label}


def _resolve_task236_row() -> str:
    """TASK-236 행 블록 id — 상수 우선, 실패하면 상태창 표에서 첫 칸이 'TASK-236' 인 행을 찾는다."""
    from mw_moa_trigger import _notion_call
    try:
        block = _notion_call("GET", f"/blocks/{TASK236_ROW_ID}") or {}
        if block.get("table_row"):
            return TASK236_ROW_ID
    except Exception:  # noqa: BLE001 — 행 id 가 바뀌었을 수 있다 → 표에서 찾는다
        pass
    try:
        from mw_moa_trigger import notion_list_rows
        for row in notion_list_rows() or []:
            cells = row.get("cells") or []
            if cells and str(cells[0]).strip() == "TASK-236":
                return str(row.get("id") or "")
    except Exception:  # noqa: BLE001
        return ""
    return ""


def update_task236_section(text) -> dict:
    """[1순위] 뮤즈가 실제로 읽는 TASK-236(상시 소싱 지시서) 본문 맨 위 구간 갱신."""
    try:
        row_id = _resolve_task236_row()
        if not row_id:
            return {"ok": False, "reason": "task236_not_found", "changed": False, "row_id": "", "label": "TASK-236"}
        return update_task_instruction(row_id, text, label="TASK-236")
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": f"task236_error:{type(error).__name__}:{str(error)[:120]}",
                "changed": False, "row_id": "", "label": "TASK-236"}


# ------------------------------------------------------------------ 상태(lab_settings)
def _db_or_env(db=None):
    if db is not None:
        return db
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        return None
    try:
        return DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), token)
    except Exception:  # noqa: BLE001
        return None


def _load_state(db) -> dict:
    if db is None:
        return {}
    try:
        rows = db.q("select value from public.lab_settings where key = " + lit(STATE_KEY) + " limit 1")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            value = rows[0].get("value")
            if isinstance(value, str):
                value = json.loads(value)
            if isinstance(value, dict):
                return value
    except Exception as error:  # noqa: BLE001
        log("WARN", f"자가개선 상태 조회 실패: {type(error).__name__}: {str(error)[:120]}")
    return {}


def _save_state(db, state: dict) -> bool:
    if db is None:
        return False
    try:
        db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
             + lit(STATE_KEY) + ", " + lit(json.dumps(state, ensure_ascii=False)) + "::jsonb, now(), 'sourcing_selfheal') "
             "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")
        return True
    except Exception as error:  # noqa: BLE001
        log("WARN", f"자가개선 상태 저장 실패: {type(error).__name__}: {str(error)[:120]}")
        return False


def task_alert_prefix(db=None) -> str:
    """새 소싱 TASK(restock · sourcing) 지시서 본문 맨 위에 붙일 구간 텍스트 — 상태에 캐시한 마지막 렌더 그대로.
    캐시가 없으면 ''(접두어 없이 등록 — 첫 갱신 뒤부터 붙는다)."""
    state = _load_state(_db_or_env(db))
    return str(state.get("last_section_text") or "")


# ------------------------------------------------------------------ 루프
def run_loop(now=None, db=None, force=False, recorded=None) -> dict:
    """탈락 사유 집계 → 반복 코드가 있으면(또는 force=매일 정기 집계) 경고 구간을 덮어쓴다.

    recorded: {"code": "DUP_IMG_HASH", "page_id": "..."} — 방금 mark_rejected 로 기록한 행.
      노션 조회가 그 행을 아직 못 볼 때를 대비해 조회 결과에 없으면 1건으로 더 센다.
    """
    now = now or datetime.now(KST)
    now = now.astimezone(KST) if now.tzinfo else now.replace(tzinfo=KST)
    try:
        rows = recent_reject_rows(now=now, hours=WINDOW_HOURS)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"탈락 사유 집계 조회 실패: {type(error).__name__}: {str(error)[:140]}")
        return {"ok": False, "refreshed": False, "reason": "query_error", "counts": {}, "signature": ""}
    counts = tally_codes(rows)
    code = str((recorded or {}).get("code") or "")
    pid = str((recorded or {}).get("page_id") or "")
    seen_ids = {str(r.get("page_id") or "") for r in rows or []}
    extra = 1 if (code and pid and pid not in seen_ids) else 0
    if extra:
        counts[code] = counts.get(code, 0) + 1
    total = len(rows or []) + extra
    repeated = repeated_codes(counts)
    signature = _signature(repeated)
    out = {"ok": True, "refreshed": False, "reason": "", "counts": {c: counts[c] for c in CODE_ORDER if c in counts},
           "repeated": repeated, "signature": signature, "rows": total}
    if not force and not repeated:
        out["reason"] = "no_repeat"
        return out
    db = _db_or_env(db)
    state = _load_state(db)
    today = now.date().isoformat()
    if state.get("signature") == signature:
        if not force:
            out["reason"] = "unchanged"
            return out
        if str(state.get("last_refresh_date") or "") == today and state.get("last_ok") is True:
            out["reason"] = "unchanged_today"
            return out
    hold_spec = count_spec_auto_hold(db, now)
    out["auto_hold_spec"] = hold_spec
    text = section_text(repeated, counts, total, now, hold_spec)
    blocks = render_section_blocks(repeated, counts, total, now, hold_spec)
    try:
        guideline = update_guideline_section(blocks)
    except Exception as error:  # noqa: BLE001
        guideline = {"ok": False, "reason": f"guideline_error:{type(error).__name__}", "deleted": 0, "inserted": 0}
    task236 = update_task236_section(text)
    ok = bool(guideline.get("ok")) and bool(task236.get("ok"))
    out["guideline"] = {"ok": bool(guideline.get("ok")), "reason": str(guideline.get("reason") or "")[:120],
                        "deleted": guideline.get("deleted"), "inserted": guideline.get("inserted")}
    out["task236"] = {"ok": bool(task236.get("ok")), "reason": str(task236.get("reason") or "")[:120],
                      "changed": bool(task236.get("changed"))}
    if not ok:
        out["ok"] = False
        # 1순위(TASK-236)가 성공했으면 부분 성공 — 새 소싱 TASK 접두어 캐시(last_section_text)는 최신으로 남긴다
        # (뮤즈 TASK-263 필수 2). signature·last_ok 는 양쪽 성공 시에만 확정한다.
        partial = bool(task236.get("ok")) and not bool(guideline.get("ok"))
        out["partial"] = partial
        out["reason"] = "update_failed:" + ";".join(
            x for x in [("guideline:" + out["guideline"]["reason"]) if not out["guideline"]["ok"] else "",
                        ("task236:" + out["task236"]["reason"]) if not out["task236"]["ok"] else ""] if x)
        if db is not None:
            patch = {"last_attempt_at": now.isoformat(timespec="seconds"), "last_ok": False,
                     "last_reason": out["reason"][:200]}
            if partial:
                patch.update({"last_section_text": text, "last_partial_at": now.isoformat(timespec="seconds"),
                              "last_partial_reason": out["reason"][:200]})
            state.update(patch)
            _save_state(db, state)
        return out
    out["refreshed"] = True
    out["reason"] = "refreshed"
    if db is not None:
        state.update({"signature": signature, "last_ok": True, "last_reason": "",
                      "last_refresh_at": now.isoformat(timespec="seconds"), "last_refresh_date": today,
                      "last_counts": out["counts"], "last_section_text": text})
        _save_state(db, state)
    log("INFO", f"소싱 자가개선 — 탈락 자동 경고 갱신 · 반복 {repeated or '없음'}")
    return out


def run_after_reject(code, page_id="", now=None, db=None) -> dict:
    """탈락 기록 직후 진입점 — 예외를 밖으로 내보내지 않는다."""
    try:
        return run_loop(now=now, db=db, force=False,
                        recorded={"code": str(code or ""), "page_id": str(page_id or "")})
    except Exception as error:  # noqa: BLE001
        log("WARN", f"소싱 자가개선(탈락 직후) 실패: {type(error).__name__}: {str(error)[:140]}")
        return {"ok": False, "refreshed": False, "reason": "error", "counts": {}, "signature": ""}


def run_daily(now=None, db=None) -> dict:
    """매일 09:30 cabinet-check-0930 정기 진입점 — 예외를 밖으로 내보내지 않는다."""
    try:
        return run_loop(now=now, db=db, force=True)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"소싱 자가개선(매일) 실패: {type(error).__name__}: {str(error)[:140]}")
        return {"ok": False, "refreshed": False, "reason": "error", "counts": {}, "signature": ""}


# ------------------------------------------------------------------ 단독 실행(수동 TASK 등록용)
def _cli(argv=None) -> int:
    """python mw_sourcing_selfheal.py [--prefix|--render|--run]
      --prefix (기본): 상태에 캐시한 마지막 경고 구간 텍스트를 출력 — 루다 수동 TASK·대화 이관 지시서 본문 맨 위에 복사
      --render: 지금 노션 집계를 읽어(쓰기 0) 경고 구간 텍스트를 렌더해 출력
      --run: 지금 즉시 집계·갱신 1회(force · 매일 09:30 정기와 같은 동작)"""
    args = list(sys.argv[1:] if argv is None else argv)
    now = datetime.now(KST)
    if "--run" in args:
        print(json.dumps(run_loop(now=now, force=True), ensure_ascii=False))
        return 0
    if "--render" in args:
        rows = recent_reject_rows(now=now)
        counts = tally_codes(rows)
        print(section_text(repeated_codes(counts), counts, len(rows), now, count_spec_auto_hold(None, now)))
        return 0
    print(task_alert_prefix())
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
