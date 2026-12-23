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


LH_EXAMPLE = r'''{
  "version": 4,
  "status": "ok",
  "reject_reason": "",
  "task_id": "7f3a9c2e-1b4d-4e6f-9a80-2c5d7e9f1a3b",
  "slot_key": "news-0900",
  "run_date": "2026-12-23",
  "channel": "lighthouse",
  "track": "",
  "topic": "기초연금 인상 — 월 최대 34만 원",
  "keywords": ["기초연금", "인상", "2026"],
  "facts": ["2026년 기초연금은 만 65세 이상 어르신에게 월 최대 34만 원까지 지급된다.", "부부 두 분이 함께 받으면 합산 월 최대 54만 4천 원이다.", "신청은 주소지 읍·면·동 주민센터나 국민연금공단 지사에서 할 수 있다.", "소득인정액이 기준 중위소득의 32% 이하인 단독가구가 대상이다."],
  "source": {"name": "보건복지부", "date": "2026-12-23", "time": "09:10", "url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_url": "https://www.mohw.go.kr/board.es?mid=a10411010100", "official_image_url": ""},
  "title": "기초연금 최대 34만 원 신청 조건 한눈에",
  "card_facts": ["대상: 만 65세 이상", "월 최대 34만 원", "주민센터에 신청"],
  "scenes": [
    {"text": "기초연금 34만 원\n받으실 수 있어요", "tts": "2026년 기초연금, 최대 월 34만 원까지 받으실 수 있어요. 대상부터 신청 방법까지 차근차근 알려 드릴게요. 지금 바로 확인해 보세요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "70대 한국 여성, 밝은 집 거실", "must_not_show": "글자·간판·로고·번호판", "image_query": "senior Korean woman smiling at home", "image_prompt": "realistic photo of a Korean woman in her 70s sitting in a bright living room, no text"},
    {"text": "만 65세 이상\n월 최대 34만 원", "tts": "대상은 만 65세 이상 어르신이에요. 월 최대 34만 원, 부부는 합쳐서 54만 4천 원까지 받으실 수 있어요. 소득인정액이 기준 중위소득의 32% 이하이면 받으실 수 있어요.", "shot": "card", "image_mode": "card", "pool_tag": "", "reuse_of": 0, "must_show": "대상·금액", "must_not_show": "기사에 없는 수치", "image_query": "", "image_prompt": ""},
    {"text": "신청은 주민센터에서\n하시면 돼요", "tts": "신청은 주소지 주민센터나 국민연금공단 지사에서 하시면 돼요. 소득인정액이 기준 중위소득의 32% 이하면 받으실 수 있어요. 어렵지 않으니까 꼭 신청해 보세요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 인물·공간", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""},
    {"text": "부모님께도\n꼭 알려 드려요", "tts": "부모님께도 꼭 알려 드리세요. 부모님이 지금 받고 계신가요? 헷갈리는 부분은 댓글로 남겨 주시고, 구독도 눌러 주세요.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 인물·공간", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""}
  ],
  "notes": ""
}'''
VT_EXAMPLE = r'''{
  "version": 4,
  "status": "ok",
  "reject_reason": "",
  "task_id": "3c9e5b1a-7d2f-4a8c-b6e0-9f1d3a5c7e2b",
  "slot_key": "news-1300",
  "run_date": "2026-12-23",
  "channel": "vector",
  "track": "B",
  "topic": "배달 수수료 인상 — 라이더 정산 변화",
  "keywords": ["배달", "수수료", "정산"],
  "facts": ["배달 앱 수수료가 내년 1월부터 건당 100원 인상된다.", "라이더 정산 주기가 주 단위에서 격주 단위로 바뀐다.", "배달의민족과 쿠팡이츠 모두 같은 기준을 적용한다."],
  "source": {"name": "한국경제", "date": "2026-12-23", "time": "11:40", "url": "https://www.hankyung.com/article/2026122312345", "official_url": "", "official_image_url": ""},
  "title": "배달 수수료 인상 — 라이더 정산 달라진다",
  "card_facts": [],
  "scenes": [
    {"text": "수수료 100원 인상", "tts": "수수료가 또 올랐대. 내년 1월부터 건당 100원 인상이라는데, 이거 모르면 손해 보는 거야. 내 정산은 어떻게 바뀌는지 지금부터 한 번 보자.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "검은 헬멧 라이더, 한국 도시 거리", "must_not_show": "그림체·글자·번호판", "image_query": "Korean delivery rider black helmet city street", "image_prompt": "realistic photo of a delivery rider in a black helmet on a Korean city street, no text"},
    {"text": "정산은 격주 단위로", "tts": "주 단위이던 정산이 격주 단위로 바뀐대. 배달의민족도 쿠팡이츠도 같은 기준이라니까. 다음 달부터는 급여명세서 꼼꼼히 챙겨 봐야 할 듯.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 0, "must_show": "검은 헬멧 라이더, 한국 도시 거리", "must_not_show": "그림체·글자·번호판", "image_query": "delivery rider scooter Korean street", "image_prompt": "realistic photo of a delivery scooter on a Korean street, no text"},
    {"text": "너네 회사는 어때?", "tts": "너네 회사는 어때? 정산 제때 들어와? 요즘 라이더들 다 힘들다고 하던데, 너희는 좀 나아? 댓글로 알려 줘. 구독도 눌러 줘.", "shot": "person", "image_mode": "pool", "pool_tag": "", "reuse_of": 1, "must_show": "1번과 같은 라이더", "must_not_show": "다른 인물", "image_query": "", "image_prompt": ""}
  ],
  "notes": ""
}'''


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
            check("골든 등대: tts 공백 제외 253자", sum(len("".join(s["tts"].split())) for s in out["scenes"]) == 253)
        else:
            check("골든 벡터: 첫 장면 person", out["scenes"][0]["shot"] == "person")
            check("골든 벡터: track B", out.get("track") == "B")

# 2-b) 교체 전 v5 예시(짧은 tts·숫자 훅 없음)는 skip
v5_lh = json.loads(LH_EXAMPLE)
v5_lh["scenes"][0]["tts"] = "기초연금, 최대 월 34만 원까지 받으실 수 있어요. 지금 바로 확인해 보세요."
v5_lh["scenes"][0]["text"] = "기초연금\n받으실 수 있어요"
for sc in v5_lh["scenes"][1:]:
    sc["tts"] = "짧은 낭독입니다."
v5_lh["title"] = "기초연금 최대 34만 원 신청 조건 한눈에"
v5v, v5o = M.validate_and_fix(v5_lh, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("v5 예시(짧은 tts) → skip(invalid_result)", v5v == "skip" and str(v5o).startswith("invalid_result"), str(v5o)[:80])
v5_h = json.loads(LH_EXAMPLE)
v5_h["scenes"][0]["tts"] = v5_h["scenes"][0]["tts"].replace("34만 원", "34만 원")
v5_h["scenes"] = v5_h["scenes"][:3] + [{**v5_h["scenes"][3], "tts": "짧아요."}]
v5v2, v5o2 = M.validate_and_fix(v5_h, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("v5 예시(tts 길이 부족) → skip", v5v2 == "skip", str(v5o2)[:80])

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
co_lh = json.loads(LH_EXAMPLE)
cv, co = M.validate_and_fix(co_lh, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("card_only 등대: 전 장면 card 정리", cv == "ok" and [s["shot"] for s in co["scenes"]] == ["card"] * 4, str(co)[:120])
check("card_only 등대: reuse_of 전부 0", cv == "ok" and [s["reuse_of"] for s in co["scenes"]] == [0, 0, 0, 0])
co_vt = json.loads(VT_EXAMPLE)
co_vt["card_facts"] = ["수수료 100원 인상", "정산 격주 단위 변경", "배민·쿠팡이츠 동일 기준"]
vv, vo = M.validate_and_fix(co_vt, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("card_only 벡터: 전 장면 card 정리", vv == "ok" and [s["shot"] for s in vo["scenes"]] == ["card"] * 3, str(vo)[:120])
nf = json.loads(VT_EXAMPLE)
nf["card_facts"] = []
nv, no = M.validate_and_fix(nf, {"key": "vector"}, None, _handoff(VT_EXAMPLE))
check("card_only: card_facts 없음 → skip", nv == "skip" and "card_facts" in str(no), str(no)[:80])
offc = json.loads(LH_EXAMPLE)
offc["scenes"][1]["shot"] = "official"
offc["scenes"][1]["image_url"] = "https://www.mohw.go.kr/img/poster.jpg"
offc_h = _handoff(LH_EXAMPLE)
offc_h["source"] = {**(offc_h.get("source") or {}), "official_image_url": "https://www.mohw.go.kr/img/poster.jpg"}
ov2, oo2 = M.validate_and_fix(offc, {"key": "lighthouse"}, None, offc_h)
check("card_only: official_image_url 있으면 ② official 유지", ov2 == "ok" and [s["shot"] for s in oo2["scenes"]] == ["card", "official", "card", "card"], str(oo2)[:120])
offc2 = json.loads(LH_EXAMPLE)
offc2["scenes"][1]["shot"] = "official"
offc2["scenes"][1]["image_url"] = "https://www.mohw.go.kr/img/poster.jpg"
ov3, oo3 = M.validate_and_fix(offc2, {"key": "lighthouse"}, None, _handoff(LH_EXAMPLE))
check("card_only: official_image_url 없으면 card 로 정리", ov3 == "ok" and oo3["scenes"][1]["shot"] == "card", str(oo3)[:120])
os.environ["NEWS_VISUAL_MODE"] = "photo_mixed"

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
