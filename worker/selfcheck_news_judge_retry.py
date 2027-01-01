# -*- coding: utf-8 -*-
"""selfcheck_news_judge_retry.py — 2027-01-01 JR-1 자체점검: 마크 뉴스 판독 빈손({"picks":[]})이면 같은 프롬프트로 재판독(최대 2회).

DB·네트워크 없음(_llm 스텁). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검: ⑴ 첫 호출 빈손 → 두 번째 picks → 재판독 1회로 살아난다 ⑵ 첫 호출 정상 picks → 호출 1회로 끝(재판독 0)
      ⑶ 3회 모두 빈손 → 호출 1+2=3회 후 그대로 빈손 반환 ⑷ 첫 호출 예외 → 예비 AI(키 없이) 폴백 그대로, 빈손이면 **예비 키(없음)**로 재판독
      ⑸ 첫 호출 예외 + 예비도 예외 → mark_text "" → 재판독 안 함(호출 2회) ⑹ NEWS_JUDGE_RETRIES 기본값 2 · env 우선
      ⑺ handle_news 가 _news_judge_call 을 쓰고 옛 인라인 호출 블록이 남아 있지 않다
      ⑻ 재판독이 예외를 던져도 전파 없이 빈손으로 마감(skipped) ⑼ 재판독 1회 예외 → 다음 재판독에서 picks 를 얻으면 살아난다
"""
import os
import sys
from pathlib import Path

try:  # cp949 콘솔·파이프에서도 로그의 '→' 문자로 깨지지 않게 UTF-8 로 출력
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_routine_handlers as H  # noqa: E402

PICK = ('{"picks":[{"channel":"vector","topic":"테스트 주제","keywords":["k"],"facts":["f"],"reason":"r","urgency":1,'
        '"source":{"name":"n","date":"2027-01-01","time":"13:00","url":"https://example.com/a","official_url":"","official_image_url":""}}]}')
EMPTY = '{"picks":[]}'
FENCED_EMPTY = '```json\n{"picks":[]}\n```'

calls = []
seq = []


def fake_llm(persona, prompt, key=None, max_tokens=None):
    calls.append({"key": key, "max_tokens": max_tokens})
    item = seq.pop(0) if seq else (EMPTY, "gemini:stub")
    if isinstance(item, Exception):
        raise item
    return item


_real_llm = H._llm
H._llm = fake_llm
try:
    # ⑹ 기본값·env
    check("R6 기본 NEWS_JUDGE_RETRIES == 2", H.NEWS_JUDGE_RETRIES == 2, str(H.NEWS_JUDGE_RETRIES))

    # ⑵ 첫 호출 정상 picks → 1회로 끝
    calls.clear(); seq[:] = [(PICK, "gemini:m1")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R2 첫 호출 picks → 호출 1회·재판독 0", len(calls) == 1 and model == "gemini:m1" and len(H._parse_mark_picks(text)) == 1,
          f"calls={len(calls)} model={model}")

    # ⑴ 첫 호출 빈손 → 두 번째 picks → 호출 2회, 같은 키·같은 프롬프트
    calls.clear(); seq[:] = [(EMPTY, "gemini:m1"), (PICK, "gemini:m1")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R1 빈손 → 재판독 1회로 picks 확보", len(calls) == 2 and len(H._parse_mark_picks(text)) == 1
          and all(c["key"] == "MK" and c["max_tokens"] == H.NEWS_MARK_MAX_TOKENS for c in calls),
          f"calls={len(calls)}")

    # ⑶ 3회 모두 빈손 → 호출 3회(1+2) 후 빈손 반환
    calls.clear(); seq[:] = [(FENCED_EMPTY, "gemini:m1"), (EMPTY, "gemini:m1"), (EMPTY, "gemini:m1")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R3 3회 모두 빈손 → 호출 1+2=3회 후 빈손", len(calls) == 3 and H._parse_mark_picks(text) == [],
          f"calls={len(calls)}")

    # ⑷ 첫 호출 예외 → 예비 AI(키 없이) 폴백 → 빈손이면 **빈손을 낸 쪽(예비 AI)의 키**로 재판독(429 맞은 마크 키로 다시 묻지 않는다)
    calls.clear(); seq[:] = [RuntimeError("429 한도"), (EMPTY, "gemini:m1"), (PICK, "gemini:m1")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R4 예외 → 예비 AI 폴백 그대로 + 빈손이면 예비 키(없음)로 재판독", len(calls) == 3 and calls[0]["key"] == "MK"
          and calls[1]["key"] is None and calls[2]["key"] is None and len(H._parse_mark_picks(text)) == 1,
          f"calls={[c['key'] for c in calls]}")

    # ⑸ 첫 호출·예비 모두 예외 → mark_text "" → 재판독 없음(호출 2회)
    calls.clear(); seq[:] = [RuntimeError("429"), RuntimeError("groq down")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R5 둘 다 예외 → 빈 문자열·재판독 0", len(calls) == 2 and text == "" and H._parse_mark_picks(text) == [],
          f"calls={len(calls)} text={text!r}")

    # ⑸-b 마크 키가 없으면 첫 호출만(키 없이) — 예외 시 재판독 없음
    calls.clear(); seq[:] = [RuntimeError("x")]
    text, model = H._news_judge_call("p", "q", "")
    check("R5b 키 없음 + 예외 → 호출 1회·빈손", len(calls) == 1 and text == "", f"calls={len(calls)}")

    # ⑻ 재판독이 예외를 던져도 전파 없이 빈손으로 마감
    calls.clear(); seq[:] = [(EMPTY, "gemini:m1"), RuntimeError("429"), RuntimeError("network")]
    try:
        text, model = H._news_judge_call("p", "q", "MK")
        raised = ""
    except Exception as e:  # noqa: BLE001
        text, raised = "", repr(e)
    check("R8 재판독 예외 → 전파 없음·빈손 마감(호출 1+2)", not raised and len(calls) == 3
          and H._parse_mark_picks(text) == [], f"raised={raised} calls={len(calls)}")

    # ⑼ 재판독 1회 예외 → 다음 재판독에서 picks 를 얻으면 살아난다
    calls.clear(); seq[:] = [(EMPTY, "gemini:m1"), RuntimeError("429"), (PICK, "gemini:m1")]
    text, model = H._news_judge_call("p", "q", "MK")
    check("R9 재판독 1회 예외 → 2회째 picks 로 회복", len(calls) == 3 and len(H._parse_mark_picks(text)) == 1,
          f"calls={len(calls)}")
finally:
    H._llm = _real_llm

# 소스 검사 — handle_news 가 helper 를 쓰고 옛 인라인 블록이 없다 소스: handle_news 가 helper 를 쓰고 옛 인라인 블록이 없다
src = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
check("R7 handle_news 가 _news_judge_call 사용", "mark_text, model = _news_judge_call(persona, prompt, mark_key)" in src)
check("R7b 옛 인라인 판독 호출 블록 제거", 'mark_text, model, mark_key = "", "", gemini_key("mark")' not in src)
check("R7c _news_judge_call 정의 1곳", src.count("def _news_judge_call(") == 1)

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    print(f"{len(CHECKED) - len(fails)}/{len(CHECKED)}")
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
sys.exit(0)
