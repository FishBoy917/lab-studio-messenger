# -*- coding: utf-8 -*-
"""mw_pipeline_track.py — 쇼핑 2채널 업로드·후속 단계 '실제 완료' 기록 + 노션 동기화 (2026-12-25 SHP)

배경(대표님 지시 2026-12-25 06:38): "집 서버에게만 맡기지 말고 실제로 했는지 기록으로 관리 해줘요. 노션이던 드라이브 시트 이던"
- 집 서버가 '했다'고 말하는 것으로 끝내지 않고, 단계마다 실제 증거(URL·ID·시각·O/X)를 DB(pipeline_tracking)에 남기고
  노션 추적 DB(NOTION_TRACKING_DB_ID)에 행으로 동기화한다.
- 1차 대상: 쇼핑 2채널(comma·commafinds) 최근 14일 mp4_reviews.
- 단계 7종: affiliate_link(제휴 링크) · youtube_upload(유튜브 업로드) · schedule_publish(예약 공개) ·
           pinned_comment(고정댓글) · hub_register(자체 허브 등록) · inpock(인포크) · sns(SNS 게시)
- 기록 방식: reconcile(db) 이 mp4_reviews.meta · commerce_products · channel_counts(인포크 일일 집계) · sns_logs 라는
  '실제 결과 행'을 다시 읽어 O/X 를 만든다(서버가 스스로 보고한 값이 아니라 실측 증거).
- 실행: mw_routines.tick 이 180초에 한 번 tick(db) 을 부른다(느린 조회 1쌍 · 실패는 WARN 만 — 본 루틴을 막지 않는다).

연결: worker/mw_routines.py (tick) · worker/mw_hub_register.py (자체 허브 등록) · sql/2026-12-25_0730_pipeline_tracking.sql
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from mw_channel_config import affiliate_platform
from mw_core import lit, log

KST = timezone(timedelta(hours=9))
SHOP_CHANNELS = ("comma", "commafinds")
CHANNEL_LABEL = {"comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
STAGES = (
    ("affiliate_link", "제휴 링크"),
    ("youtube_upload", "유튜브 업로드"),
    ("schedule_publish", "예약 공개"),
    ("pinned_comment", "고정댓글"),
    ("hub_register", "자체 허브 등록"),
    ("inpock", "인포크"),
    ("sns", "SNS 게시"),
)
STAGE_LABEL = dict(STAGES)
HUB_BASE = "https://fishboy917.github.io/lab-studio-messenger/hub.html"
INPOCK_PAGE = "https://link.inpock.co.kr/life.market"
NOTION_ENV = "NOTION_TRACKING_DB_ID"
TICK_INTERVAL_S = 180
SYNC_LIMIT = 25            # 1회 동기화 행 수 — 변경분만 다루므로 초기 적체(≈420행)도 몇 번의 tick 이면 따라잡는다
TRACK_PREFIX = {"comma": "https://link.coupang.com/", "commafinds": "https://s.click.aliexpress.com/"}   # 채널-몰 짝
_LAST_TICK = {"at": 0.0}


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return []


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def _iso_norm(value) -> str:
    """시각 문자열 정규화 — '2026-12-24 21:29:39.4+00' → '2026-12-24T21:29:39.4+00:00'(DB timestamptz · 노션 date 공용)."""
    s = str(value or "").strip()
    if not s:
        return ""
    if " " in s:
        s = s.replace(" ", "T", 1)
    if re.search(r"[+-]\d{2}$", s):
        s = s + ":00"
    return s


def _is_tracking_link(link: str) -> bool:
    u = str(link or "").strip()
    return u.startswith("https://link.coupang.com/") or u.startswith("https://s.click.aliexpress.com/")


def _is_tracking_link_for(channel: str, link: str) -> bool:
    """채널-몰 짝까지 맞는 제휴 추적 링크인가 — 국내(comma)=link.coupang.com · 직구(commafinds)=s.click.aliexpress.com."""
    prefix = TRACK_PREFIX.get(str(channel or "").strip())
    return bool(prefix) and str(link or "").strip().startswith(prefix)


def _link_key(link: str) -> str:
    """인포크 페이지 집계 링크 키('link.coupang.com/a/xxxx' · 's.click.aliexpress.com/e/_xxx') — 스킴·쿼리 없이."""
    try:
        u = urllib.parse.urlsplit(str(link or "").strip())
        return ((u.hostname or "").lower() + (u.path or "").rstrip("/")).strip("/")
    except Exception:  # noqa: BLE001
        return ""


def hub_slug_of(meta: dict) -> str:
    """mp4_reviews.meta → 자체 허브 slug — meta.hub.slug 우선, 없으면 캐비넷 페이지 id('cab-'+32자)."""
    meta = meta if isinstance(meta, dict) else {}
    hub = meta.get("hub") if isinstance(meta.get("hub"), dict) else {}
    if str(hub.get("slug") or "").strip():
        return str(hub.get("slug")).strip()
    cab = meta.get("cabinet") if isinstance(meta.get("cabinet"), dict) else {}
    key = re.sub(r"[^a-f0-9]", "", str(cab.get("page_id") or "").lower())
    return ("cab-" + key)[:60] if len(key) >= 8 else ""


def _ev_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            d = json.loads(value)
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}
    return {}


def stage_records(row: dict, hub_map: dict | None = None, inpock_keys: set | None = None,
                  inpock_at: str = "", sns_rows: list | None = None, now=None) -> list:
    """mp4_reviews 1행 + 실측 자료(commerce_products·channel_counts·sns_logs) → 단계별 기록 7종(dict) 목록."""
    row = row if isinstance(row, dict) else {}
    meta = _ev_dict(row.get("meta"))
    rid = str(row.get("id") or "")
    channel = str(row.get("channel") or "")
    title = str(row.get("title") or "")
    vid = str(row.get("upload_video_id") or "")
    upload_status = str(row.get("upload_status") or "")
    uploaded_at = _iso_norm(row.get("uploaded_at") or "")
    upload_url = str(row.get("upload_url") or "")
    link = str(meta.get("link") or "").strip()
    now_dt = now if isinstance(now, datetime) else datetime.now(KST)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=KST)
    base = {"channel": channel, "title": title, "video_id": vid, "video_url": upload_url}
    recs = []

    # ① 제휴 링크 — 채널-몰 짝까지 맞는 제휴 추적 링크인가(국내=link.coupang.com · 직구=s.click.aliexpress.com)
    ok_link = _is_tracking_link_for(channel, link)
    issue = _ev_dict(meta.get("affiliate_issue"))
    if ok_link:
        link_note = ""
    elif _is_tracking_link(link):
        link_note = f"채널-몰 짝 불일치 — {CHANNEL_LABEL.get(channel, channel)}는 {TRACK_PREFIX.get(channel, '제휴 추적 링크')} 만"
    else:
        link_note = "제휴 추적 링크 아님(원본 링크)"
    recs.append({"stage": "affiliate_link", "platform": "", "ok": ok_link, "evidence_url": link if ok_link else "",
                 "evidence_id": str(issue.get("platform") or affiliate_platform(link) or ""),
                 "evidence_at": uploaded_at if ok_link else "",
                 "detail": {"link": link[:300], "method": str(issue.get("method") or ""),
                            "source_url": str(issue.get("source_url") or ""),
                            "note": link_note}})

    # ② 유튜브 업로드 — upload_status='uploaded' + 영상 ID
    ok_up = upload_status == "uploaded" and bool(vid)
    recs.append({"stage": "youtube_upload", "platform": "", "ok": ok_up, "evidence_url": upload_url if ok_up else "",
                 "evidence_id": vid, "evidence_at": uploaded_at if ok_up else "",
                 "detail": {"upload_status": upload_status, "note": str(meta.get("upload_error") or "")[:200]}})

    # ③ 예약 공개 — 업로드 + youtube 예약 공개(publishAt) 설정. due_passed = 예약 시각 경과 여부
    publish_at = _iso_norm(meta.get("publish_at") or "")
    ok_sched = ok_up and bool(publish_at)
    due_passed = False
    if publish_at:
        try:
            due_passed = datetime.fromisoformat(publish_at).astimezone(KST) <= now_dt
        except ValueError:
            due_passed = False
    recs.append({"stage": "schedule_publish", "platform": "", "ok": ok_sched, "evidence_url": upload_url if ok_sched else "",
                 "evidence_id": vid, "evidence_at": publish_at if ok_sched else "",
                 "detail": {"publish_at": publish_at, "publish_at_utc": str(meta.get("publish_at_utc") or ""),
                            "due_passed": due_passed,
                            "note": "" if ok_sched else "예약 공개 시각 없음(미예약)"}})

    # ④ 고정댓글 — pinned_status='posted' + comment_id
    pinned_status = str(meta.get("pinned_status") or "")
    comment_id = str(meta.get("comment_id") or "")
    pinned_at = _iso_norm(meta.get("pinned_at") or "")
    ok_pin = pinned_status == "posted" and bool(comment_id)
    recs.append({"stage": "pinned_comment", "platform": "", "ok": ok_pin, "evidence_url": upload_url if ok_pin else "",
                 "evidence_id": comment_id, "evidence_at": pinned_at if ok_pin else "",
                 "detail": {"status": pinned_status or ("waiting" if meta.get("pinned_pending") else ""),
                            "due": str(meta.get("pinned_due_at") or ""), "error": str(meta.get("pinned_error") or "")[:200],
                            "note": "" if ok_pin else ("고정댓글 대기" if meta.get("pinned_pending") else "고정댓글 미등록")}})

    # ⑤ 자체 허브 등록 — commerce_products(slug) 에 active 행이 실제로 있는가
    slug = hub_slug_of(meta)
    hub_row = (hub_map or {}).get(slug) if (slug and hub_map) else None
    ok_hub = bool(hub_row) and (hub_row.get("active") is not False)
    recs.append({"stage": "hub_register", "platform": "", "ok": ok_hub,
                 "evidence_url": (f"{HUB_BASE}?ch={channel}&p={slug}" if ok_hub else ""),
                 "evidence_id": slug, "evidence_at": _iso_norm(hub_row.get("updated_at") or "") if ok_hub else "",
                 "detail": {"slug": slug, "note": "" if ok_hub else ("허브 미등록" if slug else "캐비넷 상품 아님")}})

    # ⑥ 인포크 — 인포크 페이지 일일 집계(channel_counts.detail)에 이 제휴 링크가 실제로 있는가
    lk = _link_key(link)
    ok_inp = bool(lk) and lk in (inpock_keys or set())
    recs.append({"stage": "inpock", "platform": "", "ok": ok_inp, "evidence_url": INPOCK_PAGE if ok_inp else "",
                 "evidence_id": lk, "evidence_at": _iso_norm(inpock_at) if ok_inp else "",
                 "detail": {"link_key": lk, "note": "" if ok_inp else "인포크 페이지에 이 링크 없음"}})

    # ⑦ SNS 게시 — sns_logs(플랫폼별 최신 1건). posted + posted_url 이면 O, skipped·failed·blocked 는 사유와 함께 X
    by_plat = {}
    for s in (sns_rows or []):
        p = str(s.get("platform") or "").strip().lower() or "other"
        if p not in by_plat:
            by_plat[p] = s      # rows 는 created_at desc 정렬 → 플랫폼별 최신 1건
    if not by_plat:
        recs.append({"stage": "sns", "platform": "", "ok": False, "evidence_url": "", "evidence_id": "",
                     "evidence_at": "", "detail": {"note": "SNS 게시 기록 없음"}})
    for p, s in by_plat.items():
        ev = _ev_dict(s.get("evidence"))
        status = str(s.get("status") or "")
        url = str(s.get("posted_url") or "")
        ok_sns = status == "posted" and bool(url)
        post = ev.get("post") if isinstance(ev.get("post"), dict) else {}
        review = ev.get("review") if isinstance(ev.get("review"), dict) else {}
        recs.append({"stage": "sns", "platform": p, "ok": ok_sns, "evidence_url": url if ok_sns else "",
                     "evidence_id": str(s.get("id") or ""),
                     "evidence_at": _iso_norm(post.get("at") or s.get("created_at") or "") if ok_sns else "",
                     "detail": {"status": status, "decision": str(ev.get("decision") or ""),
                                "topic": str(s.get("topic") or "")[:120],
                                "issues": [str(x)[:120] for x in (review.get("issues") or [])][:3],
                                "note": "" if ok_sns else (str(ev.get("decision") or "") or status or "미게시")[:120]}})
    out = []
    for rec in recs:
        d = dict(rec)
        d.update(base)
        out.append(d)
    return out


def record_stage(db, review_id: str, stage: str, ok: bool, *, channel: str = "", title: str = "", video_id: str = "",
                 video_url: str = "", platform: str = "", evidence_url: str = "", evidence_id: str = "",
                 evidence_at: str = "", detail: dict | None = None) -> bool:
    """pipeline_tracking 1행 upsert — (mp4_review_id, stage, platform) 키. 실패는 WARN 만(본 작업을 막지 않는다)."""
    rid = str(review_id or "").strip()
    if not rid or stage not in STAGE_LABEL:
        return False
    ev_at = _iso_norm(evidence_at)
    sql = (
        "insert into public.pipeline_tracking (mp4_review_id, channel, title, video_id, video_url, stage, platform, ok, "
        "evidence_url, evidence_id, evidence_at, detail) values ("
        + lit(rid) + "::uuid, " + lit(str(channel or "")) + ", " + lit(str(title or "")[:200]) + ", "
        + lit(str(video_id or "")) + ", " + lit(str(video_url or "")[:500]) + ", " + lit(stage) + ", "
        + lit(str(platform or "")) + ", " + ("true" if ok else "false") + ", " + lit(str(evidence_url or "")[:500]) + ", "
        + lit(str(evidence_id or "")[:200]) + ", " + ((lit(ev_at) + "::timestamptz") if ev_at else "null") + ", "
        + _jsonb(detail or {}) + ") "
        "on conflict (mp4_review_id, stage, platform) do update set channel = excluded.channel, title = excluded.title, "
        "video_id = excluded.video_id, video_url = excluded.video_url, ok = excluded.ok, "
        "evidence_url = excluded.evidence_url, evidence_id = excluded.evidence_id, evidence_at = excluded.evidence_at, "
        "detail = excluded.detail, updated_at = now() "
        # 2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 1): 값이 실제로 바뀐 행만 갱신한다 —
        # 180초마다 전 행을 덮어써 updated_at 을 밀면 '노션에 반영할 변경'을 가려낼 수 없다.
        "where public.pipeline_tracking.ok is distinct from excluded.ok "
        "or public.pipeline_tracking.channel is distinct from excluded.channel "
        "or public.pipeline_tracking.title is distinct from excluded.title "
        "or public.pipeline_tracking.video_id is distinct from excluded.video_id "
        "or public.pipeline_tracking.video_url is distinct from excluded.video_url "
        "or public.pipeline_tracking.evidence_url is distinct from excluded.evidence_url "
        "or public.pipeline_tracking.evidence_id is distinct from excluded.evidence_id "
        "or public.pipeline_tracking.evidence_at is distinct from excluded.evidence_at "
        "or public.pipeline_tracking.detail is distinct from excluded.detail "
        "returning id::text as id"
    )
    try:
        return bool(db.q(sql))
    except Exception as error:  # noqa: BLE001
        log("WARN", f"완료 기록 저장 실패 {stage} {rid[:8]}: {type(error).__name__}: {str(error)[:140]}")
        return False


def reconcile(db, days: int = 14, limit: int = 60, now=None) -> dict:
    """최근 쇼핑 2채널 mp4_reviews + 실측 결과 행(commerce_products·channel_counts·sns_logs) → pipeline_tracking upsert."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                     " select id::text as id, channel, title, coalesce(upload_status,'') as upload_status, "
                     "  coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url, "
                     "  uploaded_at::text as uploaded_at, coalesce(meta,'{}'::jsonb) as meta "
                     " from public.mp4_reviews where channel in ('comma','commafinds') "
                     f" and created_at > now() - interval '{int(days)} days' order by created_at desc limit {int(limit)}) r")
    hub_map = {}
    for p in _rows(db, "select coalesce(json_agg(row_to_json(p)), '[]'::json) as rows from ("
                       " select slug, channel, active, updated_at::text as updated_at from public.commerce_products "
                       " where channel in ('comma','commafinds')) p"):
        hub_map[str(p.get("slug") or "")] = p
    inpock_keys, inpock_at = set(), ""
    for c in _rows(db, "select coalesce(json_agg(row_to_json(c)), '[]'::json) as rows from ("
                       " select detail, updated_at::text as updated_at from public.channel_counts "
                       " where platform in ('coupang','aliexpress') and metric = 'products') c"):
        d = _ev_dict(c.get("detail"))
        for k in ("coupang_links", "aliexpress_links"):
            for x in (d.get(k) or []):
                inpock_keys.add(str(x).strip())
        inpock_at = inpock_at or _iso_norm(c.get("updated_at") or "")
    sns_map = {}
    for s in _rows(db, "select coalesce(json_agg(row_to_json(s)), '[]'::json) as rows from ("
                       " select id::text as id, platform, status, topic, posted_url, created_at::text as created_at, "
                       "  coalesce(evidence,'{}'::jsonb) as evidence from public.sns_logs "
                       f" where created_at > now() - interval '{int(days)} days' order by created_at desc limit 300) s"):
        ev = _ev_dict(s.get("evidence"))
        for key in (str(ev.get("video_id") or ""), str(ev.get("mp4_review_id") or "")):
            if key:
                sns_map.setdefault(key, []).append(s)
    n = 0
    for row in rows:
        vid = str(row.get("upload_video_id") or "")
        rid = str(row.get("id") or "")
        sns_rows = (sns_map.get(vid) or []) + [x for x in (sns_map.get(rid) or []) if x not in (sns_map.get(vid) or [])]
        for rec in stage_records(row, hub_map, inpock_keys, inpock_at, sns_rows, now=now):
            if record_stage(db, rid, rec["stage"], bool(rec["ok"]), channel=row.get("channel") or "",
                            title=row.get("title") or "", video_id=vid, video_url=row.get("upload_url") or "",
                            platform=rec.get("platform") or "", evidence_url=rec.get("evidence_url") or "",
                            evidence_id=rec.get("evidence_id") or "", evidence_at=rec.get("evidence_at") or "",
                            detail=rec.get("detail") or {}):
                n += 1
    return {"rows": len(rows), "records": n}


def _notion_props(rec: dict, ch_label: str, stage_label: str, ok: bool) -> dict:
    def rt(text):
        s = str(text or "").strip()
        return {"rich_text": ([{"text": {"content": s[:1900]}}] if s else [])}

    detail = rec.get("detail") if isinstance(rec.get("detail"), dict) else {}
    note = str(detail.get("note") or detail.get("status") or detail.get("decision") or "")
    if not note and rec.get("stage") == "schedule_publish":
        # '예약 공개' O 는 '예약 설정 완료' 다 — 노션 대장만 보는 사람이 실제 공개로 오해하지 않게 비고에 적는다
        note = "예약 공개 설정" + (" · 공개 시각 경과" if detail.get("due_passed") else " · 공개 시각 전")
    props = {
        "이름": {"title": [{"text": {"content": f"[{'O' if ok else 'X'}] {ch_label} · {stage_label} · {str(rec.get('title') or '')[:60]}"[:200]}}]},
        "단계": rt(stage_label),
        "결과": rt("O" if ok else "X"),
        "채널": rt(ch_label),
        "영상 제목": rt(rec.get("title") or ""),
        "증거 ID": rt(rec.get("evidence_id") or ""),
        "비고": rt(note[:400]),
    }
    # 2026-12-25 SHP v1.2(뮤즈 TASK-190 필수 보완 2): 값이 없으면 null 로 **명시해 비운다** —
    # O→X 로 바뀐 행을 PATCH 할 때 옛 증거 URL·시각이 노션에 그대로 남지 않게(생성 때도 null 허용).
    url = str(rec.get("evidence_url") or "")
    props["증거 URL"] = {"url": url[:1900]} if url.startswith("http") else {"url": None}
    ev_at = _iso_norm(rec.get("evidence_at") or "")
    props["시각"] = {"date": {"start": ev_at}} if ev_at else {"date": None}
    return props


def sync_notion(db, limit: int = SYNC_LIMIT) -> dict:
    """pipeline_tracking 변경분 → 노션 추적 DB(NOTION_TRACKING_DB_ID) 동기화.
    2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 1):
     · 대상 = 아직 노션 행이 없는 행 + 노션 동기화 뒤에 값이 바뀐 행(notion_synced_at < updated_at)
     · 새 행은 POST /pages(생성) → notion_page_id 저장 · 이미 만든 행은 PATCH /pages/{id}(X→O 같은 상태 변경 반영)
     · 오래된 것부터(updated_at asc) 최대 limit 행 · 동기화 때 updated_at 은 건드리지 않는다."""
    db_id = str(os.environ.get(NOTION_ENV) or "").strip()
    if not db_id:
        return {"ok": False, "skipped": True, "reason": "NOTION_TRACKING_DB_ID 없음"}
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     " select id::text as id, channel, title, stage, platform, ok, evidence_url, evidence_id, "
                     "  evidence_at::text as evidence_at, coalesce(detail,'{}'::jsonb) as detail, notion_page_id "
                     " from public.pipeline_tracking "
                     " where coalesce(notion_page_id,'') = '' or notion_synced_at is null or notion_synced_at < updated_at "
                     f" order by updated_at asc limit {int(limit)}) t")
    done = 0
    for r in rows:
        try:
            stage = str(r.get("stage") or "")
            ok = bool(r.get("ok"))
            ch = str(r.get("channel") or "")
            props = _notion_props(r, CHANNEL_LABEL.get(ch, ch), STAGE_LABEL.get(stage, stage), ok)
            pid = str(r.get("notion_page_id") or "")
            if pid:      # 이미 만든 노션 행 → 상태 변경(X→O · 증거 갱신)을 PATCH 로 반영
                _notion_call("PATCH", "/pages/" + pid, {"properties": props})
                db.q("update public.pipeline_tracking set notion_synced_at = now() where id = " + lit(str(r["id"])) + "::uuid")
                done += 1
            else:        # 새 행 → 노션 추적 표에 행 생성
                res = _notion_call("POST", "/pages", {"parent": {"database_id": db_id}, "properties": props})
                new_id = str((res or {}).get("id") or "")
                if new_id:
                    db.q("update public.pipeline_tracking set notion_page_id = " + lit(new_id)
                         + ", notion_synced_at = now() where id = " + lit(str(r["id"])) + "::uuid")
                    done += 1
        except Exception as error:  # noqa: BLE001 - 한 행 실패가 나머지 동기화를 막지 않는다
            log("WARN", f"완료 기록 노션 동기화 실패 {str(r.get('id') or '')[:8]}: {type(error).__name__}: {str(error)[:160]}")
    return {"ok": True, "synced": done, "pending": len(rows)}


def _notion_call(method: str, path: str, body=None):
    from mw_moa_trigger import _notion_call as call
    return call(method, path, body)


def tick(db, now: float | None = None) -> dict:
    """mw_routines.tick 에서 호출 — 180초에 한 번만 돈다(느린 조회 1쌍 · 실패는 WARN 만)."""
    t = float(now if now is not None else time.time())
    if t - float(_LAST_TICK.get("at") or 0.0) < TICK_INTERVAL_S:
        return {"skipped": True}
    _LAST_TICK["at"] = t
    out = {}
    try:
        out["reconcile"] = reconcile(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"파이프라인 완료 기록 갱신 실패: {type(error).__name__}: {str(error)[:160]}")
    try:
        out["notion"] = sync_notion(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"파이프라인 노션 동기화 실패: {type(error).__name__}: {str(error)[:160]}")
    return out
