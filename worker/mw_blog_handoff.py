# -*- coding: utf-8 -*-
"""mw_blog_handoff.py — 네이버 블로그 원자료함 평일 09:00 자동 등록 (2026-12-26 BR)

흐름: mw_routines.tick → schedule_plan 슬롯 blog-raw-0900(평일 09:00 · detail.runner='server' · detail.handler='blog_handoff')
      → mw_routine_handlers.handle_blog_handoff → mw_blog_handoff.handoff(db, now, run_date)

무엇을 하나
  · 노션 「📝 블로그 원자료함」 DB(441670c1-3c75-81e7-88ab-d5c4c4d6738a)에 평일 하루 1건, 「상태=원자료 대기」 행을 만든다.
  · 7:3 (일상·정보 70% : 상품·제휴 30%) — 최근 등록 이력 10건(날짜 오름차순) 기준.
      - 직전 상품·제휴 뒤 일상이 2건 미만이면 일상
      - 3건 이상이면 상품·제휴 (2~3건 간격 유지)
      - 2건이면 최근 10건(현재 1건 포함) 제휴 비율이 30%를 넘지 않을 때만 상품·제휴 : (제휴+1)*10 <= 3*(전체+1)
  · 일상·정보 후보 — 최근 게시된 daily SNS 글(sns_logs · channel in comma/commafinds · @comma.seat / @alzzajikgu)
      뉴스 카드 혼입(slot_key 'muse-news-%' · '#오늘의한장' · '#카드뉴스')은 제외. 최신 게시 순.
  · 상품·제휴 후보 — 아래 4가지를 모두 만족하는 쇼핑 2채널(쉼표의자리 · 쉼표 직구템) 상품만. 최신 공개 순.
      ① 제휴 추적 링크(채널-몰 짝: comma=link.coupang.com · commafinds=s.click.aliexpress.com) — 원본 쿠팡 URL(www.coupang.com/vp/..) 제외
      ② 유튜브 업로드 완료 + 예약 공개 시각(publish_at) 경과
      ③ 자체 허브(commerce_products) active 행 — pipeline_track 과 같은 교차 매칭(slug → 같은 채널·같은 제휴 링크)
      ④ 유튜브 실측 public (YouTube Data API videos.list part=status · privacyStatus='public') — 예약 시각이 지났어도 비공개인 영상은 제외
  · 중복 방지 — ① 오늘(날짜=run_date) 활성 행이 이미 있으면 아무것도 만들지 않는다(재시도·재기동 멱등)
      ② 원천ID(「사진/비고」의 '원천ID=sns:<sns_log id>' / '원천ID=hub:<허브 slug>')·제목·링크가 이미 등록된 소재는 다시 쓰지 않는다
  · 실패 안전 — 상품·제휴 차례인데 자격 후보가 없으면 일상·정보로 폴백, 그것도 없으면 skipped(빈 행·쓰레기 행 금지)
      노션 429/5xx/타임아웃 → partial + failure_class='transient' (루틴 자동 재시도 즉시→5→15분 · 최대 3회)
      노션 404/403(워커 연결 없음) → 같은 날 1회만 메신저 안내 + transient 재시도
  · 지침 행 제외 — 「상태=보류」 또는 제목 '📌 [운영 지침]' 행은 이력·중복·집계에서 뺀다.

연결: worker/mw_routine_handlers.py (handle_blog_handoff · HANDLERS['blog_handoff'])
      · worker/mw_pipeline_track.py (stage_records · _url_key — 완료 판정과 같은 기준 재사용)
      · sql/2026-12-26_0900_blog_raw_handoff_slot.sql (schedule_plan 슬롯 blog-raw-0900)
      · worker/selfcheck_blog_handoff.py (자체점검)
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

import mw_pipeline_track as PT
from mw_core import KST, UA, lit, log

# ---------------------------------------------------------------- 노션 대상
# 2022-06-28 API(워커의 다른 노션 호출과 같은 버전)에서는 database_id 를 쓴다(실측: data_source id 로는 404).
BLOG_DB_ID = (os.environ.get("NOTION_BLOG_DB_ID") or "441670c1-3c75-81e7-88ab-d5c4c4d6738a").strip()
BLOG_DATA_SOURCE_ID = "441670c1-3c75-81b0-acb4-000bd6b07e50"     # 2025-09-03 API 의 data_source id (참고 · 조회에는 쓰지 않는다)

# ---------------------------------------------------------------- 값 이름(노션 select 옵션과 글자 그대로 일치해야 한다)
KIND_DAILY = "일상·정보"
KIND_PRODUCT = "상품·제휴"
STATUS_READY = "원자료 대기"
STATUS_HOLD = "보류"
GUIDE_PREFIX = "📌 [운영 지침]"
CHANNEL_LABEL = {"comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
THREADS_ACCOUNT = {"comma": "@comma.seat", "commafinds": "@alzzajikgu"}
HUB_BASE = "https://fishboy917.github.io/lab-studio-messenger/hub.html"
YOUTUBE_SHORTS = "https://www.youtube.com/shorts/"
YT_API = "https://www.googleapis.com/youtube/v3/videos"

# ---------------------------------------------------------------- 기간·상한
def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(str(os.environ.get(name, "") or "").strip() or default)
    except ValueError:
        return default
    return max(low, min(high, value))


DAILY_LOOKBACK_DAYS = _env_int("BLOG_DAILY_LOOKBACK_DAYS", 21, 1, 90)      # 일상 후보로 볼 최근 게시 기간(일)
PRODUCT_LOOKBACK_DAYS = _env_int("BLOG_PRODUCT_LOOKBACK_DAYS", 60, 1, 365)  # 제휴 후보로 볼 최근 업로드 기간(일)
HISTORY_WINDOW = 10        # 7:3 판정에 쓰는 최근 등록 이력 건수
TEXT_LIMIT = 1900          # 노션 rich_text 한 덩어리 상한(2000 미만)
POINTS_LIMIT = 900
MEMO_LIMIT = 1800

SOURCE_MARKER_RE = re.compile(r"원천ID\s*[=:]\s*(sns|hub):([A-Za-z0-9_\-]+)")


# ---------------------------------------------------------------- 작은 도우미
def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value if isinstance(value, list) else []
    return []


def _clip(text, limit: int) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "…"


def _kst_date(value) -> str:
    """'2026-12-25 07:00:40+00' · ISO 문자열 → KST 날짜(YYYY-MM-DD). 실패면 앞 10자."""
    s = str(value or "").strip()
    if not s:
        return ""
    s2 = s.replace("Z", "+00:00")
    if " " in s2 and "T" not in s2:
        s2 = s2.replace(" ", "T", 1)
    if re.search(r"[+-]\d{2}$", s2):
        s2 = s2 + ":00"
    try:
        dt = datetime.fromisoformat(s2)
    except ValueError:
        return s[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).date().isoformat()


def _norm_topic(text) -> str:
    return re.sub(r"[\s·•,.\-—/()\[\]{}'\"~!?]+", "", str(text or "").lower())


def _default_call():
    """워커가 이미 쓰는 노션 호출기(Notion-Version 2022-06-28 · NOTION_TOKEN) 재사용."""
    from mw_moa_trigger import _notion_call
    return _notion_call


# ---------------------------------------------------------------- 노션 읽기
def _rich_text(rich) -> str:
    out = []
    for item in (rich or []):
        if isinstance(item, dict):
            text = item.get("plain_text")
            if text is None:
                text = (item.get("text") or {}).get("content") or ""
            out.append(str(text))
    return "".join(out).strip()


def parse_page(page: dict) -> dict:
    """노션 페이지 객체 → 원자료함 행 요약. 필드가 비거나 모양이 달라도 예외를 내지 않는다."""
    page = page if isinstance(page, dict) else {}
    props = page.get("properties") if isinstance(page.get("properties"), dict) else {}

    def _obj(name):
        v = props.get(name)
        return v if isinstance(v, dict) else {}

    def _sel(name):
        return str((_obj(name).get("select") or {}).get("name") or "").strip()

    date_obj = _obj("날짜").get("date") or {}
    return {
        "page_id": str(page.get("id") or ""),
        "url": str(page.get("url") or ""),
        "created_time": str(page.get("created_time") or ""),
        "archived": bool(page.get("archived") or page.get("in_trash")),
        "title": _rich_text(_obj("제목").get("title") or []),
        "kind": _sel("유형"),
        "status": _sel("상태"),
        "channel": _sel("채널"),
        "date": str(date_obj.get("start") or "")[:10],
        "source_url": str(_obj("원본 링크").get("url") or "").strip(),
        "affiliate_url": str(_obj("제휴 링크").get("url") or "").strip(),
        "points": _rich_text(_obj("핵심 포인트").get("rich_text") or []),
        "memo": _rich_text(_obj("사진/비고").get("rich_text") or []),
    }


def query_all_rows(notion=None) -> list:
    """원자료함 DB 전체 행(페이지네이션 · 최대 20페이지=2000행 방어)."""
    call = notion or _default_call()
    out, cursor = [], ""
    for _ in range(20):
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        res = call("POST", "/databases/" + BLOG_DB_ID + "/query", body)
        res = res if isinstance(res, dict) else {}
        for page in (res.get("results") or []):
            out.append(parse_page(page))
        if not res.get("has_more"):
            break
        cursor = str(res.get("next_cursor") or "")
        if not cursor:
            break
    return out


def is_guide_row(row: dict) -> bool:
    """운영 지침 행 — 상태=보류 또는 제목 '📌 [운영 지침]' (이력·중복·7:3 집계에서 제외)."""
    title = str((row or {}).get("title") or "").strip()
    return (str((row or {}).get("status") or "").strip() == STATUS_HOLD
            or title.startswith(GUIDE_PREFIX) or "[운영 지침]" in title)


def is_active_row(row: dict) -> bool:
    return (not (row or {}).get("archived")) and not is_guide_row(row)


def used_sources(rows: list) -> dict:
    """이미 등록된 소재 — 원천ID(비고의 '원천ID=sns:<id>' / '원천ID=hub:<slug>') · 제목 · 링크."""
    used = {"sns": set(), "hub": set(), "topics": set(), "urls": set()}
    for row in (rows or []):
        if not is_active_row(row):
            continue
        for kind, value in SOURCE_MARKER_RE.findall(str(row.get("memo") or "")):
            used["sns" if kind == "sns" else "hub"].add(value)
        if row.get("title"):
            used["topics"].add(_norm_topic(row["title"]))
        for key in ("source_url", "affiliate_url"):
            if row.get(key):
                used["urls"].add(str(row[key]).strip())
    return used


# ---------------------------------------------------------------- 7:3 판정
def next_kind(active_rows: list) -> tuple:
    """(다음 유형, 근거) — 최근 등록 이력(날짜 오름차순 · 최대 10건) 기준 7:3.
    · 빈 이력 → 일상·정보
    · 직전 상품·제휴 뒤 일상이 3건 이상 → 상품·제휴 (2~3건 간격 유지)
    · 일상 2건이면, 현재 1건 포함 최근 10건 제휴 비율이 30% 이하일 때만 → 상품·제휴: (제휴+1)*10 <= 3*(전체+1)
    · 그 밖 → 일상·정보"""
    ordered = sorted([r for r in (active_rows or [])
                      if str(r.get("kind") or "").strip() in (KIND_DAILY, KIND_PRODUCT)],
                     key=lambda r: (str(r.get("date") or ""), str(r.get("created_time") or "")))
    window = ordered[-HISTORY_WINDOW:]
    seq = [str(r.get("kind") or "").strip() for r in window]
    n = len(seq)
    products = seq.count(KIND_PRODUCT)
    since = 0
    for kind in reversed(seq):
        if kind == KIND_DAILY:
            since += 1
        else:
            break
    info = {"window": n, "daily": n - products, "product": products, "since_product": since}
    if n == 0:
        return KIND_DAILY, info
    if since >= 3:
        return KIND_PRODUCT, info
    if since >= 2 and (products + 1) * 10 <= 3 * (n + 1):
        return KIND_PRODUCT, info
    return KIND_DAILY, info


# ---------------------------------------------------------------- 일상·정보 후보
def daily_sql(days: int | None = None) -> str:
    d = int(days if days is not None else DAILY_LOOKBACK_DAYS)
    return (
        "select coalesce(json_agg(row_to_json(x) order by x.created_at desc, x.id asc), '[]'::json) as rows from ("
        " select id::text as id, channel, coalesce(topic,'') as topic, coalesce(body,'') as body,"
        "        coalesce(posted_url,'') as posted_url, created_at::text as created_at, coalesce(slot_key,'') as slot_key"
        " from public.sns_logs"
        " where kind = 'daily' and status = 'posted' and channel in ('comma','commafinds')"
        "   and coalesce(posted_url,'') <> ''"
        f"   and created_at >= now() - interval '{d} days'"
        "   and coalesce(slot_key,'') not like 'muse-news-%'"
        "   and coalesce(body,'') not like '%#오늘의한장%' and coalesce(body,'') not like '%#카드뉴스%'"
        "   and length(coalesce(topic,'')) >= 4 and length(coalesce(body,'')) >= 30"
        ") x"
    )


def fetch_daily(db, days: int | None = None) -> list:
    return _rows(db, daily_sql(days))


def pick_daily(db, now, used: dict, days: int | None = None) -> tuple:
    """(후보, 사유) — 아직 등록 안 된 daily 글 중 가장 최근 게시 1건. 없으면 (None, 이유)."""
    cands = fetch_daily(db, days)
    for cand in cands:
        if str(cand.get("id") or "") in used["sns"]:
            continue
        if _norm_topic(cand.get("topic")) in used["topics"]:
            continue
        if str(cand.get("posted_url") or "").strip() in used["urls"]:
            continue
        return cand, ""
    return None, ("daily_empty" if not cands else "daily_all_used")


# ---------------------------------------------------------------- 상품·제휴 후보
PRODUCT_REVIEWS_SQL = (
    "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
    " select id::text as id, channel, coalesce(title,'') as title, coalesce(upload_status,'') as upload_status,"
    "        coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url,"
    "        uploaded_at::text as uploaded_at, coalesce(meta,'{}'::jsonb) as meta"
    " from public.mp4_reviews"
    " where channel in ('comma','commafinds') and upload_status = 'uploaded'"
    f"   and uploaded_at > now() - interval '{PRODUCT_LOOKBACK_DAYS} days'"
    " order by uploaded_at desc limit 100) r"
)
HUBS_SQL = (
    "select coalesce(json_agg(row_to_json(p) order by p.active desc, p.updated_at desc nulls last, p.slug), '[]'::json) as rows from ("
    " select slug, channel, active, coalesce(affiliate_url,'') as affiliate_url, updated_at::text as updated_at,"
    "        coalesce(title,'') as title, price, shipping_fee, coalesce(shipping_days,'') as shipping_days,"
    "        coalesce(origin,'') as origin, coalesce(images,'[]'::jsonb) as images, coalesce(specs,'[]'::jsonb) as specs,"
    "        coalesce(selling_points,'[]'::jsonb) as selling_points"
    " from public.commerce_products where channel in ('comma','commafinds')) p"
)


def youtube_public_ids(db, video_ids, now=None) -> tuple:
    """(public 인 video_id 집합, 오류) — YouTube Data API videos.list part=status.
    public 이 아닌 영상(비공개·예약 전)은 응답 items 에 오지 않는다 → 실측 '공개 완료' 판정.
    API 오류·키 없음은 오류 문자열을 돌려준다(호출부에서 fail-closed)."""
    ids = [str(v).strip() for v in dict.fromkeys(video_ids or []) if str(v or "").strip()]
    if not ids:
        return set(), ""
    try:
        rows = db.q("select app_private.yt_api_key() as k")
        key = str((rows[0] or {}).get("k") or "") if isinstance(rows, list) and rows else ""
    except Exception as error:  # noqa: BLE001
        return set(), "yt_key:" + str(error)[:80]
    if not key:
        return set(), "yt_key_empty"
    public = set()
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        url = YT_API + "?" + urllib.parse.urlencode({"part": "status", "id": ",".join(chunk), "key": key})
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as error:  # noqa: BLE001
            return set(), "yt_api:" + str(error)[:80]
        for item in (data.get("items") or []):
            if str(((item.get("status") or {}).get("privacyStatus")) or "") == "public":
                public.add(str(item.get("id") or ""))
    return public, ""


def product_candidates(db, now, used: dict) -> tuple:
    """(후보 목록 최신 공개 순, 사유). 자격:
    ① 제휴 추적 링크(채널-몰 짝) ② 유튜브 업로드 + 예약 공개 시각 경과 ③ 자체 허브 active 행
    ④ 유튜브 실측 public. 하나라도 불확실하면 후보에서 뺀다(fail-closed).
    완료 판정은 mw_pipeline_track.stage_records 와 같은 함수·같은 규칙을 쓴다."""
    reviews = _rows(db, PRODUCT_REVIEWS_SQL)
    hubs = _rows(db, HUBS_SQL)
    hub_map = {}
    hub_url_map = {}
    for hub in hubs:
        if not isinstance(hub, dict):
            continue
        slug = str(hub.get("slug") or "").strip()
        if slug:
            hub_map[slug] = hub
        ch = str(hub.get("channel") or "").strip()
        key = PT._url_key(hub.get("affiliate_url") or "")
        if ch and key:
            hub_url_map.setdefault(ch, {}).setdefault(key, hub)
    raw = []
    for row in reviews:
        if not isinstance(row, dict):
            continue
        try:
            recs = {r["stage"]: r for r in PT.stage_records(row, hub_map, [], now=now, hub_url_map=hub_url_map)}
        except Exception as error:  # noqa: BLE001 - 한 행 오류가 후보 전체를 막지 않는다
            log("WARN", f"[블로그 원자료] 완료 판정 오류 {str(row.get('id') or '')[:8]}: {str(error)[:120]}")
            continue
        if not (recs.get("affiliate_link") or {}).get("ok"):
            continue                                     # 제휴 추적 링크 아님(원본 쿠팡 URL 등) · 채널-몰 짝 불일치
        if not (recs.get("youtube_upload") or {}).get("ok"):
            continue
        if not ((recs.get("schedule_publish") or {}).get("detail") or {}).get("due_passed"):
            continue                                     # 아직 공개 시각 전
        hub_rec = recs.get("hub_register") or {}
        if not hub_rec.get("ok"):
            continue                                     # 자체 허브 미등록·비활성
        slug = str(hub_rec.get("evidence_id") or "").strip()
        if not slug:
            continue
        hub = hub_map.get(slug) or {}
        channel = str(row.get("channel") or "")
        video_id = str(row.get("upload_video_id") or "").strip()
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        upload_url = str(row.get("upload_url") or "").strip() or (YOUTUBE_SHORTS + video_id)
        title = str(hub.get("title") or "").strip() or str(row.get("title") or "").strip()
        raw.append({
            "review_id": str(row.get("id") or ""), "channel": channel, "video_id": video_id,
            "upload_url": upload_url, "video_title": str(row.get("title") or "").strip(), "title": title,
            "hub_slug": slug, "hub_url": f"{HUB_BASE}?ch={channel}&p={slug}",
            "affiliate_url": str(hub.get("affiliate_url") or "").strip(),
            "price": hub.get("price"), "shipping_fee": hub.get("shipping_fee"),
            "shipping_days": str(hub.get("shipping_days") or "").strip(), "origin": str(hub.get("origin") or "").strip(),
            "images": hub.get("images") if isinstance(hub.get("images"), list) else [],
            "specs": hub.get("specs"), "selling_points": hub.get("selling_points") if isinstance(hub.get("selling_points"), list) else [],
            "publish_at_utc": str(meta.get("publish_at_utc") or "").strip(), "hub_updated_at": str(hub.get("updated_at") or ""),
        })
    if not raw:
        return [], "product_no_candidate"
    public, yerr = youtube_public_ids(db, [x["video_id"] for x in raw], now)
    if yerr:
        return [], "youtube:" + yerr[:120]
    out = [x for x in raw if x["video_id"] in public]
    if not out:
        return [], "product_not_public"
    out.sort(key=lambda x: str(x.get("publish_at_utc") or ""), reverse=True)
    left = [x for x in out
            if x["hub_slug"] not in used["hub"]
            and x["affiliate_url"] not in used["urls"]
            and x["upload_url"] not in used["urls"]]
    if not left:
        return [], "product_all_used"
    return left, ""


# ---------------------------------------------------------------- 행 내용 만들기
def daily_points(cand: dict) -> str:
    """일상·정보 — 핵심 포인트 3줄(주제 · 요지 · 키워드/출처). 본문 전체를 옮기지 않는다(첫 문장만)."""
    topic = str(cand.get("topic") or "").strip()
    body = str(cand.get("body") or "").strip()
    plain = re.sub(r"#[^\s#]+", "", body).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", plain) if s.strip()]
    summary = _clip(sentences[0] if sentences else plain, 150)
    tags = " ".join(re.findall(r"#[^\s#]+", body)[:4])
    account = THREADS_ACCOUNT.get(str(cand.get("channel") or ""), "")
    when = _kst_date(cand.get("created_at"))
    third = ("키워드 " + tags if tags else "키워드 없음") + f" · 출처 Threads {account} ({when})"
    return _clip("\n".join([f"• 주제 — {topic}", f"• 요지 — {summary}", f"• {third}"]), POINTS_LIMIT)


def daily_memo(cand: dict) -> str:
    """일상·정보 — 사진/비고. 원천ID(sns:<id>)를 남겨 다음 회차 중복을 막는다."""
    url = str(cand.get("posted_url") or "").strip()
    account = THREADS_ACCOUNT.get(str(cand.get("channel") or ""), "")
    parts = ["사진 없음(Threads 텍스트 글)", f"원천ID=sns:{cand.get('id')}",
             f"게시 {_kst_date(cand.get('created_at'))}", f"계정 {account}"]
    if url and "/post/" not in url:
        parts.append("원본 링크는 계정 프로필 주소(개별 글 링크 없음)")
    return _clip(" · ".join(parts), MEMO_LIMIT)


def _spec_items(specs) -> list:
    """specs jsonb 는 상품마다 모양이 다르다(목록 [] 또는 객체 {}) — 둘 다 줄 목록으로. '가격 확인' 같은 조사 메모는 뺀다."""
    items = []
    if isinstance(specs, dict):
        for key, value in specs.items():
            ks, vs = str(key or "").strip(), str(value or "").strip()
            if not ks or not vs or "확인" in ks:
                continue
            items.append(f"{ks} {vs}")
    elif isinstance(specs, list):
        items = [str(x).strip() for x in specs if str(x or "").strip()]
    return [x for x in items if len(x) <= 160]


def product_points(cand: dict) -> str:
    """상품·제휴 — 핵심 포인트 3줄(상품 · 가격 · 스펙)."""
    title = str(cand.get("title") or "").strip()
    bits = []
    price = cand.get("price")
    if isinstance(price, int):
        bits.append(f"{price:,}원")
    ship = cand.get("shipping_fee")
    if ship == 0:
        bits.append("무료배송")
    elif isinstance(ship, int) and ship > 0:
        bits.append(f"배송비 {ship:,}원")
    if cand.get("shipping_days"):
        bits.append(str(cand.get("shipping_days")))
    specs = _spec_items(cand.get("specs"))
    if not specs:
        specs = [str(x).strip() for x in (cand.get("selling_points") or []) if str(x or "").strip()][:2]
    spec_txt = _clip(" · ".join(specs[:4]), 150) if specs else "스펙 정보 없음"
    line1 = f"• 상품 — {title}"
    line2 = "• 가격 — " + (" · ".join(bits) if bits else "가격 정보 없음")
    line3 = f"• 스펙 — {spec_txt}"
    return _clip("\n".join([line1, line2, line3]), POINTS_LIMIT)


def product_memo(cand: dict) -> str:
    """상품·제휴 — 사진/비고. 사진 절대 URL·허브 주소·원천ID(hub:<slug>)·영상·공개 시각."""
    images = [str(x).strip() for x in (cand.get("images") or []) if str(x or "").strip()]
    parts = [("사진 %d장: " % len(images)) + " | ".join(images) if images else "사진 없음",
             f"허브 {cand.get('hub_url')}", f"원천ID=hub:{cand.get('hub_slug')}",
             f"영상 {cand.get('upload_url')}", f"공개 {cand.get('publish_at_utc')}"]
    video_title = str(cand.get("video_title") or "").strip()
    if video_title and video_title != str(cand.get("title") or "").strip():
        parts.append(f"영상 제목 {video_title}")
    return _clip(" · ".join(parts), MEMO_LIMIT)


def _rt(text, limit: int = TEXT_LIMIT) -> dict:
    s = _clip(text, limit)
    return {"rich_text": [{"text": {"content": s}}] if s else []}


def props_daily(cand: dict, run_date: str) -> dict:
    channel = str(cand.get("channel") or "")
    return {
        "제목": {"title": [{"text": {"content": _clip(cand.get("topic"), 200)}}]},
        "유형": {"select": {"name": KIND_DAILY}},
        "상태": {"select": {"name": STATUS_READY}},
        "채널": {"select": {"name": CHANNEL_LABEL.get(channel, channel)}},
        "날짜": {"date": {"start": run_date}},
        "원본 링크": {"url": str(cand.get("posted_url") or "").strip() or None},
        "핵심 포인트": _rt(daily_points(cand), POINTS_LIMIT),
        "사진/비고": _rt(daily_memo(cand), MEMO_LIMIT),
    }


def props_product(cand: dict, run_date: str) -> dict:
    channel = str(cand.get("channel") or "")
    return {
        "제목": {"title": [{"text": {"content": _clip(cand.get("title"), 200)}}]},
        "유형": {"select": {"name": KIND_PRODUCT}},
        "상태": {"select": {"name": STATUS_READY}},
        "채널": {"select": {"name": CHANNEL_LABEL.get(channel, channel)}},
        "날짜": {"date": {"start": run_date}},
        "원본 링크": {"url": str(cand.get("upload_url") or "").strip() or None},
        "제휴 링크": {"url": str(cand.get("affiliate_url") or "").strip() or None},
        "핵심 포인트": _rt(product_points(cand), POINTS_LIMIT),
        "사진/비고": _rt(product_memo(cand), MEMO_LIMIT),
    }


# ---------------------------------------------------------------- 노션 쓰기
def create_page(notion, props: dict) -> tuple:
    """원자료함 DB 에 행 1개 생성 → (page_id, page_url)."""
    res = notion("POST", "/pages", {"parent": {"database_id": BLOG_DB_ID}, "properties": props})
    res = res if isinstance(res, dict) else {}
    page_id = str(res.get("id") or "").strip()
    url = str(res.get("url") or "").strip()
    if not page_id:
        raise RuntimeError("노션 페이지 생성 응답에 id 가 없습니다")
    return page_id, url


def verify_page(notion, page_id: str) -> bool:
    """만든 행을 다시 읽어 실제로 있는지 확인(GET /pages/{id}). 실패는 False."""
    try:
        page = notion("GET", "/pages/" + page_id)
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(page, dict):
        return False
    return str(page.get("id") or "").replace("-", "") == str(page_id).replace("-", "")


# ---------------------------------------------------------------- 장애 안내(하루 1회)
def prev_evidence(db, slot_key: str, run_date: str) -> dict:
    """이 슬롯·오늘 schedule_runs.evidence — 재시도 때 이미 안내를 보냈는지 확인용(cabinet_check 와 같은 방식)."""
    try:
        data = db.q("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                    "select coalesce(evidence,'{}'::jsonb) as evidence from public.schedule_runs "
                    f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1 limit 1) x")
        rows = data[0].get("rows") if isinstance(data, list) and data and isinstance(data[0], dict) else []
        if isinstance(rows, str):
            rows = json.loads(rows)
        ev = (rows or [{}])[0].get("evidence") if rows else {}
        return ev if isinstance(ev, dict) else {}
    except Exception:  # noqa: BLE001 - 조회 실패가 본 작업을 막지 않는다
        return {}


def setup_alert(db, run_date: str) -> bool:
    """노션 연결 없음(404/403) — 워커가 할 수 없는 설정이라 사람이 고칠 수 있게 1회 안내한다."""
    text = ("⚠️ [블로그 원자료] 노션 「📝 블로그 원자료함」에 접근할 수 없습니다(HTTP 404). "
            "Notion에서 이 데이터베이스 페이지 → ••• → 연결(Connections)에 'Lab Studio 워커'를 추가해 주세요. "
            f"({run_date} 09:00 자동 등록 보류 — 연결되면 다음 재시도에서 그대로 올라갑니다.)")
    try:
        from mw_messages import insert_reply
        insert_reply(db, "ruda", text, None)
        return True
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[블로그 원자료] 연결 안내 저장 실패: {str(error)[:120]}")
        return False


# ---------------------------------------------------------------- 한 번의 등록(핸들러 본체)
def handoff(db, now=None, run_date: str = "", slot_key: str = "blog-raw-0900", *,
            call=None, dry: bool = False) -> dict:
    """노션 📝 블로그 원자료함에 원자료 1건 등록(평일 09:00 · 7:3 · 멱등).
    반환: {"status": "done"|"partial"|"skipped", "note", "link", "evidence"}
      · done      = 오늘 행이 이미 있거나(건너뜀) 새 행을 만들어 재확인까지 끝냄
      · partial   = 노션 조회·생성·재확인 실패 — failure_class='transient' → 루틴이 자동 재시도(즉시→5→15분)
      · skipped   = 자격 후보 없음 — 빈 행을 만들지 않는다"""
    now_kst = _as_kst(now)
    today = str(run_date or "").strip()[:10] or now_kst.date().isoformat()
    notion = call or _default_call()

    # ① 노션 원자료함 읽기
    try:
        rows = query_all_rows(notion)
    except Exception as error:  # noqa: BLE001
        status = int(getattr(error, "status", 0) or 0)
        cause = ("notion_forbidden" if status in (401, 403)
                 else ("notion_not_found" if status == 404 else "notion_query"))
        evidence = {"date": today, "failure_class": "transient", "fail_cause": cause, "notion_status": status}
        note = f"노션 원자료함 조회 실패 — HTTP {status or '?'}: {str(error)[:140]}"
        if status in (403, 404):
            if not prev_evidence(db, slot_key, today).get("setup_alerted"):
                if setup_alert(db, today):
                    evidence["setup_alerted"] = True
            note = (f"노션 원자료함 접근 불가(HTTP {status}) — Notion 연결(Connections)에 "
                    "'Lab Studio 워커' 추가 필요")
        log("WARN", f"[블로그 원자료] {note}")
        return {"status": "partial", "note": note, "link": "", "evidence": evidence}

    active = [r for r in rows if is_active_row(r)]

    # ② 오늘 자리 중복 — 오늘(날짜) 활성 행이 있으면 아무것도 만들지 않는다(재시도·재기동 멱등)
    today_row = next((r for r in active if str(r.get("date") or "") == today), None)
    if today_row:
        return {"status": "done",
                "note": f"오늘({today}) 이미 등록된 행이 있어 건너뜀 — {str(today_row.get('title') or '')[:60]}",
                "link": str(today_row.get("url") or ""),
                "evidence": {"date": today, "existing": True, "page_id": today_row.get("page_id"),
                             "kind": today_row.get("kind"), "channel": today_row.get("channel")}}

    # ③ 다음 유형(7:3) → 후보 1건
    used = used_sources(active)
    planned, plan = next_kind(active)
    chosen, used_kind, fallback, reasons = None, planned, "", {}
    try:
        if planned == KIND_PRODUCT:
            pcands, pwhy = product_candidates(db, now_kst, used)
            if pcands:
                chosen, used_kind = pcands[0], KIND_PRODUCT
            else:
                fallback = pwhy or "product_none"
        if chosen is None:
            dcond, dwhy = pick_daily(db, now_kst, used)
            if dcond is not None:
                chosen, used_kind = dcond, KIND_DAILY
            else:
                reasons = {"daily": dwhy, "product": fallback}
    except Exception as error:  # noqa: BLE001 - DB 조회 실패는 루틴 재시도로 넘긴다
        cause = "daily_query" if planned == KIND_DAILY else "product_query"
        log("WARN", f"[블로그 원자료] 후보 조회 실패({cause}): {type(error).__name__}: {str(error)[:160]}")
        return {"status": "partial", "note": f"후보 조회 실패 — {type(error).__name__}: {str(error)[:140]}",
                "link": "", "evidence": {"date": today, "failure_class": "transient", "fail_cause": cause}}

    if chosen is None:
        note = ("자격 후보 없음 — 원자료 행을 만들지 않음"
                + (f" (일상: {reasons.get('daily', '')}" if reasons else "")
                + (f" · 제휴: {reasons.get('product', '')})" if reasons.get("product") else ")"))
        log("WARN", f"[블로그 원자료] {today} — {note}")
        return {"status": "skipped", "note": note[:1500], "link": "",
                "evidence": {"date": today, "created": False, "planned_kind": planned,
                             "reasons": reasons, "plan": plan}}

    # ④ 행 만들기(제휴는 추적 링크 재확인)
    if used_kind == KIND_PRODUCT:
        if not PT._is_tracking_link_for(str(chosen.get("channel") or ""), str(chosen.get("affiliate_url") or "")):
            return {"status": "skipped", "note": "제휴 추적 링크 재확인 실패 — 행을 만들지 않음", "link": "",
                    "evidence": {"date": today, "created": False, "planned_kind": planned,
                                 "fallback_reason": fallback}}
        props = props_product(chosen, today)
        source_id = "hub:" + str(chosen.get("hub_slug") or "")
        title = str(chosen.get("title") or "")
    else:
        props = props_daily(chosen, today)
        source_id = "sns:" + str(chosen.get("id") or "")
        title = str(chosen.get("topic") or "")
    channel_label = CHANNEL_LABEL.get(str(chosen.get("channel") or ""), str(chosen.get("channel") or ""))

    evidence = {"date": today, "kind": used_kind, "planned_kind": planned, "fallback": bool(fallback),
                "fallback_reason": fallback, "source_id": source_id, "title": title[:120],
                "channel": channel_label, "plan": plan}
    if dry:
        return {"status": "done", "note": f"(미리보기) {used_kind} → {channel_label} · 「{title[:60]}」",
                "link": "", "evidence": dict(evidence, dry=True)}

    try:
        page_id, page_url = create_page(notion, props)
    except Exception as error:  # noqa: BLE001
        status = int(getattr(error, "status", 0) or 0)
        log("WARN", f"[블로그 원자료] 노션 행 생성 실패 — HTTP {status or '?'}: {str(error)[:160]}")
        return {"status": "partial", "note": f"노션 행 생성 실패 — HTTP {status or '?'}: {str(error)[:140]}",
                "link": "", "evidence": dict(evidence, failure_class="transient", fail_cause="notion_create",
                                             notion_status=status)}

    # ⑤ 만든 행 재확인(GET /pages/{id})
    if not verify_page(notion, page_id):
        log("WARN", f"[블로그 원자료] 노션 행 생성 응답은 받았으나 재확인 실패 — page {page_id[:8]}")
        return {"status": "partial", "note": "노션 행 생성 응답은 받았으나 재확인 실패(다음 재시도에서 오늘 행으로 인정)",
                "link": page_url, "evidence": dict(evidence, page_id=page_id, page_url=page_url, verified=False,
                                                    failure_class="transient", fail_cause="notion_verify")}

    note = f"{used_kind} → {channel_label} · 「{title[:60]}」 · 노션 원자료함에 행 생성"
    if fallback and used_kind == KIND_DAILY:
        note += f" (제휴 후보 없음 → 일상 폴백: {fallback})"
    log("INFO", f"[블로그 원자료] {today} — {note}")
    return {"status": "done", "note": note[:1500], "link": page_url[:500],
            "evidence": dict(evidence, page_id=page_id, page_url=page_url, verified=True)}


if __name__ == "__main__":  # 단독 미리보기: python mw_blog_handoff.py  (노션에 쓰지 않음)
    import argparse
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    from mw_core import DB, DEFAULT_REF, load_env

    load_env()
    parser = argparse.ArgumentParser(description="블로그 원자료함 미리보기(쓰기 없음)")
    parser.add_argument("--dry", action="store_true", help="후보 선정 결과만 출력(노션 쓰기 없음)")
    parser.add_argument("--date", default="", help="날짜(YYYY-MM-DD) 지정 — 기본 오늘")
    args = parser.parse_args()
    _db = DB(os.environ.get("LAB_REF", DEFAULT_REF).strip(), os.environ.get("SUPABASE_PAT", "").strip())
    print(json.dumps(handoff(_db, run_date=args.date, dry=True), ensure_ascii=False, indent=1, default=str))
