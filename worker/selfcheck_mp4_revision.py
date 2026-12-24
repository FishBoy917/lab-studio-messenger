# -*- coding: utf-8 -*-
"""selfcheck_mp4_revision.py — 2026-12-24 RV: 수정 요청 재제작(접두어 파싱·이전 대본 전달·마크 반영 확인 게이트)."""
import inspect
import json
import sys
import tempfile
from pathlib import Path

H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H.parent / "scripts")]
import mw_a1_followup as F
import mw_a1_producer as P
import mw_gemini as G

F_ = []
N = 0


def ck(n, ok, why=""):
    global N
    N += 1
    if not ok:
        F_.append(f"{n} {why}".strip())


NOTE = "편집 문제: 기타(편집) / 테니스장 갈까요? 아니고 코드 갈까요?"
PREV = {"title": "패들2개 공4개 가방까지, 29,800원이면 끝",
        "scenes": [{"text": "테니스장 갈까요?", "tts": "테니스장 갈까요?"},
                   {"text": "패들 2개에 공 4개", "tts": "패들 2개에 공 4개"}]}

# 1. 두 접두어 모두 파싱 — '편집 문제:'(쇼핑) / '사유:'(비쇼핑) / 접두어 없는 자유 코멘트
p1 = F.parse_revision_comment("편집 문제: 기타(편집) / 테니스장 갈까요? 아니고 코드 갈까요?")
p2 = F.parse_revision_comment("사유: 화면 잘림·구도, 자막·싱크 / 자막이 잘려요 / 두 줄")
p3 = F.parse_revision_comment("노란 선 빠지고 확대 없는 새 버전으로 변경 해주세요")
ck("1", p1["prefix"] == "편집 문제:" and p1["labels"] == ["기타(편집)"] and p1["note"] == "테니스장 갈까요? 아니고 코드 갈까요?", p1)
ck("1b", p2["prefix"] == "사유:" and p2["labels"] == ["화면 잘림·구도", "자막·싱크"] and p2["note"] == "자막이 잘려요 / 두 줄"
   and p3["prefix"] == "" and p3["labels"] == [] and p3["note"].startswith("노란 선"), p2)

# 2. 사유 라벨 → 힌트 (두 접두어 공통 · 쇼핑 '기타(편집)' 은 장면 조립 힌트를 붙이지 않는다)
h1 = F.revision_hint(p1)
h2 = F.revision_hint(F.parse_revision_comment("사유: 대본·훅 부족 / 새 훅으로"))
h3 = F.revision_hint(F.parse_revision_comment("편집 문제: 음성·BGM 이상 / 발음"))
h4 = F.revision_hint(F.parse_revision_comment("편집 문제: 화면 잘림·구도, 기타(편집) / 위 잘림"))
ck("2", h1 == (True, "") and h2[0] is False and "소재·대본" in h2[1] and h3[0] is True and "음성·BGM" in h3[1]
   and "장면 조립" in h4[1], (h1, h2, h3, h4))
# 2b. 2차 이상 재제작 — 직전 수정 요청(revision_note) 누적 전달(3차 이후에도 이어짐)
acc1 = F.accumulate_revision_note(NOTE, "사유: 자막·싱크 / 자막이 너무 빨라요")
acc2 = F.accumulate_revision_note(acc1, "사유: 화질·전환 / 흔들림")
ck("2b", F.accumulate_revision_note("", NOTE) == NOTE and F.accumulate_revision_note(NOTE, NOTE) == NOTE
   and F.accumulate_revision_note(acc1, NOTE) == acc1
   and acc1 == NOTE + "\n[추가 수정 요청]\n사유: 자막·싱크 / 자막이 너무 빨라요"
   and acc2.count("[추가 수정 요청]") == 2 and F.accumulate_revision_note(NOTE, "") == NOTE, acc1)

# 3. 이전 대본 + 대표 수정 요청 최우선 블록
rv_job = {"revision_round": 1, "revision_note": NOTE, "comment": NOTE, "prev_script": PREV}
blk = P._revision_script_block(rv_job)
ck("3", "최우선 규칙" in blk and NOTE in blk and PREV["title"] in blk and "테니스장 갈까요?" in blk and "패들 2개에 공 4개" in blk)
ck("3b", P._revision_script_block({"revision_round": 0, "revision_note": NOTE, "prev_script": PREV}) == ""
   and P._revision_script_block({}) == "")
blk_noprev = P._revision_script_block({"revision_round": 1, "revision_note": NOTE})
ck("3c", NOTE in blk_noprev and "이전 대본 제목" not in blk_noprev and "최우선 규칙" in blk_noprev)
# 3d. 저장 상한 12 = 주입 상한 12 (9번째 이후 장면도 블록에 포함)
PREV12 = {"title": "열두 장면", "scenes": [{"text": f"S{i:02d}장면", "tts": f"S{i:02d}낭독"} for i in range(1, 13)]}
blk12 = P._revision_script_block({"revision_round": 1, "revision_note": NOTE, "prev_script": PREV12})
ck("3d", all(x in blk12 for x in ("S01장면", "S08장면", "S09장면", "S12장면", "S12낭독")), blk12[-120:])

# 4. compose_script 프롬프트에 블록이 실제로 실린다 (LLM 호출은 가로채기만)
cap = []


def _fake_gemini(model, persona, user_text, *a, **k):
    cap.append(user_text)
    raise RuntimeError("selfcheck")


_o_gem, _o_groq = G.call_gemini, G.call_groq
G.call_gemini, G.call_groq = _fake_gemini, (lambda *a, **k: "")
try:
    P.compose_script(dict(rv_job, channel="vector", topic="피클볼 세트"), P._channel("vector"))
finally:
    G.call_gemini, G.call_groq = _o_gem, _o_groq
ck("4", bool(cap) and all(NOTE in x and "테니스장 갈까요?" in x and "[최우선 규칙" in x for x in cap), len(cap))

# 5. 마크 QM 프롬프트: revision_round>0 일 때만 요청 원문·revision_compliance 블록 주입
imgs = [{"source": "wikimedia", "match": "verified", "credit": "c", "prompt": "p", "desc": "d"}]
scr = {"title": "코트 가요", "scenes": [{"text": "a", "tts": "a", "image_prompt": "ip"}]}
conf = P._channel("vector")
pr = P._audit_prompt(dict(rv_job, topic="피클볼"), conf, scr, imgs)
pr0 = P._audit_prompt({"topic": "피클볼", "images_meta": imgs}, conf, scr, imgs)
ck("5", NOTE in pr and P.REVISION_QM_KEY in pr and "100%" in pr and "evidence 가 비면 fail" in pr
   and P.REVISION_QM_KEY not in pr0, P.REVISION_QM_KEY)

# 6. 코드 게이트: revision_compliance 누락·fail → overall fail (다른 항목 pass 여도)
base_items = {"item18_no_tofu": {"pass": True}, "item19_no_truncation": {"pass": True}, "item20_option_match": {"pass": True}}
ok_v = {"overall": "pass", "items": {**base_items, P.REVISION_QM_KEY: {"pass": True, "evidence": "코트 가요로 반영"}}}
ck("6", P._revision_verdict_backstop(dict(ok_v), rv_job)["overall"] == "pass")
miss = P._revision_verdict_backstop({"overall": "pass", "items": dict(base_items)}, rv_job)
bad = P._revision_verdict_backstop({"overall": "pass", "items": {**base_items, P.REVISION_QM_KEY: {"pass": False, "evidence": "테니스장 갈까요? 그대로"}}}, rv_job)
ck("6b", miss["overall"] == "fail" and P.REVISION_QM_KEY in miss["fatal_defects"] and bad["overall"] == "fail"
   and P.REVISION_QM_KEY in bad["fatal_defects"])
ck("6c", P._revision_verdict_backstop({"overall": "pass", "items": dict(base_items)}, {"revision_round": 0})["overall"] == "pass"
   and P._revision_verdict_backstop({"overall": "pass", "items": dict(base_items)}, {"revision_round": 1, "revision_note": ""})["overall"] == "pass")
# 6d. pass=true 여도 반영 근거(evidence)가 없거나 비면 fail
noev = [P._revision_verdict_backstop({"overall": "pass", "items": {**base_items, P.REVISION_QM_KEY: e}}, rv_job)
        for e in ({"pass": True}, {"pass": True, "evidence": ""}, {"pass": True, "evidence": "   "}, {"pass": True, "evidence": None})]
ck("6d", all(v["overall"] == "fail" and P.REVISION_QM_KEY in v["fatal_defects"] for v in noev), [v["overall"] for v in noev])


# 7. audit_video 끝단 실동작 — 마크가 pass 를 줘도 수정 요청 미반영(항목 누락·fail)이면 자동 반려
class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _audit_with(fake_verdict, job):
    def _urlopen(req, timeout=0):
        return _Resp({"candidates": [{"content": {"parts": [{"text": json.dumps(fake_verdict, ensure_ascii=False)}]}}]})
    _k, _u, _url = P._gemini_key, P._gemini_upload_video, P.urllib.request.urlopen
    P._gemini_key = lambda: "selfcheck"
    P._gemini_upload_video = lambda path, key: "selfcheck-uri"
    P.urllib.request.urlopen = _urlopen
    try:
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "v.mp4"
            mp4.write_bytes(b"00")
            return P.audit_video(mp4, job, conf, scr, 22.0)
    finally:
        P._gemini_key, P._gemini_upload_video, P.urllib.request.urlopen = _k, _u, _url


_job_rv = dict(rv_job, topic="피클볼", images_meta=imgs)
r_miss = _audit_with({"overall": "pass", "summary": "ok", "items": dict(base_items), "fatal_defects": []}, _job_rv)
r_bad = _audit_with({"overall": "pass", "summary": "ok", "items": {**base_items, P.REVISION_QM_KEY: {"pass": False, "evidence": "테니스장 갈까요? 남아 있음"}}, "fatal_defects": []}, _job_rv)
r_ok = _audit_with({"overall": "pass", "summary": "ok", "items": {**base_items, P.REVISION_QM_KEY: {"pass": True, "evidence": "코트 가요 반영"}}, "fatal_defects": []}, _job_rv)
r_noev = _audit_with({"overall": "pass", "summary": "ok", "items": {**base_items, P.REVISION_QM_KEY: {"pass": True, "evidence": ""}}, "fatal_defects": []}, _job_rv)
r_new = _audit_with({"overall": "pass", "summary": "ok", "items": dict(base_items), "fatal_defects": []}, {"topic": "피클볼", "images_meta": imgs})
ck("7", r_miss["overall"] == "fail" and P.REVISION_QM_KEY in r_miss["fatal_defects"] and r_bad["overall"] == "fail"
   and r_noev["overall"] == "fail")
ck("7b", r_ok["overall"] == "pass" and r_new["overall"] == "pass", (r_miss["overall"], r_bad["overall"], r_noev["overall"], r_ok["overall"], r_new["overall"]))

# 8. 소스 배선 — 재제작 경로가 파싱·이전 대본 전달·게이트를 실제로 부른다
sf = inspect.getsource(F._run_revisions)
s_audit = inspect.getsource(P.audit_video)
s_prompt = inspect.getsource(P._audit_prompt)
s_compose = inspect.getsource(P.compose_script)
s_prod = inspect.getsource(P.produce_video)
s_ins = inspect.getsource(P.insert_review)
s_ctx = inspect.getsource(P._revision_ctx_set)
ck("8", "parse_revision_comment(comment)" in sf and "prev_script=prev_script" in sf and 'meta.get("script_text")' in sf
   and 'accumulate_revision_note(row.get("revision_note"), comment)' in sf
   and "coalesce(revision_note,'') as revision_note" in sf and "revision_note=rev_note" in sf)
ck("8b", "_revision_verdict_backstop(verdict, job)" in s_audit and "_revision_qm_block(_revision_note_of(job))" in s_prompt
   and "_revision_script_block(job)" in s_compose and 'job["revision_note"]' in s_ctx
   and 'job.pop("prev_script", None)' in s_ctx
   and "script=script" in s_prod and '"script_text": _script_snapshot(script)' in s_ins
   and "_revision_ctx_clear(job)" in s_prod
   and "_revision_ctx_set(job, revision_round, revision_note, comment, prev_script)" in s_prod)
# 마크 fail 은 insert_review(pending 적재) 앞에서 끊긴다
ck("8c", s_prod.index('verdict.get("overall") != "pass"') < s_prod.index("review_id = insert_review("))

# 9. 이전 대본 스냅샷 — 저장 키는 제목·장면 text/tts 만, 긴 값은 자른다
snap = P._script_snapshot({"title": "코트 가요", "scenes": [{"text": "자막", "tts": "낭독", "image_prompt": "long"}, {"text": "x" * 500, "tts": "y" * 500}]})
ck("9", snap["title"] == "코트 가요" and snap["scenes"][0] == {"text": "자막", "tts": "낭독"}
   and len(snap["scenes"][1]["text"]) == 200 and len(snap["scenes"][1]["tts"]) == 300 and P._script_snapshot(None) == {}
   and len(P._script_snapshot({"title": "t", "scenes": [{"text": "x", "tts": "x"}] * 20})["scenes"]) == 12)

# 10. 신규 제작(revision_round=0) — 입력 job 에 남은 재제작 키를 제거해 프롬프트·QM 무변경 보장
_resid = {"topic": "피클볼", "revision_round": 1, "revision_note": NOTE, "prev_script": PREV}
_cl = P._revision_ctx_clear(dict(_resid))
ck("10", all(k not in _cl for k in ("revision_round", "revision_note", "prev_script")) and _cl.get("topic") == "피클볼"
   and P._revision_script_block(_cl) == "" and P._revision_note_of(_cl) == "" and P._revision_qm_block(P._revision_note_of(_cl)) == ""
   and "else:" in s_prod and "_revision_ctx_clear(job)" in s_prod)

# 11. 재제작(round>0)인데 이전 대본이 비면(구 행·script_text 없음) 입력 job 에 남은 잔존 prev_script 를 쓰지 않는다
_stale = {"topic": "피클볼", "prev_script": PREV}
P._revision_ctx_set(_stale, 1, NOTE, NOTE, {})
_blk_stale = P._revision_script_block(_stale)
ck("11", "prev_script" not in _stale and PREV["title"] not in _blk_stale and "패들 2개에 공 4개" not in _blk_stale
   and "이전 대본 제목" not in _blk_stale and NOTE in _blk_stale)
_stale2 = {"topic": "피클볼", "prev_script": PREV}
P._revision_ctx_set(_stale2, 2, NOTE, NOTE, "not-a-dict")
ck("11b", "prev_script" not in _stale2 and PREV["title"] not in P._revision_script_block(_stale2))
_stale3 = {"topic": "피클볼", "prev_script": {"title": "옛 대본", "scenes": []}}
P._revision_ctx_set(_stale3, 1, NOTE, NOTE, PREV)
ck("11c", _stale3["prev_script"] == PREV and _stale3["revision_round"] == 1 and _stale3["revision_note"] == NOTE
   and PREV["title"] in P._revision_script_block(_stale3))

if F_:
    print("FAIL", F_)
    sys.exit(1)
print(f"OK ({N}/{N})")
