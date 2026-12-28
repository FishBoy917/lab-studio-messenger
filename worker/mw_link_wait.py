# -*- coding: utf-8 -*-
"""mw_link_wait.py — 2026-12-28 CML: 내수(쉼표의자리) 제휴 링크 대기(link_waiting) · 루다 자동 호출 파이프라인

배경(대표님 2026-12-28 09:57·09:59): 쿠팡 파트너스 Open API 는 누적 판매 15만 원 전까지 열리지 않아
  내수(쉼표의자리) 는 업로드 시점에 추적 링크(link.coupang.com/…)가 없다(원본 쿠팡 URL). 원본 URL 로
  고정댓글·Threads·IG·자체 허브를 먼저 게시하면 수익 0 + 대가성 표시와 실제가 어긋난다.
  → 추적 링크가 없으면 홍보·허브를 link_waiting 으로 보류하고, 워커가 루다를 1회 호출(public.tasks +
    메신저 1줄), 루다가 meta.link 에 추적 링크를 넣으면 다음 tick(≈20초)에서 자동 해제돼 추적 링크로
    설명란·자체 허브·고정댓글·Threads·IG 가 1회만 게시된다(이중 작업 0).
  종료 스위치: .env `COMMA_REQUIRE_AFFILIATE_LINK=0`(false/off/no) — 쿠팡 API 개방 뒤 자동 발급이 되면 끈다.

연결: worker/mw_a1_followup.py (_run_approved 업로드 대기 분기 · tick_followup · _run_discards)
      worker/mw_upload.py (post_due_pinned_comments 게이트 · promo_followup · keep_upload_slot_done)
      worker/mw_meta_api.py (쇼핑 릴스 후보 게이트) · worker/mw_hub_register.py (자체 허브 등록)
"""
from __future__ import annotations

import json
import os
import urllib.parse
from datetime import datetime

from mw_core import KST, lit, log
from mw_upload import is_cabinet_affiliate, keep_upload_slot_done, promo_followup

COMMA_LINK_REQUIRE_ENV = "COMMA_REQUIRE_AFFILIATE_LINK"
COMMA_TRACK_PREFIX = "https://link.coupang.com/"
LINK_WAIT_STALE_MIN = 10          # releasing 점유가 이만큼 지나면 회수해 다시 처리
LINK_WAIT_NOTIFY_MAX = 5          # 루다 호출 메신저 재시도 상한
LINK_WAIT_DESC_MAX_TRIES = 3      # 설명란 링크 교체 재시도 상한(1분 간격)
YT_VIDEOS_ENDPOINT = "https://www.googleapis.com/youtube/v3/videos"


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def _rows(db, sql: str) -> list:
    """db.q 결과(list[dict] 또는 json_agg 한 행)를 행 목록으로 꺼낸다."""
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict) and "rows" in data[0] and set(data[0].keys()) <= {"rows"}:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return data if isinstance(data, list) else []


def comma_link_wait_enabled() -> bool:
    """내수 제휴 추적 링크 요구 스위치 — COMMA_REQUIRE_AFFILIATE_LINK (기본 ON · 0/false/off/no 면 OFF = 기존 동작)."""
    return str(os.environ.get(COMMA_LINK_REQUIRE_ENV, "") or "").strip().lower() not in ("0", "false", "no", "off")


def is_comma_tracking_link(link: str) -> bool:
    """내수(쉼표의자리) 제휴 추적 링크인가 — https://link.coupang.com/ 로 시작."""
    return str(link or "").strip().startswith(COMMA_TRACK_PREFIX)


def comma_link_wait_needed(row: dict) -> bool:
    """내수 제휴 링크 대기 대상인가 — channel=comma · 캐비넷 제휴 행 · 스위치 ON · meta.link 가 추적 링크 아님."""
    r = row if isinstance(row, dict) else {}
    if str(r.get("channel") or "").strip() != "comma":
        return False
    if not comma_link_wait_enabled():
        return False
    if not is_cabinet_affiliate(r):
        return False
    m = r.get("meta")
    link = str((m if isinstance(m, dict) else {}).get("link") or "").strip()
    return not is_comma_tracking_link(link)


def comma_link_wait_needed_for(db, rid: str, row: dict) -> bool:
    """판정용 — DB 행을 다시 읽어 최신 meta.link 로 판정한다(업로드 직전 자동 발급이 DB 에만 반영돼
    행 객체가 낡았을 때 추적 링크인데도 대기에 들어가 루다를 헛호출하는 것을 막는다 · 조회 실패 시 넘긴 행으로)."""
    fresh = None
    try:
        fresh = _comma_link_wait_row(db, str(rid or ""))
    except Exception:  # noqa: BLE001 — 조회 실패면 넘긴 행으로 판정
        fresh = None
    return comma_link_wait_needed(fresh if fresh else row)


def _link_wait_of(row: dict) -> dict:
    """행 meta.link_waiting 객체(없으면 {})."""
    m = (row or {}).get("meta") if isinstance(row, dict) else None
    lw = (m if isinstance(m, dict) else {}).get("link_waiting")
    return lw if isinstance(lw, dict) else {}


def _iso_dt(value):
    """ISO 시각 문자열 → KST aware datetime(빈 값·파싱 실패 → None)."""
    s = str(value or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except ValueError:
        return None


def link_wait_task_text(row: dict) -> tuple:
    """루다 호출 public.tasks 행 제목·설명(순수 함수 — 자체점검용)."""
    r = row if isinstance(row, dict) else {}
    meta = r.get("meta") if isinstance(r.get("meta"), dict) else {}
    cab = meta.get("cabinet") if isinstance(meta.get("cabinet"), dict) else {}
    detail = cab.get("detail") if isinstance(cab.get("detail"), dict) else {}
    title = str(r.get("title") or "").strip()
    rid = str(r.get("id") or "")
    vid = str(r.get("upload_video_id") or "")
    url = str(r.get("upload_url") or "") or ("https://www.youtube.com/shorts/" + vid if vid else "")
    link = str(meta.get("link") or "").strip()
    product = str(detail.get("topic") or cab.get("title") or meta.get("topic") or title).strip()[:120]
    publish_at = str(meta.get("publish_at") or "")
    task_title = ("[제휴 링크] 쉼표의자리 · " + title)[:180]
    lines = [
        "■ 내수(쉼표의자리) 제휴 링크 대기 — 루다 호출 (2026-12-28 자동)",
        f"- 영상: {title}",
        "- 채널: 쉼표의자리 (comma)",
        f"- 업로드 영상 ID: {vid}",
        f"- 업로드 링크: {url}",
    ]
    if publish_at:
        lines.append(f"- 공개 예약: {publish_at}")
    lines += [
        f"- 상품: {product}",
        f"- 원본 링크(추적 링크 아님): {link}",
        f"- mp4_review_id: {rid}",
        "",
        "■ 지금은 쿠팡 파트너스 추적 링크(https://link.coupang.com/…)가 없어 홍보를 보류 중입니다.",
        "  (고정댓글 · Threads · Instagram 릴스 · 자체 허브 등록 모두 대기 — 원본 링크로 먼저 게시하지 않음)",
        "■ 할 일: 쿠팡 파트너스 웹에서 이 상품의 추적 링크를 발급 → mp4_reviews.meta.link 에 저장해 주세요(위 행 id).",
        "  · 링크를 저장하면 다음 확인(약 20초)에서 자동 해제됩니다 — 설명란 링크 교체 · 자체 허브 등록 · 고정댓글 · Threads · IG 가 추적 링크로 1회 자동 게시됩니다.",
        "  · 허브 등록·댓글을 따로 두 번 하지 않습니다.",
    ]
    return task_title, "\n".join(lines)[:4000]


def link_wait_notify_text(row: dict) -> str:
    """사내 메신저 1줄 — 루다 호출 알림(메신저에 루다 명의로 남는다)."""
    r = row if isinstance(row, dict) else {}
    title = str(r.get("title") or "").strip()[:60]
    vid = str(r.get("upload_video_id") or "")
    return ("🔗 [제휴 링크 필요] 쉼표의자리 · " + title + " — 추적 링크가 없어 홍보(고정댓글·Threads·IG·허브)를 보류했습니다. "
            "쿠팡 파트너스에서 link.coupang.com 링크를 발급해 meta.link 에 넣어 주세요." + (f" (영상 {vid})" if vid else ""))[:3500]


def _comma_link_wait_row(db, rid: str):
    """mp4_reviews 1행(대기 처리용) — 없으면 None."""
    rows = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                          " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
                          "   coalesce(run_date::text,'') as run_date, coalesce(status,'') as status,"
                          "   coalesce(upload_status,'') as upload_status, coalesce(upload_video_id,'') as upload_video_id,"
                          "   coalesce(upload_url,'') as upload_url, coalesce(meta,'{}'::jsonb) as meta"
                          " from public.mp4_reviews where id = " + lit(str(rid or "")) + "::uuid limit 1) r")
    return rows[0] if rows else None


def ensure_comma_link_wait_call(db, rid: str) -> dict:
    """루다 호출(public.tasks 대기 행 + 사내 메신저 1줄)을 같은 영상에 1회만 만든다(중복 호출 0).
    meta.link_waiting.task_id / notify_ok 로 판정한다(이미 호출했으면 0건).
    반환 {'called': bool, 'task_id': str, 'notified': bool}."""
    rid = str(rid or "")
    if not rid:
        return {"called": False, "task_id": "", "notified": False}
    row = _comma_link_wait_row(db, rid)
    if not row:
        return {"called": False, "task_id": "", "notified": False}
    lw = _link_wait_of(row)
    if str(lw.get("status") or "") not in ("waiting", "releasing"):
        return {"called": False, "task_id": str(lw.get("task_id") or ""), "notified": bool(lw.get("notify_ok"))}
    now_iso = datetime.now(KST).isoformat(timespec="seconds")
    task_id = str(lw.get("task_id") or "")
    called = False
    if not task_id:
        # 2026-12-28 CML v1.1(뮤즈 TASK-364 필수 2) — insert 전에 같은 영상의 [제휴 링크] task 가 있는지 먼저 본다.
        #   task insert 뒤 task_id 기록 전에 끊겨도 다음 tick 이 두 번째 task 를 만들지 않는다(재사용).
        try:
            exist = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                              " select id::text as id from public.tasks"
                              " where title like '[제휴 링크]%' and description like " + lit("%- mp4_review_id: " + rid + "%")
                              + " order by created_at desc limit 1) t")
        except Exception as error:  # noqa: BLE001 — 조회 실패는 신규 생성으로 진행(누락보다 낫다)
            log("WARN", f"제휴 링크 대기 기존 task 조회 실패 {rid[:8]}: {str(error)[:120]}")
            exist = []
        if exist and str(exist[0].get("id") or ""):
            task_id = str(exist[0].get("id") or "")
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
                 + _jsonb({"task_id": task_id, "task_at": now_iso}) + ") where id = " + lit(rid) + "::uuid")
            log("INFO", f"제휴 링크 대기 — 기존 루다 호출 task 재사용 {rid[:8]} (#{task_id[:8]})")
        else:
            task_title, desc = link_wait_task_text(row)
            created_by = "(select representative_user_id from app_private.settings where singleton)"
            try:
                data = db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                            + lit(task_title) + ", " + lit(desc) + ", 'pending', '루다', " + created_by + ") returning id::text as id")
            except Exception as error:  # noqa: BLE001 — 다음 tick 에 다시 시도(호출 실패가 상태를 막지 않는다)
                log("WARN", f"제휴 링크 대기 루다 호출(task) 실패 {rid[:8]}: {str(error)[:140]}")
                data = []
            if isinstance(data, list) and data and isinstance(data[0], dict):
                task_id = str(data[0].get("id") or "")
                if task_id:
                    called = True
                    db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                         "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
                         + _jsonb({"task_id": task_id, "task_at": now_iso}) + ") where id = " + lit(rid) + "::uuid")
    notified = bool(lw.get("notify_ok"))
    tries = int(lw.get("notify_tries") or 0)
    if not notified and tries < LINK_WAIT_NOTIFY_MAX:
        sent = ""
        try:
            from mw_messages import insert_reply
            sent = str(insert_reply(db, "ruda", link_wait_notify_text(row), None) or "")
        except Exception as error:  # noqa: BLE001 — 알림 실패는 다음 tick 에 재시도
            log("WARN", f"제휴 링크 대기 알림 실패 {rid[:8]}: {str(error)[:120]}")
        notified = bool(sent)
        db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
             "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
             + _jsonb({"notify_ok": notified, "notified_at": (now_iso if notified else ""), "notify_tries": tries + 1})
             + ") where id = " + lit(rid) + "::uuid")
    return {"called": called, "task_id": task_id, "notified": notified}


def start_comma_link_wait(db, rid: str, upload: dict | None = None) -> dict:
    """업로드 완료 직후(내수 · 추적 링크 없음) — link_waiting 시작 1회.
    ① followup_state='link_waiting' · meta.link_waiting={status:'waiting', at, link(원본)}
    ② mp4-wait-<rid8> 슬롯을 '제작 완료'(mp4_done)로 유지(promo_followup 의 같은 처리) — 홍보 슬롯은 해제 뒤 만든다
    ③ 루다 호출 1회(public.tasks + 메신저 1줄)
    반환 {'ok': True, 'task_id': ..., 'at': ...}."""
    rid = str(rid or "")
    up = upload if isinstance(upload, dict) else {}
    now = datetime.now(KST)
    now_iso = now.isoformat(timespec="seconds")
    try:
        row0 = _comma_link_wait_row(db, rid)
    except Exception as error:  # noqa: BLE001 — 조회 실패가 대기 시작을 막지 않는다
        log("WARN", f"제휴 링크 대기 행 조회 실패 {rid[:8]}: {str(error)[:140]}")
        row0 = None
    meta0 = (row0 or {}).get("meta") if isinstance((row0 or {}).get("meta"), dict) else {}
    link = str(meta0.get("link") or "").strip()
    wait = {"status": "waiting", "at": now_iso, "link": link[:300],
            "reason": "제휴 추적 링크 없음(원본 링크) — 홍보·자체 허브 보류"}
    wrote = False
    err_text = ""
    try:
        res = db.q("update public.mp4_reviews set followup_state = 'link_waiting', updated_at = now(), "
                   "meta = coalesce(meta, '{}'::jsonb) || jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
                   + _jsonb(wait) + ") where id = " + lit(rid) + "::uuid and coalesce(followup_state,'') <> 'link_waiting' "
                   "returning id::text as id")
        wrote = isinstance(res, list) and bool(res)
    except Exception as error:  # noqa: BLE001
        err_text = type(error).__name__ + ": " + str(error)[:120]
        log("WARN", f"제휴 링크 대기 상태 기록 실패 {rid[:8]}: {err_text}")
    if not wrote:
        # 2026-12-28 CML v1.1(뮤즈 TASK-364 필수 1) — 기록 실패를 성공으로 반환하지 않는다.
        #   이미 link_waiting(멱등 재호출)이면 계속 진행, 아니면 ok False 로 돌려 다음 tick 복구 스캔이 다시 시작하게 한다.
        row_now = None
        try:
            row_now = _comma_link_wait_row(db, rid)
        except Exception:  # noqa: BLE001
            row_now = None
        if not (row_now and str(_link_wait_of(row_now).get("status") or "") in ("waiting", "releasing")):
            return {"ok": False, "error": err_text or "state_not_written", "task_id": "", "at": now_iso}
        row0 = row0 or row_now
    try:  # ② #week 제작 완료 슬롯 유지(홍보 슬롯·dyn-promo 는 해제 뒤 promo_followup 이 만든다)
        if str(up.get("mode") or "") == "uploaded" and row0:
            keep_upload_slot_done(db, rid, row0, up, now)
        else:
            db.q("update public.schedule_plan set enabled = false, updated_at = now() "
                 "where slot_key = " + lit("mp4-wait-" + rid[:8]) + " and enabled")
    except Exception as error:  # noqa: BLE001 — 슬롯 기록 실패가 대기·호출을 막지 않는다
        log("WARN", f"제휴 링크 대기 슬롯 유지 실패 {rid[:8]}: {str(error)[:140]}")
    try:  # ③ 루다 호출 1회(중복 0)
        call = ensure_comma_link_wait_call(db, rid)
    except Exception as error:  # noqa: BLE001 — 호출 실패는 다음 tick 이 보장한다
        log("WARN", f"제휴 링크 대기 루다 호출 실패 {rid[:8]}: {str(error)[:140]}")
        call = {"called": False, "task_id": "", "notified": False}
    log("INFO", f"내수 제휴 링크 대기 시작 {rid[:8]} — 원본 링크뿐이라 홍보·허브 보류 · 루다 호출 task #{str(call.get('task_id') or '')[:8]}"
                f" · 메신저 {'OK' if call.get('notified') else '대기'}")
    return {"ok": True, "task_id": str(call.get("task_id") or ""), "at": now_iso}


def _yt_api_json(method: str, url: str, token: str, body=None, timeout: int = 30) -> tuple:
    """YouTube Data API JSON 호출 — (HTTP status, 응답 dict). HTTPError 도 dict 로 돌려준다."""
    import urllib.error
    import urllib.request
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json; charset=UTF-8",
        "User-Agent": "lab-studio-comma-link-wait/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        return error.code, {"error": error.read().decode("utf-8", "replace")[:400]}


def update_description_link(row: dict, old_link: str, new_link: str, token: str = "") -> dict:
    """업로드된 영상 설명란의 원본 링크를 제휴 추적 링크로 교체한다(videos.update part=snippet).
    · 이미 추적 링크가 있으면 변경 0 · 원본 링크가 설명란에 없으면 변경 0(수동 편집 보호)
    · 실패는 {'ok': False, 'error'} — 예외를 던지지 않는다."""
    r = row if isinstance(row, dict) else {}
    ch = str(r.get("channel") or "").strip()
    vid = str(r.get("upload_video_id") or "").strip()
    old = str(old_link or "").strip()
    new = str(new_link or "").strip()
    if not vid:
        return {"ok": False, "changed": False, "error": "video_id 없음"}
    if not is_comma_tracking_link(new):
        return {"ok": False, "changed": False, "error": "추적 링크 아님"}
    try:
        if not token:
            from mw_youtube_oauth import account_for_channel, get_access_token
            token = get_access_token(account_for_channel(ch), channel=ch)
        status, data = _yt_api_json("GET", YT_VIDEOS_ENDPOINT + "?part=snippet&id=" + urllib.parse.quote(vid), token)
        if status != 200:
            return {"ok": False, "changed": False, "error": ("GET " + str(status) + " " + str(data.get("error") or ""))[:200]}
        items = data.get("items") or []
        sn = (items[0].get("snippet") or {}) if items and isinstance(items[0], dict) else {}
        desc = str(sn.get("description") or "")
        if new in desc:
            return {"ok": True, "changed": False, "note": "이미 추적 링크 포함"}
        if not old or old not in desc:
            return {"ok": True, "changed": False, "note": "설명란에 원본 링크 없음 — 변경 안 함"}
        newdesc = desc.replace(old, new)
        body = {"id": vid, "snippet": {"title": sn.get("title") or "", "description": newdesc,
                                       "tags": sn.get("tags") or [], "categoryId": sn.get("categoryId") or ""}}
        for key in ("defaultLanguage", "defaultAudioLanguage"):
            if sn.get(key):
                body["snippet"][key] = sn[key]
        status2, res2 = _yt_api_json("PUT", YT_VIDEOS_ENDPOINT + "?part=snippet", token, body)
        if status2 != 200:
            return {"ok": False, "changed": False, "error": ("PUT " + str(status2) + " " + str(res2.get("error") or ""))[:200]}
        back = str(((res2.get("snippet") or {}).get("description")) or "")
        if new not in back:
            return {"ok": False, "changed": False, "error": "PUT 응답에 추적 링크 없음"}
        return {"ok": True, "changed": True, "note": "설명란 링크 교체"}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "changed": False, "error": (type(error).__name__ + ": " + str(error))[:200]}


def release_comma_link_wait(db, row: dict, now_iso: str, reason: str = "tracking_link") -> dict:
    """대기 해제 1회 — 설명란 링크 교체(추적 링크일 때) → 자체 허브 등록 → 홍보 후속 → released.
    호출부(tick_comma_link_wait)가 waiting/releasing→releasing 조건부 점유를 먼저 잡는다(이중 해제 0)."""
    rid = str(row.get("id") or "")
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    lw = _link_wait_of(row)
    link = str(meta.get("link") or "").strip()
    upload = {"ok": True, "mode": "uploaded", "video_id": str(row.get("upload_video_id") or ""),
              "url": str(row.get("upload_url") or ""), "publish_at": str(meta.get("publish_at") or ""),
              "publish_at_utc": str(meta.get("publish_at_utc") or "")}
    desc_res = {"ok": True, "changed": False, "note": "설명란 교체 생략"}
    if reason == "tracking_link":
        desc_res = update_description_link(row, str(lw.get("link") or ""), link)
    hub = {"ok": False, "slug": ""}
    try:
        from mw_hub_register import register_hub_product
        hub = register_hub_product(db, row, upload)
    except Exception as error:  # noqa: BLE001 - 허브 등록 실패가 해제를 막지 않는다
        log("WARN", f"제휴 링크 대기 해제 — 자체 허브 등록 건너뜀 {rid[:8]}: {type(error).__name__}: {str(error)[:120]}")
    promo = {}
    try:  # 재시도 중복 방지 — 같은 mp4_review_id 의 [홍보 후속] task 가 이미 있으면 재사용(Threads 중복 게시 0)
        exist = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                          " select id::text as id from public.tasks"
                          " where title like '[홍보 후속]%' and description like " + lit("%- mp4_review_id: " + rid + "%")
                          + " order by created_at desc limit 1) t")
        if exist:
            promo = {"task_id": str(exist[0].get("id") or ""), "slot_key": "", "run_date": ""}
    except Exception:  # noqa: BLE001 — 조회 실패는 신규 생성으로 진행(누락보다 낫다)
        promo = {}
    if promo:
        log("INFO", f"제휴 링크 대기 해제 — 기존 홍보 task 재사용 {rid[:8]} (#{str(promo.get('task_id') or '')[:8]})")
    else:
        promo = promo_followup(db, row, upload)
    patch = {"status": "released", "released_at": now_iso, "released_by": reason, "claim_at": None,
             "release": {"hub_ok": bool(hub.get("ok")), "hub_slug": str(hub.get("slug") or ""),
                         "promo_task_id": str(promo.get("task_id") or ""), "dyn_promo_slot": str(promo.get("slot_key") or ""),
                         "desc_link_ok": bool(desc_res.get("ok")), "desc_link_changed": bool(desc_res.get("changed")),
                         "desc_link_error": str(desc_res.get("error") or "")[:200], "desc_tries": 0}}
    meta_sql = ("meta = coalesce(meta, '{}'::jsonb) || jsonb_build_object('link_waiting', "
                "coalesce(meta->'link_waiting', '{}'::jsonb) || " + _jsonb(patch) + ")")
    if hub.get("slug"):
        meta_sql += " || " + _jsonb({"hub": {"slug": hub.get("slug") or "", "ok": bool(hub.get("ok"))}})
    db.q(
        "update public.mp4_reviews set promo_task_id = " + (lit(promo["task_id"]) + "::uuid" if promo.get("task_id") else "null")
        + ", promoted_at = now(), followup_state = 'promo_done', updated_at = now(), " + meta_sql
        + " where id = " + lit(rid) + "::uuid"
    )
    log("INFO", f"내수 제휴 링크 대기 해제 {rid[:8]} — {reason} · 허브 "
                + ("OK " + str(hub.get("slug") or "") if hub.get("ok") else "미등록")
                + f" · 홍보 task #{str(promo.get('task_id') or '')[:8]} · 설명란 "
                + ("교체" if desc_res.get("changed") else ("OK" if desc_res.get("ok") else "실패")))
    return {"ok": True, "hub": hub, "promo": promo, "desc": desc_res}


def tick_comma_link_wait(db, now=None) -> int:
    """P2 후속 tick — 내수 제휴 링크 대기(link_waiting) 행 점검(tick_followup 이 ≈20초마다 호출).
    · waiting + 아직 추적 링크 없음(스위치 ON) → 루다 호출 1회 보장(같은 영상 중복 호출 0)
    · waiting + meta.link 가 https://link.coupang.com/… (또는 종료 스위치 OFF) → 자동 해제 1회
    · released 이면서 설명란 교체가 실패한 행 → 1분 간격 최대 3회 재시도
    반환: 이번 tick 에 해제한 건수."""
    now0 = now or datetime.now(KST)
    if now0.tzinfo is None:
        now0 = now0.replace(tzinfo=KST)
    now0 = now0.astimezone(KST)
    now_iso = now0.isoformat(timespec="seconds")
    rows = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                          " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
                          "   coalesce(run_date::text,'') as run_date, coalesce(upload_status,'') as upload_status,"
                          "   coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url,"
                          "   coalesce(meta,'{}'::jsonb) as meta"
                          " from public.mp4_reviews"
                          " where status = 'approved' and upload_status = 'uploaded'"
                          "   and coalesce(followup_state,'') = 'link_waiting'"
                          "   and coalesce(meta->'link_waiting'->>'status','') in ('waiting', 'releasing')"
                          " order by updated_at limit 5) r")
    done = 0
    for row in rows or []:
        rid = str(row.get("id") or "")
        lw = _link_wait_of(row)
        status = str(lw.get("status") or "")
        if status == "releasing":
            claim_at = _iso_dt(lw.get("claim_at"))
            if claim_at is None or (now0 - claim_at).total_seconds() < LINK_WAIT_STALE_MIN * 60:
                continue        # 점유 중(또는 방금 전) — 다음 tick 에 다시 본다
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        link = str(meta.get("link") or "").strip()
        ready = is_comma_tracking_link(link)
        if not ready and comma_link_wait_enabled():
            if not str(lw.get("task_id") or "") or not bool(lw.get("notify_ok")):
                ensure_comma_link_wait_call(db, rid)
            continue
        # 2026-12-28 CML v1.1(뮤즈 TASK-364 필수 2) — 점유 자체를 원자화: waiting 이거나, releasing 이면서
        #   claim_at 이 10분을 넘긴 행만 잡는다(동시 tick 이 같은 행을 두 번 해제하지 않는다).
        claimed = db.q(
            "update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
            "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
            + _jsonb({"status": "releasing", "claim_at": now_iso})
            + ") where id = " + lit(rid) + "::uuid and status = 'approved' "
            "and coalesce(followup_state,'') = 'link_waiting' "
            "and (coalesce(meta->'link_waiting'->>'status','') = 'waiting' "
            "     or (coalesce(meta->'link_waiting'->>'status','') = 'releasing' "
            "         and coalesce(meta->'link_waiting'->>'claim_at','') <> '' "
            "         and (meta->'link_waiting'->>'claim_at')::timestamptz < now() - interval '10 minutes')) "
            "returning id::text as id"
        )
        if not isinstance(claimed, list) or not claimed:
            continue
        try:
            release_comma_link_wait(db, row, now_iso, ("tracking_link" if ready else "switch_off"))
            done += 1
        except Exception as error:  # noqa: BLE001 — 다음 tick 에 다시 시도(점유 해제)
            log("WARN", f"제휴 링크 대기 해제 실패 {rid[:8]}: {type(error).__name__}: {str(error)[:160]}")
            try:
                db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                     "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
                     + _jsonb({"status": "waiting", "claim_at": None}) + ") where id = " + lit(rid) + "::uuid "
                     "and coalesce(meta->'link_waiting'->>'status','') = 'releasing'")
            except Exception:  # noqa: BLE001
                pass
    # 2026-12-28 CML v1.1(뮤즈 TASK-364 필수 1) — 복구 스캔: 업로드 완료인데 link_waiting 시작을 못 탄 행
    #   (시작 기록 실패 · 업로드 직후 크래시)을 다시 보고 대기를 시작한다. 아니면 원본 URL 로 게시되거나 영영 정체한다.
    recover_rows = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                             " select id::text as id, channel, coalesce(title,'') as title, coalesce(slot_key,'') as slot_key,"
                             "   coalesce(run_date::text,'') as run_date, coalesce(upload_status,'') as upload_status,"
                             "   coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url,"
                             "   coalesce(meta,'{}'::jsonb) as meta"
                             " from public.mp4_reviews"
                             " where channel = 'comma' and status = 'approved' and upload_status = 'uploaded'"
                             "   and coalesce(followup_state,'') in ('', 'uploading')"
                             "   and coalesce(meta->>'link','') not like 'https://link.coupang.com/%'"
                             " order by updated_at limit 3) r")
    for row in recover_rows or []:
        if not comma_link_wait_needed(row):
            continue
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        up = {"mode": "uploaded", "video_id": str(row.get("upload_video_id") or ""),
              "url": str(row.get("upload_url") or ""), "publish_at": str(meta.get("publish_at") or "")}
        try:
            res = start_comma_link_wait(db, rid, up)
            log("WARN" if res.get("ok") else "INFO",
                f"내수 제휴 링크 대기 복구 스캔 {rid[:8]} — {'대기 재시작' if res.get('ok') else '기록 실패 · 다음 tick 재시도'}")
        except Exception as error:  # noqa: BLE001 — 복구 실패가 tick 을 막지 않는다
            log("WARN", f"내수 제휴 링크 대기 복구 실패 {rid[:8]}: {str(error)[:140]}")
    # 설명란 링크 교체 실패분 재시도(1분 간격 · 최대 3회) — 해제는 이미 끝난 행
    retry_rows = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                                " select id::text as id, channel, coalesce(title,'') as title, coalesce(upload_video_id,'') as upload_video_id,"
                                "   coalesce(meta,'{}'::jsonb) as meta"
                                " from public.mp4_reviews"
                                " where status = 'approved' and upload_status = 'uploaded'"
                                "   and coalesce(meta->'link_waiting'->>'status','') = 'released'"
                                "   and coalesce(meta->'link_waiting'->'release'->>'desc_link_ok','true') = 'false'"
                                "   and coalesce((meta->'link_waiting'->'release'->>'desc_tries')::int, 0) < " + str(LINK_WAIT_DESC_MAX_TRIES) +
                                "   and updated_at < now() - interval '1 minute'"
                                " order by updated_at limit 2) r")
    for row in retry_rows or []:
        rid = str(row.get("id") or "")
        lw = _link_wait_of(row)
        rel = lw.get("release") if isinstance(lw.get("release"), dict) else {}
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        link = str(meta.get("link") or "").strip()
        tries = int(rel.get("desc_tries") or 0)
        res = update_description_link(row, str(lw.get("link") or ""), link)
        upd = {"desc_link_ok": bool(res.get("ok")), "desc_link_changed": bool(res.get("changed")),
               "desc_link_error": str(res.get("error") or "")[:200], "desc_tries": tries + 1}
        db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
             "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
             "jsonb_build_object('release', coalesce(meta->'link_waiting'->'release', '{}'::jsonb) || "
             + _jsonb(upd) + ")) where id = " + lit(rid) + "::uuid")
        log("INFO" if res.get("ok") else "WARN",
            f"내수 제휴 링크 대기 — 설명란 링크 재시도 {rid[:8]} ({tries + 1}/{LINK_WAIT_DESC_MAX_TRIES}) "
            + ("OK" if res.get("ok") else str(res.get("error") or "")[:120]))
        if not res.get("ok") and tries + 1 >= LINK_WAIT_DESC_MAX_TRIES and not rel.get("desc_alerted"):
            sent = ""
            try:  # v1.1(뮤즈 권장) — 3회 소진 시 원본 링크가 남았다고 메신저 1줄
                from mw_messages import insert_reply
                sent = str(insert_reply(db, "ruda",
                                        "⚠️ [제휴 링크] 설명란 링크 교체 실패 — 쉼표의자리 · "
                                        + str(row.get("title") or "").strip()[:50]
                                        + " · 3회 재시도 뒤에도 원본 링크가 설명란에 남아 있습니다. 확인해 주세요.", None) or "")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"설명란 링크 교체 실패 알림 실패 {rid[:8]}: {str(error)[:120]}")
            if sent:
                db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                     "jsonb_build_object('link_waiting', coalesce(meta->'link_waiting', '{}'::jsonb) || "
                     "jsonb_build_object('release', coalesce(meta->'link_waiting'->'release', '{}'::jsonb) || "
                     + _jsonb({"desc_alerted": True}) + ")) where id = " + lit(rid) + "::uuid")
    return done
