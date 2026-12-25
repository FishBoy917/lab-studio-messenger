# -*- coding: utf-8 -*-
"""selfcheck_revision_prepared.py — 2026-12-25 C3V(v1.1): 카드 3채널(오늘의 한 장·등대지기·벡터) 수정 요청 재제작 준비물.

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① _revive_cardnews_prepared — 구 대본('저장' CTA) → 현행 계약('구독' 정확히 1개·'저장' 0개) 자연 문장 정규화 · 구독+저장 동시 케이스
② _slot_matches·_revision_prepared — meta 우선 · 부족분만 원 슬롯 detail(회차 channel·topic·date 대조 · 불일치면 폴백 포기) · DB 오류 안전
③ 카드 3채널 회귀 — 정규화한 오늘의 한 장 대본 검증 통과 + 7장면 매핑 · '저장' 섞인 새 대본 반려
④ 소스 배선 — insert_review(meta 저장) · _run_revisions(job.update · 회차 인자) · _revision_prepared(meta→슬롯)
"""
import inspect
import json
import sys
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H.parent / "scripts")]
import mw_a1_followup as F
import mw_a1_producer as P
import mw_channel_config as C
import mw_moa_trigger as T

F_ = []
N = 0


def ck(n, ok, why=""):
    global N
    N += 1
    if not ok:
        F_.append(f"{n} {why}".strip())


# ① 구 대본 CTA 정규화
OLD_CN = json.loads(T._NEWS_EXAMPLE_GAKKEUM)
# 완성 예시는 이미 '구독' 계약이다 — 구 대본 모양(저장 CTA)을 직접 만들어 정규화를 검사한다
OLD_CN["cta_sns"] = {"line": "다음에도 보려면 저장해 두세요"}
fix = F._revive_cardnews_prepared(OLD_CN)
ck("1", fix.get("cta_sns", {}).get("line") == "다음에도 보려면 구독해 주세요"
   and fix["cta_sns"]["line"].count("구독") == 1 and "저장" not in fix["cta_sns"]["line"]
   and len(fix["cta_sns"]["line"]) <= 20
   and OLD_CN["cta_sns"]["line"] == "다음에도 보려면 저장해 두세요", fix.get("cta_sns"))
ck("1b", F._revive_cardnews_prepared(json.loads(T._NEWS_EXAMPLE_GAKKEUM)) == json.loads(T._NEWS_EXAMPLE_GAKKEUM)
   and F._revive_cardnews_prepared({}) == {} and F._revive_cardnews_prepared(None) == {})
# 구독+저장 동시에 있던 구 대본 → '구독' 정확히 1개·'저장' 0개
_fx2 = F._revive_cardnews_prepared({**OLD_CN, "cta_sns": {"line": "구독하고 저장해 두세요"}})
_fx3 = F._revive_cardnews_prepared({**OLD_CN, "cta_sns": {"line": "저장하고 구독해 주세요"}})
ck("1c", _fx2["cta_sns"]["line"].count("구독") == 1 and "저장" not in _fx2["cta_sns"]["line"] and len(_fx2["cta_sns"]["line"]) <= 20
   and _fx3["cta_sns"]["line"].count("구독") == 1 and "저장" not in _fx3["cta_sns"]["line"] and len(_fx3["cta_sns"]["line"]) <= 20,
   (_fx2["cta_sns"]["line"], _fx3["cta_sns"]["line"]))

# ② _revision_prepared — meta 우선 · 슬롯 detail 폴백(회차 대조) · 뮤즈 대본
META_LH = {"news_issue": True, "news_source": {"name": "서울Pn", "date": "2026-12-24", "url": "https://x"},
           "muse_prepared": {"title": "t", "scenes": []}, "cardnews_prepared": {}}
got = F._revision_prepared(None, META_LH, "slot-x")
ck("2", got.get("news_issue") is True and got.get("muse_prepared") == {"title": "t", "scenes": []}
   and got.get("news_source_name") == "서울Pn" and got.get("news_source_date") == "2026-12-24"
   and got.get("article_url") == "https://x" and "cardnews_prepared" not in got, got)
META_GK = {"news_issue": False, "news_source": {}, "cardnews_prepared": OLD_CN}
got2 = F._revision_prepared(None, META_GK, "")
ck("2b", got2.get("cardnews_prepared", {}).get("cta_sns", {}).get("line") == "다음에도 보려면 구독해 주세요"
   and "news_issue" not in got2 and "muse_prepared" not in got2, str(got2)[:120])


class _FakeDB:
    def __init__(self, detail):
        self.detail = detail
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        return [{"rows": [{"detail": self.detail}]}]


_gk_slot = {"cardnews_prepared": OLD_CN, "news_issue": False, "news_source_name": "서울신문",
            "news_source_date": "2026-12-24", "article_url": "https://x",
            "channel": "gakkeum", "date": "2026-12-25", "topic": "복권 제도 개편"}
_db = _FakeDB(_gk_slot)
got3 = F._revision_prepared(_db, {"topic": "복권 제도 개편"}, "ct-20261225-gakkeum",
                            channel="gakkeum", topic="복권 제도 개편", run_date="2026-12-25")
ck("2c", got3.get("cardnews_prepared", {}).get("cta_sns", {}).get("line") == "다음에도 보려면 구독해 주세요"
   and got3.get("news_source_name") == "서울신문"
   and "schedule_plan" in _db.sqls[0] and "ct-20261225-gakkeum" in _db.sqls[0], str(got3)[:120])
_lh_slot = {"muse_prepared": {"title": "등대", "scenes": []}, "news_issue": True,
            "news_source_name": "서울Pn", "news_source_date": "2026-12-24", "article_url": "https://y",
            "channel": "lighthouse", "date": "2026-12-25", "topic": "국민연금"}
got4 = F._revision_prepared(_FakeDB(_lh_slot), {}, "ct-20261225-lighthouse",
                            channel="lighthouse", topic="국민연금", run_date="2026-12-25")
ck("2d", got4.get("news_issue") is True and got4.get("news_source_name") == "서울Pn"
   and got4.get("muse_prepared") == {"title": "등대", "scenes": []}, str(got4)[:120])
# 회차 불일치(채널·주제·날짜) → 폴백 포기 (다른 회차 대본을 되살리지 않는다)
ck("2f", F._slot_matches(_gk_slot, "gakkeum", "복권 제도 개편", "2026-12-25") is True
   and F._slot_matches(_gk_slot, "vector", "복권 제도 개편", "2026-12-25") is False
   and F._slot_matches(_gk_slot, "gakkeum", "다른 주제", "2026-12-25") is False
   and F._slot_matches(_gk_slot, "gakkeum", "복권 제도 개편", "2026-12-26") is False
   and F._slot_matches({"muse_prepared": {}}, "lighthouse", "", "") is True)
_got_bad = F._revision_prepared(_FakeDB(_gk_slot), {"topic": "다른 주제"}, "ct-20261225-gakkeum",
                                channel="gakkeum", topic="다른 주제", run_date="2026-12-25")
ck("2g", "cardnews_prepared" not in _got_bad and "news_source_name" not in _got_bad, str(_got_bad)[:120])
# meta 에 prepared 일부만 있고 news_source 가 비면 → 같은 회차 슬롯에서 부족분만 보충
_meta_partial = {"news_issue": True, "muse_prepared": {"title": "meta", "scenes": []}}
_got_fill = F._revision_prepared(_FakeDB(_lh_slot), _meta_partial, "ct-20261225-lighthouse",
                                 channel="lighthouse", topic="국민연금", run_date="2026-12-25")
ck("2h", _got_fill.get("muse_prepared") == {"title": "meta", "scenes": []}      # meta 우선
   and _got_fill.get("news_source_name") == "서울Pn", str(_got_fill)[:120])


class _BoomDB:
    def q(self, sql):
        raise RuntimeError("db down")


got5 = F._revision_prepared(_BoomDB(), {"news_issue": True, "news_source": {"name": "서울Pn", "date": "2026-12-24"}},
                           "slot-boom")
ck("2e", got5.get("news_issue") is True and got5.get("news_source_name") == "서울Pn", str(got5)[:80])

# ③ 카드 3채널 회귀 — 정규화한 대본이 검증을 통과하고 7장면으로 매핑된다 ('저장' 섞인 새 대본은 반려)
gk = F._revive_cardnews_prepared(OLD_CN)
_job = {"topic": gk["title"], "channel_name": "오늘의 한 장", "news_source_name": "서울신문", "news_source_date": "2026-12-24"}
sc = P._cardnews_scenes(gk)
ck("3", P._cardnews_validate(gk) is True and len(sc) == 7
   and sc[6]["text"] == "다음에도 보려면 구독해 주세요"
   and P._validate_script(P._cardnews_muse_script(_job, gk), conf=C.CHANNEL_CONFIG["gakkeum"], news=True) is True,
   str(sc[-1])[:120])
ck("3b", P._cardnews_validate(OLD_CN) is False, "구 대본('저장' CTA)은 새 계약에서 반려되어야 정규화가 의미 있다")
ck("3c", P._cardnews_validate({**gk, "cta_sns": {"line": "저장하고 구독해 주세요"}}) is False,
   "'저장'이 섞인 대본은 '구독' 1개여도 반려")

# ④ 소스 배선
s_ins = inspect.getsource(P.insert_review)
s_rev = inspect.getsource(F._run_revisions)
s_pre = inspect.getsource(F._revision_prepared)
ck("4", 'meta["muse_prepared"] = job["muse_prepared"]' in s_ins
   and 'meta["cardnews_prepared"] = job["cardnews_prepared"]' in s_ins
   and "_revision_prepared(db, meta, str(job.get(\"slot_key\") or \"\")," in s_rev
   and "job.update(_revision_prepared(" in s_rev
   and "schedule_plan where slot_key" in s_pre
   and "_slot_matches(det, channel, topic, run_date)" in s_pre
   and "_revive_cardnews_prepared(cn)" in s_pre
   and "prev_script=prev_script" in s_rev and 'meta.get("script_text")' in s_rev)

if F_:
    print("FAIL", F_)
    sys.exit(1)
print(f"OK ({N}/{N})")
