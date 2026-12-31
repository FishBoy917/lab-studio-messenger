# -*- coding: utf-8 -*-
"""mw_flyer_recent.py — 전단지 제휴 5차: 관제실 '최근 전단지' 목록 (2026-12-30 FL)

설계: 대표님 결정 2026-12-30 02:14 KST "후자" — 관제실 📊 채널 트래픽 탭 '전단지 제휴' 칸에서
      숫자 요약뿐 아니라 최근 전단지 결과물(썸네일 · 제목 · 제휴사 · 상태 · Threads 직링크 · 허브 링크)까지 한눈에.

하는 일
  · `legacy_manual_flyers(db, now, repo_root)` — hub-partners.json 에 살아 있는 수동 등록 여행 전단지
    (platform ∈ coupang_travel · adpick) 중 flyer_items 에 아직 없는 것. sns_logs(threads·ad·posted·flyer/manual)
    제목 일치로 Threads 직링크를 붙인다(없으면 '허브 등록' 상태).
  · `recent_flyers(db, now, repo_root, limit)` — flyer_items 최근(모든 상태: draft·ready·queued·posting·partial·posted·
    expired·blocked) + 수동 등록 여행 전단지(레거시)를 합쳐 최신순 최대 20건. 표시에 필요한 필드만 담는다.
  · `legacy_counts(legacy, now)` — 레거시 게시 수/최근 7일 게시 수(제휴사별) — 스냅샷 합계에 더한다(중복 0).

정직성·보안 규칙
  · 표시에 필요한 값만: title · partner · status · thumb(저장소 상대경로 hub-img/…) · threads_url(Threads 게시물만) ·
    hub_url('hub.html' 만) · posted_at · as_of · waiting_since(2026-12-31 CD1 — 확인 대기 시작 시각 · 게시된 건은 None) ·
    deliver_channel(배정 채널 5값만 · 아니면 '') · posted_url(배정 채널의 게시물 링크만 · 아니면 None — 2026-12-31 FB).
    추적 링크 · 원가 · 내부 id · raw · gate_report · 토큰 0.
  · posted_url 은 채널별 정규 경로만: threads(threads.com/threads.net · /post/) · tistory(commadealnote.tistory.com/숫자) ·
    naver(blog.naver.com·m.blog.naver.com/kangbh74/숫자) · pinterest(pinterest.com/pin/숫자) — 쿼리(?·#)·
    다른 경로·다른 호스트는 None(화면은 버튼을 그리지 않는다).
  · 썸네일 경로는 'hub-img/' 로 시작하는 이미지 파일만(외부 URL · '..' 거부) — 없으면 None(화면은 썸네일 자리를 그리지 않는다).
  · Threads 링크는 https + threads.com/threads.net 호스트만 — 아니면 None(버튼 비활성).
  · 허브 링크는 hub_active=true 인 전단지(또는 지금 hub-partners.json 에 살아 있는 카드)만 'hub.html' — 아니면 None.
  · 값이 없으면 None(0 아님 · 추정 금지). 읽기 전용 — DB 쓰기 0 · 외부 호출 0.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from mw_core import log
except Exception:  # noqa: BLE001 — 단독 실행 보호

    def log(level: str, message: str) -> None:
        print(f"[{level}] {message}", flush=True)

KST = timezone(timedelta(hours=9))

RECENT_LIMIT = 20
HUB_PARTNERS_FILE = "hub-partners.json"
HUB_PAGE = "hub.html"
# hub-partners.json 에서 전단지로 올린 여행 제휴사 — 오늘의집·텐핑은 일반 제휴 추천(스레드 게시 기록 없음)이라 제외
LEGACY_PARTNERS = ("coupang_travel", "adpick")
STATUS_HUB_ONLY = "hub_only"          # hub-partners.json 에만 있고 Threads 게시 기록이 없는 수동 전단지
THUMB_PREFIX = "hub-img/"
THUMB_EXTS = (".png", ".jpg", ".jpeg", ".webp")
THREADS_HOSTS = ("www.threads.com", "threads.com", "www.threads.net", "threads.net")
# 2026-12-31 FB — 배정 채널(관제실 채널별 보기 버튼) · 채널별 게시물 링크 호스트
CHANNEL_VALUES = ("threads_a", "threads_b", "tistory", "pinterest", "naver")
TISTORY_HOST = "commadealnote.tistory.com"
NAVER_HOSTS = ("blog.naver.com", "m.blog.naver.com")
NAVER_BLOG_ID = "kangbh74"
PINTEREST_HOSTS = ("www.pinterest.com", "pinterest.com", "kr.pinterest.com")
TITLE_MAX = 160
SNS_LOG_TOPIC_LIMIT = 50
POSTED_WINDOW_DAYS = 7


def _as_kst(now=None) -> datetime:
    t = now or datetime.now(KST)
    if t.tzinfo is None:
        return t.replace(tzinfo=KST)
    return t.astimezone(KST)


def _iso(t) -> str:
    return _as_kst(t).isoformat(timespec="seconds")


def _parse_dt(value):
    """'2026-12-29T13:46:05+09:00' · '2026-12-29 04:46:05+00' · '2026-12-29' → aware datetime(KST). 실패면 None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(KST) if value.tzinfo else value.replace(tzinfo=KST)
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.fromisoformat(text[:10] + "T00:00:00+09:00")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _norm_title(text) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "")).lower()


def _safe_thumb(value):
    """저장소 안 이미지 상대경로(hub-img/…)만 허용 — 외부 URL·상위 경로·영상은 None."""
    text = str(value or "").strip()
    if not text.startswith(THUMB_PREFIX) or ".." in text:
        return None
    low = text.lower()
    if not low.endswith(THUMB_EXTS):
        return None
    return text


def _safe_threads_url(value):
    """https + threads.com/threads.net 호스트의 게시물 링크만 허용 — 아니면 None."""
    text = str(value or "").strip()
    if not text.startswith("https://"):
        return None
    rest = text[len("https://"):]
    host = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].lower()
    if host not in THREADS_HOSTS:
        return None
    if "/post/" not in text:
        return None
    return text[:300]


def _deliver_channel(value):
    """배정 채널 — 정해진 5값(threads_a·threads_b·tistory·pinterest·naver)만, 아니면 ''(배정 전)."""
    text = str(value or "").strip()
    return text if text in CHANNEL_VALUES else ""


def _safe_post_url(value, channel):
    """배정 채널의 게시물 링크만 허용 — 채널별 정규 경로만 · 쿼리·프래그먼트·.. 거부 · 아니면 None."""
    text = str(value or "").strip()
    if not text.startswith("https://") or ".." in text or len(text) > 300:
        return None
    if "?" in text or "#" in text:
        return None
    rest = text[len("https://"):]
    host = rest.split("/", 1)[0].lower()
    path = rest.split("/", 1)[1] if "/" in rest else ""
    if channel in ("threads_a", "threads_b", ""):
        return _safe_threads_url(text)
    if channel == "tistory":
        return text if (host == TISTORY_HOST and path.rstrip("/").isdigit()) else None
    if channel == "naver":
        parts = path.split("/")
        return text if (host in NAVER_HOSTS and len(parts) == 2
                        and parts[0] == NAVER_BLOG_ID and parts[1].isdigit()) else None
    if channel == "pinterest":
        parts = [p for p in path.split("/") if p]
        return text if (host in PINTEREST_HOSTS and len(parts) == 2
                        and parts[0] == "pin" and parts[1].isdigit()) else None
    return None


def _hub_file(repo_root=None) -> Path:
    root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent
    return root / HUB_PARTNERS_FILE


def read_hub_partners(repo_root=None) -> list:
    """hub-partners.json products — 없거나 깨졌으면 [] (관제실 목록은 나머지로 계속)."""
    path = _hub_file(repo_root)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        log("WARN", f"전단지 최근 목록 — hub-partners.json 읽기 건너뜀: {str(error)[:120]}")
        return []
    products = data.get("products") if isinstance(data, dict) else None
    return products if isinstance(products, list) else []


def legacy_manual_flyers(db, now=None, repo_root=None) -> list:
    """수동 등록 여행 전단지(hub-partners.json 의 쿠팡트래블·애드픽) 중 flyer_items 에 없는 것.
    sns_logs(threads·ad·posted·source flyer/manual) 제목 일치 → Threads 직링크·게시 시각을 붙인다."""
    now = _as_kst(now)
    products = read_hub_partners(repo_root)
    if not products:
        return []
    auto_rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                          "select coalesce(title, '') as title from public.flyer_items) t")
    auto_titles = {_norm_title(r.get("title")) for r in auto_rows if isinstance(r, dict)}
    auto_titles.discard("")
    post_rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                          "select coalesce(topic, '') as topic, coalesce(posted_url, '') as posted_url, "
                          "created_at::text as created_at from public.sns_logs "
                          "where platform = 'threads' and kind = 'ad' and status = 'posted' "
                          "and coalesce(posted_url, '') <> '' and source in ('flyer', 'manual') "
                          "order by created_at desc limit " + str(int(SNS_LOG_TOPIC_LIMIT)) + ") t")
    by_topic = {}
    for r in post_rows:
        if not isinstance(r, dict):
            continue
        key = _norm_title(r.get("topic"))
        if key and key not in by_topic:
            by_topic[key] = r

    out = []
    for product in products:
        if not isinstance(product, dict):
            continue
        partner = str(product.get("platform") or "").strip()
        if partner not in LEGACY_PARTNERS:
            continue
        title = str(product.get("title") or "").strip()
        key = _norm_title(title)
        if not key or key in auto_titles:
            continue
        hit = by_topic.get(key) or {}
        posted = _parse_dt(hit.get("created_at")) if hit else None
        threads_url = _safe_threads_url(hit.get("posted_url")) if hit else None
        out.append({
            "kind": "manual",
            "title": title[:TITLE_MAX],
            "partner": partner,
            "status": "posted" if threads_url else STATUS_HUB_ONLY,
            "thumb": _safe_thumb(product.get("image")),
            "threads_url": threads_url,
            "hub_url": HUB_PAGE,
            "posted_at": _iso(posted) if (posted and threads_url) else None,
            "as_of": str(product.get("as_of") or "").strip()[:10] or None,
            "_sort": posted or _parse_dt(product.get("as_of")) or now,
        })
    return out


def legacy_counts(legacy, now=None) -> dict:
    """레거시 게시 수(제휴사별) {partner: {'posts': n, 'posted_7d': m, 'posted_today': t}} — hub_only 는 게시 수 0."""
    now = _as_kst(now)
    cutoff = now - timedelta(days=POSTED_WINDOW_DAYS)
    today = now.date()
    out: dict = {}
    for item in legacy or []:
        if not isinstance(item, dict) or item.get("status") != "posted":
            continue
        partner = str(item.get("partner") or "")
        if partner not in LEGACY_PARTNERS:
            continue
        rec = out.setdefault(partner, {"posts": 0, "posted_7d": 0, "posted_today": 0})
        rec["posts"] += 1
        when = _parse_dt(item.get("posted_at"))
        if when and when >= cutoff:
            rec["posted_7d"] += 1
        if when and when.date() == today:
            rec["posted_today"] += 1
    return out


def _flyer_item_view(row) -> dict:
    """flyer_items 1행 → 관제실 표시용 (허용 필드만)."""
    partner = str(row.get("partner") or "").strip()
    status = str(row.get("status") or "").strip()
    channel = _deliver_channel(row.get("deliver_channel"))
    threads_url = _safe_threads_url(row.get("posted_url"))
    posted_url = _safe_post_url(row.get("posted_url"), channel)
    thumb = _safe_thumb(row.get("card_path")) or _safe_thumb(row.get("media_path"))
    posted_at = _parse_dt(row.get("posted_at"))
    created_at = _parse_dt(row.get("created_at")) or _parse_dt(row.get("updated_at"))
    sort_at = posted_at or _parse_dt(row.get("updated_at")) or _parse_dt(row.get("created_at"))
    return {
        "kind": "flyer",
        "title": str(row.get("title") or "").strip()[:TITLE_MAX],
        "partner": partner,
        "status": status,
        "thumb": thumb,
        "threads_url": threads_url,
        # 2026-12-31 FB — 배정 채널과 그 채널의 게시물 링크(채널별 보기 버튼용 · 없으면 ''/None)
        "deliver_channel": channel,
        "posted_url": posted_url,
        "hub_url": HUB_PAGE if row.get("hub_active") is True else None,
        "posted_at": _iso(posted_at) if posted_at else None,
        # 2026-12-31 CD1 — 확인 대기 경과시간용: 게시 전 건만 '확인 대기 시작 시각'(없으면 None)
        "waiting_since": _iso(created_at) if (created_at and not posted_at and status != "posted") else None,
        "as_of": str(row.get("as_of") or "").strip()[:10] or None,
        "_sort": sort_at,
    }


def recent_flyers(db, now=None, repo_root=None, limit: int = RECENT_LIMIT, legacy=None) -> list:
    """관제실 '최근 전단지' 목록 — flyer_items 최근(모든 상태) + 수동 등록 여행 전단지(레거시) 최신순 최대 limit 건."""
    now = _as_kst(now)
    if legacy is None:
        legacy = legacy_manual_flyers(db, now, repo_root=repo_root)
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     "select partner, title, status, coalesce(card_path, '') as card_path, "
                     "coalesce(media_path, '') as media_path, coalesce(posted_url, '') as posted_url, "
                     "coalesce(deliver_channel, '') as deliver_channel, "
                     "posted_at::text as posted_at, updated_at::text as updated_at, "
                     "created_at::text as created_at, hub_active, as_of::text as as_of "
                     "from public.flyer_items order by coalesce(posted_at, updated_at, created_at) desc "
                     "limit " + str(int(limit)) + ") t")
    items = [_flyer_item_view(r) for r in rows if isinstance(r, dict)]
    items.extend(legacy or [])
    epoch = datetime(1970, 1, 1, tzinfo=KST)
    items.sort(key=lambda it: it.get("_sort") or epoch, reverse=True)
    out = []
    for item in items[:int(limit)]:
        out.append({k: v for k, v in item.items() if not k.startswith("_")})
    return out
