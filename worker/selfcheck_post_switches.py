# -*- coding: utf-8 -*-
"""selfcheck_post_switches.py — 게시 스위치(post.switches) 2단계 '수동↔자동 전환' 자체 점검 (2026-12-26 P2 · DB·네트워크 없음).

검사
 1) mw_settings.post_switch_state — 'on'(자동)/'off'(수동)/'unknown' · 행 없음·1단계 값→수동(off) · 캐시 1회
 2) mw_a1_followup — 1단계(CS) 차단 게이트 원복(_run_approved·고정댓글) · 예약 공개 보류 삭제·잔여만 재개
    · 영상 자동 승인 _auto_approve_pending(검수 PASS·중복·쇼핑 6항목·일일 리밋 2편·tick 상한·되돌림·unknown 무동작)
 3) mw_sns_post — 1단계 게이트 원복(승인 글·카드뉴스 캐러셀) · SNS 자동 승인(auto_sns_issue·_auto_approve_pending_sns·되돌림) · 뉴스 키 보존
 4) 관제실 UI — #mp4 스위치 2개(영상 자동 게시·SNS 자동 게시 · 수동/자동 · 값 v2 · 기본 수동) (소스)
통과 → SELFCHECK OK N/N · exit 0
"""
import inspect
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_settings as S  # noqa: E402
import mw_a1_followup as F  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def sw_rows(value):
    return [{"key": "post.switches", "value": value}]


def v2(video=False, sns=False):
    return sw_rows({"v": 2, "video": video, "sns": sns})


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


class AutoDB:
    """mp4_reviews 자동 승인 시험용 가짜 DB — 목록·카운트·중복이력·update 를 기록한다."""

    def __init__(self, pending=None, switches=None, boom=False, uploaded=None, waiting=None,
                 used=None, revert_n=0, claim_ok=True):
        self.pending = pending or []
        self.switches = switches if switches is not None else []
        self.boom = boom
        self.uploaded = uploaded or {}
        self.waiting = waiting or {}
        self.used = used or []
        self.revert_n = revert_n
        self.claim_ok = claim_ok
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            if self.boom:
                raise RuntimeError("lab_settings down")
            return [{"rows": self.switches}]
        if "count(*)::int as n" in sql and "channel = '" in sql:
            ch = re.search(r"channel = '([^']+)'", sql).group(1)
            if "upload_status = 'uploaded'" in sql:
                return [{"rows": [{"n": int(self.uploaded.get(ch, 0))}]}]
            return [{"rows": [{"n": int(self.waiting.get(ch, 0))}]}]
        if "from public.mp4_reviews" in sql and "where status = 'pending'" in sql:
            return [{"rows": json.dumps(self.pending, ensure_ascii=False)}]
        if "from public.mp4_reviews" in sql and "or status = 'approved')" in sql:
            ch = re.search(r"channel = '([^']+)'", sql).group(1)
            return [{"rows": [r for r in self.used if r.get("channel") == ch]}]
        if sql.startswith("update public.mp4_reviews"):
            if "set status = 'approved'" in sql:
                if not self.claim_ok:
                    return []
                m = re.search(r"id = '([^']+)'::uuid", sql)
                return [{"id": m.group(1) if m else ""}]
            if "set status = 'pending'" in sql and "auto_reverted_at" in sql:
                return [{"id": "rev-%d" % i} for i in range(self.revert_n)]
            return []
        return []


def vrow(n=1, **kw):
    """뉴스 채널 pending 행(검수 PASS)."""
    row = {"id": "aaaa1111-0000-0000-0000-00000000000%d" % n, "channel": "lighthouse",
           "title": "에너지바우처 최대 70만 원, 31일 마감", "slot_key": "muse-news-1111",
           "run_date": "2026-12-26",
           "meta": {"link": "https://www.bokjiro.go.kr", "topic": "에너지바우처 신청 31일 마감 최대 70만 원 지원"}}
    row.update(kw)
    return row


def srow(n=1, **kw):
    """쇼핑(comma) pending 행 — 6항목 재검증 통과 상태."""
    link = "https://www.coupang.com/vp/products/6113826795?itemId=1"
    row = {"id": "bbbb2222-0000-0000-0000-00000000000%d" % n, "channel": "comma",
           "title": "못 없이 붙이는 욕실선반, 1개 14,800원이면 끝", "slot_key": "emg-20261226-0244",
           "run_date": "2026-12-26",
           "meta": {"link": link,
                    "cabinet": {"page_id": "p1", "price": 14800, "title": "코멧 접착식 욕실선반",
                                "detail": {"link": link, "price": 14800, "origin": "중국",
                                           "valid_until": "2099-01-01",
                                           "images": [{"src": "1"}, {"src": "2"}, {"src": "3"}, {"src": "4"}],
                                           "product_info": {"origin": "중국",
                                                            "specs": ["재질: 스테인리스", "설치: 접착식", "크기: 220x95x45mm"]}}}}}
    row.update(kw)
    return row


def scab(row, **det_kw):
    """srow 사본에서 detail 필드만 바꾼다."""
    r = json.loads(json.dumps(row, ensure_ascii=False))
    r["meta"]["cabinet"]["detail"].update(det_kw)
    return r


def claims(db):
    return [s for s in db.sqls if s.startswith("update public.mp4_reviews") and "set status = 'approved'" in s]


def holds(db):
    return [s for s in db.sqls if s.startswith("update public.mp4_reviews") and "auto_hold" in s]


try:
    # ------------------------------------------------------------ 1) mw_settings — 상태 3종 + 기본 수동
    S.clear_cache()
    db0 = SetDB([])
    check("post_switch_state: 행 없음(기본) → 'off'(수동) · post_switch False",
          S.post_switch_state(db0, "video") == "off" and S.post_switch(db0, "sns") is False)
    check("post_switch: 60초 캐시 1회 조회", db0.calls == 1, f"calls={db0.calls}")

    S.clear_cache()
    db1 = SetDB(v2(True, False))
    check("post_switch_state: v2 + true/false → on/off(자동/수동)",
          S.post_switch_state(db1, "video") == "on" and S.post_switch_state(db1, "sns") == "off"
          and S.post_switch(db1, "video") is True)

    S.clear_cache()
    db2 = SetDB(sw_rows(json.dumps({"v": 2, "video": False, "sns": True})))
    check("post_switch_state: 문자열 JSON 도 읽는다",
          S.post_switch_state(db2, "video") == "off" and S.post_switch_state(db2, "sns") == "on")

    S.clear_cache()
    db3 = SetDB(v2(True, False))
    check("post_switch_state: 이름 누락(v2 · sns 없음) → 수동(off)",
          S.post_switch_state(db3, "sns") == "off")

    S.clear_cache()
    db4 = SetDB(sw_rows({"video": True, "sns": True}))
    check("post_switch_state: 1단계(CS) 값(v 없음) → 수동(off) — 자동으로 튀지 않는다",
          S.post_switch_state(db4, "video") == "off" and S.post_switch_state(db4, "sns") == "off")

    S.clear_cache()
    db5 = SetDB(sw_rows({"v": 2, "video": "yes", "sns": 1}))
    check("post_switch_state: 이상한 값(true 외) → 수동(off)",
          S.post_switch_state(db5, "video") == "off" and S.post_switch_state(db5, "sns") == "off")

    S.clear_cache()
    check("post_switch_state: 깨진 문자열 → 수동(off)", S.post_switch_state(SetDB(sw_rows("oops")), "video") == "off")
    S.clear_cache()
    check("post_switch_state: 객체 아님(list) → 수동(off)", S.post_switch_state(SetDB(sw_rows([1, 2])), "video") == "off")
    S.clear_cache()
    db7 = SetDB(boom=True)
    check("post_switch_state: DB 오류 → 'unknown' · post_switch False(자동 승인 안 함)",
          S.post_switch_state(db7, "video") == "unknown" and S.post_switch(db7, "video") is False
          and S.post_switch(db7, "sns") is False)
    S.clear_cache()
    check("post_switch_state: db None → 'unknown' · post_switch False",
          S.post_switch_state(None, "video") == "unknown" and S.post_switch(None, "video") is False)
    S.clear_cache()
    check("get_setting 기존 동작 유지(없으면 default)", S.get_setting(SetDB(boom=True), "news.max_per_run", 1) == 1)

    # ------------------------------------------------------------ 2) 1단계 차단 게이트 원복
    src_ra = inspect.getsource(F._run_approved)
    check("_run_approved: 1단계 스위치 게이트 제거 — 수동 모드에서도 대표 승인 건은 업로드한다",
          "post_switch" not in src_ra)
    check("_hold_due_publish 삭제(보류 없음 — 수동 모드에서도 예약 공개가 그대로 간다)",
          not hasattr(F, "_hold_due_publish"))
    src_sync = inspect.getsource(F._sync_publish_hold)
    check("_sync_publish_hold: unknown 이면 아무것도 안 함 · 그 외에는 잔여 보류만 재개(_resume_held_publish)",
          'post_switch_state(db, "video") == "unknown"' in src_sync and "_resume_held_publish(db)" in src_sync
          and "_hold_due_publish" not in src_sync)
    src_tf = inspect.getsource(F.tick_followup)
    check("tick_followup: 자동 승인 → 업로드 순서(_auto_approve_pending 이 _run_approved 앞)",
          src_tf.find("_auto_approve_pending(db)") > 0
          and src_tf.find("_auto_approve_pending(db)") < src_tf.find("_run_approved(db)"))
    check("tick_followup: 고정댓글은 스위치와 무관하게 단다(post_due_pinned_comments 직접 호출)",
          "post_due_pinned_comments(db)" in src_tf and "post_switch" not in src_tf)
    check("tick_followup: 반환에 auto_approved 포함",
          '"auto_approved": auto_app' in src_tf)

    # 2-a) OFF(수동) → 자동 승인분 되돌림 · 승인 0
    S.clear_cache()
    db_off = AutoDB(pending=[vrow(1)], switches=[], revert_n=2)
    n = F._auto_approve_pending(db_off)
    rev_sql = "\n".join(s for s in db_off.sqls if "auto_reverted_at" in s)
    check("수동(행 없음): 자동 승인 0 · 자동 승인분 되돌림(2건)만 한다",
          n == 2 and not claims(db_off) and '"auto_approved": false' in rev_sql, f"n={n}")
    check("되돌림 SQL: approved·미업로드·auto_approved=true·followup_state(미업로드 상태)만 pending 으로",
          "status = 'approved' and upload_status = ''" in rev_sql
          and "coalesce(meta->>'auto_approved','') = 'true'" in rev_sql
          and "followup_state in ('', 'approved_ready')" in rev_sql)
    check("수동: 되돌림이 reviewed_by·reviewed_at·comment 초기화", "reviewed_by = ''" in rev_sql
          and "reviewed_at = null" in rev_sql and "comment = ''" in rev_sql)
    S.clear_cache()
    db_leg = AutoDB(pending=[vrow(1)], switches=sw_rows({"video": True, "sns": True}))
    check("1단계 값(v 없음): 수동으로 읽어 자동 승인 0", F._auto_approve_pending(db_leg) == 0 and not claims(db_leg))

    S.clear_cache()
    db_unk = AutoDB(pending=[vrow(1)], boom=True)
    n = F._auto_approve_pending(db_unk)
    check("unknown(못 읽음): 자동 승인 0 · 되돌림 0 · update 0",
          n == 0 and not [s for s in db_unk.sqls if s.startswith("update public.mp4_reviews")], f"n={n}")

    # 2-b) ON(자동) — 검수 PASS pending 자동 승인
    S.clear_cache()
    db_on = AutoDB(pending=[vrow(1)], switches=v2(True, False))
    n = F._auto_approve_pending(db_on)
    cl = claims(db_on)
    check("자동 ON: 검수 PASS pending 1건 자동 승인", n == 1 and len(cl) == 1, f"n={n}")
    check("자동 승인 SQL: status approved · reviewed_by '자동 스위치' · followup_state '' · auto_approved true",
          cl and "set status = 'approved'" in cl[0] and "'자동 스위치'" in cl[0] and "followup_state = ''" in cl[0]
          and '"auto_approved": true' in cl[0] and "auto_approved_at" in cl[0])
    check("자동 승인 SQL: pending·mark_overall=pass·upload_status='' 조건부(동시 결재 안전)",
          "where id = 'aaaa1111-0000-0000-0000-000000000001'::uuid and status = 'pending' and mark_overall = 'pass'"
          in cl[0] and "upload_status = '' returning" in cl[0], cl[0][-160:] if cl else "")
    cand_sql = "\n".join(s for s in db_on.sqls if "where status = 'pending'" in s)
    check("후보 SQL: mark_overall='pass' 만 · manual_check_required 제외 · 대표가 결재한 행(reviewed_by) 제외",
          "mark_overall = 'pass'" in cand_sql and "manual_check_required" in cand_sql
          and "(reviewed_at is null or coalesce(reviewed_by,'') in ('', '자동 스위치'))" in cand_sql)

    S.clear_cache()
    db_app_but_off = AutoDB(pending=[vrow(1)], switches=v2(True, False), claim_ok=False)
    check("자동 ON 이어도 claim 실패(그 사이 결재·상태 변화)면 done 0", F._auto_approve_pending(db_app_but_off) == 0)

    # 2-c) 중복 없음 — 링크(정규화)·제목·슬롯
    used_link = {"id": "u1", "channel": "lighthouse", "slot_key": "other-slot", "title": "다른 제목",
                 "link": "https://www.bokjiro.go.kr/?utm=1#top", "cab_link": "", "topic": ""}
    S.clear_cache()
    dbl = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_link])
    n = F._auto_approve_pending(dbl)
    check("중복 — 같은 링크(www·추적쿼리(utm_·utm)·# 차이 정규화) → 자동 승인 0 + auto_hold 사유",
          n == 0 and not claims(dbl) and any("같은 링크로 이미 승인·업로드" in s for s in holds(dbl)), f"n={n}")
    # 2026-12-29 LK: 링크 중복 키 = 전체 호스트 + 기사 식별 쿼리 보존(추적 파라미터만 제거) — 다른 .co.kr 언론사 오탐 회귀
    used_dt = {"id": "u1b", "channel": "lighthouse", "slot_key": "other-slot", "title": "다른 제목",
               "link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725", "cab_link": "", "topic": ""}
    lk_topic = "알뜰폰 전파사용료 감면 90% 확대"
    S.clear_cache()
    db_lk_same = AutoDB(
        pending=[vrow(1, meta={"link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725&utm_source=news",
                               "topic": lk_topic})],
        switches=v2(True, False), used=[used_dt])
    check("LK 같은 기사(같은 idxno + utm_source 차이) → 중복 자동 승인 0",
          F._auto_approve_pending(db_lk_same) == 0 and not claims(db_lk_same)
          and any("같은 링크로 이미 승인·업로드" in s for s in holds(db_lk_same)))
    used_ep = {"id": "u1c", "channel": "lighthouse", "slot_key": "other-slot", "title": "다른 제목",
               "link": "https://www.elderlypress.co.kr/news/articleView.html?idxno=57420", "cab_link": "", "topic": ""}
    S.clear_cache()
    db_lk_other = AutoDB(
        pending=[vrow(1, meta={"link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725",
                               "topic": lk_topic})],
        switches=v2(True, False), used=[used_ep])
    check("LK 다른 .co.kr 언론사·다른 idxno → 중복 아님 · 자동 승인 1 (오탐 회귀)",
          F._auto_approve_pending(db_lk_other) == 1 and bool(claims(db_lk_other))
          and not any("같은 링크로 이미 승인·업로드" in s for s in holds(db_lk_other)))
    used_title = {"id": "u2", "channel": "lighthouse", "slot_key": "other-slot", "title": "  에너지바우처   최대 70만 원, 31일 마감 ",
                  "link": "https://other.example/kr/1", "cab_link": "", "topic": ""}
    S.clear_cache()
    dbt = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_title])
    check("중복 — 같은 제목(공백 정규화) → 자동 승인 0", F._auto_approve_pending(dbt) == 0 and not claims(dbt)
          and any("같은 제목으로 이미 승인·업로드" in s for s in holds(dbt)))
    _kst_today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    _kst_yesterday = (datetime.now(timezone(timedelta(hours=9))).date() - timedelta(days=1)).isoformat()
    used_slot = {"id": "u3", "channel": "lighthouse", "slot_key": "muse-news-1111", "title": "다른 제목",
                 "link": "https://other.example/kr/2", "cab_link": "", "topic": "", "kst_day": _kst_today}
    S.clear_cache()
    dbs = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_slot])
    check("중복 — 같은 날 같은 슬롯 → 자동 승인 0", F._auto_approve_pending(dbs) == 0 and not claims(dbs)
          and any("같은 슬롯에 이미 승인·업로드" in s for s in holds(dbs)))
    # 2026-12-27 C-7: 슬롯 중복 가드는 같은 날(KST)만 — 어제 같은 slot_key 는 중복 아님(반복 슬롯 매일 막힘 버그 회귀)
    used_slot_y = dict(used_slot, kst_day=_kst_yesterday)
    S.clear_cache()
    dbsy = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_slot_y])
    check("C-6/C-7 어제 같은 slot_key 는 중복 아님 → 자동 승인 1", F._auto_approve_pending(dbsy) == 1 and bool(claims(dbsy))
          and not any("같은 슬롯" in s for s in holds(dbsy)))
    check("C-6/C-7 _row_keys slots 에 날짜(@) 포함",
          list(F._row_keys({"slot_key": "blink-daily-1500", "title": "t"}, "2026-12-27")["slots"]) == ["blink-daily-1500@2026-12-27"]
          and list(F._row_keys({"slot_key": "blink-daily-1500", "kst_day": _kst_today})["slots"]) == ["blink-daily-1500@" + _kst_today])
    _src_au = inspect.getsource(F._auto_used)
    _src_ap = inspect.getsource(F._auto_approve_pending)
    check("C-6/C-7 SQL: _auto_used·_auto_approve_pending 에 to_char(created_at at time zone 'Asia/Seoul'",
          "to_char(created_at at time zone 'Asia/Seoul'" in _src_au and "to_char(created_at at time zone 'Asia/Seoul'" in _src_ap)
    S.clear_cache()
    vrow2 = vrow(2, title="완전히 다른 두 번째 제목", meta={"link": "https://example.org/second", "topic": ""})
    dbtk = AutoDB(pending=[vrow(1), vrow2], switches=v2(True, False))
    n_tk = F._auto_approve_pending(dbtk)
    check("C-6/C-7 같은 tick taken — 같은 날 같은 슬롯 둘째 행 차단", n_tk == 1 and len(claims(dbtk)) == 1
          and any("같은 슬롯에 이미 승인·업로드" in s for s in holds(dbtk)), f"n={n_tk}")
    used_other_ch = dict(used_link, channel="vector")
    S.clear_cache()
    dbc = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_other_ch])
    check("다른 채널의 같은 링크는 중복이 아니다(채널별 비교)", F._auto_approve_pending(dbc) == 1)
    used_topic = {"id": "u4", "channel": "lighthouse", "slot_key": "other-slot", "title": "완전히 다른 제목",
                  "link": "https://other.example/kr/4", "cab_link": "",
                  "topic": "강추위 속 에너지바우처 신청 31일 마감, 최대 70만 원 지원"}
    S.clear_cache()
    dbtp = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_topic])
    check("중복 — 제목·링크·슬롯이 달라도 같은 이슈(meta.topic 겹침) → 자동 승인 0 · 주제 겹침 사유",
          F._auto_approve_pending(dbtp) == 0 and not claims(dbtp)
          and any("같은 이슈로 이미 승인·업로드된 영상(주제 겹침)" in s for s in holds(dbtp)))
    used_topic_far = {"id": "u5", "channel": "lighthouse", "slot_key": "other-slot", "title": "또 다른 제목",
                      "link": "https://other.example/kr/5", "cab_link": "",
                      "topic": "국민연금 기금운용위원회 국내주식 전략적자산배분 한시 확대 종료 2027년 1월 적용"}
    S.clear_cache()
    dbtp2 = AutoDB(pending=[vrow(1)], switches=v2(True, False), used=[used_topic_far])
    check("다른 주제(topic 겹침 낮음)는 중복이 아니다", F._auto_approve_pending(dbtp2) == 1)

    # 2-c2) 후보 신선도 24시간 — 오래된 pending 은 자동 승인 대상이 아니다
    S.clear_cache()
    dbf = AutoDB(pending=[vrow(1)], switches=v2(True, False))
    F._auto_approve_pending(dbf)
    cand_f = "\n".join(s for s in dbf.sqls if "where status = 'pending'" in s and "mark_overall = 'pass'" in s and "order by created_at asc" in s)
    check("후보 SQL: 신선도 24시간 — created_at > now() - interval '24 hours'",
          "created_at > now() - interval '24 hours'" in cand_f)
    stale_sql = "\n".join(s for s in dbf.sqls if "오래된 대기" in s)
    check("오래된 pending(24시간 초과)은 자동 승인하지 않고 auto_hold '오래된 대기' 사유만 남긴다(코드 stale 기준 · 같은 코드 재기록 안 함)",
          "created_at <= now() - interval '24 hours'" in stale_sql and "auto_hold" in stale_sql
          and "coalesce(meta->'auto_hold'->>'code','') <> 'stale'" in stale_sql and "status = 'pending'" in stale_sql)

    # 2-d) 일일 채널당 리밋(2편)
    S.clear_cache()
    dblim2 = AutoDB(pending=[vrow(1)], switches=v2(True, False), uploaded={"lighthouse": 2})
    check("일일 리밋: 오늘 이미 2편 업로드 → 자동 승인 0 · 사유 '일일 리밋(2편)'",
          F._auto_approve_pending(dblim2) == 0 and not claims(dblim2)
          and any("일일 리밋(2편)" in s for s in holds(dblim2)))
    S.clear_cache()
    dblimw = AutoDB(pending=[vrow(1)], switches=v2(True, False), uploaded={"lighthouse": 1}, waiting={"lighthouse": 1})
    check("일일 리밋: 오늘 1편 + 업로드 대기 승인 1건 = 2 → 자동 승인 0",
          F._auto_approve_pending(dblimw) == 0 and not claims(dblimw))
    S.clear_cache()
    dblim0 = AutoDB(pending=[vrow(1)], switches=v2(True, False))
    F._auto_approve_pending(dblim0)
    wait_sql = "\n".join(s for s in dblim0.sqls if "count(*)::int as n" in s and "followup_state in" in s)
    check("일일 리밋: 업로드 대기 승인 수는 최근 24시간(reviewed_at/updated_at)만 점유 — 오래된 대기 행이 리밋을 영구 점유하지 않는다",
          "coalesce(reviewed_at, updated_at) > now() - interval '24 hours'" in wait_sql)
    up_sql = "\n".join(s for s in dblim0.sqls if "upload_status = 'uploaded'" in s and "count(*)::int as n" in s)
    slim_sql = "\n".join(s for s in dblim0.sqls if "or status = 'approved')" in s)
    check("중복 이력 조회: meta 전체 대신 슬림 컬럼(link·cab_link·topic·slot_key·title)만 읽는다",
          "as cab_link" in slim_sql and "as topic" in slim_sql and "as meta" not in slim_sql and "count(*)" in up_sql)

    S.clear_cache()
    dblim1 = AutoDB(pending=[vrow(1), vrow(2, slot_key="muse-news-2222", title="다른 기사", meta={"link": "https://a.example/2", "topic": "완전히 다른 주제의 기사 하나"})],
                    switches=v2(True, False), uploaded={"lighthouse": 1})
    n = F._auto_approve_pending(dblim1)
    check("일일 리밋: 오늘 1편이면 1건만 자동 승인(같은 tick 두 번째 건은 리밋으로 보류)",
          n == 1 and len(claims(dblim1)) == 1 and any("일일 리밋(2편)" in s for s in holds(dblim1)), f"n={n}")

    S.clear_cache()
    r1 = vrow(1, channel="lighthouse", slot_key="s1", title="기사 하나", meta={"link": "https://a.example/1", "topic": "첫 번째 주제 설명"})
    r2 = vrow(2, channel="vector", slot_key="s2", title="기사 둘", meta={"link": "https://a.example/2", "topic": "두 번째 주제 설명"})
    r3 = vrow(3, channel="gakkeum", slot_key="s3", title="기사 셋", meta={"link": "https://a.example/3", "topic": "세 번째 주제 설명"})
    dbtick = AutoDB(pending=[r1, r2, r3], switches=v2(True, False))
    n = F._auto_approve_pending(dbtick)
    check("tick 상한 2건: 통과 3건이어도 한 tick 에는 2건만 자동 승인",
          n == 2 and len(claims(dbtick)) == 2 and not any(r3["id"] in s for s in claims(dbtick)), f"n={n}")

    # 2-e) 쇼핑 6항목 재검증
    S.clear_cache()
    dbq1 = AutoDB(pending=[srow(1)], switches=v2(True, False))
    n = F._auto_approve_pending(dbq1)
    check("쇼핑 6항목 PASS: comma pending 1건 자동 승인", n == 1 and len(claims(dbq1)) == 1, f"n={n}")
    def _bad_link():
        r = scab(srow(), link="https://brand.naver.com/crnk/products/1")
        r["meta"]["link"] = "https://brand.naver.com/crnk/products/1"
        return r

    def _bad_price():
        r = scab(srow(), price=0)
        r["meta"]["cabinet"]["price"] = 0
        return r

    gate_cases = [
        ("판매처 링크", _bad_link(), None),
        ("실물 사진", scab(srow(), images=[{"src": "1"}]), None),
        ("실물 사진", scab(srow(), images=[{"src": "1"}, {"src": "2"}, {"src": "3"}]), None),
        ("판매가", _bad_price(), None),
        ("원산지", scab(srow(), origin="상단 미", product_info={"origin": "", "specs": ["재질: 철"]}), None),
        ("실측 스펙", scab(srow(), product_info={"origin": "중국", "specs": []}), None),
        ("실측 스펙", scab(srow(), product_info={"origin": "중국", "specs": ["재질: 스테인리스", "설치: 접착식"]}), None),
        ("실측 스펙", scab(srow(), product_info={"origin": "중국", "specs": ["재질: 스테인리스", "확인 필요", "AI에 의해 생성된 문구"]}), None),
        ("판매 기간", scab(srow(), valid_until="2020-01-01"), None),
    ]
    for label, bad, _x in gate_cases:
        S.clear_cache()
        db_bad = AutoDB(pending=[bad], switches=v2(True, False))
        n = F._auto_approve_pending(db_bad)
        check(f"쇼핑 6항목 미달 — {label} → 자동 승인 0 · auto_hold 에 '{label}'",
              n == 0 and not claims(db_bad) and any(label in s for s in holds(db_bad)), f"n={n}")
    S.clear_cache()
    db_cf = AutoDB(pending=[srow(2, channel="commafinds",
                                 title="22,925원 UGREEN 블루투스 5.4 무선 마우스", slot_key="emg-20261225-finds",
                                 meta={"link": "https://ko.aliexpress.com/item/1005001.html",
                                       "cabinet": {"page_id": "p2", "price": 22925,
                                                   "detail": {"link": "https://ko.aliexpress.com/item/1005001.html",
                                                              "price": 22925, "origin": "중국", "valid_until": "2099-01-01",
                                                              "images": [{"src": "1"}, {"src": "2"}, {"src": "3"}, {"src": "4"}],
                                                              "product_info": {"origin": "중국",
                                                                               "specs": ["블루투스 5.4", "연결: USB-C 충전", "무게: 56g"]}}}})],
                           switches=v2(True, False))
    check("쇼핑 6항목 PASS: commafinds(알리 링크 · 사진 4장) 도 자동 승인", F._auto_approve_pending(db_cf) == 1
          and len(claims(db_cf)) == 1)
    S.clear_cache()
    db_ns = AutoDB(pending=[vrow(1)], switches=v2(True, False))
    check("뉴스 채널은 쇼핑 6항목 게이트를 보지 않는다(shop 아니면 통과)", F._auto_approve_pending(db_ns) == 1)
    shop23_ok = {"id": "cccc3333-0000-0000-0000-000000000001", "channel": "lighthouse",
                 "title": "등대지기 쇼핑 쇼츠 — 욕실 선반", "slot_key": "shop23-20261226-2300",
                 "run_date": "2026-12-26",
                 "meta": {"publish_track": "shop23", "link": "https://www.coupang.com/vp/products/6113826795?itemId=1",
                          "cabinet": {"page_id": "p3", "price": 14800,
                                      "detail": {"link": "https://www.coupang.com/vp/products/6113826795?itemId=1",
                                                 "price": 14800, "origin": "중국", "valid_until": "2099-01-01",
                                                 "images": [{"src": "1"}, {"src": "2"}, {"src": "3"}, {"src": "4"}],
                                                 "product_info": {"origin": "중국",
                                                                  "specs": ["재질: 스테인리스", "설치: 접착식", "크기: 220mm"]}}}}}
    S.clear_cache()
    db23 = AutoDB(pending=[shop23_ok], switches=v2(True, False))
    check("쇼핑 6항목 재검증은 shop23(등대·벡터 쇼핑 트랙)에도 적용 — 6항목 PASS 면 자동 승인",
          F._auto_approve_pending(db23) == 1 and len(claims(db23)) == 1)
    shop23_bad = json.loads(json.dumps(shop23_ok, ensure_ascii=False))
    shop23_bad["meta"]["cabinet"]["detail"]["origin"] = "상단 미"
    shop23_bad["meta"]["cabinet"]["detail"]["product_info"] = {"origin": "", "specs": ["재질: 스테인리스"]}
    shop23_bad["id"] = "cccc3333-0000-0000-0000-000000000002"
    shop23_bad["slot_key"] = "shop23-20261227-2300"
    S.clear_cache()
    db23b = AutoDB(pending=[shop23_bad], switches=v2(True, False))
    check("shop23 쇼핑 행이 6항목 미달이면 자동 승인 0 (원산지·실측 스펙)",
          F._auto_approve_pending(db23b) == 0 and not claims(db23b)
          and any("원산지" in s and "실측 스펙" in s for s in holds(db23b)))
    shop23_naver = json.loads(json.dumps(shop23_ok, ensure_ascii=False))
    shop23_naver["id"] = "cccc3333-0000-0000-0000-000000000003"
    shop23_naver["slot_key"] = "shop23-20261228-2300"
    shop23_naver["meta"]["link"] = "https://brand.naver.com/crnk/products/1"
    shop23_naver["meta"]["cabinet"]["detail"]["link"] = "https://brand.naver.com/crnk/products/1"
    S.clear_cache()
    db23c = AutoDB(pending=[shop23_naver], switches=v2(True, False))
    check("shop23 쇼핑 행 판매처 링크는 쿠팡·알리 수익화 링크만 — 네이버 링크면 자동 승인 0 · 판매처 링크",
          F._auto_approve_pending(db23c) == 0 and not claims(db23c) and any("판매처 링크" in s for s in holds(db23c)))
    shop23_aff = json.loads(json.dumps(shop23_ok, ensure_ascii=False))
    shop23_aff["id"] = "cccc3333-0000-0000-0000-000000000004"
    shop23_aff["slot_key"] = "shop23-20261229-2300"
    shop23_aff["meta"]["link"] = "https://link.coupang.com/a/abc123"
    shop23_aff["meta"]["cabinet"]["detail"]["link"] = "https://link.coupang.com/a/abc123"
    S.clear_cache()
    db23d = AutoDB(pending=[shop23_aff], switches=v2(True, False))
    check("shop23 쇼핑 행 판매처 링크 — 제휴 추적 링크(link.coupang.com/…) PASS",
          F._auto_approve_pending(db23d) == 1 and len(claims(db23d)) == 1)
    check("_shop_link_ok: 쿠팡·알리(제휴 추적 포함)만 · 빈 값·네이버·판정 불가 = False(fail-closed)",
          F._shop_link_ok("https://www.coupang.com/vp/products/1") and F._shop_link_ok("https://s.click.aliexpress.com/e/_abc")
          and F._shop_link_ok("https://link.coupang.com/a/x") and F._shop_link_ok("https://ko.aliexpress.com/item/1.html")
          and not F._shop_link_ok("https://brand.naver.com/x") and not F._shop_link_ok("") and not F._shop_link_ok("not a url"))
    from mw_publish import is_shop23 as _is23
    from mw_cabinet import PREFERRED_IMAGES as _pref_img
    from mw_channel_config import SHORTS_COMMON_REQ as _scr
    check("게이트 기준: 사진 4장(PREFERRED_IMAGES · AUTO_SHOP_MIN_IMAGES=4) · 스펙 SHORTS_COMMON_REQ['min_specs'](3) · shop23 판정",
          F.AUTO_SHOP_MIN_SPECS == int(_scr["min_specs"]) and F.AUTO_SHOP_MIN_IMAGES == 4 == int(_pref_img)
          and _is23({"meta": {"publish_track": "shop23"}}) and not _is23({"meta": {}}))

    # 2-f) 잔여 보류(publish_hold=held) 재개 — unknown 만 제외
    HELD = {"id": "bbbb2222-0000-0000-0000-000000000099", "channel": "comma", "title": "t", "slot_key": "night-1",
            "upload_video_id": "VID2",
            "meta": {"publish_at": "2099-01-01T10:00:00+09:00", "publish_at_utc": "2099-01-01T01:00:00Z",
                     "publish_hold": "held", "pinned_pending": True, "comment_id": ""}}

    class ResumeDB:
        def __init__(self, switches, boom=False):
            self.switches = switches
            self.boom = boom
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.lab_settings" in sql:
                if self.boom:
                    raise RuntimeError("lab_settings down")
                return [{"rows": self.switches}]
            if "from public.mp4_reviews" in sql and "publish_hold" in sql:
                return [{"rows": json.dumps([HELD], ensure_ascii=False)}]
            if sql.startswith("update public.mp4_reviews"):
                return [{"id": "x"}]
            return []

    calls = {"get": 0, "set": []}
    orig = (F._yt_sw_token, F._yt_sw_get, F._yt_sw_set)
    try:
        F._yt_sw_token = lambda ch: "tok-" + ch
        F._yt_sw_get = lambda vid, tok: (calls.__setitem__("get", calls["get"] + 1) or {
            "privacyStatus": "private", "embeddable": True, "license": "youtube",
            "publicStatsViewable": True, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True})
        F._yt_sw_set = lambda vid, tok, st, publish_at="": (calls["set"].append((vid, publish_at)) or {"id": vid})

        S.clear_cache()
        db_unk2 = ResumeDB([], boom=True)
        n = F._sync_publish_hold(db_unk2)
        check("잔여 보류 재개: unknown(못 읽음)이면 아무것도 안 함 — YouTube 호출 0 · mp4 조회 0",
              n == 0 and calls["get"] == 0 and not calls["set"]
              and not any("from public.mp4_reviews" in s for s in db_unk2.sqls))

        S.clear_cache()
        calls["get"] = 0
        calls["set"].clear()
        db_man = ResumeDB([])
        n = F._sync_publish_hold(db_man)
        check("잔여 보류 재개: 수동(행 없음)이어도 보류 행은 다시 건다 — publishAt 복원",
              n == 1 and len(calls["set"]) == 1 and calls["set"][0][0] == "VID2"
              and calls["set"][0][1] == "2099-01-01T01:00:00Z", f"n={n} set={calls['set']}")

        S.clear_cache()
        calls["set"].clear()
        n = F._sync_publish_hold(ResumeDB(v2(True, False)))
        check("잔여 보류 재개: 자동(ON)도 같다", n == 1 and len(calls["set"]) == 1)
    finally:
        F._yt_sw_token, F._yt_sw_get, F._yt_sw_set = orig
        S.clear_cache()

    # ------------------------------------------------------------ 3) mw_sns_post · 뉴스 키 보존 (소스)
    sns_src = rd("worker/mw_sns_post.py")
    check("mw_sns_post: 1단계 게이트 제거 — if not sns_on / if sns_on 없음", "sns_on" not in sns_src)
    check("mw_sns_post: 카드뉴스 캐러셀(_meta_tick)은 스위치와 무관하게 매 tick 실행",
          "\n    _meta_tick(db, now)          # 오늘의 한 장 카드뉴스 캐러셀" in sns_src)
    check("mw_sns_post: 승인(approved) 글 게시는 스위치와 무관(수동 게이트 없음)",
          "(B) 대표 승인(approved) 게시 단계 — 수동 승인·자동 승인 모두 스위치와 무관하게 게시\n"
          "        rows = db.q(approved_sql(run_date, exclude_product=product_paused))" in sns_src)
    check("mw_sns_post: 자동 모드(ON)에서만 _auto_approve_pending_sns · OFF 면 _revert_auto_approved_sns",
          'if sns_state == "on":' in sns_src and "_auto_approve_pending_sns(db, run_date, now)" in sns_src
          and 'elif sns_state == "off":' in sns_src and "_revert_auto_approved_sns(db, now)" in sns_src)
    check("mw_sns_post: auto_sns_issue — pass is True · issues list 0 · 정책 검증(validate_draft) · ad 링크 확인 실패 보류",
          'rev.get("pass") is not True' in sns_src and "len(issues) > 0" in sns_src
          and "validate_draft(row)" in sns_src and 'lc.get("ok") is False' in sns_src)
    check("mw_sns_post: pending_sql — status='pending' · platform='threads' · 오늘 창",
          "where status='pending' and platform='threads' and kind in ('daily','ad')" in sns_src
          and "def pending_sql(run_date: str, exclude_product: bool = False) -> str:" in sns_src)
    check("mw_sns_post: 자동 승인 claim 은 pending 조건부 · auto_approved·auto_approved_at·auto_approved_by 기록",
          "set status='approved'" in sns_src and "where id={lit(row['id'])} and status='pending' returning id::text as id" in sns_src
          and "'auto_approved': True" in sns_src and "'auto_approved_at'" in sns_src and "'auto_approved_by'" in sns_src)
    check("mw_sns_post: 미달·중복 pending 은 pending 유지 + evidence.auto_hold 사유(같은 사유 재기록 안 함)",
          "'auto_hold': {'at': now.isoformat(), 'reason': why[:120]}" in sns_src
          and "is_duplicate_topic(db, row.get(\"topic\"), now, row.get(\"channel\"))" in sns_src)
    check("mw_sns_post: 되돌림 — auto_approved=true · posted 아님 · approved 만 pending 으로",
          "auto_reverted_at" in sns_src and "where status='approved' and coalesce(evidence->>'auto_approved','') = 'true'" in sns_src
          and "coalesce(evidence->'post'->>'at','') = ''" in sns_src)
    check("mw_sns_post: APPROVAL_GATE=0 즉시 게시 경로에는 스위치 게이트 없음(승인 단계 없음)",
          "    if not _gap_ok(db, now):\n        return 0\n    rows = db.q(candidate_sql(run_date, exclude_product=product_paused))" in sns_src)
    rh = rd("worker/mw_routine_handlers.py")
    check("뉴스 키 보존 — handle_news 가 news.max_per_run · news.channels 를 그대로 읽는다",
          'get_setting(db, "news.max_per_run"' in rh and 'get_setting(db, "news.channels"' in rh)

    # ------------------------------------------------------------ 4) 관제실 UI (소스)
    tabs = rd("js/tabs.js")
    idx = rd("index.html")
    mp4 = rd("js/mp4-review.js")
    css = rd("css/styles.css")
    check("tabs.js: 설정 탭 코드 제거(renderSettings·settings 없음)", "renderSettings" not in tabs and '"settings"' not in tabs)
    check("tabs.js: 진행현황 숨김 플래그 · TABS 조건부(추적 코드는 유지)",
          "progress: false" in tabs and '"mp4", ...(TAB_FLAGS.progress ? ["progress"] : []),' in tabs
          and "import { renderProgress } from './progress.js?v=3';" in tabs
          and 'if (state.tab === "progress") renderProgress();' in tabs)
    check("index.html: 설정 버튼·섹션 삭제", "tab-btn-settings" not in idx and "tab-settings" not in idx and "settings-root" not in idx)
    check("index.html: 진행현황 버튼 hidden data-feature=progress",
          'data-tab="progress" hidden data-feature="progress"' in idx)
    check("index.html: #mp4 결재 헤더에 스위치 자리 #mp4-switches", 'id="mp4-switches"' in idx
          and idx.find('id="mp4-switches"') < idx.find('id="mp4-refresh"'))
    check("mp4-review.js: 스위치 2종 — '영상 자동 게시' · 'SNS 자동 게시' · 수동/자동 표시",
          all(x in mp4 for x in ("label: '영상 자동 게시'", "label: 'SNS 자동 게시'", "'수동'", "'자동'",
                                 "SWITCH_KEY = 'post.switches'", "loadSwitches", "paintSwitches", "toggleSwitch",
                                 'role="switch"', "lab_setting_save", "await loadSwitches()", "1분 안에 반영돼요", "swWaitSns")))
    check("mp4-review.js: 판정 규칙이 워커와 같다 — v===2 이고 true 만 자동 · 행 없음·1단계 값·깨진 값=수동",
          "const SWITCH_V2 = 2;" in mp4
          and "if (!v || typeof v !== 'object' || Array.isArray(v) || v.v !== SWITCH_V2) return { video: false, sns: false };" in mp4
          and "return { video: v.video === true, sns: v.sns === true };" in mp4
          and "const parsed = data ? swParse(data.value) : { video: false, sns: false };" in mp4
          and "catch (_) { return { video: false, sns: false }; }" in mp4)
    check("mp4-review.js: 저장 값은 { v: 2, video, sns } · 못 읽으면 잠금(자동 승인 없이 수동으로 동작)",
          "const next = { v: SWITCH_V2, video: sw.video, sns: sw.sns };" in mp4
          and "자동 승인 없이 수동으로 동작 중" in mp4)
    check("mp4-review.js: 자동 승인 보류 사유 표시(meta.auto_hold.reasons)", "자동 승인 보류 — " in mp4
          and "r.meta.auto_hold.reasons.join(' · ')" in mp4)
    check("mp4-review.js: 범위·한계 안내 — SNS 는 Threads 일상·광고·오늘 것만 · 수동 복귀 시 이미 시작한 업로드·예약 공개는 그대로",
          "Threads 일상·광고 · 오늘 것" in mp4 and "이미 시작한 업로드·예약 공개는 그대로" in mp4)
    check("mp4-review.js: 15초 갱신·새로고침에도 스위치 다시 읽기",
          "loadSnsReview(true);\n    loadSwitches(true);\n  }, 15000);" in mp4
          and "loadSnsReview(); loadSwitches(true); });" in mp4)
    check("mp4-review.js: 딸깍 토글 유지(MS) — pill 트랙 · 짧은 상태(저장 중…/자동/수동) · 상세는 title·aria-label(esc) · 대문 힌트 잔존 0",
          '<span class="mp4-sw-track" aria-hidden="true"><i></i></span>' in mp4
          and "(busy ? '저장 중…' : (on ? '자동' : '수동'))" in mp4
          and " title=\"" + "' + esc(d.label + ' — ' + hint) + '" + "\" aria-label=\"" + "' + esc(d.label + ' — ' + hint) + '" + "\"" in mp4
          and "mp4-sw-h" not in mp4)
    check("mp4-review.js: esc() 가 큰따옴표·작은따옴표까지 이스케이프(속성 안전)",
          "replace(/\"/g, '&quot;')" in mp4.split('function esc(s) {', 1)[1][:260]
          and "replace(/'/g, '&#39;')" in mp4.split('function esc(s) {', 1)[1][:260])
    check("styles.css: 딸깍 토글 pill 스타일 유지(.mp4-sw · track 42×24 · on 초록 · active · disabled · dark)",
          all(x in css for x in (".mp4-sw {", ".mp4-sw.on {", ".mp4-sw:active:not(:disabled)",
                                 ".mp4-sw:disabled {", '[data-theme="dark"] .mp4-sw.on',
                                 ".mp4-sw .mp4-sw-track {", ".mp4-sw.on .mp4-sw-track i {", "width: 42px; height: 24px;")))
    check("캐시 버프: main 91 · tabs 23 · mp4-review 19",
          "./js/main.js?v=91" in idx and "from './mp4-review.js?v=19'" in tabs
          and "import { setTab } from './tabs.js?v=23';" in rd("js/auth.js")
          and "from'./tabs.js?v=23'" in rd("js/notify.js"))

except Exception as exc:  # noqa: BLE001
    check("run", False, f"{type(exc).__name__}: {exc}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED) - len(fails)}/{len(CHECKED)}")
