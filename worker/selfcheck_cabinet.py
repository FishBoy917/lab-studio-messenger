# -*- coding: utf-8 -*-
"""selfcheck_cabinet.py — 뮤즈 캐비넷(mw_cabinet.py) 자체 점검 스크립트.

통과 → SELFCHECK OK 12/12 · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import json
import re
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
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

# 2026-12-24 CF: 이 파일의 기존 단언은 사입(resale) 기준 전제다 — 서버 env COMMERCE_MODE=affiliate 와 무관하게 고정한다(제휴 검증은 selfcheck_commerce_mode.py).
os.environ["COMMERCE_MODE"] = "resale"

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

def test_ready_filter_query():
    """1. ready_filter/query_ready가 보낸 query body에 상태 대기, 구분 라벨, 유효기간 on_or_after 오늘 포함"""
    today = "2026-12-22"
    mock_notion_call = []
        
    def fake_notion(m, p, b=None):
        mock_notion_call.append((m, p, b))
        return {"results": [], "has_more": False}
    with patch.object(C, 'notion_call', side_effect=fake_notion):
        C.query_ready("comma", today)
    
    ok = len(mock_notion_call) == 1 and mock_notion_call[0][0] == "POST"
    ok = ok and mock_notion_call[0][1].endswith("/query")
    body = mock_notion_call[0][2]
    
    filter_ok = body.get("filter") == {
        "and": [
            {"property": "상태", "select": {"equals": "대기"}},
            {"property": "구분", "select": {"equals": "국내(쉼표의자리)"}},
            {"property": "유효기간", "date": {"on_or_after": today}}
        ]
    }
    sorts_ok = body.get("sorts") == [{"property": "유효기간", "direction": "ascending"}]
    
    check("ready_filter/query_ready", ok and filter_ok and sorts_ok, 
          f"filter={body.get('filter')} sorts={body.get('sorts')}")

def test_parse_page():
    """2. Notion API 응답 형태의 가짜 page로 15속성 파싱"""
    page = {
        "id": "pid12345-0000-0000-0000-000000000000",
        "url": "https://notion.so/pid12345",
        "created_time": "2026-12-22T10:00:00Z",
        "last_edited_time": "2026-12-22T11:00:00Z",
        "properties": {
            "상품명": {"title": [{"text": {"content": "테스트 상품"}}]},
            "구분": {"select": {"name": "국내(쉼표의자리)"}},
            "한 줄 설명": {"rich_text": [{"text": {"content": "테스트 설명"}}]},
            "수요 근거": {"rich_text": [{"text": {"content": "테스트 수요"}}]},
            "판매처 주소": {"url": "https://example.com/product"},
            "판매가(원)": {"number": 10000},
            "원가(원·배송포함)": {"number": 5000},
            "마진율(%)": {"number": 50.0},
            "배송·원산지": {"rich_text": [{"text": {"content": "배송비 3,000원 · 배송기간 2~3일 · 원산지 중국"}}]},
            "상세 정보": {"rich_text": [{"text": {"content": "핵심 스펙\n- 스펙1\n- 스펙2"}}]},
            "실물 이미지": {"rich_text": [
                {"text": {"content": "https://example.com/a.jpg", "link": {"url": "https://example.com/a.jpg"}}},
                {"plain_text": "https://example.com/b.jpg", "href": "https://example.com/b.jpg"}
            ]},
            "영상 훅": {"rich_text": [{"text": {"content": "테스트 훅"}}]},
            "유효기간": {"date": {"start": "2026-12-31"}},
            "상태": {"select": {"name": "대기"}},
            "탈락 사유": {"rich_text": [{"text": {"content": "테스트 사유"}}]}
        }
    }
    
    parsed = C.parse_page(page)
    keys_ok = set(parsed.keys()) == {
        'page_id', 'url', 'created_time', 'last_edited_time', 'title', 'channel', 
        'channel_label', 'summary', 'demand', 'link', 'price', 'cost', 'margin_rate',
        'shipping_raw', 'detail_raw', 'images_raw', 'image_urls', 'hook', 'valid_until',
        'status', 'reject_reason'
    }
    values_ok = (
        parsed["title"] == "테스트 상품" and
        parsed["channel"] == "comma" and
        parsed["channel_label"] == "국내(쉼표의자리)" and
        parsed["image_urls"] == ["https://example.com/a.jpg", "https://example.com/b.jpg"]
    )
    
    check("parse_page 15속성", keys_ok and values_ok, 
          f"keys={sorted(parsed.keys())} image_urls={parsed['image_urls']}")

def test_valid_until_filter():
    """3. valid_until < 오늘 제외, == 오늘 포함, > 오늘 포함"""
    today = "2026-12-22"
        
    def _p(pid, date):
        return {"id": pid, "properties": {
            "상품명": {"title": [{"text": {"content": pid}}]},
            "구분": {"select": {"name": "국내(쉼표의자리)"}},
            "상태": {"select": {"name": "대기"}},
            "유효기간": {"date": {"start": date}}}}
    mock_pages = [_p("p-past", "2026-12-21"), _p("p-today", "2026-12-22"), _p("p-future", "2026-12-23")]
    
    with patch.object(C, 'notion_call', return_value={"results": mock_pages}):
        rows = C.query_ready("comma", today)
    
    check("valid_until 필터", 
          len(rows) == 2 and 
          all(r["valid_until"] >= today for r in rows),
          f"count={len(rows)} dates={[r['valid_until'] for r in rows]}")

def test_recent_duplicates():
    """4. 30일 중복 검사: 최근 30일 내 사용완료/탈락 행과 상품명·주소 일치 제외"""
    today = "2026-12-22"
        
    mock_pages = [
        {"id": "used1", "created_time": "2026-11-23T00:00:00Z",
         "properties": {
             "상품명": {"title": [{"text": {"content": "중복 상품"}}]},
             "구분": {"select": {"name": "국내(쉼표의자리)"}},
             "판매처 주소": {"url": "https://example.com/dupe"},
             "상태": {"select": {"name": "사용완료"}}}},
        {"id": "rejected1", "created_time": "2026-11-21T00:00:00Z",
         "properties": {
             "상품명": {"title": [{"text": {"content": "중복 상품2"}}]},
             "구분": {"select": {"name": "국내(쉼표의자리)"}},
             "판매처 주소": {"url": "https://example.com/dupe2"},
             "상태": {"select": {"name": "탈락"}}}}
    ]
        
    def fake_notion(m, p, b=None):
        flt = json.dumps((b or {}).get("filter") or {}, ensure_ascii=False)
        mo = re.search(r'"on_or_after"\s*:\s*"([0-9-]{10})"', flt)
        onset = mo.group(1) if mo else ""
        return {"results": [pg for pg in mock_pages
                          if not onset or str(pg.get("created_time") or "")[:10] >= onset],
                "has_more": False}
    with patch.object(C, 'notion_call', side_effect=fake_notion):
        title_keys, link_keys = C.recent_duplicates(today)
    
    new_row = {
        "title": "중복 상품", 
        "link": "https://other.com/diff",
        "valid_until": "2026-12-31"
    }
    new_row2 = {
        "title": "다른 상품", 
        "link": "https://example.com/dupe",
        "valid_until": "2026-12-31"
    }
    
    dup1 = C.is_duplicate(new_row, (title_keys, link_keys))
    dup2 = C.is_duplicate(new_row2, (title_keys, link_keys))
    no_dup = not C.is_duplicate({"title": "새 상품", "link": "https://new.com"}, (title_keys, link_keys))
    
    check("recent_duplicates", 
          "중복상품" in title_keys and 
          "example.com/dupe" in link_keys and
          "중복상품2" not in title_keys and
          "example.com/dupe2" not in link_keys and
          dup1 and dup2 and no_dup,
          f"title_keys={title_keys} link_keys={link_keys}")


def test_recent_duplicates_restockable_reject():
    """4b. 30일 중복 — 재입고 가능한 탈락(접두어 9종)은 제외 · 사용완료와 영상 제작/검수/폐기 탈락·사유 없음은 차단 유지"""
    today = "2026-12-25"
    recent = "2026-12-24T10:00:00Z"

    def _row(pid, title, link, status, reason=""):
        return {"id": pid, "created_time": recent,
                "properties": {
                    "상품명": {"title": [{"text": {"content": title}}]},
                    "구분": {"select": {"name": "직구(쉼표 직구템)"}},
                    "판매처 주소": {"url": link},
                    "상태": {"select": {"name": status}},
                    "탈락 사유": {"rich_text": [{"text": {"content": reason}}]}}}

    restock_rows = [
        ("가격 변동 상품", "가격 변동 — 캐비넷 15,192원 → 판매처 17,163원 (2026-12-23T13:31)"),
        ("품절 상품", "품절 — 판매처 페이지에서 품절 확인 (2026-12-24T10:00 재확인)"),
        ("이미지 불량 상품", "이미지 주소 접속 불가 — 2장 모두 실패 (thumbnail.coupangcdn.com: 주소 형식 오류)"),
        ("만료 상품", "유효기간 만료(7일 경과)"),
        ("옵션 혼입 상품", "옵션 혼입: 장면 2(36L)·장면 4(110L) 타 용량 사진 혼입 — 72L 전용 4장 재입고 필요"),
    ]
    block_rows = [
        ("편집 반려 상품", "탈락", "편집: 1컷 잘림 (루다 1fps 눈 검수 반려)"),
        ("상품 문제 상품", "탈락", "상품 문제: 기타(상품) / 편집: 화면 잘림·구도"),
        ("사유 없음 상품", "탈락", ""),
        ("포맷 반려 상품", "탈락", "포맷 확인 실측 반려(2026-12-24 09:05): ② 2번째 이미지 Dual Slots(2슬롯) 타 옵션 혼입"),
        ("반복 차단 상품", "탈락", "반복 편집 차단 — 제작회의(대본·훅·사진) 차단"),
        ("규격 반려 상품", "탈락", "루다 1차 규격 검수 반려(2026-12-24 10:08): ① 빨간 □ 소재 표기 혼재"),
        ("대표 폐기 상품", "탈락", "대표 폐기"),
        ("사용완료 상품", "사용완료", ""),
    ]
    mock_pages = []
    for i, (t, r) in enumerate(restock_rows):
        mock_pages.append(_row(f"p-ok{i}", t, f"https://ko.aliexpress.com/item/10050000000000{i:02d}.html", "탈락", r))
    for i, (t, st, r) in enumerate(block_rows):
        mock_pages.append(_row(f"p-bl{i}", t, f"https://ko.aliexpress.com/item/10050000000001{i:02d}.html", st, r))

    def fake_notion(m, p, b=None):
        flt = json.dumps((b or {}).get("filter") or {}, ensure_ascii=False)
        mo = re.search(r'"on_or_after"\s*:\s*"([0-9-]{10})"', flt)
        onset = mo.group(1) if mo else ""
        return {"results": [pg for pg in mock_pages
                            if not onset or str(pg.get("created_time") or "")[:10] >= onset],
                "has_more": False}

    with patch.object(C, 'notion_call', side_effect=fake_notion):
        title_keys, link_keys = C.recent_duplicates(today)

    def _dup(title, link):
        return C.is_duplicate({"title": title, "link": link}, (title_keys, link_keys))

    restock_ok = all(
        (C.title_key(t) not in title_keys) and (C.link_key("https://" + l) not in link_keys) and not _dup(t, l)
        for t, l in [(t, f"ko.aliexpress.com/item/10050000000000{i:02d}.html") for i, (t, _r) in enumerate(restock_rows)])
    block_ok = all(
        (C.title_key(t) in title_keys) and (C.link_key("https://" + l) in link_keys) and _dup(t, l)
        for t, l in [(t, f"ko.aliexpress.com/item/10050000000001{i:02d}.html") for i, (t, _st, _r) in enumerate(block_rows)])
    prefixes = [
        "유효기간 만료(7일 경과)", "가격 변동 — x", "품절 — x", "마진율 25% 미만 — x",
        "이미지 주소 접속 불가 — x", "이미지 부족 — 1장 확보(최소 2장)", "제휴 이미지 4장 기준 미달: x",
        "실물 이미지 2개 모두 접속 불가", "옵션 혼입: x",
        "수익화 링크 아님 — 국내(쉼표의자리)는 쿠팡 구매 링크만 허용(현재 brand.naver.com)",
        "수익화 링크 없음 — 국내(쉼표의자리)는 쿠팡 구매 링크만 허용",
    ]
    unit_ok = (
        len(C.RESTOCKABLE_REJECT_PREFIXES) == 11   # 2026-12-25 SHP: 수익화 링크 아님·없음 2종 추가(9→11)
        and all(C.restockable_reject({"status": "탈락", "reject_reason": p}) is True for p in prefixes)
        and all(C.restockable_reject({"status": "탈락", "reject_reason": r}) is False for r in [
            "편집: 1컷 잘림", "상품 문제: 기타(상품) / 편집: 화면 잘림·구도", "반복 편집 차단 — 제작회의 차단",
            "포맷 확인 실측 반려(2026-12-24 09:05): ② 2번째 이미지 Dual Slots(2슬롯) 타 옵션 혼입",
            "루다 1차 규격 검수 반려(2026-12-24 10:08): ① 빨간 □ 소재", "대표 폐기", "",
            "2026-12-24 대표님 지시: 사입→제휴 기준 전환"])
        and C.restockable_reject({"status": "사용완료", "reject_reason": "가격 변동 — x"}) is False
        and C.restockable_reject({"status": "대기", "reject_reason": "가격 변동 — x"}) is False
    )
    check("recent_duplicates 재입고 가능 탈락 제외(접두어 9종)", restock_ok,
          f"title_keys={sorted(title_keys)} link_keys={sorted(link_keys)}")
    check("recent_duplicates 사용완료·제작/검수/폐기 탈락 차단 유지", block_ok,
          f"title_keys={sorted(title_keys)} link_keys={sorted(link_keys)}")
    check("restockable_reject 단위(접두어 9종 + 차단 사유 전수)", unit_ok, f"unit_ok={unit_ok}")


def test_mark_used():
    """5. mark_used PATCH 경로/body 확인"""
    calls = []
    def fn(m, p, b=None):
        calls.append((m, p, b))
        return {"results": [], "has_more": False}
    with patch.object(C, 'notion_call', side_effect=fn):
        C.mark_used("pid12345")
    check("mark_used",
          len(calls) == 1 and calls[0][0] == "PATCH"
          and calls[0][1] == "/v1/pages/pid12345"
          and calls[0][2] == {"properties": {"상태": {"select": {"name": "사용완료"}}}},
          f"calls={calls}")

def test_mark_rejected():
    """6. mark_rejected PATCH body 상태 탈락 + 사유"""
    calls = []
    def fn(m, p, b=None):
        calls.append((m, p, b))
        return {"results": [], "has_more": False}
    with patch.object(C, 'notion_call', side_effect=fn):
        C.mark_rejected("pid12345", "테스트 사유")
        C.mark_rejected("pid12345", "")
        C.mark_rejected("pid12345", "  사유  ")
        C.mark_rejected("pid12345", "가" * 2500)
    def content(i):
        return calls[i][2]["properties"]["탈락 사유"]["rich_text"][0]["text"]["content"]
    ok = (len(calls) == 4
          and calls[0][2] == {"properties": {"상태": {"select": {"name": "탈락"}},
                                             "탈락 사유": {"rich_text": [{"type": "text", "text": {"content": "테스트 사유"}}]}}}
          and content(1) == "대표 폐기" and content(2) == "사유" and len(content(3)) == 2000)
    check("mark_rejected", ok, f"calls={calls}")

def test_parse_shipping_detail():
    """7. parse_shipping/parse_detail: 여러 표기 + 뮤즈 입고 서식 정확 파싱"""
    shipping = C.parse_shipping("배송비 3,000원 · 배송기간 2~3일 · 원산지 중국")
    shipping_ok = (
        shipping["shipping_fee"] == 3000 and
        shipping["delivery_days"] == "2~3일" and
        shipping["origin"] == "중국"
    )
    
    detail = C.parse_detail("핵심 스펙\n- 스펙1\n- 스펙2\n장점\n- 장점1\n주의사항\n- 주의1")
    detail_ok = (
        detail["specs"] == ["스펙1", "스펙2"] and
        detail["selling_points"] == ["장점1"] and
        detail["cautions"] == ["주의1"]
    )
    
    check("parse_shipping/parse_detail", shipping_ok and detail_ok,
          f"shipping={shipping} detail={detail}")

def test_row_to_job_fields():
    """8. row_to_job_fields 반환 키 전부와 값 매핑"""
    row = {
        "page_id": "pid12345",
        "channel": "comma",
        "channel_label": "국내(쉼표의자리)",
        "title": "테스트 상품",
        "summary": "테스트 설명",
        "demand": "테스트 수요",
        "link": "https://example.com/product",
        "price": 10000,
        "cost": 5000,
        "margin_rate": 50.0,
        "shipping_raw": "배송비 3,000원 · 배송기간 2~3일 · 원산지 중국",
        "detail_raw": "핵심 스펙\n- 스펙1\n- 스펙2",
        "hook": "테스트 훅",
        "valid_until": "2026-12-31"
    }
    image_paths = ["/path/to/image1.jpg", "/path/to/image2.jpg"]
    
    fields = C.row_to_job_fields(row, image_paths)
    keys_ok = set(fields.keys()) == {
        'channel', 'channel_name', 'topic', 'memo', 'link', 'price', 'cost',
        'hook', 'valid_until', 'cabinet_page_id', 'shorts_type', 'shipping_fee',
        'delivery_days', 'origin', 'product_info', 'pre_images', 'images',
        'image_kind', 'sourcing_evidence', 'margin_rate', 'commerce_mode'
    }
    values_ok = (
        fields["channel"] == "comma" and
        fields["shipping_fee"] == 3000 and
        fields["images"][0]["src"] == "/path/to/image1.jpg" and
        fields["commerce_mode"] == "resale"      # 2026-12-24 CF: 출고 시점 기준 스냅샷(환경 고정 resale)
    )
    
    check("row_to_job_fields", keys_ok and values_ok,
          f"keys={sorted(fields.keys())}")

def test_download_images():
    """9. download_images: 정상 jpg 픽스처 2개 → ok=True, 1개 → ok=False, 네트워크 실패 → transient"""
    # 임시 폴더에 모의 mw_cabinet.py 생성
    temp_dir = tempfile.mkdtemp()
    temp_hub = Path(temp_dir) / "hub-img"
    temp_hub.mkdir()
    
    row = {
        "page_id": "pid12345-0000-0000-0000-000000000000",
        "image_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"]
    }
    
    # 정상 jpg 2개
    good_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 5000  # 4KB 이상
    def good_fetch(url):
        return good_jpg
    
    with patch.object(C, '__file__', str(Path(temp_dir) / "worker" / "mw_cabinet.py")):
        result1 = C.download_images(row, fetch=good_fetch)
    
    # 정상 jpg 1개 + 불량 1개
    bad_jpg = b"GIF89a" + b"\x00" * 5000  # 잘못된 매직
    def mixed_fetch(url):
        return good_jpg if "a.jpg" in url else bad_jpg
    
    with patch.object(C, '__file__', str(Path(temp_dir) / "worker" / "mw_cabinet.py")):
        result2 = C.download_images(row, fetch=mixed_fetch)
    
    # 네트워크 실패
    def fail_fetch(url):
        raise ConnectionError("Network failed")
    
    with patch.object(C, '__file__', str(Path(temp_dir) / "worker" / "mw_cabinet.py")):
        result3 = C.download_images(row, fetch=fail_fetch)
    
    ok1 = (
        result1["ok"] and 
        len(result1["paths"]) == 2 and 
        result1["rel"] == [
            "hub-img/cab-pid12345000000000000000000000000-1.jpg",
            "hub-img/cab-pid12345000000000000000000000000-2.jpg",
        ]
    )
    ok2 = (
        not result2["ok"] and 
        not result2["transient"] and 
        "이미지 부족" in result2["reason"]
    )
    ok3 = (
        not result3["ok"] and 
        result3["transient"] and 
        "일시 오류" in result3["reason"]
    )
    
    check("download_images", ok1 and ok2 and ok3,
          f"result1={result1} result2={result2} result3={result3}")

def test_download_images_filename_unique():
    """9c. download_images 파일명 고유화 — 앞 8자가 같은 두 노션 페이지가 서로 다른 파일명으로 저장된다(하이픈 뺀 32자)"""
    temp_dir = tempfile.mkdtemp()
    (Path(temp_dir) / "hub-img").mkdir()
    good_a = b"\xff\xd8\xff\xe0" + b"A" * 5000
    good_b = b"\xff\xd8\xff\xe0" + b"B" * 5000
    row_a = {"page_id": "43f670c1-3c75-81e4-bb7a-d039676a07bf",
             "image_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"]}
    row_b = {"page_id": "43f670c1-3c75-81e4-bb7a-d039676a07c0",
             "image_urls": ["https://example.com/a.jpg", "https://example.com/b.jpg"]}
    fake_file = str(Path(temp_dir) / "worker" / "mw_cabinet.py")
    with patch.object(C, "__file__", fake_file):
        res_a = C.download_images(row_a, fetch=lambda url: good_a)
        res_b = C.download_images(row_b, fetch=lambda url: good_b)
    rel_a, rel_b = res_a["rel"], res_b["rel"]
    ok = (
        rel_a == ["hub-img/cab-43f670c13c7581e4bb7ad039676a07bf-1.jpg",
                  "hub-img/cab-43f670c13c7581e4bb7ad039676a07bf-2.jpg"]
        and rel_b == ["hub-img/cab-43f670c13c7581e4bb7ad039676a07c0-1.jpg",
                      "hub-img/cab-43f670c13c7581e4bb7ad039676a07c0-2.jpg"]
        and Path(res_a["paths"][0]).read_bytes() == good_a    # B 출고가 A 사진을 덮어쓰지 않는다
        and Path(res_b["paths"][0]).read_bytes() == good_b
    )
    check("download_images 파일명 고유화(같은 8자 접두)", ok, f"rel_a={rel_a} rel_b={rel_b}")


def test_image_error_kinds():
    """9b. download_images 이미지 오류 영구/일시 분류 — DNS·404 영구 / 503·타임아웃 일시 / 부분 일시 보류"""
    import socket
    import urllib.error
    temp_dir = tempfile.mkdtemp()
    temp_hub = Path(temp_dir) / "hub-img"
    temp_hub.mkdir()
    row = {"page_id": "pidkind-0000-0000-0000-000000000000",
           "image_urls": ["https://www.hdbucket.com/a.jpg", "https://exp.enuri.com/b.jpg"]}
    good_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 5000

    def run(fetch_fn):
        with patch.object(C, "__file__", str(Path(temp_dir) / "worker" / "mw_cabinet.py")):
            return C.download_images(row, fetch=fetch_fn)

    # ① DNS 실패(도메인 없음) 2장 → 영구 오류 · transient=False
    def dns_fetch(url):
        raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
    r1 = run(dns_fetch)
    ok1 = (r1["transient"] is False and "이미지 주소 접속 불가" in r1["reason"]
           and len(r1["permanent_failed"]) == 2 and "도메인 없음(DNS 실패)" in r1["reason"])

    # ② HTTP 404 → 영구 오류
    def fetch_404(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    r2 = run(fetch_404)
    ok2 = (r2["transient"] is False and "HTTP 404" in r2["reason"])

    # ③ HTTP 503 → 일시 오류
    def fetch_503(url):
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
    r3 = run(fetch_503)
    ok3 = (r3["transient"] is True and "일시 오류" in r3["reason"])

    # ④ 타임아웃 → 일시 오류
    def fetch_timeout(url):
        raise urllib.error.URLError(socket.timeout("timed out"))
    r4 = run(fetch_timeout)
    ok4 = (r4["transient"] is True)

    # ⑤ DNS + 503 혼합 → 일시 오류(하나라도 있으면 다음 실행 재시도)
    def fetch_mixed(url):
        if "hdbucket" in url:
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
    r5 = run(fetch_mixed)
    ok5 = (r5["transient"] is True and len(r5["permanent_failed"]) == 1 and len(r5["transient_failed"]) == 1)

    # ⑥ 1장 성공 + 1장 503 → 일부 일시 오류(보류) / 1장 성공 + 1장 DNS → 이미지 부족(영구 탈락)
    def fetch_partial_503(url):
        if "hdbucket" in url:
            return good_jpg
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
    r6 = run(fetch_partial_503)
    ok6a = (r6["transient"] is True and "일부 일시 오류" in r6["reason"]
            and len(r6["paths"]) == 1 and len(r6["transient_failed"]) == 1)

    def fetch_partial_dns(url):
        if "hdbucket" in url:
            return good_jpg
        raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
    r7 = run(fetch_partial_dns)
    ok6b = (r7["transient"] is False and "이미지 부족" in r7["reason"])

    # ⑦ 기존 ConnectionError → 일시 오류 유지
    def fetch_conn(url):
        raise ConnectionError("Network failed")
    r8 = run(fetch_conn)
    ok7 = (r8["transient"] is True)

    check("image_error_kinds", ok1 and ok2 and ok3 and ok4 and ok5 and ok6a and ok6b and ok7,
          f"r1={r1.get('reason')} r2={r2.get('reason')} r3={r3.get('reason')} r4={r4.get('transient')} "
          f"r5={r5.get('transient')} r6={r6.get('reason')} r7={r7.get('reason')}")


def test_recheck_price_stock():
    """10. recheck_price_stock: ok/가격 변동/품절/uncertain/transient (실제 래퍼 모양)"""
    row = {
        "title": "테스트 상품",
        "link": "https://example.com/product",
        "price": 10000,
        "cost": 6000,
        "channel": "comma"
    }
    row_low = {
        "title": "테스트 상품",
        "link": "https://example.com/product",
        "price": 10000,
        "cost": 8200,
        "channel": "comma"
    }
    row_cf = {
        "title": "테스트 직구",
        "link": "https://ko.aliexpress.com/item/1005007065929168.html",
        "price": 14076,
        "cost": 14076,
        "channel": "commafinds"
    }

    def wrap(tool, data):
        return {"ok": True, "tool": tool, "data": data, "error": None, "needs_login": False, "elapsed_s": 0.1}

    def item(price, title="테스트 상품", link="https://example.com/product"):
        return {"title": title, "link": link, "price": price, "prices": [price], "shipping_fee": 0,
                "rating": None, "review_count": None, "purchase_count": None, "image_url": ""}

    def nav_tool(items, page_text=None):
        def _tool(name, params):
            if name == "naver_shopping_search":
                return wrap(name, {"keyword": "테스트 상품", "items": items, "checked_at": "2026-12-23T11:50:00"})
            if name == "fetch_page" and page_text is not None:
                return wrap(name, {"url": "https://example.com/product", "title": "테스트 상품", "text": page_text, "images": []})
            return None
        return _tool

    # 1) 정상 케이스 (실제 items 키 9개 — stock_status 없음)
    result1 = C.recheck_price_stock(row, tool=nav_tool([item(10000)]))

    # 2) 가격 변동 (+10% 초과)
    result2 = C.recheck_price_stock(row, tool=nav_tool([item(12000)]))

    # 3) 마진율 25% 미만 (가격은 ±10% 이내)
    result3 = C.recheck_price_stock(row_low, tool=nav_tool([item(9500)]))

    # 4) 품절 — fetch_page text 마커 기반 (실제 items엔 stock_status 키 없음)
    result4 = C.recheck_price_stock(
        row, tool=nav_tool([item(10000, title="다른 상품", link="https://other.com/x")],
                           page_text="이 상품은 현재 품절입니다."))

    # 5) '반품절차' 오탐 경계 — 품절 아님(국내 uncertain 통과)
    result5 = C.recheck_price_stock(
        row, tool=nav_tool([], page_text="시스템내 반품절차가 아닌 별도의 절차가 진행됩니다."))

    # 6) uncertain (매칭 0) → 국내(comma)는 uncertain 통과·탈락 유예
    result6 = C.recheck_price_stock(
        row, tool=nav_tool([item(10000, title="테스트 상품 포함", link="https://other.com/product")],
                           page_text="상품 안내"))

    # 7) ±10% 이내, 마진율 36.8%
    result7 = C.recheck_price_stock(row, tool=nav_tool([item(9500)]))

    # 8) 타임아웃 — 국내는 확인 불가 통과, 직구는 transient 유지
    def tool_raise(name, params):
        raise TimeoutError("timeout")

    result8 = C.recheck_price_stock(row, tool=tool_raise)
    result9 = C.recheck_price_stock(row_cf, tool=tool_raise)

    # 10) 직구 uncertain transient 유지 (알리 가격 없음 → 네이버 매칭 0 → fetch_page 가격 텍스트 uncertain)
    def tool_cf_uncertain(name, params):
        if name == "aliexpress_product":
            return wrap(name, {"title": "테스트 직구", "url": row_cf["link"], "images": []})
        if name == "fetch_page":
            return wrap(name, {"url": row_cf["link"], "title": "테스트 직구", "text": "가격 15,000원", "images": []})
        return wrap(name, {"keyword": "테스트 직구", "items": [], "checked_at": "2026-12-23T11:50:00"})

    result10 = C.recheck_price_stock(row_cf, tool=tool_cf_uncertain)

    ok1 = result1["ok"] and result1["verdict"] == "ok" and result1["match_confidence"] == "certain"
    ok2 = result2["verdict"] == "price_changed" and "가격 변동" in result2["reason"]
    ok3 = result3["verdict"] == "price_changed" and "마진율" in result3["reason"]
    ok4 = result4["verdict"] == "out_of_stock" and "품절" in result4["reason"]
    ok5 = (result5["ok"] is True and result5["verdict"] == "ok" and result5["match_confidence"] == "uncertain"
           and "반품절차" not in result5["reason"]
           and C._stock_out_hit("품절") == "품절"
           and C._stock_out_hit("시스템내 반품절차가 아닌") is None
           and C._stock_out_hit("품절 임박") is None
           and C._stock_out_hit("품절임박") is None)
    ok6 = (result6["ok"] is True and result6["verdict"] == "ok" and result6["match_confidence"] == "uncertain"
           and "확인 불가" in result6["reason"] and isinstance(result6.get("attempts"), list))
    ok7 = (result7["verdict"] == "ok" and result7["ok"] and result7["observed_price"] == 9500
           and abs(result7["margin_rate_new"] - 36.8) < 0.1)
    ok8 = (result8["ok"] is True and result8["verdict"] == "ok" and result8["match_confidence"] == "uncertain")
    ok9 = result9["verdict"] == "transient" and not result9["ok"]
    ok10 = result10["verdict"] == "transient" and not result10["ok"]

    check("recheck_price_stock", ok1 and ok2 and ok3 and ok4 and ok5 and ok6 and ok7 and ok8 and ok9 and ok10,
          f"results={[result1, result2, result3, result4, result5, result6, result7, result8, result9, result10]}")


def test_tool_payload_unit():
    """10-b. _tool_payload 단독 5종(정상 래퍼·ok=False·needs_login·data=None·알맹이 직접)"""
    p1 = C._tool_payload({"ok": True, "tool": "aliexpress_product", "data": {"price_krw": 15654},
                          "error": None, "needs_login": False, "elapsed_s": 1.0})
    p2 = C._tool_payload({"ok": False, "error": "timeout"})
    p3 = C._tool_payload({"ok": True, "needs_login": True, "data": {"price_krw": 1}})
    p4 = C._tool_payload({"ok": True, "data": None})
    p5 = C._tool_payload({"price_krw": 14076})
    ok = (p1 == {"price_krw": 15654} and p2 == {} and p3 == {} and p4 == {} and p5 == {"price_krw": 14076})
    check("_tool_payload 단독 5종", ok, f"p1={p1} p2={p2} p3={p3} p4={p4} p5={p5}")

def test_checkout():
    """11. checkout: 품절→reject·정상→fields·가격 갱신·transient·이미지 부족·cabinet_empty·exclude·_CHECKOUT_LOCK"""
    today = "2026-12-22"

    def _row(pid, title, price=10000):
        return {"page_id": pid, "channel": "comma", "channel_label": "국내(쉼표의자리)", "title": title,
                "summary": "설명", "demand": "근거", "link": "https://example.com/" + pid, "price": price,
                "cost": 6000, "margin_rate": 40.0, "shipping_raw": "배송비 3,000원 · 배송기간 2~3일 · 원산지 중국",
                "detail_raw": "핵심 스펙\n- 스펙1", "hook": "훅", "valid_until": "2026-12-31"}

    DL_OK = {"ok": True, "paths": ["/tmp/cab-1.jpg", "/tmp/cab-2.jpg"], "rel": [], "failed": [],
             "network_failed": [], "transient": False, "reason": ""}

    def _pick(cands):
        def fp(channel, today=None, dups=None, exclude_ids=None):
            ex = exclude_ids or set()
            for r in cands:
                if r["page_id"] not in ex:
                    return r
            return None
        return fp

    def _ok_recheck(row, tool=None, tolerance_pct=10):
        return {"ok": True, "verdict": "ok", "observed_price": row["price"]}

    def _run(cands, recheck=None, download=None, exclude=None):
        rejected = []
        notified = []
        def mark_rej(page_id, reason=""):
            rejected.append((page_id, reason))
        def fake_notify(ch, rej=None, dfr=None, td=None):
            notified.append((ch, list(rej or []), list(dfr or [])))
        with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
             patch.object(C, "pick_ready", _pick(cands)), \
             patch.object(C, "recheck_price_stock", recheck or _ok_recheck), \
             patch.object(C, "download_images", download or (lambda row, limit=4, fetch=None: DL_OK)), \
             patch.object(C, "mark_rejected", mark_rej), \
             patch.object(C, "_notify_restock", fake_notify), \
             patch.object(C, "mark_used") as mk_used:
            res = C.checkout("comma", today, exclude_page_ids=exclude)
            return res, rejected, mk_used.called, notified

    # A) 후보1 품절(certain) → mark_rejected · 후보2 정상 → fields 반환 · mark_used 미호출
    def rej_p1(row, tool=None, tolerance_pct=10):
        if row["page_id"] == "p1":
            return {"ok": False, "verdict": "out_of_stock", "reason": "품절 — 판매처 페이지에서 품절 확인"}
        return {"ok": True, "verdict": "ok", "observed_price": row["price"]}
    resA, rejA, muA, nA = _run([_row("p1", "품절 상품"), _row("p2", "정상 상품")], recheck=rej_p1)
    okA = (resA["ok"] is True and resA["row"]["page_id"] == "p2"
           and len(rejA) == 1 and rejA[0][0] == "p1"
           and len(resA["rejected"]) == 1 and muA is False
           and resA["fields"]["cabinet_page_id"] == "p2")

    # B) ±10% 안 가격 변동 → fields["price"]·row["price"]가 재확인 가격으로 갱신
    resB, _, _, _ = _run([_row("p2", "정상 상품")],
                      recheck=lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": 10500})
    okB = (resB["ok"] is True and resB["fields"]["price"] == 10500 and resB["row"]["price"] == 10500)

    # B2) 국내 uncertain 통과(observed_price=None) → ok·row 가격 불변 (checkout L881 truthy 가드)
    resB2, rejB2, _, _ = _run([_row("p2", "정상 상품")],
                           recheck=lambda row, tool=None, tolerance_pct=10: {"ok": True, "verdict": "ok", "observed_price": None, "match_confidence": "uncertain"})
    okB2 = (resB2["ok"] is True and resB2["row"]["price"] == 10000 and resB2["fields"]["price"] == 10000 and rejB2 == [])

    # C) recheck transient → mark_rejected 없이 ok=False reason="transient"
    resC, rejC, _, nC = _run([_row("p1", "x")],
                         recheck=lambda row, tool=None, tolerance_pct=10: {"ok": False, "verdict": "transient", "reason": "가격·재고 확인 실패"})
    okC = (resC["ok"] is False and resC["reason"] == "transient" and resC["failure_class"] == "transient" and rejC == [])

    # D) 이미지 전부 네트워크 실패 → mark_rejected 없이 transient
    resD, rejD, _, nD = _run([_row("p1", "x")],
                         download=lambda row, limit=4, fetch=None: {"ok": False, "transient": True, "reason": "이미지 다운로드 일시 오류 — 2장 모두 실패", "paths": []})
    okD = (resD["ok"] is False and resD["reason"] == "transient" and rejD == [])

    # E) 이미지 2장 미만(transient 아님) → mark_rejected 후 다음 후보
    def dl_short(row, limit=4, fetch=None):
        if row["page_id"] == "p1":
            return {"ok": False, "transient": False, "reason": "이미지 부족 — 1장 확보(최소 2장)", "paths": []}
        return DL_OK
    resE, rejE, _, _ = _run([_row("p1", "x"), _row("p2", "y")], download=dl_short)
    okE = (resE["ok"] is True and resE["row"]["page_id"] == "p2" and len(rejE) == 1 and rejE[0][0] == "p1")

    # F) 후보 없음 → cabinet_empty
    resF, _, _, _ = _run([])
    okF = (resF["ok"] is False and resF["reason"] == "cabinet_empty" and resF["failure_class"] == "permanent")

    # G) exclude_page_ids로 넘긴 id는 다시 꺼내지 않음
    resG, _, _, _ = _run([_row("p1", "x"), _row("p2", "y")], exclude=["p1"])
    okG = (resG["ok"] is True and resG["row"]["page_id"] == "p2")

    # H) _CHECKOUT_LOCK 직렬성 — 스레드 2개 동시 호출 시 한 번에 하나만 진입
    state = {"cur": 0, "peak": 0}
    def slow(row, tool=None, tolerance_pct=10):
        state["cur"] += 1
        state["peak"] = max(state["peak"], state["cur"])
        time.sleep(0.15)
        state["cur"] -= 1
        return {"ok": True, "verdict": "ok", "observed_price": row["price"]}
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", _pick([_row("p2", "y")])), \
         patch.object(C, "recheck_price_stock", slow), \
         patch.object(C, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
         patch.object(C, "mark_rejected"), \
         patch.object(C, "_notify_restock", lambda *a, **k: {}):
        ths = [threading.Thread(target=lambda: C.checkout("comma", today)) for _ in range(2)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
    okH = (state["peak"] == 1)

    # I) 후보1 이미지 영구 오류 → 탈락 사유 기록 + 후보2 정상 · rejected 에 title·link 포함 · notified 1회
    def dl_perm_p1(row, limit=4, fetch=None):
        if row["page_id"] == "p1":
            return {"ok": False, "transient": False, "paths": [],
                    "reason": "이미지 주소 접속 불가 — 2장 모두 실패 (www.hdbucket.com: 도메인 없음(DNS 실패)) · 예: https://www.hdbucket.com/a.jpg"}
        return DL_OK
    resI, rejI, _, nI = _run([_row("p1", "돋보기안경 테스트"), _row("p2", "정상 상품")], download=dl_perm_p1)
    okI = (resI["ok"] is True and resI["row"]["page_id"] == "p2"
           and len(rejI) == 1 and rejI[0][0] == "p1" and "이미지 주소 접속 불가" in rejI[0][1]
           and len(resI["rejected"]) == 1
           and resI["rejected"][0].get("title") == "돋보기안경 테스트"
           and resI["rejected"][0].get("link") == "https://example.com/p1"
           and len(nI) == 1)

    # J) 후보1 이미지 일시 오류 → 보류(상태 '대기' 유지 · mark_rejected 0) 후 후보2 정상
    def dl_transient_p1(row, limit=4, fetch=None):
        if row["page_id"] == "p1":
            return {"ok": False, "transient": True, "paths": [],
                    "reason": "이미지 다운로드 일시 오류 — 2장 모두 실패"}
        return DL_OK
    resJ, rejJ, _, nJ = _run([_row("p1", "일시 오류 상품"), _row("p2", "정상 상품")], download=dl_transient_p1)
    okJ = (resJ["ok"] is True and resJ["row"]["page_id"] == "p2" and rejJ == []
           and len(resJ["deferred"]) == 1 and resJ["deferred"][0]["page_id"] == "p1"
           and resJ["deferred"][0]["stage"] == "images"
           and resJ["deferred"][0].get("title") == "일시 오류 상품"
           and len(nJ) == 1)

    # K) 후보1 recheck transient → 보류(stage=recheck) · mark_rejected 0 · 후보2 정상
    def recheck_transient_p1(row, tool=None, tolerance_pct=10):
        if row["page_id"] == "p1":
            return {"ok": False, "verdict": "transient", "reason": "가격·재고 확인 실패"}
        return {"ok": True, "verdict": "ok", "observed_price": row["price"]}
    resK, rejK, _, nK = _run([_row("p1", "재확인 일시 상품"), _row("p2", "정상 상품")], recheck=recheck_transient_p1)
    okK = (resK["ok"] is True and resK["row"]["page_id"] == "p2" and rejK == []
           and len(resK["deferred"]) == 1 and resK["deferred"][0]["stage"] == "recheck"
           and len(nK) == 1)

    # L) 8후보 전부 일시 실패 → ok=False, reason="transient", deferred 6(상한) — 무한 루프 없음
    candsL = [_row(f"q{i}", f"일시{i}") for i in range(8)]
    resL, rejL, _, nL = _run(candsL, download=lambda row, limit=4, fetch=None: {"ok": False, "transient": True, "paths": [], "reason": "이미지 다운로드 일시 오류 — 2장 모두 실패"})
    okL = (resL["ok"] is False and resL["reason"] == "transient" and rejL == [] and len(resL["deferred"]) == 6 and len(nL) == 1)

    # M) 단일 정상(탈락 0) → _notify_restock 미호출(notified==[])
    resM, rejM, _, nM = _run([_row("p2", "정상 상품")])
    okM = (resM["ok"] is True and rejM == [] and resM["deferred"] == [] and nM == [])

    # N) 후보1 다운로드 '1장 확보 + 1장 일시 실패' → 보류(deferred) · mark_rejected 0 · 후보2 정상
    def dl_partial_p1(row, limit=4, fetch=None):
        if row["page_id"] == "p1":
            return {"ok": False, "transient": True, "paths": ["/tmp/cab-1.jpg"],
                    "transient_failed": ["https://example.com/b.jpg"],
                    "reason": "이미지 일부 일시 오류 — 1장 확보·1장 일시 실패(최소 2장)"}
        return DL_OK
    resN, rejN, _, nN = _run([_row("p1", "부분 일시 상품"), _row("p2", "정상 상품")], download=dl_partial_p1)
    okN = (resN["ok"] is True and resN["row"]["page_id"] == "p2" and rejN == []
           and resN["deferred"][0]["stage"] == "images" and "일부 일시 오류" in resN["deferred"][0]["reason"])

    # O①) 후보1 품절 탈락 뒤 pick_ready 예외 → _done 경유(누적 rejected 유지 · reason=transient · notified 1회)
    pick_calls = {"n": 0}
    def pick_raise_after_first(channel, today=None, dups=None, exclude_ids=None):
        pick_calls["n"] += 1
        if pick_calls["n"] == 1:
            return _row("p1", "품절 상품")
        raise RuntimeError("pick boom")
    notifiedO1 = []
    def fake_notify_o1(ch, rej=None, dfr=None, td=None):
        notifiedO1.append((ch, list(rej or []), list(dfr or [])))
    def rej_p1_o(row, tool=None, tolerance_pct=10):
        return {"ok": False, "verdict": "out_of_stock", "reason": "품절 — 판매처 페이지에서 품절 확인"}
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", pick_raise_after_first), \
         patch.object(C, "recheck_price_stock", rej_p1_o), \
         patch.object(C, "download_images", lambda row, limit=4, fetch=None: DL_OK), \
         patch.object(C, "mark_rejected"), \
         patch.object(C, "_notify_restock", fake_notify_o1):
        resO1 = C.checkout("comma", today)
    okO1 = (resO1["ok"] is False and resO1["reason"] == "transient" and len(resO1["rejected"]) == 1
            and len(notifiedO1) == 1)

    # O②) recent_duplicates 예외(바깥 except) → _done 경유(rejected·deferred 키 존재 · notified 1회)
    notifiedO2 = []
    def fake_notify_o2(ch, rej=None, dfr=None, td=None):
        notifiedO2.append((ch, list(rej or []), list(dfr or [])))
    def dups_raise(today=None, days=30):
        raise RuntimeError("dups boom")
    with patch.object(C, "recent_duplicates", dups_raise), \
         patch.object(C, "_notify_restock", fake_notify_o2):
        resO2 = C.checkout("comma", today)
    okO2 = (resO2["ok"] is False and resO2["reason"] == "transient"
            and "rejected" in resO2 and "deferred" in resO2 and len(notifiedO2) == 1)

    # P) 보류 WARN — 보류가 생기면 표준출력에 'WARN: 캐비넷 출고 보류 — {상품명}' 1줄
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _run([_row("p1", "보류 경고 상품"), _row("p2", "정상 상품")], download=dl_transient_p1)
    warn_lines = [ln for ln in buf.getvalue().splitlines() if "WARN: 캐비넷 출고 보류" in ln]
    okP = (len(warn_lines) == 1 and "보류 경고 상품" in warn_lines[0])

    # Q) _notify_restock 은 _CHECKOUT_LOCK 밖에서 불린다 — 다른 스레드가 락 획득 성공 · return _done(result) 들여쓰기 4칸
    import inspect
    lock_free = []
    def fake_notify_q(ch, rej=None, dfr=None, td=None):
        got = {"v": None}
        def probe():
            ok_lock = C._CHECKOUT_LOCK.acquire(timeout=0.3)
            if ok_lock:
                C._CHECKOUT_LOCK.release()
            got["v"] = ok_lock
        th = threading.Thread(target=probe)
        th.start()
        th.join()
        lock_free.append(got["v"])
    with patch.object(C, "recent_duplicates", lambda today=None, days=30: (set(), set())), \
         patch.object(C, "pick_ready", _pick([_row("p1", "보류 경고 상품"), _row("p2", "정상 상품")])), \
         patch.object(C, "recheck_price_stock", _ok_recheck), \
         patch.object(C, "download_images", dl_transient_p1), \
         patch.object(C, "mark_rejected"), \
         patch.object(C, "_notify_restock", fake_notify_q):
        resQ = C.checkout("comma", today)
    src_q = inspect.getsource(C.checkout)
    okQ = (len(lock_free) == 1 and lock_free[0] is True and resQ["ok"] is True
           and "\n    return _done(result)" in src_q
           and "\n        return _done(result)" not in src_q)

    check("checkout", okA and okB and okB2 and okC and okD and okE and okF and okG and okH
          and okI and okJ and okK and okL and okM and okN and okO1 and okO2 and okP and okQ,
          f"A={resA['ok']} rejA={rejA} B={resB} B2={resB2.get('row')} C={resC.get('reason')} rejC={rejC} "
          f"D={resD.get('reason')} E={resE['ok']} F={resF.get('reason')} G={resG.get('row')} H={state} "
          f"I={okI} J={okJ} K={okK} L={okL} M={okM} N={okN} O1={okO1} O2={okO2} P={okP} Q={okQ}")

def test_cabinet_mode():
    """12. cabinet_mode() 미설정→False, 1→True, 0→False"""
    original_env = os.environ.get("CABINET_MODE")
    
    # 미설정 → False
    os.environ.pop("CABINET_MODE", None)
    mode1 = C.cabinet_mode()
    
    # 1 → True
    os.environ["CABINET_MODE"] = "1"
    mode2 = C.cabinet_mode()
    
    # 0 → False
    os.environ["CABINET_MODE"] = "0"
    mode3 = C.cabinet_mode()
    
    # 원래 값 복원
    if original_env is not None:
        os.environ["CABINET_MODE"] = original_env
    
    check("cabinet_mode", 
          not mode1 and mode2 and not mode3,
          f"mode1={mode1} mode2={mode2} mode3={mode3}")

def test_p3_cabinet_production():
    """P3-6a. 캐비넷 출고 제작 경로 — 같은 실행 재출고 금지·mark_used 재시도·편집 재제작"""
    import mw_a1_producer as P
    import mw_a1_meeting as MT

    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    old_cab = os.environ.get("CABINET_MODE")

    # ① 같은 실행 안 재출고 금지 — comma 2회 반복: 1회차 exclude=[], 2회차 1회차 page_id 제외
    os.environ["CABINET_MODE"] = "1"
    seen = []

    def fake_checkout(ch, today=None, exclude_page_ids=None):
        seen.append({"ch": ch, "today": today, "exclude": list(exclude_page_ids or [])})
        pid = "cab-pid-%d" % len(seen)
        return {"ok": True, "fields": {"cabinet_page_id": pid, "topic": "상품%d" % len(seen),
                                       "memo": "메모", "link": "https://shop.example/" + pid}}

    def fake_produce(db, job):
        return {"ok": True, "review_id": "r-" + str(job.get("cabinet_page_id")), "title": job.get("topic") or "t",
                "duration": 5, "video_url": "u"}

    try:
        with patch.object(P, "cabinet_checkout", side_effect=fake_checkout), \
             patch.object(P, "produce_video", side_effect=fake_produce):
            res = P._run_planned_production(FakeDB(), {"title": "밤 쇼핑", "start_min": 60,
                                           "detail": {"publish_track": ""}}, "night-shop-0100", "2026-12-23",
                                           [("comma", 2)])
        okA = (len(seen) == 2 and seen[0]["exclude"] == [] and seen[1]["exclude"] == ["cab-pid-1"]
               and res.get("evidence", {}).get("produced") == 2)
        check("P3 같은 실행 재출고 금지", okA, f"seen={seen} res={str(res)[:160]}")
    finally:
        if old_cab is None:
            os.environ.pop("CABINET_MODE", None)
        else:
            os.environ["CABINET_MODE"] = old_cab

    # ② produce_video 진입부 mark_used — 1회 실패 후 재시도 성공 / 2회 실패여도 흐름 계속(WARN만)
    calls = []

    def mu_fail_once(pid):
        calls.append(pid)
        if len(calls) == 1:
            raise RuntimeError("notion 1차 실패")

    job0 = {"channel": "comma", "topic": "테스트 상품", "cabinet_page_id": "pid-001"}
    blocked = {"result": "blocked", "checks": {}, "reasons": ["테스트 차단"], "model": "test", "stage": "gate"}
    with patch.object(C, "mark_used", side_effect=mu_fail_once), \
         patch.object(MT, "run_production_meeting", return_value=blocked):
        r1 = P.produce_video(FakeDB(), dict(job0))
    okB = (len(calls) == 2 and r1.get("reason") == "meeting_blocked"
           and bool(str((r1.get("job") or {}).get("cabinet_used_at") or "")))
    calls2 = []

    def mu_always_fail(pid):
        calls2.append(pid)
        raise RuntimeError("notion 계속 실패")

    with patch.object(C, "mark_used", side_effect=mu_always_fail), \
         patch.object(MT, "run_production_meeting", return_value=blocked):
        r2 = P.produce_video(FakeDB(), dict(job0))
    okC = (len(calls2) == 2 and r2.get("reason") == "meeting_blocked")
    check("P3 mark_used 1회 재시도", okB and okC, f"calls={calls} r1={str(r1)[:120]} calls2={calls2} r2={str(r2)[:120]}")

    # ③ 편집 문제 재제작 1회 → True / 반복 → 탈락 False · 상품 결함 확정 → 탈락
    rej = []
    with patch.object(C, "mark_rejected", side_effect=lambda pid, reason="": rej.append((pid, reason))):
        t0 = P._cabinet_edit_retry_or_reject({"cabinet_page_id": "pid-001", "cabinet_edit_retry": 0}, "대본 문제")
        t1 = P._cabinet_edit_retry_or_reject({"cabinet_page_id": "pid-001", "cabinet_edit_retry": 1}, "대본 문제")
        t2 = P._cabinet_edit_retry_or_reject({"cabinet_page_id": ""}, "대본 문제")
        P._reject_cabinet_job({"cabinet_page_id": "pid-002"}, "품절 — 판매처 페이지에서 품절 확인")
    okE = (t0 is True and t1 is False and t2 is False and len(rej) == 2
           and rej[0][0] == "pid-001" and rej[0][1].startswith("반복 편집 차단 — ")
           and rej[1][0] == "pid-002" and rej[1][1] == "품절 — 판매처 페이지에서 품절 확인")
    check("P3 편집 재제작 1회/반복 탈락", okE, f"t={t0},{t1},{t2} rej={rej}")


def test_p3_cabinet_production_meta():
    """P3-6b. 캐비넷 job 병합·cabinet_meta 스냅샷·insert_review meta.cabinet·P5 전 예약 WARN"""
    import mw_a1_producer as P
    import mw_emergency_source as E

    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    # ④ job_from_slot extra + run_production fields 병합
    merged = {}

    def fake_ensure(db, plan, today="", now=None):
        return {"ok": True, "memo": "memo-from-cabinet", "link": "https://shop.example/p",
                "model": "cabinet", "reason": "",
                "fields": {"cabinet_page_id": "pid-777", "price": 9900, "cost": 4000, "hook": "훅 문장",
                           "shorts_type": "sale", "pre_images": ["/x/1.jpg"],
                           "images": [{"src": "/x/1.jpg", "kind": "product"}], "image_kind": "product",
                           "product_info": {"specs": ["스펙"], "selling_points": ["장점"], "cautions": []},
                           "valid_until": "2026-12-31", "shipping_fee": 3000, "delivery_days": "2~3일",
                           "origin": "중국", "sourcing_evidence": "수요", "margin_rate": 41.2}}

    def cap_produce(db, job):
        merged.update(job)
        return {"ok": True, "review_id": "rid-1", "title": job.get("topic") or "t", "duration": 1.0,
                "video_url": "u", "verdict": {"overall": "pass", "model": "m"}, "job": job, "file_path": "f"}

    slot = {"title": "긴급 쇼핑", "start_min": 600,
            "detail": {"emergency": True, "channel": "comma", "topic": "", "memo": "", "link": "",
                       "date": "2026-12-23"}}
    with patch.object(E, "ensure_sourced", side_effect=fake_ensure), \
         patch.object(P, "produce_video", side_effect=cap_produce):
        rr = P.run_production(FakeDB(), slot, "emg-20261223-0600", "2026-12-23")
    okF = (merged.get("cabinet_page_id") == "pid-777" and merged.get("price") == 9900
           and merged.get("hook") == "훅 문장" and merged.get("shorts_type") == "sale"
           and merged.get("pre_images") == ["/x/1.jpg"]
           and (merged.get("product_info") or {}).get("specs") == ["스펙"]
           and rr.get("status") == "done")
    check("P3 run_production fields 병합·job_from_slot extra", okF,
          f"merged={str({k: merged.get(k) for k in ('cabinet_page_id', 'price', 'hook', 'shorts_type')})} rr={str(rr)[:160]}")

    # ⑤ cabinet_meta 스냅샷
    cm = P.cabinet_meta({"cabinet_page_id": "pid-9", "channel": "comma", "topic": "상품",
                         "price": 9900, "cost": 4000, "hook": "훅", "cabinet_used_at": "2026-12-23T04:00:00+09:00",
                         "pre_images": ["/x/1.jpg"], "cabinet_edit_retry": 1, "memo": "메모", "link": "l",
                         "product_info": {"specs": ["a"]}})
    okG = (cm.get("page_id") == "pid-9" and str(cm.get("used_at") or "").startswith("2026-12-23")
           and cm.get("detail", {}).get("pre_images") == ["/x/1.jpg"]
           and cm.get("detail", {}).get("cabinet_page_id") == "pid-9"
           and cm.get("detail", {}).get("hook") == "훅"
           and cm.get("detail", {}).get("cabinet_edit_retry") == 1
           and P.cabinet_meta({}) == {})
    check("P3 cabinet_meta 스냅샷", okG, str(cm)[:200])

    # ⑥ insert_review meta.cabinet
    with tempfile.TemporaryDirectory() as td:
        mp4 = Path(td) / "v.mp4"
        mp4.write_bytes(b"0" * 64)
        fdb = FakeDB()
        fdb.q = lambda sql: (fdb.sqls.append(sql) or [{"id": "rid-xyz"}])
        with patch.object(P, "register_pending_slot", return_value={"slot_key": "mp4-wait-rid", "skipped": ""}):
            P.insert_review(fdb, video_id="11111111-1111-1111-1111-111111111111",
                            job={"cabinet_page_id": "pid-9", "channel": "comma", "topic": "상품",
                                 "price": 9900, "cost": 4000, "hook": "훅", "pre_images": ["/x/1.jpg"],
                                 "memo": "메모", "slot_key": "night-shop-0100", "run_date": "2026-12-23"},
                            conf={"key": "comma", "name": "쉼표의자리"},
                            title="테스트", mp4=mp4, video_url="u", verdict={"overall": "pass"},
                            duration=1.0, sha="abc")
        ins = [s for s in fdb.sqls if "insert into public.mp4_reviews" in s]
        okH = bool(ins) and '"cabinet"' in ins[0] and "pid-9" in ins[0] and '"pre_images"' in ins[0]
    check("P3 insert_review meta.cabinet", okH, str(ins)[:200] if ins else "no insert")

    # ⑦ P5 적용 전 _place_cabinet_replace 지연 import 실패 → 예외 없이 WARN·{'mode': 'error'}
    rv = P._reserve_cabinet_edit_retry(object(), {"cabinet_page_id": "pid-9", "channel": "comma", "topic": "상품"},
                                       "night-shop-0100")
    okI = isinstance(rv, dict) and rv.get("mode") == "error" and "error" in rv
    check("P3 _reserve_cabinet_edit_retry P5전 WARN·예외없음", okI, str(rv)[:160])


def test_p4_meeting_cabinet_and_fit():
    """P4-8a. 캐비넷 제작회의 라이트 게이트(소싱검사 생략·만료/사진실패 탈락) + shop_script_fit_check 판정"""
    import mw_a1_meeting as MT
    import mw_gemini as G
    from mw_channel_config import get_channel
    from datetime import date

    conf = get_channel("comma")
    img_url = "https://example.com/p1.jpg"
    job = {"channel": "comma", "channel_name": conf["name"], "topic": "무선 청소기", "cabinet_page_id": "pid-1",
           "valid_until": "2099-12-31", "images": [{"src": img_url, "kind": "product"}], "image_kind": "product",
           "product_info": {"specs": ["무게 1.2kg", "재질 ABS", "크기 250mm"]}}

    # ① 캐비넷 job → check_product_info 미호출·실측 스펙 ≥3 제작회의 확인(부족 시 차단)·LLM 시의성 생략(cabinet_rules/rules)
    called = []
    orig = MT.check_product_info
    MT.check_product_info = lambda *a, **k: (called.append(1) or {"required": True, "pass": False, "reason": "x"})
    try:
        r = MT.run_production_meeting(None, dict(job), conf, date(2026, 12, 23))
        r0 = MT.run_production_meeting(None, {**job, "product_info": {"specs": []}}, conf, date(2026, 12, 23))
        r0m = MT.run_production_meeting(None, {**job, "product_info": {"specs": [], "spec_label": False}}, conf, date(2026, 12, 23))
        r0l = MT.run_production_meeting(None, {**job, "product_info": {"specs": [], "spec_label": True}}, conf, date(2026, 12, 23))
    finally:
        MT.check_product_info = orig
    src_pass = (r.get("checks", {}).get("sourcing") or {})
    src_zero = (r0.get("checks", {}).get("sourcing") or {})
    src_zero_missing = (r0m.get("checks", {}).get("sourcing") or {})
    src_zero_lab = (r0l.get("checks", {}).get("sourcing") or {})
    okA = (r.get("result") == "pass" and r.get("model") == "cabinet_rules" and r.get("stage") == "rules"
           and src_pass.get("pass") is True and src_pass.get("skipped") == "" and src_pass.get("required") is True
           and (src_pass.get("found") or {}).get("specs") == 3 and not called
           and r0.get("result") == "blocked" and "실측 스펙 부족" in " ".join(r0.get("reasons") or [])
           and src_zero.get("code") == "parse_empty" and (src_zero.get("found") or {}).get("specs") == 0
           and src_zero_missing.get("code") == "spec_missing"
           and src_zero_lab.get("code") == "parse_empty" and not called)
    check("P4 캐비넷 제작회의 — 실측 스펙 ≥3 확인(부족 시 차단 · parse_empty/spec_missing 구분 · 구형 스냅샷은 parse_empty)", okA,
          f"pass={str(src_pass)[:160]} r0={str(r0.get('reasons'))[:120]} r0m={str(r0m.get('reasons'))[:120]} r0l={str(r0l.get('reasons'))[:120]} called={called}")

    # ② 유효기간 만료·실물 사진 확보 실패 → blocked + _reject_cabinet_job(mark_rejected)
    rej = []
    with patch.object(C, "mark_rejected", side_effect=lambda pid, reason="": rej.append((pid, reason))):
        rx = MT.run_production_meeting(None, {**job, "valid_until": "2020-01-01"}, conf, date(2026, 12, 23))
        rv = MT.run_production_meeting(None, {**job, "images": []}, conf, date(2026, 12, 23))
    okB = (rx.get("result") == "blocked" and rv.get("result") == "blocked"
           and any(p == "pid-1" and rs == "유효기간 만료" for p, rs in rej)
           and any(p == "pid-1" and rs == "실물 사진 확보 실패" for p, rs in rej))
    check("P4 캐비넷 만료·사진실패 → 탈락(mark_rejected)", okB, f"rej={rej}")

    # ③ shop_script_fit_check — pass / blocked / unavailable(모델 실패)
    fit_ok = {"result": "pass", "checks": {"script_flow": {"pass": True, "reason": "ok"},
                                           "hook3s": {"pass": True, "reason": "ok"},
                                           "photo_layout": {"pass": True, "reason": "ok"},
                                           "season_fit": {"pass": True, "reason": "ok"}}, "reasons": []}
    fit_blk = {"result": "blocked", "checks": {"script_flow": {"pass": False, "reason": "흐름 어긋남"},
                                               "hook3s": {"pass": True, "reason": ""},
                                               "photo_layout": {"pass": True, "reason": ""}}, "reasons": []}
    script = {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}]}
    with patch.object(G, "call_gemini", return_value="```json\n" + json.dumps(fit_ok, ensure_ascii=False) + "\n```"):
        f1 = MT.shop_script_fit_check(job, conf, script, [img_url], "첫 훅")
    with patch.object(G, "call_gemini", return_value=json.dumps(fit_blk, ensure_ascii=False)):
        f2 = MT.shop_script_fit_check(job, conf, script, image_paths=[img_url], hook="")
    with patch.object(G, "call_gemini", side_effect=RuntimeError("no key")), \
         patch.object(G, "call_groq", side_effect=RuntimeError("no key")):
        f3 = MT.shop_script_fit_check(job, conf, script)
    okC = (f1.get("result") == "pass" and str(f1.get("model") or "").startswith("gemini:")
           and f1.get("stage") == "shop_script"
           and set((f1.get("checks") or {}).keys()) == {"script_flow", "hook3s", "photo_layout", "season_fit"}
           and f2.get("result") == "blocked" and bool(f2.get("reasons")) and "script_flow" in (f2.get("checks") or {})
           and f3.get("result") == "blocked" and f3.get("model") == "unavailable")
    check("P4 shop_script_fit_check pass/blocked/unavailable", okC,
          f"f1={str(f1)[:120]} f2={str(f2)[:120]} f3={str(f3)[:120]}")


def test_p4_producer_prompt_and_gate():
    """P4-8b. _audit_prompt custom 판별·_cabinet_facts/훅·produce_video 라이트 게이트 재제작/탈락/transient"""
    import mw_a1_producer as P
    import mw_a1_meeting as MT
    import mw_gemini as G

    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    conf = P._channel("comma")

    # ① _audit_prompt — source='pool'·custom=True·match='custom_ok' 도 custom 우선 규칙
    pr = P._audit_prompt({"topic": "상품"}, conf, {"title": "t", "scenes": [{"text": "a", "tts": "a"}]},
                         [{"source": "pool", "custom": True, "match": "custom_ok", "prompt": "orig"}])
    ok1 = ("[우선 규칙 — 상품 실사 컷(custom_source) 영상]" in pr
           and "실물 상품 실사 컷(아래 실제 장면 이미지 참조)" in pr)
    check("P4 _audit_prompt custom 판별(_is_custom_shot)", ok1, str(pr)[-160:])

    # ② _cabinet_facts + compose_script vprompt(훅·상품 사실)
    f = P._cabinet_facts({"price": 19900, "cost": 8000, "delivery_days": "2~3일", "origin": "중국",
                          "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"]}})
    ok2a = ("판매가 19,900원" in f and "원가 8,000원" in f and "배송 2~3일" in f and "원산지 중국" in f
            and "스펙: 무게 1.2kg" in f and "장점: 가벼움" in f and len(f) <= 500)
    captured = {}

    def fake_cg_img(model, persona, prompt, paths, *a, **k):
        captured["vprompt"] = prompt
        return json.dumps({"title": "쌓인 먼지, 한 손으로 쓱", "scenes": [
            {"text": "쌓인 먼지 그대로인가요\n한 손으로 쓱", "tts": "쌓인 먼지 그대로 두셨나요? 한 손으로 쓱 쓸어요.", "image_query": "cordless vacuum", "image_prompt": "p1", "badge": "무선 청소기", "sub": "2개 세트", "head": "한 손으로 쓱", "deal": "한 손으로 쓱"},
            {"text": "가벼운 본체\n한 손으로 쓱", "tts": "가벼운 본체라 한 손으로 쓱 씁니다. 고른 이유는 무게예요.", "image_query": "light vacuum", "image_prompt": "p2", "badge": "가벼운 본체", "sub": "", "head": "한 손으로 쓱"},
            {"text": "딱 하나 아쉬움\n배터리 30분", "tts": "딱 하나 아쉬운 점은 배터리가 30분이라는 것. 넓은 집엔 짧아요.", "image_query": "vacuum battery", "image_prompt": "p3", "head": "배터리 30분"},
            {"text": "2개 19,900원\n집 어디가 먼지인가요?", "tts": "2개 19,900원이면 끝나요. 우리 집, 어디가 먼지인가요? 구독과 좋아요 부탁드립니다.", "image_query": "vacuum home", "image_prompt": "p4", "head": "2개 19,900원"},
        ]}, ensure_ascii=False)

    ok2b = False
    src = ""
    with tempfile.TemporaryDirectory() as td:
        imgs = []
        for i in range(2):
            p = Path(td) / ("shot%d.jpg" % i)
            p.write_bytes(b"\xff\xd8\xff" + b"0" * 5000)
            imgs.append(str(p))
        jobc = {"channel": "comma", "topic": "무선 청소기", "cabinet_page_id": "pid-1", "price": 19900,
                "cost": 8000, "delivery_days": "2~3일", "origin": "중국", "hook": "3초 훅!",
                "product_info": {"specs": ["무게 1.2kg"], "selling_points": ["가벼움"]}, "pre_images": imgs}
        with patch.object(G, "call_gemini_images", side_effect=fake_cg_img):
            sc, src = P.compose_script(jobc, conf)
        vp = captured.get("vprompt") or ""
        ok2b = ("첫 장면(첫 2초)은 다음 생활 고충 훅으로 시작하라(가격 금지): 3초 훅!" in vp and "상품 사실: 판매가 19,900원" in vp
                and "첫 3초 훅(그대로 또는 살려서): 3초 훅!" in vp and str(src).startswith("gemini-vision:")
                and len(sc["scenes"]) == 4 and "딱 하나" in sc["scenes"][2]["text"]
                and "구독과 좋아요" in sc["scenes"][3]["tts"])
    check("P4 _cabinet_facts·compose_script 훅/상품사실", ok2a and ok2b, f"f={f[:100]} src={src}")

    # ③ produce_video 라이트 게이트(shop_script_fit_check) — 첫 차단 재제작 / 반복 탈락 / unavailable transient
    script = {"title": "테스트 상품", "scenes": [
        {"text": "1번", "tts": "첫 장면", "image_query": "q1"},
        {"text": "2번 구분", "tts": "둘째 장면", "image_query": "q2"}]}
    rej = []
    fit_blk = {"result": "blocked", "reasons": ["대본 흐름 어긋남"], "checks": {}, "model": "gemini:x", "stage": "shop_script"}
    fit_un = {"result": "blocked", "reasons": ["판정 불가"], "checks": {}, "model": "unavailable", "stage": "shop_script"}
    j0 = {"channel": "comma", "topic": "테스트 상품", "cabinet_page_id": "pid-9", "cabinet_edit_retry": 0}
    j1 = {**j0, "cabinet_edit_retry": 1}

    def gate_call(job, fit):
        with patch.object(C, "mark_used", return_value=None), \
             patch.object(P, "compose_script", return_value=(dict(script), "test")), \
             patch.object(MT, "shop_script_fit_check", return_value=fit), \
             patch.object(C, "mark_rejected", side_effect=lambda pid, reason="": rej.append((pid, reason))):
            return P.produce_video(FakeDB(), dict(job), meeting={"result": "pass", "checks": {}})

    g0 = gate_call(j0, fit_blk)
    ok3a = (g0.get("reason") == "meeting_blocked" and g0.get("cabinet_edit_retry") is True
            and g0.get("fail_cause") == "edit_issue" and len(rej) == 0)
    g1 = gate_call(j1, fit_blk)
    ok3b = (g1.get("cabinet_edit_retry") is False and len(rej) == 1 and rej[0][0] == "pid-9"
            and rej[0][1].startswith("반복 편집 차단 — "))
    gu = gate_call(j0, fit_un)
    ok3c = (gu.get("failure_class") == "transient" and gu.get("fail_cause") == "meeting_unavailable"
            and gu.get("cabinet_edit_retry") is False and len(rej) == 1)
    check("P4 produce_video 라이트 게이트 재제작/탈락/transient", ok3a and ok3b and ok3c,
          f"g0={str(g0)[:120]} g1={str(g1)[:120]} gu={str(gu)[:120]} rej={rej}")


def test_p4_produce_edit_retry():
    """P4-8c. produce_video empty_cut·mark_fail — 편집 문제 재제작 1회·반복 탈락·비캐비넷 무변화"""
    import mw_a1_producer as P
    import mw_a1_meeting as MT
    import mw_a1_images as IMG

    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    script = {"title": "테스트 상품", "scenes": [
        {"text": "1번", "tts": "첫 장면", "image_query": "q1"},
        {"text": "2번 구분", "tts": "둘째 장면", "image_query": "q2"}]}
    fit_pass = {"result": "pass", "checks": {}, "reasons": [], "model": "gemini:x", "stage": "shop_script"}
    rej = []
    j0 = {"channel": "comma", "topic": "테스트 상품", "cabinet_page_id": "pid-9", "cabinet_edit_retry": 0}
    j1 = {**j0, "cabinet_edit_retry": 1}

    def produce(job, images):
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "v.mp4"
            mp4.write_bytes(b"0" * 4096)
            with patch.object(C, "mark_used", return_value=None), \
                 patch.object(P, "compose_script", return_value=(dict(script), "test")), \
                 patch.object(MT, "shop_script_fit_check", return_value=fit_pass), \
                 patch.object(IMG, "ensure_scene_images", return_value=images), \
                 patch.object(IMG, "verify_scene_images", return_value=images), \
                 patch.object(IMG, "check_scene_duplicates", return_value=[]), \
                 patch.object(P, "render_video", return_value=(mp4, {}, {}, "", images)), \
                 patch.object(P, "ffprobe_duration", return_value=18.0), \
                 patch.object(P, "record_tts_calib", return_value=None), \
                 patch.object(P, "make_thumbnail", return_value=mp4), \
                 patch.object(P, "upload_to_storage", return_value="https://example.com/v.mp4"), \
                 patch.object(P, "audit_video", return_value={"overall": "fail", "model": "test"}), \
                 patch.object(C, "mark_rejected", side_effect=lambda pid, reason="": rej.append((pid, reason))):
                return P.produce_video(FakeDB(), dict(job), meeting={"result": "pass", "checks": {}})

    # ① empty_cut — 첫 실패→재제작 예약(True·탈락 없음) / 반복 실패→탈락(False)
    empty_imgs = [{"path": "/no/such/file.jpg", "source": "pool", "match": "custom_ok", "custom": True}] * 2
    ec0 = produce(j0, empty_imgs)
    okA = (ec0.get("reason") == "empty_cut" and ec0.get("cabinet_edit_retry") is True
           and ec0.get("fail_cause") == "edit_issue" and len(rej) == 0)
    ec1 = produce(j1, empty_imgs)
    okB = (ec1.get("cabinet_edit_retry") is False and ec1.get("fail_cause") == "empty_cut"
           and len(rej) == 1 and rej[0][0] == "pid-9" and "empty_cut" in rej[0][1])
    check("P4 empty_cut 재제작 1회/반복 탈락", okA and okB,
          f"ec0={str(ec0)[:140]} ec1={str(ec1)[:140]} rej={rej}")

    # ② mark_fail — 캐비넷 재제작 1회/반복 탈락 · 비캐비넷은 동작 변화 0(cabinet_edit_retry=False·fail_cause 유지)
    with tempfile.TemporaryDirectory() as td2:
        seen = []
        for i in range(2):
            p = Path(td2) / ("s%d.jpg" % i)
            p.write_bytes(b"\xff\xd8\xff" + b"0" * 5000)
            seen.append({"path": str(p), "source": "pool", "match": "custom_ok", "custom": True})
        m0 = produce(j0, seen)
        okC = (m0.get("reason") == "mark_fail" and m0.get("cabinet_edit_retry") is True
               and m0.get("fail_cause") == "edit_issue" and len(rej) == 1)
        m1 = produce(j1, seen)
        okD = (m1.get("cabinet_edit_retry") is False and m1.get("fail_cause") == "mark_fail"
               and len(rej) == 2 and "mark_fail" in rej[1][1])
        mn = produce({"channel": "comma", "topic": "테스트 상품"}, seen)
        okE = (mn.get("reason") == "mark_fail" and mn.get("cabinet_edit_retry") is False
               and mn.get("fail_cause") == "mark_fail" and len(rej) == 2)
    check("P4 mark_fail 재제작 1회/반복 탈락/비캐비넷 무변화", okC and okD and okE,
          f"m0={str(m0)[:120]} m1={str(m1)[:120]} mn={str(mn)[:120]} rej={rej}")


def test_commerce_mode_affiliate():
    """14. 2026-12-24 CF — COMMERCE_MODE=affiliate: 국내(comma) 마진 25% 검사 skip·가격 변동은 유지·스냅샷 기록"""
    row = {"title": "제휴 테스트 상품", "link": "https://www.coupang.com/vp/products/1",
           "price": 10000, "cost": 10000, "channel": "comma"}     # 제휴 행: 원가 칸=배송비 포함 실제 구매가
    row_resale = {"title": "사입 테스트 상품", "link": "https://example.com/product",
                  "price": 10000, "cost": 8200, "channel": "comma"}

    def wrap(tool, data):
        return {"ok": True, "tool": tool, "data": data, "error": None, "needs_login": False, "elapsed_s": 0.1}

    def nav(price, items=None, title="제휴 테스트 상품", link="https://www.coupang.com/vp/products/1"):
        def _tool(name, params):
            if name == "naver_shopping_search":
                its = items if items is not None else [
                    {"title": title, "link": link, "price": price,
                     "prices": [price], "shipping_fee": 0, "rating": None, "review_count": None,
                     "purchase_count": None, "image_url": ""}]
                return wrap(name, {"keyword": title, "items": its, "checked_at": "2026-12-24T04:00:00"})
            return None
        return _tool

    with patch.dict(os.environ, {"COMMERCE_MODE": "affiliate"}):
        f = C.row_to_job_fields({**row, "page_id": "pid-aff", "channel_label": "국내(쉼표의자리)",
                                 "summary": "", "demand": "", "margin_rate": 3.0, "shipping_raw": "",
                                 "detail_raw": "", "hook": "", "valid_until": "2026-12-31"}, ["/x/1.jpg"])
        ok_snap = f.get("commerce_mode") == "affiliate"
        r_ok = C.recheck_price_stock(row, tool=nav(9500))          # 가격 -5% · 마진 0% → 제휴는 마진 검사 skip → ok
        r_up = C.recheck_price_stock(row, tool=nav(12000))         # 가격 +20% → 가격 변동 탈락 유지
        r_unc = C.recheck_price_stock(row, tool=nav(0, items=[]))  # 매칭 0 → 국내 uncertain 통과 유지
        r_resale_row = C.recheck_price_stock(row_resale, tool=nav(9500, title="사입 테스트 상품", link="https://example.com/product"))

    r_resale_mode = C.recheck_price_stock(row_resale, tool=nav(9500, title="사입 테스트 상품", link="https://example.com/product"))   # env resale(고정) → 마진 13.7% → 탈락(기존)
    ok = (ok_snap
          and r_ok.get("ok") is True and r_ok.get("verdict") == "ok" and r_ok.get("observed_price") == 9500
          and r_up.get("verdict") == "price_changed" and "가격 변동" in (r_up.get("reason") or "")
          and r_unc.get("ok") is True and r_unc.get("match_confidence") == "uncertain"
          and r_resale_row.get("ok") is True and r_resale_row.get("verdict") == "ok"
          and r_resale_row.get("match_confidence") == "certain" and abs((r_resale_row.get("margin_rate_new") or 0) - 13.7) < 0.2
          and r_resale_mode.get("verdict") == "price_changed" and "마진율" in (r_resale_mode.get("reason") or ""))
    check("commerce_mode_affiliate", ok,
          f"snap={ok_snap} ok={r_ok.get('verdict')} up={r_up.get('verdict')} unc={r_unc.get('verdict')}/{r_unc.get('match_confidence')} resale={r_resale_mode.get('verdict')}")


def test_cabinet_parse_v11():
    """CAB-1 v1.1 — 상세 정보 구조화 파싱 실전 픽스처 + 잡음 차단 + spec_label 표시 (2026-12-28)"""
    # ① 실전 원문 — 한 줄 슬래시(리빙박스 · 요가매트)
    slash_box = ("선택 옵션: 화이트 × M × 4개 / 실판매가 11,900원 / 스펙: PP 재질, 불투명, 뚜껑형, 손잡이 있음, 바퀴 없음 / "
                 "고시 원산지: 대한민국 / 제휴: 쿠팡 파트너스(수수료율 표시 N%로 구체 율 미확인) / "
                 "[입고검증 6/6 PASS] 판매처=OK(coupang.com) · 옵션일치=4/4(화이트 × M × 4개) · 해상도=OK(1024x1024) · "
                 "실판매가=11,900원(화이트 × M × 4개) · 원산지/스펙=OK · 중복=0")
    r = C.parse_detail(slash_box)
    check("CAB-1 v1.1 한 줄 슬래시(리빙박스) → 5 스펙 · 잡음 0",
          r["specs"] == ["PP 재질", "불투명", "뚜껑형", "손잡이 있음", "바퀴 없음"]
          and r["selling_points"] == [] and r["cautions"] == [], str(r["specs"]))

    slash_mat = ("선택 옵션: 네이비 × 1830x610x20mm × 1개 / 실판매가 14,490원 / 스펙: NBR 재질, 두께 20mm, 1830x610mm, 스트랩 포함 / "
                 "고시 원산지: 중국 / 제휴: 쿠팡 파트너스(수수료율 표시 N%로 구체 율 미확인) / [입고검증 6/6 PASS] x")
    r = C.parse_detail(slash_mat)
    check("CAB-1 v1.1 한 줄 슬래시(요가매트) → 4 스펙",
          r["specs"] == ["NBR 재질", "두께 20mm", "1830x610mm", "스트랩 포함"], str(r["specs"]))

    # ② 실전 원문 — 문장형(우산 · 폼롤러)
    sent_umb = ("제휴용(쿠팡 파트너스). 선택 옵션: 블랙(성인용) 1개. 실판매가 15,900원. 스펙: 3단 자동우산+커버 세트, 성인용, "
                "NY 심플로고 레터링, 살대 약 55cm, 펼친 너비 약 110cm, 접은 길이 약 40cm, 무게 약 400g. 고시 원산지: 중국. "
                "[입고검증 6/6 PASS] 판매처=OK(coupang.com) · 옵션일치=4/4(블랙) · 실판매가=15,900원 · 원산지/스펙=OK · 중복=0")
    r = C.parse_detail(sent_umb)
    check("CAB-1 v1.1 문장형(우산) → 7 스펙 · 가격/옵션 잡음 0",
          len(r["specs"]) == 7 and "살대 약 55cm" in r["specs"] and "무게 약 400g" in r["specs"]
          and not any("15,900" in x or "선택 옵션" in x or "제휴" in x for x in r["specs"]), str(r["specs"]))

    sent_roll = ("제휴용(쿠팡 파트너스). 선택 옵션: 블루 × 91cm × 1개. 일반 표시가 31,980원(와우쿠폰 적용가 28,880원 제외, 정가 41,800원). "
                 "스펙: 길이 91cm, 원형, 경도 소프트, 재질 EVA, 지름 15cm, 운동법 매뉴얼+포스터 구성, KC 인증 해당없음. "
                 "고시 원산지: 중국, 제조자(수입자) (주)나음케어. [입고검증 6/6 PASS] 판매처=OK(coupang.com) · 중복=0")
    r = C.parse_detail(sent_roll)
    check("CAB-1 v1.1 문장형(폼롤러) → 7 스펙 · '와우쿠폰' 가격 문장 제외",
          len(r["specs"]) == 7 and "길이 91cm" in r["specs"] and "재질 EVA" in r["specs"]
          and not any("와우쿠폰" in x or "31,980" in x or "28,880" in x for x in r["specs"]), str(r["specs"]))

    # ③ 실전 원문 — 알리 문장형(트레킹폴) / 다줄(Loable · UFORU)
    ali_sent = ("제휴용(알리 SiteStripe 예상 수수료 약 7%). 선택 옵션 PRO Black S 1 piece. 일반 표시가 27,573원(원가 기준, 신규회원가 20,587원 제외, 비로그인 기준). "
                "스펙: 길이 103~135cm, 5섹션 접이식, 조인트 3개, 탄소섬유+7075 알루미늄 합금, EVA 핸들, 패키지 무게 0.576kg. 원산지 중국. "
                "갤러리 검정 폴 컷 6장 눈 확인, 이미지 800px 4장은 집 서버 mw_sourcing_browser.py 자동 추출 대기.")
    r = C.parse_detail(ali_sent)
    check("CAB-1 v1.1 알리 문장형(트레킹폴) → 6 스펙 · '원산지/갤러리/추출 대기' 잡음 0",
          len(r["specs"]) == 6 and "길이 103~135cm" in r["specs"] and "패키지 무게 0.576kg" in r["specs"]
          and not any(("원산지" in x or "갤러리" in x or "자동 추출" in x or "제휴" in x) for x in r["specs"]), str(r["specs"]))

    loable = ("제휴용(알리 SiteStripe 예상 수수료 약 7%).\n일반 표시가: 25,300원(신규회원·Elite 제외, 실제 판매 표시가)\n"
              "스펙: Filing Cabinets, 비밀번호 잠금, 철\n원산지: 중국\n이미지 800px 4장은 집 서버 mw_sourcing_browser.py 자동 추출 대기.")
    r = C.parse_detail(loable)
    check("CAB-1 v1.1 다줄(알리) → 3 스펙", r["specs"] == ["Filing Cabinets", "비밀번호 잠금", "철"], str(r["specs"]))

    uforu = ("제휴용(알리 SiteStripe 예상 수수료 약 7%).\n일반 표시가: 14,800원(신규회원·Elite 제외, 실제 판매 표시가)\n"
             "스펙: 브랜드 UFORU, Desktop, ABS+PET\n원산지: 중국\n이미지 800px 4장은 집 서버 mw_sourcing_browser.py 자동 추출 대기.")
    r = C.parse_detail(uforu)
    check("CAB-1 v1.1 다줄(UFORU · ABS+PET 보존) → 3 스펙",
          r["specs"] == ["브랜드 UFORU", "Desktop", "ABS+PET"], str(r["specs"]))

    # ④ 뮤즈 필수 1 경계 — 괄호 안 쉼표·슬래시 보존 · 공백 없는 슬래시 보존 · 숫자 사이 쉼표 보존
    edge = ("선택 옵션: 단품 / 실판매가 12,900원 / 스펙: 최대하중 15kg (건조 시, 접이식), ABS/PP, 충전/유선, 크기 1,200×600mm / "
            "고시 원산지: 중국 / 제휴: 쿠팡 파트너스(수수료율 표시 N%) / [입고검증 6/6 PASS] x")
    r = C.parse_detail(edge)
    check("CAB-1 v1.1 경계 — 괄호 안 쉼표·공백 없는 슬래시·숫자 쉼표 보존",
          r["specs"] == ["최대하중 15kg (건조 시, 접이식)", "ABS/PP", "충전/유선", "크기 1,200×600mm"], str(r["specs"]))

    # ⑤ 잡음 조각(가격 원·₩·URL·할인 %)·중복 조각 차단 · 플레이스홀더 전체값 제외
    noise = ("스펙: 40Gbps, ₩12,000, https://example.com/a.jpg, 할인 33%, 재질 스틸, 재질 스틸, 폴리에스터 92%+스판덱스 8%, "
             "확인 필요, 미확인, 무게 0.5kg / [입고검증 6/6 PASS] 판매처=OK")
    r = C.parse_detail(noise)
    check("CAB-1 v1.1 잡음(가격·URL·할인 %·중복) 차단 · 함량 % 보존",
          r["specs"] == ["40Gbps", "재질 스틸", "폴리에스터 92%+스판덱스 8%", "무게 0.5kg"], str(r["specs"]))

    # ⑥ '스펙:' 라벨 있는데 0개 → 폴백 없이 빈 스펙 + spec_label=True (제작회의 parse_empty 로 드러남)
    empty_lab = C.parse_detail("선택 옵션: 단품 / 실판매가 1,000원 / 스펙: 확인 필요, 미확인 / 고시 원산지: 중국 / [입고검증 6/6 PASS]")
    check("CAB-1 v1.1 '스펙:' 라벨 0개 → 폴백 없이 빈 스펙", empty_lab["specs"] == [], str(empty_lab["specs"]))
    check("CAB-1 v1.1 _detail_has_spec_label — 라벨 있음/없음",
          C._detail_has_spec_label(slash_box) is True and C._detail_has_spec_label("선택 옵션: x. 스펙: y.") is True
          and C._detail_has_spec_label("길이 30cm, 무게 1kg") is False)
    rows = {"page_id": "p", "channel": "comma", "channel_label": "국내(쉼표의자리)", "title": "t", "summary": "",
            "demand": "", "link": "https://www.coupang.com/vp/products/1", "price": 1000, "cost": 500, "margin_rate": 50.0,
            "shipping_raw": "배송비 무료 · 원산지 중국", "detail_raw": slash_box, "hook": "", "valid_until": "2099-01-01"}
    f = C.row_to_job_fields(rows, ["/a.jpg"])
    check("CAB-1 v1.1 row_to_job_fields product_info.spec_label=True", f["product_info"].get("spec_label") is True
          and len(f["product_info"]["specs"]) == 5)
    f0 = C.row_to_job_fields({**rows, "detail_raw": "길이 30cm, 무게 1kg"}, ["/a.jpg"])
    check("CAB-1 v1.1 라벨 없는 행 product_info.spec_label=False", f0["product_info"].get("spec_label") is False)

    # ⑦ 2026-12-28 CAB-1 v1.2 — 가운데점('·') 구분 한 줄 · 공백 없는 '/' 라벨 구간도 자른다 (값 안 ABS/PP·냉·온 보존)
    dot_box = ("선택 옵션: 화이트 × M × 4개 · 실판매가 11,900원 · 스펙: PP 재질, 불투명, 뚜껑형, 손잡이 있음, 바퀴 없음 · "
               "고시 원산지: 대한민국 · 제휴: 쿠팡 파트너스(수수료율 3%) · [입고검증 6/6 PASS] x")
    r = C.parse_detail(dot_box)
    check("CAB-1 v1.2 가운데점(·) 한 줄 → 5 스펙 · 제휴 문장에 묻히지 않음",
          r["specs"] == ["PP 재질", "불투명", "뚜껑형", "손잡이 있음", "바퀴 없음"] and C._detail_has_spec_label(dot_box) is True,
          str(r["specs"]))
    noslash_box = "선택옵션/스펙: PP 재질, 불투명/제휴: 쿠팡 파트너스(수수료율 3%)/[입고검증 6/6 PASS] x"
    r = C.parse_detail(noslash_box)
    check("CAB-1 v1.2 공백 없는 '/' 라벨 구간 → 2 스펙",
          r["specs"] == ["PP 재질", "불투명"] and C._detail_has_spec_label(noslash_box) is True, str(r["specs"]))
    keep_box = ("스펙: 최대하중 15kg (건조 시, 접이식) · ABS/PP · 충전/유선 · 크기 1,200×600mm · "
                "고시 원산지: 중국 · 제휴: 쿠팡 파트너스(수수료율 3%)")
    r = C.parse_detail(keep_box)
    check("CAB-1 v1.2 값 안 공백 없는 슬래시(ABS/PP·충전/유선) 보존",
          r["specs"] == ["최대하중 15kg (건조 시, 접이식)", "ABS/PP", "충전/유선", "크기 1,200×600mm"], str(r["specs"]))
    list_box = "스펙: PP 재질 · 불투명 · 뚜껑형 · 손잡이 있음 · 바퀴 없음 / 고시 원산지: 대한민국"
    r = C.parse_detail(list_box)
    check("CAB-1 v1.2 스펙 값 나열의 가운데점(·)은 조각 구분 유지",
          r["specs"] == ["PP 재질", "불투명", "뚜껑형", "손잡이 있음", "바퀴 없음"], str(r["specs"]))


def main():
    tests = [
        test_ready_filter_query,
        test_parse_page,
        test_valid_until_filter,
        test_recent_duplicates,
        test_recent_duplicates_restockable_reject,
        test_mark_used,
        test_mark_rejected,
        test_parse_shipping_detail,
        test_cabinet_parse_v11,
        test_row_to_job_fields,
        test_download_images,
        test_download_images_filename_unique,
        test_image_error_kinds,
        test_recheck_price_stock,
        test_tool_payload_unit,
        test_checkout,
        test_cabinet_mode,
        test_p3_cabinet_production,
        test_p3_cabinet_production_meta,
        test_p4_meeting_cabinet_and_fit,
        test_p4_producer_prompt_and_gate,
        test_p4_produce_edit_retry,
        test_commerce_mode_affiliate,
    ]

    for test in tests:
        try:
            test()
        except Exception as e:
            check(f"{test.__doc__}", False, f"{type(e).__name__}: {e}")

    if fails:
        print(f"FAIL ({len(fails)}건, 통과 {passed}/{total})")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print(f"SELFCHECK OK {passed}/{total}")
    sys.exit(0)

if __name__ == "__main__":
    main()
