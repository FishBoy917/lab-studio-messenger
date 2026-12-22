# -*- coding: utf-8 -*-
"""selfcheck_shorts_resale.py — 사입 불가 4분류 확장 + 상품판매쇼츠/상품안내쇼츠 구분 + '확인 필요' 잔재 검증 (2026-12-22)

DB·네트워크·외부패키지 없이 `python selfcheck_shorts_resale.py` 로 실행한다.
- 사입 불가 4분류(상온식품·음료 / 반려동물_사료·간식 / KC인증·전열·유아 / 파손·고위험_화장품) 차단 + 기존 4분류 유지
- 오탐 예외(RESALE_EXCLUDE_ALLOW) 통과
- validate_shorts_payload: sale / guide 공통·유형별 판정, usage_guide 누락·면책 금지
- mw_sourcing_store.validate_product: shorts_type 기본 sale 하위 호환, guide usage_guide 필수, sourcing_evidence 저장
- mw_routine_handlers.py 'or "확인 필요"' 잔재 0건
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import inspect
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_channel_config as C  # noqa: E402
import mw_sourcing_store as S  # noqa: E402

fails = []
tc = []


def check(name, ok, detail=""):
    tc.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ================================================================ 1) 사입 불가 품목 4분류 확장
OLD_CATS = ("신선·냉동식품", "의약품·건기식", "주류·담배", "통관금지·위험물")
NEW_CATS = ("상온식품·음료", "반려동물_사료·간식", "KC인증·전열·유아", "파손·고위험_화장품")
check("cats_old_kept", all(c in C.RESALE_EXCLUDE_KEYWORDS for c in OLD_CATS), str(list(C.RESALE_EXCLUDE_KEYWORDS)))
check("cats_new_added", all(c in C.RESALE_EXCLUDE_KEYWORDS for c in NEW_CATS), str(list(C.RESALE_EXCLUDE_KEYWORDS)))

BLOCK_SAMPLES = {
    "신선·냉동식품": ["과메기", "김치", "생선"],
    "의약품·건기식": ["감기약", "비타민", "홍삼"],
    "주류·담배": ["와인", "소주", "담배"],
    "통관금지·위험물": ["가품", "부탄", "보조배터리"],
    "상온식품·음료": ["과자", "컵라면", "아메리카노 원두", "참치캔", "고추장", "쌀", "견과류", "식용유"],
    "반려동물_사료·간식": ["강아지 사료", "고양이사료", "펫간식", "츄르", "개껌", "캣닙"],
    "KC인증·전열·유아": ["전기장판", "헤어드라이기", "멀티탭", "전기포트", "충전기", "젖병", "유모차", "장난감"],
    "파손·고위험_화장품": ["유리컵", "유리병", "전신거울", "냉장고", "세탁기", "향수", "립스틱", "선크림", "마스크팩", "TV"],
}
for cat, words in BLOCK_SAMPLES.items():
    for w in words:
        hit = C.resale_exclude_match(w)
        check(f"block:{cat}:{w}", hit.startswith(cat + ":"), f"hit={hit!r}")

# 오탐 예외 — 통과해야 한다
ALLOW_SAMPLES = [
    "커피머신", "커피포트", "커피그라인더", "커피메이커", "원두분쇄기", "빵칼", "라면포트",
    "식용유통", "양념통", "소스통", "티백보관함", "쌀통", "밀폐용기", "커피잔",
    "사료통", "사료그릇", "간식통", "간식주머니", "간식볼", "강아지 장난감", "고양이 장난감",
    "냉장고 정리함", "냉동실 정리함", "와인잔", "소주잔", "보조거울",
]
for w in ALLOW_SAMPLES:
    hit = C.resale_exclude_match(w)
    check(f"allow:{w}", hit == "", f"hit={hit!r}")
check("allow_mixed_title", C.resale_exclude_match("커피그라인더 원두분쇄기") == "")
check("block_mixed_title", C.resale_exclude_match("유리컵 커피머신 세트").startswith("파손·고위험_화장품:"))

# ================================================================ 2) 상품판매쇼츠(sale) / 상품안내쇼츠(guide)
check("shorts_types", C.SHORTS_TYPES == ("sale", "guide"), str(C.SHORTS_TYPES))
check("shorts_labels", C.SHORTS_TYPE_LABELS.get("sale") == "상품판매쇼츠" and C.SHORTS_TYPE_LABELS.get("guide") == "상품안내쇼츠")
check("common_req", C.SHORTS_COMMON_REQ.get("min_images") == 2 and C.SHORTS_COMMON_REQ.get("require_specs") is True
      and C.SHORTS_COMMON_REQ.get("crop_mode") == "pad_full", str(C.SHORTS_COMMON_REQ))

sale_payload = {
    "title": "차량용 무선 청소기", "subtitle": "미니 핸디 청소기", "category": "차량/바이크",
    "images": ["hub-img/a.jpg", "hub-img/b.jpg", "hub-img/c.jpg", "hub-img/d.jpg"],
    "specs": ["무게 1.2kg", "배터리 사용 60분", "흡입력 150W"],
    "cost": 8000, "origin": "중국", "shipping_days": "3일 이내",
    "cautions": ["습기 주의", "충격 주의"], "crop_mode": "pad_full",
}
r = C.validate_shorts_payload("sale", sale_payload)
check("sale_ok", r["ok"] and r["shorts_type"] == "sale" and not r["missing"], str(r))

for field, patch in (
    ("images", {"images": ["a"]}),
    ("specs", {"specs": ["무게 1.2kg", "배터리 60분"]}),
    ("specs_placeholder", {"specs": ["무게 1.2kg", "배터리 60분", "재질 확인 필요"]}),
    ("specs_copy", {"specs": ["가격: 19000원", "무게 1.2kg", "배터리 60분"]}),
    ("cost", {"cost": None}),
    ("origin", {"origin": ""}),
    ("origin_placeholder", {"origin": "확인 필요"}),
    ("shipping_days", {"shipping_days": ""}),
    ("shipping_days_not_real", {"shipping_days": "빠른 편"}),
    ("cautions", {"cautions": ["습기 주의"]}),
    ("cautions_placeholder", {"cautions": ["습기 주의", "AI 생성 이미지"]}),
    ("crop_mode", {"crop_mode": "crop"}),
):
    p = dict(sale_payload)
    p.update(patch)
    rr = C.validate_shorts_payload("sale", p)
    key = field.split("_")[0] if field.startswith(("specs_", "origin_", "shipping_days_", "cautions_")) else field
    if field == "shipping_days_not_real":
        ok = (not rr["ok"]) and ("shipping_days:not_real" in rr["missing"])
    elif field == "specs_copy":
        ok = (not rr["ok"]) and ("specs" in rr["missing"])
    else:
        ok = (not rr["ok"]) and any(m == key or m.startswith(key + ":") for m in rr["missing"])
    check(f"sale_missing:{field}", ok, str(rr["missing"]))

r = C.validate_shorts_payload("sale", {**sale_payload, "title": "카라멜 팝콘 과자"})
check("sale_resale_blocked", (not r["ok"]) and any(m.startswith("resale_excluded:") for m in r["missing"]), str(r["missing"]))
r = C.validate_shorts_payload("sale", {**sale_payload, "title": "강아지 사료"})
check("sale_resale_blocked_pet", (not r["ok"]) and any(m.startswith("resale_excluded:반려동물") for m in r["missing"]), str(r["missing"]))

guide_common = {k: sale_payload[k] for k in ("title", "subtitle", "category", "images", "specs")}
r = C.validate_shorts_payload("guide", {**guide_common, "usage_guide": "현관문 손잡이에 걸어 두고 손 소독제를 눌러 씁니다"})
check("guide_ok_without_cost", r["ok"] and r["shorts_type"] == "guide" and not r["missing"], str(r))
r = C.validate_shorts_payload("guide", {**guide_common, "usage_guide": ["주방 벽면에 붙여 사용", "차량 컵홀더에 끼워 사용"]})
check("guide_ok_list", r["ok"], str(r))
r = C.validate_shorts_payload("guide", guide_common)
check("guide_missing_usage_guide", (not r["ok"]) and "usage_guide" in r["missing"], str(r["missing"]))
r = C.validate_shorts_payload("guide", {**guide_common, "usage_guide": [""]})
check("guide_blank_usage_guide", (not r["ok"]) and "usage_guide" in r["missing"], str(r["missing"]))
r = C.validate_shorts_payload("guide", {**guide_common, "usage_guide": "확인 필요"})
check("guide_placeholder_usage_guide", (not r["ok"]) and any(m.startswith("usage_guide:placeholder:") for m in r["missing"]), str(r["missing"]))
r = C.validate_shorts_payload("guide", {**guide_common, "images": ["a"], "usage_guide": "주방에서 사용"})
check("guide_missing_images", (not r["ok"]) and "images" in r["missing"], str(r["missing"]))
r = C.validate_shorts_payload("guide", {**guide_common, "specs": ["무게 1.2kg", "배터리 60분"], "usage_guide": "주방에서 사용"})
check("guide_missing_specs", (not r["ok"]) and "specs" in r["missing"], str(r["missing"]))
r = C.validate_shorts_payload("other", sale_payload)
check("bad_shorts_type", (not r["ok"]) and "shorts_type" in r["missing"], str(r["missing"]))
r = C.validate_shorts_payload("", sale_payload)
check("default_shorts_type_sale", r["shorts_type"] == "sale" and r["ok"], str(r))
r = C.validate_shorts_payload(None, {"shorts_type": "guide", **guide_common, "usage_guide": "주방에서 사용"})
check("payload_shorts_type_used", r["shorts_type"] == "guide" and r["ok"], str(r))

# ================================================================ 3) mw_sourcing_store.validate_product 연결
store_base = {
    "channel": "commafinds", "slug": "shorts-sale-check-1", "title": "차량용 무선 청소기",
    "subtitle": "미니 핸디 청소기", "category": "차량/바이크",
    "price": 19000, "cost": 8000, "shipping_fee": 0, "shipping_days": "3일 이내", "origin": "중국",
    "specs": ["무게 1.2kg", "배터리 사용 60분", "흡입력 150W"],
    "selling_points": ["차량 틈새 청소", "가볍게 들고 사용", "USB-C 충전형 아님"],
    "cautions": ["물에 담그지 마세요", "충격 주의"],
    "images": ["hub-img/x1.jpg", "hub-img/x2.jpg", "hub-img/x3.jpg", "hub-img/x4.jpg"],
    "affiliate_url": "https://example.com/product/1", "affiliate_platform": "coupang",
    "sourcing_evidence": {"source": "selfcheck"},
}
res = S.validate_product(store_base)  # repo_root None → 파일 존재 검사 생략
check("store_sale_default_ok", res["ok"] and not res["missing"], str(res["missing"]))
if res["ok"]:
    check("store_sale_default_type", res["normalized"]["shorts_type"] == "sale", res["normalized"].get("shorts_type"))
    check("store_sale_evidence", res["normalized"]["sourcing_evidence"].get("shorts_type") == "sale",
          json.dumps(res["normalized"]["sourcing_evidence"], ensure_ascii=False))
res = S.validate_product({**store_base, "images": ["hub-img/x1.jpg", "hub-img/x2.jpg"]})
check("store_sale_2images_ok", res["ok"] and not res["missing"], str(res["missing"]))
res = S.validate_product({**store_base, "images": ["hub-img/x1.jpg"]})
check("store_sale_1image_fail", (not res["ok"]) and "images" in res["missing"], str(res["missing"]))
res = S.validate_product({**store_base, "title": "카라멜 팝콘 과자"})
check("store_sale_food_fail", (not res["ok"]) and any(m.startswith("resale_excluded:") for m in res["missing"]), str(res["missing"]))
res = S.validate_product({**store_base, "shorts_type": "sale", "title": "강아지 간식"})
check("store_sale_pet_fail", (not res["ok"]) and any(m.startswith("resale_excluded:반려동물") for m in res["missing"]), str(res["missing"]))

# guide — 이미지 4장·스펙 3개·활용성 안내 필수, 사입 기준(원가·원산지·배송일·주의사항) 없어도 통과
guide_payload = {
    "shorts_type": "guide", "channel": "comma", "slug": "shorts-guide-check-1", "title": "보이스탭 스마트 리모컨",
    "category": "올리브영 뷰티", "price": 39000,
    "specs": ["크기 48mm", "블루투스 5.0", "충전식 리튬 없음"],
    "images": ["hub-img/g1.jpg", "hub-img/g2.jpg", "hub-img/g3.jpg", "hub-img/g4.jpg"],
    "affiliate_url": "https://example.com/product/2", "affiliate_platform": "other",
    "usage_guide": ["현관문 손잡이에 붙여 벨·조명을 손짓으로 제어"],
}
res = S.validate_product(guide_payload)
check("store_guide_ok", res["ok"] and not res["missing"], str(res["missing"]))
if res["ok"]:
    n = res["normalized"]
    check("store_guide_type", n.get("shorts_type") == "guide", str(n.get("shorts_type")))
    check("store_guide_usage", n.get("usage_guide") == guide_payload["usage_guide"], str(n.get("usage_guide")))
    ev = n.get("sourcing_evidence") or {}
    check("store_guide_evidence", ev.get("shorts_type") == "guide" and ev.get("usage_guide") == guide_payload["usage_guide"],
          json.dumps(ev, ensure_ascii=False))
res = S.validate_product({**guide_payload, "usage_guide": []})
check("store_guide_missing_usage_fail", (not res["ok"]) and "usage_guide" in res["missing"], str(res["missing"]))
res = S.validate_product({**guide_payload, "usage_guide": "확인 필요"})
check("store_guide_placeholder_fail", (not res["ok"]) and any(m.startswith("usage_guide:placeholder:") for m in res["missing"]), str(res["missing"]))
res = S.validate_product({**guide_payload, "usage_guide": ["상세페이지 참조"]})
check("store_guide_disclaimer_fail", (not res["ok"]) and any(m.startswith("usage_guide:placeholder:") for m in res["missing"]), str(res["missing"]))
res = S.validate_product({**guide_payload, "shorts_type": "unknown"})
check("store_bad_shorts_type_fail", (not res["ok"]) and "shorts_type" in res["missing"], str(res["missing"]))

# ================================================================ 4) mw_routine_handlers.py '확인 필요' 잔재 0건
handlers_path = HERE / "mw_routine_handlers.py"
src = handlers_path.read_text(encoding="utf-8")
check("handlers_no_or_confirm", src.count('or "확인 필요"') == 0, f"count={src.count('or ' + chr(34) + '확인 필요' + chr(34))}")
finish_src = src[src.find("def _pre_source_finish"):src.find("def handle_mini_night")]
check("handlers_pre_source_finish_no_confirm", "확인 필요" not in finish_src, "desc meta에 '확인 필요' 문자열 남음")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(tc) - len(fails)}/{len(tc)}")
