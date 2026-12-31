# -*- coding: utf-8 -*-
"""selfcheck_product_pause.py — 2026-12-30 PPAUSE 자체 검증 (일반 상품 제휴 SNS 게시 일시 중지 스위치).

대표님 지시(2026-12-30 02:56): "상품 제휴건은 일단 sns 게시하지 않고 전단지만 게시"
 — 일반 상품 제휴(내수·직구 유튜브 상품 promo)의 Threads + Instagram 게시만 lab_settings
   'sns.product_pause' {"v":1,"paused":true} 로 끈다(전단지·daily/info·유튜브 고정댓글·hub.html 은 그대로).

검증(DB·네트워크·실게시 0 — 가짜 db·가짜 http):
 1) mw_settings.product_sns_pause_state/product_sns_paused — paused/active/unknown(깨진 값·DB 오류·db None → 중지 fail-closed) · 캐시 1회
 2) mw_sns.is_product_ad_row · product_sns_pause_enabled — 상품 광고(ad · 전단지·여행 아님)만 True
 3) mw_sns.run_promo — 중지 중 상품 광고 초안 생략(일상 초안은 그대로 · ad_allowed False · product_paused True · 상품 조회 0) · active 면 기존과 같음
 4) mw_sns.process_promo_followups — 중지 중 쇼핑 2채널 [홍보 후속] 건너뜀(초안 0 · task 표시만) · 비쇼핑 채널은 그대로 · active 면 기존과 같음
 5) mw_sns_post — 후보 SQL(draft·pending·approved) 제외 조건은 중지 때만 · _finish_post 최종 가드 · daily 는 그대로 게시 · 전단지 광고는 제외 대상 아님 · --post CLI 가드
 6) mw_meta_api — reels_candidate_sql(exclude_product=True) 상품 제외 · tick_instagram_reels 중지 중 무게시(후보 SQL + 2차 가드) · 스위치 못 읽으면 중지 · active 면 기존대로 게시
 7) 안전 — 중지 중 외부 게시 호출 0
실패 → print SELFCHECK FAIL + sys.exit(1), 통과 → SELFCHECK OK N/N
"""
import inspect
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

try:  # Windows 콘솔(cp1252)에서 한글 로그 print 가 터지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_settings as MS  # noqa: E402
import mw_sns as S  # noqa: E402
import mw_sns_post as P  # noqa: E402
import mw_meta_api as M  # noqa: E402

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def row_kv(key, value):
    return {"key": key, "value": value}


PAUSE_ON = [row_kv("sns.product_pause", {"v": 1, "paused": True})]
PAUSE_OFF = [row_kv("sns.product_pause", {"v": 1, "paused": False})]
SW_OFF_SNS = [row_kv("post.switches", {"v": 2, "video": False, "sns": False})]


class SetDB:
    """lab_settings 응답용 가짜 DB."""

    def __init__(self, rows=None, boom=False):
        self.rows = rows or []
        self.boom = boom
        self.calls = 0

    def q(self, sql):
        self.calls += 1
        if self.boom:
            raise RuntimeError("lab_settings down")
        return [{"rows": self.rows}]


# ================================================================ 1) mw_settings — 스위치 읽기
try:
    MS.clear_cache()
    db_def = SetDB([])
    st0 = MS.product_sns_pause_state(db_def)
    check("스위치 행 없음(기본) → 'active' · paused False",
          st0 == "active" and MS.product_sns_paused(db_def) is False)

    MS.clear_cache()
    db_on = SetDB(PAUSE_ON)
    check("{\"v\":1,\"paused\":true} → 'paused' · paused True",
          MS.product_sns_pause_state(db_on) == "paused" and MS.product_sns_paused(db_on) is True)
    check("스위치 조회는 60초 캐시 1회", db_on.calls == 1, f"calls={db_on.calls}")

    MS.clear_cache()
    check("{\"v\":1,\"paused\":false} → 'active' · paused False(재개 1줄)",
          MS.product_sns_pause_state(SetDB(PAUSE_OFF)) == "active" and MS.product_sns_paused(SetDB(PAUSE_OFF)) is False)

    MS.clear_cache()
    check("문자열 JSON 도 읽는다",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", "{\"v\":1,\"paused\":true}")])) == "paused")

    MS.clear_cache()
    check("깨진 문자열 → 'unknown' · paused True(fail-closed)",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", "oops")])) == "unknown"
          and MS.product_sns_paused(SetDB([row_kv("sns.product_pause", "oops")])) is True)

    MS.clear_cache()
    check("v 없음(모르는 모양) → 'unknown' · paused True",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", {"paused": True})])) == "unknown"
          and MS.product_sns_paused(SetDB([row_kv("sns.product_pause", {"paused": True})])) is True)

    MS.clear_cache()
    check("v=2(다른 버전) → 'unknown'",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", {"v": 2, "paused": True})])) == "unknown")

    MS.clear_cache()
    check("paused 값이 bool True 가 아니면(문자열 'true') → 'unknown' · paused True(fail-closed — v1.1)",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", {"v": 1, "paused": "true"})])) == "unknown"
          and MS.product_sns_paused(SetDB([row_kv("sns.product_pause", {"v": 1, "paused": "true"})])) is True)
    MS.clear_cache()
    check("paused 값 1(비bool 숫자) → 'unknown' · paused True(fail-closed — v1.1)",
          MS.product_sns_pause_state(SetDB([row_kv("sns.product_pause", {"v": 1, "paused": 1})])) == "unknown"
          and MS.product_sns_paused(SetDB([row_kv("sns.product_pause", {"v": 1, "paused": 1})])) is True)

    MS.clear_cache()
    check("DB 오류 → 'unknown' · paused True(fail-closed)",
          MS.product_sns_pause_state(SetDB(boom=True)) == "unknown" and MS.product_sns_paused(SetDB(boom=True)) is True)

    MS.clear_cache()
    check("db None → 'unknown' · paused True",
          MS.product_sns_pause_state(None) == "unknown" and MS.product_sns_paused(None) is True)

    MS.clear_cache()
    other = [row_kv("post.switches", {"v": 2, "video": True, "sns": True})]
    check("다른 설정 행만 있고 sns.product_pause 없음 → 'active'(기존과 같음)",
          MS.product_sns_pause_state(SetDB(other)) == "active" and MS.product_sns_paused(SetDB(other)) is False)
except Exception as e:  # noqa: BLE001
    check("run-1 mw_settings", False, f"{type(e).__name__}: {e}")

# ================================================================ 2) mw_sns — 상품 광고 행 판별 · 랩퍼
try:
    check("is_product_ad_row: 상품 광고(routine · content_type 없음) True",
          S.is_product_ad_row({"kind": "ad", "source": "routine", "evidence": {}}) is True)
    check("is_product_ad_row: 상품 광고(followup) True",
          S.is_product_ad_row({"kind": "ad", "source": "followup", "evidence": {"run_date": "2026-12-30"}}) is True)
    check("is_product_ad_row: 전단지(source=flyer · content_type flyer) False",
          S.is_product_ad_row({"kind": "ad", "source": "flyer", "evidence": {"content_type": "flyer"}}) is False)
    check("is_product_ad_row: 수동 여행(content_type travel) False",
          S.is_product_ad_row({"kind": "ad", "source": "manual", "evidence": {"content_type": "travel"}}) is False)
    check("is_product_ad_row: routine 이라도 content_type travel 이면 False",
          S.is_product_ad_row({"kind": "ad", "source": "routine", "evidence": {"content_type": "travel"}}) is False)
    check("is_product_ad_row: daily False · kind 없음 False · None False",
          S.is_product_ad_row({"kind": "daily", "source": "routine"}) is False
          and S.is_product_ad_row({}) is False and S.is_product_ad_row(None) is False)

    MS.clear_cache()
    check("product_sns_pause_enabled: paused → True · active → False · boom → True",
          S.product_sns_pause_enabled(SetDB(PAUSE_ON)) is True)
    MS.clear_cache()
    check("product_sns_pause_enabled: active → False", S.product_sns_pause_enabled(SetDB([])) is False)
    MS.clear_cache()
    check("product_sns_pause_enabled: DB 오류 → True(fail-closed)", S.product_sns_pause_enabled(SetDB(boom=True)) is True)
except Exception as e:  # noqa: BLE001
    check("run-2 is_product_ad_row", False, f"{type(e).__name__}: {e}")


# ================================================================ 3) mw_sns.run_promo — 중지 중 상품 광고 초안 생략
class PromoDB:
    """run_promo·process_promo_followups 용 가짜 DB — lab_settings · flyer_items · tasks · sns_logs 응답."""

    def __init__(self, settings=None, tasks=None, boom=False):
        self.settings = settings or []
        self.tasks = tasks or []
        self.boom = boom
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            if self.boom:
                raise RuntimeError("lab_settings down")
            return [{"rows": self.settings}]
        if "from public.flyer_items" in sql:
            return [{"rows": []}]
        if "from public.tasks where title" in sql:
            return [{"rows": self.tasks}]
        if "from public.sns_logs" in sql:
            return [{"rows": []}]
        if "update public.tasks" in sql and "returning id::text as id" in sql:
            return [{"id": "t1"}]
        return []


try:
    calls = {}
    orig = (S.recent_kind_counts, S.check_links, S.generate_daily_drafts, S.pick_ad_product,
            S.generate_ad_draft, S.write_log, S.log)
    try:
        S.log = lambda *a, **k: None
        S.check_links = lambda urls: [{"url": urls[0], "status": 200, "ok": True, "note": "ok"}]
        S.recent_kind_counts = lambda db_, channel=None: {"daily": 7, "ad": 1, "total": 8}
        S.generate_daily_drafts = lambda db_, n=2, channel="comma": [
            {"topic": "주제1", "body": "본문1", "model": "m", "platform": "threads"},
            {"topic": "주제2", "body": "본문2", "model": "m", "platform": "threads"}]
        S.pick_ad_product = lambda db_, channel="comma": (calls.setdefault("product", []).append(channel) or {
            "slug": "p1", "title": "상품", "affiliate_platform": "coupang"})
        S.generate_ad_draft = lambda db_, product, channel=None: (calls.setdefault("ad", []).append(product) or {
            "topic": "상품", "body": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n본문",
            "model": "m", "link": "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma",
            "first_comment": "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma\n#광고"})
        S.write_log = lambda db_, **kw: (calls.setdefault("logs", []).append(kw) or "id-1")

        # (a) 중지 중 — 상품 광고 초안 생략 · 일상 초안 2건은 그대로
        calls.clear()
        MS.clear_cache()
        res = S.run_promo(PromoDB(PAUSE_ON), "promo-1000", "2026-12-30", channel="comma")
        ev = res.get("evidence") or {}
        check("run_promo 중지 중: ad_allowed False · product_paused True · 상품 조회 0 · 광고 초안 0",
              ev.get("ad_allowed") is False and ev.get("product_paused") is True
              and not calls.get("product") and not calls.get("ad"),
              str({k: (len(v) if isinstance(v, list) else v) for k, v in calls.items()}))
        logs = calls.get("logs") or []
        check("run_promo 중지 중: 일상 초안 2건은 그대로 기록(7:3 유지)",
              len(logs) == 2 and all(x.get("kind") == "daily" for x in logs)
              and not any(x.get("kind") == "ad" for x in logs), str([x.get("kind") for x in logs]))
        check("run_promo 중지 중: note 에 '상품 제휴 SNS 일시 중지' 표시 · status done(일상 초안 정상)",
              "상품 제휴 SNS 일시 중지" in str(res.get("note") or "") and res.get("status") == "done",
              str(res.get("note"))[:120])

        # (b) active(기존) — 광고 초안 그대로 생성
        calls.clear()
        MS.clear_cache()
        res2 = S.run_promo(PromoDB([]), "promo-1000", "2026-12-30", channel="comma")
        ev2 = res2.get("evidence") or {}
        check("run_promo active: 기존대로 광고 허용(ad_allowed True · product_paused False) · 상품 조회 1 · 광고 초안 1",
              ev2.get("ad_allowed") is True and ev2.get("product_paused") is False
              and len(calls.get("product") or []) == 1 and len(calls.get("ad") or []) == 1
              and any(x.get("kind") == "ad" for x in (calls.get("logs") or [])),
              str(ev2)[:200])
        check("run_promo active: note 에 중지 문구 없음", "상품 제휴 SNS 일시 중지" not in str(res2.get("note") or ""))

        # (c) 스위치 못 읽음(DB 오류) → 중지로 본다(fail-closed) — 광고 초안 0 · 일상 초안은 그대로
        calls.clear()
        MS.clear_cache()
        res3 = S.run_promo(PromoDB(boom=True), "promo-1600", "2026-12-30", channel="commafinds")
        ev3 = res3.get("evidence") or {}
        check("run_promo 스위치 못 읽음: fail-closed — ad_allowed False · 광고 초안 0 · 일상 초안 2건",
              ev3.get("ad_allowed") is False and ev3.get("product_paused") is True
              and not calls.get("ad") and len(calls.get("logs") or []) == 2,
              str(ev3)[:200])
    finally:
        (S.recent_kind_counts, S.check_links, S.generate_daily_drafts, S.pick_ad_product,
         S.generate_ad_draft, S.write_log, S.log) = orig
        MS.clear_cache()
except Exception as e:  # noqa: BLE001
    check("run-3 run_promo", False, f"{type(e).__name__}: {e}")


# ================================================================ 4) mw_sns.process_promo_followups — 중지 중 상품 후속 건너뜀
try:
    written = []
    orig = (S.check_links, S.write_log, S.generate_ad_draft, S.log)
    try:
        S.log = lambda *a, **k: None
        S.check_links = lambda urls: [{"url": urls[0], "status": 200, "ok": True, "note": "ok"}]
        S.write_log = lambda db_, **kw: (written.append(kw) or "log-1234")
        S.generate_ad_draft = lambda db_, product, ch=None: {
            "topic": product.get("title"), "model": "m", "link": "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma",
            "body": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n본문",
            "first_comment": "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma\n#광고"}

        task_comma = {"id": "33333333-3333-3333-3333-333333333333",
                      "title": "[홍보 후속] 쉼표의자리 · 브리타 필터 3개",
                      "description": "- 채널: 쉼표의자리 (comma)\n- 업로드 영상 ID: B6jBVO6RQOw", "status": "pending"}
        task_finds = {"id": "44444444-4444-4444-4444-444444444444",
                      "title": "[홍보 후속] 쉼표 직구템 · UGREEN 블루투스 무선 마우스",
                      "description": "- 채널: 쉼표 직구템 (commafinds)\n- 업로드 영상 ID: SQPVm2diIcI", "status": "pending"}
        task_gk = {"id": "22222222-2222-2222-2222-222222222222",
                   "title": "[홍보 후속] 오늘의 한 장 · 2027년 복권제도",
                   "description": "- 채널: 오늘의 한 장 (gakkeum)\n- 업로드 영상 ID: 8izDzhOuWlM", "status": "pending"}

        # (a) 중지 중 — 쇼핑 2채널(comma · commafinds)은 건너뜀(초안 0 · task 표시만)
        written.clear()
        MS.clear_cache()
        db_cm = PromoDB(PAUSE_ON, tasks=[task_comma])
        n_cm = S.process_promo_followups(db_cm)
        check("followup 중지 중 comma: 초안 0 · write_log 0",
              n_cm == 0 and not written and not any("insert into public.sns_logs" in s for s in db_cm.sqls),
              f"n={n_cm}")
        check("followup 중지 중 comma: task 에 [mw_sns] 건너뜀 표시(재조회 제외)",
              any("update public.tasks" in s and "일반 상품 제휴 SNS 게시 일시 중지" in s and "[mw_sns]" in s
                  for s in db_cm.sqls))

        written.clear()
        MS.clear_cache()
        db_cf = PromoDB(PAUSE_ON, tasks=[task_finds])
        n_cf = S.process_promo_followups(db_cf)
        check("followup 중지 중 commafinds: 초안 0 · 건너뜀 표시",
              n_cf == 0 and not written
              and any("update public.tasks" in s and "일반 상품 제휴 SNS 게시 일시 중지" in s for s in db_cf.sqls),
              f"n={n_cf}")

        # (b) 2026-12-31 GK — gakkeum 은 Threads 게시 안 함: 중지 여부와 무관하게 Threads 후속 초안 0 · Threads 제외 표시
        written.clear()
        MS.clear_cache()
        db_gk = PromoDB(PAUSE_ON, tasks=[task_gk])
        n_gk = S.process_promo_followups(db_gk)
        check("followup gakkeum — Threads 게시 안 함(초안 0 · sns_logs 0)",
              n_gk == 0 and len(written) == 0 and not any("insert into public.sns_logs" in s for s in db_gk.sqls),
              f"n={n_gk}")
        check("followup gakkeum — [mw_sns] Threads 게시 안 함 채널 표시",
              any("update public.tasks" in s and "Threads 게시 안 함 채널(gakkeum)" in s and "[mw_sns]" in s
                  for s in db_gk.sqls)
              and not any("일반 상품 제휴 SNS 게시 일시 중지" in s for s in db_gk.sqls))

        # (c) active — 쇼핑 채널 후속 기존대로 광고 초안
        written.clear()
        MS.clear_cache()
        db_cm2 = PromoDB([], tasks=[task_comma])
        n_cm2 = S.process_promo_followups(db_cm2)
        check("followup active comma: 기존대로 광고 초안 1건(kind ad)",
              n_cm2 == 1 and len(written) == 1 and written[0].get("kind") == "ad", f"n={n_cm2}")

        # (d) 스위치 못 읽음 → fail-closed(건너뜀)
        written.clear()
        MS.clear_cache()
        db_boom = PromoDB(boom=True, tasks=[task_comma])
        n_boom = S.process_promo_followups(db_boom)
        check("followup 스위치 못 읽음: fail-closed — 초안 0 · 건너뜀 표시",
              n_boom == 0 and not written and any("일반 상품 제휴 SNS 게시 일시 중지" in s for s in db_boom.sqls),
              f"n={n_boom}")
    finally:
        S.check_links, S.write_log, S.generate_ad_draft, S.log = orig
        MS.clear_cache()
except Exception as e:  # noqa: BLE001
    check("run-4 process_promo_followups", False, f"{type(e).__name__}: {e}")

# ================================================================ 5) mw_sns_post — 후보 SQL 제외 · 최종 가드 · CLI 가드
try:
    cy = P.candidate_sql("2026-12-30")
    ay = P.approved_sql("2026-12-30")
    py = P.pending_sql("2026-12-30")
    check("PPAUSE 제외 조건 기본 미포함 — candidate/approved/pending 그대로",
          "not (kind = 'ad'" not in cy and "not (kind = 'ad'" not in ay and "not (kind = 'ad'" not in py
          and "status='draft'" in cy and "status='approved'" in ay and "status='pending'" in py)
    cx = P.candidate_sql("2026-12-30", exclude_product=True)
    ax = P.approved_sql("2026-12-30", exclude_product=True)
    px = P.pending_sql("2026-12-30", exclude_product=True)
    clause = "and not (kind = 'ad' and coalesce(source,'') <> 'flyer' and coalesce(evidence->>'content_type','') not in ('flyer','travel'))"
    check("PPAUSE 제외 조건 — candidate/approved/pending 모두 상품 광고만 제외하는 조건 포함",
          clause in cx and clause in ax and clause in px
          and cx.index(clause) < cx.index("order by created_at")
          and ax.index(clause) < ax.index("order by created_at")
          and px.index(clause) < px.index("order by created_at"))
    check("PPAUSE 제외 조건 — daily 는 남기고(문구에 daily 없음) · source='flyer' 와 content_type flyer/travel 예외",
          "daily" not in clause.replace("kind = 'ad'", "") and "coalesce(source,'') <> 'flyer'" in clause
          and "not in ('flyer','travel')" in clause)
    check("mw_sns_post.is_product_ad_row — 상품 광고 True · 전단지/일상 False",
          P.is_product_ad_row({"kind": "ad", "source": "followup", "evidence": {}}) is True
          and P.is_product_ad_row({"kind": "ad", "source": "flyer", "evidence": {"content_type": "flyer"}}) is False
          and P.is_product_ad_row({"kind": "daily"}) is False)

    class PostDB:
        def __init__(self, settings=None, candidate=None, approved=None, pending=None, boom=False):
            self.settings = settings or []
            self.candidate = candidate
            self.approved = approved
            self.pending = pending
            self.boom = boom
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.lab_settings" in sql:
                if self.boom:
                    raise RuntimeError("lab_settings down")
                return [{"rows": self.settings}]
            if "max((evidence->'post'->>'at')::timestamptz)" in sql:
                return [{"last_at": None}]
            if "from public.sns_logs" in sql and "topic =" in sql:
                return [{"rows": []}]
            if "from public.sns_logs" in sql and "status='draft'" in sql:
                return [self.candidate] if self.candidate else []
            if "from public.sns_logs" in sql and "status='pending'" in sql:
                return [self.pending] if self.pending else []
            if "from public.sns_logs" in sql and "status='approved'" in sql:
                return [self.approved] if self.approved else []
            if "public.flyer_ad_slot" in sql:
                if "insert into public.flyer_ad_slot" in sql:
                    return [{"token": "lease-tok-1"}]
                return []
            return []

    def arow(**kw):
        r = {"id": "11111111-1111-1111-1111-111111111111", "slot_key": "", "channel": "comma",
             "platform": "threads", "kind": "ad", "topic": "상품", "source": "followup",
             "body": "※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n\n욕실선반 소개입니다.",
             "first_comment": "👉 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다.\n#광고",
             "link_url": "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=comma",
             "evidence": {"run_date": "2026-12-30", "post_tries": 0}}
        r.update(kw)
        return r

    drow = {"id": "22222222-2222-2222-2222-222222222222", "slot_key": "", "channel": "comma",
            "platform": "threads", "kind": "daily", "topic": "창문 결로", "source": "routine",
            "body": "좋은 내용입니다. 오늘은 원룸 창문 결로에 대해 이야기해볼까요? 겨울철 창문 관리는 어떻게 하시나요?",
            "first_comment": "", "link_url": "", "evidence": {"run_date": "2026-12-30", "post_tries": 0}}

    import mw_meta_api as MA
    orig_meta_tick = P._meta_tick
    orig_ptt, orig_pm = MA.publish_threads_text, MA.publish_mode
    orig_p2t = P.post_to_threads
    api_calls, pw_calls = [], []
    try:
        P._meta_tick = lambda db, now: None
        MA.publish_mode = lambda: "api"
        MA.publish_threads_text = lambda channel, body, first_comment="": (api_calls.append((channel, body)) or {
            "ok": True, "url": "https://www.threads.com/@comma.seat/post/PP1", "media_id": "m1",
            "container_id": "c1", "method": "meta_api", "verified": "media_id",
            "first_comment": {"ok": True, "media_id": "rc1", "url": "https://www.threads.com/@comma.seat/post/PP1/1",
                              "attempts": 1, "text": first_comment}})
        P.post_to_threads = lambda body, channel="comma": (pw_calls.append(body) or {"ok": True, "url": "https://threads.com/p/1"})

        # (a) 중지 중 — approved 상품 광고는 최종 가드에서 게시 보류(외부 호출 0) · 후보 SQL 에 제외 조건
        MS.clear_cache()
        db_on = PostDB(settings=SW_OFF_SNS + PAUSE_ON, approved=arow(status="approved"))
        n = P.post_pending_sns(db_on, "2026-12-30", datetime.now())
        check("중지 중 approved 상품 광고: 게시 0(외부 호출 0) — _finish_post 최종 가드",
              n == 0 and len(api_calls) == 0 and len(pw_calls) == 0
              and not any("set status='posted'" in s for s in db_on.sqls), f"n={n}")
        check("중지 중 post_pending_sns: draft·approved 후보 SQL 에 제외 조건 포함",
              any("status='draft'" in s and clause in s for s in db_on.sqls)
              and any("status='approved'" in s and clause in s for s in db_on.sqls))

        # (a2) 중지 중 자동 승인(ON)도 pending 후보 SQL 에 제외 조건을 넣는다
        MS.clear_cache()
        sw_on = [row_kv("post.switches", {"v": 2, "video": False, "sns": True})]
        db_on_on = PostDB(settings=sw_on + PAUSE_ON, pending=None, approved=None)
        P.post_pending_sns(db_on_on, "2026-12-30", datetime.now())
        check("중지 중 자동 승인(ON): pending 후보 SQL 에 제외 조건 포함 · 승인 0",
              any("status='pending'" in s and clause in s for s in db_on_on.sqls)
              and not any("set status='approved'" in s for s in db_on_on.sqls))

        # (b) 중지 중 — approved daily 는 그대로 게시
        api_calls.clear()
        pw_calls.clear()
        MS.clear_cache()
        db_daily = PostDB(settings=SW_OFF_SNS + PAUSE_ON, approved=drow)
        n = P.post_pending_sns(db_daily, "2026-12-30", datetime.now())
        check("중지 중 approved daily: 그대로 게시(1건)",
              n == 1 and (len(pw_calls) + len(api_calls)) == 1, f"n={n}")

        # (c) 중지 중 — 전단지 광고(source=flyer · content_type flyer)는 게시 그대로
        api_calls.clear()
        MS.clear_cache()
        flyer_row = arow(status="approved", source="flyer", evidence={"content_type": "flyer"})
        db_flyer = PostDB(settings=SW_OFF_SNS + PAUSE_ON, approved=flyer_row)
        n = P.post_pending_sns(db_flyer, "2026-12-30", datetime.now())
        check("중지 중 approved 전단지 광고(source=flyer): 그대로 게시(1건)", n == 1 and len(api_calls) == 1, f"n={n}")

        # (d) active — approved 상품 광고는 기존대로 게시
        api_calls.clear()
        MS.clear_cache()
        db_off = PostDB(settings=SW_OFF_SNS, approved=arow(status="approved"))
        n = P.post_pending_sns(db_off, "2026-12-30", datetime.now())
        check("active(스위치 없음) approved 상품 광고: 기존대로 게시(1건) · 제외 조건 없음",
              n == 1 and len(api_calls) == 1
              and not any(clause in s for s in db_off.sqls), f"n={n}")

        # (e) 중지 중 — 스위치 못 읽으면 fail-closed(상품 광고 0 · 제외 조건 포함)
        api_calls.clear()
        pw_calls.clear()
        MS.clear_cache()
        db_err = PostDB(settings=SW_OFF_SNS, approved=arow(status="approved"), boom=True)
        n = P.post_pending_sns(db_err, "2026-12-30", datetime.now())
        check("스위치 못 읽음(DB 오류): 상품 광고 게시 0(fail-closed)",
              n == 0 and len(api_calls) == 0 and len(pw_calls) == 0, f"n={n}")

        # (f) --post CLI 가드 — 중지 중 상품 광고 True · 전단지 False · daily False · active False
        MS.clear_cache()
        check("cli_product_pause_blocked: 중지 중 상품 광고 True",
              P.cli_product_pause_blocked(PostDB(settings=PAUSE_ON), {"id": "11111111-1111-1111-1111-111111111111", "kind": "ad"}) is True)
        MS.clear_cache()

        class CliDB(PostDB):
            def q(self, sql):
                self.sqls.append(sql)
                if "from public.lab_settings" in sql:
                    return [{"rows": self.settings}]
                if "coalesce(source,'') as source" in sql:
                    return [{"source": "flyer", "ct": "flyer"}]
                return []

        check("cli_product_pause_blocked: 중지 중 전단지 광고 False(허용)",
              P.cli_product_pause_blocked(CliDB(settings=PAUSE_ON), {"id": "x", "kind": "ad"}) is False)
        check("cli_product_pause_blocked: daily False · active False",
              P.cli_product_pause_blocked(PostDB(settings=PAUSE_ON), {"id": "x", "kind": "daily"}) is False)
        MS.clear_cache()
        check("cli_product_pause_blocked: active 상품 광고도 False", 
              P.cli_product_pause_blocked(PostDB(settings=[]), {"id": "x", "kind": "ad"}) is False)

        # (g) 정적 — 호출부가 exclude_product 를 넘긴다 · PPAUSE 주석
        src = inspect.getsource(P)
        check("정적 — post_pending_sns 가 product_paused 를 후보 SQL 3곳에 전달",
              "exclude_product=product_paused" in src
              and src.count("exclude_product=product_paused") == 3
              and "product_paused = product_sns_paused_guard(db)" in src)
        check("정적 — _auto_approve_pending_sns 도 pending_sql 에 exclude_product 전달 · _finish_post 가드",
              "pending_sql(run_date, exclude_product=product_sns_paused_guard(db))" in src
              and "if is_product_ad_row(row) and product_sns_paused_guard(db):" in src
              and "cli_product_pause_blocked(db, row[0])" in src)
    finally:
        P._meta_tick = orig_meta_tick
        MA.publish_threads_text, MA.publish_mode = orig_ptt, orig_pm
        P.post_to_threads = orig_p2t
        MS.clear_cache()
except Exception as e:  # noqa: BLE001
    check("run-5 mw_sns_post", False, f"{type(e).__name__}: {e}")

# ================================================================ 6) mw_meta_api — IG 릴스 중지
try:
    sq0 = M.reels_candidate_sql(None)
    sq1 = M.reels_candidate_sql(None, exclude_product=True)
    check("reels_candidate_sql 기본: 상품 제외 조건 없음 · 기존 flyer 제외 유지",
          "nullif(trim(meta->>'content_type')" not in sq0
          and "meta->>'content_type','') not in ('flyer','travel')" in sq0)
    check("reels_candidate_sql exclude_product=True: 상품(content_type 없음 포함) 제외 조건 추가",
          "coalesce(nullif(trim(meta->>'content_type'),''),'product') <> 'product'" in sq1
          and sq1.index("<> 'product'") < sq1.index("order by due_at")
          and "meta->>'content_type','') not in ('flyer','travel')" in sq1)

    class ReelsDB:
        def __init__(self, settings=None, reels_rows=None, boom=False):
            self.settings = settings or []
            self.reels_rows = reels_rows or []
            self.boom = boom
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.lab_settings" in sql:
                if self.boom:
                    raise RuntimeError("lab_settings down")
                return [{"rows": self.settings}]
            if "from public.mp4_reviews" in sql and "as due_at" in sql:
                return [{"rows": self.reels_rows}]
            if "from public.mp4_reviews" in sql and "= 'posting'" in sql:
                return [{"rows": []}]
            if "sns_reels_logged" in sql and "as rows" in sql:
                return [{"rows": []}]
            if sql.lstrip().lower().startswith("select id::text as id, status") and "platform = 'instagram' and kind = 'reels'" in sql:
                return []
            if "from public.sns_logs where platform = 'instagram' and kind = 'reels'" in sql and "status = 'posted' and channel =" in sql:
                return []
            if "max((evidence->'post'->>'at')::timestamptz)" in sql:
                return [{"last_at": None}]
            if "update public.mp4_reviews" in sql and "returning id::text as id" in sql and "posting" in sql:
                m = re.search(r"where id = '([0-9a-f-]+)'", sql)
                return [{"id": m.group(1) if m else "x"}]
            if "update public.mp4_reviews" in sql:
                return []
            if "insert into public.sns_logs" in sql:
                return [{"id": "log-1"}]
            if "update public.sns_logs" in sql:
                return [{"id": "log-1"}]
            return []

    rrow = {"id": "44444444-5555-4666-8777-888888888888", "channel": "comma", "title": "브리타 필터 3개 21,200원",
            "slot_key": "publish-1000", "upload_video_id": "YMgvpAd6rU4",
            "video_url": "https://x.supabase.co/storage/v1/object/public/mp4-reviews/a.mp4",
            "meta": {"publish_at_utc": "2027-02-14T07:00:00Z"}, "due_at": "2027-02-14T16:01:00+09:00"}

    env_keep = {k: os.environ.get(k) for k in ("SNS_PUBLISH_MODE", "SNS_REELS_ENABLED", "SNS_REELS_SINCE",
                                               "INSTAGRAM_TOKEN_COMMA_SEAT", "INSTAGRAM_TOKEN_ALZZAJIKGU")}
    orig_http = M._http
    http_calls = []

    def fake_http(method, url, params=None, data=None, timeout=None):
        http_calls.append((method, url))
        if method == "POST" and url.endswith("/17841413013742203/media"):
            return {"ok": True, "status": 200, "json": {"id": "tc1"}, "error": ""}
        if method == "GET" and url.endswith("/tc1"):
            return {"ok": True, "status": 200, "json": {"status_code": "FINISHED"}, "error": ""}
        if method == "POST" and url.endswith("/17841413013742203/media_publish"):
            return {"ok": True, "status": 200, "json": {"id": "tm1"}, "error": ""}
        if method == "GET" and url.endswith("/tm1"):
            return {"ok": True, "status": 200, "json": {"permalink": "https://www.instagram.com/reel/T1/"}, "error": ""}
        return {"ok": False, "status": 500, "json": {}, "error": "unexpected " + url}

    try:
        os.environ["SNS_PUBLISH_MODE"] = "api"
        os.environ["SNS_REELS_ENABLED"] = "1"
        os.environ["SNS_REELS_SINCE"] = "2026-02-01T00:00:00+09:00"
        os.environ["INSTAGRAM_TOKEN_COMMA_SEAT"] = "ig-comma"
        os.environ["INSTAGRAM_TOKEN_ALZZAJIKGU"] = "ig-finds"
        M._http = fake_http

        # (a) 중지 중 + 후보 SQL 이 비어 있음 → 게시 0 · 후보 SQL 에 제품 제외 조건
        http_calls.clear()
        MS.clear_cache()
        db_a = ReelsDB(settings=PAUSE_ON, reels_rows=[])
        n = M.tick_instagram_reels(db_a, datetime(2027, 2, 14, 16, 5))
        check("릴스 중지 중: 후보 SQL 에 상품 제외 조건 · 게시 0 · http 0",
              n == 0 and not http_calls
              and any("as due_at" in s and "coalesce(nullif(trim(meta->>'content_type'),''),'product') <> 'product'" in s
                      for s in db_a.sqls)
              and not any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_a.sqls))

        # (b) 중지 중 + 2차 가드: 후보 SQL 이 상품 행을 돌려줘도(product) 게시 0
        http_calls.clear()
        MS.clear_cache()
        db_b = ReelsDB(settings=PAUSE_ON, reels_rows=[rrow])
        n = M.tick_instagram_reels(db_b, datetime(2027, 2, 14, 16, 5))
        check("릴스 중지 중 2차 가드: product 후보 행이 와도 게시 0 · http 0 · 상태 변경 0",
              n == 0 and not http_calls
              and not any("sns_reels_claim_at" in s and "returning id::text as id" in s for s in db_b.sqls)
              and not any("insert into public.sns_logs" in s for s in db_b.sqls))

        # (c) 중지 중 · 스위치 못 읽음 → fail-closed(게시 0 · http 0)
        http_calls.clear()
        MS.clear_cache()
        db_c = ReelsDB(settings=PAUSE_ON, reels_rows=[rrow], boom=True)
        n = M.tick_instagram_reels(db_c, datetime(2027, 2, 14, 16, 5))
        check("릴스 스위치 못 읽음: fail-closed — 게시 0 · http 0",
              n == 0 and not http_calls
              and any("as due_at" in s and "<> 'product'" in s for s in db_c.sqls))

        # (d) active(스위치 없음) → 기존대로 게시 1건
        http_calls.clear()
        MS.clear_cache()
        db_d = ReelsDB(settings=[], reels_rows=[rrow])
        n = M.tick_instagram_reels(db_d, datetime(2027, 2, 14, 16, 5))
        check("릴스 active: 기존대로 게시 1건 · 후보 SQL 에 제외 조건 없음",
              n == 1 and len(http_calls) > 0
              and any("as due_at" in s and "coalesce(nullif(trim(meta->>'content_type'),''),'product') <> 'product'" not in s
                      for s in db_d.sqls), f"n={n}")

        # (e) active · paused:false → 게시 1건
        http_calls.clear()
        MS.clear_cache()
        db_e = ReelsDB(settings=PAUSE_OFF, reels_rows=[rrow])
        n = M.tick_instagram_reels(db_e, datetime(2027, 2, 14, 16, 5))
        check("릴스 paused:false(재개): 기존대로 게시 1건", n == 1 and len(http_calls) > 0, f"n={n}")

        # (f) 정적 — tick 이 스위치를 읽어 후보 SQL 에 넘긴다
        src_m = inspect.getsource(M.tick_instagram_reels)
        check("정적 — tick_instagram_reels 가 product_sns_paused 를 읽어 candidate SQL 에 exclude_product 전달",
              "from mw_settings import product_sns_paused" in src_m
              and "reels_candidate_sql(since, exclude_product=product_paused)" in src_m
              and "if product_paused and ctype.lower() in (\"\", \"product\"):" in src_m)
    finally:
        M._http = orig_http
        for k, v in env_keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        MS.clear_cache()
except Exception as e:  # noqa: BLE001
    check("run-6 mw_meta_api", False, f"{type(e).__name__}: {e}")

# ================================================================ 결과
if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {total[0] - len(fails)}/{total[0]}")
sys.exit(0)
