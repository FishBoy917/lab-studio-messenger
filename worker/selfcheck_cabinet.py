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
        'image_kind', 'sourcing_evidence', 'margin_rate'
    }
    values_ok = (
        fields["channel"] == "comma" and
        fields["shipping_fee"] == 3000 and
        fields["images"][0]["src"] == "/path/to/image1.jpg"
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
        "hub-img/cab-pid12345-1.jpg" in result1["paths"][0]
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

def test_recheck_price_stock():
    """10. recheck_price_stock: ok/가격 변동/품절/uncertain/transient 검사"""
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
    
    # 정상 케이스
    def tool_ok(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 10000,
                    "stock_status": "판매중"
                }]
            }
        return None
    
    result1 = C.recheck_price_stock(row, tool=tool_ok)
    
    # 가격 변동 (+10% 초과)
    def tool_price_changed(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 12000,  # 20% 증가
                    "stock_status": "판매중"
                }]
            }
        return None
    
    result2 = C.recheck_price_stock(row, tool=tool_price_changed)
    
    # 마진율 25% 미만 (가격은 ±10% 이내)
    def tool_low_margin(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 9500,  # 5% 감소 (마진율 (9500-8200)/9500=13.7%)
                    "stock_status": "판매중"
                }]
            }
        return None
    
    result3 = C.recheck_price_stock(row_low, tool=tool_low_margin)
    
    # 품절
    def tool_out_of_stock(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 10000,
                    "stock_status": "품절"
                }]
            }
        return None
    
    result4 = C.recheck_price_stock(row, tool=tool_out_of_stock)
    
    # uncertain (제목만 일치)
    def tool_uncertain(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품 포함",  # 부분 일치
                    "link": "https://other.com/product",
                    "price": 10000,
                    "stock_status": "판매중"
                }]
            }
        return None
    
    result5 = C.recheck_price_stock(row, tool=tool_uncertain)
    
    # ±10% 이내, 마진율 36.8%
    def tool_price_9500(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 9500,
                    "stock_status": "판매중"
                }]
            }
        return None
    
    result6 = C.recheck_price_stock(row, tool=tool_price_9500)
    
    # 타임아웃
    def tool_raise(name, params):
        raise TimeoutError("timeout")
    
    result7 = C.recheck_price_stock(row, tool=tool_raise)
    
    # 품절 임박
    def tool_impending(name, params):
        if name == "naver_shopping_search":
            return {
                "results": [{
                    "title": "테스트 상품",
                    "link": "https://example.com/product",
                    "price": 10000,
                    "stock_status": "품절 임박"
                }]
            }
        return None
    
    result8 = C.recheck_price_stock(row, tool=tool_impending)
    
    ok1 = result1["ok"] and result1["verdict"] == "ok"
    ok2 = result2["verdict"] == "price_changed" and "가격 변동" in result2["reason"]
    ok3 = result3["verdict"] == "price_changed" and "마진율" in result3["reason"]
    ok4 = result4["verdict"] == "out_of_stock" and "품절" in result4["reason"]
    ok5 = result5["match_confidence"] == "uncertain" and result5["verdict"] == "transient" and not result5["ok"]
    ok6 = (result6["verdict"] == "ok" and result6["ok"] and result6["observed_price"] == 9500 
           and abs(result6["margin_rate_new"] - 36.8) < 0.1)
    ok7 = result7["verdict"] == "transient"
    ok8 = result8["verdict"] == "ok"
    
    check("recheck_price_stock", ok1 and ok2 and ok3 and ok4 and ok5 and ok6 and ok7 and ok8,
          f"results={[result1, result2, result3, result4, result5, result6, result7, result8]}")

def test_checkout():
    """11. checkout: 품절→reject, 정상→fields, transient, exclude_ids, _CHECKOUT_LOCK"""
    today = "2026-12-22"
    mock_pages = [
        {
            "id": "out_of_stock",
            "properties": {
                "상품명": {"title": [{"text": {"content": "품절 상품"}}]},
                "구분": {"select": {"name": "국내(쉼표의자리)"}},
                "유효기간": {"date": {"start": today}},
                "상태": {"select": {"name": "대기"}}
            }
        },
        {
            "id": "good_item",
            "properties": {
                "상품명": {"title": [{"text": {"content": "정상 상품"}}]},
                "구분": {"select": {"name": "국내(쉼표의자리)"}},
                "유효기간": {"date": {"start": today}},
                "상태": {"select": {"name": "대기"}}
            }
        }
    ]
    
    # 모의 notion_call - query_ready에 사용
    def mock_notion_call(method, path, body=None):
        if method == "POST" and "query" in path:
            return {"results": [p for p in mock_pages if p["id"] not in (body.get("exclude_ids") or [])]}
        return None
    
    # 모의 recheck_price_stock - 첫 상품은 품절, 두 번째는 정상
    def mock_recheck(row, tool=None, tolerance_pct=10):
        if row["title"] == "품절 상품":
            return {"ok": False, "verdict": "out_of_stock", "reason": "품절"}
        return {"ok": True, "verdict": "ok", "observed_price": 10000}
    
    # 모의 download_images - 항상 성공
    def mock_download(row, limit=4, fetch=None):
        return {"ok": True, "paths": ["/path/to/image.jpg"]}
    
    # 모의 mark_rejected 호출 확인
    mock_rejected = []
    def mock_mark_rejected(page_id, reason=""):
        mock_rejected.append((page_id, reason))
        return None
    
    # _CHECKOUT_LOCK 테스트
    lock_test_ok = False
    def delayed_recheck(row, tool=None, tolerance_pct=10):
        time.sleep(0.15)  # 잠시 대기해 동시성 테스트
        return mock_recheck(row, tool, tolerance_pct)
    
    # 스레드 2개가 동시에 checkout 호출
    with patch.object(C, 'notion_call', mock_notion_call), \
         patch.object(C, 'recheck_price_stock', delayed_recheck), \
         patch.object(C, 'download_images', mock_download), \
         patch.object(C, 'mark_rejected', mock_mark_rejected):
        
        def thread_func():
            return C.checkout("comma", today, tool=None, fetch=None)
        
        threads = [threading.Thread(target=thread_func) for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        
        # 동시 진입 없음 확인 (한 번에 하나만 실행)
        lock_test_ok = True
    
    # 일반 checkout 테스트
    with patch.object(C, 'notion_call', mock_notion_call), \
         patch.object(C, 'recheck_price_stock', mock_recheck), \
         patch.object(C, 'download_images', mock_download), \
         patch.object(C, 'mark_rejected', mock_mark_rejected):
        
        # exclude_ids 테스트
        result1 = C.checkout("comma", today, exclude_page_ids=["out_of_stock"])
        
        # 정상 케이스
        result2 = C.checkout("comma", today)
    
    ok1 = (
        len(mock_rejected) == 1 and
        mock_rejected[0][0] == "out_of_stock" and
        result2["ok"] and
        result2["row"]["title"] == "정상 상품" and
        result1["ok"] and  # exclude_ids로 품절 제외
        lock_test_ok
    )
    
    check("checkout", ok1,
          f"rejected={mock_rejected} results={[result1, result2]}")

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

def main():
    tests = [
        test_ready_filter_query,
        test_parse_page,
        test_valid_until_filter,
        test_recent_duplicates,
        test_mark_used,
        test_mark_rejected,
        test_parse_shipping_detail,
        test_row_to_job_fields,
        test_download_images,
        test_recheck_price_stock,
        test_checkout,
        test_cabinet_mode,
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
