# -*- coding: utf-8 -*-
"""selfcheck_news_handoff.py — 비쇼핑 뉴스 2채널 뮤즈 결과 JSON 검증·보정(mw_news_handoff) 자체 점검 (2026-12-24 N9)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: 파싱 · 골든 예시 2개 ok · v5 예시 skip · reject skip · 식별자 대조 · 숫자 토큰 대조 · official→card ·
      reuse_of 정리(3개 보정) · 자막 상한·title 40자 · 슬롯 멱등(category='제작'·moa_trigger) · skipped(중복 알림 0) ·
      늦은 답(슬롯 0·알림 0) · _EMG_SQL 오인 방지 · mp4-wait 예외(muse-news-) · 미감지 sweep
"""
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"   # 기존 골든(인물 실사 혼합) 검증은 photo_mixed 모드로

import mw_news_handoff as M  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 2026-12-24 N3 — 계약 v5 완성 예시(지시문 예시와 같은 문자열 그대로 재사용)
import mw_moa_trigger as T  # noqa: E402

LH_EXAMPLE = T._NEWS_EXAMPLE_LIGHTHOUSE            # photo_mixed 예시(person 실사 · 4장면)
VT_EXAMPLE = T._NEWS_EXAMPLE_VECTOR                # photo_mixed 예시(3장면)
LH_CARD_EXAMPLE = T._NEWS_EXAMPLE_LIGHTHOUSE_CARD  # card_only 예시(4장면)
VT_CARD_EXAMPLE = T._NEWS_EXAMPLE_VECTOR_CARD      # card_only 예시(3장면)
GAKKEUM_EXAMPLE = T._NEWS_EXAMPLE_GAKKEUM          # 오늘의 한 장 카드뉴스 7장 예시


def _handoff(ex):
    p = json.loads(ex)
    return {k: p.get(k) for k in ("task_id", "slot_key", "run_date", "channel", "topic", "facts", "source")}


def _entry(ex):
    p = json.loads(ex)
    return {"task_id": p["task_id"], "key": "news:task:" + p["task_id"], "task_no": "TASK-900", "block_id": "blk-1",
            "title": "[뮤즈 뉴스 자료] " + p["channel"], "channel": p["channel"], "topic": p["topic"],
            "run_date": p["run_date"], "handoff": _handoff(ex), "meeting": {"result": "pass"}}


class FakeDB:
    """SQL 을 기록만 한다. lab_settings 중복 키 insert 는 첫 번째만 행을 돌려준다."""
    def __init__(self):
        self.sqls = []
        self.keys = set()

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.lab_settings" in sql:
            if "news_skip:" in sql and "news_skip:first" not in self.keys and "do nothing" in sql:
                k = sql.split("values (")[1].split(",")[0]
                if k in self.keys:
                    return []
                self.keys.add(k)
                return [{"key": "k"}]
            k = sql.split("values (")[1].split(",")[0] if "values (" in sql else sql[:20]
            if k in self.keys:
                return []
            self.keys.add(k)
            return [{"key": "k"}]
        return []


# 1) 파싱
_md = "설명\n```json\n{\"version\":4,\"status\":\"ok\"}\n```\n끝"
check("parse_result: 코드블록 JSON 추출", M.parse_result(_md) == {"version": 4, "status": "ok"})
check("parse_result: 코드블록 없으면 None", M.parse_result("json 없음") is None)

# 2) 골든 예시 2개 — 반드시 ("ok", payload)
for name, ex in (("등대", LH_EXAMPLE), ("벡터", VT_EXAMPLE)):
    p = json.loads(ex)
    v, out = M.validate_and_fix(json.loads(ex), {"key": p["channel"]}, None, _handoff(ex))
    check(f"골든 {name}: validate_and_fix → ok", v == "ok", str(out)[:120])
    if v == "ok":
        check(f"골든 {name}: pool_tag 비움", all(s.get("pool_tag") == "" for s in out["scenes"]))
        if p["channel"] == "lighthouse":
            check("골든 등대: 4장면 고정 person→card→person→person",
                  [s["shot"] for s in out["scenes"]] == ["person", "card", "person", "person"])
            check("골든 등대: reuse_of ③④→1", [s["reuse_of"] for s in out["scenes"]] == [0, 0, 1, 1])
            check("골든 등대: tts 공백 제외 195자", sum(len("".join(s["tts"].split())) for s in out["scenes"]) == 195)
        else:
            check("골든 벡터: 첫 장면 person", out["scenes"][0]["shot"] == "person")
            check("골든 벡터: track B", out.get("track") == "B")

# 2-b) 계약 전(v4) 기준 예시는 skip — tts 가 142자 미달
v5_lh = json.loads(LH_EXAMPLE)
for sc in v5_lh["scenes"]:
    sc["tts"] = "짧은 낭독입니다."
v5v, v5o = M.validate_and_fix(v5_lh, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("v5 예시(짧은 tts) → skip(invalid_result)", v5v == "skip" and str(v5o).startswith("invalid_result"), str(v5o)[:80])

# 3) reject → skip(muse_reject)
rej = json.loads(VT_EXAMPLE)
rej["status"] = "reject"
rej["reject_reason"] = "사실과 다름"
rv, ro = M.validate_and_fix(rej, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("reject → skip(muse_reject)", rv == "skip" and str(ro).startswith("muse_reject"), str(ro)[:80])

# 4) 식별자 대조 — 다른 인계의 답
bad = json.loads(VT_EXAMPLE)
bad["task_id"] = "other-task-id"
bv, bo = M.validate_and_fix(bad, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("task_id 불일치 → skip", bv == "skip" and "task_id" in str(bo), str(bo)[:80])
bad2 = json.loads(VT_EXAMPLE)
bad2["topic"] = "다른 주제로 바꿔치기"
b2v, b2o = M.validate_and_fix(bad2, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("topic 교체 → skip", b2v == "skip" and "topic" in str(b2o), str(b2o)[:80])

# 5) 숫자 토큰 대조 — facts 밖 숫자
tok = json.loads(VT_EXAMPLE)
tok["scenes"][0]["tts"] = tok["scenes"][0]["tts"].replace("100원", "999원")
tok["scenes"][0]["text"] = tok["scenes"][0]["text"].replace("100원", "999원")
tv, to = M.validate_and_fix(tok, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("facts 밖 숫자 토큰 → 보정 없이 skip", tv == "skip" and "숫자" in str(to), str(to)[:80])

# 6) official → card 자동 변환 (official_image_url 없음)
off = json.loads(LH_EXAMPLE)
off["scenes"][1]["shot"] = "official"
ov, oo = M.validate_and_fix(off, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("official_image_url 없음 → card 로 자동 변환", ov == "ok" and oo["scenes"][1]["shot"] == "card", str(oo)[:120])

# 7) reuse_of 정리 — 뒤 장면 참조·card 참조는 0, 고유 person 3개면 뒤쪽을 1번 재사용으로 강제
ru = json.loads(LH_EXAMPLE)
ru["scenes"][1]["reuse_of"] = 1        # card 장면이 1번(person)을 참조 → 0 으로 보정
ru["scenes"][2]["reuse_of"] = 0        # ③ 새 이미지
ru["scenes"][3]["reuse_of"] = 0        # ④ 새 이미지 → person 3개 → ④ 를 1번 재사용으로 강제
ruv, ruo = M.validate_and_fix(ru, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("reuse_of: card 참조 → 0 · person 3개 → 뒤쪽(④) 1번 재사용 강제", ruv == "ok" and ruo["scenes"][1]["reuse_of"] == 0
      and ruo["scenes"][3]["reuse_of"] == 1 and ruo["scenes"][2]["reuse_of"] == 0,
      str([s.get("reuse_of") for s in (ruo or {}).get("scenes", [])]))
ru2 = json.loads(LH_EXAMPLE)
ru2["scenes"][2]["reuse_of"] = 3       # 앞이 아닌 뒤 번호 → 0
ru2["scenes"][3]["reuse_of"] = 99
ruv2, ruo2 = M.validate_and_fix(ru2, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("reuse_of: 자기/뒤 번호 → 0", ruv2 == "ok" and ruo2["scenes"][2]["reuse_of"] == 0)

# 8) 자막 상한(등대 16자)·title 40자 초과 → 잘라서 보정
tl = json.loads(LH_EXAMPLE)
tl["scenes"][0]["text"] = "기초연금 34만 원\n받으실 수 있어요 정말로 길게 늘여 쓴 문장입니다"
tl["title"] = "기초연금 최대 34만 원 신청 조건 한눈에 정리해 드리는 아주 긴 제목입니다 정말"
tlv, tlo = M.validate_and_fix(tl, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("자막 한 줄 16자·title 40자 초과 → 보정", tlv == "ok" and all(len(x) <= 16 for x in tlo["scenes"][0]["text"].split("\n"))
      and len(tlo["title"]) <= 40, f"{tlv} {len(tlo.get('title','')) if tlv=='ok' else ''}")

# 9) 슬롯 등록 — category='제작' · slot_key muse-news-<task8> · detail.moa_trigger · 멱등 on conflict
db = FakeDB()
ent = _entry(LH_EXAMPLE)
sk = M.register_produce_slot(db, ent, json.loads(LH_EXAMPLE), None)
sql = db.sqls[-1]
check("register_produce_slot: slot_key muse-news-<task8>", sk == "muse-news-7f3a9c2e", sk)
check("slot: category='제작'·on conflict do nothing", "'제작'" in sql and "on conflict (slot_key) do nothing" in sql)
check("slot: detail 에 moa_trigger·muse_prepared·memo·link", all(x in sql for x in ("moa_trigger", "muse_prepared", "memo", "link")))
check("slot: once_date·grace_min 90·sort_order 1000+시", "once_date" in sql and ", 90, true, 10" in sql, sql[:200])

# 10) handle_result ok → ("ok", slot) + 완료 기록 + 알림 1회(그 뒤 중복 알림 0)
db2 = FakeDB()
hv, ho = M.handle_result(db2, ent, json.loads(LH_EXAMPLE), "https://notion.so/result", None)
check("handle_result ok → slot_key", hv == "ok" and ho == "muse-news-7f3a9c2e", f"{hv} {ho}")
check("handle_result: 원 태스크 completed + task_events", any("update public.tasks set status = 'completed'" in x for x in db2.sqls)
      and any("insert into public.task_events" in x for x in db2.sqls))
check("handle_result: 알림 1회(news_slot:<task_id> 키)", sum(1 for x in db2.sqls if "insert into public.messages" in x) == 1)
_ = M.handle_result(db2, ent, json.loads(LH_EXAMPLE), "https://notion.so/result", None)
check("handle_result 재실행: 중복 알림 0", sum(1 for x in db2.sqls if "insert into public.messages" in x) == 1)

# 11) mark_skipped — 완료·이벤트 → 알림 1회 → state=skipped, 그리고 두 번째 호출은 알림 0
db3 = FakeDB()
ent3 = _entry(VT_EXAMPLE)
order = []
orig_q = db3.q


def _rec(sql):
    order.append("skip_complete" if "status = 'completed'" in sql else ("skip_notify" if "insert into public.messages" in sql else "other"))
    return orig_q(sql)


db3.q = _rec
M.mark_skipped(db3, ent3, "timeout", None)
check("mark_skipped: state=skipped·notified", ent3.get("state") == "skipped" and ent3.get("notified") is True)
check("mark_skipped: 순서 — 완료 기록이 알림보다 먼저", order.index("skip_complete") < order.index("skip_notify") if "skip_notify" in order else False, str(order[:6]))
M.mark_skipped(db3, ent3, "timeout", None)
check("mark_skipped 재호출: 중복 알림 0", sum(1 for x in db3.sqls if "insert into public.messages" in x) == 1)

# 12) record_late_reply — 기록만(알림 0·슬롯 0)
db4 = FakeDB()
M.record_late_reply(db4, ent3, "https://notion.so/late", None)
check("record_late_reply: 알림 0 · 슬롯 0 · task_events 만", not any("insert into public.messages" in x for x in db4.sqls)
      and not any("insert into public.schedule_plan" in x for x in db4.sqls)
      and any("insert into public.task_events" in x for x in db4.sqls))
check("record_late_reply: late_url 기록", ent3.get("late_url") == "https://notion.so/late")

# 13) _EMG_SQL 오인 방지 — detail.moa_trigger 가 있으면 _emg_payload 는 None
try:
    import mw_moa_trigger as T
    from datetime import datetime
    now = datetime.now(T.KST)
    row = {"slot_key": "muse-news-7f3a9c2e", "start_min": now.hour * 60 + now.minute, "title": "t",
           "detail": {"emergency": True, "handler": "produce", "moa_trigger": {"state": "news"}}}
    check("_emg_payload: detail.moa_trigger 있으면 None(긴급 편성 오인 방지)", T._emg_payload(row, now, 90) is None)
except Exception as err:  # noqa: BLE001
    check("mw_moa_trigger import", False, str(err)[:120])

try:
    import mw_a1_producer as P
    check("mp4-wait 예외: register_pending_slot 이 muse-news- 를 source_slot 스킵에서 제외",
          "muse-news-" in inspect.getsource(P.register_pending_slot))
except Exception as err:  # noqa: BLE001
    check("mw_a1_producer import", False, str(err)[:120])

# 14) sweep_undetected — 120분 넘긴 [MUSE_NEWS] → skipped(undetected_expired)
try:
    import mw_moa_trigger as T
    from datetime import datetime, timedelta

    class SweepDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if "from public.tasks where assignee='모아'" in sql:
                old = (datetime.now(T.KST) - timedelta(minutes=200)).isoformat()
                d = json.dumps({"task_id": "aaaaaaaa-1111-2222-3333-444444444444", "channel": "vector",
                                "topic": "t", "run_date": datetime.now(T.KST).date().isoformat()})
                return [{"id": "aaaaaaaa-1111-2222-3333-444444444444", "title": "[뮤즈 뉴스 자료] 벡터 — t",
                         "description": "[MUSE_NEWS]\n" + d, "status": "pending", "created_at": old}]
            return []

    sdb = SweepDB()
    swept = T.sweep_undetected(sdb, None)
    check("sweep_undetected: 120분 미감지 → 1건 정리", len(swept) == 1, str(swept))
    check("sweep_undetected: skipped(undetected_expired) 기록", any("undetected_expired" in x for x in sdb.sqls))
except Exception as err:  # noqa: BLE001
    check("sweep_undetected 실행", False, str(err)[:160])

# 15) 2026-12-24 A안 — card_only 모드(기본): 인물 실사 없이 전 장면 card 로 정리 · card_facts 필수 · official 조건
os.environ["NEWS_VISUAL_MODE"] = "card_only"
co_lh = json.loads(LH_CARD_EXAMPLE)
cv, co = M.validate_and_fix(co_lh, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("card_only 등대: 전 장면 card 정리", cv == "ok" and [s["shot"] for s in co["scenes"]] == ["card"] * 4, str(co)[:120])
check("card_only 등대: reuse_of 전부 0", cv == "ok" and [s["reuse_of"] for s in co["scenes"]] == [0, 0, 0, 0])
co_vt = json.loads(VT_CARD_EXAMPLE)
vv, vo = M.validate_and_fix(co_vt, {"key": "vector"}, None, _handoff(VT_CARD_EXAMPLE))
check("card_only 벡터: 전 장면 card 정리", vv == "ok" and [s["shot"] for s in vo["scenes"]] == ["card"] * 3, str(vo)[:120])
nf = json.loads(VT_CARD_EXAMPLE)
nf["card_facts"] = []
nv, no = M.validate_and_fix(nf, {"key": "vector"}, None, _handoff(VT_CARD_EXAMPLE))
check("card_only: card_facts 없음 → skip", nv == "skip" and "card_facts" in str(no), str(no)[:80])
offc = json.loads(LH_CARD_EXAMPLE)
offc["scenes"][1]["shot"] = "official"
offc["scenes"][1]["image_url"] = "https://www.mohw.go.kr/img/poster.jpg"
offc_h = _handoff(LH_CARD_EXAMPLE)
offc_h["source"] = {**(offc_h.get("source") or {}), "official_image_url": "https://www.mohw.go.kr/img/poster.jpg"}
ov2, oo2 = M.validate_and_fix(offc, {"key": "lighthouse"}, None, offc_h)
check("card_only: official_image_url 있으면 ② official 유지", ov2 == "ok" and [s["shot"] for s in oo2["scenes"]] == ["card", "official", "card", "card"], str(oo2)[:120])
offc2 = json.loads(LH_CARD_EXAMPLE)
offc2["scenes"][1]["shot"] = "official"
ov3, oo3 = M.validate_and_fix(offc2, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("card_only: official_image_url 없으면 card 로 정리", ov3 == "ok" and oo3["scenes"][1]["shot"] == "card", str(oo3)[:120])
offc3 = json.loads(LH_CARD_EXAMPLE)
offc3["scenes"][1]["shot"] = "official"            # image_url 비움 → 서버가 인계 값으로 채움(C2)
offc3_h = _handoff(LH_CARD_EXAMPLE)
offc3_h["source"] = {**(offc3_h.get("source") or {}), "official_image_url": "https://www.mohw.go.kr/img/poster.jpg"}
ov4, oo4 = M.validate_and_fix(offc3, {"key": "lighthouse"}, None, offc3_h)
check("card_only: official·image_url 빈값 → 서버 자동 채움(C2)",
      ov4 == "ok" and oo4["scenes"][1]["shot"] == "official"
      and oo4["scenes"][1].get("image_url") == "https://www.mohw.go.kr/img/poster.jpg", str(oo4)[:120])

# 16) 2026-12-24 N3 — 계약 v5: 숫자 상한 ≤2 · 날짜·기간 제외 · card_facts=장면 수 · 카드 불릿 교차 중복 0 · tts 142~200 경계
check("v5: card_only 등대 예시 tts 공백 제외 195자",
      sum(len("".join(s["tts"].split())) for s in json.loads(LH_CARD_EXAMPLE)["scenes"]) == 195)
check("v5: 날짜·기간 제외 패턴 5종 단일 목록 — 2026년·12월 31일·3개월·2주·3일·1월·YYYY-MM-DD 제외",
      M.capped_number_tokens("2026년 12월 31일 3개월 2주 3일 1월 2026-12-23 34만 원 65세") == ["34", "65"])
check("v5: 핵심 수치 단위(원·%·명·개·회·시간·분·초·세)는 센다",
      len(set(M.capped_number_tokens("34만 원 32% 3명 2개 5회 1시간 20분 15초 65세"))) == 9)
check("v5: 한글 수사(한 푼·두 분)는 숫자 토큰 아님", M.capped_number_tokens("한 푼도 두 분 모두") == [])
n3 = json.loads(VT_CARD_EXAMPLE)
n3["scenes"][0]["tts"] = n3["scenes"][0]["tts"].replace("이거 모르고 일하면 손해 봐.", "200원 300원 손해 봐.")
n3["card_facts"][0] = "200원 인상"
n3h = _handoff(VT_CARD_EXAMPLE)
n3h["facts"] = list(n3h.get("facts") or []) + ["200원 인상", "300원 인상"]
v, out = M.validate_and_fix(n3, {"key": "vector"}, None, n3h)
check("v5: 숫자 3개 이상 → skip(숫자 N개·상한 초과)", v == "skip" and "숫자" in str(out) and "상한" in str(out), str(out)[:80])
dt = json.loads(VT_CARD_EXAMPLE)
dt["scenes"][1]["tts"] = "2026년 12월 31일 3개월 2주 3일까지 적용돼. 정산표 챙겨 봐."
dth = _handoff(VT_CARD_EXAMPLE)
dth["facts"] = list(dth.get("facts") or []) + ["2026년 12월 31일", "3개월", "2주", "3일"]
v, out = M.validate_and_fix(dt, {"key": "vector"}, None, dth)
check("v5: 날짜·기간 표현은 숫자 상한에서 제외 → ok", v == "ok", str(out)[:120])
cfn = json.loads(LH_CARD_EXAMPLE)
cfn["card_facts"] = cfn["card_facts"][:3]
v, out = M.validate_and_fix(cfn, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: card_facts 개수 ≠ 장면 수 → skip", v == "skip" and "card_facts 개수" in str(out), str(out)[:80])
dup = json.loads(LH_CARD_EXAMPLE)
dup["card_facts"][1] = dup["card_facts"][0]
v, out = M.validate_and_fix(dup, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 카드 불릿 교차 중복 → skip", v == "skip" and "중복" in str(out), str(out)[:80])
dup2 = json.loads(LH_CARD_EXAMPLE)
dup2["scenes"][2]["text"] = dup2["scenes"][0]["text"]
v, out = M.validate_and_fix(dup2, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 장면 text 줄 교차 중복 → skip", v == "skip" and "중복" in str(out), str(out)[:80])


def _fit_tts(p, total):
    """등대 tts 총량을 정확히 total 자(공백 제외)로 맞춘 검증용 대본 — 0~2번은 숫자 없는 문장, 4번은 질문·구독."""
    sc = p["scenes"]
    tail = "부모님도 받고 계신가요? 구독해 주세요."
    fixed = len("".join(tail.split()))
    remain = int(total) - fixed
    for idx in (0, 1, 2):
        n = remain // 3 + (1 if idx < remain % 3 else 0)
        sc[idx]["tts"] = ("확인하세요." * 40)[:n]
    sc[3]["tts"] = tail
    return p


v, out = M.validate_and_fix(_fit_tts(json.loads(LH_CARD_EXAMPLE), 142), {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 등대 tts 142자 경계 → ok", v == "ok", str(out)[:80])
lo_bad = json.loads(LH_CARD_EXAMPLE)
for s in lo_bad["scenes"]:
    s["tts"] = "짧아요."
lo_bad["scenes"][3]["tts"] = "구독해 주세요?"
v, out = M.validate_and_fix(lo_bad, {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 등대 tts 142자 미달 → skip", v == "skip" and "142~200" in str(out), str(out)[:80])
v, out = M.validate_and_fix(_fit_tts(json.loads(LH_CARD_EXAMPLE), 200), {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 등대 tts 200자 경계 → ok", v == "ok", str(out)[:80])
v, out = M.validate_and_fix(_fit_tts(json.loads(LH_CARD_EXAMPLE), 201), {"key": "lighthouse"}, None, _handoff(LH_CARD_EXAMPLE))
check("v5: 등대 tts 200자 초과 → skip", v == "skip" and "142~200" in str(out), str(out)[:80])

# 17) 2026-12-24 N3 — 오늘의 한 장(gakkeum) 카드뉴스 7장 계약 분기
def _gk_handoff():
    p = json.loads(GAKKEUM_EXAMPLE)
    return {"task_id": p["task_id"], "slot_key": p["slot_key"], "run_date": p["run_date"],
            "channel": "gakkeum", "topic": p["topic"], "facts": ["버스요금 10% 인상"],
            "source": {"name": "서울신문", "date": "2026-12-24", "url": "https://x"}}


gkv, gko = M.validate_and_fix(json.loads(GAKKEUM_EXAMPLE), {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: 카드뉴스 완성 예시 validate → ok · version 5",
      gkv == "ok" and gko.get("version") == 5 and gko.get("channel") == "gakkeum", str(gko)[:120])
bad = json.loads(GAKKEUM_EXAMPLE); bad["status"] = "reject"; bad["reject_reason"] = "범위 밖"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: reject → skip(muse_reject)", v == "skip" and str(out).startswith("muse_reject"), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["channel"] = "vector"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: channel 불일치 → skip", v == "skip" and "channel" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cards"] = bad["cards"][:3]
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: cards 4 아님 → skip", v == "skip" and "카드뉴스" in str(out), str(out)[:80])
bad = json.loads(GAKKEUM_EXAMPLE); bad["tts"] = bad["tts"][:6]
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: tts 7줄 아님 → skip", v == "skip", str(out)[:80])
bad = json.loads(GAKKEUM_EXAMPLE); bad["tts"][0] = bad["tts"][0] + " 가나다라마바사아자차카타파하가나다라마바사아자차카타파하"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: tts 92~124자 밖 → skip", v == "skip" and "92~124" in str(out), str(out)[:80])
okamt = json.loads(GAKKEUM_EXAMPLE); okamt["tts"][0] = okamt["tts"][0] + " 150원 차이예요."
v, out = M.validate_and_fix(okamt, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: 금액 '150원' 은 금지어 '0원' 오탐 아님 → ok", v == "ok", str(out)[:80])
bad0 = json.loads(GAKKEUM_EXAMPLE); bad0["tts"][0] = "배송비 0원 이벤트가 시작됐어요."
v, out = M.validate_and_fix(bad0, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: 단독 '0원' 금지어 → skip", v == "skip" and "금지어" in str(out), str(out)[:60])
# 2026-12-24 N3(v1.2) — 정렬 규격(표지 sub ≤26 · 불릿 정확히 2줄 · 구독 정확히 1개 · cta ≤20자 · sources name+date)
bad = json.loads(GAKKEUM_EXAMPLE); bad["cover"]["sub"] = "가" * 27
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): 표지 부제 26자 초과 → skip", v == "skip" and "부제" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cards"][0]["lines"] = bad["cards"][0]["lines"] + ["셋째 줄"]
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): 불릿 3줄 → skip(정확히 2줄)", v == "skip" and "2줄" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cta_sns"]["line"] = "구독하고 구독해 두세요"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): '구독' 2개 → skip", v == "skip" and "구독" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cta_sns"]["line"] = "저장하고 구독해 주세요"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): '저장' 섞임(구독 1개) → skip", v == "skip" and "저장" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cta_sns"]["line"] = "다음에도 보려면 꼭 구독해 두세요 여러분"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): cta 20자 초과 → skip", v == "skip" and "마무리" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["sources"] = [{"name": "서울신문"}]
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum(정렬): sources 날짜 없음 → skip", v == "skip" and "sources" in str(out), str(out)[:60])
check("v5: 날짜 제외 정규식 적용 순서 — 긴 패턴(YYYY-MM-DD → M월 D일 → N개월 → N주 → N년 → M월 → N일)",
      M._strip_date_period("2026-12-23 12월 31일 3개월 2주 2026년 1월 3일 99원").split() == ["99원"],
      str(M._strip_date_period("2026-12-23 12월 31일 3개월 2주 2026년 1월 3일 99원")))
bad = json.loads(GAKKEUM_EXAMPLE); bad["cta_sns"] = {"line": "다음에 또 보세요"}
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: cta '구독' 없음 → skip", v == "skip" and "구독" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["sources"] = []
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: sources 없음 → skip", v == "skip", str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["cover"]["title"] = "무료 겨울 정보"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: 금지어(무료) → skip", v == "skip" and "금지어" in str(out), str(out)[:60])
bad = json.loads(GAKKEUM_EXAMPLE); bad["topic"] = "바꿔치기"
v, out = M.validate_and_fix(bad, {"key": "gakkeum"}, None, _gk_handoff())
check("gakkeum: topic 교체 금지 → skip", v == "skip" and "topic" in str(out), str(out)[:60])
db5 = FakeDB()
gk_entry = {"task_id": "5b2c7d1e-3a4f-4b6c-8d9e-0f1a2b3c4d5e", "key": "news:task:5b2c7d1e-3a4f-4b6c-8d9e-0f1a2b3c4d5e",
            "task_no": "TASK-902", "block_id": "blk-g1", "title": "[뮤즈 뉴스 자료] 오늘의 한 장 — 버스요금",
            "channel": "gakkeum", "topic": json.loads(GAKKEUM_EXAMPLE)["topic"],
            "run_date": "2026-12-24", "handoff": _gk_handoff(), "meeting": {"result": "pass"}}
gsk = M.register_produce_slot(db5, gk_entry, json.loads(GAKKEUM_EXAMPLE), None)
gsql = db5.sqls[-1]
check("gakkeum slot: slot_key muse-news-<task8>", gsk == "muse-news-5b2c7d1e", gsk)
check("gakkeum slot: detail cardnews_prepared · news_issue false · channel_name 오늘의 한 장",
      "cardnews_prepared" in gsql and '"news_issue": false' in gsql and "오늘의 한 장" in gsql
      and "muse_prepared" not in gsql.replace("cardnews_prepared", ""), gsql[:200])
check("lighthouse slot: news_issue true · muse_prepared 유지", '"news_issue": true' in sql and "muse_prepared" in sql)
gv, go = M.handle_result(FakeDB(), gk_entry, json.loads(GAKKEUM_EXAMPLE), "https://notion.so/result", None)
check("gakkeum handle_result → ok slot", gv == "ok" and go == "muse-news-5b2c7d1e", f"{gv} {go}")

os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
