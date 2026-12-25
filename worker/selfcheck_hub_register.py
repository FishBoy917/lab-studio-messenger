# -*- coding: utf-8 -*-
"""selfcheck_hub_register.py — 업로드 성공 시 자체 허브(commerce_products) 자동 등록 (2026-12-25 SHP) 자체 점검.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
"""
import inspect
import json
import os
import sys
import tempfile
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

import mw_hub_register as H  # noqa: E402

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


def _row():
    """실제 업로드 성공 행(32f2d67e · CRNK 피클볼 · 2026-12-25 06:29) meta.cabinet 구조 그대로."""
    return {
        "id": "32f2d67e-ee24-451c-9fce-a7283d094f34", "channel": "comma",
        "title": "패들2개 29,800원이면, 오늘 바로 코트로 끝",
        "meta": {
            "link": "https://link.coupang.com/a/jKNkwcK1me",
            "cabinet": {
                "page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c", "channel": "comma",
                "title": "CRNK 피클볼 세트 패들 2개 공 4개 가방 포함", "price": 29800, "cost": 29800,
                "hook": "패들2·공4·가방까지, 오늘 바로 코트로", "used_at": "",
                "detail": {
                    "price": 29800, "cost": 29800, "hook": "패들2·공4·가방까지, 오늘 바로 코트로",
                    "link": "https://brand.naver.com/crnk/products/13377514062",
                    "topic": "CRNK 피클볼 세트 패들 2개 공 4개 가방 포함",
                    "origin": "상단 미", "shipping_fee": 0, "delivery_days": "2~3일",
                    "commerce_mode": "affiliate", "cabinet_page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c",
                    "sourcing_evidence": "피클볼 30일 검색 62,000, 경쟁강도 2.78, 확인일 2026-12-24",
                    "product_info": {
                        "cost": 29800,
                        "specs": ["제휴용", "패들2", "공4", "가방", "초경량 파이버글래스", "이미지 200(104,622/139,780/121,333/70,568B)"],
                        "origin": "상단 미", "cautions": ["입문용 그립감 확인"], "selling_points": [],
                        "shipping_fee": 0, "delivery_days": "2~3일",
                    },
                    "images": [{"src": "D:\\LabStudio\\projects\\lab-studio-messenger\\hub-img/cab-43f670c13c75819aae70d4ea53fe754c-%d.jpg" % i,
                                "kind": "product"} for i in range(1, 5)],
                },
            },
        },
    }


UP = {"ok": True, "mode": "uploaded", "video_id": "B6jBVO6RQOw", "url": "https://www.youtube.com/shorts/B6jBVO6RQOw"}


def test_slug():
    s = H.hub_slug("43f670c1-3c75-819a-ae70-d4ea53fe754c")
    check("hub_slug: 캐비넷 페이지 id → 'cab-' + 하이픈 제거 32자(대소문자·하이픈 정규화)",
          s == "cab-43f670c13c75819aae70d4ea53fe754c" and H.hub_slug("") == "" and H.hub_slug("abc") == ""
          and len(s) <= 60)


def test_build():
    p = H.build_hub_product(_row(), UP)
    ok = (bool(p) and p["slug"] == "cab-43f670c13c75819aae70d4ea53fe754c" and p["channel"] == "comma"
          and p["title"] == "CRNK 피클볼 세트 패들 2개 공 4개 가방 포함" and p["subtitle"] == "패들2·공4·가방까지, 오늘 바로 코트로"
          and p["price"] == 29800 and p["shipping_fee"] == 0 and p["shipping_days"] == "2~3일"
          and p["affiliate_url"] == "https://link.coupang.com/a/jKNkwcK1me" and p["affiliate_platform"] == "coupang"
          and p["detail_status"] == "full" and p["source"] == "cabinet-upload" and p["cost"] == 29800
          and p["origin"] == ""      # v1.1 — '상단 미' 같은 미확인 원산지는 자체 허브에 싣지 않는다(public_origin)
          and p["images"] == ["hub-img/cab-43f670c13c75819aae70d4ea53fe754c-%d.jpg" % i for i in range(1, 5)]
          and p["specs"] == ["패들2", "공4", "가방", "초경량 파이버글래스"]
          and p["cautions"] == ["입문용 그립감 확인"]
          and p["sourcing_evidence"]["youtube_url"] == "https://www.youtube.com/shorts/B6jBVO6RQOw"
          and p["sourcing_evidence"]["cabinet_page_id"] == "43f670c1-3c75-819a-ae70-d4ea53fe754c")
    check("build_hub_product: 업로드 성공 행 → commerce_products 1행 값(가격·배송·이미지 hub-img·공개 스펙만·제휴 링크·원산지 '상단 미'는 제외)", ok,
          json.dumps({k: p.get(k) for k in ("slug", "price", "origin", "specs")}, ensure_ascii=False)[:200] if p else "empty")

    # v1.1 — detail.origin 이 '상단 미' 여도 product_info 에 실제 원산지가 있으면 그 값을 쓴다(정제 후 빈 값이면 다음 후보)
    ro = _row(); ro["meta"]["cabinet"]["detail"]["product_info"]["origin"] = "중국"
    po = H.build_hub_product(ro, UP)
    rt = _row(); rt["meta"]["cabinet"]["detail"]["origin"] = "중국"; rt["meta"]["cabinet"]["detail"]["product_info"]["origin"] = ""
    pt = H.build_hub_product(rt, UP)
    check("build_hub_product 원산지: detail '상단 미' → product_info '중국' 폴백 · detail '중국' 이면 그 값",
          po.get("origin") == "중국" and pt.get("origin") == "중국", f"{po.get('origin')!r}/{pt.get('origin')!r}")

    # 대상 아님 ①: dry_run 업로드 ②: 비쇼핑 채널 ③: 제휴 추적 링크 아님(원본 링크)
    d1 = H.build_hub_product(_row(), {"mode": "dry_run", "video_id": "x"})
    r2 = _row(); r2["channel"] = "vector"
    d2 = H.build_hub_product(r2, UP)
    r3 = _row(); r3["meta"]["link"] = "https://brand.naver.com/crnk/products/13377514062"
    d3 = H.build_hub_product(r3, UP)
    r4 = _row(); r4["meta"]["link"] = "https://link.coupang.com.evil.test/a/x"   # 가짜 도메인은 제휴 추적 링크 아님
    d4 = H.build_hub_product(r4, UP)
    check("build_hub_product: dry_run·비쇼핑 채널·비제휴 링크는 대상 아님({})",
          d1 == {} and d2 == {} and d3 == {} and d4 == {}, f"{bool(d1)}/{bool(d2)}/{bool(d3)}/{bool(d4)}")

    # 알리(직구) 행 — commafinds + s.click 링크
    r5 = _row(); r5["channel"] = "commafinds"; r5["meta"]["link"] = "https://s.click.aliexpress.com/e/_c38qOY8t"
    p5 = H.build_hub_product(r5, UP)
    check("build_hub_product: 직구(commafinds) + s.click 링크 → aliexpress 플랫폼",
          bool(p5) and p5["channel"] == "commafinds" and p5["affiliate_platform"] == "aliexpress", str(p5.get("affiliate_platform")))
    # v1.1 — 채널-몰 짝(국내=쿠팡 · 직구=알리): 짝이 틀리면 허브에 싣지 않는다
    r6 = _row(); r6["channel"] = "comma"; r6["meta"]["link"] = "https://s.click.aliexpress.com/e/_c38qOY8t"
    r7 = _row(); r7["channel"] = "commafinds"; r7["meta"]["link"] = "https://link.coupang.com/a/jKNkwcK1me"
    check("build_hub_product 채널-몰 짝: comma+알리 링크 · commafinds+쿠팡 링크 → 대상 아님({})",
          H.build_hub_product(r6, UP) == {} and H.build_hub_product(r7, UP) == {})


def test_sql_and_register():
    p = H.build_hub_product(_row(), UP)
    sql = H.hub_upsert_sql(p)
    ok = ("insert into public.commerce_products" in sql and "on conflict (slug) do update" in sql
          and "active = true" in sql and ("'" + p["slug"] + "'") in sql
          and "'https://link.coupang.com/a/jKNkwcK1me'" in sql and "jsonb_array_length(excluded.images) > 0" in sql
          and "sourcing_evidence = coalesce(public.commerce_products.sourcing_evidence" in sql
          and "origin = case when excluded.origin <> ''" in sql
          and "updated_at = now()" in sql)
    check("hub_upsert_sql: commerce_products slug upsert · active=true · 이미지·스펙·원산지 비면 기존 유지(v1.2) · 제휴 링크", ok)

    class FakeDB:
        def __init__(self, fail=False, existing=None):
            self.sqls, self.fail, self.existing = [], fail, existing

        def q(self, sql):
            self.sqls.append(sql)
            if self.fail:
                raise RuntimeError("db down")
            if sql.strip().startswith("select"):
                return [{"slug": self.existing}] if self.existing else []
            return [{"id": "11111111-1111-1111-1111-111111111111", "slug": p["slug"]}]

    db = FakeDB()
    res = H.register_hub_product(db, _row(), UP)
    ups = [s for s in db.sqls if "insert into public.commerce_products" in s]
    check("register_hub_product: 실행 → return ok·slug · 기존 링크 조회 1회 + upsert 1회(새 slug cab-…)",
          res.get("ok") is True and res.get("slug") == p["slug"] and len(ups) == 1 and "cab-43f670c13c75819aae70d4ea53fe754c" in ups[0]
          and any("and affiliate_url = " in s for s in db.sqls), str(res))
    db_dup = FakeDB(existing="comma-crnk-pickleball")
    res_dup = H.register_hub_product(db_dup, _row(), UP)
    ups2 = [s for s in db_dup.sqls if "insert into public.commerce_products" in s]
    check("register_hub_product: 같은 제휴 링크로 이미 있는 수동 허브 행(comma-crnk-pickleball) → 새 slug 대신 그 행을 갱신(중복 카드 방지)",
          res_dup.get("ok") is True and res_dup.get("slug") == "comma-crnk-pickleball" and len(ups2) == 1
          and "on conflict (slug) do update" in ups2[0] and "'comma-crnk-pickleball'" in ups2[0], str(res_dup))
    res2 = H.register_hub_product(FakeDB(), _row(), {"mode": "dry_run"})
    check("register_hub_product: 대상 아님 → ok False · skipped(reason)", res2.get("ok") is False and res2.get("skipped") is True)
    res3 = H.register_hub_product(FakeDB(fail=True), _row(), UP)
    check("register_hub_product: DB 오류여도 예외 없이 ok False(업로드·홍보 후속을 막지 않음)",
          res3.get("ok") is False and "error" in res3, str(res3)[:120])


def test_followup_hook():
    import mw_a1_followup as F
    import mw_upload as U
    src = inspect.getsource(F._run_approved)
    check("mw_a1_followup._run_approved: 업로드 성공 뒤 register_hub_product 호출 + meta.hub 기록",
          "from mw_hub_register import register_hub_product" in src and "register_hub_product(db, row2, res)" in src
          and '"hub": {"slug"' in src)

    rid = "32f2d67e-ee24-451c-9fce-a7283d094f34"

    class DB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            if sql.strip().startswith("select"):
                return [{"rows": [{"id": rid, "channel": "comma", "channel_name": "쉼표의자리",
                                   "title": "패들2개 29,800원이면, 오늘 바로 코트로 끝", "file_path": "", "file_hash": "",
                                   "slot_key": "", "run_date": "2026-12-25", "meta": _row()["meta"]}]}]
            if "returning id::text as id" in sql:
                return [{"id": rid}]
            return []

    db = DB()
    orig = (U.ensure_affiliate_link, U.upload_review, U.promo_followup)
    U.ensure_affiliate_link = lambda d, r: None
    U.upload_review = lambda d, r: dict(UP)
    U.promo_followup = lambda d, r, u: {"task_id": "", "slot_key": "", "run_date": "2026-12-25"}
    try:
        with patch.dict(os.environ, {"COMMERCE_MODE": "affiliate", "LAB_UPLOAD_MODE": "dry"}):
            n = F._run_approved(db)
    finally:
        U.ensure_affiliate_link, U.upload_review, U.promo_followup = orig
    hub_sqls = [s for s in db.sqls if "insert into public.commerce_products" in s]
    fin = [s for s in db.sqls if "followup_state = 'promo_done'" in s]
    check("_run_approved 실측: uploaded 성공 → commerce_products upsert 1회 + 마지막 update 에 meta.hub slug",
          n == 1 and len(hub_sqls) == 1 and bool(fin) and '"hub"' in fin[0] and "cab-43f670c13c75819aae70d4ea53fe754c" in fin[0],
          f"n={n} hub={len(hub_sqls)} fin={bool(fin)}")


def test_storage_images():
    """2026-12-25 SHP — 허브 사진 404: hub-img/ 상대경로 대신 Supabase Storage commerce/ 절대 URL."""
    check("hub_image_key: 파일명 → commerce/<파일명> · 경로 구분자·이상문자는 '_' 로 (경로 탈출 차단)",
          H.hub_image_key("cab-440670c13c7581e8b831c82adf47107c-1.jpg") == "commerce/cab-440670c13c7581e8b831c82adf47107c-1.jpg"
          and H.hub_image_key("..\\..\\x y.png") == "commerce/x_y.png"
          and H.hub_image_key("") == "" and H.hub_image_key("..") == "",
          H.hub_image_key("..\\..\\x y.png"))

    class _Resp:
        def read(self): return b""
        def __enter__(self): return self
        def __exit__(self, *a): return False

    seen = {}

    def fake_open(req, timeout=60):
        seen["url"], seen["method"] = req.full_url, req.method
        seen["ctype"], seen["upsert"] = req.headers.get("Content-type"), req.headers.get("X-upsert")
        seen["auth"] = req.headers.get("Authorization")
        return _Resp()

    with tempfile.TemporaryDirectory() as td:
        img = Path(td) / "hub-img"
        img.mkdir()
        for i in range(1, 5):
            (img / ("cab-43f670c13c75819aae70d4ea53fe754c-%d.jpg" % i)).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 40)

        with patch.object(H.urllib.request, "urlopen", fake_open):
            url = H.upload_hub_image(img / "cab-43f670c13c75819aae70d4ea53fe754c-1.jpg",
                                     "commerce/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg")
        check("upload_hub_image: POST …/storage/v1/object/mp4-reviews/commerce/… · x-upsert true · image/jpeg · 공개 절대 URL 반환",
              url == "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/commerce/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg"
              and seen.get("method") == "POST" and seen.get("upsert") == "true" and seen.get("ctype") == "image/jpeg"
              and "/storage/v1/object/mp4-reviews/commerce/" in seen.get("url", "") and "Bearer sb_publishable_" in seen.get("auth", ""),
              str(seen)[:160])

        calls = []
        orig_root, orig_up = H.REPO_ROOT, H.upload_hub_image
        H.REPO_ROOT = Path(td)
        H.upload_hub_image = lambda path, key: (calls.append(key) or
            "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/" + key)
        try:
            p = H.build_hub_product(_row(), UP)
            out = H.publish_hub_images(p["images"], _row()["meta"]["cabinet"]["detail"])
            call_keys = list(calls)     # register_hub_product 가 한 번 더 올리므로 그 전 값으로 확인

            class FakeDB2:
                def __init__(self): self.sqls = []

                def q(self, sql):
                    self.sqls.append(sql)
                    if sql.strip().startswith("select"):
                        return []
                    return [{"id": "x", "slug": p["slug"]}]

            db2 = FakeDB2()
            res2 = H.register_hub_product(db2, _row(), UP)
            ups2 = [s for s in db2.sqls if "insert into public.commerce_products" in s]
            check("publish_hub_images: 로컬 4장 → Storage commerce/<파일명> 4회 업로드 · 절대 URL 4개로 교체",
                  len(out) == 4 and all(x.startswith("https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/commerce/") for x in out)
                  and len(call_keys) == 4 and call_keys[0].endswith("-1.jpg"), str(out)[:120])
            check("register_hub_product: upsert SQL 의 images 에 Storage 절대 URL (hub-img/ 없음)",
                  res2.get("ok") is True and len(ups2) == 1 and "storage/v1/object/public/mp4-reviews/commerce/" in ups2[0]
                  and "'hub-img/" not in ups2[0], "")

            # 2026-12-25 SHP v1.1(마크 1차 검토) — 버킷 allowed_mime_types 에 webp 가 없다: webp 는 JPEG 로 바꿔 올리고 키도 .jpg
            from PIL import Image as _PILImage
            _PILImage.new("RGB", (8, 8), (10, 20, 30)).save(img / "cab-webp-1.webp", "WEBP")
            seen2 = {}

            def fake_open2(req, timeout=60):
                seen2["url"], seen2["ctype"] = req.full_url, req.headers.get("Content-type")
                seen2["head"], seen2["key_tail"] = bytes(req.data[:3]), req.full_url.rsplit("/", 1)[-1]
                return _Resp()

            with patch.object(H.urllib.request, "urlopen", fake_open2):
                url2 = orig_up(img / "cab-webp-1.webp", "commerce/cab-webp-1.webp")   # 원본 함수(위에서 람다로 바꾸기 전)
            check("upload_hub_image: webp 사진은 JPEG 로 변환해 올린다(키 .jpg · image/jpeg · JPEG 매직) — 버킷 MIME(jpeg/png/mp4) 밖 형식 400 방지",
                  url2.endswith("/public/mp4-reviews/commerce/cab-webp-1.jpg") and seen2.get("ctype") == "image/jpeg"
                  and seen2.get("key_tail") == "cab-webp-1.jpg" and seen2.get("head") == b"\xff\xd8\xff",
                  str(seen2)[:160])

            H.upload_hub_image = lambda path, key: (_ for _ in ()).throw(RuntimeError("storage 429"))
            out2 = H.publish_hub_images(p["images"], _row()["meta"]["cabinet"]["detail"])
            check("publish_hub_images: 업로드 실패 → 기존 상대경로 유지(fail-open · 예외 없음)",
                  out2 == p["images"], str(out2)[:120])
            check("publish_hub_images: 로컬 파일이 없으면 상대경로 그대로(업로드 시도 없음)",
                  H.publish_hub_images(["hub-img/nope-1.jpg"]) == ["hub-img/nope-1.jpg"])

            class RDB:
                def __init__(self): self.sqls = []

                def q(self, sql):
                    self.sqls.append(sql)
                    if sql.strip().startswith("select"):
                        return [{"slug": "cab-old", "images": ["hub-img/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg",
                                                               "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/commerce/old.jpg"]}]
                    return []

            H.upload_hub_image = lambda path, key: "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/" + key
            rdb = RDB()
            rep = H.repair_hub_images(rdb)
            upd = [s for s in rdb.sqls if "update public.commerce_products" in s]
            check("repair_hub_images: hub-img/ 상대경로만 Storage URL 로 치환 · update 1회 · 남은 상대경로 0",
                  rep.get("images") == 1 and rep.get("left") == 0 and len(upd) == 1
                  and "storage/v1/object/public/mp4-reviews/commerce/" in upd[0] and "'cab-old'" in upd[0], str(rep))
            # 2026-12-25 SHP v1.2(뮤즈 TASK-226 필수 보완) — left 집계 · 절대 URL 통과
            class RDB_ghost:
                def __init__(self): self.sqls = []

                def q(self, sql):
                    self.sqls.append(sql)
                    if sql.strip().startswith("select"):
                        return [{"slug": "cab-ghost", "images": ["hub-img/ghost-1.jpg", "hub-img/ghost-2.jpg"]}]
                    return []

            gdb = RDB_ghost()
            rep_g = H.repair_hub_images(gdb)
            check("repair_hub_images v1.2: 로컬 파일이 없어 한 장도 못 바꾼 행도 left 에 남은 hub-img/ 장수를 센다(rows 1 · images 0 · left 2 · update 0)",
                  rep_g == {"rows": 1, "images": 0, "left": 2}
                  and not any("update public.commerce_products" in s for s in gdb.sqls), str(rep_g))
            hit = []
            H.upload_hub_image = lambda path, key: (hit.append(key) or
                "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/" + key)
            abs_url = "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/commerce/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg"
            out_abs = H.publish_hub_images([abs_url, "hub-img/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg"],
                                           _row()["meta"]["cabinet"]["detail"])
            check("publish_hub_images v1.2: 이미 절대 URL 인 항목은 로컬에 같은 파일명 사진이 있어도 그대로 통과(재업로드 1장만 · 배열 순서 유지)",
                  out_abs[0] == abs_url and out_abs[1].startswith("https://") and out_abs[1].endswith("/commerce/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg")
                  and hit == ["commerce/cab-43f670c13c75819aae70d4ea53fe754c-1.jpg"], str(out_abs)[:160])
        finally:
            H.REPO_ROOT, H.upload_hub_image = orig_root, orig_up


test_slug()
test_build()
test_sql_and_register()
test_followup_hook()
test_storage_images()

if fails:
    print("FAIL (%d건 / %d)" % (len(fails), total))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total}")
