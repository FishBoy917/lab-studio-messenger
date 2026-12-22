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

def _place_cabinet_replace(db, job, cab, mode, now):
    """P5-4b에서 구현될 캐비넷 교체 슬롯 예약 함수 (임시 플레이스홀더)"""
    log("WARN", f"P5-4b 미구현 _place_cabinet_replace 호출됨: {job.get('slot_key')} {mode}")
    return {"mode": "error", "error": "P5-4b 미구현"}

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
            # 2026-12-20(대표님): #mp4 정형 수정 사유("사유: ...") → 재제작 분기 (모아·마크 합의)
            bypass_meeting = True
            extra_hint = ""
            raw_c = str(comment or "").strip()
            if raw_c.startswith("사유:"):
                head = raw_c.split("사유:", 1)[1].split("/")[0]
                labels = [x.strip() for x in head.split(",") if x.strip()]
                if any(x in labels for x in ("주제·소재 부적합", "대본·훅 부족")):
                    bypass_meeting = False
                    extra_hint = "대표 수정 사유가 소재·대본이다. 같은 구성에 머물지 말고 새 각도·새 훅의 대본으로 다시 기획하라."
                elif labels and all(x == "음성·BGM 이상" for x in labels):
                    extra_hint = "대표 수정 사유가 음성·BGM이다. 대본·장면 구성은 유지하고 TTS 발음·속도와 BGM 품질만 바로잡아라."
                elif labels and not all(x == "기타" for x in labels):
                    extra_hint = "대표 수정 사유가 장면 조립이다. 주제·대본은 유지하고 장면 구도·자막·전환·화질만 다시 잡아라."
            result = produce_video(
                db, job, revision_round=int(row.get("revision_round") or 0) + 1,
                parent_id=rid, revision_note=comment, comment=comment,
                bypass_meeting=bypass_meeting, extra_hint=extra_hint,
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
            if res.get("mode") == "uploaded":
                # 2026-12-19: 고정댓글 상태 — 게시 시각(publish_at 또는 업로드)+1분 뒤 post_due_pinned_comments 가 작성·등록
                extra_meta.update({"pinned_pending": bool(res.get("pinned_pending")),
                                   "pinned_due_at": res.get("pinned_due_at") or "",
                                   "pinned_status": "waiting" if res.get("pinned_pending") else "",
                                   "pinned_attempts": 0, "pinned_error": "",
                                   "comment_id": res.get("comment_id") or ""})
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
             coalesce(file_path,'') as file_path, coalesce(slot_key,'') as slot_key,
             coalesce(run_date::text,'') as run_date, coalesce(channel,'') as channel,
             coalesce(comment,'') as comment, coalesce(meta,'{}'::jsonb) as meta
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
            # Clear associated W1 schedule slot if exists
            slot_result = {}
            try:
                slot_result = _clear_schedule_slot(db, row)
            except Exception as error:  # noqa: BLE001
                log("WARN", f"폐기 슬롯 정리 실패 {rid[:8]}: {str(error)[:160]}")
                slot_result = {"error": str(error)[:300]}
            # 2026-12-22: 검수 통과(pending) 때 만든 시간표 대기 슬롯(mp4-wait-<rid8>)도 함께 비운다
            try:
                wkey = "mp4-wait-" + rid[:8]
                wres = db.q("update public.schedule_plan set enabled = false, updated_at = now() "
                            f"where slot_key = {lit(wkey)} and enabled returning slot_key")
                if isinstance(wres, list) and wres:
                    slot_result["mp4_wait_disabled"] = wkey
            except Exception as error:  # noqa: BLE001
                log("WARN", f"폐기 대기 슬롯 정리 실패 {rid[:8]}: {str(error)[:160]}")

            # 2026-12-22 P5: 캐비넷 상품 폐기 — 노션 '탈락' + 교체(next)·같은 상품 재제작(same) 슬롯 예약
            cab = (row.get("meta") or {}).get("cabinet") or {}
            page_id = str(cab.get("page_id") or "").strip()
            comment = str(row.get("comment") or "").strip()
            product_issue = comment.startswith("상품 문제") or (bool(page_id) and not comment.startswith("편집 문제"))
            edit_issue = comment.startswith("편집 문제")
            if page_id and product_issue:
                try:
                    from mw_cabinet import mark_rejected
                    mark_rejected(page_id, comment or "대표 폐기")
                except Exception as error:  # noqa: BLE001 — 노션 실패 → 다음 tick 재시도
                    log("WARN", f"폐기 노션 탈락 실패 {rid[:8]} — {str(error)[:140]}")
                    db.q(
                        "update public.mp4_reviews set followup_state = '', updated_at = now() "
                        f"where id = {lit(rid)}::uuid"
                    )
                    continue
                replace_result = _place_cabinet_replace(db, {"slot_key": row.get("slot_key") or "", "review_id": rid, "channel": row.get("channel") or ""}, cab, mode="next", now=None)
                slot_result["cabinet_action"] = "rejected"
                slot_result["cabinet_page_id"] = page_id
                slot_result["cabinet_replace"] = replace_result
            elif page_id and edit_issue:
                replace_result = _place_cabinet_replace(db, {"slot_key": row.get("slot_key") or "", "review_id": rid, "channel": row.get("channel") or ""}, cab, mode="same", now=None)
                slot_result["cabinet_action"] = "kept_remake"
                slot_result["cabinet_replace"] = replace_result

            db.q(
                "update public.mp4_reviews set followup_state = 'discarded', updated_at = now(), "
                f"meta = coalesce(meta, '{{}}'::jsonb) || {_jsonb({'schedule_cleared': slot_result})} "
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
def _clear_schedule_slot(db, row: dict) -> dict:
    """Clear W1 schedule slot associated with discarded MP4 review."""
    rid = row["id"]
    slot_key = row.get("slot_key") or ""
    run_date = row.get("run_date") or ""
    
    if not slot_key:
        return {"skipped": "no_slot"}

    result = {"slot_key": slot_key, "run_date": run_date}
    
    # Filter out this review from evidence->reviews array
    db.q(
        f"update public.schedule_runs set evidence = jsonb_set(evidence, '{{reviews}}', "
        f"coalesce((select jsonb_agg(e) from jsonb_array_elements(evidence->'reviews') e "
        f"where coalesce(e->>'mp4_review_id','') <> {lit(rid)}), '[]'::jsonb), false), "
        f"updated_at = now() "
        f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date "
        f"and attempt = 1 and evidence ? 'reviews'"
    )

    # Remove top-level mp4_review_id if it matches
    db.q(
        f"update public.schedule_runs set evidence = evidence - 'mp4_review_id' - 'video_url' - 'thumb_url', "
        f"updated_at = now() "
        f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date "
        f"and evidence->>'mp4_review_id' = {lit(rid)}"
    )

    # Count remaining non-discarded reviews for this slot
    remaining = db.q(
        f"select count(*) as n from public.mp4_reviews "
        f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date "
        f"and id::text <> {lit(rid)} and coalesce(status,'') <> 'discarded'"
    )
    remaining = int(remaining[0].get("n") or 0) if isinstance(remaining, list) and remaining else 0
    result["remaining"] = remaining

    # Delete all runs if no remaining reviews
    if remaining == 0:
        deleted = db.q(
            f"delete from public.schedule_runs "
            f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date "
            "returning 1"
        )
        result["runs_deleted"] = len(deleted) if isinstance(deleted, list) else 0

    # Handle emergency slots
    if slot_key.startswith("emg-"):
        # Get task_id before deleting plan
        task_id = db.q(
            f"select detail->>'task_id' as task_id from public.schedule_plan "
            f"where slot_key = {lit(slot_key)} "
            f"and (once_date is null or once_date = {lit(run_date)}::date) limit 1"
        )
        task_id = task_id[0].get("task_id") if isinstance(task_id, list) and task_id else None

        # Delete emergency plan
        deleted = db.q(
            f"delete from public.schedule_plan "
            f"where slot_key = {lit(slot_key)} "
            f"and (once_date is null or once_date = {lit(run_date)}::date) "
            "returning 1"
        )
        result["plan_deleted"] = len(deleted) if isinstance(deleted, list) else 0

        # Update associated task if exists and is pending/in_progress
        if task_id:
            updated = db.q(
                f"update public.tasks set status='rejected', "
                f"description = coalesce(description,'') || E'\n[폐기] MP4 폐기로 이 편성은 취소되었습니다 — {rid} (slot {slot_key})', "
                f"updated_at=now() "
                f"where id = {lit(task_id)}::uuid and status in ('pending','in_progress') "
                "returning 1"
            )
            result["task_cancelled"] = len(updated) if isinstance(updated, list) else 0

            if result["task_cancelled"] > 0:
                db.q(
                    f"insert into public.task_events (task_id, event_type, from_status, to_status, "
                    f"actor_type, actor_id, details) values ("
                    f"{lit(task_id)}::uuid, 'status_changed', 'pending', 'rejected', "
                    f"'agent', '6cf13f38-ac1e-438e-a956-8eb318a26917'::uuid, "
                    f"{_jsonb({'review':'루다','reviewer':'루다','note':f'MP4 폐기로 편성 취소 — {rid[:8]} · slot {slot_key}'})})"
                )

    log("INFO", f"폐기 → W1 슬롯 비움 {slot_key} {run_date} · 남은 편 {remaining} · "
                f"runs 삭제 {result.get('runs_deleted',0)} · emg plan 삭제 {result.get('plan_deleted',0)} · "
                f"task 취소 {result.get('task_cancelled',0)}")
    return result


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
    pinned_due = 0
    try:  # 2026-12-19: 고정댓글은 게시 시각(publish_at 또는 업로드)+1분에 홍보팀 카피 작성·등록
        from mw_upload import post_due_pinned_comments
        pinned_due = post_due_pinned_comments(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(고정댓글 예약) 오류: {str(error)[:160]}")
    return {"revisions": rev, "approved": app, "discarded": dis, "pinned_comments": pinned_due}
