# -*- coding: utf-8 -*-
"""mw_flyer_hub.py — 전단지 제휴 2차: hub-partners.json / hub.html 자동 반영 (2026-12-29 FH-3)

설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §5-2 · §5-5(R-1·R-2) · §3-6 · §4-5
연결: mw_flyer_card(카드 렌더·공식 원본 사본) → 이 모듈(자산 커밋 → [게시 뒤] 카드 커밋 · 만료/중단 제거).
      허브 상태는 mw_flyer_store.set_hub_state / mark_posted / mark_hub_removed 로만 옮긴다.

순서(설계서 §5-2 — 2단계)
  ① 자산 단계(게시 전): hub-img/affiliate/ 에 카드 PNG·공식 원본 → 커밋 1 → Pages 200 + 바이트 일치 → hub_state='assets_committed'
  ② 카드 단계(게시 성공 뒤): hub-partners.json products +1(+ disclosures[]·subtitle · hub.html 고지 줄·partner-sub 보정)
     → 커밋 1 → Pages 200 + 본문에 새 slug + products 수 +1 → hub_active=true · hub_state='committed' → store.mark_posted()
  ③ 만료·중단 제거: hub-partners.json 에서 slug 제거 → 커밋 1 → Pages 200 + slug 미포함 → hub_state='removed' · hub_active=false

안전장치
  · 잠금(worker_claims 고정 행 1개)을 잡은 뒤에만 파일 편집·git·Pages·상태 갱신을 한다(편집이 잠금 밖에 남지 않는다).
    잠금 행 host 컬럼에 소유 토큰(`host#uuid`)을 넣어, 갱신(renew)·해제(release)는 **자신이 잡은 행만** 건드린다.
    TTL 600초 — git 명령 최대 3회(각 120초) + Pages 확인 최악 160초보다 길다 · 커밋 뒤 Pages 확인 전에 renew 로 다시 늘린다.
  · git 커밋은 **대상 경로로 한정**한다: 시작 전에 대상 밖 tracked 변경이 있으면 `dirty_tree` 로 fail-closed,
    `git commit -m … -- <paths>` (pathspec) · 커밋에 들어간 파일 목록이 대상과 정확히 같는지 확인.
    실패 원복은 `git reset --mixed <base>` + **대상 경로만** 되돌림(무관한 dirty 파일은 보존).
    push 거절 시 pull --rebase 1회 재시도.
  · hub-partners.json 은 쓰기 전에 JSON 파싱·검증 — 실패 시 쓰지 않는다. 포맷은 기존과 같은 indent=2 + 끝 줄바꿈.
  · 기존 항목은 건드리지 않는다(append/remove 1건만) · 중복(slug·추적 링크) 거부.
  · Pages 확인은 HTTP 200 + 내용(바이트 크기 일치 / 새 slug 포함 + products 수 +1 / slug 미포함)까지.
  · 네트워크는 Pages 확인(GET)만 — Threads·Instagram 호출 0 (외부 게시는 3차 mw_flyer_publish 몫).
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import mw_flyer_card as CARD
import mw_flyer_gate as G
import mw_flyer_store as STORE
from mw_core import lit, proc_flags

KST = timezone(timedelta(hours=9))

PAGES_BASE = (os.environ.get("HUB_PAGES_BASE") or "https://fishboy917.github.io/lab-studio-messenger").rstrip("/")
HUB_JSON = "hub-partners.json"
HUB_HTML = "hub.html"
HUB_LOCK_KEY = "f1e5a000-0000-4000-8000-000000000001"   # worker_claims.message_id — 허브 커밋 전용 잠금 행(고정)
HUB_LOCK_AGENT = "flyer_hub_lock"
HUB_LOCK_TTL_SECONDS = 600
PAGES_ATTEMPTS = int(os.environ.get("HUB_PAGES_ATTEMPTS") or "20")   # 2026-12-30 FL 버그① — 8(≈40초) → 20(≈100초)
PAGES_DELAY = float(os.environ.get("HUB_PAGES_DELAY") or "5.0")
UA = "lab-studio-messenger-worker/1.0 (+https://fishboy917.github.io/lab-studio-messenger/)"

# 2026-12-30 FL 버그③ — worker 가 만드는 전단지 카드는 전시·여행·숙소 그룹 기본(설악워터피아 처럼 group 없는 카드가
#   전체 탭 맨 끝 제목 없는 섹션으로 튀지 않게 hub-partners.json 기존 group 값과 글자 그대로 같게 넣는다).
PRODUCT_GROUP_DEFAULT = "🎟️ 전시·여행·숙소"

SUBTITLE_SUFFIX = "에서 지금 챙길 만한 것"
# 허브 footer 고지 줄에 이미 그 제휴사 이야기가 있는지 보는 키(문구가 정본 A 와 달라 키워드로 본다).
FOOTER_KEYS = {"coupang_travel": "쿠팡 파트너스", "adpick": "애드픽", "ohou": "오늘의집", "tenping": "텐핑"}
MALL_CTA = {"trip.com": "트립닷컴에서 보기", "myrealtrip": "마이리얼트립에서 보기", "traveloka": "트래블로카에서 보기"}


# ---------------------------------------------------------------- 작은 도우미
def _now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def _today_kst() -> str:
    return datetime.now(KST).date().isoformat()


def _esc(text) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _norm_title(text) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "")).lower()


def dump_partners(data: dict) -> str:
    """hub-partners.json 직렬화 — 기존 파일과 같은 indent=2 + 끝 줄바꿈(기존 항목 무수정)."""
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def cta_text(item: dict) -> str:
    """카드 CTA — 애드픽은 몰별 고정 문구, 그 외는 제휴사 매트릭스의 고정 문구."""
    partner = str((item or {}).get("partner") or "")
    mall = str((item or {}).get("mall") or "")
    if partner == "adpick" and mall in MALL_CTA:
        return MALL_CTA[mall]
    spec = G.partner_spec(partner)
    return str((spec or {}).get("cta") or "자세히 보기")


def product_entry(item: dict) -> dict:
    """flyer_items 1행 → hub-partners.json products 원소(기존 10건과 같은 필드 순서)."""
    slug = str(item.get("hub_slug") or "").strip()
    summary = item.get("summary")
    if isinstance(summary, str):
        summary = [summary]
    summary = [str(x).strip() for x in (summary or []) if str(x).strip()]
    title = str(item.get("title") or "").strip()
    price_text = str(item.get("price_text") or "").strip()
    entry = {
        "slug": slug,
        "platform": str(item.get("platform") or "").strip(),
        "platform_label": str(item.get("platform_label") or "").strip(),
        "title": title,
        "summary": summary,
        "price_text": price_text,
        "orig_text": str(item.get("orig_text") or "").strip(),
        "off_text": str(item.get("off_text") or "").strip(),
        "cta": cta_text(item),
        "affiliate_url": str(item.get("tracking_url") or "").strip(),
        "image": CARD.card_rel(slug),
        "image_alt": (title + " " + price_text + " 정보 카드").strip(),
        "as_of": str(item.get("as_of") or "").strip()[:10],
        "group": PRODUCT_GROUP_DEFAULT,
    }
    if item.get("ongoing") is not True and str(item.get("valid_until") or "").strip():
        entry["valid_until"] = str(item.get("valid_until")).strip()[:10]
    return entry


# ---------------------------------------------------------------- 중복 사실(G-08 보강 — hub-partners.json)
def hub_dup_facts(item: dict, repo_root) -> dict:
    """hub-partners.json 과의 겹침 — slug · 추적 링크 · 제목(정규화 포함/일치).
    2027-01-01 GJ — 자기 허브 카드(이미 커밋된 같은 행: hub_state='committed' · hub_active)는 중복이 아니다.
    그 행의 슬러그 항목 1개만 건너뛴다 — 다른 행이 같은 슬러그를 점유하면 DB find_dup_facts(exclude_id)가 그대로 잡는다."""
    out = {"hub_slug_exists": False, "tracking_url_exists": False, "title_overlap": False}
    try:
        data = json.loads((Path(str(repo_root)) / HUB_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    item = item if isinstance(item, dict) else {}
    slug = str(item.get("hub_slug") or "").strip()
    track = str(item.get("tracking_url") or "").strip()
    title = _norm_title(item.get("title"))
    own_slug = slug if (slug and str(item.get("hub_state") or "") == "committed"
                        and item.get("hub_active") is True) else ""
    for p in (data.get("products") or []):
        pslug = str(p.get("slug") or "")
        if own_slug and pslug == own_slug:
            continue          # 자기 카드 — 중복 아님(2027-01-01 GJ)
        if slug and pslug == slug:
            out["hub_slug_exists"] = True
        if track and str(p.get("affiliate_url") or "").strip() == track:
            out["tracking_url_exists"] = True
        pt = _norm_title(p.get("title"))
        if title and pt and (title == pt or title in pt or pt in title):
            out["title_overlap"] = True
    return out


def merge_dup_facts(dup: dict, item: dict, repo_root) -> dict:
    """1차 store.find_dup_facts() 가 만든 dup(5키)에 hub-partners.json 사실을 OR 로 합친다 — gate.run_gate(dup=…) 입력."""
    base = dict(dup or {})
    hub = hub_dup_facts(item, repo_root)
    base["hub_slug_exists"] = bool(base.get("hub_slug_exists")) or hub["hub_slug_exists"]
    base["title_overlap"] = bool(base.get("title_overlap")) or hub["title_overlap"]
    base["link_overlap"] = bool(base.get("link_overlap")) or hub["tracking_url_exists"]
    for key in ("dedupe_30d", "tracking_30d"):
        base.setdefault(key, 0)
    return base


# ---------------------------------------------------------------- hub-partners.json · hub.html 파일 편집(순수 FS)
def _add_subtitle_label(subtitle: str, label: str) -> str:
    sub = str(subtitle or "").strip()
    if not label or label in sub:
        return sub
    if sub.endswith(SUBTITLE_SUFFIX):
        head = sub[: -len(SUBTITLE_SUFFIX)].rstrip(" ·")
        return (head + " · " + label + SUBTITLE_SUFFIX) if head else (label + SUBTITLE_SUFFIX)
    return (sub + " · " + label) if sub else label


def _top_block(html: str) -> tuple:
    idx = html.find("disc-tag")
    if idx < 0:
        return -1, -1
    end = html.find("</aside>", idx)
    return idx, (end if end >= 0 else -1)


def _footer_block(html: str) -> tuple:
    idx = html.find("<footer")
    if idx < 0:
        return -1, -1
    end = html.find("</footer>", idx)
    return idx, (end if end >= 0 else -1)


def _insert_top_disclosure(html: str, disc: str) -> str:
    idx, end = _top_block(html)
    if idx < 0 or end < 0:
        return html
    div_end = html.find("</div>", idx, end)
    if div_end < 0:
        return html
    line_start = html.rfind("\n", 0, div_end) + 1
    if line_start <= 0:
        line_start = div_end
    return html[:line_start] + "        <p>" + _esc(disc) + "</p>\n" + html[line_start:]


def _insert_footer_disclosure(html: str, disc: str) -> str:
    idx, end = _footer_block(html)
    if idx < 0 or end < 0:
        return html
    line_start = html.rfind("\n", idx, end) + 1
    if line_start <= 0:
        line_start = end
    return html[:line_start] + "    <p>※ " + _esc(disc) + "</p>\n" + html[line_start:]


def _set_partner_sub(html: str, subtitle: str) -> str:
    marker = '<p class="partner-sub">'
    idx = html.find(marker)
    if idx < 0:
        return html
    end = html.find("</p>", idx)
    if end < 0:
        return html
    return html[: idx + len(marker)] + _esc(subtitle) + html[end:]


def _partner_sub_text(html: str) -> str:
    marker = '<p class="partner-sub">'
    idx = html.find(marker)
    if idx < 0:
        return ""
    end = html.find("</p>", idx)
    if end < 0:
        return ""
    return html[idx + len(marker): end].strip()


def apply_card_to_hub(repo_root, item: dict, today: str | None = None) -> dict:
    """hub-partners.json 에 카드 1건 append + 필요하면 disclosures[]·subtitle·hub.html 고지 줄·partner-sub 보정.
    쓰기 전 검증 — JSON 이 깨져 있으면 쓰지 않는다. 기존 항목·기존 문구는 건드리지 않는다."""
    root = Path(str(repo_root))
    jpath = root / HUB_JSON
    hpath = root / HUB_HTML
    try:
        raw_json = jpath.read_text(encoding="utf-8")
        data = json.loads(raw_json)
    except (OSError, ValueError):
        return {"ok": False, "reason": "hub_json_invalid"}
    if not isinstance(data, dict) or not isinstance(data.get("products"), list):
        return {"ok": False, "reason": "hub_json_invalid"}
    item = item if isinstance(item, dict) else {}
    slug = str(item.get("hub_slug") or "").strip()
    if not slug:
        return {"ok": False, "reason": "missing_field:hub_slug"}
    for key in ("platform", "platform_label", "title", "tracking_url", "as_of"):
        if not str(item.get(key) or "").strip():
            return {"ok": False, "reason": "missing_field:" + key}
    summary = item.get("summary")
    if isinstance(summary, str):
        summary = [summary]
    if not isinstance(summary, list) or not [x for x in summary if str(x).strip()]:
        return {"ok": False, "reason": "missing_field:summary"}
    track = str(item.get("tracking_url") or "").strip()
    products = data["products"]
    for p in products:
        if str(p.get("slug") or "") == slug:
            if str(p.get("affiliate_url") or "").strip() == track:
                return {"ok": True, "already": True, "changed": [], "files": [],
                        "count_before": len(products), "count_after": len(products), "slug": slug}
            return {"ok": False, "reason": "duplicate_slug"}
    for p in products:
        if str(p.get("affiliate_url") or "").strip() == track:
            return {"ok": False, "reason": "duplicate_tracking_url"}

    changed = ["products", "updated_at"]
    entry = product_entry(item)
    data["products"].append(entry)
    data["updated_at"] = str(today or _today_kst())

    disc = G.disclosure_a(item.get("partner"))
    if disc:
        disclosures = data.get("disclosures")
        if not isinstance(disclosures, list):
            disclosures = []
            data["disclosures"] = disclosures
        if disc not in [str(x) for x in disclosures]:
            disclosures.append(disc)
            changed.append("disclosures")

    spec = G.partner_spec(item.get("partner"))
    label = str((spec or {}).get("label") or item.get("platform_label") or "").strip()
    subtitle = str(data.get("subtitle") or "")
    if label and label not in subtitle:
        subtitle = _add_subtitle_label(subtitle, label)
        data["subtitle"] = subtitle
        changed.append("subtitle")

    new_json = dump_partners(data)
    files = [HUB_JSON]
    jpath.write_text(new_json, encoding="utf-8", newline="\n")

    if hpath.exists():
        try:
            html = hpath.read_text(encoding="utf-8")
        except OSError:
            html = ""
        new_html = html
        if disc:
            t0, t1 = _top_block(new_html)
            if t0 >= 0 and t1 > t0 and disc not in new_html[t0:t1]:
                new_html = _insert_top_disclosure(new_html, disc)
                changed.append("hub_html_top")
            f0, f1 = _footer_block(new_html)
            key = FOOTER_KEYS.get(str(item.get("partner") or ""), label)
            if f0 >= 0 and f1 > f0 and key and key not in new_html[f0:f1]:
                new_html = _insert_footer_disclosure(new_html, disc)
                changed.append("hub_html_footer")
            if label and label not in _partner_sub_text(new_html):
                subbed = _set_partner_sub(new_html, subtitle)
                if subbed != new_html:
                    changed.append("hub_html_sub")
                new_html = subbed
        if new_html != html:
            hpath.write_text(new_html, encoding="utf-8", newline="\n")
            files.append(HUB_HTML)

    return {"ok": True, "already": False, "changed": changed, "files": files, "slug": slug,
            "count_before": len(products) - 1, "count_after": len(products), "entry": entry}


def remove_card_from_hub(repo_root, slug: str, today: str | None = None) -> dict:
    """hub-partners.json 에서 slug 1건 제거(다른 항목·전역 고지는 그대로 — 완전 제거 기본값)."""
    root = Path(str(repo_root))
    jpath = root / HUB_JSON
    try:
        data = json.loads(jpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "reason": "hub_json_invalid"}
    if not isinstance(data, dict) or not isinstance(data.get("products"), list):
        return {"ok": False, "reason": "hub_json_invalid"}
    products = data["products"]
    target = str(slug or "").strip()
    idx = next((i for i, p in enumerate(products) if str(p.get("slug") or "") == target), None)
    if idx is None:
        return {"ok": True, "already": True, "changed": False, "files": [],
                "count_before": len(products), "count_after": len(products), "slug": target}
    products.pop(idx)
    data["updated_at"] = str(today or _today_kst())
    jpath.write_text(dump_partners(data), encoding="utf-8", newline="\n")
    return {"ok": True, "already": False, "changed": True, "files": [HUB_JSON],
            "count_before": len(products) + 1, "count_after": len(products), "slug": target}


# ---------------------------------------------------------------- Pages 확인 (HTTP GET 만)
def _http_get(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def _with_cache_bust(url: str) -> str:
    return url + ("&" if "?" in url else "?") + "t=" + str(int(time.time()))


def verify_pages_asset(rel_path: str, expected_bytes: int, *, base: str | None = None, http_get=None,
                       attempts: int | None = None, delay: float | None = None) -> dict:
    """Pages 카드 PNG 실접속 — HTTP 200 + 바이트 크기 일치(같을 때까지 재시도)."""
    url = _with_cache_bust((base or PAGES_BASE).rstrip("/") + "/" + str(rel_path).lstrip("/"))
    tries = max(1, int(PAGES_ATTEMPTS if attempts is None else attempts))
    wait = PAGES_DELAY if delay is None else float(delay)
    getter = http_get or _http_get
    last = ""
    for i in range(tries):
        try:
            status, body = getter(url)
        except Exception as e:  # noqa: BLE001
            status, body = 0, b""
            last = "http_error:" + str(e)[:80]
        size = len(body) if isinstance(body, (bytes, bytearray)) else 0
        if status == 200 and size == int(expected_bytes) and size > 0:
            return {"ok": True, "status": 200, "bytes": size, "attempts": i + 1}
        last = f"status={status} bytes={size}"
        if i + 1 < tries:
            time.sleep(wait)
    return {"ok": False, "reason": "pages_asset_mismatch", "detail": last, "attempts": tries}


def _parse_products(body):
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    data = json.loads(body)
    products = data.get("products") if isinstance(data, dict) else None
    if not isinstance(products, list):
        raise ValueError("no products")
    return products


def verify_pages_card(slug: str, expected_count: int, *, base: str | None = None, http_get=None,
                      attempts: int | None = None, delay: float | None = None) -> dict:
    """Pages hub-partners.json — HTTP 200 + 새 slug 포함 + products 수 == expected_count."""
    url = _with_cache_bust((base or PAGES_BASE).rstrip("/") + "/" + HUB_JSON)
    tries = max(1, int(PAGES_ATTEMPTS if attempts is None else attempts))
    wait = PAGES_DELAY if delay is None else float(delay)
    getter = http_get or _http_get
    last = ""
    for i in range(tries):
        try:
            status, body = getter(url)
            if status == 200:
                products = _parse_products(body)
                slugs = [str(p.get("slug") or "") for p in products]
                if str(slug) in slugs and len(products) == int(expected_count):
                    return {"ok": True, "status": 200, "count": len(products), "attempts": i + 1}
                last = f"count={len(products)} slug={'y' if str(slug) in slugs else 'n'}"
            else:
                last = f"status={status}"
        except Exception as e:  # noqa: BLE001
            last = "error:" + str(e)[:80]
        if i + 1 < tries:
            time.sleep(wait)
    return {"ok": False, "reason": "pages_card_mismatch", "detail": last, "attempts": tries}


def verify_pages_removed(slug: str, *, base: str | None = None, http_get=None,
                         attempts: int | None = None, delay: float | None = None) -> dict:
    """Pages hub-partners.json — HTTP 200 + slug 미포함 확인."""
    url = _with_cache_bust((base or PAGES_BASE).rstrip("/") + "/" + HUB_JSON)
    tries = max(1, int(PAGES_ATTEMPTS if attempts is None else attempts))
    wait = PAGES_DELAY if delay is None else float(delay)
    getter = http_get or _http_get
    last = ""
    for i in range(tries):
        try:
            status, body = getter(url)
            if status == 200:
                products = _parse_products(body)
                slugs = [str(p.get("slug") or "") for p in products]
                if str(slug) not in slugs:
                    return {"ok": True, "status": 200, "count": len(products), "attempts": i + 1}
                last = "still_present"
            else:
                last = f"status={status}"
        except Exception as e:  # noqa: BLE001
            last = "error:" + str(e)[:80]
        if i + 1 < tries:
            time.sleep(wait)
    return {"ok": False, "reason": "pages_remove_mismatch", "detail": last, "attempts": tries}


# ---------------------------------------------------------------- worker_claims 잠금 (소유 토큰 · TTL 600초 lease)
def acquire_lock(db, *, ttl_seconds: int = HUB_LOCK_TTL_SECONDS, host: str = "") -> str:
    """worker_claims 고정 행 1개로 허브 커밋 직렬화 — 성공하면 소유 토큰(`host#uuid`), 실패하면 ''.
    만료(TTL) 행은 회수한 뒤 INSERT … ON CONFLICT DO NOTHING RETURNING 으로 1명만 잡는다."""
    base_host = (host or socket.gethostname() or "host").strip()
    token = base_host + "#" + uuid.uuid4().hex
    try:
        db.q("delete from public.worker_claims where message_id = " + lit(HUB_LOCK_KEY) + "::uuid and agent_key = "
             + lit(HUB_LOCK_AGENT) + " and claimed_at < now() - interval '" + str(int(ttl_seconds)) + " seconds'")
        rows = db.q("insert into public.worker_claims (message_id, agent_key, host) values (" + lit(HUB_LOCK_KEY)
                    + "::uuid, " + lit(HUB_LOCK_AGENT) + ", " + lit(token)
                    + ") on conflict (message_id) do nothing returning message_id::text as id")
        return token if (isinstance(rows, list) and rows) else ""
    except Exception:  # noqa: BLE001
        return ""


def renew_lock(db, token) -> bool:
    """보유 중 갱신 — 소유 토큰(host)이 일치하는 행만 claimed_at=now() (남의 잠금은 못 늘린다)."""
    if not token:
        return False
    try:
        rows = db.q("update public.worker_claims set claimed_at = now() where message_id = " + lit(HUB_LOCK_KEY)
                    + "::uuid and agent_key = " + lit(HUB_LOCK_AGENT) + " and host = " + lit(str(token))
                    + " returning message_id::text as id")
        return bool(isinstance(rows, list) and rows)
    except Exception:  # noqa: BLE001
        return False


def release_lock(db, token) -> bool:
    """자신이 잡은 행만 해제 — 소유 토큰(host)이 다르면 지우지 않는다(남의 잠금 보호)."""
    if not token:
        return False
    try:
        db.q("delete from public.worker_claims where message_id = " + lit(HUB_LOCK_KEY) + "::uuid and agent_key = "
             + lit(HUB_LOCK_AGENT) + " and host = " + lit(str(token)))
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- git 커밋·푸시 (대상 경로만 · rebase 1회 · 대상만 원복)
def _git(repo_root, *args, timeout: int = 120):
    proc = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, timeout=timeout, **proc_flags())
    out = (proc.stdout or b"").decode("utf-8", "replace") + (proc.stderr or b"").decode("utf-8", "replace")
    return proc.returncode, out.strip()


def _status_paths(out: str) -> list:
    """git status --porcelain 출력에서 경로만 뽑는다(맨 앞 공백이 잘려도 견디게 분리 파싱)."""
    paths = []
    for line in (out or "").splitlines():
        s = line.strip()
        if not s:
            continue
        parts = s.split(None, 1)
        if len(parts) < 2:
            continue
        rest = parts[1].strip()
        if " -> " in rest:
            rest = rest.split(" -> ")[-1].strip()
        if rest.startswith('"') and rest.endswith('"'):
            rest = rest[1:-1]
        if rest:
            paths.append(rest)
    return paths


def _restore_paths(repo_root, target: str, rel_paths, git_func) -> None:
    """대상 경로만 target 시점으로 되돌린다 — target 에 없는 파일은 지우고, 무관한 dirty 파일은 건드리지 않는다."""
    for rel in rel_paths:
        rc, _ = git_func(repo_root, "cat-file", "-e", target + ":" + rel)
        path = Path(str(repo_root)) / rel
        if rc == 0:
            git_func(repo_root, "checkout", target, "--", rel)
        elif path.exists():
            try:
                path.unlink()
            except OSError:
                pass


def _revert(repo_root, base_sha: str, rebased: bool, rel_paths, git_func) -> None:
    """실패 원복 — HEAD·인덱스는 base(또는 rebase 뒤 origin/main)로, 대상 경로만 되돌림(git reset --hard 금지)."""
    if rebased:
        git_func(repo_root, "rebase", "--abort")
        git_func(repo_root, "fetch", "-q", "origin")
        target = "origin/main"
    else:
        target = base_sha
    git_func(repo_root, "reset", "--mixed", "-q", target)
    _restore_paths(repo_root, target, rel_paths, git_func)


def _cleanup_paths(repo_root, rel_paths, git_func) -> None:
    """편집·렌더 뒤 실패한 대상을 HEAD 상태로 되돌린다(HEAD 에 없으면 파일 삭제)."""
    _restore_paths(repo_root, "HEAD", [p for p in rel_paths if p], git_func)


def commit_and_push(repo_root, rel_paths, message: str, *, git_func=None) -> dict:
    """대상 경로만 git add → `git commit -m … -- <paths>` → push origin HEAD:main.
    — 대상 경로에 바뀐 것 없음: 이미 반영된 상태(재시도)로 보고 성공(no_changes).
    — 대상 밖 tracked 변경이 있으면 `dirty_tree` fail-closed(섞임 0).
    — 커밋 파일 목록이 대상과 다르면 원복하고 실패.
    — push 거절: pull --rebase origin main 1회 → 재시도 → 실패하면 대상 경로만 원복."""
    g = git_func or _git
    rel_paths = [str(x) for x in rel_paths]
    rc, base = g(repo_root, "rev-parse", "HEAD")
    if rc != 0:
        _cleanup_paths(repo_root, rel_paths, g)
        return {"ok": False, "error": "head_failed", "base": "", "sha": "", "rebased": False, "no_changes": False}
    base = base.strip()
    rc, st = g(repo_root, "status", "--porcelain", "--", *rel_paths)
    if rc != 0:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "status_failed:" + st[-160:], "base": base, "sha": "", "rebased": False, "no_changes": False}
    if not [ln for ln in st.splitlines() if ln.strip()]:
        return {"ok": True, "error": "", "base": base, "sha": base[:7], "rebased": False, "no_changes": True}
    rc, all_st = g(repo_root, "status", "--porcelain", "-uno")
    if rc != 0:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "status_failed:" + all_st[-160:], "base": base, "sha": "", "rebased": False, "no_changes": False}
    outside = [p for p in _status_paths(all_st) if p not in rel_paths]
    if outside:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "dirty_tree:" + ",".join(outside[:5]), "base": base, "sha": "", "rebased": False, "no_changes": False}
    rc, out = g(repo_root, "add", "--", *rel_paths)
    if rc != 0:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "add_failed:" + out[-160:], "base": base, "sha": "", "rebased": False, "no_changes": False}
    rc, staged = g(repo_root, "diff", "--cached", "--name-only", "--", *rel_paths)
    staged_list = sorted(x.strip() for x in staged.splitlines() if x.strip())
    if not staged_list:
        return {"ok": True, "error": "", "base": base, "sha": base[:7], "rebased": False, "no_changes": True}
    rc, all_staged = g(repo_root, "diff", "--cached", "--name-only")
    all_staged_list = sorted(x.strip() for x in all_staged.splitlines() if x.strip())
    if all_staged_list != staged_list:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "staged_outside_paths:" + ",".join(p for p in all_staged_list if p not in rel_paths)[:160],
                "base": base, "sha": "", "rebased": False, "no_changes": False}
    rc, email = g(repo_root, "config", "user.email")
    identity = [] if (rc == 0 and email.strip()) else ["-c", "user.name=Lab Studio Hub", "-c", "user.email=fishboy917@gmail.com"]
    rc, out = g(repo_root, *identity, "commit", "-m", message, "--", *rel_paths)
    if rc != 0:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "commit_failed:" + out[-160:], "base": base, "sha": "", "rebased": False, "no_changes": False}
    rc, names = g(repo_root, "show", "--name-only", "--format=", "HEAD")
    committed = sorted(x.strip() for x in names.splitlines() if x.strip())
    if committed != staged_list:
        _revert(repo_root, base, False, rel_paths, g)
        return {"ok": False, "error": "commit_files_mismatch:" + ",".join(committed[:5]), "base": base, "sha": "",
                "rebased": False, "no_changes": False}
    rc, sha = g(repo_root, "rev-parse", "--short", "HEAD")
    sha = sha.strip()
    rc, out = g(repo_root, "push", "origin", "HEAD:main")
    rebased = False
    if rc != 0:
        rc2, out2 = g(repo_root, "pull", "--rebase", "origin", "main")
        rebased = True
        if rc2 == 0:
            rc, out = g(repo_root, "push", "origin", "HEAD:main")
            if rc == 0:
                rc3, sha = g(repo_root, "rev-parse", "--short", "HEAD")
                sha = sha.strip()
        else:
            out = out2 or out
    if rc != 0:
        _revert(repo_root, base, rebased, rel_paths, g)
        return {"ok": False, "error": "push_failed:" + out[-200:], "base": base, "sha": "", "rebased": rebased, "no_changes": False}
    return {"ok": True, "error": "", "base": base, "sha": sha.strip(), "rebased": rebased, "no_changes": False}


# ---------------------------------------------------------------- ① 자산 커밋 (게시 전) → hub_state='assets_committed'
def commit_assets(db, repo_root, item: dict, official_image_path, *, official_media_path=None, font_dir=None,
                  git_func=None, http_get=None, pages_attempts=None, pages_delay=None, use_lock: bool = True) -> dict:
    """잠금 → 카드 PNG 렌더 + 공식 원본 사본 → hub-img/affiliate/ 커밋 1 → Pages 200 + 바이트 일치
    → hub_state='assets_committed' → 잠금 해제. 실패 시 커밋·편집 원복 · hub_state 는 그대로."""
    root = Path(str(repo_root))
    g = git_func or _git
    item = item if isinstance(item, dict) else {}
    token = ""
    if use_lock and db is not None:
        token = acquire_lock(db)
        if not token:
            return {"ok": False, "reason": "lock_busy"}
    try:
        staged = CARD.stage_assets(root, item, official_image_path, official_media_path=official_media_path, font_dir=font_dir)
        if not staged.get("ok"):
            slug = str(item.get("hub_slug") or "").strip()
            if slug:
                _cleanup_paths(root, [CARD.card_rel(slug), CARD.official_rel(slug, item)], g)
            return {"ok": False, "reason": staged.get("reason") or "stage_failed", "checks": staged.get("checks")}
        paths = [staged["card_rel"], staged["media_rel"]]
        title = str(item.get("title") or staged["card_rel"]).strip()
        message = "feat(hub): 제휴 추천 자산 — " + title + " 카드·공식 이미지"
        res = commit_and_push(root, paths, message, git_func=git_func)
        if not res.get("ok"):
            return {"ok": False, "reason": "git_commit_failed", "detail": res.get("error") or "", "commit": ""}
        if token and not renew_lock(db, token):
            return {"ok": False, "reason": "lock_lost", "commit": res.get("sha") or ""}
        pv = verify_pages_asset(staged["card_rel"], staged["card_bytes"], http_get=http_get,
                                attempts=pages_attempts, delay=pages_delay)
        if not pv.get("ok"):
            return {"ok": False, "reason": "pages_verify_failed", "detail": pv.get("detail") or "",
                    "commit": res.get("sha") or ""}
        if db is not None and item.get("id"):
            ok_state = STORE.set_hub_state(db, item.get("id"), "assets_committed",
                                           card_path=staged["card_rel"], media_path=staged["media_rel"])
            if not ok_state:
                return {"ok": False, "reason": "state_update_failed", "commit": res.get("sha") or ""}
        return {"ok": True, "reason": "", "commit": res.get("sha") or "", "card_rel": staged["card_rel"],
                "media_rel": staged["media_rel"], "card_bytes": staged["card_bytes"],
                "card_sha256": staged["card_sha256"], "media_sha256": staged["media_sha256"],
                "hub_state": "assets_committed", "no_changes": bool(res.get("no_changes")),
                "rebased": bool(res.get("rebased"))}
    finally:
        if token:
            release_lock(db, token)


# ---------------------------------------------------------------- ② 카드 커밋 (게시 성공 뒤) → hub_state='committed' → posted
def commit_card(db, repo_root, item: dict, *, git_func=None, http_get=None, pages_attempts=None, pages_delay=None,
                use_lock: bool = True, today: str | None = None) -> dict:
    """잠금 → hub-partners.json 에 카드 추가 → 커밋 1 → Pages 200 + 새 slug + products +1
    → store.mark_posted()(완료 조건 3개 충족 시 status='posted') · 조건 미달이면 set_hub_state('committed', hub_active=true)
    → 잠금 해제. ok = 허브 반영 완료(커밋·Pages·허브 상태 반영). posted = 게시 완료 조건 충족 여부.
    실패 시 커밋 원복 · hub_state 는 'pending_card' 유지(3차 flyer_tick R-2 재시도 대상)."""
    root = Path(str(repo_root))
    item = item if isinstance(item, dict) else {}
    token = ""
    if use_lock and db is not None:
        token = acquire_lock(db)
        if not token:
            return {"ok": False, "reason": "lock_busy"}
    try:
        applied = apply_card_to_hub(root, item, today=today)
        if not applied.get("ok"):
            return {"ok": False, "reason": applied.get("reason") or "apply_failed"}
        slug = applied["slug"]
        files = applied.get("files") or [HUB_JSON]
        platform_label = str(item.get("platform_label") or "").strip()
        title = str(item.get("title") or "").strip()
        message = "feat(hub): 제휴 추천 — " + (platform_label + " " if platform_label else "") + title + " 추가 (정보 카드·대가성 고지)"
        res = commit_and_push(root, files, message, git_func=git_func)
        if not res.get("ok"):
            return {"ok": False, "reason": "git_commit_failed", "detail": res.get("error") or "", "commit": ""}
        if token and not renew_lock(db, token):
            return {"ok": False, "reason": "lock_lost", "commit": res.get("sha") or ""}
        pv = verify_pages_card(slug, applied["count_after"], http_get=http_get, attempts=pages_attempts, delay=pages_delay)
        if not pv.get("ok"):
            return {"ok": False, "reason": "pages_verify_failed", "detail": pv.get("detail") or "",
                    "commit": res.get("sha") or ""}
        posted = False
        if db is not None and item.get("id"):
            fid = item.get("id")
            posted = bool(STORE.mark_posted(db, fid))
            if not posted:
                ok_state = STORE.set_hub_state(db, fid, "committed", hub_active=True, hub_committed_at=_now_iso())
                if not ok_state:
                    return {"ok": False, "reason": "state_update_failed", "commit": res.get("sha") or "", "posted": False}
        return {"ok": True, "reason": "", "commit": res.get("sha") or "", "slug": slug,
                "count_before": applied["count_before"], "count_after": applied["count_after"],
                "changed": applied.get("changed") or [], "posted": posted, "hub_state": "committed",
                "no_changes": bool(res.get("no_changes")), "rebased": bool(res.get("rebased"))}
    finally:
        if token:
            release_lock(db, token)


# ---------------------------------------------------------------- ③ 만료·중단 제거 → hub_state='removed' · hub_active=false
def remove_card(db, repo_root, item, *, git_func=None, http_get=None, pages_attempts=None, pages_delay=None,
                use_lock: bool = True, today: str | None = None) -> dict:
    """잠금 → hub-partners.json 에서 slug 제거(완전 제거) → 커밋 1 → Pages 200 + slug 미포함 → store.mark_hub_removed()
    → 잠금 해제. item 은 flyer_items 행(dict — id·hub_slug) 또는 hub_slug 문자열.
    실패 시 커밋 원복 · hub_state='pending_remove' 유지."""
    root = Path(str(repo_root))
    if isinstance(item, dict):
        slug = str(item.get("hub_slug") or "").strip()
        fid = item.get("id")
    else:
        slug = str(item or "").strip()
        fid = None
    if not slug:
        return {"ok": False, "reason": "missing_field:hub_slug"}
    token = ""
    if use_lock and db is not None:
        token = acquire_lock(db)
        if not token:
            return {"ok": False, "reason": "lock_busy"}
    try:
        removed = remove_card_from_hub(root, slug, today=today)
        if not removed.get("ok"):
            return {"ok": False, "reason": removed.get("reason") or "remove_failed"}
        files = removed.get("files") or []
        if files:
            message = "feat(hub): 제휴 추천 제거 — " + slug
            res = commit_and_push(root, files, message, git_func=git_func)
            if not res.get("ok"):
                return {"ok": False, "reason": "git_commit_failed", "detail": res.get("error") or "", "commit": ""}
            commit_sha = res.get("sha") or ""
            no_changes = bool(res.get("no_changes"))
        else:
            commit_sha, no_changes = "", False
        if token and not renew_lock(db, token):
            return {"ok": False, "reason": "lock_lost", "commit": commit_sha}
        pv = verify_pages_removed(slug, http_get=http_get, attempts=pages_attempts, delay=pages_delay)
        if not pv.get("ok"):
            return {"ok": False, "reason": "pages_verify_failed", "detail": pv.get("detail") or "", "commit": commit_sha}
        if db is not None and fid:
            ok_state = STORE.mark_hub_removed(db, fid)
            if not ok_state:
                return {"ok": False, "reason": "state_update_failed", "commit": commit_sha}
        return {"ok": True, "reason": "", "removed": True, "slug": slug, "commit": commit_sha,
                "count_before": removed["count_before"], "count_after": removed["count_after"],
                "already": bool(removed.get("already")), "hub_state": "removed", "no_changes": no_changes}
    finally:
        if token:
            release_lock(db, token)
