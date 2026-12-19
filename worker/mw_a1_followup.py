# -*- coding: utf-8 -*-
"""mw_a1_followup.py — P2 결재 후속 루프 (20초 주기 · mw_routines.tick 끝에서 호출, 2026-12-18)

① status='revision' · followup_state='' → 대표 코멘트를 읽어 재제작(같은 채널) → 마크 재검수
   → 통과하면 새 mp4_reviews 행(status pending · revision_round+1 · parent_id=원본) 생성
   → 원본 followup_state='revised'. 실패면 원본 followup_state='failed'.
② status='approved' · upload_status='' → upload_precheck → mw_upload.upload_review(dry-run 기본)
   → upload_status/upload_video_id/upload_url 기록 → promo_followup(홍보팀 task + W1 promo 슬롯 done 체크인)
   → followup_state='promo_done'.
③ hold · pending → 자동 동작 없음(대표 재결재 대기).

동시성: `update … where id=… and followup_state=''` (또는 upload_status='') 조건부 update 로 한 번만 집는다.
"""
from __future__ import annotations

import json

from mw_core import lit, log

MAX_REVISION_ROUND = 3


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


# ---------------------------------------------------------------- ① 수정 요청 → 재제작
def _run_revisions(db) -> int:
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, channel_name, title, coalesce(comment,'') as comment,
             revision_round, coalesce(slot_key,'') as slot_key, coalesce(run_date::text,'') as run_date,
             coalesce(meta,'{}'::jsonb) as meta
      from public.mp4_reviews
      where status = 'revision' and followup_state = ''
      order by updated_at limit 2
    ) r
    """)
    done = 0
    for row in rows:
        rid = row["id"]
        claimed = db.q(
            "update public.mp4_reviews set followup_state = 'revising', updated_at = now() "
            f"where id = {lit(rid)}::uuid and followup_state = '' returning id::text as id"
        )
        if not isinstance(claimed, list) or not claimed:
            continue
        done += 1
        try:
            if int(row.get("revision_round") or 0) >= MAX_REVISION_ROUND:
                db.q(
                    "update public.mp4_reviews set followup_state = 'failed', updated_at = now(), "
                    "meta = coalesce(meta, '{}'::jsonb) || '{\"followup_error\":\"revision_limit\"}'::jsonb "
                    f"where id = {lit(rid)}::uuid"
                )
                log("WARN", f"P2 수정 요청 {rid[:8]} — 최대 {MAX_REVISION_ROUND}회 재제작 도달, 수동 검토 필요")
                continue
            from mw_a1_producer import produce_video
            meta = row.get("meta") or {}
            comment = row.get("comment") or ""
            job = {
                "channel": row.get("channel"), "channel_name": row.get("channel_name"),
                "topic": meta.get("topic") or row.get("title") or "",
                "memo": meta.get("memo") or "", "link": meta.get("link") or "",
                "task_id": meta.get("task_id") or "", "slot_key": row.get("slot_key") or "",
                "run_date": row.get("run_date") or "", "source": "revision",
            }
            log("INFO", f"P2 수정 요청 {rid[:8]} → 재제작 시작 · 코멘트: {comment[:60]!r}")
            result = produce_video(
                db, job, revision_round=int(row.get("revision_round") or 0) + 1,
                parent_id=rid, revision_note=comment, comment=comment,
                bypass_meeting=True,     # 수정 재제작은 이미 통과한 소재 — 제작회의 재판정 생략(2026-12-19)
            )
            if result.get("ok"):
                db.q(
                    "update public.mp4_reviews set followup_state = 'revised', updated_at = now() "
                    f"where id = {lit(rid)}::uuid"
                )
                log("INFO", f"P2 수정 요청 {rid[:8]} → 새 pending #{str(result.get('review_id'))[:8]} 등록 완료")
            else:
                verdict = result.get("verdict") or {}
                err = {"followup_error": "mark_fail", "mark_summary": verdict.get("summary") or "",
                       "mark_model": verdict.get("model") or "", "new_video_url": result.get("video_url") or ""}
                db.q(
                    "update public.mp4_reviews set followup_state = 'failed', updated_at = now(), "
                    f"meta = coalesce(meta, '{{}}'::jsonb) || {_jsonb(err)} where id = {lit(rid)}::uuid"
                )
                log("WARN", f"P2 수정 요청 {rid[:8]} 재제작 → 마크 재검수 불합격: {str(verdict.get('summary') or '')[:120]}")
        except Exception as error:  # noqa: BLE001
            log("ERROR", f"P2 수정 재제작 실패 {rid[:8]}: {type(error).__name__}: {str(error)[:200]}")
            db.q(
                "update public.mp4_reviews set followup_state = 'failed', updated_at = now(), "
                f"meta = coalesce(meta, '{{}}'::jsonb) || {_jsonb({'followup_error': str(error)[:300]})} "
                f"where id = {lit(rid)}::uuid"
            )
    return done


# ---------------------------------------------------------------- ② 승인 → 업로드 → 홍보
def _run_approved(db) -> int:
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, channel_name, title, file_path, file_hash, slot_key,
             coalesce(run_date::text,'') as run_date, coalesce(meta,'{}'::jsonb) as meta
      from public.mp4_reviews
      where status = 'approved' and upload_status = ''
        and followup_state in ('', 'approved_ready')
      order by updated_at limit 2
    ) r
    """)
    done = 0
    for row in rows:
        rid = row["id"]
        claimed = db.q(
            "update public.mp4_reviews set followup_state = 'uploading', updated_at = now() "
            f"where id = {lit(rid)}::uuid and status = 'approved' and upload_status = '' "
            "returning id::text as id"
        )
        if not isinstance(claimed, list) or not claimed:
            continue
        done += 1
        try:
            from mw_upload import upload_review, promo_followup
            res = upload_review(db, row)
            if not res.get("ok"):
                reason = str(res.get("reason") or "업로드 실패")
                db.q(
                    "update public.mp4_reviews set upload_status = 'failed', followup_state = 'failed', "
                    "updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                    f"{_jsonb({'upload_error': reason[:300]})} where id = {lit(rid)}::uuid"
                )
                log("WARN", f"P2 업로드 실패 {rid[:8]} — {reason[:160]}")
                continue
            extra_meta = {}
            if res.get("publish_at"):
                # 2026-12-19 확정 공개 시간표 — YouTube 예약 공개(publishAt) 시각 기록
                extra_meta = {"publish_at": res.get("publish_at"), "publish_at_utc": res.get("publish_at_utc") or ""}
            db.q(
                "update public.mp4_reviews set upload_status = " + lit(res.get("mode") or "dry_run")
                + ", upload_video_id = " + lit(res.get("video_id") or "")
                + ", upload_url = " + lit(res.get("url") or "")
                + ", uploaded_at = now(), updated_at = now()"
                + (", meta = coalesce(meta, '{}'::jsonb) || " + _jsonb(extra_meta) if extra_meta else "")
                + " where id = " + lit(rid) + "::uuid"
            )
            row2 = {**row, "upload_status": res.get("mode"), "upload_video_id": res.get("video_id")}
            promo = promo_followup(db, row2, res)
            db.q(
                "update public.mp4_reviews set promo_task_id = " + (lit(promo["task_id"]) + "::uuid" if promo.get("task_id") else "null")
                + ", promoted_at = now(), followup_state = 'promo_done', updated_at = now() where id = " + lit(rid) + "::uuid"
            )
            log("INFO", f"P2 승인 {rid[:8]} → 업로드 {res.get('mode')} 완료 ({res.get('video_id')})"
                        + (f" · 예약공개 {res.get('publish_at')}" if res.get("publish_at") else "")
                        + f" → 홍보 후속 task #{str(promo.get('task_id'))[:8]}")
        except Exception as error:  # noqa: BLE001
            log("ERROR", f"P2 승인 후속 실패 {rid[:8]}: {type(error).__name__}: {str(error)[:200]}")
            db.q(
                "update public.mp4_reviews set followup_state = 'failed', updated_at = now(), "
                f"meta = coalesce(meta, '{{}}'::jsonb) || {_jsonb({'upload_error': str(error)[:300]})} "
                f"where id = {lit(rid)}::uuid"
            )
    return done


# ---------------------------------------------------------------- ③ 폐기 → 파일 삭제
def _run_discards(db) -> int:
    """status='discarded'인 MP4의 저장소 파일과 로컬 파일을 삭제"""
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, coalesce(video_url,'') as video_url, coalesce(thumb_url,'') as thumb_url,
             coalesce(file_path,'') as file_path
      from public.mp4_reviews
      where status = 'discarded' and coalesce(followup_state,'') = ''
      order by updated_at limit 5) r
    """)
    done = 0
    for row in rows:
        rid = row["id"]
        claimed = db.q(
            "update public.mp4_reviews set followup_state = 'discarding', updated_at = now() "
            f"where id = {lit(rid)}::uuid and followup_state = '' returning id::text as id"
        )
        if not isinstance(claimed, list) or not claimed:
            continue
        try:
            from mw_a1_producer import delete_from_storage
            for url in (row.get("video_url"), row.get("thumb_url")):
                if url and "storage/v1/object/" in url:
                    rest = url.split("storage/v1/object/", 1)[1].split("?", 1)[0]
                    parts = [p for p in rest.split("/") if p]
                    key = "/".join(parts[2:]) if len(parts) >= 3 else "/".join(parts[1:])
                    if key:
                        delete_from_storage(key)
            fp = str(row.get("file_path") or "")
            if fp:
                from pathlib import Path
                base = Path(fp)
                for local_file in (base, base.with_suffix(".srt"), base.with_suffix(".jpg")):
                    if local_file.is_file():
                        local_file.unlink()
            db.q(
                "update public.mp4_reviews set followup_state = 'discarded', updated_at = now() "
                f"where id = {lit(rid)}::uuid"
            )
            done += 1
        except Exception as error:  # noqa: BLE001
            log("WARN", f"폐기 정리 실패 {rid[:8]}: {str(error)[:160]}")
            db.q(
                "update public.mp4_reviews set followup_state = 'discard_failed', updated_at = now() "
                f"where id = {lit(rid)}::uuid"
            )
    return done

# ---------------------------------------------------------------- tick
def tick_followup(db) -> dict:
    """mw_routines.tick 끝에서 매 tick(≈20초) 호출."""
    rev = 0
    app = 0
    dis = 0
    try:
        rev = _run_revisions(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(revision) 오류: {str(error)[:160]}")
    try:
        app = _run_approved(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(approved) 오류: {str(error)[:160]}")
    try:
        dis = _run_discards(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(discarded) 오류: {str(error)[:160]}")
    return {"revisions": rev, "approved": app, "discarded": dis}
