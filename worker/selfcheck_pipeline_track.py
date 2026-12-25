# -*- coding: utf-8 -*-
"""selfcheck_pipeline_track.py — 쇼핑 2채널 업로드·후속 단계 '실제 완료' 기록(pipeline_tracking) + 노션 동기화 (2026-12-25 SHP) 자체 점검.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_pipeline_track as T  # noqa: E402

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


RID = "32f2d67e-ee24-451c-9fce-a7283d094f34"
SLUG = "cab-43f670c13c75819aae70d4ea53fe754c"


def _row_uploaded():
    """실제 업로드 성공 행(32f2d67e · CRNK 피클볼 · 2026-12-25 06:29~07:01 KST) meta 구조 그대로."""
    return {"id": RID, "channel": "comma", "title": "패들2개 29,800원이면, 오늘 바로 코트로 끝",
            "upload_status": "uploaded", "upload_video_id": "B6jBVO6RQOw",
            "upload_url": "https://www.youtube.com/shorts/B6jBVO6RQOw", "uploaded_at": "2026-12-24 21:29:39.457367+00",
            "meta": {"link": "https://link.coupang.com/a/jKNkwcK1me",
                     "publish_at": "2026-12-25T06:59:32.047029+09:00", "publish_at_utc": "2026-12-24T21:59:32Z",
                     "pinned_status": "posted", "comment_id": "Ugx_o0abYwuhhBbckCd4AaABAg",
                     "pinned_at": "2026-12-25T07:01:03+09:00", "pinned_due_at": "2026-12-24T22:00:32Z",
                     "pinned_pending": False, "pinned_error": "",
                     "cabinet": {"page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c", "channel": "comma"}}}


HUB_OK = {SLUG: {"slug": SLUG, "channel": "comma", "active": True, "updated_at": "2026-12-25 07:00:00+00"}}
SNS_IG_ROW = {"id": "sns-ig-1", "platform": "instagram", "status": "posted", "topic": "패들2개 29,800원이면, 오늘 바로 코트로 끝",
              "posted_url": "https://www.instagram.com/reel/T1/", "created_at": "2026-12-25 07:01:30+00",
              "evidence": {"video_id": "B6jBVO6RQOw", "mp4_review_id": RID, "format": "reels",
                           "post": {"at": "2026-12-25T07:01:30+09:00", "url": "https://www.instagram.com/reel/T1/"}}}
SNS_POSTED = [{"id": "sns-1", "platform": "threads", "status": "posted", "topic": "쉼표 · 패들",
               "posted_url": "https://www.threads.com/@comma.seat/post/abc", "created_at": "2026-12-24 21:30:00+00",
               "evidence": {"video_id": "B6jBVO6RQOw", "post": {"at": "2026-12-25T07:02:00+09:00"}}},
              SNS_IG_ROW]
SNS_SKIPPED = [{"id": "sns-2", "platform": "threads", "status": "skipped", "topic": "쉼표 · 패들",
                "posted_url": "", "created_at": "2026-12-24 21:29:49+00",
                "evidence": {"video_id": "B6jBVO6RQOw", "decision": "skipped_ai_review",
                             "review": {"issues": ["구매 유도 문구 포함"]}}}]


def test_stage_records():
    from datetime import datetime
    now = datetime(2026, 12, 25, 8, 0, 0, tzinfo=T.KST)
    recs = T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED, now=now)
    by = {(r["stage"], r["platform"]): r for r in recs}
    ok = (len(recs) == 7 and by[("affiliate_link", "")]["ok"] is True
          and by[("affiliate_link", "")]["evidence_url"] == "https://link.coupang.com/a/jKNkwcK1me"
          and by[("affiliate_link", "")]["evidence_id"] == "coupang"
          and by[("youtube_upload", "")]["ok"] is True and by[("youtube_upload", "")]["evidence_id"] == "B6jBVO6RQOw"
          and by[("youtube_upload", "")]["evidence_at"] == "2026-12-24T21:29:39.457367+00:00"
          and by[("schedule_publish", "")]["ok"] is True and by[("schedule_publish", "")]["evidence_at"].startswith("2026-12-25T06:59:32")
          and by[("schedule_publish", "")]["detail"]["due_passed"] is True
          and by[("pinned_comment", "")]["ok"] is True and by[("pinned_comment", "")]["evidence_id"] == "Ugx_o0abYwuhhBbckCd4AaABAg"
          and by[("hub_register", "")]["ok"] is True and by[("hub_register", "")]["evidence_id"] == SLUG
          and by[("hub_register", "")]["evidence_url"] == "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma&p=" + SLUG
          and by[("sns", "threads")]["ok"] is True
          and by[("sns", "threads")]["evidence_url"] == "https://www.threads.com/@comma.seat/post/abc"
          and by[("sns", "threads")]["evidence_at"] == "2026-12-25T07:02:00+09:00"
          and by[("sns", "instagram")]["ok"] is True
          and by[("sns", "instagram")]["evidence_url"] == "https://www.instagram.com/reel/T1/"
          and by[("sns", "instagram")]["evidence_at"] == "2026-12-25T07:01:30+09:00"
          and by[("sns", "threads")]["detail"]["platforms"] == {"threads": True, "instagram": True}
          and by[("sns", "instagram")]["detail"]["platforms"] == {"threads": True, "instagram": True})
    check("stage_records: 실제 업로드 행 — 6단계 전부 O(제휴 링크·업로드·예약 공개·고정댓글·허브·SNS) + 증거 URL·ID·시각",
          ok, " | ".join(f"{r['stage']}={r['ok']}" for r in recs))

    # SNS 가 skipped(대표 06:29 실측: skipped_ai_review) → X + 사유·decision
    r2 = T.stage_records(_row_uploaded(), HUB_OK, SNS_SKIPPED, now=now)
    sns2 = [r for r in r2 if r["stage"] == "sns"][0]
    check("stage_records: SNS skipped → ok False · decision·사유 기록 · posted_url 없음",
          sns2["ok"] is False and sns2["detail"]["decision"] == "skipped_ai_review" and sns2["evidence_url"] == ""
          and "구매 유도" in " ".join(sns2["detail"]["issues"]), json.dumps(sns2["detail"], ensure_ascii=False)[:120])

    # 2026-12-26 IR — 쇼핑 2채널 SNS 완료 기준: Threads 성공 AND Instagram 릴스 성공 둘 다일 때만 O (허위 완료 차단)
    r_to = T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED[:1], now=now)   # threads posted 만
    sns_to = {x["platform"]: x for x in r_to if x["stage"] == "sns"}
    check("stage_records IR: threads 만 posted → 두 행 모두 X · 사유 'threads OK / instagram 미게시(기록 없음)'",
          len(sns_to) == 2 and all(x["ok"] is False and x["evidence_url"] == "" for x in sns_to.values())
          and sns_to["threads"]["detail"]["note"] == "threads OK / instagram 미게시(기록 없음)"
          and sns_to["instagram"]["detail"]["note"] == "threads OK / instagram 미게시(기록 없음)"
          and sns_to["threads"]["detail"]["platforms"] == {"threads": True, "instagram": False},
          json.dumps(sns_to.get("threads", {}).get("detail", {}), ensure_ascii=False)[:160])
    r_ig = T.stage_records(_row_uploaded(), HUB_OK, [SNS_IG_ROW], now=now)    # instagram 만 posted
    sns_ig = {x["platform"]: x for x in r_ig if x["stage"] == "sns"}
    check("stage_records IR: instagram 만 posted → 두 행 모두 X · 사유 'threads 미게시(기록 없음) / instagram OK'",
          len(sns_ig) == 2 and all(x["ok"] is False for x in sns_ig.values())
          and sns_ig["instagram"]["detail"]["note"] == "threads 미게시(기록 없음) / instagram OK"
          and sns_ig["instagram"]["detail"]["platforms"] == {"threads": False, "instagram": True},
          json.dumps(sns_ig.get("instagram", {}).get("detail", {}), ensure_ascii=False)[:160])
    ig_fail = dict(SNS_IG_ROW, id="sns-ig-x", status="failed", posted_url="",
                   evidence={"video_id": "B6jBVO6RQOw", "error": "status: ERROR: bad video"})
    r_if = T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED[:1] + [ig_fail], now=now)
    sns_if = {x["platform"]: x for x in r_if if x["stage"] == "sns"}
    check("stage_records IR: threads OK + instagram failed → X · 사유 'threads OK / instagram 미게시(failed)'",
          all(x["ok"] is False for x in sns_if.values())
          and sns_if["threads"]["detail"]["note"] == "threads OK / instagram 미게시(failed)"
          and sns_if["instagram"]["detail"]["status"] == "failed",
          sns_if.get("threads", {}).get("detail", {}).get("note", ""))
    r_any = T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED, now=now)
    sns_any = {x["platform"]: x for x in r_any if x["stage"] == "sns"}
    check("stage_records IR: threads+instagram 둘 다 posted → 두 행 모두 O · 각자 permalink 가 evidence_url · note 빈 값",
          sns_any["threads"]["ok"] is True and sns_any["instagram"]["ok"] is True
          and sns_any["threads"]["evidence_url"] == "https://www.threads.com/@comma.seat/post/abc"
          and sns_any["instagram"]["evidence_url"] == "https://www.instagram.com/reel/T1/"
          and sns_any["threads"]["detail"]["note"] == "" and sns_any["instagram"]["detail"]["note"] == "",
          json.dumps({k: (v["ok"], v["evidence_url"]) for k, v in sns_any.items()}, ensure_ascii=False))

    # 미업로드(폐기) 행 — 업로드·예약·고정댓글 X, 허브 없음 X, SNS 없음 X
    row0 = {"id": "a38f8541-6c2c-44a9-bd1b-1da93fd1759c", "channel": "commafinds", "title": "25,600원 카본 플레이트 러닝화",
            "upload_status": "", "upload_video_id": "", "upload_url": "", "uploaded_at": "",
            "meta": {"link": "https://ko.aliexpress.com/item/1005013807975609.html",
                     "cabinet": {"page_id": "43f670c1-3c75-8128-ba46-f038b23541ad"}}}
    r3 = T.stage_records(row0, {}, [])
    by3 = {r["stage"]: r for r in r3}
    row_mix = _row_uploaded(); row_mix["meta"]["link"] = "https://s.click.aliexpress.com/e/_c38qOY8t"   # 국내 채널에 알리 링크
    mix = {r["stage"]: r for r in T.stage_records(row_mix, HUB_OK, SNS_POSTED, now=now)}
    row_cf = _row_uploaded(); row_cf["channel"] = "commafinds"; row_cf["meta"]["link"] = "https://s.click.aliexpress.com/e/_c38qOY8t"
    cf = {r["stage"]: r for r in T.stage_records(row_cf, HUB_OK, SNS_POSTED, now=now)}
    check("stage_records v1.1: 제휴 링크는 채널-몰 짝까지 — comma+알리 링크 → X(채널-몰 짝 불일치) · commafinds+s.click → O",
          mix["affiliate_link"]["ok"] is False and "채널-몰 짝 불일치" in mix["affiliate_link"]["detail"]["note"]
          and cf["affiliate_link"]["ok"] is True, f"{mix['affiliate_link']['ok']}/{mix['affiliate_link']['detail']['note'][:40]}")
    check("stage_records: 미업로드(폐기) 행 — 제휴 링크 X(추적 링크 아님) · 업로드·예약·고정댓글·허브·SNS 모두 X + 사유",
          by3["affiliate_link"]["ok"] is False and by3["youtube_upload"]["ok"] is False
          and by3["schedule_publish"]["ok"] is False and by3["pinned_comment"]["ok"] is False
          and by3["hub_register"]["ok"] is False and by3["sns"]["ok"] is False
          and "제휴 추적 링크 아님" in by3["affiliate_link"]["detail"]["note"]
          and "SNS 게시 기록 없음" in by3["sns"]["detail"]["note"])

    # 예약 공개 시각이 아직 안 지났으면 due_passed False (O 는 유지)
    early = T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED,
                            now=datetime(2026, 12, 25, 6, 30, 0, tzinfo=T.KST))
    sp = [r for r in early if r["stage"] == "schedule_publish"][0]
    check("stage_records: 예약 공개 시각 전이면 due_passed=False (O 는 유지)", sp["ok"] is True and sp["detail"]["due_passed"] is False)


def test_hub_cross_match():
    """2026-12-25 PH — 자체 허브 slug 교차 매칭: 허브가 캐비넷 slug('cab-…')가 아닌 기존 행 slug
    ('comma-crnk-pickleball')로 올라간 상품도 같은 채널·같은 제휴 링크(정규화 비교)로 완료 판정."""
    from datetime import datetime
    now = datetime(2026, 12, 25, 8, 0, 0, tzinfo=T.KST)
    crnk = {"slug": "comma-crnk-pickleball", "channel": "comma", "active": True,
            "affiliate_url": "https://link.coupang.com/a/jKNkwcK1me", "updated_at": "2026-12-25 06:44:45+00"}
    url_map = {"comma": {"link.coupang.com/a/jKNkwcK1me": crnk}}

    h = {x["stage"]: x for x in T.stage_records(_row_uploaded(), {}, SNS_POSTED,
                                                now=now, hub_url_map=url_map)}["hub_register"]
    check("허브 교차 매칭(PH): slug(cab-…)가 없어도 같은 채널·같은 제휴 링크(정규화)로 맞춘다 → ok True · evidence_id=실제 허브 slug · 근거 URL ?p=comma-crnk-pickleball · matched_by=link",
          h["ok"] is True and h["evidence_id"] == "comma-crnk-pickleball"
          and h["evidence_url"] == "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma&p=comma-crnk-pickleball"
          and h["evidence_at"].startswith("2026-12-25T06:44:45") and h["detail"]["matched_by"] == "link"
          and h["detail"]["cabinet_slug"] == SLUG and h["detail"]["note"] == "",
          json.dumps({k: h[k] for k in ("ok", "evidence_id", "evidence_url", "detail")}, ensure_ascii=False)[:160])

    h2 = {x["stage"]: x for x in T.stage_records(_row_uploaded(), HUB_OK, SNS_POSTED,
                                                 now=now, hub_url_map=url_map)}["hub_register"]
    check("허브 교차 매칭(PH): slug 로 먼저 맞으면 slug 우선(matched_by=slug · evidence_id=cab-… · 같은 채널 링크 색인 무시)",
          h2["ok"] is True and h2["evidence_id"] == SLUG and h2["detail"]["matched_by"] == "slug", str(h2["detail"])[:120])

    dead = dict(crnk, slug="comma-old", active=False)
    h3 = {x["stage"]: x for x in T.stage_records(_row_uploaded(), {}, SNS_POSTED,
                                                 now=now, hub_url_map={"comma": {"link.coupang.com/a/jKNkwcK1me": dead}})}["hub_register"]
    check("허브 교차 매칭(PH): 같은 링크라도 active=False(내려간 행)면 ok False · 근거 URL 빈 값 · 증거 ID 는 그 행 slug",
          h3["ok"] is False and h3["evidence_url"] == "" and h3["evidence_id"] == "comma-old" and h3["evidence_at"] == "",
          json.dumps({k: h3[k] for k in ("ok", "evidence_id", "evidence_url")}, ensure_ascii=False))

    h4 = {x["stage"]: x for x in T.stage_records(_row_uploaded(), {}, SNS_POSTED,
                                                 now=now, hub_url_map={"commafinds": {"link.coupang.com/a/jKNkwcK1me": crnk}})}["hub_register"]
    check("허브 교차 매칭(PH): 같은 링크라도 다른 채널 색인이면 맞추지 않는다 → ok False(허브 미등록)",
          h4["ok"] is False and "허브 미등록" in h4["detail"]["note"], str(h4["detail"])[:120])

    row_orig = _row_uploaded()
    row_orig["meta"]["link"] = "https://www.coupang.com/vp/products/1"
    h5 = {x["stage"]: x for x in T.stage_records(row_orig, {}, SNS_POSTED,
                                                 now=now, hub_url_map={"comma": {"www.coupang.com/vp/products/1": crnk}})}["hub_register"]
    check("허브 교차 매칭(PH): 제휴 추적 링크가 아닌 원본 링크는 링크로 맞추지 않는다 → ok False",
          h5["ok"] is False and h5["detail"]["matched_by"] == "", str(h5["detail"])[:120])

    nocab = _row_uploaded()
    nocab["meta"].pop("cabinet", None)
    h6 = {x["stage"]: x for x in T.stage_records(nocab, {}, SNS_POSTED,
                                                 now=now, hub_url_map=url_map)}["hub_register"]
    check("허브 교차 매칭(PH): 캐비넷 상품이 아닌 행(slug 없음)은 링크로 맞추지 않는다 → ok False · matched_by '' · 캐비넷 상품 아님",
          h6["ok"] is False and h6["detail"]["matched_by"] == "" and h6["detail"]["note"] == "캐비넷 상품 아님"
          and h6["evidence_id"] == "", str(h6["detail"])[:120])

    # v1.1(뮤즈 TASK-214 필수 보완 1): 비활성 slug 행이 활성 링크 행을 가리지 않는다
    dead_slug = {"slug": SLUG, "channel": "comma", "active": False, "affiliate_url": "", "updated_at": "2026-12-20 00:00:00+00"}
    h7 = {x["stage"]: x for x in T.stage_records(_row_uploaded(), {SLUG: dead_slug}, SNS_POSTED,
                                                 now=now, hub_url_map=url_map)}["hub_register"]
    check("허브 교차 매칭 v1.1(뮤즈 TASK-214): 캐비넷 slug 행이 내려갔어도(active=false) 같은 링크의 활성 행이 있으면 그 행으로 완료(ok True · matched_by=link · evidence_id=comma-crnk-pickleball)",
          h7["ok"] is True and h7["evidence_id"] == "comma-crnk-pickleball" and h7["detail"]["matched_by"] == "link"
          and h7["evidence_url"].endswith("?ch=comma&p=comma-crnk-pickleball"), json.dumps(h7["detail"], ensure_ascii=False)[:160])

    check("_url_key(PH): 스킴·호스트 대소문자·쿼리·조각·끝 슬래시 무시 · 경로 대소문자 유지 · 경로 없으면 ''",
          T._url_key("https://link.coupang.com/a/jKNkwcK1me") == "link.coupang.com/a/jKNkwcK1me"
          and T._url_key("  HTTPS://Link.Coupang.com/a/jKNkwcK1me/?utm=1#x ") == "link.coupang.com/a/jKNkwcK1me"
          and T._url_key("link.coupang.com/a/jKNkwcK1me/") == "link.coupang.com/a/jKNkwcK1me"
          and T._url_key("https://link.coupang.com/a/jknkwck1me") == "link.coupang.com/a/jknkwck1me"
          and T._url_key("https://...") == "" and T._url_key("") == "" and T._url_key("https://link.coupang.com/") == "")

    # reconcile 끝-끝: 실측 읽기에 affiliate_url 이 들어오고, 링크가 같은 기존 행이 있으면 hub_register 가 O 로 기록된다
    class DBR:
        def __init__(self, out):
            self.sqls, self.out = [], out

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.out}]
            return [{"id": "row-1"}]

    rev = {"id": RID, "channel": "comma", "title": "패들", "upload_status": "uploaded", "upload_video_id": "B6jBVO6RQOw",
           "upload_url": "https://www.youtube.com/shorts/B6jBVO6RQOw", "uploaded_at": "2026-12-24 21:29:39.457367+00",
           "meta": {"link": "https://link.coupang.com/a/jKNkwcK1me",
                    "cabinet": {"page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c"}}}
    db = DBR({"reviews": [rev], "hubs": [crnk], "sns": []})
    T.reconcile(db)
    rd_sql = db.sqls[0] if db.sqls else ""
    wr_sql = db.sqls[1] if len(db.sqls) > 1 else ""
    i = wr_sql.find('"stage": "hub_register"')
    j = wr_sql.find('"stage": "sns"', i) if i >= 0 else -1
    hub_chunk = wr_sql[i:j] if (i >= 0 and j > i) else (wr_sql[i:i + 400] if i >= 0 else "")
    check("reconcile PH: 허브 읽기에 affiliate_url 포함 · active 우선 정렬 · 링크가 같은 기존 행이 있으면 hub_register ok true(evidence comma-crnk-pickleball · 허브 미등록 아님)",
          "affiliate_url" in rd_sql and "json_agg(row_to_json(p) order by p.active desc, p.updated_at desc nulls last, p.slug)" in rd_sql
          and '"ok": true' in hub_chunk and "comma-crnk-pickleball" in hub_chunk and "허브 미등록" not in hub_chunk,
          hub_chunk[:200])


def test_helpers():
    ok = (T._iso_norm("2026-12-24 21:29:39.4+00") == "2026-12-24T21:29:39.4+00:00"
          and T._iso_norm("2026-12-25T06:59:32.047029+09:00") == "2026-12-25T06:59:32.047029+09:00"
          and T._iso_norm("") == ""
          and T._is_tracking_link("https://link.coupang.com/a/x") is True
          and T._is_tracking_link("https://www.coupang.com/vp/products/1") is False
          and T.hub_slug_of({"hub": {"slug": "cab-x"}}) == "cab-x"
          and T.hub_slug_of({"cabinet": {"page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c"}}) == SLUG)
    check("도우미: 시각 정규화 · 제휴 추적 링크 판별 · 허브 slug(meta.hub 우선, 없으면 캐비넷 page_id) · 인포크 링크 키(_link_key) 제거", ok and not hasattr(T, "_link_key"))


def test_record_and_sync():
    class DB:
        def __init__(self, out=None, fail=False):
            self.sqls, self.out, self.fail = [], out, fail

        def q(self, sql):
            self.sqls.append(sql)
            if self.fail:
                raise RuntimeError("db down")
            if sql.strip().startswith("select"):
                return [{"rows": self.out or []}]
            return [{"id": "row-1"}]

    db = DB()
    ok1 = T.record_stage(db, RID, "youtube_upload", True, channel="comma", title="t", video_id="B6jBVO6RQOw",
                         video_url="https://www.youtube.com/shorts/B6jBVO6RQOw", evidence_id="B6jBVO6RQOw",
                         evidence_at="2026-12-24 21:29:39.457367+00", detail={"upload_status": "uploaded"})
    sql = db.sqls[0] if db.sqls else ""
    ok_sql = ("insert into public.pipeline_tracking" in sql and "on conflict (mp4_review_id, stage, platform) do update" in sql
              and "jsonb_to_recordset(" in sql and '"stage": "youtube_upload"' in sql and '"ok": true' in sql
              and "evidence_at timestamptz" in sql and "::uuid" in sql
              and "where public.pipeline_tracking.ok is distinct from excluded.ok" in sql
              and "or public.pipeline_tracking.detail is distinct from excluded.detail" in sql)
    bad_stage = T.record_stage(DB(), RID, "unknown_stage", True)
    bad_err = T.record_stage(DB(fail=True), RID, "sns", False, platform="threads")
    check("record_stage PTR: 일괄 upsert SQL(키 mp4_review_id·stage·platform · jsonb_to_recordset 1쿼리 · 값이 바뀐 행만 갱신하는 WHERE 가드) · 모르는 단계 False · DB 오류여도 예외 없이 False",
          ok1 and ok_sql and bad_stage is False and bad_err is False, sql[:80])

    class DB_nochange(DB):
        def q(self, sql):
            self.sqls.append(sql)
            if "insert into public.pipeline_tracking" in sql:   # 2026-12-25 SHP — _upsert_records 는 CTE(with …) 한 문장
                return []      # WHERE 가드에 걸려 갱신 행 없음(값 동일)
            return [{"rows": []}]

    chk = T.record_stage(DB_nochange(), RID, "sns", True, platform="threads")
    check("record_stage v1.1: 값이 그대로면(on conflict … where 불일치 없음) 갱신 행 0 → ok False(변경 없음으로 처리)",
          chk is False)

    # 노션 동기화 — env 없으면 생략, 있으면 /pages POST + notion_page_id 저장
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": ""}):
        r_no = T.sync_notion(DB())
    calls = []

    def fake_notion(method, path, body=None):
        calls.append((method, path, body))
        return {"id": "notion-page-1"}

    rows = [{"id": "11111111-1111-1111-1111-111111111111", "channel": "comma", "title": "패들 세트", "stage": "hub_register",
             "platform": "", "ok": True, "evidence_url": "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma&p=" + SLUG,
             "evidence_id": SLUG, "evidence_at": "2026-12-25T07:00:00+00:00", "detail": {"note": ""}}]
    db2 = DB(out=rows)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", fake_notion):
        r_ok = T.sync_notion(db2)
    body = calls[0][2] if calls else {}
    props = (body or {}).get("properties", {})
    upd = [s for s in db2.sqls if "update public.pipeline_tracking" in s and "jsonb_to_recordset" in s]
    sel_sql = next((s for s in db2.sqls if "from public.pipeline_tracking" in s), "")
    check("sync_notion PTR: NOTION_TRACKING_DB_ID 없으면 생략 · 새 행은 POST /pages 로 생성(parent database_id·이름·단계·결과·증거 URL·시각) 후 만든 직후 표시(1쿼리)",
          r_no.get("skipped") is True and r_ok.get("ok") is True and r_ok.get("synced") == 1 and r_ok.get("marked") == 1 and r_ok.get("unmarked") == 0
          and calls and calls[0][0] == "POST" and calls[0][1] == "/pages"
          and (body.get("parent") or {}).get("database_id") == "db-1234"
          and props.get("이름", {}).get("title") and "[O]" in props["이름"]["title"][0]["text"]["content"]
          and props.get("단계", {}).get("rich_text", [{}])[0].get("text", {}).get("content") == "자체 허브 등록"
          and props.get("결과", {}).get("rich_text", [{}])[0].get("text", {}).get("content") == "O"
          and (props.get("증거 URL") or {}).get("url", "").startswith("https://fishboy917.github.io/")
          and (props.get("시각") or {}).get("date", {}).get("start") == "2026-12-25T07:00:00+00:00"
          and len(upd) == 1 and '"page_id": "notion-page-1"' in upd[0] and "notion_synced_at = now()" in upd[0]
          and "coalesce(nullif(x.page_id, ''), t.notion_page_id)" in upd[0],
          f"synced={r_ok.get('synced')} marked={r_ok.get('marked')} props={list(props)[:6]}")

    # v1.1(뮤즈 TASK-189 필수 보완 1) — 대상 조회: 미생성 행 + 변경된 행(notion_synced_at < updated_at) · 오래된 것부터
    check("sync_notion v1.1 대상 조회: 노션 행 없는 행 or 변경된 행(notion_synced_at < updated_at) · updated_at 오름차순(오래된 것부터)",
          "coalesce(notion_page_id,'') = '' or notion_synced_at is null or notion_synced_at < updated_at" in sel_sql
          and "order by updated_at asc" in sel_sql, sel_sql[:160])

    # 이미 노션 행이 있는데 값이 바뀐 행(X→O) → POST 가 아니라 PATCH 로 갱신
    calls2 = []

    def fake_notion2(method, path, body=None):
        calls2.append((method, path, body))
        return {"id": "notion-page-1"}

    rows_changed = [{"id": "22222222-2222-2222-2222-222222222222", "channel": "commafinds", "title": "러닝화",
                     "stage": "sns", "platform": "threads", "ok": True, "evidence_url": "https://www.threads.com/@x/post/1",
                     "evidence_id": "sns-9", "evidence_at": "2026-12-25T08:00:00+09:00",
                     "detail": {"status": "posted"}, "notion_page_id": "notion-page-1"}]
    db3 = DB(out=rows_changed)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", fake_notion2):
        r_patch = T.sync_notion(db3)
    p_upd = [s for s in db3.sqls if "update public.pipeline_tracking" in s]
    check("sync_notion PTR: X→O 로 바뀐 행(notion_page_id 있음) → PATCH /pages/{id} 로 속성 갱신(결과 O) + page_id 빈 값은 기존 notion_page_id 유지 · notion_synced_at 기록(POST 0)",
          r_patch.get("synced") == 1 and r_patch.get("marked") == 1 and r_patch.get("unmarked") == 0 and len(calls2) == 1 and calls2[0][0] == "PATCH"
          and calls2[0][1] == "/pages/notion-page-1"
          and calls2[0][2]["properties"]["결과"]["rich_text"][0]["text"]["content"] == "O"
          and len(p_upd) == 1 and '"page_id": ""' in p_upd[0] and "notion_synced_at = now()" in p_upd[0]
          and "coalesce(nullif(x.page_id, ''), t.notion_page_id)" in p_upd[0],
          f"{calls2[0][0] if calls2 else None} {calls2[0][1] if calls2 else ''}")

    # v1.2(뮤즈 TASK-190 필수 보완 2) — O→X 로 바뀐 행 PATCH: 증거 URL·시각을 null 로 명시해 비운다
    calls3 = []

    def fake_notion3(method, path, body=None):
        calls3.append((method, path, body))
        return {"id": "notion-page-1"}

    rows_o2x = [{"id": "33333333-3333-3333-3333-333333333333", "channel": "comma", "title": "패들 세트",
                 "stage": "hub_register", "platform": "", "ok": False, "evidence_url": "", "evidence_id": "",
                 "evidence_at": None, "detail": {"note": "허브 미등록"}, "notion_page_id": "notion-page-1"}]
    db4 = DB(out=rows_o2x)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", fake_notion3):
        r_o2x = T.sync_notion(db4)
    p3 = calls3[0][2]["properties"] if calls3 else {}
    check("sync_notion v1.2: O→X 로 바뀐 행 PATCH 에서 '증거 URL'·'시각' 을 null 로 비운다 · 결과 X",
          r_o2x.get("synced") == 1 and calls3 and calls3[0][0] == "PATCH"
          and p3.get("증거 URL") == {"url": None} and p3.get("시각") == {"date": None}
          and p3.get("결과", {}).get("rich_text", [{}])[0].get("text", {}).get("content") == "X",
          f"{p3.get('증거 URL')} {p3.get('시각')}")

    # 비고: schedule_publish 는 '예약 설정 완료' 임을 적는다
    sch = T._notion_props({"stage": "schedule_publish", "title": "t", "detail": {"due_passed": True}}, "쉼표의자리", "예약 공개", True)
    note_txt = (sch.get("비고") or {}).get("rich_text", [{}])[0].get("text", {}).get("content", "")
    check("_notion_props v1.1 비고: 예약 공개는 '예약 공개 설정 · 공개 시각 경과' 로 적어 실제 공개와 구분", "예약 공개 설정" in note_txt and "경과" in note_txt, note_txt)
    np_ig = T._notion_props({"stage": "sns", "platform": "instagram", "title": "t", "detail": {}}, "쉼표의자리", "SNS 게시", True)
    nm = (np_ig.get("이름") or {}).get("title", [{}])[0].get("text", {}).get("content", "")
    check("_notion_props IR: platform 있으면 이름에 플랫폼 한글(스레드·인스타그램)을 붙여 행 구분 · 단계는 'SNS 게시' 그대로",
          "SNS 게시(인스타그램)" in nm and "[O]" in nm
          and (np_ig.get("단계") or {}).get("rich_text", [{}])[0].get("text", {}).get("content") == "SNS 게시", nm)


def test_tick_and_wiring():
    T._LAST_TICK["at"] = 0.0
    calls = []
    with patch.object(T, "reconcile", lambda db, **k: (calls.append("reconcile") or {"rows": 1, "records": 6})), \
         patch.object(T, "sync_notion", lambda db, **k: (calls.append("notion") or {"synced": 0})):
        a = T.tick(object(), now=1000.0)
        b = T.tick(object(), now=1001.0)
        c = T.tick(object(), now=1000.0 + T.TICK_INTERVAL_S + 1)
    check("tick: TICK_INTERVAL_S(180초) 간격 게이트 — 첫 호출 reconcile+notion · 1초 뒤 생략 · 181초 뒤 다시 실행",
          "reconcile" in a and "notion" in a and b == {"skipped": True} and "reconcile" in c and calls.count("reconcile") == 2)

    import mw_routines as R
    src = inspect.getsource(R.tick)
    check("mw_routines.tick: mw_pipeline_track.tick(db) 호출 연결(180초 게이트는 모듈 안)",
          "from mw_pipeline_track import tick as tick_pipeline_track" in src and "tick_pipeline_track(db)" in src)

    p = ROOT / "sql" / "2026-12-25_0730_pipeline_tracking.sql"
    sql = p.read_text(encoding="utf-8") if p.is_file() else ""
    ok_sql = (p.is_file() and "create table if not exists public.pipeline_tracking" in sql
              and "unique (mp4_review_id, stage, platform)" in sql
              and all(s in sql for s in ("affiliate_link", "youtube_upload", "schedule_publish", "pinned_comment",
                                          "hub_register", "sns"))
              and "enable row level security" in sql and "service_role" in sql and "되돌리기" in sql)
    check("초기 SQL(이력 2026-12-25_0730): pipeline_tracking 테이블 · (mp4_review_id, stage, platform) unique · RLS · 되돌리기", ok_sql)

    q = ROOT / "sql" / "2026-12-25_1800_inpock_removal.sql"
    qsql = q.read_text(encoding="utf-8") if q.is_file() else ""
    ok_ip = (q.is_file()
             and "delete from public.pipeline_tracking where stage = 'inpock'" in qsql
             and "drop constraint if exists pipeline_tracking_stage_check" in qsql
             and "check (stage in ('affiliate_link','youtube_upload','schedule_publish','pinned_comment','hub_register','sns'))" in qsql
             and "update public.schedule_plan set enabled = false" in qsql and "where slot_key = 'partner-2045'" in qsql
             and "create or replace function public.get_channel_counts()" in qsql
             and "affiliate_platform = 'coupang'" in qsql and "affiliate_platform = 'aliexpress'" in qsql
             and "drop column if exists inpock_compatible" in qsql and "되돌리기" in qsql)
    check("SQL 카드(신규 IP): 인포크 제거 — inpock 행 삭제 · CHECK 6단계 · partner-2045 비활성 · get_channel_counts() 자체 허브 집계 · inpock_compatible 컬럼 삭제 · 되돌리기", ok_ip)

    reconcile_src = inspect.getsource(T.reconcile)
    check("reconcile: 실측 결과 행(mp4_reviews · commerce_products · sns_logs)을 다시 읽어 O/X 를 만든다 — channel_counts·inpock 잔존 0",
          all(x in reconcile_src for x in ("public.mp4_reviews", "public.commerce_products",
                                            "public.sns_logs", "stage_records("))
          and "channel_counts" not in reconcile_src and "inpock" not in reconcile_src)


def test_batch_429_guard():
    """2026-12-25 PTR — HTTP 429 긴급 소패치: 틱당 쿼리 수(140건 → 120건 upsert 1쿼리 · 새 행은 만든 직후 표시 · PATCH 행은 루프 끝 1쿼리)."""
    class DBB:
        def __init__(self, out=None):
            self.sqls, self.out = [], out

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.out if self.out is not None else []}]
            if "update public.pipeline_tracking" in sql:
                return [{"id": "row-%d" % i} for i in range(sql.count('"page_id":'))]
            return [{"id": "row-1"}]

    records = []
    for i in range(20):
        rid = "%08d-1111-1111-1111-111111111111" % i
        row = {"id": rid, "channel": "comma", "title": "상품 %d" % i, "upload_video_id": "VID%02d" % i,
               "upload_url": "https://www.youtube.com/shorts/VID%02d" % i, "upload_status": "uploaded",
               "uploaded_at": "2026-12-24 21:29:39.457367+00", "meta": {}}
        for rec in T.stage_records(row, {}, []):
            records.append(T._stage_row(rid, row, rec))
    db = DBB()
    n = T._upsert_records(db, records)
    sql = db.sqls[0] if db.sqls else ""
    check("PTR 일괄 upsert: 120건(20편×6단계) → 쿼리 1회 · jsonb_to_recordset 1개 · 120레코드 전부 payload",
          len(db.sqls) == 1 and n == 1 and "jsonb_to_recordset(" in sql and sql.count('"mp4_review_id":') == 120
          and "on conflict (mp4_review_id, stage, platform) do update" in sql,
          "%d쿼리 · %d건" % (len(db.sqls), sql.count('"mp4_review_id":')))

    dup = [records[0], dict(records[0], title="나중 값")]
    db2 = DBB()
    T._upsert_records(db2, dup)
    s2 = db2.sqls[0] if db2.sqls else ""
    check("PTR 일괄 upsert: 같은 키(mp4_review_id·stage·platform) 중복 → 1건으로 합침(마지막 값) · 빈 목록은 쿼리 0",
          len(db2.sqls) == 1 and s2.count('"mp4_review_id":') == 1 and "나중 값" in s2
          and T._upsert_records(DBB(), []) == 0)

    rev = {"id": RID, "channel": "comma", "title": "패들", "upload_status": "uploaded", "upload_video_id": "B6jBVO6RQOw",
           "upload_url": "https://www.youtube.com/shorts/B6jBVO6RQOw", "uploaded_at": "2026-12-24 21:29:39.457367+00",
           "meta": {"link": "https://link.coupang.com/a/jKNkwcK1me",
                    "cabinet": {"page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c"}}}
    ev = {"reviews": [rev], "hubs": [], "sns": []}
    db3 = DBB(out=ev)
    res = T.reconcile(db3)
    read_sql = db3.sqls[0] if db3.sqls else ""
    write_sql = db3.sqls[1] if len(db3.sqls) > 1 else ""
    check("reconcile PTR: 실측 3종 1쿼리 읽기(json_build_object — mp4_reviews·commerce_products·sns_logs · channel_counts 없음) + 일괄 upsert 1쿼리 = 총 2쿼리 · records=실제 변경 수(기존 뜻)",
          len(db3.sqls) == 2 and all(x in read_sql for x in ("public.mp4_reviews", "public.commerce_products",
                                                            "public.sns_logs"))
          and "channel_counts" not in read_sql and "inpock" not in read_sql
          and "json_build_object(" in read_sql and "insert into public.pipeline_tracking" in write_sql
          and res == {"rows": 1, "records": 1, "attempted": 6}, "%d쿼리 %s" % (len(db3.sqls), res))

    calls = []

    def fake_notion(method, path, body=None):
        calls.append((method, path, body))
        return {"id": "page-%d" % len(calls)}

    rows = [{"id": "%08d-2222-2222-2222-222222222222" % i, "channel": "comma", "title": "t%d" % i, "stage": "hub_register",
             "platform": "", "ok": True, "evidence_url": "", "evidence_id": "", "evidence_at": None,
             "detail": {}, "notion_page_id": ""} for i in range(25)]
    db4 = DBB(out=rows)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", fake_notion):
        r4 = T.sync_notion(db4)
    upd = [s for s in db4.sqls if "update public.pipeline_tracking" in s]
    check("sync_notion PTR: 새 행 25행 = DB 26쿼리(대상 조회 1 + 만든 직후 표시 25) · 노션 POST 25회 · 25페이지 id 모두 그 자리에서 표시",
          len(db4.sqls) == 26 and len(upd) == 25 and len(calls) == 25 and r4.get("synced") == 25 and r4.get("marked") == 25
          and r4.get("unmarked") == 0 and all(('"page_id": "page-%d"' % i) in upd[i - 1] for i in range(1, 26)),
          "%d쿼리 %s" % (len(db4.sqls), r4))

    rows_patch = [dict(r, notion_page_id="notion-page-%d" % (i + 1)) for i, r in enumerate(rows)]
    db5 = DBB(out=rows_patch)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", lambda m, p, b=None: {"id": "x"}):
        r5 = T.sync_notion(db5)
    check("sync_notion PTR: 기존 노션 행 25행(PATCH) = DB 2쿼리(대상 조회 1 + 루프 끝 일괄 표시 1) · page_id 빈 값 유지 · 표시가 실패해도 다시 PATCH 는 멱등",
          len(db5.sqls) == 2 and r5.get("synced") == 25 and r5.get("marked") == 25 and r5.get("unmarked") == 0
          and '"page_id": ""' in [s for s in db5.sqls if "update public.pipeline_tracking" in s][0],
          "%d쿼리 %s" % (len(db5.sqls), r5))

    class DBFailFirst(DBB):
        def __init__(self, out=None):
            super().__init__(out)
            self.upd_fail = 1

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.out if self.out is not None else []}]
            if "update public.pipeline_tracking" in sql and self.upd_fail > 0:
                self.upd_fail -= 1
                raise RuntimeError("HTTP 429")
            if "update public.pipeline_tracking" in sql:
                return [{"id": "row-%d" % i} for i in range(sql.count('"page_id":'))]
            return [{"id": "row-1"}]

    rows1 = [dict(rows[0], id="99999999-9999-4999-8999-999999999999")]
    db6 = DBFailFirst(out=rows1)
    calls6 = []

    def fake_notion6(method, path, body=None):
        calls6.append((method, path, body))
        return {"id": "page-77"}

    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", fake_notion6):
        r6 = T.sync_notion(db6)
    upd6 = [s for s in db6.sqls if "update public.pipeline_tracking" in s]
    check("sync_notion PTR v1.1: 새 행 표시가 1차에 실패해도 루프 끝 일괄 표시에서 재시도 → notion_page_id 기록 · POST 1회(다음 틱 중복 POST 0)",
          len(calls6) == 1 and len(upd6) == 2 and '"page_id": "page-77"' in upd6[1]
          and r6.get("synced") == 1 and r6.get("marked") == 1 and r6.get("unmarked") == 0,
          "%s upd=%d" % (r6, len(upd6)))

    class DBAlwaysFail(DBB):
        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": self.out if self.out is not None else []}]
            raise RuntimeError("HTTP 500")

    db7 = DBAlwaysFail(out=rows1)
    with patch.dict(os.environ, {"NOTION_TRACKING_DB_ID": "db-1234"}), patch.object(T, "_notion_call", lambda m, p, b=None: {"id": "page-77"}):
        r7 = T.sync_notion(db7)
    check("sync_notion PTR v1.1: 표시가 끝내 실패하면 synced 1 ≠ marked 0 · unmarked 1 로 반환(조용히 성공으로 세지 않음)",
          r7.get("synced") == 1 and r7.get("marked") == 0 and r7.get("unmarked") == 1, str(r7))

    bad_ts = T._stage_row(RID, {"channel": "comma", "title": "t"},
                          {"stage": "youtube_upload", "ok": True, "evidence_at": "not-a-date"})
    good_ts = T._stage_row(RID, {"channel": "comma", "title": "t"},
                           {"stage": "youtube_upload", "ok": True, "evidence_at": "2026-12-24 21:29:39.457367+00"})
    check("PTR 일괄 upsert: 잘못된 시각 1건이 배치 전체를 실패시키지 않게 _stage_row 가 evidence_at 을 None 으로 — 정상 ISO 는 그대로",
          bad_ts["evidence_at"] is None and good_ts["evidence_at"] == "2026-12-24T21:29:39.457367+00:00",
          "%s / %s" % (bad_ts["evidence_at"], good_ts["evidence_at"]))

    check("PTR 상수: TICK_INTERVAL_S 180초 유지 — 정상 틱 3~4쿼리 = 1~1.3쿼리/분(한도 120요청/분의 약 1%)", T.TICK_INTERVAL_S == 180)


def test_sns_placeholder_prune():
    """2026-12-25 SHP — 스테일 SNS 빈 플랫폼(platform='') 안내 행 정리: 플랫폼 행(threads)이 생기면 같은 upsert 문(CTE)에서 지운다."""
    class DBP:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return [{"id": "row-1"}]

    db = DBP()
    n = T._upsert_records(db, [{
        "mp4_review_id": RID, "channel": "commafinds", "title": "UGREEN 무선 마우스", "video_id": "SQPVm2diIcI",
        "video_url": "https://www.youtube.com/shorts/SQPVm2diIcI", "stage": "sns", "platform": "threads", "ok": False,
        "evidence_url": "", "evidence_id": "eaf791bd-734c-4d0b-821c-0248b0d7685d", "evidence_at": None,
        "detail": {"status": "skipped", "decision": "skipped_ai_review", "note": "skipped_ai_review"}}])
    sql = db.sqls[0] if db.sqls else ""
    check("PTR 스테일 SNS 정리: 일괄 upsert 1문(CTE) — upsert + 같은 리뷰의 빈 플랫폼 sns 안내 행(platform='') delete · 응답은 upsert 행 id 그대로",
          n == 1 and len(db.sqls) == 1 and sql.startswith("with x as (select * from jsonb_to_recordset(")
          and "ups as (insert into public.pipeline_tracking" in sql and "returning id::text as id)" in sql
          and "del as (delete from public.pipeline_tracking t where t.stage = 'sns' and coalesce(t.platform, '') = ''" in sql
          and "x.stage = 'sns' and coalesce(x.platform, '') <> ''" in sql
          and sql.rstrip().endswith("select id::text as id from ups"), sql[:120])

    db2 = DBP()
    T._upsert_records(db2, [{
        "mp4_review_id": RID, "channel": "comma", "title": "패들", "video_id": "", "video_url": "",
        "stage": "sns", "platform": "", "ok": False, "evidence_url": "", "evidence_id": "", "evidence_at": None,
        "detail": {"note": "SNS 게시 기록 없음"}}])
    s2 = db2.sqls[0] if db2.sqls else ""
    check("PTR 스테일 SNS 정리: 빈 플랫폼 안내 레코드만 보내면 delete 는 platform 있는 같은 리뷰만 지운다(조건 x.platform <> '')",
          "coalesce(x.platform, '') <> ''" in s2 and "\"platform\": \"\"" in s2)


test_stage_records()
test_hub_cross_match()
test_helpers()
test_record_and_sync()
test_tick_and_wiring()
test_batch_429_guard()
test_sns_placeholder_prune()

if fails:
    print("FAIL (%d건 / %d)" % (len(fails), total))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total}")
