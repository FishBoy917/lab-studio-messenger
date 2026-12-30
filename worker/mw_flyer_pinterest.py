# -*- coding: utf-8 -*-
"""mw_flyer_pinterest.py — 전단지 캐비넷 v1.1: Pinterest RSS 2.0 `feed.xml` 생성 (FC-5 · 0원)

설계: reports/2026-12-30-전단지-캐비넷-자동화4종-설계서-v1.1.md §5-1
연결: mw_routine_handlers(2차 스케줄) · mw_flyer_hub(PAGES_BASE · 허브 잠금 · commit_and_push · verify_pages_asset)
      · mw_flyer_gate(disclosure_a 정본 · hub_slug) · mw_flyer_store

하는 일 (1차 · 외부 게시 0)
  · build_feed(items, now) — 순수 함수: RSS 2.0 XML 문자열.
      item = Pinterest 배정(deliver_channel='pinterest') 건 — 최근 7일 · 최대 14건.
      <link> = https://fishboy917.github.io/lab-studio-messenger/hub.html?p=<hub_slug>  (claimed 도메인 강제 · 제휴 단축 URL 아님)
      <guid isPermaLink="false"> = <hub_slug> · <enclosure> = 카드 PNG(절대 URL · image/png)
      <description> 첫 줄 = 대가성 고지 정본 A + 사실 2줄 + "#ad" (≤800자) · <title> ≤100자 · <pubDate> RFC822(KST)
  · run_pinterest(db, now, repo_root) — 오늘 기준 최근 7일 배정분으로 feed.xml 생성 →
      배정 0건 → 파일 쓰기 0 · 커밋 0 · 배정 있으면 허브 잠금(flyer_hub_lock) 공유 → 1커밋 → Pages 200(바이트 일치) 확인.
      실패 시 feed.xml 원복(HEAD). 1차는 RSS 연결·sns_logs 기록 없음(2차 PI).
  · Pinterest 배정 자격(ongoing 아님 · valid_until >= 오늘+4 · 골드박스 제외)은 mw_flyer_plan.pinterest_eligible 이
    배정 단계에서 강제한다 — 여기서도 valid_until < 오늘 인 행은 뺀다.
  · 추가 비용 0 · LLM 0.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from mw_core import KST, REPO_ROOT, STATE_DIR, log

import mw_flyer_gate as G
import mw_flyer_hub as HUB
import mw_flyer_store as STORE

FEED_REL = "feed.xml"
FEED_DAYS = 7                 # 최근 7일 배정분
FEED_MAX_ITEMS = 14           # 최대 14건(하루 2건 × 7일)
TITLE_MAX = 100               # Pinterest 제목 상한
DESC_MAX = 800                # Pinterest 설명 상한
# 2026-12-30 v1.1 — Pinterest 자격(plan 과 같은 값)
PINTEREST_LEAD_DAYS = 4
GOLDBOX_TOKEN = "골드박스"
HUB_QUERY = "hub.html?p="
CHANNEL_TITLE = "쉼표 특가노트 — 전단지 특가"
CHANNEL_DESC = ("매일 새로 나온 특가·할인·제휴 전단지 소식을 한곳에 모아 정리합니다. "
                "게시물에는 제휴(애드픽·쿠팡파트너스) 링크가 포함될 수 있으며, 이를 통해 일정 수수료를 받을 수 있습니다.")


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def pinterest_eligible(item: dict, today: str) -> bool:
    """Pinterest 배정 자격 — ⑴ ongoing 아님 ⑵ valid_until >= 오늘+4 ⑶ 제목·raw 에 '골드박스' 없음."""
    item = item if isinstance(item, dict) else {}
    if item.get("ongoing") is True:
        return False
    vu = str(item.get("valid_until") or "")[:10]
    limit = (date.fromisoformat(str(today)[:10]) + timedelta(days=PINTEREST_LEAD_DAYS)).isoformat()
    if not vu or vu < limit:
        return False
    if GOLDBOX_TOKEN in str(item.get("title") or ""):
        return False
    raw = item.get("raw")
    if isinstance(raw, dict) and GOLDBOX_TOKEN in json.dumps(raw, ensure_ascii=False):
        return False
    return True


def item_link(slug: str, base: str | None = None) -> str:
    return str(base or HUB.PAGES_BASE).rstrip("/") + "/" + HUB_QUERY + str(slug or "").strip()


def item_image_url(card_path: str, base: str | None = None) -> str:
    return str(base or HUB.PAGES_BASE).rstrip("/") + "/" + str(card_path or "").lstrip("/")


def _description(item: dict) -> str:
    """핀 설명 — 첫 줄 대가성 고지 정본 A + body_facts 앞 2줄 + 마지막 '#ad' (≤800자)."""
    item = item if isinstance(item, dict) else {}
    lines = [str(G.disclosure_a(item.get("partner")) or "").strip()]
    facts = [str(x).strip() for x in (item.get("body_facts") or []) if str(x).strip()]
    for f in facts[:2]:
        lines.append("· " + f)
    lines.append("#ad")
    text = "\n".join(x for x in lines if x)
    if len(text) > DESC_MAX:
        text = text[:DESC_MAX - 4].rstrip() + "\n#ad"
        if len(text) > DESC_MAX:
            text = text[:DESC_MAX]
    return text


def _pub_dt(item: dict, now: datetime) -> datetime:
    src = str(item.get("assigned_on") or "")[:10] or str(item.get("as_of") or "")[:10]
    if src:
        try:
            return datetime.fromisoformat(src).replace(tzinfo=KST, hour=9, minute=0, second=0)
        except ValueError:
            pass
    return now


def build_feed(items: list, *, now=None, pages_base: str | None = None) -> str:
    """Pinterest RSS 2.0 XML (순수 함수 · 네트워크 0) — 캐시버스터 없음 · 결정적(같은 입력 → 같은 문자열)."""
    now = _as_kst(now)
    base = str(pages_base or HUB.PAGES_BASE).rstrip("/")
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">',
        '<channel>',
        "<title>" + escape(CHANNEL_TITLE) + "</title>",
        "<link>" + escape(base + "/hub.html") + "</link>",
        "<description>" + escape(CHANNEL_DESC) + "</description>",
        "<language>ko</language>",
        "<lastBuildDate>" + format_datetime(now) + "</lastBuildDate>",
    ]
    for it in (items or []):
        it = it if isinstance(it, dict) else {}
        slug = str(it.get("hub_slug") or "").strip()
        if not slug:
            continue
        title = str(it.get("title") or "").strip()[:TITLE_MAX]
        card = str(it.get("card_path") or ("hub-img/affiliate/" + slug + "-info-card.png")).strip().lstrip("/")
        out.extend([
            "<item>",
            "<title>" + escape(title) + "</title>",
            "<link>" + escape(item_link(slug, base)) + "</link>",
            '<guid isPermaLink="false">' + escape(slug) + "</guid>",
            "<pubDate>" + format_datetime(_pub_dt(it, now)) + "</pubDate>",
            "<description>" + escape(_description(it)) + "</description>",
            '<enclosure url="' + escape(item_image_url(card, base)) + '" type="image/png" length="0"/>',
            "</item>",
        ])
    out.extend(["</channel>", "</rss>"])
    return "\n".join(out) + "\n"


def feed_items(db, today: str) -> list:
    """최근 7일(오늘 포함) Pinterest 배정 건 · valid_until >= 오늘 · assigned_on 오름차순 · 최대 14건."""
    day = str(today)[:10]
    since = (date.fromisoformat(day) - timedelta(days=FEED_DAYS - 1)).isoformat()
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           "select id::text as id, hub_slug, title, partner, body_facts, card_path, media_path, valid_until, "
           "as_of, assigned_on, deliver_channel, status, raw "
           "from public.flyer_items where deliver_channel = 'pinterest' "
           "and assigned_on is not null and assigned_on >= " + _lit(since) + "::date and assigned_on <= " + _lit(day) + "::date "
           "and status in ('draft','ready','queued','posted','partial') "
           "order by assigned_on asc, created_at asc limit " + str(int(FEED_MAX_ITEMS)) + ") t")
    data = db.q(sql)
    rows = []
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        rows = value or []
    return [r for r in rows if str(r.get("valid_until") or "")[:10] >= day]


def _lit(text) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _write_feed(repo_root: Path, xml: str) -> dict:
    path = repo_root / FEED_REL
    data = xml.encode("utf-8")
    if path.exists() and path.read_bytes() == data:
        return {"ok": True, "no_changes": True, "bytes": len(data)}
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return {"ok": True, "no_changes": False, "bytes": len(data)}


# ---------------------------------------------------------------- 1회 실행 (배정 0건 → 변경 0)
def run_pinterest(db, *, now=None, repo_root=None, git_func=None, http_get=None) -> dict:
    """Pinterest RSS 피드 갱신 — 최근 7일 pinterest 배정분으로 feed.xml 1커밋.
    배정 0건이면 파일 쓰기 0 · 커밋 0. 실패 시 feed.xml 원복(HEAD)."""
    now = _as_kst(now)
    today = now.date().isoformat()
    repo_root = Path(str(repo_root or REPO_ROOT))
    items = feed_items(db, today)
    ev = {"date": today, "items": len(items), "slugs": [str(x.get("hub_slug") or "") for x in items],
          "commit": "", "changed": False, "pages": {}}
    if not items:
        note = "Pinterest 피드 — 최근 7일 배정 0건(변경 0)"
        return {"status": "done", "note": note, "link": "", "evidence": ev}
    xml = build_feed(items, now=now)
    g = git_func or HUB._git
    token = ""
    try:
        w = _write_feed(repo_root, xml)
        ev["changed"] = not w.get("no_changes")
        ev["bytes"] = w.get("bytes")
        if w.get("no_changes"):
            ev["pages"] = {"ok": True, "skipped": "no_changes"}
            return {"status": "done", "note": f"Pinterest 피드 — {len(items)}건 · 변경 없음", "link": "", "evidence": ev}
        token = HUB.acquire_lock(db) if db is not None else ""
        res = HUB.commit_and_push(repo_root, [FEED_REL], "chore(flyer): Pinterest RSS feed.xml — " + str(len(items)) + "건 (캐비넷 v1.1)",
                                  git_func=git_func)
        if not res.get("ok"):
            HUB._cleanup_paths(repo_root, [FEED_REL], g)
            ev["error"] = str(res.get("error") or "commit_failed")[:200]
            return {"status": "partial", "note": "Pinterest 피드 — 커밋 실패 · feed.xml 원복", "link": "", "evidence": ev}
        if token and not HUB.renew_lock(db, token):
            ev["error"] = "lock_lost"
        pv = HUB.verify_pages_asset(FEED_REL, w.get("bytes") or 0, http_get=http_get)
        ev["pages"] = {"ok": bool(pv.get("ok")), "status": pv.get("status"), "bytes": pv.get("bytes"),
                       "detail": pv.get("detail") or ""}
        ev["commit"] = str(res.get("sha") or "")
        if not pv.get("ok"):
            # Pages 확인 실패 — 다음 실행에서 재시도(파일은 남김 · 커밋됨)
            return {"status": "partial", "note": "Pinterest 피드 — 커밋 " + ev["commit"] + " · Pages 확인 실패", "link": "", "evidence": ev}
        note = f"Pinterest 피드 — {len(items)}건 · feed.xml 커밋 {ev['commit']} · Pages 200"
        log("INFO", note[:200])
        return {"status": "done", "note": note, "link": "", "evidence": ev}
    finally:
        if token:
            HUB.release_lock(db, token)
        # 실패로 파일이 남아 dirty 가 되지 않게 — 단, 커밋 성공 경로(반환 뒤)는 건드리지 않는다.
        # (write→commit 실패 시에는 위에서 이미 HEAD 로 원복했다.)
