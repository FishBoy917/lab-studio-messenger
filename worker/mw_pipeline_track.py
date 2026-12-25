# -*- coding: utf-8 -*-
"""mw_pipeline_track.py — 쇼핑 2채널 업로드·후속 단계 '실제 완료' 기록 + 노션 동기화 (2026-12-25 SHP)

배경(대표님 지시 2026-12-25 06:38): "집 서버에게만 맡기지 말고 실제로 했는지 기록으로 관리 해줘요. 노션이던 드라이브 시트 이던"
- 집 서버가 '했다'고 말하는 것으로 끝내지 않고, 단계마다 실제 증거(URL·ID·시각·O/X)를 DB(pipeline_tracking)에 남기고
  노션 추적 DB(NOTION_TRACKING_DB_ID)에 행으로 동기화한다.
- 1차 대상: 쇼핑 2채널(comma·commafinds) 최근 14일 mp4_reviews.
- 단계 6종: affiliate_link(제휴 링크) · youtube_upload(유튜브 업로드) · schedule_publish(예약 공개) ·
           pinned_comment(고정댓글) · hub_register(자체 허브 등록) · sns(SNS 게시)
           (2026-12-25 IP — 인포크 폐기·자체 허브 단일화: 인포크 단계 삭제 · 7단계 → 6단계)
- 기록 방식: reconcile(db) 이 mp4_reviews.meta · commerce_products · sns_logs 라는
  '실제 결과 행'을 다시 읽어 O/X 를 만든다(서버가 스스로 보고한 값이 아니라 실측 증거).
- 2026-12-25 PH: 자체 허브가 캐비넷 slug('cab-…')가 아닌 기존 행 slug('comma-crnk-pickleball' 등)로 올라간 상품은
  같은 채널·같은 제휴 추적 링크(정규화 비교)로 허브 등록을 교차 매칭한다(slug 가 있으면 slug 먼저).
- 실행: mw_routines.tick 이 180초에 한 번 tick(db) 을 부른다(틱당 3~4쿼리: 실측 읽기 1 + 일괄 upsert 1 + 노션 대상 1 + 변경분 있으면 표시 1 · 새 행 동기화는 만든 직후 표시 1쿼리씩 · 실패는 WARN 만 — 본 루틴을 막지 않는다).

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
CHANNEL_LABEL = {"comma": "쉼표의자리", "commafinds": "쉼표 직구템", "nyunkkambbak": "눈깜빡"}   # 2026-12-25 NY: 눈깜빡 라벨(수익화 추적 미포함)
STAGES = (
    ("affiliate_link", "제휴 링크"),
    ("youtube_upload", "유튜브 업로드"),
    ("schedule_publish", "예약 공개"),
    ("pinned_comment", "고정댓글"),
    ("hub_register", "자체 허브 등록"),
    ("sns", "SNS 게시"),
)
STAGE_LABEL = dict(STAGES)
HUB_BASE = "https://fishboy917.github.io/lab-studio-messenger/hub.html"
NOTION_ENV = "NOTION_TRACKING_DB_ID"
TICK_INTERVAL_S = 180      # 2026-12-25 PTR: 180초 유지 — 정상 틱 3~4쿼리(1~1.3쿼리/분 · 한도 120요청/분의 약 1%) · 새 행 백로그 틱 최대 29쿼리 · 다시 429 가 보이면 600 으로 올린다
SYNC_LIMIT = 25            # 1회 동기화 행 수 — 변경분만 다루므로 초기 적체(≈420행)도 몇 번의 tick 이면 따라잡는다
TRACK_PREFIX = {"comma": "https://link.coupang.com/", "commafinds": "https://s.click.aliexpress.com/", "nyunkkambbak": "https://s.click.aliexpress.com/"}   # 채널-몰 짝 (2026-12-25 NY: 눈깜빡=알리 blinked)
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


def _obj(db, sql: str) -> dict:
    """1행 1열 JSON 객체 조회 — select <json> as rows → dict(없으면 {}). 2026-12-25 PTR: 실측 4종 1쿼리 읽기용."""
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        return value if isinstance(value, dict) else {}
    return {}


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


def _url_key(url: str) -> str:
    """2026-12-25 PH — 제휴 링크 교차 매칭용 정규화 키: 스킴·호스트 대소문자·쿼리·조각·끝 슬래시 차이를 무시한다
    (경로 대소문자는 살린다 — link.coupang.com/a/xxxx 의 코드는 대소문자를 구분한다). 경로가 없으면 ''(비교 안 함).
    예: 'HTTPS://Link.Coupang.com/a/jKNkwcK1me/?utm=1' → 'link.coupang.com/a/jKNkwcK1me'."""
    s = str(url or "").strip()
    if not s:
        return ""
    try:
        u = urllib.parse.urlsplit(s if "://" in s else "//" + s.lstrip("/"))
        host = (u.hostname or "").lower()
        path = (u.path or "").rstrip("/")
        if not host or not path:
            return ""
        return host + path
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


def stage_records(row: dict, hub_map: dict | None = None, sns_rows: list | None = None, now=None,
                  hub_url_map: dict | None = None) -> list:
    """mp4_reviews 1행 + 실측 자료(commerce_products·sns_logs) → 단계별 기록 6종(dict) 목록.
    2026-12-25 IP — 인포크 단계 삭제(inpock_keys·inpock_at 인자 제거)."""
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
    #   2026-12-25 PH: 허브가 캐비넷 slug('cab-…')가 아니라 같은 제휴 링크로 이미 있던 기존 행 slug
    #   ('comma-crnk-pickleball' 등)로 올라간 상품은 slug 로 못 찾는다 → 캐비넷 상품(slug 있음)이면
    #   같은 채널·같은 제휴 추적 링크(정규화 비교, hub_url_map[channel][_url_key(link)])로 한 번 더 맞춘다.
    #   PH v1.1(뮤즈 TASK-214 필수 보완 1): slug 행이 내려갔으면(active=false) 링크 쪽 '활성' 행을 찾는다 —
    #   비활성 slug 행이 활성 링크 행을 가리지 않게. 활성 링크 행이 없으면 기존 slug 행 표기 유지.
    slug = hub_slug_of(meta)
    slug_row = (hub_map or {}).get(slug) if (slug and hub_map) else None
    link_row = None
    if slug and ok_link:
        key = _url_key(link)
        link_row = ((hub_url_map or {}).get(channel) or {}).get(key) if key else None
    if slug_row is not None and slug_row.get("active") is not False:
        hub_row, matched_by = slug_row, "slug"          # 살아 있는 slug 행이 먼저
    elif link_row is not None and link_row.get("active") is not False:
        hub_row, matched_by = link_row, "link"          # slug 행이 없거나 내려갔으면 활성 링크 행
    elif slug_row is not None:
        hub_row, matched_by = slug_row, "slug"          # 활성 링크 행 없음 → 기존 slug 행 표기 유지
    elif link_row is not None:
        hub_row, matched_by = link_row, "link"
    else:
        hub_row, matched_by = None, ""
    hub_slug = str(hub_row.get("slug") or slug) if hub_row else slug
    ok_hub = bool(hub_row) and (hub_row.get("active") is not False)
    recs.append({"stage": "hub_register", "platform": "", "ok": ok_hub,
                 "evidence_url": (f"{HUB_BASE}?ch={channel}&p={hub_slug}" if ok_hub else ""),
                 "evidence_id": hub_slug, "evidence_at": _iso_norm(hub_row.get("updated_at") or "") if ok_hub else "",
                 "detail": {"slug": hub_slug, "cabinet_slug": slug, "matched_by": matched_by,
                            "note": "" if ok_hub else ("허브 미등록" if slug else "캐비넷 상품 아님")}})

    # ⑥ SNS 게시 — sns_logs(플랫폼별 최신 1건). posted + posted_url 이면 O, skipped·failed·blocked 는 사유와 함께 X
    #   2026-12-26 IR — 쇼핑 2채널 완료 기준: Threads 게시 성공 AND Instagram 릴스 게시 성공 둘 다일 때만 O.
    #   한쪽만 올라갔으면 두 행 모두 X + 'threads OK / instagram 미게시(사유)' — 허위 완료(관제실·노션 O) 차단.
    by_plat = {}
    for s in (sns_rows or []):
        p = str(s.get("platform") or "").strip().lower() or "other"
        if p not in ("threads", "instagram"):
            continue        # 2026-12-26 SNSLOG: SNS 게시 완료 기준은 Threads·Instagram 두 곳뿐 — 유튜브 고정댓글(pinned_comment) 행은 ④ 고정댓글 단계가 따로 세므로 뺀다
        if p not in by_plat:
            by_plat[p] = s      # rows 는 created_at desc 정렬 → 플랫폼별 최신 1건
    if not by_plat:
        recs.append({"stage": "sns", "platform": "", "ok": False, "evidence_url": "", "evidence_id": "",
                     "evidence_at": "", "detail": {"note": "SNS 게시 기록 없음"}})

    def _sns_state(row):
        """sns_logs 1행 → 판정 재료. ok = status posted 이고 posted_url 이 있을 때만."""
        if not row:
            return {"ok": False, "reason": "기록 없음", "url": "", "id": "", "at": "",
                    "status": "", "decision": "", "topic": "", "issues": []}
        ev = _ev_dict(row.get("evidence"))
        status = str(row.get("status") or "")
        url = str(row.get("posted_url") or "")
        post = ev.get("post") if isinstance(ev.get("post"), dict) else {}
        review = ev.get("review") if isinstance(ev.get("review"), dict) else {}
        ok_p = status == "posted" and bool(url)
        reason = "" if ok_p else (str(ev.get("decision") or "") or status or "미게시")
        return {"ok": ok_p, "reason": str(reason)[:120], "url": url, "id": str(row.get("id") or ""),
                "at": _iso_norm(post.get("at") or row.get("created_at") or ""),
                "status": status, "decision": str(ev.get("decision") or ""),
                "topic": str(row.get("topic") or "")[:120],
                "issues": [str(x)[:120] for x in (review.get("issues") or [])][:3]}

    shopping_sns = bool(by_plat) and str(channel or "") in ("comma", "commafinds")
    if shopping_sns:
        # 쇼핑 2채널 — threads·instagram 두 행을 항상 한 쌍으로 만들고 ok 는 '둘 다 성공' 만 True
        pair = {"threads": _sns_state(by_plat.get("threads")),
                "instagram": _sns_state(by_plat.get("instagram"))}
        both = pair["threads"]["ok"] and pair["instagram"]["ok"]
        note = "" if both else (
            "threads " + ("OK" if pair["threads"]["ok"] else "미게시(" + pair["threads"]["reason"] + ")")
            + " / instagram " + ("OK" if pair["instagram"]["ok"] else "미게시(" + pair["instagram"]["reason"] + ")"))
        for p in ("threads", "instagram"):
            cur = pair[p]
            recs.append({"stage": "sns", "platform": p, "ok": both,
                         "evidence_url": cur["url"] if both else "",
                         "evidence_id": cur["id"],
                         "evidence_at": cur["at"] if both else "",
                         "detail": {"status": cur["status"], "decision": cur["decision"],
                                    "topic": cur["topic"], "issues": cur["issues"],
                                    "platforms": {"threads": pair["threads"]["ok"],
                                                  "instagram": pair["instagram"]["ok"]},
                                    "error": "" if both else note[:200],
                                    "note": ("" if both else note[:200])}})
    for p, s in by_plat.items():
        if shopping_sns and p in ("threads", "instagram"):
            continue        # 위에서 한 쌍으로 처리
        cur = _sns_state(s)
        recs.append({"stage": "sns", "platform": p, "ok": cur["ok"], "evidence_url": cur["url"] if cur["ok"] else "",
                     "evidence_id": cur["id"],
                     "evidence_at": cur["at"] if cur["ok"] else "",
                     "detail": {"status": cur["status"], "decision": cur["decision"],
                                "topic": cur["topic"], "issues": cur["issues"],
                                "note": cur["reason"]}})
    out = []
    for rec in recs:
        d = dict(rec)
        d.update(base)
        out.append(d)
    return out


def _ts_or_none(value) -> str | None:
    """timestamptz 로 읽을 수 있는 시각 문자열만 남긴다 — 잘못된 시각 1건이 일괄 upsert 1쿼리 전체를 실패시키지 않게."""
    s = _iso_norm(value)
    if not s:
        return None
    try:
        datetime.fromisoformat(s)
        return s
    except ValueError:
        return None


UPSERT_COLUMNS = (
    "mp4_review_id text, channel text, title text, video_id text, video_url text, stage text, platform text, "
    "ok boolean, evidence_url text, evidence_id text, evidence_at timestamptz, detail jsonb"
)


def _stage_row(rid: str, row: dict, rec: dict) -> dict:
    """stage_records 기록 1건 + mp4_reviews 행 → pipeline_tracking 1행(dict · jsonb_to_recordset 입력)."""
    return {
        "mp4_review_id": str(rid or "").strip(),
        "channel": str(row.get("channel") or ""),
        "title": str(row.get("title") or "")[:200],
        "video_id": str(row.get("upload_video_id") or ""),
        "video_url": str(row.get("upload_url") or "")[:500],
        "stage": str(rec.get("stage") or ""),
        "platform": str(rec.get("platform") or ""),
        "ok": bool(rec.get("ok")),
        "evidence_url": str(rec.get("evidence_url") or "")[:500],
        "evidence_id": str(rec.get("evidence_id") or "")[:200],
        "evidence_at": _ts_or_none(rec.get("evidence_at") or ""),
        "detail": rec.get("detail") if isinstance(rec.get("detail"), dict) else {},
    }


def _upsert_records(db, records: list) -> int:
    """pipeline_tracking 일괄 upsert — 기록 N건을 jsonb_to_recordset 1쿼리로.
    2026-12-25 PTR v1.0(HTTP 429 긴급 소패치): 건당 1쿼리 upsert(140건 = 140요청 → Supabase Management API
    120요청/분 초과)를 1쿼리로 모은다. (mp4_review_id, stage, platform) 이 겹치면 값이 실제로 바뀐 행만 갱신한다
    (값이 같으면 updated_at 유지). 돌려주는 값 = 실제로 insert·update 된 행 수(값이 그대로면 0).
    같은 키가 두 번 오면 마지막 것만 남긴다(예전에는 두 번째 upsert 가 첫 행을 덮어쓴 것과 같다)."""
    by_key = {}
    for r in (records or []):
        if not isinstance(r, dict):
            continue
        rid = str(r.get("mp4_review_id") or "").strip()
        stage = str(r.get("stage") or "")
        if not rid or stage not in STAGE_LABEL:
            continue
        by_key[(rid, stage, str(r.get("platform") or ""))] = r
    if not by_key:
        return 0
    # 2026-12-25 SHP — 같은 문장(CTE)에서 스테일 'SNS 빈 플랫폼' 안내 행(platform='')도 정리한다:
    #   sns_logs 가 생기기 전에 만든 안내 행은 키(platform='')가 달라 플랫폼 행(threads) upsert 로 덮이지 않아
    #   영원히 남았다(7cf5992e 실측 1행 · 쿼리 수 증가 0). x 에 플랫폼 있는 sns 레코드가 있으면 그 리뷰의 빈 플랫폼 행을 지운다.
    sql = (
        "with x as (select * from jsonb_to_recordset(" + _jsonb(list(by_key.values())) + ") as j(" + UPSERT_COLUMNS + ")), "
        "ups as (insert into public.pipeline_tracking (mp4_review_id, channel, title, video_id, video_url, stage, platform, ok, "
        "evidence_url, evidence_id, evidence_at, detail) "
        "select x.mp4_review_id::uuid, x.channel, x.title, x.video_id, x.video_url, x.stage, x.platform, x.ok, "
        "x.evidence_url, x.evidence_id, x.evidence_at, coalesce(x.detail, '{}'::jsonb) "
        "from x "
        "on conflict (mp4_review_id, stage, platform) do update set channel = excluded.channel, title = excluded.title, "
        "video_id = excluded.video_id, video_url = excluded.video_url, ok = excluded.ok, "
        "evidence_url = excluded.evidence_url, evidence_id = excluded.evidence_id, evidence_at = excluded.evidence_at, "
        "detail = excluded.detail, updated_at = now() "
        # 2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 1): 값이 실제로 바뀐 행만 갱신한다 —
        # 매 tick 전 행을 덮어써 updated_at 을 밀면 '노션에 반영할 변경'을 가려낼 수 없다.
        "where public.pipeline_tracking.ok is distinct from excluded.ok "
        "or public.pipeline_tracking.channel is distinct from excluded.channel "
        "or public.pipeline_tracking.title is distinct from excluded.title "
        "or public.pipeline_tracking.video_id is distinct from excluded.video_id "
        "or public.pipeline_tracking.video_url is distinct from excluded.video_url "
        "or public.pipeline_tracking.evidence_url is distinct from excluded.evidence_url "
        "or public.pipeline_tracking.evidence_id is distinct from excluded.evidence_id "
        "or public.pipeline_tracking.evidence_at is distinct from excluded.evidence_at "
        "or public.pipeline_tracking.detail is distinct from excluded.detail "
        "returning id::text as id), "
        "del as (delete from public.pipeline_tracking t where t.stage = 'sns' and coalesce(t.platform, '') = '' "
        "and exists (select 1 from x where x.stage = 'sns' and coalesce(x.platform, '') <> '' and x.mp4_review_id::uuid = t.mp4_review_id)) "
        "select id::text as id from ups"
    )
    return len(db.q(sql) or [])


def record_stage(db, review_id: str, stage: str, ok: bool, *, channel: str = "", title: str = "", video_id: str = "",
                 video_url: str = "", platform: str = "", evidence_url: str = "", evidence_id: str = "",
                 evidence_at: str = "", detail: dict | None = None) -> bool:
    """pipeline_tracking 1행 upsert — (mp4_review_id, stage, platform) 키. _upsert_records 1건 호출(같은 일괄 SQL).
    실패는 WARN 만(본 작업을 막지 않는다). 값이 그대로면 False."""
    rid = str(review_id or "").strip()
    if not rid or stage not in STAGE_LABEL:
        return False
    rec = {"mp4_review_id": rid, "channel": str(channel or ""), "title": str(title or "")[:200],
           "video_id": str(video_id or ""), "video_url": str(video_url or "")[:500], "stage": stage,
           "platform": str(platform or ""), "ok": bool(ok), "evidence_url": str(evidence_url or "")[:500],
           "evidence_id": str(evidence_id or "")[:200], "evidence_at": _ts_or_none(evidence_at),
           "detail": detail if isinstance(detail, dict) else {}}
    try:
        return _upsert_records(db, [rec]) > 0
    except Exception as error:  # noqa: BLE001
        log("WARN", f"완료 기록 저장 실패 {stage} {rid[:8]}: {type(error).__name__}: {str(error)[:140]}")
        return False


def reconcile(db, days: int = 14, limit: int = 60, now=None) -> dict:
    """최근 쇼핑 2채널 mp4_reviews + 실측 결과 행(commerce_products·sns_logs) → pipeline_tracking 일괄 upsert.
    2026-12-25 PTR v1.0(HTTP 429 긴급 소패치): 실측 자료 4종을 1쿼리로 읽고(읽기 1 — json_build_object 1행) →
    기록 전부를 jsonb_to_recordset 일괄 upsert 1쿼리로 저장한다(쓰기 1) = reconcile 2쿼리.
    (기존: 읽기 4 + 건당 upsert 140 = 144쿼리 → 98.6% 감소 · 값이 그대로인 행은 WHERE 가드가 건너뛴다.)
    반환: rows = 읽은 mp4_reviews 행 수 · records = 실제로 insert·update 된 행 수(기존과 같은 뜻) · attempted = 시도한 기록 수."""
    ev = _obj(db, "select json_build_object("
                  " 'reviews', coalesce((select json_agg(row_to_json(r)) from ("
                  "  select id::text as id, channel, title, coalesce(upload_status,'') as upload_status, "
                  "   coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url, "
                  "   uploaded_at::text as uploaded_at, coalesce(meta,'{}'::jsonb) as meta "
                  "  from public.mp4_reviews where channel in ('comma','commafinds') "
                  f"  and created_at > now() - interval '{int(days)} days' order by created_at desc limit {int(limit)}) r), '[]'::json), "
                  " 'hubs', coalesce((select json_agg(row_to_json(p) order by p.active desc, p.updated_at desc nulls last, p.slug) from ("
                  "  select slug, channel, active, coalesce(affiliate_url,'') as affiliate_url, updated_at::text as updated_at "
                  "  from public.commerce_products where channel in ('comma','commafinds')) p), '[]'::json), "
                  " 'sns', coalesce((select json_agg(row_to_json(s)) from ("
                  "  select id::text as id, platform, status, topic, posted_url, created_at::text as created_at, "
                  "   coalesce(evidence,'{}'::jsonb) as evidence from public.sns_logs "
                  f"  where created_at > now() - interval '{int(days)} days' order by created_at desc limit 300) s), '[]'::json)"
                  ") as rows")
    rows = ev.get("reviews") or []
    hub_map = {str(p.get("slug") or ""): p for p in (ev.get("hubs") or []) if isinstance(p, dict)}
    # 2026-12-25 PH: slug 가 다른 기존 허브 행은 같은 채널·같은 제휴 링크(정규화)로 교차 매칭한다.
    # 활성 행(active)이 먼저 오도록 json_agg(... order by p.active desc, p.updated_at desc nulls last, p.slug) 로 정렬하므로 setdefault = 활성 우선 · 같으면 최근 갱신 행.
    hub_url_map = {}
    for p in (ev.get("hubs") or []):
        if not isinstance(p, dict):
            continue
        ch, uk = str(p.get("channel") or ""), _url_key(p.get("affiliate_url") or "")
        if ch and uk:
            hub_url_map.setdefault(ch, {}).setdefault(uk, p)
    sns_map = {}
    for s in (ev.get("sns") or []):
        evd = _ev_dict(s.get("evidence"))
        for key in (str(evd.get("video_id") or ""), str(evd.get("mp4_review_id") or "")):
            if key:
                sns_map.setdefault(key, []).append(s)
    records = []
    for row in rows:
        vid = str(row.get("upload_video_id") or "")
        rid = str(row.get("id") or "")
        sns_rows = (sns_map.get(vid) or []) + [x for x in (sns_map.get(rid) or []) if x not in (sns_map.get(vid) or [])]
        for rec in stage_records(row, hub_map, sns_rows, now=now, hub_url_map=hub_url_map):
            records.append(_stage_row(rid, row, rec))
    changed = _upsert_records(db, records)
    return {"rows": len(rows), "records": changed, "attempted": len(records)}


def _notion_props(rec: dict, ch_label: str, stage_label: str, ok: bool) -> dict:
    def rt(text):
        s = str(text or "").strip()
        return {"rich_text": ([{"text": {"content": s[:1900]}}] if s else [])}

    detail = rec.get("detail") if isinstance(rec.get("detail"), dict) else {}
    note = str(detail.get("note") or detail.get("status") or detail.get("decision") or "")
    if not note and rec.get("stage") == "schedule_publish":
        # '예약 공개' O 는 '예약 설정 완료' 다 — 노션 대장만 보는 사람이 실제 공개로 오해하지 않게 비고에 적는다
        note = "예약 공개 설정" + (" · 공개 시각 경과" if detail.get("due_passed") else " · 공개 시각 전")
    plat_ko = {"threads": "스레드", "instagram": "인스타그램"}.get(str(rec.get("platform") or "").strip().lower(), "")
    stage_text = f"{stage_label}({plat_ko})" if plat_ko else stage_label   # 2026-12-26 IR — SNS 행은 플랫폼을 이름에 붙여 구분
    props = {
        "이름": {"title": [{"text": {"content": f"[{'O' if ok else 'X'}] {ch_label} · {stage_text} · {str(rec.get('title') or '')[:60]}"[:200]}}]},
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


def _mark_synced(db, marks: list) -> int:
    """노션 동기화가 성공한 행의 notion_page_id(새로 만든 행만)·notion_synced_at 을 1쿼리로 기록.
    2026-12-25 PTR v1.0: 건당 update(최대 25쿼리) → jsonb_to_recordset 일괄 update 1쿼리.
    2026-12-25 PTR v1.1(뮤즈 TASK-202 필수 보완 1): 새 행은 sync_notion 이 만든 직후 이 함수를 1건으로 불러 바로 표시한다
    (일괄로 미루면 표시 실패 시 다음 틱에 다시 POST 되어 노션 추적 표에 중복 행이 생긴다).
    page_id 가 빈 문자열(PATCH 로 갱신한 기존 행)이면 기존 notion_page_id 를 그대로 둔다."""
    valid = [{"id": str(m.get("id") or ""), "page_id": str(m.get("page_id") or "")} for m in (marks or [])
             if str(m.get("id") or "").strip()]
    if not valid:
        return 0
    sql = (
        "update public.pipeline_tracking t set "
        "notion_page_id = coalesce(nullif(x.page_id, ''), t.notion_page_id), notion_synced_at = now() "
        f"from jsonb_to_recordset({_jsonb(valid)}) as x(id text, page_id text) "
        "where t.id = x.id::uuid returning t.id::text as id"
    )
    return len(db.q(sql) or [])


def sync_notion(db, limit: int = SYNC_LIMIT) -> dict:
    """pipeline_tracking 변경분 → 노션 추적 DB(NOTION_TRACKING_DB_ID) 동기화.
    2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 1):
     · 대상 = 아직 노션 행이 없는 행 + 노션 동기화 뒤에 값이 바뀐 행(notion_synced_at < updated_at)
     · 새 행은 POST /pages(생성) → notion_page_id 저장 · 이미 만든 행은 PATCH /pages/{id}(X→O 같은 상태 변경 반영)
     · 오래된 것부터(updated_at asc) 최대 limit 행 · 동기화 때 updated_at 은 건드리지 않는다.
    2026-12-25 PTR v1.0(HTTP 429 긴급 소패치): 성공 행 표시(notion_page_id·notion_synced_at)를 건당 1쿼리 update 에서
    _mark_synced 일괄 update 1쿼리로 모은다.
    2026-12-25 PTR v1.1(뮤즈 TASK-202 필수 보완 1): 새 행(POST)만은 만든 직후 그 자리에서 표시한다 — 일괄로 미루면
    표시 쿼리가 실패하거나 워커가 루프 도중 죽었을 때 notion_page_id 가 빈 새 행이 다음 틱에 다시 POST 되어
    노션 추적 표에 중복 행이 생긴다(최대 25행). 새 행 표시가 1차에 실패하면 모아 두었다가 루프 끝 일괄 표시에서
    한 번 더 시도한다. 이미 노션 행이 있는 PATCH 행은 표시가 실패해도 다음 틱에 같은 페이지를 다시 PATCH 하므로
    멱등 — 루프 끝 _mark_synced 1쿼리로 모아 표시한다.
    DB 쿼리: 대상 조회 1 + 새 행 표시(새 행 수만큼 1쿼리) + 루프 끝 일괄 표시 1(필요할 때만) · 정상(변경 0)은 조회 1뿐."""
    db_id = str(os.environ.get(NOTION_ENV) or "").strip()
    if not db_id:
        return {"ok": False, "skipped": True, "reason": "NOTION_TRACKING_DB_ID 없음"}
    rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                     " select id::text as id, channel, title, stage, platform, ok, evidence_url, evidence_id, "
                     "  evidence_at::text as evidence_at, coalesce(detail,'{}'::jsonb) as detail, notion_page_id "
                     " from public.pipeline_tracking "
                     " where coalesce(notion_page_id,'') = '' or notion_synced_at is null or notion_synced_at < updated_at "
                     f" order by updated_at asc limit {int(limit)}) t")
    done, marked, marks = 0, 0, []
    for r in rows:
        try:
            stage = str(r.get("stage") or "")
            ok = bool(r.get("ok"))
            ch = str(r.get("channel") or "")
            props = _notion_props(r, CHANNEL_LABEL.get(ch, ch), STAGE_LABEL.get(stage, stage), ok)
            pid = str(r.get("notion_page_id") or "")
            if pid:      # 이미 만든 노션 행 → 상태 변경(X→O · 증거 갱신)을 PATCH 로 반영(표시는 루프 끝 1쿼리 — 다시 PATCH 해도 멱등)
                _notion_call("PATCH", "/pages/" + pid, {"properties": props})
                marks.append({"id": str(r["id"]), "page_id": ""})
                done += 1
            else:        # 새 행 → 노션 추적 표에 행 생성 → 만든 직후 그 자리에서 표시(중복 POST 방지)
                res = _notion_call("POST", "/pages", {"parent": {"database_id": db_id}, "properties": props})
                new_id = str((res or {}).get("id") or "")
                if new_id:
                    done += 1
                    try:
                        marked += _mark_synced(db, [{"id": str(r["id"]), "page_id": new_id}])
                    except Exception as error:  # noqa: BLE001 - 루프 끝 일괄 표시에서 한 번 더 시도한다
                        log("WARN", f"완료 기록 노션 새 행 표시 실패 {str(r.get('id') or '')[:8]} — 일괄 표시에서 재시도: {type(error).__name__}: {str(error)[:140]}")
                        marks.append({"id": str(r["id"]), "page_id": new_id})
        except Exception as error:  # noqa: BLE001 - 한 행 실패가 나머지 동기화를 막지 않는다
            log("WARN", f"완료 기록 노션 동기화 실패 {str(r.get('id') or '')[:8]}: {type(error).__name__}: {str(error)[:160]}")
    if marks:      # PATCH 행(멱등) + 1차 표시가 실패한 새 행 재시도 — 1쿼리 일괄 표시
        try:
            marked += _mark_synced(db, marks)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"완료 기록 노션 동기화 표시 실패 {len(marks)}행: {type(error).__name__}: {str(error)[:160]}")
    unmarked = max(0, done - marked)
    if unmarked:   # 노션 호출 성공과 표시가 어긋나면 조용히 넘기지 않는다 — 그 행은 다음 틱에 다시 대상이 된다
        log("WARN", f"완료 기록 노션 동기화 — 노션 성공 {done}행 · 표시 {marked}행 · 미표시 {unmarked}행(다음 틱 재시도)")
    return {"ok": True, "synced": done, "pending": len(rows), "marked": marked, "unmarked": unmarked}


def _notion_call(method: str, path: str, body=None):
    from mw_moa_trigger import _notion_call as call
    return call(method, path, body)


def tick(db, now: float | None = None) -> dict:
    """mw_routines.tick 에서 호출 — 180초에 한 번만 돈다(틱당 3~4쿼리: reconcile 2 + sync_notion 1~2 · 새 행 동기화 틱은 최대 29 · 실패는 WARN 만)."""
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
