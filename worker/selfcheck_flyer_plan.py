# -*- coding: utf-8 -*-
"""selfcheck_flyer_plan.py — 전단지 캐비넷 v1.1 하루 배분 큐(mw_flyer_plan) 자체 점검 (2026-12-30 FC-3 · SC-3).

DB·네트워크 없음(FakeStore in-memory) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 배분표 — v1.4 4+4 (2027-01-02 STAB-2): 항상 8건 · Threads 4(threads_a 2 + threads_b 2) + 티스토리 4
      · 월·수·금은 티스토리 1→네이버 1 대체(Threads 4 + 티스토리 3 + 네이버 1) · pinterest 슬롯 0
  B 자격 — pinterest_eligible(ongoing 아님 · valid_until >= 오늘+4 · 골드박스 제외) · stock_eligible(D-2)
  C 배정 — 채널별 수 · account(threads_a→commafinds · threads_b→comma) · same partner cap 2 · mall cap 1 · threads_b 생활 축 우선
  D 재배정 — 지난 assigned_on 미게시(draft·ready·queued) 배정 해제 · 기한 지나면 expired · 오늘 이미 배정된 슬롯 존중
  E 결과 — note · evidence · 외부 게시 0(정적)
"""
import copy
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mw_flyer_plan as PL  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


class FakeStore:
    """mw_flyer_store 대체 — in-memory 행 + assign/unassign/transition/mark_expired/stock_summary."""

    ACCOUNTS = ("commafinds", "comma")
    DELIVER_THREADS = ("threads_a", "threads_b")
    DELIVER_CHANNELS = ("threads_a", "threads_b", "pinterest", "tistory", "naver")
    CHANNEL_ACCOUNT = {"threads_a": "commafinds", "threads_b": "comma"}
    DRAFT_LEAD_DAYS = 2

    def __init__(self, rows):
        self.rows = {str(r["id"]): copy.deepcopy(r) for r in rows}
        self.calls = []

    def list_by_status(self, db, status, limit=50):
        return [copy.deepcopy(r) for r in self.rows.values() if r.get("status") == status][:limit]

    def mark_expired(self, db, fid):
        self.calls.append(("mark_expired", str(fid)))
        r = self.rows.get(str(fid))
        if not r:
            return False
        r["status"] = "expired"
        return True

    def transition(self, db, fid, to_status, *, from_statuses=None, fields=None, **kw):
        self.calls.append(("transition", str(fid), to_status))
        r = self.rows.get(str(fid))
        if not r:
            return False
        if from_statuses and r.get("status") not in from_statuses:
            return False
        r["status"] = to_status
        for k, v in (fields or {}).items():
            r[k] = v
        return True

    def unassign(self, db, fid):
        self.calls.append(("unassign", str(fid)))
        r = self.rows.get(str(fid))
        if not r or r.get("status") not in ("draft", "ready", "queued", "blocked"):
            return False
        r["deliver_channel"] = ""
        r["assigned_on"] = None
        return True

    def assign(self, db, fid, deliver_channel, assigned_on, account=None):
        self.calls.append(("assign", str(fid), deliver_channel, account))
        r = self.rows.get(str(fid))
        if not r or r.get("status") not in ("draft", "blocked"):
            return False
        r["deliver_channel"] = deliver_channel
        r["assigned_on"] = assigned_on
        if account is not None:
            r["account"] = account
        return True

    def stock_summary(self, db):
        by = {}
        for r in self.rows.values():
            if r.get("status") == "draft":
                by[r.get("partner") or ""] = by.get(r.get("partner") or "", 0) + 1
        return {"total": sum(by.values()), "by_partner": by, "target_min": 10, "target_max": 15,
                "refill_start": [6, 8]}


def row(i, partner="coupang_travel", mall="", valid_until="2027-02-28", ongoing=False, title=None,
        status="draft", assigned_on=None, deliver_channel="", account="commafinds", raw=None, queue_reason="",
        valid_from="2026-12-01"):
    return {"id": "f%02d" % i, "hub_slug": "partner-%s-slug-%02d" % (partner, i), "partner": partner, "mall": mall,
            "title": title or ("테스트 특가 %02d" % i), "valid_from": valid_from,
            "valid_until": None if ongoing else valid_until,
            "ongoing": ongoing, "as_of": "2026-12-29", "status": status, "assigned_on": assigned_on,
            "deliver_channel": deliver_channel, "account": account, "created_at": "2026-12-29T09:%02d:00+09:00" % i,
            "raw": raw or {}, "queue_reason": queue_reason}


TODAY = "2026-12-30"       # 수요일


# ====================================================================== A. 배분표
# 2027-01-02 STAB-2 (v1.4 4+4): 항상 8건 — 월·수·금은 티스토리 1건을 네이버 1건으로 대체(수요일 = Threads 4 + 티스토리 3 + 네이버 1)
for day, tistory, naver in (("2026-12-28", 3, 1), ("2026-12-29", 4, 0), ("2026-12-30", 3, 1), ("2026-12-31", 4, 0),
                            ("2027-01-01", 3, 1), ("2027-01-02", 4, 0), ("2027-01-03", 4, 0)):
    sl = PL.slots_for_day(day)
    check("A1 slots_for_day(%s %s) — 총 8 · threads_a 2 · threads_b 2 · tistory %d · naver %d · pinterest 0" %
          (day, "월화수목금토일"[date.fromisoformat(day).weekday()], tistory, naver),
          len(sl) == 8 and sl.count("threads_a") == 2 and sl.count("threads_b") == 2 and sl.count("pinterest") == 0
          and sl.count("tistory") == tistory and sl.count("naver") == naver, sl)
check("A2 NAVER_WEEKDAYS = 월·수·금(주 3회 이하) · BASE_SLOTS 8 = Threads 4 + 티스토리 4 · pinterest 없음",
      PL.NAVER_WEEKDAYS == (1, 3, 5) and len(PL.BASE_SLOTS) == 8
      and PL.BASE_SLOTS.count("threads_a") == 2 and PL.BASE_SLOTS.count("threads_b") == 2
      and PL.BASE_SLOTS.count("tistory") == 4 and "pinterest" not in PL.BASE_SLOTS, PL.BASE_SLOTS)

# ====================================================================== B. 자격
check("B1 pinterest_eligible — valid_until >= 오늘+4 · 경계(=today+4) 통과 · 그 아래 0",
      PL.pinterest_eligible(row(1, valid_until="2027-01-03"), TODAY) is True
      and PL.pinterest_eligible(row(1, valid_until="2027-01-02"), TODAY) is False)
check("B2 pinterest_eligible — ongoing·골드박스 제목·골드박스 raw 모두 제외",
      PL.pinterest_eligible(row(1, ongoing=True, valid_until=None), TODAY) is False
      and PL.pinterest_eligible(row(1, title="원마운트 골드박스 스노우파크"), TODAY) is False
      and PL.pinterest_eligible(row(1, raw={"tag": "골드박스"}), TODAY) is False
      and PL.pinterest_eligible(row(1, valid_until="2027-02-28", title="일반 겨울 특가"), TODAY) is True)
check("B3 stock_eligible — D-2(오늘+2) 경계 통과 · 그 아래 0 · ongoing 통과",
      PL.stock_eligible(row(1, valid_until="2027-01-01"), TODAY) is True
      and PL.stock_eligible(row(1, valid_until="2026-12-31"), TODAY) is False
      and PL.stock_eligible(row(1, ongoing=True, valid_until=None), TODAY) is True)
check("B4 stock_eligible — 시작일 전(valid_from > 오늘) 0 · 시작일 == 오늘 통과 · valid_from 없음 통과",
      PL.stock_eligible(row(1, valid_until="2027-01-01", valid_from="2026-12-31"), TODAY) is False
      and PL.stock_eligible(row(1, valid_until="2027-01-01", valid_from="2026-12-30"), TODAY) is True
      and PL.stock_eligible({k: v for k, v in row(1, valid_until="2027-01-01").items() if k != "valid_from"}, TODAY) is True)


def wire(rows):
    st = FakeStore(rows)
    PL.STORE = st
    return st


# ====================================================================== C. 배정 (수요일 8건)
pool = [row(1, "coupang_travel"), row(2, "coupang_travel"), row(3, "coupang_travel"), row(4, "coupang_travel"),
        row(5, "adpick", mall="trip.com"), row(6, "adpick", mall="trip.com"), row(7, "adpick", mall="myrealtrip"),
        row(8, "adpick", mall="myrealtrip"), row(9, "ohou"), row(10, "ohou"), row(11, "ohou"),
        row(12, "tenping"), row(13, "tenping")]
st = wire(pool)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
ev = res["evidence"]
got = [a["channel"] for a in ev["assigned"]]
check("C1 수요일 8건 배정 — threads_a 2 · threads_b 2 · tistory 3 · naver 1 · pinterest 0",
      len(got) == 8 and got.count("threads_a") == 2 and got.count("threads_b") == 2 and got.count("pinterest") == 0
      and got.count("tistory") == 3 and got.count("naver") == 1, got)
asg = st.rows
today_asg = [r for r in asg.values() if r.get("assigned_on") == TODAY]
check("C2 assigned_on=오늘 · deliver_channel 기록 · 8건 서로 다른 id · 같은 날 같은 hub_slug 중복 0",
      len(today_asg) == 8 and len({r["id"] for r in today_asg}) == 8 and all(r["deliver_channel"] for r in today_asg)
      and len({str(r.get("hub_slug") or "") for r in today_asg}) == 8, [r.get("hub_slug") for r in today_asg])
check("C3 account — threads_a → commafinds · threads_b → comma",
      all(r["account"] == "commafinds" for r in today_asg if r["deliver_channel"] == "threads_a")
      and all(r["account"] == "comma" for r in today_asg if r["deliver_channel"] == "threads_b"))
b_partners = [r["partner"] for r in today_asg if r["deliver_channel"] == "threads_b"]
check("C4 Threads B(@comma.seat) — 생활 축(ohou·tenping) 우선 배정",
      len(b_partners) == 2 and all(p in ("ohou", "tenping") for p in b_partners), b_partners)
partner_counts = {}
for r in today_asg:
    partner_counts[r["partner"]] = partner_counts.get(r["partner"], 0) + 1
check("C5 같은 날 같은 제휴사(축) 최대 2건", max(partner_counts.values()) <= 2, partner_counts)
mall_counts = {}
for r in today_asg:
    m = str(r.get("mall") or "")
    if m:
        mall_counts[m] = mall_counts.get(m, 0) + 1
check("C6 같은 날 같은 mall 최대 1건", all(v <= 1 for v in mall_counts.values()), mall_counts)
pin = [r for r in today_asg if r["deliver_channel"] == "pinterest"]
check("C7 Pinterest 배정 0 — v1.4 4+4 는 8건 배분에서 pinterest 제외",
      len(pin) == 0, pin)
check("C8 note — '전단지 배정' · 배정 8건 · 재고 13건", "전단지 배정" in res["note"] and "배정 8건" in res["note"]
      and ev["stock"]["total"] == 13, res["note"])

# 2027-01-02 STAB-2 — 네이버 배정 행(발행 핸들러 없음) 정리: 다음 전단지 데이에 해제 → 재배정 후보(누적 0)
rows_n = [row(1, "adpick", assigned_on="2026-12-28", deliver_channel="naver"),
          row(2, "coupang_travel"), row(3, "ohou"), row(4, "tenping"), row(5, "adpick"),
          row(6, "coupang_travel"), row(7, "ohou"), row(8, "tenping"), row(9, "adpick"), row(10, "coupang_travel")]
st = wire(rows_n)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
check("C13 지난 네이버 배정 행 → 해제·재배정(누적 0) · 오늘 naver 1건은 새 배정",
      st.rows["f01"]["assigned_on"] == TODAY and st.rows["f01"]["deliver_channel"] != "naver"
      and len([r for r in st.rows.values() if r.get("assigned_on") == TODAY and r.get("deliver_channel") == "naver"]) == 1
      and sum(1 for r in st.rows.values() if r.get("deliver_channel") == "naver") == 1,
      (st.rows["f01"].get("deliver_channel"), st.rows["f01"].get("assigned_on")))

# 화요일 → naver 0 (7건)
st = wire(pool)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 29, 7, 55, tzinfo=PL.KST))
got = [a["channel"] for a in res["evidence"]["assigned"]]
check("C9 화요일 — naver 0 · tistory 4 · 8건 배정", len(got) == 8 and "naver" not in got and got.count("tistory") == 4, got)

# 축 상한 2 — 4축 각 2건이면 8건 가능 · 3축뿐이면 6건에서 멈춤
pool3 = [row(i, "coupang_travel") for i in range(1, 5)] + [row(i, "adpick") for i in range(5, 9)] + [row(i, "ohou") for i in range(9, 12)]
st = wire(pool3)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
got = [a["channel"] for a in res["evidence"]["assigned"]]
skipped = [s for s in res["evidence"]["skipped"] if s.get("reason") == "no_candidate"]
check("C10 축 상한 2 — 3축(각 3건)이면 6건만 배정 · 남은 슬롯 no_candidate(억지 배정 0)",
      len(got) == 6 and len(skipped) == 1 and skipped[0].get("channel") == "tistory", (got, skipped))

# Pinterest 자격 — valid_until 이 오늘+3 뿐이면 pinterest 슬롯 비움
pool_short = [row(i, p, valid_until="2027-01-02") for i, p in enumerate(
    ["coupang_travel", "coupang_travel", "coupang_travel", "adpick", "adpick", "adpick", "ohou", "ohou", "tenping", "tenping"], 1)]
st = wire(pool_short)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
got = [a["channel"] for a in res["evidence"]["assigned"]]
skipped = [s for s in res["evidence"]["skipped"] if s.get("reason") == "no_candidate"]
check("C11 pinterest 슬롯 없음 — 유효기간이 짧아도(오늘+3) pinterest 배정 0 · 8건 배정",
      got.count("pinterest") == 0 and len(got) == 8 and not any(s.get("channel") == "pinterest" for s in skipped),
      (got, skipped))

# 골드박스 제목은 pinterest 에 가지 않는다 (긴 기간이어도)
pool_gold = [row(i, "coupang_travel", valid_until="2027-02-28", title="원마운트 골드박스 스노우파크 %d" % i) for i in range(1, 5)] \
            + [row(i, "adpick", valid_until="2027-02-28") for i in range(5, 9)]
st = wire(pool_gold)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
pin = [a for a in res["evidence"]["assigned"] if a["channel"] == "pinterest"]
check("C12 골드박스 제목 상품도 pinterest 배정 0 (pinterest 슬롯 없음)",
      len(pin) == 0 and not any(s.get("channel") == "pinterest" for s in res["evidence"]["skipped"]),
      pin)

# ====================================================================== D. 재배정
rows_d = [
    row(1, "coupang_travel", assigned_on="2026-12-29", deliver_channel="threads_a"),     # 지난 배정 → 해제 후 재배정
    row(2, "adpick", valid_until="2026-12-31", assigned_on="2026-12-29", deliver_channel="threads_a"),  # 기한 지남 → expired
    row(3, "ohou", status="ready", assigned_on="2026-12-29", deliver_channel="threads_b"),   # ready → draft 복귀
    row(4, "tenping", status="queued", assigned_on="2026-12-29", deliver_channel="pinterest", queue_reason="7_3_wait"),
    row(5, "coupang_travel"), row(6, "adpick"), row(7, "ohou"), row(8, "tenping"),
    row(9, "coupang_travel"), row(10, "adpick"), row(11, "ohou"), row(12, "tenping"),
]
st = wire(rows_d)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
ev = res["evidence"]
check("D1 지난 assigned_on draft → 배정 해제 후 오늘 재배정 (재배정 목록 포함 · 오늘 assigned_on)",
      st.rows["f01"]["assigned_on"] == TODAY and st.rows["f01"]["deliver_channel"] != ""
      and any("partner-coupang_travel-slug-01" == x for x in ev["reassigned"]), ev["reassigned"])
check("D2 지난 assigned_on + valid_until < 오늘+2 → expired (재배정 안 함)",
      st.rows["f02"]["status"] == "expired" and any(str(x).endswith("slug-02") for x in ev["expired"])
      and not any(a["flyer_id"] == "f02" for a in ev["assigned"]), (st.rows["f02"]["status"], ev["expired"]))
check("D3 지난 assigned_on ready → draft 복귀 · 배정 해제(재배정 가능)",
      st.rows["f03"]["status"] == "draft" and any(x == "partner-ohou-slug-03" for x in ev["reassigned"]))
check("D4 지난 assigned_on queued → draft 복귀 · queue_reason 비움",
      st.rows["f04"]["status"] == "draft" and st.rows["f04"].get("queue_reason") == "")
check("D5 오늘 이미 배정된 슬롯은 다시 채우지 않는다 — 오늘 배정 8건 초과 0",
      len([r for r in st.rows.values() if r.get("assigned_on") == TODAY]) == 8,
      [r["id"] for r in st.rows.values() if r.get("assigned_on") == TODAY])

# 오늘 이미 threads_a 2건 배정 → threads_a 새 배정 0
rows_e = [row(1, "coupang_travel", assigned_on=TODAY, deliver_channel="threads_a"),
          row(2, "adpick", assigned_on=TODAY, deliver_channel="threads_a"),
          row(3, "ohou"), row(4, "tenping"), row(5, "coupang_travel"), row(6, "adpick"), row(7, "ohou"),
          row(8, "tenping"), row(9, "coupang_travel"), row(10, "adpick")]
st = wire(rows_e)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
got = [a["channel"] for a in res["evidence"]["assigned"]]
check("D6 오늘 threads_a 2건이 이미 배정 → threads_a 새 배정 0 · 나머지 슬롯만(6건)",
      got.count("threads_a") == 0 and len(got) == 6, got)

# 2026-12-31 DF — 시작일 전(valid_from > 오늘) 상품: 어제 배정은 폐기(expired)가 아니라 배정만 해제 · 오늘 풀에서도 제외
rows_f = ([row(1, "coupang_travel", assigned_on="2026-12-29", deliver_channel="threads_a", valid_from="2027-01-03")]
          + [row(i, "coupang_travel", valid_from="2027-01-03") for i in range(2, 6)]
          + [row(i, p) for i, p in enumerate(["adpick", "ohou", "tenping", "coupang_travel", "adpick", "ohou",
                                              "tenping", "coupang_travel", "adpick"], 10)])
st = wire(rows_f)
res = PL.run_plan(None, now=__import__("datetime").datetime(2026, 12, 30, 7, 55, tzinfo=PL.KST))
ev = res["evidence"]
check("D7 시작일 전 상품 지난 배정 → expired 아님 · 배정 해제(draft·assigned_on null) · 오늘 재배정 0",
      st.rows["f01"]["status"] == "draft" and st.rows["f01"]["assigned_on"] is None
      and not any(a["flyer_id"] == "f01" for a in ev["assigned"])
      and not any(str(x).endswith("slug-01") for x in ev["expired"]), (st.rows["f01"]["status"], ev["expired"]))
check("D8 시작일 전 상품(f02~f05)은 오늘 풀에서도 제외 — 배정 0 · 폐기 0",
      all(st.rows["f0%d" % i]["assigned_on"] is None and st.rows["f0%d" % i]["status"] == "draft" for i in range(2, 6)))

# ====================================================================== E. 정적
src = (HERE / "mw_flyer_plan.py").read_text(encoding="utf-8")
check("E1 정적 — 외부 게시·네트워크 호출 0 (urllib·requests·publish_threads 0)",
      "urllib" not in src and "requests" not in src and "publish_threads" not in src)
check("E2 정적 — 새 표·직접 INSERT/UPDATE 없음(store 함수만 사용)",
      "insert into" not in src.lower() and "update public." not in src.lower())
check("E3 정적 — run_plan 배정(슬롯 채우기) 전에 run_daily_fill_shortage 호출 · 실패해도 배정은 계속(try/except)",
      "from mw_sns import run_daily_fill_shortage" in src
      and src.index("run_daily_fill_shortage(db, now)") < src.index("# 2) 슬롯 채우기")
      and "except Exception as error" in src and '"daily_fill"' in src)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
