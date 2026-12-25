# -*- coding: utf-8 -*-
"""selfcheck_blog_handoff.py — 네이버 블로그 원자료함 평일 09:00 자동 등록 (2026-12-26 BR) 자체 점검.

통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL (n건 ...) · exit 1
네트워크·실 DB·실 노션 호출 없음 — 모의 객체(FakeDB · FakeNotion · monkeypatch)만 사용한다.
"""
import inspect
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_blog_handoff as MW  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
import mw_messages  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 26, 9, 0, 0, tzinfo=KST)     # 토요일 — 후보 판정 시각으로만 쓴다(run_date 는 따로 준다)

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


# ---------------------------------------------------------------- 모의 객체
class HttpErr(Exception):
    def __init__(self, status, msg="http error"):
        super().__init__(msg)
        self.status = int(status)


def _rich(text):
    return [{"type": "text", "text": {"content": text}, "plain_text": text}]


def make_page(pid, title, kind="일상·정보", status="원자료 대기", channel="쉼표의자리", date="",
              src_url="", aff_url="", points="", memo="", created_time="", archived=False):
    """노션 API GET /pages 응답 모양 그대로."""
    return {
        "object": "page", "id": pid, "url": "https://app.notion.com/p/" + pid.replace("-", ""),
        "created_time": created_time, "archived": archived,
        "properties": {
            "제목": {"title": _rich(title) if title else []},
            "유형": {"select": {"name": kind} if kind else None},
            "상태": {"select": {"name": status} if status else None},
            "채널": {"select": {"name": channel} if channel else None},
            "날짜": {"date": {"start": date} if date else None},
            "원본 링크": {"url": src_url or None},
            "제휴 링크": {"url": aff_url or None},
            "핵심 포인트": {"rich_text": _rich(points) if points else []},
            "사진/비고": {"rich_text": _rich(memo) if memo else []},
            "블로그 발행 URL": {"url": None},
        },
    }


def _resp_props(props):
    out = {}
    for name, val in (props or {}).items():
        if not isinstance(val, dict):
            continue
        if "title" in val:
            out[name] = {"title": val["title"]}
        elif "select" in val:
            out[name] = {"select": val["select"]}
        elif "date" in val:
            out[name] = {"date": val["date"]}
        elif "url" in val:
            out[name] = {"url": val["url"]}
        elif "rich_text" in val:
            out[name] = {"rich_text": val["rich_text"]}
    return out


class FakeNotion:
    """노션 API 대역 — POST /databases/{id}/query · POST /pages · GET /pages/{id}."""

    def __init__(self, pages=None, fail_query=None, fail_create=None, fail_get=None):
        self.pages = list(pages or [])
        self.calls = []
        self.fail_query = fail_query
        self.fail_create = fail_create
        self.fail_get = fail_get
        self._n = 0

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "POST" and path.endswith("/query"):
            if self.fail_query:
                raise HttpErr(self.fail_query, "query failed")
            return {"object": "list", "results": self.pages, "has_more": False, "next_cursor": None}
        if method == "POST" and path == "/pages":
            if self.fail_create:
                raise HttpErr(self.fail_create, "create failed")
            self._n += 1
            pid = "new-page-%04d" % self._n
            page = {"object": "page", "id": pid, "url": "https://app.notion.com/p/" + pid,
                    "created_time": "2026-12-26T00:00:00.000Z", "archived": False,
                    "properties": _resp_props((body or {}).get("properties") or {})}
            self.pages.append(page)
            return page
        if method == "GET" and path.startswith("/pages/"):
            if self.fail_get:
                raise HttpErr(self.fail_get, "get failed")
            pid = path.split("/pages/", 1)[1].replace("-", "")
            for page in self.pages:
                if str(page.get("id") or "").replace("-", "") == pid:
                    return page
            raise HttpErr(404, "not found")
        raise HttpErr(400, "unexpected " + str(method) + " " + str(path))

    def creates(self):
        return [c for c in self.calls if c[0] == "POST" and c[1] == "/pages"]


class FakeDB:
    """Supabase SQL 대역 — SQL 문자열의 표 이름으로 응답을 고른다."""

    def __init__(self, daily=None, reviews=None, hubs=None, yt_key="yt-key", evidence=None, fail=None):
        self.sqls = []
        self.daily = daily or []
        self.reviews = reviews or []
        self.hubs = hubs or []
        self.yt_key = yt_key
        self.evidence = evidence if evidence is not None else {}
        self.fail = fail or ""

    def q(self, sql):
        self.sqls.append(sql)
        low = sql.lower()
        if self.fail and self.fail in low:
            raise RuntimeError("db down")
        if "sns_logs" in low:
            return [{"rows": self.daily}]
        if "mp4_reviews" in low:
            return [{"rows": self.reviews}]
        if "commerce_products" in low:
            return [{"rows": self.hubs}]
        if "yt_api_key" in low:
            return [{"k": self.yt_key}]
        if "schedule_runs" in low:
            return [{"rows": [{"evidence": self.evidence}]}]
        return [{"rows": []}]


# ---------------------------------------------------------------- 실측 모양 표본 (2026-12-26 03:xx KST 읽기 전용 실측)
D_한장 = {"id": "15a2cf6c-7b9b-425d-bae9-253b42405571", "channel": "commafinds", "topic": "주방 후드 필터 청소 주기",
          "body": "후드 필터는 기름때가 쌓이면 공기 흐름이 약해져 요리할 때 연기가 더 많이 남는 경우가 있습니다. 보통 1~2개월에 한 번 정도 "
                  "물에 적신 천이나 부드러운 브러시로 닦아 주면 됩니다. #주방정리 #후드청소",
          "posted_url": "https://www.threads.com/@alzzajikgu/post/DhXdahAk5ko",
          "created_at": "2026-12-25 07:00:40.089428+00", "slot_key": "promo-bg-1600"}
D_현관 = {"id": "7b2e04eb-b590-4c85-90bd-34036f14cc71", "channel": "comma", "topic": "원룸 현관 신발·외투 정리",
          "body": "현관에 신발과 외투가 늘어져 있으면 공간이 좁아 보이고 발걸음이 무거워지기 쉬워요. 작은 수납함이나 벽걸이 선반을 활용하면 "
                  "깔끔하게 구분할 수 있고, 사용 빈도에 따라 높이를 조절하면 찾기도 편합니다. #원룸살림 #현관정리",
          "posted_url": "https://www.threads.com/@comma.seat/post/DhWvcVBkxf0",
          "created_at": "2026-12-25 01:00:26.286307+00", "slot_key": "promo-bg-1000"}
D_프로필 = {"id": "f45d10f2-7ea0-4433-b2a4-5affaf4e4b49", "channel": "commafinds", "topic": "원룸 침대 시트·이불 관리",
            "body": "원룸 침대는 공간이 제한돼서 시트와 이불을 정리할 때도 효율이 중요해요. 계절이 바뀔 때마다 가볍게 세탁하고, "
                    "햇볕에 충분히 말려 두면 냄새도 잡히고 보관도 깔끔합니다.",
            "posted_url": "https://www.threads.com/@alzzajikgu",
            "created_at": "2026-12-24 07:00:19.539522+00", "slot_key": "promo-bg-1600"}
DAILY = [D_한장, D_현관, D_프로필]     # daily_sql 이 최신 게시 순으로 준다고 가정

R_UGREEN = {"id": "170c9910-7f77-4a9d-b388-ccc78d271178", "channel": "commafinds",
            "title": "22,925원 UGREEN 블루투스 5.4 무선 마우스 Mouse", "upload_status": "uploaded",
            "upload_video_id": "whFcswDpRMM", "upload_url": "https://www.youtube.com/shorts/whFcswDpRMM",
            "uploaded_at": "2026-12-25 08:42:02.051889+00",
            "meta": {"link": "https://s.click.aliexpress.com/e/_c37zEXPc",
                     "publish_at": "2026-12-25T18:11:55.299302+09:00", "publish_at_utc": "2026-12-25T09:11:55Z",
                     "hub": {"ok": True, "slug": "cab-440670c13c7581e8b831c82adf47107c"},
                     "cabinet": {"page_id": "440670c1-3c75-81e8-b831-c82adf47107c"}}}
R_UGREEN_OLD = {"id": "7cf5992e-8deb-4c63-9657-882187c004bc", "channel": "commafinds",
                "title": "22,925원 UGREEN 블루투스 5.4 무선 마우스 Mouse", "upload_status": "uploaded",
                "upload_video_id": "SQPVm2diIcI", "upload_url": "https://www.youtube.com/shorts/SQPVm2diIcI",
                "uploaded_at": "2026-12-25 07:08:23.508401+00",
                "meta": {"link": "https://s.click.aliexpress.com/e/_c37zEXPc",
                         "publish_at": "2026-12-25T16:38:16.659765+09:00", "publish_at_utc": "2026-12-25T07:38:16Z",
                         "hub": {"ok": True, "slug": "cab-440670c13c7581e8b831c82adf47107c"},
                         "cabinet": {"page_id": "440670c1-3c75-81e8-b831-c82adf47107c"}}}
R_PADDLE = {"id": "32f2d67e-ee24-451c-9fce-a7283d094f34", "channel": "comma",
            "title": "패들2개 29,800원이면, 오늘 바로 코트로 끝", "upload_status": "uploaded",
            "upload_video_id": "B6jBVO6RQOw", "upload_url": "https://www.youtube.com/shorts/B6jBVO6RQOw",
            "uploaded_at": "2026-12-24 21:29:39.457367+00",
            "meta": {"link": "https://link.coupang.com/a/jKNkwcK1me",
                     "publish_at": "2026-12-25T06:59:32.047029+09:00", "publish_at_utc": "2026-12-24T21:59:32Z",
                     "cabinet": {"page_id": "43f670c1-3c75-819a-ae70-d4ea53fe754c"}}}
R_BRITA = {"id": "e0ff9b77-a421-4d5e-8924-f3898c94c5cf", "channel": "comma",
           "title": "브리타 필터 3개 21,200원", "upload_status": "uploaded",
           "upload_video_id": "YMgvpAd6rU4", "upload_url": "https://www.youtube.com/shorts/YMgvpAd6rU4",
           "uploaded_at": "2026-12-24 08:37:20.258771+00",
           "meta": {"link": "https://link.coupang.com/a/jJVFw2ihvU",
                    "publish_at": "2026-12-24T18:07:16.480848+09:00", "publish_at_utc": "2026-12-24T09:07:16Z",
                    "cabinet": {"page_id": "43f670c1-3c75-818e-9f78-fb392789d66c"}}}
R_SHELF = {"id": "75a9baf4-bf45-4375-850d-03eb03f670d7", "channel": "comma",
           "title": "못 없이 붙이는 욕실선반, 1개 14,800원이면 끝", "upload_status": "uploaded",
           "upload_video_id": "0Z6ez4AgqcI", "upload_url": "https://www.youtube.com/shorts/0Z6ez4AgqcI",
           "uploaded_at": "2026-12-25 18:00:44.008673+00",
           "meta": {"link": "https://www.coupang.com/vp/products/6113826795?itemId=11540089309&vendorItemId=78815112535",
                    "publish_at": "2026-12-26T03:30:34.568757+09:00", "publish_at_utc": "2026-12-25T18:30:34Z",
                    "cabinet": {"page_id": "441670c1-3c75-8145-ae4e-c9bf63e83713"}}}
REVIEWS = [R_UGREEN, R_UGREEN_OLD, R_PADDLE, R_BRITA, R_SHELF]

IMG = "https://odqxvjmllpmpbqgrdeyv.supabase.co/storage/v1/object/public/mp4-reviews/commerce/"
H_UGREEN = {"slug": "cab-440670c13c7581e8b831c82adf47107c", "channel": "commafinds", "active": True,
            "affiliate_url": "https://s.click.aliexpress.com/e/_c37zEXPc", "updated_at": "2026-12-25 08:42:00+00",
            "title": "UGREEN 블루투스 5.4 무선 마우스 Mouse", "price": 22925, "shipping_fee": None,
            "shipping_days": "", "origin": "",
            "images": [IMG + "cab-440670c13c7581e8b831c82adf47107c-%d.jpg" % i for i in (1, 2, 3, 4)],
            "specs": ["블루투스 5.4+2.4G", "5000DPI", "6버튼"], "selling_points": []}
H_PADDLE = {"slug": "comma-crnk-pickleball", "channel": "comma", "active": True,
            "affiliate_url": "https://link.coupang.com/a/jKNkwcK1me", "updated_at": "2026-12-25 06:44:45+00",
            "title": "CRNK 피클볼 세트 패들 2개 공 4개 가방 포함", "price": 29800, "shipping_fee": 0,
            "shipping_days": "", "origin": "중국산(아날로그플러스(주))",
            "images": [IMG + "comma-crnk-pickleball-%d.jpg" % i for i in (1, 2, 3, 4)],
            "specs": {"색상": "블루 / 블랙", "재질": "파이버글라스 + 허니콤 구조", "정가": "69,800원 → 29,800원 (57% 할인)",
                      "가격 확인": "2026-12-25 네이버 브랜드스토어·쿠팡 가격비교 확인"},
            "selling_points": ["패들 2개 · 공 4개 · 가방 1개가 한 세트", "초경량 파이버글래스"]}
H_BRITA = {"slug": "comma-brita-filter-3pack", "channel": "comma", "active": True,
           "affiliate_url": "https://link.coupang.com/a/jJVFw2ihvU", "updated_at": "2026-12-25 04:12:00+00",
           "title": "브리타 정수기 필터 막스트라 프로 퓨어 퍼포먼스 3개입", "price": 21200, "shipping_fee": 0,
           "shipping_days": "로켓배송", "origin": "중국산",
           "images": [IMG + "comma-brita-filter-%d.jpg" % i for i in (1, 2, 3, 4)],
           "specs": {"인증": "KC품질마크", "재질": "부직포(PET) · 활성탄 · 이온교환수지",
                     "교체 주기": "150L 또는 약 4주마다 필터 1개 교체"},
           "selling_points": ["4단계 필터", "필터 3개입(3개월분)"]}
HUBS = [H_UGREEN, H_PADDLE, H_BRITA]
PUBLIC = {"whFcswDpRMM", "B6jBVO6RQOw", "YMgvpAd6rU4"}     # YouTube Data API 실측: 이 3개만 public


def _fake_public(public=None, err="", calls=None):
    def _fn(db, video_ids, now=None):
        if calls is not None:
            calls.append(list(video_ids or []))
        if err:
            return set(), err
        return set(public if public is not None else PUBLIC), ""
    return _fn


# ---------------------------------------------------------------- 1) 상수
def test_constants():
    check("상수: 원자료함 DB id · data source id · 상태/유형/채널 이름이 노션 스키마와 글자 그대로",
          MW.BLOG_DB_ID == "441670c1-3c75-81e7-88ab-d5c4c4d6738a"
          and MW.BLOG_DATA_SOURCE_ID == "441670c1-3c75-81b0-acb4-000bd6b07e50"
          and MW.KIND_DAILY == "일상·정보" and MW.KIND_PRODUCT == "상품·제휴"
          and MW.STATUS_READY == "원자료 대기" and MW.STATUS_HOLD == "보류"
          and MW.CHANNEL_LABEL == {"comma": "쉼표의자리", "commafinds": "쉼표 직구템"}
          and MW.THREADS_ACCOUNT == {"comma": "@comma.seat", "commafinds": "@alzzajikgu"}
          and MW.HISTORY_WINDOW == 10 and MW.TEXT_LIMIT < 2000,
          f"{MW.BLOG_DB_ID} / {MW.TEXT_LIMIT}")
    check("상수: 노션 rich_text 상한(1900) 아래로 자르는 _clip — 경계값·빈 값",
          MW._clip("가" * 1900, 1900) == "가" * 1900
          and len(MW._clip("가" * 2500, 1900)) == 1900 and MW._clip("가" * 2500, 1900).endswith("…")
          and MW._clip(None, 10) == "" and MW._clip("  ", 10) == "")
    check("도우미: _kst_date — UTC 문자열을 KST 날짜로 · _norm_topic — 공백·기호 무시",
          MW._kst_date("2026-12-25 18:17:32.765028+00") == "2026-12-26"
          and MW._kst_date("2026-12-25T18:11:55Z") == "2026-12-26"
          and MW._kst_date("2026-12-25T06:59:32+09:00") == "2026-12-25"
          and MW._kst_date("") == ""
          and MW._norm_topic("주방 후드 필터 청소 주기") == MW._norm_topic("주방후드 필터청소주기"))
    check("도우미: _as_kst — naive 는 KST 로 · tz 가 있으면 KST 로 변환",
          MW._as_kst(datetime(2026, 12, 26, 9, 0)).utcoffset() == timedelta(hours=9)
          and MW._as_kst(datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc)).hour == 9)


# ---------------------------------------------------------------- 2) 노션 행 해석
def test_parse_rows():
    page = make_page("11111111-1111-1111-1111-111111111111", "원룸 현관 신발·외투 정리", kind="일상·정보",
                     status="원자료 대기", channel="쉼표의자리", date="2026-12-25",
                     src_url="https://www.threads.com/@comma.seat/post/DhWvcVBkxf0",
                     points="• 주제 — 원룸 현관 신발·외투 정리", memo="사진 없음 · 원천ID=sns:7b2e04eb-b590-4c85-90bd-34036f14cc71",
                     created_time="2026-12-25T00:00:00.000Z")
    row = MW.parse_page(page)
    check("parse_page: 제목·유형·상태·채널·날짜·원본 링크·제휴 링크·핵심 포인트·사진/비고 를 꺼낸다",
          row["title"] == "원룸 현관 신발·외투 정리" and row["kind"] == "일상·정보" and row["status"] == "원자료 대기"
          and row["channel"] == "쉼표의자리" and row["date"] == "2026-12-25"
          and row["source_url"].endswith("/DhWvcVBkxf0") and row["affiliate_url"] == ""
          and row["points"].startswith("• 주제 — ") and "원천ID=sns:" in row["memo"]
          and row["page_id"] == "11111111-1111-1111-1111-111111111111",
          json.dumps(row, ensure_ascii=False)[:160])
    check("parse_page: 속성이 비어 있거나 모양이 달라도 예외 없이 빈 값",
          MW.parse_page({})["title"] == "" and MW.parse_page({"properties": {"제목": None}})["title"] == ""
          and MW.parse_page({"properties": {"날짜": {"date": None}}})["date"] == "")

    guide = make_page("22222222-2222-2222-2222-222222222222", "📌 [운영 지침] 네이버 블로그 7:3 원자료 전달·발행 규칙 (뮤즈·집 서버 공용)",
                      kind="일상·정보", status="보류", channel="공통", date="")
    hold = make_page("33333333-3333-3333-3333-333333333333", "그냥 보류한 주제", status="보류")
    hold2 = make_page("44444444-4444-4444-4444-444444444444", "📌 [운영 지침] 제목만 지침", status="원자료 대기")
    archived = make_page("55555555-5555-5555-5555-555555555555", "삭제된 행", status="발행 완료", archived=True)
    normal = make_page("66666666-6666-6666-6666-666666666666", "평범한 주제", status="원자료 대기", date="2026-12-24")
    rows = [MW.parse_page(p) for p in (guide, hold, hold2, archived, normal)]
    check("지침·보류 제외: 상태=보류(지침 행) · 제목 '📌 [운영 지침]' · archived 는 active 가 아니다",
          MW.is_guide_row(rows[0]) and MW.is_guide_row(rows[1]) and MW.is_guide_row(rows[2])
          and not MW.is_active_row(rows[0]) and not MW.is_active_row(rows[1])
          and not MW.is_active_row(rows[2]) and not MW.is_active_row(rows[3])
          and MW.is_active_row(rows[4]) and not MW.is_guide_row(rows[4]),
          json.dumps([MW.is_active_row(r) for r in rows]))
    check("used_sources: 보류·지침 행은 빼고 활성 행의 원천ID(sns/hub)·제목·링크만 모은다",
          (lambda u: u == {"sns": set(), "hub": set(), "topics": {MW._norm_topic("평범한 주제")}, "urls": set()})(MW.used_sources(rows)))
    rows2 = rows + [MW.parse_page(make_page(
        "77777777-7777-7777-7777-777777777777", "UGREEN 블루투스 5.4 무선 마우스 Mouse", kind="상품·제휴",
        channel="쉼표 직구템", date="2026-12-20", src_url="https://www.youtube.com/shorts/whFcswDpRMM",
        aff_url="https://s.click.aliexpress.com/e/_c37zEXPc",
        memo="사진 4장: … · 원천ID=hub:cab-440670c13c7581e8b831c82adf47107c · 영상 …"))]
    u2 = MW.used_sources(rows2)
    check("used_sources: 원천ID=hub:<slug> · 제휴 링크 · 원본(YouTube) 링크도 '이미 등록'으로 잡는다",
          u2["hub"] == {"cab-440670c13c7581e8b831c82adf47107c"}
          and "https://s.click.aliexpress.com/e/_c37zEXPc" in u2["urls"]
          and "https://www.youtube.com/shorts/whFcswDpRMM" in u2["urls"],
          json.dumps({k: sorted(v) for k, v in u2.items()}, ensure_ascii=False)[:200])
    check("SOURCE_MARKER_RE: '원천ID=sns:<uuid>' · '원천ID=hub:<slug>' 를 읽는다",
          MW.SOURCE_MARKER_RE.findall("… 원천ID=sns:7b2e04eb-b590-4c85-90bd-34036f14cc71 · 원천ID: hub:comma-crnk-pickleball")
          == [("sns", "7b2e04eb-b590-4c85-90bd-34036f14cc71"), ("hub", "comma-crnk-pickleball")])


# ---------------------------------------------------------------- 3) 7:3 판정
def _hist(kinds):
    rows = []
    for i, kind in enumerate(kinds):
        rows.append({"kind": kind, "date": "2026-12-%02d" % (1 + i), "created_time": "2026-12-%02dT00:00:00Z" % (1 + i)})
    return rows


def test_next_kind():
    D, P = MW.KIND_DAILY, MW.KIND_PRODUCT
    check("7:3 — 이력 없음 → 일상·정보", MW.next_kind([])[0] == D)
    check("7:3 — 일상 1건 → 일상·정보", MW.next_kind(_hist([D]))[0] == D)
    check("7:3 — 일상 2건 → 일상·정보 (10건 기준 제휴 비율 33% 는 넘음)", MW.next_kind(_hist([D, D]))[0] == D)
    check("7:3 — 일상 3건 → 상품·제휴", MW.next_kind(_hist([D, D, D]))[0] == P)
    check("7:3 — 제휴 직후 → 일상·정보", MW.next_kind(_hist([D, D, D, P]))[0] == D)
    check("7:3 — 제휴 뒤 일상 1건 → 일상·정보", MW.next_kind(_hist([D, D, D, P, D]))[0] == D)
    check("7:3 — 제휴 뒤 일상 2건 → 상품·제휴 (최근 10건 제휴 비율 2/7=28.6%)", MW.next_kind(_hist([D, D, D, P, D, D]))[0] == P)
    check("7:3 — 최근 10건에 제휴 3건이면 일상으로 (30% 초과 방지)",
          MW.next_kind(_hist([D, P, D, P, D, P, D, D]))[0] == D)
    check("7:3 — 최근 10건 밖의 제휴는 세지 않는다",
          MW.next_kind(_hist([P, P, P, P, D, D, D, D, D, D, D, D]))[0] == P)
    # 21일 시뮬레이션 — 항상 제휴 후보가 있다고 가정
    sim, kinds = [], []
    for _ in range(21):
        kind, info = MW.next_kind(sim)
        kinds.append(kind)
        sim = sim + [{"kind": kind, "date": "2027-01-%02d" % (1 + len(sim)), "created_time": ""}]
    gaps = []
    last = None
    ok_gap = True
    for i, k in enumerate(kinds):
        if k == P:
            if last is not None:
                gap = i - last - 1
                gaps.append(gap)
                ok_gap = ok_gap and 2 <= gap <= 3
            last = i
    prod = kinds.count(P)
    check("7:3 — 21일 시뮬레이션: 제휴 간격이 항상 일상 2~3건이고 제휴 비율 30% 이하",
          ok_gap and prod <= 7 and all(kinds[i:i + 10].count(P) <= 3 for i in range(0, 12)),
          f"kinds={kinds} gaps={gaps} prod={prod}")


# ---------------------------------------------------------------- 4) 일상 후보
def test_daily():
    sql = MW.daily_sql()
    check("daily_sql: daily·posted·쇼핑 2채널·posted_url 있음·최근 21일 만 조회",
          "kind = 'daily'" in sql and "status = 'posted'" in sql and "channel in ('comma','commafinds')" in sql
          and "coalesce(posted_url,'') <> ''" in sql and "interval '21 days'" in sql
          and "order by x.created_at desc, x.id asc" in sql)
    check("daily_sql: 뉴스 카드 혼입 차단 — slot_key 'muse-news-%' · 본문 '#오늘의한장' · '#카드뉴스' 제외",
          "not like 'muse-news-%'" in sql and "not like '%#오늘의한장%'" in sql and "not like '%#카드뉴스%'" in sql)
    os.environ["X_BLOG_TEST_INT"] = "abc"
    v_abc = MW._env_int("X_BLOG_TEST_INT", 21, 1, 90)
    os.environ["X_BLOG_TEST_INT"] = "0"
    v_low = MW._env_int("X_BLOG_TEST_INT", 21, 1, 90)
    os.environ["X_BLOG_TEST_INT"] = "500"
    v_high = MW._env_int("X_BLOG_TEST_INT", 21, 1, 90)
    os.environ.pop("X_BLOG_TEST_INT", None)
    check("_env_int(일상 조회 기간 env): 숫자 아님 → 기본값 · 범위 밖 → 1~90 클램프",
          v_abc == 21 and v_low == 1 and v_high == 90 and MW.DAILY_LOOKBACK_DAYS == 21
          and "interval '%d days'" % 7 in MW.daily_sql(7), f"{v_abc}/{v_low}/{v_high}")
    db = FakeDB(daily=DAILY)
    cands = MW.fetch_daily(db)
    check("fetch_daily: FakeDB 응답(rows 목록)을 그대로 돌려준다", len(cands) == 3 and cands[0]["id"] == D_한장["id"])
    empty = MW.used_sources([])
    cand, why = MW.pick_daily(db, NOW, empty)
    check("pick_daily: 미등록 후보 중 첫 번째(최신 게시) — 주방 후드 필터 청소 주기 · 쉼표 직구템",
          cand is not None and cand["id"] == D_한장["id"] and why == "", str(cand)[:80])
    used = {"sns": {D_한장["id"]}, "hub": set(), "topics": set(), "urls": set()}
    cand2, _ = MW.pick_daily(db, NOW, used)
    check("pick_daily: 원천ID(sns_log id)가 이미 등록돼 있으면 건너뛰고 다음 후보", cand2 is not None and cand2["id"] == D_현관["id"])
    used_t = {"sns": set(), "hub": set(), "topics": {MW._norm_topic(D_한장["topic"])}, "urls": set()}
    cand3, _ = MW.pick_daily(db, NOW, used_t)
    check("pick_daily: 같은 제목(정규화)이 이미 등록돼 있으면 건너뛴다", cand3 is not None and cand3["id"] == D_현관["id"])
    used_u = {"sns": set(), "hub": set(), "topics": set(), "urls": {D_한장["posted_url"]}}
    cand4, _ = MW.pick_daily(db, NOW, used_u)
    check("pick_daily: 같은 원본 링크가 이미 등록돼 있으면 건너뛴다", cand4 is not None and cand4["id"] == D_현관["id"])
    none, why_e = MW.pick_daily(FakeDB(daily=[]), NOW, empty)
    check("pick_daily: 후보 0건 → (None, 'daily_empty')", none is None and why_e == "daily_empty")
    used_all = MW.used_sources([MW.parse_page(make_page("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", D_한장["topic"], memo="원천ID=sns:" + D_한장["id"])),
                                MW.parse_page(make_page("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", D_현관["topic"], memo="원천ID=sns:" + D_현관["id"])),
                                MW.parse_page(make_page("cccccccc-cccc-cccc-cccc-cccccccccccc", D_프로필["topic"], memo="원천ID=sns:" + D_프로필["id"]))])
    none2, why_all = MW.pick_daily(db, NOW, used_all)
    check("pick_daily: 후보는 있지만 전부 등록됨 → (None, 'daily_all_used')", none2 is None and why_all == "daily_all_used")


# ---------------------------------------------------------------- 5) 제휴 후보
def test_product():
    db = FakeDB(reviews=REVIEWS, hubs=HUBS)
    calls = []
    used = MW.used_sources([])
    with patch.object(MW, "youtube_public_ids", _fake_public(calls=calls)):
        cands, why = MW.product_candidates(db, NOW, used)
    ids = [c["video_id"] for c in cands]
    check("product_candidates: 자격 4조건(추적 링크·업로드+공개 시각·허브 active·유튜브 실측 public)을 모두 통과한 3건 — 최신 공개 순",
          ids == ["whFcswDpRMM", "B6jBVO6RQOw", "YMgvpAd6rU4"] and why == "", f"{ids} {why}")
    check("product_candidates: 비공개(유튜브 실측 public 아님 · 예약 시각은 지났어도) 7cf5992e(SQPVm2diIcI) 제외",
          "SQPVm2diIcI" not in ids)
    check("product_candidates: 원본 쿠팡 URL(www.coupang.com/vp/...) 상품 75a9baf4 제외 — 추적 링크 아님",
          "0Z6ez4AgqcI" not in ids)
    check("product_candidates: 자체 허브 slug 교차 매칭(링크) — 패들은 comma-crnk-pickleball · 브리타는 comma-brita-filter-3pack",
          cands[1]["hub_slug"] == "comma-crnk-pickleball" and cands[2]["hub_slug"] == "comma-brita-filter-3pack"
          and cands[0]["hub_slug"] == "cab-440670c13c7581e8b831c82adf47107c")
    check("product_candidates: 후보 필드 — 허브 URL · 허브 상품명 · 추적 제휴 링크 · 영상 URL",
          cands[0]["hub_url"] == "https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=commafinds&p=cab-440670c13c7581e8b831c82adf47107c"
          and cands[0]["title"] == "UGREEN 블루투스 5.4 무선 마우스 Mouse"
          and cands[0]["affiliate_url"] == "https://s.click.aliexpress.com/e/_c37zEXPc"
          and cands[0]["upload_url"] == "https://www.youtube.com/shorts/whFcswDpRMM",
          json.dumps({k: cands[0][k] for k in ("hub_url", "title", "affiliate_url")}, ensure_ascii=False)[:200])
    check("product_candidates: 유튜브 공개 확인은 1회 모아 부르고, 추적 링크가 아닌 75a9baf4 는 그 전에 빠진다",
          len(calls) == 1 and sorted(calls[0]) == sorted(["whFcswDpRMM", "SQPVm2diIcI", "B6jBVO6RQOw", "YMgvpAd6rU4"])
          and "0Z6ez4AgqcI" not in calls[0],
          str(calls)[:160])
    used_hub = {"sns": set(), "hub": {"cab-440670c13c7581e8b831c82adf47107c"}, "topics": set(), "urls": set()}
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        cands2, _ = MW.product_candidates(db, NOW, used_hub)
    check("product_candidates: 이미 등록된 허브 slug(원천ID=hub:…)는 건너뛴다", [c["video_id"] for c in cands2] == ["B6jBVO6RQOw", "YMgvpAd6rU4"])
    used_aff = {"sns": set(), "hub": set(), "topics": set(), "urls": {"https://s.click.aliexpress.com/e/_c37zEXPc"}}
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        cands3, _ = MW.product_candidates(db, NOW, used_aff)
    check("product_candidates: 이미 등록된 제휴 링크는 건너뛴다", [c["video_id"] for c in cands3] == ["B6jBVO6RQOw", "YMgvpAd6rU4"])
    with patch.object(MW, "youtube_public_ids", _fake_public(err="yt_api: HTTP 503")):
        c4, w4 = MW.product_candidates(db, NOW, used)
    check("product_candidates: 유튜브 확인 실패 → fail-closed 빈 목록 + 사유(youtube:…)",
          c4 == [] and w4.startswith("youtube:"), w4)
    with patch.object(MW, "youtube_public_ids", _fake_public(public=set())):
        c5, w5 = MW.product_candidates(db, NOW, used)
    check("product_candidates: 공개 영상 0건 → 빈 목록 + 'product_not_public'", c5 == [] and w5 == "product_not_public")
    hubs_dead = [H_UGREEN, H_PADDLE, dict(H_BRITA, active=False)]
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        c6, _ = MW.product_candidates(FakeDB(reviews=REVIEWS, hubs=hubs_dead), NOW, used)
    check("product_candidates: 허브 active=False 상품은 제외(브리타 빠짐)", [c["video_id"] for c in c6] == ["whFcswDpRMM", "B6jBVO6RQOw"])
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        c7, w7 = MW.product_candidates(FakeDB(reviews=[R_SHELF], hubs=hubs_dead), NOW, used)
    check("product_candidates: 자격 상품이 없으면 빈 목록 + 'product_no_candidate'", c7 == [] and w7 == "product_no_candidate")
    # YouTube 실측 도우미 — 가짜 HTTP 로 public 만 집는다
    import io
    class _Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    payload = json.dumps({"items": [{"id": "whFcswDpRMM", "status": {"privacyStatus": "public"}},
                                     {"id": "B6jBVO6RQOw", "status": {"privacyStatus": "unlisted"}}]}).encode()
    with patch.object(MW.urllib.request, "urlopen", lambda req, timeout=20: _Resp(payload)):
        pub, err = MW.youtube_public_ids(FakeDB(), ["whFcswDpRMM", "B6jBVO6RQOw"], NOW)
    check("youtube_public_ids: API 응답에서 privacyStatus='public' 만 집는다 (unlisted 제외)",
          pub == {"whFcswDpRMM"} and err == "", f"{pub} {err}")
    with patch.object(MW.urllib.request, "urlopen", lambda req, timeout=20: (_ for _ in ()).throw(OSError("down"))):
        pub2, err2 = MW.youtube_public_ids(FakeDB(), ["whFcswDpRMM"], NOW)
    check("youtube_public_ids: API 오류 → (빈 집합, 오류 문자열) — 호출부에서 fail-closed", pub2 == set() and err2.startswith("yt_api:"))
    pub3, err3 = MW.youtube_public_ids(FakeDB(yt_key=""), ["whFcswDpRMM"], NOW)
    check("youtube_public_ids: API 키 없음 → 오류(yt_key_empty)", pub3 == set() and err3 == "yt_key_empty")


# ---------------------------------------------------------------- 6) 행 내용
def test_builders():
    pts = MW.daily_points(D_한장)
    lines = pts.split("\n")
    check("daily_points: 3줄(주제·요지·키워드/출처) · 본문 전체를 옮기지 않는다",
          len(lines) == 3 and lines[0] == "• 주제 — 주방 후드 필터 청소 주기"
          and lines[1].startswith("• 요지 — 후드 필터는 기름때가 쌓이면")
          and "키워드 #주방정리 #후드청소" in lines[2] and "Threads @alzzajikgu" in lines[2]
          and "2026-12-25" in lines[2] and len(pts) <= MW.POINTS_LIMIT, pts[:160])
    memo = MW.daily_memo(D_한장)
    check("daily_memo: 원천ID=sns:<id> · 계정 · 게시일, 사진 없음 표기",
          "원천ID=sns:" + D_한장["id"] in memo and "계정 @alzzajikgu" in memo and "사진 없음" in memo
          and "개별 글 링크 없음" not in memo, memo[:160])
    check("daily_memo: 개별 글 링크가 없는 프로필 주소는 '개별 글 링크 없음' 표시",
          "개별 글 링크 없음" in MW.daily_memo(D_프로필))
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        cands, _ = MW.product_candidates(FakeDB(reviews=REVIEWS, hubs=HUBS), NOW, MW.used_sources([]))
    ug, pad, br = cands
    p1 = MW.product_points(ug)
    check("product_points(list specs): 3줄 · 가격 22,925원 · 스펙 3개",
          p1.split("\n")[0] == "• 상품 — UGREEN 블루투스 5.4 무선 마우스 Mouse"
          and p1.split("\n")[1] == "• 가격 — 22,925원"
          and p1.split("\n")[2] == "• 스펙 — 블루투스 5.4+2.4G · 5000DPI · 6버튼", p1)
    p2 = MW.product_points(pad)
    check("product_points(dict specs): '가격 확인' 같은 조사 메모는 빼고 · 무료배송",
          "• 가격 — 29,800원 · 무료배송" in p2 and "색상 블루 / 블랙" in p2 and "가격 확인" not in p2, p2)
    p3 = MW.product_points(br)
    check("product_points: 로켓배송 표시", "• 가격 — 21,200원 · 무료배송 · 로켓배송" in p3, p3)
    m1 = MW.product_memo(ug)
    check("product_memo: 사진 4장 절대 URL · 허브 URL · 원천ID=hub:<slug> · 영상 URL · 공개 시각",
          m1.startswith("사진 4장: https://") and "허브 https://fishboy917.github.io/lab-studio-messenger/hub.html?ch=commafinds&p=" in m1
          and "원천ID=hub:cab-440670c13c7581e8b831c82adf47107c" in m1
          and "영상 https://www.youtube.com/shorts/whFcswDpRMM" in m1
          and "공개 2026-12-25T09:11:55Z" in m1 and len(m1) <= MW.MEMO_LIMIT, m1[:200])
    check("product_memo: 영상 제목이 허브 상품명과 다르면 비고에 남긴다",
          "영상 제목 패들2개 29,800원이면" in MW.product_memo(pad))
    pd = MW.props_daily(D_한장, "2026-12-28")
    check("props_daily: 유형=일상·정보 · 상태=원자료 대기 · 채널=쉼표 직구템 · 날짜=run_date · 원본 링크=Threads · 제휴 링크 없음",
          pd["유형"] == {"select": {"name": "일상·정보"}} and pd["상태"] == {"select": {"name": "원자료 대기"}}
          and pd["채널"] == {"select": {"name": "쉼표 직구템"}} and pd["날짜"] == {"date": {"start": "2026-12-28"}}
          and pd["원본 링크"] == {"url": D_한장["posted_url"]} and "제휴 링크" not in pd
          and pd["제목"]["title"][0]["text"]["content"] == D_한장["topic"], json.dumps(pd, ensure_ascii=False)[:200])
    pp = MW.props_product(ug, "2026-12-28")
    check("props_product: 유형=상품·제휴 · 채널=쉼표 직구템 · 원본 링크=YouTube · 제휴 링크=추적 링크",
          pp["유형"] == {"select": {"name": "상품·제휴"}} and pp["상태"] == {"select": {"name": "원자료 대기"}}
          and pp["채널"] == {"select": {"name": "쉼표 직구템"}}
          and pp["원본 링크"] == {"url": "https://www.youtube.com/shorts/whFcswDpRMM"}
          and pp["제휴 링크"] == {"url": "https://s.click.aliexpress.com/e/_c37zEXPc"}
          and pp["제목"]["title"][0]["text"]["content"] == "UGREEN 블루투스 5.4 무선 마우스 Mouse", json.dumps(pp, ensure_ascii=False)[:200])
    long_body = dict(D_한장, body="가" * 500 + ". " + "나" * 500, topic="제목" * 200)
    check("길이 상한: rich_text 한 덩어리는 1900자 · 핵심 포인트 900 · 비고 1800 을 넘지 않는다",
          len(MW.daily_points(long_body)) <= MW.POINTS_LIMIT
          and len(MW.props_daily(long_body, "2026-12-28")["핵심 포인트"]["rich_text"][0]["text"]["content"]) <= MW.TEXT_LIMIT
          and len(MW.props_daily(long_body, "2026-12-28")["제목"]["title"][0]["text"]["content"]) <= 200)


# ---------------------------------------------------------------- 7) handoff 끝-끝
def test_handoff():
    # ① 빈 원자료함 → 일상·정보 1건 생성
    notion = FakeNotion()
    db = FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS)
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        res = MW.handoff(db, now=NOW, run_date="2026-12-28", call=notion.call)
    creates = notion.creates()
    body = creates[0][2] if creates else {}
    props = (body or {}).get("properties") or {}
    check("handoff①: 빈 원자료함 → 일상·정보 1건 생성 · done · page url 반환",
          res["status"] == "done" and res["evidence"]["kind"] == "일상·정보"
          and res["evidence"]["source_id"] == "sns:" + D_한장["id"] and res["evidence"]["verified"] is True
          and res["link"] == "https://app.notion.com/p/new-page-0001" and len(creates) == 1,
          json.dumps(res, ensure_ascii=False)[:200])
    check("handoff①: POST /pages 본문 — parent.database_id=원자료함 DB · 상태=원자료 대기 · 날짜=run_date · 7:3 첫날은 일상",
          (body or {}).get("parent") == {"database_id": MW.BLOG_DB_ID}
          and props.get("상태") == {"select": {"name": "원자료 대기"}}
          and props.get("유형") == {"select": {"name": "일상·정보"}}
          and props.get("날짜") == {"date": {"start": "2026-12-28"}}
          and props.get("채널") == {"select": {"name": "쉼표 직구템"}}
          and "원천ID=sns:" + D_한장["id"] in props["사진/비고"]["rich_text"][0]["text"]["content"],
          json.dumps(props, ensure_ascii=False)[:200])
    check("handoff①: 만든 행을 GET /pages/{id} 로 재확인한 뒤에야 done", any(c[0] == "GET" and c[1] == "/pages/new-page-0001" for c in notion.calls))

    # ② 같은 날 다시 → 오늘 행이 있으니 아무것도 만들지 않는다
    n2 = FakeNotion(pages=notion.pages)
    res2 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n2.call)
    check("handoff②: 같은 날 재실행(재시도·재기동) → 오늘 행이 있어 건너뜀 · 생성 0",
          res2["status"] == "done" and res2["evidence"].get("existing") is True and len(n2.creates()) == 0,
          json.dumps(res2, ensure_ascii=False)[:160])

    # ③ 일상 3건 등록된 뒤 → 상품·제휴 차례 (오늘 행 없음)
    pages = [make_page("aaaa0000-0000-0000-0000-00000000000%d" % i, "이전 일상 %d" % i, kind="일상·정보", date="2026-12-2%d" % i,
                       channel="쉼표의자리", memo="원천ID=sns:old-%d" % i) for i in (1, 2, 3)]
    n3 = FakeNotion(pages=pages)
    db3 = FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS)
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        res3 = MW.handoff(db3, now=NOW, run_date="2026-12-28", call=n3.call)
    c3 = n3.creates()
    p3 = ((c3[0][2] if c3 else {}) or {}).get("properties") or {}
    check("handoff③: 일상 3건 이후 → 상품·제휴 1건 (최신 공개 UGREEN · 제휴 링크 · 원본 링크 YouTube)",
          res3["status"] == "done" and res3["evidence"]["kind"] == "상품·제휴"
          and res3["evidence"]["source_id"] == "hub:cab-440670c13c7581e8b831c82adf47107c"
          and p3.get("유형") == {"select": {"name": "상품·제휴"}}
          and p3.get("제휴 링크") == {"url": "https://s.click.aliexpress.com/e/_c37zEXPc"}
          and p3.get("원본 링크") == {"url": "https://www.youtube.com/shorts/whFcswDpRMM"}
          and p3.get("채널") == {"select": {"name": "쉼표 직구템"}}
          and "원천ID=hub:cab-440670c13c7581e8b831c82adf47107c" in p3["사진/비고"]["rich_text"][0]["text"]["content"],
          json.dumps(res3, ensure_ascii=False)[:200])

    # ④ 상품·제휴 차례인데 자격 후보 없음 → 일상·정보로 폴백
    n4 = FakeNotion(pages=pages)
    db4 = FakeDB(daily=DAILY, reviews=[R_SHELF], hubs=HUBS)
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        res4 = MW.handoff(db4, now=NOW, run_date="2026-12-28", call=n4.call)
    p4 = ((n4.creates()[0][2] if n4.creates() else {}) or {}).get("properties") or {}
    check("handoff④: 제휴 차례 · 자격 후보 없음 → 일상·정보로 폴백(사유 evidence) · 폴백도 한 건만",
          res4["status"] == "done" and res4["evidence"]["kind"] == "일상·정보"
          and res4["evidence"]["fallback"] is True and res4["evidence"]["fallback_reason"] == "product_no_candidate"
          and p4.get("유형") == {"select": {"name": "일상·정보"}} and len(n4.creates()) == 1,
          json.dumps(res4["evidence"], ensure_ascii=False)[:200])

    # ⑤ 유튜브 확인 실패 → 제휴 불가 → 일상 폴백 (fail-closed)
    n5 = FakeNotion(pages=pages)
    with patch.object(MW, "youtube_public_ids", _fake_public(err="yt_api: HTTP 503")):
        res5 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n5.call)
    check("handoff⑤: 유튜브 공개 확인 실패 → 제휴 판정 불가 → 일상 폴백(사유 youtube:…)",
          res5["status"] == "done" and res5["evidence"]["kind"] == "일상·정보"
          and res5["evidence"]["fallback_reason"].startswith("youtube:"), json.dumps(res5["evidence"], ensure_ascii=False)[:160])

    # ⑥ 일상 차례인데 후보 없음 → skipped · 빈 행 금지
    n6 = FakeNotion()
    res6 = MW.handoff(FakeDB(daily=[], reviews=[], hubs=[]), now=NOW, run_date="2026-12-28", call=n6.call)
    check("handoff⑥: 후보 없음 → skipped · 노션 행 생성 0 (빈 행·쓰레기 행 금지)",
          res6["status"] == "skipped" and len(n6.creates()) == 0 and res6["evidence"]["created"] is False
          and "daily_empty" in json.dumps(res6["evidence"], ensure_ascii=False), json.dumps(res6, ensure_ascii=False)[:200])

    # ⑦ 노션 조회 실패(429) → partial + transient, 생성 0
    n7 = FakeNotion(fail_query=429)
    res7 = MW.handoff(FakeDB(), now=NOW, run_date="2026-12-28", call=n7.call)
    check("handoff⑦: 노션 조회 429 → partial + failure_class='transient'(루틴 자동 재시도) · 생성 0",
          res7["status"] == "partial" and res7["evidence"].get("failure_class") == "transient"
          and res7["evidence"].get("fail_cause") == "notion_query" and res7["evidence"].get("notion_status") == 429
          and len(n7.creates()) == 0, json.dumps(res7, ensure_ascii=False)[:200])

    # ⑧ 노션 404(워커 연결 없음) → 1회 안내 + transient
    alerts = []
    orig_reply = mw_messages.insert_reply
    mw_messages.insert_reply = lambda db, who, text, reply_to=None: alerts.append((who, text))
    try:
        n8 = FakeNotion(fail_query=404)
        res8 = MW.handoff(FakeDB(), now=NOW, run_date="2026-12-28", call=n8.call)
        res8b = MW.handoff(FakeDB(evidence={"setup_alerted": True}), now=NOW, run_date="2026-12-28", call=FakeNotion(fail_query=404).call)
    finally:
        mw_messages.insert_reply = orig_reply
    check("handoff⑧: 노션 404(연결 없음) → partial transient · 'Lab Studio 워커' 연결 안내 1회 · 다음 재시도는 재안내 0",
          res8["status"] == "partial" and res8["evidence"].get("fail_cause") == "notion_not_found"
          and res8["evidence"].get("setup_alerted") is True and len(alerts) == 1
          and "Lab Studio 워커" in alerts[0][1] and alerts[0][0] == "ruda"
          and res8b["status"] == "partial" and "setup_alerted" not in res8b["evidence"],
          f"alerts={len(alerts)}")

    # ⑨ 생성 실패(500) → partial transient
    n9 = FakeNotion(fail_create=500)
    res9 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n9.call)
    check("handoff⑨: 노션 행 생성 500 → partial transient (fail_cause=notion_create) · 링크 없음",
          res9["status"] == "partial" and res9["evidence"].get("fail_cause") == "notion_create"
          and res9["evidence"].get("failure_class") == "transient" and res9["link"] == "",
          json.dumps(res9, ensure_ascii=False)[:160])

    # ⑩ 생성 응답은 받았는데 재확인 실패 → partial transient · page_id 남김
    n10 = FakeNotion(fail_get=500)
    res10 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n10.call)
    check("handoff⑩: 생성 응답 뒤 GET 재확인 실패 → partial transient(fail_cause=notion_verify) · page_id 보존",
          res10["status"] == "partial" and res10["evidence"].get("fail_cause") == "notion_verify"
          and res10["evidence"].get("page_id") == "new-page-0001" and res10["evidence"].get("verified") is False,
          json.dumps(res10, ensure_ascii=False)[:160])

    # ⑪ DB 조회 실패 → partial transient
    res11 = MW.handoff(FakeDB(daily=DAILY, fail="sns_logs"), now=NOW, run_date="2026-12-28", call=FakeNotion().call)
    check("handoff⑪: 후보 조회(DB) 실패 → partial transient(fail_cause=daily_query)",
          res11["status"] == "partial" and res11["evidence"].get("fail_cause") == "daily_query"
          and res11["evidence"].get("failure_class") == "transient", json.dumps(res11, ensure_ascii=False)[:160])

    # ⑫ 지침 행(보류)은 있지만 오늘 자리·원천ID 가 아니다 → 정상 진행
    guide_page = make_page("gggggggg-gggg-gggg-gggg-gggggggggggg", "📌 [운영 지침] 네이버 블로그 7:3 원자료 전달·발행 규칙",
                           kind="일상·정보", status="보류", channel="공통", date="2026-12-28")
    n12 = FakeNotion(pages=[guide_page])
    res12 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n12.call)
    check("handoff⑫: 지침 행(상태=보류)은 오늘 날짜여도 '오늘 자리'·'중복'에서 빠진다 → 일상 1건 생성",
          res12["status"] == "done" and res12["evidence"].get("existing") is not True
          and len(n12.creates()) == 1 and res12["evidence"]["kind"] == "일상·정보", json.dumps(res12["evidence"], ensure_ascii=False)[:160])

    # ⑬ dry 미리보기 — 노션에 쓰지 않는다
    n13 = FakeNotion()
    res13 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n13.call, dry=True)
    check("handoff⑬: dry=True → 쓰기 0 · 선정 결과만 반환",
          res13["evidence"].get("dry") is True and len(n13.creates()) == 0 and res13["evidence"]["source_id"].startswith("sns:"))

    # ⑭ 제휴 추적 링크 최종 재확인 — 후보가 이상하게 추적 링크가 아니면 행을 만들지 않는다
    with patch.object(MW, "youtube_public_ids", _fake_public()):
        _cands14, _ = MW.product_candidates(FakeDB(reviews=REVIEWS, hubs=HUBS), NOW, MW.used_sources([]))
    fake = [dict(_cands14[0], affiliate_url="https://www.coupang.com/vp/products/1")]
    with patch.object(MW, "product_candidates", lambda db, now, used: (fake, "")):
        n14 = FakeNotion(pages=pages)
        res14 = MW.handoff(FakeDB(daily=DAILY, reviews=REVIEWS, hubs=HUBS), now=NOW, run_date="2026-12-28", call=n14.call)
    check("handoff⑭: 제휴 후보의 추적 링크 최종 재확인 실패 → skipped · 생성 0",
          res14["status"] == "skipped" and len(n14.creates()) == 0, json.dumps(res14, ensure_ascii=False)[:160])

    # ⑮ prev_evidence — 검색 오류여도 {} 로 견딘다
    check("prev_evidence: schedule_runs 조회 실패(e)여도 {} 로 견딘다",
          MW.prev_evidence(FakeDB(fail="schedule_runs"), "blog-raw-0900", "2026-12-28") == {}
          and MW.prev_evidence(FakeDB(evidence={"setup_alerted": True}), "blog-raw-0900", "2026-12-28") == {"setup_alerted": True})


# ---------------------------------------------------------------- 8) 배선
def test_wiring():
    check("배선: mw_routine_handlers.HANDLERS['blog_handoff'] 등록 · handle_blog_handoff 가 mw_blog_handoff.handoff 를 부른다",
          hasattr(H, "handle_blog_handoff") and H.HANDLERS.get("blog_handoff") is H.handle_blog_handoff
          and "mw_blog_handoff" in inspect.getsource(H.handle_blog_handoff)
          and "run_date" in inspect.getsource(H.handle_blog_handoff))
    src = Path(MW.__file__).read_text(encoding="utf-8")
    check("배선: 노션 호출은 워커 공용 _notion_call(2022-06-28) 재사용 · parent.database_id · page_size 100 · 페이지네이션",
          "from mw_moa_trigger import _notion_call" in src and '"/databases/" + BLOG_DB_ID + "/query"' in src
          and '"parent": {"database_id": BLOG_DB_ID}' in src and '"page_size": 100' in src and "start_cursor" in src)
    check("배선: 완료 판정은 mw_pipeline_track.stage_records · _url_key · _is_tracking_link_for 재사용(같은 기준)",
          "stage_records" in src and "PT._url_key" in src and "PT._is_tracking_link_for" in src
          and "hub_register" in src and "schedule_publish" in src)
    sql_path = ROOT / "sql" / "2026-12-26_0900_blog_raw_handoff_slot.sql"
    sql = sql_path.read_text(encoding="utf-8") if sql_path.exists() else ""
    check("배선: SQL 슬롯 — blog-raw-0900 · weekdays {1,2,3,4,5} · 09:00(540)~09:30(570) · grace 90 · handler blog_handoff · runner server",
          sql_path.exists() and "'blog-raw-0900'" in sql and "'{1,2,3,4,5}'" in sql and "540, 570" in sql
          and '"runner":"server"' in sql and '"handler":"blog_handoff"' in sql and "on conflict (slot_key) do nothing" in sql
          and "grace_min" in sql and "true, null, '{}'" in sql)
    check("배선: 슬롯 detail JSON 이 파싱 가능하고 runner=server · handler=blog_handoff",
          (lambda m: bool(m) and json.loads(m.group(1)) == {"runner": "server", "handler": "blog_handoff",
                                                             "note": json.loads(m.group(1))["note"]} and "원자료 대기" in json.loads(m.group(1))["note"])(
              __import__("re").search(r"(\{.*\})'::jsonb", sql)))
    import mw_routines as RT
    check("배선: mw_routines.PLAN_SQL 이 이 슬롯을 읽는 조건 그대로 — detail.runner='server' · detail.handler='blog_handoff'",
          "coalesce(detail->>'runner', '') = 'server'" in RT.PLAN_SQL
          and "coalesce(detail->>'handler', '') as handler" in RT.PLAN_SQL
          and '"runner":"server"' in sql and '"handler":"blog_handoff"' in sql)


def main():
    test_constants()
    test_parse_rows()
    test_next_kind()
    test_daily()
    test_product()
    test_builders()
    test_handoff()
    test_wiring()
    if fails:
        print("SELFCHECK FAIL %d/%d — %d건 실패" % (passed, total, len(fails)))
        for f in fails:
            print(" -", f)
        return 1
    print("SELFCHECK OK %d/%d" % (passed, total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
