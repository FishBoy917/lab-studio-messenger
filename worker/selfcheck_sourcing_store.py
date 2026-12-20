# -*- coding: utf-8 -*-
"""selfcheck_sourcing_store.py — 모아 직접 소싱 저장 모듈 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_sourcing_store.py` 로 실행한다.
- validate_product 검증 케이스 (통과 3건, 실패 5건)
- SQL 빌드 검증
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import json
import os
import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sourcing_store as S  # noqa: E402

fails = []
tc = []  # test case names


def check(name, ok, detail=""):
    tc.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# 통과 케이스
valid_product = {
    "channel": "comma",
    "slug": "valid-product-123",
    "title": "유효한 상품",
    "category": "올리브영 뷰티",
    "subtitle": "부제목",
    "price": 10000,
    "cost": 8000,
    "shipping_fee": 2500,
    "shipping_days": "3일 이내",
    "origin": "국내",
    "specs": ["규격1", "규격2"],
    "selling_points": ["장점1", "장점2", "장점3"],
    "cautions": ["주의1"],
    "images": ["hub-img/selfcheck_valid1.jpg", "hub-img/selfcheck_valid2.jpg"],
    "affiliate_url": "https://example.com/product",
    "affiliate_platform": "coupang",
    "sourcing_evidence": {"source": "네이버", "price": 8000}
}

# 실패 케이스들
invalid_cases = [
    ({"images": ["hub-img/selfcheck_small.jpg", "hub-img/selfcheck_valid2.jpg"]}, "image_file:hub-img/selfcheck_small.jpg", "3,999B"),
    ({"category": ""}, "category", "빈값"),
    ({"category": "잘못된 카테고리"}, "category_not_allowed", "잘못된 카테고리"),
    ({"cost": None}, "cost", "None"),
    ({"price": None}, "price", "None"),
    ({"cost": 12000, "price": 10000}, "cost>price", "12000>10000"),
    ({"cost": 10000, "price": 10000}, "cost==price", "10000==10000"),
    ({"selling_points": ["점1", "점2"]}, "selling_points", "2개"),
    ({"shipping_days": ""}, "shipping_days", "빈값"),
    ({"slug": "Invalid-Slug"}, "slug", "대문자"),
    ({"title": "x" * 241}, "title", "241자"),
]

# 임시 이미지 파일 생성 (검증용)
test_img_dir = Path("hub-img")
test_img_dir.mkdir(exist_ok=True)
(test_img_dir / "selfcheck_valid1.jpg").write_bytes(b"x" * 5000)
(test_img_dir / "selfcheck_valid2.jpg").write_bytes(b"x" * 5000)
(test_img_dir / "selfcheck_small.jpg").write_bytes(b"x" * 3999)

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

    # 3. 추가 통과 케이스
    # 카테고리 별칭 통과 케이스
    alias_case = valid_product.copy()
    alias_case.update({"category": "뷰티"})
    alias_result = S.validate_product(alias_case, ".")
    check("alias_category", alias_result["ok"] and alias_result["normalized"]["category"] == "올리브영 뷰티")

    affiliate_case = valid_product.copy()
    affiliate_case.update({"cost": 10000, "price": 10000, "margin_mode": "affiliate"})
    aff_result = S.validate_product(affiliate_case, ".")
    check("affiliate_cost==price", aff_result["ok"] and not aff_result["missing"], 
          f"missing: {aff_result.get('missing')}")

    none_subtitle_case = valid_product.copy()
    none_subtitle_case.update({"subtitle": None})
    none_result = S.validate_product(none_subtitle_case, ".")
    check("none_subtitle", none_result["ok"] and not none_result["missing"], 
          f"missing: {none_result.get('missing')}")

    # 4. SQL 빌드 검증
    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return [{"id": "1", "slug": "test", "detail_status": "full", "cost": 1000}]

    db = FakeDB()
    upsert_result = S.upsert_commerce_product(db, valid_product, ".")
    check("upsert_sql", upsert_result["ok"] and upsert_result["saved"], 
          f"upsert 실패: {upsert_result.get('error')}")
    check("upsert_sql_insert", any("INSERT INTO public.commerce_products" in s for s in db.sqls))
    check("upsert_sql_category", any("category" in s for s in db.sqls))
    check("upsert_sql_excluded", any("EXCLUDED.category" in s for s in db.sqls))
    
    # 채널별 허용 카테고리 확인
    from mw_channel_config import sourcing_categories
    check("commafinds_categories", sourcing_categories("commafinds") == ("캠핑/아웃도어", "차량/바이크"))
    check("comma_categories", sourcing_categories("comma") == ("올리브영 뷰티", "반려견/반려동물"))
    check("upsert_sql_update", any("ON CONFLICT (slug) DO UPDATE" in s for s in db.sqls))

    get_result = S.get_product_by_slug(db, "test")
    check("get_by_slug", get_result and get_result["slug"] == "test")
    check("get_by_sql_where", any("WHERE slug =" in s for s in db.sqls))

except Exception as e:
    check("run", False, f"{type(e).__name__}: {e}")

# 임시 이미지 파일 정리
for img in test_img_dir.glob("selfcheck_*.jpg"):
    img.unlink()
if not any(test_img_dir.iterdir()):  # 디렉토리가 비었을 때만 삭제
    test_img_dir.rmdir()

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(tc) - len(fails)}/{len(tc)}")
