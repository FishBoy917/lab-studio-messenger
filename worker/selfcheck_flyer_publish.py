# -*- coding: utf-8 -*-
"""selfcheck_flyer_publish.py — 전단지 제휴 3차 게시·7:3 큐·재시도(mw_flyer_publish) 자체 점검 (2026-12-29 FP-6).

DB·실네트워크 없음(FakeDB·FakeStore·FakeMA·FakeHub·FakeSNS · 임시 저널/미디어 폴더) · 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검(설계서 §7 FP-6 단언 목록 A~E + 3차 이월 메모):
  A 본문·첫 댓글 — 정본 A 첫 줄 · 본문 맨 끝 추적 링크 1개(2026-12-30 FL) · ≤500자 · 해시태그 ≤3 · #광고 · 첫 댓글 없음 · G-01~G-12 통과
  B 7:3·상한·스위치 — ad≥3 → queued(7_3_wait) · daily_cap · queued 일 때 게시·기록 0 · manual_confirm 스위치 기본 OFF(확인 대기)
  C claim·재시도 — claim_token 조건 · stale 회수 전 Threads 최근 글 확인 · 게시 실패 → ready+last_error(5분→15분→blocked) ·
    첫 댓글 실패 → partial·first_comment_ok=false·본문 재게시 0 · R-4 재시도 → posted
  D 다른 플랫폼 게시 0 — 정적(이 파일에 그 문자열 0 · 게시 호출은 image/video 각 1곳) · 동적(가짜 MA 호출 기록 0 + 로드 리얼 게이트)
  E G-13 재게이트 — row_hash 변경 → draft · 빈 row_hash fail-closed · 마감선 D-1 → blocked · 상시 revalidate 경과 → blocked
  F 재개 — 저널 복구(R-7) · pending_remove(R-1) · pending_card(R-2) · R-5 기록 복구 · stale 회수(R-6 dup 전용 경로) · queued 소진(R-8) ·
    run_daily(게이트→자산→확인 대기/게시) · 정적 단언(SQL 잠금 키·스위치 키·백오프 컬럼)
"""
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

_tmp = Path(tempfile.mkdtemp())
os.environ["FLYER_JOURNAL_DIR"] = str(_tmp / "journal")
os.environ["FLYER_MEDIA_DIR"] = str(_tmp / "media")
os.environ["HUB_PAGES_BASE"] = "https://fishboy917.github.io/lab-studio-messenger"

import mw_flyer_gate as G  # noqa: E402
import mw_flyer_publish as P  # noqa: E402
import mw_sns as SNS  # noqa: E402
import mw_meta_api as REAL_MA  # noqa: E402
from mw_core import KST, REPO_ROOT  # noqa: E402

fails = []
CHECKED = []
ALERTS = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (" — " + str(detail)[:300] if detail else ""))


TODAY = date(2026, 12, 29)
NOW = datetime(2026, 12, 29, 10, 30, tzinfo=KST)
REPO = Path(str(REPO_ROOT))
FID = "22222222-2222-4222-8222-222222222222"

FIX = {
    "id": FID, "partner": "coupang_travel", "mall": "", "platform": "coupang_travel", "disclosure_key": "coupang",
    "platform_label": "쿠팡트래블",
    "title": "테스트 겨울 눈썰매장 입장권",
    "summary": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "기간 2027.01.01 ~ 2027.02.28"],
    "body_facts": ["평일 10,000원 (정가 20,000원 · 50% 할인)", "기간 2027.01.01 ~ 2027.02.28",
                   "경기도 양주시 · 주차 무료", "운영 10:00~17:00"],
    "price": 10000, "orig_price": 20000, "discount_pct": 50,
    "price_text": "10,000원", "orig_text": "20,000원", "off_text": "50%",
    "as_of": "2026-12-29", "valid_from": "2026-12-01", "valid_until": "2027-02-28",
    "ongoing": False, "revalidate_at": None,
    "season_tags": ["winter"], "season_fit": True, "season_reason": "겨울 · 눈썰매",
    "source_url": "https://trip.coupang.com/tp/products/30000000001",
    "official_media_url": "https://image15.coupangcdn.com/image/travelSeller/common/A00000000/test.jpg",
    "official_media_type": "image", "media_source": "official_detail_gallery",
    "video_available": False, "video_checked_at": "2026-12-29T10:00:00+09:00",
    "media_sha256": hashlib.sha256(b"fake-official-image").hexdigest(),
    "tracking_url": "https://link.coupang.com/a/TESTFP3", "tracking_domain": "link.coupang.com",
    "hub_slug": "partner-coupang-travel-test-fp3",
    "policy_version": "affiliate-policy-20261229",
    "dedupe_key": "coupang_travel:테스트겨울눈썰매장입장권",
    "account": "commafinds", "raw": {}, "row_hash": "",
}
FIX["row_hash"] = G.row_hash(FIX)
SLUG = FIX["hub_slug"]
CARD_REL = "hub-img/affiliate/" + SLUG + "-info-card.png"
MEDIA_REL = "hub-img/affiliate/" + SLUG + "-official-1.jpg"


def make_row(base=None, **kw):
    row = copy.deepcopy(base or FIX)
    row.update({"status": "ready", "hub_state": "assets_committed", "card_path": CARD_REL, "media_path": MEDIA_REL,
                "deliver_channel": "threads_a", "assigned_on": "2026-12-29",
                "claim_token": None, "claimed_at": None, "claimed_by": "", "posted_url": "", "posted_media_id": "",
                "posted_at": None, "sns_log_id": None, "first_comment_ok": False, "first_comment_attempts": 0,
                "first_comment_media_id": "", "first_comment_next_retry_at": None, "last_error": "",
                "publish_attempts": 0, "next_attempt_at": None, "queue_reason": "", "queue_entered_at": None,
                "blocked_reason": "", "created_at": "2026-12-29T09:00:00+09:00", "stale_flag": False})
    row.update(kw)
    return row


class FakeDB:
    """가짜 DB — lab_settings 1쿼리 + flyer_items 스캔 쿼리(R-1~R-8)를 현재 FakeStore 행에서 걸러 돌려준다."""

    def __init__(self, rows=None, boom=False):
        self.rows = rows if rows is not None else []
        self.boom = boom
        self.sqls = []
        self.now = NOW

    def q(self, sql):
        self.sqls.append(sql)
        if self.boom:
            raise RuntimeError("db down")
        if "lab_settings" in sql:
            return [{"rows": self.rows}]
        st = getattr(P, "STORE", None)
        if st is None or not hasattr(st, "rows"):
            return [{"rows": []}]
        rows = [copy.deepcopy(r) for r in st.rows.values()]
        if "hub_state = 'pending_remove'" in sql:
            rows = [r for r in rows if r.get("hub_state") == "pending_remove"]
        elif "hub_state = 'pending_card'" in sql:
            rows = [r for r in rows if r.get("hub_state") == "pending_card" and str(r.get("posted_media_id") or "")]
        elif "first_comment_ok = false" in sql:
            rows = [r for r in rows if r.get("status") == "partial" and not r.get("first_comment_ok")
                    and str(r.get("posted_media_id") or "")
                    and r.get("first_comment_next_retry_at")
                    and str(r.get("first_comment_next_retry_at")) <= self.now.isoformat()]
        elif "sns_log_id is null" in sql:
            rows = [r for r in rows if r.get("status") == "partial" and r.get("first_comment_ok")
                    and r.get("sns_log_id") is None and str(r.get("posted_url") or "")]
        elif "status = 'ready' and hub_state in ('assets_committed', 'none')" in sql:
            rows = [r for r in rows if r.get("status") == "ready" and r.get("hub_state") in ("assets_committed", "none")]
            if "deliver_channel in ('threads_a','threads_b')" in sql:
                rows = [r for r in rows if str(r.get("deliver_channel") or "") in ("threads_a", "threads_b")]
        elif "status = 'queued'" in sql:
            rows = [r for r in rows if r.get("status") == "queued"]
            if "deliver_channel in ('threads_a','threads_b')" in sql:
                rows = [r for r in rows if str(r.get("deliver_channel") or "") in ("threads_a", "threads_b")]
        return [{"rows": rows[:5]}]


class FakeStore:
    """mw_flyer_store 대체 — in-memory 행 + 상태 전이·RPC 응답."""

    DELIVER_THREADS = ("threads_a", "threads_b")
    QUEUE_REASONS = ("7_3_wait", "daily_cap")

    def __init__(self, rows=None):
        self.rows = {str(r["id"]): copy.deepcopy(r) for r in (rows or [])}
        self.calls = []
        self.claim_plan = {}
        self.preview_plan = {}
        self.record_fail = {}
        self._seq = 0

    def _row(self, fid):
        return self.rows.get(str(fid))

    def get(self, db, fid):
        r = self._row(fid)
        return copy.deepcopy(r) if r else None

    def list_by_status(self, db, status, limit=50):
        return [copy.deepcopy(r) for r in self.rows.values() if r.get("status") == status][:limit]

    def find_dup_facts(self, db, *, dedupe_key, tracking_url, hub_slug, title="", exclude_id=""):
        return {"dedupe_30d": 0, "tracking_30d": 0, "hub_slug_exists": False, "title_overlap": False, "link_overlap": False}

    def save_gate(self, db, fid, report, claim_token=None):
        self.calls.append(("save_gate", str(fid), bool(report.get("ok"))))
        r = self._row(fid)
        if not r:
            return False
        r["gate_report"] = report
        if report.get("ok"):
            r["status"] = "ready"
            r["row_hash"] = report.get("row_hash") or r.get("row_hash") or ""
            r["blocked_reason"] = ""
            r["queue_reason"] = ""
        else:
            r["status"] = "blocked"
            r["blocked_reason"] = report.get("blocked_reason") or "gate_failed"
        return True

    def transition(self, db, fid, to_status, *, from_statuses=None, claim_token=None, fields=None, extra_where=""):
        self.calls.append(("transition", str(fid), to_status))
        r = self._row(fid)
        if not r:
            return False
        if from_statuses and r.get("status") not in from_statuses:
            return False
        if claim_token is not None and str(r.get("claim_token")) != str(claim_token):
            return False
        r["status"] = to_status
        for k, v in (fields or {}).items():
            r[k] = v
        return True

    def set_fields(self, db, fid, fields, *, expect_statuses=None, claim_token=None, extra_where=""):
        self.calls.append(("set_fields", str(fid)))
        r = self._row(fid)
        if not r:
            return False
        if expect_statuses and r.get("status") not in expect_statuses:
            return False
        if claim_token is not None and str(r.get("claim_token")) != str(claim_token):
            return False
        for k, v in (fields or {}).items():
            r[k] = v
        return True

    def mark_blocked(self, db, fid, reason, *, report=None, claim_token=None):
        self.calls.append(("mark_blocked", str(fid), reason))
        r = self._row(fid)
        if not r or r.get("status") == "expired":
            return False
        r["status"] = "blocked"
        r["blocked_reason"] = reason
        if report is not None:
            r["gate_report"] = report
        return True

    def claim_preview(self, db, account="commafinds"):
        self.calls.append(("claim_preview", str(account)))
        plan = self.preview_plan.get(str(account))
        if plan is not None:
            return dict(plan)
        return {"ok": True, "reason": "", "queue_reason": "", "lease_busy": False,
                "recent_ad": 0, "today_ad": 0, "account": str(account)}

    def mark_queued(self, db, fid, reason):
        self.calls.append(("mark_queued", str(fid), str(reason)))
        r = self._row(fid)
        if not r or r.get("status") not in ("ready", "queued"):
            return False
        r["status"] = "queued"
        r["queue_reason"] = reason
        return True

    def claim(self, db, fid, claimed_by="worker"):
        self.calls.append(("claim", str(fid)))
        plan = self.claim_plan.get(str(fid))
        if plan is not None:
            return dict(plan)
        r = self._row(fid)
        if not r or r.get("status") not in ("ready", "queued") or str(r.get("posted_url") or "").strip():
            return {"ok": False, "reason": "not_ready"}
        self._seq += 1
        tok = "11111111-1111-4111-8111-%012d" % self._seq
        r["status"] = "posting"
        r["claim_token"] = tok
        r["claimed_by"] = claimed_by
        return {"ok": True, "claim_token": tok, "status": "posting"}

    def pre_post_check(self, db, fid, claim_token):
        r = self._row(fid)
        if not r:
            return {"ok": False, "token_ok": False, "status": "", "posted_url": ""}
        tok_ok = str(r.get("claim_token")) == str(claim_token)
        posted = str(r.get("posted_url") or "")
        return {"ok": bool(tok_ok and not posted and r.get("status") == "posting"), "status": r.get("status") or "",
                "posted_url": posted, "token_ok": tok_ok}

    def record_post(self, db, *, flyer_id, claim_token, topic="", body="", first_comment="", link_url="",
                    posted_url="", posted_media_id="", first_comment_ok=False, first_comment_media_id="",
                    evidence=None, posted_at=None, last_error="", channel=""):
        self.calls.append(("record_post", str(flyer_id), str(channel)))
        r = self._row(flyer_id)
        if not r:
            return {"ok": False, "reason": "not_found"}
        fail = self.record_fail.pop(str(flyer_id), None)
        if fail:
            return {"ok": False, "reason": fail}
        if str(r.get("claim_token")) != str(claim_token):
            return {"ok": False, "reason": "claim_token_mismatch"}
        if str(r.get("posted_url") or "").strip():
            return {"ok": False, "reason": "already_recorded"}
        if not str(posted_url or "").strip():
            return {"ok": False, "reason": "missing_posted_url"}
        r.update({"sns_log_id": r.get("sns_log_id") or "log-1", "posted_url": posted_url,
                  "posted_media_id": posted_media_id, "posted_at": posted_at,
                  "first_comment_ok": bool(first_comment_ok),
                  "first_comment_attempts": int(r.get("first_comment_attempts") or 0) + 1,
                  "first_comment_media_id": first_comment_media_id or "",
                  "first_comment_next_retry_at": None if first_comment_ok else "2026-12-29T10:35:00+09:00",
                  "status": "partial", "last_error": last_error or "", "queue_reason": ""})
        if first_comment_ok and r.get("hub_state") in ("none", "assets_committed"):
            r["hub_state"] = "pending_card"
        self.calls.append(("lease_released_by_rpc", str(flyer_id)))
        return {"ok": True, "sns_log_id": r["sns_log_id"], "status": "partial", "hub_state": r.get("hub_state")}

    def release(self, db, token):
        self.calls.append(("release", str(token)[:8]))
        return True

    def recover_stale(self, db, row, dup=None):
        self.calls.append(("recover_stale", str(row.get("id")), bool(dup)))
        r = self._row(row.get("id"))
        if not r:
            return False
        if dup and dup.get("posted_url"):
            r["status"] = "partial"
            r["posted_url"] = dup["posted_url"]
            r["posted_media_id"] = dup.get("posted_media_id") or ""
        else:
            r["status"] = "ready"
            r["claim_token"] = None
        return True

    def stale_claims(self, db, minutes=15):
        return [copy.deepcopy(r) for r in self.rows.values() if r.get("status") == "posting" and r.get("stale_flag")]

    def set_hub_state(self, db, fid, hub_state, **fields):
        r = self._row(fid)
        if not r:
            return False
        r["hub_state"] = hub_state
        for k, v in fields.items():
            r[k] = v
        return True

    def mark_posted(self, db, fid):
        r = self._row(fid)
        if not r:
            return False
        if (r.get("status") == "partial" and r.get("first_comment_ok") and r.get("sns_log_id")
                and str(r.get("posted_url") or "")):
            r["status"] = "posted"
            r["hub_state"] = "committed"
            r["hub_active"] = True
            return True
        return False

    def mark_expired(self, db, fid):
        r = self._row(fid)
        if not r:
            return False
        r["status"] = "expired"
        if r.get("hub_active"):
            r["hub_state"] = "pending_remove"
        return True

    def mark_revalidate_due(self, db, fid, today=None):
        r = self._row(fid)
        if not r:
            return False
        r["status"] = "blocked"
        r["blocked_reason"] = "revalidate_due"
        return True

    def expire_due(self, db, today=None):
        return {"expired": [], "revalidate_due": [], "hub_remove": []}


class FakeHub:
    PAGES_BASE = "https://fishboy917.github.io/lab-studio-messenger"

    def __init__(self, store):
        self.store = store
        self.calls = []
        self.assets_fail = None
        self.card_fail = None
        self.remove_fail = None

    def merge_dup_facts(self, dup, item, repo_root):
        out = dict(dup or {})
        out.setdefault("dedupe_30d", 0)
        out.setdefault("tracking_30d", 0)
        out.setdefault("hub_slug_exists", False)
        out.setdefault("title_overlap", False)
        out.setdefault("link_overlap", False)
        return out

    def commit_assets(self, db, repo_root, item, official_image_path, *, official_media_path=None, font_dir=None):
        self.calls.append(("commit_assets", str(item.get("id")), official_image_path, official_media_path))
        if self.assets_fail:
            return {"ok": False, "reason": self.assets_fail}
        fid = str(item.get("id"))
        slug = str(item.get("hub_slug") or "")
        self.store.set_hub_state(db, fid, "assets_committed",
                                 card_path="hub-img/affiliate/" + slug + "-info-card.png",
                                 media_path="hub-img/affiliate/" + slug + "-official-1.jpg")
        return {"ok": True, "commit": "fake123", "card_rel": "hub-img/affiliate/" + slug + "-info-card.png",
                "media_rel": "hub-img/affiliate/" + slug + "-official-1.jpg"}

    def commit_card(self, db, repo_root, item, *, today=None, **kw):
        self.calls.append(("commit_card", str(item.get("id")), today))
        if self.card_fail:
            return {"ok": False, "reason": self.card_fail, "posted": False}
        fid = str(item.get("id"))
        posted = bool(self.store.mark_posted(db, fid))
        if not posted:
            self.store.set_hub_state(db, fid, "committed", hub_active=True)
        return {"ok": True, "posted": posted, "reason": "", "commit": "fake456"}

    def remove_card(self, db, repo_root, item, *, today=None, **kw):
        self.calls.append(("remove_card", str(item.get("id")), today))
        if self.remove_fail:
            return {"ok": False, "reason": self.remove_fail}
        self.store.set_hub_state(db, item.get("id"), "removed", hub_active=False)
        return {"ok": True, "removed": True}


class FakeMA:
    """가짜 mw_meta_api — Threads 함수만. 이름에 금지 플랫폼 문자열이 들어온 호출은 기록·실패."""

    def __init__(self, image_result=None, video_result=None, first_comment_result=None,
                 recent=None, own_reply=None):
        self.calls = []
        self.forbidden_calls = []
        self.image_result = image_result
        self.video_result = video_result
        self.first_comment_result = first_comment_result
        self.recent = recent
        self.own_reply = own_reply

    def __getattr__(self, name):
        if "instagram" in name.lower():
            self.forbidden_calls.append(name)
            raise AssertionError("forbidden platform call: " + name)
        raise AttributeError(name)

    def publish_threads_image(self, channel, text, image_url, first_comment="", allow_body_link=False):
        self.calls.append(("publish_threads_image", channel, text, image_url, first_comment, allow_body_link))
        res = self.image_result
        if callable(res):
            return res(channel, text, image_url, first_comment)
        if isinstance(res, dict):
            return copy.deepcopy(res)
        return {"ok": True, "url": "https://www.threads.com/@alzzajikgu/post/TESTIMG", "media_id": "m-img-1"}

    def publish_threads_video(self, channel, text, video_url, first_comment="", allow_body_link=False):
        self.calls.append(("publish_threads_video", channel, text, video_url, first_comment, allow_body_link))
        res = self.video_result
        if callable(res):
            return res(channel, text, video_url, first_comment)
        if isinstance(res, dict):
            return copy.deepcopy(res)
        return {"ok": True, "url": "https://www.threads.com/@alzzajikgu/post/TESTVID", "media_id": "m-vid-1"}

    def threads_first_comment(self, channel, media_id, text):
        self.calls.append(("threads_first_comment", channel, media_id, text))
        res = self.first_comment_result
        if isinstance(res, dict):
            return copy.deepcopy(res)
        return {"ok": True, "already": False, "media_id": "m-fc-retry", "url": "https://www.threads.com/@alzzajikgu/post/R/1"}

    def threads_find_own_reply(self, channel, media_id, text):
        self.calls.append(("threads_find_own_reply", channel, media_id, text))
        res = self.own_reply
        if isinstance(res, dict):
            return copy.deepcopy(res)
        return {"ok": True, "found": False, "media_id": "", "url": ""}

    def threads_recent_posts(self, channel, limit=10):
        self.calls.append(("threads_recent_posts", channel, limit))
        res = self.recent
        if isinstance(res, dict):
            return copy.deepcopy(res)
        return {"ok": True, "posts": [], "error": ""}


class FakeSNS:
    def __init__(self):
        self.calls = []

    def log_flyer_post(self, db, **kw):
        self.calls.append(("log_flyer_post", kw.get("posted_url")))
        return "log-fake-1"

    def sns_instagram_blocked(self, content_type):
        return SNS.sns_instagram_blocked(content_type)


def fake_insert_reply(db, agent, text, task_id, gem=""):
    ALERTS.append((agent, text))
    return "msg-1"


P.insert_reply = fake_insert_reply
P._http_get_bytes = lambda url, timeout=60: b"fake-official-image"


def wire(store, hub=None, ma=None, sns=None):
    P.STORE = store
    P.HUB = hub or FakeHub(store)
    P.MA = ma or FakeMA()
    P.SNS = sns or FakeSNS()
    return P.HUB, P.MA, P.SNS


# ====================================================================== A. 본문 · 첫 댓글
POST = P.compose_post(FIX, today=TODAY)
BODY = POST["body"]
FC = POST["first_comment"]
check("A1 본문 첫 줄 = 대가성 고지 정본 A", BODY.split("\n")[0] == G.disclosure_a("coupang_travel"), BODY[:80])
check("A2 본문 링크 = 추적 링크 1개뿐 · 맨 끝 줄 · 다른 링크 0 (2026-12-30 FL)",
      G.body_link_tokens(BODY) == [FIX["tracking_url"]] and BODY.strip().splitlines()[-1] == FIX["tracking_url"]
      and G.body_link_problem(BODY, FIX["tracking_url"]) == "", G.body_link_tokens(BODY))
tags = re.findall(r"#[^\s#]+", BODY)
check("A3 본문 길이 ≤ 500", len(BODY) <= 500, len(BODY))
check("A4 해시태그 ≤ 3 · #광고 포함", len(tags) <= 3 and "#광고" in tags, str(tags))
check("A5 첫 댓글 없음 — 첫 댓글 링크 분리 폐지(첫 댓글 중복 링크 0)", FC == "", repr(FC))
FIX_TAIL = copy.deepcopy(FIX)
FIX_TAIL["body_facts"] = ["가" * 120] * 8
check("A6 body_facts 가 길어도 500자 이내로 줄여 조립", len(P.compose_body(FIX_TAIL, today=TODAY)) <= 500)
rg = G.run_gate(FIX, today=TODAY, dup=G.db_dup_facts(), draft=POST)
check("A7 compose 결과가 G-01~G-12 통과 (fixture)", rg["ok"] is True, rg.get("blocked_reason"))
check("A8 compose_body 는 network·DB 없음 (순수)", "urllib" not in P.compose_body.__code__.co_names)
HASH3 = FIX["season_tags"]
check("A9 해시태그는 계절+제휴사 라벨에서 나온다 (값 하드코딩 0)",
      "#겨울" in BODY and "#쿠팡트래블" in BODY and len(tags) == 3, str(tags))

# ====================================================================== B. 스위치 · 7:3 · 상한
check("B1 스위치 없음 → False (manual_confirm 대기 = 기본 ON)", P.auto_publish(FakeDB([])) is False)
check("B2 {'v':1,'auto':true} → True", P.auto_publish(FakeDB([{"value": {"v": 1, "auto": True}}])) is True)
check("B3 {'v':1,'auto':false} → False", P.auto_publish(FakeDB([{"value": {"v": 1, "auto": False}}])) is False)
check("B4 버전 다름 → False", P.auto_publish(FakeDB([{"value": {"v": 2, "auto": True}}])) is False)
check("B5 문자열 JSON 도 읽음", P.auto_publish(FakeDB([{"value": '{"v":1,"auto":true}'}])) is True)
check("B6 DB 오류 → False (fail-closed)", P.auto_publish(FakeDB(boom=True)) is False)
check("B7 이상한 값(리스트·숫자) → False", P.auto_publish(FakeDB([{"value": [True]}])) is False)

db_off = FakeDB([])
st = FakeStore([make_row()])
hub, ma, sns = wire(st)
st.claim_plan[FID] = {"ok": False, "queued": True, "queue_reason": "7_3_wait"}
res = P.publish_ready(db_off, st.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("B8 ad≥3 → queued(7_3_wait) · 게시 안 함", res["stage"] == "queued" and res["reason"] == "7_3_wait", res)
check("B9 queued 일 때 게시 호출 0", len(ma.calls) == 0, len(ma.calls))
check("B10 queued 일 때 기록(record_post) 0 · sns_logs 행 0", not any(c[0] == "record_post" for c in st.calls))
check("B11 queued(claim 거절) 경로는 lease 를 잡지 않는다(release 호출 0)", not any(c[0] == "release" for c in st.calls))

st2 = FakeStore([make_row()])
hub2, ma2, _ = wire(st2)
st2.claim_plan[FID] = {"ok": False, "queued": True, "queue_reason": "daily_cap"}
res = P.publish_ready(db_off, st2.get(db_off, FID), now=NOW, repo_root=REPO)
check("B12 오늘 ad 1건 이상 → queued(daily_cap)", res["stage"] == "queued" and res["reason"] == "daily_cap", res)

# ====================================================================== D-1. 정상 게시 (이미지) — 카드 커밋까지 posted
st3 = FakeStore([make_row()])
hub3, ma3, sns3 = wire(st3)
res = P.publish_ready(db_off, st3.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("D1 정상 게시 — 최종 posted (기록 → 카드 커밋)", res.get("ok") is True and res.get("stage") == "posted"
      and res.get("posted") is True, res)
check("D2 publish_threads_image 1회 · 채널 commafinds", len(ma3.calls) == 1 and ma3.calls[0][0] == "publish_threads_image"
      and ma3.calls[0][1] == "commafinds", str(ma3.calls[:1])[:120])
check("D3 이미지 URL = Pages 카드 URL", ma3.calls[0][3] == P.HUB.PAGES_BASE + "/" + CARD_REL, ma3.calls[0][3])
check("D4 게시 본문 == compose_body(맨 끝 추적 링크) · 첫 댓글 "" · allow_body_link=True",
      ma3.calls[0][2] == BODY and ma3.calls[0][4] == FC == "" and ma3.calls[0][5] is True)
check("D4b 본문 링크 직접 표시 — 본문에 추적 링크 포함 · first_comment_ok=True · 첫 댓글 게시 호출 0",
      FIX["tracking_url"] in ma3.calls[0][2] and st3.rows[FID]["first_comment_ok"] is True
      and not any(c[0] == "threads_first_comment" for c in ma3.calls))
order = [c[0] for c in st3.calls]
check("D5 순서 — claim → record_post → (카드 커밋)",
      order.index("claim") < order.index("record_post") and any(c[0] == "commit_card" for c in hub3.calls), str(order))
check("D6 상태 posted · hub committed · hub_active", st3.rows[FID]["status"] == "posted"
      and st3.rows[FID]["hub_state"] == "committed" and st3.rows[FID].get("hub_active") is True)
check("D7 가짜 MA — 금지 플랫폼 호출 기록 0", ma3.forbidden_calls == [], str(ma3.forbidden_calls))
check("D8 저널 정리(.done) — 성공 뒤 .json 남지 않음",
      not (P.journal_dir() / (FID + ".json")).exists() and (P.journal_dir() / (FID + ".json.done")).exists())
check("D9 성공 뒤 publish_attempts 0 · next_attempt_at 비움",
      st3.rows[FID].get("publish_attempts") == 0 and st3.rows[FID].get("next_attempt_at") is None)

# 영상 상품 — publish_threads_video 경로 · media_path URL
FIX_V = make_row(official_media_type="video", video_available=True, media_source="official_detail_video",
                 media_path="hub-img/affiliate/" + SLUG + "-official-1.mp4")
FIX_V["row_hash"] = G.row_hash(FIX_V)
st_v = FakeStore([FIX_V])
hub_v, ma_v, _ = wire(st_v)
res = P.publish_ready(db_off, st_v.get(db_off, FID), now=NOW, repo_root=REPO)
check("D10 영상 상품 — publish_threads_video 1회 · media_path URL · allow_body_link=True",
      res.get("ok") is True and len(ma_v.calls) == 1 and ma_v.calls[0][0] == "publish_threads_video"
      and ma_v.calls[0][3].endswith("-official-1.mp4") and ma_v.calls[0][5] is True, str(ma_v.calls[:1])[:160])

# ====================================================================== C. 첫 댓글 재시도(레거시 부분 실패 행) · 본문 링크 차단
# 2026-12-30 FL — 새 전단지는 본문 링크 직접 표시로 첫 댓글이 없다. 아래 C5·C6·C7 은
#   예전 방식(첫 댓글 링크)으로 이미 본문만 올라간 partial 행(first_comment_ok=false)의 복구 경로(_retry_first_comments) 검증이다.
st4 = FakeStore([make_row(status="partial", posted_url="https://www.threads.com/@alzzajikgu/post/FCERR",
                          posted_media_id="m-fc-err", first_comment_ok=False, first_comment_attempts=1,
                          hub_state="pending_card", sns_log_id="log-1",
                          first_comment_next_retry_at="2026-12-29T10:20:00+09:00")])
ma4b = FakeMA(first_comment_result={"ok": True, "already": False, "media_id": "m-fc-retry", "url": "u"})
wire(st4, hub=FakeHub(st4), ma=ma4b)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
r4 = st4.rows[FID]
check("C5 R-4(레거시) 첫 댓글 재시도 성공 → first_comment_ok=true → posted",
      r4["first_comment_ok"] is True and r4["status"] == "posted" and r4["first_comment_media_id"] == "m-fc-retry", r4.get("status"))
check("C6 R-4 첫 댓글 호출 1회 · 본문 재게시 0", any(c[0] == "threads_first_comment" for c in ma4b.calls)
      and not any(c[0].startswith("publish_threads_") for c in ma4b.calls))

# 첫 댓글 2회 실패 → 자동 재시도 중단 · 알림(수동 복구)
st4c = FakeStore([make_row(status="partial", posted_url="https://threads/p/1", posted_media_id="m-fc-err",
                           first_comment_ok=False, first_comment_attempts=1, hub_state="committed",
                           sns_log_id="log-1", first_comment_next_retry_at="2026-12-29T10:20:00+09:00")])
wire(st4c, ma=FakeMA(first_comment_result={"ok": False, "error": "still down"}))
ALERTS.clear()
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
r4c = st4c.rows[FID]
check("C7 첫 댓글 재시도 실패(2회째) → next_retry 비움 · 수동 복구 알림 · 자동 중단",
      r4c["first_comment_attempts"] == 2 and r4c["first_comment_next_retry_at"] is None
      and len(ALERTS) == 1 and "중단" in ALERTS[0][1], str(ALERTS[:1])[:120])

# 2026-12-30 FL — mw_meta_api 본문 링크 차단 코드 → blocked · 게시 0
for _blk in ("too_many_links", "body_link_not_last", "body_link_missing"):
    st4b = FakeStore([make_row()])
    wire(st4b, ma=FakeMA(image_result={"ok": False, "blocked": _blk}))
    res4b = P.publish_ready(db_off, st4b.get(db_off, FID), now=NOW, repo_root=REPO)
    check("C13 본문 링크 규칙 차단(" + _blk + ") → blocked · 기록 0 · 게시 0",
          res4b.get("stage") == "blocked" and res4b.get("reason") == _blk
          and st4b.rows[FID]["status"] == "blocked" and not any(c[0] == "record_post" for c in st4b.calls), res4b)

# ====================================================================== C-2. 본문 게시 실패 → ready + last_error (5분 → 15분 → blocked)
st5 = FakeStore([make_row()])
hub5, ma5, _ = wire(st5, ma=FakeMA(image_result={"ok": False, "error": "HTTP 500 upstream"}))
ALERTS.clear()
res = P.publish_ready(db_off, st5.get(db_off, FID), now=NOW, repo_root=REPO)
r5 = st5.rows[FID]
check("C8 본문 실패 1회 → ready 복귀 · last_error · publish_attempts 1 · next_attempt 5분 뒤",
      res["stage"] == "body_failed" and r5["status"] == "ready" and r5["publish_attempts"] == 1
      and str(r5.get("last_error") or "").startswith("body_failed:") and r5.get("next_attempt_at") is not None
      and r5.get("claim_token") is None, res)
check("C9 실패 시 lease 해제 호출", any(c[0] == "release" for c in st5.calls))
check("C10 백오프 중(5분 안)에는 ready 후보에서 빠진다",
      P._eligible_now(r5, NOW) is False and P._eligible_now(r5, datetime(2026, 12, 29, 10, 36, tzinfo=KST)) is True)
NOW2 = datetime(2026, 12, 29, 10, 36, tzinfo=KST)
res = P.publish_ready(db_off, st5.get(db_off, FID), now=NOW2, repo_root=REPO)
r5 = st5.rows[FID]
check("C11 실패 2회 → publish_attempts 2 (다음 15분)", r5["publish_attempts"] == 2 and r5["status"] == "ready", res)
NOW3 = datetime(2026, 12, 29, 10, 52, tzinfo=KST)
res = P.publish_ready(db_off, st5.get(db_off, FID), now=NOW3, repo_root=REPO)
r5 = st5.rows[FID]
check("C12 실패 3회 → blocked(publish_failed) · 알림", r5["status"] == "blocked" and r5["blocked_reason"] == "publish_failed"
      and len(ALERTS) == 1, (r5["status"], r5.get("blocked_reason")))

# ====================================================================== E. G-13 재게이트
st6 = FakeStore([make_row(row_hash="f" * 64)])
wire(st6)
res = P.publish_ready(db_off, st6.get(db_off, FID), now=NOW, repo_root=REPO)
check("E1 row_hash 변경 → draft 복귀 · 게시 0", res["stage"] == "draft" and res["reason"] == "row_hash_changed"
      and st6.rows[FID]["status"] == "draft" and len(P.MA.calls) == 0, res)

st6b = FakeStore([make_row(row_hash="")])
wire(st6b)
res = P.publish_ready(db_off, st6b.get(db_off, FID), now=NOW, repo_root=REPO)
check("E2 빈 row_hash → fail-closed(row_hash_missing) · 게시 0",
      res["stage"] == "draft" and res["reason"] == "row_hash_missing" and st6b.rows[FID]["status"] == "draft", res)

FIX_D1 = copy.deepcopy(FIX)
FIX_D1["valid_from"] = "2026-12-29"
FIX_D1["valid_until"] = "2026-12-30"                 # 오늘+1 = 마감선 D-2 밖
FIX_D1["row_hash"] = G.row_hash(FIX_D1)
st6c = FakeStore([make_row(base=FIX_D1)])
wire(st6c)
res = P.publish_ready(db_off, st6c.get(db_off, FID), now=NOW, repo_root=REPO)
check("E3 valid_until D-1(마감선 밖) → blocked(too_soon) · 게시 0",
      res["stage"] == "blocked" and res["reason"] == "too_soon" and st6c.rows[FID]["status"] == "blocked"
      and len(P.MA.calls) == 0, res)

FIX_ON = copy.deepcopy(FIX)
FIX_ON.update({"ongoing": True, "valid_until": None, "valid_from": None, "revalidate_at": "2026-12-28"})
FIX_ON["row_hash"] = G.row_hash(FIX_ON)
st6d = FakeStore([make_row(base=FIX_ON)])
wire(st6d)
res = P.publish_ready(db_off, st6d.get(db_off, FID), now=NOW, repo_root=REPO)
check("E4 상시 revalidate 경과 → blocked(revalidate_due) · 게시 0",
      res["stage"] == "blocked" and res["reason"] == "revalidate_due" and st6d.rows[FID]["blocked_reason"] == "revalidate_due", res)

# ====================================================================== F. 재개 — R-1 · R-2 · R-5 · R-6 · R-7 · R-8 · run_daily
# R-1 pending_remove (status 무관 — expired 포함)
st7 = FakeStore([make_row(status="expired", hub_state="pending_remove", hub_active=True)])
wire(st7)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F1 R-1 pending_remove → remove_card → removed · hub_active=false",
      any(c[0] == "remove_card" for c in P.HUB.calls) and st7.rows[FID]["hub_state"] == "removed"
      and st7.rows[FID].get("hub_active") is False, ev.get("removed"))

# R-2 pending_card + posted_media_id
st8 = FakeStore([make_row(status="partial", hub_state="pending_card", posted_url="https://threads/p/2",
                          posted_media_id="m-2", first_comment_ok=True, sns_log_id="log-2")])
wire(st8)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F2 R-2 pending_card → commit_card → posted", st8.rows[FID]["status"] == "posted"
      and any(c[0] == "commit_card" for c in P.HUB.calls), st8.rows[FID]["status"])

# R-5 partial + first_comment_ok + sns_log_id 없음 → log_flyer_post 로 기록 복구 → 카드 커밋
st9 = FakeStore([make_row(status="partial", hub_state="pending_card", posted_url="https://threads/p/3",
                          posted_media_id="m-3", first_comment_ok=True, sns_log_id=None)])
hub9, _, sns9 = wire(st9)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F3 R-5 sns_log_id 없음 → log_flyer_post 1회 → sns_log_id 채움 → posted",
      len(sns9.calls) == 1 and st9.rows[FID]["sns_log_id"] == "log-fake-1" and st9.rows[FID]["status"] == "posted", ev.get("record"))

# R-6 stale posting — Threads 최근 글에 있으면 dup 마감 → 전용 경로(sns_log_id·first_comment_ok)
st10 = FakeStore([make_row(status="posting", hub_state="assets_committed", claim_token="tok-stale",
                           stale_flag=True, claimed_at="2026-12-29T10:00:00+09:00")])
hub10, ma10, sns10 = wire(st10, ma=FakeMA(
    recent={"ok": True, "posts": [{"id": "p-dup-1", "permalink": "https://www.threads.com/@alzzajikgu/post/DUP1",
                                    "text": BODY.replace("#광고", "광고")}]},
    own_reply={"ok": True, "found": True, "media_id": "fc-dup-1", "url": "https://www.threads.com/@alzzajikgu/post/DUP1/1"}))
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
r10 = st10.rows[FID]
check("F4 R-6 stale posting — 최근 글 확인(중복 확인 함수 호출) → dup 마감 · 전용 경로",
      any(c[0] == "threads_recent_posts" for c in ma10.calls)
      and any(c[0] == "recover_stale" and c[2] is True for c in st10.calls), ev.get("stale"))
check("F5 R-6 dup 경로 — sns_log_id 채움 · 본문 링크 규칙(first_comment_ok=True) · /replies 없이 · posted",
      r10["sns_log_id"] == "log-fake-1" and r10["first_comment_ok"] is True and r10["status"] == "posted"
      and not any(c[0] == "threads_find_own_reply" for c in ma10.calls), str(r10.get("sns_log_id")))
check("F6 R-6 dup 경로에서 본문 재게시 0", not any(c[0].startswith("publish_threads_") for c in ma10.calls))

st10b = FakeStore([make_row(status="posting", claim_token="tok-stale2", stale_flag=True)])
wire(st10b, ma=FakeMA(recent={"ok": False, "posts": [], "error": "http 500"}))
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F7 R-6 최근 글 확인 실패 → 회수하지 않음(중복 게시 위험 · posting 유지)",
      not any(c[0] == "recover_stale" for c in st10b.calls) and st10b.rows[FID]["status"] == "posting", ev.get("stale"))

# R-7 저널 복구
jpath = P.journal_dir() / (FID + ".json")
P.journal_dir().mkdir(parents=True, exist_ok=True)
jdata = {"flyer_id": FID, "claim_token": "tok-journal", "hub_slug": SLUG,
         "posted_url": "https://www.threads.com/@alzzajikgu/post/JRN1", "posted_media_id": "m-jrn-1",
         "body": BODY, "first_comment": FC, "first_comment_ok": True, "first_comment_media_id": "fc-jrn-1",
         "evidence": {"flyer_id": FID}, "published_at": "2026-12-29T10:29:00+09:00", "last_error": ""}
jpath.write_text(json.dumps(jdata, ensure_ascii=False), encoding="utf-8")
os.utime(jpath, (time.time() - 120, time.time() - 120))
st11 = FakeStore([make_row(status="posting", hub_state="assets_committed", claim_token="tok-journal")])
hub11, ma11, sns11 = wire(st11)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
r11 = st11.rows[FID]
check("F8 R-7 저널 복구 — record_post 로 복구(게시 재호출 0) · .done · posted",
      r11["posted_url"] == "https://www.threads.com/@alzzajikgu/post/JRN1" and r11["status"] == "posted"
      and not jpath.exists() and (P.journal_dir() / (FID + ".json.done")).exists()
      and not any(c[0].startswith("publish_threads_") for c in ma11.calls), ev.get("journal"))

# R-8 queued 소진 (스위치 ON)
FIX_Q = make_row(status="queued", hub_state="assets_committed", queue_reason="7_3_wait",
                 queue_entered_at="2026-12-29T10:30:00+09:00")
st12 = FakeStore([FIX_Q])
hub12, ma12, _ = wire(st12)
db_on = FakeDB([{"value": {"v": 1, "auto": True}}])
ev = P.run_tick(db_on, now=NOW, repo_root=REPO)["evidence"]
check("F9 R-8 스위치 ON — queued 1건 소진 → 게시 → posted",
      st12.rows[FID]["status"] == "posted" and len(ma12.calls) == 1, ev.get("queue"))

st12b = FakeStore([make_row(status="queued", queue_reason="7_3_wait")])
wire(st12b)
ev = P.run_tick(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F10 스위치 OFF(기본) — queued 소진 안 함 · 게시 0",
      len(P.MA.calls) == 0 and st12b.rows[FID]["status"] == "queued", ev.get("publish"))

st12c = FakeStore([make_row(status="queued", queue_reason="7_3_wait", valid_until="2026-12-28")])
wire(st12c)
ev = P.run_tick(db_on, now=NOW, repo_root=REPO)["evidence"]
check("F11 R-8 유효기간 지난 queued → expired", st12c.rows[FID]["status"] == "expired", ev.get("queue"))

# run_daily — 스위치 OFF: 게이트→ready→자산 커밋→확인 대기(게시 0)
FIX_D = copy.deepcopy(FIX)
FIX_D["status"] = "draft"
FIX_D["row_hash"] = ""
FIX_D["hub_state"] = "none"
FIX_D["card_path"] = ""
FIX_D["media_path"] = ""
st13 = FakeStore([make_row(base=FIX_D, status="draft", hub_state="none", card_path="", media_path="", row_hash="")])
hub13, ma13, _ = wire(st13)
ev = P.run_daily(db_off, now=NOW, repo_root=REPO)["evidence"]
check("F12 run_daily(스위치 OFF) — draft 게이트 통과 → ready → 자산 커밋 → manual_confirm 대기(게시 0)",
      st13.rows[FID]["status"] == "ready" and st13.rows[FID]["hub_state"] == "assets_committed"
      and ev["confirm_mode"] is True and len(ma13.calls) == 0
      and any(c[0] == "commit_assets" for c in hub13.calls), (ev.get("note"), st13.rows[FID]["status"]))
check("F13 run_daily(스위치 OFF) — evidence confirm_mode True · 게시 evidence 0", ev["confirm_mode"] is True and ev["publish"] == [])

# run_daily — 스위치 ON: 이어서 게시·카드 커밋 → posted
st14 = FakeStore([make_row(base=FIX_D, status="draft", hub_state="none", card_path="", media_path="", row_hash="")])
hub14, ma14, _ = wire(st14)
ev = P.run_daily(db_on, now=NOW, repo_root=REPO)["evidence"]
check("F14 run_daily(스위치 ON) — 게이트→자산→게시→posted",
      st14.rows[FID]["status"] == "posted" and len(ma14.calls) == 1
      and ev["confirm_mode"] is False and ev["publish"] and ev["publish"][0].get("stage") == "posted", (ev.get("note"), ev.get("publish")))

# 이전 실패 뒤 재시도 — "게시됐는지 모르는" 실패면 최근 글 먼저 확인 (중복 게시 0 · 2026-12-29 v1.1)
st16 = FakeStore([make_row(publish_attempts=1, last_error="body_failed:HTTP 504 timeout")])
hub16, ma16, _ = wire(st16, ma=FakeMA(recent={"ok": True, "posts": [
    {"id": "p-recent-1", "permalink": "https://www.threads.com/@alzzajikgu/post/REC1",
     "text": BODY.replace("#광고", "광고")}]},
    own_reply={"ok": True, "found": True, "media_id": "fc-rec-1", "url": "https://www.threads.com/@alzzajikgu/post/REC1/1"}))
res16 = P.publish_ready(db_off, st16.get(db_off, FID), now=NOW, repo_root=REPO)
r16 = st16.rows[FID]
check("F16 이전 본문 실패 뒤 재시도 — 최근 글에 이미 있으면 게시 0 · 회수 → sns_log_id·first_comment_ok → posted",
      res16.get("recovered") is True and res16.get("stage") == "posted" and r16["status"] == "posted"
      and r16["sns_log_id"] == "log-fake-1" and r16["first_comment_ok"] is True
      and not any(c[0].startswith("publish_threads_") for c in ma16.calls), res16)
st16b = FakeStore([make_row(publish_attempts=1, last_error="body_failed:HTTP 504 timeout")])
wire(st16b, ma=FakeMA(recent={"ok": False, "posts": [], "error": "http 500"}))
res16b = P.publish_ready(db_off, st16b.get(db_off, FID), now=NOW, repo_root=REPO)
check("F17 이전 실패 뒤 최근 글 확인 실패 → 게시하지 않고 보류(ready 유지 · 중복 게시 0)",
      res16b["stage"] == "claim_failed" and res16b["reason"] == "recent_posts_unavailable"
      and st16b.rows[FID]["status"] == "ready"
      and not any(c[0].startswith("publish_threads_") for c in P.MA.calls), res16b)

# 2026-12-30 FL 버그② — 자산 검증 실패로 ready + hub_state='none' 에 남은 건도 tick 이 집는다
st18 = FakeStore([make_row(hub_state="none", card_path="", media_path="")])
hub18, ma18, _ = wire(st18)
ev18 = P.run_tick(db_on, now=NOW, repo_root=REPO)["evidence"]
check("F18 R-3 tick — ready + hub_state none(자산 실패 잔류) → 자산 재시도 → 게시 → posted",
      st18.rows[FID]["status"] == "posted" and len(ma18.calls) == 1
      and any(c[0] == "commit_assets" for c in hub18.calls) and bool(ev18.get("publish")), ev18.get("publish"))
check("F19 R-3 SQL — hub_state in ('assets_committed','none') 두 상태 + v1.1 deliver_channel in ('threads_a','threads_b') 한 쿼리",
      "status = 'ready' and hub_state in ('assets_committed', 'none')" in (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8")
      and "and deliver_channel in ('threads_a','threads_b')" in (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8"))

# run_expire — 만료 + 허브 제거
st15 = FakeStore([make_row(status="posted", hub_state="committed", hub_active=True, posted_url="https://t/1",
                           posted_media_id="m1", first_comment_ok=True, sns_log_id="l1")])
wire(st15)
ev15 = P.run_expire(db_off, now=NOW, repo_root=REPO)
check("F15 run_expire — 만료 0건일 때도 done · note", ev15["status"] == "done" and "만료" in ev15["note"])

# ====================================================================== V. 2026-12-30 v1.1 — 계정 A/B · 배정 건만 게이트 · 계정당 2건
check("V1 상수 — ACCOUNTS(commafinds·comma) · PUBLISH_PER_ACCOUNT 2 · _acct 모르는 값 → commafinds",
      P.ACCOUNTS == ("commafinds", "comma") and P.PUBLISH_PER_ACCOUNT == 2
      and P._acct({"account": "comma"}) == "comma" and P._acct({"account": "commafinds"}) == "commafinds"
      and P._acct({"account": "weird"}) == "commafinds" and P._acct({}) == "commafinds")

_src = (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8")
FIX_B = make_row(account="comma", deliver_channel="threads_b", title="테스트 생활 특가", hub_slug="partner-ohou-test-b",
                 dedupe_key="ohou:테스트생활특가")
FIX_B["row_hash"] = G.row_hash(FIX_B)
st_b = FakeStore([FIX_B])
hub_b, ma_b, _ = wire(st_b)
res_b = P.publish_ready(db_off, st_b.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("V2 Threads B(account='comma') — publish_threads_image 채널 'comma' · record_post channel 'comma'",
      res_b.get("stage") == "posted" and ma_b.calls and ma_b.calls[0][1] == "comma"
      and any(c[0] == "record_post" and c[2] == "comma" for c in st_b.calls), (res_b.get("stage"), ma_b.calls[:1]))
check("V3 evidence.account = 행 account · 본문 링크 규칙 그대로(allow_body_link=True)",
      ma_b.calls[0][5] is True and ma_b.calls[0][2] == P.compose_body(FIX_B, today=TODAY))

# run_daily — 배정된 threads_a/threads_b draft 만 게이트 · 미배정(deliver_channel '')·pinterest/tistory/naver 는 건드리지 않는다
FIX_U = copy.deepcopy(FIX); FIX_U.update({"status": "draft", "row_hash": "", "hub_state": "none", "card_path": "", "media_path": ""})
st_u = FakeStore([make_row(base=FIX_U, status="draft", hub_state="none", card_path="", media_path="", row_hash="", deliver_channel="")])
hub_u, ma_u, _ = wire(st_u)
ev_u = P.run_daily(db_off, now=NOW, repo_root=REPO)["evidence"]
check("V4 run_daily — 미배정(deliver_channel '') draft 는 게이트 0(건드리지 않음)",
      st_u.rows[FID]["status"] == "draft" and not any(c[0] == "save_gate" for c in st_u.calls)
      and ev_u["gate"] == [] and ma_u.calls == [], ev_u.get("gate"))
for ch in ("pinterest", "tistory", "naver"):
    st_x = FakeStore([make_row(base=FIX_U, status="draft", hub_state="none", card_path="", media_path="", row_hash="", deliver_channel=ch)])
    wire(st_x)
    P.run_daily(db_off, now=NOW, repo_root=REPO)
    check("V5 run_daily — %s 배정 draft 는 Threads 게이트 0(그대로 draft)" % ch,
          st_x.rows[FID]["status"] == "draft" and not any(c[0] == "save_gate" for c in st_x.calls))
st_v6 = FakeStore([make_row(base=dict(FIX_U, account="comma"), status="draft", hub_state="none", card_path="",
                            media_path="", row_hash="", deliver_channel="threads_b")])
hub_v6, ma_v6, _ = wire(st_v6)
ev_v6 = P.run_daily(db_on, now=NOW, repo_root=REPO)["evidence"]
check("V6 run_daily — 배정 threads_b(account comma) draft 게이트 → ready → 자산 → (스위치 ON) 게시 → posted",
      st_v6.rows[FID]["status"] == "posted" and ma_v6.calls and ma_v6.calls[0][1] == "comma",
      (st_v6.rows[FID]["status"], ma_v6.calls[:1]))
check("V7 run_daily — 계정별 최대 2건(PUBLISH_PER_ACCOUNT) 상수 · 루프 가드",
      P.PUBLISH_PER_ACCOUNT == 2 and "if published >= PUBLISH_PER_ACCOUNT:" in _src)
lines = []
for i in range(3):
    r = make_row(status="ready", hub_state="assets_committed", deliver_channel="threads_a",
                 hub_slug="partner-coupang-travel-t%d" % i, id="22222222-2222-4222-8222-22222222222%d" % i)
    lines.append(r)
st_c = FakeStore(lines)
hub_c, ma_c, _ = wire(st_c)
ev_c = P.run_daily(db_on, now=NOW, repo_root=REPO)["evidence"]
posted_n = sum(1 for x in ev_c["publish"] if x.get("stage") == "posted")
check("V8 run_daily(스위치 ON) — threads_a 3건 ready 여도 계정당 2건까지만 게시",
      posted_n == 2 and len(ma_c.calls) == 2, (posted_n, len(ma_c.calls), [x.get("stage") for x in ev_c["publish"]]))
st_v9 = FakeStore([make_row()])
wire(st_v9)
st_v9.claim_plan[FID] = {"ok": False, "queued": True, "queue_reason": "7_3_wait"}
ev_v9 = P.run_daily(db_on, now=NOW, repo_root=REPO)["evidence"]
check("V9 run_daily — queued(claim 거절) 나면 그 계정 중단(게시 0 · publish evidence 1건)",
      len(ev_v9["publish"]) == 1 and ev_v9["publish"][0]["stage"] == "queued" and P.MA.calls == [],
      ev_v9.get("publish"))
check("V10 run_tick — R-3/R-8 SQL 에 deliver_channel in ('threads_a','threads_b') 필터",
      _src.count("and deliver_channel in ('threads_a','threads_b')") == 2)
check("V11 run_daily — _ready_rows 가 배정 threads 만 · account 필터",
      "str(r.get(\"deliver_channel\") or \"\") in STORE.DELIVER_THREADS" in _src
      and "not account or str(r.get(\"account\") or \"\") == account" in _src)
check("V12 publish_ready — 계정별 acct 를 Threads API·최근 글 확인·record_post 에 넘긴다",
      "MA.threads_recent_posts(acct, limit=20)" in _src and "MA.publish_threads_image(acct," in _src
      and "MA.publish_threads_video(acct," in _src and "channel=acct)" in _src)
check("V13 R-4/R-5/R-6/R-7 — 행 account 사용(_acct) · ACCOUNT 상수 직접 호출 0",
      _src.count("_acct(row)") >= 4 and "MA.threads_first_comment(ACCOUNT" not in _src
      and "SNS.log_flyer_post(db, channel=ACCOUNT" not in _src and "MA.threads_recent_posts(ACCOUNT" not in _src)

# ====================================================================== W. 2026-12-31 DF — 자산 제작 전 claim_preview(dry) — 막히면 자산 0건
PV_73 = {"ok": False, "reason": "7_3_wait", "queue_reason": "7_3_wait", "lease_busy": False, "recent_ad": 3, "today_ad": 0}
st_w1 = FakeStore([make_row(hub_state="none", card_path="", media_path="")])
hub_w1, ma_w1, _ = wire(st_w1)
st_w1.preview_plan["commafinds"] = PV_73
res_w1 = P.publish_ready(db_off, st_w1.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("W1 preview 7_3_wait → stage queued · 자산(commit_assets) 0 · claim 0 · 게시 0 · mark_queued",
      res_w1.get("stage") == "queued" and res_w1.get("reason") == "7_3_wait" and res_w1.get("queued") is True
      and not any(c[0] == "commit_assets" for c in hub_w1.calls)
      and not any(c[0] == "claim" for c in st_w1.calls) and ma_w1.calls == []
      and any(c[0] == "mark_queued" and c[2] == "7_3_wait" for c in st_w1.calls)
      and st_w1.rows[FID]["status"] == "queued" and st_w1.rows[FID]["queue_reason"] == "7_3_wait", res_w1)
st_w2 = FakeStore([make_row(hub_state="none", card_path="", media_path="")])
hub_w2, ma_w2, _ = wire(st_w2)
st_w2.preview_plan["commafinds"] = {"ok": False, "reason": "daily_cap", "queue_reason": "daily_cap",
                                    "lease_busy": False, "recent_ad": 1, "today_ad": 2}
res_w2 = P.publish_ready(db_off, st_w2.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("W2 preview daily_cap → stage queued · 자산 0 · mark_queued daily_cap",
      res_w2.get("stage") == "queued" and res_w2.get("reason") == "daily_cap"
      and not any(c[0] == "commit_assets" for c in hub_w2.calls) and ma_w2.calls == []
      and st_w2.rows[FID]["queue_reason"] == "daily_cap", res_w2)
st_w3 = FakeStore([make_row(hub_state="none", card_path="", media_path="")])
hub_w3, ma_w3, _ = wire(st_w3)
st_w3.preview_plan["commafinds"] = {"ok": False, "reason": "lease_busy", "queue_reason": "", "lease_busy": True,
                                    "recent_ad": 0, "today_ad": 0}
res_w3 = P.publish_ready(db_off, st_w3.get(db_off, FID), now=NOW, repo_root=REPO, claimed_by="flyer_daily")
check("W3 preview lease_busy → stage claim_failed · 자산 0 · queued 로 바꾸지 않음",
      res_w3.get("stage") == "claim_failed" and res_w3.get("reason") == "lease_busy"
      and not any(c[0] == "commit_assets" for c in hub_w3.calls)
      and not any(c[0] == "mark_queued" for c in st_w3.calls) and st_w3.rows[FID]["status"] == "ready", res_w3)
FIX_W = copy.deepcopy(FIX)
FIX_W.update({"status": "draft", "row_hash": "", "hub_state": "none", "card_path": "", "media_path": ""})
st_w4 = FakeStore([make_row(base=FIX_W, status="draft", hub_state="none", card_path="", media_path="", row_hash="",
                            deliver_channel="threads_a")])
hub_w4, ma_w4, _ = wire(st_w4)
st_w4.preview_plan["commafinds"] = PV_73
ev_w4 = P.run_daily(db_on, now=NOW, repo_root=REPO)["evidence"]
check("W4 run_daily — 자산 전 preview 7_3_wait → 자산 0 · queued · 게시 evidence 1건(assets_skipped)",
      st_w4.rows[FID]["status"] == "queued" and st_w4.rows[FID]["queue_reason"] == "7_3_wait"
      and not any(c[0] == "commit_assets" for c in hub_w4.calls) and ma_w4.calls == []
      and ev_w4["assets"] == [] and len(ev_w4["publish"]) == 1
      and ev_w4["publish"][0]["stage"] == "queued" and ev_w4["publish"][0].get("assets_skipped") is True,
      (ev_w4.get("publish"), st_w4.rows[FID]["status"]))
pr_src = _src[_src.index("def publish_ready("):_src.index("def _ready_rows(")]
rd_src = _src[_src.index("def run_daily("):_src.index("def _note_daily(")]
check("W5 정적 — publish_ready·run_daily 둘 다 ensure_assets 전에 STORE.claim_preview(dry) 확인",
      "STORE.claim_preview(db, acct)" in pr_src and pr_src.index("STORE.claim_preview(db, acct)") < pr_src.index("a = ensure_assets(")
      and "STORE.claim_preview(db, acct)" in rd_src and rd_src.index("STORE.claim_preview(db, acct)") < rd_src.index("a = ensure_assets("))

# ====================================================================== M. 정적 단언 (소스)
src = (HERE / "mw_flyer_publish.py").read_text(encoding="utf-8")
check("M1 정적 — mw_flyer_publish.py 에 금지 플랫폼 문자열 0 (대소문자 무시)",
      "instagram" not in src.lower())
check("M2 정적 — 다른 플랫폼 게시 함수 호출 0", "publish_instagram" not in src and "post_to_threads" not in src)
check("M3 정적 — publish_threads_image 호출 1곳 · publish_threads_video 호출 1곳 (한 경로)",
      src.count("MA.publish_threads_image(") == 1 and src.count("MA.publish_threads_video(") == 1
      and src.count("MA.publish_threads_") == 2)
check("M4 정적 — claim_token 조건 UPDATE · 게시 직전 pre_post_check",
      "claim_token=token" in src and "STORE.pre_post_check(db, fid, token)" in src)
check("M5 정적 — stale 회수 전 Threads 최근 글 확인 순서",
      src.index("MA.threads_recent_posts(") < src.index("STORE.recover_stale("))
check("M6 정적 — 백오프(5·15분 → 중단) · next_attempt_at · publish_attempts",
      "BODY_RETRY_MINUTES = (5, 15)" in src and "MAX_BODY_ATTEMPTS = 3" in src
      and "next_attempt_at" in src and "publish_attempts" in src)
check("M7 정적 — manual_confirm 스위치 키·기본 False(fail-closed)",
      'PUBLISH_SWITCH_KEY = "flyer.publish_auto"' in src and "def auto_publish" in src
      and "def set_auto_publish" in src and "return False" in src)
check("M8 정적 — 저널 경로 · 원자적 쓰기 · .done", "flyer_journal" in src and "os.replace(tmp, p)" in src
      and "_journal_done" in src)
check("M9 정적 — R-1~R-8 이름 · run_daily/run_expire/run_tick", all(t in src for t in (
    "def run_daily", "def run_expire", "def run_tick", "def _remove_pending", "def _commit_pending_cards",
    "def _retry_first_comments", "def _recover_partial_records", "def _recover_stale_postings",
    "def _recover_journals", "def _retry_ready_assets", "def _consume_queue")))
check("M10 정적 — G-13 regate 에 row_hash 저장값을 그대로 넘긴다(빈 해시도 gate 가 fail-closed)",
      'G.regate(item, stored_row_hash=str(item.get("row_hash") or "")' in src)
check("M11 정적 — merge_dup_facts 로 DB+hub-partners.json 중복 사실을 합친다",
      "HUB.merge_dup_facts(" in src and "STORE.find_dup_facts(" in src)
sns_src = (HERE / "mw_sns.py").read_text(encoding="utf-8")
check("M15 7:3 우선순위 — promo 광고 초안은 대기 전단지(ready·queued)가 있으면 보류(flyer_waiting)",
      "def flyer_waiting" in sns_src and "and not fwaiting" in sns_src
      and "from public.flyer_items where status in ('ready','queued')" in sns_src)
sql_path = REPO / "sql" / "2026-12-30_1030_flyer_items.sql"
sql_text = sql_path.read_text(encoding="utf-8") if sql_path.exists() else ""
check("M12 SQL — 7:3 잠금 키 sns_ad_slot:commafinds · flyer_ad_claim · flyer_ad_record · flyer_ad_release",
      "sns_ad_slot:commafinds" in sql_text and "function public.flyer_ad_claim" in sql_text
      and "function public.flyer_ad_record" in sql_text and "function public.flyer_ad_release" in sql_text)
sql3_path = REPO / "sql" / "2026-12-30_1200_flyer_schedule.sql"
sql3 = sql3_path.read_text(encoding="utf-8") if sql3_path.exists() else ""
check("M13 SQL 3차 — 스케줄 7슬롯 · 백오프 컬럼 · record_flyer_event 직렬화",
      all(k in sql3 for k in ("flyer-expire-0010", "flyer-daily-1030", "flyer-tick-1035", "flyer-tick-1200",
                              "flyer-tick-1500", "flyer-tick-1800", "flyer-tick-2030", "publish_attempts",
                              "next_attempt_at", "pg_advisory_xact_lock(hashtext('flyer:event:'")))
check("M14 SQL 3차 — 스케줄 슬롯 category '제휴' (#week 비표시) · handler 3종",
      "'제휴'" in sql3 and "\"handler\":\"flyer_expire\"" in sql3 and "\"handler\":\"flyer_daily\"" in sql3
      and "\"handler\":\"flyer_tick\"" in sql3)
meta_src = (HERE / "mw_meta_api.py").read_text(encoding="utf-8")
sns_post_src = (HERE / "mw_sns_post.py").read_text(encoding="utf-8")
check("M16 lease TTL 15분 — 최악 게시 창(영상 대기 최대 600초 + 첫 댓글 대기·재시도)을 덮는다 · flyer_ad_claim 도 15분",
      "AD_SLOT_TTL_SECONDS = 900" in sns_post_src and "now() + interval '15 minutes'" in sql3
      and "function public.flyer_ad_claim" in sql3
      and '_env_int("META_THREADS_VIDEO_WAIT_TIMEOUT", 240, 30, 600)' in meta_src
      and 900 > 600 + 2 * 30 + 30)
check("M17 이전 실패 뒤 최근 글 확인이 claim 보다 먼저 (중복 게시 0 · 2026-12-30 v1.1 계정별 acct)",
      src.index('int(item.get("publish_attempts") or 0) > 0') < src.index("STORE.claim(db, fid")
      and 'threads_recent_posts(acct, limit=20)' in src)


# ====================================================================== N. 다른 플랫폼(Instagram) 게이트 — 실제 mw_sns·mw_meta_api
check("N1 sns_instagram_blocked('flyer') True · ('travel') True · ('product') False",
      SNS.sns_instagram_blocked("flyer") is True and SNS.sns_instagram_blocked("travel") is True
      and SNS.sns_instagram_blocked("product") is False)
_ig_calls = []
_orig_http = REAL_MA._http


def _trap_http(method, url, params=None, data=None, timeout=None):
    _ig_calls.append((method, url))
    return {"ok": True, "status": 200, "json": {"id": "x"}, "error": ""}


REAL_MA._http = _trap_http
r_ig1 = REAL_MA.publish_instagram_reels("comma", "x", "https://x/v.mp4", content_type="flyer")
r_ig2 = REAL_MA.publish_instagram_carousel("comma", "x", ["https://x/1.jpg", "https://x/2.jpg"], content_type="travel")
REAL_MA._http = _orig_http
check("N2 실제 mw_meta_api — flyer·travel 은 blocked(instagram_excluded) · API 호출 0",
      r_ig1.get("blocked") == "instagram_excluded" and r_ig2.get("blocked") == "instagram_excluded" and _ig_calls == [],
      (_ig_calls, r_ig1.get("blocked")))

# ====================================================================== 결과
if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
