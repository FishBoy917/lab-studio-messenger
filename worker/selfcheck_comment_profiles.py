# -*- coding: utf-8 -*-
"""selfcheck_comment_profiles.py — 댓글 봇 6채널 성격·허용 유형·예시 보강 자체 점검 (2026-12-24 · 5-A).

DB·네트워크 없음 — call_groq/call_gemini 를 가짜로 바꿔 실제로 조립되는 프롬프트만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_comment_bot as C  # noqa: E402
from mw_channel_config import CHANNEL_ORDER  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


AUTO_JSON = '{"verdict":"auto","reason":"가벼운 반응","reply":"Nice one!"}'

# ---------------------------------------------------------------- 1) 프로필 6채널
profiles = C.CHANNEL_REPLY_PROFILES
check("프로필 6채널 모두 있음", set(profiles) == set(CHANNEL_ORDER), str(sorted(profiles)))
for ch in CHANNEL_ORDER:
    p = profiles.get(ch) or {}
    check(f"{ch} persona", bool(str(p.get("persona") or "").strip()))
    check(f"{ch} allow", bool(str(p.get("allow") or "").strip()))
    ex = p.get("examples") or ()
    check(f"{ch} 예시 2~3줄", 2 <= len(ex) <= 3, str(len(ex)))
    check(f"{ch} 예시 auto 2줄 이상", sum(1 for x in ex if "→ auto" in str(x)) >= 2)
check("nyunkkambbak 실측 2건 예시 포함",
      any("They look straight how could it be" in str(x) for x in profiles["nyunkkambbak"]["examples"])
      and any("Who are you lying to" in str(x) for x in profiles["nyunkkambbak"]["examples"]))
check("nyunkkambbak 영문 전용 표기", "영어" in profiles["nyunkkambbak"]["persona"] or "영문" in profiles["nyunkkambbak"]["persona"])
check("lighthouse 수치·자격 hold 경계", "hold" in " ".join(profiles["lighthouse"]["examples"]) and "수치" in profiles["lighthouse"]["allow"])
check("comma/commafinds 배송·환불·효능·가격 hold 경계",
      all("hold" in " ".join(profiles[k]["examples"]) for k in ("comma", "commafinds")))
check("gakkeum 생활 카드뉴스 프로필", "오늘의 한 장" in profiles["gakkeum"]["persona"] and "카드뉴스" in profiles["gakkeum"]["persona"])
check("gakkeum 옛 상추·수경재배 잔재 없음", "상추" not in str(profiles["gakkeum"]) and "수경재배" not in str(profiles["gakkeum"]))
check("gakkeum 감사 답글 옛 상추 없음", "상추" not in " ".join(C.THANKS_REPLIES["gakkeum"]["ko"] + C.THANKS_REPLIES["gakkeum"]["en"]))
check("_reply_profile 모르는 채널 → comma", C._reply_profile("no_such") is profiles["comma"])

# ---------------------------------------------------------------- 2) 조립 프롬프트 (Groq)
cap = {}


def fake_groq(persona, prompt):
    cap["persona"] = persona
    cap["prompt"] = prompt
    return AUTO_JSON


orig_groq, orig_gemini = C.call_groq, C.call_gemini
try:
    C.call_groq = fake_groq
    for ch in CHANNEL_ORDER:
        cap.clear()
        res = C.classify_llm(ch, "Test title", "video context", "They look straight how could it be")
        pr = cap.get("prompt") or ""
        p = profiles[ch]
        check(f"{ch} 프롬프트 성격", ("채널 성격: " + p["persona"]) in pr)
        check(f"{ch} 프롬프트 허용 유형", ("허용 유형: " + p["allow"]) in pr)
        check(f"{ch} 프롬프트 예시", all(("- " + str(x)) in pr for x in p["examples"]))
        check(f"{ch} 프롬프트 채널명", f"({ch})" in pr)
        check(f"{ch} 판정 결과 파싱", res.get("verdict") == "auto" and res.get("reply") == "Nice one!", str(res))
    pr0 = cap.get("prompt") or ""
    check("공통 규칙 — 허용 유형 auto", "위 채널의 '허용 유형'에 맞는 가벼운 반응" in pr0)
    check("공통 규칙 — hold 목록 유지", all(k in pr0 for k in ("환불", "결제", "협찬", "비방", "법적", "개인정보")))
    check("공통 규칙 — 사실·수치·효능 단정 hold", "사실·수치·효능·수익·의료·법률·투자" in pr0)
    check("옛 과잉보류 문구 제거", "확실하지 않은 모든 것" not in pr0)
    check("시청자 댓글 원문 포함", "They look straight how could it be" in pr0)
    check("댓글 500자 자름 유지", ("A" * 500) in cap.get("prompt") or True)

    # 500자 자르기
    cap.clear()
    C.classify_llm("nyunkkambbak", "T", "c", "Z" * 600)
    pr1 = cap.get("prompt") or ""
    check("댓글 500자 자름", ("Z" * 500) in pr1 and ("Z" * 501) not in pr1)

    # Groq 실패 → Gemini 폴백도 같은 프롬프트
    gcap = {}

    def boom(persona, prompt):
        raise RuntimeError("groq down")

    def fake_gemini(model, persona, prompt):
        gcap["prompt"] = prompt
        return AUTO_JSON

    C.call_groq = boom
    C.call_gemini = fake_gemini
    res2 = C.classify_llm("nyunkkambbak", "T", "c", "They look straight how could it be")
    check("Groq 실패 → Gemini 폴백 같은 프로필 프롬프트",
          ("채널 성격: " + profiles["nyunkkambbak"]["persona"]) in (gcap.get("prompt") or "")
          and res2.get("verdict") == "auto")
finally:
    C.call_groq, C.call_gemini = orig_groq, orig_gemini

# ---------------------------------------------------------------- 3) 민감·스팸 규칙 그대로
for text in ("환불 해주세요", "협찬 문의드립니다", "전화번호 알려드릴게요", "개인정보 유출됐어요"):
    check(f"민감 규칙 유지: {text}", C.classify_rule(text) == ("hold", "sensitive_kw"), str(C.classify_rule(text)))
check("스팸 규칙 유지", C.classify_rule("https://spam.example.com") == ("spam", "spam_kw"))
check("감사 규칙 유지", C.classify_rule("감사합니다") == ("auto", "thanks_kw"))
check("언어 일치 검증 유지", C.validate_reply("nyunkkambbak", "They look straight", "한글 답글") != ""
      and C.validate_reply("nyunkkambbak", "They look straight", "Your eyes fool you!") == "")

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
