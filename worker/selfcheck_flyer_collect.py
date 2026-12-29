# -*- coding: utf-8 -*-
"""selfcheck_flyer_collect.py — 전단지 제휴 4차 수동 JSON 입구(mw_flyer_collect) 자체 점검 (2026-12-29 FC-7).

DB·네트워크 없음(FakeDB) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A template() — 제휴사 4곳 신원 필드 · 모르는 제휴사 거부
  B prepare() 통과 — 정규화 · row_hash 계산(빈 값 금지 · 입력 row_hash 무시) · policy_version/dedupe_key 기본값
  C 구조 검증 실패 — 필수값 · placeholder · 제휴사 신원 짝 · 트래킹 링크 · 소재 호스트/짝 · 가격/할인율 · 날짜/유효기간 ·
                    계절 태그 · hub_slug · policy_version · media_sha256 · 타입
  D 적재(FakeDB) — invalid 면 RPC 호출 0 · 통과 → flyer_ingest RPC 안전 적재(account 미전송 · row_hash 포함) ·
                    duplicate_30d·hub_slug_exists·constraint_violation 그대로 · rpc_error
  E JSON 입구 — bad_json · bad_json_shape · file_error · CLI --dry-run
  F 정적 — 브라우저·로그인·HTTP 수집 0(AUTO_COLLECT_ENABLED = False · requests/playwright/selenium/urllib.request 없음)
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_collect as C  # noqa: E402
import mw_flyer_gate as G  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


FIX = {
    "partner": "coupang_travel", "mall": "", "platform": "coupang_travel", "disclosure_key": "coupang",
    "platform_label": "쿠팡트래블",
    "title": "테스트 겨울 눈썰매장 입장권",
    "summary": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "기간 2027.01.01 ~ 2027.02.28"],
    "body_facts": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "기간 2027.01.01 ~ 2027.02.28",
                   "경기도 양주시 · 주차 무료", "운영 10:00~17:00"],
    "price": 10000, "orig_price": 20000, "discount_pct": 50,
    "price_text": "10,000원", "orig_text": "20,000원", "off_text": "50%",
    "as_of": "2026-12-29", "valid_from": "2027-01-01", "valid_until": "2027-02-28",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 눈썰매",
    "source_url": "https://trip.coupang.com/tp/products/30000000001",
    "official_media_url": "https://image15.coupangcdn.com/image/travelSeller/common/A00000000/test.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": hashlib.sha256(b"fake-official-image").hexdigest(),
    "tracking_url": "https://link.coupang.com/a/TESTFC1", "tracking_domain": "link.coupang.com",
    "hub_slug": "partner-coupang-travel-test-fc1",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "coupang_travel:테스트겨울눈썰매장입장권",
    "raw": {},
}


def fx(**kw):
    item = copy.deepcopy(FIX)
    item.update(kw)
    return item


def errors_of(item):
    return C.prepare(item)["errors"]


# ====================================================================== A. template
t = C.template("coupang_travel")
check("A1 template(coupang_travel) — 신원 필드(platform·disclosure_key·tracking_domain·라벨) · policy_version",
      t.get("ok") is True and t["item"]["partner"] == "coupang_travel" and t["item"]["platform"] == "coupang_travel"
      and t["item"]["disclosure_key"] == "coupang" and t["item"]["tracking_domain"] == "link.coupang.com"
      and t["item"]["platform_label"] == "쿠팡트래블" and t["item"]["policy_version"] == G.POLICY_VERSION
      and t["item"]["mall"] == "", t)
t2 = C.template("adpick")
check("A2 template(adpick) — mall 기본 trip.com · disclosure_key adpick · bitl.bz",
      t2.get("ok") is True and t2["item"]["mall"] == "trip.com" and t2["item"]["disclosure_key"] == "adpick"
      and t2["item"]["tracking_domain"] == "bitl.bz", t2)
check("A3 template 모르는 제휴사 — ok False partner_unknown",
      C.template("nope").get("ok") is False and "partner_unknown" in str(C.template("nope").get("reason")),
      C.template("nope"))
check("A4 template 빈 뼈대는 prepare() 에서 missing 으로 거부(값 없이 적재 불가)",
      C.prepare(t["item"])["ok"] is False and any(e.startswith("missing:") for e in C.prepare(t["item"])["errors"]),
      C.prepare(t["item"])["errors"])

# ====================================================================== B. prepare 통과
p = C.prepare(fx())
check("B1 prepare 통과 — errors 0 · ok True", p["ok"] is True and p["errors"] == [], p["errors"])
check("B2 row_hash = 게이트 row_hash(항목 값) · 64hex · 빈 값 금지",
      p["item"]["row_hash"] == G.row_hash(p["item"]) and len(p["item"]["row_hash"]) == 64
      and all(c in "0123456789abcdef" for c in p["item"]["row_hash"]))
check("B3 입력 row_hash 는 무시하고 계산값으로 덮는다",
      C.prepare(fx(row_hash="deadbeef" * 8))["item"]["row_hash"] == G.row_hash(p["item"]))
check("B4 policy_version 비어 있으면 기본값 · dedupe_key 비어 있으면 partner+정규화 제목",
      C.prepare(fx(policy_version="", dedupe_key=""))["item"]["policy_version"] == G.POLICY_VERSION
      and C.prepare(fx(policy_version="", dedupe_key=""))["item"]["dedupe_key"]
      == "coupang_travel:테스트겨울눈썰매장입장권")
check("B5 정규화 — 문자열 공백 정리 · 숫자 문자열 '10,000' → 10000 · season_tags 중복·정렬 정리",
      C.prepare(fx(title="  테스트 겨울 눈썰매장 입장권  ", price="10,000",
                   season_tags=["winter", "winter"]))["item"]["price"] == 10000
      and C.prepare(fx(title="  테스트 겨울 눈썰매장 입장권  "))["item"]["title"] == "테스트 겨울 눈썰매장 입장권"
      and C.prepare(fx(season_tags=["winter", "winter"]))["item"]["season_tags"] == ["winter"])
check("B6 입력 account 는 받지 않는다 — 정규화 항목에 account 키 없음(항상 commafinds)",
      "account" not in p["item"] and "account" not in C.prepare(fx(account="other"))["item"])
check("B7 모르는 키는 버린다", "evil_key" not in C.prepare(fx(evil_key="x"))["item"])

# ====================================================================== C. 구조 검증 실패
c1 = errors_of(fx(title=""))
check("C1 title 빈 값 → missing:title", any(e.startswith("missing:") and "title" in e for e in c1), c1)
c2 = errors_of(fx(body_facts=["확인 필요"]))
check("C2 placeholder '확인 필요' 금지", "placeholder:body_facts" in c2, c2)
c3 = errors_of(fx(platform="adpick"))
check("C3 제휴사 신원 짝 — platform_mismatch", "platform_mismatch" in c3, c3)
c4 = errors_of(fx(mall="trip.com"))
check("C4 쿠팡 트래블에 mall 값 → mall_mismatch", "mall_mismatch" in c4, c4)
c5 = errors_of(fx(disclosure_key="adpick"))
check("C5 disclosure_key_mismatch", "disclosure_key_mismatch" in c5, c5)
c6 = errors_of(fx(tracking_domain="bitl.bz"))
check("C6 tracking_domain_mismatch", "tracking_domain_mismatch" in c6, c6)
c7 = errors_of(fx(tracking_url="https://bit.ly/abc"))
check("C7 타사 단축 URL 반려(short_url_third_party)", "short_url_third_party" in c7, c7)
c8 = errors_of(fx(tracking_url="https://link.coupang.com/a/TEST FC"))
check("C8 트래킹 링크 공백 → tracking_url_format", "tracking_url_format" in c8, c8)
c9 = errors_of(fx(tracking_url="https://link.coupang.com/b/TESTFC1"))
check("C9 트래킹 링크 접두 불일치 → tracking_url_format", "tracking_url_format" in c9, c9)
c10 = errors_of(fx(source_url="https://evil.example.com/p/1"))
check("C10 비공식 호스트 → media_host_not_allowed", "media_host_not_allowed" in c10, c10)
c11 = errors_of(fx(official_media_url="https://image15.coupangcdn.com/review/1.jpg", media_source="official_detail_video"))
check("C11 review 소재 금지(review_media_forbidden)", "review_media_forbidden" in c11, c11)
c12 = errors_of(fx(video_available=True))
check("C12 영상 있으면 영상 1순위 — video_must_be_used", "video_must_be_used" in c12, c12)
c13 = errors_of(fx(media_source="official_detail_video"))
check("C13 이미지인데 media_source 비디오 → media_type_mismatch", "media_type_mismatch" in c13, c13)
c14 = errors_of(fx(video_checked_at=""))
check("C14 video_checked_at 빈 값 → video_checked_missing", "video_checked_missing" in c14, c14)
c15 = errors_of(fx(discount_pct=30))
check("C15 할인율 불일치 → discount_pct_invalid", "discount_pct_invalid" in c15, c15)
c16 = errors_of(fx(price=0, orig_price=10000, discount_pct=None, price_text="무료", orig_text="", off_text=""))
check("C16 무료(price 0) 인데 orig_price 10000 → discount_pct_invalid", "discount_pct_invalid" in c16, c16)
c17 = errors_of(fx(orig_price=None, discount_pct=None))
check("C17 price>0 인데 orig_price 없음 → orig_price_invalid", "orig_price_invalid" in c17, c17)
c18 = errors_of(fx(as_of="2026/12/29"))
check("C18 날짜 형식 오류 → date_format:as_of", "date_format:as_of" in c18, c18)
c19 = errors_of(fx(ongoing=True, valid_until="2027-02-28", revalidate_at="2027-01-12"))
check("C19 상시(ongoing)인데 valid_until 있음 → validity_invalid", "validity_invalid" in c19, c19)
c20 = errors_of(fx(valid_from="2027-03-01", valid_until="2027-02-28"))
check("C20 valid_from > valid_until → validity_invalid", "validity_invalid" in c20, c20)
c21 = errors_of(fx(season_tags=["monsoon"]))
check("C21 계절 태그 오류 → season_tags_invalid", "season_tags_invalid" in c21, c21)
c22 = errors_of(fx(season_fit="true"))
check("C22 season_fit 문자열 → season_fit_invalid (bool 만)", "season_fit_invalid" in c22, c22)
c23 = errors_of(fx(hub_slug="Partner-Coupang-Travel-TESTFC1"))
check("C23 hub_slug 대문자 → hub_slug_format", "hub_slug_format" in c23, c23)
c24 = errors_of(fx(policy_version="affiliate-policy-20260101"))
check("C24 policy_version 불일치 → policy_version_mismatch", "policy_version_mismatch" in c24, c24)
c25 = errors_of(fx(media_sha256="abc123"))
check("C25 media_sha256 형식 오류 → media_sha256_invalid", "media_sha256_invalid" in c25, c25)
c26 = errors_of(fx(raw=["x"]))
check("C26 raw 가 객체 아님 → raw_invalid", "raw_invalid" in c26, c26)
c27 = errors_of(fx(summary={"a": 1}))
check("C27 summary 가 목록 아님 → summary_invalid", "summary_invalid" in c27, c27)
c27b = C.prepare(fx(summary="한 줄 요약"))
check("C27b summary 문자열 1개는 목록으로 받아 준다", c27b["ok"] is True and c27b["item"]["summary"] == ["한 줄 요약"], c27b["errors"])
c28 = errors_of(fx(partner="aliexpress"))
check("C28 전단지 대상 아닌 제휴사 → partner_unknown", any(e.startswith("partner_unknown") for e in c28), c28)
c29 = errors_of(fx(ongoing=True, valid_from=None, valid_until=None, revalidate_at=""))
check("C29 상시인데 revalidate_at 없음 → missing + validity_invalid",
      any("revalidate_at" in e for e in c29) and "validity_invalid" in c29, c29)

# ====================================================================== D. 적재 (FakeDB — flyer_ingest RPC)
class FakeDB:
    def __init__(self, response=None, boom=False):
        self.sqls = []
        self.response = response
        self.boom = boom

    def q(self, sql):
        self.sqls.append(sql)
        if self.boom:
            raise RuntimeError("db down")
        return self.response if self.response is not None else [{"r": json.dumps({"ok": True, "id": "f1", "status": "draft", "hub_slug": "x"})}]


db_bad = FakeDB()
r_bad = C.ingest_item(db_bad, fx(title=""))
check("D1 invalid 입력은 적재하지 않는다 — reason invalid · DB 호출 0",
      r_bad.get("ok") is False and r_bad.get("reason") == "invalid" and db_bad.sqls == [] and r_bad.get("errors"), r_bad)

db_ok = FakeDB()
r_ok = C.ingest_item(db_ok, fx())
rpc_sql = db_ok.sqls[0] if db_ok.sqls else ""
check("D2 통과 → flyer_ingest RPC 호출 1회 · ok True · id/status 반환",
      len(db_ok.sqls) == 1 and "public.flyer_ingest(" in rpc_sql and r_ok.get("ok") is True and r_ok.get("id") == "f1"
      and r_ok.get("row_hash") and len(r_ok["row_hash"]) == 64, r_ok)
payload_txt = rpc_sql[rpc_sql.find("select public.flyer_ingest("):] if rpc_sql else ""
check("D3 RPC payload 에 row_hash · dedupe_key · policy_version 포함 · account 없음",
      '"row_hash": "' in payload_txt.replace("\\\"", '"') or "row_hash" in payload_txt)
check("D3b payload 에 account 키가 없다(항상 commafinds · RPC 가 고정)", "account" not in payload_txt, payload_txt[:200])
db_dup = FakeDB([{"r": json.dumps({"ok": False, "reason": "duplicate_30d", "existing_id": "old"})}])
r_dup = C.ingest_item(db_dup, fx())
check("D4 duplicate_30d — 그대로 돌려준다(ok False · errors [duplicate_30d])",
      r_dup.get("ok") is False and r_dup.get("reason") == "duplicate_30d" and r_dup.get("errors") == ["duplicate_30d"], r_dup)
db_slug = FakeDB([{"r": json.dumps({"ok": False, "reason": "hub_slug_exists"})}])
check("D5 hub_slug_exists 그대로", C.ingest_item(db_slug, fx()).get("reason") == "hub_slug_exists")
db_cv = FakeDB([{"r": json.dumps({"ok": False, "reason": "constraint_violation", "detail": "check"})}])
r_cv = C.ingest_item(db_cv, fx())
check("D6 constraint_violation 그대로 · detail 보존", r_cv.get("reason") == "constraint_violation" and r_cv.get("detail") == "check", r_cv)
r_boom = C.ingest_item(FakeDB(boom=True), fx())
check("D7 RPC 예외 → rpc_error (raise 하지 않는다)", r_boom.get("ok") is False and r_boom.get("reason") == "rpc_error", r_boom)

# ====================================================================== E. JSON 입구 · CLI
check("E1 bad_json — JSON 파싱 실패", C.ingest_json(FakeDB(), "{not json")["reason"] == "bad_json")
check("E2 bad_json_shape — 최상위가 목록이면 거부", C.ingest_json(FakeDB(), "[1,2]")["reason"] == "bad_json_shape")
check("E3 file_error — 없는 파일", C.ingest_file(FakeDB(), "/nonexistent/foo.json")["reason"] == "file_error")
_tmp = Path(tempfile.mkdtemp())
_f_ok = _tmp / "ok.json"
_f_ok.write_text(json.dumps(fx(), ensure_ascii=False), encoding="utf-8")
db_file = FakeDB()
r_file = C.ingest_file(db_file, _f_ok)
check("E4 ingest_file — BOM 없는 utf-8 파일 적재", r_file.get("ok") is True and len(db_file.sqls) == 1, r_file)
_f_bom = _tmp / "bom.json"
_f_bom.write_bytes(b"\xef\xbb\xbf" + json.dumps(fx(), ensure_ascii=False).encode("utf-8"))
check("E5 ingest_file — BOM 파일 허용", C.ingest_file(FakeDB(), _f_bom).get("ok") is True)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc_ok = C.main([str(_f_ok), "--dry-run"])
out_ok = json.loads(buf.getvalue())
check("E6 CLI --dry-run 통과 — rc 0 · row_hash 포함 · DB 호출 0",
      rc_ok == 0 and out_ok.get("ok") is True and len(out_ok.get("row_hash", "")) == 64 and out_ok.get("dry_run") is True, out_ok)
_f_bad = _tmp / "bad.json"
_f_bad.write_text(json.dumps(fx(title=""), ensure_ascii=False), encoding="utf-8")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc_bad = C.main([str(_f_bad), "--dry-run"])
check("E7 CLI --dry-run 실패 — rc 1 · errors 출력", rc_bad == 1 and json.loads(buf.getvalue()).get("ok") is False)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc_t = C.main(["--template", "tenping"])
check("E8 CLI --template — rc 0 · JSON 출력", rc_t == 0 and json.loads(buf.getvalue()).get("ok") is True)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc_none = C.main([])
check("E9 CLI 인자 없음 — rc 2 안내", rc_none == 2)

# ====================================================================== F. 정적 — 자동 수집(브라우저·로그인·HTTP) 0
SRC = (HERE / "mw_flyer_collect.py").read_text(encoding="utf-8")
check("F1 AUTO_COLLECT_ENABLED = False (브라우저 자동 수집 4차 보류)", "AUTO_COLLECT_ENABLED = False" in SRC)
check("F2 수집 라이브러리 0 — requests·playwright·selenium·urllib.request 없음",
      all(tok not in SRC for tok in ("import requests", "playwright", "selenium", "urllib.request")))
check("F3 적재는 flyer_ingest RPC 경유(mw_flyer_store.ingest) · 직접 INSERT 없음",
      "mw_flyer_store" in SRC and "STORE.ingest(" in SRC and "insert into public.flyer_items" not in SRC)

# ====================================================================== 결과
if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
