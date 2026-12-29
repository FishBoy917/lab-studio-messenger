# -*- coding: utf-8 -*-
"""selfcheck_auto_hold_notify.py — CAB-3 v1.1 / CAB-4 v1.2 자동 승인 보류 기록·알림 자체 점검 (2026-12-28 · 뮤즈 TASK-309 필수 4).

오프라인 · 네트워크 0 — 가짜 DB(HoldDB)로 `_mark_auto_hold` 가 만드는 SQL 계약(WHERE·returning·notify 플래그)을 흉내 낸다.
확인 항목: 첫 알림 1회 · 같은 코드 반복 0회 · 코드 변경 시 재알림 1회 · 발송 실패 후 다음 tick 재시도 ·
          발송 성공 후에만 닫힘(notify_ok) · pending 유지 · job+사유 코드 dedupe · parse_empty/spec_missing/spec_short 분리 ·
          구형 스냅샷(spec_label 키 없음) parse_empty 분류 · 일시 조건(일일 리밋) 분리(dedupe 판정 제외) · auto_hold.at(최초 시각) 보존.
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import inspect
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_a1_followup as F  # noqa: E402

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


class HoldDB:
    """mp4_reviews.auto_hold 기록·알림 상태 SQL 계약을 흉내 내는 가짜 DB (CAB-4 v1.2 — 코드 기준 dedupe)."""

    def __init__(self, states=None, msg_fail=False):
        self.states = dict(states or {})   # rid -> {code, reason, reasons, transient, at, notify_ok, notify_tries, ...}
        self.msg_fail = msg_fail
        self.msgs = []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.messages" in sql:
            if self.msg_fail:
                raise RuntimeError("messages insert failed")
            self.msgs.append(sql)
            return [{"id": "msg-%d" % len(self.msgs)}]
        if "jsonb_build_object('auto_hold'" in sql:
            rid = re.search(r"id = '([0-9a-f-]+)'::uuid", sql).group(1)
            m_code = re.search(r"->>'code',''\)\s*<>\s*'([^']*)'", sql)
            code = m_code.group(1) if m_code else ""
            st = self.states.get(rid)
            prev_code = str((st or {}).get("code") or "")
            prev_reason = str((st or {}).get("reason") or "")
            prev_at = str((st or {}).get("at") or "")
            if st is not None and prev_code == code and str(st.get("notify_ok")).lower() == "true":
                return []
            if st is None:
                st = {"notify_ok": False, "notify_tries": 0}
                self.states[rid] = st
            m_reasons = re.search(r'"reasons": (\[[^\]]*\])', sql)
            m_reason = re.search(r'"reason": "((?:[^"\\]|\\.)*)"', sql)
            m_trans = re.search(r'"transient": (\[[^\]]*\])', sql)
            if m_reasons:
                st["reasons"] = json.loads(m_reasons.group(1))
            if m_reason:
                st["reason"] = json.loads('"' + m_reason.group(1) + '"')
            if m_trans:
                st["transient"] = json.loads(m_trans.group(1))
            st["code"] = code
            if not prev_at:
                m_at = re.search(r"->>'at',''\) = '' then '[^']*\"at\": \"([^\"]+)\"", sql)
                if m_at:
                    st["at"] = m_at.group(1)
            if prev_code != code:
                m_ca = re.search(r"->>'code',''\) = '[^']*' then '\{\}'::jsonb else '[^']*\"code_at\": \"([^\"]+)\"", sql)
                if m_ca:
                    st["code_at"] = m_ca.group(1)
                # legacy_same — 코드 없음 + 같은 사유 + 기존 at: 조용히 코드만 채우고 닫음(재알림 0)
                if prev_code == "" and prev_reason == st.get("reason") and prev_at and "coalesce(meta->'auto_hold'->>'code','') = ''" in sql:
                    st["notify_ok"] = True
                    st["notify_tries"] = 0
                else:
                    st["notify_ok"] = False
                    st["notified_at"] = None
                    st["notify_tries"] = 0
            notify = str(st.get("notify_ok")).lower() != "true"
            return [{"id": rid, "notify_tries": int(st.get("notify_tries") or 0), "notify": notify}]
        if "jsonb_set(coalesce(meta, '{}'::jsonb), '{auto_hold}'" in sql:
            rid = re.search(r"id = '([0-9a-f-]+)'::uuid", sql).group(1)
            st = self.states.setdefault(rid, {})
            m_ok = re.search(r'"notify_ok": (true|false)', sql)
            if m_ok:
                st["notify_ok"] = m_ok.group(1) == "true"
            m_try = re.search(r'"notify_tries": (\d+)', sql)
            if m_try:
                st["notify_tries"] = int(m_try.group(1))
            return [{"id": rid}]
        return []


def _row(rid, spec_label=False, specs=None, title="테스트 상품", legacy=False):
    pinfo = {"specs": list(specs or [])}
    if not legacy:
        pinfo["spec_label"] = spec_label
    return {"id": rid, "title": title,
            "meta": {"cabinet": {"detail": {"product_info": pinfo}}}}


def test_codes():
    check("parse_empty — '스펙:' 라벨 있음 · specs 빈 배열",
          F._auto_hold_code(["실측 스펙"], _row("a1", True, [])) == "parse_empty")
    check("spec_short — '스펙:' 라벨 있음 · specs 1개(기준 미달)",
          F._auto_hold_code(["실측 스펙"], _row("a2", True, ["무게 1kg"])) == "spec_short")
    check("spec_missing — '스펙:' 라벨 없음 · specs 빈 배열",
          F._auto_hold_code(["실측 스펙"], _row("a3", False, [])) == "spec_missing")
    check("구형 스냅샷(spec_label 키 없음) · specs 빈 배열 → parse_empty",
          F._auto_hold_code(["실측 스펙"], _row("a6", legacy=True, specs=[])) == "parse_empty")
    check("구형 스냅샷(spec_label 키 없음) · specs 1개 → spec_short",
          F._auto_hold_code(["실측 스펙"], _row("a7", legacy=True, specs=["무게 1kg"])) == "spec_short")
    check("다른 사유 코드 — 실물 사진/판매가/일일 리밋",
          F._auto_hold_code(["실물 사진", "판매가"], _row("a4")) == "photo"
          and F._auto_hold_code(["일일 리밋(2편)"], _row("a5")) == "daily_limit")


def test_split():
    steady, transient = F._auto_hold_split(["일일 리밋(2편)", "실측 스펙"])
    check("일시 조건 분리 — '일일 리밋(2편)' 은 transient 로",
          steady == ["실측 스펙"] and transient == ["일일 리밋(2편)"], str((steady, transient)))
    steady2, transient2 = F._auto_hold_split(["실측 스펙"])
    check("일시 조건 없으면 transient 빈 배열", steady2 == ["실측 스펙"] and transient2 == [])
    steady3, transient3 = F._auto_hold_split(["일일 리밋(2편)"])
    check("일시 조건만 있으면 steady 빈 배열", steady3 == [] and transient3 == ["일일 리밋(2편)"])


def test_first_notify_once():
    rid = "11111111-0000-0000-0000-000000000001"
    db = HoldDB()
    row = _row(rid, False, [], title="리빙박스 테스트")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:00:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("첫 보류 → 메신저 1회 · notify_ok True · 코드 기록 · at 최초 시각",
          len(db.msgs) == 1 and st.get("notify_ok") is True and st.get("code") == "spec_missing"
          and st.get("notify_tries") == 1 and st.get("at") == "2026-12-28T03:00:00+09:00", str(st))
    check("pending 유지 — mp4_reviews UPDATE 전부 status='pending' 조건",
          bool([s for s in db.sqls if s.startswith("update public.mp4_reviews")])
          and all("status = 'pending'" in s for s in db.sqls if s.startswith("update public.mp4_reviews")))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:00:20+09:00", title=row["title"], row=row)
    check("같은 코드 반복 → 알림 0회(성공 후 닫힘)", len(db.msgs) == 1)
    F._mark_auto_hold(db, rid, ["실측 스펙", "원산지"], "2026-12-28T03:00:40+09:00", title=row["title"], row=row)
    check("같은 코드면 사유 문자열이 늘어도 재기록·재알림 0회(CAB-4 코드 기준 dedupe)",
          len(db.msgs) == 1 and db.states[rid].get("reason") == "실측 스펙" and db.states[rid].get("at") == "2026-12-28T03:00:00+09:00",
          str(db.states[rid]))
    F._mark_auto_hold(db, rid, ["일일 리밋(2편)", "실측 스펙"], "2026-12-28T09:18:33+09:00", title=row["title"], row=row)
    check("일시 조건(일일 리밋)만 추가 → 재기록·재알림 0회 · 사유 문자열 불변",
          len(db.msgs) == 1 and db.states[rid].get("reason") == "실측 스펙"
          and db.states[rid].get("code") == "spec_missing"
          and db.states[rid].get("at") == "2026-12-28T03:00:00+09:00", str(db.states[rid]))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-29T00:00:10+09:00", title=row["title"], row=row)
    check("다음 날 리밋 풀림 → 같은 코드 → 재알림 0회(churn 없음)", len(db.msgs) == 1)
    row_lab = _row(rid, True, [], title="라벨 있음 · 스펙 빈 배열")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-29T00:05:00+09:00", title=row_lab["title"], row=row_lab)
    check("코드 변경(spec_missing → parse_empty) → 재알림 1회 · at 최초 시각 보존 · code_at 갱신",
          len(db.msgs) == 2 and db.states[rid].get("notify_ok") is True
          and db.states[rid].get("code") == "parse_empty"
          and db.states[rid].get("at") == "2026-12-28T03:00:00+09:00"
          and db.states[rid].get("code_at") == "2026-12-29T00:05:00+09:00", str(db.states[rid]))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-29T00:06:00+09:00", title=row_lab["title"], row=row_lab)
    check("바뀐 코드를 다시 반복 → 알림 0회", len(db.msgs) == 2)


def test_transient_only():
    rid = "55555555-0000-0000-0000-000000000005"
    db = HoldDB()
    row = _row(rid, False, [], title="일일 리밋만")
    F._mark_auto_hold(db, rid, ["일일 리밋(2편)"], "2026-12-28T09:20:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("일시 조건만 → code daily_limit · reason '일일 리밋(2편)' · transient 분리",
          st.get("code") == "daily_limit" and st.get("reason") == "일일 리밋(2편)"
          and st.get("transient") == ["일일 리밋(2편)"] and len(db.msgs) == 1, str(st))
    F._mark_auto_hold(db, rid, ["일일 리밋(2편)"], "2026-12-28T09:20:20+09:00", title=row["title"], row=row)
    check("일시 조건 반복 → 알림 0회", len(db.msgs) == 1)


def test_failure_retry():
    rid = "22222222-0000-0000-0000-000000000002"
    db = HoldDB(msg_fail=True)
    row = _row(rid, True, [], title="파싱 오탐 의심")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("발송 실패 → notify_ok False · tries 1 · 보류 기록은 남음",
          st.get("notify_ok") is False and st.get("notify_tries") == 1 and st.get("code") == "parse_empty"
          and len(db.msgs) == 0, str(st))
    db.msg_fail = False
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:20+09:00", title=row["title"], row=row)
    check("다음 tick 재시도 성공 → 알림 1회 · notify_ok True · tries 2",
          len(db.msgs) == 1 and db.states[rid].get("notify_ok") is True and db.states[rid].get("notify_tries") == 2,
          str(db.states[rid]))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:01:40+09:00", title=row["title"], row=row)
    check("성공 뒤에는 다시 알림 0회", len(db.msgs) == 1)
    check("재시도 중에도 at 최초 시각 보존", db.states[rid].get("at") == "2026-12-28T03:01:00+09:00", str(db.states[rid]))


def test_legacy_and_job_key():
    rid = "33333333-0000-0000-0000-000000000003"
    db = HoldDB(states={rid: {"reason": "실측 스펙", "code": "", "notify_ok": None, "notify_tries": 0,
                              "at": "2026-12-28T01:48:20+09:00"}})
    row = _row(rid, False, [], title="구형 보류")
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:02:00+09:00", title=row["title"], row=row)
    st = db.states.get(rid) or {}
    check("코드 없는 구형 같은 사유 보류 → 조용히 코드만 채우고 닫음(재알림 0) · 최초 at 보존",
          len(db.msgs) == 0 and st.get("code") == "spec_missing" and st.get("notify_ok") is True
          and st.get("at") == "2026-12-28T01:48:20+09:00", str(st))
    F._mark_auto_hold(db, rid, ["실측 스펙"], "2026-12-28T03:02:20+09:00", title=row["title"], row=row)
    check("구형 마이그레이션 뒤 반복 → 알림 0회", len(db.msgs) == 0)
    rid3 = "66666666-0000-0000-0000-000000000006"
    db.states[rid3] = {"reason": "판매가", "code": "", "notify_ok": None, "notify_tries": 0, "at": "2026-12-28T01:48:20+09:00"}
    row3 = _row(rid3, False, [], title="구형 · 사유 변경")
    F._mark_auto_hold(db, rid3, ["실측 스펙"], "2026-12-28T03:02:30+09:00", title=row3["title"], row=row3)
    check("코드 없는 구형이라도 사유가 실제로 달라졌으면 1회 알림 · at 보존",
          len(db.msgs) == 1 and db.states[rid3].get("notify_ok") is True
          and db.states[rid3].get("at") == "2026-12-28T01:48:20+09:00", str(db.states[rid3]))
    rid2 = "44444444-0000-0000-0000-000000000004"
    row2 = _row(rid2, True, [], title="다른 job")
    F._mark_auto_hold(db, rid2, ["실측 스펙"], "2026-12-28T03:02:40+09:00", title=row2["title"], row=row2)
    check("다른 job(행) 은 같은 코드라도 따로 1회 알림(job+코드 dedupe)", len(db.msgs) == 2
          and db.states[rid2].get("notify_ok") is True)


def test_stale_and_sql_contract():
    body = inspect.getsource(F._mark_auto_hold)
    check("record SQL — notify_ok/notified_at/notify_tries 플래그 분리",
          "notify_ok" in body and "notified_at" in body and "notify_tries" in body and "returning id::text as id" in body)
    check("record SQL — 코드 기준 dedupe(사유 문자열 아님 · 구형 같은 사유 예외만 reason 비교)",
          "coalesce(meta->'auto_hold'->>'code','') <>" in body
          and "coalesce(meta->'auto_hold'->>'notify_ok','false') <> 'true'" in body
          and "->>'reason','') <>" not in body)
    check("record SQL — 일시 조건 분리(transient) · at 최초 시각 보존",
          "_auto_hold_split(fails)" in body and "\"transient\":" in body
          and "coalesce(meta->'auto_hold'->>'at','') = ''" in body)
    check("record SQL — 같은 코드면 notify 플래그 보존(재시도)", "then '{}'::jsonb else " in body)
    check("record SQL — 코드 없는 구형 같은 사유는 조용히 마이그레이션(재알림 0)",
          "coalesce(meta->'auto_hold'->>'code','') = ''" in body
          and "coalesce(meta->'auto_hold'->>'reason','') = " in body
          and "as notify" in body and 'first.get("notify", True)' in body)
    check("알림 문구 — 승인/폐기는 대표님 결정 몫", "영상 자동 승인 보류" in body and "대표님 결정 몫" in body)
    stale = inspect.getsource(F._mark_stale_auto_hold)
    check("stale 판정 — 코드(stale) 기준 · 최초 at 보존",
          "coalesce(meta->'auto_hold'->>'code','') <> 'stale'" in stale
          and "coalesce(meta->'auto_hold'->>'at','') = ''" in stale
          and "'stale'" in stale and "stale_at" in stale)


def test_link_keys():
    """LK-1 (2026-12-29): `_link_keys` 중복 오탐 수정 — 전체 호스트 + 기사 식별 쿼리 보존 · 추적 파라미터만 제거."""
    def keys(link):
        return F._link_keys({"meta": {"link": link}})

    dt = keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725")
    ep = keys("https://www.elderlypress.co.kr/news/articleView.html?idxno=57420")
    check("LK 오탐 — digitaltoday idxno=725725 vs elderlypress idxno=57420 불일치(12-27 기초연금 vs 12-29 알뜰폰)",
          bool(dt) and bool(ep) and not (dt & ep), repr((dt, ep)))
    check("LK 키 형식 — 전체 호스트 + 소문자 경로 + 식별 쿼리",
          dt == {"digitaltoday.co.kr/news/articleview.html?idxno=725725"}
          and ep == {"elderlypress.co.kr/news/articleview.html?idxno=57420"}, repr((dt, ep)))
    check("LK 오탐 0 — 'co.kr/news/articleview.html' 만 남는 끝 2라벨 방식 폐기",
          all(not k.startswith("co.kr/") for k in (dt | ep)))
    check("LK 같은 신문사 다른 idxno 불일치",
          keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725")
          .isdisjoint(keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725726")))
    same_a = keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725")
    same_b = keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725"
                  "&utm_source=threads&utm_medium=social&fbclid=abc&gclid=xyz&ref=home")
    check("LK 같은 기사 + 추적 파라미터(utm_*·fbclid·gclid·ref) 변형은 같은 키(중복 차단 유지)",
          same_a == same_b, repr((same_a, same_b)))
    check("LK 모바일(m.)·데스크톱(www.) 같은 기사 = 같은 키",
          keys("https://m.digitaltoday.co.kr/news/articleView.html?idxno=725725") == same_a)
    check("LK 스킴 없음·대문자 호스트·끝 슬래시·프래그먼트 = 같은 키",
          keys("DIGITALTODAY.CO.KR/news/articleView.html/?idxno=725725#comments") == same_a)
    check("LK 쿼리 순서 무관 = 같은 키",
          keys("https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725&article_id=9")
          == keys("https://www.digitaltoday.co.kr/news/articleView.html?article_id=9&idxno=725725"))
    check("LK 식별 쿼리 보존 — idxno·article_id·aid·oid·sid·no·id·seq 값이 다르면 다른 키",
          keys("https://news.example.com/view?article_id=1") == {"news.example.com/view?article_id=1"}
          and keys("https://news.example.com/view?article_id=2") == {"news.example.com/view?article_id=2"}
          and keys("https://news.example.com/view?aid=1&oid=2&sid=3&no=4&id=5&seq=6")
          == {"news.example.com/view?aid=1&id=5&no=4&oid=2&seq=6&sid=3"})
    check("LK 추적 전용 쿼리만 다른 링크 = 식별 쿼리 없는 링크와 같은 키",
          keys("https://a.com/news/1?utm_source=x&fbclid=y&ref=z") == keys("https://a.com/news/1")
          == {"a.com/news/1"})
    check("LK .co.uk 등 멀티파트 TLD — 다른 기사 불일치 · 같은 기사(www/m) 일치",
          keys("https://www.bbc.co.uk/news/articles/c1?at_medium=RSS")
          .isdisjoint(keys("https://www.bbc.co.uk/news/articles/c2"))
          and keys("https://m.bbc.co.uk/news/articles/c1") == keys("https://bbc.co.uk/news/articles/c1"))
    check("LK 경로가 다르면 다른 키(같은 호스트)",
          keys("https://www.example.com/news/a.html").isdisjoint(keys("https://www.example.com/news/b.html")))
    check("LK 링크 없음·빈 값 → 빈 집합", F._link_keys({}) == set() and F._link_keys({"meta": {"link": "  "}}) == set())
    check("LK meta.link 밖 cabinet.detail.link·row.link 도 읽는다",
          F._link_keys({"meta": {"cabinet": {"detail": {
              "link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725"}}}}) == same_a
          and F._link_keys({"link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725"}) == same_a)
    check("LK 제휴 추적 링크 — 스킴 없이도 읽고 다른 코드는 불일치",
          keys("link.coupang.com/a/jRJlPDIKVU") == {"link.coupang.com/a/jrjlpdikvu"}
          and keys("link.coupang.com/a/jRJlPDIKVU").isdisjoint(keys("link.coupang.com/a/jQes9M5Y84")))
    check("LK _auto_dup_reason — 다른 언론사 링크 행끼리 dup 사유 없음",
          F._auto_dup_reason({"links": ep, "titles": set(), "slots": set(), "topics": []},
                             {"n": 0, "links": set(), "titles": set(), "slots": set(), "topics": []},
                             {"title": "알뜰폰 감면 90%, 내 요금은?", "slot_key": "muse-news-x",
                              "meta": {"link": "https://www.digitaltoday.co.kr/news/articleView.html?idxno=725725"}},
                             "2026-12-29") == "")
    check("LK 식별 쿼리 보존 — cid 는 추적이 아니라 기사·콘텐츠 식별자(값이 다르면 다른 키)",
          keys("https://news.example.com/view?cid=111") == {"news.example.com/view?cid=111"}
          and keys("https://news.example.com/view?cid=111").isdisjoint(keys("https://news.example.com/view?cid=222"))
          and "cid" not in F._LINK_TRACK_PARAMS)
    src = inspect.getsource(F._link_keys)
    check("LK 정적 — 끝 2라벨(parts[-2:]) 제거 · _LINK_TRACK_PARAMS·parse_qsl 사용",
          "parts[-2:]" not in src and "_LINK_TRACK_PARAMS" in src and "parse_qsl" in src)


def main():
    global total
    for fn in (test_codes, test_split, test_first_notify_once, test_transient_only, test_failure_retry,
               test_legacy_and_job_key, test_stale_and_sql_contract, test_link_keys):
        try:
            fn()
        except Exception as error:  # noqa: BLE001
            import traceback
            fails.append(f"{fn.__name__} 예외 — {type(error).__name__}: {error}")
            total += 1
            traceback.print_exc()
    print(f"passed {passed}/{total}")
    if fails:
        print("FAIL (%d건 / %d)" % (len(fails), total))
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")


if __name__ == "__main__":
    main()
