# -*- coding: utf-8 -*-
"""selfcheck_week_pair_no.py — 시간표(`#week`) 제작↔홍보 짝 번호(#N) 자체 점검 (2026-12-24 · 5-B).

DB·네트워크·Node 없음 — week.js 정적 검사 + 짝 번호 산식 기대표(파이썬 재현)만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


wk = (ROOT / "js" / "week.js").read_text(encoding="utf-8")

# ---------------------------------------------------------------- 1) 코드 배치 (정적)
check("state pairNoMap", "pairNoMap: new Map()," in wk)
check("PROD_CATEGORIES", "const PROD_CATEGORIES = new Set(['제작', '긴급제작']);" in wk)
check("buildPairNoMap 정의", "function buildPairNoMap()" in wk)
check("loadWeek 에서 호출", "state.pairNoMap = buildPairNoMap();" in wk)
check("slotPairNo", "function slotPairNo(it)" in wk)
check("withPairNo 홍보 꼬리 앞", "if (/\\(홍보\\)$/.test(title)) return title.replace(/\\(홍보\\)$/, '#' + n + '(홍보)');" in wk)
check("withPairNo 공백 없음", "'#' + n + '(홍보)'" in wk and "'#' + n" in wk)
check("slotTitleText 짝번호 → 형식 배지 순서",
      "function slotTitleText(it) {\n  let s = shortTitle(it.row.title);\n  s = withPairNo(s, slotPairNo(it));\n  return withFmtTag(s, slotFmtTag(it));\n}" in wk)
check("짝 연결 source_slot_key 우선", "if (d.source_slot_key && byKey.has(String(d.source_slot_key))) n = byKey.get(String(d.source_slot_key));" in wk)
check("짝 연결 mp4_review_id 폴백", "else if (d.mp4_review_id && byReview.has(String(d.mp4_review_id))) n = byReview.get(String(d.mp4_review_id));" in wk)
check("홍보는 detail.role=promo 만", "const isPromo = r.category === '홍보' && d.role === 'promo';" in wk)
check("채널 없는 슬롯 제외", "if (!r || r.kind !== 'slot' || !d.channel) continue;" in wk)
check("시각 순 정렬", "Number(a.row.start_min) - Number(b.row.start_min)" in wk)
check("DB 쓰기 없음(select 만)", ".update(" not in wk and ".insert(" not in wk)
check("셀 제목 slotTitleText 사용", "esc(slotTitleText(it)) + '</span></div>'" in wk)

# ---------------------------------------------------------------- 2) 짝 번호 산식 (파이썬 재현)
# week.js buildPairNoMap() 와 같은 규칙: 같은 날 같은 채널 제작·긴급제작을 시각 순 #1…,
# 홍보는 source_slot_key → mp4_review_id 순으로 짝 제작 번호를 받는다.
PROD = ("제작", "긴급제작")


def build_pair_no_map(rows):
    """rows: [{'run_date','slot_key','start_min','category','detail'}] → {'날짜|slot_key': n}"""
    out = {}
    by_date = {}
    for r in rows:
        by_date.setdefault(str(r.get("run_date") or "")[:10], []).append(r)

    def rev_id(r):
        d = r.get("detail") or {}
        if d.get("mp4_review_id"):
            return str(d["mp4_review_id"])
        return str(r.get("evidence_review_id") or "")

    for date, rs in by_date.items():
        by_ch = {}
        for r in rs:
            d = r.get("detail") or {}
            ch = d.get("channel")
            if not ch or r.get("category") not in PROD and not (r.get("category") == "홍보" and d.get("role") == "promo"):
                continue
            grp = by_ch.setdefault(ch, {"prod": [], "promo": []})
            (grp["prod"] if r.get("category") in PROD else grp["promo"]).append(r)
        for grp in by_ch.values():
            grp["prod"].sort(key=lambda x: (int(x.get("start_min") or 0), str(x.get("slot_key") or "")))
            by_key, by_review = {}, {}
            for i, r in enumerate(grp["prod"]):
                n = i + 1
                by_key[str(r["slot_key"])] = n
                rid = rev_id(r)
                if rid:
                    by_review[rid] = n
                out[f"{date}|{r['slot_key']}"] = n
            for r in grp["promo"]:
                d = r.get("detail") or {}
                n = by_key.get(str(d.get("source_slot_key") or ""), 0) or by_review.get(str(d.get("mp4_review_id") or ""), 0)
                if n:
                    out[f"{date}|{r['slot_key']}"] = n
    return out


def R(slot_key, start_min, category, channel, run_date="2026-12-24", role=None,
      review_id="", source="", evidence_review_id=""):
    d = {}
    if channel:
        d["channel"] = channel
    if role:
        d["role"] = role
    if review_id:
        d["mp4_review_id"] = review_id
    if source:
        d["source_slot_key"] = source
    return {"run_date": run_date, "slot_key": slot_key, "start_min": start_min, "category": category,
            "detail": d, "evidence_review_id": evidence_review_id}


# 오늘(12-24) 실제 모양: 눈깜빡 06:38·06:58 제작 2개 + 07:14·07:35 홍보 2개
today = [
    R("emg-20261224-blink1", 398, "긴급제작", "nyunkkambbak", evidence_review_id="5c94222b-245b-4226-973f-1a4d86108999"),
    R("emg-20261224-blink2", 418, "긴급제작", "nyunkkambbak", evidence_review_id="265b5aa4-5c13-4eb8-b0da-24519ec63315"),
    R("dyn-promo-5c94222b", 434, "홍보", "nyunkkambbak", role="promo",
      review_id="5c94222b-245b-4226-973f-1a4d86108999", source="emg-20261224-blink1"),
    R("dyn-promo-265b5aa4", 455, "홍보", "nyunkkambbak", role="promo",
      review_id="265b5aa4-5c13-4eb8-b0da-24519ec63315", source="emg-20261224-blink2"),
]
m = build_pair_no_map(today)
check("오늘 모양 — 제작 1번", m.get("2026-12-24|emg-20261224-blink1") == 1, str(m))
check("오늘 모양 — 제작 2번", m.get("2026-12-24|emg-20261224-blink2") == 2)
check("오늘 모양 — 홍보 1번(blink1 짝)", m.get("2026-12-24|dyn-promo-5c94222b") == 1)
check("오늘 모양 — 홍보 2번(blink2 짝)", m.get("2026-12-24|dyn-promo-265b5aa4") == 2)

# source_slot_key 가 비어도 mp4_review_id 로 짝을 찾는다
nosrc = [
    R("p1", 100, "제작", "nyunkkambbak", evidence_review_id="rev-1"),
    R("p2", 200, "제작", "nyunkkambbak", evidence_review_id="rev-2"),
    R("d2", 260, "홍보", "nyunkkambbak", role="promo", review_id="rev-2"),
]
m2 = build_pair_no_map(nosrc)
check("review_id 폴백 — 홍보는 2번", m2.get("2026-12-24|d2") == 2, str(m2))

# 채널이 다르면 번호를 따로 매긴다
mix = [
    R("a1", 300, "긴급제작", "nyunkkambbak"),
    R("v1", 310, "제작", "vector"),
    R("a2", 320, "긴급제작", "nyunkkambbak"),
    R("v2", 330, "긴급제작", "vector"),
]
m3 = build_pair_no_map(mix)
check("채널별 따로 — 눈깜빡 1·2", m3.get("2026-12-24|a1") == 1 and m3.get("2026-12-24|a2") == 2)
check("채널별 따로 — 벡터 1·2", m3.get("2026-12-24|v1") == 1 and m3.get("2026-12-24|v2") == 2)

# 날짜가 다르면 따로 — 같은 slot_key 라도 날짜로 구분
diff = [
    R("p1", 100, "제작", "nyunkkambbak", run_date="2026-12-24"),
    R("p1", 100, "제작", "nyunkkambbak", run_date="2026-12-25"),
]
m4 = build_pair_no_map(diff)
check("날짜별 따로 #1", m4.get("2026-12-24|p1") == 1 and m4.get("2026-12-25|p1") == 1)

# 짝을 못 찾은 홍보는 번호 없음
orphan = [
    R("p1", 100, "제작", "nyunkkambbak"),
    R("d9", 200, "홍보", "nyunkkambbak", role="promo", source="unknown-slot"),
]
m5 = build_pair_no_map(orphan)
check("짝 없는 홍보 번호 없음", "2026-12-24|d9" not in m5, str(m5))

# 채널 없는 시드·공개 슬롯은 번호 없음
seed = [
    R("night-nonshop-0300", 180, "제작", ""),
    R("publish-1200", 720, "공개", "nyunkkambbak", role="publish"),
]
m6 = build_pair_no_map(seed)
check("채널 없는 시드 제외", all(k.startswith("2026-12-24|night-nonshop") is False for k in m6))
check("공개 슬롯 제외", "2026-12-24|publish-1200" not in m6)


# ---------------------------------------------------------------- 3) 표시 변환 기대표
def _with_pair(title, n):
    if not n:
        return title
    if re.search(r"\(홍보\)$", title):
        return re.sub(r"\(홍보\)$", "#" + str(n) + "(홍보)", title)
    return title + "#" + str(n)


def _with_fmt(title, tag):
    if not tag:
        return title
    if re.search(r"\(홍보\)$", title):
        return re.sub(r"\(홍보\)$", "(" + tag + ")(홍보)", title)
    return title + "(" + tag + ")"


def _label(raw, n, tag):
    return _with_fmt(_with_pair(raw, n), tag)


CASES = [
    ("눈깜빡", 1, "S", "눈깜빡#1(S)"),
    ("눈깜빡", 2, "S", "눈깜빡#2(S)"),
    ("눈깜빡(홍보)", 1, "S", "눈깜빡#1(S)(홍보)"),
    ("눈깜빡(홍보)", 2, "S", "눈깜빡#2(S)(홍보)"),
    ("눈깜빡", 1, "L", "눈깜빡#1(L)"),
    ("눈깜빡", 0, "S", "눈깜빡(S)"),          # 짝 번호 없으면 기존 (S) 표기 그대로
    ("눈깜빡", 0, "", "눈깜빡"),
    ("벡터", 3, "S", "벡터#3(S)"),
]
for raw, n, tag, want in CASES:
    got = _label(raw, n, tag)
    check(f"표기 {raw!r} #{n} ({tag}) → {want!r}", got == want, got)
check("공백 없음 — #N 뒤에 공백 0", all(" " not in _label(r, n, t) for r, n, t, _ in CASES if n))

# ---------------------------------------------------------------- 4) 캐시 버프 (5-B)
sb = (ROOT / "js" / "schedule-bridge.js").read_text(encoding="utf-8")
mj = (ROOT / "js" / "main.js").read_text(encoding="utf-8")
idx = (ROOT / "index.html").read_text(encoding="utf-8")
check("schedule-bridge week.js v=17", "from './week.js?v=17'" in sb)
check("main schedule-bridge.js v=15", "import './schedule-bridge.js?v=15';" in mj)
check("index main.js v=70", "./js/main.js?v=70" in idx)
check("구버전 잔존 0 (week v16)", "week.js?v=16" not in sb + mj + idx)
check("구버전 잔존 0 (schedule-bridge v14)", "schedule-bridge.js?v=14" not in mj + idx)
mws = (ROOT / "worker" / "selfcheck_mp4_wait_slot.py").read_text(encoding="utf-8")
check("mp4_wait_slot 캐시 단언 17/15/70", "./week.js?v=17" in mws and "./schedule-bridge.js?v=15" in mws and "./js/main.js?v=70" in mws)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
