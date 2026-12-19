# -*- coding: utf-8 -*-
"""selfcheck_sourcing_store.py — 모아 직접 소싱 저장 모듈 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_sourcing_store.py` 로 실행한다.
- validate_product 검증 케이스 (통과 1건, 실패 7건)
- SQL 빌드 검증
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sourcing_store as S  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 통과 케이스
valid_product = {
    "channel": "comma",
    "slug": "valid-product-123",
    "title": "유효한 상품",
    "subtitle": "부제목",
    "price": 10000,
    "cost": 8000,
    "shipping_fee": 2500,
    "shipping_days": "3일 이내",
    "origin": "국내",
    "specs": ["규격1", "규격2"],
    "selling_points": ["장점1", "장점2", "장점3"],
    "cautions": ["주의1"],
    "images": ["hub-img/valid1.jpg", "hub-img/valid2.jpg"],
    "affiliate_url": "https://example.com/product",
    "affiliate_platform": "coupang",
    "sourcing_evidence": {"source": "네이버", "price": 8000}
}

# 실패 케이스들
invalid_cases = [
    ({"images": ["hub-img/single.jpg"]}, "images", "1컷"),
    ({"images": ["hub-img/small.jpg"]}, "image_file:hub-img/small.jpg", "3,999B"),
    ({"cost": None}, "cost", "None"),
    ({"price": None}, "price", "None"),
    ({"cost": 12000, "price": 10000}, "cost>price", "12000>10000"),
    ({"cost": 10000, "price": 10000}, "cost==price", "10000==10000"),
    ({"cost": 10000, "price": 10000, "margin_mode": "affiliate"}, "cost==price", "affiliate 허용"),
    ({"selling_points": ["점1", "점2"]}, "selling_points", "2개"),
    ({"shipping_days": ""}, "shipping_days", "빈값"),
    ({"slug": "Invalid-Slug"}, "slug", "대문자"),
    ({"title": "x" * 241}, "title", "241자"),
    ({"subtitle": None}, "subtitle", "None 통과"),
]

# 임시 이미지 파일 생성 (검증용)
test_img_dir = Path("hub-img")
test_img_dir.mkdir(exist_ok=True)
for i in [1, 2]:
    (test_img_dir / f"valid{i}.jpg").write_bytes(b"x" * 5000)
(test_img_dir / "single.jpg").write_bytes(b"x" * 5000)

try:
    # 1. 통과 케이스 검증
    valid_result = S.validate_product(valid_product, ".")
    check("valid_case", valid_result["ok"] and not valid_result["missing"], 
          f"missing: {valid_result.get('missing')}")

    # 2. 실패 케이스들 검증
    for case, field, reason in invalid_cases:
        invalid = valid_product.copy()
        invalid.update(case)
        result = S.validate_product(invalid, ".")
        check(f"invalid_{field}", not result["ok"] and field in result["missing"], 
              f"{reason} 통과됨: {result.get('missing')}")

    # 3. SQL 빌드 검증 (예외 없이 실행되는지)
    class FakeDB:
        def q(self, sql):
            return [{"id": "1", "slug": "test", "detail_status": "full", "cost": 1000}]

    upsert_result = S.upsert_commerce_product(FakeDB(), valid_product, ".")
    check("upsert_sql", upsert_result["ok"] and upsert_result["saved"], 
          f"upsert 실패: {upsert_result.get('error')}")

    # 4. get_product_by_slug 기본 동작
    get_result = S.get_product_by_slug(FakeDB(), "test")
    check("get_by_slug", get_result and get_result["slug"] == "test")

except Exception as e:
    check("run", False, f"{type(e).__name__}: {e}")

# 임시 이미지 파일 정리
for img in test_img_dir.glob("*.jpg"):
    img.unlink()
test_img_dir.rmdir()

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
total_tests = 1 + len(invalid_cases)  # valid_case + invalid_cases
print(f"SELFCHECK OK {total_tests - len(fails)}/{total_tests}")
