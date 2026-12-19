# -*- coding: utf-8 -*-
"""mw_upload.py — P2 승인본 채널별 업로드(dry-run 기본) + 홍보 후속 트리거 (2026-12-18)

등대지기·벡터 '쇼핑 쇼츠'(meta.publish_track='shop23') 전용 — 2026-12-19 대표님 지시 #58085·#58097
  · 대표님 승인(mp4_reviews pending → approved) 게이트 그대로 → 승인 뒤 업로드 시
    publishAt = 매일 23:00 KST 의 가장 이른 빈 슬롯(하루 1편 · 이미 예약된 23:00 은 건너뜀, mw_publish.next_shop23_publish_at)
  · 대가성 고지: 설명란 첫 줄 문구 + 고정댓글(프로필 life.market ○○ 구역) — 12-17 3채널 맞춤 쇼핑 쇼츠 기획
  · 홍보 후속 task 는 SNS 게재 제외 규칙, W1 체크인 슬롯은 publish-2300-shop

흐름
  mp4_reviews.status='approved' → upload_precheck(승인·해시·중복) → build_upload_payload(채널별)
  → upload_review: LAB_UPLOAD_MODE 기본 'dry' → 실제 YouTube API 호출 없이 payload 검증만 하고
    가짜 video id(`dry-run-…`)를 돌려준다. 'live' 는 YouTube Data API v3 OAuth 리프레시 토큰 필요(서버에 아직 없음).
  → promo_followup: 홍보팀(모아) 후속 task + W1 `schedule_runs` done 체크인(쇼핑 채널 공개 시각과 짝인
    promo-1000(쉼표의자리 10:00) / promo-1600(쉼표 직구템 16:00))

공개 예약(2026-12-19 확정 시간표 · worker/mw_publish.py)
  · live 업로드: privacyStatus='private' + status.publishAt=<채널 다음 공개 시각 UTC> → 유튜브가 예약 시각에 자동 공개
  · LAB_UPLOAD_PRIVACY 가 public/unlisted 로 명시된 경우(테스트)는 기존 즉시 공개 유지

연결: worker/mw_a1_followup.py (20초 주기) · worker/mw_youtube.upload_precheck · worker/mw_publish.py
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime

from mw_core import KST, lit, log
from mw_publish import (SHOP23_PUBLISH_SLOT, SHOP23_TRACK, is_shop23, next_publish_at,
                        next_shop23_publish_at, promo_slot_for_channel, to_publish_at_utc)

# 채널별 업로드 메타 (채널 ID·해시태그 등은 6채널 기준 요약 — 정규 채널 설정 화면 값을 그대로 쓴다)
CHANNEL_UPLOAD_META = {
    "comma": {"name": "쉼표의자리", "shopping": True, "category_id": "26",
              "hashtags": ["#쉼표의자리", "#생활꿀템", "#자취꿀템", "#원룸살림"]},
    "commafinds": {"name": "쉼표 직구템", "shopping": True, "category_id": "26",
                   "hashtags": ["#쉼표직구템", "#알리직구", "#직구꿀템", "#가성비템"]},
    "vector": {"name": "벡터 라이더 랩", "shopping": False, "category_id": "27",
               "hashtags": ["#배달라이더", "#라이더정보", "#배달수수료", "#벡터라이더랩"]},
    "lighthouse": {"name": "등대지기", "shopping": False, "category_id": "27",
                   "hashtags": ["#등대지기", "#시니어정보", "#복지혜택", "#2026년"]},
    "gakkeum": {"name": "가끔,상추", "shopping": False, "category_id": "22",
                "hashtags": ["#가끔상추", "#수경재배", "#상추키우기", "#집에서키우기"]},
    "nyunkkambbak": {"name": "눈깜빡", "name_en": "Blink Lab", "language": "en", "english": True,
                     "shopping": False, "category_id": "24",
                     "hashtags": ["#opticalillusion", "#illusion", "#eyetest", "#visualtest", "#shorts"],
                     "tags": ["optical illusion", "optical illusions", "eye test", "brain teaser",
                              "visual test", "mind trick", "color illusion",
                              "checker shadow illusion", "shorts"]},
}


def _meta(channel: str) -> dict:
    return CHANNEL_UPLOAD_META.get(channel or "vector", CHANNEL_UPLOAD_META["vector"])


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


# ---------------------------------------------------------------- 등대·벡터 쇼핑 쇼츠(23:00 트랙) 도우미
SHOP23_DISCLOSURE = ("이 영상은 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로, "
                     "구매 발생 시 일정액의 수수료를 받습니다.")
SHOP23_ZONE = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩"}


def _shop23_reserved_publish(db, exclude_id: str = "") -> list[str]:
    """이미 예약된 shop23 publish_at 목록 — 하루 1편 순차 배정에 쓴다."""
    sql = ("select coalesce(meta->>'publish_at','') as publish_at from public.mp4_reviews "
           "where coalesce(meta->>'publish_track','') = " + lit(SHOP23_TRACK) + " "
           "and coalesce(upload_status,'') not in ('', 'failed') "
           "and coalesce(meta->>'publish_at','') <> ''")
    if exclude_id:
        sql += " and id::text <> " + lit(str(exclude_id))
    rows = db.q(sql)
    out: list[str] = []
    if isinstance(rows, list):
        for r in rows:
            val = str((r or {}).get("publish_at") or "").strip() if isinstance(r, dict) else ""
            if val:
                out.append(val)
    return out


def publish_target_at(db, row: dict):
    """업로드 시 예약 공개 시각(KST datetime) — shop23 은 매일 23:00 빈 슬롯 순차, 그 외는 채널 정규 시간표."""
    if is_shop23(row):
        return next_shop23_publish_at(reserved=_shop23_reserved_publish(db, str(row.get("id") or "")))
    return next_publish_at(str(row.get("channel") or ""))


# ---------------------------------------------------------------- 채널별 업로드 파라미터
def build_upload_payload(row: dict) -> dict:
    """mp4_reviews 행 → YouTube Data API videos.insert 요청 본문(snippet/status) 초안."""
    ch = row.get("channel") or "vector"
    meta = _meta(ch)
    english = bool(meta.get("english"))
    shop23 = is_shop23(row)
    title = str(row.get("title") or "").strip()[:100]
    link = str(((row.get("meta") or {}) or {}).get("link") or "").strip()
    hashtags = " ".join(meta["hashtags"])
    desc_lines = [title, "", ("A blink-and-miss optical illusion from Blink Lab." if english
                              else f"{meta['name']} 쇼츠")]
    if link:
        desc_lines.append((f"More: {link}" if english else f"참고: {link}"))
    if meta["shopping"] or shop23:
        desc_lines.append("상품 링크는 프로필(인포크 life.market)에 있어요.")
    if shop23:
        # 12-17 기획 — 대가성 고지 3중 중 '설명란 첫 줄'(공정위 지침: 제목/첫 부분 표시)
        desc_lines = [SHOP23_DISCLOSURE, ""] + desc_lines
    # 2026-12-19: 장면 사진 라이선스 표기(CC BY/BY-SA 등은 저작자·라이선스 명시) — meta.images[].credit
    credits: list[str] = []
    for item in ((row.get("meta") or {}) or {}).get("images") or []:
        credit = str((item or {}).get("credit") or "").strip()
        if credit and credit not in credits:
            credits.append(credit)
    if credits:
        desc_lines.append(("Image credits: " if english else "이미지 출처: ") + " / ".join(credits)[:600])
    desc_lines += ["", ("Narration and editing in this video were made with AI." if english
                        else "이 영상은 AI 음성·편집이 사용되었습니다."), hashtags]
    description = "\n".join(desc_lines)[:5000]
    lang = meta.get("language") or "ko"
    return {
        "snippet": {
            "title": title or meta["name"],
            "description": description,
            "tags": list(meta.get("tags") or meta["hashtags"]),
            "categoryId": meta["category_id"],
            "defaultLanguage": lang,
            "defaultAudioLanguage": lang,
        },
        "status": {
            "privacyStatus": "private",          # 2026-12-19 확정 시간표: private + publishAt 예약 공개(mw_publish)
            "madeForKids": False,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,      # AI 고지 ON (6채널 공통)
        },
    }


HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")


def validate_payload(payload: dict, english: bool = False) -> list[str]:
    errors = []
    snippet = payload.get("snippet") or {}
    title = str(snippet.get("title") or "")
    if not title.strip():
        errors.append("제목 없음")
    if len(title) > 100:
        errors.append("제목 100자 초과")
    if len(str(snippet.get("description") or "")) > 5000:
        errors.append("설명 5000자 초과")
    if len(",".join(snippet.get("tags") or [])) > 500:
        errors.append("태그 500자 초과")
    if not snippet.get("categoryId"):
        errors.append("categoryId 없음")
    if english:
        tags = snippet.get("tags") or []
        texts = [title, str(snippet.get("description") or "")]
        texts += [str(tag) for tag in tags] if isinstance(tags, (list, tuple)) else [str(tags)]
        if any(HANGUL_RE.search(text) for text in texts):
            errors.append("영어 전용 채널 메타데이터에 한글이 남아 있습니다")
    return errors


def build_pinned_comment(row: dict) -> str:
    """업로드 후 홍보팀이 고정댓글로 달 초안."""
    meta = _meta(row.get("channel"))
    title = str(row.get("title") or "").strip()
    link = str(((row.get("meta") or {}) or {}).get("link") or "").strip()
    if meta.get("english"):
        return (f"📌 {title}\nEvery illusion here can fool your eyes — did this one?\n"
                "Subscribe for a new illusion." + (f"\n{link}" if link else ""))
    if is_shop23(row):
        # 12-17 기획 대가성 고지 3중 중 '고정댓글' — 프로필 link(life.market) ○○ 구역 안내
        zone = SHOP23_ZONE.get(str(row.get("channel") or ""), meta["name"])
        tail = (f"영상 속 제품은 프로필 링크(life.market) {zone} 구역에 있어요. "
                "이 링크로 구매하시면 제가 수수료를 받습니다.")
    elif meta["shopping"]:
        tail = "상품 링크는 프로필 인포크(life.market)에 있어요. 광고·제휴 링크가 포함되어 있습니다."
    else:
        tail = "출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요."
    return f"📌 {title}\n{tail}" + (f"\n{link}" if link else "")


# ---------------------------------------------------------------- 업로드 (dry-run 기본)
def upload_review(db, row: dict) -> dict:
    """승인된 mp4_reviews 행을 채널에 업로드한다. 기본은 dry-run(실제 API 호출 없음)."""
    import mw_youtube
    review_id = str(row.get("id") or "")
    pre = mw_youtube.upload_precheck(db, review_id)
    if not pre.get("ok"):
        return {"ok": False, "reason": pre.get("reason") or "업로드 게이트 불통과"}
    english = bool(_meta(row.get("channel")).get("english"))
    payload = build_upload_payload(row)
    errors = validate_payload(payload, english=english)
    if errors:
        return {"ok": False, "reason": "업로드 파라미터 오류: " + "; ".join(errors)}

    mode = (os.environ.get("LAB_UPLOAD_MODE") or "dry").strip().lower()
    if mode == "live":
        pinned = build_pinned_comment(row)
        if HANGUL_RE.search(pinned):
            return {"ok": False, "reason": "고정댓글에 한글이 남아 있습니다"}
        # 2026-12-19: YouTube Data API v3 OAuth 실업로드 — 채널→계정 매핑·채널명 검증·videos.insert·썸네일·댓글
        from mw_youtube_oauth import (
            YouTubeOAuthError, account_for_channel, get_access_token, verify_channel,
            upload_video, set_thumbnail, insert_comment, missing_message,
        )
        channel = str(row.get("channel") or "")
        account = account_for_channel(channel)
        if not account:
            return {"ok": False, "reason": f"YouTube 계정 매핑 없음 — 채널 '{channel}'"}
        try:
            access = get_access_token(account, channel=channel)
        except YouTubeOAuthError as error:
            detail = str(error)
            if "없음" in detail:
                detail = missing_message(channel) + " · " + detail
            return {"ok": False, "reason": detail[:300]}
        ver = verify_channel(channel, access)
        if not ver.get("ok"):
            return {"ok": False, "reason": str(ver.get("reason") or "채널 확인 실패")[:300]}
        privacy = (os.environ.get("LAB_UPLOAD_PRIVACY") or "private").strip().lower()
        if privacy not in ("private", "unlisted", "public"):
            privacy = "private"
        payload["status"]["privacyStatus"] = privacy
        # 2026-12-19 확정 공개 시간표 — YouTube 예약 공개(publishAt). publishAt 을 쓰려면 privacyStatus 가
        # 반드시 'private' 여야 하고, 예약 시각은 미래(UTC ISO 8601)여야 한다. (public/unlisted 명시 테스트는 제외)
        scheduled_at = ""
        publish_at = ""
        if privacy == "private":
            nxt = publish_target_at(db, row)     # shop23 → 매일 23:00 빈 슬롯 순차(하루 1편) · 그 외 채널 정규 시간표
            if nxt:
                publish_at = to_publish_at_utc(nxt)
                payload["status"]["publishAt"] = publish_at
                scheduled_at = nxt.isoformat()
        mp4_path = str(row.get("file_path") or "")
        if not mp4_path or not os.path.exists(mp4_path):
            return {"ok": False, "reason": "업로드할 MP4 파일이 서버에 없음: " + mp4_path}
        try:
            video_id = upload_video(access, mp4_path, payload)
        except YouTubeOAuthError as error:
            return {"ok": False, "reason": "YouTube 업로드 실패 — " + str(error)[:260]}
        note_parts = []
        thumb_path = os.path.splitext(mp4_path)[0] + ".jpg"
        if os.path.exists(thumb_path):
            try:
                set_thumbnail(access, video_id, thumb_path)
            except Exception as error:  # noqa: BLE001 - 썸네일 실패는 업로드 결과를 유지
                note_parts.append("썸네일 실패: " + str(error)[:100])
                log("WARN", f"YouTube 썸네일 등록 실패 {video_id}: {str(error)[:120]}")
        comment_id = ""
        try:
            comment_id = insert_comment(access, video_id, pinned)
        except Exception as error:  # noqa: BLE001 - 댓글 실패도 업로드 결과는 유지
            note_parts.append("댓글 실패: " + str(error)[:100])
            log("WARN", f"YouTube 고정댓글 등록 실패 {video_id}: {str(error)[:120]}")
        url = f"https://www.youtube.com/shorts/{video_id}"
        log("INFO", f"업로드 live 완료 {review_id[:8]} · video={video_id} · privacy={privacy} · "
                    f"예약공개={scheduled_at or '-'} · 댓글={'등록' if comment_id else '실패'}")
        return {"ok": True, "mode": "uploaded", "video_id": video_id, "url": url, "payload": payload,
                "comment_id": comment_id, "account": account, "privacy": privacy,
                "publish_at": scheduled_at, "publish_at_utc": publish_at,
                "note": " | ".join(note_parts)[:300]}
    video_id = "dry-run-" + review_id[:8]
    nxt = publish_target_at(db, row)
    scheduled_at = nxt.isoformat() if nxt else ""
    log("INFO", f"업로드 dry-run 검증 완료 {review_id[:8]} · 예약공개(예정)={scheduled_at or '-'} · "
                f"{payload['snippet']['title'][:50]}")
    return {"ok": True, "mode": "dry_run", "video_id": video_id, "url": "", "payload": payload,
            "publish_at": scheduled_at}


# ---------------------------------------------------------------- 홍보팀 후속 + W1 체크인
def promo_followup(db, row: dict, upload: dict) -> dict:
    """업로드 완료 → 홍보팀(모아) 후속 task + 오늘의 promo 슬롯 schedule_runs done 체크인."""
    meta = _meta(row.get("channel"))
    review_id = str(row.get("id") or "")
    title = str(row.get("title") or "")
    video_id = str(upload.get("video_id") or "")
    link = str(((row.get("meta") or {}) or {}).get("link") or "")
    pin = build_pinned_comment(row)
    if is_shop23(row):
        # 12-17 기획 — 등대·벡터 맞춤 쇼핑 쇼츠는 트래픽 탭·SNS 게재 제외(유튜브 쇼츠 단독)
        rules = (
            "■ 채널: 등대·벡터 쇼핑 쇼츠(23:00 공개) 규칙\n"
            "- SNS 게재 제외(인스타·스레드·커뮤니티 게시 없음 · 트래픽 탭 별도 분리 없음)\n"
            "- 유튜브 고정댓글(대가성 문구 포함) + 프로필 링크(life.market)만\n"
            "- 대가성 고지 3중: 설명란 첫 줄·고정댓글(자동) · 화면 '광고' 배지(영상)\n"
        )
    elif meta["shopping"]:
        rules = (
            "■ 채널: 쇼핑 2곳 규칙\n"
            "- 인포크(life.market) 상품 등록·동기화 (scripts/sync_partner_counts.py)\n"
            "- @comma.seat 인스타 릴스·스레드 게시 (상품 실물 노출 필수)\n"
            "- 유튜브 고정댓글: 제휴 링크 + 출처\n"
        )
    else:
        rules = (
            "■ 채널: 정보성 4곳 규칙\n"
            "- 유튜브 고정댓글 게시: 출처·링크\n"
            "- 유튜브 커뮤니티 게시(커뮤니티 글쓰기 탭 사용 가능한 계정만)\n"
        )
    desc = "\n".join([
        "■ P2 승인 → 업로드 완료 자동 후속 (홍보팀)",
        f"- 채널: {meta['name']} ({row.get('channel') or ''})",
        f"- 제목: {title}",
        f"- 업로드 영상 ID: {video_id}" + (" (dry-run 검증)" if upload.get("mode") == "dry_run" else ""),
        f"- 업로드 링크: {upload.get('url') or '(dry-run — 실제 링크 없음)'}",
        f"- 공개 예약(publishAt): {upload.get('publish_at') or '(즉시 공개 또는 미정)'}",
        (f"- 고정댓글: 등록됨(comment id {upload.get('comment_id')}) — 유튜브 API는 '고정'이 안 돼 Studio에서 직접 상단 고정해 주세요"
         if upload.get("comment_id") else ""),
        f"- mp4_review_id: {review_id}",
        f"- W1 슬롯: {row.get('slot_key') or '-'} · {row.get('run_date') or '-'}",
        "",
        rules.strip(),
        "",
        "■ 고정댓글 초안",
        pin,
        ("\n■ 참고 링크: " + link) if link else "",
    ])[:4000]
    task_title = f"[홍보 후속] {meta['name']} · {title}"[:190]
    created_by = "(select representative_user_id from app_private.settings where singleton)"
    data = db.q(
        "insert into public.tasks (title, description, status, assignee, created_by) values ("
        + lit(task_title) + ", " + lit(desc) + ", 'pending', '모아', " + created_by + ") returning id::text as id"
    )
    task_id = str(data[0]["id"]) if isinstance(data, list) and data else ""

    # W1 schedule_runs done 체크인 — 2026-12-19 확정 시간표 연동:
    # 쇼핑 채널은 공개 시각과 짝인 홍보 슬롯(comma→promo-1000, commafinds→promo-1600),
    # 비쇼핑 채널은 기존 시각 규칙(10시 전 → promo-1000, 그 뒤 → promo-1600).
    now = datetime.now(KST)
    run_date = now.date().isoformat()
    if is_shop23(row):
        slot_key = SHOP23_PUBLISH_SLOT      # 23:00 하루 1편 공개 체크인
    else:
        slot_key = promo_slot_for_channel(row.get("channel")) or ("promo-1000" if now.hour < 10 else "promo-1600")
    note = (f"[홍보 후속 체크인] {meta['name']} · {title[:70]} → task #"
            + (task_id[:8] if task_id else "?"))
    ev = {"mp4_review_id": review_id, "promo_task_id": task_id, "upload_video_id": video_id,
          "channel": row.get("channel") or "", "upload_mode": upload.get("mode") or "",
          "publish_at": upload.get("publish_at") or "", "publish_at_utc": upload.get("publish_at_utc") or "",
          "publish_track": SHOP23_TRACK if is_shop23(row) else ""}
    db.q(
        "insert into public.schedule_runs (slot_key, run_date, attempt, status, started_at, finished_at, "
        "note, link_url, evidence, source, tries, updated_at) values ("
        + lit(slot_key) + ", " + lit(run_date) + "::date, 1, 'done', now(), now(), " + lit(note)
        + ", " + lit(str(upload.get("url") or "")) + ", " + _jsonb(ev) + ", 'cron', 1, now()) "
        "on conflict (slot_key, run_date, attempt) do update set "
        "status = 'done', finished_at = now(), updated_at = now(), "
        "note = case when public.schedule_runs.note = '' then excluded.note "
        "            else public.schedule_runs.note || ' | ' || excluded.note end, "
        "evidence = coalesce(public.schedule_runs.evidence, '{}'::jsonb) || excluded.evidence"
    )
    log("INFO", f"홍보 후속 task #{task_id[:8] if task_id else '?'} + W1 {slot_key} done 체크인 ({run_date})")
    return {"task_id": task_id, "slot_key": slot_key, "run_date": run_date}
