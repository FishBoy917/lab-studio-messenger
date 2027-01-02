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
# 2026-12-28 WK-4: 짝 제작이 그 날 화면에 있을 때만 홍보 #N — 다른 날(전역) 폴백·짝 없는 홍보 대체 번호 제거
check("WK-4 전역(다른 날) 폴백 제거",
      "globalByKey" not in wk and "globalByReview" not in wk
      and "else if (src && globalByKey.has(src)) n = globalByKey.get(src);" not in wk
      and "else if (rid && globalByReview.has(rid)) n = globalByReview.get(rid);" not in wk)
check("WK-4 짝 없는 홍보 대체 번호(orphan) 제거",
      "orphan" not in wk and "let next = Math.max(0, ...g.numbered.map" not in wk)
check("WK-4 홍보 #N 은 그 날 짝만 — 주석",
      "// 2026-12-28 WK-4: 홍보 #N 은 짝 제작 칸이 그 날 화면(같은 날 제작·업로드 대기)에 있을 때만 — 짝 없는 홍보는 번호를 뺀다" in wk)
check("업로드 대기(mp4-wait) 번호열 포함", "const isWait = r.category === '업로드' && d.role === 'mp4_pending';" in wk)
check("홍보는 detail.role=promo 만", "const isPromo = r.category === '홍보' && d.role === 'promo';" in wk)
check("채널 없는 슬롯 제외", "if (!d.channel) continue;" in wk)
check("시각 순 정렬", "Number(a.row.start_min) - Number(b.row.start_min)" in wk)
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
# 2026-12-28 B안(WK-4~WK-8): #week 표시 정리 — DB 변경 0 · 화면 표시 규칙만
# 2026-12-29 WC-1(고정 계약 · notes/week-display-contract-20261229.md · 대표님 05:36·05:42 지시):
#   §1 무조건 표시 — 살아 있는 유효 편 · 유효 홍보 · 04:00 영상 정리 · 09/13/18시 뉴스
#   §2 무조건 숨김 — discarded · skipped · auto_hold · 죽은 완료 칩 · shop-serial-0100 · news-backfill-1830 · 일상 게시물(7)
check("WC-1 고정 계약 헤더 주석 — notes/week-display-contract-20261229.md",
      "⛔ 고정 계약 (#week 표시 불변 규칙 — 2026-12-29 대표님 지시 · notes/week-display-contract-20261229.md)" in wk
      and "§1 무조건 표시 (절대 숨김 금지)" in wk and "§2 무조건 숨김 (절대 노출 금지)" in wk)
check("WC-1 §1 isVideoRow night-ledger-0400(영상 정리) 무조건 표시 — WK-5 숨김 해제",
      "if (r.slot_key === 'night-ledger-0400') return false;" not in wk
      and "04:00 영상 정리(night-ledger-0400)는 정규 운영 슬롯 — 무조건 표시" in wk)
check("WC-1 §1 뉴스 정규 슬롯(09:00·13:00·18:00) — category 뉴스 표시 유지",
      "'뉴스'" in wk.split("const VIDEO_CATEGORIES = new Set(", 1)[1].split(");", 1)[0]
      and "if (r.slot_key === 'news-0900') return false;" not in wk
      and "if (r.slot_key === 'news-1300') return false;" not in wk
      and "if (r.slot_key === 'news-1800') return false;" not in wk)
# 2026-12-30 NE-1(고정 계약 §1 우선 · 대표님 17:41 "그건 약속 아닌가?"): 09:00·13:00·18:00 뉴스 3슬롯은 skipped여도 무조건 표시
check("NE-1 CORE_NEWS 3슬롯 정의 — news-0900·news-1300·news-1800",
      "const CORE_NEWS = new Set(['news-0900', 'news-1300', 'news-1800']);" in wk)
check("NE-1 isDeadChip 최상단 CORE_NEWS 예외 — skipped(state rest·run skipped) 검사보다 먼저 return false",
      "function isDeadChip(it) {\n  const r = (it && it.row) || {};\n  if (CORE_NEWS.has(String(r.slot_key || ''))) return false;" in wk
      and wk.index("if (CORE_NEWS.has(String(r.slot_key || ''))) return false;") < wk.index("if (isSkippedSlot(it)) return true;"))
check("NE-1 news-backfill-1830 은 CORE_NEWS 아님 — §2 숨김 유지",
      "news-backfill-1830" not in wk.split("const CORE_NEWS = new Set(", 1)[1].split(");", 1)[0]
      and "if (r.slot_key === 'news-backfill-1830') return false;" in wk)
check("WC-1 §2 isVideoRow news-backfill-1830 숨김", "if (r.slot_key === 'news-backfill-1830') return false;" in wk)
check("WC-1 §2 isVideoRow 일상 게시물(7) 카테고리 일상 숨김", "if (r.category === '일상') return false;" in wk
      and "if (r.layer === 'life' || r.kind === 'always') return false;" in wk)
check("WC-1 §2 isDeadChip 정의 — skipped(state rest·run skipped) · 승인 외 검수(pending·hold·discarded)",
      "function isDeadChip(it) {" in wk
      and "if (isSkippedSlot(it)) return true;" in wk
      and "if (runSt === 'skipped') return true;" in wk
      and "return sts.some((st) => st === 'pending' || st === 'hold' || st === 'discarded');" in wk
      and "if (sts.includes('approved')) return false;" in wk)
check("WC-1 §1·§2 + WD-1 isGridHiddenChip — isDeadChip → shop-serial-0100(그날 shopq-* 있을 때만) → 중복 완료 기록(mp4_done) 숨김 → false",
      "function isGridHiddenChip(it) {\n  const r = (it && it.row) || {};\n  if (isDeadChip(it)) return true;\n  if (r.slot_key === 'shop-serial-0100' && hasShopqOnDate(r.run_date)) return true;\n  if (isDoneRecordSlot(it) && isDoneRecordShadowed(it)) return true;\n  return false;\n}" in wk,
      wk.split("function isGridHiddenChip(it) {", 1)[-1][:260])
check("WC-1 §2 + SCHED-CLEAN shop-serial-0100 — hasShopProductCell 잔존 0 · hasShopqOnDate 조건부 숨김 · isDeadChip·gridItems",
      "hasShopProductCell" not in wk
      and "function hasShopqOnDate(dateStr) {" in wk
      and "startsWith('shopq-')" in wk
      and "function isDeadChip(it) {" in wk
      and "function isGridHiddenChip(it) {" in wk
      and "function gridItems(items) { return (items || []).filter((it) => !isGridHiddenChip(it)); }" in wk)
# 2027-01-02 SCHED-CLEAN (마크 확인 · 뮤즈 TASK-571 안 B+C): 전단지(제휴)는 수·일 전단지 데이에만 표시 · 라벨 '🎬 영상·전단지'
check("SCHED-CLEAN VIDEO_CATEGORIES 에 '제휴' 추가",
      "'제휴'" in wk.split("const VIDEO_CATEGORIES = new Set(", 1)[1].split(");", 1)[0])
check("SCHED-CLEAN isVideoRow 제휴 weekday 필터 — 수(3)·일(7)만 표시",
      "if (r.category === '제휴' && Number(r.weekday) !== 3 && Number(r.weekday) !== 7) return false;" in wk)
check("SCHED-CLEAN #week 범례 라벨 '🎬 영상·전단지'",
      "scopeEl.textContent = '🎬 영상·전단지';" in wk)
# 2026-12-29 WD-1(고정 계약 §2 개정 · 대표님 08:53 "3개 중 2개만 남기기로 전부터 지시했는데"):
#   한 편당 제작 칸 1칩만 — 중복 완료 기록 칩(detail.role='mp4_done')은 살아 있어도 숨김.
#   · source_slot_key 가 있는 mp4_done 은 100% 숨김 · source_slot_key 가 없어도 같은 날 제작 칸(제작·긴급제작 · 살아 있음)과
#     mp4_review_id 가 겹치면 숨김 · 원본 제작 칸이 화면에 없는 독립 mp4_done 만 유일한 제작 칸으로 표시(예: 12-28 00:54 등대(S)).
check("WD-1 완료 기록(mp4_done) 중복 칩 숨김 — isGridHiddenChip 이 isDoneRecordSlot && isDoneRecordShadowed 를 숨긴다",
      "if (isDoneRecordSlot(it)) return true;" not in wk
      and "if (isDoneRecordSlot(it) && isDoneRecordShadowed(it)) return true;" in wk)
check("WD-1 isDoneRecordShadowed 정의 — source_slot_key 100% 숨김 · 같은 날 제작 칸 mp4_review_id 겹침 숨김 · 독립은 표시",
      "function isDoneRecordShadowed(it) {" in wk
      and "if (String(d.source_slot_key || '')) return true;" in wk
      and "if (!PROD_CATEGORIES.has(o.category) || !isVideoRow(o)) continue;" in wk
      and "if (isDeadChip(oit)) continue;" in wk
      and "if (oids.some((x) => ids.includes(x))) return true;" in wk
      and "for (const o of (state.rpcByDate.get(ds) || [])) {" in wk)
check("WD-1 고정 계약 헤더 주석 — 중복 완료 기록 칩(mp4_done) 숨김 1줄",
      "중복 완료 기록 칩(detail.role='mp4_done' — 2026-12-29 WD-1: 한 편당 제작 칸 1칩만!" in wk
      and "· 중복 완료 기록 칩(mp4_done) — 2026-12-29 WD-1: 한 편당 제작 칸 1칩만 (isDoneRecordShadowed)" in wk)
check("WD-1 isDoneRecordSlot 정의 유지 — role mp4_done · mp4-wait-* 제작", "function isDoneRecordSlot(it) {" in wk)
check("WC-1 §2 renderHeader — 숨긴 칸(죽은 칩·쇼핑 묶음) 카운트 제외",
      "if (isGridHiddenChip(toItem(r))) continue;   // 2026-12-29 WC-1(§2): 숨긴 칸(죽은 칩·쇼핑 묶음)은 완료·누락 카운트에서도 제외" in wk)
check("WK-6 renderGrid·renderMobile 그리드 숨김 칸(ghost) 분기",
      wk.count("const items = gridItems(allItems);") == 2
      and "week-cell-ghost" in wk and "week-slot-ghost" in wk
      and "if (!items.length && allItems.length) {" in wk)
check("WK-6 드로어는 전체 itemsForCell 유지(숨김 칸은 드로어에만)",
      "const items = hour == null ? itemsForAlways(dateStr) : itemsForCell(dateStr, hour);" in wk)
# 2026-12-28 WB-5 (뮤즈 TASK-352 필수 보완 2): 숨긴 칸은 칸 머리 카운트(cellSummary)에도 세어지지 않는다
# — renderGrid·renderMobile 이 gridItems 로 거른 items 를 cellInner 로 넘기므로 cellSummary 도 그 items 만 센다(오늘 01시 칸 완료 3/4)
check("WK-6 칸 머리 카운트 — cellInner 는 gridItems 로 거른 items 만 받는다",
      wk.count("const items = gridItems(allItems);") == 2
      and "cellInner(allItems)" not in wk
      and wk.count("cellInner(items)") >= 6)
check("WK-6 칸 머리 카운트 — cellSummary 호출 경로(cellInner → cellSummary(items))",
      "async function cellInner(items) {\n  const s = cellSummary(items);" in wk)
check("WK-6 '쇼핑 직렬' → '쇼핑 예정' 라벨",
      "'shop-serial-0100': '쇼핑 예정'," in wk and "'shop-serial-0100': '쇼핑 직렬'" not in wk)
check("WK-7 뉴스 이름 통일 — 뉴스 1·2·3차 · 비쇼핑 보충",
      "'news-0900': '뉴스 1차'," in wk and "'news-1300': '뉴스 2차'," in wk and "'news-1800': '뉴스 3차'," in wk
      and "'news-backfill-1830': '비쇼핑 보충'," in wk and "'news-backfill-1830': '뉴스 보충'" not in wk)
check("WK-8 범례 통일 — 내수·직구·등대·벡터·한장·눈깜빡 (쉼표 0)",
      "const WEEK_LEGEND = '내수 · 직구 · 등대 · 벡터 · 한장 · 눈깜빡 · (S)쇼츠 (L)롱폼 · #N=같은 날 순번';" in wk
      and "쉼표" not in wk.split("const WEEK_LEGEND = ", 1)[1].split(";", 1)[0]
      and "쉼표 직구템 ·" not in wk and "쉼표의자리" not in wk.split("const WEEK_LEGEND = ", 1)[1].split(";", 1)[0])
check("WK-8 홍보·업로드 대기 칸 채널 이름 통일",
      "if (key.startsWith('dyn-promo-') && ch) return (SLOT_SHORT_CH[ch] || shortTitle(it.row.title)) + '(홍보)';" in wk
      and "if (key.startsWith('mp4-wait-') && ch) return SLOT_SHORT_CH[ch] || shortTitle(it.row.title);" in wk)
# 2026-12-28 WK-9: 편 번호(#N)에서 건너뜀(state rest)·보류(결재 대기 pending·보류 hold·폐기 discarded) 칸 제외
check("WK-9 isSkippedSlot·isHeldProdSlot 정의",
      "function isSkippedSlot(it) {" in wk and "function isHeldProdSlot(it) {" in wk
      and "return sts.some((st) => st === 'pending' || st === 'hold' || st === 'discarded');" in wk)
check("WK-9 buildPairNoMap — 건너뜀·보류 제외",
      "if ((isProd || isWait) && isSkippedSlot(it)) continue;" in wk
      and "if (isProd && isHeldProdSlot(it)) continue;" in wk)
check("WK-9 slotReviewIds — evidence.reviews[] 전부 수집(shopq-* · 다건)",
      "function slotReviewIds(it) {" in wk and "const rv = Array.isArray(ev.reviews) ? ev.reviews : [];" in wk
      and "for (const x of rv) {" in wk and "function slotReviewId(it) { return slotReviewIds(it)[0] || ''; }" in wk)
check("WK-9 isHeldProdSlot — 승인된 검수가 하나라도 있으면 보류 아님(reviews[] 다건)",
      "if (sts.includes('approved')) return false;" in wk
      and "const sts = ids.map((id) => String(state.mp4Map.get(id) || ''));" in wk)
check("WK-9 loadWeek mp4Ids — evidence.reviews[].mp4_review_id 수집",
      "const rv0 = r0 && r0.evidence && Array.isArray(r0.evidence.reviews) ? r0.evidence.reviews : [];" in wk)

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
    groups = []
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
            # 2026-12-28 WK-9: 건너뜀(state rest) 은 번호에서 빼고, 제작 칸은 보류(pending·hold·discarded)면 번호에서 뺀다
            if (is_prod or is_wait) and str(r.get("state") or "") == "rest":
                continue
            if is_prod:
                sts = [str(x) for x in (r.get("mp4_statuses") or ([r.get("mp4_status")] if r.get("mp4_status") else [])) if x]
                if sts and "approved" not in sts and any(x in ("pending", "hold", "discarded") for x in sts):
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
                rid = rev_id(r)
                if rid:
                    by_review[rid] = n
                out[f"{date}|{r['slot_key']}"] = n
            groups.append({"grp": grp, "by_key": by_key, "by_review": by_review, "numbered": numbered})
    for g in groups:
        # 2026-12-28 WK-4: 홍보 #N 은 같은 날 짝 제작(제작·업로드 대기)에만 — 다른 날·짝 없는 홍보는 번호 없음
        used = set()
        for r in g["grp"]["promo"]:
            d = r.get("detail") or {}
            src = str(d.get("source_slot_key") or "")
            rid = rev_id(r)
            n = (g["by_key"].get(src, 0) or g["by_review"].get(rid, 0))
            if n and n not in used:
                used.add(n)
                out[f"{str(r.get('run_date') or '')[:10]}|{r['slot_key']}"] = n
    return out


def R(slot_key, start_min, category, channel, run_date="2026-12-24", role=None,
      review_id="", source="", evidence_review_id="", state="done", mp4_status="", mp4_statuses=None):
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
            "detail": d, "evidence_review_id": evidence_review_id, "state": state, "mp4_status": mp4_status,
            "mp4_statuses": list(mp4_statuses or [])}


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

# 짝을 못 찾은 홍보 — 2026-12-28 WK-4: 번호 없음(대체 번호 제거)
orphan = [
    R("p1", 100, "제작", "nyunkkambbak"),
    R("d8", 200, "홍보", "nyunkkambbak", role="promo", source="unknown-slot"),
    R("d9", 220, "홍보", "nyunkkambbak", role="promo", source="unknown-slot2"),
]
m5 = build_pair_no_map(orphan)
check("WK-4 짝 없는 홍보 — 번호 없음", "2026-12-24|d8" not in m5 and "2026-12-24|d9" not in m5, str(m5))
check("WK-4 짝 없는 홍보가 있어도 제작 번호는 그대로 #1", m5.get("2026-12-24|p1") == 1, str(m5))

# 다른 날 제작 짝 — 2026-12-28 WK-4: 그 날 화면에 제작 칸이 없으므로 번호 없음(등대(S)(홍보))
crossday = [
    R("emg-20261224-2014", 1214, "긴급제작", "comma", run_date="2026-12-24"),
    R("dyn-promo-32f2d67e", 30, "홍보", "comma", run_date="2026-12-25", role="promo",
      source="emg-20261224-2014", review_id="32f2d67e-ee24-451c-9fce-a7283d094f34"),
]
m7 = build_pair_no_map(crossday)
check("WK-4 다른 날 제작 짝 — 12-25 홍보는 번호 없음", "2026-12-25|dyn-promo-32f2d67e" not in m7, str(m7))
check("WK-4 12-24 제작 번호는 그대로 #1", m7.get("2026-12-24|emg-20261224-2014") == 1, str(m7))

# 같은 날 업로드 대기(mp4-wait)는 번호열을 잇는다 — 다음 날 홍보는 번호 없음(WK-4)
waiting = [
    R("mp4-wait-32f2d67e", 1393, "업로드", "comma", run_date="2026-12-24", role="mp4_pending",
      review_id="32f2d67e-ee24-451c-9fce-a7283d094f34", source="emg-20261224-2014"),
    R("dyn-promo-32f2d67e", 30, "홍보", "comma", run_date="2026-12-25", role="promo",
      review_id="32f2d67e-ee24-451c-9fce-a7283d094f34", source="emg-20261224-2014"),
]
m8 = build_pair_no_map(waiting)
check("mp4-wait 대기 슬롯 번호 — 내수#1", m8.get("2026-12-24|mp4-wait-32f2d67e") == 1, str(m8))
check("WK-4 다음 날 홍보 — 그 날 제작 칸이 없어 번호 없음", "2026-12-25|dyn-promo-32f2d67e" not in m8, str(m8))

# 2026-12-28 WK-4: 오늘(12-28) 실제 모양 — 등대 홍보는 어제(12-27) 제작 짝뿐 → 번호 없음 / 내수·눈깜빡 홍보는 같은 날 제작 짝 → 번호 유지
banshape = [
    R("dyn-promo-1c803d87", 84, "홍보", "lighthouse", run_date="2026-12-28", role="promo",
      review_id="1c803d87", source="udv8-20261227-lighthouse"),
    R("shopq-20261228-03", 105, "제작", "comma", run_date="2026-12-28"),
    R("shopq-20261228-04", 108, "제작", "comma", run_date="2026-12-28"),
    R("dyn-promo-9282e55b", 571, "홍보", "comma", run_date="2026-12-28", role="promo",
      review_id="9282e55b", source="shopq-20261228-04"),
    R("blink-daily-0330", 210, "제작", "nyunkkambbak", run_date="2026-12-28"),
    R("dyn-promo-0aa11e6e", 243, "홍보", "nyunkkambbak", run_date="2026-12-28", role="promo",
      review_id="0aa11e6e", source="blink-daily-0330"),
]
m11 = build_pair_no_map(banshape)
check("WK-4 짝 없는 홍보(등대) — 번호 없음 → 등대(S)(홍보)", "2026-12-28|dyn-promo-1c803d87" not in m11, str(m11))
check("WK-4 같은 날 짝 홍보(내수) — #2 유지", m11.get("2026-12-28|dyn-promo-9282e55b") == 2, str(m11))
check("WK-4 같은 날 짝 홍보(눈깜빡) — #1 유지", m11.get("2026-12-28|dyn-promo-0aa11e6e") == 1, str(m11))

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

# 2026-12-28 WK-9: 오늘(12-28) 실제 모양 — 건너뜀(직구 01:23)·보류(내수 팬트리 01:45 → 오탐 폐기)는 번호 제외
#  → 내수 #1 우산(01:48) · #2 폼롤러(09:15) · 직구 #1 Blackdog(09:30)
wk9 = [
    R("shopq-20261228-02", 83, "제작", "commafinds", run_date="2026-12-28", state="rest"),
    R("shopq-20261228-03", 105, "제작", "comma", run_date="2026-12-28", mp4_status="discarded"),
    R("shopq-20261228-04", 108, "제작", "comma", run_date="2026-12-28", mp4_status="approved", evidence_review_id="9282e55b"),
    R("shopq-20261228-05", 555, "제작", "comma", run_date="2026-12-28", mp4_status="approved", evidence_review_id="aa9f3964"),
    R("shopq-20261228-06", 570, "제작", "commafinds", run_date="2026-12-28", mp4_status="approved", evidence_review_id="0e8382c1"),
    R("dyn-promo-9282e55b", 571, "홍보", "comma", run_date="2026-12-28", role="promo", review_id="9282e55b", source="shopq-20261228-04"),
    R("dyn-promo-aa9f3964", 1111, "홍보", "comma", run_date="2026-12-28", role="promo", review_id="aa9f3964", source="shopq-20261228-05"),
    R("dyn-promo-0e8382c1", 691, "홍보", "commafinds", run_date="2026-12-28", role="promo", review_id="0e8382c1", source="shopq-20261228-06"),
]
m12 = build_pair_no_map(wk9)
check("WK-9 건너뜀 제외 — 직구 Blackdog #1 · 건너뜀 슬롯 번호 없음",
      m12.get("2026-12-28|shopq-20261228-06") == 1 and "2026-12-28|shopq-20261228-02" not in m12, str(m12))
check("WK-9 보류·폐기 제외 — 내수 #1 우산 · #2 폼롤러 · 팬트리 번호 없음",
      m12.get("2026-12-28|shopq-20261228-04") == 1 and m12.get("2026-12-28|shopq-20261228-05") == 2
      and "2026-12-28|shopq-20261228-03" not in m12, str(m12))
check("WK-9 홍보 짝 번호도 새 번호 — 우산 홍보 #1 · 폼롤러 홍보 #2 · 직구 홍보 #1",
      m12.get("2026-12-28|dyn-promo-9282e55b") == 1 and m12.get("2026-12-28|dyn-promo-aa9f3964") == 2
      and m12.get("2026-12-28|dyn-promo-0e8382c1") == 1, str(m12))
pend = [
    R("shopq-20261228-03", 105, "제작", "comma", run_date="2026-12-28", mp4_status="pending"),
    R("shopq-20261228-04", 108, "제작", "comma", run_date="2026-12-28", mp4_status="approved"),
    R("mp4-wait-32f2d67e", 1393, "업로드", "comma", run_date="2026-12-28", role="mp4_pending", review_id="32f2d67e", mp4_status="pending"),
]
m13 = build_pair_no_map(pend)
check("WK-9 보류(결재 대기 pending) 제작 칸 제외 — 승인된 우산이 #1",
      m13.get("2026-12-28|shopq-20261228-04") == 1 and "2026-12-28|shopq-20261228-03" not in m13, str(m13))
check("WK-9 업로드 대기(mp4_pending · category 업로드) 칸은 번호열 유지 — #2",
      m13.get("2026-12-28|mp4-wait-32f2d67e") == 2, str(m13))
# 2026-12-28 WK-9 (뮤즈 TASK-358 필수 2): reviews[] 다건 — 승인된 검수가 하나라도 있으면 보류 아님
multi = [
    R("shopq-20261228-04", 108, "제작", "comma", run_date="2026-12-28", mp4_statuses=["discarded", "approved"]),
    R("shopq-20261228-05", 555, "제작", "comma", run_date="2026-12-28", mp4_statuses=["pending", "discarded"]),
    R("shopq-20261228-06", 570, "제작", "commafinds", run_date="2026-12-28", mp4_statuses=["pending"]),
]
m14 = build_pair_no_map(multi)
check("WK-9 다건 reviews[] — 승인본이 있는 칸은 보류 아님(옛 discarded 를 안 읽어 번호 유지) #1",
      m14.get("2026-12-28|shopq-20261228-04") == 1, str(m14))
check("WK-9 다건 reviews[] — 승인본 없이 pending·discarded 만 있으면 보류 제외",
      "2026-12-28|shopq-20261228-05" not in m14 and "2026-12-28|shopq-20261228-06" not in m14, str(m14))

# 같은 날 같은 채널: 제작 1개 + 짝 홍보 1개 + 짝 없는 홍보 1개 → 짝 홍보만 #1, 짝 없는 홍보는 번호 없음(WK-4)
clash = [
    R("p1", 100, "제작", "nyunkkambbak"),
    R("d9", 200, "홍보", "nyunkkambbak", role="promo", source="p1"),          # 짝이면 #1 그대로
    R("d10", 260, "홍보", "nyunkkambbak", role="promo", source="unknown-x"),  # 짝 없음 → 번호 없음
]
m9 = build_pair_no_map(clash)
check("짝 홍보는 제작 번호 그대로 #1", m9.get("2026-12-24|d9") == 1, str(m9))
check("WK-4 짝 없는 홍보는 번호 없음(#2 대체 폐지)", "2026-12-24|d10" not in m9, str(m9))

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
    ("등대(홍보)", 0, "S", "등대(S)(홍보)"),      # 2026-12-28 WK-4: 짝 없는 홍보 번호 제거
    ("내수(홍보)", 2, "S", "내수#2(S)(홍보)"),    # 2026-12-28 WK-8: 쉼표(홍보) → 내수(홍보)
    ("직구(홍보)", 0, "S", "직구(S)(홍보)"),
]
for raw, n, tag, want in CASES:
    got = _label(raw, n, tag)
    check(f"표기 {raw!r} #{n} ({tag}) → {want!r}", got == want, got)
check("공백 없음 — #N 뒤에 공백 0", all(" " not in _label(r, n, t) for r, n, t, _ in CASES if n))

# ---------------------------------------------------------------- 3-B) 고정 계약 §1·§2 판정 (파이썬 재현 · 2026-12-29 실제 모양)
DEAD_REVIEW = ("pending", "hold", "discarded")


def contract_video_row(r):
    """week.js isVideoRow 와 같은 규칙 (2026-12-29 WC-1)."""
    if not r:
        return False
    if r.get("kind") == "rest" or r.get("category") == "여유":
        return False
    if r.get("layer") == "life" or r.get("kind") == "always":
        return False
    if r.get("slot_key") == "longform-nyun-daily":
        return False
    if r.get("slot_key") == "news-backfill-1830":
        return False
    if r.get("category") == "일상":
        return False
    # 2027-01-02 SCHED-CLEAN(뮤즈 TASK-571 안 B): 전단지(제휴)는 수(3)·일(7) 전단지 데이에만 표시
    if r.get("category") == "제휴" and int(r.get("weekday") or 0) not in (3, 7):
        return False
    if str(r.get("slot_key") or "").startswith("emg-"):
        return False
    if re.match(r"^\[(재제작|교체)\]", str(r.get("title") or "")):
        return False
    return r.get("category") in ("제작", "긴급제작", "정리", "공개", "홍보", "업로드", "뉴스", "제휴")


CORE_NEWS = ("news-0900", "news-1300", "news-1800")


def contract_hidden_chip(row, review_ids, review_status):
    """week.js isDeadChip + isGridHiddenChip 과 같은 규칙 — True=#week 숨김.
    2026-12-30 NE-1(§1 우선): 09:00·13:00·18:00 뉴스 3슬롯은 skipped(state rest·run skipped)여도 표시(False)."""
    if str(row.get("slot_key") or "") in CORE_NEWS:
        return False
    if str(row.get("state") or "") == "rest" or str(row.get("run_status") or "") == "skipped":
        return True
    if row.get("slot_key") == "shop-serial-0100" and row.get("has_shopq"):
        return True
    ids = [str(x) for x in review_ids if x]
    if ids:
        sts = [str(review_status.get(i) or "") for i in ids]
        if "approved" not in sts and any(x in DEAD_REVIEW for x in sts):
            return True
    return False


def _row(slot_key, category, state="done", run_status="done", channel=""):
    return {"slot_key": slot_key, "category": category, "state": state, "run_status": run_status,
            "detail": {"channel": channel} if channel else {}}


# 2026-12-29 실제 모양 — 01:23 숯불 그릴(폐기)·01:26 완료 칩(폐기)·01:00 건너뜀(수건)·04:00 영상 정리·뉴스 09/13/18
_r1229 = {
    "r_grill": (_row("shopq-20261229-02", "제작", "done", "done", "commafinds"), ["rev-grill"], {"rev-grill": "discarded"}),
    "r_grill_done": (_row("mp4-wait-8eddac39", "제작", "done", "done", "commafinds"), ["rev-grill"], {"rev-grill": "discarded"}),
    "r_towel": (_row("shopq-20261229-01", "제작", "rest", "skipped", "comma"), ["rev-towel"], {}),
    "r_auto_hold": (_row("shopq-20261229-03", "제작", "done", "done", "comma"), ["rev-hold"], {"rev-hold": "pending"}),
    "r_hold": (_row("shopq-20261229-04", "제작", "done", "done", "commafinds"), ["rev-h"], {"rev-h": "hold"}),
    "r_alive": (_row("shopq-20261229-05", "제작", "done", "done", "comma"), ["rev-ok"], {"rev-ok": "approved"}),
    "r_alive_promo": (_row("dyn-promo-638e0f11", "홍보", "done", "done", "comma"), ["rev-ok"], {"rev-ok": "approved"}),
    "r_dead_promo": (_row("dyn-promo-8eddac39", "홍보", "planned", "planned", "commafinds"), ["rev-grill"], {"rev-grill": "discarded"}),
    "r_plan": (_row("shopq-20261230-01", "제작", "planned", "planned", "comma"), [], {}),
    "r_serial": (_row("shop-serial-0100", "제작", "done", "partial"), [], {}),
    "r_ledger": (_row("night-ledger-0400", "정리", "done", "done"), [], {}),
    "r_news1": (_row("news-0900", "뉴스", "done", "done"), [], {}),
    "r_news2": (_row("news-1300", "뉴스", "rest", "skipped"), [], {}),
    "r_news3": (_row("news-1800", "뉴스", "rest", "skipped"), [], {}),
}
check("계약 §2 12-29 01:23 숯불 그릴(폐기) 칩 숨김", contract_hidden_chip(*_r1229["r_grill"]))
check("계약 §2 12-29 01:26 숯불 그릴 완료 칩(폐기 검수) 숨김", contract_hidden_chip(*_r1229["r_grill_done"]))
check("계약 §2 건너뜀(수건 01:00 · skipped) 칩 숨김", contract_hidden_chip(*_r1229["r_towel"]))
check("계약 §2 auto_hold(pending) 칩 숨김", contract_hidden_chip(*_r1229["r_auto_hold"]))
check("계약 §2 보류(hold) 칩 숨김", contract_hidden_chip(*_r1229["r_hold"]))
check("계약 §2 폐기 영상의 홍보 칩 숨김", contract_hidden_chip(*_r1229["r_dead_promo"]))
check("SCHED-CLEAN shop-serial-0100 묶음 칸 — 그날 shopq-* 가 있으면 숨김(has_shopq=True)",
      contract_hidden_chip(dict(_r1229["r_serial"][0], has_shopq=True), [], {}))
check("SCHED-CLEAN shop-serial-0100 묶음 칸 — 그날 shopq-* 가 없으면 표시(미래 날짜 — has_shopq 없음)",
      not contract_hidden_chip(*_r1229["r_serial"]))
check("SCHED-CLEAN 제휴(전단지) 수·일(weekday 3·7) isVideoRow 통과 — 예: flyer-daily-1030(일)·flyer-plan-0740(수)",
      contract_video_row({"slot_key": "flyer-daily-1030", "category": "제휴", "layer": "work", "kind": "slot", "weekday": 7})
      and contract_video_row({"slot_key": "flyer-plan-0740", "category": "제휴", "layer": "work", "kind": "slot", "weekday": 3}))
check("SCHED-CLEAN 제휴(전단지) 안전망은 월~토(weekday 1·4·6) 화면 숨김",
      not contract_video_row({"slot_key": "flyer-tick-1200", "category": "제휴", "layer": "work", "kind": "slot", "weekday": 1})
      and not contract_video_row({"slot_key": "flyer-tick-1800", "category": "제휴", "layer": "work", "kind": "slot", "weekday": 4})
      and not contract_video_row({"slot_key": "flyer-cleanup-0420", "category": "제휴", "layer": "work", "kind": "slot", "weekday": 6}))
check("계약 §2 news-backfill-1830 은 isVideoRow 에서 숨김",
      not contract_video_row({"slot_key": "news-backfill-1830", "category": "뉴스", "layer": "work", "kind": "slot"}))
check("계약 §2 일상 게시물(7) 일상 카테고리 숨김",
      not contract_video_row({"slot_key": "sns-daily-1000", "category": "일상", "layer": "work", "kind": "slot"}))
check("계약 §2 일상 게시물(7) layer=life 숨김",
      not contract_video_row({"slot_key": "sns-daily-1000", "category": "제작", "layer": "life", "kind": "slot"}))
check("계약 §1 살아 있는 유효 편(승인) 표시", not contract_hidden_chip(*_r1229["r_alive"]))
check("계약 §1 유효 영상에 붙은 홍보 표시", not contract_hidden_chip(*_r1229["r_alive_promo"]))
check("계약 §1 예정(planned) 유효 편 표시", not contract_hidden_chip(*_r1229["r_plan"]))
check("계약 §1 04:00 영상 정리 표시 — isVideoRow 통과 + 칩 유지",
      contract_video_row({"slot_key": "night-ledger-0400", "category": "정리", "layer": "work", "kind": "slot"})
      and not contract_hidden_chip(*_r1229["r_ledger"]))
check("계약 §1 뉴스 09:00 표시 — isVideoRow 통과",
      contract_video_row({"slot_key": "news-0900", "category": "뉴스", "layer": "work", "kind": "slot"})
      and contract_video_row({"slot_key": "news-1300", "category": "뉴스", "layer": "work", "kind": "slot"})
      and contract_video_row({"slot_key": "news-1800", "category": "뉴스", "layer": "work", "kind": "slot"})
      and not contract_hidden_chip(*_r1229["r_news1"]))
# 2026-12-30 NE-1(§1 우선): 13:00·18:00 뉴스는 skipped(state rest · run skipped)여도 §2 보다 §1 이 먼저 — 무조건 표시
check("NE-1 뉴스 13:00 skipped(state rest·run skipped)여도 무조건 표시 — 오늘 12-30 실제 모양",
      not contract_hidden_chip(*_r1229["r_news2"]))
check("NE-1 뉴스 18:00 skipped(state rest·run skipped)여도 무조건 표시",
      not contract_hidden_chip(*_r1229["r_news3"]))
check("NE-1 뉴스 13:00 state done · run skipped 여도 무조건 표시",
      not contract_hidden_chip(_row("news-1300", "뉴스", "done", "skipped"), [], {}))
check("NE-1 뉴스가 아닌 skipped(수건 01:00 · state rest)는 종전대로 §2 숨김 유지",
      contract_hidden_chip(*_r1229["r_towel"]))
check("NE-1 뉴스가 아닌 run skipped(제작 · state done)는 종전대로 §2 숨김 유지",
      contract_hidden_chip(_row("shopq-20261230-02", "제작", "done", "skipped", "comma"), [], {}))

# ---------------------------------------------------------------- 3-C) WD-1 중복 완료 기록 칩(mp4_done) 숨김 — 파이썬 재현 (2026-12-29 실제 모양)
def contract_done_shadowed(done_row, day_rows):
    """week.js isDoneRecordShadowed 와 같은 규칙 — True=완료 기록 칩(mp4_done) 숨김.
    · source_slot_key 가 있으면 100% 숨김
    · 없어도 같은 날 화면에 같은 mp4_review_id 의 제작 칸(제작·긴급제작 · 살아 있음 · isVideoRow 통과)이 있으면 숨김
    · 원본 제작 칸이 없으면 독립 mp4_done → 표시(False)."""
    d = done_row.get("detail") or {}
    if str(d.get("source_slot_key") or ""):
        return True
    ids = [str(x) for x in (done_row.get("review_ids") or []) if x]
    if not ids:
        return False
    for o in day_rows:
        if o is done_row or o.get("slot_key") == done_row.get("slot_key"):
            continue
        if o.get("category") not in ("제작", "긴급제작"):
            continue
        if str(o.get("slot_key") or "").startswith("emg-"):
            continue
        if str(o.get("state") or "") == "rest" or str(o.get("run_status") or "") == "skipped":
            continue
        if not set(str(x) for x in (o.get("review_ids") or []) if x) & set(ids):
            continue
        return True
    return False


_wd = {
    "prod_blink": {"slot_key": "blink-daily-0330", "category": "제작", "state": "done", "run_status": "done", "detail": {"channel": "nyunkkambbak"}, "review_ids": ["3bcf58d8"]},
    "done_blink_src": {"slot_key": "mp4-wait-3bcf58d8", "category": "제작", "state": "done", "run_status": "done", "detail": {"role": "mp4_done", "channel": "nyunkkambbak", "source_slot_key": "blink-daily-0330", "mp4_review_id": "3bcf58d8"}, "review_ids": ["3bcf58d8"]},
    "prod_shop": {"slot_key": "shopq-20261229-03", "category": "제작", "state": "done", "run_status": "done", "detail": {"channel": "comma"}, "review_ids": ["638e0f11"]},
    "done_shop_nosrc": {"slot_key": "mp4-wait-638e0f11", "category": "제작", "state": "done", "run_status": "done", "detail": {"role": "mp4_done", "channel": "comma", "mp4_review_id": "638e0f11"}, "review_ids": ["638e0f11"]},
    "done_indep": {"slot_key": "mp4-wait-1c803d87", "category": "제작", "state": "done", "run_status": "done", "detail": {"role": "mp4_done", "channel": "lighthouse", "mp4_review_id": "1c803d87"}, "review_ids": ["1c803d87"]},
    "udv8_hidden": {"slot_key": "udv8-20261227-lighthouse", "category": "", "state": "done", "run_status": "done", "detail": {"channel": "lighthouse"}, "review_ids": ["1c803d87"]},
    "prod_emg_hidden": {"slot_key": "emg-20261229-0100", "category": "긴급제작", "state": "done", "run_status": "done", "detail": {"channel": "comma"}, "review_ids": ["aaaa0001"]},
    "done_emg_nosrc": {"slot_key": "mp4-wait-aaaa0001", "category": "제작", "state": "done", "run_status": "done", "detail": {"role": "mp4_done", "channel": "comma", "mp4_review_id": "aaaa0001"}, "review_ids": ["aaaa0001"]},
    "prod_rest": {"slot_key": "shopq-20261229-99", "category": "제작", "state": "rest", "run_status": "skipped", "detail": {"channel": "comma"}, "review_ids": ["bbbb0002"]},
    "done_after_rest": {"slot_key": "mp4-wait-bbbb0002", "category": "제작", "state": "done", "run_status": "done", "detail": {"role": "mp4_done", "channel": "comma", "mp4_review_id": "bbbb0002"}, "review_ids": ["bbbb0002"]},
}
check("WD-1 12-29 03:32 눈깜빡(S)(source_slot_key=blink-daily-0330) 완료 기록 칩 숨김 — 제작 칸 1칩만",
      contract_done_shadowed(_wd["done_blink_src"], [_wd["prod_blink"], _wd["done_blink_src"]]))
check("WD-1 12-29 01:30 쉼표(S)(source 없음 · shopq-20261229-03 과 같은 리뷰 638e0f11) 완료 기록 칩 숨김",
      contract_done_shadowed(_wd["done_shop_nosrc"], [_wd["prod_shop"], _wd["done_shop_nosrc"]]))
check("WD-1 12-28 00:54 등대(S) 독립 mp4_done — 원본 udv8-20261227-lighthouse 는 isVideoRow 제외(category '') → 표시(숨김 아님)",
      not contract_done_shadowed(_wd["done_indep"], [_wd["done_indep"], _wd["udv8_hidden"]]))
check("WD-1 emg-* 원본(화면 숨김 슬롯)뿐이면 독립 mp4_done 표시 — 원본 제작 칸이 화면에 없음",
      not contract_done_shadowed(_wd["done_emg_nosrc"], [_wd["done_emg_nosrc"], _wd["prod_emg_hidden"]]))
check("WD-1 source_slot_key 없는 mp4_done — 같은 날 제작 칸이 없으면 표시",
      not contract_done_shadowed(_wd["done_shop_nosrc"], [_wd["done_shop_nosrc"]]))
check("WD-1 같은 날 제작 칸이 죽은(건너뜀 rest) 칸이면 원본 아님 → 독립 mp4_done 표시",
      not contract_done_shadowed(_wd["done_after_rest"], [_wd["done_after_rest"], _wd["prod_rest"]]))

# ---------------------------------------------------------------- 4) 캐시 버프 (5-B)
sb = (ROOT / "js" / "schedule-bridge.js").read_text(encoding="utf-8")
mj = (ROOT / "js" / "main.js").read_text(encoding="utf-8")
idx = (ROOT / "index.html").read_text(encoding="utf-8")
check("schedule-bridge week.js v=26", "from './week.js?v=26'" in sb)
check("main schedule-bridge.js v=22", "import './schedule-bridge.js?v=22';" in mj)
check("index main.js v=91", "./js/main.js?v=91" in idx)
check("구버전 잔존 0 (week v16~v25)", all(("week.js?v=" + str(v)) not in sb + mj + idx for v in (16, 17, 18, 19, 20, 21, 22, 23, 24, 25)))
check("구버전 잔존 0 (schedule-bridge v14·v16~v21)", all(("schedule-bridge.js?v=" + str(v)) not in mj + idx for v in (14, 16, 17, 18, 19, 20, 21)))
mws = (ROOT / "worker" / "selfcheck_mp4_wait_slot.py").read_text(encoding="utf-8")
check("mp4_wait_slot 캐시 단언 26/22/91", "./week.js?v=26" in mws and "./schedule-bridge.js?v=22" in mws and "./js/main.js?v=91" in mws)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
