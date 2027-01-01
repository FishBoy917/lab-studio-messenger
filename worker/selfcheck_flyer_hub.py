# -*- coding: utf-8 -*-
"""selfcheck_flyer_hub.py — 전단지 제휴 2차 허브 반영(mw_flyer_hub) 자체 점검 (2026-12-29 FH-4).

DB·실네트워크 없음(FakeDB · 임시 git 저장소 + 가짜 Pages GET) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A 상수·정적(잠금 키·rebase 재시도·원복·커밋 메시지 · 외부 게시 0 · store/card 인터페이스 · product_entry · JSON 포맷 보존)
  B 중복 사실(hub-partners.json) · merge_dup_facts → gate G-08 (새 상품 통과 · 겹침 차단)
  C hub-partners.json 파일 편집(기존 항목 무수정 append · 중복 거부 · 깨진 JSON 무쓰기 · hub.html 고지 보정 · remove)
  D Pages 확인 헬퍼(200 + 바이트 일치 / 새 slug + products +1 / slug 미포함)
  E git 커밋·푸시 흐름(임시 저장소 + bare origin) — 자산 커밋 → hub_state · 카드 커밋 → posted · 제거 → removed ·
    푸시 실패 원복 · 잠금 사용 중 · Pages 실패 · 커밋 실패 원복 · worker_claims 잠금 SQL
"""
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_flyer_card as CARD  # noqa: E402
import mw_flyer_gate as G  # noqa: E402
import mw_flyer_hub as H  # noqa: E402
import mw_flyer_store as S  # noqa: E402
from mw_core import REPO_ROOT  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


def mutate(base, **kw):
    d = copy.deepcopy(base)
    d.update(kw)
    return d


class FakeDB:
    """q(sql) 호출 기록 + 준비한 응답을 순서대로 반환(기본: update 1행 성공)."""

    def __init__(self, *responses):
        self.sqls = []
        self.responses = list(responses)

    def q(self, sql):
        self.sqls.append(sql)
        if self.responses:
            return self.responses.pop(0)
        return [{"id": "row-1"}]

    @property
    def joined(self):
        return "\n".join(self.sqls)


SRC = (HERE / "mw_flyer_hub.py").read_text(encoding="utf-8")
TODAY = date(2026, 12, 29)
FID = "11111111-1111-4111-8111-111111111111"
YANGJU_IMG = REPO_ROOT / "hub-img" / "affiliate" / "coupang-travel-yangju-snow-festival-official-1.jpg"
YANGJU_SHA = "294c4708f72958dd4155defda16e7347fa467c9faa84d0160d8f0ddb7baacfb6"

# 게이트 G-01~G-12 를 통과하는 합성 신규 상품(실제 hub-partners.json 과 겹치지 않는 제목·slug·링크)
# 2026-12-31 DF — G-06 not_started(valid_from > 오늘) 추가로 고정일(TODAY 2026-12-29) 기준 시작일 전이면 B3 게이트가 막힌다 →
#   합성 fixture FIX_NEW 의 valid_from 만 과거(2026-12-01)로 둔다(그 외 값·다른 fixture 원문 그대로).
FIX_NEW = {
    "id": FID, "partner": "coupang_travel", "mall": "", "platform": "coupang_travel", "disclosure_key": "coupang",
    "platform_label": "쿠팡트래블", "title": "테스트 신규 전동 눈썰매 체험권 2027",
    "summary": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "2027.01.01~02.28 · 주차 무료"],
    "body_facts": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "기간 2027.01.01 ~ 2027.02.28"],
    "price": 10000, "orig_price": 20000, "discount_pct": 50,
    "price_text": "10,000원", "orig_text": "20,000원", "off_text": "50%",
    "as_of": "2026-12-29", "valid_from": "2026-12-01", "valid_until": "2027-02-28",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 눈썰매",
    "source_url": "https://trip.coupang.com/tp/products/99900000001",
    "official_media_url": "https://image15.coupangcdn.com/image/travelSeller/common/A00000000/test.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": YANGJU_SHA,
    "tracking_url": "https://link.coupang.com/a/TESTNEW2027", "tracking_domain": "link.coupang.com",
    "hub_slug": "partner-coupang-travel-test-new-2027",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "coupang_travel:테스트신규전동눈썰매체험권2027",
    "account": "commafinds", "raw": {}, "row_hash": "",
}
FIX_ADPICK = {
    "id": FID, "partner": "adpick", "mall": "trip.com", "platform": "adpick", "disclosure_key": "adpick",
    "platform_label": "애드픽·트립닷컴", "title": "테스트 신규 호텔 특가",
    "summary": ["1박 100,000원 (정가 200,000원 · 50% 할인)"],
    "body_facts": ["1박 100,000원"],
    "price": 100000, "orig_price": 200000, "discount_pct": 50,
    "price_text": "100,000원", "orig_text": "200,000원", "off_text": "50%",
    "as_of": "2026-12-29", "valid_from": "2027-01-01", "valid_until": "2027-02-28",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 호캉스",
    "source_url": "https://kr.trip.com/hotels/detail/?hotelId=1",
    "official_media_url": "https://kr.trip.com/images/test.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": "",
    "tracking_url": "https://bitl.bz/TESTADPICK2027", "tracking_domain": "bitl.bz",
    "hub_slug": "partner-adpick-trip-test-hotel-2027",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "adpick:테스트신규호텔특가",
    "account": "commafinds", "raw": {}, "row_hash": "",
}

ORIG_JSON_RAW = (REPO_ROOT / "hub-partners.json").read_text(encoding="utf-8")
ORIG_JSON = json.loads(ORIG_JSON_RAW)
N0 = len(ORIG_JSON["products"])   # 2026-12-30 FL — 15 고정값 폐지(설악워터피아 추가로 16건) — 현재 카드 수 기준으로 동적 검증
ORIG_HTML = (REPO_ROOT / "hub.html").read_text(encoding="utf-8")

# ====================================================================== A. 상수·정적
check("A1 PAGES_BASE = https://fishboy917.github.io/lab-studio-messenger",
      H.PAGES_BASE == "https://fishboy917.github.io/lab-studio-messenger", H.PAGES_BASE)
try:
    uuid.UUID(H.HUB_LOCK_KEY)
    lock_uuid_ok = True
except ValueError:
    lock_uuid_ok = False
check("A2 잠금 키 = 고정 uuid · agent='flyer_hub_lock' · TTL 600초(git+Pges 최악 소요보다 김)",
      lock_uuid_ok and H.HUB_LOCK_AGENT == "flyer_hub_lock" and H.HUB_LOCK_TTL_SECONDS == 600,
      H.HUB_LOCK_TTL_SECONDS)
check("A3 잠금 SQL — worker_claims · 만료 600초 회수 · on conflict do nothing returning · 소유 토큰(host) 대조",
      "worker_claims" in SRC and "claimed_at < now() - interval" in SRC
      and "on conflict (message_id) do nothing returning" in SRC
      and "and host = " in SRC and "def renew_lock" in SRC
      and "delete from public.worker_claims where message_id = " in SRC)
check("A4 git 안전장치 — origin HEAD:main push · pull --rebase 1회 · reset --mixed 원복(대상 경로만) · commit -- pathspec",
      '"HEAD:main"' in SRC and '"pull", "--rebase", "origin", "main"' in SRC
      and '"reset", "--mixed"' in SRC and '"commit", "-m", message, "--", *rel_paths' in SRC
      and '"reset", "--hard"' not in SRC)
check("A5 외부 게시 0 — publish_threads/publish_instagram/mw_meta_api 호출 없음(Threads·Instagram 게시 코드 없음)",
      all(tok not in SRC for tok in ("publish_threads", "publish_instagram", "mw_meta_api", "def publish_")))
check("A6 커밋 메시지 3종 — 자산 'feat(hub): 제휴 추천 자산 — … 카드·공식 이미지' · 카드 '… 추가 (정보 카드·대가성 고지)' · 제거 '… 제거 — slug'",
      "feat(hub): 제휴 추천 자산 — " in SRC and " 추가 (정보 카드·대가성 고지)" in SRC and "feat(hub): 제휴 추천 제거 — " in SRC)
check("A7 store 인터페이스 정합 — set_hub_state · mark_posted · mark_hub_removed 를 그대로 호출",
      all(tok in SRC for tok in ("STORE.set_hub_state", "STORE.mark_posted", "STORE.mark_hub_removed"))
      and hasattr(S, "set_hub_state") and hasattr(S, "mark_posted") and hasattr(S, "mark_hub_removed"))
check("A8 card 인터페이스 정합 — CARD.stage_assets · CARD.card_rel · CARD.official_rel",
      "CARD.stage_assets" in SRC and H.CARD is CARD and callable(CARD.stage_assets) and callable(CARD.card_rel))
check("A9 FOOTER_KEYS 4개 제휴사 · MALL_CTA 3개 몰(trip.com·myrealtrip·traveloka)",
      tuple(H.FOOTER_KEYS.keys()) == tuple(G.PARTNERS.keys()) and tuple(H.MALL_CTA.keys()) == ("trip.com", "myrealtrip", "traveloka"))
check("A10 cta_text — 쿠팡트래블·트립닷컴(애드픽)·오늘의집·텐핑 고정 문구",
      H.cta_text(FIX_NEW) == "쿠팡트래블에서 보기" and H.cta_text(FIX_ADPICK) == "트립닷컴에서 보기"
      and H.cta_text({"partner": "ohou"}) == "오늘의집에서 보기" and H.cta_text({"partner": "tenping"}) == "텐핑에서 보기"
      and H.cta_text({"partner": "adpick", "mall": "myrealtrip"}) == "마이리얼트립에서 보기")
e_new = H.product_entry(FIX_NEW)
check("A11 product_entry 필드 순서 — 기존 카드와 같은 키 + group(기본 전시·여행·숙소) + valid_until(기한 상품)",
      list(e_new.keys()) == ["slug", "platform", "platform_label", "title", "summary", "price_text", "orig_text", "off_text",
                             "cta", "affiliate_url", "image", "image_alt", "as_of", "group", "valid_until"], list(e_new.keys()))
e_ongoing = H.product_entry(mutate(FIX_NEW, ongoing=True, valid_until=None, revalidate_at="2027-01-12"))
check("A12 product_entry 상시 상품(ongoing) — valid_until 키 없음 · group 기본값은 있음",
      "valid_until" not in e_ongoing and e_ongoing.get("group") == "🎟️ 전시·여행·숙소")
check("A13 product_entry 값 — image=card_rel · affiliate_url=tracking_url · image_alt='title price_text 정보 카드' · as_of 10자 · group=🎟️ 전시·여행·숙소",
      e_new["image"] == "hub-img/affiliate/partner-coupang-travel-test-new-2027-info-card.png"
      and e_new["affiliate_url"] == FIX_NEW["tracking_url"] and e_new["image_alt"] == "테스트 신규 전동 눈썰매 체험권 2027 10,000원 정보 카드"
      and e_new["as_of"] == "2026-12-29" and e_new["valid_until"] == "2027-02-28"
      and e_new["group"] == H.PRODUCT_GROUP_DEFAULT == "🎟️ 전시·여행·숙소")
check("A19 Pages 검증 예산 확대 — 기본 20회×5초(≈100초) · 10:30 실측 빌드 지연 81초 대응(종전 8회≈40초)",
      H.PAGES_ATTEMPTS == 20 and H.PAGES_DELAY == 5.0 and 'os.environ.get("HUB_PAGES_ATTEMPTS") or "20"' in SRC
      and H.PAGES_ATTEMPTS * H.PAGES_DELAY >= 90)
check("A14 dump_partners(원본) == hub-partners.json 원문 바이트 그대로(indent=2 + 끝 줄바꿈 · 기존 포맷 보존)",
      H.dump_partners(ORIG_JSON) == ORIG_JSON_RAW and ORIG_JSON_RAW.endswith("\n"))
check("A15 _add_subtitle_label — 라벨 없으면 '… 에서 지금 챙길 만한 것' 앞에 추가 · 이미 있으면 그대로",
      H._add_subtitle_label("오늘의집 · 텐핑 · 알리익스프레스에서 지금 챙길 만한 것", "쿠팡트래블")
      == "오늘의집 · 텐핑 · 알리익스프레스 · 쿠팡트래블에서 지금 챙길 만한 것"
      and H._add_subtitle_label("오늘의집 · 쿠팡트래블에서 지금 챙길 만한 것", "쿠팡트래블") == "오늘의집 · 쿠팡트래블에서 지금 챙길 만한 것")
check("A16 잠금은 편집·git·Pages·상태 갱신보다 먼저 — commit_assets/commit_card/remove_card 소스 순서",
      all(SRC.index("acquire_lock(db)") < SRC.index(fn)
          for fn in ("CARD.stage_assets(root", "apply_card_to_hub(root", "remove_card_from_hub(root"))
      and SRC.count("token = acquire_lock(db)") == 3)
check("A17 대상 경로 한정 — dirty_tree fail-closed · staged_outside_paths · commit_files_mismatch 단어 존재",
      all(tok in SRC for tok in ("dirty_tree:", "staged_outside_paths:", "commit_files_mismatch:", "def _status_paths")))
check("A18 잠금 소유권 — lock_lost · renew_lock 호출 · 해제는 token 인자",
      "lock_lost" in SRC and "renew_lock(db, token)" in SRC and "release_lock(db, token)" in SRC)

# ====================================================================== B. 중복 사실 · merge → gate G-08
dup_existing = H.hub_dup_facts({"hub_slug": "partner-coupang-travel-yangju-snow-festival",
                                "tracking_url": "https://link.coupang.com/a/jRJlPDIKVU",
                                "title": "2027 양주눈꽃축제 눈썰매장 입장권"}, REPO_ROOT)
check("B1 기존 허브 카드(양주) — slug·추적 링크·제목 겹침 모두 True",
      dup_existing == {"hub_slug_exists": True, "tracking_url_exists": True, "title_overlap": True}, dup_existing)
dup_new = H.hub_dup_facts(FIX_NEW, REPO_ROOT)
check("B2 신규 상품 — hub-partners.json 겹침 0", dup_new == {"hub_slug_exists": False, "tracking_url_exists": False, "title_overlap": False}, dup_new)
merged_new = H.merge_dup_facts(G.db_dup_facts(), FIX_NEW, REPO_ROOT)
gate_new = G.run_gate(FIX_NEW, today=TODAY, dup=merged_new)
check("B3 merge_dup_facts → gate G-01~G-12 통과(신규 상품) · dup 5키 유지",
      gate_new["ok"] is True and all(k in merged_new for k in ("dedupe_30d", "tracking_30d", "hub_slug_exists", "title_overlap", "link_overlap")),
      gate_new.get("blocked_reason"))
dup_title = H.merge_dup_facts(G.db_dup_facts(), mutate(FIX_NEW, title="2027 양주눈꽃축제 눈썰매장 입장권 (~2027.02.14)"), REPO_ROOT)
r_title = G.run_gate(mutate(FIX_NEW, title="2027 양주눈꽃축제 눈썰매장 입장권 (~2027.02.14)"), today=TODAY, dup=dup_title)
check("B4 기존 허브 제목과 겹침 → gate G-08 'duplicate:title' 차단",
      r_title["ok"] is False and r_title["checks"]["G-08"]["reason"] == "duplicate:title", r_title["checks"]["G-08"])
dup_slug = H.merge_dup_facts(G.db_dup_facts(), mutate(FIX_NEW, hub_slug="partner-coupang-travel-yangju-snow-festival"), REPO_ROOT)
r_slug = G.run_gate(mutate(FIX_NEW, hub_slug="partner-coupang-travel-yangju-snow-festival"), today=TODAY, dup=dup_slug)
check("B5 기존 허브 slug 점유 → gate G-08 'duplicate:hub_slug'",
      r_slug["ok"] is False and r_slug["checks"]["G-08"]["reason"] == "duplicate:hub_slug", r_slug["checks"]["G-08"])
dup_link = H.merge_dup_facts(G.db_dup_facts(), mutate(FIX_NEW, tracking_url="https://link.coupang.com/a/jRJlPDIKVU"), REPO_ROOT)
r_link = G.run_gate(mutate(FIX_NEW, tracking_url="https://link.coupang.com/a/jRJlPDIKVU"), today=TODAY, dup=dup_link)
check("B6 기존 허브 추적 링크와 겹침 → link_overlap → gate G-08 'duplicate:link'",
      r_link["ok"] is False and r_link["checks"]["G-08"]["reason"] == "duplicate:link", r_link["checks"]["G-08"])
dup_db = H.merge_dup_facts(G.db_dup_facts(dedupe_30d=1), FIX_NEW, REPO_ROOT)
r_db = G.run_gate(FIX_NEW, today=TODAY, dup=dup_db)
check("B7 DB 사실 유지 — dedupe_30d=1 이면 gate 'duplicate:recent_30d' (hub 사실이 DB 사실을 덮지 않음)",
      dup_db["dedupe_30d"] == 1 and r_db["ok"] is False and r_db["checks"]["G-08"]["reason"] == "duplicate:recent_30d")
check("B8 hub-partners.json 없는 경로 → hub_dup_facts 모두 False(예외 없음)",
      H.hub_dup_facts(FIX_NEW, Path(tempfile.gettempdir()) / "no-such-hub-dir-xyz")
      == {"hub_slug_exists": False, "tracking_url_exists": False, "title_overlap": False})
# 2027-01-01 GJ — 자기 허브 카드(이미 커밋된 같은 행)는 중복이 아니다(그랜드 조선 제주 blocked duplicate:hub_slug 자가 오인 복구)
own_committed = {"hub_slug": "partner-coupang-travel-yangju-snow-festival",
                 "tracking_url": "https://link.coupang.com/a/jRJlPDIKVU",
                 "title": "2027 양주눈꽃축제 눈썰매장 입장권",
                 "hub_state": "committed", "hub_active": True}
check("B9 자기 허브 카드(hub_state=committed·hub_active) — hub_dup_facts 겹침 0(자기 중복 오인 0)",
      H.hub_dup_facts(own_committed, REPO_ROOT)
      == {"hub_slug_exists": False, "tracking_url_exists": False, "title_overlap": False},
      H.hub_dup_facts(own_committed, REPO_ROOT))
check("B10 같은 값이라도 아직 커밋 전(hub_state=none)이면 기존 카드 점유 → 겹침 True(차단 유지)",
      H.hub_dup_facts(dict(own_committed, hub_state="none", hub_active=False), REPO_ROOT)
      == {"hub_slug_exists": True, "tracking_url_exists": True, "title_overlap": True})

# ====================================================================== C. hub-partners.json · hub.html 파일 편집
TMP = Path(tempfile.mkdtemp(prefix="flyer2_hub_"))


def fresh_dir(name):
    d = TMP / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    (d / "hub-partners.json").write_text(ORIG_JSON_RAW, encoding="utf-8")
    (d / "hub.html").write_text(ORIG_HTML, encoding="utf-8")
    return d


d1 = fresh_dir("c1")
ap = H.apply_card_to_hub(d1, FIX_NEW, today="2026-12-29")
data1 = json.loads((d1 / "hub-partners.json").read_text(encoding="utf-8"))
check("C1 apply_card_to_hub — products N→N+1 · 기존 N건 무수정 · 마지막 = product_entry",
      ap.get("ok") is True and ap.get("already") is False and ap["count_before"] == N0 and ap["count_after"] == N0 + 1
      and data1["products"][:N0] == ORIG_JSON["products"] and data1["products"][-1] == e_new, (ap, N0))
check("C2 JSON 포맷 보존 — dump_partners 와 바이트 동일 · indent 2 · 끝 줄바꿈 · disclosures 무변경(이미 4곳 다 있음)",
      (d1 / "hub-partners.json").read_text(encoding="utf-8") == H.dump_partners(data1)
      and '\n  "products": [' in (d1 / "hub-partners.json").read_text(encoding="utf-8")
      and data1["disclosures"] == ORIG_JSON["disclosures"] and "disclosures" not in ap["changed"])
check("C3 hub.html 무변경 — 고지·subtitle·partner-sub 가 이미 다 있어 손대지 않는다(파일 목록 hub-partners.json 뿐)",
      (d1 / "hub.html").read_text(encoding="utf-8") == ORIG_HTML and ap["files"] == ["hub-partners.json"], ap.get("changed"))
raw_before = (d1 / "hub-partners.json").read_text(encoding="utf-8")
ap_again = H.apply_card_to_hub(d1, FIX_NEW, today="2026-12-29")
check("C4 같은 slug+추적 링크 다시 → ok True · already True · files [] · 파일 무변경",
      ap_again.get("ok") is True and ap_again.get("already") is True and ap_again.get("files") == []
      and (d1 / "hub-partners.json").read_text(encoding="utf-8") == raw_before)
ap_slug = H.apply_card_to_hub(d1, mutate(FIX_NEW, tracking_url="https://link.coupang.com/a/OTHER1111"), today="2026-12-29")
check("C5 같은 slug + 다른 추적 링크 → 거부 'duplicate_slug' · 파일 무변경",
      ap_slug.get("ok") is False and ap_slug.get("reason") == "duplicate_slug"
      and (d1 / "hub-partners.json").read_text(encoding="utf-8") == raw_before)
ap_url = H.apply_card_to_hub(d1, mutate(FIX_NEW, hub_slug="partner-coupang-travel-test-other"), today="2026-12-29")
check("C6 다른 slug + 같은 추적 링크 → 거부 'duplicate_tracking_url' · 파일 무변경",
      ap_url.get("ok") is False and ap_url.get("reason") == "duplicate_tracking_url"
      and (d1 / "hub-partners.json").read_text(encoding="utf-8") == raw_before)
check("C7 필수값 빈 값 → missing_field:<필드> (title / summary)",
      H.apply_card_to_hub(d1, mutate(FIX_NEW, hub_slug="partner-x-new", title=" ")).get("reason") == "missing_field:title"
      and H.apply_card_to_hub(d1, mutate(FIX_NEW, hub_slug="partner-x-new", summary=[])).get("reason") == "missing_field:summary")

d2 = fresh_dir("c2")
(d2 / "hub-partners.json").write_text('{"ok": true, "products": [}', encoding="utf-8")
bad_raw = (d2 / "hub-partners.json").read_text(encoding="utf-8")
ap_bad = H.apply_card_to_hub(d2, FIX_NEW, today="2026-12-29")
check("C8 깨진 hub-partners.json → 'hub_json_invalid' · 파일 쓰지 않음",
      ap_bad.get("ok") is False and ap_bad.get("reason") == "hub_json_invalid"
      and (d2 / "hub-partners.json").read_text(encoding="utf-8") == bad_raw)

# hub.html 고지·subtitle·partner-sub 보정(애드픽 줄을 지운 사본에 애드픽 상품 추가)
d3 = fresh_dir("c3")
j3 = json.loads(ORIG_JSON_RAW)
j3["disclosures"] = [x for x in j3["disclosures"] if "애드픽" not in x]
j3["subtitle"] = "오늘의집 · 텐핑 · 쿠팡트래블 · 알리익스프레스에서 지금 챙길 만한 것"
(d3 / "hub-partners.json").write_text(H.dump_partners(j3), encoding="utf-8")
h3 = ORIG_HTML
h3 = h3.replace("오늘의집 · 텐핑 · 쿠팡트래블 · 애드픽(트립닷컴) · 알리익스프레스에서 지금 챙길 만한 것",
                "오늘의집 · 텐핑 · 쿠팡트래블 · 알리익스프레스에서 지금 챙길 만한 것")
h3 = "\n".join(l for l in h3.splitlines() if "애드픽" not in l) + "\n"
(d3 / "hub.html").write_text(h3, encoding="utf-8")
ap3 = H.apply_card_to_hub(d3, FIX_ADPICK, today="2026-12-29")
data3 = json.loads((d3 / "hub-partners.json").read_text(encoding="utf-8"))
html3 = (d3 / "hub.html").read_text(encoding="utf-8")
disc_ap = G.disclosure_a("adpick")
t0, t1 = H._top_block(html3)
f0, f1 = H._footer_block(html3)
check("C9 hub.html·disclosures·subtitle 보정 — 빠진 애드픽 고지 줄·라벨을 되살린다",
      ap3.get("ok") is True and disc_ap in data3["disclosures"] and "애드픽" in data3["subtitle"]
      and disc_ap in html3[t0:t1] and disc_ap in html3[f0:f1] and "애드픽" in H._partner_sub_text(html3)
      and all(k in ap3["changed"] for k in ("disclosures", "subtitle", "hub_html_top", "hub_html_footer", "hub_html_sub"))
      and "hub.html" in ap3["files"], ap3.get("changed"))

rm3 = H.remove_card_from_hub(d3, FIX_ADPICK["hub_slug"], today="2026-12-29")
data3b = json.loads((d3 / "hub-partners.json").read_text(encoding="utf-8"))
check("C10 remove_card_from_hub — products N+1→N · 다른 항목·disclosures 그대로 · 원래 products 와 동일",
      rm3.get("ok") is True and rm3["count_before"] == N0 + 1 and rm3["count_after"] == N0
      and data3b["products"] == ORIG_JSON["products"] and data3b["disclosures"] == data3["disclosures"])
rm_absent = H.remove_card_from_hub(d3, "no-such-slug-xyz", today="2026-12-29")
check("C11 없는 slug 제거 → ok True · already True · files [] (멱등)",
      rm_absent.get("ok") is True and rm_absent.get("already") is True and rm_absent.get("files") == [])
d4 = fresh_dir("c4")
(d4 / "hub-partners.json").write_text("{broken", encoding="utf-8")
rm_bad = H.remove_card_from_hub(d4, "partner-x")
check("C12 깨진 JSON 에서 제거 시도 → 'hub_json_invalid' · 파일 쓰지 않음",
      rm_bad.get("ok") is False and rm_bad.get("reason") == "hub_json_invalid"
      and (d4 / "hub-partners.json").read_text(encoding="utf-8") == "{broken")

# ====================================================================== D. Pages 확인 헬퍼 (가짜 GET)
seen_urls = []


def fake_get_asset_ok(url):
    seen_urls.append(url)
    return 200, b"x" * 1234


def fake_get_asset_bad(url):
    seen_urls.append(url)
    return 200, b"x" * 10


pv1 = H.verify_pages_asset("hub-img/affiliate/a-info-card.png", 1234, http_get=fake_get_asset_ok, attempts=1, delay=0)
check("D1 verify_pages_asset — 200 + 바이트 일치 → ok · URL = PAGES_BASE/rel + cache-bust t=",
      pv1.get("ok") is True and pv1.get("bytes") == 1234
      and seen_urls[-1].startswith(H.PAGES_BASE + "/hub-img/affiliate/a-info-card.png?t="), seen_urls[-1])
pv2 = H.verify_pages_asset("hub-img/affiliate/a-info-card.png", 1234, http_get=fake_get_asset_bad, attempts=2, delay=0)
check("D2 verify_pages_asset — 바이트 불일치 → ok False · 'pages_asset_mismatch' · attempts 2",
      pv2.get("ok") is False and pv2.get("reason") == "pages_asset_mismatch" and pv2.get("attempts") == 2)
BODY11 = json.dumps({"products": [{"slug": "s1"}, {"slug": "s2"}]}, ensure_ascii=False).encode("utf-8")
BODY12 = json.dumps({"products": [{"slug": "s1"}, {"slug": "s2"}, {"slug": "s-new"}]}, ensure_ascii=False).encode("utf-8")
pv3 = H.verify_pages_card("s-new", 3, http_get=lambda u: (200, BODY12), attempts=1, delay=0)
check("D3 verify_pages_card — 200 + 새 slug 포함 + products 수 일치 → ok", pv3.get("ok") is True and pv3.get("count") == 3)
pv4 = H.verify_pages_card("s-new", 3, http_get=lambda u: (200, BODY11), attempts=2, delay=0)
check("D4 verify_pages_card — count 불일치/slug 없음 → ok False 'pages_card_mismatch'",
      pv4.get("ok") is False and pv4.get("reason") == "pages_card_mismatch")
pv5 = H.verify_pages_card("s-new", 3, http_get=lambda u: (404, b""), attempts=1, delay=0)
check("D5 verify_pages_card — 404 → ok False", pv5.get("ok") is False)
pv6 = H.verify_pages_removed("s-new", http_get=lambda u: (200, BODY11), attempts=1, delay=0)
check("D6 verify_pages_removed — slug 미포함 → ok", pv6.get("ok") is True)
pv7 = H.verify_pages_removed("s-new", http_get=lambda u: (200, BODY12), attempts=2, delay=0)
check("D7 verify_pages_removed — 아직 slug 있음 → ok False 'pages_remove_mismatch'",
      pv7.get("ok") is False and pv7.get("reason") == "pages_remove_mismatch")


# ====================================================================== E. git 커밋·푸시 흐름 (임시 저장소 + bare origin)
def make_repo(name):
    base = TMP / name
    if base.exists():
        shutil.rmtree(base)
    repo = base / "repo"
    repo.mkdir(parents=True)
    (repo / "hub-partners.json").write_text(ORIG_JSON_RAW, encoding="utf-8")
    (repo / "hub.html").write_text(ORIG_HTML, encoding="utf-8")
    (repo / "README.md").write_text("unrelated tracked file\n", encoding="utf-8")
    H._git(repo, "init", "-q")
    H._git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    H._git(repo, "config", "user.email", "test@example.com")
    H._git(repo, "config", "user.name", "test")
    H._git(repo, "add", "-A")
    H._git(repo, "commit", "-qm", "init")
    origin = base / "origin.git"
    H._git(base, "init", "-q", "--bare", "origin.git")
    H._git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
    H._git(repo, "remote", "add", "origin", str(origin))
    H._git(repo, "push", "-q", "-u", "origin", "main")
    return repo, origin


def git_out(cwd, *args):
    return H._git(cwd, *args)[1]


def fake_pages_from_repo(repo_root):
    def get(url):
        bare = url.split("?")[0]
        if bare.endswith("hub-partners.json"):
            return 200, (repo_root / "hub-partners.json").read_bytes()
        rel = bare.split("lab-studio-messenger/")[1]
        return 200, (repo_root / rel).read_bytes()
    return get


repo, origin = make_repo("e1")
incoming = TMP / "incoming.jpg"
shutil.copy2(YANGJU_IMG, incoming)
PAGES = fake_pages_from_repo(repo)
head0 = git_out(repo, "rev-parse", "--short", "HEAD").strip()
LOCK = {"id": H.HUB_LOCK_KEY}

# ① 자산 커밋 — 잠금(delete→insert) → 렌더·스테이지 → 커밋 → renew → Pages → set_hub_state → release (5쿼리)
db1 = FakeDB([], [LOCK], [LOCK], [{"id": FID}], [])
ra = H.commit_assets(db1, repo, FIX_NEW, incoming, http_get=PAGES, pages_attempts=1, pages_delay=0)
origin_files = [x for x in git_out(origin, "show", "--name-only", "--format=", "HEAD").splitlines() if x.strip()]
origin_msg = git_out(origin, "log", "-1", "--format=%s").strip()
check("E1 commit_assets — 카드 PNG·공식 JPG 2파일 커밋 1 · 메시지 'feat(hub): 제휴 추천 자산 — … 카드·공식 이미지'",
      ra.get("ok") is True and ra.get("hub_state") == "assets_committed"
      and origin_msg == "feat(hub): 제휴 추천 자산 — " + FIX_NEW["title"] + " 카드·공식 이미지"
      and sorted(origin_files) == sorted([ra["card_rel"], ra["media_rel"]]), (origin_msg, origin_files))
check("E2 commit_assets — hub_state='assets_committed' · card_path·media_path · 잠금 delete→insert→renew→state→release 5쿼리(소유 토큰 대조)",
      "hub_state = 'assets_committed'" in db1.joined and "card_path = '" + ra["card_rel"] + "'" in db1.joined
      and "media_path = '" + ra["media_rel"] + "'" in db1.joined
      and db1.sqls[0].startswith("delete from public.worker_claims") and "insert into public.worker_claims" in db1.sqls[1]
      and "update public.worker_claims set claimed_at = now()" in db1.sqls[2]
      and db1.sqls[-1].startswith("delete from public.worker_claims") and "and host = '" in db1.sqls[-1]
      and len(db1.sqls) == 5, len(db1.sqls))
cnt_before_retry = len(git_out(origin, "log", "--oneline").splitlines())
db1b = FakeDB([], [LOCK], [LOCK], [{"id": FID}], [])
ra2 = H.commit_assets(db1b, repo, FIX_NEW, incoming, http_get=PAGES, pages_attempts=1, pages_delay=0)
cnt_after_retry = len(git_out(origin, "log", "--oneline").splitlines())
check("E3 commit_assets 재시도(이미 커밋됨) → ok True · no_changes True · 새 커밋 0 (멱등)",
      ra2.get("ok") is True and ra2.get("no_changes") is True and cnt_before_retry == cnt_after_retry)

# ② 카드 커밋 — 잠금 → 편집 → 커밋 → renew → Pages → mark_posted → release
dbc = FakeDB([], [LOCK], [LOCK], [{"id": FID}], [])
rc = H.commit_card(dbc, repo, FIX_NEW, http_get=PAGES, pages_attempts=1, pages_delay=0, today="2026-12-29")
origin_json = json.loads(git_out(origin, "show", "HEAD:hub-partners.json"))
origin_card_msg = git_out(origin, "log", "-1", "--format=%s").strip()
origin_card_files = [x for x in git_out(origin, "show", "--name-only", "--format=", "HEAD").splitlines() if x.strip()]
check("E4 commit_card — products N→N+1 커밋(대상 파일만 = hub-partners.json) · 메시지 'feat(hub): 제휴 추천 — 쿠팡트래블 <제목> 추가 (정보 카드·대가성 고지)'",
      rc.get("ok") is True and rc.get("count_before") == N0 and rc.get("count_after") == N0 + 1
      and len(origin_json["products"]) == N0 + 1 and origin_json["products"][-1]["slug"] == FIX_NEW["hub_slug"]
      and origin_card_msg == "feat(hub): 제휴 추천 — 쿠팡트래블 " + FIX_NEW["title"] + " 추가 (정보 카드·대가성 고지)"
      and origin_card_files == ["hub-partners.json"], (origin_card_msg, origin_card_files))
check("E5 commit_card — store.mark_posted 로 status='posted' · hub_state='committed' · hub_active=true · posted True",
      rc.get("posted") is True and "status = 'posted'" in dbc.joined and "hub_state = 'committed'" in dbc.joined
      and "hub_active = true" in dbc.joined and "status = 'partial'" in dbc.joined)

dbc2 = FakeDB([], [LOCK], [LOCK], [{"id": FID}], [])
rc2 = H.commit_card(dbc2, repo, FIX_NEW, http_get=PAGES, pages_attempts=1, pages_delay=0, today="2026-12-29")
check("E6 commit_card 재시도 — 이미 있는 카드 · no_changes True · Pages 확인 후 상태 갱신",
      rc2.get("ok") is True and rc2.get("no_changes") is True and "status = 'posted'" in dbc2.joined)

# mark_posted 0행(완료 조건 미달) → set_hub_state('committed', hub_active=true) 로 보정 → ok True · posted False
dbf = FakeDB([], [LOCK], [LOCK], [], [{"id": FID}], [])
rcf = H.commit_card(dbf, repo, FIX_NEW, http_get=PAGES, pages_attempts=1, pages_delay=0, today="2026-12-29")
check("E7 mark_posted 미달 → posted False · set_hub_state('committed', hub_active=true, hub_committed_at) 보정 · ok True",
      rcf.get("ok") is True and rcf.get("posted") is False and "hub_state = 'committed'" in dbf.sqls[4]
      and "hub_active = true" in dbf.sqls[4] and "hub_committed_at = '" in dbf.sqls[4], dbf.sqls[4][:200])

# mark_posted 도 0행이고 set_hub_state 도 0행 → state_update_failed (허위 완료 금지)
dbf2 = FakeDB([], [LOCK], [LOCK], [], [], [])
rcf2 = H.commit_card(dbf2, repo, FIX_NEW, http_get=PAGES, pages_attempts=1, pages_delay=0, today="2026-12-29")
check("E8 mark_posted·set_hub_state 모두 0행 → ok False · reason='state_update_failed' · posted False (허위 완료 금지)",
      rcf2.get("ok") is False and rcf2.get("reason") == "state_update_failed" and rcf2.get("posted") is False, rcf2)

# ③ 제거 — 잠금 → remove → 커밋 → renew → Pages → mark_hub_removed → release
dbr = FakeDB([], [LOCK], [LOCK], [{"id": FID}], [])
rr = H.remove_card(dbr, repo, FIX_NEW, http_get=PAGES, pages_attempts=1, pages_delay=0, today="2026-12-29")
origin_json2 = json.loads(git_out(origin, "show", "HEAD:hub-partners.json"))
origin_rm_msg = git_out(origin, "log", "-1", "--format=%s").strip()
check("E9 remove_card — slug 제거 커밋 'feat(hub): 제휴 추천 제거 — <slug>' · origin N건 · hub_state='removed' · hub_active=false",
      rr.get("ok") is True and rr.get("removed") is True and len(origin_json2["products"]) == N0
      and origin_rm_msg == "feat(hub): 제휴 추천 제거 — " + FIX_NEW["hub_slug"]
      and "hub_state = 'removed'" in dbr.joined and "hub_active = false" in dbr.joined, (origin_rm_msg, rr))

# ④ push 실패 → 대상 경로만 원복 · 상태 갱신 없음 · 잠금 해제
repo2, origin2 = make_repo("e2")
head_before = git_out(repo2, "rev-parse", "--short", "HEAD").strip()
PAGES2 = fake_pages_from_repo(repo2)


def bad_push_git(repo_root, *args, **kw):
    if args and args[0] == "push":
        return 1, "rejected (simulated)"
    if args and args[0] == "pull":
        return 1, "pull failed (simulated)"
    return H._git(repo_root, *args, **kw)


dbx = FakeDB([], [LOCK], [])
rx = H.commit_assets(dbx, repo2, FIX_NEW, incoming, http_get=PAGES2, pages_attempts=1, pages_delay=0, git_func=bad_push_git)
check("E10 push 실패 → ok False 'git_commit_failed' · HEAD 원복 · 카드 파일 안 남음 · hub_state 갱신 없음 · 잠금 해제",
      rx.get("ok") is False and rx.get("reason") == "git_commit_failed"
      and git_out(repo2, "rev-parse", "--short", "HEAD").strip() == head_before
      and not (repo2 / "hub-img/affiliate/partner-coupang-travel-test-new-2027-info-card.png").exists()
      and "update public.flyer_items" not in dbx.joined and dbx.sqls[-1].startswith("delete from public.worker_claims")
      and git_out(repo2, "status", "--porcelain").strip() == "", rx)

# ⑤ 잠금 사용 중 → lock_busy · 파일 편집·커밋 0 · 작업트리 무변경 (편집은 잠금 안에서만)
repo3, origin3 = make_repo("e3")
PAGES3 = fake_pages_from_repo(repo3)
head3 = git_out(repo3, "rev-parse", "--short", "HEAD").strip()
json3_before = (repo3 / "hub-partners.json").read_bytes()
html3_before = (repo3 / "hub.html").read_bytes()
dbl = FakeDB([], [])
rl = H.commit_assets(dbl, repo3, FIX_NEW, incoming, http_get=PAGES3, pages_attempts=1, pages_delay=0)
check("E11 잠금 사용 중(INSERT 0행) → commit_assets 'lock_busy' · 스테이지(카드 파일) 미생성 · SQL 2개 · 커밋 0",
      rl.get("ok") is False and rl.get("reason") == "lock_busy" and len(dbl.sqls) == 2
      and not (repo3 / "hub-img/affiliate/partner-coupang-travel-test-new-2027-info-card.png").exists()
      and git_out(repo3, "rev-parse", "--short", "HEAD").strip() == head3 and "update public.flyer_items" not in dbl.joined)
dbl2 = FakeDB([], [])
rl2 = H.commit_card(dbl2, repo3, FIX_NEW, http_get=PAGES3, pages_attempts=1, pages_delay=0, today="2026-12-29")
check("E12 잠금 사용 중 → commit_card 'lock_busy' · hub-partners.json·hub.html 무변경 · 작업트리 깨끗 · 커밋 0",
      rl2.get("ok") is False and rl2.get("reason") == "lock_busy"
      and (repo3 / "hub-partners.json").read_bytes() == json3_before and (repo3 / "hub.html").read_bytes() == html3_before
      and git_out(repo3, "status", "--porcelain").strip() == "", rl2)

# Pages 404 → 상태 갱신 없음 · 잠금 해제
dbp = FakeDB([], [LOCK], [LOCK], [])
rp = H.commit_assets(dbp, repo3, FIX_NEW, incoming, http_get=lambda u: (404, b""), pages_attempts=1, pages_delay=0)
check("E13 Pages 404 → ok False 'pages_verify_failed' · hub_state 갱신 없음 · 잠금 해제",
      rp.get("ok") is False and rp.get("reason") == "pages_verify_failed"
      and "update public.flyer_items" not in dbp.joined and dbp.sqls[-1].startswith("delete from public.worker_claims"), rp)

# ⑥ lock_lost — 보유 중 갱신(renew)이 0행(만료·탈취)이면 진행 중단
dblost = FakeDB([], [LOCK], [], [])
rlo = H.commit_assets(dblost, repo3, FIX_NEW, incoming, http_get=PAGES3, pages_attempts=1, pages_delay=0)
check("E14 renew 0행(만료·탈취) → ok False 'lock_lost' · 상태 갱신 없음 · 잠금 해제는 내 토큰 조건",
      rlo.get("ok") is False and rlo.get("reason") == "lock_lost" and "update public.flyer_items" not in dblost.joined
      and dblost.sqls[-1].startswith("delete from public.worker_claims") and "and host = '" in dblost.sqls[-1], rlo)

# ⑦ git commit 자체 실패 → 대상 경로만 원복(작업 트리 깨끗 · 무관 파일 보존)
repo4, origin4 = make_repo("e4")
PAGES4 = fake_pages_from_repo(repo4)
head4 = git_out(repo4, "rev-parse", "--short", "HEAD").strip()


def bad_commit_git(repo_root, *args, **kw):
    if args and args[0] == "commit":
        return 1, "commit failed (simulated)"
    return H._git(repo_root, *args, **kw)


dbcm = FakeDB([], [LOCK], [])
rcm = H.commit_assets(dbcm, repo4, FIX_NEW, incoming, http_get=PAGES4, pages_attempts=1, pages_delay=0, git_func=bad_commit_git)
status4 = git_out(repo4, "status", "--porcelain")
check("E15 git commit 실패 → ok False 'git_commit_failed' · HEAD 그대로 · 작업 트리 깨끗(대상만 원복)",
      rcm.get("ok") is False and rcm.get("reason") == "git_commit_failed"
      and git_out(repo4, "rev-parse", "--short", "HEAD").strip() == head4 and status4.strip() == "", status4[:200])

# ⑧ dirty_tree — 대상 밖 tracked 변경이 있으면 fail-closed(섞임 0) · 무관 파일 보존 · 우리 편집 원복
repo5, origin5 = make_repo("e5")
PAGES5 = fake_pages_from_repo(repo5)
(repo5 / "README.md").write_text("unrelated local edit\n", encoding="utf-8")
json5_before = (repo5 / "hub-partners.json").read_bytes()
head5 = git_out(repo5, "rev-parse", "--short", "HEAD").strip()
dbd = FakeDB([], [LOCK], [])
rd = H.commit_card(dbd, repo5, FIX_NEW, http_get=PAGES5, pages_attempts=1, pages_delay=0, today="2026-12-29")
check("E16 대상 밖 tracked 변경(dirty_tree) → fail-closed 'git_commit_failed' · 편집 원복 · 무관 파일 보존 · 커밋 0",
      rd.get("ok") is False and rd.get("reason") == "git_commit_failed" and "dirty_tree" in (rd.get("detail") or "")
      and (repo5 / "hub-partners.json").read_bytes() == json5_before
      and (repo5 / "README.md").read_text(encoding="utf-8") == "unrelated local edit\n"
      and git_out(repo5, "rev-parse", "--short", "HEAD").strip() == head5, rd)

# ⑨ _revert 는 대상 경로만 되돌린다 — 무관한 dirty 파일 보존 · git reset --hard 안 씀
base5 = git_out(repo5, "rev-parse", "HEAD").strip()
(repo5 / "hub-partners.json").write_text((repo5 / "hub-partners.json").read_text(encoding="utf-8") + " ", encoding="utf-8")
H._git(repo5, "commit", "-qam", "simulated our commit")
H._revert(repo5, base5, False, ["hub-partners.json"], H._git)
check("E17 _revert — HEAD base 복귀 · 대상 파일 원상 · 무관한 dirty(README.md) 보존(작업트리 전체 삭제 안 함)",
      git_out(repo5, "rev-parse", "HEAD").strip() == base5
      and (repo5 / "hub-partners.json").read_bytes() == json5_before
      and (repo5 / "README.md").read_text(encoding="utf-8") == "unrelated local edit\n")

# ⑩ 잠금 SQL — 만료 회수 · ON CONFLICT · 소유 토큰 host · renew · release(내 토큰만)
dblk = FakeDB([], [LOCK])
tok = H.acquire_lock(dblk, host="test-host")
lk_ok_sql = ("claimed_at < now() - interval '600 seconds'" in dblk.sqls[0]
             and "agent_key = 'flyer_hub_lock'" in dblk.sqls[0]
             and "on conflict (message_id) do nothing returning" in dblk.sqls[1]
             and H.HUB_LOCK_KEY in dblk.sqls[1] and ("test-host#" in tok) and (tok in dblk.sqls[1]))
dblk2 = FakeDB([], [])
lk2 = H.acquire_lock(dblk2)
dblk3 = FakeDB([LOCK])
rn = H.renew_lock(dblk3, tok)
dblk4 = FakeDB([])
H.release_lock(dblk4, tok)
check("E18 worker_claims 잠금 SQL — 만료 600초 회수 · ON CONFLICT RETURNING · 토큰 'host#uuid' · renew/release 는 host=토큰 조건 · 실패 ''",
      bool(tok) and lk2 == "" and lk_ok_sql and rn is True
      and "and host = '" + tok + "'" in dblk3.sqls[0]
      and dblk4.sqls[0].startswith("delete from public.worker_claims") and "and host = '" + tok + "'" in dblk4.sqls[0],
      (tok[:20], lk2))
dblk5 = FakeDB([])
H.release_lock(dblk5, "someone-else#abc")
check("E19 release_lock — 남의 토큰(host)으로는 지워지지 않는다(SQL 이 host = '자기 토큰' 조건)",
      "and host = 'someone-else#abc'" in dblk5.sqls[0] and H.release_lock(FakeDB([]), "") is False)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
