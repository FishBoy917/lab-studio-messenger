# -*- coding: utf-8 -*-
"""selfcheck_sourcing_selfheal.py — 소싱 자가개선 루프(2026-12-26 SH) 자체 점검 (오프라인 · 네트워크 0)

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
모든 노션·DB 호출은 모의 객체(monkeypatch)로 가려 인터넷·실제 노션을 건드리지 않는다.

시험 대상
  1) 표준 코드 분류·태그 — 실제 05:18·05:29 탈락 사유 포함 · 코드 7종 · 코드 없는 사유
  2) 입고 전 선검증 — URL 4개 미만(IMG_LT4) · 중복 URL(DUP_IMG_URL) · SHA-256 중복(DUP_IMG_HASH)
  3) restockable_reject — 코드 접두어 재입고 허용(기존 접두어 규칙 무손상)
  4) 집계 — 최근 24시간 조회 필터 · tally · 반복(2회↑) · 서명
  5) 경고 구간 내용 — 렌더 줄·블록(제목·불릿·끝 마커·핵심 요약 3줄)
  6) 고정 지침 행(보조) — 마커 구간 교체·신규 삽입·맨 앞·반쪽 마커 무손상
  7) TASK 지시서 본문(1순위) — splice · TASK-236 셀 갱신·재확인·변경 없음
  8) 루프 — 반복 없음 · 갱신 · debounce · 매일(force) · 직후 기록 보정 · 실패 처리
  9) 배선 — checkout 선검증(실제 흐름) · mark_rejected 코드+트리거 · cabinet-check run_daily · 소싱 TASK 접두어
"""
import inspect
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_cabinet as C  # noqa: E402
import mw_moa_trigger as M  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
import mw_sourcing_selfheal as S  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 26, 5, 55, tzinfo=KST)

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 실제 캐비넷 탈락 사유 원문(2026-12-26 05:18 · 05:29 KST 실측)
REAL_0518 = ("[입고검증 FAIL] 이미지 4장 중 2장 바이트 중복 + 단품 전용 컷 부족(3단/6단 타 옵션 도면 혼입) — "
             "단일 옵션 4장 구성 불가")
REAL_0529 = ("[입고검증 FAIL] 실물 이미지 4장이 모두 같은 파일(바이트 동일 도면 1장 반복) + 갤러리 연출컷에 6단 등 "
             "타 옵션 혼입 — 단일 옵션 4장 일치 불가 · 페이지 표시가 17,950원(기재 17,550원) 확인 필요")
SAMPLE = "## " + S.SECTION_TITLE_FULL + "\n· 마지막 갱신 2026-12-26 05:55 KST · DUP_IMG_HASH 2회 — 지침\n" + S.SECTION_END_TEXT


# ================================================================ 1) 표준 코드
def test_classify_and_tag():
    check("실제 05:18 사유 → DUP_IMG_HASH", S.classify_reason(REAL_0518) == "DUP_IMG_HASH",
          S.classify_reason(REAL_0518))
    check("실제 05:29 사유 → DUP_IMG_HASH", S.classify_reason(REAL_0529) == "DUP_IMG_HASH",
          S.classify_reason(REAL_0529))
    samples = {
        "옵션 혼입: 1·2컷 Baseus / 3컷 SUCTION CUP STAND / 4컷 OUNAIDE": "MULTI_OPTION_MIX",
        "수익화 링크 아님 — 국내(쉼표의자리)는 쿠팡 구매 링크만 허용(현재 egojin.com)": "NON_AFFILIATE",
        "이미지 부족 — 1장 확보(최소 2장)": "IMG_LT4",
        "제휴 이미지 4장 기준 미달: 갤러리 3장만 존재": "IMG_LT4",
        "가격 변동 — 캐비넷 22,922원 → 판매처 38,777원 (2026-12-25T06:12)": "PRICE_MISMATCH",
        "이미지 URL 없음": "IMG_URL_EMPTY",
        "[IMG_URL_EMPTY] 실물 이미지 없음 — 실물 이미지 칸에 800px URL 4개를 직접 채운다": "IMG_URL_EMPTY",
        "스펙 누락 — 상세 정보 비어 있음": "SPEC_MISSING",
        "[DUP_IMG_URL] 실물 이미지 URL 중복 — 4개 중 서로 다른 주소 1개": "DUP_IMG_URL",
    }
    bad = {k[:14]: S.classify_reason(k) for k, v in samples.items() if S.classify_reason(k) != v}
    check("키워드 → 코드 7종 매핑", not bad, str(bad))
    nocode = ["편집: 1컷 '인디고 2027 기' 단어 중간 잘림", "대표 폐기", "유효기간 만료(7일 경과)",
              "품절 — 판매처 페이지에서 품절 확인", "이미지 주소 접속 불가 — 2장 모두 실패",
              "반복 편집 차단 — 제작회의(대본·훅·사진) 차단", ""]
    bad2 = {x[:14]: S.classify_reason(x) for x in nocode if S.classify_reason(x) != ""}
    check("코드 없는 사유 → ''(집계 제외)", not bad2, str(bad2))
    tagged = S.tag_reason("가격 변동 — 캐비넷 1,000원 → 판매처 1,200원")
    check("tag_reason 접두어", tagged == "[PRICE_MISMATCH] 가격 변동 — 캐비넷 1,000원 → 판매처 1,200원", tagged)
    check("tag_reason 멱등(이미 붙은 코드는 그대로)", S.tag_reason(tagged) == tagged)
    check("tag_reason 다른 라벨([입고검증 FAIL]) 앞에도 코드 부착",
          S.tag_reason(REAL_0518).startswith("[DUP_IMG_HASH] [입고검증 FAIL]"))
    check("tag_reason 빈값·코드 없는 사유는 원문 그대로",
          S.tag_reason("") == "" and S.tag_reason("대표 폐기") == "대표 폐기")


# ================================================================ 2) 입고 전 선검증
def _img_row(images_raw="", image_urls=None):
    row = {"page_id": "p", "images_raw": images_raw}
    if image_urls is not None:
        row["image_urls"] = image_urls
    return row


def test_precheck_urls():
    three = "\n".join(f"https://cdn.example.com/kf/A{i}.jpg" for i in range(3))
    r = S.precheck_image_urls(_img_row(three))
    check("URL 3개 → IMG_LT4", bool(r) and r[0] == "IMG_LT4" and r[1].startswith("[IMG_LT4]") and "3장" in r[1], str(r))
    same4 = "\n".join(["https://cdn.example.com/kf/SAME.jpg"] * 4)
    r = S.precheck_image_urls(_img_row(same4))
    check("같은 주소 4번 복붙 → DUP_IMG_URL", bool(r) and r[0] == "DUP_IMG_URL"
          and "같은 주소 3개 반복" in r[1] and "서로 다른 주소 1개" in r[1], str(r))
    dup_one = "\n".join(["https://cdn.example.com/kf/A.jpg", "https://cdn.example.com/kf/A.jpg",
                         "https://cdn.example.com/kf/B.jpg", "https://cdn.example.com/kf/C.jpg"])
    r = S.precheck_image_urls(_img_row(dup_one))
    check("4개 중 1개 중복 → DUP_IMG_URL", bool(r) and r[0] == "DUP_IMG_URL", str(r))
    four = "\n".join(f"https://cdn.example.com/kf/D{i}.jpg" for i in range(4))
    check("서로 다른 URL 4개 → 통과(None)", S.precheck_image_urls(_img_row(four)) is None)
    check("이미지 정보 없는 최소 행 → None(기존 경로)", S.precheck_image_urls({"page_id": "p"}) is None)
    check("image_urls 목록만 4개(다름) → None",
          S.precheck_image_urls({"page_id": "p", "image_urls": [f"https://cdn.example.com/{i}.jpg" for i in range(4)]}) is None)
    check("image_urls 목록 2개 → IMG_LT4",
          (S.precheck_image_urls({"page_id": "p", "image_urls": ["https://a.com/1.jpg", "https://a.com/2.jpg"]}) or [""])[0] == "IMG_LT4")
    norm = "\n".join(["https://CDN.example.com/kf/A.jpg?w=1", "https://cdn.example.com/kf/A.jpg",
                      "https://www.cdn.example.com/kf/A.jpg/", "https://cdn.example.com/kf/B.jpg"])
    r = S.precheck_image_urls(_img_row(norm))
    check("URL 정규화(대소문자·쿼리·www·끝 슬래시) 후 중복 판정", bool(r) and r[0] == "DUP_IMG_URL", str(r))
    raw = S.raw_image_urls(_img_row(four))
    check("raw_image_urls 원문 개수 유지(중복 제거 전)", len(raw) == 4 and len(S.raw_image_urls(_img_row(same4))) == 4)


def test_markdown_link_urls():
    """2026-12-26 SH-9 (09:08 실측 오탐): 캐비넷 '실물 이미지' 가 마크다운 링크 `[https://…](https://…)` 형식이면
    같은 URL 을 2번 세어 정상 4장을 '8개 중 4개'로 [DUP_IMG_URL] 오탐 탈락시켰다 → 링크를 url 1개로 정규화."""
    base = "https://ae-pic-a1.aliexpress-media.com/kf/S"
    urls = [base + "e388fdae0d804081a05822dcff0f9afaq.jpg_800x800.jpg",
            base + "8ba4dab19982491e8bd2fd5f74463baaT.jpg_800x800.jpg",
            base + "c36fc6faa407463cb1128f3122eea022R.jpg_800x800.jpg",
            base + "a08dc2c608434a0b88f00c5e520ce2f45.jpg_800x800.jpg"]
    md_same = "\n".join(f"[{u}]({u})" for u in urls)
    raw = S.raw_image_urls(_img_row(md_same))
    check("SH-9 마크다운 링크 [url](url) 4줄 → raw 8개 아닌 4개", len(raw) == 4 and raw == urls, str(len(raw)))
    r = S.precheck_image_urls(_img_row(md_same))
    check("SH-9 마크다운 링크 [url](url) 서로 다른 4개 → 통과(None) (09:08 오탐 재현 방지)", r is None, str(r))
    check("SH-9 마크다운 링크 [설명](url) 4줄 → 통과(None)",
          S.precheck_image_urls(_img_row("\n".join(f"[이미지 {i + 1}]({u})" for i, u in enumerate(urls)))) is None)
    check("SH-9 마크다운 이미지 ![설명](url) 4줄 → 통과(None)",
          S.precheck_image_urls(_img_row("\n".join(f"![컷 {i + 1}]({u})" for i, u in enumerate(urls)))) is None)
    mixed = f"[{urls[0]}]({urls[0]})\n{urls[1]}\n[사진 3]({urls[2]})\n{urls[3]}"
    check("SH-9 마크다운 링크 + 평문 URL 섞인 4줄 → 통과(None)",
          S.precheck_image_urls(_img_row(mixed)) is None)
    check("SH-9 닫는 괄호가 잘린 링크 [url](url 4줄 → 통과(None)",
          S.precheck_image_urls(_img_row("\n".join(f"[{u}]({u}" for u in urls))) is None)
    r = S.precheck_image_urls(_img_row("\n".join(f"[{u}]({u})" for u in [urls[0], urls[0], urls[1], urls[2]])))
    check("SH-9 마크다운 링크 4줄 중 같은 주소 1쌍 → DUP_IMG_URL(4개 중 서로 다른 주소 3개)",
          bool(r) and r[0] == "DUP_IMG_URL" and "4개 중" in r[1] and "서로 다른 주소 3개" in r[1], str(r))
    r = S.precheck_image_urls(_img_row("\n".join(f"[{urls[0]}]({urls[0]})" for _ in range(4))))
    check("SH-9 같은 마크다운 링크 4번 복붙 → DUP_IMG_URL(4개 중 서로 다른 주소 1개)",
          bool(r) and r[0] == "DUP_IMG_URL" and "4개 중" in r[1] and "서로 다른 주소 1개" in r[1]
          and "같은 주소 3개 반복" in r[1], str(r))
    r = S.precheck_image_urls(_img_row("\n".join(f"[{u}]({u})" for u in urls[:3])))
    check("SH-9 마크다운 링크 3줄 → IMG_LT4(3장)", bool(r) and r[0] == "IMG_LT4" and "3장" in r[1], str(r))
    check("SH-9 괄호 없는 [url] 4줄 → 통과(None) (기존 동작 유지)",
          S.precheck_image_urls(_img_row("\n".join(f"[{u}]" for u in urls))) is None)


def test_precheck_hashes():
    r = S.precheck_image_hashes(["a" * 64, "a" * 64, "b" * 64, "c" * 64])
    check("해시 1쌍 중복 → DUP_IMG_HASH", bool(r) and r[0] == "DUP_IMG_HASH"
          and r[1].startswith("[DUP_IMG_HASH]") and "같은 파일 1장 반복" in r[1] and "1·2컷" in r[1], str(r))
    r = S.precheck_image_hashes(["d" * 64] * 4)
    check("4장 전부 같은 파일 → DUP_IMG_HASH(3장 반복)", bool(r) and "3장 반복" in r[1], str(r))
    check("서로 다른 해시 4개 → None", S.precheck_image_hashes(["a", "b", "c", "d"]) is None)
    check("해시 없음·빈값 → None", S.precheck_image_hashes(None) is None and S.precheck_image_hashes([]) is None)
    check("대소문자·공백 정규화 후 중복", (S.precheck_image_hashes([" A", "a ", "b"]) or [""])[0] == "DUP_IMG_HASH")


def test_precheck_count():
    r = S.precheck_image_count(["/a.jpg", "/b.jpg"], ["h1", "h2"])
    check("다운로드 성공 2장 → IMG_LT4", bool(r) and r[0] == "IMG_LT4" and r[1].startswith("[IMG_LT4]")
          and "2장" in r[1], str(r))
    check("4장 확보 → None", S.precheck_image_count(["/a", "/b", "/c", "/d"], ["1", "2", "3", "4"]) is None)
    check("해시 없는 구식 모의 결과 → None(기존 경로)", S.precheck_image_count(["/a", "/b"], None) is None
          and S.precheck_image_count(["/a", "/b"], []) is None)
    r2 = S.precheck_image_count(["/a", "/b", "/c", "/d"], ["1", "2", "3"])
    check("경로 4개여도 해시 3개면 3장으로 판정 → IMG_LT4", bool(r2) and r2[0] == "IMG_LT4" and "3장" in r2[1], str(r2))


# ================================================================ 3) 재입고 허용 코드
def test_restockable_codes():
    def rr(status, reason):
        return C.restockable_reject({"status": status, "reject_reason": reason})
    ok_codes = all(rr("탈락", f"[{c}] 아무 사유") for c in S.CODE_ORDER)
    check("코드 접두어 7종 전부 재입고 허용", ok_codes)
    check("C.RESTOCKABLE_REJECT_CODES == CODE_ORDER", tuple(C.RESTOCKABLE_REJECT_CODES) == tuple(S.CODE_ORDER))
    check("모르는 코드·편집·대표 폐기는 재입고 차단",
          rr("탈락", "[XYZ] 아무 사유") is False and rr("탈락", "편집: x") is False and rr("탈락", "대표 폐기") is False)
    check("기존 접두어 규칙 무손상", rr("탈락", "가격 변동 — x") is True and rr("탈락", "유효기간 만료(7일 경과)") is True)
    check("상태=대기 는 코드가 있어도 False", rr("대기", "[DUP_IMG_HASH] x") is False)


# ================================================================ 4) 집계
def test_tally_and_filter():
    rows = [{"page_id": "a", "reject_reason": REAL_0518}, {"page_id": "b", "reject_reason": REAL_0529},
            {"page_id": "c", "reject_reason": "편집: x"},
            {"page_id": "d", "reject_reason": "가격 변동 — 캐비넷 1원 → 판매처 2원"}]
    counts = S.tally_codes(rows)
    check("tally_codes 코드 집계(코드 없는 행 제외)", counts == {"DUP_IMG_HASH": 2, "PRICE_MISMATCH": 1}, str(counts))
    rep = S.repeated_codes(counts)
    check("repeated_codes 2회↑ 만(순서 CODE_ORDER)", rep == {"DUP_IMG_HASH": 2}, str(rep))
    check("signature", S._signature(rep) == "DUP_IMG_HASH:2" and S._signature({}) == "")
    seen = {}

    def fake_query(filter_body=None, sorts=None, **kw):
        seen["filter"] = filter_body
        return rows
    with patch.object(C, "query", side_effect=fake_query):
        got = S.recent_reject_rows(now=NOW)
    want = {"and": [
        {"property": "상태", "select": {"equals": "탈락"}},
        {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": "2026-12-24T20:55:00.000Z"}},
    ]}
    check("recent_reject_rows 필터(상태=탈락 + 24시간 last_edited_time)", seen.get("filter") == want and got == rows,
          str(seen.get("filter"))[:200])


# ================================================================ 5) 경고 구간 내용
def test_render():
    counts = {"DUP_IMG_HASH": 2, "PRICE_MISMATCH": 1}
    rep = {"DUP_IMG_HASH": 2}
    lines = S.render_section_lines(rep, counts, 3, NOW)
    text = "\n".join(lines)
    check("첫 줄 = ## 0. 최근 반복 탈락 자동 경고", lines[0] == "## " + S.SECTION_TITLE_FULL, lines[0])
    check("반복 코드 줄 + 지침 문구", any(ln.startswith("· DUP_IMG_HASH 2회 — ") and "같은 사진 반복 금지" in ln for ln in lines))
    check("1회 코드는 경고 줄 없음", not any("PRICE_MISMATCH" in ln for ln in lines))
    check("핵심 요약 3줄 포함(알리 browser 분업·교차 출처 보충 허용·이미지 4장 중복 금지)",
          "알리 browser 모드 분업" in text and "교차 출처 보충 허용" in text and "이미지 4장 중복 금지" in text)
    check("2026-12-28 핵심 요약 ① — 집 서버 자동 추출 문구 제거 · 뮤즈 실물 이미지 직접 입력",
          "집 서버가 알리 페이지에서 800px 이미지 4장 주소 추출" not in text
          and "'실물 이미지' 칸에 800px 이상 이미지 URL 4개를 직접" in text and "집 서버 자동 추출 없음" in text)
    lines_h = S.render_section_lines(rep, counts, 3, NOW, 2)
    check("실측 스펙 auto_hold 집계 줄(hold_spec>0 일 때만)", any("실측 스펙 자동승인 보류 2건" in ln for ln in lines_h)
          and not any("실측 스펙 자동승인 보류" in ln for ln in lines), str(lines_h[-3:]))
    blocks_h = S.render_section_blocks(rep, counts, 3, NOW, 2)
    check("hold_spec 블록 — 불릿 1개 추가(6불릿·8블록)", len(blocks_h) == 8 and len([b for b in blocks_h if b["type"] == "bulleted_list_item"]) == 6,
          str(len(blocks_h)))
    check("끝 마커", lines[-1] == S.SECTION_END_TEXT and lines[-1].startswith("▲ 자동 경고 끝"))
    lines0 = S.render_section_lines({}, {"PRICE_MISMATCH": 1}, 1, NOW)
    check("반복 없음 문구", any("반복 탈락" in ln and "없음" in ln for ln in lines0) and "DUP_IMG_HASH 2회" not in "\n".join(lines0))
    blocks = S.render_section_blocks(rep, counts, 3, NOW)
    b0 = blocks[0]
    check("블록 0 = heading_2 제목", b0["type"] == "heading_2"
          and b0["heading_2"]["rich_text"][0]["text"]["content"] == S.SECTION_TITLE_FULL)
    last = blocks[-1]
    check("마지막 블록 = 끝 마커 문단", last["type"] == "paragraph"
          and last["paragraph"]["rich_text"][0]["text"]["content"].startswith(S.SECTION_END))
    bullets = [b for b in blocks if b["type"] == "bulleted_list_item"]
    check("불릿 = 시작 안내 + 반복 코드 + 핵심 요약 3 = 5", len(bullets) == 5 and len(blocks) == 7, str(len(blocks)))


# ================================================================ 6) 고정 지침 행(보조)
def _blk(bid, kind, text):
    body = {"rich_text": [{"type": "text", "text": {"content": text}}]}
    return {"id": bid, "type": kind, kind: body}


class FakeNotion:
    """_notion_call 모의 — 블록 children 조회·삭제(DELETE)·구간 삽입(position) 을 흉내 낸다."""

    def __init__(self, children, patch_short=False):
        self.children = list(children)
        self.calls = []
        self.patch_short = patch_short

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and "/children" in path:
            return {"results": list(self.children), "has_more": False}
        if method == "DELETE":
            bid = path.rsplit("/", 1)[-1]
            self.children = [b for b in self.children if b.get("id") != bid]
            return {"id": bid, "archived": True}
        if method == "PATCH" and path.endswith("/children"):
            kids = list(body.get("children") or [])
            new = [dict(b, id=f"new-{i}") for i, b in enumerate(kids)]
            if self.patch_short and new:
                new = new[:-1]
            pos = body.get("position") or {}
            if pos.get("type") == "after_block":
                anchor = pos["after_block"]["id"]
                idx = next((i for i, b in enumerate(self.children) if b.get("id") == anchor), None)
                if idx is None:
                    raise AssertionError("anchor not found")
                self.children[idx + 1:idx + 1] = new
            elif pos.get("type") == "start":
                self.children[0:0] = new
            else:
                self.children.extend(new)
            return {"results": new}
        return {}


def test_guideline_blocks():
    sec_blocks = S.render_section_blocks({"DUP_IMG_HASH": 2}, {"DUP_IMG_HASH": 2}, 2, NOW)
    # A) 구간 없음 → 첫 블록(callout) 뒤 삽입 · DELETE 0
    fake = FakeNotion([_blk("c0", "callout", "이 행은 판매 상품이 아니라 운영 지침 안내 행입니다."),
                       _blk("h1", "heading_2", "한눈에 보기"), _blk("p1", "paragraph", "x")])
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    patch_call = [c for c in fake.calls if c[0] == "PATCH"][0]
    check("A 구간 없음 → callout 뒤 삽입", res["ok"] and res["deleted"] == 0 and res["inserted"] == len(sec_blocks)
          and patch_call[2]["position"] == {"type": "after_block", "after_block": {"id": "c0"}})
    check("A 기존 고정 블록 무손상", [b["id"] for b in fake.children][0] == "c0"
          and any(b.get("id") == "h1" for b in fake.children) and any(b.get("id") == "p1" for b in fake.children)
          and not any(c[0] == "DELETE" for c in fake.calls))
    # B) 기존 구간 → 마커 구간만 삭제 후 같은 자리 삽입
    fake = FakeNotion([_blk("c0", "callout", "안내"), _blk("s", "heading_2", S.SECTION_TITLE_FULL),
                       _blk("b1", "bulleted_list_item", "옛 경고"), _blk("e", "paragraph", S.SECTION_END_TEXT),
                       _blk("h1", "heading_2", "한눈에 보기")])
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    deleted = [c[1].rsplit("/", 1)[-1] for c in fake.calls if c[0] == "DELETE"]
    check("B 기존 구간만 DELETE(3블록)", sorted(deleted) == ["b1", "e", "s"] and res["deleted"] == 3, str(deleted))
    ids = [b["id"] for b in fake.children]
    check("B 새 구간은 callout 뒤·고정 블록 앞", fake.children[0]["id"] == "c0" and ids[-1] == "h1"
          and ids.count("h1") == 1 and "s" not in ids and "b1" not in ids and "e" not in ids)
    check("B 구간 중복 없음(무한 누적 금지)", sum(1 for b in fake.children
          if S._is_section_start(S._block_text(b))) == 1)
    # C) 구간이 맨 앞 → 삭제 후 position start
    fake = FakeNotion([_blk("s", "heading_2", S.SECTION_TITLE_FULL), _blk("b1", "bulleted_list_item", "x"),
                       _blk("e", "paragraph", S.SECTION_END_TEXT), _blk("c0", "callout", "안내")])
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    pc = [c for c in fake.calls if c[0] == "PATCH"][0]
    check("C 구간이 맨 앞 → position start", res["ok"] and pc[2]["position"] == {"type": "start"}
          and fake.children[-1]["id"] == "c0")
    # D) 반쪽 마커(시작만) → 아무것도 안 지움
    fake = FakeNotion([_blk("c0", "callout", "안내"), _blk("s", "heading_2", S.SECTION_TITLE_FULL),
                       _blk("p1", "paragraph", "고정 지침")])
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    check("D 시작 마커만 → marker_mismatch · 무변경", res["ok"] is False and res["reason"] == "marker_mismatch"
          and res["deleted"] == 0 and not any(c[0] in ("DELETE", "PATCH") for c in fake.calls)
          and len(fake.children) == 3)
    # E) 고아 끝 마커 → 무변경
    fake = FakeNotion([_blk("c0", "callout", "안내"), _blk("e", "paragraph", S.SECTION_END_TEXT)])
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    check("E 끝 마커만 → marker_mismatch · 무변경", res["ok"] is False and res["reason"] == "marker_mismatch"
          and not any(c[0] in ("DELETE", "PATCH") for c in fake.calls))
    # F) 삽입 개수 부족 → 실패 보고
    fake = FakeNotion([_blk("c0", "callout", "안내")], patch_short=True)
    with patch.object(M, "_notion_call", fake):
        res = S.update_guideline_section(sec_blocks, page_id="PAGE")
    check("F 삽입 개수 불일치 → ok False", res["ok"] is False and res["reason"] == "insert_count_mismatch")
    # G) find_section_range 단독
    children = [_blk("c0", "callout", "x"), _blk("s", "heading_2", "## " + S.SECTION_TITLE_FULL),
                _blk("e", "paragraph", S.SECTION_END_TEXT), _blk("h", "heading_2", "한눈에 보기")]
    fr = S.find_section_range(children)
    check("G find_section_range found", fr == {"start": 1, "end": 2, "status": "found"}, str(fr))
    check("G find_section_range none", S.find_section_range([_blk("a", "paragraph", "x")])["status"] == "none")


# ================================================================ 7) TASK 지시서 본문(1순위)
def test_splice_and_task_instruction():
    out, st = S.splice_section_text("담당 뮤즈. 지시서\n\n■ 1. 매일 01:00", SAMPLE)
    check("splice 구간 없음 → 맨 위 삽입", st == "ok" and out.startswith("## " + S.SECTION_TITLE_FULL)
          and "담당 뮤즈. 지시서" in out and "■ 1. 매일 01:00" in out)
    out2, st2 = S.splice_section_text(out, SAMPLE.replace("05:55", "06:30"))
    check("splice 기존 구간 교체(중복 없음)", st2 == "ok" and out2.count("## " + S.SECTION_TITLE_FULL) == 1
          and "06:30" in out2 and "05:55" not in out2 and out2.endswith("■ 1. 매일 01:00"))
    check("splice 시작만 → marker_mismatch", S.splice_section_text("## " + S.SECTION_TITLE_FULL + "\n본문", SAMPLE)
          == (None, "marker_mismatch"))
    check("splice 끝만 → marker_mismatch", S.splice_section_text("안내\n" + S.SECTION_END_TEXT + "\n본문", SAMPLE)
          == (None, "marker_mismatch"))
    check("splice 빈 본문", S.splice_section_text("", SAMPLE)[0] == SAMPLE + "\n")

    def _rt_item(text, url=None, bold=False):
        node = {"content": text}
        if url:
            node["link"] = {"url": url}
        return {"type": "text", "text": node,
                "annotations": {"bold": bold, "italic": False, "strikethrough": False,
                                "underline": False, "code": False, "color": "default"},
                "plain_text": text, "href": url}

    class Task236:
        """모의 상태창 표 행 — cells = rich_text 배열의 배열. PATCH 오면 그 cells 로 갈아끼운다."""
        def __init__(self, stale=False):
            self.cells = [[_rt_item("TASK-236")], [_rt_item("상시 루틴")], [_rt_item("진행 중")], [_rt_item("매일")],
                          [_rt_item("담당 뮤즈. 지시서 — "), _rt_item("coupang.com", "https://coupang.com"),
                           _rt_item(" 링크.\n\n■ 1. 매일 01:00 KST — 채우기")],
                          [_rt_item("결과")]]
            self.orig_cells = None
            self.updates = []
            self.patches = []
            self.stale = stale

        def notion_call(self, method, path, body=None):
            if method == "PATCH" and path.startswith("/blocks/ROW236"):
                self.patches.append(body)
                self.updates.append(body)
                self.cells = [list(c) for c in body["table_row"]["cells"]]
                return {"id": "ROW236"}
            cells = self.orig_cells if (self.stale and self.updates) else self.cells
            return {"id": "ROW236", "table_row": {"cells": cells}}

    t = Task236()
    with patch.object(M, "_notion_call", t.notion_call):
        res = S.update_task_instruction("ROW236", SAMPLE, label="TASK-236")
    check("TASK-236 갱신 ok·changed(PATCH 1회)", res["ok"] is True and res["changed"] is True and len(t.updates) == 1
          and t.updates[0]["table_row"]["cells"] is not None)
    c4_rich = t.cells[4]
    c4_plain = S._plain_rich(c4_rich)
    check("TASK-236 본문 맨 위 = ## 0. 최근 반복 탈락 자동 경고", c4_plain.startswith("## " + S.SECTION_TITLE_FULL)
          and "담당 뮤즈." in c4_plain and "■ 1. 매일 01:00 KST" in c4_plain)
    links = [((x.get("text") or {}).get("link") or {}).get("url") for x in c4_rich]
    check("기존 본문 서식 보존 — 하이퍼링크 그대로 남음", "https://coupang.com" in links
          and any((x.get("text") or {}).get("content") == "coupang.com" for x in c4_rich), str(links))
    check("TASK-236 나머지 칸 무손상(평문 그대로)",
          S._plain_rich(t.cells[0]) == "TASK-236" and S._plain_rich(t.cells[1]) == "상시 루틴"
          and S._plain_rich(t.cells[2]) == "진행 중" and S._plain_rich(t.cells[3]) == "매일"
          and S._plain_rich(t.cells[5]) == "결과")
    with patch.object(M, "_notion_call", t.notion_call):
        res2 = S.update_task_instruction("ROW236", SAMPLE, label="TASK-236")
    check("같은 내용이면 changed False(재쓰기 0)", res2["ok"] is True and res2["changed"] is False and len(t.updates) == 1)
    with patch.object(M, "_notion_call", t.notion_call):
        res2b = S.update_task_instruction("ROW236", SAMPLE.replace("05:55", "06:30"), label="TASK-236")
    c4b = S._plain_rich(t.cells[4])
    links_b = [((x.get("text") or {}).get("link") or {}).get("url") for x in t.cells[4]]
    check("두 번째 갱신도 구간 1개·링크 유지(중복 부착 없음)", res2b["ok"] is True and c4b.count("## " + S.SECTION_TITLE_FULL) == 1
          and "06:30" in c4b and "05:55" not in c4b and "https://coupang.com" in links_b,
          c4b[:120])
    t2 = Task236()
    t2.cells[4] = [_rt_item("## " + S.SECTION_TITLE_FULL + "\n끝 없는 반쪽 마커\n본문")]
    with patch.object(M, "_notion_call", t2.notion_call):
        res3 = S.update_task_instruction("ROW236", SAMPLE)
    check("반쪽 마커 → marker_mismatch · PATCH 0", res3["ok"] is False and res3["reason"] == "marker_mismatch"
          and not t2.updates)
    t3 = Task236()
    t3.cells = [[_rt_item("TASK-1")], [_rt_item("제목")], [_rt_item("상태")]]
    with patch.object(M, "_notion_call", t3.notion_call):
        res4 = S.update_task_instruction("ROW1", SAMPLE)
    check("본문 칸 없음 → no_body_cell", res4["ok"] is False and res4["reason"] == "no_body_cell")
    t5 = Task236(stale=True)
    with patch.object(M, "_notion_call", t5.notion_call):
        res5 = S.update_task_instruction("ROW236", SAMPLE)
    check("재확인 실패(쓰기 뒤에도 옛 본문) → verify_failed", res5["ok"] is False and res5["reason"] == "verify_failed"
          and len(t5.updates) == 1)


# ================================================================ 8) 루프
class FakeDB:
    def __init__(self, state=None):
        self.state = state
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "select value from public.lab_settings" in sql:
            return [{"value": self.state}] if self.state is not None else []
        return [{"ok": 1}]


def _loop_patches(rows, g_ok=True, t_ok=True):
    calls = {"g": [], "t": []}

    def g(blocks):
        calls["g"].append(blocks)
        return {"ok": g_ok, "reason": "" if g_ok else "marker_mismatch", "deleted": 2, "inserted": len(blocks), "anchor": "c0"}

    def t(text):
        calls["t"].append(text)
        return {"ok": t_ok, "reason": "" if t_ok else "verify_failed", "changed": True}
    return calls, g, t


def test_run_loop():
    two = [{"page_id": "p1", "reject_reason": REAL_0518}, {"page_id": "p2", "reject_reason": REAL_0529}]
    one = [{"page_id": "p1", "reject_reason": REAL_0518}]
    # a) 반복 없음 → 아무 것도 안 함
    calls, g, t = _loop_patches(one)
    db = FakeDB()
    with patch.object(S, "recent_reject_rows", return_value=one), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=db)
    check("a 반복 없음 → no_repeat · 갱신 0 · DB 0", out["ok"] and out["refreshed"] is False
          and out["reason"] == "no_repeat" and not calls["g"] and not calls["t"] and db.sqls == [])
    # b) 반복 → 두 타겟 갱신 + 상태 저장
    calls, g, t = _loop_patches(two)
    db = FakeDB()
    with patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=db)
    saved = [s for s in db.sqls if "insert into public.lab_settings" in s]
    check("b 반복 → refreshed · 두 타겟 호출", out["ok"] and out["refreshed"] is True
          and out["signature"] == "DUP_IMG_HASH:2" and len(calls["g"]) == 1 and len(calls["t"]) == 1)
    check("b 상태 저장(sourcing.selfheal · signature · last_section_text)",
          len(saved) == 1 and "sourcing.selfheal" in saved[0] and "DUP_IMG_HASH:2" in saved[0]
          and "last_section_text" in saved[0] and "DUP_IMG_HASH 2회" in saved[0])
    check("b 상태 값 — 그대로 다시 읽으면 signature 일치", out["counts"] == {"DUP_IMG_HASH": 2})
    # c) 같은 서명 debounce
    calls, g, t = _loop_patches(two)
    db = FakeDB()
    with patch.object(S, "_load_state", return_value={"signature": "DUP_IMG_HASH:2", "last_ok": True}), \
         patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=db)
    check("c 같은 서명 → unchanged · 갱신 0", out["refreshed"] is False and out["reason"] == "unchanged"
          and not calls["g"] and not calls["t"] and not db.sqls)
    # d) force(매일) — 전날 기록이면 갱신, 오늘 이미 갱신했으면 스킵
    calls, g, t = _loop_patches(two)
    with patch.object(S, "_load_state", return_value={"signature": "DUP_IMG_HASH:2", "last_ok": True,
                                                      "last_refresh_date": "2026-12-25"}), \
         patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB(), force=True)
    check("d 매일(force) 전날 기록 → 갱신", out["refreshed"] is True and len(calls["t"]) == 1)
    calls, g, t = _loop_patches(two)
    with patch.object(S, "_load_state", return_value={"signature": "DUP_IMG_HASH:2", "last_ok": True,
                                                      "last_refresh_date": "2026-12-26"}), \
         patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB(), force=True)
    check("d 매일(force) 오늘 이미 갱신 → unchanged_today", out["refreshed"] is False
          and out["reason"] == "unchanged_today" and not calls["g"])
    calls, g, t = _loop_patches([])
    with patch.object(S, "recent_reject_rows", return_value=[]), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB(), force=True)
    check("d 매일(force) 반복 0이어도 구간 유지 갱신", out["refreshed"] is True
          and "반복" in calls["t"][0] and "없음" in calls["t"][0])
    # e) 방금 기록한 행이 조회에 아직 없으면 +1
    calls, g, t = _loop_patches(one)
    with patch.object(S, "recent_reject_rows", return_value=one), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB(), recorded={"code": "DUP_IMG_HASH", "page_id": "p-new"})
    check("e 방금 기록(조회에 없음) +1 → 반복 성립", out["refreshed"] is True and out["counts"] == {"DUP_IMG_HASH": 2})
    calls, g, t = _loop_patches(one)
    with patch.object(S, "recent_reject_rows", return_value=one), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB(), recorded={"code": "DUP_IMG_HASH", "page_id": "p1"})
    check("e 이미 조회에 있는 행은 다시 세지 않음", out["refreshed"] is False and out["reason"] == "no_repeat")
    # f) 갱신 실패 → ok False · last_ok False 저장
    calls, g, t = _loop_patches(two, g_ok=False)
    db = FakeDB()
    with patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=db)
    check("f 보조 타겟 실패 → ok False · update_failed", out["ok"] is False and out["refreshed"] is False
          and out["reason"].startswith("update_failed") and "guideline" in out["reason"])
    check("f 실패 상태 저장(last_ok false)", any('"last_ok": false' in s for s in db.sqls))
    check("f 보조 실패+1순위 성공 → partial · last_section_text 캐시 보존 · signature 미확정",
          out.get("partial") is True and any('"last_section_text"' in s and "DUP_IMG_HASH 2회" in s for s in db.sqls)
          and not any('"signature"' in s for s in db.sqls))
    calls, g, t = _loop_patches(two, t_ok=False)
    with patch.object(S, "recent_reject_rows", return_value=two), \
         patch.object(S, "update_guideline_section", g), patch.object(S, "update_task236_section", t):
        out = S.run_loop(now=NOW, db=FakeDB())
    check("f 1순위(TASK-236) 실패도 ok False", out["ok"] is False and "task236" in out["reason"])
    # g) 조회 예외
    with patch.object(S, "recent_reject_rows", side_effect=RuntimeError("notion down")):
        out = S.run_loop(now=NOW, db=FakeDB())
    check("g 조회 예외 → query_error(예외 없음)", out["ok"] is False and out["reason"] == "query_error")
    # h) 진입점은 예외를 밖으로 내보내지 않는다
    with patch.object(S, "recent_reject_rows", side_effect=RuntimeError("boom")):
        a = S.run_after_reject("DUP_IMG_HASH", "p1")
        d = S.run_daily()
    check("h run_after_reject·run_daily 예외 삼킴", a["ok"] is False and a["reason"] == "query_error"
          and d["ok"] is False and d["reason"] == "query_error")


def test_auto_hold_tally():
    class HDB:
        def q(self, sql):
            return [{"n": 2}] if "auto_hold" in sql else []

    class BadH:
        def q(self, sql):
            raise RuntimeError("db down")

    check("실측 스펙 auto_hold 집계 → n", S.count_spec_auto_hold(HDB()) == 2)
    check("auto_hold 집계 실패 → 0 (예외 없음)", S.count_spec_auto_hold(BadH()) == 0)
    check("IMG_URL_EMPTY 가 CODE_ORDER·CODE_GUIDE·재입고 목록에 있음",
          "IMG_URL_EMPTY" in S.CODE_ORDER and "IMG_URL_EMPTY" in S.CODE_GUIDE
          and "IMG_URL_EMPTY" in C.RESTOCKABLE_REJECT_CODES)


def test_prefix_and_state():
    db = FakeDB(state={"last_section_text": SAMPLE})
    check("task_alert_prefix 상태 캐시 반환", S.task_alert_prefix(db) == SAMPLE)
    check("task_alert_prefix 캐시 없음 → ''", S.task_alert_prefix(FakeDB()) == "")

    class BadDB:
        def q(self, sql):
            raise RuntimeError("db down")
    check("task_alert_prefix DB 오류 → ''", S.task_alert_prefix(BadDB()) == "")


# ================================================================ 9) 배선
def _checkout_row(pid, images_raw, image_urls):
    return {"page_id": pid, "channel": "comma", "channel_label": "국내(쉼표의자리)", "title": f"상품 {pid}",
            "summary": "설명", "demand": "근거", "link": "https://www.coupang.com/vp/products/" + pid, "price": 10000,
            "cost": 6000, "margin_rate": 40.0, "shipping_raw": "배송비 3,000원 · 배송기간 2~3일 · 원산지 중국",
            "detail_raw": "핵심 스펙\n- 스펙1", "images_raw": images_raw, "image_urls": image_urls,
            "hook": "훅", "valid_until": "2026-12-31"}


def test_checkout_guard_flow():
    tmp = tempfile.mkdtemp()
    f_ok = [os.path.join(tmp, f"ok-{i}.jpg") for i in range(4)]
    for p in f_ok:
        Path(p).write_bytes(b"x")
    f_dup = [os.path.join(tmp, f"dup-{i}.jpg") for i in range(4)]
    for p in f_dup:
        Path(p).write_bytes(b"y")

    four = "\n".join(f"https://cdn.example.com/kf/P{i}.jpg" for i in range(4))
    cands = [_checkout_row("p1", "\n".join(f"https://cdn.example.com/kf/A{i}.jpg" for i in range(3)),
                           [f"https://cdn.example.com/kf/A{i}.jpg" for i in range(3)]),
             _checkout_row("p2", four, [f"https://cdn.example.com/kf/P{i}.jpg" for i in range(4)]),
             _checkout_row("p3", four, [f"https://cdn.example.com/kf/P{i}.jpg" for i in range(4)])]

    def _pick(channel, today=None, dups=None, exclude_ids=None):
        ex = exclude_ids or set()
        for r in cands:
            if r["page_id"] not in ex:
                return r
        return None

    def dl(row, limit=4, fetch=None):
        if row["page_id"] == "p2":
            return {"ok": True, "paths": list(f_dup), "rel": [], "failed": [], "network_failed": [],
                    "transient": False, "reason": "", "hashes": ["h1", "h1", "h2", "h3"]}
        return {"ok": True, "paths": list(f_ok), "rel": [], "failed": [], "network_failed": [],
                "transient": False, "reason": "", "hashes": ["a", "b", "c", "d"]}

    rejected, notified = [], []
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", _pick), \
         patch.object(C, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(C, "download_images", dl), \
         patch.object(C, "mark_rejected", lambda pid, reason="": rejected.append((pid, reason))), \
         patch.object(C, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: notified.append(rej)):
        res = C.checkout("comma", "2026-12-26")
    check("checkout: URL 3개 후보 p1 → [IMG_LT4] 탈락", len(rejected) >= 1 and rejected[0][0] == "p1"
          and rejected[0][1].startswith("[IMG_LT4]"), str(rejected[:1]))
    check("checkout: SHA-256 중복 후보 p2 → [DUP_IMG_HASH] 탈락", len(rejected) >= 2 and rejected[1][0] == "p2"
          and rejected[1][1].startswith("[DUP_IMG_HASH]"), str(rejected[1:2]))
    check("checkout: 중복 사진 저장 파일 정리(os.remove)", all(not os.path.exists(p) for p in f_dup))
    check("checkout: 정상 후보 p3 출고", res.get("ok") is True and res["row"]["page_id"] == "p3"
          and res["fields"]["cabinet_page_id"] == "p3")
    check("checkout: 정상 후보 사진은 남음", all(os.path.exists(p) for p in f_ok))
    check("checkout: rejected 목록에 코드 사유 2건", len(res.get("rejected") or []) == 2)


def test_checkout_count_guard_flow():
    """URL 4개여도 다운로드 성공분이 3장이면 — 영구 부족은 [IMG_LT4] 탈락 · 일시 오류 컷은 '대기' 유지 보류."""
    tmp = tempfile.mkdtemp()
    f3 = [os.path.join(tmp, f"s-{i}.jpg") for i in range(3)]
    for p in f3:
        Path(p).write_bytes(b"s")
    f4 = [os.path.join(tmp, f"t-{i}.jpg") for i in range(4)]
    for p in f4:
        Path(p).write_bytes(b"t")
    four = "\n".join(f"https://cdn.example.com/kf/S{i}.jpg" for i in range(4))
    cands = [_checkout_row("s1", four, [f"https://cdn.example.com/kf/S{i}.jpg" for i in range(4)]),
             _checkout_row("s2", four, [f"https://cdn.example.com/kf/S{i}.jpg" for i in range(4)]),
             _checkout_row("s3", four, [f"https://cdn.example.com/kf/S{i}.jpg" for i in range(4)])]

    def _pick(channel, today=None, dups=None, exclude_ids=None):
        ex = exclude_ids or set()
        for r in cands:
            if r["page_id"] not in ex:
                return r
        return None

    def dl(row, limit=4, fetch=None):
        if row["page_id"] == "s1":   # 3장만 받음 — 영구 부족
            return {"ok": True, "paths": list(f3), "rel": [], "failed": [], "network_failed": [],
                    "transient": False, "reason": "", "hashes": ["h1", "h2", "h3"]}
        if row["page_id"] == "s2":   # 3장 받음 + 1장 일시 오류 → 보류(대기 유지)
            return {"ok": True, "paths": [os.path.join(tmp, f"u-{i}.jpg") for i in range(3)], "rel": [],
                    "failed": [], "network_failed": [], "transient": False, "reason": "",
                    "hashes": ["h1", "h2", "h3"], "transient_failed": ["https://cdn.example.com/kf/S3.jpg"]}
        return {"ok": True, "paths": list(f4), "rel": [], "failed": [], "network_failed": [],
                "transient": False, "reason": "", "hashes": ["a", "b", "c", "d"]}
    for p in [os.path.join(tmp, f"u-{i}.jpg") for i in range(3)]:
        Path(p).write_bytes(b"u")

    rejected, deferred = [], []
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", _pick), \
         patch.object(C, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(C, "download_images", dl), \
         patch.object(C, "mark_rejected", lambda pid, reason="": rejected.append((pid, reason))), \
         patch.object(C, "_notify_restock", lambda ch, rej=None, dfr=None, td=None: deferred.extend(dfr or [])):
        res = C.checkout("comma", "2026-12-26")
    check("다운로드 3장(영구) → [IMG_LT4] 탈락 + 부분 사진 정리", len(rejected) == 1 and rejected[0][0] == "s1"
          and rejected[0][1].startswith("[IMG_LT4]") and all(not os.path.exists(p) for p in f3), str(rejected))
    check("다운로드 3장 + 일시 오류 컷 → 탈락 아님 · 보류(deferred stage images)", len(deferred) == 1
          and deferred[0]["page_id"] == "s2" and deferred[0]["stage"] == "images"
          and "일시 오류" in deferred[0]["reason"], str(deferred[:1]))
    check("정상 4장 후보 s3 출고", res.get("ok") is True and res["row"]["page_id"] == "s3")


def test_checkout_remove_failure():
    """SHA-256 중복 탈락 때 사진 파일 정리가 실패(잠금·권한)해도 탈락은 계속되고 WARN 한 줄이 남는다."""
    import contextlib
    import io
    tmp = tempfile.mkdtemp()
    f_dup = [os.path.join(tmp, f"keep-{i}.jpg") for i in range(4)]
    for p in f_dup:
        Path(p).write_bytes(b"z")
    four = "\n".join(f"https://cdn.example.com/kf/Q{i}.jpg" for i in range(4))
    row = _checkout_row("q1", four, [f"https://cdn.example.com/kf/Q{i}.jpg" for i in range(4)])

    def _pick(channel, today=None, dups=None, exclude_ids=None):
        return row if not exclude_ids else None

    def dl(r, limit=4, fetch=None):
        return {"ok": True, "paths": list(f_dup), "rel": [], "failed": [], "network_failed": [],
                "transient": False, "reason": "", "hashes": ["h1", "h1", "h2", "h3"]}

    rejected = []
    buf = io.StringIO()
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", _pick), \
         patch.object(C, "recheck_price_stock", lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": row["price"]}), \
         patch.object(C, "download_images", dl), \
         patch.object(C, "mark_rejected", lambda pid, reason="": rejected.append((pid, reason))), \
         patch.object(C, "_notify_restock", lambda *a, **k: None), \
         patch("os.remove", side_effect=OSError("locked")):
        with contextlib.redirect_stdout(buf):
            res = C.checkout("comma", "2026-12-26")
    warn = [ln for ln in buf.getvalue().splitlines() if "WARN: 중복 사진 파일 정리 실패" in ln]
    check("파일 정리 실패 → WARN 4줄 · 탈락 기록은 계속", len(warn) == 4 and len(rejected) == 1
          and rejected[0][1].startswith("[DUP_IMG_HASH]") and res.get("ok") is False, str(warn[:1]))


def test_mark_rejected_wiring():
    calls, ra = [], []

    def fake_notion(method, path, body=None):
        calls.append((method, path, body))
        return {"ok": True}
    with patch.object(C, "notion_call", fake_notion), \
         patch.object(S, "run_after_reject", side_effect=lambda **kw: ra.append(kw)):
        C.mark_rejected("pid1", "가격 변동 — 캐비넷 1,000원 → 판매처 1,200원")
        C.mark_rejected("pid2", "테스트 사유")
    r1 = calls[0][2]["properties"]["탈락 사유"]["rich_text"][0]["text"]["content"]
    r2 = calls[1][2]["properties"]["탈락 사유"]["rich_text"][0]["text"]["content"]
    check("mark_rejected: 표준 코드 접두어 부착", r1.startswith("[PRICE_MISMATCH] 가격 변동"), r1[:60])
    check("mark_rejected: 코드 있으면 run_after_reject 호출", ra == [{"code": "PRICE_MISMATCH", "page_id": "pid1"}], str(ra))
    check("mark_rejected: 코드 없는 사유는 원문 그대로·트리거 0", r2 == "테스트 사유")
    with patch.object(C, "notion_call", fake_notion), \
         patch.object(S, "run_after_reject", side_effect=RuntimeError("boom")):
        resp = C.mark_rejected("pid3", "옵션 혼입: x")
    check("mark_rejected: 자가개선 예외가 탈락 기록을 막지 않음", resp == {"ok": True})
    src = inspect.getsource(C.mark_rejected)
    check("mark_rejected 소스: _tag_reject_code · run_after_reject", "_tag_reject_code(reason)" in src
          and "run_after_reject(code=code, page_id=page_id)" in src)
    src_co = inspect.getsource(C.checkout)
    check("checkout 소스: URL·해시 선검증 가드 배선", "_image_url_guard(row)" in src_co
          and "_image_hash_guard(img_result)" in src_co and "os.remove(_saved)" in src_co)
    check("mw_cabinet 위임 헬퍼 — 분류·태그", C._reject_code("[DUP_IMG_HASH] x") == "DUP_IMG_HASH"
          and C._tag_reject_code("가격 변동 — x").startswith("[PRICE_MISMATCH]")
          and C._image_url_guard({"page_id": "p"}) is None)


def test_handle_cabinet_check_wiring():
    class FakeDB2:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    sweep = {"ok": True, "date": "2026-12-26", "expired": [], "expired_count": 0, "errors": [], "queried": 1}
    stock = {"date": "2026-12-26", "channels": {"comma": {"usable": 1, "ready": 1, "duplicate": 0, "no_date": 0, "queried": 1},
                                                  "commafinds": {"usable": 1, "ready": 1, "duplicate": 0, "no_date": 0, "queried": 1}}}
    ctx = {"db": FakeDB2(), "slot_key": "cabinet-check-0930", "run_date": "2026-12-26", "now": NOW}
    seen = []

    def fake_daily(db=None, now=None):
        seen.append(db)
        return {"ok": True, "refreshed": True, "reason": "refreshed", "signature": "DUP_IMG_HASH:2",
                "counts": {"DUP_IMG_HASH": 2}}
    with patch.object(C, "cabinet_mode", return_value=True), patch.object(C, "expire_stale", return_value=sweep), \
         patch.object(C, "stock_counts", return_value=stock), patch.object(H, "insert_reply"), \
         patch.object(S, "run_daily", side_effect=fake_daily):
        out = H.handle_cabinet_check(ctx)
    ev = out.get("evidence") or {}
    sh = ev.get("selfheal") or {}
    check("cabinet-check → run_daily 1회 호출", len(seen) == 1 and seen[0] is ctx["db"])
    check("cabinet-check evidence.selfheal 기록", sh.get("refreshed") is True and sh.get("signature") == "DUP_IMG_HASH:2"
          and sh.get("counts") == {"DUP_IMG_HASH": 2} and out.get("status") == "done", str(sh))
    with patch.object(C, "cabinet_mode", return_value=True), patch.object(C, "expire_stale", return_value=sweep), \
         patch.object(C, "stock_counts", return_value=stock), patch.object(H, "insert_reply"), \
         patch.object(S, "run_daily", side_effect=RuntimeError("boom")):
        out2 = H.handle_cabinet_check(ctx)
    check("cabinet-check: 자가개선 예외에도 done 유지", out2.get("status") == "done"
          and (out2.get("evidence") or {}).get("selfheal", {}).get("reason") == "error")
    check("handle_cabinet_check 소스: run_daily 배선", "run_daily(db=db, now=now)" in inspect.getsource(H.handle_cabinet_check))


def test_register_new_prefix():
    class FakeDB2:
        def q(self, sql):
            return []
    cand = {"key": "restock:t1", "kind": "restock", "title": "[뮤즈 캐비넷 재입고] 국내", "deadline": "즉시",
            "instruction": "본문입니다. moa-trigger:restock:t1"}
    cap = {}

    def fake_append(cells):
        cap["cells"] = list(cells)
        return "blk-1"
    result = {"new": [], "sent": [], "actions": []}
    with patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "notion_append_row", side_effect=fake_append), \
         patch.object(S, "task_alert_prefix", return_value=SAMPLE):
        M._register_new(FakeDB2(), cand, NOW, False, [], {}, result)
    c = cap.get("cells") or []
    check("새 restock TASK 본문 맨 위에 경고 구간 접두어", len(c) == 6 and c[4].startswith("## " + S.SECTION_TITLE_FULL)
          and c[4].endswith("본문입니다. moa-trigger:restock:t1"), str(c)[:120])
    cand2 = dict(cand, key="review:r1", kind="review", instruction="검토 본문")
    cap2 = {}

    def fake_append2(cells):
        cap2["cells"] = list(cells)
        return "blk-2"
    with patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "notion_append_row", side_effect=fake_append2), \
         patch.object(S, "task_alert_prefix", return_value=SAMPLE):
        M._register_new(FakeDB2(), cand2, NOW, False, [], {}, {"new": [], "sent": [], "actions": []})
    check("소싱 외 kind(review)는 접두어 없음", (cap2.get("cells") or [""])[4] == "검토 본문")
    cap3 = {}

    def fake_append3(cells):
        cap3["cells"] = list(cells)
        return "blk-3"
    with patch.object(M, "notion_list_rows", return_value=[]), \
         patch.object(M, "notion_append_row", side_effect=fake_append3), \
         patch.object(S, "task_alert_prefix", return_value=""):
        M._register_new(FakeDB2(), cand, NOW, False, [], {}, {"new": [], "sent": [], "actions": []})
    check("캐시 없음(접두어 '') → 본문 그대로", (cap3.get("cells") or [""])[4] == "본문입니다. moa-trigger:restock:t1")
    src = inspect.getsource(M._register_new)
    check("_register_new 소스: restock·sourcing 접두어 배선", "task_alert_prefix(db)" in src
          and '"restock", "sourcing"' in src)


def test_cli():
    import contextlib
    import io
    buf = io.StringIO()
    with patch.object(S, "task_alert_prefix", return_value=SAMPLE), contextlib.redirect_stdout(buf):
        rc = S._cli([])
    check("CLI 기본(--prefix) → 캐시 구간 출력", rc == 0 and buf.getvalue().strip() == SAMPLE)
    buf2 = io.StringIO()
    rows = [{"page_id": "p1", "reject_reason": REAL_0518}, {"page_id": "p2", "reject_reason": REAL_0529}]
    with patch.object(S, "recent_reject_rows", return_value=rows), contextlib.redirect_stdout(buf2):
        rc2 = S._cli(["--render"])
    check("CLI --render → 실 집계 렌더(읽기 전용)", rc2 == 0 and ("## " + S.SECTION_TITLE_FULL) in buf2.getvalue()
          and "DUP_IMG_HASH 2회" in buf2.getvalue())
    seen = {}
    with patch.object(S, "run_loop", side_effect=lambda **kw: seen.update(kw) or {"ok": True}), \
         contextlib.redirect_stdout(io.StringIO()):
        rc3 = S._cli(["--run"])
    check("CLI --run → force 갱신 1회", rc3 == 0 and seen.get("force") is True)


def main():
    global total
    tests = [test_classify_and_tag, test_precheck_urls, test_markdown_link_urls, test_precheck_hashes, test_precheck_count,
             test_restockable_codes, test_tally_and_filter, test_render, test_auto_hold_tally, test_guideline_blocks,
             test_splice_and_task_instruction, test_run_loop, test_prefix_and_state, test_cli,
             test_checkout_guard_flow, test_checkout_count_guard_flow, test_checkout_remove_failure,
             test_mark_rejected_wiring,
             test_handle_cabinet_check_wiring, test_register_new_prefix]
    for fn in tests:
        try:
            fn()
        except Exception as error:  # noqa: BLE001
            import traceback
            fails.append(f"{fn.__name__} 예외 — {type(error).__name__}: {error}")
            total += 1
            traceback.print_exc()
    print(f"passed {passed}/{total}")
    if fails:
        print("FAIL (%d건 / %d)" % (len(fails), total))
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")


if __name__ == "__main__":
    main()
