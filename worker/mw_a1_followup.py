# -*- coding: utf-8 -*-
"""mw_a1_followup.py — P2 결재 후속 루프 (20초 주기 · mw_routines.tick 끝에서 호출, 2026-12-18)

① status='revision' · followup_state='' → 대표 코멘트를 읽어 재제작(같은 채널) → 마크 재검수
   → 통과하면 새 mp4_reviews 행(status pending · revision_round+1 · parent_id=원본) 생성
   → 원본 followup_state='revised'. 실패면 원본 followup_state='failed'.
② status='approved' · upload_status='' → ensure_affiliate_link(업로드 직전 제휴 링크 발급·meta.link 저장 — live 모드에서만) → upload_precheck → mw_upload.upload_review(dry-run 기본)
   → upload_status/upload_video_id/upload_url 기록 → promo_followup(홍보팀 task + W1 promo 슬롯 done 체크인)
   → followup_state='promo_done'.
③ hold · pending → 자동 동작 없음(대표 재결재 대기).
⑤ 2026-12-26 P2: 영상 자동 게시 스위치 ON(자동)일 때만 검수 PASS·게이트 통과 pending 을 대표 승인 없이 자동 승인한다(수동 OFF·못 읽음이면 대표 승인 건만 올라간다).
⑥ 2026-12-26 P2: 1단계(CS)가 남긴 예약 공개 보류(meta.publish_hold='held') 행은 다시 건다(보류 행이 없으면 조회 1회로 끝).

동시성: `update … where id=… and followup_state=''` (또는 upload_status='') 조건부 update 로 한 번만 집는다.
"""
from __future__ import annotations

import json
import re

from mw_core import lit, log

# ---------------------------------------------------------------- ④ 캐비넷 교체·재제작 슬롯 (2026-12-22 P5)
def _place_cabinet_replace(db, source: dict, cab: dict, mode: str, now=None, edit_retry: int = 0) -> dict:
    """캐비넷 상품 폐기·편집 문제 → 1회성 emg 슬롯 예약.

    mode='next': 대표 폐기 → 다음 대기 상품으로 교체(새 emg 슬롯 · 주제 비움).
    mode='same': 같은 상품 재제작(cab['detail'] 스냅샷을 detail 최상위로 펼침 · edit_retry>0이면 회차 카운터).
    · 반복 슬롯(once_date NULL·enabled 정규 슬롯)에서 mode='next' 는 다음 회차에 맡긴다({'mode':'next_run'}).
    · 실패해도 예외 던지지 않고 {'mode':'error'} 반환.
    """
    try:
        from datetime import datetime
        from mw_core import KST
        now0 = now or datetime.now(KST)
        now_k = now0.astimezone(KST) if now0.tzinfo else now0.replace(tzinfo=KST)
        src = source or {}
        slot_key = str(src.get("slot_key") or "").strip()
        review_id = str(src.get("review_id") or "").strip()
        ch = str((cab or {}).get("channel") or src.get("channel") or "comma").strip() or "comma"
        if slot_key:
            got = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                            "select slot_key, enabled, coalesce(once_date::text,'') as once_date "
                            f"from public.schedule_plan where slot_key = {lit(slot_key)} limit 1) t")
            if got:
                first = got[0] or {}
                if first.get("enabled") and not first.get("once_date") and mode != "same":
                    return {"mode": "next_run", "slot_key": slot_key}
        conf_name = ch
        try:
            from mw_a1_producer import _channel as _a1_channel
            conf_name = str(_a1_channel(ch).get("name") or ch)
        except Exception:  # noqa: BLE001
            conf_name = ch
        day = now_k.date().isoformat()
        mins = now_k.hour * 60 + now_k.minute
        base_key = "emg-" + now_k.strftime("%Y%m%d-%H%M")
        new_key = ""
        for i in range(20):
            cand = base_key if i == 0 else base_key + "-" + str(i + 1)
            if not db.q(f"select 1 as x from public.schedule_plan where slot_key = {lit(cand)} limit 1"):
                new_key = cand
                break
        if not new_key:
            new_key = base_key + "-21"
        want_same = mode == "same"
        if want_same:
            note = "편집 문제 — 같은 상품 재제작" if int(edit_retry or 0) > 0 else "대표 폐기 — 같은 상품 재제작"
        else:
            note = "대표 폐기 — 다음 상품 교체"
        detail = {"emergency": True, "date": day, "channel": ch, "channel_name": conf_name,
                  "runner": "server", "handler": "produce",
                  "sourced_at": now_k.isoformat(timespec="seconds"),
                  "cabinet_replace_of": str(review_id or slot_key or ""),
                  "cabinet_replace_mode": "same" if want_same else "next",
                  "note": note}
        if want_same:
            detail.update({k: v for k, v in ((cab or {}).get("detail") or {}).items() if k != "cabinet_edit_retry"})
            if int(edit_retry or 0) > 0:
                detail["cabinet_edit_retry"] = int(edit_retry)
        else:
            detail.update({"topic": "", "memo": "", "link": "", "task_id": ""})
        title = (("[재제작] " if want_same else "[교체] ") + conf_name)[:120]
        db.q(
            "insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
            "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
            + lit(new_key) + ", 'slot', 'work', '{" + str(now_k.isoweekday()) + "}', " + str(mins) + ", "
            + str(min(mins + 60, 1439)) + ", " + lit(title) + ", " + _jsonb(detail) + ", '긴급제작', '루다', '', 90, true, "
            + str(1000 + now_k.hour) + ", true, " + lit(day) + "::date, '{}') on conflict (slot_key) do nothing"
        )
        log("INFO", f"캐비넷 교체 슬롯 예약 {new_key} — {note} ({conf_name})")
        return {"mode": "new_slot", "slot_key": new_key, "cabinet_mode": mode}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"캐비넷 교체 슬롯 예약 실패: {type(error).__name__}: {str(error)[:160]}")
        return {"mode": "error", "error": str(error)[:200]}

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


REV_PREFIXES = ("사유:", "편집 문제:")   # 2026-12-24 RV — 결재 UI 저장 접두어: 비쇼핑 '사유:' · 쇼핑 2채널 '편집 문제:'


def parse_revision_comment(raw: str) -> dict:
    """#mp4 수정 요청 코멘트 파싱 — '사유: ...'·'편집 문제: ...' 두 접두어를 모두 처리한다.

    저장 형식(js/mp4-review.js): '<접두어> <사유 라벨 ,/> [ / <대표 자유 입력>]'
    → {"prefix": 접두어(없으면 ""), "labels": [라벨...], "note": 대표 자유 입력(없으면 "")}
    접두어가 없는 코멘트(구버전·직접 입력)는 원문 전체를 note 에 둔다.
    """
    text = str(raw or "").strip()
    for pre in REV_PREFIXES:
        if text.startswith(pre):
            body = text[len(pre):].strip()
            head, sep, tail = body.partition("/")
            labels = [x.strip() for x in head.split(",") if x.strip()]
            return {"prefix": pre, "labels": labels, "note": tail.strip() if sep else ""}
    return {"prefix": "", "labels": [], "note": text}


def revision_hint(parsed: dict) -> tuple[bool, str]:
    """수정 사유 라벨 → (bypass_meeting, extra_hint). 두 접두어·쇼핑 라벨('기타(편집)') 공통."""
    labels = [str(x) for x in ((parsed or {}).get("labels") or [])]
    etc = ("기타", "기타(편집)", "기타(상품)")
    if any(x in labels for x in ("주제·소재 부적합", "대본·훅 부족")):
        return False, "대표 수정 사유가 소재·대본이다. 같은 구성에 머물지 말고 새 각도·새 훅의 대본으로 다시 기획하라."
    if labels and all(x == "음성·BGM 이상" for x in labels):
        return True, "대표 수정 사유가 음성·BGM이다. 대본·장면 구성은 유지하고 TTS 발음·속도와 BGM 품질만 바로잡아라."
    if labels and any(x not in etc for x in labels):
        return True, "대표 수정 사유가 장면 조립이다. 주제·대본은 유지하고 장면 구도·자막·전환·화질만 다시 잡아라."
    return True, ""


def accumulate_revision_note(prev_note: str, comment: str) -> str:
    """2차 이상 재제작 — 직전 수정 요청(revision_note)이 있고 새 코멘트와 다르면 누적해 전달한다(3차 이후에도 이어짐)."""
    prev = str(prev_note or "").strip()
    cur = str(comment or "").strip()
    if prev and cur:
        if prev == cur or cur in prev:
            return prev
        return prev + "\n[추가 수정 요청]\n" + cur
    return cur or prev


# ---------------------------------------------------------------- ①-a 카드 3채널 수정 재제작 준비물 (2026-12-25 C3V)
def _revive_cardnews_prepared(cn):
    """오늘의 한 장 구 대본의 마무리 CTA를 현행 계약('구독' 정확히 1개·'저장' 0개)으로 정규화한다 — 수정 재제작 전용."""
    if not isinstance(cn, dict) or not cn:
        return {}
    cta = cn.get("cta_sns") if isinstance(cn.get("cta_sns"), dict) else {}
    line = str(cta.get("line") or "").strip()
    if not line or "저장" not in line:
        return cn
    new = line.replace("저장해 두세요", "구독해 주세요").replace("저장해두세요", "구독해 주세요").replace("저장", "구독")
    if new.count("구독") > 1:            # '구독'이 이미 있던 구 대본 — 마지막 구독 문구 하나만 남긴다
        new = new[new.rfind("구독"):].strip()
    return {**cn, "cta_sns": {**cta, "line": new}}


def _slot_matches(det: dict, channel: str, topic: str, run_date: str) -> bool:
    """슬롯 detail 이 이 수정 요청의 회차와 같은지 — 있는 값만 대조한다(하나라도 어긋나면 False)."""
    det = det if isinstance(det, dict) else {}
    dch = str(det.get("channel") or "").strip()
    if channel and dch and dch != str(channel).strip():
        return False
    dt = " ".join(str(det.get("topic") or "").split())
    if topic and dt and dt != " ".join(str(topic).split()):
        return False
    dd = str(det.get("date") or det.get("run_date") or "").strip()[:10]
    if run_date and dd and dd != str(run_date).strip()[:10]:
        return False
    return True


def _revision_prepared(db, meta: dict, slot_key: str, channel: str = "", topic: str = "", run_date: str = "") -> dict:
    """수정 재제작 job 에 넘길 뮤즈 대본 준비물 — meta(신규 행) 우선 · 부족분만 원 슬롯 detail(구 행)에서 보충.

    뉴스 2채널(등대지기·벡터): muse_prepared + news_issue·news_source / 오늘의 한 장: cardnews_prepared.
    슬롯 폴백은 channel·topic·date 가 있는 값끼리 모두 맞을 때만 쓴다(같은 slot_key 가 다른 회차로 갱신된 뒤
    수정 요청이 오면 다른 대본을 되살리지 않도록 — 불일치면 WARN 후 폴백 포기).
    """
    meta = meta if isinstance(meta, dict) else {}
    out: dict = {}
    if meta.get("news_issue"):
        out["news_issue"] = True
    ns = meta.get("news_source") if isinstance(meta.get("news_source"), dict) else {}
    if str(ns.get("name") or "").strip():
        out["news_source_name"] = str(ns.get("name") or "")
        out["news_source_date"] = str(ns.get("date") or "")
        out["article_url"] = str(ns.get("url") or "")
    muse = meta.get("muse_prepared") if isinstance(meta.get("muse_prepared"), dict) else {}
    cn = meta.get("cardnews_prepared") if isinstance(meta.get("cardnews_prepared"), dict) else {}
    if slot_key and (not muse or not cn or not out.get("news_source_name")):
        try:
            rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                             "select detail from public.schedule_plan where slot_key = " + lit(slot_key)
                             + " order by updated_at desc limit 1) t")
            det = (rows[0].get("detail") or {}) if rows else {}
            if det and not _slot_matches(det, channel, topic, run_date):
                log("WARN", f"수정 재제작 슬롯 대본 불일치 — 폴백 건너뜀 {str(slot_key)[:40]} "
                            f"(channel={channel!r} topic={str(topic)[:30]!r} run_date={run_date!r})")
                det = {}
            if det:
                if not muse:
                    muse = det.get("muse_prepared") if isinstance(det.get("muse_prepared"), dict) else {}
                if not cn:
                    cn = det.get("cardnews_prepared") if isinstance(det.get("cardnews_prepared"), dict) else {}
                if det.get("news_issue") and not out.get("news_issue"):
                    out["news_issue"] = True
                if not out.get("news_source_name") and str(det.get("news_source_name") or "").strip():
                    out["news_source_name"] = str(det.get("news_source_name") or "")
                    out["news_source_date"] = str(det.get("news_source_date") or "")
                    out["article_url"] = str(det.get("article_url") or "")
        except Exception as error:  # noqa: BLE001 - 슬롯 조회 실패는 meta 만으로 계속
            log("WARN", f"수정 재제작 준비물 슬롯 조회 실패 {str(slot_key)[:40]}: {type(error).__name__}: {str(error)[:120]}")
    if cn:
        out["cardnews_prepared"] = _revive_cardnews_prepared(cn)
    if muse:
        out["muse_prepared"] = muse
    return out


# ---------------------------------------------------------------- ① 수정 요청 → 재제작
def _run_revisions(db) -> int:
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, channel_name, title, coalesce(comment,'') as comment,
             coalesce(revision_note,'') as revision_note,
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
            _cab_detail = ((meta.get("cabinet") or {}).get("detail") or {})
            job = {
                "channel": row.get("channel"), "channel_name": row.get("channel_name"),
                "topic": meta.get("topic") or row.get("title") or "",
                "memo": meta.get("memo") or "", "link": meta.get("link") or "",
                "task_id": meta.get("task_id") or "", "slot_key": row.get("slot_key") or "",
                "run_date": row.get("run_date") or "", "source": "revision",
                **{k: v for k, v in _cab_detail.items() if k not in ("topic", "memo", "link")},
            }
            # 2026-12-25 C3V — 카드 3채널(등대·벡터·오늘의 한 장) 수정 재제작: 뮤즈 대본(prepared)을 meta→원 슬롯 순으로 되살린다
            job.update(_revision_prepared(db, meta, str(job.get("slot_key") or ""),
                                          channel=str(job.get("channel") or ""), topic=str(job.get("topic") or ""),
                                          run_date=str(job.get("run_date") or "")))
            log("INFO", f"P2 수정 요청 {rid[:8]} → 재제작 시작 · 코멘트: {comment[:60]!r}")
            # 2026-12-24 RV: 결재 UI 는 쇼핑 2채널에 '편집 문제: ...' · 그 외에 '사유: ...' 로 저장한다(둘 다 파싱).
            #   이전 대본 원문(meta.script_text)을 넘기고, 2차 이상이면 직전 수정 요청도 누적해 전달한다(라벨·힌트는 새 코멘트 기준).
            bypass_meeting, extra_hint = revision_hint(parse_revision_comment(comment))
            rev_note = accumulate_revision_note(row.get("revision_note"), comment)
            prev_script = meta.get("script_text") if isinstance(meta.get("script_text"), dict) else {}
            result = produce_video(
                db, job, revision_round=int(row.get("revision_round") or 0) + 1,
                parent_id=rid, revision_note=rev_note, comment=comment,
                bypass_meeting=bypass_meeting, extra_hint=extra_hint,
                prev_script=prev_script,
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
      select id::text as id, channel, coalesce(format,'shorts') as format, channel_name, title, file_path, file_hash, slot_key,
             coalesce(run_date::text,'') as run_date, coalesce(meta,'{}'::jsonb) as meta
      from public.mp4_reviews
      where status = 'approved' and upload_status = ''
        and followup_state in ('', 'approved_ready')
        and coalesce(meta->>'manual_check_required', '') <> 'true'   /* 2026-12-24 DS: 재기동 회수된 행 — 사람 확인 전까지 자동 재시도 금지 */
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
            from mw_link_wait import comma_link_wait_needed_for, start_comma_link_wait
            from mw_upload import ensure_affiliate_link, upload_review, promo_followup
            # 2026-12-24 AL(발급 시점 이동): 업로드 직전에 제휴 링크를 발급해 meta.link 에 저장한다(출고 시점 호출 없음).
            #   실패면 {"ok": False, "skip": True, "reason": ...} → 아래 skipped 가드 그대로 중단 + 알림.
            pre_res = ensure_affiliate_link(db, row)
            res = pre_res if pre_res else upload_review(db, row)
            if not res.get("ok") and res.get("skip"):
                # 2026-12-24 AL: 제휴 링크 미확인 등 안전 중단 — 업로드하지 않고 skipped 로 남긴다(원본 URL 게시 금지)
                reason = str(res.get("reason") or "업로드 안전 중단")
                db.q(
                    "update public.mp4_reviews set upload_status = 'skipped', followup_state = 'approved_ready', "
                    "updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                    f"{_jsonb({'upload_skipped': True, 'upload_error': reason[:300]})} where id = {lit(rid)}::uuid"
                )
                try:
                    from mw_affiliate_link import notify_once
                    notify_once(db, "upload_skip:" + rid[:8],
                                "⛔ [업로드 안전 중단] " + str(row.get("channel") or "") + " · "
                                + str(row.get("title") or "")[:60] + " — " + reason[:200])
                except Exception as error:  # noqa: BLE001 - 알림 실패가 중단 기록을 막지 않는다
                    log("WARN", f"업로드 안전 중단 알림 실패: {str(error)[:120]}")
                log("WARN", f"P2 업로드 안전 중단(skipped) {rid[:8]} — {reason[:160]}")
                continue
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
            if str(res.get("mode") or "") == "uploaded" and comma_link_wait_needed_for(db, rid, row2):
                # 2026-12-28 CML — 내수(쉼표의자리) 제휴 추적 링크가 아직 없다(원본 링크): 홍보(고정댓글·Threads·IG)와
                #   자체 허브 등록을 link_waiting 으로 보류하고 루다를 1회 자동 호출한다. 루다가 meta.link 에
                #   추적 링크를 넣으면 다음 tick 의 tick_comma_link_wait 이 자동 해제한다(원본 URL 선게시 금지).
                wres = start_comma_link_wait(db, rid, res)
                log("INFO", f"P2 승인 {rid[:8]} → 업로드 {res.get('mode')} 완료 ({res.get('video_id')})"
                            + f" · 내수 제휴 링크 대기(link_waiting) — 루다 호출 task #{str(wres.get('task_id'))[:8]} · 홍보·허브 보류")
            else:
                promo = promo_followup(db, row2, res)
                # 2026-12-25 SHP — 업로드 성공(uploaded) + 제휴 추적 링크면 자체 허브(commerce_products) 자동 등록(slug upsert)
                hub = {"ok": False, "slug": ""}
                try:
                    from mw_hub_register import register_hub_product
                    hub = register_hub_product(db, row2, res)
                except Exception as error:  # noqa: BLE001 - 허브 등록 실패가 업로드·홍보 후속을 되돌리지 않는다
                    log("WARN", f"P2 자체 허브 등록 건너뜀 {rid[:8]}: {type(error).__name__}: {str(error)[:120]}")
                db.q(
                    "update public.mp4_reviews set promo_task_id = " + (lit(promo["task_id"]) + "::uuid" if promo.get("task_id") else "null")
                    + ", promoted_at = now(), followup_state = 'promo_done', updated_at = now()"
                    + (", meta = coalesce(meta, '{}'::jsonb) || " + _jsonb({"hub": {"slug": hub.get("slug") or "", "ok": bool(hub.get("ok"))}})
                       if hub.get("slug") else "")
                    + " where id = " + lit(rid) + "::uuid"
                )
                log("INFO", f"P2 승인 {rid[:8]} → 업로드 {res.get('mode')} 완료 ({res.get('video_id')})"
                            + (f" · 예약공개 {res.get('publish_at')}" if res.get("publish_at") else "")
                            + f" → 홍보 후속 task #{str(promo.get('task_id'))[:8]}"
                            + (f" · 자체 허브 {hub.get('slug')}" if hub.get("ok") else ""))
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
      where status = 'discarded' and coalesce(followup_state,'') in ('', 'link_waiting')
      order by updated_at limit 5) r
    """)
    done = 0
    for row in rows:
        rid = row["id"]
        claimed = db.q(
            "update public.mp4_reviews set followup_state = 'discarding', updated_at = now() "
            f"where id = {lit(rid)}::uuid and coalesce(followup_state,'') in ('', 'link_waiting') returning id::text as id"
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

            # 2026-12-28 CML — 내수 제휴 링크 대기 중 폐기: 루다 호출 task 도 닫아 pending 으로 남지 않게
            lw_meta = (row.get("meta") or {}).get("link_waiting") if isinstance(row.get("meta"), dict) else None
            lw_task = str((lw_meta if isinstance(lw_meta, dict) else {}).get("task_id") or "")
            if lw_task:
                try:
                    closed = db.q("update public.tasks set status = 'completed', updated_at = now() "
                                  f"where id = {lit(lw_task)}::uuid and assignee = '루다' and status = 'pending' returning id::text as id")
                    if isinstance(closed, list) and closed:
                        slot_result["link_wait_task_closed"] = lw_task
                except Exception as error:  # noqa: BLE001 — task 닫기 실패가 폐기 정리를 막지 않는다
                    log("WARN", f"폐기 — 제휴 링크 대기 task 닫기 실패 {rid[:8]}: {str(error)[:120]}")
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


UPLOAD_STALE_MIN = 10   # 2026-12-24 DS: 승인 업로드 claim('uploading')이 이만큼 지나면 재기동 중단으로 보고 회수


def _recover_stale_uploads(db) -> int:
    """2026-12-24 DS: 개발 모드에서도 승인 업로드가 돌다가 워커 재기동으로 끊기면 followup_state='uploading' 이 영구히 남는다.
    upload_status 가 아직 빈(업로드 결과 미기록) 오래된 uploading 행을 approved_ready 로 되돌리되,
    meta.manual_check_required=true 로 잠가 둔다 — _run_approved 는 이 표시가 있는 행을 자동 재시도하지 않는다.
    (유튜브에 이미 올라갔는데 DB 기록 전에 끊긴 경우 중복 업로드를 막기 위해 사람 확인 전까지 자동 재시도 차단 · 알림 1회)"""
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, title
      from public.mp4_reviews
      where status = 'approved' and upload_status = '' and followup_state = 'uploading'
        and updated_at < now() - interval '10 minutes'
      order by updated_at limit 2) r
    """)
    done = 0
    for row in rows or []:
        rid = str(row.get("id") or "")
        claimed = db.q(
            "update public.mp4_reviews set followup_state = 'approved_ready', updated_at = now(), "
            "meta = coalesce(meta, '{}'::jsonb) || '{\"upload_recovered\": true, \"manual_check_required\": true}'::jsonb "
            f"where id = {lit(rid)}::uuid and status = 'approved' and upload_status = '' and followup_state = 'uploading' "
            "returning id::text as id"
        )
        if not isinstance(claimed, list) or not claimed:
            continue
        done += 1
        log("WARN", f"P2 승인 업로드 회수(재기동 중단) {rid[:8]} — approved_ready + manual_check_required(자동 재시도 멈춤) · 유튜브 중복 확인 필요")
        try:
            from mw_affiliate_link import notify_once
            notify_once(db, "upload_recover:" + rid[:8],
                        "⚠️ [업로드 확인 필요] " + str(row.get("channel") or "") + " · " + str(row.get("title") or "")[:60]
                        + " — 승인 업로드가 재기동으로 끊겨 자동 재시도를 멈춰 뒀습니다. 유튜브에 이미 올라갔는지 확인해 주세요. "
                        + "안 올라갔으면 다시 올리도록 풀어 드립니다.")
        except Exception as error:  # noqa: BLE001 - 알림 실패가 회수를 막지 않는다
            log("WARN", f"업로드 회수 알림 실패: {str(error)[:120]}")
    return done


# ---------------------------------------------------------------- ⑤ 게시 스위치 — 예약 공개 보류·재개 (2026-12-26 CS)
_YT_SW_API = "https://www.googleapis.com/youtube/v3/videos"
_YT_SW_KEEP = ("embeddable", "license", "publicStatsViewable")            # 없으면 초기화되므로 반드시 재전송 · 응답에 없으면 쓰지 않는다
_YT_SW_BOOL = ("selfDeclaredMadeForKids", "containsSyntheticMedia")      # YouTube 문서: 빼면 기존 값 보존 → 본문에 싣지 않는다


def _now_kst_iso() -> str:
    """지금 KST 시각 ISO 문자열(초까지)."""
    from datetime import datetime
    from mw_core import KST
    return datetime.now(KST).isoformat(timespec="seconds")


def _yt_sw_token(channel: str) -> str:
    """채널의 YouTube OAuth 액세스 토큰."""
    from mw_youtube_oauth import account_for_channel, get_access_token
    return get_access_token(account_for_channel(channel), channel)


def _yt_sw_get(video_id: str, token: str) -> dict:
    """YouTube videos.list(part=status) — 영상 1건의 status. 실패는 예외."""
    import urllib.parse
    import urllib.request
    url = _YT_SW_API + "?part=status&id=" + urllib.parse.quote(str(video_id))
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token,
                                                "User-Agent": "lab-studio-post-switch/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items = data.get("items") or []
    return (items[0].get("status") or {}) if items else {}


def _yt_sw_set(video_id: str, token: str, status: dict, publish_at: str = "") -> dict:
    """YouTube videos.update(part=status) — private 유지 + publish_at 이 있으면 예약 공개.

    · status 는 방금 읽은 값. videos.update 는 보낸 part 의 빠진 필드를 초기화하므로
      embeddable·license·publicStatsViewable 3필드를 그대로 다시 싣는다.
    · selfDeclaredMadeForKids·containsSyntheticMedia 는 YouTube 문서상 빼면 기존 값이 보존되므로 본문에 싣지 않는다
      (boolean 이 응답에서 빠졌다고 false 로 덮어쓰지 않는다 — AI 고지 등 기존 선언을 건드리지 않기 위해).
    · publish_at 이 빈 값이면 publishAt 을 빼서 예약 공개를 취소한다(비공개 유지 → 자동 공개 안 됨).
    """
    import urllib.request
    body_status = {k: status[k] for k in _YT_SW_KEEP if k in status}
    body_status["privacyStatus"] = "private"
    if publish_at:
        body_status["publishAt"] = publish_at
    body = {"id": str(video_id), "status": body_status}
    req = urllib.request.Request(_YT_SW_API + "?part=status", data=json.dumps(body).encode("utf-8"), method="PUT",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                          "User-Agent": "lab-studio-post-switch/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _resume_held_publish(db) -> int:
    """게시 스위치 'on' — 보류해 둔 영상(meta.publish_hold='held')에 예약 공개를 다시 건다.

    원래 예약 시각이 아직 30분 이상 남았으면 그 시각 그대로, 지났으면 지금 기준 다음 공개 시각
    (mw_upload.publish_target_at)으로 잡는다. 고정댓글 예약 시각(pinned_due_at)도 새 공개 시각 +1분으로 맞춘다.
    """
    from datetime import datetime, timedelta, timezone
    from mw_core import KST
    from mw_publish import to_publish_at_utc
    from mw_upload import publish_target_at
    now = datetime.now(KST)
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, title, slot_key, upload_video_id, coalesce(meta,'{}'::jsonb) as meta
      from public.mp4_reviews
      where status = 'approved' and upload_status = 'uploaded'
        and coalesce(upload_video_id,'') <> ''
        and coalesce(meta->>'publish_hold','') = 'held'
      order by updated_at
      limit 2) r
    """)
    done = 0
    for row in rows or []:
        rid = str(row.get("id") or "")
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        vid = str(row.get("upload_video_id") or "")
        try:
            token = _yt_sw_token(str(row.get("channel") or ""))
            st = _yt_sw_get(vid, token)
            if str(st.get("privacyStatus") or "") == "public":
                db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                     + _jsonb({"publish_hold": "", "publish_resumed_at": _now_kst_iso(), "publish_note": "이미 공개"})
                     + " where id = " + lit(rid) + "::uuid")
                log("INFO", f"게시 스위치 ON — 이미 공개된 영상 표시만 정리 {vid}")
                continue
            prev = str(meta.get("publish_at") or "")
            try:
                prev_dt = datetime.fromisoformat(prev)
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=KST)
            except ValueError:
                prev_dt = None
            if prev_dt is not None and prev_dt >= now + timedelta(minutes=30):
                utc = str(meta.get("publish_at_utc") or to_publish_at_utc(prev_dt))
                new_pa = prev
            else:
                target = publish_target_at(db, dict(row, meta=meta), now=now)
                if not target:
                    log("WARN", f"게시 스위치 ON — 재개 시각 없음(건너뜀) {vid}")
                    continue
                utc = to_publish_at_utc(target)
                new_pa = target.isoformat()
            if any(k not in st for k in _YT_SW_KEEP):
                log("WARN", f"게시 스위치 ON — 재개 건너뜀(상태 필드 누락) {vid}: {sorted(st.keys())}")
                continue
            _yt_sw_set(vid, token, st, publish_at=utc)
            upd = {"publish_hold": "", "publish_resumed_at": _now_kst_iso(),
                   "publish_at": new_pa, "publish_at_utc": utc}
            if str(meta.get("pinned_pending")).lower() == "true" and str(meta.get("comment_id") or "") == "":
                due = datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) + timedelta(seconds=60)
                upd["pinned_due_at"] = due.strftime("%Y-%m-%dT%H:%M:%SZ")
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb(upd) + " where id = " + lit(rid) + "::uuid")
            done += 1
            log("INFO", f"게시 스위치 ON — 예약 공개 재개 {vid} → {new_pa}")
        except Exception as error:  # noqa: BLE001 - 다음 tick 에 다시 시도
            log("WARN", f"게시 스위치 ON — 예약 공개 재개 실패 {vid}: {type(error).__name__}: {str(error)[:140]}")
    return done


def _sync_publish_hold(db) -> int:
    """1단계(CS)에서 게시 스위치를 껐을 때 보류된 예약 공개(meta.publish_hold='held') 행을 다시 건다.

    2026-12-26 P2 — 스위치의 뜻이 '멈춤'에서 '수동↔자동' 전환으로 바뀌어 새 보류는 없다.
    대표 승인·업로드된 영상의 예약 공개는 수동 모드(off)에서도 그대로 진행해야 하므로 'unknown'(못 읽음)만 빼고
    매 tick 남은 보류 행을 재개한다(_resume_held_publish — 보류 행이 없으면 조회 1회로 끝).
    """
    from mw_settings import post_switch_state
    if post_switch_state(db, "video") == "unknown":
        return 0
    return _resume_held_publish(db)


# ---------------------------------------------------------------- ⑥ 영상 자동 승인 (2026-12-26 P2 — 스위치 ON=자동)
AUTO_APPROVE_PER_TICK = 2          # 한 tick(≈20초) 자동 승인 상한 — _run_approved 업로드 상한(2건)과 같은 페이스
AUTO_CHANNEL_DAILY_MAX = 2         # 채널당 하루 리밋(2026-12-25 실측 2편) — 오늘 업로드분 + 업로드 대기 승인분
AUTO_DUP_DAYS = 30                 # 같은 링크·제목·슬롯의 승인·업로드 이력을 되짚는 기간
AUTO_SHOP_CHANNELS = ("comma", "commafinds")   # + mw_publish.is_shop23(row) 인 등대·벡터 쇼핑 쇼츠도 쇼핑 행으로 본다
AUTO_SHOP_MIN_IMAGES = 4           # 입고 기준(제휴용 사진 4장 일치) — 게이트는 mw_cabinet.PREFERRED_IMAGES 와 이 값 중 큰 쪽
AUTO_SHOP_MIN_SPECS = 3            # 예비값 — 게이트는 mw_channel_config.SHORTS_COMMON_REQ['min_specs'] 를 그대로 읽는다
AUTO_FRESH_HOURS = 24              # 후보 신선도 — 24시간 넘은 pending 은 자동 승인하지 않고 사유만 남긴다(대표 수동 몫)
AUTO_TOPIC_OVERLAP = 0.6           # 같은 이슈(제목 다른 중복) — meta.topic 토큰 겹침 비율이 이 이상이면 중복
AUTO_APPROVER = "자동 스위치"


def _norm_title(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _topic_tokens(text) -> set:
    """주제 겹침 비교용 토큰 — 한글·영문·숫자 2자 이상(제목이 달라도 같은 이슈인지 보는 힌트)."""
    stop = ("그리고", "하지만", "위해", "대한", "이번", "오늘", "내일", "어제", "관련", "기자")
    return {tok for tok in re.findall(r"[가-힣A-Za-z0-9]{2,}", str(text or "").lower()) if tok not in stop}


# 2026-12-29 LK: 중복 비교에서 버리는 추적용 파라미터 — 기사 식별 값(idxno·article_id·no·id·aid·oid·sid·seq·cid 등)은 남긴다.
#   cid 는 일부 CMS 에서 기사·콘텐츠 식별자로 쓰여 추적 목록에서 뺐다(뮤즈 TASK-421 필수 보완).
_LINK_TRACK_PARAMS = frozenset((
    "fbclid", "gclid", "gclsrc", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid", "ttclid",
    "igshid", "igsh", "mc_cid", "mc_eid", "ref", "ref_src", "ref_url", "referrer", "referer",
    "source", "from", "share", "si", "feature", "spm", "scm", "pvid", "_ga", "_gl", "ga_source",
    "camp", "campaign", "medium", "channel", "sns", "trk", "trkcampaign", "tracking_id",
    "trackingid", "ztrackid", "nclid", "ocid", "cmpid", "ncid", "smid", "guccounter", "s_cid", "sr_share",
    "icid", "fb_action_ids", "fb_action_types", "fb_ref", "fb_source", "mkt_tok", "_hsenc", "_hsmi",
    "__twitter_impression", "sc_channel", "sc_campaign", "sc_medium", "sc_content", "sc_outcome",
    "sc_geo", "sc_country", "ns_mchannel", "ns_source", "ns_campaign", "ns_linkname", "ns_fee",
    "gad_source", "gad_campaignid", "utm", "amp", "output", "outputtype",
))
_LINK_TRACK_PREFIXES = ("utm_", "at_", "pk_", "mtm_", "hsa_", "gad_")


def _link_keys(row: dict) -> set:
    """중복 비교용 링크 키 — 전체 호스트(www.·m. 만 제거) + 경로 + 기사 식별 쿼리(정렬·소문자). 빈 링크는 무시.
    2026-12-29 LK: 호스트 끝 2라벨만 쓰면 digitaltoday.co.kr 과 elderlypress.co.kr 이 둘 다 'co.kr' 로 뭉쳐
    서로 다른 기사(다른 idxno)까지 '중복 — 같은 링크' 오탐(auto_hold dup)으로 자동 승인 보류되던 버그 수정.
    · 호스트: 끝 2라벨 대신 전체 호스트 — www.·m.(모바일)만 떼어 같은 기사로 본다.
    · 쿼리: 추적 파라미터(utm_*·fbclid·gclid·ref 등)만 버리고 idxno·article_id·aid·oid·no·id·seq 같은 식별 값은 보존.
    · 경로·쿼리 값은 소문자, 파라미터 순서 무관(정렬) · 프래그먼트(#) 제외."""
    import urllib.parse
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    cab = meta.get("cabinet") if isinstance(meta.get("cabinet"), dict) else {}
    det = cab.get("detail") if isinstance(cab.get("detail"), dict) else {}
    out = set()
    for raw in (meta.get("link"), det.get("link"), row.get("link"), row.get("cab_link")):
        s = str(raw or "").strip()
        if not s:
            continue
        try:
            u = urllib.parse.urlsplit(s if "://" in s else "https://" + s)
        except ValueError:
            continue
        host = (u.hostname or "").strip(".").lower()
        while host.count(".") >= 2 and (host.startswith("www.") or host.startswith("m.")):
            host = host.split(".", 1)[1]
        path = (u.path or "").rstrip("/").lower()
        pairs = []
        for key, val in urllib.parse.parse_qsl(u.query or "", keep_blank_values=False):
            key = key.strip().lower()
            if not key or key in _LINK_TRACK_PARAMS or key.startswith(_LINK_TRACK_PREFIXES):
                continue
            pairs.append((key, val.strip().lower()))
        qs = "&".join(k + "=" + v for k, v in sorted(pairs))
        if host:
            out.add(host + path + (("?" + qs) if qs else ""))
    return out


def _row_keys(row: dict, day: str = "") -> dict:
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    topic = meta.get("topic") or row.get("topic") or ""
    # 2026-12-27 C-6: 슬롯 중복은 같은 날(KST)만 — 반복 슬롯(blink-daily-1500·0330)이 날마다 막히던 버그 수정
    d = str(row.get("kst_day") or day or "").strip()
    slots = {str(row.get("slot_key") or meta.get("slot_key") or "").strip()} - {""}
    if d:
        slots = {f"{s}@{d}" for s in slots}
    return {"links": _link_keys(row),
            "titles": {_norm_title(row.get("title"))} - {""},
            "slots": slots,
            "topics": [_topic_tokens(topic)] if _topic_tokens(topic) else []}


def _merge_keys(bag: dict, row: dict, day: str = "") -> None:
    keys = _row_keys(row, day)
    for name in ("links", "titles", "slots"):
        bag[name] |= keys[name]
    bag.setdefault("topics", []).extend(keys.get("topics") or [])


def _auto_used(db, channel: str, day: str) -> dict:
    """그 채널의 오늘 업로드 수 + 업로드 대기 승인 수 + 최근 30일 승인·업로드 중복 키."""
    used = {"count": 0, "links": set(), "titles": set(), "slots": set(), "topics": []}
    n_up = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                      " select count(*)::int as n from public.mp4_reviews"
                      " where channel = " + lit(channel) + " and upload_status = 'uploaded' and uploaded_at is not null"
                      "   and (uploaded_at at time zone 'Asia/Seoul')::date = " + lit(day) + "::date) r")
    n_wait = _rows(db, "select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from ("
                        " select count(*)::int as n from public.mp4_reviews"
                        " where channel = " + lit(channel) + " and status = 'approved' and upload_status = ''"
                        "   and followup_state in ('', 'approved_ready', 'uploading')"
                        "   and coalesce(meta->>'manual_check_required','') <> 'true'"
                        "   and coalesce(reviewed_at, updated_at) > now() - interval '24 hours') r")
    used["count"] = (int((n_up[0].get("n") if n_up else 0) or 0)
                     + int((n_wait[0].get("n") if n_wait else 0) or 0))
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, coalesce(slot_key,'') as slot_key, coalesce(title,'') as title,
             coalesce(meta->>'link','') as link, coalesce(meta->'cabinet'->'detail'->>'link','') as cab_link,
             coalesce(meta->>'topic','') as topic,
             to_char(created_at at time zone 'Asia/Seoul', 'YYYY-MM-DD') as kst_day
      from public.mp4_reviews
      where channel = """ + lit(channel) + """
        and (upload_status = 'uploaded' or status = 'approved')
        and created_at > now() - interval '""" + str(AUTO_DUP_DAYS) + """ days'
      order by created_at desc limit 200) r
    """)
    for row in rows or []:
        _merge_keys(used, row if isinstance(row, dict) else {})
    return used


def _auto_dup_reason(used: dict, taken: dict, row: dict, day: str = "") -> str:
    """이미 승인·업로드된 다른 행과 겹치면 사유(짧은 한국어) · 없으면 ''."""
    keys = _row_keys(row, day)
    for bag in (used, taken):
        if keys["slots"] & bag["slots"]:
            return "중복 — 같은 슬롯에 이미 승인·업로드된 영상"
        if keys["links"] & bag["links"]:
            return "중복 — 같은 링크로 이미 승인·업로드된 영상"
        if keys["titles"] & bag["titles"]:
            return "중복 — 같은 제목으로 이미 승인·업로드된 영상"
    for mine in keys.get("topics") or []:
        for bag in (used, taken):
            for other in bag.get("topics") or []:
                if not other:
                    continue
                inter = len(mine & other)
                if inter >= 2 and inter / min(len(mine), len(other)) >= AUTO_TOPIC_OVERLAP:
                    return "중복 — 같은 이슈로 이미 승인·업로드된 영상(주제 겹침)"
    return ""


def _shop_link_ok(link: str) -> bool:
    """쇼핑 채널 매핑(comma 쿠팡 · commafinds 알리) 밖의 쇼핑 행(shop23 등) 판매처 링크 —
    쿠팡·알리 수익화 가능 링크(제휴 추적 링크 link.coupang.com·s.click.aliexpress.com/e/ 포함)만 통과.
    판정할 수 없으면 False(fail-closed — 미달로 잡는다)."""
    raw = str(link or "").strip()
    if not raw:
        return False
    try:
        from mw_upload import _link_host, _host_on
        host = _link_host(raw)
        if not host:
            return False
        try:
            from mw_affiliate_link import is_affiliate_link
            if is_affiliate_link(raw):
                return True
        except Exception:  # noqa: BLE001 - 제휴 링크 판정 모듈을 못 읽으면 호스트 규칙만 본다
            pass
        return _host_on(host, "coupang.com") or _host_on(host, "aliexpress.com") or _host_on(host, "aliexpress.us")
    except Exception:  # noqa: BLE001
        return False


def _auto_shop_gate(row: dict, day: str) -> list:
    """쇼핑 6항목 재검증(저장된 스냅샷 기준 · notes/muse-inbound-verification-gate-20261225.md).
    통과 → [] · 미달 → 실패 항목 이름 목록. 옵션 일치·화질(눈 검증)은 마크 1차 검수(QM ⑳) PASS 로 갈음한다."""
    fails = []
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    cab = meta.get("cabinet") if isinstance(meta.get("cabinet"), dict) else {}
    det = cab.get("detail") if isinstance(cab.get("detail"), dict) else {}
    ch = str(row.get("channel") or "")
    link = str(meta.get("link") or det.get("link") or "").strip()
    try:
        if ch in AUTO_SHOP_CHANNELS:
            from mw_upload import monetizable_link_reason
            why = monetizable_link_reason(ch, link)
        else:  # shop23(등대·벡터 쇼핑) 등 채널 매핑 밖 쇼핑 행 — 쿠팡·알리 수익화 링크만(판정 불가면 미달)
            why = "" if _shop_link_ok(link) else "수익화 링크 아님(쇼핑 채널 규칙 밖)"
    except Exception:  # noqa: BLE001 - 가드 확인 실패면 통과시키지 않는다
        why = "수익화 링크 확인 실패"
    if why:
        fails.append("판매처 링크")
    try:  # 입고 기준 — 제휴용 사진 4장 일치(mw_cabinet.PREFERRED_IMAGES). 수동 입고보다 느슨하면 안 된다
        from mw_cabinet import PREFERRED_IMAGES as _pref_imgs
    except Exception:  # noqa: BLE001
        _pref_imgs = AUTO_SHOP_MIN_IMAGES
    _min_imgs = max(int(_pref_imgs), int(AUTO_SHOP_MIN_IMAGES))
    imgs = det.get("images") if isinstance(det.get("images"), list) else []
    if len([x for x in imgs if x]) < _min_imgs:
        fails.append("실물 사진")
    raw_price = cab.get("price")
    if raw_price in (None, ""):
        raw_price = det.get("price")
    try:
        if float(raw_price) <= 0:
            fails.append("판매가")
    except (TypeError, ValueError):
        fails.append("판매가")
    try:
        from mw_upload import product_origin
        origin = product_origin(row)
    except Exception:  # noqa: BLE001
        origin = ""
    if not origin:
        fails.append("원산지")
    pinfo = det.get("product_info") if isinstance(det.get("product_info"), dict) else {}
    raw_specs = pinfo.get("specs") if isinstance(pinfo.get("specs"), list) else []
    mins = AUTO_SHOP_MIN_SPECS
    specs = []
    try:  # 제작 게이트와 같은 기준(SHORTS_COMMON_REQ['min_specs'] = 3) · 플레이스홀더·라벨성 문구 제외
        from mw_channel_config import SHORTS_COMMON_REQ, SHORTS_PLACEHOLDER_MARKERS, SHORTS_SPEC_COPY_RE
        mins = int(SHORTS_COMMON_REQ.get("min_specs") or mins)
        for s in raw_specs:
            x = str(s).strip()
            if not x or any(m in x for m in SHORTS_PLACEHOLDER_MARKERS) or SHORTS_SPEC_COPY_RE.match(x):
                continue
            specs.append(x)
    except Exception:  # noqa: BLE001 - 기준 상수를 못 읽으면 제작 기준 기본값(3개)으로 센다
        specs = [str(s).strip() for s in raw_specs if str(s).strip()]
    if len(specs) < mins:
        fails.append("실측 스펙")
    vu = str(det.get("valid_until") or "").strip()[:10]
    try:
        from datetime import date as _date
        ok_vu = bool(vu) and _date.fromisoformat(vu) >= _date.fromisoformat(day)
    except ValueError:
        ok_vu = False
    if not ok_vu:
        fails.append("판매 기간")
    return fails


def _is_shop_row(row: dict) -> bool:
    """쇼핑 쇼츠 행인가 — comma·commafinds 또는 등대·벡터 shop23 쇼핑 트랙(mw_publish.is_shop23).
    판정을 못 하면 쇼핑 행으로 본다(게이트를 건너뛰는 쪽이 아니라 적용하는 쪽으로 안전)."""
    try:
        from mw_publish import is_shop23
        return bool(is_shop23(row))
    except Exception:  # noqa: BLE001
        return True


def _mark_stale_auto_hold(db, now_iso: str) -> None:
    """오래된 pending(24시간 초과)은 자동 승인하지 않고 사유만 남긴다 — 스위치를 켜는 순간 옛 backlog 가 한꺼번에 나가지 않게.
    2026-12-28 CAB-4 v1.2: 판정은 사유 문자열이 아니라 코드(stale) 기준 — 같은 코드면 다시 쓰지 않는다.
    auto_hold.at(최초 보류 시각)은 보존하고 이 전환 시각은 stale_at 에 남긴다."""
    reason = "오래된 대기(24시간 경과) — 대표 승인 몫"
    db.q("update public.mp4_reviews set meta = coalesce(meta, '{}'::jsonb) || jsonb_build_object('auto_hold', "
         "coalesce(meta->'auto_hold', '{}'::jsonb) || "
         + _jsonb({"code": "stale", "stale_at": now_iso, "reasons": ["오래된 대기"], "reason": reason})
         + " || case when coalesce(meta->'auto_hold'->>'at','') = '' then " + _jsonb({"at": now_iso}) + " else '{}'::jsonb end"
         + ") where status = 'pending' and mark_overall = 'pass' and upload_status = ''"
         + " and created_at <= now() - interval '" + str(AUTO_FRESH_HOURS) + " hours'"
         + " and coalesce(meta->>'manual_check_required','') <> 'true'"
         + " and (reviewed_at is null or coalesce(reviewed_by,'') in ('', '" + AUTO_APPROVER + "'))"
         + " and coalesce(meta->'auto_hold'->>'code','') <> 'stale'")


def _auto_hold_split(fails: list) -> tuple:
    """자동 승인 보류 사유를 '원인'과 '일시 조건'으로 나눈다 (2026-12-28 CAB-4 v1.2).
    '일일 리밋(2편)' 같은 날짜·횟수 조건은 원인이 아니라서 사유 문자열·코드 판정에서 뺀다
    (하루가 바뀌어 리밋이 풀리면 사유 문자열이 바뀌어 재알림이 나던 churn 방지)."""
    names = [str(x) for x in (fails or [])]
    steady = [x for x in names if "일일 리밋" not in x]
    transient = [x for x in names if "일일 리밋" in x]
    return steady, transient


def _auto_hold_code(fails: list, row: dict | None = None) -> str:
    """자동 승인 보류 사유 코드 — 알림 dedupe(job+사유 코드) 키. (2026-12-28 CAB-3 v1.1 → CAB-4 v1.2)
    '실측 스펙' 은 원본에 '스펙:' 라벨이 있었는지로 parse_empty(파싱 오탐 의심) / spec_missing(기재 부족) /
    spec_short(라벨은 있으나 항목 부족) 로 나눈다(뮤즈 권장 3).
    · spec_label 키가 없는 구형 스냅샷(CAB-1 v1.1 이전 생성)은 라벨 유무를 알 수 없으므로 기재 부족(spec_missing)으로
      단정하지 않고 parse_empty(스펙 빈 배열) / spec_short(항목 부족) 로 분류한다."""
    names = [str(x) for x in (fails or [])]
    if any(x == "실측 스펙" for x in names):
        meta = (row or {}).get("meta") if isinstance((row or {}).get("meta"), dict) else {}
        cab = meta.get("cabinet") if isinstance(meta.get("cabinet"), dict) else {}
        det = cab.get("detail") if isinstance(cab.get("detail"), dict) else {}
        pinfo = det.get("product_info") if isinstance(det.get("product_info"), dict) else {}
        raw = pinfo.get("specs") if isinstance(pinfo.get("specs"), list) else []
        specs = [str(x).strip() for x in raw if str(x).strip()]
        if "spec_label" not in pinfo:      # 구형 스냅샷 — 라벨 유무를 모른다
            return "spec_short" if specs else "parse_empty"
        if pinfo.get("spec_label"):
            return "spec_short" if specs else "parse_empty"
        return "spec_missing"
    for label, code in (("실물 사진", "photo"), ("판매처 링크", "link"), ("판매가", "price"),
                        ("원산지", "origin"), ("판매 기간", "period")):
        if any(x == label for x in names):
            return code
    if any("일일 리밋" in x for x in names):
        return "daily_limit"
    if any("중복" in x for x in names):
        return "dup"
    return "other"


def _mark_auto_hold(db, rid: str, fails: list, now_iso: str, title: str = "", row: dict | None = None) -> None:
    """자동 승인 보류 사유를 meta.auto_hold 에 남긴다 — 같은 코드면 다시 쓰지 않는다(20초 tick 쓰기 최소화).
    2026-12-27 CAB-HOLD-1 → 2026-12-28 CAB-3 v1.1 → CAB-4 v1.2:
    · 재기록·재알림 판정은 사유 문자열이 아니라 원인 code 기준 — 같은 code 면 일시 조건(transient)만 바뀌어도 다시 쓰지 않는다.
    · '일일 리밋(2편)' 같은 일시 조건은 사유 문자열(reason·reasons)에서 분리해 auto_hold.transient 에만 남긴다.
    · auto_hold.at 은 최초 보류 시각 — 같은 행의 보류가 이어지는 동안 덮지 않는다(code 가 바뀌면 code_at 만 갱신).
    · 새 코드로 처음 기록될 때(또는 코드가 바뀔 때)만 로그 WARN 1줄 + 사내 메신저(루다 명의) 1줄.
      보류 기록 플래그와 알림 발송 성공 플래그(notify_ok)를 분리해, 발송 실패 시 다음 tick에서 재시도하고
      성공 후에만 1회로 닫는다(뮤즈 TASK-309 필수 4).
    · 코드 없는 구형(CAB-3 v1.1 이전) 보류는 사유가 같으면 이미 알림이 나간 행이므로 조용히 코드만 채우고 닫는다(재알림 0).
      사유가 실제로 달라진 구형 행만 새 보류로 1회 알린다."""
    steady, transient = _auto_hold_split(fails)
    cause = steady if steady else [str(x) for x in fails]     # 일시 조건만 걸렸을 때는 그것이 유일한 사유
    code = _auto_hold_code(cause, row)
    reason = " · ".join(str(x) for x in cause)[:200]
    payload = {"reasons": [str(x) for x in cause][:10], "reason": reason, "code": code,
               "transient": [str(x) for x in transient][:5]}
    reset = {"notify_ok": False, "notified_at": None, "notify_tries": 0}
    legacy_same = ("case when coalesce(meta->'auto_hold'->>'code','') = ''"
                   " and coalesce(meta->'auto_hold'->>'reason','') = " + lit(reason)
                   + " and coalesce(meta->'auto_hold'->>'at','') <> '' then "
                   + _jsonb({"notify_ok": True, "notify_tries": 0}) + " else " + _jsonb(reset) + " end")
    sql = ("update public.mp4_reviews set meta = coalesce(meta, '{}'::jsonb) || jsonb_build_object('auto_hold', "
           "coalesce(meta->'auto_hold', '{}'::jsonb) || " + _jsonb(payload)
           + " || case when coalesce(meta->'auto_hold'->>'code','') = " + lit(code)
           + " then '{}'::jsonb else " + _jsonb({"code_at": now_iso}) + " end"
           + " || case when coalesce(meta->'auto_hold'->>'at','') = ''"
           + " then " + _jsonb({"at": now_iso}) + " else '{}'::jsonb end"
           + " || case when coalesce(meta->'auto_hold'->>'code','') = " + lit(code)
           + " then '{}'::jsonb else " + legacy_same + " end)"
           + " where id = " + lit(rid) + "::uuid and status = 'pending'"
           + " and (coalesce(meta->'auto_hold'->>'code','') <> " + lit(code)
           + " or coalesce(meta->'auto_hold'->>'notify_ok','false') <> 'true')"
           + " returning id::text as id, coalesce(meta->'auto_hold'->>'notify_tries', '0')::int as notify_tries,"
           + " (coalesce(meta->'auto_hold'->>'notify_ok','false') <> 'true') as notify")
    res = db.q(sql)
    if not (isinstance(res, list) and res):
        return
    first = res[0] if isinstance(res[0], dict) else {}
    if not first.get("notify", True):
        return      # 구형 같은 사유 — 조용히 코드만 채우고 닫음(재알림 0)
    tries = int(first.get("notify_tries") or 0)
    if tries == 0:
        log("WARN", f"P2 자동 승인 보류 {rid[:8]} [{code}] — {reason[:120]}")
    sent = ""
    try:
        from mw_messages import insert_reply
        sent = str(insert_reply(db, "ruda", f"🤖 영상 자동 승인 보류 — {(title or rid[:8])[:60]} · {reason[:80]} — 승인/폐기는 대표님 결정 몫입니다.", None) or "")
    except Exception as error:  # noqa: BLE001 - 알림 저장 실패가 보류 기록을 막지 않는다
        log("WARN", f"P2 자동 승인 보류 알림 저장 실패 {rid[:8]}: {str(error)[:120]}")
    try:   # 발송 성공 후에만 notify_ok=true 로 닫는다 — 실패면 false 유지(다음 tick 재시도)
        db.q("update public.mp4_reviews set meta = jsonb_set(coalesce(meta, '{}'::jsonb), '{auto_hold}', "
             "coalesce(meta->'auto_hold', '{}'::jsonb) || "
             + _jsonb({"notify_ok": bool(sent), "notified_at": (now_iso if sent else None), "notify_tries": tries + 1})
             + ") where id = " + lit(rid) + "::uuid and status = 'pending'")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 자동 승인 보류 알림 상태 저장 실패 {rid[:8]}: {str(error)[:120]}")


def _revert_auto_approved(db, now_iso: str = "") -> int:
    """자동 게시 스위치를 다시 껐을 때(off · 수동) — 자동 승인으로 approved 가 됐지만 아직 업로드 전인 행을
    pending 으로 되돌린다(대표 재결재 대기). 업로드 중(uploading)·업로드 끝난 행은 건드리지 않는다."""
    res = db.q("update public.mp4_reviews set status = 'pending', followup_state = '', reviewed_by = '', "
               "reviewed_at = null, comment = '', updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
               + _jsonb({"auto_approved": False, "auto_reverted_at": now_iso or _now_kst_iso()})
               + " where status = 'approved' and upload_status = '' "
               "and coalesce(meta->>'auto_approved','') = 'true' "
               "and followup_state in ('', 'approved_ready') returning id::text as id")
    n = len(res) if isinstance(res, list) else 0
    if n:
        log("INFO", f"P2 자동 승인 되돌림 {n}건 — 스위치 수동(off) 복귀 · 대표 재결재 대기")
    return n


def _auto_approve_pending(db) -> int:
    """영상 자동 게시 스위치 ON(자동)일 때만: 24시간 안에 들어온 검수 PASS + 중복 없음(슬롯·링크·제목·주제) +
    (쇼핑) 6항목 재검증 PASS + 채널당 하루 리밋(2편) 이내 인 pending 을 대표 승인 없이 approved 로 올린다
    (뒤따르는 _run_approved 가 업로드·공개·홍보). 24시간 넘은 pending 은 자동 승인하지 않고 auto_hold 사유만 남긴다.

    OFF(수동) → 자동 승인 중이던 미업로드 행을 pending 으로 되돌리고 0.
    unknown(못 읽음) → 아무것도 안 한다(자동 승인 0 · 되돌림 0). 미달 후보는 pending 그대로 + meta.auto_hold 사유."""
    from mw_settings import post_switch_state
    from datetime import datetime
    from mw_core import KST
    now = datetime.now(KST)
    now_iso = now.isoformat(timespec="seconds")
    st = post_switch_state(db, "video")
    if st == "off":
        return _revert_auto_approved(db, now_iso)
    if st != "on":
        return 0
    day = now.date().isoformat()
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(r)), '[]'::json) as rows from (
      select id::text as id, channel, title, coalesce(slot_key,'') as slot_key, coalesce(meta,'{}'::jsonb) as meta,
             to_char(created_at at time zone 'Asia/Seoul', 'YYYY-MM-DD') as kst_day
      from public.mp4_reviews
      where status = 'pending' and mark_overall = 'pass' and upload_status = ''
        and coalesce(meta->>'manual_check_required','') <> 'true'
        and (reviewed_at is null or coalesce(reviewed_by,'') in ('', '""" + AUTO_APPROVER + """'))
        and created_at > now() - interval '""" + str(AUTO_FRESH_HOURS) + """ hours'
      order by created_at asc limit 20) r
    """)
    try:
        _mark_stale_auto_hold(db, now_iso)
    except Exception as error:  # noqa: BLE001 - 사유 기록 실패가 자동 승인을 막지 않는다
        log("WARN", f"P2 자동 승인 오래된 대기 기록 실패: {str(error)[:120]}")
    done = 0
    used_by_ch = {}
    taken_by_ch = {}
    for row in rows or []:
        if done >= AUTO_APPROVE_PER_TICK:
            break
        ch = str(row.get("channel") or "")
        if ch not in used_by_ch:
            used_by_ch[ch] = _auto_used(db, ch, day)
            taken_by_ch[ch] = {"n": 0, "links": set(), "titles": set(), "slots": set(), "topics": []}
        used = used_by_ch[ch]
        taken = taken_by_ch[ch]
        fails = []
        if used["count"] + taken["n"] >= AUTO_CHANNEL_DAILY_MAX:
            fails.append("일일 리밋(2편)")
        dup = _auto_dup_reason(used, taken, row, day)
        if dup:
            fails.append(dup)
        if ch in AUTO_SHOP_CHANNELS or _is_shop_row(row):
            fails += _auto_shop_gate(row, day)
        if fails:
            _mark_auto_hold(db, str(row.get("id") or ""), fails, now_iso,
                            title=str(row.get("title") or ""), row=row)
            continue
        rid = str(row.get("id") or "")
        claimed = db.q("update public.mp4_reviews set status = 'approved', reviewed_by = "
                       + lit(AUTO_APPROVER) + ", reviewed_at = now(), updated_at = now(), followup_state = '', "
                       "comment = '자동 승인 — 검수 PASS·게이트 통과', meta = coalesce(meta, '{}'::jsonb) || "
                       + _jsonb({"auto_approved": True, "auto_approved_at": now_iso, "auto_hold": None})
                       + " where id = " + lit(rid) + "::uuid and status = 'pending' and mark_overall = 'pass' "
                       "and upload_status = '' returning id::text as id")
        if isinstance(claimed, list) and claimed and str((claimed[0] or {}).get("id") or "") == rid:
            done += 1
            taken["n"] += 1
            _merge_keys(taken, row, day)
            log("INFO", f"P2 자동 승인 {rid[:8]} — {ch} · {str(row.get('title') or '')[:40]}")
    return done


def tick_followup(db) -> dict:
    """mw_routines.tick 끝에서 매 tick(≈20초) 호출.

    2026-12-24 DS: 개발 모드에서도 승인 업로드·고정댓글·폐기 정리는 계속 돈다.
    MP4 를 다시 렌더하는 수정 재제작(_run_revisions)만 개발 모드에서 보류한다.
    """
    rev = 0
    app = 0
    dis = 0
    try:
        import mw_mode
        dev_paused = bool(mw_mode.routines_paused())
    except Exception:  # noqa: BLE001 - 모드 확인 실패 시 기존처럼 진행
        dev_paused = False
    if not dev_paused:   # 개발 모드(dev_paused)면 _run_revisions(MP4 재제작)만 보류 — 매 tick(20초)마다 로그를 남기지 않는다
        try:
            rev = _run_revisions(db)
        except Exception as error:  # noqa: BLE001
            log("WARN", f"P2 후속(revision) 오류: {str(error)[:160]}")
    try:  # 2026-12-24 DS: 재기동으로 끊긴 승인 업로드 claim 회수
        _recover_stale_uploads(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(승인 업로드 회수) 오류: {str(error)[:160]}")
    auto_app = 0
    try:  # 2026-12-26 P2 — 영상 자동 게시 스위치 ON(자동): 검수 PASS·게이트 통과 pending 자동 승인(수동이면 자동 승인분 되돌림)
        auto_app = _auto_approve_pending(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(자동 승인) 오류: {str(error)[:160]}")
    try:
        app = _run_approved(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(approved) 오류: {str(error)[:160]}")
    publish_held = 0
    try:  # 2026-12-26 P2 — 1단계에서 보류된 예약 공개(publish_hold=held) 행 재개(보류 행이 없으면 0)
        publish_held = _sync_publish_hold(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(게시 스위치 예약 공개) 오류: {str(error)[:160]}")
    try:
        dis = _run_discards(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(discarded) 오류: {str(error)[:160]}")
    link_wait = 0
    try:  # 2026-12-28 CML — 내수 제휴 링크 대기: 추적 링크 도착 시 자동 해제(설명란·허브·홍보 1회) · 없으면 루다 호출 1회 보장
        from mw_link_wait import tick_comma_link_wait
        link_wait = tick_comma_link_wait(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(제휴 링크 대기) 오류: {str(error)[:160]}")
    pinned_due = 0
    try:  # 2026-12-19: 고정댓글은 게시 시각(publish_at 또는 업로드)+1분에 홍보팀 카피 작성·등록 — 2026-12-26 P2: 승인된 영상이면 스위치와 무관하게 단다
        from mw_upload import post_due_pinned_comments
        pinned_due = post_due_pinned_comments(db)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"P2 후속(고정댓글 예약) 오류: {str(error)[:160]}")
    return {"revisions": rev, "approved": app, "auto_approved": auto_app, "discarded": dis, "pinned_comments": pinned_due, "publish_hold": publish_held, "link_wait": link_wait}
