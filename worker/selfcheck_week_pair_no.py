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
check("slotTitleText 짝번호 → 형식 배지 순서 (slotShortTitle 경유)",
      "function slotTitleText(it) {\n  let s = slotShortTitle(it);\n  s = withPairNo(s, slotPairNo(it));     // #N\n  return withFmtTag(s, slotFmtTag(it));   // (S)/(L)\n}" in wk
      and "function slotShortTitle(it) {" in wk)
check("짝 연결 source_slot_key 우선", "if (src && g.byKey.has(src)) n = g.byKey.get(src);" in wk)
check("짝 연결 mp4_review_id 폴백", "else if (rid && g.byReview.has(rid)) n = g.byReview.get(rid);" in wk)
check("다른 날·비활성 짝 — 전역 slot_key 폴백", "else if (src && globalByKey.has(src)) n = globalByKey.get(src);" in wk)
check("다른 날·비활성 짝 — 전역 mp4_review_id 폴백", "else if (rid && globalByReview.has(rid)) n = globalByReview.get(rid);" in wk)
check("업로드 대기(mp4-wait) 번호열 포함", "const isWait = r.category === '업로드' && d.role === 'mp4_pending';" in wk)
check("홍보는 detail.role=promo 만", "const isPromo = r.category === '홍보' && d.role === 'promo';" in wk)
check("채널 없는 슬롯 제외", "if (!d.channel) continue;" in wk)
check("시각 순 정렬", "Number(a.row.start_min) - Number(b.row.start_min)" in wk)
check("짝 못 찾은 홍보 대체 번호(다음 번호부터)", "let next = Math.max(0, ...g.numbered.map((it) => g.byKey.get(String(it.row.slot_key))), ...used) + 1;" in wk)
check("DB 쓰기 없음(select 만)", ".update(" not in wk and ".insert(" not in wk)
check("셀 제목 slotTitleText 사용", "esc(slotTitleText(it)) + '</span></div>'" in wk)
check("C-3 셀 hover title 원문 it.row.title", "title=\"' + esc(it.row.title) + '\">" in wk)
check("C-3 드로어 제목 원문 it.row.title", "'<div class=\"wk-d-title\">' + esc(it.row.title) + '</div>'" in wk)
check("C-3 SLOT_SHORT_CH 매핑", "const SLOT_SHORT_CH = { comma: '내수', commafinds: '직구', lighthouse: '등대', vector: '벡터', gakkeum: '한장', nyunkkambbak: '눈깜빡' };" in wk)
check("C-3 isVideoRow longform-nyun-daily #week 숨김", "if (r.slot_key === 'longform-nyun-daily') return false;" in wk)
check("WK-1 눈깜빡 오전·오후 제거 — '눈깜빡' 매핑",
      "'blink-daily-0330': '눈깜빡'," in wk and "'blink-daily-1500': '눈깜빡'," in wk
      and "눈깜빡 오전" not in wk and "눈깜빡 오후" not in wk)
check("WK-2 isVideoRow emg-* 과정 슬롯 #week 숨김",
      "if (String(r.slot_key || '').startsWith('emg-')) return false;" in wk)
check("WK-2 isVideoRow [재제작]/[교체] 과정 슬롯 #week 숨김",
      "if (/^\\[(재제작|교체)\\]/.test(String(r.title || ''))) return false;" in wk)
# 2026-12-28 WK-3: mp4_done 완료 기록 슬롯은 제작 편 번호(#N)·칸 카운트에서 제외
check("WK-3 isDoneRecordSlot 정의",
      "function isDoneRecordSlot(it) {" in wk
      and "return d.role === 'mp4_done' || (String(r.slot_key || '').startsWith('mp4-wait-') && r.category === '제작');" in wk)
check("WK-3 buildPairNoMap — 완료 기록 슬롯 제외",
      "if (isDoneRecordSlot(it)) continue;   // 2026-12-28 WK-3: 완료 기록 슬롯은 제작 편 번호에서 제외" in wk)
check("WK-3 cellSummary — 칸 카운트 제외",
      "const slots = items.filter((it) => it.row.kind === 'slot' && !isDoneRecordSlot(it));" in wk)
check("WK-3 renderHeader — 완료·누락 카운트 제외",
      "if (isDoneRecordSlot(toItem(r))) continue;   // 2026-12-28 WK-3: 완료 기록 슬롯은 제작 편 카운트에서 제외" in wk)

# ---------------------------------------------------------------- 2) 짝 번호 산식 (파이썬 재현)
# week.js buildPairNoMap() 와 같은 규칙: 같은 날 같은 채널 제작·긴급제작을 시각 순 #1…,
# 홍보는 source_slot_key → mp4_review_id 순으로 짝 제작 번호를 받는다.
PROD = ("제작", "긴급제작")


def build_pair_no_map(rows):
    """rows: [{'run_date','slot_key','start_min','category','detail'}] → {'날짜|slot_key': n}

    week.js buildPairNoMap() 와 같은 규칙(2026-12-25 OHJ 보완):
      · 같은 날 같은 채널 제작·긴급제작을 시각 순 #1… → 이어서 업로드 대기(업로드·role=mp4_pending)를 같은 번호열에
      · 홍보는 ① 같은 날 제작 key ② 같은 날 제작 review_id ③ 다른 날 제작 key(전역) ④ 다른 날 review_id(전역)
        순으로 짝 번호를 찾고, 이미 쓰인 번호면(충돌) 대체 번호로
      · 짝을 못 찾은 홍보는 그 날 이미 쓴 번호 다음 번호부터 시각 순으로 대체 부여
    """
    out = {}
    global_by_key, global_by_review, groups = {}, {}, []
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
            cat = r.get("category")
            # 2026-12-28 WK-3: mp4_done 완료 기록 슬롯(제작 카테고리 mp4-wait-*)은 제작 편 번호에서 제외
            if d.get("role") == "mp4_done" or (str(r.get("slot_key") or "").startswith("mp4-wait-") and cat == "제작"):
                continue
            is_prod = cat in PROD
            is_wait = cat == "업로드" and d.get("role") == "mp4_pending"
            is_promo = cat == "홍보" and d.get("role") == "promo"
            if not ch or not (is_prod or is_wait or is_promo):
                continue
            grp = by_ch.setdefault(ch, {"prod": [], "wait": [], "promo": []})
            (grp["prod"] if is_prod else grp["wait"] if is_wait else grp["promo"]).append(r)
        for grp in by_ch.values():
            key_f = lambda x: (int(x.get("start_min") or 0), str(x.get("slot_key") or ""))
            for k in ("prod", "wait", "promo"):
                grp[k].sort(key=key_f)
            by_key, by_review = {}, {}
            numbered = grp["prod"] + grp["wait"]
            for i, r in enumerate(numbered):
                n = i + 1
                by_key[str(r["slot_key"])] = n
                global_by_key[str(r["slot_key"])] = n
                rid = rev_id(r)
                if rid:
                    by_review[rid] = n
                    global_by_review[rid] = n
                out[f"{date}|{r['slot_key']}"] = n
            groups.append({"grp": grp, "by_key": by_key, "by_review": by_review, "numbered": numbered})
    for g in groups:
        used = set()
        orphan = []
        for r in g["grp"]["promo"]:
            d = r.get("detail") or {}
            src = str(d.get("source_slot_key") or "")
            rid = rev_id(r)
            n = (g["by_key"].get(src, 0) or g["by_review"].get(rid, 0)
                 or global_by_key.get(src, 0) or global_by_review.get(rid, 0))
            if n and n not in used:
                used.add(n)
                out[f"{str(r.get('run_date') or '')[:10]}|{r['slot_key']}"] = n
            else:
                orphan.append(r)
        prod_nums = [g["by_key"][str(r["slot_key"])] for r in g["numbered"]]
        nxt = max(prod_nums + list(used) or [0]) + 1
        for r in orphan:
            used.add(nxt)
            out[f"{str(r.get('run_date') or '')[:10]}|{r['slot_key']}"] = nxt
            nxt += 1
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

# 짝을 못 찾은 홍보 — 그 날 이미 쓴 번호 다음 번호부터 시각 순 대체 부여(서로 겹치지 않는다) · 2026-12-25 OHJ
orphan = [
    R("p1", 100, "제작", "nyunkkambbak"),
    R("d8", 200, "홍보", "nyunkkambbak", role="promo", source="unknown-slot"),
    R("d9", 220, "홍보", "nyunkkambbak", role="promo", source="unknown-slot2"),
]
m5 = build_pair_no_map(orphan)
check("짝 없는 홍보 — 제작 다음 번호부터 대체(#2·#3)", m5.get("2026-12-24|d8") == 2 and m5.get("2026-12-24|d9") == 3, str(m5))
check("짝 없는 홍보 — 번호 충돌 없음", len({m5.get("2026-12-24|p1"), m5.get("2026-12-24|d8"), m5.get("2026-12-24|d9")}) == 3)

# 비활성·다른 날짜 제작 — 전역 slot_key 로 짝 번호를 찾는다(12-24 밤 제작 → 12-25 홍보)
crossday = [
    R("emg-20261224-2014", 1214, "긴급제작", "comma", run_date="2026-12-24"),
    R("dyn-promo-32f2d67e", 30, "홍보", "comma", run_date="2026-12-25", role="promo",
      source="emg-20261224-2014", review_id="32f2d67e-ee24-451c-9fce-a7283d094f34"),
]
m7 = build_pair_no_map(crossday)
check("다른 날 제작 짝 — 12-25 홍보가 12-24 제작 #1 을 이어받는다", m7.get("2026-12-25|dyn-promo-32f2d67e") == 1, str(m7))

# 짝 제작이 비활성(화면에 없음)이면 업로드 대기(mp4-wait)가 그 번호열을 잇는다
waiting = [
    R("mp4-wait-32f2d67e", 1393, "업로드", "comma", run_date="2026-12-24", role="mp4_pending",
      review_id="32f2d67e-ee24-451c-9fce-a7283d094f34", source="emg-20261224-2014"),
    R("dyn-promo-32f2d67e", 30, "홍보", "comma", run_date="2026-12-25", role="promo",
      review_id="32f2d67e-ee24-451c-9fce-a7283d094f34", source="emg-20261224-2014"),
]
m8 = build_pair_no_map(waiting)
check("mp4-wait 대기 슬롯 번호 — 쉼표#1", m8.get("2026-12-24|mp4-wait-32f2d67e") == 1, str(m8))
check("mp4-wait 다음 날 홍보 — 같은 #1 (mp4_review_id 전역)", m8.get("2026-12-25|dyn-promo-32f2d67e") == 1, str(m8))

# 2026-12-28 WK-3: 오늘 눈깜빡 실제 모양 — 03:30 제작 + 03:32 mp4_done 완료 기록 + 04:03 홍보 + 15:00 제작
mp4done = [
    R("blink-daily-0330", 210, "제작", "nyunkkambbak", run_date="2026-12-28", evidence_review_id="0aa11e6e"),
    R("mp4-wait-0aa11e6e", 212, "제작", "nyunkkambbak", run_date="2026-12-28", role="mp4_done",
      review_id="0aa11e6e", source="blink-daily-0330"),
    R("dyn-promo-0aa11e6e", 243, "홍보", "nyunkkambbak", run_date="2026-12-28", role="promo",
      review_id="0aa11e6e", source="blink-daily-0330"),
    R("blink-daily-1500", 900, "제작", "nyunkkambbak", run_date="2026-12-28"),
]
m10 = build_pair_no_map(mp4done)
check("WK-3 mp4_done 제외 — 03:30 이 #1", m10.get("2026-12-28|blink-daily-0330") == 1, str(m10))
check("WK-3 mp4_done 제외 — 완료 기록 슬롯은 번호 없음", "2026-12-28|mp4-wait-0aa11e6e" not in m10, str(m10))
check("WK-3 mp4_done 제외 — 15:00 이 #2 (3편 아님)", m10.get("2026-12-28|blink-daily-1500") == 2, str(m10))
check("WK-3 mp4_done 제외 — 홍보는 review_id 폴백으로 #1 유지", m10.get("2026-12-28|dyn-promo-0aa11e6e") == 1, str(m10))

# 같은 날 같은 채널: 제작 1개 + 짝 없는 홍보 1개 → 번호가 겹치지 않는다
clash = [
    R("p1", 100, "제작", "nyunkkambbak"),
    R("d9", 200, "홍보", "nyunkkambbak", role="promo", source="p1"),          # 짝이면 #1 그대로
    R("d10", 260, "홍보", "nyunkkambbak", role="promo", source="unknown-x"),  # 대체 번호 #2
]
m9 = build_pair_no_map(clash)
check("짝 홍보는 제작 번호 그대로 #1", m9.get("2026-12-24|d9") == 1, str(m9))
check("짝 없는 홍보는 다음 번호 #2", m9.get("2026-12-24|d10") == 2, str(m9))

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
check("schedule-bridge week.js v=20", "from './week.js?v=20'" in sb)
check("main schedule-bridge.js v=17", "import './schedule-bridge.js?v=17';" in mj)
check("index main.js v=80", "./js/main.js?v=80" in idx)
check("구버전 잔존 0 (week v16/v17/v18)", "week.js?v=16" not in sb + mj + idx and "week.js?v=17" not in sb + mj + idx and "week.js?v=18" not in sb + mj + idx and "week.js?v=19" not in sb + mj + idx)
check("구버전 잔존 0 (schedule-bridge v14)", "schedule-bridge.js?v=14" not in mj + idx and "schedule-bridge.js?v=16" not in mj + idx)
mws = (ROOT / "worker" / "selfcheck_mp4_wait_slot.py").read_text(encoding="utf-8")
check("mp4_wait_slot 캐시 단언 20/17/80", "./week.js?v=20" in mws and "./schedule-bridge.js?v=17" in mws and "./js/main.js?v=80" in mws)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
